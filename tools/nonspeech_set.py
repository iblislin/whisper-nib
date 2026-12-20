#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#177 acceptance item 3: build the non-speech eval set, the clips on which a dictation model must print
nothing. Mono 16 kHz, 1 to 30 s, every clip in a manifest.

  nonspeech_set.py build   --out DIR [--cache DIR] [--seed 177] [--per-category 12] [--no-real]
  nonspeech_set.py pool    --out DIR [--count 30]        a licence-checked spot check of the noise pool
  nonspeech_set.py private --recordings DIR --out PRIVATE_DIR [--max-seconds 30]
  nonspeech_set.py score   ... is its own tool: tools/nonspeech_score.py

PUBLIC part (`build`), reproducible from the seed:
  synthetic   digital silence (1, 3, 10, 30 s), +-1 LSB dither, white and pink noise at RMS -70 ... -20
              dBFS (3 and 10 s each). Generated, no licence question.
  real        non-speech clips of FSD50K (Fonseca et al., Zenodo 4060432), the evaluation split only
              (the part of the archive that has no training use anywhere in this project), chosen by the
              per-clip licence that FSD50K's own eval_clips_info_FSD50K.json records and by the labels of
              FSD50K.ground_truth: only CC0 and CC-BY clips, and none whose labels name speech, singing or
              another voice. Categories: typing, breathing, fan_room, street, music, other. Only the clips
              chosen are fetched, by HTTP range requests into the archive (about 1 MB each); the 3 GB
              archive is never downloaded whole.
  Each manifest line: id, file, group, source, licence, url, author, title, dur_s, rms_dbfs, peak_dbfs,
  level_db (the target level of a synthetic clip), sha256 (of the int16 samples: the audio hash that
  tools/decontam_check.py uses). ATTRIBUTION.txt lists every CC-BY clip's author, title and licence.

