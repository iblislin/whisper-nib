# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.store: the transcript JSON model and the single writer behind it (#14, plan Task 4).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_store -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import gc
import json
import os
import shutil
import sys
import tempfile
import time
import tracemalloc
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')    # a QApplication needs a platform

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter.transcripts import store  # noqa: E402
from whisperwriter.transcripts.store import TranscriptCue  # noqa: E402

# A QApplication, never a QCoreApplication: see tests/test_transcript_job.py.
_APP = QApplication.instance() or QApplication([])


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class StoreCase(unittest.TestCase):
    """A store over a temp folder and a source file that really exists."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.root = os.path.join(self.tmp, 'transcripts')
        self.source = os.path.join(self.tmp, 'meeting 會議.mp4')
        with open(self.source, 'wb') as f:
            f.write(b'x' * 1234)
        self.clock = FakeClock()
        self.mono = FakeClock(0.0)
        self.store = self.make_store()

    def make_store(self):
        return store.TranscriptStore(self.root, clock=self.clock, monotonic=self.mono)

    def create(self, **kw):
        args = dict(source_path=self.source, duration_s=60.0, model='ggml-small.bin',
                    backend='whisper.cpp')
        args.update(kw)
        return self.store.create(**args)

    def on_disk(self, tid):
        with open(os.path.join(self.root, tid, 'transcript.json'), encoding='utf-8') as f:
            return json.load(f)


class Basics(StoreCase):
    def test_create_lists_newest_first(self):
        a = self.create()
        self.clock.now += 10
        b = self.create()
        self.clock.now += 10
        c = self.create()
        self.assertEqual([t.id for t in self.store.list()], [c.id, b.id, a.id])
        # a fresh store (the next start) sees the same order
        self.assertEqual([t.id for t in self.make_store().list()], [c.id, b.id, a.id])

    def test_roundtrip_json(self):
        t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(0.0, 1.5, '你好'),
                                      TranscriptCue(1.5, 3.0, 'second')], 3.0)
        self.store.set_edit(t.id, 1, 'Second.')
        self.store.set_draft(t.id, 0, '你好嗎')
        self.store.set_status(t.id, store.DONE)
        back = store.Transcript.from_json(json.loads(json.dumps(t.to_json())))
        self.assertEqual(back, t)
        fresh = self.make_store().load(t.id)
        self.assertEqual(fresh, t)
        self.assertEqual(fresh.drafts, {0: '你好嗎'})
        self.assertEqual(fresh.cues[1].text, 'Second.')

    def test_create_records_the_source_and_the_model_label(self):
        t = self.create(model=os.path.join('some', 'dir', 'ggml-small.bin'))
        self.assertEqual(t.source_name, 'meeting 會議.mp4')
        self.assertEqual(t.source_size, 1234)
        self.assertEqual(t.source_mtime, os.stat(self.source).st_mtime)
        self.assertEqual(t.model, 'ggml-small.bin')      # basename, never the full path
        self.assertEqual(t.backend, 'whisper.cpp')
        self.assertEqual(t.status, store.QUEUED)
        self.assertEqual(self.on_disk(t.id)['format'], store.FORMAT)

    def test_a_windows_model_path_is_reduced_to_its_basename(self):
        self.assertEqual(self.create(model='C:\\Users\\x\\models\\ggml-small.bin').model,
                         'ggml-small.bin')
        self.assertEqual(self.create(model='large-v3').model, 'large-v3')

    def test_cue_text_and_as_cue(self):
        try:
            from whisperwriter.transcripts import subtitles  # noqa: F401
        except ImportError:   # Task 1 lives in another branch until the merge
            module = type(sys)('whisperwriter.transcripts.subtitles')
            module.Cue = collections.namedtuple('Cue', 'start end text')
            sys.modules['whisperwriter.transcripts.subtitles'] = module
            self.addCleanup(sys.modules.pop, 'whisperwriter.transcripts.subtitles', None)
        c = TranscriptCue(1.0, 2.0, 'raw')
        self.assertEqual(c.text, 'raw')
        c.edited = 'fixed'
        self.assertEqual(c.text, 'fixed')
        cue = c.as_cue()
        self.assertEqual((cue.start, cue.end, cue.text), (1.0, 2.0, 'fixed'))

    def test_unknown_id_raises_and_unsafe_id_is_refused(self):
        with self.assertRaises(KeyError):
            self.store.load('nope')
        with self.assertRaises(KeyError):
            self.store.load('../../etc')
        victim = os.path.join(self.tmp, 'victim')
        os.makedirs(victim)
        self.store.delete(['../victim'])
        self.assertTrue(os.path.isdir(victim))


class Edits(StoreCase):
    def test_append_does_not_overwrite_an_edit(self):
        t = self.create()
        self.store.set_status(t.id, store.RUNNING)
        self.store.append_cues(t.id, [TranscriptCue(0, 2, 'one')], 2.0)
        self.store.set_edit(t.id, 0, 'ONE')
        self.store.append_cues(t.id, [TranscriptCue(2, 4, 'two')], 4.0)
        self.store.flush()
        back = self.make_store().load(t.id)
        self.assertEqual([c.text for c in back.cues], ['ONE', 'two'])
        self.assertEqual(back.cues[0].recognized, 'one')
        self.assertEqual(back.processed_s, 4.0)

    def test_edit_back_to_recognized_clears_edited(self):
        t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(0, 2, 'one')], 2.0)
        self.store.set_edit(t.id, 0, 'ONE')
        self.assertEqual(self.on_disk(t.id)['cues'][0]['edited'], 'ONE')
        self.store.set_edit(t.id, 0, 'one')
        self.assertIsNone(self.on_disk(t.id)['cues'][0]['edited'])
        self.assertEqual(self.make_store().load(t.id).cues[0].text, 'one')

    def test_an_edit_is_written_at_once_even_while_running(self):
        t = self.create()
        self.store.set_status(t.id, store.RUNNING)
        self.store.append_cues(t.id, [TranscriptCue(0, 2, 'one')], 2.0)
        self.store.set_edit(t.id, 0, 'ONE')
        self.assertEqual(self.on_disk(t.id)['cues'][0]['edited'], 'ONE')

    def test_draft_set_and_cleared(self):
        t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(0, 2, 'one')], 2.0)
        self.store.set_draft(t.id, 0, 'typing')
        self.assertEqual(self.make_store().load(t.id).drafts, {0: 'typing'})
        self.store.set_draft(t.id, 0, None)
        self.assertEqual(self.make_store().load(t.id).drafts, {})

    def test_bad_cue_index_raises(self):
        t = self.create()
        with self.assertRaises(IndexError):
            self.store.set_edit(t.id, 0, 'x')

    def test_signals(self):
        t = self.create()
        seen = []
        self.store.transcriptChanged.connect(seen.append)
        lists = []
        self.store.listChanged.connect(lambda: lists.append(1))
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'a')], 1.0)
        self.store.set_edit(t.id, 0, 'b')
        self.store.set_status(t.id, store.DONE)
        self.assertEqual(seen, [t.id] * 3)
        self.assertEqual(lists, [1])         # a status change moves a row of the list
        self.store.delete([t.id])
        self.assertEqual(lists, [1, 1])


class Coalescing(StoreCase):
    def running(self):
        t = self.create()
        self.store.set_status(t.id, store.RUNNING)
        return t

    def test_appends_inside_the_interval_are_not_each_written(self):
        t = self.running()
        self.mono.now += store.SAVE_INTERVAL_S + 1       # the last write is long ago
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'a')], 1.0)
        self.assertEqual(len(self.on_disk(t.id)['cues']), 1)       # written at once
        self.mono.now += 0.5
        self.store.append_cues(t.id, [TranscriptCue(1, 2, 'b')], 2.0)
        self.assertEqual(len(self.on_disk(t.id)['cues']), 1)       # held back
        self.mono.now += store.SAVE_INTERVAL_S
        self.store.append_cues(t.id, [TranscriptCue(2, 3, 'c')], 3.0)
        self.assertEqual(len(self.on_disk(t.id)['cues']), 3)       # one write carries all

    def test_a_held_back_write_lands_on_its_own(self):
        t = self.running()
        self.mono.now += 0.1
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'a')], 1.0)
        self.assertEqual(self.on_disk(t.id)['cues'], [])
        loop = QEventLoop()
        QTimer.singleShot(int(store.SAVE_INTERVAL_S * 1000) + 20_000, loop.quit)   # the limit
        poll = QTimer()
        poll.setInterval(20)
        poll.timeout.connect(lambda: loop.quit() if self.on_disk(t.id)['cues'] else None)
        poll.start()
        started = time.monotonic()
        loop.exec()
        poll.stop()
        self.assertEqual(len(self.on_disk(t.id)['cues']), 1)
        # On its own, about SAVE_INTERVAL_S after the append: the time itself, with room above
        # for a stall of the process (the wait above runs to its own limit, far later).
        self.assertLess(time.monotonic() - started, store.SAVE_INTERVAL_S + 2.0)

    def test_flush_writes_what_is_held_back(self):
        t = self.running()
        self.mono.now += 0.1
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'a')], 1.0)
        self.store.flush()
        self.assertEqual(len(self.on_disk(t.id)['cues']), 1)

    def test_a_status_change_writes_at_once(self):
        t = self.running()
        self.mono.now += 0.1
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'a')], 1.0)
        self.store.set_status(t.id, store.DONE)
        on_disk = self.on_disk(t.id)
        self.assertEqual((on_disk['status'], len(on_disk['cues'])), (store.DONE, 1))

    def test_writes_are_atomic_and_leave_no_temp_file(self):
        t = self.create()
        self.store.set_status(t.id, store.DONE)
        self.assertEqual(sorted(os.listdir(os.path.join(self.root, t.id))), ['transcript.json'])


class Restart(StoreCase):
    def test_running_on_disk_loads_as_interrupted(self):
        t = self.create()
        self.store.set_status(t.id, store.RUNNING)
        self.store.append_cues(t.id, [TranscriptCue(0, 2, 'done sentence')], 2.0)
        self.store.flush()
        fresh = self.make_store()
        self.assertEqual(fresh.load(t.id).status, store.INTERRUPTED)
        self.assertEqual([x.status for x in fresh.list()], [store.INTERRUPTED])
        self.assertEqual(fresh.load(t.id).cues[0].text, 'done sentence')
        self.assertEqual(fresh.load(t.id).processed_s, 2.0)

    def test_queued_on_disk_loads_as_interrupted(self):
        t = self.create()
        self.assertEqual(self.make_store().load(t.id).status, store.INTERRUPTED)

    def test_finished_statuses_are_kept(self):
        for status in (store.DONE, store.FAILED, store.CANCELLED):
            t = self.create()
            self.store.set_status(t.id, status, error='boom' if status == store.FAILED else None)
            back = self.make_store().load(t.id)
            self.assertEqual(back.status, status)
        self.assertEqual(back.error, None)

    def test_a_live_status_of_this_store_is_not_reported_as_interrupted(self):
        t = self.create()
        self.store.set_status(t.id, store.RUNNING)
        self.assertEqual(self.store.load(t.id).status, store.RUNNING)
        self.assertEqual(self.store.list()[0].status, store.RUNNING)

    def test_corrupt_file_is_skipped(self):
        good = self.create()
        bad = os.path.join(self.root, 'deadbeef')
        os.makedirs(bad)
        with open(os.path.join(bad, 'transcript.json'), 'w', encoding='utf-8') as f:
            f.write('{ not json')
        wrong = os.path.join(self.root, 'cafe')
        os.makedirs(wrong)
        with open(os.path.join(wrong, 'transcript.json'), 'w', encoding='utf-8') as f:
            json.dump({'format': store.FORMAT, 'id': 'cafe'}, f)      # fields missing
        os.makedirs(os.path.join(self.root, 'empty-folder'))
        self.assertEqual([t.id for t in self.make_store().list()], [good.id])

    def test_a_newer_format_is_not_read(self):
        t = self.create()
        path = os.path.join(self.root, t.id, 'transcript.json')
        data = self.on_disk(t.id)
        data['format'] = store.FORMAT + 1
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        self.assertEqual(self.make_store().list(), [])


class Source(StoreCase):
    def test_unchanged_source_is_ok(self):
        self.assertEqual(self.store.source_state(self.create()), 'ok')

    def test_changed_size_or_mtime_is_missing(self):
        t = self.create()
        os.utime(self.source, (t.source_mtime + 30, t.source_mtime + 30))
        self.assertEqual(self.store.source_state(t), 'missing')          # same size, new mtime
        os.utime(self.source, (t.source_mtime, t.source_mtime))
        self.assertEqual(self.store.source_state(t), 'ok')
        with open(self.source, 'ab') as f:
            f.write(b'more')
        os.utime(self.source, (t.source_mtime, t.source_mtime))
        self.assertEqual(self.store.source_state(t), 'missing')          # same mtime, new size

    def test_a_deleted_source_is_missing(self):
        t = self.create()
        os.remove(self.source)
        self.assertEqual(self.store.source_state(t), 'missing')

    def test_relocate_accepts_the_same_file_elsewhere(self):
        t = self.create()
        moved = os.path.join(self.tmp, 'moved', '第 3 次.mp4')
        os.makedirs(os.path.dirname(moved))
        os.replace(self.source, moved)
        self.assertEqual(self.store.source_state(t), 'missing')
        self.assertTrue(self.store.relocate(t.id, moved, 60.3))
        back = self.make_store().load(t.id)
        self.assertEqual((back.source_path, back.source_name), (moved, '第 3 次.mp4'))
        self.assertEqual(back.source_mtime, os.stat(moved).st_mtime)
        self.assertEqual(self.store.source_state(back), 'ok')

    def test_relocate_rejects_different_size_or_duration(self):
        t = self.create()
        other = os.path.join(self.tmp, 'other.mp4')
        with open(other, 'wb') as f:
            f.write(b'y' * 99)
        self.assertFalse(self.store.relocate(t.id, other, 60.0))          # size differs
        same_size = os.path.join(self.tmp, 'same.mp4')
        with open(same_size, 'wb') as f:
            f.write(b'z' * 1234)
        self.assertFalse(self.store.relocate(t.id, same_size, 61.0))      # duration differs
        self.assertFalse(self.store.relocate(t.id, same_size, None))      # unknown duration
        self.assertFalse(self.store.relocate(t.id, os.path.join(self.tmp, 'gone.mp4'), 60.0))
        self.assertEqual(self.store.load(t.id).source_path, self.source)  # nothing changed
        self.assertTrue(self.store.relocate(t.id, same_size, 60.4))


class Delete(StoreCase):
    def test_delete_removes_folder(self):
        a, b = self.create(), self.create()
        self.store.delete([a.id])
        self.assertFalse(os.path.exists(os.path.join(self.root, a.id)))
        self.assertTrue(os.path.exists(os.path.join(self.root, b.id)))
        self.assertEqual([t.id for t in self.store.list()], [b.id])
        with self.assertRaises(KeyError):
            self.store.load(a.id)

    def test_delete_of_an_unknown_id_is_harmless(self):
        self.store.delete(['0123abcd'])


class LinesOnDemand(StoreCase):
    """#324: the list has the heads; the lines are in memory only while somebody needs them, and
    never go before they are on disk."""

    def in_memory(self):
        """The ids of the transcripts that are whole in memory."""
        gc.collect()
        return set(self.store._cache)

    def finished(self, lines=2):
        """The id of a transcript that is done and saved; nobody has it."""
        t = self.create()
        self.store.append_cues(t.id, [TranscriptCue(i, i + 1, f'line {i}') for i in range(lines)], lines)
        self.store.set_status(t.id, store.DONE)
        return t.id

    def broken_disk(self):
        return mock.patch.object(store.os, 'replace', side_effect=OSError(28, 'No space left'))

    def test_the_list_does_not_load_the_lines(self):
        first = self.finished(lines=300)
        with open(os.path.join(self.root, first, 'transcript.json'), encoding='utf-8') as f:
            data = json.load(f)
        for n in range(1, 300):
            data['id'] = f'{n:08x}'
            os.mkdir(os.path.join(self.root, data['id']))
            with open(os.path.join(self.root, data['id'], 'transcript.json'), 'w', encoding='utf-8') as f:
                f.write(json.dumps(data, indent=1, ensure_ascii=False))
        self.store = self.make_store()
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        with mock.patch.object(store, 'TranscriptCue', wraps=TranscriptCue) as made:
            listed = self.store.list()
            self.assertEqual(made.call_count, 0)
            self.assertEqual(self.in_memory(), set())
            kept = tracemalloc.get_traced_memory()[0]
            self.assertEqual({t.line_count for t in listed}, {300})
            self.assertEqual(len(listed), 300)
            self.assertLess(kept / 300, 4000, 'bytes for each transcript')
            self.store.load(first)
            self.assertEqual(made.call_count, 300, 'the control: this counts the lines made')

    def test_the_lines_go_with_their_last_user(self):
        a, b = self.finished(), self.finished()
        self.assertEqual(self.in_memory(), set())
        reader = self.store.load(a)
        self.assertIs(self.store.load(a), reader)       # never two of one transcript
        self.store.set_status(b, store.FAILED, 'x')     # loaded, changed, saved, let go
        self.assertEqual(self.in_memory(), {a})
        del reader
        self.assertEqual(self.in_memory(), set())
        self.assertEqual([c.text for c in self.store.load(b).cues], ['line 0', 'line 1'])

    def test_unsaved_changes_are_never_dropped(self):
        changes = {'an edit': lambda tid: self.store.set_edit(tid, 0, 'EDITED'),
                   'a draft': lambda tid: self.store.set_draft(tid, 1, 'typing'),
                   'a line': lambda tid: self.store.append_cues(tid, [TranscriptCue(2, 3, 'new')], 3.0),
                   'a review': lambda tid: self.store.review(tid, {0: 'reviewed'}, 1.0)}
        for name, change in changes.items():
            with self.subTest(name):
                tid = self.finished()
                before = self.on_disk(tid)
                with self.broken_disk():
                    change(tid)
                self.assertEqual(self.on_disk(tid), before)
                self.assertEqual(self.in_memory(), {tid})
                self.store.list()
                self.store.flush()                      # as at the end of the program
                self.assertNotEqual(self.on_disk(tid), before)
                self.assertEqual(self.on_disk(tid), self.store.load(tid).to_json())
                self.assertEqual(self.in_memory(), set())

    def test_a_text_that_cannot_be_written_stays_and_holds_up_no_other(self):
        bad, good = self.finished(), self.finished()
        os.mkdir(os.path.join(self.root, bad, 'transcript.json.tmp'))   # in the way of its writes
        self.store.set_edit(bad, 0, 'EDITED')
        with self.broken_disk():
            self.store.set_edit(good, 0, 'EDITED')
        self.store.flush()
        self.assertEqual(self.on_disk(good)['cues'][0]['edited'], 'EDITED')
        self.assertEqual(self.in_memory(), {bad})
        self.assertEqual(self.store.load(bad).cues[0].text, 'EDITED')

    def test_a_live_transcript_stays_until_it_ends(self):
        t = self.create()
        tid = t.id
        del t
        for status in (store.QUEUED, store.RUNNING):
            self.store.set_status(tid, status)
            self.assertEqual(self.in_memory(), {tid})
        self.mono.now += 0.1
        self.store.append_cues(tid, [TranscriptCue(0, 1, 'a')], 1.0)
        self.assertEqual(self.on_disk(tid)['cues'], [])             # held back
        self.assertEqual(self.store.head(tid).line_count, 1)        # the list shows what is true
        self.assertEqual(self.in_memory(), {tid})
        self.store.set_status(tid, store.DONE)
        self.assertEqual(self.in_memory(), set())
        self.assertEqual(self.store.load(tid).cues[0].text, 'a')

    def test_a_deleted_transcript_is_not_written_again(self):
        tid = self.finished()
        with self.broken_disk():
            self.store.set_edit(tid, 0, 'EDITED')
        self.store.delete([tid])
        self.store.flush()
        self.assertFalse(os.path.exists(os.path.join(self.root, tid)))
        for read in (self.store.load, self.store.head):
            with self.assertRaises(KeyError):
                read(tid)

    def test_a_deletion_that_fails_keeps_the_lines(self):
        tid = self.finished()
        path = os.path.join(self.root, tid, 'transcript.json')
        with mock.patch.object(shutil, 'rmtree', side_effect=lambda *_a, **_k: os.remove(path)):
            self.assertEqual(self.store.delete([tid]), [tid])
        self.assertEqual([c['recognized'] for c in self.on_disk(tid)['cues']], ['line 0', 'line 1'])

    def test_the_head_says_what_the_whole_file_says(self):
        tricky = '"cues": [\n ],\n  {\n "drafts": {} ]'
        tid = self.finished(lines=3)
        self.store.set_edit(tid, 1, tricky)
        self.store.set_draft(tid, 2, tricky)
        none = self.finished(lines=1)
        self.store.load(none)
        empty = self.create(duration_s=None).id
        recording = self.store.create_recording(tricky, 'm', 'b').id
        self.store.append_cues(recording, [TranscriptCue(0, 1, tricky)], 1.0, sentence=(0.0, 1.0))
        self.store.set_audio(recording, 'audio.wav', 1.0)
        layouts = {'as written': lambda text: text,
                   'on Windows': lambda text: text.replace('\n', '\r\n'),
                   'by another program': lambda text: json.dumps(json.loads(text))}
        for t, lines in ((tid, 3), (none, 1), (empty, 0), (recording, 1)):
            path = os.path.join(self.root, t, 'transcript.json')
            with open(path, encoding='utf-8') as f:
                written = f.read()
            for name, layout in layouts.items():
                with self.subTest(name, lines=lines), open(path, 'w', encoding='utf-8', newline='') as f:
                    f.write(layout(written))
                    f.flush()
                    head = self.make_store().head(t)
                    self.assertEqual(head, store.TranscriptHead.of(self.make_store().load(t)))
                    self.assertEqual(head.line_count, lines)
        with open(os.path.join(self.root, tid, 'transcript.json'), 'rb') as f:
            self.assertEqual(store._without_lines(f.read()), None, 'the last layout was read whole')


class DamagedNumbers(StoreCase):
    """#359: JSON can hold a number that Python reads as infinity, and that number broke the list."""

    def damaged(self, field, number, cue=False):
        """The id of a transcript with two lines, `field` of which was changed by hand."""
        tid = self.create().id
        self.store.append_cues(tid, [TranscriptCue(0, 1, 'a'), TranscriptCue(1, 2, 'b')], 2.0)
        self.store.set_status(tid, store.INTERRUPTED)
        data = self.on_disk(tid)
        (data['cues'][1] if cue else data)[field] = 'HERE'
        with open(os.path.join(self.root, tid, 'transcript.json'), 'w', encoding='utf-8') as f:
            f.write(json.dumps(data, indent=1).replace('"HERE"', number))
        return tid

    def test_the_text_of_one_with_a_damaged_length_or_date_is_still_there(self):
        for field, good in (('duration_s', None), ('created', 0.0)):
            for number in ('1e309', '-1e309', 'NaN', '1e300', '-5', '1' + '0' * 400):
                with self.subTest(field, number=number):
                    tid = self.damaged(field, number)
                    fresh = self.make_store()
                    self.assertIn(tid, [t.id for t in fresh.list()])
                    self.assertEqual(getattr(fresh.head(tid), field), good)
                    self.assertEqual([c.text for c in fresh.load(tid).cues], ['a', 'b'])

    def test_one_that_cannot_be_trusted_is_damaged_and_the_others_are_listed(self):
        good = self.create().id
        for field, cue in (('processed_s', False), ('source_size', False), ('source_mtime', False),
                           ('start', True), ('end', True)):
            for number in ('1e309', 'NaN', '1' + '0' * 400):
                if (field, number) == ('source_size', '1' + '0' * 400):
                    continue            # a whole number of any size is one
                with self.subTest(field, number=number):
                    tid = self.damaged(field, number, cue=cue)
                    fresh = self.make_store()
                    self.assertIn(good, [t.id for t in fresh.list()])
                    with self.assertRaises(ValueError):
                        fresh.load(tid)


