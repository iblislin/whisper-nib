# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #46: `recordings/decode.jsonl` (what each saved recording was decoded with) and
`recordings/prompts.jsonl` (the long hotwords / initial_prompt texts, stored once by sha256).

The real transcribe() runs; only the decoders are fake (a model object for faster-whisper, a
fake whispercpp_backend module, a fake OpenAI client). Temporary recordings folders only.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_decode_log
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
import time
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from recording_support import write_before_returning  # noqa: E402
from whisperwriter import decode_log  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(16000, dtype=np.int16)
HOTWORDS = ['Kafka', '甲骨文', 'WhisperWriter']
HOTWORDS_TEXT = ', '.join(HOTWORDS)
PROMPT = '以下是繁體中文的口述，內容與軟體開發有關。'


class FakeModel:
    """The faster-whisper model: records what it was asked to decode."""

    def __init__(self):
        self.calls = []

    def transcribe(self, **kwargs):
        self.calls.append(kwargs)
        return iter([SimpleNamespace(text=' 你好')]), SimpleNamespace(language='zh')


def fake_whispercpp_module(model_path):
    module = types.ModuleType('whispercpp_backend')

    def parse_options(model_options):
        common = model_options['common']
        return {'model_path': model_path, 'language': common.get('language') or 'auto',
                'temperature': float(common.get('temperature') or 0.0),
                'hotwords': ', '.join(common.get('hotwords') or []), 'vad': False, 'use_gpu': True,
                # as whispercpp_backend.parse_options: it chooses the request's max_context
                'condition_on_previous_text':
                    model_options['local'].get('condition_on_previous_text', True) is not False}

    class Backend:
        def __init__(self, opts):
            self.opts = opts

        def update_options(self, opts):
            self.opts = opts

        def transcribe(self, audio, rate):
            return ' cpp 文字'

    module.parse_options = parse_options
    module.Backend = Backend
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


class FakeOpenAI:
    def __init__(self, **kwargs):
        self.audio = SimpleNamespace(transcriptions=SimpleNamespace(
            create=self.create, with_raw_response=SimpleNamespace(create=self.create_raw)))

    def create(self, **kwargs):
        return SimpleNamespace(text='api text')

    def create_raw(self, **kwargs):       # a self-hosted server's reply is read with its headers
        reply = self.create(**kwargs)
        return SimpleNamespace(headers={'server-timing': 'queue;dur=100, decode;dur=900'},
                               parse=lambda: reply)


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['save_recordings'] = 50
        cm.active_profile = 'fast'
        self.cm = cm
        self.mo = cm.config['model_options']
        self.mo['common'].update(language='zh', initial_prompt=PROMPT, hotwords=list(HOTWORDS),
                                 temperature=0.0)
        self.mo['local'].update(backend='ctranslate2', model_path='/models/r32',
                                condition_on_previous_text=False, vad_filter=True)
        for patcher in (mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.tmp}),
                        mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(transcription, '_say'),
                        mock.patch.object(transcription, '_APP_VERSION', ['0.2.1-test'])):
            patcher.start()
            self.addCleanup(patcher.stop)
        write_before_returning(self)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def jsonl(self, name):
        try:
            with open(self.path(name), encoding='utf-8') as f:
                return [json.loads(line) for line in f.read().split('\n') if line]
        except FileNotFoundError:
            return []

    def dictate(self, model=None, **kwargs):
        time.sleep(0.003)       # saved names are millisecond timestamps
        return transcription.transcribe(AUDIO, model or FakeModel(), **kwargs)

    def prompt_text(self, sha):
        texts = [row['text'] for row in self.jsonl('prompts.jsonl') if row['sha'] == sha]
        self.assertEqual(len(texts), 1, f'{sha} must be stored exactly once')
        return texts[0]


