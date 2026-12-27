# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The deletion of a transcript that is cut short (#358): it stays in the list until its last file goes, the
next start finishes it, and nothing goes that the user did not delete.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_deletion -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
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
from whispernib.transcripts import folders, store, unsaved_copies  # noqa: E402
from whispernib.transcripts.store import TranscriptCue  # noqa: E402

TEXT = '貓頭鷹昨天把藍色的鑰匙放進抽屜'
SOUND = b'the sound of it' * 100


class DeletionCase(StoreCase):
    def setUp(self):
        super().setUp()
        self.elsewhere = os.path.join(self.tmp, 'elsewhere')
        self.store = self.make_store()
        self.keep = self.recording('別的錄音')
        self.gone = self.recording(TEXT)
        for path in (*(self.path(self.gone, 'transcript.json' + end) for end in ('.tmp', '.tmp2')),
                     os.path.join(self.elsewhere, f'{self.gone}.json')):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy2(self.path(self.gone, 'transcript.json'), path)
        self.write(self.path(self.gone, 'audio.flac'), SOUND)     # as a program that died while converting
        for path in self.tree():        # written a while ago, as every transcript that is deleted
            os.utime(path, (os.stat(path).st_mtime - 60,) * 2)
        self.neighbour = {name: data for name, data in self.tree().items() if self.keep in name}
        self.assertEqual(len(self.neighbour), 2)

    def make_store(self):
        places = [unsaved_copies.Place(getattr(self, 'elsewhere', '/nowhere'), True)]
        return store.TranscriptStore(self.root, clock=self.clock, monotonic=self.mono, copy_places=places)

    @staticmethod
    def write(path, data):
        with open(path, 'wb') as f:
            f.write(data)

    def path(self, tid, *names):
        return os.path.join(self.root, tid, *names)

    def recording(self, text):
        tid = self.store.create_recording('Program', 'm', 'b').id
        self.store.append_cues(tid, [TranscriptCue(0, 1, text)], 1.0)
        self.write(self.path(tid, 'audio.wav'), SOUND + text.encode())
        self.store.set_audio(tid, 'audio.wav', 1.0)
        self.store.set_status(tid, store.DONE)
        return tid

    def tree(self):
        out = {}
        for top in (self.root, self.elsewhere):
            for folder, _dirs, names in os.walk(top):
                for name in names:
                    with open(os.path.join(folder, name), 'rb') as f:
                        out[os.path.join(folder, name)] = f.read()
        return out

    def left(self):
        """What there is of the deleted one: files, and its folder."""
        return [name for name in self.tree() if self.gone in name] + [
            self.path(self.gone)] * os.path.lexists(self.path(self.gone))

    def check_the_neighbour(self):
        self.assertEqual({n: d for n, d in self.tree().items() if self.keep in n}, self.neighbour)

    def held(self, name):
        real, path = os.remove, self.path(self.gone, name)

        def remove(target, *args, **kwargs):
            if target == path:
                raise PermissionError(13, 'in use', target)
            return real(target, *args, **kwargs)
        return mock.patch.object(os, 'remove', remove)


