# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.store, format 2 (#216): a recording's transcript keeps its sound in its own folder.
A file transcript is written byte for byte as before.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_store_recordings -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import json
import os
import shutil
import unittest
import uuid
import weakref
from unittest import mock

from test_transcript_store import StoreCase, TranscriptCue, store

# The file a transcript of a file was written as before format 2 existed (origin/main).
PINNED_FILE_TRANSCRIPT = '''{
 "id": "f4240-01234567",
 "created": 1000.0,
 "source_path": @PATH@,
 "source_name": "meeting 會議.mp4",
 "source_size": 1234,
 "source_mtime": 1700000000.0,
 "duration_s": 60.0,
 "model": "ggml-small.bin",
 "backend": "whisper.cpp",
 "status": "failed",
 "error": "boom",
 "processed_s": 3.0,
 "cues": [
  {
   "start": 0.0,
   "end": 1.5,
   "recognized": "你好",
   "edited": null
  },
  {
   "start": 1.5,
   "end": 3.0,
   "recognized": "second",
   "edited": "Second."
  }
 ],
 "drafts": {
  "0": "你好嗎"
 },
 "format": 1
}'''


class FileTranscriptsUnchanged(StoreCase):
    def test_a_file_transcript_is_written_byte_for_byte_as_before(self):
        os.utime(self.source, (1700000000.0, 1700000000.0))
        fixed = uuid.UUID('01234567-0000-4000-8000-000000000000')
        with mock.patch.object(store.uuid, 'uuid4', return_value=fixed):
            t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(0.0, 1.5, '你好'),
                                      TranscriptCue(1.5, 3.0, 'second')], 3.0)
        self.store.set_edit(t.id, 1, 'Second.')
        self.store.set_draft(t.id, 0, '你好嗎')
        self.store.set_status(t.id, store.FAILED, 'boom')
        with open(os.path.join(self.root, t.id, 'transcript.json'), 'rb') as f:
            written = f.read()
        expected = PINNED_FILE_TRANSCRIPT.replace(
            '@PATH@', json.dumps(self.source, ensure_ascii=False))
        self.assertEqual(written, expected.replace('\n', os.linesep).encode('utf-8'))


class RecordingCase(StoreCase):
    def record(self, name='Weekly 週會'):
        return self.store.create_recording(name, os.path.join('some', 'ggml-small.bin'),
                                           'whisper.cpp')

    def sound(self, tid, name='audio.wav'):
        """Put a sound file into the recording's folder, as the writer does."""
        path = os.path.join(self.store.folder(tid), name)
        with open(path, 'wb') as f:
            f.write(b'RIFF')
        return path


