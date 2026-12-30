# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A stand-in for `gh` over a repository with tags, releases, drafts and files (#561). It answers the calls of
tools/release_draft.py as GitHub's documentation describes them:

  - `releases/tags/<tag>` knows public releases only; the list has the drafts too;
  - nothing stops a second draft of one tag;
  - publishing a release whose tag is gone makes the tag, on main;
  - a second file of the same name is refused; a broken upload leaves an empty file in the state `starter`.

In a test: `GitHub('o/r', runner=fake.run)`. As a program (`python fake_github_releases.py STATE.json ...gh's
arguments`) it keeps its state in a file, for the workflows' own scripts."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time

MAIN = 'f' * 40


class FakeGitHub:
    def __init__(self, state=None):
        self.state = state or {'tags': {}, 'releases': [], 'next': 100, 'calls': []}
        self.break_upload = {}      # file name -> how many of its uploads break
        self.before = lambda call: None
        self.lock = threading.RLock()       # files go up several at a time

    # --- what a test looks at

    def public(self):
        """What GitHub tells somebody without a login."""
        return [self.shown(r) for r in self.state['releases'] if not r['draft']]

    def names(self, release=0):
        return sorted(a['name'] for a in self.state['releases'][release]['assets'])

    @staticmethod
    def shown(release):
        return {**release, 'assets': [{k: v for k, v in a.items() if k != 'content'} for a in release['assets']]}

    # --- gh

    def run(self, argv, input=None, **_):
        call = ' '.join(argv[1:])
        self.before(call)
        self.state['calls'].append(call)
        with self.lock:
            code, out = self.answer(argv[1:], input)
        if code == 200:
            return subprocess.CompletedProcess(argv, 0, out, b'')
        return subprocess.CompletedProcess(argv, 1, b'', f'gh: {out} (HTTP {code})'.encode())

    def answer(self, args, data):
        assert args[0] == 'api', args
        if found := re.fullmatch(r'https://uploads\.example\.org/(\d+)/assets\?name=(.+)', args[1]):
            path = args[args.index('--input') + 1]
            assert os.path.basename(path) == found.group(2)
            release = next((r for r in self.state['releases'] if r['id'] == int(found.group(1))), None)
            return self.put(release, path) if release else (404, 'Not Found')
        path = args[1].split('/', 3)[3]
        method = args[args.index('-X') + 1] if '-X' in args else 'GET'
        code, answer = self.api(method, path, json.loads(data) if data else None, args)
        if code != 200 or isinstance(answer, bytes):
            return code, answer
        return 200, b'' if answer is None else json.dumps(answer).encode()

    def number(self):
        self.state['next'] += 1
        return self.state['next']

    def api(self, method, path, body, args):
        releases = self.state['releases']
        path, _, query = path.partition('?')
        if method == 'GET' and path == 'releases':
            page = int(re.search(r'\bpage=(\d+)', query).group(1))
            return 200, [self.shown(r) for r in releases][(page - 1) * 100:page * 100]
        if method == 'POST' and path == 'releases':
            number = self.number()
            releases.append({'target_commitish': 'main', **body, 'id': number, 'assets': [],
                             'html_url': f'https://example.org/releases/{number}',
                             'upload_url': f'https://uploads.example.org/{number}/assets{{?name,label}}'})
            return 200, self.shown(releases[-1])
        if found := re.fullmatch(r'git/ref/tags/(.+)', path):
            target = self.state['tags'].get(found.group(1))
            return (200, {'object': {'type': 'tag', 'sha': 'a' + target[1:]}}) if target else (404, 'Not Found')
        if found := re.fullmatch(r'git/tags/a(.{39})', path):
            commit = next(c for c in self.state['tags'].values() if c[1:] == found.group(1))
            return 200, {'object': {'type': 'commit', 'sha': commit}}
        if found := re.fullmatch(r'releases/tags/(.+)', path):
            for r in releases:
                if r['tag_name'] == found.group(1) and not r['draft']:
                    return 200, self.shown(r)
            return 404, 'Not Found'
        if found := re.fullmatch(r'releases/assets/(\d+)', path):
            for r in releases:
                for a in r['assets']:
                    if a['id'] == int(found.group(1)):
                        if method == 'DELETE':
                            r['assets'].remove(a)
                            return 200, None
                        assert 'Accept: application/octet-stream' in args
                        return 200, base64.b64decode(a['content'])
            return 404, 'Not Found'
        if found := re.fullmatch(r'releases/(\d+)(/assets)?', path):
            for r in releases:
                if r['id'] != int(found.group(1)):
                    continue
                if found.group(2):
                    return 200, self.shown(r)['assets']
                if method == 'DELETE':
                    releases.remove(r)
                    return 200, None
                if method == 'PATCH':
                    # GitHub (tried 2026-12-30): a draft that is edited without its tag's name loses it
                    if r['draft'] and 'tag_name' not in body:
                        r['tag_name'] = f"untagged-{r['id']}"
                    r.update(body)
                    if not r['draft']:
                        self.state['tags'].setdefault(r['tag_name'], MAIN)
                return 200, self.shown(r)
            return 404, 'Not Found'
        raise AssertionError(f'{method} {path}')

    def put(self, release, path):
        """A file into a release."""
        name = os.path.basename(path)
        if any(a['name'] == name for a in release['assets']):
            return 422, f'{name} already_exists'
        with open(path, 'rb') as f:
            content = f.read()
        broken = self.break_upload.get(name, 0)
        self.break_upload[name] = max(0, broken - 1)
        if broken:
            content = b''
        release['assets'].append({
            'id': self.number(), 'name': name, 'state': 'starter' if broken else 'uploaded', 'size': len(content),
            'digest': None if broken else 'sha256:' + hashlib.sha256(content).hexdigest(),
            'content': base64.b64encode(content).decode()})
        return (502, 'Bad Gateway') if broken else (200, b'')


def main():
    path, args = sys.argv[1], sys.argv[2:]
    data = sys.stdin.buffer.read() if '-' in args else None
    while True:                             # one at a time: files go up several at a time
        try:
            os.mkdir(path + '.lock')
            break
        except FileExistsError:
            time.sleep(0.01)
    try:
        with open(path, encoding='utf-8') as f:
            fake = FakeGitHub(json.load(f))
        done = fake.run(['gh', *args], data)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(fake.state, f)
    finally:
        os.rmdir(path + '.lock')
    sys.stdout.buffer.write(done.stdout)
    sys.stderr.buffer.write(done.stderr)
    sys.exit(done.returncode)


if __name__ == '__main__':
    main()
