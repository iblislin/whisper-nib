# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the eval-set store and blind sampler.

Run:  ~/venv/whisper-writer/bin/python tests/test_evalset_store.py -v

Every test builds a synthetic recordings dir under a TemporaryDirectory, so the real
recordings/ (the user's voice and dictation) is never read or written.
"""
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


if __name__ == '__main__':
    unittest.main()