class Deleted(DeletionCase):
    def test_nothing_is_left(self):
        self.assertGreaterEqual(len(self.left()), 7, 'the control')
        self.assertEqual(self.store.delete([self.gone]), [])
        self.assertEqual(self.left(), [])
        self.check_the_neighbour()

    def test_what_the_program_did_not_put_there_stays(self):
        """An export saved into the folder is the user's: the transcript goes, the file does not."""
        theirs = [self.path(self.gone, name) for name in ('subtitles.srt', 'x_0001.wav')]
        theirs.append(self.path(self.gone, 'a folder', 'a clip.wav'))
        os.makedirs(os.path.dirname(theirs[-1]), exist_ok=True)
        for path in theirs:
            self.write(path, b'theirs')
        for how in ('at once', 'finished by the next start'):
            with self.subTest(how):
                if how == 'at once':
                    self.assertEqual(self.store.delete([self.gone]), [])
                else:
                    with self.held('audio.wav'):
                        self.assertEqual(self.store.delete([self.gone]), [self.gone])
                    self.make_store().list()
                self.assertEqual([path for path in theirs if not os.path.exists(path)], [])
                self.assertEqual([t.id for t in self.make_store().list()], [self.keep])
                for name in ('audio.wav', 'transcript.json', 'transcript.json.tmp', folders.MARK):
                    self.assertFalse(os.path.exists(self.path(self.gone, name)), name)
            self.store = self.make_store()
            self.gone = self.recording(TEXT)
            theirs = [self.path(self.gone, 'subtitles.srt')]
            self.write(theirs[0], b'theirs')

    def test_the_names_the_program_writes_are_the_ones_it_deletes(self):
        self.assertEqual(set(store._AUDIO_NAMES) - set(folders.OURS), set())

    def test_what_is_held_open_keeps_it_in_the_list_with_its_text(self):
        for name in ('audio.wav', 'transcript.json'):
            with self.subTest(name):
                with self.held(name):
                    self.assertEqual(self.store.delete([self.gone]), [self.gone])
                self.assertIsInstance(self.store.delete_error, PermissionError)
                fresh = self.make_store()
                fresh._copies = set()               # looked at before the next start finishes it
                self.assertEqual([c.text for c in fresh.load(self.gone).cues], [TEXT])
                self.assertIn(self.gone, [t.id for t in fresh.list()])
        self.assertEqual(self.store.delete([self.gone]), [])
        self.assertEqual(self.left(), [])

    def copies_held(self):
        """The copy elsewhere cannot be removed."""
        real, copy = os.remove, os.path.join(self.elsewhere, f'{self.gone}.json')

        def remove(target, *args, **kwargs):
            if target == copy:
                raise PermissionError(13, 'in use', target)
            return real(target, *args, **kwargs)
        return mock.patch.object(os, 'remove', remove)

    def test_a_copy_elsewhere_that_stays_keeps_it_in_the_list(self):
        """It was said to be deleted, and its text came back at the next start."""
        for newer in (0, 5):            # the copy is as old as the text, or newer than it
            with self.subTest(newer=newer):
                copy = os.path.join(self.elsewhere, f'{self.gone}.json')
                when = os.stat(self.path(self.gone, 'transcript.json')).st_mtime + newer
                os.utime(copy, (when, when))
                with self.copies_held():
                    self.assertEqual(self.store.delete([self.gone]), [self.gone])
                    self.assertIsInstance(self.store.delete_error, PermissionError)
                    # a start while it is still held: in the list, and nobody takes the copy for new work
                    self.assertIn(self.gone, [t.id for t in self.make_store().list()])
                    self.assertTrue(os.path.exists(self.path(self.gone, folders.MARK)))
                self.assertEqual([t.id for t in self.make_store().list()], [self.keep])
                self.assertEqual(self.left(), [])
                self.check_the_neighbour()
                self.gone = self.recording(TEXT)
                os.makedirs(self.elsewhere, exist_ok=True)
                shutil.copy2(self.path(self.gone, 'transcript.json'),
                             os.path.join(self.elsewhere, f'{self.gone}.json'))
                for path in self.left()[:-1]:
                    os.utime(path, (os.stat(path).st_mtime - 60,) * 2)

    def test_each_operation_that_fails_once(self):
        """Done means that nothing is left and nothing comes back. Everything else is told, and the
        transcript is in the list."""
        kept = os.path.join(self.tmp, 'kept')
        shutil.copytree(self.root, os.path.join(kept, 'transcripts'))
        shutil.copytree(self.elsewhere, os.path.join(kept, 'elsewhere'))
        step, told = 0, 0
        while True:
            step += 1
            for folder in (self.root, self.elsewhere):
                shutil.rmtree(folder, ignore_errors=True)
                shutil.copytree(os.path.join(kept, os.path.basename(folder)), folder)
            count = [0]

            def guard(real):
                def call(*args, **kwargs):
                    count[0] += 1
                    if count[0] == step:
                        raise PermissionError(13, 'in use')
                    return real(*args, **kwargs)
                return call
            made = self.make_store()
            opened = made.load(self.gone)       # noqa: F841 -- the page has it open
            with contextlib.ExitStack() as stack:
                for name in ('open', 'listdir', 'scandir', 'stat', 'lstat', 'remove', 'rmdir'):
                    stack.enter_context(mock.patch.object(os, name, guard(getattr(os, name))))
                failed = made.delete([self.gone])
            with self.subTest(step=step, told=bool(failed)):
                if failed:
                    told += 1
                    self.assertIn(self.gone, [t.id for t in made.list()])
                else:
                    self.assertEqual([t.id for t in self.make_store().list()], [self.keep])
                    self.assertEqual([name for name in self.left() if TEXT.encode() in self.tree().get(name, b'')], [])
                self.check_the_neighbour()
            if count[0] < step:
                break
        self.assertGreater(told, 10, 'the control')

    def test_one_that_is_only_a_copy(self):
        """Never saved in its place: no folder says that it is still there."""
        held = self.store.load(self.gone)       # noqa: F841 -- as one that could not be saved is
        shutil.rmtree(self.path(self.gone))
        with self.copies_held():
            self.assertEqual(self.store.delete([self.gone]), [self.gone])
        self.assertIsInstance(self.store.delete_error, PermissionError)
        self.assertIn(self.gone, [t.id for t in self.store.list()])
        self.assertEqual(self.store.delete([self.gone]), [])
        self.assertEqual(self.left(), [])

    def test_a_place_that_cannot_be_looked_at_counts_as_one_with_a_copy(self):
        for name in ('lstat', 'listdir'):
            real = getattr(os, name)

            def denied(path, *args, **kwargs):
                if path == self.elsewhere:
                    raise PermissionError(13, 'denied', path)
                return real(path, *args, **kwargs)
            with self.subTest(name):
                with mock.patch.object(unsaved_copies.os, name, denied):
                    self.assertEqual(self.store.delete([self.gone]), [self.gone])
                self.assertTrue(os.path.exists(os.path.join(self.elsewhere, f'{self.gone}.json')))
                self.assertIn(self.gone, [t.id for t in self.store.list()])

    def test_a_link_is_not_followed(self):
        theirs = os.path.join(self.tmp, 'theirs')
        os.mkdir(theirs)
        self.write(os.path.join(theirs, 'transcript.json'), b'{}')
        shutil.rmtree(self.path(self.gone))
        os.symlink(theirs, self.path(self.gone))
        self.assertEqual(self.store.delete([self.gone]), [self.gone])
        self.assertEqual(os.listdir(theirs), ['transcript.json'])

    def junction(self, theirs, path):
        """What Windows has beside a link: it leads elsewhere, and os.path.islink says no."""
        os.symlink(theirs, path)
        link, junction = os.path.islink, os.path.isjunction
        return mock.patch.multiple(os.path, islink=lambda p: p != path and link(p),
                                   isjunction=lambda p: p == path or junction(p))

    def theirs(self):
        theirs = os.path.join(self.tmp, 'theirs')
        os.mkdir(theirs)
        self.write(os.path.join(theirs, 'transcript.json'), b'{}')
        self.write(os.path.join(theirs, folders.MARK), b'[]')
        return theirs

    def test_a_junction_is_not_followed(self):
        theirs = self.theirs()
        shutil.rmtree(self.path(self.gone))
        with self.junction(theirs, self.path(self.gone)):
            self.assertEqual(self.store.delete([self.gone]), [self.gone])
            self.assertEqual(folders.finish(self.root, self.store._copy_places), [])
        self.assertEqual(sorted(os.listdir(theirs)), sorted(['transcript.json', folders.MARK]))
        self.assertEqual(os.stat(os.path.join(theirs, folders.MARK)).st_size, 2, 'not written either')

    def test_a_junction_in_the_folder_goes_and_what_it_leads_to_stays(self):
        theirs = self.theirs()
        with self.junction(theirs, self.path(self.gone, 'audio.flac.part')):
            self.assertEqual(self.store.delete([self.gone]), [])
        self.assertEqual(self.left(), [])
        self.assertEqual(sorted(os.listdir(theirs)), sorted(['transcript.json', folders.MARK]))

    def test_a_junction_that_cannot_be_removed_leads_nobody_to_its_target(self):
        """os.walk goes into a junction: it asks only for links. While the junction stays, the files of its
        target can be reached through it, and an empty folder there as well."""
        theirs = self.theirs()
        os.makedirs(os.path.join(theirs, 'folder', 'an empty one'))
        self.write(os.path.join(theirs, 'folder', 'a file'), b'their file, as long as nothing here')
        before = sorted((top, tuple(sorted(names)), tuple(sorted(inner))) for top, inner, names in os.walk(theirs))
        path, real = self.path(self.gone, 'audio.flac.part'), os.remove

        def remove(target, *args, **kwargs):
            if target == path:
                raise PermissionError(13, 'in use', target)
            return real(target, *args, **kwargs)
        with self.junction(theirs, path):
            with mock.patch.object(os, 'remove', remove):
                self.assertEqual(self.store.delete([self.gone]), [self.gone])
                self.assertIsInstance(self.store.delete_error, PermissionError)
                with open(self.path(self.gone, folders.MARK), encoding='ascii') as f:
                    marked = json.load(f)
                self.assertEqual(folders.finish(self.root, self.store._copy_places), [])
            length = os.stat(os.path.join(theirs, 'folder', 'a file')).st_size
            self.assertNotIn(length, [size for size, _time in marked])
            self.assertEqual(len(marked), 2, 'the text and the junction itself')
            self.assertEqual(folders.finish(self.root, self.store._copy_places), [])
        self.assertEqual(self.left(), [])
        self.assertEqual(sorted((top, tuple(sorted(names)), tuple(sorted(inner)))
                                for top, inner, names in os.walk(theirs)), before)

    def test_a_place_for_copies_that_is_a_junction_is_not_used(self):
        theirs = self.theirs()
        copy = os.path.join(theirs, f'{self.gone}.json')
        self.write(copy, b'{}')
        shutil.rmtree(self.elsewhere)
        with self.junction(theirs, self.elsewhere), \
                mock.patch.object(unsaved_copies.os, 'lstat', os.stat):       # lstat calls a junction a folder
            self.assertIsNone(unsaved_copies.write(self.store._copy_places, self.keep, 'text'))
            self.assertEqual(self.store.delete([self.gone]), [])
        self.assertTrue(os.path.exists(copy))