class Format2(RecordingCase):
    def test_format_2_round_trip(self):
        t = self.record()
        self.assertEqual((t.kind, t.status, t.audio, t.source_path, t.model),
                         (store.KIND_RECORDING, store.RECORDING, None, '', 'ggml-small.bin'))
        path = self.sound(t.id)
        self.store.set_audio(t.id, 'audio.wav', 12.5)
        self.store.append_cues(t.id, [TranscriptCue(0.0, 1.5, '你好')], 2.0,
                               sentence=(0.0, 2.0))
        self.store.append_cues(t.id, [TranscriptCue(3.0, 4.0, 'a'), TranscriptCue(4.0, 5.0, 'b')],
                               5.0, sentence=(3.0, 5.0))
        self.store.set_status(t.id, store.DONE)
        data = self.on_disk(t.id)
        self.assertEqual(data['format'], 2)
        self.assertNotIn('source_path', data)
        self.assertEqual((data['kind'], data['audio'], data['reviewed_s']),
                         ('recording', 'audio.wav', 0.0))
        self.assertEqual(data['pending'], [[0.0, 2.0, 0, 1], [3.0, 5.0, 1, 3]])
        back = self.make_store().load(t.id)
        self.assertEqual(back, t)
        self.assertEqual(back.source_path, path)
        self.assertEqual(back.duration_s, 12.5)

    def test_the_mark_of_live_text(self):
        t = self.record()
        self.assertFalse(self.make_store().load(t.id).live_text)
        self.store.mark_live_text(t.id)
        self.assertTrue(self.make_store().load(t.id).live_text, 'on the disk at once')
        data = self.on_disk(t.id)
        del data['live_text']                       # a recording from before the field existed
        self.assertFalse(store.Transcript.from_json(data).live_text)
        file = self.create()
        with self.assertRaises(ValueError):
            self.store.mark_live_text(file.id)
        self.assertNotIn('live_text', self.on_disk(file.id))

    def test_a_running_recording_read_from_disk_is_interrupted(self):
        t = self.record()
        self.assertEqual(self.on_disk(t.id)['status'], 'recording')
        self.assertEqual(self.make_store().load(t.id).status, store.INTERRUPTED)
        self.assertEqual(self.store.load(t.id).status, store.RECORDING)

    def test_the_present_reader_refuses_format_2(self):
        def format_1_reader(data):              # the version check of origin/main
            if not isinstance(data, dict) or data['format'] > 1:
                raise ValueError('unsupported transcript format')

        t = self.record()
        with self.assertRaises(ValueError):
            format_1_reader(self.on_disk(t.id))

    def test_an_audio_name_that_leaves_the_folder_is_refused(self):
        t = self.record()
        for name in ('../x.wav', 'a/b.wav', 'a\\b.wav', '..', ''):
            with self.assertRaises(ValueError):
                self.store.set_audio(t.id, name, 1.0)
        data = self.on_disk(t.id)
        data['audio'] = '../x.wav'
        with self.assertRaises(ValueError):
            store.Transcript.from_json(data)

    def test_the_sound_is_the_recordings_own(self):
        t = self.record()
        self.assertEqual(self.store.source_state(t), 'missing')
        self.sound(t.id)
        self.store.set_audio(t.id, 'audio.wav', 1.0)
        self.assertEqual(self.store.source_state(t), 'ok')
        self.assertFalse(self.store.relocate(t.id, self.source, 1.0))
        os.remove(t.source_path)
        self.assertEqual(self.store.source_state(t), 'missing')

    def test_relocate_never_moves_a_recording_to_another_file(self):
        t = self.record()
        self.store.set_audio(t.id, 'audio.wav', 1.0)
        empty = os.path.join(self.tmp, 'empty.wav')     # the size a recording is stored with
        open(empty, 'wb').close()
        self.assertFalse(self.store.relocate(t.id, empty, 1.0))
        self.assertEqual(t.source_path, os.path.join(self.store.folder(t.id), 'audio.wav'))

    @unittest.skipIf(os.name == 'nt', 'a folder mode means nothing on Windows')
    def test_only_the_user_can_read_the_folder(self):
        os.makedirs(self.root)
        self.addCleanup(os.umask, os.umask(0o277))     # takes the owner's write bit from mkdir
        t = self.record()
        self.assertEqual(os.stat(self.store.folder(t.id)).st_mode & 0o777, 0o700)


class Review(RecordingCase):
    def reviewable(self):
        t = self.record()
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'one'), TranscriptCue(1, 2, 'two')], 2.0,
                               sentence=(0.0, 2.0))
        self.store.append_cues(t.id, [TranscriptCue(2, 3, 'three'), TranscriptCue(3, 4, 'four')],
                               4.0, sentence=(2.0, 4.0))
        self.store.append_cues(t.id, [TranscriptCue(4, 5, 'five'), TranscriptCue(5, 6, 'six')], 6.0,
                               sentence=(4.0, 6.0))
        self.store.set_status(t.id, store.DONE)
        return t

    TEXTS = {0: 'ONE', 1: 'TWO', 2: 'THREE', 3: 'FOUR', 4: ' ', -1: 'neg', 6: 'past'}

    def test_review_keeps_edits_drafts_and_the_busy_line(self):
        t = self.reviewable()
        self.store.set_edit(t.id, 0, 'mine')
        self.store.set_draft(t.id, 1, 'typing')
        changed = self.store.review(t.id, self.TEXTS, 4.0, busy={2})
        self.assertEqual(changed, [3])
        self.assertEqual([c.recognized for c in t.cues],
                         ['one', 'two', 'three', 'FOUR', 'five', 'six'])
        self.assertEqual(t.cues[0].edited, 'mine')
        data = self.on_disk(t.id)
        self.assertEqual((data['reviewed_s'], data['pending']), (4.0, [[4.0, 6.0, 4, 6]]))
        self.assertEqual(data['cues'][3]['recognized'], 'FOUR')

    def test_review_twice_gives_the_same(self):
        t = self.reviewable()
        self.assertEqual(self.store.review(t.id, self.TEXTS, 4.0), [0, 1, 2, 3])
        first = self.on_disk(t.id)
        self.assertEqual(self.store.review(t.id, self.TEXTS, 4.0), [])
        self.assertEqual(self.on_disk(t.id), first)
        self.store.review(t.id, {}, 2.0)                    # a late, older window
        self.assertEqual(t.reviewed_s, 4.0)

    def test_review_never_changes_count_or_times(self):
        t = self.reviewable()
        times = [(c.start, c.end) for c in t.cues]
        self.store.review(t.id, self.TEXTS, 6.0)
        self.assertEqual([(c.start, c.end) for c in t.cues], times)
        self.assertEqual(t.pending, [])


