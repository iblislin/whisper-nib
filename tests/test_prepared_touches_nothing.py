# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#409: two questions about the pages that are prepared before anybody opens them.

1. Does the preparation touch a file? Names, sizes, digests and times of all made-up files before and after;
   besides that inotify (Linux; it also sees what Qt does in C++, such as QLockFile) and Python's audit events
   (writes and locks, also outside the watched folders). Each way of looking has a control.
2. Is a word or a transcript that came, went or changed in the meantime right once the page is open?

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_prepared_touches_nothing -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402
import ctypes
import fcntl
import hashlib
import json
import signal
import struct
import subprocess
import threading
import time
import unittest
from unittest import mock

import test_dictionary_page as words_tests  # noqa: E402
import test_transcripts_wiring as wiring  # noqa: E402
from i18n_support import zh_tw_module  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import idle_queue, personal_dictionary as pd, prompt_budget  # noqa: E402
from whisperwriter.transcripts import store as tstore  # noqa: E402
from whisperwriter.ui import dictionary_page as dp  # noqa: E402

zh_tw_module(globals())
APP = wiring.APP
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(REPO, 'tests', 'fixtures', 'prepared_files_probe.py')
WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
CHANGES = {'os.rename', 'os.remove', 'os.rmdir', 'os.mkdir', 'os.link', 'os.symlink', 'os.truncate', 'os.utime',
           'os.chmod', 'os.chown', 'fcntl.flock', 'fcntl.lockf', 'tempfile.mkstemp', 'tempfile.mkdtemp'}
_heard = None       # a list while somebody listens (an audit hook cannot be taken away)


def _hook(event, args):
    if _heard is None:
        return
    if event == 'open':
        path, _mode, flags = args
        if isinstance(flags, int) and flags & WRITES and path != os.devnull:
            _heard.append((event, str(path)))
    elif event in CHANGES:
        _heard.append((event, str(args[0])))


sys.addaudithook(_hook)


class Watch:
    """`changes`: what happened in the folders (inotify), `calls`: what Python asked for, anywhere."""
    MODIFY, ATTRIB, CLOSE_WRITE, MOVED, CREATE, DELETE = 0x2, 0x4, 0x8, 0xC0, 0x100, 0x200

    def __init__(self, *roots):
        self.roots, self.changes, self.calls = roots, [], []

    def __enter__(self):
        global _heard
        libc = ctypes.CDLL(None, use_errno=True)
        self._fd = libc.inotify_init1(os.O_NONBLOCK)
        assert self._fd >= 0
        self._names = {}
        mask = self.MODIFY | self.ATTRIB | self.CLOSE_WRITE | self.MOVED | self.CREATE | self.DELETE
        for root in self.roots:
            for folder, _folders, _files in os.walk(root):
                number = libc.inotify_add_watch(self._fd, os.fsencode(folder), mask)
                assert number >= 0, folder
                self._names[number] = folder
        self.before = self.state()
        _heard = self.calls
        return self

    def __exit__(self, *_error):
        global _heard
        _heard = None
        self.after = self.state()
        try:
            while data := os.read(self._fd, 65536):
                at = 0
                while at < len(data):
                    number, mask, _cookie, length = struct.unpack_from('iIII', data, at)
                    name = data[at + 16:at + 16 + length].rstrip(b'\0').decode()
                    self.changes.append((os.path.join(self._names[number], name), hex(mask)))
                    at += 16 + length
        except BlockingIOError:
            pass
        os.close(self._fd)

    def state(self):
        found = {}
        for root in self.roots:
            for folder, _folders, names in os.walk(root):
                info = os.stat(folder)
                found[folder] = info.st_mtime_ns, info.st_ctime_ns
                for name in names:
                    path = os.path.join(folder, name)
                    info = os.lstat(path)
                    digest = None
                    if os.path.isfile(path):
                        with open(path, 'rb') as f:
                            digest = hashlib.sha256(f.read()).hexdigest()
                    found[path] = info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_mode, digest
        return found


