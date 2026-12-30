# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.7 item 1 through the loader and the saver (utils.ConfigManager): an existing file loads with
no change in any effective value; the version is written on save and a copy `config.yaml.v<N>.bak`
is kept before an upgrade rewrites the file; a file NEWER than the program is loaded but never
overwritten; the questions of an upgrade are asked once and never again. Every test works on
temp copies, never on the user's real src/config.yaml.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_config_schema_version
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import app_paths  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib import config_transfer  # noqa: E402
from whispernib import config_upgrade  # noqa: E402
from whispernib import utils  # noqa: E402
from whispernib.config_upgrade import Option, Question  # noqa: E402
from whispernib.utils import ConfigManager, ConfigReadOnlyError  # noqa: E402

FIXTURES = os.path.join(REPO, 'tests', 'fixtures')
SOURCES = {
    'template_zh_tw': os.path.join(REPO, 'config.zh-TW.yaml'),
    'template_zh_tw_windows': os.path.join(REPO, 'config.zh-TW.windows.yaml'),
    'rc4_shape': os.path.join(FIXTURES, 'config_rc4_shape.yaml'),
    'rc5_shape': os.path.join(FIXTURES, 'config_rc5_shape.yaml'),
}


# Settings added after tests/fixtures/config_effective_before_rc7.json was generated: each has to
# load as its default from these files (none of them stores it), then it is taken out to compare
# the rest with the golden file.
ADDED_AFTER_THE_GOLDEN_FILE = {'misc.status_position': 'top',      # rc.8 item 4
                               'misc.playful_status_text': True,   # 0.2.2 #70
                               'misc.status_opacity': 80,          # 0.2.2 #10
                               'misc.status_size': 100,            # #487
                               'post_processing.fullwidth_comma': True,   # postproc, 2026-12-10
                               'post_processing.numerals_to_digits': True,   # #5, 2026-12-18
                               'post_processing.paste_key_hold_ms': 50,      # #184, 2026-12-20
                               'post_processing.exact_replace': False,       # #85, 2026-12-23
                               'misc.streaming_partials': False,   # #66 M0, 2026-12-11
                               'misc.whisper_stream_preview': True,    # #71; on by default: #235
                               'model_options.whispercpp.stream_precision': 'q8_0',   # #208
                               'misc.transcript_font': 'label',    # #89
                               'misc.transcript_typing_ms': 20,    # 2026-12-14
                               'misc.transcript_box_width': 100,   # #254
                               'misc.status_place': {'x': 0.5, 'y': 0.0},    # #254
                               'misc.status_style': 'bar',         # #255, and its parts
                               'misc.status_style_custom': False,
                               'misc.status_waveform': 'time',
                               'misc.status_ripples': True,
                               'misc.status_ripple_waves': 0,
                               'misc.status_ripples_follow_voice': False,
                               'recording_options.max_duration': 300000,   # 0.2.1 #60
                               'recording_options.normalise_audio': True,   # #83
                               'misc.recording_quality': 'original',   # #247, 2026-12-23
                               'misc.capture_max_hours': 4,             # #376, 2026-12-25
                               'misc.capture_live_text': False,         # #218, 2026-12-30
                               'misc.input_method_words': False,        # #439, 2026-12-26
                               'misc.bopomofo_direct': False,           # #439, 2026-12-29
                               'misc.transcripts_low_priority': True}   # #79

# Issue #43: the two templates' vocabulary was made neutral after the golden file was generated.
# The last one is another value for new installations since 0.5.0-rc.4.
# For the templates these four values must load exactly as the file states them (checked
# separately); every other value is still compared with the golden file.
NEUTRALISED_IN_TEMPLATES = (('model_options', 'common', 'hotwords'),
                            ('model_options', 'common', 'initial_prompt'),
                            ('post_processing', 'replacements'),
                            ('post_processing', 'exclamation_to_period'))
TEMPLATES = ('template_zh_tw', 'template_zh_tw_windows')

# #86: a stored old default that loads as the new default (config_defaults.HISTORICAL_DEFAULTS).
# The golden value is the old default for the sources that stored it; there the loaded value is
# the new one (null: OpenAI's address, the same thing). Any other stored value is compared as is.
OLD_DEFAULT_NOW_NEW = {('model_options', 'api', 'base_url'): ('https://api.openai.com/v1', None),
                       # #272: step 6 -> 7 drops a stored 4
                       ('model_options', 'whispercpp', 'threads'): (4, None)}


def asking_step(config, ask):
    config['speed_mode'] = ask(Question(
        id='v5.speed', title='Speed', explanation='Where does the old speed go?',
        options=(Option('fast', 'Fast'), Option('slow', 'Slow')), default='slow'))


