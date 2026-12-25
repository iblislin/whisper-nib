# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Scorer for the unbiased eval set: run profiles over the saved clips and print numbers.

Each profile is transcribed in a fresh subprocess (``--_worker``) so its model is freed
when it exits. A worker writes ``<recordings>/evalset/runs/<profile>-<stamp>.jsonl`` with one
``{id, hyp, raw}`` line per clip (``raw`` is the model output before post-processing; mode 600, inside the mode-700 eval dir). The parent reads the
run files back and prints a table of numbers only: never a transcript, never a reference.

The worker calls ``transcription.transcribe_local`` and ``post_process_transcription``
directly. It must never call ``transcription.transcribe``, which saves a new recording and
appends to the live ``index.tsv``.
"""
import argparse
import json
import os
import subprocess
import sys
import time

import yaml

from whisperwriter import app_paths, label_rules
from whisperwriter.evalset import metrics, mixed_errors, store

DEFAULT_REPO = os.path.expanduser('~/git/whisper-writer')
MIN_FREE_VRAM_MIB = 2500
PROFILE_ENV = 'WHISPERWRITER_PROFILE'
RUNS_SUBDIR = 'runs'
KINDS = ('free', 'read', 'all')
# Draft-assisted clips (typed over a third-party model's draft, 2026-12-10) are scored apart
# from fully blind ones: 'blind' is every clip without a draft (read-aloud included),
# 'assisted' every clip with one, and 'all' stays their union.
SUBSETS = ('blind', 'assisted')
ROWS = KINDS + SUBSETS

# src/whisperwriter/evalset/score.py -> the repository root, four levels up
_CODE_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.realpath(__file__)))))
_WORKER_SCRIPT = os.path.join(_CODE_REPO, 'bin', 'whisper-evalset-score')
# the term list ships with this package (#18; it was eval/terms.txt)
DEFAULT_TERMS = os.path.join(os.path.dirname(os.path.realpath(__file__)), 'terms.txt')


# --- records and terms ---------------------------------------------------------------

def _read_jsonl(path):
    """Yield dicts from a JSONL file, skipping a missing file and malformed lines.

    Same tolerance as ``store._read_jsonl`` (which is private): ``errors='replace'`` so a
    line cut off mid multi-byte character cannot make the whole read raise.
    """
    try:
        f = open(path, encoding='utf-8', errors='replace')
    except OSError:
        return
    with f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def load_records(rec_dir):
    """Saved clips of ``<rec_dir>/evalset/evalset.jsonl``; skip markers and junk dropped.

    Only the latest version of each clip (an edited clip carries its newest text) and no
    withdrawn clip: ``store.saved_clips`` decides, as for every other reader.
    """
    out = []
    for obj in store.saved_clips(rec_dir):
        wav = obj.get('wav')
        if (isinstance(obj.get('id'), str) and obj.get('kind') in ('free', 'read')
                and isinstance(wav, str) and wav and os.path.basename(wav) == wav
                and isinstance(obj.get('ref'), str)):
            out.append(obj)
    return out


def _split_terms(text):
    """The terms of a hotwords value: a list (the stored form since schema 4) is its items, a
    comma-separated string (an older file, a command-line argument) is split."""
    if isinstance(text, (list, tuple)):
        return [t.strip() for t in text if isinstance(t, str) and t.strip()]
    return [t.strip() for t in (text or '').replace('，', ',').split(',') if t.strip()]


def build_terms(terms_file, *hotwords):
    """Lines of ``terms_file`` plus each ``hotwords`` value (a list, or a comma-separated string), de-duplicated case-insensitively."""
    terms = []
    try:
        with open(terms_file, encoding='utf-8') as f:
            terms = [line.strip() for line in f if line.strip()]
    except OSError:
        pass
    for spec in hotwords:
        terms += _split_terms(spec)
    seen, out = set(), []
    for term in terms:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            out.append(term)
    return out


def _load_yaml(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            data = yaml.safe_load(f)
    except (OSError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _hotwords_of(cfg):
    node = cfg.get('model_options')
    node = node.get('common') if isinstance(node, dict) else None
    if isinstance(node, dict) and 'hotwords' in node:
        return node['hotwords'], True
    return None, False


PROFILES_DIR_ENV = app_paths.PROFILES_DIR_ENV


def profile_candidates(repo, profile):
    """Where ConfigManager looks for `profile` (#43): the user's profiles folder
    (app_paths.user_profiles_dir()), then <repo>/profiles. Same order as utils.profile_dirs(),
    with the repo folder made absolute."""
    dirs = [app_paths.user_profiles_dir(), os.path.join(repo, 'profiles')]
    return [os.path.join(d, f'{profile}.yaml') for d in dirs]


def profile_file(repo, profile):
    """The file `profile` is read from, or None."""
    return next((p for p in profile_candidates(repo, profile) if os.path.isfile(p)), None)


def profile_hotwords(repo, profile):
    """The hotwords (list, or an older file's string) a profile runs with: its overlay if it sets one, else the base config's."""
    if profile and profile != 'none':
        path = profile_file(repo, profile)
        value, present = _hotwords_of(_load_yaml(path) if path else {})
        if present:
            return value
    value, _ = _hotwords_of(_load_yaml(os.path.join(repo, 'src', 'config.yaml')))
    return value


# --- scoring and printing ------------------------------------------------------------

def score_records(records, hyps, terms, raws=None):
    """Aggregate metrics per kind (``free``, ``read``), per subset (``blind``, ``assisted``:
    whether a third-party draft was shown, see ``store.is_assisted``) and ``all``.
    A clip counts in its kind, its subset and ``all``.

    ``cer = sum(dist) / sum(reflen)`` and ``term_recall = sum(hit) / sum(total)``; either is
    None when its denominator is 0 (``term_hit`` / ``term_total`` carry the counts). A record
    with no hypothesis in ``hyps`` is not counted.

    ``cer`` is the primary number: filler words are removed from the reference AND the
    hypothesis first (``metrics.strip_fillers``), because references are typed without them.
    ``cer_kept`` is the same sum with fillers left in, reported beside it.

    CER and term recall use ``hyps`` (post-processed text). Defects use ``raws`` (the model's
    output before post-processing, which strips U+FFFD and collapses punctuation runs), and
    fall back to the hypothesis for a clip with no raw text.
    """
    raws = raws or {}
    patterns = mixed_errors.term_patterns(terms)
    acc = {k: {'clips': 0, 'dist': 0, 'reflen': 0, 'dist_kept': 0, 'reflen_kept': 0,
               'hit': 0, 'total': 0, 'fffd': 0, 'loops': 0,
               'mer': None, 'mer_kept': None, 'cer_b': None, 'term_counts': None}
           for k in ROWS}
    for rec in records:
        hyp = hyps.get(rec.get('id'))
        if hyp is None:
            continue
        # ref_normalized (tools/normalize_labels.py) when the clip has it, else the typed ref;
        # the primary CER then strips fillers on both sides, cer_kept keeps them
        ref = label_rules.label_text(rec, 'ref') or ''
        dist, reflen = metrics.cer_without_fillers(ref, hyp)
        dist_kept, reflen_kept = metrics.cer(ref, hyp)
        hit, total = metrics.term_hits(ref, hyp, terms)
        # MER (#176): same filler treatment as the primary CER; the CER per script aligns exactly
        # the two normalised strings whose distance is `dist`
        ref_f, hyp_f = metrics.strip_fillers(ref), metrics.strip_fillers(hyp)
        mer = mixed_errors.score_pair(ref_f, hyp_f, patterns)
        mer_kept = mixed_errors.score_pair(ref, hyp)
        cer_b = mixed_errors.char_breakdown(metrics.normalise(ref_f), metrics.normalise(hyp_f))
        d = metrics.defects(raws.get(rec.get('id'), hyp))
        subset = 'assisted' if store.is_assisted(rec) else 'blind'
        for kind in (rec.get('kind'), subset, 'all'):
            if kind not in acc:
                continue
            a = acc[kind]
            a['clips'] += 1
            a['dist'] += dist
            a['reflen'] += reflen
            a['dist_kept'] += dist_kept
            a['reflen_kept'] += reflen_kept
            a['hit'] += hit
            a['total'] += total
            a['fffd'] += d['fffd']
            a['loops'] += d['loop']
            a['mer'] = mixed_errors.merge(a['mer'], mer['mer'])
            a['mer_kept'] = mixed_errors.merge(a['mer_kept'], mer_kept['mer'])
            a['cer_b'] = mixed_errors.merge(a['cer_b'], cer_b)
            if mer['terms'] is not None:
                a['term_counts'] = mixed_errors.merge_terms(a['term_counts'], mer['terms'])
    return {kind: _row(a) for kind, a in acc.items()}


def _row(a):
    """One row of ``score_records`` from its accumulator."""
    empty = mixed_errors.breakdown([], [])
    mer, cer_b = mixed_errors.side_rates(a['mer'] or empty), mixed_errors.side_rates(a['cer_b'] or empty)
    kept = mixed_errors.side_rates(a['mer_kept'] or empty)
    terms = mixed_errors.term_summary(a['term_counts']) if a['term_counts'] else None
    return {
        'clips': a['clips'],
        'cer': a['dist'] / a['reflen'] if a['reflen'] else None,
        'cer_kept': a['dist_kept'] / a['reflen_kept'] if a['reflen_kept'] else None,
        'term_recall': a['hit'] / a['total'] if a['total'] else None,
        'term_hit': a['hit'],
        'term_total': a['total'],
        'fffd': a['fffd'],
        'loops': a['loops'],
        # #176: mixed error rate (Chinese characters and English words as units) with the same
        # filler treatment as `cer`, `mer_kept` without it; the rates per script are errors on
        # that script over its reference units; `*_en_share` is the share of all errors that are
        # English (insertions of English words included)
        'mer': mer['rate'],
        'mer_kept': kept['rate'],
        'mer_zh': mer[mixed_errors.ZH]['rate'],
        'mer_en': mer[mixed_errors.EN]['rate'],
        'mer_en_share': mer[mixed_errors.EN]['share'],
        'cer_zh': cer_b[mixed_errors.ZH]['rate'],
        'cer_en': cer_b[mixed_errors.EN]['rate'],
        'cer_en_share': cer_b[mixed_errors.EN]['share'],
        'mer_errors': mer['errors'],
        'mer_units': mer['ref'],
        # alignment-based term numbers (the count-based `term_recall` above is kept as it was)
        'term_aligned_recall': terms['all']['recall'] if terms else None,
        'term_aligned_precision': terms['all']['precision'] if terms else None,
        'term_error_share': terms['error_share'] if terms else None,
        'term_unit_share': terms['unit_share'] if terms else None,
    }


def _pct(value):
    return 'n/a' if value is None else f'{value * 100:.2f}%'


def _recall(r):
    if r['term_recall'] is None:
        return 'n/a'
    return f"{_pct(r['term_recall'])} ({r['term_hit']}/{r['term_total']})"


def print_table(results, file=None):
    """Print ``{profile: score_records(...)}`` as a table. Numbers and profile names only."""
    file = file or sys.stdout
    names = list(results)
    width = max([len('profile')] + [len(n) for n in names])
    # CER: fillers removed from both sides (primary); CER(kept): fillers left in.
    # MER, MER-zh, MER-en, en-share: #176, appended so the earlier columns stay where they were.
    # en-share is the share of the MER errors that fall on English words.
    print(f"{'profile':<{width}}  {'kind':<8} {'clips':>5} {'CER':>8} {'CER(kept)':>9} "
          f"{'term-recall':>20} {'U+FFFD':>6} {'loops':>5} {'MER':>8} {'MER-zh':>8} {'MER-en':>8} "
          f"{'en-share':>8}", file=file)
    for name in names:
        for kind in ROWS:
            r = results[name][kind]
            print(f"{name:<{width}}  {kind:<8} {r['clips']:>5} {_pct(r['cer']):>8} "
                  f"{_pct(r['cer_kept']):>9} {_recall(r):>20} {r['fffd']:>6} {r['loops']:>5} "
                  f"{_pct(r['mer']):>8} {_pct(r['mer_zh']):>8} {_pct(r['mer_en']):>8} "
                  f"{_pct(r['mer_en_share']):>8}", file=file)


# --- worker side ---------------------------------------------------------------------

def transcribe_clips(rec_dir, records, model, out_path):
    """Transcribe each record's wav with ``model`` and append ``{id, hyp}`` lines to ``out_path``.

    Uses ``transcribe_local`` + ``post_process_transcription`` only. ``transcribe`` would
    save a new recording and append to ``index.tsv``. ``raw`` is the model output before
    post-processing: the defect counts must see it, because post-processing removes U+FFFD
    and collapses punctuation runs. The file is created exclusively with
    mode 600, because it holds hypotheses.

    A clip whose recording is deleted meanwhile (#354) is left out, and the file is opened for each
    line: the deletion replaces it, and what follows has to go into the new one.
    """
    from whisperwriter import audio_clip, line_files, transcription

    os.close(os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    n = 0
    for rec in records:
        clip = os.path.join(rec_dir, store.EVAL_SUBDIR, rec['wav'])
        if not os.path.exists(clip) and store.get_clip(rec_dir, rec['id']) is None:
            continue
        audio = audio_clip.read_model(clip)
        raw = transcription.transcribe_local(audio, model)
        hyp = transcription.post_process_transcription(raw)
        if not os.path.exists(clip):
            continue
        line_files.append(out_path, json.dumps({'id': rec['id'], 'hyp': hyp, 'raw': raw},
                                               ensure_ascii=False) + '\n')
        n += 1
    return n


def worker_main(profile, rec_dir, repo, out_path):
    """Load ``profile``'s model and transcribe every eval clip. Runs in its own process."""
    os.environ[PROFILE_ENV] = '' if profile == 'none' else profile
    # ConfigManager reads src/config.yaml and profiles/ relative to the cwd.
    os.chdir(repo)
    sys.path.insert(0, os.path.join(_CODE_REPO, 'src'))
    from whisperwriter import transcription
    from whisperwriter.utils import ConfigManager

    ConfigManager.initialize()
    # post-processing prints "replaced 'X' -> 'Y'" lines derived from the hypotheses.
    ConfigManager.set_config_value(False, 'misc', 'print_to_terminal')
    model = transcription.create_local_model()
    n = transcribe_clips(rec_dir, load_records(rec_dir), model, out_path)
    print(f'{profile}: transcribed {n} clips')
    return 0


# --- parent side ---------------------------------------------------------------------

def free_vram_mib():
    """Free GPU memory in MiB from nvidia-smi, or None if it cannot be read."""
    try:
        res = subprocess.run(
            ['nvidia-smi', '--query-gpu=memory.free', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=20, check=True)
        return int(res.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def new_run_path(rec_dir, profile):
    """``<rec>/evalset/runs/<profile>-<YYYYmmdd-HHMMSS>.jsonl`` with the runs dir (mode 700) made."""
    runs = os.path.join(store.ensure_dir(rec_dir), RUNS_SUBDIR)
    os.makedirs(runs, mode=0o700, exist_ok=True)
    os.chmod(runs, 0o700)
    return os.path.join(runs, f"{profile}-{time.strftime('%Y%m%d-%H%M%S')}.jsonl")


def run_worker(profile, rec_dir, repo, out_path):
    """Run one profile in a fresh subprocess; raise RuntimeError if it fails."""
    cmd = [sys.executable, _WORKER_SCRIPT, '--_worker', profile,
           '--recordings-dir', rec_dir, '--repo', repo, '--_out', out_path]
    # stdout is dropped (the worker must not leak anything derived from a hypothesis);
    # stderr stays inherited so a traceback is still visible.
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=False)
    if res.returncode != 0:
        raise RuntimeError(f'worker for profile {profile!r} exited with {res.returncode}')


def read_run(path):
    """``(hyps, raws)``, each ``{id: text}``, from a run file."""
    hyps, raws = {}, {}
    for obj in _read_jsonl(path):
        if isinstance(obj.get('id'), str) and isinstance(obj.get('hyp'), str):
            hyps[obj['id']] = obj['hyp']
            if isinstance(obj.get('raw'), str):
                raws[obj['id']] = obj['raw']
    return hyps, raws


def _build_parser():
    ap = argparse.ArgumentParser(
        description='Score WhisperNib profiles on the eval set. Prints numbers only.')
    ap.add_argument('profiles', nargs='*', metavar='PROFILE',
                    help="profile name (looked up in the user's profiles folder -- "
                         "$WHISPERWRITER_PROFILES_DIR, else ~/.config/whisperwriter/profiles -- "
                         "then <repo>/profiles/), or 'none' for the base config")
    ap.add_argument('--recordings-dir', default=None,
                    help='default: <repo>/recordings')
    ap.add_argument('--repo', default=DEFAULT_REPO,
                    help='repo holding src/config.yaml and profiles/ (default: %(default)s)')
    ap.add_argument('--terms', default=DEFAULT_TERMS,
                    help='key-term list, one per line (default: %(default)s)')
    ap.add_argument('--_worker', metavar='PROFILE', help=argparse.SUPPRESS)
    ap.add_argument('--_out', help=argparse.SUPPRESS)
    return ap


def main(argv=None):
    ap = _build_parser()
    args = ap.parse_args(argv)

    repo = os.path.abspath(args.repo)
    rec_dir = os.path.abspath(args.recordings_dir or os.path.join(repo, 'recordings'))

    if args._worker:
        if not args._out:
            ap.error('--_worker needs --_out')
        return worker_main(args._worker, rec_dir, repo, os.path.abspath(args._out))
    if not args.profiles:
        ap.error('give at least one profile (or "none" for the base config)')

    if not os.path.isfile(os.path.join(repo, 'src', 'config.yaml')):
        print(f'{repo}/src/config.yaml does not exist; pass --repo', file=sys.stderr)
        return 1
    for profile in args.profiles:
        if profile != 'none' and profile_file(repo, profile) is None:
            print(f'no such profile: {profile} ({" or ".join(profile_candidates(repo, profile))})',
                  file=sys.stderr)
            return 1

    records = load_records(rec_dir)
    if not records:
        print('0 clips in the eval set; nothing to score.')
        return 0

    # One term list for the whole invocation, hotwords of every named profile included, so
    # recall is like-for-like between profiles.
    terms = build_terms(os.path.abspath(args.terms),
                        *(profile_hotwords(repo, p) for p in args.profiles))
    results = {}
    for profile in args.profiles:
        free = free_vram_mib()
        if free is None:
            print('warning: could not read free VRAM from nvidia-smi; continuing.',
                  file=sys.stderr)
        elif free < MIN_FREE_VRAM_MIB:
            if results:
                print_table(results)
            print(f'Only {free} MiB of VRAM is free (need {MIN_FREE_VRAM_MIB}). Stop the '
                  f'service first:  systemctl --user stop whispernib.service\n'
                  f'then rerun, and start it again afterwards. This tool never stops it.')
            return 2
        out_path = new_run_path(rec_dir, profile)
        try:
            run_worker(profile, rec_dir, repo, out_path)
        except RuntimeError as e:
            print(str(e), file=sys.stderr)
            try:
                os.unlink(out_path)  # a partial run would read as a short, valid one
            except OSError:
                pass
            return 1
        hyps, raws = read_run(out_path)
        results[profile] = score_records(records, hyps, terms, raws)

    print_table(results)
    return 0
