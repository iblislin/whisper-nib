# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 wave D, the model side (docs/rc4-waveD-ledger.md): explicit field titles, the fixed
16 kHz sample rate, platform / capability applicability with an injected Environment, the
recordings and log folder settings, and the load-time hotkey conflict that warns.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_config_rc4d.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation

from whisperwriter import config_models  # noqa: E402

# Acronyms and names with a fixed spelling: a title word that matches one of these
# case-insensitively must be spelled exactly so ('Use api' -> 'Use API').
CANONICAL = {'api': 'API', 'url': 'URL', 'gpu': 'GPU', 'cpu': 'CPU', 'vad': 'VAD',
             'opencc': 'OpenCC', 'cjk': 'CJK', 'nst': 'NST', 'ms': 'ms', 'hz': 'Hz'}


def fields():
    """(dotted path, FieldInfo) of every setting."""
    for keys in config_models.setting_paths():
        model, name = config_models.section_of(keys)
        yield '.'.join(keys), model.model_fields[name]


class T1ExplicitTitles(unittest.TestCase):
    def test_every_setting_has_an_explicit_title(self):
        got = dict(fields())
        self.assertGreater(len(got), 40, 'control: the settings were walked')
        missing = [p for p, info in got.items() if not info.title]
        self.assertEqual(missing, [])

    def test_the_schema_entry_carries_the_title(self):
        schema = config_models.ui_schema()
        # 0.2.1 #59 (user 2026-12-08): the 「本機模型｜API」 switch is titled like the status
        # page's row
        self.assertEqual(schema['model_options']['use_api']['title'], 'Recognition')
        self.assertEqual(schema['model_options']['whispercpp']['flash_attn']['title'],
                         'Flash attention')


class T2AcronymsInTitles(unittest.TestCase):
    def test_acronyms_are_spelled_canonically(self):
        wrong = []
        for path, info in fields():
            for word in re.findall(r'[A-Za-z]+', info.title or ''):
                canonical = CANONICAL.get(word.lower())
                if canonical and word != canonical:
                    wrong.append((path, info.title))
        self.assertEqual(wrong, [])

    def test_the_check_catches_a_lowercase_acronym(self):
        # control: the same rule on a title written the old way fails
        title = 'Use api'
        words = [w for w in re.findall(r'[A-Za-z]+', title)
                 if CANONICAL.get(w.lower()) and w != CANONICAL[w.lower()]]
        self.assertEqual(words, ['api'])

    def test_the_named_titles(self):
        got = {p: info.title for p, info in fields()}
        self.assertEqual(got['model_options.api.base_url'], 'Base URL')
        self.assertEqual(got['model_options.api.api_key'], 'API key')
        self.assertEqual(got['model_options.whispercpp.device'], 'Device')
        self.assertEqual(got['model_options.local.vad_filter'], 'VAD filter')
        self.assertEqual(got['model_options.whispercpp.vad_model_path'], 'VAD model path')
        self.assertEqual(got['post_processing.opencc_config'], 'OpenCC config')
        self.assertEqual(got['post_processing.opencc_keep'], 'OpenCC keep')
        self.assertEqual(got['post_processing.cjk_latin_spacing'], 'CJK–Latin spacing')
        self.assertEqual(got['model_options.whispercpp.suppress_nst'], 'Suppress NST')
        self.assertEqual(got['model_options.whispercpp.flash_attn'], 'Flash attention')


class T4HotwordsDescription(unittest.TestCase):
    def test_says_that_only_openai_ignores_them_in_api_mode(self):
        model, name = config_models.section_of(('model_options', 'common', 'hotwords'))
        text = model.model_fields[name].description
        self.assertIn('api.openai.com', text)
        self.assertNotIn('Ignored when use_api is true', text)


from test_config_models import FacadeCase  # noqa: E402


class S2SampleRateStillLoads(FacadeCase):
    def test_a_stored_sample_rate_loads_and_round_trips_unchanged(self):
        cm = self.load({'recording_options': {'sample_rate': 44100}})
        self.assertEqual(cm.get_problems(), [])
        self.assertEqual(cm.get_config_value('recording_options', 'sample_rate'), 44100)
        out = os.path.join(self.tmp, 'out.yaml')
        self.ConfigManager.save_config(out)
        import yaml
        with open(out, encoding='utf-8') as f:
            self.assertEqual(yaml.safe_load(f)['recording_options']['sample_rate'], 44100)


