# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""tools/gpu-train/splice_rows.py (#243): a re-spoken span in place of the wrong one, on made-up signals."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import json
import tempfile
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'gpu-train'))

import splice_rows as s  # noqa: E402

SR = s.SR
ROOM = 0.001             # -60 dBFS
TEXT, SPAN = '甲甲甲乙乙乙丙丙丙', (3, 6)


def room(seconds, level=ROOM, seed=0):
    return (np.random.default_rng(seed).standard_normal(round(seconds * SR)) * level).astype(np.float32)


def put(x, at, seconds, hz, level=0.1):
    """Add a tone, the 'speech' of these tests, at `at` seconds, with 10 ms ramps."""
    n = round(seconds * SR)
    tone = np.sin(2 * np.pi * hz * np.arange(n) / SR) * level * np.sqrt(2)
    ramp = np.minimum(1, np.minimum(np.arange(n), np.arange(n)[::-1]) / 160)
    a = round(at * SR)
    x[a:a + n] += (tone * ramp).astype(np.float32)
    return x


def recording(pause=0.3, level=ROOM):
    """0.3 s of room, then three words of 0.9 s at 300, 700 and 1500 Hz with a pause between them, then room."""
    x = room(0.3 + 3 * 0.9 + 2 * pause + 0.3, level)
    for i, hz in enumerate((300, 700, 1500)):
        put(x, 0.3 + i * (0.9 + pause), 0.9, hz)
    return x, 0.3 + 0.9 + pause, 0.3 + 2 * 0.9 + pause          # and the borders of the second word


def near(t):
    """What borders_from_tokens says about a border at t: a time in the token before and one in the token after."""
    return t - 0.2, t + 0.17


def respoken(level=0.1, seconds=0.6, noise=ROOM, hz=2300):
    return put(room(seconds + 0.6, noise, 1), 0.3, seconds, hz, level)


def power(x, hz):
    """Amplitude (rms) of one frequency in x."""
    n = np.arange(len(x))
    return float(np.sqrt(2) * abs(np.mean(x * np.exp(-2j * np.pi * hz * n / SR))))


def rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def do(pause=0.3, new=None, **more):
    x, a, b = recording(pause)
    return x, s.splice(x, TEXT, SPAN, near(a), near(b), respoken() if new is None else new, '丁丁', **more)


class Label(unittest.TestCase):
    def test_only_the_span_changes(self):
        self.assertEqual(do()[1].text, '甲甲甲丁丁丙丙丙')
        self.assertEqual(s.new_label('用 git 來', (2, 5), ' GitHub '), '用 GitHub 來')

    def test_a_space_comes_only_between_two_latin_words(self):
        self.assertEqual(s.new_label('open檔案now', (4, 6), 'the file'), 'open the file now')
        self.assertEqual(s.new_label('打開檔案夾', (2, 4), 'git'), '打開git夾')

    def test_an_empty_span_or_correction_is_refused(self):
        for span, new in (((2, 2), '丁'), ((0, 99), '丁'), ((0, 1), '。')):
            with self.assertRaises(s.Refused) as e:
                s.new_label('甲乙丙', span, new)
            self.assertEqual(e.exception.reason, 'text')


