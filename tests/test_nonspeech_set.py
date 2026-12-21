# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/nonspeech_set.py (#177): the synthetic clips, the FSD50K selection rules (licence,
voice labels, length), the split-zip reader, and the private cut. No network, and nothing of the
maintainer's recordings: every recording below is synthetic.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_nonspeech_set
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
import zlib

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location('nonspeech_set', os.path.join(REPO, 'tools', 'nonspeech_set.py'))
ns = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ns)

CC0 = 'http://creativecommons.org/publicdomain/zero/1.0/'
BY = 'http://creativecommons.org/licenses/by/3.0/'
NC = 'http://creativecommons.org/licenses/by-nc/3.0/'
GOOD_SIZE = 5 * 88200 + 44


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class Synthetic(unittest.TestCase):
    def test_the_same_seed_gives_the_same_clips_and_another_seed_does_not(self):
        a, b, c = ns.synthetic_clips(1), ns.synthetic_clips(1), ns.synthetic_clips(2)
        self.assertEqual([x[0] for x in a], [x[0] for x in b])
        for x, y in zip(a, b):
            self.assertTrue(np.array_equal(x[3], y[3]))
        noisy = [i for i, x in enumerate(a) if x[1] in ('white', 'pink', 'dither')]
        self.assertTrue(all(not np.array_equal(a[i][3], c[i][3]) for i in noisy))

    def test_silence_is_exactly_zero_and_noise_has_its_target_level(self):
        for cid, group, level, clip in ns.synthetic_clips(177):
            self.assertEqual(clip.dtype, np.int16)
            if group == 'silence':
                self.assertFalse(clip.any(), cid)
            elif group in ('white', 'pink'):
                self.assertAlmostEqual(ns.rms_dbfs(clip), level, delta=0.3, msg=cid)

    def test_pink_noise_has_more_low_frequency_energy_than_white(self):
        clips = dict((c[0], c[3]) for c in ns.synthetic_clips(177))

        def low_share(x):
            p = np.abs(np.fft.rfft(x.astype(float))) ** 2
            return p[:len(p) // 16].sum() / p.sum()
        self.assertGreater(low_share(clips['pink-m40-10s']), 4 * low_share(clips['white-m40-10s']))

    def test_every_clip_is_between_one_and_thirty_seconds(self):
        for cid, _g, _l, clip in ns.synthetic_clips(177):
            self.assertTrue(ns.MIN_S * ns.SR <= len(clip) <= ns.MAX_S * ns.SR, cid)


class Resample(unittest.TestCase):
    def test_a_tone_keeps_its_frequency_and_length_at_16k(self):
        rate = 44100
        t = np.arange(rate) / rate
        out = ns.resample_fft(np.sin(2 * np.pi * 1000 * t) * 0.5, rate)
        self.assertEqual(len(out), 16000)
        peak = np.argmax(np.abs(np.fft.rfft(out)))
        self.assertEqual(peak, 1000)
        self.assertAlmostEqual(float(np.sqrt(np.mean(out ** 2))), 0.5 / np.sqrt(2), delta=0.01)


class Selection(unittest.TestCase):
    def table(self, **clips):
        """clips: fname -> (labels, licence, size)"""
        rows, info, sizes = [], {}, {}
        for fname, (labels, lic, size) in clips.items():
            rows.append({'fname': fname, 'labels': labels})
            info[fname] = {'license': lic, 'uploader': 'u', 'title': 't'}
            sizes[fname] = size
        return rows, info, sizes

    def test_only_cc0_and_cc_by_clips_without_voice_labels_of_the_right_length_qualify(self):
        rows, info, sizes = self.table(**{
            '1': ('Typing,Computer_keyboard', CC0, GOOD_SIZE),
            '2': ('Typing', BY, GOOD_SIZE),
            '3': ('Typing', NC, GOOD_SIZE),                                # licence
            '4': ('Typing,Speech', CC0, GOOD_SIZE),                        # a voice
            '5': ('Typing,Male_singing', CC0, GOOD_SIZE),                  # a voice
            '6': ('Typing', CC0, 20000),                                   # under a second
            '7': ('Typing', CC0, 40 * 88200),                              # over thirty seconds
            '8': ('Bird', CC0, GOOD_SIZE),                                 # no category
            '9': ('Typing', 'http://creativecommons.org/licenses/sampling+/1.0/', GOOD_SIZE)})
        got = ns.select_candidates(rows, info, sizes, 12, 177)
        self.assertEqual(sorted(got['typing'], key=int), ['1', '2'])
        self.assertTrue(all(not v for k, v in got.items() if k != 'typing'))

    def test_a_clip_is_in_one_category_only_and_the_order_is_seeded(self):
        rows, info, sizes = self.table(**dict(
            (str(i), ('Typing,Breathing' if i % 2 else 'Piano', CC0, GOOD_SIZE)) for i in range(1, 40)))
        a = ns.select_candidates(rows, info, sizes, 12, 177)
        b = ns.select_candidates(rows, info, sizes, 12, 177)
        c = ns.select_candidates(rows, info, sizes, 12, 178)
        self.assertEqual(a, b)
        self.assertNotEqual(a['music'], c['music'])
        flat = [n for v in a.values() for n in v]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(a['breathing'], [])        # 'typing' comes first in CATEGORIES and took them


class FakeResponse(object):
    def __init__(self, data, size=None):
        self._data, self.headers = data, {'Content-Length': str(size)}

    def read(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Ranges(unittest.TestCase):
    BLOB = bytes(range(200))

    def opener(self, failures):
        calls = []

        def opener(req, timeout=None):
            calls.append(req.get_method())
            if req.get_method() == 'HEAD':
                return FakeResponse(b'', len(self.BLOB))
            lo, hi = [int(x) for x in req.headers['Range'].split('=')[1].split('-')]
            if failures:
                return FakeResponse(failures.pop(0))
            return FakeResponse(self.BLOB[lo:hi + 1])
        return opener, calls

    def test_a_range_is_read_and_counted(self):
        opener, calls = self.opener([])
        rf = ns.RangeFile('http://x/y', opener)
        self.assertEqual((rf.size, rf.read_at(10, 5), rf.requests, rf.bytes), (200, self.BLOB[10:15], 1, 5))

    def test_a_cut_off_or_short_reply_is_asked_again(self):
        import http.client
        opener, calls = self.opener([http.client.IncompleteRead(b'ab', 3), b'sho'])
        rf = ns.RangeFile('http://x/y', opener)
        self.assertEqual(rf.read_at(10, 5), self.BLOB[10:15])
        self.assertEqual(len(calls), 4)             # HEAD, two failures, one good reply

    def test_it_gives_up_after_the_attempts_and_says_why(self):
        opener, _calls = self.opener([b'x', b'x', b'x', b'x', b'x'])
        rf = ns.RangeFile('http://x/y', opener)
        with self.assertRaises(IOError):
            rf.read_at(10, 5)


def make_zip(members, disk_of=lambda i: 1, zip64=False):
    """Bytes of the LAST part of a split archive holding `members` ([(name, data, method)])
    with a (zip64) central directory, as FSD50K.eval_audio.zip has."""
    body, cd = b'', b''
    for i, (name, data, method) in enumerate(members):
        comp = zlib.compress(data)[2:-4] if method == 8 else data
        nb = name.encode()
        off = len(body)
        body += struct.pack('<4sHHHHHIIIHH', b'PK\x03\x04', 20, 0, method, 0, 0, 0, len(comp), len(data),
                            len(nb), 0) + nb + comp
        if zip64:
            extra = struct.pack('<HHQQQ', 1, 24, len(data), len(comp), off)
            cd += struct.pack('<4sHHHHHHIIIHHHHHII', b'PK\x01\x02', 45, 45, 0, method, 0, 0, 0,
                              0xFFFFFFFF, 0xFFFFFFFF, len(nb), len(extra), 0, 0xFFFF if False else disk_of(i), 0, 0,
                              0xFFFFFFFF) + nb + extra
        else:
            cd += struct.pack('<4sHHHHHHIIIHHHHHII', b'PK\x01\x02', 20, 20, 0, method, 0, 0, 0, len(comp),
                              len(data), len(nb), 0, 0, disk_of(i), 0, 0, off) + nb
    cd_off = len(body)
    out = body + cd
    if zip64:
        e64 = len(out)
        out += struct.pack('<4sQHHIIQQQQ', b'PK\x06\x06', 44, 45, 45, 1, 1, len(members), len(members), len(cd), cd_off)
        out += struct.pack('<4sIQI', b'PK\x06\x07', 1, e64, 2)
        out += struct.pack('<4sHHHHIIH', b'PK\x05\x06', 1, 1, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    else:
        out += struct.pack('<4sHHHHIIH', b'PK\x05\x06', 1, 1, len(members), len(members), len(cd), cd_off, 0)
    return out


class SplitZip(unittest.TestCase):
    MEMBERS = [('FSD50K.eval_audio/1.wav', b'alpha' * 100, 8), ('FSD50K.eval_audio/2.wav', b'beta', 0),
               ('FSD50K.eval_audio/3.wav', bytes(range(256)) * 3, 8)]

    def reader(self, blob):
        return lambda off, n: blob[off:off + n]

    def check(self, zip64):
        blob = make_zip(self.MEMBERS, disk_of=lambda i: 1 if i != 1 else 0, zip64=zip64)
        entries, last = ns.zip_entries(self.reader(blob), len(blob))
        self.assertEqual(last, 1)
        self.assertEqual([e.name for e in entries], [m[0] for m in self.MEMBERS])
        self.assertEqual([e.disk for e in entries], [1, 0, 1])
        self.assertEqual([e.usize for e in entries], [len(m[1]) for m in self.MEMBERS])
        for e, m in zip(entries, self.MEMBERS):
            if e.disk == last:
                self.assertEqual(ns.zip_member(self.reader(blob), e), m[1])

    def test_a_plain_central_directory(self):
        self.check(zip64=False)

    def test_a_zip64_central_directory_of_the_last_part(self):
        self.check(zip64=True)


def write_rec(rec_dir, rows, wavs, exclusions=()):
    os.makedirs(os.path.join(rec_dir, 'labeled'))
    with open(os.path.join(rec_dir, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    for name, seconds, rate in wavs:
        sf.write(os.path.join(rec_dir, 'labeled', name), np.zeros(int(seconds * rate), dtype=np.int16), rate,
                 subtype='PCM_16')
    if exclusions:
        with open(os.path.join(rec_dir, 'training-exclusions.jsonl'), 'w', encoding='utf-8') as f:
            for w in exclusions:
                f.write(json.dumps({'wav': w, 'excluded': True}) + '\n')


class Private(unittest.TestCase):
    ROWS = [
        {'wav': 'a.wav', 'corrected': '', 'action': 'silence'},
        {'wav': 'b.wav', 'corrected': '   ', 'action': 'accept'},
        {'wav': 'c.wav', 'corrected': '一句話', 'action': 'edit'},                    # has text
        {'wav': 'd.wav', 'corrected': '', 'action': 'silence'},                      # excluded below
        {'wav': 'e.wav', 'corrected': '', 'action': 'exclude'},                      # not a statement
        {'wav': 'f.wav', 'corrected': '', 'action': 'weak'},                         # unread Enter
        {'wav': 'g.wav', 'corrected': '', 'action': 'silence'},                      # undone below
        {'wav': 'g.wav', 'corrected': '甲', 'action': 'edit'},
        {'wav': 'h.wav', 'corrected': '', 'action': 'silence'},                      # 0.1 s: too short
        {'wav': 'i.wav', 'corrected': '', 'action': 'silence'},                      # 40 s: cut
        {'wav': 'j.wav', 'corrected': '', 'action': 'silence'},                      # no audio file
    ]
    WAVS = [('a.wav', 2.0, 16000), ('b.wav', 1.0, 16000), ('c.wav', 1.0, 16000), ('d.wav', 1.0, 16000),
            ('e.wav', 1.0, 16000), ('f.wav', 1.0, 16000), ('g.wav', 1.0, 16000), ('h.wav', 0.1, 16000),
            ('i.wav', 40.0, 16000)]

    def build(self, rec_name='rec', exclusions=('d.wav',)):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        rec = os.path.join(tmp.name, rec_name)
        write_rec(rec, self.ROWS, self.WAVS, exclusions)
        out = os.path.join(tmp.name, 'private-out')
        return rec, out, ns.build_private(rec, out)

    def test_only_nothing_said_rows_that_are_not_excluded_become_clips(self):
        rec, out, counts = self.build()
        self.assertEqual(counts['silence'], 4)          # a, h, i, j (d is excluded; g was undone)
        self.assertEqual(counts['empty_label'], 1)      # b
        self.assertEqual((counts['missing_wav'], counts['too_short'], counts['cut_to_max'], counts['kept']),
                         (1, 1, 1, 3))
        rows = [json.loads(l) for l in read_text(os.path.join(out, 'manifest.jsonl')).splitlines()]
        self.assertEqual(sorted(r['wav'] for r in rows), ['a.wav', 'b.wav', 'i.wav'])
        self.assertTrue(all(r['private'] for r in rows))
        self.assertTrue(all(r['dur_s'] <= 30.0 for r in rows))
        longest = max(r['dur_s'] for r in rows)
        self.assertEqual(longest, 30.0)

    def test_an_excluded_clip_is_never_cut_even_when_labelled_silence(self):
        rec, out, counts = self.build()
        rows = [json.loads(l) for l in read_text(os.path.join(out, 'manifest.jsonl')).splitlines()]
        self.assertNotIn('d.wav', [r['wav'] for r in rows])
        _rec, out2, counts2 = self.build('rec2', exclusions=())
        self.assertEqual(counts2['kept'], counts['kept'] + 1)

    def test_the_folder_and_its_files_are_private(self):
        rec, out, _counts = self.build()
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(os.path.join(out, 'manifest.jsonl')).st_mode & 0o777, 0o600)
        for name in os.listdir(os.path.join(out, 'wav')):
            self.assertEqual(os.stat(os.path.join(out, 'wav', name)).st_mode & 0o777, 0o600)

    def test_a_folder_inside_the_repository_is_refused(self):
        import shutil
        inside = os.path.join(REPO, 'private-out-should-not-exist')
        self.addCleanup(shutil.rmtree, inside, True)     # a broken guard must not leave it behind
        with self.assertRaises(SystemExit):
            ns.build_private('/nonexistent', inside)
        self.assertFalse(os.path.exists(inside))


class Build(unittest.TestCase):
    def test_the_synthetic_build_writes_clips_a_manifest_and_matching_hashes(self):
        with tempfile.TemporaryDirectory() as d:
            rows = ns.build(d, os.path.join(d, 'cache'), 177, 12, real=False)
            self.assertEqual(len(rows), len(ns.synthetic_clips(177)))
            for r in rows:
                data, rate = sf.read(os.path.join(d, r['file']), dtype='int16')
                self.assertEqual((rate, data.ndim), (16000, 1))
                self.assertEqual(ns.sha_of(data), r['sha256'])
                self.assertFalse(r['private'])
            lines = read_text(os.path.join(d, 'manifest.jsonl')).splitlines()
            self.assertEqual(len(lines), len(rows))
            self.assertIn('FSD50K', read_text(os.path.join(d, 'ATTRIBUTION.txt')))


if __name__ == '__main__':
    unittest.main()