class RowPerRecording(Env):
    def test_one_saved_recording_gets_exactly_one_row_with_the_expected_keys(self):
        model = FakeModel()
        self.dictate(model)
        wavs = [f for f in os.listdir(self.tmp) if f.endswith('.wav')]
        self.assertEqual(len(wavs), 1, 'control: one wav was saved')
        rows = self.jsonl('decode.jsonl')
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(set(row), {
            'v', 'wav', 'backend', 'model', 'language', 'temperature',
            'condition_on_previous_text', 'vad', 'previous_context', 'previous_context_chars',
            'initial_prompt_sha', 'hotwords_sha', 'profile', 'app_version',
            'previous_text_budget_tokens'})     # #51, ctranslate2 only
        self.assertEqual(row['wav'], wavs[0])
        self.assertEqual(
            (row['v'], row['backend'], row['model'], row['language'],
             row['condition_on_previous_text'], row['vad'], row['profile'],
             row['app_version']),
            (1, 'ctranslate2', '/models/r32', 'zh', False, True, 'fast', '0.2.1-test'))
        # the effective ladder, as faster-whisper was given it
        self.assertEqual(row['temperature'], list(model.calls[0]['temperature']))
        self.assertEqual((row['previous_context'], row['previous_context_chars']), (False, 0))

    def test_index_tsv_is_untouched_three_columns(self):
        self.dictate()
        with open(self.path('index.tsv'), encoding='utf-8') as f:
            self.assertEqual(len(f.read().rstrip('\n').split('\t')), 3)

    def test_the_hash_maps_back_to_the_full_text(self):
        self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual(self.prompt_text(row['initial_prompt_sha']), PROMPT)
        self.assertEqual(self.prompt_text(row['hotwords_sha']), HOTWORDS_TEXT)
        self.assertEqual(len(row['hotwords_sha']), decode_log.SHA_SHORT)

    def test_the_recorded_texts_are_what_the_decoder_received(self):
        model = FakeModel()
        self.dictate(model)
        row = self.jsonl('decode.jsonl')[0]
        call = model.calls[0]
        self.assertEqual(self.prompt_text(row['initial_prompt_sha']), call['initial_prompt'])
        self.assertEqual(self.prompt_text(row['hotwords_sha']), call['hotwords'])

    def test_identical_hotwords_are_stored_once(self):
        self.dictate()
        self.dictate()
        rows = self.jsonl('decode.jsonl')
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['hotwords_sha'], rows[1]['hotwords_sha'])
        texts = [r['text'] for r in self.jsonl('prompts.jsonl')]
        self.assertEqual(sorted(texts), sorted([PROMPT, HOTWORDS_TEXT]))

    def test_changed_hotwords_are_stored_as_a_second_text(self):
        self.dictate()
        self.mo['common']['hotwords'] = ['Kafka']
        self.dictate()
        rows = self.jsonl('decode.jsonl')
        self.assertNotEqual(rows[0]['hotwords_sha'], rows[1]['hotwords_sha'])
        self.assertEqual(self.prompt_text(rows[1]['hotwords_sha']), 'Kafka')
        self.assertEqual(rows[0]['initial_prompt_sha'], rows[1]['initial_prompt_sha'])

    def test_no_hotwords_and_no_prompt_are_null_not_the_hash_of_nothing(self):
        self.mo['common'].update(hotwords=[], initial_prompt='')
        self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        self.assertIsNone(row['hotwords_sha'])
        self.assertIsNone(row['initial_prompt_sha'])
        self.assertEqual(self.jsonl('prompts.jsonl'), [])

    def test_a_prefix_collision_lengthens_the_hash(self):
        import hashlib

        def same_prefix(text):      # every text starts with the same 16 digits
            return 'ab' * 8 + hashlib.sha256(text.encode()).hexdigest()[:48]

        with mock.patch.object(decode_log, '_sha', side_effect=same_prefix):
            self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        shas = [row['initial_prompt_sha'], row['hotwords_sha']]
        self.assertEqual(sorted(len(sha) for sha in shas), [decode_log.SHA_SHORT, 64])
        self.assertEqual(self.prompt_text(row['initial_prompt_sha']), PROMPT)
        self.assertEqual(self.prompt_text(row['hotwords_sha']), HOTWORDS_TEXT)