class Case(unittest.TestCase):
    def setUp(self):
        self.saved_instance = ConfigManager._instance
        self.tmp = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(setattr, ConfigManager, '_instance', self.saved_instance)

    def path(self, name='config.yaml'):
        return os.path.join(self.tmp, name)

    def write(self, data, name='config.yaml'):
        with open(self.path(name), 'w', encoding='utf-8') as f:
            if isinstance(data, str):
                f.write(data)
            else:
                yaml.safe_dump(data, f, allow_unicode=True)
        return self.path(name)

    def copy_of(self, source):
        target = self.path('config.yaml')
        shutil.copyfile(source, target)
        return target

    def load(self, path):
        """A ConfigManager made the way the app makes it, reading `path`; saving writes there."""
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        self.config_path = path
        patcher = mock.patch('whispernib.app_paths.user_config_path', return_value=path)
        patcher.start()
        self.addCleanup(patcher.stop)
        cm.load_user_config(path)
        return cm

    def read(self, path=None):
        with open(path or self.path(), 'rb') as f:
            return f.read()

    def with_asking_step(self):
        steps = config_upgrade.STEPS + (asking_step,)
        for target, name, value in ((config_upgrade, 'STEPS', steps),
                                    (config_models, 'SCHEMA_VERSION', len(steps) + 1)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class NoEffectiveValueChanges(Case):
    """The committed templates and the rc.4 / rc.5 shaped files load to exactly what the code
    BEFORE rc.7 item 1 made of them (tests/fixtures/config_effective_before_rc7.json, generated
    by that code)."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(FIXTURES, 'config_effective_before_rc7.json'), encoding='utf-8') as f:
            cls.golden = json.load(f)

    def test_the_golden_file_covers_every_source_and_is_not_empty(self):
        self.assertEqual(set(self.golden), set(SOURCES))
        for name, entry in self.golden.items():
            self.assertGreater(len(entry['config']['model_options']), 3, name)

    def test_every_effective_value_is_the_same(self):
        for name, source in SOURCES.items():
            with self.subTest(source=name):
                self.assertTrue(os.path.getsize(source) > 0)
                cm = self.load(self.copy_of(source))
                now = json.loads(json.dumps(cm.config, sort_keys=True))
                for path in ADDED_AFTER_THE_GOLDEN_FILE:     # settings newer than the golden file
                    *sections, key = path.split('.')
                    node = now
                    for section in sections:
                        node = node[section]
                    self.assertEqual(node.pop(key), ADDED_AFTER_THE_GOLDEN_FILE[path], path)
                expected = json.loads(json.dumps(self.golden[name]['config']))
                for keys, (old, new) in OLD_DEFAULT_NOW_NEW.items():
                    *parents, key = keys
                    golden = expected
                    for part in parents:
                        golden = golden[part]
                    if golden[key] == old:
                        golden[key] = new
                # #272: faster-whisper and its settings are gone; the default VAD model is the file that
                # the packages ship, also for a file that ran faster-whisper with a null
                local, whispercpp = (expected['model_options'][k] for k in ('local', 'whispercpp'))
                for key in config_upgrade.FASTER_WHISPER_KEYS:
                    del local[key]
                with open(source, encoding='utf-8-sig') as f:
                    stores_vad = 'vad_model_path' in (yaml.safe_load(f)['model_options'].get('whispercpp') or {})
                if local['backend'] == 'ctranslate2' or not stores_vad:
                    self.assertIsNone(whispercpp['vad_model_path'])
                    whispercpp['vad_model_path'] = 'models/ggml-silero-v6.0.0.bin'
                local['backend'] = 'whispercpp'
                # #310: a stored value is kept (the templates now state false); a file without
                # the setting gets the new default
                with open(source, encoding='utf-8-sig') as f:
                    stored = (yaml.safe_load(f).get('misc') or {})
                expected['misc']['print_to_terminal'] = stored.get('print_to_terminal', False)
                if name in TEMPLATES:
                    with open(source, encoding='utf-8-sig') as f:
                        raw = yaml.safe_load(f)
                    for *parents, key in NEUTRALISED_IN_TEMPLATES:
                        stated, loaded, golden = raw, now, expected
                        for part in parents:
                            stated, loaded, golden = stated[part], loaded[part], golden[part]
                        self.assertEqual(loaded[key], stated[key], key)
                        golden[key] = stated[key]
                self.assertEqual(now, expected)
                self.assertEqual([list(p) for p in cm.problems], self.golden[name]['problems'])

    def test_the_migrations_really_ran_on_the_old_shapes(self):
        # the control for the parity above: the old keys were present in the source
        rc5 = self.load(self.copy_of(SOURCES['rc5_shape']))
        self.assertEqual(rc5.get_config_value('model_options', 'whispercpp', 'device'), 'gpu')
        self.assertNotIn('use_gpu', rc5.config['model_options']['whispercpp'])
        rc4 = self.load(self.copy_of(SOURCES['rc4_shape']))
        self.assertIs(rc4.get_config_value('misc', 'status_indicator'), False)
        self.assertNotIn('hide_status_window', rc4.config['misc'])

    def test_the_sources_declare_no_version_except_the_templates_that_were_updated(self):
        for name in ('rc4_shape', 'rc5_shape'):
            with open(SOURCES[name], encoding='utf-8') as f:
                self.assertNotIn('schema_version', yaml.safe_load(f), name)

    def test_the_version_never_becomes_a_setting(self):
        cm = self.load(self.write({'schema_version': 3, 'misc': {'save_recordings': 5}}))
        self.assertNotIn('schema_version', cm.config)
        self.assertEqual(cm.get_config_value('misc', 'save_recordings'), 5)

    def test_an_empty_file_loads_as_the_defaults(self):
        cm = self.load(self.write(''))
        self.assertEqual(cm.config, cm.load_default_config())


class ANewShippedValueIsForNewInstallations(Case):
    """0.5.0-rc.4: a new installation keeps 「！」; before, its file said `exclamation_to_period: true`. Who has
    a file keeps what it says, and a file without the key means what it always meant, the program's default."""
    KEYS = ('post_processing', 'exclamation_to_period')

    def test_no_version_step_and_no_save_changes_it(self):
        for version in range(config_models.SCHEMA_VERSION + 1):         # 0: a file from before the versions
            for stored, means in ((True, True), (False, False), (None, False)):
                with self.subTest(version=version, stored=stored):
                    data = {'post_processing': {'collapse_punctuation': True}}
                    if version:
                        data['schema_version'] = version
                    if stored is not None:
                        data['post_processing']['exclamation_to_period'] = stored
                    cm = self.load(self.write(data))
                    self.assertIs(cm.get_config_value(*self.KEYS), means)
                    cm.set_config_value(7, 'misc', 'save_recordings')
                    cm.save_config(self.path())
                    self.assertIn('save_recordings: 7', self.read().decode(), 'the control: it was saved')
                    self.assertIs(self.load(self.path()).get_config_value(*self.KEYS), means)

    def test_an_update_writes_nothing_into_a_file_that_is_there(self):
        for text in ('post_processing:\n  exclamation_to_period: true\n', 'post_processing: {}\n'):
            with self.subTest(text):
                path = self.write(text)
                self.assertFalse(app_paths.seed_user_config(path, SOURCES['template_zh_tw_windows']))
                self.assertEqual(self.read().decode(), text)

    def test_a_new_installation(self):
        for name in TEMPLATES:
            with self.subTest(name):
                path = self.path(f'{name}.yaml')
                self.assertTrue(app_paths.seed_user_config(path, SOURCES[name]))
                self.assertIs(self.load(path).get_config_value(*self.KEYS), False)


class TheTemplatesCarryTheVersion(unittest.TestCase):
    def test_each_template_declares_the_current_version(self):
        for name in ('template_zh_tw', 'template_zh_tw_windows'):
            with open(SOURCES[name], encoding='utf-8-sig') as f:
                self.assertEqual(yaml.safe_load(f).get('schema_version'),
                                 config_models.SCHEMA_VERSION, name)

    def test_the_windows_default_config_generator_keeps_it(self):
        sys.path.insert(0, os.path.join(REPO, 'tools'))
        import make_windows_default_config as tool
        built = tool.build_config()
        self.assertEqual(built['schema_version'], config_models.SCHEMA_VERSION)
        rendered = tool.render(built, commit='abc', date='2026-01-01')
        self.assertEqual(yaml.safe_load(rendered)['schema_version'], config_models.SCHEMA_VERSION)
        # the key leads the body, so a human reading the file sees it first
        body = rendered.split('\n\n', 1)[1] if '\n\n' in rendered else rendered
        self.assertTrue(body.lstrip().startswith('schema_version:'), body[:60])


class SavingWritesTheVersion(Case):
    def test_the_first_line_of_a_saved_file_is_the_version(self):
        cm = self.load(self.write({'misc': {'save_recordings': 5}}))
        cm.save_config()
        first = self.read().decode('utf-8').splitlines()[0]
        self.assertEqual(first, f'schema_version: {config_models.SCHEMA_VERSION}')

    def test_the_saved_file_reloads_to_the_same_values(self):
        cm = self.load(self.copy_of(SOURCES['rc5_shape']))
        before = json.loads(json.dumps(cm.config, sort_keys=True))
        cm.save_config()
        again = self.load(self.path())
        self.assertEqual(json.loads(json.dumps(again.config, sort_keys=True)), before)
        self.assertEqual(again.get_upgrade_state().file_version, config_models.SCHEMA_VERSION)


class BackupBeforeAnUpgradeRewrites(Case):
    def test_the_old_file_is_kept_as_vN_bak_on_the_first_save(self):
        source = self.copy_of(SOURCES['rc5_shape'])
        original = self.read(source)
        cm = self.load(source)
        self.assertFalse(os.path.exists(self.path('config.yaml.v1.bak')))   # loading writes nothing
        cm.save_config()
        self.assertEqual(self.read(self.path('config.yaml.v1.bak')), original)
        self.assertNotEqual(self.read(), original)

    def test_a_second_save_neither_adds_nor_changes_a_backup(self):
        cm = self.load(self.copy_of(SOURCES['rc5_shape']))
        cm.save_config()
        backup = self.read(self.path('config.yaml.v1.bak'))
        cm.save_config()
        self.assertEqual(sorted(n for n in os.listdir(self.tmp) if n.endswith('.bak')),
                         ['config.yaml.v1.bak'])
        self.assertEqual(self.read(self.path('config.yaml.v1.bak')), backup)

    def test_a_current_file_is_saved_without_a_backup(self):
        cm = self.load(self.write({'schema_version': config_models.SCHEMA_VERSION}))
        cm.save_config()
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith('.bak')], [])

    def test_a_file_that_does_not_exist_yet_is_written_without_a_backup(self):
        cm = self.load(self.path())
        cm.save_config()
        self.assertTrue(os.path.isfile(self.path()))
        self.assertEqual([n for n in os.listdir(self.tmp) if n.endswith('.bak')], [])

    def test_an_older_backup_of_the_same_version_is_not_overwritten(self):
        cm = self.load(self.copy_of(SOURCES['rc5_shape']))
        with open(self.path('config.yaml.v1.bak'), 'w', encoding='utf-8') as f:
            f.write('the oldest copy\n')
        cm.save_config()
        self.assertEqual(self.read(self.path('config.yaml.v1.bak')), b'the oldest copy\n')

    def test_the_backup_is_named_for_the_version_the_file_had(self):
        with mock.patch.object(config_models, 'SCHEMA_VERSION', 3):
            cm = self.load(self.write({'schema_version': 2, 'misc': {'save_recordings': 2}}))
            cm.save_config()
        self.assertTrue(os.path.isfile(self.path('config.yaml.v2.bak')))


