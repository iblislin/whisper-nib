# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/gpu-train/cv_extra.py (#74): the extra Common Voice zh-TW data of the real-speech
recipe (dev clips beyond the 300 loss-logging ones, and the unvalidated "other" clips behind a
consistency filter).

Run:  PYTHONDONTWRITEBYTECODE=1 ~/venv/whisper-nib-314/bin/python -m unittest tests.test_cv_extra -v

Fixtures only: tiny TSVs, silent or noise audio, a fake transcriber. No network, no model, no GPU.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(REPO, 'tools', 'gpu-train')
sys.path.insert(0, TOOLS)
_SPEC = importlib.util.spec_from_file_location('cv_extra', os.path.join(TOOLS, 'cv_extra.py'))
cx = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cx)

HEADER = 'client_id\tpath\tsentence_id\tsentence\tsentence_domain\tup_votes\tdown_votes\tage\n'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def tsv(rows):
    return HEADER + ''.join(f'{c}\t{p}\tid\t{s}\t\t{u}\t{d}\t\n' for c, p, s, u, d in rows)


def make_transcripts(tmp):
    """A miniature zh-TW with every case the rules must handle."""
    d = os.path.join(tmp, 'transcript')
    write(os.path.join(d, 'train.tsv'), tsv([('A', f'train_{i}.mp3', f'訓練句子{i}。', 2, 0) for i in range(6)]))
    dev = [('D1', f'dev_{i}.mp3', f'開發句子{i}。', 2, 0) for i in range(12)]
    dev[5] = ('T1', 'dev_5.mp3', '開發句子五。', 2, 0)               # a dev clip of a TEST speaker
    dev[7] = ('D2', 'dev_7.mp3', '這句話也在測試集裡。', 2, 0)         # a dev clip with a TEST sentence
    write(os.path.join(d, 'dev.tsv'), tsv(dev))
    write(os.path.join(d, 'test.tsv'), tsv([('T1', 'test_0.mp3', '測試句子零。', 2, 0),
                                            ('T2', 'test_1.mp3', '這句話也在測試集裡。', 2, 0)]))
    other = [('O1', f'other_{i}.mp3', f'其他句子{i}。', 0, 0) for i in range(10)]
    other[1] = ('T2', 'other_1.mp3', '其他句子一。', 0, 0)               # a TEST speaker
    other[2] = ('O2', 'other_2.mp3', '這句話也在測試集裡。', 0, 0)       # a TEST sentence
    other[3] = ('O2', 'other_3.mp3', '', 0, 0)                          # no sentence
    other[4] = ('O3', 'other_4.mp3', '私人評估句子。', 0, 0)             # on the private evaluation list (Simplified there)
    write(os.path.join(d, 'other.tsv'), tsv(other))
    durations = 'clip\tduration[ms]\n' + ''.join(f'{p}\t3600\n' for _c, p, *_ in
                                                  [(0, f'train_{i}.mp3') for i in range(6)]
                                                  + [(0, f'dev_{i}.mp3') for i in range(12)]
                                                  + [(0, 'test_0.mp3'), (0, 'test_1.mp3')]
                                                  + [(0, f'other_{i}.mp3') for i in range(10)])
    write(os.path.join(d, 'clip_durations.tsv'), durations)
    return d


