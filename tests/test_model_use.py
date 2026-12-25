# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#309: which model files have not been used for a long time (model_use.py).

- the record: the day of each start of an engine, in a small file of its own, with a clock that is a
  parameter; a damaged or missing record is a new one, never "unused";
- a file is unused after 30 days without a start, and only while a file of a newer round has been in
  use for all of them; what may not be deleted (model_delete.why_not) is never named;
- what a broken download left counts too, never one that somebody still works with.

Temporary folders only (`Folders`, and tests/sandboxed.py). Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_use
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import json
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import app_paths, ct2_models, model_delete, model_use, models  # noqa: E402
from whisperwriter import main, resumable, transcription  # noqa: E402
import test_model_delete  # noqa: E402  (the module, so that its tests do not run here again)

R6, R6_F16, R7, R7_Q6, R4 = (models.asset_by_key(k) for k in
                             ('r6-q8_0', 'r6-f16', 'r7.1-q8_0', 'r7.1-q6_k', 'r4-q8_0'))
R6_PREVIEW = models.asset_by_key('r6-preview')
REAL_MODEL_DIRS = models.model_dirs         # before a test puts its own in its place
START = datetime.date(2027, 1, 10)


def day(n):
    return START + datetime.timedelta(days=n)


class Case(test_model_delete.Folders):
    """Its folders, a record of its own, and files as old as START."""

    def setUp(self):
        super().setUp()
        self.env = {'APPDATA': os.path.join(self.root, 'appdata')}
        self.record = app_paths.model_use_path(self.env)
        self.options = {'use_api': False, 'local': {'backend': 'whispercpp'}, 'common': {},
                        'whispercpp': {'model_path': None}}

    def put(self, name, folder=None, size=10, on=0):
        path = super().put(name, folder, size)
        self.touch(path, on)
        return path

    def touch(self, path, on):
        noon = datetime.datetime.combine(day(on), datetime.time(12)).timestamp()
        os.utime(path, (noon, noon))

    def start(self, n, *paths):
        model_use.note_start(paths, self.env, day(n))

    def look(self, n, preview_on=False, engine=None):
        return model_use.look(self.options, preview_on, engine, self.env, day(n))

    def names(self, n, **more):
        return [item.name for item in self.look(n, **more)]


class ThirtyDays(Case):
    def setUp(self):
        super().setUp()
        self.old, self.new = self.put(R6.file, size=30), self.put(R7.file)

    def test_29_days_are_not_enough_and_30_are(self):
        self.start(0, self.old)
        self.start(0, self.new)
        self.assertEqual(self.look(29), [])
        self.assertEqual([(i.name, i.spec, i.kind, i.size, i.days) for i in self.look(30)],
                         [(R6.file, R6, model_use.FILE, 30, 30)])

    def test_an_unused_file_is_one_that_is_not_started_again(self):
        self.start(0, self.old)
        self.start(0, self.new)
        self.start(20, self.old)
        self.start(20, self.new)
        self.assertEqual(self.names(49), [])
        self.assertEqual(self.names(50), [R6.file])

    def test_the_first_version_with_the_record_says_nothing_for_30_days(self):
        """The files are years old, and nothing is known about them."""
        for path in (self.old, self.new):
            self.touch(path, -900)
        self.start(0, self.new)
        self.assertEqual([self.names(n) for n in (0, 1, 29)], [[]] * 3)
        self.assertEqual(self.names(30), [R6.file])

    def test_without_a_record_nothing_is_unused(self):
        self.touch(self.old, -900)
        self.assertEqual(self.names(100), [])
        self.assertEqual(self.names(200), [])       # seen, but no engine ever ran

    def test_a_file_that_came_later_counts_from_then(self):
        self.start(0, self.new)
        self.put(R4.file, on=-900)
        self.start(20, self.new)
        self.assertEqual(self.names(49), [R6.file])
        self.assertEqual(self.names(50), [R6.file, R4.file])

    def test_a_file_that_was_downloaded_again_counts_from_then(self):
        self.start(0, self.new)
        self.put(R6.file, on=25)
        self.assertEqual(self.names(54), [])
        self.assertEqual(self.names(55), [R6.file])