class AnExistingBackupStaysAndThePresentFileIsKeptToo(Case):
    """#235: a user who goes back puts the NEWEST backup of the version into place, so every
    upgrade keeps the file as it is now, whatever backups there are already."""
    DAY = '2030-01-02'

    def setUp(self):
        super().setUp()
        clock = mock.Mock()
        clock.date.today.return_value.isoformat.return_value = self.DAY
        patcher = mock.patch.object(utils, 'datetime', clock, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.plain = f'config.yaml.v{config_models.SCHEMA_VERSION - 1}.bak'
        self.dated = self.plain.replace('.bak', f'.{self.DAY}.bak')

    def old_file(self, word, saved_at, name='config.yaml'):
        """A file of the previous version, last saved at `saved_at`."""
        path = self.write({'schema_version': config_models.SCHEMA_VERSION - 1,
                           'model_options': {'common': {'hotwords': [word]}}}, name)
        os.utime(path, (saved_at, saved_at))
        return path

    def upgrade(self):
        self.load(self.path()).save_config()

    def backups(self):
        return sorted(n for n in os.listdir(self.tmp) if n.endswith('.bak'))

    def newest(self):
        return max(self.backups(), key=lambda n: os.path.getmtime(self.path(n)))

    def test_a_stale_backup_stays_and_the_newest_one_is_the_present_file(self):
        # case A: the older program's own save made the .bak, the user saved again afterwards
        self.old_file('first', 1_000_000, self.plain)
        present = self.read(self.old_file('later', 2_000_000))
        self.upgrade()
        self.assertEqual(self.backups(), [self.dated, self.plain])
        self.assertIn(b'first', self.read(self.path(self.plain)))
        self.assertEqual(os.path.getmtime(self.path(self.plain)), 1_000_000)
        self.assertEqual(self.newest(), self.dated)
        self.assertEqual(self.read(self.path(self.dated)), present)

    def test_after_going_back_the_next_upgrade_keeps_what_was_added_meanwhile(self):
        # case D: upgrade, put the .bak back (copied, so it stays), add a word, upgrade again
        self.old_file('first', 1_000_000)
        self.upgrade()
        shutil.copy(self.path(self.plain), self.path())
        present = self.read(self.old_file('added-later', 2_000_000_000))
        self.upgrade()
        self.assertEqual(self.newest(), self.dated)
        self.assertEqual(self.read(self.path(self.dated)), present)

    def test_a_name_taken_twice_on_one_day_is_numbered(self):
        for number, word in enumerate(('one', 'two', 'three', 'four')):
            self.old_file(word, 1_000_000 + number)
            self.upgrade()
        numbered = [self.dated.replace('.bak', f'-{n}.bak') for n in (2, 3)]
        self.assertEqual(self.backups(), sorted([self.plain, self.dated] + numbered))
        for name, word in zip([self.plain, self.dated] + numbered,
                              (b'one', b'two', b'three', b'four')):
            self.assertIn(word, self.read(self.path(name)))

    def test_no_second_copy_of_bytes_any_backup_of_the_version_holds(self):
        for name in (self.plain, self.dated, self.dated.replace('.bak', '-2.bak'),
                     self.plain.replace('.bak', '.2001-12-31.bak')):
            with self.subTest(name=name):
                for old in self.backups():
                    os.remove(self.path(old))
                self.old_file('same', 1_000_000, name)
                self.old_file('same', 2_000_000)
                self.upgrade()
                self.assertEqual(self.backups(), [name])

    def test_another_versions_backup_and_other_names_do_not_count(self):
        others = ['config.yaml.v1.bak', self.plain.replace('.bak', '.mine.bak')]
        for name in others:
            self.old_file('same', 1_000_000, name)
        self.old_file('same', 1_000_000)
        self.upgrade()
        self.assertEqual(self.backups(), sorted(others + [self.plain]))

    def test_a_copy_that_fails_half_way_leaves_nothing_and_writes_nothing(self):
        def half(source, target):
            with open(target, 'wb') as handle:
                handle.write(self.read(source)[:5])
            raise OSError('no space left')

        for taken in (False, True):
            with self.subTest(taken=taken):
                if taken:
                    self.old_file('first', 1_000_000, self.plain)
                present = self.read(self.old_file('later', 2_000_000))
                cm = self.load(self.path())
                before = sorted(os.listdir(self.tmp))
                with mock.patch.object(utils.shutil, 'copy2', half):
                    with self.assertRaises(OSError):
                        cm.save_config()
                self.assertEqual(sorted(os.listdir(self.tmp)), before)
                self.assertEqual(self.read(), present)


class ThePreviewIsSwitchedOnOnce(Case):
    """#235, through files: every start upgrades an old file in memory until something is saved."""
    KEYS = ('misc', 'whisper_stream_preview')

    def test_an_old_file_reads_on_at_every_start_and_a_later_off_stays_off(self):
        path = self.write({'schema_version': 5, 'misc': {'whisper_stream_preview': False}})
        for _start in range(2):
            self.assertIs(self.load(path).get_config_value(*self.KEYS), True)
        cm = self.load(path)
        cm.set_config_value(False, *self.KEYS)          # the user switches it off and applies
        cm.save_config()
        for _start in range(2):
            cm = self.load(path)
            self.assertIs(cm.get_config_value(*self.KEYS), False)
            self.assertEqual(cm.default_migrations, [])
            cm.save_config()

    def test_a_new_configuration_has_it_on(self):
        self.assertIs(self.load(self.write('')).get_config_value(*self.KEYS), True)


class TheStoredFourGoesOnce(Case):
    """#272, through files."""
    KEYS = ('model_options', 'whispercpp', 'threads')

    def test_an_old_4_reads_automatic_and_a_4_set_afterwards_stays(self):
        path = self.write({'schema_version': 6, 'model_options': {'whispercpp': {'threads': 4}}})
        self.assertIsNone(self.load(path).get_config_value(*self.KEYS))
        cm = self.load(path)
        cm.set_config_value(4, *self.KEYS)              # the user types 4 and applies
        cm.save_config()
        self.assertTrue(os.path.isfile(self.path('config.yaml.v6.bak')))
        for _start in range(2):
            cm = self.load(path)
            self.assertEqual(cm.get_config_value(*self.KEYS), 4)
            self.assertEqual(cm.default_migrations, [])
            cm.save_config()


class FasterWhisperGoes(Case):
    """Step 8 to 9 (#272) on whole files, one of each kind a user may have. All are made up here."""

    def saved_by_0_4(self, backend, model_path=None, **options):
        """What 0.4 wrote: every setting of the section, for both engines."""
        return {'schema_version': 8, 'misc': {'save_recordings': 7}, 'model_options': {
            'use_api': False, 'common': {'language': 'zh', 'hotwords': ['Kafka']},
            'local': {'model': 'large-v3-turbo', 'model_path': model_path, 'device': 'cuda',
                      'compute_type': 'default', 'condition_on_previous_text': False, 'vad_filter': True,
                      'without_timestamps': True, 'backend': backend},
            'whispercpp': {'server_path': None, 'model_path': None, 'vad_model_path': None,
                           'device': 'gpu', 'threads': None}, **options}}

    def upgraded(self, data):
        """The file loads without a problem, is left alone until it is saved, and is kept then."""
        path = self.write(data)
        before = self.read()
        cm = self.load(path)
        self.assertEqual(cm.problems, [])
        self.assertEqual(self.read(), before)
        ConfigManager.save_config()
        self.assertEqual(self.read(self.path('config.yaml.v8.bak')), before)
        with open(path, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        self.assertEqual(saved['schema_version'], config_models.SCHEMA_VERSION)
        self.assertEqual(set(saved['model_options']['local']),
                         {'backend', 'condition_on_previous_text', 'vad_filter'})
        self.assertEqual(saved['model_options']['local']['backend'], 'whispercpp')
        self.assertEqual((saved['misc']['save_recordings'], saved['model_options']['common']['hotwords'],
                          saved['model_options']['local']['condition_on_previous_text']),
                         (7, ['Kafka'], False))
        again = self.load(path)
        self.assertEqual((again.config, again.problems), (cm.config, []))
        self.assertFalse(ConfigManager.replaced_engine(), 'said by the start that upgraded it only')
        return cm, saved['model_options']['whispercpp']

    def test_ct2_with_a_round_of_ours(self):
        cm, whispercpp = self.upgraded(self.saved_by_0_4(
            'ctranslate2', '/home/u/.local/share/whisper-models/ct2/whisper-turbo-zhtw-r7.1'))
        self.assertIsNone(whispercpp['model_path'])         # the newest file on the disk, or the download
        self.assertEqual(whispercpp['vad_model_path'], 'models/ggml-silero-v6.0.0.bin')
        self.assertIs(cm.config['model_options']['local']['vad_filter'], True)

    def test_ct2_with_a_path_of_the_users_own(self):
        folder = self.path('my-own-ct2-model')
        os.makedirs(folder)
        self.write('weights', os.path.join('my-own-ct2-model', 'model.bin'))
        _cm, whispercpp = self.upgraded(self.saved_by_0_4('ctranslate2', folder))
        self.assertIsNone(whispercpp['model_path'])
        self.assertEqual(os.listdir(folder), ['model.bin'], 'the folder is not touched')

    def test_whisper_cpp_already(self):
        data = self.saved_by_0_4('whispercpp')
        data['model_options']['whispercpp'].update(model_path='/m/ggml-mine.bin', device='cpu')
        _cm, whispercpp = self.upgraded(data)
        self.assertEqual((whispercpp['model_path'], whispercpp['device'], whispercpp['vad_model_path']),
                         ('/m/ggml-mine.bin', 'cpu', None))

    def test_which_start_was_the_one_that_replaced_the_engine(self):
        for data, replaced in ((self.saved_by_0_4('ctranslate2'), True),
                               (self.saved_by_0_4('whispercpp'), False),
                               (self.saved_by_0_4('ctranslate2', use_api=True), False)):
            self.load(self.write(data))
            self.assertIs(bool(ConfigManager.replaced_engine()), replaced)

    def test_a_profile(self):
        profiles = self.path('profiles')
        os.makedirs(profiles)
        self.write({'schema_version': 8, 'model_options': {
            'local': {'backend': 'ctranslate2', 'model_path': '/m/r3.2', 'device': 'cpu'},
            'common': {'initial_prompt': 'P'}}}, os.path.join('profiles', 'old.yaml'))
        before = self.read(self.path(os.path.join('profiles', 'old.yaml')))
        with mock.patch.object(utils, 'PROFILES_DIR', profiles), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'old'}):
            cm = self.load(self.write({'schema_version': 9}))
        options = cm.config['model_options']
        self.assertEqual((options['common']['initial_prompt'], options['whispercpp']['device']), ('P', 'cpu'))
        self.assertEqual(set(options['local']), {'backend', 'condition_on_previous_text', 'vad_filter'})
        self.assertEqual(options['local']['backend'], 'whispercpp')
        self.assertEqual(cm.problems, [])
        self.assertEqual(self.read(self.path(os.path.join('profiles', 'old.yaml'))), before)

    def test_a_profile_without_an_engine_moves_no_device(self):
        """Its `device: cpu` was read by faster-whisper only, and which engine ran is in the settings
        below it. Moved, it would take the graphics card away each time the profile is chosen."""
        profiles = self.path('profiles')
        os.makedirs(profiles)
        self.write({'schema_version': 8, 'model_options': {
            'local': {'device': 'cpu', 'vad_filter': True}}}, os.path.join('profiles', 'old.yaml'))
        base = {'schema_version': 9, 'model_options': {'whispercpp': {'device': 'gpu'}}}
        with mock.patch.object(utils, 'PROFILES_DIR', profiles), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'old'}):
            cm = self.load(self.write(base))
        options = cm.config['model_options']
        self.assertEqual((options['whispercpp']['device'], options['local']['vad_filter']), ('gpu', True))
        self.assertNotIn('device', options['local'])
        self.assertEqual(cm.problems, [])

    def test_a_newer_file(self):
        data = self.saved_by_0_4('ctranslate2')
        data['schema_version'] = config_models.SCHEMA_VERSION + 1
        path = self.write(data)
        before = self.read()
        cm = self.load(path)
        self.assertTrue(cm.read_only)
        with self.assertRaises(ConfigReadOnlyError):
            ConfigManager.save_config()
        self.assertEqual(self.read(), before)
        self.assertEqual(os.listdir(self.tmp), ['config.yaml'])


