#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Regenerate src/whisperwriter/ct2_catalogue.json (#54): the stock Whisper models of the CT2
(faster-whisper) backend, pinned.

    ~/venv/whisper-nib-314/bin/python tools/ct2_catalogue.py            # rewrite the file
    ~/venv/whisper-nib-314/bin/python tools/ct2_catalogue.py --check    # exit 1 if it differs

Each model is the faster-whisper conversion of an OpenAI model that faster-whisper itself
downloads (`faster_whisper.utils._MODELS`), at ONE commit of its Hugging Face repository: the
file list, sizes and SHA-256 digests are written down here, so the app downloads exactly those
bytes and verifies them (the way the whisper.cpp models are verified against the release's
SHA256SUMS.txt). A large file's digest is the one Hugging Face stores for it (`lfs.oid`); a small
file is downloaded here, its git blob id is checked against the tree, and its SHA-256 is taken.
To move to a newer revision, delete the entry's `revision` (or run with --update) and review
the diff: a changed digest is a changed model.
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, 'src', 'whisperwriter', 'ct2_catalogue.json')
HF = 'https://huggingface.co'

# size name -> Hugging Face repository, the names faster-whisper's own table uses
STOCK = {
    'tiny': 'Systran/faster-whisper-tiny',
    'tiny.en': 'Systran/faster-whisper-tiny.en',
    'base': 'Systran/faster-whisper-base',
    'base.en': 'Systran/faster-whisper-base.en',
    'small': 'Systran/faster-whisper-small',
    'small.en': 'Systran/faster-whisper-small.en',
    'medium': 'Systran/faster-whisper-medium',
    'medium.en': 'Systran/faster-whisper-medium.en',
    'large-v1': 'Systran/faster-whisper-large-v1',
    'large-v2': 'Systran/faster-whisper-large-v2',
    'large-v3': 'Systran/faster-whisper-large-v3',
    'large-v3-turbo': 'mobiuslabsgmbh/faster-whisper-large-v3-turbo',
}
SKIP = {'README.md', '.gitattributes'}      # not part of the model
# Our own rounds (#154), the NEWEST FIRST (the first is the recommended one, the others are listed
# as older): each is the GitHub release it is read from and the name its files carry there
# (`<prefix><file name>`, listed in that release's SHA256SUMS.txt). A new round is a new entry at
# the front: the app reads these four values per round and nothing else names the model.
# r8.1 is not here: it is offered beside r7.1 (models.BESIDE, #293), its CT2 files are in its release
# for others to use, and this list goes with the faster-whisper engine in 0.5.0 (#272).
OWN = [
    {'key': 'whisper-turbo-zhtw-r7.1', 'name': 'whisper-turbo-zhtw r7.1',
     'tag': 'models-whisper-turbo-zhtw-r7.1', 'prefix': 'ct2-whisper-turbo-zhtw-r7.1-'},
    {'key': 'whisper-turbo-zhtw-r6', 'name': 'whisper-turbo-zhtw r6',
     'tag': 'models-whisper-turbo-zhtw-r6', 'prefix': 'ct2-whisper-turbo-zhtw-r6-'},
    {'key': 'whisper-turbo-zhtw-r4', 'name': 'whisper-turbo-zhtw r4',
     'tag': 'models-whisper-turbo-zhtw-r4', 'prefix': 'ct2-whisper-turbo-zhtw-r4-'},
]


def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


def blob_oid(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def entry(name, repo, pinned):
    revision = pinned.get(name) or json.loads(get(f'{HF}/api/models/{repo}'))['sha']
    tree = json.loads(get(f'{HF}/api/models/{repo}/tree/{revision}'))
    files = []
    for item in sorted(tree, key=lambda i: i['path']):
        if item['type'] != 'file' or item['path'] in SKIP:
            continue
        if 'lfs' in item:
            digest, size = item['lfs']['oid'], item['lfs']['size']
        else:
            data = get(f'{HF}/{repo}/resolve/{revision}/{item["path"]}')
            if blob_oid(data) != item['oid']:
                raise SystemExit(f'{repo}/{item["path"]}: git blob id differs from the tree')
            digest, size = hashlib.sha256(data).hexdigest(), len(data)
        files.append({'path': item['path'], 'size': size, 'sha256': digest})
    if not any(f['path'] == 'model.bin' for f in files):
        raise SystemExit(f'{repo}: no model.bin at {revision}')
    return {'key': name, 'repo': repo, 'revision': revision, 'files': files}


def build(update):
    pinned, own = {}, OWN                   # OWN above: the release our own model comes from
    if os.path.exists(OUT):
        with open(OUT, encoding='utf-8') as f:
            old = json.load(f)
        if not update:
            pinned = {m['key']: m['revision'] for m in old['models']}
    return {'own': own, 'models': [entry(name, repo, pinned) for name, repo in STOCK.items()]}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='exit 1 if the file differs')
    parser.add_argument('--update', action='store_true', help='move every model to the newest revision')
    args = parser.parse_args()
    text = json.dumps(build(args.update), indent=1, ensure_ascii=False) + '\n'
    if args.check:
        with open(OUT, encoding='utf-8') as f:
            same = f.read() == text
        print('up to date' if same else 'DIFFERENT')
        return 0 if same else 1
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write(text)
    print(f'wrote {OUT}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