class Delete(RecordingCase):
    def test_a_folder_that_cannot_be_removed_is_reported_and_stays(self):
        stays, goes = self.record(), self.create()
        self.store.set_status(stays.id, store.DONE)
        real = shutil.rmtree

        def rmtree(path, ignore_errors=False):
            if not path.endswith(stays.id):
                return real(path, ignore_errors=ignore_errors)
            os.remove(os.path.join(path, 'transcript.json'))        # removed only in part
            raise PermissionError(13, 'in use', path)

        with mock.patch.object(store.shutil, 'rmtree', rmtree):
            self.assertEqual(self.store.delete([stays.id, goes.id]), [stays.id])
        self.assertIsInstance(self.store.delete_error, PermissionError)
        self.assertEqual([t.id for t in self.store.list()], [stays.id])
        self.assertEqual([t.id for t in self.make_store().list()], [stays.id])      # next start
        self.assertEqual(self.store.delete([stays.id]), [])
        self.assertIsNone(self.store.delete_error)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_program_killed_during_a_deletion_leaves_no_sound(self):           # #354
        class Killed(BaseException):
            pass

        def rmtree(path, ignore_errors=False):
            os.remove(os.path.join(path, 'transcript.json'))
            raise Killed()
        other, goes = self.record(), self.record()
        for t in (other, goes):
            self.store.set_status(t.id, store.DONE)
            with open(os.path.join(self.root, t.id, 'audio.wav'), 'wb') as f:
                f.write(b'the sound')
        with mock.patch.object(store.shutil, 'rmtree', rmtree), self.assertRaises(Killed):
            self.store.delete([goes.id])
        again = self.make_store()
        self.assertEqual([t.id for t in again.list()], [other.id])
        os.makedirs(os.path.join(self.root, '.deleting-of the user'))
        self.assertEqual(store.finish_deletions(self.root), 0)
        self.assertEqual(sorted(os.listdir(self.root)), sorted(['.deleting-of the user', other.id]))
        self.assertTrue(os.path.exists(os.path.join(self.root, other.id, 'audio.wav')))
        self.assertEqual(store.finish_deletions(os.path.join(self.root, 'none')), 0)

    def test_delete_audio_keeps_the_text(self):
        t = self.record()
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'kept')], 1.0)
        for name in ('audio.wav', 'audio.flac', 'audio.flac.part'):
            self.sound(t.id, name)
        self.store.set_audio(t.id, 'audio.flac', 1.0)
        self.assertFalse(self.store.delete_audio(t.id))             # still recording
        self.store.set_status(t.id, store.DONE)
        self.assertTrue(self.store.delete_audio(t.id))
        self.assertEqual(os.listdir(self.store.folder(t.id)), ['transcript.json'])
        back = self.make_store().load(t.id)
        self.assertEqual((back.audio, back.source_path, back.cues[0].text), (None, '', 'kept'))
        self.assertEqual(self.store.source_state(t), 'missing')

    def test_audio_that_cannot_be_removed_stays_named(self):
        t = self.record()
        self.sound(t.id)
        self.store.set_audio(t.id, 'audio.wav', 1.0)
        self.store.set_status(t.id, store.DONE)
        with mock.patch.object(store.os, 'remove', side_effect=PermissionError):
            self.assertFalse(self.store.delete_audio(t.id))
        data = self.on_disk(t.id)
        self.assertEqual((data['audio'], data['audio_removed']), ('audio.wav', False))

    def test_the_mark_is_on_the_disk_before_a_file_goes_and_stays(self):
        t = self.record()
        self.sound(t.id)
        self.store.set_audio(t.id, 'audio.wav', 1.0)
        self.store.set_status(t.id, store.DONE)
        self.assertIs(self.on_disk(t.id)['audio_removed'], False)
        seen, real = [], os.remove

        def remove(path):
            data = self.on_disk(t.id)
            seen.append((data['audio'], data['audio_removed']))
            return real(path)

        with mock.patch.object(store.os, 'remove', remove):
            self.assertTrue(self.store.delete_audio(t.id))
        self.assertEqual(set(seen), {('audio.wav', True)})
        data = self.on_disk(t.id)
        self.assertEqual((data['audio'], data['audio_removed']), (None, True))
        self.assertTrue(self.make_store().load(t.id).audio_removed)

    def test_sound_that_is_named_again_is_not_marked(self):
        t = self.record()
        self.store.set_status(t.id, store.DONE)
        self.assertTrue(self.store.delete_audio(t.id))
        path = self.sound(t.id)
        self.store.set_audio(t.id, 'audio.wav', 1.0)
        self.assertIs(self.on_disk(t.id)['audio_removed'], False)
        self.assertFalse(self.store.finish_audio_removal(t.id))
        self.assertTrue(os.path.isfile(path))

    def test_a_file_without_the_mark_is_read(self):
        t = self.record()
        data = self.on_disk(t.id)
        del data['audio_removed']
        self.assertIs(store.Transcript.from_json(data).audio_removed, False)

    def test_delete_audio_never_touches_the_users_file(self):
        t = self.create()
        self.assertFalse(self.store.delete_audio(t.id))
        self.assertFalse(self.store.finish_audio_removal(t.id))
        self.assertNotIn('audio_removed', self.on_disk(t.id))
        self.assertTrue(os.path.isfile(self.source))


