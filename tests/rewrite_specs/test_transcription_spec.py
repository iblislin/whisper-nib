# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whisperwriter/transcription.py (clean-room rewrite, issue #2).

They pin the behaviour described in docs/rewrite-specs/transcription.md through the module's
public names. Faked: the OpenAI client class, faster-whisper (`faster_whisper` in sys.modules),
the whisper.cpp backend (`whispercpp_backend` in sys.modules), the OpenCC command line tool
(subprocess.run / shutil.which) and the OpenCC Python package (`opencc` in sys.modules), the
wall clock (`datetime`) and the monotonic clock (`time`). Files are written only to temporary
directories. No network, no model, no real OpenCC.

Environment variables are only ever set through mock.patch.dict with dummy values, and no
assertion here formats os.environ.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_transcription_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import datetime as real_datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from recording_support import write_before_returning  # noqa: E402
from whisperwriter import app_paths  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = (np.arange(3200, dtype=np.int16) - 1600) * 7   # 0.2 s of int16 samples


# --------------------------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------------------------

# Phrase tables of the fake OpenCC package, per config. Longest phrases are applied first.
FAKE_OPENCC_TABLES = {
    's2twp': {'参数': '引數', '參數': '引數', '文件': '檔案', '软件': '軟體', '数据': '資料',
              '与': '與'},
    's2tw': {'软件': '軟件', '与': '與'},
    't2s': {'參數': '参数', '軟體': '软件', '與': '与'},
}


def fake_opencc_package(calls=None, broken=False):
    calls = calls if calls is not None else []
    module = types.ModuleType('opencc')

    class OpenCC:
        def __init__(self, config):
            if broken:
                raise RuntimeError('no dictionaries')
            self.config = config

        def convert(self, text):
            calls.append((self.config, text))
            table = FAKE_OPENCC_TABLES.get(self.config, {})
            for k in sorted(table, key=len, reverse=True):
                text = text.replace(k, table[k])
            return text

    module.OpenCC = OpenCC
    return module


class FakeOpenAI:
    """Records the client's construction and the transcription request."""

    def __init__(self, record, text='api text'):
        self.record = record
        self.text = text

    def __call__(self, **kwargs):
        self.record['client'] = kwargs
        outer = self

        def create(**req):
            name, fh, mime = req['file']
            outer.record['request'] = dict(req)
            outer.record['file'] = (name, fh.read(), mime)
            return SimpleNamespace(text=outer.text)

        def create_raw(**req):
            # the SDK's `with_raw_response.create`: the same call, answering the reply's
            # headers and `parse()` (#47: a self-hosted server's reply is read this way)
            response = create(**req)
            return SimpleNamespace(headers=outer.record.get('reply_headers', {}),
                                   parse=lambda: response)

        return SimpleNamespace(audio=SimpleNamespace(
            transcriptions=SimpleNamespace(
                create=create, with_raw_response=SimpleNamespace(create=create_raw))))


class FakeSegment:
    def __init__(self, text):
        self.text = text


def fake_faster_whisper(record, fail_first=False, segments=(' 你好', '，世界')):
    module = types.ModuleType('faster_whisper')

    class WhisperModel:
        def __init__(self, *args, **kwargs):
            record.setdefault('init', []).append((args, kwargs))
            if fail_first and len(record['init']) == 1:
                raise RuntimeError('CUDA not available')

        def transcribe(self, **kwargs):
            record.setdefault('transcribe', []).append(kwargs)
            return iter([FakeSegment(t) for t in segments]), SimpleNamespace(language='zh')

    module.WhisperModel = WhisperModel
    return module


def fake_whispercpp_module(record):
    module = types.ModuleType('whispercpp_backend')

    def parse_options(model_options):
        record.setdefault('parse', []).append(model_options)
        return {'language': model_options['common']['language'], 'use_gpu': True,
                'hotwords': model_options['common'].get('hotwords')}

    class WhisperCppBackend:
        def __init__(self, opts, log=None):
            record.setdefault('backend', []).append((opts, log))
            self.opts = opts

        def update_options(self, opts):
            record.setdefault('update', []).append(opts)
            self.opts = opts

        def transcribe(self, audio, rate):
            record.setdefault('transcribe', []).append((audio, rate))
            return ' cpp text'

    module.parse_options = parse_options
    module.WhisperCppBackend = WhisperCppBackend
    return module


def install_whispercpp(module):
    """Make `module` the whisper.cpp backend for the code under test. #18: `from whisperwriter
    import whispercpp_backend` takes the package's attribute before sys.modules, so a fake has
    to replace both, and both are put back afterwards."""
    import contextlib
    import whisperwriter
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.dict(sys.modules, {'whisperwriter.whispercpp_backend': module}))
    stack.enter_context(mock.patch.object(whisperwriter, 'whispercpp_backend', module, create=True))
    return stack