class Selection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = make_transcripts(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def paths(self, rows):
        return [r['path'] for r in rows]

    def test_the_dev_loss_clips_are_the_sample_the_mix_builders_draw(self):
        subsets, _ = cx.select(self.d, dev_sample_n=3)
        dev_rows = cx.read_tsv(os.path.join(self.d, 'dev.tsv'))
        self.assertEqual(self.paths(subsets['dev_loss']), [r['path'] for r in random.Random(0).sample(dev_rows, 3)])

    def test_dev_extra_is_the_rest_minus_test_speakers_and_test_sentences(self):
        subsets, rep = cx.select(self.d, dev_sample_n=3)
        loss = set(self.paths(subsets['dev_loss']))
        extra = set(self.paths(subsets['dev_extra']))
        self.assertFalse(loss & extra)                                    # the 300 are never trained on
        self.assertNotIn('dev_5.mp3', extra)                              # a test speaker
        self.assertNotIn('dev_7.mp3', extra)                              # a test sentence
        expected = {f'dev_{i}.mp3' for i in range(12)} - loss - {'dev_5.mp3', 'dev_7.mp3'}
        self.assertEqual(extra, expected)
        steps = {s['step']: s['clips'] for s in rep['dev_extra_steps']}
        self.assertEqual(steps['clips in the mirror'], 9)
        self.assertEqual(steps['client_id not in CV test'], 9 - (1 if 'dev_5.mp3' not in loss else 0))

    def test_no_clip_of_a_test_speaker_survives_anywhere(self):
        subsets, rep = cx.select(self.d, dev_sample_n=3)
        test_clients = {r['client_id'] for r in cx.read_tsv(os.path.join(self.d, 'test.tsv'))}
        for name in ('dev_extra', 'other'):
            self.assertFalse(any(r['client_id'] in test_clients for r in subsets[name]), name)
        self.assertNotIn('other_1.mp3', self.paths(subsets['other']))
        self.assertEqual(rep['test_clients'], 2)

    def test_other_loses_test_sentences_empty_sentences_and_the_dev_loss_sentences(self):
        subsets, rep = cx.select(self.d, dev_sample_n=3)
        got = set(self.paths(subsets['other']))
        self.assertNotIn('other_2.mp3', got)
        self.assertNotIn('other_3.mp3', got)
        self.assertEqual(got, {f'other_{i}.mp3' for i in range(10)} - {'other_1.mp3', 'other_2.mp3', 'other_3.mp3'})
        steps = [(s['step'], s['clips']) for s in rep['other_steps']]
        self.assertEqual(steps[0], ('clips in the mirror', 10))
        self.assertEqual(steps[-1][1], 7)
        # a sentence of the dev-loss set is dropped from "other" as well
        subsets2, _ = cx.select(self.d, dev_sample_n=12)
        loss_sentences = {r['sentence'] for r in subsets2['dev_loss']}
        self.assertTrue(loss_sentences)
        self.assertFalse(any(r['sentence'] in loss_sentences for r in subsets2['other']))

    def test_the_private_evaluation_list_matches_across_scripts_and_prints_only_counts(self):
        subsets, rep = cx.select(self.d, exclude_texts=['私人评估句子。'], dev_sample_n=3)   # Simplified in the list
        self.assertNotIn('other_4.mp3', self.paths(subsets['other']))
        self.assertEqual(rep['private_sentences_given'], 1)
        self.assertNotIn('私人', json.dumps(rep, ensure_ascii=False))
        # the control: without the list the clip is kept
        self.assertIn('other_4.mp3', self.paths(cx.select(self.d, dev_sample_n=3)[0]['other']))

    def test_train_speakers_and_the_calibration_sample(self):
        subsets, rep = cx.select(self.d, dev_sample_n=3, calibration_n=4)
        self.assertEqual(len(subsets['train']), 6)
        self.assertEqual(len(subsets['calibration']), 4)
        self.assertTrue(set(self.paths(subsets['calibration'])) <= set(self.paths(subsets['train'])))
        self.assertEqual(rep['train_clients_in_test'], 0)
        self.assertEqual(rep['hours']['train'], round(6 * 3.6 / 3600, 2))


class Text(unittest.TestCase):
    def test_fold_ignores_script_punctuation_and_case(self):
        self.assertEqual(cx.fold('這個軟體，說明了「台灣」。'), cx.fold('这个软体 说明了 台湾'))
        self.assertEqual(cx.fold('Hello, World!'), 'helloworld')
        self.assertEqual(cx.fold('，。！'), '')
        self.assertNotEqual(cx.fold('今天天氣很好'), cx.fold('今天天氣很壞'))


def levenshtein(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j - 1] + (ca != cb), prev[j] + 1, cur[-1] + 1))
        prev = cur
    return prev[-1]


