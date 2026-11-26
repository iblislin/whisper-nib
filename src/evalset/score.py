"""
Scorer for the unbiased eval set: run profiles over the saved clips and print numbers.

Each profile is transcribed in a fresh subprocess (``--_worker``) so its model is freed
when it exits. A worker writes ``<recordings>/evalset/runs/<profile>-<stamp>.jsonl`` with one
``{id, hyp}`` line per clip (mode 600, inside the mode-700 eval dir). The parent reads the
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

from evalset import metrics, store

DEFAULT_REPO = os.path.expanduser('~/git/whisper-writer')
MIN_FREE_VRAM_MIB = 2500
PROFILE_ENV = 'WHISPERWRITER_PROFILE'
RUNS_SUBDIR = 'runs'
KINDS = ('free', 'read', 'all')

_CODE_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
_WORKER_SCRIPT = os.path.join(_CODE_REPO, 'bin', 'whisper-evalset-score')
DEFAULT_TERMS = os.path.join(_CODE_REPO, 'eval', 'terms.txt')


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
    """Saved clips of ``<rec_dir>/evalset/evalset.jsonl``; skip markers and junk dropped."""
    out = []
    for obj in _read_jsonl(os.path.join(rec_dir, store.EVAL_SUBDIR, 'evalset.jsonl')):
        wav = obj.get('wav')
        if (isinstance(obj.get('id'), str) and obj.get('kind') in ('free', 'read')
                and isinstance(wav, str) and wav and os.path.basename(wav) == wav
                and isinstance(obj.get('ref'), str)):
            out.append(obj)
    return out


def _split_terms(text):
    return [t.strip() for t in (text or '').replace('，', ',').split(',') if t.strip()]


def build_terms(terms_file, hotwords):
    """Lines of ``terms_file`` plus comma-separated ``hotwords``, de-duplicated case-insensitively."""
    terms = []
    try:
        with open(terms_file, encoding='utf-8') as f:
            terms = [line.strip() for line in f if line.strip()]
    except OSError:
        pass
    terms += _split_terms(hotwords)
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


def profile_hotwords(repo, profile):
    """The hotwords string a profile runs with: its overlay if it sets one, else the base config's."""
    if profile and profile != 'none':
        value, present = _hotwords_of(_load_yaml(os.path.join(repo, 'profiles', f'{profile}.yaml')))
        if present:
            return value
    value, _ = _hotwords_of(_load_yaml(os.path.join(repo, 'src', 'config.yaml')))
    return value


# --- scoring and printing ------------------------------------------------------------

def score_records(records, hyps, terms):
    """Aggregate metrics per kind (``free``, ``read``, ``all``).

    ``cer = sum(dist) / sum(reflen)`` and ``term_recall = sum(hit) / sum(total)``; either is
    None when its denominator is 0. A record with no hypothesis in ``hyps`` is not counted.
    """
    acc = {k: {'clips': 0, 'dist': 0, 'reflen': 0, 'hit': 0, 'total': 0, 'fffd': 0, 'loops': 0}
           for k in KINDS}
    for rec in records:
        hyp = hyps.get(rec.get('id'))
        if hyp is None:
            continue
        ref = rec.get('ref') or ''
        dist, reflen = metrics.cer(ref, hyp)
        hit, total = metrics.term_hits(ref, hyp, terms)
        d = metrics.defects(hyp)
        for kind in (rec.get('kind'), 'all'):
            if kind not in acc:
                continue
            a = acc[kind]
            a['clips'] += 1
            a['dist'] += dist
            a['reflen'] += reflen
            a['hit'] += hit
            a['total'] += total
            a['fffd'] += d['fffd']
            a['loops'] += d['loop']
    return {
        kind: {
            'clips': a['clips'],
            'cer': a['dist'] / a['reflen'] if a['reflen'] else None,
            'term_recall': a['hit'] / a['total'] if a['total'] else None,
            'fffd': a['fffd'],
            'loops': a['loops'],
        }
        for kind, a in acc.items()
    }


