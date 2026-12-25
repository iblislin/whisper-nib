# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A transcript that cannot be saved (#351): said once, tried again, and never lost at the end.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_unsaved -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import builtins
import errno
import gc
import json
import shutil
import subprocess
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_transcript_store import StoreCase  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.transcripts import store, unsaved_copies  # noqa: E402
from whisperwriter.transcripts.store import TranscriptCue  # noqa: E402

LINES = 200


class FullDisk:
    """`open` on a disk with room for `room` characters more: what fits is written, then ENOSPC."""

    def __init__(self, folder, room=300):
        self.folder, self.room = folder, room

    def __call__(self, path, mode='r', *args, **kwargs):
        f = REAL_OPEN(path, mode, *args, **kwargs)
        if 'w' in mode and str(path).startswith(self.folder + os.sep):
            real, room = f.write, self.room

            def write(text):
                real(text[:room])
                f.flush()
                raise OSError(errno.ENOSPC, 'No space left on device', path)
            return mock.MagicMock(wraps=f, write=write, __enter__=lambda _s: _s,
                                  __exit__=lambda *_a: f.close())
        return f


REAL_OPEN = builtins.open


class UnsavedCase(StoreCase):
    def setUp(self):
        super().setUp()
        self.other_disk = os.path.join(self.tmp, 'other disk', 'transcripts-unsaved')
        self.temp = os.path.join(self.tmp, 'temp', 'transcripts-unsaved')
        self.store = self.make_store()
        self.failed, self.saved = [], []
        self.store.saveFailed.connect(self.failed.append)
        self.store.saveWorked.connect(self.saved.append)

    def make_store(self):
        places = [unsaved_copies.beside(self.root),
                  unsaved_copies.Place(getattr(self, 'other_disk', '/nowhere'), True),
                  unsaved_copies.Place(getattr(self, 'temp', '/nowhere'), False)]
        return store.TranscriptStore(self.root, clock=self.clock, monotonic=self.mono,
                                     copy_places=places)

    def finished(self, lines=LINES):
        t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(i, i + 1, f'line {i}') for i in range(lines)], lines)
        self.store.set_status(t.id, store.DONE)
        return t.id

    def path(self, tid, suffix=''):
        return os.path.join(self.root, tid, 'transcript.json' + suffix)

    def full_disk(self, folder=None):
        return mock.patch.object(builtins, 'open', FullDisk(folder or self.tmp))

    def held(self):
        """transcript.json is held open by another program, as on Windows: only the rename fails."""
        real = os.replace

        def replace(src, dst):
            if dst.endswith('transcript.json'):
                raise PermissionError(errno.EACCES, 'Access is denied', dst)
            return real(src, dst)
        return mock.patch.object(store.os, 'replace', replace)

    def first_line(self, tid, a_store=None):
        return (a_store or self.make_store()).load(tid).cues[0].text