class Alignment(unittest.TestCase):
    def test_a_perfect_hypothesis_costs_nothing(self):
        self.assertEqual(cx.align_errors(['今天天氣', '很好'], '今天天氣很好'), [(0, 4), (0, 2)])

    def test_a_substitution_is_charged_to_the_clip_it_falls_in(self):
        self.assertEqual(cx.align_errors(['今天天氣', '很好', '再見'], '今天天氣很壞再見'), [(0, 4), (1, 2), (0, 2)])

    def test_a_missing_clip_is_all_deletions_of_that_clip(self):
        self.assertEqual(cx.align_errors(['今天天氣', '很好', '再見'], '今天天氣再見'), [(0, 4), (2, 2), (0, 2)])

    def test_an_insertion_is_charged_to_the_clip_before_it(self):
        self.assertEqual(cx.align_errors(['今天天氣', '很好'], '今天天氣謝謝很好'), [(2, 4), (0, 2)])
        self.assertEqual(cx.align_errors(['今天', '很好'], '謝今天很好'), [(1, 2), (0, 2)])    # a leading one: the first clip

    def test_an_empty_hypothesis_deletes_everything(self):
        self.assertEqual(cx.align_errors(['今天', '很好'], ''), [(2, 2), (2, 2)])

    def test_the_charged_errors_always_add_up_to_the_edit_distance(self):
        rng = random.Random(7)
        alphabet = '今天氣很好再見謝一二三'
        for _ in range(300):
            refs = [''.join(rng.choice(alphabet) for _ in range(rng.randint(1, 7))) for _ in range(rng.randint(1, 5))]
            hyp = ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
            res = cx.align_errors(refs, hyp)
            self.assertEqual(sum(e for e, _ in res), levenshtein(''.join(refs), hyp), (refs, hyp))
            self.assertEqual([n for _, n in res], [len(r) for r in refs])


class Windows(unittest.TestCase):
    def clips(self, durations):
        return [{'path': f'c{i}.mp3', 'duration': d} for i, d in enumerate(durations)]

    def test_packing_respects_the_window_the_gap_and_the_count(self):
        w = cx.pack_windows(self.clips([5.0] * 10), max_seconds=28.0, gap=1.0, max_clips=8)
        self.assertEqual([len(x) for x in w], [4, 4, 2])                      # 4 x 5 s + 3 s of gaps = 23 s, a fifth would be 29 s
        w = cx.pack_windows(self.clips([1.0] * 20), max_seconds=28.0, gap=1.0, max_clips=8)
        self.assertEqual([len(x) for x in w], [8, 8, 4])
        for window in cx.pack_windows(self.clips([3.1, 4.2, 6.0, 2.2, 7.7, 1.1, 9.3] * 5)):
            self.assertLessEqual(sum(c['duration'] for c in window) + (len(window) - 1) * cx.GAP_S, cx.MAX_WINDOW_S)

    def test_order_is_kept_and_nothing_is_lost(self):
        clips = self.clips([3.0, 20.0, 3.0, 29.5, 1.0])
        windows = cx.pack_windows(clips)
        self.assertEqual([c['path'] for w in windows for c in w], [c['path'] for c in clips])
        self.assertIn(['c3.mp3'], [[c['path'] for c in w] for w in windows])     # an over-long clip is alone

    def test_a_window_id_is_stable(self):
        w = cx.pack_windows(self.clips([5.0] * 3))[0]
        self.assertEqual(cx.window_id(w), 'c0.mp3+3')