class TheWatchSees(unittest.TestCase):
    """The controls: each way of touching a file is noticed, reading is not."""

    def setUp(self):
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        self.path = os.path.join(self.root, 'a')
        with open(self.path, 'w') as f:
            f.write('x')

    def look(self, work):
        with Watch(self.root) as watch:
            work()
        return watch.before != watch.after, bool(watch.changes), bool(watch.calls)

    def test_reading_is_nothing(self):
        def read():
            with open(self.path) as f:
                f.read()
            os.listdir(self.root)
        self.assertEqual(self.look(read), (False, False, False))

    def test_each_touch(self):
        from PySide6.QtCore import QLockFile

        def write():
            with open(self.path, 'w') as f:
                f.write('y')            # the same size

        def lock():
            with open(self.path) as f:
                fcntl.flock(f, fcntl.LOCK_EX)

        def lock_file():
            held = QLockFile(self.path + '.lock')
            assert held.tryLock(100)
            held.unlock()

        def by_number():
            os.fdopen(os.memfd_create('m'), 'w').close()

        def import_a_new_module():      # Python writes its byte code
            folder = os.path.join(self.root, 'new')
            os.mkdir(folder)
            with open(os.path.join(folder, 'imported_by_the_watch_test.py'), 'w'):
                pass
            self.addCleanup(sys.modules.pop, 'imported_by_the_watch_test', None)

            def work():
                with mock.patch.object(sys, 'path', [folder]), mock.patch.object(sys, 'dont_write_bytecode', False), \
                        mock.patch.object(sys, 'pycache_prefix', None):
                    __import__('imported_by_the_watch_test')
            return work

        def come_and_go():
            os.mkdir(self.path + 'b')
            os.rmdir(self.path + 'b')
        for name, work, seen in (
                ('write', write, (True, True, True)), ('time', lambda: os.utime(self.path, (1, 1)), (True, True, True)),
                ('move', lambda: os.replace(self.path, self.path + '2') or os.replace(self.path + '2', self.path),
                 (True, True, True)),
                ('flock', lock, (False, False, True)), ('QLockFile', lock_file, (True, True, False)),
                ('a descriptor opened by its number', by_number, (False, False, True)),
                ('byte code', import_a_new_module(), (True, True, True)),
                ('a folder that comes and goes', come_and_go, (True, True, True))):
            with self.subTest(name):
                self.assertEqual(self.look(work), seen)