class Told(UnsavedCase):
    def test_a_folder_that_cannot_be_written(self):
        tid = self.finished()
        before = self.on_disk(tid)
        folder = os.path.join(self.root, tid)
        os.chmod(folder, 0o500)
        self.addCleanup(lambda: os.path.isdir(folder) and os.chmod(folder, 0o700))
        if os.access(folder, os.W_OK):
            self.skipTest('this user may write everywhere')
        self.store.set_edit(tid, 0, 'EDITED')
        self.assertEqual(self.store.unsaved(), [tid])
        assert_within(self, lambda: self.failed, 'the user is told')
        self.assertEqual(self.on_disk(tid), before)
        os.chmod(folder, 0o700)
        self.store.set_edit(tid, 1, 'too')
        self.assertEqual((self.failed, self.saved, self.store.unsaved()), ([tid], [tid], []))
        self.assertEqual(self.first_line(tid), 'EDITED')

    def test_a_full_disk_in_the_middle_of_a_write(self):
        tid = self.finished()
        before = self.on_disk(tid)
        with self.full_disk():
            self.store.set_edit(tid, 0, 'EDITED')
            self.store.set_edit(tid, 0, 'EDITED again')
        self.assertEqual(self.failed, [tid])
        self.assertIsInstance(self.store.save_error(tid), OSError)
        self.assertEqual(self.store.save_error(tid).errno, errno.ENOSPC)
        self.assertEqual(self.on_disk(tid), before)
        self.assertEqual(os.listdir(os.path.join(self.root, tid)), ['transcript.json'],
                         'half a file takes the room that is missing')
        self.assertEqual(self.first_line(tid), 'line 0', 'the next start reads the last whole one')
        self.store.flush()
        self.assertEqual(self.first_line(tid), 'EDITED again')

    def test_once_for_each_transcript_and_not_at_each_try(self):
        one, two = self.finished(2), self.finished(2)
        with self.full_disk():
            for n in range(5):
                self.store.set_edit(one, 0, f'EDITED {n}')
            self.store.set_edit(two, 0, 'EDITED')
            self.store.set_edit(two, 0, 'EDITED too')
        self.assertEqual(self.failed, [one, two])
        self.store.flush()
        self.assertEqual(sorted(self.saved), sorted([one, two]))
        with self.full_disk():
            self.store.set_edit(one, 0, 'x')
            self.store.set_edit(one, 0, 'y')
        self.assertEqual(self.failed, [one, two, one], 'another time is another notice')

    def test_a_file_that_is_held_for_a_moment_is_not_worth_a_notice(self):
        tid = self.finished(2)
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
        self.assertEqual(self.store.unsaved(), [tid])
        assert_within(self, lambda: not self.store.unsaved(), 'the first new try')
        self.assertEqual((self.failed, self.saved), ([], []))
        self.assertEqual(self.first_line(tid), 'EDITED')

    def test_the_error_names_the_transcript(self):
        tid = self.finished(2)
        with self.full_disk():
            self.store.set_edit(tid, 0, 'EDITED')
        self.assertEqual(self.store.save_error(tid).transcript_name, 'meeting 會議.mp4')

    def test_the_error_holds_no_other_transcript_in_memory(self):
        """A traceback keeps the frames, and in them the transcript that the loop went on to."""
        bad, *good = [self.finished(2) for _ in range(30)]      # their order in the loop is any order
        tracebacks = []
        self.store.saveFailed.connect(
            lambda tid: tracebacks.append(self.store.save_error(tid).__traceback__ is not None))
        with self.full_disk():
            for tid in (bad, *good):
                self.store.set_edit(tid, 0, 'EDITED')
        with self.full_disk(os.path.join(self.root, bad)):
            self.store._write_held_back()
        self.assertEqual(tracebacks, [True], 'the control: the report has it')
        gc.collect()
        self.assertEqual(set(self.store._cache), {bad})

    def test_a_deleted_transcript_is_not_unsaved(self):
        tid = self.finished(2)
        with self.full_disk():
            self.store.set_edit(tid, 0, 'EDITED')
            self.store.set_edit(tid, 0, 'EDITED too')
        self.store.delete([tid])
        self.assertEqual((self.store.unsaved(), self.saved), ([], [tid]))

    def test_half_a_character_is_no_reason_not_to_save(self):
        tid = self.finished(2)
        self.store.set_edit(tid, 0, 'half \ud83d \\ "會議"')
        self.assertEqual(self.store.unsaved(), [])
        self.assertEqual(self.first_line(tid), 'half \ud83d \\ "會議"')


class TriedAgain(UnsavedCase):
    def test_by_itself(self):
        tid = self.finished(2)
        with mock.patch.multiple(store, RETRY_SOON_MS=1, RETRY_MS=20):
            with self.held():
                self.store.set_edit(tid, 0, 'EDITED')
                assert_within(self, lambda: self.failed, 'the second failure')
            assert_within(self, lambda: self.saved, 'a try that works')
        self.assertEqual(self.first_line(tid), 'EDITED')
        self.assertFalse(self.store._retry_timer.isActive(), 'nothing runs when all is saved')

    def test_the_pace(self):
        self.assertEqual((store.RETRY_SOON_MS, store.RETRY_MS), (1000, 30000))
        tid = self.finished(2)
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
            self.assertEqual(self.store._retry_timer.interval(), 1000)
            self.store._retry_timer.stop()      # it has fired
            self.store.retry()
            self.assertEqual(self.store._retry_timer.interval(), 30000)
            left = self.store._retry_timer.remainingTime()
            self.store.set_edit(tid, 0, 'EDITED too')
            self.assertLessEqual(self.store._retry_timer.remainingTime(), left, 'typing does not put it off')

    def test_at_once_when_another_one_could_be_saved(self):
        one, two = self.finished(2), self.finished(2)
        with self.full_disk():
            self.store.set_edit(one, 0, 'EDITED')
        self.store.set_edit(two, 0, 'EDITED')
        self.assertEqual(self.store.unsaved(), [])
        self.assertEqual(self.first_line(one), 'EDITED')


