# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#247 part 2: recordings are written by a thread of their own, and a recordings folder may hold WAV
and FLAC side by side. The writing: the text never waits for it, a row never names a file that is
not complete, two takes at once, a failure, an exit in the middle. The reading: every program that
goes by the names in the folder takes both.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_kept_recordings
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import json
import subprocess
import tempfile
import textwrap
import threading
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import audio_clip, main, record_delete, transcription as tr, unfinished
from whisperwriter.capture import Original
from whisperwriter.evalset import store
from whisperwriter.ui import correction_panel, label_stats
from whisperwriter.utils import ConfigManager

WAIT = 20
AUDIO = np.arange(1600, dtype=np.int16)
ORIGINAL = Original(np.arange(4800, dtype=np.int16), 48000)


def load_script(relative, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, relative))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc'].update(save_recordings=50)
        self.misc = cm.config['misc']
        self.said = []
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(ConfigManager, 'console_print', self.said.append),
                        mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.dir}),
                        mock.patch.object(tr, 'transcribe_local', lambda *args, **kw: 'text'),
                        # what a module before this one left (its program's listener), and what the
                        # clean-up in a test here would leave behind with it: "the program ends"
                        mock.patch.object(unfinished, 'listener', None),
                        mock.patch.object(unfinished, 'program_ends', False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(tr.finish_recordings, WAIT)

    def path(self, name):
        return os.path.join(self.dir, name)

    def clips(self):
        return sorted(n for n in os.listdir(self.dir) if audio_clip.is_clip_name(n))

    def rows(self, name='index.tsv'):
        try:
            with open(self.path(name), encoding='utf-8') as f:
                return [line.split('\t') for line in f.read().splitlines()]
        except FileNotFoundError:
            return []

    def hold_the_disk(self):
        """The write of a recording waits until the returned event is set."""
        gate, begun, real = threading.Event(), threading.Event(), tr.sf.write

        def slow(*args, **kwargs):
            begun.set()
            assert gate.wait(WAIT), 'the disk was never released'
            return real(*args, **kwargs)
        patcher = mock.patch.object(tr, 'sf', SimpleNamespace(write=slow))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(gate.set)
        return gate, begun


class TheTextDoesNotWait(Folder):
    def test_a_slow_disk_holds_up_neither_the_text_nor_the_next_take(self):
        gate, begun = self.hold_the_disk()
        self.assertEqual(tr.transcribe(AUDIO, original=ORIGINAL).strip(), 'text')
        self.assertEqual(tr.transcribe(AUDIO, original=ORIGINAL).strip(), 'text')
        self.assertTrue(begun.wait(WAIT))
        # nothing names a file that is not there
        self.assertEqual((self.clips(), self.rows()), ([], []))
        gate.set()
        self.assertTrue(tr.finish_recordings(WAIT))
        clips = self.clips()
        self.assertEqual(len(clips), 2)
        self.assertEqual([row[0] for row in self.rows()], clips)

    def test_with_the_file_complete_the_row_is_there_when_the_text_is(self):
        """The normal case, as before: whoever reads the history right after the text finds it."""
        def engine(*args, **kwargs):
            self.assertTrue(tr.finish_recordings(WAIT))         # the file is faster than the engine
            return 'text'
        with mock.patch.object(tr, 'transcribe_local', engine):
            tr.transcribe(AUDIO, original=ORIGINAL)
            self.assertEqual([row[0] for row in self.rows()], self.clips())
        self.assertEqual(len(self.clips()), 1)

    def test_two_takes_in_the_same_millisecond_get_two_files(self):
        moment = datetime(2026, 12, 23, 10, 11, 12, 345000)
        with mock.patch.object(tr, 'datetime', mock.Mock(now=lambda: moment)):
            for original in (ORIGINAL, None, ORIGINAL):
                tr.transcribe(AUDIO, original=original)
            self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(self.clips(), ['20261223-101112-345.flac', '20261223-101112-346.wav',
                                        '20261223-101112-347.flac'])
        self.assertEqual(sorted(row[0] for row in self.rows()), self.clips())

    def test_a_session_segment_has_its_sessions_row_before_its_index_row(self):
        gate, _begun = self.hold_the_disk()
        order = []
        with mock.patch.object(tr, 'log_session_segment', lambda name, *a: order.append(('session', name))), \
                mock.patch.object(tr, 'log_recording', lambda name, *a: order.append(('index', name))):
            tr.transcribe(AUDIO, session=tr.SessionSegment('20261223-101112-000', 1), original=ORIGINAL)
            self.assertEqual(order, [])
            gate.set()
            self.assertTrue(tr.finish_recordings(WAIT))
        name = self.clips()[0]
        self.assertEqual(order, [('session', name), ('index', name)])


class WhatIsWritten(Folder):
    def save(self, **kwargs):
        text = tr.transcribe(AUDIO, **kwargs)
        self.assertTrue(tr.finish_recordings(WAIT))
        return text

    def test_a_flac_of_the_original_or_the_wav_of_before(self):
        self.save(original=ORIGINAL)
        self.save()
        flac, wav = [next(n for n in self.clips() if n.endswith(s)) for s in ('.flac', '.wav')]
        kept = audio_clip.read_original(self.path(flac))
        self.assertEqual(kept.rate, 48000)
        np.testing.assert_array_equal(kept.samples[:, 0], ORIGINAL.samples)
        self.assertEqual(audio_clip.info(self.path(wav)), (16000, 1, 1600, 'PCM_16'))

    def test_the_files_name_appears_only_when_it_is_whole(self):
        seen, real = [], tr.sf.write

        def write(path, *args, **kwargs):
            real(path, *args, **kwargs)
            seen.append((os.path.basename(path), self.clips()))
        with mock.patch.object(tr, 'sf', SimpleNamespace(write=write)):
            self.save(original=ORIGINAL)
        name = self.clips()[0]
        self.assertEqual(seen, [(name + '.part', [])])

    def test_a_full_disk_leaves_no_file_no_row_and_the_text(self):
        def full(path, *args, **kwargs):
            with open(path, 'wb') as f:
                f.write(b'half')
            raise sf.LibsndfileError(28, 'No space left on device')
        with mock.patch.object(tr, 'sf', SimpleNamespace(write=full)):
            self.assertEqual(self.save(original=ORIGINAL).strip(), 'text')
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(len([m for m in self.said if 'could not save the recording' in m]), 1)
        self.save(original=ORIGINAL)                # control: the next one is kept again
        self.assertEqual(len(self.rows()), 1)

    def test_what_a_killed_run_left_is_removed_and_nothing_else(self):
        tr._swept.discard(self.dir)
        old, new = '20260101-000000-000.flac.part', '20260101-000001-000.flac.part'
        for name in (old, new, 'mine.part'):
            open(self.path(name), 'wb').close()
        hour_ago = time.time() - 3600
        for name in (old, 'mine.part'):
            os.utime(self.path(name), (hour_ago, hour_ago))
        self.save(original=ORIGINAL)
        self.assertEqual(sorted(n for n in os.listdir(self.dir) if n.endswith('.part')), [new, 'mine.part'])

    def test_both_formats_count_for_the_limit_and_a_flac_of_the_user_is_never_deleted(self):
        names = ['20260101-000000-000.wav', '20260102-000000-000.flac', '20260103-000000-000.wav']
        for name in names + ['A song.flac']:
            open(self.path(name), 'wb').close()
        self.misc['save_recordings'] = 2
        self.save(original=ORIGINAL)
        kept = self.clips()
        self.assertIn('A song.flac', kept)
        kept.remove('A song.flac')
        self.assertEqual(kept[0], names[2])
        self.assertEqual(len(kept), 2)


class Exit(unittest.TestCase):
    PROGRAM = textwrap.dedent('''
        import os, sys, threading
        sys.path.insert(0, {src!r})
        import numpy as np
        from whisperwriter import transcription as tr
        from whisperwriter.capture import Original
        from whisperwriter.utils import ConfigManager
        ConfigManager.get_config_value = classmethod(
            lambda cls, *keys: 5 if keys == ('misc', 'save_recordings') else None)
        ConfigManager.console_print = staticmethod(print)
        tr.transcribe_local = lambda *a, **k: 'text'
        tr.post_process_transcription = lambda text: text
        write = tr._write_whole
        gate = threading.Event()        # a recording is still being written until this, or `hold` s
        def slow(*args):
            gate.wait({hold})
            write(*args)
        tr._write_whole = slow
        for _ in range(2):
            tr.transcribe(np.zeros(1600, np.int16), original=Original(np.arange(4800, dtype=np.int16), 48000))
        assert not [n for n in os.listdir({folder!r}) if n.endswith('.flac')], 'control: still writing'
        {leave}
    ''')

    def leave(self, how):
        with tempfile.TemporaryDirectory() as folder:
            code = self.PROGRAM.format(src=os.path.join(REPO, 'src'), folder=folder, leave=how,
                                       hold=0.5)
            done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                                  env=dict(os.environ, WHISPER_RECORDINGS_DIR=folder))
            self.assertEqual(done.returncode, 0, done.stderr)
            rows = []
            if os.path.exists(os.path.join(folder, 'index.tsv')):
                with open(os.path.join(folder, 'index.tsv'), encoding='utf-8') as f:
                    rows = [line.split('\t')[0] for line in f]
            clips = sorted(n for n in os.listdir(folder) if n.endswith('.flac'))
            for name in clips:
                self.assertEqual(audio_clip.info(os.path.join(folder, name)).frames, 4800)
            return clips, rows

    def test_a_normal_exit_writes_everything_first(self):
        clips, rows = self.leave('sys.exit(0)')
        self.assertEqual((len(clips), rows), (2, clips))

    def test_an_update_ends_the_process_hard_and_waits_first(self):
        clips, rows = self.leave('tr.finish_recordings(60); os._exit(0)')
        self.assertEqual((len(clips), rows), (2, clips))

    def test_an_end_by_sigterm_waits_for_the_pools_and_then_for_the_recordings(self):
        # #318: main._end_after_sigterm; the second wait has nothing left to do, and says so
        clips, rows = self.leave('from concurrent.futures import thread; thread._python_exit(); '
                                 'assert tr.finish_recordings(60) is True; os._exit(0)')
        self.assertEqual((len(clips), rows), (2, clips))

    def test_a_pool_that_takes_nothing_more_is_still_waited_for(self):
        writer, gate, written = tr._RecordingWriter(), threading.Event(), []
        self.addCleanup(gate.set)
        writer.submit(lambda: gate.wait(WAIT)).add_done_callback(written.append)
        writer._executor.shutdown(wait=False)
        self.assertFalse(writer.finish(0.05), 'one is still being written')
        gate.set()
        self.assertTrue(writer.finish(WAIT))
        self.assertEqual(len(written), 1, 'its row too')

    def test_the_thread_of_another_writer_is_not_waited_for(self):
        # it has nothing to do and does not end, as that of an earlier test
        other, writer = tr._RecordingWriter(), tr._RecordingWriter()
        self.addCleanup(lambda: other._executor.shutdown())
        for each in (other, writer):
            each.submit(int).result(WAIT)
        writer._executor.shutdown(wait=False)
        self.assertTrue(writer.finish(1))
        self.assertTrue(other.finish(WAIT), 'control: the other one still takes something')

    def test_control_a_hard_exit_without_the_wait_loses_them(self):
        clips, rows = self.leave('os._exit(0)')
        self.assertEqual((clips, rows), ([], []))

    def test_the_program_waits_when_it_cleans_up(self):
        host = SimpleNamespace(key_listener=None, input_simulator=None)
        host.begin_cleanup = lambda: main.WhisperWriterApp.begin_cleanup(host)
        with mock.patch.object(main, 'finish_recordings') as finish, \
                mock.patch.object(main.single_instance, 'release'):
            rest = host.begin_cleanup()
            finish.assert_not_called()          # #250: not on the GUI thread of an update
            rest()
            finish.assert_called_once_with(main.RECORDINGS_EXIT_WAIT_S)
            main.WhisperWriterApp.cleanup(host)
            self.assertEqual(finish.call_count, 2)

    # The Updates page's installation up to its os._exit, over the program's own release (#250)
    UPDATE = textwrap.dedent('''
        import tempfile
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication
        from whisperwriter import main, update_blockers, update_ui, updater
        app = QApplication([])
        host = SimpleNamespace(key_listener=None, input_simulator=None)
        host.begin_cleanup = lambda: main.WhisperWriterApp.begin_cleanup(host)
        main.single_instance.release = lambda: print('released')
        updater.installer_present = lambda *a: True
        updater.installer_needs_elevation = lambda: False
        updater.check_installer_allowed = lambda **k: None
        updater.launch_installer = lambda *a, **k: SimpleNamespace(pid=1)
        ctl = update_ui.UpdateController(
            lambda *a: None, lambda: os._exit(9), upd=SimpleNamespace(installed='1'),
            updates_dir=tempfile.mkdtemp(dir={folder!r}), exit_now=updater.hard_exit,
            prepare_exit=lambda: main.WhisperWriterApp.prepare_update_exit(host),
            find_blockers=lambda: {blockers})
        # the imports above can take longer than any fixed writing time, so the update opens the gate
        ctl.stateChanged.connect(lambda: (print('state', ctl.state, flush=True), gate.set()))
        ctl.pending = SimpleNamespace(version='2')
        ctl.before_install = None
        ctl.on_download_finished('x.msi', None)
        app.exec()
    ''')

    def update(self, blockers):
        with tempfile.TemporaryDirectory() as folder:
            update = self.UPDATE.format(folder=folder, blockers=blockers)
            code = self.PROGRAM.format(src=os.path.join(REPO, 'src'), folder=folder, leave=update,
                                       hold=60)
            done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                                  env=dict(os.environ, WHISPER_RECORDINGS_DIR=folder))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn('msiexec started; quitting', done.stdout)
            with open(os.path.join(folder, 'index.tsv'), encoding='utf-8') as f:
                rows = [line.split('\t')[0] for line in f]
            clips = sorted(n for n in os.listdir(folder) if n.endswith('.flac'))
            self.assertEqual((len(clips), rows), (2, clips))
            return [line.split()[1] for line in done.stdout.splitlines() if line.startswith('state ')]

    def test_an_update_does_not_begin_to_end_the_program_while_one_is_written(self):
        states = self.update('update_blockers.find(host)')
        self.assertEqual((states[0], states[-1]), ('waiting', 'installing'))

    def test_an_update_already_ending_the_program_waits_for_it(self):
        self.assertEqual(set(self.update('[]')), {'installing'})

    def test_whether_one_is_written_is_said_without_waiting(self):
        writer, gate = tr._RecordingWriter(), threading.Event()
        self.addCleanup(gate.set)
        self.assertFalse(writer.writing(), 'nothing was ever handed in')
        rows = []
        writer.submit(gate.wait, WAIT).add_done_callback(lambda _done: (time.sleep(0.2), rows.append(1)))
        self.assertTrue(writer.writing())
        gate.set()
        deadline = time.monotonic() + WAIT
        while writer.writing():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertEqual(rows, [1], 'its rows are part of it')
        writer.submit(int)
        self.assertTrue(writer.finish(WAIT))
        self.assertFalse(writer.writing(), 'known at once after a wait')