class ExportedWordsAreGone(Case):
    """0.5.0-rc.11 (#439, #521): a file as rc.10 writes it, with the two settings that went away."""

    def saved_by_rc10(self, **misc):
        data = config_models.Config().model_dump()
        data['schema_version'] = 9
        data['misc'].update({'bopomofo_words': True, 'bopomofo_export': None, 'save_recordings': 7}, **misc)
        data['model_options']['common']['hotwords'] = ['Kafka']
        data['updates']['channel'] = 'beta'
        return data

    def test_it_starts_without_a_word_and_loses_nothing_else(self):
        words = self.path('words.txt')
        with open(words, 'wb') as f:
            f.write(b'\xff\xfewords')
        for misc in ({'bopomofo_export': words}, {'bopomofo_export': words, 'bopomofo_words': False},
                     {'bopomofo_export': words, 'bopomofo_direct': True}, {}):
            with self.subTest(misc=misc):
                old = self.saved_by_rc10(**misc)
                path = self.write(old)
                before = self.read()
                said = io.StringIO()
                with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                    cm = self.load(path)
                self.assertEqual((said.getvalue(), ConfigManager.get_notices(), cm.problems, cm.read_only),
                                 ('', [], [], False))
                self.assertEqual(self.read(), before, 'a start writes nothing')
                cm.save_config()
                kept = self.path('config.yaml.v9.bak')
                self.assertEqual(self.read(kept), before)
                os.remove(kept)
                expected = dict(old, schema_version=config_models.SCHEMA_VERSION, misc=dict(old['misc']))
                del expected['misc']['bopomofo_words'], expected['misc']['bopomofo_export']
                self.assertEqual(yaml.safe_load(self.read()), expected)
                self.assertIs(expected['misc']['bopomofo_direct'], misc.get('bopomofo_direct', False), 'control')
                self.assertEqual(self.read(words), b'\xff\xfewords')

    def test_a_profile_and_an_import(self):
        profiles = self.path('profiles')
        os.makedirs(profiles)
        old = {'schema_version': 9, 'misc': {'bopomofo_export': 'C:\\words.txt', 'bopomofo_words': False,
                                             'save_recordings': 3}}
        profile = self.write(old, os.path.join('profiles', 'old.yaml'))
        with mock.patch.object(utils, 'PROFILES_DIR', profiles), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'old'}):
            cm = self.load(self.write({'schema_version': config_models.SCHEMA_VERSION}))
        self.assertEqual((cm.problems, cm.get_config_value('misc', 'save_recordings')), ([], 3))
        self.assertFalse({'bopomofo_export', 'bopomofo_words'} & set(cm.config['misc']))
        prepared = config_transfer.read_import(profile)
        self.assertEqual(prepared.values, {'misc': {'save_recordings': 3}})