class Base(unittest.TestCase):
    """Default config (models' defaults), console captured, OpenCC lru cache cleared."""

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.cm = cm
        self.mo = cm.config['model_options']
        self.pp = cm.config['post_processing']
        self.console = []
        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print',
                              lambda m: self.console.append(m)),
            # #272: said once in a run, so it would be in the first test's console only
            mock.patch.object(tr, '_removal_said', True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        tr._simplified_form.cache_clear()
        self.addCleanup(tr._simplified_form.cache_clear)
        # Each test swaps in its own fake opencc module, so no built converter may carry over.
        tr._clear_opencc_converters()
        self.addCleanup(tr._clear_opencc_converters)

    def use_fake_opencc_package(self, calls=None, broken=False):
        """No opencc binary on PATH; the fake Python package answers."""
        patches = [
            mock.patch.object(tr.shutil, 'which', lambda name: None),
            mock.patch.dict(sys.modules, {'opencc': fake_opencc_package(calls, broken)}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


# --------------------------------------------------------------------------------------------
# Constants and the temperature ladder
# --------------------------------------------------------------------------------------------

class ConstantsSpec(unittest.TestCase):
    def test_public_constants(self):
        self.assertEqual(tr.TEMPERATURE_FALLBACK_STEP, 0.2)
        self.assertEqual(tr.TEMPERATURE_FALLBACK_MAX, 1.0)
        self.assertEqual(tr.REPLACEMENT_MALFORMED, 'malformed')
        self.assertEqual(tr.REPLACEMENT_LOOSE_NON_ASCII, 'loose_non_ascii')
        self.assertEqual(tr.RECORDINGS_DIR_ENV, 'WHISPER_RECORDINGS_DIR')


class TemperatureLadderSpec(unittest.TestCase):
    def test_ladders(self):
        self.assertEqual(tr.temperature_ladder(0.0), (0.0, 0.2, 0.4, 0.6, 0.8, 1.0))
        self.assertEqual(tr.temperature_ladder(0.5), (0.5, 0.7, 0.9))
        self.assertEqual(tr.temperature_ladder(0.3), (0.3, 0.5, 0.7, 0.9))
        self.assertEqual(tr.temperature_ladder(0.8), (0.8, 1.0))
        self.assertEqual(tr.temperature_ladder(1.0), (1.0,))

    def test_above_the_maximum_is_kept_alone(self):
        self.assertEqual(tr.temperature_ladder(1.2), (1.2,))

    def test_returns_a_tuple_of_rounded_floats(self):
        ladder = tr.temperature_ladder(0.1)
        self.assertIsInstance(ladder, tuple)
        self.assertEqual(ladder, (0.1, 0.3, 0.5, 0.7, 0.9))


# --------------------------------------------------------------------------------------------
# OpenCC
# --------------------------------------------------------------------------------------------

class OpenccCliSpec(Base):
    def setUp(self):
        super().setUp()
        self.runs = []
        self.which = mock.patch.object(tr.shutil, 'which', lambda name: '/usr/bin/' + name)
        self.which.start()
        self.addCleanup(self.which.stop)

    def run_cli(self, text, config='s2twp', stdout='轉換後\n', error=None):
        def fake_run(argv, **kwargs):
            self.runs.append((argv, kwargs))
            if error:
                raise error
            return SimpleNamespace(returncode=0, stdout=stdout, stderr='')
        with mock.patch.object(tr.subprocess, 'run', fake_run), \
                mock.patch.dict(sys.modules, {'opencc': None}):
            return tr.convert_with_opencc(text, config)

    def test_cli_invocation_and_stripped_output(self):
        out = self.run_cli('软件', 's2tw', stdout='  軟件 \n')
        self.assertEqual(out, '軟件')
        argv, kwargs = self.runs[0]
        self.assertEqual(argv, ['opencc', '-c', 's2tw'])
        self.assertEqual(kwargs, {'input': '软件', 'capture_output': True, 'text': True,
                                  'encoding': 'utf-8', 'timeout': 10, 'check': True})

    def test_cli_failures_return_the_input(self):
        errors = [subprocess.CalledProcessError(1, ['opencc']),
                  subprocess.TimeoutExpired(['opencc'], 10),
                  OSError('exec failed'),
                  UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'bad')]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                self.console.clear()
                self.assertEqual(self.run_cli('软件', error=error), '软件')
                self.assertEqual(len(self.console), 1)
                self.assertTrue(self.console[0].startswith('OpenCC conversion failed ('))
                self.assertTrue(self.console[0].endswith('); using the raw transcription.'))

    def test_frozen_build_never_uses_the_cli(self):
        calls = []
        with mock.patch.object(tr.sys, 'frozen', True, create=True), \
                mock.patch.object(tr.subprocess, 'run',
                                  side_effect=AssertionError('CLI used')), \
                mock.patch.dict(sys.modules, {'opencc': fake_opencc_package(calls)}):
            self.assertEqual(tr.convert_with_opencc('软件', 's2tw'), '軟件')
        self.assertEqual(calls, [('s2tw', '软件')])


class OpenccPackageSpec(Base):
    def test_package_is_used_without_a_binary_and_output_is_not_stripped(self):
        calls = []
        self.use_fake_opencc_package(calls)
        with mock.patch.object(tr.subprocess, 'run', side_effect=AssertionError('CLI used')):
            self.assertEqual(tr.convert_with_opencc(' 软件 ', 's2twp'), ' 軟體 ')
        self.assertEqual(calls, [('s2twp', ' 软件 ')])

    def test_unusable_package_returns_the_input_and_logs(self):
        self.use_fake_opencc_package(broken=True)
        self.assertEqual(tr.convert_with_opencc('软件', 's2twp'), '软件')
        self.assertEqual(len(self.console), 1)
        self.assertTrue(self.console[0].startswith(
            "opencc_config is 's2twp' but neither the opencc binary nor the opencc Python "
            'package is usable ('))
        self.assertTrue(self.console[0].endswith('); leaving the transcription unconverted.'))

    def test_missing_package_returns_the_input(self):
        with mock.patch.object(tr.shutil, 'which', lambda name: None), \
                mock.patch.dict(sys.modules, {'opencc': None}):
            self.assertEqual(tr.convert_with_opencc('软件', 's2twp'), '软件')
        self.assertEqual(len(self.console), 1)


class ConvertKeepingSpec(Base):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.use_fake_opencc_package(self.calls)

    def test_kept_words_survive_in_either_script(self):
        out = tr.convert_keeping('参数和文件与软件，參數', 's2twp', '參數, 文件')
        self.assertEqual(out, '參數和文件與軟體，參數')

    def test_without_keep_it_is_a_plain_conversion(self):
        self.assertEqual(tr.convert_keeping('参数与文件', 's2twp', None), '引數與檔案')
        self.assertEqual(tr.convert_keeping('参数与文件', 's2twp', ' , '), '引數與檔案')

    def test_the_simplified_form_is_looked_up_with_t2s_once(self):
        tr.convert_keeping('参数', 's2twp', '參數')
        tr.convert_keeping('参数', 's2twp', '參數')
        self.assertEqual([c for c in self.calls if c[0] == 't2s'], [('t2s', '參數')])

    def test_a_longer_kept_word_is_shielded_before_a_shorter_one_inside_it(self):
        # shielding '參' first would leave '与' exposed and converted to '與'
        self.assertEqual(tr.convert_keeping('參与', 's2twp', '參, 參与'), '參与')

    def test_private_use_placeholder_in_the_text_is_taken_for_a_kept_word(self):
        # [QUIRK] U+E000.. already in the transcription come back as kept words
        self.assertEqual(tr.convert_keeping('', 's2twp', '文件'), '文件')


# --------------------------------------------------------------------------------------------
# Replacements DSL (full grammar: docs/replacements-dsl.md and the shared case file)
# --------------------------------------------------------------------------------------------

class ReplacementsSpec(Base):
    def test_shared_case_file(self):
        with open(os.path.join(REPO, 'tests', 'replacements_dsl_cases.json'),
                  encoding='utf-8') as f:
            cases = json.load(f)
        self.assertGreater(len(cases), 30)
        for case in cases:
            with self.subTest(case=case['name']):
                self.assertEqual(tr.apply_replacements(case['input'], case['spec']),
                                 case['expected'])

    def test_parse_returns_rules_and_problems(self):
        rules, problems = tr.parse_replacement_rules(
            ' Darker => Docker ,nonsense, =>x, ~ cloud code =>Claude Code, ~收按=>提案')
        self.assertEqual(rules, [('Darker', 'Docker', False),
                                 ('cloud code', 'Claude Code', True)])
        self.assertEqual(problems, [('nonsense', 'malformed'), ('=>x', 'malformed'),
                                    ('~收按=>提案', 'loose_non_ascii')])
        self.assertEqual(tr.parse_replacement_rules(None), ([], []))
        self.assertEqual(tr.parse_replacement_rules(''), ([], []))

    def test_only_the_first_arrow_splits(self):
        self.assertEqual(tr.parse_replacement_rules('a=>b=>c')[0], [('a', 'b=>c', False)])

    def test_rules_chain_in_order_and_right_side_is_literal(self):
        self.assertEqual(tr.apply_replacements('Foo', r'Foo=>Bar, Bar=>\1\g<0>'), r'\1\g<0>')

    def test_substitutions_and_problems_are_logged(self):
        out = tr.apply_replacements('Darker Darker 收按', 'Darker=>Docker, bad, ~收=>x, 收按=>提案')
        self.assertEqual(out, 'Docker Docker 提案')
        self.assertEqual(self.console, [
            "ignoring malformed replacement 'bad'",
            "ignoring invalid loose replacement '~收=>x': '~' needs an ASCII pattern",
            "replaced 'Darker' -> 'Docker' x2",
            "replaced '收按' -> '提案' x1",
        ])

    def test_empty_spec_returns_text_untouched_and_silent(self):
        self.assertEqual(tr.apply_replacements(' a ', None), ' a ')
        self.assertEqual(tr.apply_replacements(' a ', ''), ' a ')
        self.assertEqual(self.console, [])


# --------------------------------------------------------------------------------------------
# Punctuation and spacing passes
# --------------------------------------------------------------------------------------------

class TextPassesSpec(unittest.TestCase):
    def test_collapse_punctuation(self):
        c = tr.collapse_punctuation
        self.assertEqual(c('好，，好'), '好，好')
        self.assertEqual(c('好：！'), '好！')                 # mixed run keeps the last
        self.assertEqual(c('a,,;b!?'), 'a;b?')
        self.assertEqual(c('等等……。'), '等等……。')          # ellipses are not collapsible
        self.assertEqual(c('wait...'), 'wait...')
        self.assertEqual(c('好， ，好'), '好， ，好')          # a space breaks the run
        self.assertEqual(c('、、。。'), '。')

    def test_collapse_also_drops_unmatched_close_parens(self):
        self.assertEqual(tr.collapse_punctuation('（a））'), '（a）')

    def test_drop_unmatched_close_paren(self):
        d = tr.drop_unmatched_close_paren
        self.assertEqual(d('（a（b））'), '（a（b））')
        self.assertEqual(d('a）b（c'), 'ab（c')
        self.assertEqual(d('（a））），'), '（a），')
        self.assertEqual(d('(a))'), '(a))')                   # ASCII parens untouched

    def test_exclamation_to_period(self):
        self.assertEqual(tr.exclamation_to_period('好！Yes!'), '好。Yes.')

    def test_cjk_latin_spacing(self):
        s = tr.cjk_latin_spacing
        self.assertEqual(s('固定式IP位址'), '固定式 IP 位址')
        self.assertEqual(s('第3輪'), '第 3 輪')
        self.assertEqual(s('，IP'), '，IP')
        self.assertEqual(s('IP ， 好'), 'IP，好')
        self.assertEqual(s('IP   。'), 'IP。')
        self.assertEqual(s('中 文'), '中 文')                 # existing space kept
        self.assertEqual(s('㐀a豈b'), '㐀 a 豈 b')            # extension A and compatibility
        self.assertEqual(s('漢_x'), '漢_x')                  # underscore is not Latin here
        self.assertEqual(s('カタカナA'), 'カタカナA')          # kana is not Han


# --------------------------------------------------------------------------------------------
# post_process_transcription: pipeline order
# --------------------------------------------------------------------------------------------

class PostProcessSpec(Base):
    def setUp(self):
        super().setUp()
        self.pp.update(opencc_config='off', opencc_keep=None, replacements=None,
                       exclamation_to_period=False, collapse_punctuation=False,
                       cjk_latin_spacing=False, remove_trailing_period=False,
                       add_trailing_space=False, remove_capitalization=False)

    def pp_(self, text, **opts):
        self.pp.update(opts)
        return tr.post_process_transcription(text)

    def test_all_off_strips_and_drops_replacement_characters(self):
        self.assertEqual(self.pp_('  a�b�  '), 'ab')

    def test_defaults_add_a_trailing_space(self):
        self.cm.config = self.cm.load_default_config()
        self.assertEqual(tr.post_process_transcription(' Hello. '), 'Hello. ')

    def test_opencc_runs_before_replacements(self):
        self.use_fake_opencc_package()
        self.assertEqual(self.pp_('软件', opencc_config='s2twp', replacements='軟體=>software'),
                         'software')

    def test_opencc_keep_is_honoured(self):
        self.use_fake_opencc_package()
        self.assertEqual(self.pp_('文件与参数', opencc_config='s2twp', opencc_keep='文件'),
                         '文件與引數')

    def test_opencc_off_none_or_missing_means_no_conversion(self):
        self.use_fake_opencc_package()
        self.assertEqual(self.pp_('软件', opencc_config='off'), '软件')
        self.assertEqual(self.pp_('软件', opencc_config=None), '软件')
        del self.pp['opencc_config']
        self.assertEqual(tr.post_process_transcription('软件'), '软件')

    def test_replacements_run_before_exclamation_to_period(self):
        self.assertEqual(self.pp_('wow', replacements='wow=>好！', exclamation_to_period=True),
                         '好。')

    def test_exclamation_runs_before_collapse(self):
        self.assertEqual(self.pp_('好！。', exclamation_to_period=True,
                                  collapse_punctuation=True), '好。')
        # [QUIRK] '.' is not collapsible, so ASCII '!!' survives as '..'
        self.assertEqual(self.pp_('Wow!!', exclamation_to_period=True,
                                  collapse_punctuation=True), 'Wow..')

    def test_collapse_runs_before_spacing(self):
        # [QUIRK] spacing removal can create a run that collapse has already passed over
        self.assertEqual(self.pp_('好， ，好', collapse_punctuation=True, cjk_latin_spacing=True),
                         '好，，好')

    def test_spacing_runs_after_replacements(self):
        self.assertEqual(self.pp_('用k8s', replacements='k8s=>Kubernetes',
                                  cjk_latin_spacing=True), '用 Kubernetes')

    def test_trailing_period_is_removed_after_replacements_and_only_one_ascii_dot(self):
        self.assertEqual(self.pp_('a end', replacements='end=>.', remove_trailing_period=True),
                         'a ')
        self.assertEqual(self.pp_('Hi..', remove_trailing_period=True), 'Hi.')
        self.assertEqual(self.pp_('好。', remove_trailing_period=True), '好。')

    def test_trailing_space_comes_after_period_removal(self):
        self.assertEqual(self.pp_('Hi.', remove_trailing_period=True, add_trailing_space=True),
                         'Hi ')

    def test_lowercase_is_last(self):
        self.assertEqual(self.pp_('x', replacements='x=>ABC', remove_capitalization=True,
                                  add_trailing_space=True), 'abc ')

    def test_strip_happens_only_at_the_start(self):
        self.assertEqual(self.pp_('a x', replacements='x=>', add_trailing_space=True), 'a  ')

    def test_missing_trailing_period_key_raises(self):
        del self.pp['remove_trailing_period']
        with self.assertRaises(KeyError):
            tr.post_process_transcription('a')


# --------------------------------------------------------------------------------------------
# Local backends
# --------------------------------------------------------------------------------------------

class LocalBackendSpec(Base):
    def test_backend_default_and_configured(self):
        self.assertEqual(tr.local_backend(), 'ctranslate2')
        self.mo['local']['backend'] = None
        self.assertEqual(tr.local_backend(), 'ctranslate2')
        self.mo['local']['backend'] = 'whispercpp'
        self.assertEqual(tr.local_backend(), 'whispercpp')

    def test_create_whispercpp_server(self):
        rec = {}
        self.mo['local']['backend'] = 'whispercpp'
        # rc.5 item 22: the model is resolved first; no model, no server (tests/test_no_model.py)
        self.mo['whispercpp']['model_path'] = os.path.join(REPO, 'LICENSE')
        with install_whispercpp(fake_whispercpp_module(rec)):
            model = tr.create_local_model()
        self.assertEqual(rec['parse'], [self.mo])
        opts, log = rec['backend'][0]
        self.assertEqual(opts['language'], self.mo['common']['language'])
        self.assertIs(log, ConfigManager.console_print)
        self.assertEqual(model.opts, opts)
        self.assertEqual(self.console, ['Starting whisper.cpp server...'])

    def create_ct2(self, fail_first=False, cuda_devices=0, **local):
        rec = {}
        self.mo['local'].update(local)
        with mock.patch.dict(sys.modules,
                             {'faster_whisper': fake_faster_whisper(rec, fail_first)}), \
                mock.patch.object(tr, '_cuda_device_count', return_value=cuda_devices):
            tr.create_local_model()
        return rec['init']

    def test_create_faster_whisper_by_name(self):
        init = self.create_ct2(model='small', device='cuda', compute_type='float16',
                               model_path=None)
        self.assertEqual(init, [(('small',), {'device': 'cuda', 'compute_type': 'float16'})])
        self.assertEqual(self.console, ['Creating local model...',
                                        'Local model: device=cuda compute_type=float16',
                                        'Local model created.'])

    # #51 (maintainer, 2026-12-10): int8 no longer forces the CPU (legacy upstream logic that
    # made a CUDA user's int8 about 30 times slower); on CUDA plain int8 is int8_float16.
    def test_int8_on_cuda_runs_on_the_card_as_int8_float16(self):
        init = self.create_ct2(model='small', device='cuda', compute_type='int8',
                               model_path=None)
        self.assertEqual(init, [(('small',), {'device': 'cuda',
                                              'compute_type': 'int8_float16'})])
        self.assertIn('Local model: device=cuda compute_type=int8_float16 '
                      '(configured: compute_type=int8)', self.console)
        self.assertNotIn('Using int8 quantization, forcing CPU usage.', self.console)

    def test_int8_with_auto_and_a_visible_card_is_int8_float16(self):
        init = self.create_ct2(model='small', device='auto', compute_type='int8',
                               model_path=None, cuda_devices=1)
        self.assertEqual(init, [(('small',), {'device': 'auto',
                                              'compute_type': 'int8_float16'})])
        self.assertIn('Local model: device=cuda compute_type=int8_float16 '
                      '(configured: device=auto compute_type=int8)', self.console)

    def test_int8_on_the_cpu_stays_int8(self):
        for device, cards in (('cpu', 1), ('auto', 0)):
            with self.subTest(device=device):
                self.console.clear()
                init = self.create_ct2(model='small', device=device, compute_type='int8',
                                       model_path=None, cuda_devices=cards)
                self.assertEqual(init[-1], (('small',), {'device': device,
                                                         'compute_type': 'int8'}))
                self.assertIn('device=cpu compute_type=int8', ' '.join(self.console))

    def test_other_compute_types_pass_through_unchanged(self):
        for compute_type in ('default', 'float16', 'int8_float16', 'float32', 'bfloat16',
                             'int8_bfloat16', 'int8_float32', 'int16', 'auto'):
            with self.subTest(compute_type=compute_type):
                init = self.create_ct2(model='small', device='cuda', compute_type=compute_type,
                                       model_path=None)
                self.assertEqual(init[-1][1]['compute_type'], compute_type)

    def test_the_log_line_reports_what_the_engine_really_runs_with(self):
        # CTranslate2 converts a type the device cannot run; the engine's own answer is logged
        rec = {}
        module = fake_faster_whisper(rec)
        built = module.WhisperModel

        class Engine(built):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.model = SimpleNamespace(device='cpu', compute_type='int8_float32')

        module.WhisperModel = Engine
        self.mo['local'].update(model='small', device='cpu', compute_type='int8_float16',
                                model_path=None)
        with mock.patch.dict(sys.modules, {'faster_whisper': module}), \
                mock.patch.object(tr, '_cuda_device_count', return_value=0):
            tr.create_local_model()
        self.assertIn('Local model: device=cpu compute_type=int8_float32 '
                      '(configured: compute_type=int8_float16)', self.console)

    def test_model_path_wins_and_disables_download(self):
        init = self.create_ct2(model='small', device='auto', compute_type='default',
                               model_path='/models/breeze')
        self.assertEqual(init, [(('/models/breeze',), {'device': 'auto',
                                                        'compute_type': 'default',
                                                        'download_root': None})])
        self.assertIn('Loading model from: /models/breeze', self.console)

    def test_failure_falls_back_to_cpu(self):
        init = self.create_ct2(fail_first=True, model='small', device='cuda',
                               compute_type='float16', model_path=None)
        self.assertEqual(init[1], (('small',), {'device': 'cpu', 'compute_type': 'float16',
                                                 'download_root': None}))
        self.assertIn('Error initializing WhisperModel: CUDA not available', self.console)
        self.assertIn('Falling back to CPU.', self.console)

    def test_failure_with_model_path_falls_back_to_the_path(self):
        init = self.create_ct2(fail_first=True, model='small', device='cuda',
                               compute_type='float16', model_path='/m')
        self.assertEqual(init[1][0], ('/m',))

    def test_transcribe_with_faster_whisper(self):
        rec = {}
        self.cm.config['recording_options']['normalise_audio'] = False     # #83: off = as recorded
        fw = fake_faster_whisper(rec)
        self.mo['common'].update(language='zh', initial_prompt='提示', hotwords='Kafka',
                                 temperature=0.4)
        self.mo['local'].update(condition_on_previous_text=False, vad_filter=True,
                                without_timestamps=None)
        out = tr.transcribe_local(AUDIO, fw.WhisperModel())
        self.assertEqual(out, ' 你好，世界')
        kw = rec['transcribe'][0]
        audio = kw.pop('audio')
        self.assertEqual(kw, {'language': 'zh', 'initial_prompt': '提示', 'hotwords': 'Kafka',
                              'condition_on_previous_text': False,
                              'temperature': (0.4, 0.6, 0.8, 1.0), 'vad_filter': True,
                              'without_timestamps': False})
        self.assertEqual(audio.dtype, np.float32)
        np.testing.assert_allclose(audio, AUDIO.astype(np.float32) / 32768.0)

    def test_transcribe_creates_a_model_when_none_is_given(self):
        rec = {}
        # _cuda_device_count is faked as in create_ct2: with the device left on 'auto' it would
        # import the real ctranslate2, which imports torch where torch is installed, and
        # patch.dict(sys.modules) drops that half-registered import on exit; the next import of
        # torch in the same process then dies with "already has a docstring" (#166)
        with mock.patch.dict(sys.modules, {'faster_whisper': fake_faster_whisper(rec)}), \
                mock.patch.object(tr, '_cuda_device_count', return_value=0):
            self.assertEqual(tr.transcribe_local(AUDIO), ' 你好，世界')
        self.assertEqual(len(rec['init']), 1)

    def test_transcribe_with_whispercpp(self):
        rec = {}
        self.cm.config['recording_options']['normalise_audio'] = False     # #83: off = as recorded
        self.mo['local']['backend'] = 'whispercpp'
        self.mo['whispercpp']['model_path'] = os.path.join(REPO, 'LICENSE')   # item 22: must exist
        module = fake_whispercpp_module(rec)
        with install_whispercpp(module):
            backend = module.WhisperCppBackend(module.parse_options(self.mo))
            self.assertEqual(tr.transcribe_local(AUDIO, backend), ' cpp text')
            self.assertNotIn('update', rec)
            self.assertIs(rec['transcribe'][0][0], AUDIO)
            self.assertEqual(rec['transcribe'][0][1], 16000)
            self.mo['common']['hotwords'] = 'Kubernetes'
            tr.transcribe_local(AUDIO, backend)
            self.assertEqual(rec['update'], [{'language': self.mo['common']['language'], 'use_gpu': True,
                                              'hotwords': 'Kubernetes'}])


# --------------------------------------------------------------------------------------------
# API backend
# --------------------------------------------------------------------------------------------

class ApiSpec(Base):
    def call(self, base_url, env_key='dummy-key-for-tests', **common):
        self.mo['api'].update(model='whisper-1', base_url=base_url)
        self.mo['common'].update(language='zh', initial_prompt='提示', temperature=0.6,
                                 hotwords=None)
        self.mo['common'].update(common)
        record = {}
        env = {'OPENAI_API_KEY': env_key} if env_key is not None else {}
        with mock.patch.object(tr, 'OpenAI', FakeOpenAI(record)), \
                mock.patch.dict(os.environ, env):
            if env_key is None:
                os.environ.pop('OPENAI_API_KEY', None)
            out = tr.transcribe_api(AUDIO)
        self.assertEqual(out, 'api text')
        return record

    def test_client_settings(self):
        rec = self.call('https://api.openai.com/v1')
        self.assertEqual(rec['client'], {'api_key': 'dummy-key-for-tests',
                                         'base_url': 'https://api.openai.com/v1',
                                         # #357 (was 15.0 for everything): 2 s to connect
                                         'timeout': httpx.Timeout(15.0, connect=2.0),
                                         'max_retries': 3})

    def test_an_empty_or_null_url_goes_to_openais_address_and_a_custom_one_is_unchanged(self):
        # #86: null is the default; an emptied field and an old file's '' mean the same
        for empty in (None, ''):
            self.assertEqual(self.call(empty)['client']['base_url'], 'https://api.openai.com/v1')
            self.assertIsNone(self.call(empty)['request']['extra_body'])
        self.assertEqual(self.call('http://10.0.0.5:8000/v1')['client']['base_url'],
                         'http://10.0.0.5:8000/v1')

    def test_empty_url_falls_back_to_openai_and_without_a_key_that_is_an_error(self):
        # #129 (was: the client got api_key=None and the SDK raised its own text): OpenAI with no
        # key is ApiKeyMissing before any client exists; with a key the empty url is OpenAI's
        for env_key in ('', None):
            with self.assertRaises(tr.ApiKeyMissing):
                self.call('', env_key=env_key)
        rec = self.call('', env_key='sk-env')
        self.assertEqual(rec['client']['api_key'], 'sk-env')
        self.assertEqual(rec['client']['base_url'], 'https://api.openai.com/v1')

    def test_a_server_of_ones_own_without_a_key_gets_the_placeholder(self):
        # #129: nothing from the environment or the store; not api.openai.com
        for env_key in ('', None):
            rec = self.call('http://10.0.0.5:8000/v1', env_key=env_key)
            self.assertEqual(rec['client']['api_key'], tr.NO_KEY_PLACEHOLDER)
            self.assertEqual(rec['client']['base_url'], 'http://10.0.0.5:8000/v1')

    def test_without_an_environment_key_the_client_gets_the_stored_key_of_that_server(self):
        # #48: the key lives in the credential store, one per server origin
        with mock.patch.object(tr.credentials, 'effective_key',
                               return_value=('sk-stored', 'file')) as effective:
            rec = self.call('https://whisper.example.com/v1', env_key=None)
        self.assertEqual(rec['client']['api_key'], 'sk-stored')
        effective.assert_called_once_with('https://whisper.example.com/v1')

    def test_an_empty_base_url_asks_the_store_for_the_openai_key(self):
        with mock.patch.object(tr.credentials, 'effective_key',
                               return_value=(None, None)) as effective:
            with self.assertRaises(tr.ApiKeyMissing):     # #129: nothing stored, so no request
                self.call('', env_key=None)
        effective.assert_called_once_with('https://api.openai.com/v1')

    def test_a_real_environment_variable_still_wins_over_the_store_for_openai(self):
        with mock.patch.object(tr.credentials, 'get', return_value='sk-stored'):
            rec = self.call('https://api.openai.com/v1', env_key='sk-from-env')
        self.assertEqual(rec['client']['api_key'], 'sk-from-env')

    def test_the_environment_variable_is_not_the_key_of_another_server(self):
        # #132: the store's key of that server, whatever the environment holds
        stored = ('sk-stored', tr.credentials.Backend('file', None))
        with mock.patch.object(tr.credentials, '_get', return_value=stored):
            rec = self.call('https://whisper.example.com/v1', env_key='sk-from-env')
        self.assertEqual(rec['client']['api_key'], 'sk-stored')

    def test_request_to_openai_has_no_extra_fields(self):
        rec = self.call('https://api.openai.com/v1', hotwords='Kafka')
        req = rec['request']
        self.assertEqual({k: v for k, v in req.items() if k != 'file'}, {
            'model': 'whisper-1', 'language': 'zh', 'prompt': '提示', 'temperature': 0.6,
            'extra_body': None})

    def test_empty_base_url_has_no_extra_fields(self):
        self.assertIsNone(self.call('')['request']['extra_body'])

    def test_audio_is_uploaded_as_16k_wav(self):
        self.cm.config['recording_options']['normalise_audio'] = False     # #83: off = as recorded
        name, data, mime = self.call('https://api.openai.com/v1')['file']
        self.assertEqual((name, mime), ('audio.wav', 'audio/wav'))
        self.assertEqual(data[:4], b'RIFF')
        decoded, rate = sf.read(io.BytesIO(data), dtype='int16')
        self.assertEqual(rate, 16000)
        self.assertTrue((decoded == AUDIO).all())

    def test_self_hosted_server_gets_the_extension_fields(self):
        self.mo['local'].update(vad_filter=True, condition_on_previous_text=False)
        rec = self.call('http://10.0.0.5:8000/v1', hotwords='Kafka, Docker')
        self.assertEqual(rec['request']['extra_body'], {
            'vad_filter': 'true', 'condition_on_previous_text': 'false',
            'temperature_fallback': '0.6,0.8,1.0', 'hotwords': 'Kafka, Docker'})
        self.assertEqual(rec['request']['temperature'], 0.6)

    def test_self_hosted_server_gets_a_traceparent_and_openai_does_not(self):
        # #47: a W3C trace context for the server's traces; never sent to OpenAI
        header = self.call('http://10.0.0.5:8000/v1')['request']['extra_headers']['traceparent']
        self.assertRegex(header, r'^00-[0-9a-f]{32}-[0-9a-f]{16}-01$')
        self.assertNotIn('extra_headers', self.call('https://api.openai.com/v1')['request'])

    def test_extension_without_hotwords(self):
        self.mo['local'].update(vad_filter=False, condition_on_previous_text=True)
        rec = self.call('http://localhost:9000/v1', hotwords='', temperature=0.0)
        self.assertEqual(rec['request']['extra_body'], {
            'vad_filter': 'false', 'condition_on_previous_text': 'true',
            'temperature_fallback': '0.0,0.2,0.4,0.6,0.8,1.0'})

    def test_openai_detection_is_by_the_parsed_host_and_https(self):
        # #132 (was a case-sensitive substring test): the key of the environment goes where this
        # says OpenAI, so a look-alike is a server of one's own and the host's case does not matter
        self.assertIsNotNone(self.call('http://proxy.local/api.openai.com/v1')
                             ['request']['extra_body'])
        self.assertIsNotNone(self.call('http://api.openai.com/v1')['request']['extra_body'])
        self.assertIsNone(self.call('https://API.OPENAI.COM/v1')['request']['extra_body'])


# --------------------------------------------------------------------------------------------
# Recordings folder, saving and the index
# --------------------------------------------------------------------------------------------

class FrozenNow:
    """Replacement for the module's `datetime` name: now() returns fixed instants in turn."""

    def __init__(self, *instants):
        self.instants = list(instants)

    def now(self):
        return self.instants.pop(0)


class RecordingsSpec(Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, 'rec', 'sub')
        env = mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.dir})
        env.start()
        self.addCleanup(env.stop)

    def test_recordings_dir_resolution(self):
        self.addCleanup(app_paths.configure)
        self.assertEqual(tr.recordings_dir(), self.dir)
        os.environ.pop('WHISPER_RECORDINGS_DIR')
        app_paths.configure(recordings_dir='/cfg/rec')
        self.assertEqual(tr.recordings_dir(), '/cfg/rec')
        app_paths.configure()
        self.assertEqual(tr.recordings_dir(), app_paths.default_recordings_dir())

    def save(self, keep, when=real_datetime.datetime(2026, 12, 6, 13, 4, 5, 123456)):
        with mock.patch.object(tr, 'datetime', FrozenNow(when)):
            return tr.save_recording(AUDIO, keep)

    def test_save_writes_a_16k_wav_named_by_time(self):
        name = self.save(3)
        self.assertEqual(name, '20261206-130405-123.wav')
        info = sf.info(os.path.join(self.dir, name))
        self.assertEqual((info.samplerate, info.channels, info.subtype), (16000, 1, 'PCM_16'))
        data, _ = sf.read(os.path.join(self.dir, name), dtype='int16')
        self.assertTrue((data == AUDIO).all())

    def touch(self, *names):
        os.makedirs(self.dir, exist_ok=True)
        for n in names:
            with open(os.path.join(self.dir, n), 'wb'):
                pass

    def test_prune_keeps_the_newest_by_name(self):
        self.touch('20260101-000000-000.wav', '20260102-000000-000.wav', 'notes.txt',
                   'OLD.WAV', 'index.tsv')
        self.save(2)
        # only lower-case *.wav files count; everything else is left alone
        self.assertEqual(sorted(os.listdir(self.dir)), [
            '20260102-000000-000.wav', '20261206-130405-123.wav', 'OLD.WAV', 'index.tsv',
            'notes.txt'])

    def test_prune_can_delete_the_new_recording(self):
        # [QUIRK] pruning sorts every *.wav by name; a later-sorting name outlives the new one
        self.touch('zz-user.wav')
        name = self.save(1)
        self.assertEqual(os.listdir(self.dir), ['zz-user.wav'])
        self.assertEqual(name, '20261206-130405-123.wav')

    def test_log_recording_appends_one_line(self):
        os.makedirs(self.dir)
        tr.log_recording('a.wav', 1.234, 'x\ty\nz')
        tr.log_recording('b.wav', 0.5, '中文\r')
        with open(os.path.join(self.dir, 'index.tsv'), 'rb') as f:
            data = f.read()
        self.assertEqual(data.decode('utf-8'),
                         'a.wav\t1.23\tx y z\nb.wav\t0.50\t中文\r\n')


