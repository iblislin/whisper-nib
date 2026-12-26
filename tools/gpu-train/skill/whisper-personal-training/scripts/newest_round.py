#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Find the newest released model round, and fetch its CTranslate2 files (whisper-personal-training, #68).

    newest_round.py show  --source SRC [--json]
    newest_round.py fetch --source SRC --out DIR [--kind hf|ct2] [--repo OWNER/NAME]

The skill never names a round. The list is `tools/gpu-train/rounds.json` of the release (newest
first: the first entry is the recommended model), and this script reads exactly that file from the
release's source (`--source`, the folder step 4 of SKILL.md cloned). A test holds its first entry
equal to the app's newest round (`models.NEWEST`), so the skill and the app agree on what "newest" is.

* `show` prints the first entry: the round (the part of the key after `whisper-turbo-zhtw-`,
  for example `r7.1`), its key, name, GitHub release tag, the prefix its CTranslate2 assets carry
  and the prefix of its Hugging Face assets (the same name with `hf-` for `ct2-`).
* `fetch` downloads one kind of that release's assets (`<prefix><file name>`) into `--out`, under
  the bare file names a model folder has, after checking every file's SHA-256 against the release's
  own SHA256SUMS.txt (the way the app's downloader does). `--kind hf` (the default) is the merged
  Hugging Face weights the personal LoRA trains on; `--kind ct2` is the CTranslate2 model it is
  compared with. A round that published no assets of that kind stops the run with a message
  (there is no other source of its weights: never fall back to another round or to the stock
  model). A file with no digest or a wrong one stops the run and leaves no partial file. Files are
  written with mode 600.

Standard library only: it runs before anything is installed.
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.request

CATALOGUE = os.path.join('tools', 'gpu-train', 'rounds.json')
KEY_PREFIX = 'whisper-turbo-zhtw-'
SUMS_FILE = 'SHA256SUMS.txt'
CT2_PREFIX = 'ct2-'
HF_PREFIX = 'hf-'
WEIGHTS = {'ct2': 'model.bin', 'hf': 'model.safetensors'}
DEFAULT_REPO = 'iblislin/whisper-nib'
API = 'https://api.github.com/repos/{repo}/releases/tags/{tag}'


class RoundError(Exception):
    pass


def newest(source):
    """The newest round of the release's source: {round, key, name, tag, prefix}."""
    path = os.path.join(source, CATALOGUE)
    try:
        with open(path, encoding='utf-8') as f:
            rounds = json.load(f)['rounds']
    except (OSError, ValueError, KeyError) as exc:
        raise RoundError(f'cannot read the model list {path}: {exc}')
    if not rounds:
        raise RoundError(f'{path} lists no round of our own')
    first = rounds[0]
    for field in ('key', 'name', 'tag', 'prefix'):
        if not isinstance(first.get(field), str) or not first[field]:
            raise RoundError(f'{path}: the first round has no {field}')
    key = first['key']
    label = key[len(KEY_PREFIX):] if key.startswith(KEY_PREFIX) else key
    return {'round': label, 'key': key, 'name': first['name'], 'tag': first['tag'],
            'prefix': first['prefix'], 'hf_prefix': hf_prefix(first['prefix'])}


def hf_prefix(ct2_prefix):
    """The prefix of a round's Hugging Face assets: its CTranslate2 prefix with `hf-` for `ct2-`
    (`ct2-whisper-turbo-zhtw-r7.1-` -> `hf-whisper-turbo-zhtw-r7.1-`), the way the release names them."""
    if not ct2_prefix.startswith(CT2_PREFIX):
        raise RoundError(f'asset prefix {ct2_prefix!r} does not start with {CT2_PREFIX!r}')
    return HF_PREFIX + ct2_prefix[len(CT2_PREFIX):]


def parse_sums(text):
    """{file name: sha256} of a SHA256SUMS.txt ('<digest>  <name>' per line)."""
    sums = {}
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            sums[parts[1].strip().lstrip('*')] = parts[0].lower()
    return sums


def _get(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'whisper-personal-training'})
    return urllib.request.urlopen(request, timeout=60)


def _download(opener, url, dest, expect):
    """Stream url to dest (mode 600) through a temp file; the digest must be `expect`."""
    part = dest + '.part'
    digest = hashlib.sha256()
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out, opener(url) as resp:
            for block in iter(lambda: resp.read(1 << 20), b''):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != expect:
            raise RoundError(f'{os.path.basename(dest)}: SHA-256 does not match the release')
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            os.unlink(part)


def fetch(info, out_dir, kind='hf', repo=DEFAULT_REPO, opener=_get):
    """Download and verify the round's files of one kind ('hf' or 'ct2'); returns the names written."""
    if kind not in WEIGHTS:
        raise RoundError(f'unknown kind {kind!r}')
    with opener(API.format(repo=repo, tag=info['tag'])) as resp:
        release = json.load(resp)
    assets = {a['name']: a['browser_download_url'] for a in release.get('assets', [])
              if isinstance(a, dict) and 'name' in a and 'browser_download_url' in a}
    if SUMS_FILE not in assets:
        raise RoundError(f'release {info["tag"]} has no {SUMS_FILE}')
    with opener(assets[SUMS_FILE]) as resp:
        sums = parse_sums(resp.read().decode('utf-8'))
    prefix = info['hf_prefix'] if kind == 'hf' else info['prefix']
    wanted = sorted(n for n in assets if n.startswith(prefix) and n != prefix)
    if prefix + WEIGHTS[kind] not in wanted:
        raise RoundError(f'round {info["round"]} publishes no {kind} weights ({prefix}{WEIGHTS[kind]} is '
                         f'not an asset of release {info["tag"]}); stop: there is no other source for '
                         'this round, and the skill does not fall back to another model')
    missing = [n for n in wanted if n not in sums]
    if missing:
        raise RoundError(f'no digest in {SUMS_FILE} for: {", ".join(missing)}')
    os.makedirs(out_dir, mode=0o700, exist_ok=True)
    written = []
    for name in wanted:
        bare = name[len(prefix):]
        _download(opener, assets[name], os.path.join(out_dir, bare), sums[name])
        written.append(bare)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('show')
    p.add_argument('--source', required=True, help="the release's source folder (step 4 of SKILL.md)")
    p.add_argument('--json', action='store_true')
    p = sub.add_parser('fetch')
    p.add_argument('--source', required=True)
    p.add_argument('--out', required=True, help='the folder that receives the CTranslate2 files')
    p.add_argument('--kind', choices=sorted(WEIGHTS), default='hf')
    p.add_argument('--repo', default=DEFAULT_REPO)
    args = ap.parse_args(argv)
    try:
        info = newest(args.source)
        if args.cmd == 'show':
            if args.json:
                print(json.dumps(info))
            else:
                for field in ('round', 'key', 'name', 'tag', 'prefix', 'hf_prefix'):
                    print(f'{field}: {info[field]}')
            return 0
        names = fetch(info, args.out, args.kind, args.repo)
    except RoundError as exc:
        print(f'newest_round: {exc}', file=sys.stderr)
        return 2
    print(f'fetch: {len(names)} {args.kind} files of {info["round"]} verified: {", ".join(names)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
