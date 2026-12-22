#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Run the black-box API contract suite (tests/contract/server_suite.py) against a server (#19,
server plan Task 6): does the server behind --url keep docs/api/openapi.yaml?

    ~/venv/whisper-nib-314/bin/python tools/contract_check.py \\
        --url http://127.0.0.1:8000 --key-file <path-to-key-file> --audio <jfk.wav> \\
        [--expect-capability post_processing ...] [--max-upload-bytes N] [--model ID] \\
        [--json-report report.json]

`--url` is the server's base address (no `/v1`). `--audio` is a WAV with speech; the
post-processing cases need the word "country" in it, as in whisper.cpp's samples/jfk.wav
(fetch it by a URL pinned to a whisper.cpp tag and check its sha256; it is not committed).

One line per case: `PASS|FAIL|ERROR|SKIP <case>[: <reason>]`, then a summary. A SKIP names its
reason: a server that does not list `post_processing` in `GET /health` is not asked to pass the
post-processing cases, and `--expect-capability` is how a caller insists it lists it.
`--max-upload-bytes N` also runs the 413 case (sends N+1 bytes).

Exit code: 0 = every case passed (skips allowed), 1 = a case failed or errored (an unreachable
server included), 2 = misconfigured (missing option, unreadable key file or audio).

PRIVACY: the key is read from the file and never printed. What the server transcribed is never
printed or written either: output and the JSON report hold case names, outcomes, reasons that
name a field or a status, and timings (see tests/contract/server_suite.py).

Needs PyYAML and jsonschema (the repository's `main` and `test` dependency groups); otherwise
standard library only. No GPU.
"""
import argparse
import json
import os
import sys
from urllib.parse import urlsplit

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)


class Misconfigured(Exception):
    """A bad option or input: exit 2. The message never holds the key."""


def build_parser():
    p = argparse.ArgumentParser(
        prog='contract_check.py',
        description='Check a transcription server against docs/api/openapi.yaml.')
    p.add_argument('--url', required=True, help='base URL of the server, without /v1')
    p.add_argument('--key-file', required=True, help='file holding the API key (never printed)')
    p.add_argument('--audio', required=True, help='a WAV file with speech (jfk.wav)')
    p.add_argument('--expect-capability', action='append', default=[], metavar='NAME',
                   help='fail unless GET /health lists NAME (repeatable)')
    p.add_argument('--max-upload-bytes', type=int, metavar='N',
                   help="the server's upload limit; also runs the 413 case")
    p.add_argument('--model', help='send this `model` form field (absent by default)')
    p.add_argument('--timeout', type=float, default=120.0, help='per-request timeout in seconds')
    p.add_argument('--json-report', metavar='PATH', help='write per-case outcomes as JSON')
    return p


def _read(path, what):
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        raise Misconfigured('cannot read the %s file' % what)


def settings_from(args):
    from tests.contract import server_suite
    parts = urlsplit(args.url)
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        raise Misconfigured('--url must be an http:// or https:// address')
    key = _read(args.key_file, 'key').decode('utf-8', 'replace').strip()
    if not key:
        raise Misconfigured('the key file is empty')
    audio = _read(args.audio, 'audio')
    if not audio:
        raise Misconfigured('the audio file is empty')
    if args.max_upload_bytes is not None and args.max_upload_bytes < 1:
        raise Misconfigured('--max-upload-bytes must be >= 1')
    if args.timeout <= 0:
        raise Misconfigured('--timeout must be > 0')
    return server_suite.Settings(
        url=args.url.rstrip('/'), key=key, audio=audio,
        audio_name=os.path.basename(args.audio) or 'audio.wav', model=args.model,
        expect_capabilities=tuple(args.expect_capability),
        max_upload_bytes=args.max_upload_bytes, timeout=args.timeout)


def run(args):
    settings = settings_from(args)
    from tests.contract import server_suite
    result = server_suite.run_suite(settings, sys.stdout)
    counts = result.counts()
    print('%d passed, %d failed, %d errors, %d skipped'
          % (counts['pass'], counts['fail'], counts['error'], counts['skip']), flush=True)
    if args.json_report:
        report = {'tool': 'contract_check', 'format': 1, 'summary': counts, 'cases': result.cases}
        with open(args.json_report, 'w', encoding='utf-8') as f:
            json.dump(report, f, indent=2, ensure_ascii=True)
            f.write('\n')
    return 0 if counts['fail'] == 0 and counts['error'] == 0 else 1


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    try:
        return run(args)
    except Misconfigured as err:
        print('misconfigured: %s' % err, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
