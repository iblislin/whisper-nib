# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the eval-set store and blind sampler.

Run:  ~/venv/whisper-nib-314/bin/python tests/test_evalset_store.py -v

Every test builds a synthetic recordings dir under a TemporaryDirectory, so the real
recordings/ (the user's voice and dictation) is never read or written.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import stat
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.evalset import store

SR = 16000

# (wav, duration seconds) rows that exist on disk
ROWS = [
    ('20261101-000001-001.wav', 2.0),    # too short, never sampled
    ('20261101-000002-002.wav', 5.0),    # short, labelled in the fixture
    ('20261101-000003-003.wav', 6.0),    # short
    ('20261101-000004-004.wav', 15.0),   # mid
    ('20261101-000005-005.wav', 45.0),   # long
]
MISSING = '20261101-000006-006.wav'      # in index.tsv, no file
LABELLED = ROWS[1][0]


def write_wav(path, seconds):
    n = int(SR * seconds)
    sf.write(path, np.zeros(n, dtype=np.int16), SR, subtype='PCM_16')


def make_rec_dir(root):
    rec = os.path.join(root, 'recordings')
    os.makedirs(rec)
    lines = []
    for wav, dur in ROWS:
        write_wav(os.path.join(rec, wav), dur)
        # Column 2 of the real index.tsv is transcription latency, never audio length.
        lines.append(f'{wav}\t0.4\tsynthetic text for {wav}')
    lines.append(f'{MISSING}\t7.0\tgone')
    lines.append('garbage line without tabs')
    lines.append('')
    with open(os.path.join(rec, 'index.tsv'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    with open(os.path.join(rec, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
        f.write(json.dumps({'wav': LABELLED, 'action': 'edit'}) + '\n')
        f.write('{not json\n')
    return rec


class StoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rec = make_rec_dir(self._tmp.name)

    def names(self, queue=None):
        return [w for w, _ in (store.listen_queue(self.rec) if queue is None else queue)]

    def test_constants(self):
        self.assertEqual(store.EVAL_SUBDIR, 'evalset')
        self.assertEqual(store.QUOTA, {'short': 15, 'mid': 12, 'long': 8})

    def test_labelled_wavs(self):
        self.assertEqual(store.labelled_wavs(self.rec), {LABELLED})

    def test_labelled_wavs_includes_weak_corrections(self):
        weak = ROWS[3][0]
        with open(os.path.join(self.rec, 'corrections-weak.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': weak, 'action': 'accept'}) + '\n')
            f.write('{not json\n')
        self.assertEqual(store.labelled_wavs(self.rec), {LABELLED, weak})
        self.assertNotIn(weak, self.names())
        os.unlink(os.path.join(self.rec, 'corrections-weak.jsonl'))
        self.assertEqual(store.labelled_wavs(self.rec), {LABELLED})
        self.assertIn(weak, self.names())

    def test_eval_wavs_strict_missing_file_raises(self):
        self.assertEqual(store.eval_wavs(self.rec), set())   # non-strict stays lenient
        with self.assertRaises(FileNotFoundError):
            store.eval_wavs(self.rec, strict=True)

    def test_eval_wavs_strict_without_saved_clips_raises(self):
        store.skip_clip(self.rec, ROWS[3][0])    # file exists, but only a skip marker
        self.assertEqual(store.eval_wavs(self.rec), set())
        with self.assertRaises(ValueError):
            store.eval_wavs(self.rec, strict=True)

    def test_eval_wavs_strict_happy_path(self):
        rec = store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0])
        self.assertEqual(store.eval_wavs(self.rec, strict=True), {rec['wav'], ROWS[2][0]})

    def test_queue_excludes_labelled_missing_and_short(self):
        names = self.names()
        self.assertNotIn(LABELLED, names)
        self.assertNotIn(MISSING, names)
        self.assertNotIn(ROWS[0][0], names)
        self.assertEqual(sorted(names), sorted([ROWS[2][0], ROWS[3][0], ROWS[4][0]]))

    def test_queue_returns_durations(self):
        q = dict(store.listen_queue(self.rec))
        self.assertEqual(q[ROWS[3][0]], 15.0)

    def test_queue_is_stable_across_calls(self):
        self.assertEqual(store.listen_queue(self.rec), store.listen_queue(self.rec))

    def test_saved_and_skipped_not_requeued(self):
        save = ROWS[2][0]
        skip = ROWS[3][0]
        store.save_clip(self.rec, kind='free', ref='你好', source_wav=save)
        store.skip_clip(self.rec, skip)
        names = self.names()
        self.assertNotIn(save, names)
        self.assertNotIn(skip, names)
        self.assertEqual(names, [ROWS[4][0]])

    def test_queue_is_not_truncated_to_quota(self):
        # Skips do not count towards the quota, so the queue must keep every candidate and
        # leave the quota to the caller. 20 added + the fixture's one short candidate.
        lines = []
        for i in range(20):
            wav = f'20261102-000000-{i:03d}.wav'
            write_wav(os.path.join(self.rec, wav), 4.0)
            lines.append(f'{wav}\t0.4\tx')
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        q = store.listen_queue(self.rec)
        short = [w for w, d in q if 3 <= d < 10]
        self.assertEqual(len(short), 21)
        self.assertEqual(len(set(short)), 21)

    def test_saved_clip_leaves_the_queue_and_counts_in_progress(self):
        lines = []
        for i in range(20):
            wav = f'20261102-000000-{i:03d}.wav'
            write_wav(os.path.join(self.rec, wav), 4.0)
            lines.append(f'{wav}\t0.4\tx')
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0])
        q = store.listen_queue(self.rec)
        short = [w for w, d in q if 3 <= d < 10]
        self.assertEqual(len(short), 20)
        self.assertNotIn(ROWS[2][0], short)
        self.assertEqual(store.progress(self.rec)['short'], 1)

    def test_free_save_is_hardlink_and_modes(self):
        src = os.path.join(self.rec, ROWS[2][0])
        rec = store.save_clip(self.rec, kind='free', ref='你好', source_wav=ROWS[2][0])
        d = os.path.join(self.rec, 'evalset')
        dst = os.path.join(d, rec['wav'])
        self.assertEqual(os.stat(dst).st_ino, os.stat(src).st_ino)
        self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o600)
        self.assertEqual(rec['id'], 'free-001')
        self.assertEqual(rec['kind'], 'free')
        self.assertEqual(rec['source_wav'], ROWS[2][0])
        self.assertAlmostEqual(rec['duration'], 6.0, places=2)
        self.assertEqual(rec['ref'], '你好')
        self.assertIsNone(rec['script_line'])
        self.assertIn('created', rec)

    def test_read_save_writes_new_wav(self):
        audio = (np.arange(8000) % 100).astype(np.int16)
        rec = store.save_clip(self.rec, kind='read', ref='讀稿', source_wav=None,
                              audio=audio, sample_rate=SR)
        dst = os.path.join(self.rec, 'evalset', rec['wav'])
        data, sr = sf.read(dst, dtype='int16')
        self.assertEqual(len(data), 8000)
        self.assertEqual(sr, SR)
        self.assertEqual(rec['id'], 'read-001')
        self.assertIsNone(rec['source_wav'])
        self.assertAlmostEqual(rec['duration'], 0.5, places=3)
        self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o600)

    def test_read_save_records_its_input_device(self):
        audio = np.zeros(1600, dtype=np.int16)
        rec = store.save_clip(self.rec, kind='read', ref='讀稿', source_wav=None, audio=audio,
                              input_device='USB Mic', host_api='WASAPI')
        row = store.get_clip(self.rec, rec['id'])
        self.assertEqual(row['input_device'], 'USB Mic')
        self.assertEqual(row['host_api'], 'WASAPI')

    def test_read_save_without_a_known_device_writes_null_keys(self):
        audio = np.zeros(1600, dtype=np.int16)
        rec = store.save_clip(self.rec, kind='read', ref='讀稿', source_wav=None, audio=audio)
        self.assertIn('input_device', rec)
        self.assertIsNone(rec['input_device'])
        self.assertIsNone(rec['host_api'])

    def test_free_clip_has_no_device_keys(self):
        rec = store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0])
        self.assertNotIn('input_device', rec)
        self.assertNotIn('host_api', rec)

    def test_device_only_on_read_clips_and_never_blank(self):
        with self.assertRaises(ValueError):
            store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0],
                            input_device='USB Mic')
        for bad in ('', '  ', 3):
            with self.assertRaises(ValueError):
                store.save_clip(self.rec, kind='read', ref='x', source_wav=None,
                                audio=np.zeros(1600, dtype=np.int16), input_device=bad)
        self.assertEqual(store.saved_clips(self.rec), [])

    def test_a_new_version_keeps_the_device(self):
        audio = np.zeros(1600, dtype=np.int16)
        rec = store.save_clip(self.rec, kind='read', ref='讀稿', source_wav=None, audio=audio,
                              input_device='USB Mic', host_api='WASAPI')
        store.update_clip(self.rec, rec['id'], '改過的')
        row = store.get_clip(self.rec, rec['id'])
        self.assertEqual(row['ref'], '改過的')
        self.assertEqual((row['input_device'], row['host_api']), ('USB Mic', 'WASAPI'))

    def test_a_row_written_before_the_device_keys_still_loads(self):
        store.ensure_dir(self.rec)
        write_wav(os.path.join(self.rec, 'evalset', 'read-001.wav'), 1.0)
        old = {'id': 'read-001', 'kind': 'read', 'wav': 'read-001.wav', 'source_wav': None,
               'duration': 1.0, 'ref': '舊的紀錄', 'script_line': 0,
               'created': '2026-12-01T00:00:00+0800'}
        with open(os.path.join(self.rec, 'evalset', 'evalset.jsonl'), 'a',
                  encoding='utf-8') as f:
            f.write(json.dumps(old, ensure_ascii=False) + '\n')
        row = store.get_clip(self.rec, 'read-001')
        self.assertEqual(row['ref'], '舊的紀錄')
        self.assertNotIn('input_device', row)
        self.assertEqual([r['id'] for r in store.saved_clips(self.rec)], ['read-001'])

    def test_ids_increment_per_kind(self):
        audio = np.zeros(1600, dtype=np.int16)
        a = store.save_clip(self.rec, kind='read', ref='a', source_wav=None, audio=audio)
        b = store.save_clip(self.rec, kind='read', ref='b', source_wav=None, audio=audio)
        c = store.save_clip(self.rec, kind='free', ref='c', source_wav=ROWS[2][0])
        self.assertEqual((a['id'], b['id'], c['id']), ('read-001', 'read-002', 'free-001'))
        self.assertEqual(len({a['wav'], b['wav'], c['wav']}), 3)

    def test_empty_ref_rejected(self):
        for ref in ('', '  ', '\n\t'):
            with self.assertRaises(ValueError):
                store.save_clip(self.rec, kind='free', ref=ref, source_wav=ROWS[2][0])
        self.assertEqual(store.eval_wavs(self.rec), set())

    def test_eval_wavs_lists_both_names(self):
        audio = np.zeros(1600, dtype=np.int16)
        f = store.save_clip(self.rec, kind='free', ref='c', source_wav=ROWS[2][0])
        r = store.save_clip(self.rec, kind='read', ref='d', source_wav=None, audio=audio)
        self.assertEqual(store.eval_wavs(self.rec), {f['wav'], ROWS[2][0], r['wav']})

    def test_eval_wavs_excludes_skipped(self):
        # eval_wavs is saved clips only; a skipped source is excluded from the queue instead.
        store.skip_clip(self.rec, ROWS[3][0])
        self.assertNotIn(ROWS[3][0], store.eval_wavs(self.rec))
        self.assertNotIn(ROWS[3][0], self.names())

    def test_bucketing_follows_audio_not_index_column_2(self):
        # Fixture column 2 is 0.4 for every row, yet the 45 s clip is long and the 15 s
        # clip is mid: buckets come from the wav header.
        q = dict(store.listen_queue(self.rec))
        self.assertAlmostEqual(q[ROWS[4][0]], 45.0, places=2)
        self.assertAlmostEqual(q[ROWS[3][0]], 15.0, places=2)
        # Column 2 claims 99 s for a 4 s clip: it is still a short clip.
        wav = '20261102-000000-900.wav'
        write_wav(os.path.join(self.rec, wav), 4.0)
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write(f'{wav}\t99.0\tx\n')
        q = dict(store.listen_queue(self.rec))
        self.assertAlmostEqual(q[wav], 4.0, places=2)

    def test_unreadable_wav_header_is_skipped(self):
        bad = '20261102-000000-901.wav'
        with open(os.path.join(self.rec, bad), 'wb') as f:
            f.write(b'not a wav at all')
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write(f'{bad}\t20.0\tx\n')
        names = self.names()
        self.assertNotIn(bad, names)
        self.assertEqual(len(names), 3)

    def test_corrupt_source_leaves_nothing_behind(self):
        bad = '20261102-000000-902.wav'
        with open(os.path.join(self.rec, bad), 'wb') as f:
            f.write(b'not a wav at all')
        with self.assertRaises(Exception):
            store.save_clip(self.rec, kind='free', ref='x', source_wav=bad)
        d = os.path.join(self.rec, 'evalset')
        left = [n for n in os.listdir(d) if n.endswith('.wav')] if os.path.isdir(d) else []
        self.assertEqual(left, [])
        self.assertEqual(store.eval_wavs(self.rec), set())

    def test_existing_dst_is_never_clobbered(self):
        d = store.ensure_dir(self.rec)
        squatter = os.path.join(d, 'free-001.wav')
        with open(squatter, 'wb') as f:
            f.write(b'precious')
        src = os.path.join(self.rec, ROWS[2][0])
        with open(src, 'rb') as f:
            before = f.read()
        rec = store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0])
        self.assertEqual(rec['id'], 'free-002')
        with open(squatter, 'rb') as f:
            self.assertEqual(f.read(), b'precious')
        with open(src, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_existing_dst_is_never_clobbered_for_read(self):
        d = store.ensure_dir(self.rec)
        squatter = os.path.join(d, 'read-001.wav')
        with open(squatter, 'wb') as f:
            f.write(b'precious')
        rec = store.save_clip(self.rec, kind='read', ref='x', source_wav=None,
                              audio=np.zeros(1600, dtype=np.int16))
        self.assertEqual(rec['id'], 'read-002')
        with open(squatter, 'rb') as f:
            self.assertEqual(f.read(), b'precious')

    def test_failed_record_append_unlinks_the_link(self):
        src = os.path.join(self.rec, ROWS[2][0])
        orig = store._append

        def boom(*a, **k):
            raise OSError('disk full')
        store._append = boom
        try:
            with self.assertRaises(OSError):
                store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0])
        finally:
            store._append = orig
        d = os.path.join(self.rec, 'evalset')
        self.assertEqual([n for n in os.listdir(d) if n.endswith('.wav')], [])
        self.assertTrue(os.path.isfile(src))

    def test_queue_order_survives_candidate_set_changes(self):
        names = []
        for i in range(30):
            wav = f'20261103-000000-{i:03d}.wav'
            write_wav(os.path.join(self.rec, wav), 4.0)
            names.append(wav)
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write(''.join(f'{w}\t0.4\tx\n' for w in names))

        def short(q):
            return [w for w, d in q if 3 <= d < 10]

        before = short(store.listen_queue(self.rec))
        self.assertEqual(len(before), 31)
        removed, saved = before[2], before[5]
        os.unlink(os.path.join(self.rec, removed))
        store.save_clip(self.rec, kind='free', ref='x', source_wav=saved)
        fresh = '20261103-000000-999.wav'
        write_wav(os.path.join(self.rec, fresh), 4.0)
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write(f'{fresh}\t0.4\tx\n')
        after = short(store.listen_queue(self.rec))
        gone = {removed, saved}
        survivors = [w for w in after if w in before and w not in gone]
        self.assertEqual(survivors, [w for w in before if w not in gone])
        self.assertIn(fresh, after)

    def test_truncated_multibyte_tail_does_not_break_readers(self):
        store.save_clip(self.rec, kind='free', ref='x', source_wav=ROWS[2][0])
        tail = b'{"wav": "\xe4\xb8'   # a multi-byte character cut in half
        with open(os.path.join(self.rec, 'corrections.jsonl'), 'ab') as f:
            f.write(tail)
        with open(os.path.join(self.rec, 'evalset', 'evalset.jsonl'), 'ab') as f:
            f.write(tail)
        self.assertEqual(store.labelled_wavs(self.rec), {LABELLED})
        self.assertIn(ROWS[2][0], store.eval_wavs(self.rec))
        self.assertEqual(store.progress(self.rec)['free'], 1)
        self.assertEqual(store.saved_script_lines(self.rec), set())
        self.assertEqual(sorted(self.names()), sorted([ROWS[3][0], ROWS[4][0]]))

    def test_append_after_unterminated_tail_keeps_the_new_record(self):
        store.skip_clip(self.rec, ROWS[3][0])
        with open(os.path.join(self.rec, 'evalset', 'evalset.jsonl'), 'ab') as f:
            f.write(b'{"wav": "\xe4\xb8')
        store.skip_clip(self.rec, ROWS[4][0])
        names = self.names()
        self.assertNotIn(ROWS[3][0], names)
        self.assertNotIn(ROWS[4][0], names)

    def test_progress(self):
        audio = np.zeros(1600, dtype=np.int16)
        store.save_clip(self.rec, kind='free', ref='a', source_wav=ROWS[2][0])   # 6 s short
        store.save_clip(self.rec, kind='free', ref='b', source_wav=ROWS[3][0])   # 15 s mid
        store.save_clip(self.rec, kind='free', ref='c', source_wav=ROWS[4][0])   # 45 s long
        store.save_clip(self.rec, kind='read', ref='d', source_wav=None, audio=audio)
        store.skip_clip(self.rec, ROWS[0][0])
        self.assertEqual(store.progress(self.rec),
                         {'free': 3, 'read': 1, 'short': 1, 'mid': 1, 'long': 1})

    def test_script_line_round_trips(self):
        audio = np.zeros(1600, dtype=np.int16)
        r = store.save_clip(self.rec, kind='read', ref='edited text', source_wav=None,
                            audio=audio, script_line=7)
        self.assertEqual(r['script_line'], 7)
        with open(os.path.join(self.rec, 'evalset', 'evalset.jsonl'), encoding='utf-8') as f:
            rows = [json.loads(l) for l in f if l.strip()]
        self.assertEqual(rows[-1]['script_line'], 7)

    def test_saved_script_lines(self):
        audio = np.zeros(1600, dtype=np.int16)
        self.assertEqual(store.saved_script_lines(self.rec), set())
        store.save_clip(self.rec, kind='read', ref='a', source_wav=None, audio=audio, script_line=3)
        store.save_clip(self.rec, kind='read', ref='b', source_wav=None, audio=audio, script_line=0)
        store.save_clip(self.rec, kind='read', ref='c', source_wav=None, audio=audio)  # no line
        store.save_clip(self.rec, kind='free', ref='d', source_wav=ROWS[2][0])
        store.skip_clip(self.rec, ROWS[3][0])
        self.assertEqual(store.saved_script_lines(self.rec), {0, 3})

    def test_ensure_dir_idempotent(self):
        d1 = store.ensure_dir(self.rec)
        d2 = store.ensure_dir(self.rec)
        self.assertEqual(d1, d2)
        self.assertEqual(stat.S_IMODE(os.stat(d1).st_mode), 0o700)

    def test_missing_files_give_empty_results(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(store.labelled_wavs(t), set())
            self.assertEqual(store.eval_wavs(t), set())
            self.assertEqual(store.listen_queue(t), [])
            self.assertEqual(store.saved_script_lines(t), set())


def write_drafts(rec, rows):
    d = store.ensure_dir(rec)
    with open(os.path.join(d, 'drafts.jsonl'), 'w', encoding='utf-8') as f:
        for r in rows:
            f.write((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + '\n')


def evalset_rows(rec):
    with open(os.path.join(rec, 'evalset', 'evalset.jsonl'), encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


class DraftStoreTest(unittest.TestCase):
    """Third-party-model drafts (2026-12-10): a clip saved with one is flagged assisted."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rec = make_rec_dir(self._tmp.name)

    def test_blind_row_has_no_assisted_fields(self):
        r = store.save_clip(self.rec, kind='free', ref='你好', source_wav=ROWS[2][0])
        for key in ('assisted', 'draft', 'draft_model'):
            self.assertNotIn(key, r)
            self.assertNotIn(key, evalset_rows(self.rec)[-1])

    def test_draft_marks_the_row_assisted_and_keeps_the_draft(self):
        r = store.save_clip(self.rec, kind='free', ref='你好世界', source_wav=ROWS[2][0],
                            draft='你好世介', draft_model='repo/x@abc')
        self.assertIs(r['assisted'], True)
        row = evalset_rows(self.rec)[-1]
        self.assertIs(row['assisted'], True)
        self.assertEqual(row['draft'], '你好世介')
        self.assertEqual(row['draft_model'], 'repo/x@abc')
        self.assertEqual(row['ref'], '你好世界')

    def test_a_draft_identical_to_the_ref_is_still_assisted(self):
        r = store.save_clip(self.rec, kind='free', ref='一樣', source_wav=ROWS[2][0],
                            draft='一樣', draft_model='m')
        self.assertIs(r['assisted'], True)

    def test_draft_without_model_or_with_empty_draft_is_refused(self):
        for kwargs in ({'draft': 'x'}, {'draft': 'x', 'draft_model': ''},
                       {'draft': '', 'draft_model': 'm'}, {'draft_model': 'm'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                store.save_clip(self.rec, kind='free', ref='你好', source_wav=ROWS[2][0],
                                **kwargs)
        self.assertEqual(store.eval_wavs(self.rec), set())

    def test_read_clips_never_take_a_draft(self):
        with self.assertRaises(ValueError):
            store.save_clip(self.rec, kind='read', ref='a', source_wav=None,
                            audio=np.zeros(1600, dtype=np.int16), draft='x', draft_model='m')

    def test_old_rows_without_the_fields_still_load(self):
        d = store.ensure_dir(self.rec)
        old = {'id': 'free-001', 'kind': 'free', 'wav': 'free-001.wav',
               'source_wav': ROWS[2][0], 'duration': 6.0, 'ref': 'x', 'script_line': None,
               'created': 't'}
        with open(os.path.join(d, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps(old) + '\n')
        self.assertEqual(store.eval_wavs(self.rec), {'free-001.wav', ROWS[2][0]})
        self.assertEqual(store.progress(self.rec)['free'], 1)
        self.assertFalse(store.is_assisted(old))

    def test_is_assisted_needs_a_literal_true(self):
        self.assertTrue(store.is_assisted({'assisted': True}))
        for row in ({}, {'assisted': False}, {'assisted': 'true'}, {'assisted': 1},
                    {'assisted': None}):
            self.assertFalse(store.is_assisted(row), row)

    def test_assisted_clips_stay_in_eval_wavs_and_leave_the_queue(self):
        store.save_clip(self.rec, kind='free', ref='你好', source_wav=ROWS[2][0],
                        draft='你', draft_model='m')
        self.assertIn(ROWS[2][0], store.eval_wavs(self.rec, strict=True))
        self.assertNotIn(ROWS[2][0], [w for w, _ in store.listen_queue(self.rec)])

    def test_load_drafts(self):
        write_drafts(self.rec, [
            {'wav': ROWS[2][0], 'draft': '第一', 'draft_model': 'm@1', 'revision': 'r'},
            {'wav': ROWS[3][0], 'draft': '   ', 'draft_model': 'm@1'},      # blank: no draft
            {'wav': ROWS[4][0], 'draft': '無模型'},                          # no model id
            {'wav': '../evil.wav', 'draft': 'x', 'draft_model': 'm'},        # not a bare name
            '{not json',
            {'wav': ROWS[2][0], 'draft': '第二', 'draft_model': 'm@2'},      # last line wins
        ])
        self.assertEqual(store.load_drafts(self.rec),
                         {ROWS[2][0]: {'draft': '第二', 'draft_model': 'm@2'}})

    def test_load_drafts_missing_file_is_empty(self):
        self.assertEqual(store.load_drafts(self.rec), {})

    def test_plan_matches_the_walk_the_window_makes(self):
        # 20 extra short clips; the window offers each bucket up to its remaining quota, so the
        # plan with no spares must be exactly that prefix of the queue, in queue order.
        lines = []
        for i in range(20):
            wav = f'20261102-000000-{i:03d}.wav'
            write_wav(os.path.join(self.rec, wav), 4.0)
            lines.append(f'{wav}\t0.4\tx')
        for i in range(12):
            wav = f'20261103-000000-{i:03d}.wav'
            write_wav(os.path.join(self.rec, wav), 15.0)
            lines.append(f'{wav}\t0.4\tx')
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        store.save_clip(self.rec, kind='free', ref='a', source_wav=ROWS[3][0])    # mid done
        done = store.progress(self.rec)
        walk = []
        for wav, dur in store.listen_queue(self.rec):
            b = store.bucket_of(dur)
            if sum(1 for w, d in walk if store.bucket_of(d) == b) < store.QUOTA[b] - done[b]:
                walk.append((wav, dur))
        self.assertEqual(store.draft_plan(self.rec, spares=0), walk)
        self.assertEqual(len([1 for _, d in walk if store.bucket_of(d) == 'short']), 15)
        # one of the 12 mid quota places is already taken, so 11 of the 12 candidates remain
        self.assertEqual(len([1 for _, d in walk if store.bucket_of(d) == 'mid']), 11)
        # spares add to every bucket, still in queue order, and the plan is a queue subsequence
        plan = store.draft_plan(self.rec, spares=3)
        self.assertEqual(len([1 for _, d in plan if store.bucket_of(d) == 'short']), 18)
        queue = store.listen_queue(self.rec)
        self.assertEqual(plan, [c for c in queue if c in set(plan)])


def raw_lines(rec):
    with open(os.path.join(rec, 'evalset', 'evalset.jsonl'), 'rb') as f:
        return f.read().splitlines()


class VersionedRowsTest(unittest.TestCase):
    """2026-12-11: a saved clip can be edited or withdrawn. History is never rewritten: each
    change appends a new version of the row (same clip id, rising ``rev``, ``edited_from``
    naming the version it replaces), and every reader sees only the latest version."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rec = make_rec_dir(self._tmp.name)
        self.audio = np.zeros(1600, dtype=np.int16)

    def save_free(self, wav=None, ref='原本'):
        return store.save_clip(self.rec, kind='free', ref=ref, source_wav=wav or ROWS[2][0])

    # -- editing ------------------------------------------------------------------------

    def test_update_appends_a_version_and_leaves_the_old_bytes_alone(self):
        first = self.save_free()
        before = raw_lines(self.rec)
        new = store.update_clip(self.rec, first['id'], '改過了')
        after = raw_lines(self.rec)
        self.assertEqual(after[:len(before)], before)          # old rows byte for byte
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual(json.loads(after[-1]), new)
        self.assertEqual((new['id'], new['ref'], new['rev']), (first['id'], '改過了', 2))
        self.assertEqual(new['edited_from'], store.row_key(first))
        for key in ('kind', 'wav', 'source_wav', 'duration', 'script_line'):
            self.assertEqual(new[key], first[key], key)
        self.assertTrue(new['created'])
        self.assertNotIn('withdrawn', new)

    def test_row_key_of_an_old_row_is_rev_1(self):
        first = self.save_free()
        self.assertNotIn('rev', first)                         # rows written before this
        self.assertEqual(store.row_key(first), f"{first['id']}#1")
        self.assertEqual(store.row_key({'id': 'free-009', 'rev': 4}), 'free-009#4')

    def test_a_second_edit_chains_on_the_first(self):
        first = self.save_free()
        second = store.update_clip(self.rec, first['id'], 'b')
        third = store.update_clip(self.rec, first['id'], 'c')
        self.assertEqual((third['rev'], third['edited_from']), (3, store.row_key(second)))

    def test_readers_see_only_the_latest_version(self):
        first = self.save_free()
        store.update_clip(self.rec, first['id'], '第二版')
        store.update_clip(self.rec, first['id'], '第三版')
        rows = store.saved_clips(self.rec)
        self.assertEqual([(r['id'], r['ref']) for r in rows], [(first['id'], '第三版')])
        self.assertEqual(store.progress(self.rec)['free'], 1)
        self.assertEqual(store.get_clip(self.rec, first['id'])['ref'], '第三版')
        self.assertEqual(store.eval_wavs(self.rec, strict=True),
                         {first['wav'], first['source_wav']})
        self.assertNotIn(first['source_wav'], self.queue())

    def test_unchanged_text_appends_nothing(self):
        first = self.save_free()
        before = raw_lines(self.rec)
        same = store.update_clip(self.rec, first['id'], '原本')
        self.assertEqual(raw_lines(self.rec), before)
        self.assertEqual(same['ref'], '原本')

    def test_update_refuses_blank_text_and_unknown_clips(self):
        first = self.save_free()
        for bad in ('', '  \n'):
            with self.assertRaises(ValueError):
                store.update_clip(self.rec, first['id'], bad)
        with self.assertRaises(ValueError):
            store.update_clip(self.rec, 'free-099', 'x')
        self.assertEqual(len(raw_lines(self.rec)), 1)

    def test_assisted_fields_survive_an_edit(self):
        first = store.save_clip(self.rec, kind='free', ref='a', source_wav=ROWS[2][0],
                                draft='草稿', draft_model='m@1')
        new = store.update_clip(self.rec, first['id'], 'b')
        self.assertTrue(store.is_assisted(new))
        self.assertEqual((new['draft'], new['draft_model']), ('草稿', 'm@1'))

    def test_a_read_clip_edits_too(self):
        first = store.save_clip(self.rec, kind='read', ref='a', source_wav=None,
                                audio=self.audio, script_line=4)
        new = store.update_clip(self.rec, first['id'], 'b')
        self.assertEqual((new['ref'], new['script_line'], new['wav']), ('b', 4, first['wav']))
        self.assertEqual(store.saved_script_lines(self.rec), {4})

    def test_ids_keep_counting_across_versions(self):
        first = self.save_free()
        store.update_clip(self.rec, first['id'], 'b')
        second = self.save_free(ROWS[3][0], ref='c')
        self.assertEqual(second['id'], 'free-002')

    def test_saved_clips_keep_first_save_order_and_filter_by_kind(self):
        a = self.save_free(ROWS[2][0], 'a')
        r = store.save_clip(self.rec, kind='read', ref='r', source_wav=None, audio=self.audio)
        b = self.save_free(ROWS[3][0], 'b')
        store.update_clip(self.rec, a['id'], 'a2')
        self.assertEqual([x['id'] for x in store.saved_clips(self.rec)],
                         [a['id'], r['id'], b['id']])
        self.assertEqual([x['id'] for x in store.saved_clips(self.rec, 'free')],
                         [a['id'], b['id']])
        self.assertEqual([x['id'] for x in store.saved_clips(self.rec, 'read')], [r['id']])

    # -- withdrawing ----------------------------------------------------------------------

    def queue(self):
        return [w for w, _ in store.listen_queue(self.rec)]

    def test_withdraw_appends_a_marked_version_and_hides_the_clip(self):
        first = self.save_free()
        before = raw_lines(self.rec)
        row = store.withdraw_clip(self.rec, first['id'])
        after = raw_lines(self.rec)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual(len(after), len(before) + 1)
        self.assertIs(row['withdrawn'], True)
        self.assertEqual((row['id'], row['rev'], row['edited_from']),
                         (first['id'], 2, store.row_key(first)))
        self.assertEqual(row['ref'], first['ref'])             # the text stays in the history
        self.assertEqual(store.saved_clips(self.rec), [])
        self.assertIsNone(store.get_clip(self.rec, first['id']))
        self.assertEqual(store.progress(self.rec)['free'], 0)

    def test_a_withdrawn_clip_goes_back_to_the_queue(self):
        first = self.save_free()
        self.assertNotIn(first['source_wav'], self.queue())
        store.withdraw_clip(self.rec, first['id'])
        self.assertIn(first['source_wav'], self.queue())

    def test_a_withdrawn_clip_stays_excluded_for_training_disjointness(self):
        first = self.save_free()
        store.withdraw_clip(self.rec, first['id'])
        # the r4 builder proves disjointness with this set: a clip that was ever in the eval
        # set must stay out of training, withdrawn or not
        self.assertEqual(store.eval_wavs(self.rec, strict=True),
                         {first['wav'], first['source_wav']})
        self.assertEqual(store.eval_wavs(self.rec, active_only=True), set())

    def test_a_withdrawn_read_line_is_free_again(self):
        first = store.save_clip(self.rec, kind='read', ref='a', source_wav=None,
                                audio=self.audio, script_line=4)
        store.withdraw_clip(self.rec, first['id'])
        self.assertEqual(store.saved_script_lines(self.rec), set())
        self.assertEqual(store.progress(self.rec)['read'], 0)

    def test_relabelling_a_withdrawn_clip_makes_a_new_clip(self):
        first = self.save_free()
        store.withdraw_clip(self.rec, first['id'])
        again = store.save_clip(self.rec, kind='free', ref='重標', source_wav=first['source_wav'])
        self.assertEqual(again['id'], 'free-002')
        self.assertEqual([r['id'] for r in store.saved_clips(self.rec)], ['free-002'])
        self.assertEqual(store.progress(self.rec)['free'], 1)

    def test_withdrawn_or_missing_clips_cannot_be_edited_or_withdrawn_again(self):
        first = self.save_free()
        store.withdraw_clip(self.rec, first['id'])
        n = len(raw_lines(self.rec))
        with self.assertRaises(ValueError):
            store.update_clip(self.rec, first['id'], 'x')
        with self.assertRaises(ValueError):
            store.withdraw_clip(self.rec, first['id'])
        with self.assertRaises(ValueError):
            store.withdraw_clip(self.rec, 'free-099')
        self.assertEqual(len(raw_lines(self.rec)), n)

    def test_only_a_literal_true_withdraws(self):
        first = self.save_free()
        for flag in (False, 'true', 1, None):
            rows = [dict(first, rev=2, withdrawn=flag)]
            with open(os.path.join(self.rec, 'evalset', 'evalset.jsonl'), 'a',
                      encoding='utf-8') as f:
                f.write(json.dumps(rows[0]) + '\n')
            self.assertEqual(len(store.saved_clips(self.rec)), 1, flag)

    # -- old files -------------------------------------------------------------------------

    def test_an_old_file_without_versions_reads_as_before(self):
        d = store.ensure_dir(self.rec)
        old = [
            {'id': 'free-001', 'kind': 'free', 'wav': 'free-001.wav', 'source_wav': ROWS[2][0],
             'duration': 6.0, 'ref': 'a', 'script_line': None, 'created': 't'},
            {'skipped': ROWS[3][0]},
            {'id': 'read-001', 'kind': 'read', 'wav': 'read-001.wav', 'source_wav': None,
             'duration': 2.0, 'ref': 'b', 'script_line': 2, 'created': 't'},
            {'wav': 'loose.wav', 'kind': 'free', 'duration': 12.0, 'ref': 'no id'},
        ]
        with open(os.path.join(d, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
            for r in old:
                f.write(json.dumps(r) + '\n')
        self.assertEqual([r.get('id') for r in store.saved_clips(self.rec)],
                         ['free-001', 'read-001', None])
        self.assertEqual(store.progress(self.rec),
                         {'free': 2, 'read': 1, 'short': 1, 'mid': 1, 'long': 0})
        self.assertEqual(store.saved_script_lines(self.rec), {2})
        self.assertEqual(store.eval_wavs(self.rec),
                         {'free-001.wav', ROWS[2][0], 'read-001.wav', 'loose.wav'})
        edited = store.update_clip(self.rec, 'free-001', 'a2')
        self.assertEqual((edited['rev'], edited['edited_from']), (2, 'free-001#1'))


if __name__ == '__main__':
    unittest.main()