class Sound(unittest.TestCase):
    def test_the_old_word_is_gone_the_new_one_is_there_and_the_rest_is_untouched(self):
        x, y = do()
        self.assertLess(power(y.audio, 700), 0.001)
        self.assertGreater(power(y.audio, 2300), 0.015)
        first, last = round(1.3 * SR), round(1.3 * SR)           # up to 100 ms into each pause
        np.testing.assert_array_equal(y.audio[:first], x[:first])
        np.testing.assert_array_equal(y.audio[-last:], x[-last:])

    def test_the_length_is_the_kept_part_plus_the_new_word(self):
        x, y = do()
        # word 2 (0.9 s) out, word 4 (0.6 s) in; the pauses stay, and each side keeps the 30 ms margin
        want = len(x) - 0.9 * SR + 0.6 * SR + 2 * s.MARGIN
        self.assertAlmostEqual(len(y.audio), want, delta=0.06 * SR)
        x, long = do(new=respoken(seconds=1.6))
        self.assertAlmostEqual(len(long.audio) - len(y.audio), SR, delta=2 * s.HOP)

    def test_what_is_left_of_the_old_word_in_the_pause_is_thrown_away(self):
        x, a, b = recording()
        put(x, a - 0.10, 0.08, 4000, 0.0012)                     # weak beginning: too weak to end the pause
        put(x, b + 0.02, 0.08, 4000, 0.0012)
        self.assertGreater(power(x[round((a - 0.1) * SR):round((a - 0.02) * SR)], 4000), 0.0008)
        y = s.splice(x, TEXT, SPAN, near(a), near(b), respoken(), '丁丁').audio
        got = max(power(y[i:i + 1280], 4000) for i in range(0, len(y) - 1280, 320))
        self.assertLess(got, 0.0004)

    def test_no_click_at_a_seam(self):
        # A hum in the room and none in the new sound: joined hard, the hum breaks off with a jump.
        x, a, b = recording(level=1e-5)
        jumps = []
        for phase in np.linspace(0, 2 * np.pi, 9):               # the seams at nine places of the hum
            hum = 0.0025 * np.sin(2 * np.pi * 50 * np.arange(len(x)) / SR + phase)
            y = s.splice(x + hum.astype(np.float32), TEXT, SPAN, near(a), near(b), respoken(noise=1e-5), '丁丁')
            d = np.abs(np.diff(y.audio))
            quiet = d[round(0.05 * SR):round(0.25 * SR)].max()   # the room before the first word
            first, last = y.info['seams']                        # and 200 ms of pause beyond them
            jumps += [d[first - 3200:first + s.XFADE + 40].max() / quiet, d[last - 40:last + 3200].max() / quiet]
        self.assertLess(max(jumps), 2)                           # joined hard: about 30

    def test_a_recording_that_begins_inside_the_word_makes_no_click(self):
        full = respoken(seconds=0.8)
        full[round(0.6 * SR):round(0.7 * SR)] *= 0.02            # between two syllables
        cut = full[round(0.35 * SR) + 2:round(1.005 * SR) + 2]   # speech at the very first and last sample
        self.assertGreater(min(abs(cut[0]), abs(cut[-1])), 0.05)
        _, y = do(new=cut)
        tone = np.abs(np.diff(cut)).max()
        self.assertLess(np.abs(np.diff(y.audio)).max(), 1.1 * tone)
        at = y.info['seams'][0] + s.XFADE + s.MARGIN
        self.assertLess(np.abs(y.audio[at - 20:at + 4]).max(), 0.02)
        at = y.info['seams'][1] - s.MARGIN
        self.assertLess(np.abs(y.audio[at - 4:at + 20]).max(), 0.02)

    def test_the_click_of_a_key_does_not_count_as_speech(self):
        clicked = respoken()
        for at in (0.05, 1.15):                                  # 5 ms, as loud as the word
            clicked[round(at * SR):round(at * SR) + 80] += 0.2 * (-1.0) ** np.arange(80, dtype=np.float32)
        for got, want in zip(s.trim(clicked), s.trim(respoken())):
            self.assertAlmostEqual(got, want, delta=2 * s.HOP)

    def test_the_new_word_is_as_loud_as_the_rest(self):
        for level in (0.04, 0.25):
            _, y = do(new=respoken(level=level, noise=ROOM / 10))
            at = y.info['seams'][0] + round(0.2 * SR)
            self.assertAlmostEqual(rms(y.audio[at:at + 4800]), 0.1, delta=0.006)
            self.assertAlmostEqual(y.info['gain_db'], 20 * np.log10(0.1 / level), delta=0.5)

    def test_the_room_tone_goes_on_under_a_silent_recording(self):
        _, y = do(new=respoken(noise=0.0))
        at = y.info['seams'][0] + s.XFADE
        self.assertAlmostEqual(20 * np.log10(rms(y.audio[at:at + s.MARGIN - s.HOP]) / ROOM), 0, delta=2)

    def test_nothing_is_clipped(self):
        x, a, b = recording()
        x = x * 3.5                                              # speech peaks at 0.5 ...
        x[round(0.5 * SR)] = 0.98
        new = respoken()
        new[round(0.5 * SR)] = 0.45                              # ... and this one would reach about 1.6
        y = s.splice(x, TEXT, SPAN, near(a), near(b), new, '丁丁')
        self.assertGreater(y.info['gain_db'], 10)
        self.assertAlmostEqual(float(np.abs(y.audio).max()), s.PEAK, places=4)
        self.assertEqual(int((np.abs(y.audio) > 0.98).sum()), 1)
        first = slice(round(0.6 * SR), round(1.1 * SR))          # the whole clip is quieter, by one factor
        scale = rms(y.audio[first]) / rms(x[first])
        self.assertLess(scale, 0.7)
        np.testing.assert_allclose(y.audio[first], x[first] * scale, atol=1e-5)

    def test_the_seed_decides_every_sample(self):
        a, b, c = (do(new=respoken(noise=0.0), seed=n)[1].audio for n in (5, 5, 6))
        np.testing.assert_array_equal(a, b)
        self.assertFalse(np.array_equal(a, c))
        np.testing.assert_allclose(a, c, atol=0.02)

    def test_a_span_at_the_beginning_or_the_end_needs_one_pause(self):
        x, a, b = recording()
        y = s.splice(x, TEXT, (0, 3), (0.0, 0.4), near(1.2), respoken(), '丁丁')
        self.assertEqual((y.text, y.info['cuts']), ('丁丁乙乙乙丙丙丙', ['edge', 'pause']))
        self.assertLess(power(y.audio, 300), 0.001)
        y = s.splice(x, TEXT, (6, 9), near(2.7), (3.4, len(x) / SR), respoken(), '丁丁')
        self.assertEqual((y.text, y.info['cuts']), ('甲甲甲乙乙乙丁丁', ['pause', 'edge']))
        self.assertLess(power(y.audio, 1500), 0.001)