class Threshold(unittest.TestCase):
    def test_quantile_and_threshold(self):
        v = list(range(1, 101))
        self.assertAlmostEqual(cx.quantile(v, 0.5), 50.5)
        self.assertEqual(cx.quantile(v, 0.0), 1)
        self.assertEqual(cx.quantile(v, 1.0), 100)
        t = cx.choose_threshold([x / 100 for x in v], share=0.03)
        self.assertAlmostEqual(sum(x / 100 > t for x in v) / 100, 0.03, delta=0.011)     # drops ~3% of the good clips
        with self.assertRaises(ValueError):
            cx.quantile([], 0.5)

    def test_describe(self):
        d = cx.describe([0.0, 0.1, 0.2, 0.3])
        self.assertEqual((d['n'], d['mean']), (4, 0.15))
        self.assertIn('p97', d)


class Scoring(unittest.TestCase):
    def make(self, sentences, durations):
        clips = [{'path': f'c{i}.mp3', 'sentence': s, 'duration': d, 'client_id': 'X'}
                 for i, (s, d) in enumerate(zip(sentences, durations))]
        return clips, cx.pack_windows(clips, max_clips=3)

    @staticmethod
    def audio(clip):
        return np.zeros(int(clip['duration'] * 16000), dtype='float32')

    def transcriber(self, windows, hyps):
        """The fake model: it recognises a window by its length in samples."""
        table = {}
        for w, h in zip(windows, hyps):
            n = sum(int(c['duration'] * 16000) for c in w) + (len(w) - 1) * int(cx.GAP_S * 16000)
            table[n] = h
        return lambda a: table[len(a)]

    def test_per_clip_scores_from_a_packed_window(self):
        clips, windows = self.make(['今天天氣很好。', '我要去台北。', '再見。', '晚安。'], [3.0, 4.0, 2.0, 2.5])
        hyps = ['今天天氣很好我要去台南再見', '晚安']                    # one wrong character in clip 1
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 's', 'scores.jsonl')
            n = cx.score_windows(windows, self.audio, self.transcriber(windows, hyps), out)
            self.assertEqual(n, 2)
            rows = {r['path']: r for r in cx.read_scores(out)}
        self.assertEqual([rows[f'c{i}.mp3']['errors'] for i in range(4)], [0, 1, 0, 0])
        self.assertAlmostEqual(rows['c1.mp3']['cer'], 1 / 5)
        self.assertEqual(rows['c0.mp3']['n_clips'], 3)

    def test_a_wrong_label_scores_high_and_a_good_one_scores_zero(self):
        clips, windows = self.make(['今天天氣很好。', '完全不相干的標註。'], [3.0, 3.0])
        hyps = ['今天天氣很好我今天要去上班']
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'scores.jsonl')
            cx.score_windows(windows, self.audio, self.transcriber(windows, hyps), out)
            rows = {r['path']: r['cer'] for r in cx.read_scores(out)}
        self.assertEqual(rows['c0.mp3'], 0.0)
        self.assertGreater(rows['c1.mp3'], 0.8)

    def test_a_killed_run_resumes_without_redoing_or_duplicating(self):
        clips, windows = self.make(['一二三四五。', '六七八九十。', '甲乙丙丁戊。', '己庚辛壬癸。'], [20.0, 20.1, 20.2, 20.3])
        self.assertEqual(len(windows), 4)
        hyps = ['一二三四五', '六七八九十', '甲乙丙丁戊', '己庚辛壬癸']
        fake = self.transcriber(windows, hyps)
        calls = []

        def dying(a):
            calls.append(1)
            if len(calls) == 3:
                raise KeyboardInterrupt
            return fake(a)
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'scores.jsonl')
            with self.assertRaises(KeyboardInterrupt):
                cx.score_windows(windows, self.audio, dying, out)
            with open(out, 'a', encoding='utf-8') as f:
                f.write('{"window": "torn')                           # the process died mid-line
            self.assertEqual(len(cx.load_done(out)), 2)
            self.assertEqual(cx.score_windows(windows, self.audio, fake, out), 2)       # only the remainder
            self.assertEqual(cx.score_windows(windows, self.audio, fake, out), 0)       # and then nothing
            rows = cx.read_scores(out)
        self.assertEqual(sorted(r['path'] for r in rows), ['c0.mp3', 'c1.mp3', 'c2.mp3', 'c3.mp3'])   # no duplicates
        self.assertTrue(all(r['cer'] == 0 for r in rows))


