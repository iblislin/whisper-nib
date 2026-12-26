#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Put the language model of the list of candidates (#275) where the program looks for it.

    python tools/fetch_candidate_model.py                 # download it (50 MB) into src/whisperwriter/
    python tools/fetch_candidate_model.py --from FILE     # take a file that is on this computer
    python tools/fetch_candidate_model.py --out DIR       # another folder: the package builds

For a run from source and for the Windows build; the AppImage's build uses its own `fetch`. The address and the
SHA-256 are the lines CANDIDATE_MODEL_* of packaging/linux/pins.env. A file with other bytes is never put there.
Without the model the program orders the list by how common the words are. Prints the path. No package is needed.
"""
import argparse
import hashlib
import os
import re
import shutil
import sys
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PINS = os.path.join(REPO, 'packaging', 'linux', 'pins.env')
FOLDER = os.path.join(REPO, 'src', 'whisperwriter')


def pin(path=PINS):
    """(address, SHA-256)"""
    with open(path, encoding='utf-8') as f:
        pins = dict(re.findall(r'(?m)^(CANDIDATE_MODEL_\w+)=(\S+)$', f.read()))
    return pins['CANDIDATE_MODEL_URL'], pins['CANDIDATE_MODEL_SHA256']


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(folder, source=None, pinned=None, timeout=60):
    """The path of the verified file in `folder`. `source`: a local file in the place of the download. One that
    is there already and right is left alone. Raises ValueError for other bytes, OSError when it cannot be had."""
    url, want = pinned or pin()
    path = os.path.join(folder, url.rsplit('/', 1)[1])
    if os.path.exists(path) and sha256(path) == want:
        return path
    os.makedirs(folder, exist_ok=True)
    part = path + '.part'
    try:
        with (open(source, 'rb') if source else urllib.request.urlopen(url, timeout=timeout)) as f, \
                open(part, 'wb') as out:
            shutil.copyfileobj(f, out, 1 << 20)
        got = sha256(part)
        if got != want:
            raise ValueError(f'{source or url}: SHA-256 {got}, pinned {want}')
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--from', dest='source', help='a file on this computer')
    parser.add_argument('--out', default=FOLDER, help='the folder; default: beside the module that reads it')
    args = parser.parse_args(argv)
    try:
        print(fetch(args.out, args.source))
    except (OSError, ValueError) as error:
        sys.exit(f'ERROR: {error}')


if __name__ == '__main__':
    main()