class ANewerFileIsReadOnly(Case):
    NEWER = {'schema_version': 99, 'misc': {'save_recordings': 7, 'from_the_future': 'kept'},
             'brand_new_section': {'x': 1}}

    def test_it_loads_what_it_understands(self):
        cm = self.load(self.write(self.NEWER))
        self.assertEqual(cm.get_config_value('misc', 'save_recordings'), 7)
        state = cm.get_upgrade_state()
        self.assertTrue(state.read_only)
        self.assertEqual((state.file_version, state.program_version),
                         (99, config_models.SCHEMA_VERSION))

    def test_no_step_runs_on_it(self):
        old = dict(self.NEWER, misc={'hide_status_window': True})
        cm = self.load(self.write(old))
        self.assertEqual(cm.config['misc'].get('hide_status_window'), True)

    def test_saving_refuses_and_the_file_is_untouched(self):
        path = self.write(self.NEWER)
        before = self.read(path)
        cm = self.load(path)
        with self.assertRaises(ConfigReadOnlyError):
            cm.save_config()
        self.assertEqual(self.read(path), before)
        self.assertEqual(os.listdir(self.tmp), ['config.yaml'])

    def test_the_notice_names_both_versions(self):
        cm = self.load(self.write(self.NEWER))
        notices = ConfigManager.get_notices()
        self.assertEqual(len(notices), 1)
        self.assertIn('99', notices[0])
        self.assertIn(str(config_models.SCHEMA_VERSION), notices[0])
        self.assertTrue(cm.get_upgrade_state().read_only)

    def test_a_current_file_has_no_notice_and_is_writable(self):
        self.load(self.write({'schema_version': config_models.SCHEMA_VERSION}))
        self.assertEqual(ConfigManager.get_notices(), [])
        self.assertFalse(ConfigManager.get_upgrade_state().read_only)

    def test_reloading_after_the_file_is_replaced_by_a_current_one_is_writable_again(self):
        self.load(self.write(self.NEWER))
        self.write({'schema_version': config_models.SCHEMA_VERSION})
        ConfigManager.reload_config()
        self.assertFalse(ConfigManager.get_upgrade_state().read_only)


