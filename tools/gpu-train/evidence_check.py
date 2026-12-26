#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Controls of decoder_evidence/evidence_decode.cpp (#224): the program's own server on the same jobs, and what differs
between two outputs. Prints counts, times and job ids, never a text.

    python evidence_check.py server --server whisper-server --model M --vad V --jobs JOBS --out OUT [--gpu] [--threads 4]
                                    [--no-previous-text]
    python evidence_check.py compare A.jsonl B.jsonl
    python evidence_check.py places N.jsonl E.jsonl JOBS     every difference stands where the job's evidence has a pair
"""
import argparse
import difflib
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))


def read(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def wait_for(port, server):
    for _ in range(600):
        if server.poll() is not None:
            raise SystemExit('the server ended')
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=5) as answer:
                if answer.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit('the server does not answer')


def run_server(args):
    """The command line and the fields come from the program (whispercpp_backend)."""
    from whisperwriter import whispercpp_backend as backend, whispercpp_tokens
    port = backend.free_port()
    options = {'server_path': args.server, 'model_path': args.model, 'vad_model_path': args.vad, 'vad': True, 'use_gpu': args.gpu,
               'threads': args.threads, 'extra_args': [], 'suppress_nst': True, 'temperature': 0.0,
               'condition_on_previous_text': not args.no_previous_text}
    vocabulary = whispercpp_tokens.vocabulary_for(args.model)
    server = subprocess.Popen(backend.build_server_command(options, port), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(port, server)
        with open(args.out, 'w', encoding='utf-8') as out:
            for job in read(args.jobs):
                prompt = job.get('prompt', '')
                asked = dict(options, language=job.get('language', 'zh'), hotwords=prompt, initial_prompt=job.get('start', ''))
                fields = backend.build_request_fields(asked, whispercpp_tokens.count_tokens(vocabulary, prompt, True) if prompt else None)
                with open(job['sound'], 'rb') as f:
                    body, kind = backend.encode_multipart(fields, f.read())
                at = time.monotonic()
                request = urllib.request.Request(f'http://127.0.0.1:{port}/inference', body, {'Content-Type': kind})
                with urllib.request.urlopen(request, timeout=900) as answer:
                    text = backend.text_from_response(answer.read().decode('utf-8', 'replace'))
                out.write(json.dumps({'id': job['id'], 'text': text, 'ms': (time.monotonic() - at) * 1000}, ensure_ascii=False) + '\n')
    finally:
        server.terminate()
        server.wait()


def pairs_of(one, other):
    a, b = read(one), read(other)
    if not a or [r['id'] for r in a] != [r['id'] for r in b]:
        raise SystemExit('not the same clips in the same order')
    return a, b


def percentile(values, share):
    return sorted(values)[min(len(values) - 1, int(share * len(values)))]


def compare(args):
    a, b = pairs_of(args.one, args.other)
    differ = [x['id'] for x, y in zip(a, b) if x['text'].encode() != y['text'].encode()]
    times = [x['id'] for x, y in zip(a, b) if 'segments' in x and 'segments' in y and x['segments'] != y['segments']]
    print(f'{len(a)} clips, {sum(not r["text"].strip() for r in a)} empty, {len(differ)} texts differ, {len(times)} segments or times differ')
    if differ:
        print('  ids:', ' '.join(differ))
    more = [y['ms'] - x['ms'] for x, y in zip(a, b)]
    print(f'  ms: median {statistics.median(r["ms"] for r in a):.0f} and {statistics.median(r["ms"] for r in b):.0f}, '
          f'difference median {statistics.median(more):.1f}, 95th percentile {percentile(more, 0.95):.1f}')
    if 'hook_ms' in b[0]:
        hook = [r['hook_ms'] for r in b]
        print(f'  in the hook: median {statistics.median(hook):.2f} ms, 95th percentile {percentile(hook, 0.95):.2f} ms; '
              f'gates {sum(r["gates"] for r in b)}, moved {sum(r["moved"] for r in b)}')


def places(args):
    a, b = pairs_of(args.one, args.other)
    right = wrong = same = 0
    for x, y, job in zip(a, b, read(args.jobs)):
        pairs = {(p['from'], p['to']) for p in job.get('evidence', ())}
        steps = [s for s in difflib.SequenceMatcher(None, x['text'], y['text'], False).get_opcodes() if s[0] != 'equal']
        if not steps:
            same += 1
        elif any(x['text'].replace(old, new) == y['text'] for old, new in pairs):
            right += 1
        else:
            wrong += 1
            print('  elsewhere too:', x['id'])
    print(f'{right} texts changed at the place of the pair and nowhere else, {wrong} elsewhere too, {same} not changed')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    server = commands.add_parser('server')
    for name in ('server', 'model', 'vad', 'jobs', 'out'):
        server.add_argument('--' + name, required=True)
    server.add_argument('--threads', type=int, default=4)
    server.add_argument('--gpu', action='store_true')
    server.add_argument('--no-previous-text', action='store_true')
    server.set_defaults(run=run_server)
    for name, run in (('compare', compare), ('places', places)):
        command = commands.add_parser(name)
        command.add_argument('one')
        command.add_argument('other')
        if name == 'places':
            command.add_argument('jobs')
        command.set_defaults(run=run)
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    main()