class TheNextStart(DeletionCase):
    def start(self):
        """The list that the user sees."""
        return [t.id for t in self.make_store().list()]

    def cut_short(self, name='audio.wav'):
        with self.held(name):
            self.assertEqual(self.store.delete([self.gone]), [self.gone])

    def test_it_is_finished(self):
        self.cut_short()
        self.assertEqual(self.start(), [self.keep])
        self.assertEqual(self.left(), [])
        self.check_the_neighbour()

    def test_what_is_still_held_waits(self):
        self.cut_short()
        with self.held('audio.wav'):
            self.assertIn(self.gone, self.start())
        self.assertEqual(self.start(), [self.keep])
        self.assertEqual(self.left(), [])

    def test_a_copy_elsewhere_does_not_bring_it_back(self):
        """Killed right after the mark: the copy, and the newer text beside, are still there."""
        folders._mark(self.path(self.gone), self.gone, self.store._copy_places)
        self.assertEqual(self.start(), [self.keep])
        self.assertEqual(self.left(), [])

    def assert_kept(self):
        for when in ('at the next start', 'nor at a later one'):
            self.assertIn(self.gone, self.start(), when)
            self.assertFalse(os.path.exists(self.path(self.gone, folders.MARK)))
            self.assertTrue(os.path.exists(self.path(self.gone, 'audio.wav')), when)

    def test_one_that_was_written_since_is_kept(self):
        """The clock may have gone back since: only that the file is not the one of then counts."""
        copy = os.path.join(self.elsewhere, f'{self.gone}.json')
        edits = {'in its place': self.path(self.gone, 'transcript.json'),
                 'beside it': self.path(self.gone, 'transcript.json.tmp'),
                 'elsewhere': copy, 'elsewhere, without its name yet': copy + '.tmp'}
        for where, path in edits.items():
            for later in (5, -3600):
                with self.subTest(where, later=later):
                    self.cut_short()
                    then = os.stat(self.path(self.gone, folders.MARK)).st_mtime + later
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    if not os.path.exists(path):
                        shutil.copy2(self.path(self.gone, 'transcript.json'), path)
                    os.utime(path, (then, then))
                    self.assert_kept()

    def test_the_same_time_with_another_length_is_another_text(self):
        self.cut_short()
        path = self.path(self.gone, 'transcript.json')
        when = os.stat(path).st_mtime_ns
        with open(path, 'ab') as f:
            f.write(b' ')
        os.utime(path, ns=(when, when))
        self.assert_kept()

    def test_the_time_of_the_mark_itself_is_kept(self):
        """A file system with a time of whole seconds: before or after cannot be told."""
        self.cut_short()
        path, mark = self.path(self.gone, 'transcript.json'), self.path(self.gone, folders.MARK)
        when = os.stat(path).st_mtime_ns
        os.utime(mark, ns=(when, when))
        self.assert_kept()

    def test_a_sound_that_was_put_back_is_kept(self):
        """Any file more than the deletion had seen, or one that had gone already."""
        for name, same in (('audio.wav', False), ('audio.wav', True), ('audio.flac.part', False)):
            with self.subTest(name, same=same):
                kept = os.path.join(self.tmp, 'backup.wav')
                shutil.copy2(self.path(self.gone, 'audio.wav'), kept)
                self.cut_short('transcript.json')
                self.assertFalse(os.path.exists(self.path(self.gone, 'audio.wav')), 'the control')
                shutil.copy2(kept, self.path(self.gone, name))
                if not same:
                    os.utime(self.path(self.gone, name), (1, 1))
                for _ in range(2):
                    self.assertIn(self.gone, self.start())
                    self.assertTrue(os.path.exists(self.path(self.gone, name)))
                shutil.copy2(kept, self.path(self.gone, 'audio.wav'))

    def test_what_comes_while_the_deletion_runs_is_not_taken_along(self):
        real, late = os.remove, self.path(self.gone, 'audio.flac.part')

        def remove(path, *args, **kwargs):
            if path == self.path(self.gone, 'audio.wav'):
                self.write(late, b'late')
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'remove', remove):
            self.assertEqual(self.store.delete([self.gone]), [self.gone])
        self.assertTrue(os.path.exists(late))
        self.assertIn(self.gone, self.start())
        self.assertTrue(os.path.exists(late))

    def test_what_comes_right_after_the_look_is_not_taken_along(self):
        real, late = unsaved_copies.remove, self.path(self.gone, 'audio.flac.part')
        opened = self.store.load(self.gone)     # noqa: F841 -- puts the text beside it in its place
        text = os.stat(self.path(self.gone, 'transcript.json')).st_ino

        def remove(*args, **kwargs):
            self.write(late, b'late')
            return real(*args, **kwargs)
        with mock.patch.object(unsaved_copies, 'remove', remove):
            self.assertEqual(self.store.delete([self.gone]), [self.gone])
        self.assertEqual(os.stat(self.path(self.gone, 'transcript.json')).st_ino, text,
                         'the text was not removed and written again')
        self.assertIn(self.gone, self.start())
        self.assertTrue(os.path.exists(late))

    def test_a_mark_that_cannot_be_read_now_waits(self):
        import builtins
        self.cut_short()
        real, mark = builtins.open, self.path(self.gone, folders.MARK)

        def held(path, *args, **kwargs):
            if path == mark:
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        before = self.tree()
        with mock.patch.object(builtins, 'open', held):
            folders.finish(self.root, [])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.start(), [self.keep])

    def test_when_it_cannot_be_decided_it_is_kept(self):
        for content in (b'', b'[[1, 2', b'{}', b'null', b'\xff', b'[1]', b'[]'):
            with self.subTest(content):
                self.cut_short()
                self.write(self.path(self.gone, folders.MARK), content)
                self.assert_kept()

    def test_the_mark_holds_numbers_and_no_text(self):
        self.cut_short()
        with open(self.path(self.gone, folders.MARK), encoding='ascii') as f:
            texts = json.load(f)
        self.assertGreaterEqual(len(texts), 1)
        self.assertTrue(all(type(n) is int for text in texts for n in text), texts)

    def test_once_the_page_has_looked_the_worker_of_the_start_leaves_transcripts_alone(self):
        """The page can hold a change that is not written yet, and nobody would tell it."""
        self.cut_short()
        with self.held('audio.wav'):
            page = self.make_store()
            self.assertIn(self.gone, [t.id for t in page.list()])
        opened = page.load(self.gone)
        with mock.patch('builtins.open', side_effect=OSError(28, 'No space left on device')):
            page.set_edit(self.gone, 0, 'EDITED')
        self.assertEqual((page.unsaved(), opened.cues[0].edited), ([self.gone], 'EDITED'))
        before = self.tree()
        self.assertEqual(folders.finish(self.root, page._copy_places, at_start=True), [])
        self.assertEqual(self.tree(), before, 'the sound as well')
        page.retry()
        self.assertIn(self.gone, self.start())
        self.assertEqual(self.on_disk(self.gone)['cues'][0]['edited'], 'EDITED')

    def test_the_worker_of_the_start_finishes_it_when_the_page_was_not_open(self):
        self.cut_short()
        folders._looked.clear()                     # another run of the program
        folders.finish(self.root, self.store._copy_places, at_start=True)
        self.assertEqual(self.left(), [])

    def test_one_that_breaks_does_not_stop_the_others(self):
        self.cut_short()
        real, seen = folders._delete, []

        def breaks(folder, tid, *args):
            seen.append(tid)
            if len(seen) == 1:
                raise ValueError('something else')
            return real(folder, tid, *args)
        folders._mark(self.path(self.keep), self.keep, self.store._copy_places)
        with mock.patch.object(folders, '_delete', breaks):
            folders.finish(self.root, self.store._copy_places)
        self.assertEqual(sorted(seen), sorted([self.keep, self.gone]))
        self.assertTrue(os.path.exists(self.path(seen[0], 'audio.wav')))
        self.assertFalse(os.path.exists(self.path(seen[1])))

    def test_when_nothing_says_whether_it_was_written_it_waits(self):
        self.cut_short()
        real, path = os.lstat, self.path(self.gone, 'transcript.json')

        def held(target, *args, **kwargs):
            if target == path:
                raise PermissionError(13, 'in use', target)
            return real(target, *args, **kwargs)
        before = self.tree()
        with mock.patch.object(folders.os, 'lstat', held):
            folders.finish(self.root, [])
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.start(), [self.keep])

    def test_an_edit_in_the_program_is_such_a_change(self):
        self.cut_short()
        self.store.set_edit(self.gone, 0, 'EDITED')
        self.assertIn(self.gone, self.start())
        self.assertEqual(self.on_disk(self.gone)['cues'][0]['edited'], 'EDITED')

    def test_a_folder_that_nobody_deleted_is_reported_and_left_alone(self):
        os.remove(self.path(self.gone, 'transcript.json'))
        shutil.rmtree(self.elsewhere)
        before = self.tree()
        self.assertEqual(folders.finish(self.root, []), [self.path(self.gone)])
        self.assertEqual(self.start(), [self.keep])
        self.assertEqual(self.tree(), before)

    def test_what_is_no_transcript_is_left_alone(self):
        for name in ('Notes', '.hidden'):
            os.mkdir(os.path.join(self.root, name))
            self.write(os.path.join(self.root, name, folders.MARK), b'')
        self.assertEqual(folders.finish(self.root, []), [])
        self.assertEqual(folders.finish(os.path.join(self.tmp, 'not there'), []), [])
        self.assertTrue(os.path.exists(os.path.join(self.root, 'Notes', folders.MARK)))