class NewerBeside(UnsavedCase):
    """`transcript.json.tmp`: whole and newer when only the rename failed, half after a kill."""

    def test_the_next_start_takes_the_change_over(self):
        tid = self.finished(2)
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
        fresh = self.make_store()
        self.assertEqual([t.id for t in fresh.list()], [tid])
        self.assertEqual(self.first_line(tid, fresh), 'EDITED')
        self.assertEqual(self.on_disk(tid)['cues'][0]['edited'], 'EDITED')
        self.assertEqual(os.listdir(os.path.join(self.root, tid)), ['transcript.json'])

    def test_also_while_the_file_is_still_held(self):
        tid = self.finished(2)
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
            fresh = self.make_store()
            self.assertEqual(self.first_line(tid, fresh), 'EDITED')
            fresh.set_edit(tid, 1, 'and this')
        fresh.flush()
        self.assertEqual([c['edited'] for c in self.on_disk(tid)['cues']], ['EDITED', 'and this'])
        self.assertEqual(os.listdir(os.path.join(self.root, tid)), ['transcript.json'])

    def test_what_is_older_or_not_whole_is_not_taken(self):
        tid = self.finished(2)
        with open(self.path(tid), encoding='utf-8') as f:
            whole = f.read().replace('line 0', 'OTHER')
        written = os.stat(self.path(tid)).st_mtime
        for name, text, age in (('older', whole, -10), ('half', whole[:len(whole) // 2], 10),
                                ('empty', '', 10), ('zeros', '\0' * 100, 10),
                                ('of another one', whole.replace(tid, 'abc'), 10)):
            with self.subTest(name):
                with open(self.path(tid, '.tmp'), 'w', encoding='utf-8') as f:
                    f.write(text)
                os.utime(self.path(tid, '.tmp'), (written + age, written + age))
                self.assertEqual(self.first_line(tid), 'line 0')
                self.assertEqual(self.on_disk(tid)['cues'][0]['recognized'], 'line 0')

    def test_a_deletion_that_was_cut_short_brings_nothing_back(self):
        tid = self.finished(2)
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
        os.remove(self.path(tid))
        self.assertEqual(self.make_store().list(), [])

    def test_a_write_that_fails_does_not_harm_the_one_beside(self):
        """It is the only copy on the disk: neither a full disk nor a kill in the next write takes it."""
        tid = self.finished()
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
            with self.full_disk():
                self.store.set_edit(tid, 1, 'and this')
        self.assertEqual(self.first_line(tid), 'EDITED')


class AtTheEnd(UnsavedCase):
    def end(self, tid, temporary=True):
        self.store.flush()
        return self.store.save_copies(temporary)[tid]

    def test_a_copy_that_the_next_start_puts_back(self):
        tid = self.finished()
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            copy = self.end(tid)
        self.assertEqual(os.path.dirname(copy), os.path.join(self.tmp, 'transcripts-unsaved'))
        fresh = self.make_store()
        self.assertEqual([t.id for t in fresh.list()], [tid])
        self.assertEqual(self.on_disk(tid)['cues'][0]['edited'], 'EDITED')
        self.assertFalse(os.path.exists(os.path.dirname(copy)), 'the copy is gone')

    def test_one_that_was_never_saved(self):
        with self.full_disk(self.root):
            tid = self.create().id
            self.store.append_cues(tid, [TranscriptCue(0, 1, 'a')], 1.0)
            self.end(tid)
        shutil.rmtree(self.root, ignore_errors=True)
        head, = self.make_store().list()
        self.assertEqual((head.id, head.line_count, head.status), (tid, 1, store.INTERRUPTED))

    def test_the_next_start_cannot_write_it_either(self):
        tid = self.finished()
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            copy = self.end(tid)
            fresh = self.make_store()
            fresh.list()
            self.assertEqual(self.first_line(tid, fresh), 'EDITED')
            self.assertEqual(fresh.unsaved(), [tid])
            self.assertTrue(os.path.exists(copy), 'it is still the only one')
        fresh.flush()
        self.assertEqual(self.first_line(tid), 'EDITED')
        self.assertFalse(os.path.exists(copy))

    def test_the_first_place_that_works(self):
        tid = self.finished()
        beside = os.path.join(self.tmp, 'transcripts-unsaved')
        REAL_OPEN(beside, 'w').close()          # a file is in the way of the folder
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            self.assertEqual(os.path.dirname(self.end(tid)), self.other_disk)

    def test_the_temporary_folder_only_when_nobody_can_be_asked(self):
        tid = self.finished()
        real = unsaved_copies.open if hasattr(unsaved_copies, 'open') else REAL_OPEN

        def only_temp(path, mode='r', *args, **kwargs):
            if 'w' in mode and not str(path).startswith(self.temp):
                raise OSError(errno.ENOSPC, 'No space left on device')
            return real(path, mode, *args, **kwargs)
        with mock.patch.object(builtins, 'open', only_temp):
            self.store.set_edit(tid, 0, 'EDITED')
            self.assertIsNone(self.end(tid, temporary=False))
            self.assertEqual(os.path.dirname(self.end(tid)), self.temp)
        self.assertEqual(os.stat(self.temp).st_mode & 0o777, 0o700)
        self.assertEqual(self.first_line(tid), 'EDITED')

    def test_the_whole_file_beside_needs_no_copy(self):
        tid = self.finished()
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
            self.assertEqual(self.end(tid), self.path(tid, '.tmp'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'transcripts-unsaved')))

    def test_nor_an_older_one_beside_it(self):
        tid = self.finished()
        with self.held():
            self.store.set_edit(tid, 0, 'EDITED')
            with self.full_disk(self.root):
                self.store.set_edit(tid, 0, 'EDITED too')
                copy = self.end(tid)
        self.assertNotEqual(copy, self.path(tid, '.tmp'))
        self.assertEqual(self.first_line(tid), 'EDITED too')

    def test_an_older_copy_is_not_put_back(self):
        tid = self.finished()
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            copy = self.end(tid)
        os.utime(copy, (1, 1))
        self.assertEqual(self.first_line(tid), 'line 0')

    # -- who may read a copy, and what becomes of it

    @unittest.skipUnless(hasattr(os, 'getuid'), 'rights of POSIX')
    def test_a_copy_is_for_this_user_only_in_every_place(self):
        tid = self.finished()
        real_fsync, during = os.fsync, []

        def fsync(fd):
            during.append(os.fstat(fd).st_mode & 0o777)
            return real_fsync(fd)
        self.addCleanup(os.umask, os.umask(0))
        for n, place in enumerate(self.store._copy_places):
            with self.subTest(place.folder):
                os.makedirs(place.folder)
                os.chmod(place.folder, 0o777)       # made wider before
                stale = os.path.join(place.folder, f'{tid}.json.tmp')
                REAL_OPEN(stale, 'w').close()       # and what is in the way could be read by all
                self.assertEqual(os.stat(stale).st_mode & 0o777, 0o666, 'control: no umask')
                with mock.patch.object(unsaved_copies.os, 'fsync', fsync):
                    copy = unsaved_copies.write([place], tid, 'text')
                self.assertEqual(during[n:], [0o600], 'before it has its name')
                self.assertEqual(os.stat(copy).st_mode & 0o777, 0o600)
                self.assertEqual(os.stat(place.folder).st_mode & 0o777, 0o700)

    @unittest.skipUnless(hasattr(os, 'getuid'), 'rights of POSIX')
    def test_a_copy_that_stays_is_closed_to_others_at_the_next_start(self):
        tid = self.older_copy()
        folder = os.path.join(self.tmp, 'transcripts-unsaved')
        os.chmod(folder, 0o755)
        self.assertEqual(self.first_line(tid), 'line 0')
        self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)

    def older_copy(self, change=lambda s, tid: s.set_edit(tid, 0, 'EDITED')):
        """A transcript, and a copy older than it with `change`."""
        tid = self.finished()
        with self.full_disk(self.root):
            change(self.store, tid)
            os.utime(self.end(tid), (1, 1))
        return tid

    def copies(self):
        return [name for place in self.store._copy_places if os.path.isdir(place.folder)
                for name in os.listdir(place.folder)]

    def test_an_older_copy_goes_when_its_whole_text_is_in_the_transcript(self):
        for what, change in {
                'the same': lambda s, tid: s.set_edit(tid, 0, 'EDITED'),
                'a draft that became the text': lambda s, tid: s.set_draft(tid, 0, 'EDITED')}.items():
            with self.subTest(what):
                tid = self.older_copy(change)
                copy = os.path.join(self.tmp, 'transcripts-unsaved', f'{tid}.json')
                with REAL_OPEN(copy) as f:
                    text = f.read()
                self.store._copies.clear()
                self.store.set_edit(tid, 0, 'EDITED')       # and more has come since
                self.store.set_edit(tid, 1, 'later')
                os.makedirs(os.path.dirname(copy), exist_ok=True)
                with REAL_OPEN(copy, 'w') as f:
                    f.write(text)
                os.utime(copy, (1, 1))
                self.assertEqual(self.first_line(tid), 'EDITED')
                self.assertEqual(self.copies(), [])

    def test_an_older_copy_with_a_text_of_its_own_stays_until_the_transcript_goes(self):
        for what, change in {'an edit': lambda s, tid: s.set_edit(tid, 0, 'EDITED'),
                             'a draft': lambda s, tid: s.set_draft(tid, 0, 'EDITED')}.items():
            with self.subTest(what):
                tid = self.older_copy(change)
                self.assertEqual(self.first_line(tid), 'line 0')
                kept, = self.copies()
                self.assertEqual(self.first_line(tid), 'line 0', 'one more start')
                self.assertEqual(self.copies(), [kept])
                # a newer copy of the same transcript does not write over it, nor take it along
                self.store = self.make_store()
                with self.full_disk(self.root):
                    self.store.set_edit(tid, 1, 'newer')
                    self.end(tid)
                self.assertEqual(self.make_store().load(tid).cues[1].text, 'newer')
                self.assertEqual(self.copies(), [kept])
                with REAL_OPEN(os.path.join(self.tmp, 'transcripts-unsaved', kept)) as f:
                    self.assertIn('EDITED', f.read())
                self.make_store().delete([tid])
                self.assertEqual(self.copies(), [])

    def test_so_does_one_with_a_line_that_is_only_there(self):
        for what, change in {
                'one line more': lambda cues: cues.append({**cues[-1], 'recognized': 'ONLY HERE'}),
                'recognized as something else': lambda cues: cues[0].update(recognized='ONLY HERE'),
                'control: the same lines': None}.items():
            with self.subTest(what):
                tid = self.finished(3)
                data = self.on_disk(tid)
                if change is not None:
                    change(data['cues'])
                copy = unsaved_copies.write(self.store._copy_places, tid, json.dumps(data))
                os.utime(copy, (1, 1))
                self.assertEqual(len(self.make_store().load(tid).cues), 3)
                self.assertEqual(len(self.copies()), 0 if change is None else 1)
                unsaved_copies.remove(self.store._copy_places, tid)

    def test_a_copy_that_cannot_be_read_goes_with_its_transcript(self):
        tid = self.finished()
        copy = unsaved_copies.write(self.store._copy_places, tid, '{"id": "')
        self.assertEqual(self.first_line(tid), 'line 0')
        self.assertEqual(len(self.copies()), 1, 'nobody knows what was in it')
        self.assertFalse(os.path.exists(copy), 'not in the way of the next copy')
        self.make_store().delete([tid])
        self.assertEqual(self.copies(), [])

    def test_a_copy_that_was_cut_short(self):
        tid = self.finished()
        copy = self.older_copy_text(tid)
        for text, line in ((copy[:-20], 'line 0'), (copy, 'EDITED')):
            with self.subTest(line):
                folder = self.store._copy_places[0].folder
                os.makedirs(folder, exist_ok=True)
                with REAL_OPEN(os.path.join(folder, f'{tid}.json.tmp'), 'w') as f:
                    f.write(text)
                self.assertEqual(self.first_line(tid), line)
                self.assertEqual(self.copies(), [], 'half a file is nobody\'s text')

    def older_copy_text(self, tid):
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            with REAL_OPEN(self.end(tid)) as f:
                text = f.read()
        unsaved_copies.remove(self.store._copy_places, tid)
        return text

    def test_a_write_cut_short_at_the_next_start_does_not_hide_the_copy(self):
        tid = self.finished()
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            self.end(tid)
        with REAL_OPEN(self.path(tid, '.tmp'), 'w') as f:
            f.write('{"id": "')         # newer than the copy, and half
        self.assertEqual(self.first_line(tid), 'EDITED')

    def test_a_deleted_transcript_leaves_no_copy(self):
        tid = self.finished()
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            copy = self.end(tid)
        self.store.delete([tid])
        self.assertFalse(os.path.exists(copy))
        self.assertEqual(self.make_store().list(), [])

    def test_half_a_copy_is_not_taken(self):
        tid = self.finished()
        folder = os.path.join(self.tmp, 'transcripts-unsaved')
        os.mkdir(folder)
        with open(os.path.join(folder, f'{tid}.json'), 'w') as f:
            f.write('{"id": "')
        self.assertEqual(self.first_line(tid), 'line 0')

    def test_a_folder_of_another_user_is_not_used(self):
        tid = self.finished()
        elsewhere = os.path.join(self.tmp, 'elsewhere')
        os.mkdir(elsewhere)
        os.symlink(elsewhere, os.path.join(self.tmp, 'transcripts-unsaved'))
        with self.full_disk(self.root):
            self.store.set_edit(tid, 0, 'EDITED')
            self.assertEqual(os.path.dirname(self.end(tid)), self.other_disk)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_what_the_user_gives_up_is_given_up(self):
        tid = self.finished()
        with self.full_disk():
            self.store.set_edit(tid, 0, 'EDITED')
            self.store.set_edit(tid, 0, 'EDITED too')
        self.store.discard_unsaved()
        self.store.flush()
        self.assertEqual((self.store.unsaved(), self.saved), ([], [tid]))
        self.assertEqual(self.first_line(tid), 'line 0')

    def test_nothing_unsaved_costs_nothing(self):
        self.finished()
        with mock.patch.object(unsaved_copies, 'write') as write:
            self.assertEqual(self.store.save_copies(), {})
        write.assert_not_called()


@unittest.skipUnless(hasattr(os, 'fork'), 'POSIX')
class Killed(UnsavedCase):
    def test_at_every_step_the_disk_has_a_whole_text(self):
        """Not an exception: the process ends in the middle. tests/fixtures/transcript_kill_probe.py"""
        probe = os.path.join(REPO, 'tests', 'fixtures', 'transcript_kill_probe.py')
        for held in ('free', 'held'):
            with self.subTest(held):
                result = subprocess.run([sys.executable, probe, os.path.join(self.tmp, held), held],
                                        capture_output=True, text=True, timeout=300)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                kills = json.loads(result.stdout.splitlines()[-1])
                self.assertGreaterEqual(len(kills), 6)
                order = ['line 0', 'EDITED', 'EDITED too']
                least = 'line 0' if held == 'free' else 'EDITED'    # what was on the disk before
                for step, text in kills:
                    self.assertIn(text, order[order.index(least):], f'killed at step {step}')
                self.assertEqual(kills[-1][1], 'EDITED too', 'the control: the last kill is after it')


if __name__ == '__main__':
    unittest.main()
