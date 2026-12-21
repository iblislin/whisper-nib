# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/decontam_check.py (#177): audio hash, text key, near-duplicate search, the
positive control, and the two-step fingerprint / compare flow on synthetic clips.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_decontam_check

Every sentence below is invented; nothing here reads the maintainer's recordings.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import json
import struct
import tempfile
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location(
    'decontam_check', os.path.join(REPO, 'tools', 'decontam_check.py'))
dc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(dc)

ident = lambda s: s  # noqa: E731  (no OpenCC: these tests are about the matching)


def write_wav(path, samples, channels=1, rate=16000):
    with wave.open(path, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack('<%dh' % len(samples), *samples))


def fp(clip_id, text='', sha=None):
    return {'set': 's', 'id': clip_id, 'sha': sha, 'text': text}


class AudioDigest(unittest.TestCase):
    def test_a_stereo_file_hashes_its_first_channel_like_the_mono_file_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            mono, stereo = os.path.join(d, 'm.wav'), os.path.join(d, 's.wav')
            write_wav(mono, [1, 2, 3, 4])
            write_wav(stereo, [1, 9, 2, 9, 3, 9, 4, 9], channels=2)
            self.assertEqual(dc.audio_digest(mono), dc.audio_digest(stereo))
            self.assertIsNotNone(dc.audio_digest(mono))

    def test_a_different_sample_changes_the_hash_and_a_missing_file_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, 'a.wav'), os.path.join(d, 'b.wav')
            write_wav(a, [1, 2, 3])
            write_wav(b, [1, 2, 4])
            self.assertNotEqual(dc.audio_digest(a), dc.audio_digest(b))
            self.assertIsNone(dc.audio_digest(os.path.join(d, 'nope.wav')))


class TextKey(unittest.TestCase):
    def test_punctuation_space_width_and_case_do_not_matter(self):
        a = dc.text_key('Hello, 世界 ！ ABC', ident)
        b = dc.text_key('hello世界abc', ident)
        self.assertEqual(a, b)

    def test_s2twp_makes_simplified_and_traditional_one_key(self):
        self.assertEqual(dc.text_key('软件程序', None), dc.text_key('軟體程式', None))


class Near(unittest.TestCase):
    LONG = '今天下午我們要在會議室討論這個月的預算'

    def index(self, *texts):
        return dc.TrainIndex([fp(str(i), t) for i, t in enumerate(texts)], ident)

    def test_one_changed_character_of_a_long_text_is_near_not_exact(self):
        changed = self.LONG[:5] + '你' + self.LONG[6:]
        found = dc.match_counts(self.index(self.LONG), [fp('e', changed)], ident)
        self.assertEqual((found['exact'], found['near'], found['any']), (0, 1, 1))

    def test_the_same_text_is_exact_and_not_also_near(self):
        found = dc.match_counts(self.index(self.LONG), [fp('e', self.LONG + '。')], ident)
        self.assertEqual((found['exact'], found['near']), (1, 0))

    def test_a_text_below_the_threshold_is_not_near(self):
        other = self.LONG[:10] + '完全不同的另外一些字詞'
        found = dc.match_counts(self.index(self.LONG), [fp('e', other)], ident)
        self.assertEqual(found['any'], 0)

    def test_a_text_that_is_half_alike_is_not_near(self):
        half = self.LONG[:10] + '甲乙丙丁戊己庚辛壬癸'[:len(self.LONG) - 10]
        self.assertGreater(dc.similarity(self.LONG, half), 0.45)
        self.assertLess(dc.similarity(self.LONG, half), 0.9)
        self.assertEqual(dc.match_counts(self.index(self.LONG), [fp('e', half)], ident)['near'], 0)

    def test_two_edits_in_twenty_characters_are_near_although_they_spoil_four_bigrams(self):
        base = '甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉'
        probe = base[:4] + '龜' + base[5:14] + '鶴' + base[15:]
        self.assertEqual((len(base), dc.edit_distance(base, probe)), (20, 2))
        self.assertEqual(dc.match_counts(self.index(base), [fp('e', probe)], ident)['near'], 1)

    def test_three_edits_in_twenty_characters_are_found_as_candidates_but_below_the_threshold(self):
        base = '甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉'
        probe = base[:8] + '龜鶴鷹' + base[11:]          # three neighbouring edits spoil only four bigrams
        self.assertEqual(dc.edit_distance(base, probe), 3)
        self.assertLess(dc.similarity(base, probe), 0.9)
        index = self.index(base)
        grams = sorted(dc.bigrams(probe), key=lambda g: len(index.postings.get(g, ())))
        self.assertTrue(any(index.postings.get(g) for g in grams[:5]))      # the train text IS a candidate
        self.assertEqual(dc.match_counts(index, [fp('e', probe)], ident)['near'], 0)

    def test_a_short_text_is_only_compared_exactly(self):
        found = dc.match_counts(self.index('你好嗎'), [fp('e', '你好馬')], ident)
        self.assertEqual(found['any'], 0)

    def test_the_index_finds_what_a_brute_force_search_finds(self):
        import random
        rng = random.Random(7)
        alphabet = '甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥'
        train = [''.join(rng.choice(alphabet) for _ in range(rng.randint(10, 24))) for _ in range(150)]
        index = self.index(*train)
        for base in train[:40]:
            pos = rng.randrange(len(base))
            probe = base[:pos] + rng.choice(alphabet) + base[pos + 1:]
            want = any(t != probe and dc.similarity(probe, t) >= 0.9 for t in set(train))
            self.assertEqual(index.near(probe), want, (probe, want))