class S3AlwaysSixteenKilohertz(FacadeCase):
    def test_the_constant(self):
        self.assertEqual(config_models.SAMPLE_RATE, 16000)

    def test_a_saved_recording_is_16k_whatever_the_file_says(self):
        import numpy as np
        import soundfile as sf
        from unittest import mock
        from whisperwriter import transcription
        self.load({'recording_options': {'sample_rate': 44100}})
        with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.tmp}):
            name = transcription.save_recording(np.zeros(1600, dtype=np.int16), 3)
        self.assertEqual(sf.info(os.path.join(self.tmp, name)).samplerate, 16000)

    def test_no_reader_takes_the_rate_from_the_config(self):
        # the readers (recording, saving, the API upload, whisper.cpp) use SAMPLE_RATE
        hits = []
        for rel in ('src/whisperwriter/result_thread.py', 'src/whisperwriter/transcription.py'):
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                text = f.read()
            self.assertIn('SAMPLE_RATE', text, f'control: {rel} uses the constant')
            hits += [rel for line in text.split('\n') if "get('sample_rate')" in line]
        self.assertEqual(hits, [])


class S4LoggedOnce(FacadeCase):
    def run_load(self, data):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.load(data)
        return [line for line in out.getvalue().split('\n') if 'sample_rate' in line]

    def test_a_different_rate_is_logged_once(self):
        lines = self.run_load({'recording_options': {'sample_rate': 44100}})
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('44100', lines[0])
        self.assertIn('16000', lines[0])

    def test_16000_or_absent_logs_nothing(self):
        self.assertEqual(self.run_load({'recording_options': {'sample_rate': 16000}}), [])
        self.assertEqual(self.run_load({'misc': {'save_recordings': 1}}), [])


LINUX = config_models.Environment('linux', frozenset({'ctranslate2', 'ydotool', 'dotool'}))
WINDOWS_MSI = config_models.Environment('win32', frozenset({'updater'})) \
    if hasattr(config_models, 'Environment') else None
WINDOWS_SOURCE = config_models.Environment('win32', frozenset({'ctranslate2'})) \
    if hasattr(config_models, 'Environment') else None


class P1PlatformHides(unittest.TestCase):
    def test_input_backend_is_hidden_on_windows_and_shown_on_linux(self):
        keys = ('recording_options', 'input_backend')
        defaults = config_models.Config().model_dump()
        on_windows = config_models.applicability(keys, defaults, WINDOWS_MSI)
        self.assertEqual((on_windows.applies, on_windows.hidden), (False, True))
        on_linux = config_models.applicability(keys, defaults, LINUX)
        self.assertEqual(on_linux, config_models.Applicability(True, False, ''))

    def test_windows_only_settings_are_hidden_on_linux(self):
        defaults = config_models.Config().model_dump()
        for keys in (('correction_popup', 'hotkey'), ('updates', 'auto_check'),
                     ('updates', 'channel')):
            self.assertTrue(config_models.applicability(keys, defaults, LINUX).hidden, keys)
            self.assertTrue(config_models.applicability(keys, defaults, WINDOWS_MSI).applies, keys)

    def test_a_setting_without_platform_rules_is_unaffected(self):
        defaults = config_models.Config().model_dump()
        keys = ('misc', 'save_recordings')
        self.assertEqual(config_models.applicability(keys, defaults, LINUX),
                         config_models.applicability(keys, defaults, WINDOWS_MSI))


class P2RequiresGreys(unittest.TestCase):
    def test_the_updater_settings_are_grey_on_windows_from_source(self):
        defaults = config_models.Config().model_dump()
        verdict = config_models.applicability(('updates', 'channel'), defaults, WINDOWS_SOURCE)
        self.assertEqual((verdict.applies, verdict.hidden), (False, False))
        self.assertIn('MSI', verdict.reason)


