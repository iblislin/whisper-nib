# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 wave D, the model side (docs/rc4-waveD-ledger.md): explicit field titles, the fixed
16 kHz sample rate, platform / capability applicability with an injected Environment, the
recordings and log folder settings, and the load-time hotkey conflict that warns.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_config_rc4d.py
"""
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

import config_models  # noqa: E402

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
        self.assertEqual(schema['model_options']['use_api']['title'], 'Use API')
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
        self.assertEqual(got['model_options.whispercpp.use_gpu'], 'Use GPU')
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
        import transcription
        self.load({'recording_options': {'sample_rate': 44100}})
        with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.tmp}):
            name = transcription.save_recording(np.zeros(1600, dtype=np.int16), 3)
        self.assertEqual(sf.info(os.path.join(self.tmp, name)).samplerate, 16000)

    def test_no_reader_takes_the_rate_from_the_config(self):
        # the readers (recording, saving, the API upload, whisper.cpp) use SAMPLE_RATE
        hits = []
        for rel in ('src/result_thread.py', 'src/transcription.py'):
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


class R1DescriptionsInOurOwnWords(unittest.TestCase):
    """Item 13: the descriptions were upstream's config_schema.yaml text (GPL-3.0) verbatim;
    they are rewritten so config_models.py can carry the Apache-2.0 header
    (docs/provenance.md)."""

    def upstream(self):
        import yaml
        with open(os.path.join(REPO, 'tests', 'fixtures', 'config_schema_rc3.yaml'),
                  encoding='utf-8') as f:
            schema = yaml.safe_load(f)
        out = {}

        def walk(node, trail):
            for key, value in node.items():
                if isinstance(value, dict) and 'value' in value:
                    out['.'.join(trail + (key,))] = value.get('description', '')
                elif isinstance(value, dict):
                    walk(value, trail + (key,))
        walk(schema, ())
        return out

    def test_every_setting_has_a_description(self):
        self.assertEqual([p for p, info in fields() if not (info.description or '').strip()], [])

    def test_no_description_reuses_an_upstream_sentence(self):
        upstream = self.upstream()
        self.assertEqual(len(upstream), 50, 'control: the rc.3 descriptions were read')

        def sentences(text):
            return {s.strip() for s in re.split(r'(?<=[.!?])\s+', text or '') if len(s.strip()) > 25}
        theirs = set().union(*(sentences(t) for t in upstream.values()))
        self.assertGreater(len(theirs), 40, 'control: sentences were split')
        reused = [(p, s) for p, info in fields() for s in sentences(info.description) if s in theirs]
        self.assertEqual(reused, [])

    def test_the_file_carries_the_apache_header(self):
        with open(os.path.join(REPO, 'src', 'config_models.py'), encoding='utf-8') as f:
            head = f.read().split('\n')[:2]
        self.assertEqual(head, ['# Copyright 2026 Iblis Lin <iblis@apache.org>',
                                '# SPDX-License-Identifier: Apache-2.0'])


if __name__ == '__main__':
    unittest.main()