class NewerRound(Case):
    def setUp(self):
        super().setUp()
        self.old, self.new = self.put(R6.file), self.put(R7.file)

    def test_in_use_for_a_part_of_the_time_only(self):
        self.start(0, self.old)
        self.start(12, self.new)
        self.assertEqual(self.names(41), [])
        self.assertEqual(self.names(42), [R6.file])

    def test_another_model_or_an_api_in_between_begins_the_time_again(self):
        other = self.put('ggml-my-own.bin')
        for note in (lambda: self.start(10, other),
                     lambda: model_use.note_no_engine(self.env, day(10)),
                     lambda: model_use.note_ct2_start(None, 'small', self.env, day(10))):
            with self.subTest():
                if os.path.exists(self.record):
                    os.remove(self.record)
                self.start(0, self.new)
                note()
                self.assertEqual(self.names(45), [])
                self.start(15, self.new)
                self.assertEqual(self.names(44), [])
                self.assertEqual(self.names(45), [R6.file])

    def test_two_newer_rounds_one_after_the_other(self):
        self.put(R4.file)
        self.start(0, self.old)
        self.start(20, self.new)
        self.assertEqual(self.names(30), [R4.file])
        self.assertEqual(self.names(50), [R6.file, R4.file])

    def test_the_same_or_a_newer_round_is_never_named(self):
        self.put(R7_Q6.file)
        self.start(0, self.old)
        self.assertEqual(self.names(400), [])
        self.options['whispercpp']['model_path'] = self.new
        self.start(400, self.new)
        self.assertEqual(self.names(430), [R6.file])

    def test_a_ct2_folder_beside_a_whisper_cpp_model_and_the_other_way_round(self):
        spec = next(s for s in ct2_models.own_models() if s.key.endswith('r6'))
        newest = ct2_models.own_model()
        folder = os.path.join(self.dir, 'ct2', spec.key)
        self.put('model.bin', folder, size=70)
        self.put('model.bin', os.path.join(self.dir, 'ct2', 'small'))
        self.start(0, self.new)
        self.assertEqual([(i.name, i.size) for i in self.look(30)],
                         [(R6.file, 10), (f'ct2/{spec.key}', 70)])
        new_folder = os.path.dirname(self.put('model.bin',
                                              os.path.join(self.dir, 'ct2', newest.key)))
        self.options['local'] = {'backend': 'ctranslate2', 'model_path': new_folder}
        model_use.note_ct2_start(new_folder, None, self.env, day(30))
        self.assertEqual(self.names(60), [R6.file, f'ct2/{spec.key}'])


class NeverNamed(Case):
    def setUp(self):
        super().setUp()
        self.new = self.put(R7.file)
        self.start(0, self.new)

    def seen(self, *specs):
        paths = [self.put(spec.file) for spec in specs]
        self.start(0, self.new)
        return paths[0]

    def test_the_file_in_use(self):
        self.options['whispercpp']['model_path'] = self.seen(R6)
        self.assertEqual(self.names(99), [])

    def test_what_the_running_engine_holds(self):
        """The preview's adapter, and the q8_0 file it runs on in the place of the f16 one."""
        q8 = self.seen(R6, R6_F16, R6_PREVIEW)
        self.assertEqual(self.names(99), [R6.file, R6_F16.file, R6_PREVIEW.file])
        engine = SimpleNamespace(opts={
            'model_path': os.path.join(self.dir, R6_F16.file), 'stream_fallback': q8,
            'stream_adapter': os.path.join(self.dir, R6_PREVIEW.file)}, running_model=q8)
        self.assertEqual(self.names(99, preview_on=True, engine=engine), [])

    def test_what_a_profile_selects(self):
        path = self.seen(R6)
        os.makedirs(self.profiles)
        with open(os.path.join(self.profiles, 'old.yaml'), 'w', encoding='utf-8') as f:
            f.write(f'model_options:\n  whispercpp:\n    model_path: {path!r}\n')
        self.assertEqual(self.names(99), [])

    def test_what_the_catalogue_does_not_know_and_the_copy_in_the_install_folder(self):
        self.put('ggml-my-own.bin')
        self.put(R6.file + '.bak')
        self.put(R6.file, os.path.join(self.install, 'models'))
        self.put('model.bin', os.path.join(self.dir, 'ct2', 'small'))
        self.start(0, self.new)
        self.assertEqual(self.names(99), [])

    def test_a_link(self):
        target = self.put('real.bin', os.path.join(self.root, 'elsewhere'))
        os.symlink(target, os.path.join(self.dir, R6.file))
        self.start(0, self.new)
        self.assertEqual(self.names(99), [])

    def test_a_file_that_is_gone(self):
        path = self.seen(R6)
        self.assertEqual(self.names(30), [R6.file])
        os.remove(path)
        self.assertEqual(self.names(31), [])
        self.put(R6.file)                           # it came again: another 30 days
        self.assertEqual(self.names(32), [])
        self.assertEqual(self.names(62), [R6.file])