class Coalescing(RecordingCase):
    """At most one write of a running recording in 10 s. The timers' `timeout` is emitted by
    hand: what a timer writes is what is under test, not Qt's clock."""

    def written(self, tid):
        return len(self.on_disk(tid)['cues'])

    def append(self, tid):
        self.store.append_cues(tid, [TranscriptCue(0, 1, 'a')], 1.0, sentence=(0.0, 1.0))

    def test_writes_at_most_every_10_s_while_recording(self):
        t = self.record()                                   # written at 0
        self.mono.now = 4.0
        self.append(t.id)
        self.store.review(t.id, {0: 'b'}, 1.0)
        self.store.set_draft(t.id, 0, 'typing')
        self.assertEqual(self.written(t.id), 0)
        self.assertTrue(self.store._recording_timer.isActive())
        self.assertEqual(self.store._recording_timer.interval(), 6000)
        self.mono.now = 9.9
        self.append(t.id)
        self.assertEqual(self.written(t.id), 0)
        self.mono.now = 10.0
        self.append(t.id)
        self.assertEqual(self.written(t.id), 3)

    def test_a_held_back_recording_is_written_by_its_timer(self):
        t = self.record()
        self.mono.now = 4.0
        self.append(t.id)
        self.store._recording_timer.timeout.emit()
        self.assertEqual(self.written(t.id), 1)

    def test_the_timer_of_a_file_job_leaves_the_recording(self):
        running = self.create()
        self.store.set_status(running.id, store.RUNNING)
        t = self.record()
        self.mono.now = 0.5
        self.append(t.id)
        self.store.append_cues(running.id, [TranscriptCue(0, 1, 'f')], 1.0)
        self.assertLessEqual(self.store._timer.interval(), store.SAVE_INTERVAL_S * 1000)
        self.store._timer.timeout.emit()
        self.assertEqual((self.written(running.id), self.written(t.id)), (1, 0))
        self.store.flush()
        self.assertEqual(self.written(t.id), 1)

    def test_an_edit_and_a_status_change_write_at_once(self):
        t = self.record()
        self.mono.now = 1.0
        self.append(t.id)
        self.store.set_edit(t.id, 0, 'mine')
        self.assertEqual(self.written(t.id), 1)
        self.append(t.id)
        self.store.set_status(t.id, store.DONE)
        self.assertEqual(self.written(t.id), 2)

    def test_the_review_of_a_finished_recording_writes_at_once(self):
        t = self.record()
        self.append(t.id)
        self.store.set_status(t.id, store.DONE)
        self.store.review(t.id, {0: 'b'}, 1.0)
        self.assertEqual(self.on_disk(t.id)['cues'][0]['recognized'], 'b')


class Lifetime(StoreCase):
    def test_the_timers_do_not_keep_a_store_alive(self):
        made = store.TranscriptStore(root=self.root)
        alive = weakref.ref(made)
        del made
        gc.collect()
        self.assertIsNone(alive())


if __name__ == '__main__':
    unittest.main()