class P5P6OptionAvailability(unittest.TestCase):
    def test_typing_tools_of_linux_are_not_offered_on_windows(self):
        keys = ('post_processing', 'input_method')
        got = config_models.option_availability(keys, WINDOWS_MSI)
        self.assertEqual(got['ydotool'].hidden, True)
        self.assertEqual(got['dotool'].hidden, True)
        self.assertEqual(got['clipboard'], config_models.Applicability(True, False, ''))

    def test_a_missing_tool_greys_its_option(self):
        keys = ('post_processing', 'input_method')
        linux_without = config_models.Environment('linux', frozenset({'dotool'}))
        got = config_models.option_availability(keys, linux_without)
        self.assertEqual((got['ydotool'].applies, got['ydotool'].hidden), (False, False))
        self.assertIn('ydotool', got['ydotool'].reason)
        self.assertTrue(got['dotool'].applies)

    def test_ctranslate2_option_greys_without_ctranslate2(self):
        got = config_models.option_availability(('model_options', 'local', 'backend'), WINDOWS_MSI)
        self.assertFalse(got['ctranslate2'].applies)
        self.assertFalse(got['ctranslate2'].hidden)
        self.assertTrue(got['whispercpp'].applies)


class P7KnownNames(unittest.TestCase):
    def test_every_platform_and_capability_name_is_known(self):
        seen = 0
        for path, info in fields():
            meta = info.json_schema_extra or {}
            for name in meta.get('platforms', []):
                self.assertIn(name, config_models.PLATFORMS, path)
                seen += 1
            for name in meta.get('requires', []):
                self.assertIn(name, config_models.CAPABILITIES, path)
                seen += 1
            for option, names in meta.get('option_platforms', {}).items():
                self.assertIn(option, config_models._options(info.annotation), path)
                self.assertTrue(set(names) <= set(config_models.PLATFORMS), path)
                seen += 1
            for option, names in meta.get('option_requires', {}).items():
                self.assertIn(option, config_models._options(info.annotation), path)
                self.assertTrue(set(names) <= set(config_models.CAPABILITIES), path)
                seen += 1
        self.assertGreaterEqual(seen, 10, 'control: the metadata was found')

    def test_the_current_environment(self):
        env = config_models.current_environment()
        self.assertEqual(env.platform, sys.platform)
        self.assertTrue(env.capabilities <= set(config_models.CAPABILITIES))


class P8FindingsUseTheEnvironment(unittest.TestCase):
    def test_a_bad_value_of_another_platforms_setting_is_a_warning(self):
        config = config_models.Config().model_dump()
        config['correction_popup']['hotkey'] = 'q'      # no modifier: invalid
        self.assertEqual(config_models.problems(config, LINUX), [])
        self.assertEqual([p for p, _m in config_models.warnings(config, LINUX)],
                         ['correction_popup.hotkey'])
        self.assertEqual([p for p, _m in config_models.problems(config, WINDOWS_MSI)],
                         ['correction_popup.hotkey'])


class F1FolderSettings(FacadeCase):
    def test_the_two_folders_default_to_null(self):
        misc = config_models.Config().model_dump()['misc']
        self.assertIsNone(misc['recordings_dir'])
        self.assertIsNone(misc['log_dir'])
        entry = config_models.ui_schema()['misc']['recordings_dir']
        self.assertEqual(entry['path'], 'directory')

    def test_an_old_config_without_them_loads_and_a_new_value_round_trips(self):
        cm = self.load({'misc': {'save_recordings': 2}})
        self.assertEqual(cm.get_problems(), [])
        self.assertIsNone(cm.get_config_value('misc', 'recordings_dir'))
        cm = self.load({'misc': {'recordings_dir': '/data/rec', 'log_dir': None}})
        out = os.path.join(self.tmp, 'out.yaml')
        self.ConfigManager.save_config(out)
        import yaml
        with open(out, encoding='utf-8') as f:
            self.assertEqual(yaml.safe_load(f)['misc']['recordings_dir'], '/data/rec')