class Cuts(unittest.TestCase):
    def test_the_cut_is_the_middle_of_the_longest_pause_between_the_two_times(self):
        x, a, _ = recording()                                    # the pause is from a - 0.3 to a
        for between in ((a - 0.5, a - 0.25), (a - 0.2, a - 0.1), (a - 0.05, a + 0.3)):
            cut = s.find_cut(x, between)
            self.assertEqual(cut.kind, 'pause')
            self.assertAlmostEqual(cut.at / SR, a - 0.15, delta=0.02)
        self.assertIsNone(s.find_cut(x, (a + 0.05, a + 0.6)))
        self.assertIsNone(s.find_cut(x, (a - 0.6, a - 0.35)))
        x[round((a + 0.1) * SR):round((a + 0.2) * SR)] *= 0.001  # a shorter one, nearer to the later time
        self.assertAlmostEqual(s.find_cut(x, (a - 0.1, a + 0.2)).at / SR, a - 0.15, delta=0.02)

    def test_without_a_pause_it_is_a_dip_at_a_zero_crossing_and_only_when_allowed(self):
        x = put(room(2.0), 0.3, 1.4, 300)
        at = round(1.0 * SR)
        x[at - 480:at + 480] *= 0.1                              # 60 ms at -20 dB: no pause
        self.assertIsNone(s.find_cut(x, (0.8, 1.1)))
        cut = s.find_cut(x, (0.8, 1.1), allow_dip=True)
        self.assertEqual(cut.kind, 'dip')
        self.assertLess(abs(cut.at - at), 480)
        self.assertNotEqual(np.signbit(x[cut.at - 1]), np.signbit(x[cut.at]))
        self.assertIsNone(s.find_cut(x, (0.5, 0.8), allow_dip=True))            # loud everywhere there

    def test_the_borders_come_from_the_token_times(self):
        tokens = [('我', 0.1), ('們的', 0.4), ('，', 0.6), ('模型', 0.9), (' new', 1.2), ('。', 1.5)]
        self.assertEqual(s.borders_from_tokens(tokens, 1, 3, 2.0), ((0.1, 0.4), (0.4, 0.9)))
        self.assertEqual(s.borders_from_tokens(tokens, 0, 6, 2.0), ((0.0, 0.1), (0.9, 1.2)))
        self.assertEqual(s.borders_from_tokens(tokens, 7, 10, 2.0), ((0.9, 1.2), (1.2, 2.0)))
        self.assertEqual(s.borders_from_tokens(tokens, 2, 5, 2.0), (None, None))      # inside a token
        self.assertEqual(s.borders_from_tokens([('我', -0.01), ('們', 0.4)], 0, 2, 1.0), (None, (0.4, 1.0)))


