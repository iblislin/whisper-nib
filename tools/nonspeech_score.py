#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#177 acceptance item 3: score a model on the non-speech set (tools/nonspeech_set.py): how many clips make
it print ANYTHING. There is no reference text, so this is not tools/mer_report.py and the #176 scorer
(which needs a reference per clip) does not apply; a clip counts when the text that would have been typed
is not empty.

  nonspeech_score.py run --arm ARM --manifest M.jsonl --root DIR --out RUN.jsonl [arm options]
  nonspeech_score.py summary RUN.jsonl [RUN.jsonl ...] [--show-text]
  nonspeech_score.py compare A.jsonl B.jsonl         paired: clips only A prints on, only B, both

Arms:
  app               whisper.cpp as the Windows build ships it: the app's own WhisperCppBackend with the
                    options of the shipped default config (tools/make_windows_default_config.py:
                    language zh, temperature 0, beam 5, suppress_nst, condition_on_previous_text off,
                    VAD Silero v6.2.0 at threshold 0.5, min silence 2000 ms, pad 400 ms, no hotwords), and
                    the app's post-processing of the text. The recorder's own gate is not part of it.
  whispercpp-novad  the same server and request with VAD off: the model's raw behaviour on whisper.cpp
  ct2-novad         faster-whisper (CTranslate2), beam 5, language zh, vad_filter off, no previous text

Counts: `any_output` = the typed text is not empty after strip; `with_words` = it holds a letter or a digit
(not only marks). A run file holds the hypotheses (mode 600). `summary` prints counts per group; it prints
texts only with --show-text and never for a manifest row marked private.
"""
import argparse
import collections
import json
import os
import sys
import unicodedata

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))


def has_output(text):
    return bool((text or '').strip())


def has_words(text):
    return any(unicodedata.category(ch)[0] in 'LN' for ch in (text or ''))


def read_runs(path):
    rows = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def summarize(rows):
    """{'clips', 'any_output', 'with_words', 'by_group': {g: (clips, any_output, with_words)}}."""
    groups = collections.OrderedDict()
    total = [0, 0, 0]
    for r in rows:
        g = groups.setdefault(r['group'], [0, 0, 0])
        for acc in (g, total):
            acc[0] += 1
            acc[1] += has_output(r['hyp'])
            acc[2] += has_words(r['hyp'])
    return {'clips': total[0], 'any_output': total[1], 'with_words': total[2],
            'by_group': dict((k, tuple(v)) for k, v in groups.items())}


def common_texts(rows, limit=8):
    """The most frequent non-empty typed texts: [(text, count)]. Never for private rows."""
    c = collections.Counter(r['hyp'].strip() for r in rows if has_output(r['hyp']) and not r.get('private'))
    return c.most_common(limit)


def paired(a_rows, b_rows):
    """(both print, only A prints, only B prints, neither) over the clip ids both runs have."""
    b = dict((r['id'], has_output(r['hyp'])) for r in b_rows)
    both = only_a = only_b = neither = 0
    for r in a_rows:
        if r['id'] not in b:
            continue
        x, y = has_output(r['hyp']), b[r['id']]
        both += x and y
        only_a += x and not y
        only_b += y and not x
        neither += not x and not y
    return both, only_a, only_b, neither


def format_summary(name, s):
    lines = ['%s: %d clips, any output %d, with words %d' % (name, s['clips'], s['any_output'], s['with_words'])]
    for g, (n, out, words) in s['by_group'].items():
        lines.append('    %-14s %3d clips   any output %3d   with words %3d' % (g, n, out, words))
    return '\n'.join(lines)


# -- the arms ---------------------------------------------------------------------------------

def load_manifest(path):
    return [json.loads(line) for line in open(path, encoding='utf-8') if line.strip()]


def app_decoder(args, vad):
    """A function int16 audio -> (raw text, typed text) through the app's own code."""
    import make_windows_default_config as shipped
    from whisperwriter import postprocess, whispercpp_backend

    config = shipped.build_config()
    model_options = config['model_options']
    model_options['local']['vad_filter'] = bool(vad)
    section = model_options['whispercpp']
    section.update({'server_path': args.server, 'model_path': args.model, 'vad_model_path': args.vad_model,
                    'device': args.device, 'threads': args.threads})
    opts = whispercpp_backend.parse_options(model_options)
    if vad and not opts['vad']:
        raise SystemExit('the app arm was asked for VAD but the options turned it off (%s)' % args.vad_model)
    backend = whispercpp_backend.WhisperCppBackend(opts, log=lambda *a, **k: None, log_dir=False)
    post = config['post_processing']

    def decode(audio):
        raw = backend.transcribe(audio, 16000)
        return raw, postprocess.content_steps(raw, post)
    decode.close = backend.close
    decode.describe = {'vad': opts['vad'], 'fields': dict(whispercpp_backend.build_request_fields(
        opts, 0, 'text'))}
    return decode