class F8HandEditedFolderIsChecked(FacadeCase):
    def test_a_folder_that_cannot_be_used_is_a_warning_and_kept(self):
        import contextlib
        import io
        not_a_folder = self.write('x', name='plain-file')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cm = self.load({'misc': {'recordings_dir': not_a_folder}})
        lines = [l for l in out.getvalue().split('\n') if 'misc.recordings_dir' in l]
        self.assertEqual(len(lines), 1, out.getvalue())
        self.assertIn('不是資料夾', lines[0])
        self.assertEqual(cm.get_config_value('misc', 'recordings_dir'), not_a_folder)

    def test_a_usable_folder_says_nothing(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.load({'misc': {'recordings_dir': self.tmp, 'log_dir': os.path.join(self.tmp, 'new')}})
        self.assertNotIn('misc.', out.getvalue())


class F2Precedence(unittest.TestCase):
    def test_recordings_env_beats_config_beats_default(self):
        from whisperwriter import app_paths
        env = {'WHISPER_RECORDINGS_DIR': '/env/rec', 'APPDATA': '/appdata'}
        self.assertEqual(app_paths.recordings_dir('/cfg/rec', env, frozen=True), '/env/rec')
        self.assertEqual(app_paths.recordings_dir_source('/cfg/rec', env), 'env')
        env.pop('WHISPER_RECORDINGS_DIR')
        self.assertEqual(app_paths.recordings_dir('/cfg/rec', env, frozen=True), '/cfg/rec')
        self.assertEqual(app_paths.recordings_dir_source('/cfg/rec', env), 'config')
        self.assertEqual(app_paths.recordings_dir(None, env, frozen=True),
                         os.path.join('/appdata', 'WhisperNib', 'recordings'))   # fresh machine (#44)
        self.assertEqual(app_paths.recordings_dir_source(None, env), 'default')

    def test_development_default_is_the_repo_recordings_folder(self):
        from whisperwriter import app_paths
        self.assertEqual(app_paths.recordings_dir(None, {}, frozen=False),
                         os.path.join(REPO, 'recordings'))

    def test_log_folder_config_beats_default(self):
        from whisperwriter import app_paths
        env = {'APPDATA': '/appdata'}
        self.assertEqual(app_paths.log_dir(env, configured='/cfg/logs'), '/cfg/logs')
        self.assertEqual(app_paths.log_dir(env), os.path.join('/appdata', 'WhisperNib', 'logs'))

    def test_configure_sets_what_the_argumentless_calls_return(self):
        from whisperwriter import app_paths
        self.addCleanup(app_paths.configure)
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('WHISPER_RECORDINGS_DIR', None)
            app_paths.configure(recordings_dir='/cfg/rec', log_dir='/cfg/logs')
            self.assertEqual(app_paths.recordings_dir(), '/cfg/rec')
            self.assertEqual(app_paths.log_dir(), '/cfg/logs')
            app_paths.configure()
            self.assertEqual(app_paths.log_dir(), app_paths.default_log_dir())


class F6ReadersUseTheResolver(unittest.TestCase):
    def test_transcription_and_the_popup_follow_the_configured_folder(self):
        from whisperwriter import app_paths
        from whisperwriter import transcription
        from whisperwriter.ui import correction_popup as cp
        from unittest import mock
        self.addCleanup(app_paths.configure)
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('WHISPER_RECORDINGS_DIR', None)
            app_paths.configure(recordings_dir='/cfg/rec')
            self.assertEqual(transcription.recordings_dir(), '/cfg/rec')
            self.assertEqual(cp.recordings_dir(), '/cfg/rec')
            os.environ['WHISPER_RECORDINGS_DIR'] = '/env/rec'
            self.assertEqual(transcription.recordings_dir(), '/env/rec')
            self.assertEqual(cp.recordings_dir(), '/env/rec')


class F7FrozenDoesNotPresetTheVariable(unittest.TestCase):
    def test_prepare_frozen_environment_leaves_the_variable_unset(self):
        import tempfile
        from whisperwriter import app_paths
        from unittest import mock
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, app_paths.DEFAULT_CONFIG_FILE), 'w') as f:
            f.write('misc: {}\n')
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        with mock.patch.object(app_paths, 'is_frozen', return_value=True), \
                mock.patch.object(app_paths, 'bundle_dir', return_value=tmp), \
                mock.patch.dict(os.environ, {'APPDATA': tmp}, clear=False):
            os.environ.pop('WHISPER_RECORDINGS_DIR', None)
            paths = app_paths.prepare_frozen_environment()
            self.assertIsNotNone(paths)                  # control: it ran as frozen
            # Never assertNotIn(…, os.environ): its failure message prints the whole
            # environment, secrets included (it did once while this test was red).
            self.assertFalse('WHISPER_RECORDINGS_DIR' in os.environ,
                             'WHISPER_RECORDINGS_DIR was set by prepare_frozen_environment')


