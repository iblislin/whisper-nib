#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Drafts from a third-party model for the eval tool's blind-listen mode (2026-12-10).

In listen mode the eval tool (``bin/whisper-evalset --mode listen``) can prefill its text
box with a DRAFT that the person then corrects. The draft must come from a model that takes
part in no comparison: the stock OpenAI whisper large-v3-turbo (faster-whisper's CTranslate2
conversion from the Hugging Face hub), never the maintainer's own fine-tunes. A draft-assisted
clip is flagged ``assisted`` in evalset.jsonl, so the scorer reports it apart from the fully
blind ones.

Two steps, because the recordings and the GPU are not always on one machine:

    evalset_drafts.py plan  --recordings-dir REC -o plan.json
        The clips the listen window would offer, in its order: ``store.draft_plan`` (the
        window's own queue, each bucket's remaining quota plus --spares for skips). Reads only
        file names and wav headers, never index.tsv's text. Writes names and durations.

    evalset_drafts.py draft --wav-dir DIR --plan plan.json -o drafts.jsonl
        Transcribes those wavs (DIR holds copies of them, or is the recordings folder) and writes
        one JSON line per clip: ``{wav, draft, draft_model, model_id, model_repo, revision,
        language, postproc, app_version, decode, created}``. ``draft_model`` is
        ``<repo>@<revision>``, the string the saved row keeps.
        ``draft --recordings-dir REC`` computes the plan itself.

How the draft is made: the app's own CTranslate2 path (``transcription.create_local_model`` and
``transcribe_local``), language zh, **no hotwords and no initial prompt** (the maintainer's
vocabulary would make the model less third-party), then the app's content post-processing
(OpenCC to Traditional, collapse, spacing) with the **replacement rules cleared** (they are the
maintainer's vocabulary too). Decoding options (temperature, VAD, condition on previous text,
device, compute type) are the app's configured ones and are recorded in every row.

On a CUDA machine run `draft` the way bin/whispernib does: LD_LIBRARY_PATH must include the pip
wheels' nvidia/cublas/lib and nvidia/cudnn/lib under the venv's site-packages, or the first
transcription fails with "Library libcublas.so.12 is not found". The first run downloads the
model (~1.6 GB) into the Hugging Face cache.