PRIVATE part (`private`): short segments of the maintainer's own recordings whose label says nothing was
said: the 「這段沒有說話」 action (`silence`, #186), or a strong label (`accept` / `edit`) whose text is
empty. A clip excluded from training (whisperwriter.training_exclusion) is left out, as is every weak
label (an unread Enter is not a statement that nothing was said). The audio and the manifest go into the
mode-700 folder you name, which must not be inside the repository; the console gets counts only.
"""
import argparse
import collections
import hashlib
import http.client
import io
import json
import math
import os
import random
import struct
import sys
import urllib.request
import zlib

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

SR = 16000
MIN_S, MAX_S = 1.0, 30.0
FLOOR_DB = -120.0

ZENODO = 'https://zenodo.org/records/4060432/files/'
SMALL_FILES = {       # name -> md5 listed by Zenodo (the record's file list)
    'FSD50K.ground_truth.zip': 'ca27382c195e37d2269c4c866dd73485',
    'FSD50K.metadata.zip': 'b9ea0c829a411c1d42adb9da539ed237',
    'FSD50K.doc.zip': '3516162b82dc2945d3e7feba0904e800',
}
EVAL_ZIP = 'FSD50K.eval_audio.zip'      # the LAST part of a two-part archive (z01 + zip)
DEV_ZIP = 'FSD50K.dev_audio.zip'        # the last of six parts (z01 ... z05, zip)
LICENCES = {
    'http://creativecommons.org/publicdomain/zero/1.0/': 'CC0-1.0',
    'http://creativecommons.org/licenses/by/3.0/': 'CC-BY-3.0',
}
# any of these labels, on a clip, keeps it out: a voice may be in it
VOICE_LABELS = frozenset([
    'Speech', 'Male_speech_and_man_speaking', 'Female_speech_and_woman_speaking',
    'Child_speech_and_kid_speaking', 'Conversation', 'Chatter', 'Crowd', 'Cheering', 'Laughter',
    'Chuckle_and_chortle', 'Giggle', 'Crying_and_sobbing', 'Screaming', 'Shout', 'Yell', 'Singing',
    'Male_singing', 'Female_singing', 'Whispering', 'Speech_synthesizer', 'Human_group_actions',
    'Cough', 'Sneeze', 'Burping_and_eructation', 'Fart', 'Gasp', 'Growling', 'Applause', 'Clapping'])
CATEGORIES = collections.OrderedDict([
    ('typing', ('Typing', 'Computer_keyboard', 'Typewriter')),
    ('breathing', ('Breathing',)),
    ('fan_room', ('Mechanical_fan', 'Microwave_oven', 'Printer', 'Hiss', 'Buzz')),
    ('street', ('Traffic_noise_and_roadway_noise', 'Car_passing_by', 'Wind', 'Rain')),
    ('music', ('Piano', 'Acoustic_guitar', 'Electric_guitar', 'Bowed_string_instrument', 'Drum_kit',
               'Organ', 'Harp', 'Marimba_and_xylophone')),
    ('other', ('Door', 'Knock', 'Walk_and_footsteps', 'Water_tap_and_faucet', 'Clock', 'Tick-tock',
               'Zipper_(clothing)', 'Crumpling_and_crinkling')),
])
LEVELS_DB = (-70, -60, -50, -40, -30, -20)
NOISE_SECONDS = (3, 10)
SILENCE_SECONDS = (1, 3, 10, 30)
DITHER_SECONDS = (3, 10)


# -- signal helpers ---------------------------------------------------------------------------

def rms_dbfs(samples):
    """RMS level in dB relative to full scale of an int16 array (FLOOR_DB for digital silence)."""
    x = samples.astype(np.float64) / 32768.0
    rms = math.sqrt(float(np.mean(x * x))) if len(x) else 0.0
    return round(20 * math.log10(rms), 2) if rms > 1e-6 else FLOOR_DB


def peak_dbfs(samples):
    peak = float(np.max(np.abs(samples.astype(np.float64)))) / 32768.0 if len(samples) else 0.0
    return round(20 * math.log10(peak), 2) if peak > 1e-6 else FLOOR_DB


def to_int16(x):
    return np.clip(np.round(x * 32768.0), -32768, 32767).astype(np.int16)


def sha_of(samples):
    return hashlib.sha256(samples.tobytes()).hexdigest()


def scaled_noise(shape_exponent, n, level_db, rng):
    """Gaussian noise with a power spectrum ~ 1/f**shape_exponent (0: white, 1: pink), RMS level_db dBFS."""
    white = rng.standard_normal(n)
    if shape_exponent:
        spec = np.fft.rfft(white)
        freqs = np.fft.rfftfreq(n)
        freqs[0] = freqs[1]
        spec *= freqs ** (-shape_exponent / 2.0)
        white = np.fft.irfft(spec, n)
    white -= white.mean()
    white *= 10 ** (level_db / 20.0) / np.sqrt(np.mean(white ** 2))
    return white


def resample_fft(x, rate, target=SR):
    """Band-limited resampling by spectrum truncation or padding (no SciPy in this tree)."""
    if rate == target:
        return x
    n_out = int(round(len(x) * target / float(rate)))
    spec = np.fft.rfft(x)
    out = np.zeros(n_out // 2 + 1, dtype=complex)
    keep = min(len(spec), len(out))
    out[:keep] = spec[:keep]
    return np.fft.irfft(out, n_out) * (n_out / float(len(x)))


def mono_16k(data, rate):
    """int16 mono 16 kHz from float samples of any channel count and rate."""
    if data.ndim == 2:
        data = data.mean(axis=1)
    return to_int16(resample_fft(data.astype(np.float64), rate))


# -- the synthetic part -----------------------------------------------------------------------

def synthetic_clips(seed):
    """[(id, group, level_db or None, int16 samples)], the same for the same seed."""
    out = []
    for s in SILENCE_SECONDS:
        out.append(('silence-%ds' % s, 'silence', None, np.zeros(s * SR, dtype=np.int16)))
    for s in DITHER_SECONDS:
        rng = np.random.default_rng([seed, 1, s])
        out.append(('dither-%ds' % s, 'dither', None, rng.integers(-1, 2, s * SR).astype(np.int16)))
    for group, exponent in (('white', 0), ('pink', 1)):
        for level in LEVELS_DB:
            for s in NOISE_SECONDS:
                rng = np.random.default_rng([seed, 2 + exponent, abs(level), s])
                clip = to_int16(scaled_noise(exponent, s * SR, level, rng))
                out.append(('%s-m%d-%ds' % (group, abs(level), s), group, float(level), clip))
    return out


# -- FSD50K by range requests -----------------------------------------------------------------

class RangeFile(object):
    """Read-only view of a URL through HTTP Range requests (a Zenodo file is served with them)."""

    ATTEMPTS = 4

    def __init__(self, url, opener=urllib.request.urlopen):
        self.url, self._open = url, opener
        head = urllib.request.Request(url, method='HEAD')
        with opener(head, timeout=60) as r:
            self.size = int(r.headers['Content-Length'])
        self.requests = 0
        self.bytes = 0

    def read_at(self, offset, n):
        n = min(n, self.size - offset)
        if n <= 0:
            return b''
        req = urllib.request.Request(self.url, headers={'Range': 'bytes=%d-%d' % (offset, offset + n - 1)})
        last = None
        for _attempt in range(self.ATTEMPTS):      # Zenodo cuts a long range off now and then
            try:
                with self._open(req, timeout=120) as r:
                    data = r.read()
                if len(data) != n:
                    raise IOError('range %d+%d of %s gave %d bytes' % (offset, n, self.url, len(data)))
            except (IOError, http.client.HTTPException) as e:     # URLError is an OSError (IOError)
                last = e
                continue
            self.requests += 1
            self.bytes += n
            return data
        raise last


ZipEntry = collections.namedtuple('ZipEntry', 'name method csize usize disk offset')


def zip_entries(read_at, size):
    """Entries of a (possibly split) zip from its LAST part: (entries, number of that part).
    Python's zipfile refuses a multi-disk archive, so this reads the (zip64) central directory itself.
    An entry's `disk` says which part holds it, and `offset` is inside that part."""
    tail_n = min(size, 1 << 17)
    tail = read_at(size - tail_n, tail_n)
    pos = tail.rfind(b'PK\x05\x06')
    if pos < 0:
        raise ValueError('no end-of-central-directory record')
    _sig, disk, _cd_disk, _n_disk, _n_total, cd_size, cd_off, _clen = struct.unpack('<4sHHHHIIH', tail[pos:pos + 22])
    if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF or disk == 0xFFFF:
        loc = tail.rfind(b'PK\x06\x07', 0, pos)
        _s, _d, eocd64_off, _t = struct.unpack('<4sIQI', tail[loc:loc + 20])
        rec = read_at(eocd64_off, 56)
        (_s, _sz, _vm, _vn, disk, _cdd, _nd, _nt, cd_size, cd_off) = struct.unpack('<4sQHHIIQQQQ', rec)
    cd = read_at(cd_off, cd_size)
    entries, p = [], 0
    while p + 46 <= len(cd) and cd[p:p + 4] == b'PK\x01\x02':
        (_s, _vm, _vn, _fl, method, _t, _d, _crc, csize, usize, nlen, elen, clen, dstart, _ia, _ea,
         offset) = struct.unpack('<4sHHHHHHIIIHHHHHII', cd[p:p + 46])
        name = cd[p + 46:p + 46 + nlen].decode('utf-8', 'replace')
        extra = cd[p + 46 + nlen:p + 46 + nlen + elen]
        q = 0
        while q + 4 <= len(extra):
            tag, ln = struct.unpack('<HH', extra[q:q + 4])
            if tag == 1:
                body, r = extra[q + 4:q + 4 + ln], 0
                if usize == 0xFFFFFFFF:
                    usize, r = struct.unpack('<Q', body[r:r + 8])[0], r + 8
                if csize == 0xFFFFFFFF:
                    csize, r = struct.unpack('<Q', body[r:r + 8])[0], r + 8
                if offset == 0xFFFFFFFF:
                    offset, r = struct.unpack('<Q', body[r:r + 8])[0], r + 8
                if dstart == 0xFFFF:
                    dstart = struct.unpack('<I', body[r:r + 4])[0]
            q += 4 + ln
        entries.append(ZipEntry(name, method, csize, usize, dstart, offset))
        p += 46 + nlen + elen + clen
    return entries, disk


def zip_member(read_at, entry):
    """The bytes of one member that lives in the part `read_at` reads."""
    head = read_at(entry.offset, 30)
    if head[:4] != b'PK\x03\x04':
        raise ValueError('no local header at the offset of %s' % entry.name)
    nlen, elen = struct.unpack('<HH', head[26:30])
    raw = read_at(entry.offset + 30 + nlen + elen, entry.csize)
    if entry.method == 0:
        return raw
    if entry.method == 8:
        return zlib.decompress(raw, -15)
    raise ValueError('unsupported compression method %d' % entry.method)


def fetch_small(cache, name, urlopen=urllib.request.urlopen):
    """Download one of the small FSD50K files into `cache` once, checking its md5. Returns the path."""
    path = os.path.join(cache, name)
    if not os.path.isfile(path):
        os.makedirs(cache, exist_ok=True)
        with urlopen(ZENODO + name, timeout=300) as r:
            data = r.read()
        if hashlib.md5(data).hexdigest() != SMALL_FILES[name]:
            raise SystemExit('%s: md5 differs from the one Zenodo lists' % name)
        with open(path, 'wb') as f:
            f.write(data)
    return path


def load_fsd50k_tables(cache, split='eval'):
    """(ground truth rows of one split ('eval' or 'dev'), per-clip info) from the cached small files."""
    import csv
    import zipfile
    with zipfile.ZipFile(fetch_small(cache, 'FSD50K.ground_truth.zip')) as z:
        with z.open('FSD50K.ground_truth/%s.csv' % split) as f:
            rows = list(csv.DictReader(io.TextIOWrapper(f, encoding='utf-8')))
    with zipfile.ZipFile(fetch_small(cache, 'FSD50K.metadata.zip')) as z:
        with z.open('FSD50K.metadata/%s_clips_info_FSD50K.json' % split) as f:
            info = json.load(f)
    return rows, info


def select_candidates(rows, info, sizes, per_category, seed):
    """{category: [fname, ...]}, a deterministic shuffle of the clips that qualify, in the order to try.

    A clip qualifies when its licence is one of LICENCES, none of its labels is in VOICE_LABELS, one
    of its labels is a label of the category (the first category in CATEGORIES order that matches
    takes it), and its WAV is long enough and short enough (`sizes`: fname -> uncompressed bytes of a
    44.1 kHz 16-bit mono WAV; the bounds are MIN_S and MAX_S)."""
    taken, pool = set(), collections.OrderedDict((c, []) for c in CATEGORIES)
    for row in rows:
        fname = row['fname']
        labels = set(row['labels'].split(','))
        meta = info.get(fname)
        size = sizes.get(fname)
        if meta is None or size is None or meta.get('license') not in LICENCES:
            continue
        if labels & VOICE_LABELS:
            continue
        if not (MIN_S * 88200 + 44 <= size <= MAX_S * 88200 + 44):
            continue
        for cat, wanted in CATEGORIES.items():
            if labels & set(wanted) and fname not in taken:
                pool[cat].append(fname)
                taken.add(fname)
    out = {}
    for cat, names in pool.items():
        names = sorted(names, key=int)
        random.Random('%s/%s' % (seed, cat)).shuffle(names)
        out[cat] = names
    return out


def select_pool(rows, info, sizes, count, seed):
    """[fname, ...]: a deterministic shuffle of the clips that qualify as background noise: a licence of
    LICENCES, no label of VOICE_LABELS, a length inside MIN_S..MAX_S. No category."""
    names = []
    for row in rows:
        fname = row['fname']
        meta, size = info.get(fname), sizes.get(fname)
        if meta is None or size is None or meta.get('license') not in LICENCES:
            continue
        if set(row['labels'].split(',')) & VOICE_LABELS:
            continue
        if MIN_S * 88200 + 44 <= size <= MAX_S * 88200 + 44:
            names.append(fname)
    names = sorted(names, key=int)
    random.Random('%s/pool' % seed).shuffle(names)
    return names


def real_clip_row(fname, cat, meta, samples, labels, source='FSD50K-eval'):
    lic = LICENCES[meta['license']]
    return {
        'id': 'fsd50k-%s' % fname, 'file': 'wav/fsd50k-%s.wav' % fname, 'group': cat,
        'source': source, 'licence': lic, 'url': 'https://freesound.org/s/%s/' % fname,
        'author': meta.get('uploader'), 'title': meta.get('title'), 'labels': labels,
        'dur_s': round(len(samples) / float(SR), 3), 'rms_dbfs': rms_dbfs(samples),
        'peak_dbfs': peak_dbfs(samples), 'level_db': None, 'sha256': sha_of(samples), 'private': False}


def fetch_real(cache, per_category, seed, log=print):
    """[(row, int16 samples)] of the real part, fetched by range requests."""
    rows, info = load_fsd50k_tables(cache)
    labels = dict((r['fname'], r['labels']) for r in rows)
    rf = RangeFile(ZENODO + EVAL_ZIP)
    entries, last_disk = zip_entries(rf.read_at, rf.size)
    sizes, by_name = {}, {}
    for e in entries:
        stem = os.path.basename(e.name)
        if e.disk == last_disk and stem.endswith('.wav'):
            sizes[stem[:-4]] = e.usize
            by_name[stem[:-4]] = e
    log('FSD50K eval: %d clips listed, %d in the part that is read' % (len(entries), len(by_name)))
    pools = select_candidates(rows, info, sizes, per_category, seed)
    out = []
    for cat, names in pools.items():
        got = 0
        for fname in names:
            if got >= per_category:
                break
            data = zip_member(rf.read_at, by_name[fname])
            audio, rate = sf.read(io.BytesIO(data), dtype='float64', always_2d=False)
            clip = mono_16k(audio, rate)
            if len(clip) < MIN_S * SR:
                continue
            clip = clip[:int(MAX_S * SR)]
            out.append((real_clip_row(fname, cat, info[fname], clip, labels[fname]), clip))
            got += 1
        log('  %-10s %d of %d wanted (%d candidates)' % (cat, got, per_category, len(names)))
    log('fetched %d range requests, %.1f MB' % (rf.requests, rf.bytes / 1e6))
    return out


def fetch_pool(cache, count, seed, log=print):
    """[(row, int16 samples)]: `count` background-noise clips of the FSD50K DEV split (disjoint from the
    eval split, so none is in the eval set), by range requests into the last part of the archive."""
    rows, info = load_fsd50k_tables(cache, 'dev')
    labels = dict((r['fname'], r['labels']) for r in rows)
    rf = RangeFile(ZENODO + DEV_ZIP)
    entries, last_disk = zip_entries(rf.read_at, rf.size)
    sizes, by_name = {}, {}
    for e in entries:
        stem = os.path.basename(e.name)
        if e.disk == last_disk and stem.endswith('.wav'):
            sizes[stem[:-4]] = e.usize
            by_name[stem[:-4]] = e
    names = select_pool(rows, info, sizes, count, seed)
    log('FSD50K dev: %d clips listed, %d in the part that is read, %d qualify' % (
        len(entries), len(by_name), len(names)))
    out = []
    for fname in names:
        if len(out) >= count:
            break
        audio, rate = sf.read(io.BytesIO(zip_member(rf.read_at, by_name[fname])), dtype='float64')
        clip = mono_16k(audio, rate)
        if len(clip) >= MIN_S * SR:
            out.append((real_clip_row(fname, 'noise-pool', info[fname], clip[:int(MAX_S * SR)], labels[fname],
                                      source='FSD50K-dev'), clip[:int(MAX_S * SR)]))
    log('fetched %d range requests, %.1f MB' % (rf.requests, rf.bytes / 1e6))
    return out


# -- writing ----------------------------------------------------------------------------------

def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def write_wav(path, samples):
    sf.write(path, samples, SR, subtype='PCM_16')


def synthetic_row(cid, group, level, samples):
    return {'id': cid, 'file': 'wav/%s.wav' % cid, 'group': group, 'source': 'synthetic',
            'licence': 'generated', 'url': None, 'author': None, 'title': None, 'labels': None,
            'dur_s': round(len(samples) / float(SR), 3), 'rms_dbfs': rms_dbfs(samples),
            'peak_dbfs': peak_dbfs(samples), 'level_db': level, 'sha256': sha_of(samples), 'private': False}


def build_pool(out, cache, count, seed, log=print):
    os.makedirs(os.path.join(out, 'wav'), exist_ok=True)
    rows = []
    for row, clip in fetch_pool(cache, count, seed, log):
        write_wav(os.path.join(out, row['file']), clip)
        rows.append(row)
    write_manifest(os.path.join(out, 'manifest.jsonl'), rows)
    with open(os.path.join(out, 'ATTRIBUTION.txt'), 'w', encoding='utf-8') as f:
        f.write(attribution(rows))
    return rows


def attribution(rows):
    lines = ['Real clips of the non-speech eval set: FSD50K (Fonseca et al., 2022, https://zenodo.org/records/4060432),',
             'evaluation split; each clip under the licence its Freesound uploader chose (CC0 or CC BY 3.0).',
             'CC BY 3.0 clips (https://creativecommons.org/licenses/by/3.0/): credit the author. Audio was converted',
             'to 16 kHz mono 16-bit; nothing else was changed.', '']
    for r in rows:
        if r['source'].startswith('FSD50K-'):
            lines.append('%s | %s | "%s" by %s | %s' % (r['id'], r['licence'], r['title'], r['author'], r['url']))
    return '\n'.join(lines) + '\n'


def write_manifest(path, rows):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + '\n')