class Kept(Case):
    def test_is_remembered_and_the_others_are_still_asked_about(self):
        self.put(R6.file)
        new = self.put(R7.file)
        self.start(0, new)
        model_use.keep([R6.file], self.env, day(30))
        self.assertEqual(self.names(31), [])
        self.put(R4.file)
        self.start(31, new)
        self.assertEqual(self.names(61), [R4.file])
        with open(self.record, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['kept'], [R6.file])


class TheRecord(Case):
    def setUp(self):
        super().setUp()
        self.old, self.new = self.put(R6.file), self.put(R7.file)

    def write(self, text):
        os.makedirs(os.path.dirname(self.record), exist_ok=True)
        with open(self.record, 'w', encoding='utf-8') as f:
            f.write(text)

    def test_a_damaged_one_is_no_record(self):
        old = START.isoformat()
        whole = {'files': {R6.file: {'seen': old}}, 'turns': [[R7.file, old]]}
        self.write(json.dumps(whole))
        self.assertEqual(self.names(99), [R6.file])         # the control
        for damaged in ('', '{"files": {', '[]', '[' * 100_000, json.dumps(dict(whole, turns=7)),
                        json.dumps(dict(whole, turns=[[R7.file, old], [R7.file]])),
                        json.dumps(dict(whole, turns=[[R7.file, 'soon']])),
                        json.dumps(dict(whole, files={R6.file: {'seen': 12}})),
                        json.dumps(dict(whole, files=[1]))):
            with self.subTest(damaged[:60]):
                self.write(damaged)
                self.assertEqual(self.names(99), [])
                self.start(99, self.new)
                self.assertEqual(self.names(128), [])
                self.assertEqual(self.names(129), [R6.file])

    def test_one_that_cannot_be_read_now_is_left_alone(self):
        os.makedirs(self.record)                            # a folder: IsADirectoryError
        self.start(0, self.new)
        self.assertEqual(self.names(99), [])
        self.assertTrue(os.path.isdir(self.record))

    def test_it_is_written_only_when_it_changes_and_through_another_file(self):
        self.start(0, self.new)
        with mock.patch.object(models, 'write_json_atomic') as write:
            self.start(0, self.new)
            self.names(0)
            write.assert_not_called()
            self.start(1, self.new)
            write.assert_called_once()
        self.assertEqual(os.listdir(os.path.dirname(self.record)), ['model-use.json'])

    def test_it_has_no_path_and_no_name_of_the_users(self):
        self.start(0, self.put('ggml-private-name.bin', os.path.join(self.root, 'private-folder')))
        with open(self.record, encoding='utf-8') as f:
            text = f.read()
        self.assertNotIn('private', text)
        self.assertNotIn(self.root, text)

    def test_the_turns_do_not_grow_without_end(self):
        for n in range(model_use.MAX_TURNS):
            self.start(n, self.old)
            self.start(n, self.new)
            self.start(n, self.old)
        with open(self.record, encoding='utf-8') as f:
            self.assertEqual(len(json.load(f)['turns']), model_use.MAX_TURNS)

    def test_a_failure_does_not_reach_the_engine(self):
        with mock.patch.object(model_use, '_present', side_effect=RuntimeError):
            self.start(0, self.new)

    def test_nothing_real_can_be_reached(self):
        for path in (app_paths.model_use_path(), *REAL_MODEL_DIRS(), self.record, self.dir):
            self.assertTrue(any(os.path.abspath(path).startswith(os.path.abspath(root) + os.sep)
                                for root in (sandboxed.ROOT, self.root)), path)


class TheClock(Case):
    def setUp(self):
        super().setUp()
        self.old, self.new = self.put(R6.file), self.put(R7.file)

    def test_one_that_goes_back_makes_nothing_unused(self):
        self.start(100, self.new)
        self.assertEqual([self.names(n) for n in (99, 70, 0)], [[]] * 3)
        self.start(0, self.new)
        self.assertEqual(self.names(30), [])
        self.assertEqual(self.names(129), [])
        self.assertEqual(self.names(130), [R6.file])

    def test_a_start_under_a_wrong_clock_counts_from_the_latest_day(self):
        """An empty battery: 1970 for one start, then the right day again."""
        self.start(0, self.new)
        self.start(25, self.new)
        model_use.note_start([self.old], self.env, datetime.date(1970, 1, 1))
        model_use.note_start([self.new], self.env, datetime.date(1970, 1, 1))
        self.assertEqual(self.names(54), [])
        self.assertEqual(self.names(55), [R6.file])

    def test_no_record_is_begun_under_a_clock_that_is_wrong_for_sure(self):
        model_use.note_start([self.new], self.env, datetime.date(1970, 1, 1))
        self.assertFalse(os.path.exists(self.record))
        self.assertEqual(self.names(1), [])