def ct2_decoder(args):
    import make_windows_default_config as shipped
    import numpy as np
    from faster_whisper import WhisperModel
    from whisperwriter import postprocess

    model = WhisperModel(args.ct2_dir, device=args.device_ct2, compute_type='float16')
    post = shipped.build_config()['post_processing']

    def decode(audio):
        segments, _info = model.transcribe(audio.astype(np.float32) / 32768.0, language='zh', beam_size=5,
                                           vad_filter=False, condition_on_previous_text=False,
                                           temperature=0.0)
        raw = ''.join(s.text for s in segments)
        return raw, postprocess.content_steps(raw, post)
    decode.close = lambda: None
    decode.describe = {'vad': False}
    return decode


def run(args):
    import soundfile as sf
    manifest = load_manifest(args.manifest)
    if args.arm == 'app':
        decode = app_decoder(args, vad=True)
    elif args.arm == 'whispercpp-novad':
        decode = app_decoder(args, vad=False)
    elif args.arm == 'ct2-novad':
        decode = ct2_decoder(args)
    else:
        raise SystemExit('unknown arm %r' % args.arm)
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    rows = []
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            for m in manifest:
                audio, rate = sf.read(os.path.join(args.root, m['file']), dtype='int16')
                if audio.ndim != 1 or rate != 16000:
                    raise SystemExit('%s: expected 16 kHz mono, got %d Hz shape %s' % (m['id'], rate, audio.shape))
                raw, hyp = decode(audio)
                row = {'id': m['id'], 'group': m['group'], 'private': bool(m.get('private')),
                       'raw': raw, 'hyp': hyp}
                out.write(json.dumps(row, ensure_ascii=False) + '\n')
                rows.append(row)
    finally:
        decode.close()
    print('%s: %s' % (args.arm, json.dumps(decode.describe['vad'])))
    print(format_summary(args.arm, summarize(rows)))
    return 0


def summary(args):
    for path in args.runs:
        rows = read_runs(path)
        print(format_summary(os.path.basename(path), summarize(rows)))
        if args.show_text:
            if any(r.get('private') for r in rows):
                print('    (texts withheld: the run has private clips)')
            else:
                for text, n in common_texts(rows):
                    print('    %3d x %s' % (n, text))
    return 0


def compare(args):
    both, only_a, only_b, neither = paired(read_runs(args.a), read_runs(args.b))
    print('paired clips %d: both print %d, only A %d, only B %d, neither %d'
          % (both + only_a + only_b + neither, both, only_a, only_b, neither))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    sub = ap.add_subparsers(dest='cmd')
    r = sub.add_parser('run')
    r.add_argument('--arm', required=True, choices=('app', 'whispercpp-novad', 'ct2-novad'))
    r.add_argument('--manifest', required=True)
    r.add_argument('--root', required=True, help='the folder the manifest `file` paths start at')
    r.add_argument('--out', required=True)
    r.add_argument('--server', help='whisper-server executable (whisper.cpp v1.9.6)')
    r.add_argument('--model', help='ggml model file (r6 q8_0)')
    r.add_argument('--vad-model', help='ggml-silero-v6.2.0.bin')
    r.add_argument('--device', default='gpu', choices=('gpu', 'cpu'))
    r.add_argument('--threads', type=int, default=4)
    r.add_argument('--ct2-dir', help='CTranslate2 model folder (ct2-novad)')
    r.add_argument('--device-ct2', default='cuda')
    s = sub.add_parser('summary')
    s.add_argument('runs', nargs='+')
    s.add_argument('--show-text', action='store_true')
    c = sub.add_parser('compare')
    c.add_argument('a')
    c.add_argument('b')
    args = ap.parse_args(argv)
    return {'run': run, 'summary': summary, 'compare': compare}.get(args.cmd, lambda a: ap.print_help() or 2)(args)


if __name__ == '__main__':
    sys.exit(main())