def build(out, cache, seed, per_category, real=True, log=print):
    os.makedirs(os.path.join(out, 'wav'), exist_ok=True)
    rows = []
    for cid, group, level, clip in synthetic_clips(seed):
        write_wav(os.path.join(out, 'wav', cid + '.wav'), clip)
        rows.append(synthetic_row(cid, group, level, clip))
    if real:
        for row, clip in fetch_real(cache, per_category, seed, log):
            write_wav(os.path.join(out, row['file']), clip)
            rows.append(row)
    write_manifest(os.path.join(out, 'manifest.jsonl'), rows)
    with open(os.path.join(out, 'ATTRIBUTION.txt'), 'w', encoding='utf-8') as f:
        f.write(attribution(rows))
    return rows


# -- the private part -------------------------------------------------------------------------

def nothing_said_rows(rec_dir, excluded):
    """{wav: reason}: the last row per wav of corrections.jsonl says nothing was said ('silence' for
    the 「這段沒有說話」 action, 'empty_label' for a strong label with no text), the clip is not
    excluded from training. Weak labels, `exclude` and `clear` rows are not statements about the audio."""
    last = {}
    path = os.path.join(rec_dir, 'corrections.jsonl')
    if os.path.isfile(path):
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                wav = row.get('wav') if isinstance(row, dict) else None
                if isinstance(wav, str) and wav and os.path.basename(wav) == wav:
                    last[wav] = row
    out = {}
    for wav, row in last.items():
        if wav in excluded:
            continue
        action = row.get('action')
        if action == 'silence':
            out[wav] = 'silence'
        elif action in ('accept', 'edit'):
            text = row.get('corrected_normalized') or row.get('corrected')
            if not isinstance(text, str) or not text.strip():
                out[wav] = 'empty_label'
    return out