class QuestionsAreAskedOnceAndNeverAgain(Case):
    def setUp(self):
        super().setUp()
        self.with_asking_step()

    def test_headless_start_takes_the_defaults_and_writes_nothing(self):
        path = self.write({'misc': {'save_recordings': 2}})
        before = self.read(path)
        cm = self.load(path)
        self.assertEqual(cm.get_config_value('speed_mode'), 'slow')
        self.assertEqual([q.id for q in cm.get_upgrade_state().pending], ['v5.speed'])
        self.assertEqual(self.read(path), before)
        self.assertEqual(os.listdir(self.tmp), ['config.yaml'])

    def test_a_notice_says_the_choices_can_be_reviewed(self):
        self.load(self.write({}))
        notices = ConfigManager.get_notices()
        self.assertEqual(len(notices), 1)
        self.assertIn('Settings', notices[0])

    def test_answering_applies_the_choice_and_saves_the_new_version(self):
        cm = self.load(self.write({'misc': {'save_recordings': 2}}))
        original = self.read()
        ConfigManager.answer_upgrade({'v5.speed': 'fast'})
        self.assertEqual(cm.get_config_value('speed_mode'), 'fast')
        saved = yaml.safe_load(self.read())
        self.assertEqual(saved['schema_version'], config_models.SCHEMA_VERSION)
        self.assertEqual(saved['speed_mode'], 'fast')
        self.assertEqual(saved['misc']['save_recordings'], 2)
        self.assertEqual(self.read(self.path('config.yaml.v1.bak')), original)
        self.assertEqual(cm.get_upgrade_state().pending, [])
        self.assertEqual(ConfigManager.get_notices(), [])

    def test_the_next_start_does_not_ask_again(self):
        self.load(self.write({}))
        ConfigManager.answer_upgrade({'v5.speed': 'fast'})
        again = self.load(self.path())
        self.assertEqual(again.get_upgrade_state().pending, [])
        self.assertEqual(again.get_config_value('speed_mode'), 'fast')

    def test_an_unanswered_question_is_asked_again_on_the_next_start(self):
        self.load(self.write({}))
        again = self.load(self.path())     # nothing was saved: still version 1
        self.assertEqual([q.id for q in again.get_upgrade_state().pending], ['v5.speed'])

    def test_reloading_keeps_the_answers_given_this_run(self):
        self.load(self.write({}))
        ConfigManager.answer_upgrade({'v5.speed': 'fast'})
        ConfigManager.reload_config()
        self.assertEqual(ConfigManager.get_config_value('speed_mode'), 'fast')

    def test_answering_a_read_only_file_is_refused(self):
        self.load(self.write({'schema_version': 99}))
        with self.assertRaises(ConfigReadOnlyError):
            ConfigManager.answer_upgrade({})


class ProfilesAreUpgradedToo(Case):
    def test_an_old_shaped_profile_overlay_is_upgraded_and_its_version_key_does_not_leak(self):
        base = self.write({'misc': {'save_recordings': 1}})
        profiles = os.path.join(self.tmp, 'profiles')
        os.makedirs(profiles)
        with open(os.path.join(profiles, 'p.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump({'schema_version': 1,
                            'model_options': {'whispercpp': {'use_gpu': False}}}, f)
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        with mock.patch('whispernib.utils.PROFILES_DIR', profiles), \
                mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': 'p'}):
            cm.load_user_config(base)
        self.assertEqual(cm.get_config_value('model_options', 'whispercpp', 'device'), 'cpu')
        self.assertNotIn('schema_version', cm.config)


if __name__ == '__main__':
    unittest.main()