class AMixedFolder(Folder):
    """One old WAV and one new FLAC, both labelled, in every reader that goes by the names."""
    WAV, FLAC = '20261201-101010-100.wav', '20261223-101010-200.flac'

    def setUp(self):
        super().setUp()
        self.clip(self.WAV, 16000, 4)
        self.clip(self.FLAC, 48000, 6)
        with open(self.path('index.tsv'), 'w', encoding='utf-8') as f:
            f.write(f'{self.WAV}\t1.00\t舊的一句\n{self.FLAC}\t1.00\t新的一句\n')
        with open(self.path('sessions.tsv'), 'w', encoding='utf-8') as f:
            for number, name in enumerate((self.WAV, self.FLAC), 1):
                f.write(f'{name}\t20261201-101010-000\t{number}\t\n')

    def clip(self, name, rate, seconds):
        samples = np.random.default_rng(rate).integers(-900, 900, rate * seconds).astype(np.int16)
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        sf.write(self.path(name), samples, rate)

    def test_the_correction_window_lists_labels_and_plays_both(self):
        self.assertEqual([wav for wav, _text in correction_panel.read_recent(10)], [self.FLAC, self.WAV])
        self.assertEqual(sorted(correction_panel.read_sessions([self.WAV, self.FLAC])), [self.WAV, self.FLAC])
        durations = label_stats.DurationCache()
        for name, seconds, rate in ((self.WAV, 4, 16000), (self.FLAC, 6, 48000)):
            correction_panel.record_edit(name, '草稿', '改好的')
            self.assertTrue(os.path.samefile(self.path(name), self.path('labeled/' + name)))
            self.assertEqual(durations.seconds(name), seconds)
            self.assertEqual(correction_panel.row_label(name, 'x')[:5], '10:10')
            player = correction_panel.AudioPlayer(stream_factory=lambda *args: None)
            self.assertTrue(player.setSource(correction_panel.audio_path(name)))
            self.assertEqual((player.duration(), player._rate), (seconds * 1000, rate))

    def test_deleting_one_record_leaves_the_other(self):
        correction_panel.record_edit(self.FLAC, '草稿', '改好的')
        record_delete.delete_record(self.dir, self.FLAC)
        self.assertEqual(self.clips(), [self.WAV])
        self.assertFalse(os.path.exists(self.path('labeled/' + self.FLAC)))
        self.assertEqual([row[0] for row in self.rows()], [self.WAV])

    def test_the_evaluation_set_takes_both_and_never_reuses_an_id(self):
        self.assertEqual(sorted(wav for wav, _d in store.listen_queue(self.dir)), [self.WAV, self.FLAC])
        first = store.save_clip(self.dir, kind='free', ref='新的一句', source_wav=self.FLAC)
        self.assertEqual((first['wav'], first['duration']), ('free-001.flac', 6.0))
        os.remove(self.path('evalset/evalset.jsonl'))       # only the file says that 001 is taken
        second = store.save_clip(self.dir, kind='free', ref='舊的一句', source_wav=self.WAV)
        self.assertEqual(second['wav'], 'free-002.wav')

    def training_folder(self):
        for name in (self.WAV, self.FLAC):
            correction_panel.record_edit(name, '草稿', '改好的 Docker')
        self.clip('other.wav', 16000, 5)
        store.save_clip(self.dir, kind='free', ref='另一句', source_wav='other.wav')

    def test_the_training_check_counts_both(self):
        self.training_folder()
        check = load_script('tools/gpu-train/skill/whisper-personal-training/scripts/check_data.py', 'cd247')
        report = check.check(self.dir)
        self.assertEqual((report['train_clips'], report['left_out']['bad_header']), (2, 0))
        self.assertEqual(report['train_minutes'], round(10 / 60, 1))
        self.assertEqual(report['audio_formats'], {'16000 Hz, 1 ch, 16-bit': 2, '48000 Hz, 1 ch, 16-bit': 1})
        self.assertEqual({m: level for m, level, _t in report['verdicts']}['audio format'], 'ok')
        # the FLAC itself in the evaluation set is an overlap that blocks
        store.save_clip(self.dir, kind='free', ref='新的一句', source_wav=self.FLAC)
        with open(self.path('evalset/evalset.jsonl'), encoding='utf-8') as f:
            rows = [json.loads(line) for line in f]
        rows[-1]['source_wav'] = None               # recorded elsewhere: the name does not match
        with open(self.path('evalset/evalset.jsonl'), 'w', encoding='utf-8') as f:
            f.writelines(json.dumps(row) + '\n' for row in rows)
        self.assertEqual(check.check(self.dir)['overlap_by_audio'], 1)

    def test_the_checks_flac_header_agrees_with_libsndfile(self):
        check = load_script('tools/gpu-train/skill/whisper-personal-training/scripts/check_data.py', 'cd247')
        for rate, channels, subtype, width in ((48000, 1, 'PCM_16', 2), (44100, 2, 'PCM_16', 2),
                                               (16000, 1, 'PCM_24', 3)):
            path = self.path('x.flac')
            sf.write(path, np.zeros((12345, channels)), rate, subtype=subtype)
            self.assertEqual(check.wav_format(path), (12345 / rate, rate, channels, width))
        with sf.SoundFile(self.path('open.flac'), 'w', 48000, 1, 'PCM_16') as f:
            f.write(np.zeros(100000, np.int16))
            f.flush()
            self.assertIsNone(check.wav_format(self.path('open.flac')))     # no length yet
        for data in (b'', b'fLaC', b'RIFF' + bytes(40)):
            with open(self.path('bad.flac'), 'wb') as f:
                f.write(data)
            self.assertIsNone(check.wav_format(self.path('bad.flac')))

    def test_an_original_and_its_16k_copy_are_the_same_sound(self):
        copy = self.path('copy.wav')
        sf.write(copy, audio_clip.read_model(self.path(self.FLAC)), 16000)
        tools = os.path.join(REPO, 'tools', 'gpu-train')
        with mock.patch.object(sys, 'path', [tools] + sys.path):
            digests = [load_script('tools/decontam_check.py', 'dc247').audio_digest,
                       load_script('tools/gpu-train/build_train_mix_r6.py', 'r6247').audio_digest,
                       load_script('tools/build_r4_user_set.py', 'r4247').audio_sha256]
        seen = set()
        for digest in digests:
            self.assertEqual(digest(self.path(self.FLAC)), digest(copy))
            self.assertNotEqual(digest(self.path(self.FLAC)), digest(self.path(self.WAV)))
            seen.add(digest(copy))
        self.assertEqual(len(seen), 1)              # and all three tools print the same one

    def test_the_web_review_reads_the_time_of_both(self):
        with open(os.path.join(REPO, 'bin', 'whisper-review-web'), encoding='utf-8') as f:
            source = f.read()
        line = next(l for l in source.splitlines() if l.startswith('WAV_TS_RE = '))
        scope = {'re': __import__('re')}
        exec(line, scope)       # noqa: S102 -- one line of our own program
        for name in (self.WAV, self.FLAC):
            self.assertTrue(scope['WAV_TS_RE'].match(name), name)


if __name__ == '__main__':
    unittest.main()