class NothingSaved(Env):
    def test_save_recordings_zero_writes_nothing(self):
        self.cm.config['misc']['save_recordings'] = 0
        self.dictate()
        self.assertEqual(os.listdir(self.tmp), [])

    def test_a_failed_save_writes_no_row(self):
        with mock.patch.object(transcription, 'save_recording', side_effect=OSError('full')):
            self.dictate()
        self.assertFalse(os.path.exists(self.path('decode.jsonl')))

    def test_the_wav_pruned_at_once_by_a_small_cap_leaves_no_row(self):
        open(self.path('zz-user.wav'), 'wb').close()       # sorts after the new name
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()
        self.assertEqual(self.jsonl('decode.jsonl'), [])


class Rotation(Env):
    def seed(self, name, hotwords):
        open(self.path(name), 'wb').close()
        decode_log.record(self.tmp, name, {'backend': 'ctranslate2'}, PROMPT, hotwords)

    def test_the_cap_deleting_a_wav_removes_its_row_and_only_its_row(self):
        self.seed('20260101-000000-000.wav', 'old hotwords')
        self.seed('20260102-000000-000.wav', 'old hotwords')
        self.cm.config['misc']['save_recordings'] = 2
        self.dictate()
        rows = self.jsonl('decode.jsonl')
        self.assertEqual([r['wav'] for r in rows][0], '20260102-000000-000.wav')
        self.assertEqual(len(rows), 2)
        wavs = sorted(f for f in os.listdir(self.tmp) if f.endswith('.wav'))
        self.assertEqual(sorted(r['wav'] for r in rows), wavs)

    def test_prompt_texts_no_row_refers_to_any_more_are_dropped(self):
        self.seed('20260101-000000-000.wav', 'only the old row uses this')
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()
        texts = {r['text'] for r in self.jsonl('prompts.jsonl')}
        self.assertNotIn('only the old row uses this', texts)
        self.assertEqual(texts, {PROMPT, HOTWORDS_TEXT})

    def test_a_text_a_remaining_row_still_uses_is_kept(self):
        self.seed('20260101-000000-000.wav', HOTWORDS_TEXT)
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual(self.prompt_text(row['hotwords_sha']), HOTWORDS_TEXT)

    def test_a_labelled_wav_that_survives_under_labeled_keeps_its_row(self):
        self.seed('20260101-000000-000.wav', 'labelled hotwords')
        os.makedirs(self.path('labeled'))
        os.link(self.path('20260101-000000-000.wav'),
                self.path('labeled', '20260101-000000-000.wav'))
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()
        self.assertIn('20260101-000000-000.wav', [r['wav'] for r in self.jsonl('decode.jsonl')])
        self.assertIn('labelled hotwords', [r['text'] for r in self.jsonl('prompts.jsonl')])

    def test_keep_all_never_prunes_rows(self):
        self.seed('20260101-000000-000.wav', 'x')
        self.cm.config['misc']['save_recordings'] = -1
        self.dictate()
        self.assertEqual(len(self.jsonl('decode.jsonl')), 2)

    def test_pruning_without_a_decode_file_creates_nothing(self):
        open(self.path('20260101-000000-000.wav'), 'wb').close()
        self.cm.config['misc']['save_recordings'] = 1
        with mock.patch.object(transcription, 'log_decode'):
            self.dictate()
        self.assertFalse(os.path.exists(self.path('decode.jsonl')))
        self.assertFalse(os.path.exists(self.path('prompts.jsonl')))

    def test_lines_that_are_not_json_survive_a_rewrite(self):
        self.seed('20260101-000000-000.wav', 'x')
        with open(self.path('decode.jsonl'), 'a', encoding='utf-8') as f:
            f.write('not json\n')
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()
        with open(self.path('decode.jsonl'), encoding='utf-8') as f:
            self.assertIn('not json\n', f.read())

    def test_no_temporary_file_is_left_behind(self):
        self.seed('20260101-000000-000.wav', 'x')
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()
        self.assertEqual([f for f in os.listdir(self.tmp) if f.endswith('.tmp')], [])


