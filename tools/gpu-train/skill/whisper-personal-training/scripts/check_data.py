#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Data sufficiency check of the whisper-personal-training skill (#68). Read-only, standard library only.

    python3 check_data.py --recordings DIR [--evalset-dir DIR ...] [--json]

DIR is WhisperNib's recordings folder (the app's Diagnostics page lists it; the defaults are
%APPDATA%\\WhisperWriter\\recordings on Windows and the checkout's recordings/ or
~/.local/share/WhisperWriter/recordings on Linux). What it reads, with the app's own rules:

* training labels: recordings/corrections.jsonl, the LAST row with an action per wav (the rule of
  tools/build_r4_user_set.py, which builds the training set), kept when that action is `accept` or
  `edit`; the text is `corrected_normalized` when tools/normalize_labels.py added it, else
  `corrected`; the audio is recordings/labeled/<wav>.
* excluded records are never counted as training data (the user's "Exclude from training", #186):
  a last action `exclude`, or the record's name in recordings/training-exclusions.jsonl, read with
  the app's rule (whisperwriter.training_exclusion: the last line per wav wins).
* a last action `silence` (the correction window's "no speech" label, #186) is an empty-target
  example: it is counted apart, as `silence`, and is not training text.
* the held-out evaluation set: recordings/evalset/evalset.jsonl (latest version of each clip;
  withdrawn clips are not in the set, but their audio is still kept out of training; a clip cut
  from an excluded record is left out of the set, as the app does), plus every --evalset-dir (a
  recordings-style folder holding evalset/, or that evalset/ folder itself, e.g. an evaluation set
  recorded on another computer).

What it reports: labelled clips and minutes, what was left out and why, the share of clips with
English (Latin) letters, the evaluation set's size, the overlap between training and evaluation
by file name AND by audio content (sha256 of every WAV and FLAC file; build_r4_user_set.py
--evalset-dir compares the sound itself), and the audio format (sample rate, channels, sample width); then a verdict per
measure with the project's reference points. Privacy: it prints counts, minutes and formats,
never a label, a file name or a path from inside the recordings folder.

Exit codes: 0 = no blocking problem (read the verdicts); 2 = a blocking problem (no evaluation
set, an overlap, no usable clip): do not train; 1 = bad arguments or an unreadable folder.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import wave

KEEP_ACTIONS = ('accept', 'edit')
EXCLUDE_ACTION = 'exclude'
SILENCE_ACTION = 'silence'  # #186: an empty-target example, kept apart from training text
EXCLUSIONS_FILE = 'training-exclusions.jsonl'     # written by the app (#186)
MAX_SECONDS = 30.0          # Whisper hears 30 s; build_r4_user_set.py leaves longer clips out
# The app records mono, 16-bit: WAV at 16 kHz, or FLAC at the microphone's rate up to 48 kHz (#247).
# The training script brings every rate to 16 kHz.
RATES = (16000, 48000)
CLIP_SUFFIXES = ('.wav', '.flac')

# Reference points, all from ONE speaker (the maintainer); guidance, not a guarantee.
# r4 (docs/r4-results.md): 312 labelled clips, 39.5 minutes, x4 in the mix: his own evaluation
# CER 5.98 % -> 4.07 % (50 clips, 13.7 minutes). r6 (docs/models/whisper-turbo-zhtw-r6.md): 846
# clips, 106 minutes (1.77 h), with a new recipe and other public data at the same time, so the
# effect of the extra minutes alone was not measured.
R4_MINUTES = 39.5
R6_MINUTES = 106.0
# Below this nothing was measured, and four copies of a few minutes mostly teach the model those
# sentences: a judgement, not a measurement.
TOO_LITTLE_MINUTES = 10.0
# The evaluation set: the app's own target is 35 clips (evalset QUOTA 15 + 12 + 8); the project's
# is 50 clips, whose 95 % intervals were still about +-1.5 points wide.
EVAL_MIN_CLIPS = 20
EVAL_TARGET_CLIPS = 35
EVAL_PROJECT_CLIPS = 50
ENGLISH_GAP_WARN = 0.25     # train and eval shares of clips with English differ by more than this

_LATIN = re.compile(r'[A-Za-z]')


# -- the exclusion hook (#186) ---------------------------------------------------------------------

def _is_bare_wav(name):
    """The same test as whisperwriter.training_exclusion._is_bare_wav."""
    return isinstance(name, str) and bool(name) and os.path.basename(name) == name \
        and name not in ('.', '..')


def excluded_wavs(rec_dir):
    """The wav names the user excluded from training in `rec_dir`. This copies the rule of
    whisperwriter.training_exclusion.excluded_wavs (tests/test_training_data_check.py holds the
    two to the same answer on one fixture): an append-only JSONL file, the LAST line per wav wins,
    and a line that is not an object, has no bare wav name or has no boolean `excluded` is
    ignored. A missing file excludes nothing."""
    state = {}
    try:
        f = open(os.path.join(rec_dir, EXCLUSIONS_FILE), encoding='utf-8', errors='replace')
    except OSError:
        return set()
    with f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            wav, flag = row.get('wav'), row.get('excluded')
            if _is_bare_wav(wav) and isinstance(flag, bool):
                state[wav] = flag
    return {wav for wav, flag in state.items() if flag}


def is_excluded(row, wav, excluded):
    """Whether the user took this record out of training. Two sources, either one is enough: a
    corrections.jsonl row whose last action is `exclude`, and the record's name in
    training-exclusions.jsonl (`excluded` is excluded_wavs' set). The build step
    (tools/build_r4_user_set.py) carries the same two rules."""
    return row.get('action') == EXCLUDE_ACTION or wav in excluded


# -- reading ----------------------------------------------------------------------------------

def read_jsonl(path):
    """Dicts from a JSONL file; a missing file yields nothing, a malformed line is counted."""
    rows, bad = [], 0
    try:
        f = open(path, encoding='utf-8', errors='replace')
    except OSError:
        return rows, bad
    with f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                bad += 1
    return rows, bad


def last_rows_by_wav(rows):
    """wav -> the LAST row carrying both a wav and an action (build_r4_user_set.last_rows_by_wav)."""
    out = {}
    for row in rows:
        wav = row.get('wav')
        if isinstance(wav, str) and wav and row.get('action'):
            out[wav] = row
    return out


def label_text(row):
    text = row.get('corrected_normalized')
    if not isinstance(text, str):
        text = row.get('corrected')
    return text.strip() if isinstance(text, str) else ''


def wav_format(path):
    """(seconds, sample rate, channels, sample width in bytes) from the header, or None."""
    if path.lower().endswith('.flac'):
        return flac_format(path)
    try:
        with wave.open(path, 'rb') as w:
            rate, frames = w.getframerate(), w.getnframes()
            return (frames / rate if rate else 0.0), rate, w.getnchannels(), w.getsampwidth()
    except (OSError, EOFError, wave.Error):
        return None


def flac_format(path):
    """wav_format() of a FLAC, from its STREAMINFO block (RFC 9639, section 8.2): 20 bits sample rate,
    3 bits channels - 1, 5 bits sample size - 1, 36 bits length. None when it is not a FLAC or has no
    length (its writing was never finished)."""
    try:
        with open(path, 'rb') as f:
            head = f.read(26)
    except OSError:
        return None
    if len(head) < 26 or head[:4] != b'fLaC' or head[4] & 0x7F:
        return None
    bits = int.from_bytes(head[18:26], 'big')
    rate, channels = bits >> 44, (bits >> 41 & 7) + 1
    width, frames = ((bits >> 36 & 31) + 8) // 8, bits & (1 << 36) - 1
    return (frames / rate, rate, channels, width) if rate and frames else None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def eval_folder(path):
    """The evalset/ folder for an --evalset-dir value (a recordings folder, or evalset/ itself)."""
    if os.path.isfile(os.path.join(path, 'evalset', 'evalset.jsonl')):
        return os.path.join(path, 'evalset')
    return path


def read_eval_set(folder, excluded=frozenset()):
    """(active clips [(wav, text)], every wav name ever in the set, sha256 of every clip there).
    An active clip cut from a record in `excluded` is left out, as store.saved_clips does; its
    names and audio still count, so it stays out of training (store.eval_wavs)."""
    rows, _bad = read_jsonl(os.path.join(folder, 'evalset.jsonl'))
    latest, order, loose = {}, [], []
    for obj in rows:
        cid = obj.get('id')
        if isinstance(cid, str) and cid:
            if cid not in latest:
                order.append(cid)
            latest[cid] = obj
        elif 'skipped' not in obj:
            loose.append(obj)
    every = [latest[c] for c in order] + loose
    names = set()
    for obj in every:
        for key in ('wav', 'source_wav'):
            val = obj.get(key)
            if isinstance(val, str) and val:
                names.add(val)
    active = [(obj.get('wav'), obj.get('ref_normalized') or obj.get('ref') or '')
              for obj in every if obj.get('withdrawn') is not True and isinstance(obj.get('wav'), str)
              and not (isinstance(obj.get('source_wav'), str) and obj.get('source_wav') in excluded)]
    hashes = set()
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        entries = []
    for name in entries:
        full = os.path.join(folder, name)
        if name.lower().endswith(CLIP_SUFFIXES) and os.path.isfile(full):
            hashes.add(sha256_file(full))
    return active, names, hashes


# -- the check -------------------------------------------------------------------------------

def check(rec_dir, evalset_dirs=(), max_seconds=MAX_SECONDS):
    """The report as a dict (counts only)."""
    rows, malformed = read_jsonl(os.path.join(rec_dir, 'corrections.jsonl'))
    last = last_rows_by_wav(rows)
    excluded = excluded_wavs(rec_dir)
    folders = []
    local = os.path.join(rec_dir, 'evalset')
    if os.path.isfile(os.path.join(local, 'evalset.jsonl')):
        folders.append(local)
    folders += [eval_folder(d) for d in evalset_dirs]
    eval_clips, eval_names, eval_hashes = [], set(), set()
    for folder in folders:
        # The app's store leaves out a clip cut from an excluded record in ITS recordings folder
        # only: another computer's source names are not this computer's records.
        active, names, hashes = read_eval_set(folder, excluded if folder == local else frozenset())
        eval_clips += [(folder, wav, text) for wav, text in active]
        eval_names |= names
        eval_hashes |= hashes

    left_out = {'excluded': 0, 'silence': 0, 'not_a_label': 0, 'in_eval_set_by_name': 0,
                'missing_wav': 0, 'bad_header': 0, 'too_long': 0, 'empty_text': 0}
    train, formats = [], {}
    for wav, row in last.items():
        if is_excluded(row, wav, excluded):
            left_out['excluded'] += 1
            continue
        if row.get('action') == SILENCE_ACTION:
            left_out['silence'] += 1            # an empty-target example, not training text
            continue
        if row.get('action') not in KEEP_ACTIONS:
            left_out['not_a_label'] += 1        # e.g. `weak`: the user may not have read it
            continue
        if wav in eval_names:
            left_out['in_eval_set_by_name'] += 1
            continue
        path = os.path.join(rec_dir, 'labeled', wav)
        if not os.path.isfile(path):
            left_out['missing_wav'] += 1
            continue
        fmt = wav_format(path)
        if fmt is None:
            left_out['bad_header'] += 1
            continue
        if fmt[0] > max_seconds:
            left_out['too_long'] += 1
            continue
        text = label_text(row)
        if not text:
            left_out['empty_text'] += 1
            continue
        train.append((path, fmt[0], bool(_LATIN.search(text))))
        key = f'{fmt[1]} Hz, {fmt[2]} ch, {8 * fmt[3]}-bit'
        formats[key] = formats.get(key, 0) + 1

    same_audio = sum(1 for path, _s, _e in train if sha256_file(path) in eval_hashes)
    eval_seconds, eval_english, eval_missing = 0.0, 0, 0
    for folder, wav, text in eval_clips:
        fmt = wav_format(os.path.join(folder, wav))
        if fmt is None:
            eval_missing += 1
            continue
        eval_seconds += fmt[0]
        eval_english += bool(_LATIN.search(text))
        key = f'{fmt[1]} Hz, {fmt[2]} ch, {8 * fmt[3]}-bit'
        formats[key] = formats.get(key, 0) + 1

    minutes = sum(s for _p, s, _e in train) / 60.0
    n_eval = len(eval_clips) - eval_missing
    report = {
        'recordings_found': os.path.isdir(rec_dir),
        'corrections_rows': len(rows), 'corrections_malformed': malformed,
        'records_with_action': len(last),
        'train_clips': len(train), 'train_minutes': round(minutes, 1),
        'train_mean_seconds': round(60.0 * minutes / len(train), 1) if train else 0.0,
        'left_out': left_out,
        'train_english_share': round(sum(e for _p, _s, e in train) / len(train), 3) if train else 0.0,
        'eval_folders': len(folders), 'eval_clips': n_eval, 'eval_missing_wav': eval_missing,
        'eval_minutes': round(eval_seconds / 60.0, 1),
        'eval_english_share': round(eval_english / n_eval, 3) if n_eval else 0.0,
        'overlap_by_name': left_out['in_eval_set_by_name'],
        'overlap_by_audio': same_audio,
        'eval_audio_hashed': len(eval_hashes), 'train_audio_hashed': len(train),
        'audio_formats': dict(sorted(formats.items(), key=lambda kv: -kv[1])),
    }
    report['verdicts'], report['blocking'] = verdicts(report)
    return report


def verdicts(r):
    """[(measure, level, sentence)] and whether anything blocks training. Levels: block, too-little,
    borderline, enough, more-helps, ok, warn."""
    out, blocking = [], False
    m = r['train_minutes']
    if r['train_clips'] == 0:
        out.append(('training data', 'block', 'No usable labelled clip: correct some dictations on the '
                    'Correction page first.'))
        blocking = True
    elif m < TOO_LITTLE_MINUTES:
        out.append(('training data', 'too-little', f'{m} minutes. Too little: nothing below '
                    f'{R4_MINUTES} minutes was measured, and four copies of a few minutes mostly teach '
                    'the model those sentences. Keep correcting dictations and check again.'))
    elif m < R4_MINUTES:
        out.append(('training data', 'borderline', f'{m} minutes, below the {R4_MINUTES} minutes of the '
                    'one measured case (r4: the speaker\'s own CER 5.98 % -> 4.07 %). It may help; how '
                    'much was not measured.'))
    elif m < R6_MINUTES:
        out.append(('training data', 'enough', f'{m} minutes: at least the {R4_MINUTES} minutes that '
                    'took one speaker\'s own CER from 5.98 % to 4.07 % (r4). More helps.'))
    else:
        out.append(('training data', 'more-helps', f'{m} minutes: as much as r6 used ({R6_MINUTES:.0f} '
                    'minutes). r6 went further than r4, but changed the recipe at the same time, so the '
                    'gain of the extra minutes alone is not measured.'))
    n = r['eval_clips']
    if n == 0:
        out.append(('evaluation set', 'block', 'No held-out evaluation set: record one in the app '
                    '(the evaluation set tool) before training, or there is no way to tell whether the '
                    'new model is better.'))
        blocking = True
    elif n < EVAL_MIN_CLIPS:
        out.append(('evaluation set', 'too-little', f'{n} clips: too few to tell a real difference; '
                    f'record at least {EVAL_TARGET_CLIPS} (the app\'s own target).'))
    elif n < EVAL_TARGET_CLIPS:
        out.append(('evaluation set', 'borderline', f'{n} clips, under the app\'s target of '
                    f'{EVAL_TARGET_CLIPS}; only large differences will show.'))
    else:
        out.append(('evaluation set', 'enough', f'{n} clips ({r["eval_minutes"]} minutes). The project '
                    f'used {EVAL_PROJECT_CLIPS}, and its 95 % intervals were still about +-1.5 points '
                    'wide: only differences beyond that count.'))
    if r['overlap_by_name'] or r['overlap_by_audio']:
        out.append(('overlap', 'block' if r['overlap_by_audio'] else 'ok',
                    f'{r["overlap_by_name"]} training records share a name with the evaluation set '
                    f'(left out of training); {r["overlap_by_audio"]} kept training clips have the '
                    'same audio as an evaluation clip.'))
        blocking = blocking or bool(r['overlap_by_audio'])
    else:
        out.append(('overlap', 'ok', f'none by name, none by audio ({r["train_audio_hashed"]} '
                    f'training and {r["eval_audio_hashed"]} evaluation files hashed).'))
    t, e = r['train_english_share'], r['eval_english_share']
    level = 'warn' if r['train_clips'] and n and abs(t - e) > ENGLISH_GAP_WARN else 'ok'
    out.append(('English words', level, f'{t:.0%} of the training clips and {e:.0%} of the evaluation '
                'clips contain English letters' + ('; the two differ a lot, so the evaluation may not '
                'reflect what the training changes.' if level == 'warn' else '.')))
    expected = f'mono 16-bit at {RATES[0]} to {RATES[1]} Hz'
    others = {k: v for k, v in r['audio_formats'].items()
              if not (k.endswith(' Hz, 1 ch, 16-bit') and RATES[0] <= int(k.split()[0]) <= RATES[1])}
    out.append(('audio format', 'warn' if others else 'ok',
                (f'{sum(others.values())} files are not {expected} (the app\'s format): '
                 + ', '.join(f'{k}: {v}' for k, v in others.items())) if others
                else f'all {expected}. The app does not record which microphone was used: ask the user '
                     'whether the training and evaluation clips come from the microphone they dictate with.'))
    return out, blocking


def print_report(r, out=None):
    out = out or sys.stdout
    lo = r['left_out']
    print('== WhisperNib personal training: data check (counts only) ==', file=out)
    print(f'labelled clips usable for training: {r["train_clips"]} ({r["train_minutes"]} min, '
          f'mean {r["train_mean_seconds"]} s)', file=out)
    print('left out: ' + ', '.join(f'{k} {v}' for k, v in lo.items()), file=out)
    print(f'evaluation set: {r["eval_clips"]} clips ({r["eval_minutes"]} min) from '
          f'{r["eval_folders"]} folder(s); missing audio {r["eval_missing_wav"]}', file=out)
    print(f'clips with English letters: training {r["train_english_share"]:.0%}, evaluation '
          f'{r["eval_english_share"]:.0%}', file=out)
    print('audio formats: ' + (', '.join(f'{k}: {v}' for k, v in r['audio_formats'].items()) or 'none'),
          file=out)
    print('-- verdicts (reference points are from one speaker: guidance, not a guarantee) --', file=out)
    for measure, level, text in r['verdicts']:
        print(f'[{level}] {measure}: {text}', file=out)
    print('BLOCKED: do not train until the [block] lines are fixed.' if r['blocking']
          else 'No blocking problem.', file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--recordings', required=True, help="WhisperNib's recordings folder")
    ap.add_argument('--evalset-dir', action='append', default=[], metavar='DIR',
                    help='an evaluation set recorded elsewhere (repeatable)')
    ap.add_argument('--max-seconds', type=float, default=MAX_SECONDS)
    ap.add_argument('--json', action='store_true', help='print the report as JSON')
    args = ap.parse_args(argv)
    if not os.path.isdir(args.recordings):
        print(f'check_data.py: not a folder: {args.recordings}', file=sys.stderr)
        return 1
    for d in args.evalset_dir:
        if not os.path.isdir(d):
            print(f'check_data.py: not a folder: {d}', file=sys.stderr)
            return 1
    report = check(args.recordings, args.evalset_dir, args.max_seconds)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print_report(report)
    return 2 if report['blocking'] else 0


if __name__ == '__main__':
    sys.exit(main())
