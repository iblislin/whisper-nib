# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Since #373 a worker reads the list of 「修正」, and Windows does not replace a file that is open. A deletion that
came in the middle of a reading took the sound away, was then refused at the text, and the row stayed without
its sound. It waits for the reader now, and when that takes too long nothing is deleted at all.

Linux allows what Windows refuses, so `refuses` stands in for Windows: it looks which files this process has open.
The reader stands still at a line of the file, held by an Event. Every text is made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_reader_against_deletion
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_correction_history import Env, wav_name  # noqa: E402
from whispernib import learned_corrections, line_files, record_delete, transcription  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402

LIMIT_S = 20
REPLACE = os.replace
KEY = wav_name(5)


def refuses(source, target):
    """os.replace() as on Windows."""
    for fd in os.listdir('/proc/self/fd'):
        try:
            if os.path.samefile(f'/proc/self/fd/{fd}', target):
                raise PermissionError(13, 'Access is denied', target)
        except FileNotFoundError:
            continue
    REPLACE(source, target)


@unittest.skipUnless(os.path.isdir('/proc/self/fd'), 'the stand-in for Windows needs /proc')
class AsOnWindows(Env):
    def setUp(self):
        super().setUp()
        self.write_index(20)
        for i in range(20):
            with open(os.path.join(self.tmp, wav_name(i)), 'wb') as f:
                f.write(b'RIFF')
        for name in ('corrections.jsonl', 'corrections-weak.jsonl'):
            self.write(name, ''.join(json.dumps({'wav': wav_name(i), 'corrected': f'made up {i}', 'action': 'edit'})
                                     + '\n' for i in range(20)))
        self.write('sessions.tsv', ''.join(f'{wav_name(i)}\t{wav_name(0)[:-4]}\t{i + 1}\t\n' for i in range(20)))
        self.stands, self.go_on, self.workers = threading.Event(), threading.Event(), []
        self.at = None
        for owner, name, value in ((line_files, 'LOCKS', False), (os, 'replace', refuses),
                                   (cpn, 'with_rests', self.slow(cpn.with_rests)),
                                   (learned_corrections, 'with_rests', self.slow(learned_corrections.with_rests))):
            patch = mock.patch.object(owner, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.end)

    def write(self, name, text):
        with open(os.path.join(self.tmp, name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)

    def end(self):
        self.go_on.set()
        for worker in self.workers:
            worker.join(LIMIT_S)
        APP.processEvents()

    def slow(self, real):
        """with_rests() of a worker that stands still behind the first line of the file number `self.at`."""
        files = []

        def rests(lines):
            files.append(lines)
            mine = len(files) - 1

            def read():
                for line in real(lines):
                    yield line
                    if mine == self.at and threading.current_thread() is not threading.main_thread():
                        self.stands.set()
                        self.go_on.wait(LIMIT_S * 2)
            return read()
        return rests

    def reader(self, work):
        worker = threading.Thread(target=work, daemon=True)
        self.workers.append(worker)
        worker.start()
        self.assertTrue(self.stands.wait(LIMIT_S), 'control: the file is open')

    def goes_on_after(self, seconds):
        timer = threading.Timer(seconds, self.go_on.set)
        timer.start()
        self.addCleanup(timer.join)

    def left(self):
        """Where there is still something of the record."""
        found = [KEY] if os.path.exists(os.path.join(self.tmp, KEY)) else []
        for name in ('index.tsv', 'sessions.tsv', 'corrections.jsonl', 'corrections-weak.jsonl'):
            with open(os.path.join(self.tmp, name), encoding='utf-8') as f:
                found += [name] if KEY in f.read() else []
        return found

    def test_the_stand_in_refuses_an_open_file(self):
        with open(os.path.join(self.tmp, 'index.tsv'), 'rb'), self.assertRaises(PermissionError):
            refuses(os.path.join(self.tmp, KEY), os.path.join(self.tmp, 'index.tsv'))

    def delete_during_a_reading(self, at):
        self.at = at
        state = cpn.CorrectionState()
        with mock.patch.object(cpn, 'READ_WAIT_S', 0):
            state.refresh()
        self.assertTrue(self.stands.wait(LIMIT_S), 'control: the file is open')
        self.addCleanup(APP.processEvents)
        return state

    def test_the_deletion_waits_for_the_reader(self):
        # the files in the order in which they are read: index, weak labels, labels, sessions
        for at in range(4):
            with self.subTest(at=at):
                self.doCleanups()
                self.setUp()
                state = self.delete_during_a_reading(at)
                self.goes_on_after(0.2)
                state.delete(KEY)
                self.assertEqual(self.left(), [])
                self.assertNotIn(KEY, [wav for wav, _text in state.entries])

    def test_a_reader_that_does_not_end_leaves_everything_as_it_was(self):
        state = self.delete_during_a_reading(0)
        with mock.patch.object(line_files, 'READER_WAIT_S', 0.1), self.assertRaises(OSError):
            state.delete(KEY)
        self.assertEqual(self.left(), [KEY, 'index.tsv', 'sessions.tsv', 'corrections.jsonl', 'corrections-weak.jsonl'])
        self.assertNotIn(record_delete._note_name(KEY), os.listdir(self.tmp), 'the next start deletes nothing')

    def test_the_other_worker_that_reads_labels(self):
        self.at = 0
        self.reader(lambda: learned_corrections.read_rows(self.tmp))
        self.goes_on_after(0.2)
        record_delete.delete_record(self.tmp, KEY)
        self.assertEqual(self.left(), [])

    def test_a_late_text_waits_too(self):
        """An old recording that gets its text now (#296): its line goes into the middle of the file."""
        self.delete_during_a_reading(0)
        self.goes_on_after(1)           # longer than record_delete.REPLACE_WAITS_S
        transcription._insert_line(os.path.join(self.tmp, 'index.tsv'), '20200101-000000-000.wav\t1.00\tmade up')
        with open(os.path.join(self.tmp, 'index.tsv'), encoding='utf-8') as f:
            self.assertTrue(f.readline().startswith('20200101-'))


class TheGate(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(line_files, 'LOCKS', False)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_reader_in_a_reader_and_a_writer_in_a_writer(self):
        with line_files.reading(), line_files.reading():
            pass
        with line_files.replacing() as first, line_files.replacing() as second:
            self.assertTrue(first and second)

    def test_who_reads_and_replaces_on_one_thread_does_not_wait_for_itself(self):
        with mock.patch.object(line_files, 'READER_WAIT_S', LIMIT_S * 5):
            with line_files.reading(), line_files.replacing() as free:
                self.assertTrue(free)
            with line_files.replacing(), line_files.reading():
                pass

    def test_a_new_reader_waits_for_the_writer(self):
        seen, done = [], threading.Event()

        def read():
            with line_files.reading():
                seen.append('read')
            done.set()
        with mock.patch.object(line_files, 'READER_WAIT_S', LIMIT_S):
            with line_files.replacing():
                worker = threading.Thread(target=read)
                worker.start()
                self.assertFalse(done.wait(0.1))
                seen.append('replaced')
            worker.join(LIMIT_S)
        self.assertEqual(seen, ['replaced', 'read'])

    def test_linux_waits_for_nothing(self):
        with mock.patch.object(line_files, 'LOCKS', True), mock.patch.object(line_files, 'READER_WAIT_S', LIMIT_S * 5):
            stands, go_on = threading.Event(), threading.Event()

            def read():
                with line_files.reading():
                    stands.set()
                    go_on.wait(LIMIT_S)
            worker = threading.Thread(target=read)
            worker.start()
            self.assertTrue(stands.wait(LIMIT_S))
            with line_files.replacing() as free:
                self.assertTrue(free)
                self.assertTrue(worker.is_alive(), 'control')
            go_on.set()
            worker.join(LIMIT_S)


if __name__ == '__main__':
    unittest.main()