def _pct(value):
    return 'n/a' if value is None else f'{value * 100:.2f}%'


def print_table(results, file=None):
    """Print ``{profile: score_records(...)}`` as a table. Numbers and profile names only."""
    file = file or sys.stdout
    names = list(results)
    width = max([len('profile')] + [len(n) for n in names])
    print(f"{'profile':<{width}}  {'kind':<5} {'clips':>5} {'CER':>8} {'term-recall':>11} "
          f"{'U+FFFD':>6} {'loops':>5}", file=file)
    for name in names:
        for kind in KINDS:
            r = results[name][kind]
            print(f"{name:<{width}}  {kind:<5} {r['clips']:>5} {_pct(r['cer']):>8} "
                  f"{_pct(r['term_recall']):>11} {r['fffd']:>6} {r['loops']:>5}", file=file)


# --- worker side ---------------------------------------------------------------------

def transcribe_clips(rec_dir, records, model, out_path):
    """Transcribe each record's wav with ``model`` and append ``{id, hyp}`` lines to ``out_path``.

    Uses ``transcribe_local`` + ``post_process_transcription`` only. ``transcribe`` would
    save a new recording and append to ``index.tsv``. The file is created exclusively with
    mode 600, because it holds hypotheses.
    """
    import soundfile as sf
    import transcription

    fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    n = 0
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        for rec in records:
            audio, rate = sf.read(os.path.join(rec_dir, store.EVAL_SUBDIR, rec['wav']),
                                  dtype='int16')
            if audio.ndim != 1 or rate != 16000:
                raise ValueError(f"{rec['id']}: expected 16 kHz mono, got "
                                 f'{rate} Hz, shape {audio.shape}')
            text = transcription.transcribe_local(audio, model)
            hyp = transcription.post_process_transcription(text)
            out.write(json.dumps({'id': rec['id'], 'hyp': hyp}, ensure_ascii=False) + '\n')
            out.flush()
            n += 1
    return n


def worker_main(profile, rec_dir, repo, out_path):
    """Load ``profile``'s model and transcribe every eval clip. Runs in its own process."""
    os.environ[PROFILE_ENV] = '' if profile == 'none' else profile
    # ConfigManager reads src/config.yaml and profiles/ relative to the cwd.
    os.chdir(repo)
    sys.path.insert(0, os.path.join(_CODE_REPO, 'src'))
    import transcription
    from utils import ConfigManager

    ConfigManager.initialize()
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
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, check=False)
    if res.returncode != 0:
        raise RuntimeError(f'worker for profile {profile!r} exited with {res.returncode}')


def read_run(path):
    """``{id: hyp}`` from a run file."""
    out = {}
    for obj in _read_jsonl(path):
        if isinstance(obj.get('id'), str) and isinstance(obj.get('hyp'), str):
            out[obj['id']] = obj['hyp']
    return out


def _build_parser():
    ap = argparse.ArgumentParser(
        description='Score WhisperWriter profiles on the eval set. Prints numbers only.')
    ap.add_argument('profiles', nargs='*', metavar='PROFILE',
                    help="profile name under <repo>/profiles/, or 'none' for the base config")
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
        if profile != 'none' and not os.path.isfile(
                os.path.join(repo, 'profiles', f'{profile}.yaml')):
            print(f'no such profile: {profile} ({repo}/profiles/{profile}.yaml)',
                  file=sys.stderr)
            return 1

    records = load_records(rec_dir)
    if not records:
        print('0 clips in the eval set; nothing to score.')
        return 0

    terms_path = os.path.abspath(args.terms)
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
                  f'service first:  systemctl --user stop whisperwriter.service\n'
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
        terms = build_terms(terms_path, profile_hotwords(repo, profile))
        results[profile] = score_records(records, read_run(out_path), terms)

    print_table(results)
    return 0