class Counting(unittest.TestCase):
    def test_audio_matches_are_counted_per_eval_clip(self):
        index = dc.TrainIndex([fp('t1', '', 'aa'), fp('t2', '', 'bb')], ident)
        found = dc.match_counts(index, [fp('e1', '', 'aa'), fp('e2', '', 'cc'), fp('e3', '', None)], ident)
        self.assertEqual((found['clips'], found['audio'], found['any']), (3, 1, 1))
        self.assertEqual(found['ids']['audio'], ['e1'])


class Control(unittest.TestCase):
    ROWS = [fp('e1', '今天下午我們要在會議室討論這個月的預算', 'aa')]

    def test_every_rule_finds_its_planted_copy(self):
        self.assertEqual(sorted(dc.control('x', self.ROWS, ident)), ['audio', 'exact', 'near'])

    def test_a_set_without_text_checks_only_the_audio_rule(self):
        self.assertEqual(dc.control('x', [fp('e', '', 'aa')], ident), ['audio'])

    def test_a_broken_detector_stops_the_report(self):
        original = dc.match_counts

        def blind(index, rows, convert=None):
            out = original(index, rows, convert)
            out['exact'] = 0
            return out
        dc.match_counts = blind
        try:
            with self.assertRaises(SystemExit):
                dc.control('x', self.ROWS, ident)
        finally:
            dc.match_counts = original


class Flow(unittest.TestCase):
    def test_fingerprint_then_compare_on_synthetic_clips(self):
        with tempfile.TemporaryDirectory() as d:
            for name, samples in (('t1', [1, 2, 3]), ('t2', [4, 5, 6]), ('e1', [1, 2, 3]), ('e2', [7, 8, 9])):
                write_wav(os.path.join(d, name + '.wav'), samples)

            def manifest(name, rows):
                path = os.path.join(d, name + '.jsonl')
                with open(path, 'w', encoding='utf-8') as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False) + '\n')
                return path
            tm = manifest('train', [{'audio': 't1.wav', 'text': '甲乙丙丁戊己庚辛', 'src': 'a'},
                                    {'audio': 't2.wav', 'text': '另一句不相干的話', 'src': 'b'}])
            em = manifest('eval', [{'audio': 'e1.wav', 'text': '完全沒有關係'},
                                   {'audio': 'e2.wav', 'text': '甲乙丙丁戊己庚辛。'}])
            out_a = os.path.join(d, 'priv', 'train-a.fp.jsonl')
            out_e = os.path.join(d, 'priv', 'eval.fp.jsonl')
            rows = dc.collect('jsonl', tm, d, [], where_src='a')
            self.assertEqual(len(rows), 1)
            self.assertEqual(dc.fingerprint('train-a', rows, 1, out_a), (1, 0))
            self.assertEqual(dc.fingerprint('eval', dc.collect('jsonl', em, d, []), 1, out_e), (2, 0))
            self.assertEqual(os.stat(out_a).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(os.path.dirname(out_a)).st_mode & 0o777, 0o700)
            table, controls, sizes = dc.compare([out_a], [out_e], 0.9, 10, ident)
            cell = table['eval']['train-a']
            self.assertEqual((cell['clips'], cell['audio'], cell['exact'], cell['any']), (2, 1, 1, 2))
            self.assertIn('eval (2)', dc.format_table(table, sizes))


class Corrections(unittest.TestCase):
    def test_labels_come_from_strong_then_weak_and_exclusions_are_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'labeled'))
            for n in ('a', 'b', 'c', 'd', 'e'):
                write_wav(os.path.join(d, 'labeled', n + '.wav'), [1])

            def put(name, rows):
                with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False) + '\n')
            put('corrections.jsonl', [
                {'wav': 'a.wav', 'corrected': '甲', 'action': 'accept'},
                {'wav': 'b.wav', 'corrected': '乙', 'action': 'edit'},
                {'wav': 'b.wav', 'corrected': '乙乙', 'corrected_normalized': '乙乙乙', 'action': 'edit'},
                {'wav': 'c.wav', 'corrected': '丙', 'action': 'accept'},
                {'wav': 'd.wav', 'corrected': '', 'action': 'exclude'}])
            put('corrections-weak.jsonl', [{'wav': 'e.wav', 'corrected': '戊', 'action': 'weak'}])
            put('training-exclusions.jsonl', [{'wav': 'c.wav', 'excluded': True},
                                              {'wav': 'a.wav', 'excluded': True},
                                              {'wav': 'a.wav', 'excluded': False}])
            got = dict(dc.corrections_rows(d))
            self.assertEqual(got, {'a.wav': '甲', 'b.wav': '乙乙乙', 'e.wav': '戊'})


if __name__ == '__main__':
    unittest.main()