class TranscribeSpec(Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.calls = []
        self.pp.update(add_trailing_space=False)
        patches = [
            mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.dir}),
            mock.patch.object(tr, 'transcribe_api', self.fake('api')),
            mock.patch.object(tr, 'transcribe_local', self.fake('local')),
            mock.patch.object(tr, 'time', SimpleNamespace(monotonic=iter([10.0, 12.5]).__next__)),
            mock.patch.object(tr, 'datetime', FrozenNow(
                real_datetime.datetime(2026, 12, 6, 1, 2, 3, 4000))),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        write_before_returning(self)        # #247: a thread of its own writes the recording

    def fake(self, which):
        def f(*args):
            self.calls.append((which, args))
            return '  raw text！� '
        return f

    def test_none_audio_returns_empty_without_reading_config(self):
        with mock.patch.object(ConfigManager, '_instance', None):
            self.assertEqual(tr.transcribe(None, 'M'), '')
        self.assertEqual(self.calls, [])

    def test_local_dispatch_and_post_processing_without_saving(self):
        self.pp.update(exclamation_to_period=True)
        self.assertEqual(tr.transcribe(AUDIO, 'MODEL'), 'raw text。')
        self.assertEqual(len(self.calls), 1)
        which, args = self.calls[0]
        self.assertEqual(which, 'local')
        self.assertIs(args[0], AUDIO)
        self.assertEqual(args[1], 'MODEL')
        self.assertEqual(os.listdir(self.dir), [])

    def test_api_dispatch(self):
        self.mo['use_api'] = True
        tr.transcribe(AUDIO, 'MODEL')
        self.assertEqual(self.calls[0][0], 'api')
        self.assertEqual(len(self.calls[0][1]), 1)

    def test_saving_and_index_line(self):
        self.cm.config['misc']['save_recordings'] = 5
        result = tr.transcribe(AUDIO)
        self.assertEqual(result, 'raw text！')
        self.assertEqual(sorted(os.listdir(self.dir)),
                         ['20261206-010203-004.wav', 'index.tsv'])
        with open(os.path.join(self.dir, 'index.tsv'), encoding='utf-8') as f:
            self.assertEqual(f.read(), '20261206-010203-004.wav\t2.50\traw text！\n')

    def test_save_failure_is_logged_and_transcription_goes_on(self):
        self.cm.config['misc']['save_recordings'] = 1
        with mock.patch.object(tr, 'save_recording', side_effect=OSError('disk full')):
            self.assertEqual(tr.transcribe(AUDIO), 'raw text！')
        self.assertIn('could not save the recording (disk full); transcribing anyway.',
                      self.console)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'index.tsv')))

    def test_any_other_error_while_saving_does_not_cost_the_text_either(self):
        # until #247 it propagated, and the dictation was lost with the recording
        self.cm.config['misc']['save_recordings'] = 1
        with mock.patch.object(tr, 'save_recording', side_effect=ValueError('bad audio')):
            self.assertEqual(tr.transcribe(AUDIO), 'raw text！')
        self.assertIn('could not save the recording (bad audio); transcribing anyway.', self.console)
        self.assertEqual(os.listdir(self.dir), [])

    def test_index_failure_is_logged_and_result_returned(self):
        self.cm.config['misc']['save_recordings'] = 1
        os.makedirs(os.path.join(self.dir, 'index.tsv'))     # opening it fails with OSError
        self.assertEqual(tr.transcribe(AUDIO), 'raw text！')
        self.assertEqual(len([m for m in self.console
                              if m.startswith('could not update recordings/index.tsv (')]), 1)

    def test_transcription_errors_propagate(self):
        def boom(*args):
            raise RuntimeError('server down')
        with mock.patch.object(tr, 'transcribe_local', boom):
            with self.assertRaises(RuntimeError):
                tr.transcribe(AUDIO)


if __name__ == '__main__':
    unittest.main()
