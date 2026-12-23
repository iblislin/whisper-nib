#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#177: train/test decontamination report. Every training source against every eval set, by audio hash
and by normalised text (exact and near-duplicate). It reports and never deletes or edits anything.

Two steps, so the audio can stay where it lives (the GPU box has the public corpora and the
maintainer's training clips, this workstation has the newer labels) and the standard library is all
the first step needs (it runs under Python 3.6 on the GPU box):

  fingerprint   one set of clips -> one fingerprint file (one JSON line per clip: audio hash, raw
                text, duration)
      decontam_check.py fingerprint --name cv17 --format jsonl --manifest M.jsonl --root AUDIO_ROOT \\
          [--map /work/data=/home/me/data ...] [--where-src cv17] --out cv17.fp.jsonl
      formats:  jsonl        rows with `audio` (a path under --root, or absolute) and `text`
                corrections  a recordings folder (corrections.jsonl, corrections-weak.jsonl, labeled/):
                             the clips with a label; a clip excluded from training (#186) is left out
                dir          every .wav and .flac of a folder, no text (the non-speech set)
  compare       the table
      decontam_check.py compare --train cv17.fp.jsonl cv25.fp.jsonl ... --eval dictation.fp.jsonl ...
          [--threshold 0.90] [--min-near-chars 10] [--json out.json] [--report-dir PRIVATE_DIR]

Audio hash: sha256 of the decoded 16-bit samples of the first channel, the same as
tools/gpu-train/build_train_mix_r6.py's audio_digest, so a FLAC and a WAV of one clip are equal and
a hash printed there is comparable. A clip at another rate than 16 kHz (a recording kept in its
original quality, #247) is hashed as the 16 kHz mono sound a model gets, so it equals its own 16 kHz
copy; that needs this checkout's src/whisperwriter/audio_clip.py, with numpy and soundfile.

Text key: NFKC, then OpenCC s2twp, then casefold, then every character that is not a letter or a digit
dropped (punctuation, spaces, symbols). "Exact" is key equality. "Near" is key similarity
1 - edit_distance / max(len) >= --threshold (default 0.90) between two keys that are both at least
--min-near-chars long (default 10; a shorter text can only be compared exactly, because one changed
character is already below 0.90). Candidates come from a character-bigram index with the prefix filter
that is exact for this threshold (a string within k edits shares one of any 2k+1 of its bigrams), so the
near count misses nothing the threshold allows.

The numbers are eval clips: for every (training source, eval set) pair, how many eval clips have an
audio match, an exact text match, a near-duplicate text match (not already exact), and any of these.
The files hold text and are mode 600 in a mode-700 folder; the console gets counts only. Before the
table, every detector is run on a planted copy of a real eval clip and must find it (the positive
control); a control that fails stops the report.
"""
from __future__ import print_function

import argparse
import collections
import hashlib
import json
import multiprocessing
import os
import sys
import unicodedata
import wave

NEAR_THRESHOLD = 0.90
MIN_NEAR_CHARS = 10
CORRECTIONS = 'corrections.jsonl'
WEAK = 'corrections-weak.jsonl'
LABELED = 'labeled'
EXCLUSIONS = 'training-exclusions.jsonl'


# -- audio hash -------------------------------------------------------------------------------

def model_digest(path):
    """sha256 of `path` as 16 kHz mono (#247), by the app's own reader; None when it cannot be read.
    Without the reader the comparison would silently miss clips, so that stops the run."""
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')
    if src not in sys.path:
        sys.path.append(src)
    try:
        from whisperwriter import audio_clip
    except ImportError as error:
        raise SystemExit('a clip is not 16 kHz, and comparing it needs src/whisperwriter/audio_clip.py '
                         'of this checkout, numpy and soundfile (%s)' % error)
    try:
        return hashlib.sha256(audio_clip.read_model(path).tobytes()).hexdigest()
    except audio_clip.ClipError:
        return None


def audio_digest(path):
    """sha256 of the decoded 16-bit samples (first channel) of `path`, at 16 kHz; None when it cannot
    be read."""
    try:
        with wave.open(path, 'rb') as w:
            if w.getframerate() != 16000:
                return model_digest(path)
            if w.getsampwidth() == 2:
                channels = w.getnchannels()
                frames = w.readframes(w.getnframes())
                if channels == 1:
                    return hashlib.sha256(frames).hexdigest()
                samples = memoryview(frames).cast('h')[0::channels]
                return hashlib.sha256(samples.tobytes()).hexdigest()
    except (wave.Error, EOFError, OSError, ValueError):
        pass
    try:                                    # FLAC, float or 24-bit WAV: whatever soundfile reads
        import soundfile as sf
        with sf.SoundFile(path) as f:
            rate = f.samplerate
            # A float file is not scaled by libsndfile: every sample would be 0 (#284). The same
            # lines as tools/gpu-train/pcm16.py, which this file does not import: it runs alone.
            if f.subtype in ('FLOAT', 'DOUBLE'):
                import numpy as np
                data = np.clip(np.rint(f.read(dtype='float64', always_2d=True) * 32768.0),
                               -32768, 32767).astype(np.int16)
            else:
                data = f.read(dtype='int16', always_2d=True)
    except Exception:
        return None
    if rate != 16000:
        return model_digest(path)
    return hashlib.sha256(data[:, 0].tobytes()).hexdigest()


def digests(paths, workers):
    paths = list(collections.OrderedDict.fromkeys(paths))
    if workers <= 1 or len(paths) < 64:
        return dict(zip(paths, map(audio_digest, paths)))
    pool = multiprocessing.Pool(workers)
    try:
        return dict(zip(paths, pool.imap(audio_digest, paths, chunksize=64)))
    finally:
        pool.close()
        pool.join()


# -- text key ---------------------------------------------------------------------------------

_OPENCC = []


def _opencc():
    if not _OPENCC:
        import opencc
        _OPENCC.append(opencc.OpenCC('s2twp'))
    return _OPENCC[0]


def text_key(text, convert=None):
    """What two texts are compared on (see the module docstring). `convert` replaces OpenCC in tests."""
    text = unicodedata.normalize('NFKC', text or '')
    text = (convert or _opencc().convert)(text)
    text = text.casefold()
    return ''.join(ch for ch in text if unicodedata.category(ch)[0] in 'LN')


# -- reading sets -----------------------------------------------------------------------------

def read_jsonl(path):
    out = []
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(row)
    return out


def apply_map(path, maps):
    for old, new in maps:
        if path == old or path.startswith(old.rstrip('/') + '/'):
            return new.rstrip('/') + path[len(old.rstrip('/')):]
    return path


def excluded_wavs(rec_dir):
    """Names whose LAST line in training-exclusions.jsonl says excluded (training_exclusion's rule)."""
    state = {}
    path = os.path.join(rec_dir, EXCLUSIONS)
    if os.path.isfile(path):
        for row in read_jsonl(path):
            wav, flag = row.get('wav'), row.get('excluded')
            if isinstance(wav, str) and wav and os.path.basename(wav) == wav and isinstance(flag, bool):
                state[wav] = flag
    return set(w for w, flag in state.items() if flag)


def label_text(row):
    """corrected_normalized when the row has it, else corrected (label_rules.label_text)."""
    norm = row.get('corrected_normalized')
    if isinstance(norm, str) and norm:
        return norm
    text = row.get('corrected')
    return text if isinstance(text, str) else ''


def corrections_rows(rec_dir):
    """[(wav, text)] of a recordings folder: the last row per wav of the strong and the weak file,
    strong first, skipping a clip excluded from training, an `exclude` row and a clip without text or audio."""
    excluded = excluded_wavs(rec_dir)
    last = collections.OrderedDict()
    for name in (CORRECTIONS, WEAK):
        path = os.path.join(rec_dir, name)
        if not os.path.isfile(path):
            continue
        for row in read_jsonl(path):
            wav = row.get('wav')
            if isinstance(wav, str) and wav and os.path.basename(wav) == wav:
                last[wav] = row
    out = []
    for wav, row in last.items():
        if wav in excluded or row.get('action') in ('exclude', 'clear'):
            continue
        text = label_text(row)
        if not text.strip():
            continue
        if os.path.isfile(os.path.join(rec_dir, LABELED, wav)):
            out.append((wav, text))
    return out


def collect(fmt, manifest, root, maps, where_src=None):
    """[(id, audio path, raw text, duration or None)] of one set."""
    rows = []
    if fmt == 'jsonl':
        for i, r in enumerate(read_jsonl(manifest)):
            if where_src is not None and r.get('src') != where_src:
                continue
            audio = r.get('audio')
            if not isinstance(audio, str) or not audio:
                continue
            path = apply_map(audio, maps)
            if not os.path.isabs(path):
                path = os.path.join(root or os.path.dirname(manifest), path)
            text = r.get('text') if isinstance(r.get('text'), str) else (r.get('ref') or '')
            rows.append((r.get('id') or os.path.basename(audio), path, text, r.get('duration')))
    elif fmt == 'corrections':
        for wav, text in corrections_rows(manifest):
            rows.append((wav, os.path.join(manifest, LABELED, wav), text, None))
    elif fmt == 'dir':
        for name in sorted(os.listdir(manifest)):
            if name.lower().endswith(('.wav', '.flac')):
                rows.append((name, os.path.join(manifest, name), '', None))
    else:
        raise SystemExit('unknown --format %r' % fmt)
    return rows


def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def fingerprint(name, rows, workers, out_path):
    """Write the fingerprint file; returns (clips, clips with no readable audio)."""
    private_dir(os.path.dirname(os.path.abspath(out_path)))
    found = digests([r[1] for r in rows], workers)
    missing = 0
    tmp = out_path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        for clip_id, path, text, dur in rows:
            sha = found.get(path)
            if sha is None:
                missing += 1
            f.write(json.dumps({'set': name, 'id': clip_id, 'sha': sha, 'text': text, 'dur': dur},
                               ensure_ascii=False) + '\n')
    os.replace(tmp, out_path)
    return len(rows), missing


# -- matching ---------------------------------------------------------------------------------

def edit_distance(a, b):
    """Levenshtein distance of two strings."""
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(a, b):
    longest = max(len(a), len(b))
    return 1.0 if longest == 0 else 1.0 - edit_distance(a, b) / float(longest)


def bigrams(key):
    return set(key[i:i + 2] for i in range(len(key) - 1))


class TrainIndex(object):
    """The audio hashes and text keys of one training source, with a bigram index for near matches."""

    def __init__(self, rows, convert=None, min_near=MIN_NEAR_CHARS, threshold=NEAR_THRESHOLD):
        self.min_near, self.threshold = min_near, threshold
        self.sha = set(r['sha'] for r in rows if r.get('sha'))
        self.keys = set()
        for r in rows:
            key = text_key(r.get('text'), convert)
            if key:
                self.keys.add(key)
        self.rows = len(rows)
        self.unique_audio = len(self.sha)
        self.long_keys = sorted(k for k in self.keys if len(k) >= min_near)
        self.postings = collections.defaultdict(list)
        for n, key in enumerate(self.long_keys):
            for bg in bigrams(key):
                self.postings[bg].append(n)

    def near(self, key):
        """Whether some key of this source other than `key` is within the threshold of it."""
        if len(key) < self.min_near:
            return False
        k = int(len(key) * (1.0 - self.threshold) / self.threshold + 1e-9)    # most edits a longer partner allows
        grams = sorted(bigrams(key), key=lambda g: len(self.postings.get(g, ())))
        candidates = set()
        for gram in grams[:2 * k + 1]:
            candidates.update(self.postings.get(gram, ()))
        for n in candidates:
            other = self.long_keys[n]
            if other != key and similarity(key, other) >= self.threshold:
                return True
        return False


def match_counts(index, eval_rows, convert=None):
    """{'clips', 'audio', 'exact', 'near', 'any', 'ids'}: eval clips hit by one training source.
    `ids` maps a rule name to the eval ids it hit (the private report)."""
    hits = {'audio': [], 'exact': [], 'near': [], 'any': []}
    for r in eval_rows:
        audio = bool(r.get('sha')) and r['sha'] in index.sha
        key = text_key(r.get('text'), convert)
        exact = bool(key) and key in index.keys
        near = bool(key) and not exact and index.near(key)
        if audio:
            hits['audio'].append(r['id'])
        if exact:
            hits['exact'].append(r['id'])
        if near:
            hits['near'].append(r['id'])
        if audio or exact or near:
            hits['any'].append(r['id'])
    out = {name: len(ids) for name, ids in hits.items()}
    out['clips'] = len(eval_rows)
    out['ids'] = hits
    return out


def planted(eval_rows, convert=None, min_near=MIN_NEAR_CHARS):
    """A training row for each detector made from real eval rows: the same audio hash, the same text,
    and a text with one character of its (long enough) key changed. None where the set has no such row."""
    with_audio = next((r for r in eval_rows if r.get('sha')), None)
    with_text = next((r for r in eval_rows if text_key(r.get('text'), convert)), None)
    long_text = next((r for r in eval_rows if len(text_key(r.get('text'), convert)) >= min_near), None)
    out = {}
    if with_audio:
        out['audio'] = {'sha': with_audio['sha'], 'text': ''}
    if with_text:
        out['exact'] = {'sha': None, 'text': with_text['text']}
    if long_text:
        key = text_key(long_text['text'], convert)
        out['near'] = {'sha': None, 'text': key[:-1] + ('x' if key[-1] != 'x' else 'y')}
    return out


def control(eval_name, eval_rows, convert=None):
    """Run each detector on a planted copy of a real clip of `eval_name`; raises when one misses it.
    Returns the rules that could be checked (a set with no text, e.g. the non-speech set, has no text rule)."""
    checked = []
    for rule, row in planted(eval_rows, convert).items():
        found = match_counts(TrainIndex([row], convert), eval_rows, convert)
        if found[rule] < 1:
            raise SystemExit('the positive control failed: the %s rule did not find a planted copy of a '
                             'clip of %s; the table would be void' % (rule, eval_name))
        checked.append(rule)
    return checked


def load_fp(path):
    rows = read_jsonl(path)
    if not rows:
        raise SystemExit('%s holds no clip' % path)
    return rows[0]['set'], rows


def compare(train_paths, eval_paths, threshold, min_near, convert=None):
    """(table, controls, sizes): table[eval][train] = match_counts() result."""
    trains = [load_fp(p) for p in train_paths]
    evals = [load_fp(p) for p in eval_paths]
    controls = {}
    for name, rows in evals:
        controls[name] = control(name, rows, convert)
    indexes = [(name, TrainIndex(rows, convert, min_near, threshold)) for name, rows in trains]
    table = {}
    for ename, erows in evals:
        table[ename] = {}
        for tname, index in indexes:
            table[ename][tname] = match_counts(index, erows, convert)
    sizes = {'train': dict((n, {'rows': i.rows, 'unique_audio': i.unique_audio, 'texts': len(i.keys)})
                           for n, i in indexes),
             'eval': dict((n, len(r)) for n, r in evals)}
    return table, controls, sizes


def format_table(table, sizes):
    lines = []
    tnames = list(sizes['train'])
    lines.append('train sources: ' + ', '.join(
        '%s (%d rows, %d distinct audio, %d distinct texts)' % (n, s['rows'], s['unique_audio'], s['texts'])
        for n, s in sizes['train'].items()))
    lines.append('cell = eval clips hit as  audio / exact text / near text  (any)')
    width = max(len(n) for n in table) + 8
    lines.append('%-*s' % (width, 'eval set (clips)') + ''.join('%-26s' % n for n in tnames))
    for ename, row in table.items():
        cells = ''
        for tname in tnames:
            c = row[tname]
            cells += '%-26s' % ('%d / %d / %d (%d)' % (c['audio'], c['exact'], c['near'], c['any']))
        lines.append('%-*s' % (width, '%s (%d)' % (ename, sizes['eval'][ename])) + cells)
    return '\n'.join(lines)


def write_report(report_dir, table):
    """Per pair and rule, the eval ids that were hit (private: ids only, never a text)."""
    private_dir(report_dir)
    for ename, row in table.items():
        for tname, c in row.items():
            path = os.path.join(report_dir, '%s--vs--%s.json' % (ename, tname))
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'eval': ename, 'train': tname, 'ids': c['ids']}, f, ensure_ascii=False)


# -- command line -----------------------------------------------------------------------------

def parse_map(spec):
    if '=' not in spec:
        raise argparse.ArgumentTypeError('--map wants FROM=TO')
    old, new = spec.split('=', 1)
    return old, os.path.expanduser(new)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    sub = ap.add_subparsers(dest='cmd')
    fp = sub.add_parser('fingerprint', help='write the fingerprint file of one set')
    fp.add_argument('--name', required=True)
    fp.add_argument('--format', choices=('jsonl', 'corrections', 'dir'), required=True)
    fp.add_argument('--manifest', required=True, help='the jsonl manifest, or the folder for corrections / dir')
    fp.add_argument('--root', default=None, help='where relative audio paths of a jsonl manifest start')
    fp.add_argument('--map', action='append', type=parse_map, default=[], metavar='FROM=TO')
    fp.add_argument('--where-src', default=None, help="keep the jsonl rows whose `src` is this (a mixed training mix)")
    fp.add_argument('--workers', type=int, default=8)
    fp.add_argument('--out', required=True)
    cp = sub.add_parser('compare', help='print the training-source by eval-set table')
    cp.add_argument('--train', nargs='+', required=True)
    cp.add_argument('--eval', nargs='+', required=True)
    cp.add_argument('--threshold', type=float, default=NEAR_THRESHOLD)
    cp.add_argument('--min-near-chars', type=int, default=MIN_NEAR_CHARS)
    cp.add_argument('--json', default=None, help='also write the counts here (no ids, no text)')
    cp.add_argument('--report-dir', default=None, help='write the hit ids per pair here (mode 700)')
    args = ap.parse_args(argv)
    if args.cmd == 'fingerprint':
        rows = collect(args.format, args.manifest, args.root, args.map, args.where_src)
        n, missing = fingerprint(args.name, rows, args.workers, args.out)
        print('%s: %d clips, %d without readable audio -> %s' % (args.name, n, missing, args.out))
        return 1 if missing else 0
    if args.cmd == 'compare':
        table, controls, sizes = compare(args.train, args.eval, args.threshold, args.min_near_chars)
        print('positive control passed: ' + '; '.join(
            '%s: %s' % (n, ','.join(r) or 'none') for n, r in controls.items()))
        print(format_table(table, sizes))
        if args.json:
            slim = dict((e, dict((t, dict((k, v) for k, v in c.items() if k != 'ids'))
                                 for t, c in row.items())) for e, row in table.items())
            with open(args.json, 'w', encoding='utf-8') as f:
                json.dump({'threshold': args.threshold, 'min_near_chars': args.min_near_chars,
                           'sizes': sizes, 'counts': slim}, f, ensure_ascii=False, indent=1)
        if args.report_dir:
            write_report(args.report_dir, table)
        return 0
    ap.print_help()
    return 2


if __name__ == '__main__':
    sys.exit(main())