class Backends(Env):
    def test_whispercpp_records_its_one_prompt_as_hotwords(self):
        self.mo['local']['backend'] = 'whispercpp'
        self.mo['whispercpp']['model_path'] = os.path.join(REPO, 'LICENSE')
        module = fake_whispercpp_module('/models/ggml-r32.bin')
        with install_whispercpp(module):
            backend = module.Backend(module.parse_options(self.mo))
            self.dictate(backend)
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual((row['backend'], row['model'], row['language']),
                         ('whispercpp', '/models/ggml-r32.bin', 'zh'))
        self.assertIsNone(row['initial_prompt_sha'])        # whisper.cpp never gets one
        self.assertIs(row['condition_on_previous_text'], False)     # the setting, as decoded
        self.assertEqual(self.prompt_text(row['hotwords_sha']), HOTWORDS_TEXT)
        self.assertEqual(row['temperature'], 0.0)

    def test_whispercpp_records_condition_on_previous_text_on(self):
        # it chooses whisper.cpp's max_context (224 on, the prompt only off), so it is recorded
        self.mo['local'].update(backend='whispercpp', condition_on_previous_text=True)
        self.mo['whispercpp']['model_path'] = os.path.join(REPO, 'LICENSE')
        module = fake_whispercpp_module('/models/ggml-r32.bin')
        with install_whispercpp(module):
            backend = module.Backend(module.parse_options(self.mo))
            self.dictate(backend)
        self.assertIs(self.jsonl('decode.jsonl')[0]['condition_on_previous_text'], True)

    def test_api_records_the_model_and_the_prompt(self):
        self.cm.config['model_options']['use_api'] = True
        self.mo['api'].update(model='whisper-1', base_url='')
        with mock.patch.object(transcription, 'OpenAI', FakeOpenAI), \
                mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test'}):     # OpenAI needs one (#129)
            self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual((row['backend'], row['model']), ('api', 'whisper-1'))
        self.assertEqual(self.prompt_text(row['initial_prompt_sha']), PROMPT)
        self.assertIsNone(row['hotwords_sha'])               # OpenAI itself gets none
        self.assertIsNone(row['condition_on_previous_text'])

    def test_a_self_hosted_api_server_gets_the_hotwords_and_the_switches(self):
        self.cm.config['model_options']['use_api'] = True
        self.mo['api'].update(model='large', base_url='http://127.0.0.1:8080/v1')
        with mock.patch.object(transcription, 'OpenAI', FakeOpenAI):
            self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual(self.prompt_text(row['hotwords_sha']), HOTWORDS_TEXT)
        self.assertIs(row['condition_on_previous_text'], False)
        self.assertIs(row['vad'], True)

    def test_a_self_hosted_api_row_names_the_trace_and_where_the_time_went(self):
        # #47: so a slow dictation can be looked up in the server's traces
        self.cm.config['model_options']['use_api'] = True
        self.mo['api'].update(model='large', base_url='http://127.0.0.1:8080/v1')
        with mock.patch.object(transcription, 'OpenAI', FakeOpenAI):
            self.dictate()
        row = self.jsonl('decode.jsonl')[0]
        self.assertRegex(row['trace_id'], r'^[0-9a-f]{32}$')
        self.assertEqual((row['queue_s'], row['decode_s']), (0.1, 0.9))
        self.assertGreaterEqual(row['network_s'], 0.0)
        self.assertGreaterEqual(row['total_s'], 0.0)

    def test_openai_and_local_rows_have_no_trace(self):
        self.cm.config['model_options']['use_api'] = True
        self.mo['api'].update(model='whisper-1', base_url='')
        with mock.patch.object(transcription, 'OpenAI', FakeOpenAI), \
                mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test'}):     # OpenAI needs one (#129)
            self.dictate()
        self.cm.config['model_options']['use_api'] = False
        self.dictate()                      # the local engine
        rows = self.jsonl('decode.jsonl')
        self.assertEqual([row['backend'] for row in rows], ['api', 'ctranslate2'])
        for row in rows:
            self.assertNotIn('trace_id', row)


