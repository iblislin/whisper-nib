#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Judge the results of smoke/run.sh (#33).

    check_report.py selftest selftest.json --version 0.3.2
    check_report.py pasted pasted.txt

The expected values that do not depend on the platform (the OpenCC conversion, the token count)
are the Windows workflow's own, packaging/windows/smoke-expect.json. The keyring backend is not
judged: a container has no Secret Service.
"""
import argparse
import hashlib
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
EXPECT = os.path.join(REPO, 'packaging', 'windows', 'smoke-expect.json')
SKILL = os.path.join(REPO, 'server', 'skill', 'whisper-server-setup')
TRAINING_SKILL = os.path.join(REPO, 'tools', 'gpu-train', 'skill', 'whisper-personal-training')  # #68
DICTIONARY = os.path.join(REPO, 'src', 'whispernib', 'lexicon-1.bin')     # #373
PINS = os.path.join(REPO, 'packaging', 'linux', 'pins.env')
WORD = 'country'        # of whisper.cpp's samples/jfk.wav


def skill_files(folder=SKILL):
    return sum(1 for _d, _s, names in os.walk(folder) for n in names
               if not n.endswith('.pyc'))


def digest(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def candidate_model_pin():
    """The SHA-256 of the language model of the list of candidates (#275)."""
    with open(PINS, encoding='utf-8') as f:
        return re.search(r'(?m)^CANDIDATE_MODEL_SHA256=(\S+)$', f.read()).group(1)


def selftest_problems(report, expected, version):
    """What is wrong with a --selftest report, as lines."""
    if report.get('error'):
        return [report['error']]
    wanted = {'frozen': True, 'variant': 'appimage', 'version': version, 'backend': 'whispercpp',
              'use_api': False, 'update_token': 'absent', 'chime_found': True, 'status': 0,
              'model_source': 'models_dir', 'skill_files': skill_files(),
              'training_skill_files': skill_files(TRAINING_SKILL),
              'training_skill_export_ok': True, 'training_skill_export_cr': 0,
              'packed_model_problems': [],      # #274
              'dictionary': digest(DICTIONARY), 'candidate_model': candidate_model_pin(),
              'opencc_probe': expected['opencc_probe'],
              'token_probe_count': expected['token_probe_count'],
              'token_probe_table': True}        # #381
    problems = [f'{key}: {report.get(key)!r}, expected {value!r}'
                for key, value in wanted.items() if report.get(key) != value]
    problems += [f'fomantic_qt: no {kind}' for kind in
                 ('fonts', 'checkbox_font', 'divider_image', 'icons', 'noto_flags')
                 if not (report.get('fomantic_qt') or {}).get(kind)]
    if WORD not in (report.get('raw_text') or '').lower():
        problems.append(f'the transcript lacks "{WORD}"')
    return problems + transcript_problems(report.get('transcript'))


def transcript_problems(found):
    """--transcript (#509): a file was transcribed to its end with the FFmpeg of the AppImage and the libraries
    beside it."""
    if not found:
        return ['no file was transcribed']
    problems = [f'transcript of a file: {key}: {found.get(key)!r}, expected {value!r}'
                for key, value in (('ffmpeg', 'bundled'), ('other_libraries', []), ('status', 'done'))
                if found.get(key) != value]
    if not found.get('own_libraries'):
        problems.append('transcript of a file: control: no library of FFmpeg was seen')
    if WORD not in (found.get('text') or '').lower():
        problems.append(f'transcript of a file: it lacks "{WORD}"')
    return problems


def pasted_problems(text):
    return [] if WORD in text.lower() else [f'the pasted text ({len(text)} characters) lacks "{WORD}"']


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=('selftest', 'pasted'))
    ap.add_argument('file')
    ap.add_argument('--version')
    args = ap.parse_args(argv)
    with open(args.file, encoding='utf-8', errors='replace') as f:
        text = f.read()
    if args.what == 'pasted':
        problems = pasted_problems(text)
    else:
        with open(EXPECT, encoding='utf-8') as f:
            problems = selftest_problems(json.loads(text), json.load(f), args.version)
    for problem in problems:
        print(f'PROBLEM: {args.what}: {problem}')
    if not problems:
        print(f'ok: {args.what}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