class H1HotkeyConflictAtLoadWarns(FacadeCase):
    def setUp(self):
        super().setUp()
        from unittest import mock
        # judged on Windows, where the popup hotkey applies
        p = mock.patch.object(config_models, 'current_environment', return_value=WINDOWS_MSI)
        p.start()
        self.addCleanup(p.stop)

    def test_the_users_values_are_kept_and_a_warning_printed(self):
        import contextlib
        import io
        out = io.StringIO()
        clash = {'recording_options': {'activation_key': 'f13, meta+q'},
                 'correction_popup': {'hotkey': 'win+q'}}
        with contextlib.redirect_stdout(out):
            cm = self.load(clash)
        self.assertEqual(cm.get_config_value('recording_options', 'activation_key'),
                         ['f13', 'meta+q'])
        self.assertEqual(cm.get_config_value('correction_popup', 'hotkey'), 'win+q')
        self.assertEqual(cm.get_problems(), [])
        self.assertEqual(sorted(p for p, _m in cm.get_warnings()),
                         ['correction_popup.hotkey', 'recording_options.activation_key'])
        self.assertNotIn('using the default', out.getvalue())
        self.assertIn('Configuration warning', out.getvalue())

    def test_an_invalid_value_is_still_replaced(self):
        # control: a value invalid on its own is still an error with the default used
        cm = self.load({'recording_options': {'activation_key': 'ctrl+banana'}})
        self.assertEqual([p for p, _m in cm.get_problems()], ['recording_options.activation_key'])
        self.assertEqual(cm.get_config_value('recording_options', 'activation_key'),
                         ['ctrl+shift+space'])


class R1DescriptionsInOurOwnWords(unittest.TestCase):
    """Item 13: the descriptions were upstream's config_schema.yaml text (GPL-3.0) verbatim;
    they are rewritten so config_models.py can carry the Apache-2.0 header
    (docs/provenance.md)."""

    def digests(self):
        """SHA-256 digests of the normalised upstream sentences: a digest names a sentence
        without storing it, so no upstream text is kept in the repository."""
        with open(os.path.join(REPO, 'tests', 'fixtures', 'upstream_sentence_digests.txt'),
                  encoding='utf-8') as f:
            return {line.strip() for line in f if line.strip() and not line.startswith('#')}

    @staticmethod
    def reused(descriptions, digests):
        """[(path, sentence)] of every sentence over 25 characters whose normalised form
        (whitespace collapsed, casefolded) has a digest in `digests`."""
        import hashlib

        def sentences(text):
            return [s.strip() for s in re.split(r'(?<=[.!?])\s+', text or '') if len(s.strip()) > 25]

        def digest(sentence):
            return hashlib.sha256(' '.join(sentence.split()).casefold().encode('utf-8')).hexdigest()
        return [(p, s) for p, text in descriptions for s in sentences(text) if digest(s) in digests]

    def test_every_setting_has_a_description(self):
        self.assertEqual([p for p, info in fields() if not (info.description or '').strip()], [])

    def test_no_description_reuses_an_upstream_sentence(self):
        digests = self.digests()
        self.assertEqual(len(digests), 104, 'control: the upstream digests were read')
        descriptions = [(p, info.description) for p, info in fields()]
        self.assertGreater(len(descriptions), 40, 'control: the descriptions were walked')
        self.assertEqual(self.reused(descriptions, digests), [])

    def test_the_check_catches_a_reused_sentence(self):
        # control, both sides: a sentence whose digest is listed is found (also when re-spaced
        # or re-cased), one whose digest is not listed is not
        import hashlib
        sentence = 'This sentence is only used to prove the matcher works.'
        digests = {hashlib.sha256(' '.join(sentence.split()).casefold().encode('utf-8')).hexdigest()}
        self.assertEqual(self.reused([('a.b', 'Intro. ' + sentence)], digests), [('a.b', sentence)])
        self.assertEqual(self.reused([('a.b', 'THIS  sentence is only used to\nprove the matcher works.')],
                                     digests)[0][0], 'a.b')
        self.assertEqual(self.reused([('a.b', 'A wholly different sentence, long enough to count.')],
                                     digests), [])

    def test_the_file_carries_the_apache_header(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'config_models.py'), encoding='utf-8') as f:
            head = f.read().split('\n')[:2]
        self.assertEqual(head, ['# Copyright 2026 Iblis Lin <iblis@apache.org>',
                                '# SPDX-License-Identifier: Apache-2.0'])


if __name__ == '__main__':
    unittest.main()