class Cli(unittest.TestCase):
    def test_finalize_keeps_below_and_drops_above_the_threshold_and_refuses_unscored(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = [{'path': f'o{i}.mp3', 'sentence': 's', 'duration': 3600.0, 'client_id': 'X'} for i in range(4)]
            os.makedirs(os.path.join(tmp, 'selection'))
            cx._write_jsonl(os.path.join(tmp, 'selection', 'other.jsonl'), rows)
            os.makedirs(os.path.join(tmp, 'scores'))
            cx._write_jsonl(os.path.join(tmp, 'scores', 'other-m8.0of1.jsonl'),
                            [{'window': 'w', 'path': f'o{i}.mp3', 'errors': e, 'ref_len': 10, 'cer': e / 10, 'n_clips': 4}
                             for i, e in enumerate([0, 1, 4, 9])])
            buf = io.StringIO()
            old, sys.stdout = sys.stdout, buf
            try:
                rc = cx.main(['finalize', '--out', tmp, '--threshold', '0.3'])
            finally:
                sys.stdout = old
            self.assertEqual(rc, 0)
            with open(os.path.join(tmp, 'selection', 'other-filter-summary.json'), encoding='utf-8') as f:
                summary = json.load(f)
            self.assertEqual((summary['kept'], summary['dropped'], summary['unscored']), (2, 2, 0))
            self.assertEqual((summary['kept_hours'], summary['dropped_hours']), (2.0, 2.0))
            with open(os.path.join(tmp, 'selection', 'other-kept.jsonl'), encoding='utf-8') as f:
                kept = [json.loads(l)['path'] for l in f]
            self.assertEqual(kept, ['o0.mp3', 'o1.mp3'])
            cx._write_jsonl(os.path.join(tmp, 'selection', 'other.jsonl'), rows + [dict(rows[0], path='o9.mp3')])
            sys.stdout = io.StringIO()
            try:
                self.assertEqual(cx.main(['finalize', '--out', tmp, '--threshold', '0.3']), 1)    # one clip never scored
            finally:
                sys.stdout = old


@unittest.skipUnless(shutil.which('ffmpeg'), 'ffmpeg is needed to make and decode an mp3')
class Decode(unittest.TestCase):
    def test_an_mp3_in_a_tar_becomes_a_16k_mono_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, 'src.wav')
            sf.write(src, (np.random.default_rng(1).standard_normal(48000 * 2) * 3000).astype('int16'), 48000)
            mp3 = os.path.join(tmp, 'zh-TW_x', 'common_voice_zh-TW_1.mp3')
            os.makedirs(os.path.dirname(mp3))
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', src, '-ac', '2', mp3], check=True)
            os.makedirs(os.path.join(tmp, 'raw', 'audio', 'other'))
            subprocess.run(['tar', '-cf', os.path.join(tmp, 'raw', 'audio', 'other', 'zh-TW_x.tar'), '-C', tmp, 'zh-TW_x'], check=True)
            index = cx.index_tars(os.path.join(tmp, 'raw'), 'other')
            self.assertEqual(list(index), ['common_voice_zh-TW_1.mp3'])
            out = os.path.join(tmp, 'o.wav')
            dur = cx.decode_clip(*index['common_voice_zh-TW_1.mp3'], out)
            info = sf.info(out)
            self.assertEqual((info.samplerate, info.channels, info.subtype), (16000, 1, 'PCM_16'))
            self.assertAlmostEqual(dur, 2.0, delta=0.1)


if __name__ == '__main__':
    unittest.main()