class PreviousContext(Env):
    def test_a_context_that_was_passed_is_recorded_with_its_length(self):
        model = FakeModel()
        self.dictate(model, context='前一段的文字')
        row = self.jsonl('decode.jsonl')[0]
        self.assertTrue(row['previous_context'])
        self.assertEqual(row['previous_context_chars'], len('前一段的文字'))
        # the prompt hash is the configured prompt; the context is not baked into it
        self.assertEqual(self.prompt_text(row['initial_prompt_sha']), PROMPT)
        self.assertTrue(model.calls[0]['initial_prompt'].endswith('前一段的文字'))

    def test_only_the_tail_the_model_actually_got_is_counted(self):
        self.dictate(context='x' * (transcription.CONTEXT_MAX_CHARS + 50))
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual(row['previous_context_chars'], transcription.CONTEXT_MAX_CHARS)

    def test_the_continuous_recorders_first_segment_has_no_context(self):
        self.dictate(context=None)
        row = self.jsonl('decode.jsonl')[0]
        self.assertEqual((row['previous_context'], row['previous_context_chars']), (False, 0))


class Robustness(Env):
    def test_a_failing_decode_write_does_not_lose_the_text_or_the_index_row(self):
        real_open = open

        def refuse(path, *args, **kwargs):
            if str(path).endswith('decode.jsonl'):
                raise OSError('disk full')
            return real_open(path, *args, **kwargs)

        with mock.patch('builtins.open', refuse):
            text = self.dictate()
        self.assertEqual(text.strip(), '你好')
        with open(self.path('index.tsv'), encoding='utf-8') as f:
            self.assertEqual(len(f.read().splitlines()), 1)

    def test_an_engine_error_writes_no_row_and_the_next_dictation_does_not_inherit_its_note(self):
        broken = FakeModel()
        broken.transcribe = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            self.dictate(broken)
        self.assertEqual(self.jsonl('decode.jsonl'), [])
        with mock.patch.object(transcription, 'transcribe_local', return_value='x'):
            self.dictate()      # an engine that notes nothing: no row rather than a stale one
        self.assertEqual(self.jsonl('decode.jsonl'), [])

    def test_the_files_have_the_mode_of_the_other_recordings_files(self):
        self.dictate()
        self.mo['common']['hotwords'] = ['x']
        self.cm.config['misc']['save_recordings'] = 1
        self.dictate()        # rewrites both files through the temporary file
        mode = lambda name: os.stat(self.path(name)).st_mode & 0o777  # noqa: E731
        self.assertEqual(mode('decode.jsonl'), mode('index.tsv'))
        self.assertEqual(mode('prompts.jsonl'), mode('index.tsv'))

    def test_the_profile_is_recorded_empty_as_null(self):
        self.cm.active_profile = ''
        self.dictate()
        self.assertIsNone(self.jsonl('decode.jsonl')[0]['profile'])


class ProfileName(unittest.TestCase):
    def test_apply_profile_remembers_its_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'profiles'))
            with open(os.path.join(tmp, 'profiles', 'fast.yaml'), 'w') as f:
                f.write('misc:\n  print_to_terminal: true\n')
            cm = ConfigManager()
            cm.schema = cm.load_config_schema()
            cm.config = cm.load_default_config()
            self.assertEqual(cm.active_profile, '')
            old = os.getcwd()
            os.chdir(tmp)
            try:
                with mock.patch('builtins.print'):
                    cm.apply_profile('fast')
                    self.assertEqual(cm.active_profile, 'fast')
                    cm.apply_profile('missing')
                    self.assertEqual(cm.active_profile, 'fast')   # a missing profile changes nothing
            finally:
                os.chdir(old)


if __name__ == '__main__':
    unittest.main()