class TheWholePreparation(wiring.PreparedInQuietMoments):
    """The real queue with the real jobs of the window and of the transcripts page."""

    def setUp(self):
        super().setUp()
        self.prepared = False
        # The preparation imports modules, and Python writes the byte code of one that has none yet: no file of
        # the user's, so Python is told not to, and the watch needs no exception.
        patch = mock.patch.object(sys, 'dont_write_bytecode', True)
        patch.start()
        self.addCleanup(patch.stop)
        # made in a process that has ended: nobody here has any of these files open, or had
        made = subprocess.run([sys.executable, PROBE, REPO, self.dir.name], stdout=subprocess.PIPE)
        self.assertEqual(made.returncode, -signal.SIGKILL)
        self.killed, self.done = json.loads(made.stdout)
        words = os.path.join(self.dir.name, 'words')
        self.dictionary = pd.PersonalDictionary(
            os.path.join(words, 'personal-dictionary.json'), lambda: words,
            transcripts=lambda: os.path.join(self.dir.name, 'transcripts'), vocabulary=lambda: ('Kafka',))
        self.page = self.window.dictionary_page
        self.page.set_dictionary(self.dictionary)
        patch = mock.patch.object(prompt_budget, 'tokenizer_for', return_value=words_tests.FakeTokenizer())
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(idle_queue, 'QUIET_S', 0.0)
        patch.start()
        self.addCleanup(patch.stop)

    def run_queue(self):
        # the worker's answer is waited for before the dictionary's page, so that its rows are really made
        jobs = self.window.quiet_jobs()
        jobs.append(('transcripts', self.host._transcripts_page_in_pieces))
        name, last = jobs[-2]

        def with_answer():
            while self.page._early_answer is None and self.page.answer is None:
                yield
            yield from last()
        jobs[-2] = (name, with_answer)
        failed = []
        log = mock.Mock()
        log.info.side_effect = lambda text, *a: failed.append((text, a)) if 'could not' in text else None
        queue = idle_queue.IdleQueue(APP, lambda: False, jobs, logger=log)
        assert_within(self, lambda: not queue.running(), 'the end of the queue', timeout_s=60)
        self.assertEqual(failed, [])

    def test_no_file_is_touched_and_the_opening_does_touch_some(self):
        with Watch(self.dir.name, sandboxed.ROOT) as watch:
            self.run_queue()
            time.sleep(0.3)             # what a thread might still do; the control is below
            APP.processEvents()
        self.assertGreater(len(watch.before), 8)
        self.assertEqual(self.page.table.row_count(), 14)       # really prepared
        self.assertIn('view', self.host._transcripts_parts)
        self.assertEqual(watch.changes, [])
        self.assertEqual(watch.calls, [])
        self.assertEqual(watch.after, watch.before)
        with Watch(self.dir.name, sandboxed.ROOT) as opening:
            self.open()
            store = self.host.transcripts_store
            assert_within(self, lambda: store.head(self.done).audio == 'audio.flac', 'the FLAC')
            self.host.transcripts_keeper.stop()
        self.assertEqual(store.head(self.killed).status, 'interrupted')
        self.assertTrue(opening.changes and opening.calls and opening.before != opening.after)

    def edited(self, name, text):
        store = tstore.TranscriptStore(os.path.join(self.dir.name, 'transcripts'))
        transcript = store.create(self.media_file(name), 1.0, 'm', 'whisper.cpp')
        store.set_status(transcript.id, tstore.DONE)
        store.flush()
        store._retry_timer.stop()
        return store, transcript.id

    def shown(self):
        table = self.host.transcripts_view.past_table
        return sorted(table.cell(row, 1) for row in range(table.row_count()))

    def test_a_transcript_that_came_or_went_at_any_moment(self):
        pieces = sum(1 for _ in self.host._transcripts_page_in_pieces())
        self.assertGreater(pieces, 20)
        self.open()
        self.away()
        for moment in (0, 1, 8, 12, pieces // 2, pieces - 1, pieces):
            with self.subTest(after_piece=moment):
                import shutil
                shutil.rmtree(os.path.join(self.dir.name, 'transcripts'), ignore_errors=True)
                _store, gone = self.edited('gone.mp4', '')
                self.edited('stays.mp4', '')
                work, read = self.host._transcripts_page_in_pieces(), []
                real = tstore.TranscriptStore.list

                def listed(store):
                    read.append(1)
                    return real(store)
                with mock.patch.object(tstore.TranscriptStore, 'list', listed):
                    for _ in range(moment):
                        next(work, None)
                    store, new = self.edited('new.mp4', '')
                    store.delete([gone])
                    read.clear()
                    for _ in work:
                        pass
                    self.assertEqual(read, [], 'the preparation reads no list')
                    self.open()
                    self.assertTrue(read, 'control')
                self.assertEqual(self.shown(), ['new.mp4', 'stays.mp4'])
                self.away()


# only what is new here; the inherited tests run in their own module
for _name in dir(wiring.PreparedInQuietMoments):
    if _name.startswith('test') and _name not in vars(TheWholePreparation):
        setattr(TheWholePreparation, _name, None)


class AWordInTheMeantime(words_tests.Case):
    HOTWORDS = ('Kafka',)
    CHANGES = ('added', 'excluded', 'spelled anew', 'taken back')
    WANTED = {'added': {'Kafka', 'Redis', 'Vim', 'Zebra'}, 'excluded': {'Kafka', 'Vim'},
              'spelled anew': {'Kafka', 'REDIS', 'Vim'}, 'taken back': {'Kafka', 'Vim'}}

    def begin(self):
        """A new page, and a word file with Redis and Vim."""
        self.start()
        if os.path.exists(self.path('personal-dictionary.json')):
            os.remove(self.path('personal-dictionary.json'))
        self.dictionary.add('Redis')
        self.dictionary.add('Vim')
        page = dp.DictionaryPage(self.dictionary, lambda: self.context)
        self.addCleanup(self.drop, page)
        page.resize(900, 700)
        return page

    def change(self, what):
        """By another object, as another window of the program or another program does it."""
        other = pd.PersonalDictionary(self.path('personal-dictionary.json'), lambda: self.tmp)
        {'added': lambda: other.add('Zebra'), 'excluded': lambda: other.block('Redis'),
         'spelled anew': lambda: other.add('REDIS'),       # the same size of the file
         'taken back': lambda: other.hands.change('Redis', None)}[what]()

    def early(self, page):
        assert_within(self, lambda: page._early_answer is not None, 'the early answer')

    def opened(self, page, what, at_once=None):
        page.show()
        first = set(self.words(page))
        if at_once is not None:
            self.assertEqual(first, at_once, 'what is seen until the worker has answered')
        self.answered(page)
        self.assertEqual(set(self.words(page)), self.WANTED[what])
        self.assertEqual({switch.property('word') for switch in page.switches}, self.WANTED[what])

    OLD = {'Kafka', 'Redis', 'Vim'}

    def each(self):
        for what in self.CHANGES:
            with self.subTest(what):
                yield what

    def test_before_the_preparation_reads(self):
        for what in self.each():
            page = self.begin()
            self.change(what)
            page.ask_early()
            self.early(page)
            list(page.show_early())
            self.assertEqual(set(self.words(page)), self.WANTED[what])
            self.opened(page, what, self.WANTED[what])

    def held(self, page, name, owner):
        """Hold the worker after `owner.name` has given its value."""
        reached, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)
        real, first = getattr(owner, name), [True]

        def hold(*args, **kwargs):
            value = real(*args, **kwargs)
            if first and threading.current_thread() is not threading.main_thread():
                first.clear()
                reached.set()
                go.wait(20)
            return value
        patch = mock.patch.object(owner, name, hold)
        patch.start()
        self.addCleanup(patch.stop)
        page.ask_early()
        assert_within(self, reached.is_set, 'the worker')
        return go, patch

    def test_between_reading_and_handing_over(self):
        # inside entries(), after the word file was read and before the result is kept; and after entries()
        for name, owner in (('correction_texts', pd), ('entries', self.dictionary)):
            for what in self.each():
                for opens_first in (False, True):
                    with self.subTest(held_after=name, opens_first=opens_first):
                        page = self.begin()
                        go, patch = self.held(page, name, owner)
                        self.change(what)
                        if opens_first:             # the visit waits behind the early question
                            page.show()
                            APP.processEvents()
                            self.assertEqual(self.words(page), [])
                        go.set()
                        self.early(page)
                        self.assertEqual({e.text for e in page._early_answer.entries}, self.OLD,
                                         'control: the early answer is the old one')
                        list(page.show_early())
                        self.opened(page, what, None if opens_first else self.OLD)
                        patch.stop()

    def test_after_the_answer_and_between_the_pieces(self):
        for pieces in (0, 1, 2, 3):
            for what in self.each():
                with self.subTest(pieces=pieces):
                    page = self.begin()
                    page.ask_early()
                    self.early(page)
                    work = page.show_early()
                    for _ in range(pieces):
                        next(work, None)
                    self.change(what)
                    list(work)
                    self.opened(page, what, self.OLD)

    def test_after_the_preparation_and_before_the_opening(self):
        for what in self.each():
            page = self.begin()
            page.ask_early()
            self.early(page)
            list(page.show_early())
            self.change(what)
            self.opened(page, what, self.OLD)

    def test_a_word_that_is_told_no_more(self):
        """Its switch: the hotwords were changed on another page after the preparation."""
        page = self.begin()
        page.ask_early()
        self.early(page)
        list(page.show_early())
        self.assertSwitches(page, 'Kafka')
        dp.ConfigManager.change_list(words_tests.HOTWORDS, lambda _words: ['Vim'])
        page.show()
        self.answered(page)
        self.assertEqual(set(self.words(page)), {'Redis', 'Vim'})
        self.assertSwitches(page, 'Vim')


# (the inherited helpers only)
del wiring.PreparedInQuietMoments, wiring.RecordingsFromBefore


if __name__ == '__main__':
    unittest.main()