Privacy: this prints counts only, never a transcript. drafts.jsonl holds the maintainer's
speech as text: mode 600, written next to the clips it belongs to, and shredded when done.
"""
import argparse
import hashlib
import json
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from whisperwriter.evalset import store  # noqa: E402

STOCK_MODEL = 'large-v3-turbo'
LANGUAGE = 'zh'
SAMPLE_RATE = 16000


def _write_private(path, text):
    """Write ``text`` to ``path`` via a mode-600 temp file and an atomic rename."""
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_plan(path):
    """The wav names of a plan file, in order."""
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    wavs = [c['wav'] for c in data['clips']]
    for wav in wavs:
        if os.path.basename(wav) != wav:
            raise ValueError(f'plan holds a name that is not a bare file name: {wav!r}')
    return wavs


# --- plan ---------------------------------------------------------------------------------

def cmd_plan(args):
    rec_dir = os.path.abspath(args.recordings_dir)
    plan = store.draft_plan(rec_dir, spares=args.spares)
    counts = {b: 0 for b in ('short', 'mid', 'long')}
    clips = []
    for wav, duration in plan:
        bucket = store.bucket_of(duration)
        counts[bucket] += 1
        clips.append({'wav': wav, 'duration': round(duration, 3), 'bucket': bucket})
    _write_private(os.path.abspath(args.out), json.dumps(
        {'spares': args.spares, 'clips': clips}, ensure_ascii=False, indent=1) + '\n')
    print(f'plan: {len(clips)} clips ({counts["short"]} short, {counts["mid"]} mid, '
          f'{counts["long"]} long), {args.spares} spares per bucket -> {args.out}')
    return 0 if clips else 1


# --- draft --------------------------------------------------------------------------------

def configure_stock(repo):
    """Initialise the app's configuration as the stock model needs it; return its provenance.

    The user's configuration is loaded (decoding options and the content post-processing come
    from it) and then everything that carries the maintainer's vocabulary is taken out: the
    model is the stock ``large-v3-turbo`` from the hub (no model_path), hotwords and initial
    prompt are empty, the replacement rules are cleared. Raises RuntimeError if the effective
    values do not come out that way.
    """
    os.chdir(repo)      # ConfigManager reads <cwd>/src/config.yaml
    os.environ['WHISPERWRITER_PROFILE'] = ''
    from whisperwriter.utils import ConfigManager

    ConfigManager.initialize()
    ConfigManager.set_config_values([
        (('misc', 'print_to_terminal'), False),
        (('model_options', 'use_api'), False),
        (('model_options', 'local', 'backend'), 'ctranslate2'),
        (('model_options', 'local', 'model'), STOCK_MODEL),
        (('model_options', 'local', 'model_path'), None),
        (('model_options', 'common', 'language'), LANGUAGE),
        (('model_options', 'common', 'hotwords'), []),
        (('model_options', 'common', 'initial_prompt'), None),
        (('post_processing', 'replacements'), []),
    ])
    common = ConfigManager.get_config_section('model_options', 'common')
    local = ConfigManager.get_config_section('model_options', 'local')
    post = ConfigManager.get_config_section('post_processing')
    problems = []
    if common.get('hotwords'):
        problems.append('hotwords are not empty')
    if common.get('initial_prompt'):
        problems.append('initial_prompt is not empty')
    if post.get('replacements'):
        problems.append('replacement rules are not empty')
    if local.get('model') != STOCK_MODEL or local.get('model_path'):
        problems.append('the model is not the stock one')
    if common.get('language') != LANGUAGE:
        problems.append('language is not zh')
    if ConfigManager.get_config_value('model_options', 'use_api'):
        problems.append('use_api is on')
    if problems:
        raise RuntimeError('stock configuration did not take: ' + '; '.join(problems))
    return {
        'language': LANGUAGE,
        'decode': {
            'temperature': common.get('temperature'),
            'condition_on_previous_text': local.get('condition_on_previous_text'),
            'vad_filter': local.get('vad_filter'),
            'device': local.get('device'),
            'compute_type': local.get('compute_type'),
        },
        'post_processing': {k: v for k, v in sorted(post.items())},
    }


def model_identity(model_id=STOCK_MODEL):
    """``(repo, revision)`` of the cached snapshot faster-whisper loads for ``model_id``."""
    from faster_whisper import utils
    repo = utils._MODELS.get(model_id, model_id)
    path = utils.download_model(model_id, local_files_only=True)
    revision = os.path.basename(os.path.normpath(path))
    if os.path.basename(os.path.dirname(os.path.normpath(path))) != 'snapshots':
        raise RuntimeError(f'cannot tell the revision of the cached model at {path}')
    return repo, revision


def postproc_version(post_processing):
    """Short id of the content post-processing in force: a hash of its effective options."""
    blob = json.dumps(post_processing, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return 'content-steps-' + hashlib.sha256(blob).hexdigest()[:12]


def draft_clips(wav_dir, wavs, model, meta, out_path):
    """Transcribe each of ``wavs`` (names in ``wav_dir``) and write ``out_path``.

    ``meta`` is the fixed part of every row (model, revision, post-processing ...). A clip whose
    draft comes out empty gets no row. Returns ``(written, empty)``.
    """
    import soundfile as sf
    from whisperwriter import transcription

    lines, empty = [], 0
    for n, wav in enumerate(wavs, 1):
        audio, rate = sf.read(os.path.join(wav_dir, wav), dtype='int16')
        if audio.ndim != 1 or rate != SAMPLE_RATE:
            raise ValueError(f'{wav}: expected 16 kHz mono, got {rate} Hz, shape {audio.shape}')
        text = transcription.post_process_content(transcription.transcribe_local(audio, model))
        if text.strip():
            row = {'wav': wav, 'draft': text, **meta,
                   'created': time.strftime('%Y-%m-%dT%H:%M:%S%z')}
            lines.append(json.dumps(row, ensure_ascii=False))
        else:
            empty += 1
        print(f'  {n}/{len(wavs)}', file=sys.stderr, flush=True)
    _write_private(out_path, ''.join(line + '\n' for line in lines))
    return len(lines), empty


def cmd_draft(args):
    if args.plan:
        wavs = _read_plan(args.plan)
        wav_dir = os.path.abspath(args.wav_dir or '.')
    elif args.recordings_dir:
        wav_dir = os.path.abspath(args.recordings_dir)
        wavs = [w for w, _ in store.draft_plan(wav_dir, spares=args.spares)]
    else:
        print('give --plan (with --wav-dir) or --recordings-dir', file=sys.stderr)
        return 2
    missing = [w for w in wavs if not os.path.isfile(os.path.join(wav_dir, w))]
    if missing:
        print(f'{len(missing)} of {len(wavs)} planned wavs are not in {wav_dir}; refusing, '
              'so the drafts cover the same clips as the window', file=sys.stderr)
        return 2
    out = os.path.abspath(args.out)
    if os.path.exists(out) and not args.force:
        print(f'{out} exists; pass --force to replace it', file=sys.stderr)
        return 2

    provenance = configure_stock(os.path.abspath(args.repo))
    from whisperwriter import transcription
    model = transcription.create_local_model()
    repo, revision = model_identity()
    meta = {
        'draft_model': f'{repo}@{revision}',
        'model_id': STOCK_MODEL,
        'model_repo': repo,
        'revision': revision,
        'language': provenance['language'],
        'postproc': postproc_version(provenance['post_processing']),
        'app_version': transcription._app_version(),
        'decode': provenance['decode'],
    }
    written, empty = draft_clips(wav_dir, wavs, model, meta, out)
    print(f'drafts: {written} written, {empty} empty (no row), model {meta["draft_model"]}, '
          f'{meta["postproc"]} -> {out}')
    return 0


def _build_parser():
    ap = argparse.ArgumentParser(
        description='Third-party-model drafts for the eval tool\'s listen mode. '
                    'Prints counts only.')
    sub = ap.add_subparsers(dest='command', required=True)

    p = sub.add_parser('plan', help='list the clips the listen window will offer')
    p.add_argument('--recordings-dir', required=True)
    p.add_argument('--spares', type=int, default=store.DRAFT_SPARES,
                   help='extra clips per bucket to cover skips (default: %(default)s)')
    p.add_argument('-o', '--out', required=True)
    p.set_defaults(func=cmd_plan)

    d = sub.add_parser('draft', help='transcribe the planned clips with the stock model')
    d.add_argument('--plan', help='plan.json from `plan`')
    d.add_argument('--wav-dir', help='folder holding the planned wavs (with --plan)')
    d.add_argument('--recordings-dir', help='compute the plan from this folder and read its wavs')
    d.add_argument('--spares', type=int, default=store.DRAFT_SPARES)
    d.add_argument('--repo', default=REPO,
                   help='repo whose src/config.yaml gives the decoding options (default: %(default)s)')
    d.add_argument('-o', '--out', required=True, help='drafts.jsonl to write')
    d.add_argument('--force', action='store_true', help='replace an existing output file')
    d.set_defaults(func=cmd_draft)
    return ap


def main(argv=None):
    args = _build_parser().parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
