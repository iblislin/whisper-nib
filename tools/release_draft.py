#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
All platforms of a version appear together (#561). The files of a tag wait in a draft release; the last of
windows-msi.yml, linux-appimage.yml and server.yml that has its files there makes the page public.

    attach PART FILES [--notes FILE]   the publishing job of each workflow: its files, then its sums, into the draft
    finish                             the step after it: public when every part is complete, else say what is missing
    publish [--without PART,PART]      by hand (release-page.yml): the same, but a missing part has to be named

Environment: TAG, COMMIT (what the files were built from), GITHUB_REPOSITORY, GH_TOKEN. TESTED, for `attach`:
`sha256  name` lines of the files that the tests ran on; a file that differs from them, or is missing there,
stops it.

The rules (docs/server-release.md has the procedure):
  - PARTS is the one list of what a release holds. tests/test_release_draft.py compares it with the workflows.
  - A sums file goes up last and comes down first: while it is on the page, its part is whole.
  - A sums file names the commit. A part of another commit does not count, and nothing is uploaded or
    published unless the tag points to COMMIT.
  - A file on a public page is never replaced.
  - A text that a person edited is never replaced, and publishing changes neither text nor title.

Standard library and `gh` only.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

LOOKS = 3                   # how often the page is looked at before "it is not there" is believed
UPLOADS = 4                 # files at the same time: one after the other, 2.3 GB need about 16 minutes
WAIT_S = 10                 # between two looks: GitHub's lists may lag, and a digest may still be computed
TAG = re.compile(r'(win-)?v(\d+\.\d+\.\d+(?:-rc\.\d+)?)')
COMMIT_LINE = re.compile(r'^# commit ([0-9a-f]{40})$', re.M)
PLACEHOLDER = '這一頁還沒有說明。Windows 的流程會把說明寫上來。\n'


class Part(NamedTuple):
    sums: str               # its checksum file
    files: tuple            # every file it always has
    optional: tuple = ()    # a file that it may have
    untested: tuple = ()    # made by the publishing job itself, so TESTED cannot name it


PARTS = {
    'windows': Part('SHA256SUMS.txt',
                    ('WhisperNib-{v}-q8_0.msi', 'WhisperNib-{v}-app.msi', 'WhisperNib-{v}-portable.zip',
                     'WhisperNib-{v}-q8_0-portable.zip', 'whisper-nib-{v}-src.zip'),
                    untested=('whisper-nib-{v}-src.zip',)),
    'linux': Part('SHA256SUMS-linux.txt', ('WhisperNib-{v}-x86_64.AppImage',)),
    # the Helm chart only when the repository variable PUBLISH_HELM_CHART is `true`
    'server': Part('SHA256SUMS-server.txt',
                   ('whisper-server-compose-{v}.tar.gz', 'whisper-server-gateway-{v}.spdx.json',
                    'whisper-server-accounts-{v}.spdx.json', 'whisper-server-{v}-cuda.spdx.json'),
                   optional=('whisper-server-{v}.tgz',)),
}


class Red(Exception):
    """The job fails; the text says why and what to do."""


class ApiError(Red):
    """GitHub did not do what it was asked."""


class NotFound(ApiError):
    pass


def version_of(tag):
    found = TAG.fullmatch(tag)
    if not found:
        raise Red(f'{tag!r} is not a release tag')
    return found.group(2)


def title_of(tag):
    return f'WhisperNib {version_of(tag)}'


def parts_of(tag):
    """{part: Part with the real names}. A win-v tag, the old name, never had an AppImage."""
    version = version_of(tag)
    return {name: Part(part.sums, *(tuple(f.format(v=version) for f in names) for names in part[1:]))
            for name, part in PARTS.items() if not (name == 'linux' and tag.startswith('win-'))}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def parse_sums(text):
    """{file name: sha256}. A line that is neither a comment nor `sha256  name` is an error."""
    sums = {}
    for line in filter(None, map(str.strip, text.splitlines())):
        if line.startswith('#'):
            continue
        found = re.fullmatch(r'([0-9a-fA-F]{64})\s+\*?(\S.*)', line)
        if not found:
            raise Red(f'not a line of a checksum file: {line[:100]!r}')
        name = os.path.basename(found.group(2))
        if name in sums:
            raise Red(f'{name} is twice in a checksum file')
        sums[name] = found.group(1).lower()
    return sums


# --- the text of the page -------------------------------------------------------------------

def _digest_of_text(text):
    """A browser sends CRLF, and may drop spaces at the end: neither is an edit."""
    lines = [line.rstrip() for line in text.strip().split('\n')]
    return hashlib.sha256('\n'.join(lines).encode('utf-8')).hexdigest()


MARK = re.compile(r'<!-- release_draft\.py wrote this (placeholder|text) ([0-9a-f]{64}) -->\s*\Z')


def stamp(text, kind='text'):
    """`text` with an invisible last line by which `text_state` knows it again."""
    return f'{text.rstrip()}\n\n<!-- release_draft.py wrote this {kind} {_digest_of_text(text)} -->\n'


def text_state(body):
    """'empty', 'placeholder', 'text' (ours, as it was written) or 'edited' (a person's: hands off)."""
    if not (body or '').strip():
        return 'empty'
    mark = MARK.search(body)
    if mark and _digest_of_text(body[:mark.start()]) == mark.group(2):
        return mark.group(1)
    if _digest_of_text(body) == _digest_of_text(PLACEHOLDER):       # its last line got lost
        return 'placeholder'
    return 'edited'


# --- GitHub ---------------------------------------------------------------------------------

class GitHub:
    """The calls that this tool makes, all through `gh`."""

    def __init__(self, repo, runner=subprocess.run, sleep=time.sleep):
        self.repo, self.runner, self.sleep = repo, runner, sleep

    def _gh(self, *args, body=None, tries=3):
        data = None if body is None else json.dumps(body).encode('utf-8')
        for left in reversed(range(tries)):
            r = self.runner(['gh', *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            if r.returncode == 0:
                return r.stdout
            why = r.stderr.decode('utf-8', 'replace').strip()[:300]
            if 'HTTP 404' in why:
                raise NotFound(f'gh {" ".join(args[:4])}: {why}')
            if left:
                self.sleep(WAIT_S)
        raise ApiError(f'gh {" ".join(args[:4])}: {why}')

    def _api(self, path, *args, **more):
        out = self._gh('api', f'repos/{self.repo}/{path}', *args, **more)
        try:
            return json.loads(out) if out.strip() else None
        except ValueError as e:
            raise ApiError(f'{path}: {e}') from e

    def _list(self, path):
        found, page = [], 1
        while True:
            some = self._api(f'{path}?per_page=100&page={page}')
            if not isinstance(some, list):
                raise ApiError(f'{path}: no list in the answer')
            found += some
            if len(some) < 100:
                return found
            page += 1

    def tag_commit(self, tag):
        """The commit that the tag points to now, or None."""
        try:
            target = self._api(f'git/ref/tags/{tag}')['object']
            while target['type'] == 'tag':
                target = self._api(f'git/tags/{target["sha"]}')['object']
        except NotFound:
            return None
        return target['sha']

    def of_tag(self, tag):
        """The releases of the tag: a public one first, then the drafts, the oldest first. GitHub finds a
        draft only in the list, and lists it only for a token that may write."""
        return sorted((r for r in self._list('releases') if r['tag_name'] == tag), key=lambda r: (r['draft'], r['id']))

    def without_tag(self, tag):
        """Our drafts of this version that lost their tag, known by the title (see `edit`)."""
        return [r for r in self._list('releases') if r['draft'] and r['tag_name'].startswith('untagged-')
                and r['name'] == title_of(tag)]

    def release(self, number):
        return self._api(f'releases/{number}')

    def public(self, tag):
        try:
            return self._api(f'releases/tags/{tag}')
        except NotFound:
            return None

    def create(self, tag, body):
        # one try: a second one after a lost answer would make a second draft
        return self._api('releases', '-X', 'POST', '--input', '-', tries=1, body={
            'tag_name': tag, 'name': title_of(tag), 'body': body, 'draft': True,
            'prerelease': True})

    def edit(self, number, tag, **fields):
        """Always with the tag's name: GitHub takes it from a draft that is edited without it, and the draft is
        `untagged-...` from then on (seen on GitHub, 2026-12-30; its documentation does not say it)."""
        return self._api(f'releases/{number}', '-X', 'PATCH', '--input', '-', body={'tag_name': tag, **fields})

    def delete(self, what):
        """`releases/<id>` or `releases/assets/<id>`."""
        try:
            self._api(what, '-X', 'DELETE')
        except NotFound:
            pass

    def assets(self, number):
        """{name: asset}, once GitHub has the digest of every file that is there."""
        for left in reversed(range(LOOKS * 2)):
            assets = {a['name']: a for a in self._list(f'releases/{number}/assets')}
            if not left or all(a.get('digest') for a in assets.values() if a['state'] == 'uploaded'):
                return assets
            self.sleep(WAIT_S)

    def content(self, asset):
        return self._gh('api', f'repos/{self.repo}/releases/assets/{asset["id"]}',
                        '-H', 'Accept: application/octet-stream')

    def upload(self, release, path):
        """To this release by its number. `gh release upload` takes a tag, and with two drafts of the tag it may
        take the one that another job is about to delete (tests: Races)."""
        url = release['upload_url'].partition('{')[0]
        self._gh('api', f'{url}?name={os.path.basename(path)}', '-X', 'POST', '--input', path,
                 '-H', 'Content-Type: application/octet-stream', tries=1)


def is_there(asset, digest):
    return bool(asset) and asset['state'] == 'uploaded' and asset.get('digest') == f'sha256:{digest}'


def check_tag(gh, tag, commit):
    """Publishing a draft whose tag is gone would make GitHub create the tag, on main."""
    now = gh.tag_commit(tag)
    if now is None:
        raise Red(f'the tag {tag} is gone. Nothing was published')
    if now != commit:
        raise Red(f'the tag {tag} points to {now}, but this run is of {commit}. Nothing was published')


def find_page(gh, tag):
    """The page of the tag: the public one, else its one draft, else None."""
    for left in reversed(range(LOOKS)):
        found = gh.of_tag(tag)
        if not found and (lost := gh.without_tag(tag)):
            raise Red(f'the draft {lost[0]["html_url"]} has the title of {tag} and has lost its tag: it was edited '
                      f'without it. Give it back, then run this job again: gh api -X PATCH '
                      f'repos/{gh.repo}/releases/{lost[0]["id"]} -f tag_name={tag}')
        if len(found) < 2 or not found[0]['draft']:
            return found[0] if found else None
        if left:
            gh.sleep(WAIT_S)                # another job may be about to delete its own, see make_page
    raise two_drafts(tag, found)


def two_drafts(tag, found):
    return Red(f'{tag} has {len(found)} drafts: {", ".join(r["html_url"] for r in found)}. '
               'Delete all but one, then run this job again')


def make_page(gh, tag, body):
    """The page of the tag, made as a draft when there is none. Two that make one at the same time both end
    with the older; the other deletes the empty one that it made."""
    page = find_page(gh, tag)
    if page:
        return page
    try:
        mine = page = gh.create(tag, body)
    except ApiError:
        page = find_page(gh, tag)           # made by another workflow, or made here and the answer was lost
        if not page:
            raise
        return page
    gone = set()
    for left in reversed(range(LOOKS)):
        others = [r for r in gh.of_tag(tag) if r['id'] not in gone | {page['id']}]
        if not others:
            return page
        first = others[0]
        if page is mine and (not first['draft'] or first['id'] < mine['id']):
            if gh.assets(mine['id']):
                raise two_drafts(tag, [first, mine])
            gh.delete(f'releases/{mine["id"]}')
            gone.add(mine['id'])
            page = first
        elif left:
            gh.sleep(WAIT_S)                # the other one is about to delete its own
    if len(others) == 1 and page is first:
        return page
    raise two_drafts(tag, [page, *others])


# --- attach ---------------------------------------------------------------------------------

def local_files(part, files, tested):
    """({name: path}, {name: sha256}) of the files to upload, without the sums file. Red when they are not
    exactly those of the list, or not those that were tested."""
    paths = {os.path.basename(f): f for f in files}
    if len(paths) != len(files):
        raise Red('a file is named twice')
    listed = paths.pop(part.sums, None)
    missing = [n for n in part.files if n not in paths]
    unknown = [n for n in paths if n not in part.files + part.optional]
    if missing or unknown:
        raise Red(f'the files are not those of the list in tools/release_draft.py. Missing: {missing}, unknown: {unknown}')
    digests = {name: sha256(path) for name, path in sorted(paths.items())}
    if listed:
        with open(listed, encoding='utf-8') as f:
            sums = parse_sums(f.read())
        if set(sums) - set(paths):
            raise Red(f'{part.sums} names files that are not here: {sorted(set(sums) - set(paths))}')
        compare(digests, sums, part.sums)
    if tested is not None:
        sums = parse_sums(tested)
        without = [n for n in paths if n not in sums and n not in part.untested]
        if without:
            raise Red(f'no test names these files: {without}')
        compare(digests, sums, 'the list of the tested files')
    return paths, digests


def compare(digests, sums, source):
    wrong = [n for n, digest in digests.items() if sums.get(n, digest) != digest]
    if wrong:
        raise Red(f'{source} has another SHA-256 for {wrong}')


def upload(gh, page, paths, digests):
    """Upload the files and compare what GitHub has with what is here. A broken upload may leave an empty
    file under the name, which GitHub says to delete."""
    todo = dict(paths)
    for left in reversed(range(3)):
        error = 'GitHub has other bytes'
        with ThreadPoolExecutor(UPLOADS) as pool:
            for job in [pool.submit(gh.upload, page, path) for path in todo.values()]:
                try:
                    job.result()
                except ApiError as e:
                    error = str(e)
        there = gh.assets(page['id'])
        todo = {n: p for n, p in todo.items() if not is_there(there.get(n), digests[n])}
        if not todo:
            return
        for name in todo:
            if name in there:
                gh.delete(f'releases/assets/{there[name]["id"]}')
        if left:
            gh.sleep(WAIT_S)
    raise Red(f'not uploaded: {sorted(todo)}: {error}. Run this job again')


def write_text(gh, page, tag, notes):
    body = gh.release(page['id'])['body']
    state = text_state(body)
    if state == 'edited':
        print('The text of the page was edited by hand. It stays.')
    elif body != stamp(notes):
        gh.edit(page['id'], tag, body=stamp(notes))
        print('The text of the page is written.')


def attach(gh, name, tag, commit, files, notes=None, tested=None):
    parts = parts_of(tag)
    if name not in parts:
        raise Red(f'{tag} has no part {name!r}: {sorted(parts)}')
    part = parts[name]
    paths, digests = local_files(part, files, tested)
    with tempfile.TemporaryDirectory() as tmp:
        sums = os.path.join(tmp, part.sums)
        with open(sums, 'w', encoding='utf-8', newline='\n') as f:
            f.write(f'# commit {commit}\n' + ''.join(f'{d}  {n}\n' for n, d in digests.items()))
        digests = {**digests, part.sums: sha256(sums)}

        check_tag(gh, tag, commit)
        page = make_page(gh, tag, stamp(notes) if notes else stamp(PLACEHOLDER, 'placeholder'))
        there = gh.assets(page['id'])
        todo = {n: p for n, p in paths.items() if not is_there(there.get(n), digests[n])}
        stale = [n for n in part.files + part.optional if n in there and not is_there(there[n], digests.get(n))]
        # the sums first: without them nobody takes this part for complete while its files change
        if part.sums in there and (todo or stale or not is_there(there[part.sums], digests[part.sums])):
            stale.insert(0, part.sums)
        if stale:
            whole = [n for n in stale if there[n]['state'] == 'uploaded']
            if whole and not gh.release(page['id'])['draft']:
                raise Red(f'the page is public and has other files: {whole}. A public file is never replaced. '
                          'Make a new version')
            for n in stale:
                gh.delete(f'releases/assets/{there[n]["id"]}')
        if todo:
            upload(gh, page, todo, digests)
        if notes:
            write_text(gh, page, tag, notes)
        check_tag(gh, tag, commit)
        if part.sums in stale or part.sums not in there:
            upload(gh, page, {part.sums: sums}, digests)
    print(f'{name}: {len(digests)} files are on the page: {page["html_url"]}')


# --- finish, publish ------------------------------------------------------------------------

def look(gh, page, parts, commit):
    """({part: why it is not complete yet}, {part: what is wrong with it}, [files that nobody knows])."""
    there = gh.assets(page['id'])
    waits, wrong = {}, {}
    for name, part in parts.items():
        sums = there.get(part.sums)
        if not sums or sums['state'] != 'uploaded':
            waits[name] = f'{part.sums} is not there'
            continue
        try:
            content = gh.content(sums)
        except NotFound:
            waits[name] = f'{part.sums} was just taken away'
            continue
        text = content.decode('utf-8', 'replace')
        built = COMMIT_LINE.findall(text)
        if built != [commit]:
            waits[name] = f'its files are of commit {", ".join(built) or "(none named)"}'
            continue
        bad = []
        try:
            listed = parse_sums(text)
        except Red as e:
            bad.append(str(e))
            listed = {}
        if not is_there(sums, hashlib.sha256(content).hexdigest()):
            bad.append(f'GitHub gives another digest for {part.sums}')
        known = part.files + part.optional
        bad += [f'{part.sums} does not name {n}' for n in part.files if n not in listed]
        bad += [f'{part.sums} names {n}, which the list does not have' for n in listed if n not in known]
        bad += [f'{n} is on the page and not in {part.sums}' for n in part.optional if n in there and n not in listed]
        bad += [f'{n} is not on the page' if n not in there else f'{n} is not the file that {part.sums} names'
                for n in listed if n in known and not is_there(there.get(n), listed[n])]
        if bad:
            wrong[name] = '; '.join(bad)
    known = {n for part in parts.values() for n in (part.sums, *part.files, *part.optional)}
    return waits, wrong, sorted(set(there) - known)


def look_until_complete(gh, page, parts, commit, without=()):
    for left in reversed(range(LOOKS)):
        waits, wrong, strange = look(gh, page, parts, commit)
        if not strange and not (set(waits) | set(wrong)) - set(without) or not left:
            return waits, wrong, strange
        gh.sleep(WAIT_S)


def finish(gh, tag, commit, by_hand=False, without=()):
    """Make the page public if it is complete. True when it is public at the end."""
    parts = parts_of(tag)
    unknown = [p for p in without if p not in parts]
    if unknown or set(without) >= set(parts):
        raise Red(f'--without takes some of {sorted(parts)}, not {sorted(without)}')
    check_tag(gh, tag, commit)
    page = find_page(gh, tag)
    if not page:
        raise Red(f'{tag} has no page yet')
    if not page['draft']:
        tell(f'The page is public already: {page["html_url"]}')
        return True

    waits, wrong, strange = look_until_complete(gh, page, parts, commit, without)
    if strange:
        raise Red(f'the draft has files that no part knows: {strange}. Delete them, then run this job again. '
                  f'{page["html_url"]}')
    broken = {p: why for p, why in wrong.items() if p not in without}
    if broken:
        raise Red(f'the draft is not right. {lines(broken)}. Run the publishing job of that workflow again. '
                  f'{page["html_url"]}')
    missing = {p: why for p, why in waits.items() if p not in without}
    if missing and not by_hand:
        tell(f'The page of {tag} is a draft and waits. {lines(missing)}.')
        return False
    if missing:
        raise Red(f'not complete. {lines(missing)}. To publish without a platform, name it')
    complete = [p for p in without if p not in waits and p not in wrong]
    if complete:
        raise Red(f'{complete} is complete. Publish it with the others')
    page = gh.release(page['id'])
    if text_state(page['body']) in ('empty', 'placeholder'):
        raise Red(f'the page has no text yet. Write it first: {page["html_url"]}')

    there = gh.assets(page['id']) if without else {}
    for name in without:                    # what a broken upload left there has no sums
        part = parts[name]
        for n in (part.sums, *part.files, *part.optional):
            if n in there:
                gh.delete(f'releases/assets/{there[n]["id"]}')
        if any(n in page['body'] for n in part.files):
            tell(f'::warning::The text of the page still names files of {name}, which is missing. Edit it.')
    check_tag(gh, tag, commit)
    gh.edit(page['id'], tag, draft=False)
    for left in reversed(range(LOOKS)):
        public = gh.public(tag)
        if public and public['id'] == page['id']:
            break
        if not left:
            raise Red(f'GitHub does not show the page of {tag} to everybody. Look at {page["html_url"]}')
        gh.sleep(WAIT_S)
    tell(f'The page is public{", without " + ", ".join(without) if without else ""}: {public["html_url"]}')
    return True


def lines(found):
    return '. '.join(f'{name}: {why}' for name, why in found.items())


def tell(text):
    """Also into the summary of the run, where a person looks first."""
    print(text, flush=True)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(text.replace('::warning::', '') + '\n\n')


def main(argv=None, gh=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    p = commands.add_parser('attach')
    p.add_argument('part', choices=sorted(PARTS))
    p.add_argument('files', nargs='+')
    p.add_argument('--notes', help='the text of the page')
    commands.add_parser('finish')
    p = commands.add_parser('publish')
    p.add_argument('--without', default='', help='the parts that are missing, with commas between them')
    args = parser.parse_args(argv)
    env = os.environ
    gh = gh or GitHub(env.get('GITHUB_REPOSITORY', ''))
    try:
        tag, commit = env['TAG'], env['COMMIT']
        if not re.fullmatch('[0-9a-f]{40}', commit):
            raise Red(f'COMMIT is {commit!r}, not a commit')
        if args.command == 'attach':
            notes = None
            if args.notes:
                with open(args.notes, encoding='utf-8') as f:
                    notes = f.read()
            attach(gh, args.part, tag, commit, args.files, notes, env.get('TESTED'))
            return 0
        without = [p for p in re.split(r'[,\s]+', getattr(args, 'without', '')) if p]
        public = finish(gh, tag, commit, args.command == 'publish', without)
        if env.get('GITHUB_OUTPUT'):
            with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
                f.write(f'public={"true" if public else "false"}\n')
        return 0
    except Red as e:
        tell(f'::error::{e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