class Parts(Case):
    def part(self, name, on, size=50):
        """What a download leaves that broke (#274): the bytes and the note."""
        paths = [self.put(name + suffix, size=n, on=on)
                 for suffix, n in (('.part', size), ('.part.json', 5))]
        return paths[0]

    def test_an_old_one_is_named_whatever_model_is_used(self):
        self.part(R7.file, 0)
        self.assertEqual(self.names(0), [])
        self.assertEqual(self.names(29), [])
        self.assertEqual([(i.name, i.kind, i.size, i.days) for i in self.look(30)],
                         [(R7.file + '.part', model_use.PART, 55, 30)])

    def test_one_that_was_taken_up_again_is_not(self):
        path = self.part(R7.file, 0)
        self.look(0)
        self.touch(path, 20)                        # new bytes came
        self.assertEqual(self.names(49), [])
        self.assertEqual(self.names(50), [R7.file + '.part'])

    def test_one_beside_its_unused_file_is_counted_once(self):
        self.put(R6.file, size=100)
        self.part(R6.file, 0)
        self.start(0, self.put(R7.file))
        self.assertEqual([(i.name, i.size) for i in self.look(30)], [(R6.file, 155)])

    def test_another_programs_is_not_ours(self):
        self.part('ggml-my-own.bin', 0)
        self.look(0)
        self.assertEqual(self.names(99), [])

    def test_a_ct2_folder_that_a_crash_left(self):
        spec = ct2_models.own_model()
        folder = os.path.join(self.dir, 'ct2', spec.key + '.part')
        self.put('config.json', folder)
        self.put('model.bin.part', folder, size=90)
        self.look(0)
        self.assertEqual([(i.name, i.size) for i in self.look(30)], [(f'ct2/{spec.key}.part', 100)])
        self.assertEqual(model_delete.delete_parts(spec), 100)
        self.assertFalse(os.path.exists(folder))

    def test_deleting_leaves_the_model_and_a_running_download(self):
        model, part = self.put(R7.file), self.part(R7.file, 0)
        running = resumable._take_lock(model)
        with self.assertRaises(OSError):            # told, not hidden
            model_delete.delete_parts(R7)
        self.assertTrue(os.path.exists(part))
        running.unlock()
        self.assertEqual(model_delete.delete_parts(R7), 55)
        self.assertEqual(os.listdir(self.dir), [R7.file])


class WhereAnEngineStarts(Case):
    """transcription._load_faster_whisper_model and main._build_engine; whisper-server's own starts
    are in test_whispercpp_preview.py (test_the_day_is_noted_for_the_files_that_run)."""

    def setUp(self):
        super().setUp()
        self.noted = []
        for name in ('note_start', 'note_ct2_start', 'note_no_engine'):
            patcher = mock.patch.object(model_use, name,
                                        lambda *args, name=name: self.noted.append((name, *args)))
            patcher.start()
            self.addCleanup(patcher.stop)

    def section(self, *keys):
        node = {'model_options': self.options}
        for key in keys:
            node = node[key]
        return node

    def test_faster_whisper(self):
        self.options['local'].update(model_path='/m/ct2/x', model='small', device='cpu',
                                     compute_type='int8')
        faster = SimpleNamespace(WhisperModel=mock.Mock(return_value=object()))
        with mock.patch.dict(sys.modules, faster_whisper=faster), \
                mock.patch.object(transcription, '_say', lambda text: None), \
                mock.patch.object(transcription.ConfigManager, 'get_config_section', self.section):
            transcription._load_faster_whisper_model()
            self.assertEqual(self.noted, [('note_ct2_start', '/m/ct2/x', 'small')])
            faster.WhisperModel.side_effect = RuntimeError      # neither the card nor the CPU
            with self.assertRaises(RuntimeError):
                transcription._load_faster_whisper_model()
        self.assertEqual(len(self.noted), 1)

    def test_a_run_without_a_local_engine(self):
        def build(use_api, engine):
            self.options['use_api'] = use_api
            with mock.patch.object(main.ConfigManager, 'get_config_value',
                                   lambda *keys: self.section(*keys)), \
                    mock.patch.object(main, '_warm_opencc_in_background'), \
                    mock.patch.object(main, 'create_local_model', return_value=engine):
                return main.WhisperWriterApp._build_engine(SimpleNamespace(), None)
        self.assertEqual(build(False, 'ENGINE'), 'ENGINE')
        self.assertEqual(self.noted, [])
        self.assertIsNone(build(True, 'ENGINE'))
        self.assertIsNone(build(False, None))                   # no model yet
        self.assertEqual(self.noted, [('note_no_engine',)] * 2)


if __name__ == '__main__':
    unittest.main()