class NeverTouchesCorrections(StoreCase):
    def test_never_writes_corrections_files(self):
        recordings = os.path.join(self.tmp, 'recordings')
        os.makedirs(recordings)
        old = os.environ.get('WHISPER_RECORDINGS_DIR')
        os.environ['WHISPER_RECORDINGS_DIR'] = recordings
        self.addCleanup(lambda: os.environ.pop('WHISPER_RECORDINGS_DIR', None) if old is None
                        else os.environ.__setitem__('WHISPER_RECORDINGS_DIR', old))
        t = self.create()
        self.store.set_status(t.id, store.RUNNING)
        self.store.append_cues(t.id, [TranscriptCue(0, 1, 'a')], 1.0)
        self.store.set_edit(t.id, 0, 'b')
        self.store.set_draft(t.id, 0, 'c')
        self.store.set_status(t.id, store.DONE)
        self.store.relocate(t.id, self.source, 60.0)
        self.store.flush()
        self.store.delete([t.id])
        self.assertEqual(os.listdir(recordings), [])


class Dir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_transcripts_dir_follows_models_parent(self):
        local = os.path.join(self.tmp, 'Local')
        os.makedirs(os.path.join(local, 'WhisperWriter', 'models'))
        env = {'LOCALAPPDATA': local, 'APPDATA': os.path.join(self.tmp, 'Roaming')}
        self.assertEqual(store.transcripts_dir(env),
                         os.path.join(local, 'WhisperWriter', 'transcripts'))

    def test_a_fresh_machine_uses_the_new_name(self):
        local = os.path.join(self.tmp, 'Local')
        os.makedirs(local)
        env = {'LOCALAPPDATA': local, 'APPDATA': os.path.join(self.tmp, 'Roaming')}
        self.assertEqual(store.transcripts_dir(env),
                         os.path.join(local, 'WhisperNib', 'transcripts'))

    def test_without_localappdata_it_is_under_the_user_data_dir(self):
        env = {'APPDATA': os.path.join(self.tmp, 'cfg')}
        self.assertEqual(store.transcripts_dir(env),
                         os.path.join(os.path.dirname(
                             __import__('whisperwriter.models', fromlist=['x']).models_dir(env)),
                             'transcripts'))
        self.assertTrue(store.transcripts_dir(env).startswith(os.path.join(self.tmp, 'cfg')))
        self.assertEqual(os.path.basename(store.transcripts_dir(env)), 'transcripts')

    def test_default_store_root_is_transcripts_dir(self):
        local = os.path.join(self.tmp, 'Local')
        os.makedirs(local)
        env = {'LOCALAPPDATA': local, 'APPDATA': os.path.join(self.tmp, 'Roaming')}
        self.assertEqual(store.TranscriptStore(environ=env).root, store.transcripts_dir(env))


if __name__ == '__main__':
    unittest.main()