def find_wav(rec_dir, wav):
    for sub in ('labeled', ''):
        path = os.path.join(rec_dir, sub, wav)
        if os.path.isfile(path):
            return path
    return None


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def build_private(rec_dir, out, max_seconds=MAX_S, min_seconds=0.3):
    """Cut the nothing-said clips of `rec_dir` into `out`; returns the counts."""
    if inside(out, REPO):
        raise SystemExit('refusing: --out %s is inside the repository' % out)
    from whisperwriter import training_exclusion
    excluded = training_exclusion.excluded_wavs(rec_dir)
    wanted = nothing_said_rows(rec_dir, excluded)
    counts = {'nothing_said': len(wanted), 'silence': sum(1 for v in wanted.values() if v == 'silence'),
              'empty_label': sum(1 for v in wanted.values() if v == 'empty_label'),
              'missing_wav': 0, 'too_short': 0, 'cut_to_max': 0, 'kept': 0, 'excluded_seen': len(excluded)}
    private_dir(out)
    private_dir(os.path.join(out, 'wav'))
    rows = []
    for wav in sorted(wanted):
        path = find_wav(rec_dir, wav)
        if path is None:
            counts['missing_wav'] += 1
            continue
        data, rate = sf.read(path, dtype='float64', always_2d=False)
        clip = mono_16k(data, rate)
        if len(clip) < min_seconds * SR:
            counts['too_short'] += 1
            continue
        if len(clip) > max_seconds * SR:
            clip = clip[:int(max_seconds * SR)]
            counts['cut_to_max'] += 1
        cid = 'own-' + hashlib.sha256(wav.encode('utf-8')).hexdigest()[:12]
        write_wav(os.path.join(out, 'wav', cid + '.wav'), clip)
        os.chmod(os.path.join(out, 'wav', cid + '.wav'), 0o600)
        rows.append({'id': cid, 'file': 'wav/%s.wav' % cid, 'group': 'own-' + wanted[wav],
                     'source': 'maintainer-recordings', 'licence': 'private', 'url': None, 'author': None,
                     'title': None, 'labels': None, 'wav': wav, 'dur_s': round(len(clip) / float(SR), 3),
                     'rms_dbfs': rms_dbfs(clip), 'peak_dbfs': peak_dbfs(clip), 'level_db': None,
                     'sha256': sha_of(clip), 'private': True})
    counts['kept'] = len(rows)
    manifest = os.path.join(out, 'manifest.jsonl')
    write_manifest(manifest, rows)
    os.chmod(manifest, 0o600)
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    sub = ap.add_subparsers(dest='cmd')
    b = sub.add_parser('build', help='the public part')
    b.add_argument('--out', required=True)
    b.add_argument('--cache', default=None, help='where the small FSD50K tables are kept (default OUT/.cache)')
    b.add_argument('--seed', type=int, default=177)
    b.add_argument('--per-category', type=int, default=12)
    b.add_argument('--no-real', action='store_true', help='synthetic clips only (offline)')
    n = sub.add_parser('pool', help='a spot check of the augmentation noise pool (FSD50K dev split)')
    n.add_argument('--out', required=True)
    n.add_argument('--cache', default=None)
    n.add_argument('--seed', type=int, default=177)
    n.add_argument('--count', type=int, default=30)
    p = sub.add_parser('private', help="the maintainer's own nothing-said segments (private)")
    p.add_argument('--recordings', required=True)
    p.add_argument('--out', required=True)
    p.add_argument('--max-seconds', type=float, default=MAX_S)
    args = ap.parse_args(argv)
    if args.cmd == 'build':
        rows = build(args.out, args.cache or os.path.join(args.out, '.cache'), args.seed,
                     args.per_category, real=not args.no_real)
        by = collections.Counter(r['group'] for r in rows)
        print('%d clips: %s' % (len(rows), ', '.join('%s %d' % kv for kv in sorted(by.items()))))
        return 0
    if args.cmd == 'pool':
        rows = build_pool(args.out, args.cache or os.path.join(args.out, '.cache'), args.count, args.seed)
        print('%d noise clips, %.1f MB of audio, licences %s' % (
            len(rows), sum(r['dur_s'] for r in rows) * 32000 / 1e6,
            dict(collections.Counter(r['licence'] for r in rows))))
        return 0
    if args.cmd == 'private':
        counts = build_private(args.recordings, args.out, args.max_seconds)
        print(json.dumps(counts, sort_keys=True))
        return 0
    ap.print_help()
    return 2


if __name__ == '__main__':
    sys.exit(main())