class Refusals(unittest.TestCase):
    def refused(self, reason, x=None, start=None, end=None, new=None, new_text='丁丁', text=TEXT, span=SPAN):
        y, a, b = recording()
        with self.assertRaises(s.Refused) as e:
            s.splice(y if x is None else x, text, span, start or near(a), end or near(b),
                     respoken() if new is None else new, new_text)
        self.assertEqual(e.exception.reason, reason)
        self.assertIn(reason, s.REASONS)

    def test_borders_that_cannot_be_right(self):
        self.refused('borders', start=near(2.4), end=near(1.5))
        self.refused('borders', end=(2.3, 99.0))
        self.refused('borders', end=(2.6, 2.4))
        self.refused('borders', start=near(1.36), end=near(1.4))         # both reach one pause
        x, a, b = recording()
        with self.assertRaises(s.Refused) as e:
            s.splice(x, TEXT, SPAN, None, near(b), respoken(), '丁丁')
        self.assertEqual(e.exception.reason, 'borders')

    def test_a_span_or_a_new_word_at_an_impossible_speed(self):
        self.refused('rate', text='甲甲甲' + '乙' * 20 + '丙丙丙', span=(3, 23))
        self.refused('rate', new_text='丁' * 20)
        self.refused('rate', new=respoken(seconds=2.5), new_text='丁')

    def test_no_pause(self):
        self.refused('no_pause', x=recording(0.0)[0], start=near(1.2), end=near(2.1))

    def test_silence_instead_of_speech(self):
        self.refused('no_speech', new=room(1.0))
        self.refused('no_speech', new=np.zeros(SR, np.float32))
        self.refused('no_speech', x=np.zeros(4 * SR, np.float32))

    def test_loudness_too_far_apart(self):
        self.refused('loudness', new=respoken(level=0.02, noise=1e-5))
        self.refused('loudness', new=respoken(level=0.5))

    def test_a_row_that_would_be_too_long(self):
        x, a, b = recording()
        self.refused('too_long', x=np.concatenate([x, room(25.3)]), new=respoken(seconds=1.6))


class CommandLine(unittest.TestCase):
    def setUp(self):
        import soundfile as sf
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = tmp.name
        x, a, b = recording()
        for name, y in (('a.wav', x), ('new.wav', respoken()), ('faint.wav', respoken(level=0.01, noise=1e-5)),
                        ('held.wav', room(1.0, 0.05, 9))):
            sf.write(self.path(name), y, SR, subtype='PCM_16')
        self.rows = [{'audio': '/m.wav', 'text': '戊', 'duration': 1.0, 'src': 'cv17'}]
        self.write('train_mix.jsonl', self.rows)
        with open(self.path('train_mix.jsonl'), 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(self.path('GATES_OK'), 'w') as f:
            f.write(f'{digest}  train_mix.jsonl\n')
        job = {'audio': self.path('a.wav'), 'text': TEXT, 'span': SPAN, 'start': near(a), 'end': near(b),
               'respoken': self.path('new.wav'), 'new_text': '丁丁', 'src': 'user'}
        self.write('jobs.jsonl', [job, dict(job, respoken=self.path('faint.wav'))])

    def path(self, name):
        return os.path.join(self.d, name)

    def write(self, name, rows):
        with open(self.path(name), 'w', encoding='utf-8') as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)

    def run_it(self, held):
        self.write('held.jsonl', [{'audio': held, 'text': 'x'}])
        args = [v for k in ('mix', 'gates', 'jobs', 'wav-dir', 'out-mix', 'out-summary') for v in (
            f'--{k}', self.path({'mix': 'train_mix.jsonl', 'gates': 'GATES_OK', 'jobs': 'jobs.jsonl'}.get(k, k)))]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            s.main(args + ['--workers', '1', '--heldout', f'h={self.path("held.jsonl")}:{self.d}'])
        with open(self.path('out-mix'), encoding='utf-8') as f:
            return [json.loads(line) for line in f], out.getvalue()

    def test_the_new_row_is_marked_and_can_be_taken_out_again(self):
        import soundfile as sf
        rows, printed = self.run_it('held.wav')
        self.assertEqual(len(rows), 2)
        self.assertEqual(s.without_spliced(rows), self.rows)
        row = rows[1]
        self.assertEqual((row['src'], row['spliced_from'], row['text']), ('spliced', 'user', '甲甲甲丁丁丙丙丙'))
        self.assertEqual(row['spliced_original'], self.path('a.wav'))
        self.assertAlmostEqual(sf.info(row['audio']).duration, row['duration'], places=2)
        self.assertEqual(json.loads(printed)['refused'], {'loudness': 1})
        self.assertNotIn('丁', printed)
        self.assertNotIn('a.wav', printed)

    def test_a_recording_of_a_held_out_set_stops_everything(self):
        with self.assertRaisesRegex(SystemExit, 'held-out set'):
            self.run_it('new.wav')
        self.assertFalse(os.path.exists(self.path('out-mix')))


if __name__ == '__main__':
    unittest.main()