@unittest.skipUnless(hasattr(os, 'fork'), 'POSIX')
class Killed(DeletionCase):
    def test_at_every_step_it_is_in_the_list_or_is_finished(self):
        """Processes that really end (os._exit) before each operation: tests/fixtures/transcript_deletion_kill_probe.py"""
        kept, results = os.path.join(self.tmp, 'kept'), os.path.join(self.tmp, 'results')
        os.mkdir(kept)
        os.rename(self.root, os.path.join(kept, 'transcripts'))
        os.rename(self.elsewhere, os.path.join(kept, 'elsewhere'))
        probe = os.path.join(REPO, 'tests', 'fixtures', 'transcript_deletion_kill_probe.py')
        run = subprocess.run([sys.executable, probe, kept, self.gone, results],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertGreaterEqual(int(run.stdout), 10, 'the control: that many were killed')
        neighbour = sorted(self.neighbour.values())
        for step in range(1, int(run.stdout) + 1):
            with self.subTest(step=step):
                self.root = os.path.join(results, str(step), 'transcripts')
                self.elsewhere = os.path.join(results, str(step), 'elsewhere')
                listed = os.path.exists(self.path(self.gone, 'transcript.json'))
                marked = os.path.exists(self.path(self.gone, folders.MARK))
                empty = os.path.isdir(self.path(self.gone)) and not os.listdir(self.path(self.gone))
                self.assertTrue(listed or marked or empty, 'nothing is left that no list shows')
                self.assertEqual(folders.finish(self.root, [unsaved_copies.Place(self.elsewhere, True)]),
                                 [])
                if step == 1:
                    self.assertTrue(listed, 'before the mark: nothing has happened')
                elif not empty:
                    self.assertEqual(self.left(), [])
                self.assertEqual(sorted(d for n, d in self.tree().items() if self.keep in n), neighbour)


if __name__ == '__main__':
    unittest.main()
