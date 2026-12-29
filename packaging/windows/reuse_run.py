#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A tag publishes the files of a green run by hand instead of building them again (#539,
.github/workflows/windows-msi.yml). Standard library and `gh` only.

    manifest OUT       the last job of a run by hand: version, commit, run, attempt, and the SHA-256 of each
                       file that a tag publishes ($HANDOFF, what the tests of that run checked)
    find               the job `reuse` of a tag: the run whose files can be taken, or why there is none
    decide             the job `publish-gate`: may this tag publish, and which files ($NEEDS)
    fetch              the job `release`: the files of that run ($REUSE), each checked
    check-release      after the upload: the release page has these bytes ($HANDOFF)
    add-note NOTES     the release page names the run

What `find` and `fetch` answer:
  - no such run, no manifest, something expired, an error of GitHub's API: the tag builds everything;
  - a file that is there and has another digest, or a manifest that does not fit its run: red, and nothing is
    built or published.
Only a run by hand on `main` counts, of this workflow file, of the tag's commit, green in its last attempt, and
not older than the newest final release (its upgrade test began at the release before that one).
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ci  # noqa: E402

WORKFLOW = 'windows-msi.yml'
MANIFEST = 'manifest.json'
MANIFEST_ARTIFACT = 'windows-manifest-{number}'
# the artifacts with what a tag publishes, and where their files belong (as the job `release` downloads them)
ARTIFACTS = {'windows-app-msi-{number}': 'out', 'windows-full-msi-{number}': '.',
             'windows-portable-zips-{number}': 'out'}
STILL_THERE = datetime.timedelta(hours=2)       # an artifact that expires sooner may be gone at the download
FINAL_TAG = re.compile(r'(?:win-)?v\d+\.\d+\.\d+')
ALWAYS = ('milestone-gate', 'version', 'reuse')      # what a tag runs in both cases


class ApiError(Exception):
    """GitHub did not answer, or not with what was asked for."""


class BuildEverything(Exception):
    """There is nothing to take; the text says why."""


class Api:
    """`gh api` on this repository."""

    def __init__(self, repo, runner=subprocess.run, sleep=time.sleep):
        self.repo, self.runner, self.sleep = repo, runner, sleep

    def _run(self, path, stdout, tries=3):
        for left in reversed(range(tries)):
            r = self.runner(['gh', 'api', f'repos/{self.repo}/{path}'], stdout=stdout, stderr=subprocess.PIPE)
            if r.returncode == 0:
                return r
            if left:
                self.sleep(5)
                if hasattr(stdout, 'truncate'):
                    stdout.seek(0)
                    stdout.truncate()
        raise ApiError(f'{path}: {r.stderr.decode("utf-8", "replace").strip()[:200]}')

    def json(self, path):
        try:
            return json.loads(self._run(path, subprocess.PIPE).stdout)
        except ValueError as e:
            raise ApiError(f'{path}: {e}') from e

    def download(self, path, target):
        with open(target, 'wb') as f:
            self._run(path, f)


def when(text):
    return datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))


def items(answer, key):
    found = answer.get(key) if isinstance(answer, dict) and key else answer
    if not isinstance(found, list):
        raise ApiError(f'no list {key or "of releases"} in the answer')
    return found


def published_files(version):
    """What a tag publishes and a run by hand has made: not the source zip and the sums."""
    return sorted(p for p in ci.release_assets(version, False) if not p.endswith('-src.zip'))


def newest_final(releases):
    """The time of the newest final release. A release is made as a pre-release and becomes a final one
    later, so its last change counts too; a change of its text only makes a tag build again."""
    times = [when(t) for r in releases
             if not r.get('draft') and not r.get('prerelease') and FINAL_TAG.fullmatch(r.get('tag_name') or '')
             for t in (r.get('published_at'), r.get('updated_at')) if t]
    return max(times, default=None)


def misfit(run, commit, repo_id, final):
    """Why the files of `run` are not taken, or None."""
    ours = [str((run.get(k) or {}).get('id')) for k in ('repository', 'head_repository')]
    for name, found, wanted in (
            ('the repository', ours, [str(repo_id)] * 2),
            ('the workflow file', run.get('path'), f'.github/workflows/{WORKFLOW}'),
            ('the event', run.get('event'), 'workflow_dispatch'),
            ('the branch', run.get('head_branch'), 'main'),
            ('the commit', run.get('head_sha'), commit),
            ('the status', run.get('status'), 'completed'),
            ('the conclusion', run.get('conclusion'), 'success')):
        if found != wanted:
            return f'{name} is {found}, not {wanted}'
    if final and when(run['created_at']) < final:
        return 'it is older than the newest final release'
    return None


def usable(artifacts, name, now):
    """The one artifact of this name; BuildEverything when it is missing or expires."""
    found = [a for a in artifacts if a.get('name') == name]
    if not found:
        raise BuildEverything(f'it has no artifact {name}')
    if len(found) > 1:
        ci.fail(f'the run has {len(found)} artifacts {name}')
    (artifact,) = found
    if artifact.get('expired') or not artifact.get('expires_at') or when(artifact['expires_at']) < now + STILL_THERE:
        raise BuildEverything(f'its artifact {name} has expired')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', artifact.get('digest') or ''):
        raise BuildEverything(f'GitHub gives no digest for its artifact {name}')
    return artifact


def take(api, artifact, target):
    """Download the artifact (a zip); its SHA-256 has to be the digest that GitHub's API gave."""
    api.download(f'actions/artifacts/{artifact["id"]}/zip', target)
    got = 'sha256:' + ci.sha256(target)
    if got != artifact['digest']:
        ci.fail(f'{artifact["name"]}: {got}, GitHub says {artifact["digest"]}')
    ci.ok(f'{artifact["name"]}: {got}, as GitHub says')


def read_manifest(path):
    try:
        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read(MANIFEST))
        files = {f['name']: f['sha256'] for f in manifest['files']}
        if len(files) != len(manifest['files']) or not all(re.fullmatch('[0-9a-f]{64}', d) for d in files.values()):
            raise ValueError('its list of files')
        return {**{k: manifest[k] for k in ('version', 'commit', 'run_id', 'run_attempt')}, 'files': files}
    except (zipfile.BadZipFile, KeyError, TypeError, ValueError) as e:
        ci.fail(f'the manifest cannot be read: {e!r}')


def examine(api, run, version, now):
    """What `fetch` needs of this run; BuildEverything when it is not there; red when it does not fit."""
    number = run['run_number']
    artifacts = items(api.json(f'actions/runs/{run["id"]}/artifacts?per_page=100'), 'artifacts')
    manifest_artifact = usable(artifacts, MANIFEST_ARTIFACT.format(number=number), now)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'manifest.zip')
        take(api, manifest_artifact, path)
        manifest = read_manifest(path)
    if manifest['version'] != version:
        raise BuildEverything(f'it was made for version {manifest["version"]}, not {version}')
    for name, wanted in (('commit', run['head_sha']), ('run_id', run['id']), ('run_attempt', run['run_attempt'])):
        if manifest[name] != wanted:
            ci.fail(f'the manifest says {name} {manifest[name]}, the run {wanted}')
    if sorted(manifest['files']) != published_files(version):
        ci.fail(f'the manifest names {sorted(manifest["files"])}, a tag publishes {published_files(version)}')
    taken = []
    for name, folder in ARTIFACTS.items():
        artifact = usable(artifacts, name.format(number=number), now)
        taken.append({'id': artifact['id'], 'name': artifact['name'], 'digest': artifact['digest'], 'to': folder})
    return {'number': number, 'attempt': run['run_attempt'], 'url': run['html_url'], 'artifacts': taken,
            'files': [f'{digest}  {name}' for name, digest in sorted(manifest['files'].items())]}


def find(api, tag, commit, repo_id, switch='', now=None):
    """The run by hand whose files this tag publishes. BuildEverything says why there is none."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    version = re.sub(r'^(win-)?v', '', tag)
    if switch.strip().lower() not in ('', 'false'):
        raise BuildEverything('the variable WINDOWS_BUILD_EVERYTHING of the repository is set')
    if ci.f16_wanted(version):
        raise BuildEverything('a version below 0.2.1 has an f16 package')
    try:
        runs = items(api.json(f'actions/workflows/{WORKFLOW}/runs?event=workflow_dispatch&head_sha={commit}'
                              '&per_page=100'), 'workflow_runs')
        if not runs:
            raise BuildEverything('there is no run by hand of this commit')
        final = newest_final(items(api.json('releases?per_page=100'), None))
        why = []
        for run in sorted(runs, key=lambda r: r['created_at'], reverse=True):
            reason = misfit(run, commit, repo_id, final)
            if reason is None:
                try:
                    return examine(api, run, version, now)
                except BuildEverything as e:
                    reason = str(e)
            why.append(f'run {run.get("run_number")}: {reason}')
        raise BuildEverything('; '.join(why))
    except ApiError as e:
        raise BuildEverything(f'GitHub did not answer: {e}') from e


def decide(needs):
    """('build' or 'reuse', []) when this tag may publish, else (None, the reasons). `needs` is
    toJSON(needs) of the job: every job that decides, builds or tests."""
    results = {name: job.get('result') for name, job in needs.items()}
    bad = [f'{name}: {results.get(name)}' for name in ALWAYS if results.get(name) != 'success']
    work = {name: result for name, result in results.items() if name not in ALWAYS}
    if not work:
        bad.append('no job that builds or tests is named')
    answer = (needs.get('reuse', {}).get('outputs') or {}).get('reuse')
    mode, wanted = {'true': ('reuse', 'skipped'), 'false': ('build', 'success')}.get(answer, (None, None))
    if mode is None:
        bad.append(f'the job reuse answered {answer!r}')
    else:
        bad += [f'{name}: {result}, not {wanted}' for name, result in work.items() if result != wanted]
    return (None if bad else mode), bad


def fetch(api, reuse, root='.'):
    """The files of the run, from its artifacts to their places below `root`. ci.py handoff-check looks at each
    file after it, in the same job that uploads them."""
    wanted = set(ci.parse_sums('\n'.join(reuse['files'])))
    got = set()
    for artifact in reuse['artifacts']:
        path = os.path.join(root, 'artifact.zip')
        try:
            take(api, artifact, path)
        except ApiError as e:
            ci.fail(f'{artifact["name"]} cannot be downloaded: {e}. Run this job again')
        with zipfile.ZipFile(path) as z:
            for member in z.namelist():
                name = member if artifact['to'] == '.' else f'{artifact["to"]}/{member}'
                if name not in wanted:
                    continue
                if name in got:
                    ci.fail(f'{name} is in two artifacts')
                got.add(name)
                target = os.path.join(root, name)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(member) as source, open(target, 'wb') as f:
                    while block := source.read(1 << 20):
                        f.write(block)
        os.remove(path)
    if wanted - got:
        ci.fail(f'not in the artifacts: {sorted(wanted - got)}')


def check_release(api, tag, version, listing, sleep=time.sleep):
    """The release page has the bytes that were checked: GitHub's own digest of each asset is the one of `listing`."""
    sums = ci.parse_sums(listing)
    wanted = {os.path.basename(p): sums.get(p) for p in published_files(version)
              + [p for p in sums if p.endswith('-f16.msi')]}
    for left in reversed(range(6)):
        try:
            assets = {a.get('name'): a.get('digest')
                      for a in items(api.json(f'releases/tags/{tag}'), 'assets')}
        except ApiError as e:
            ci.fail(f'the release page cannot be read: {e}')
        if all(assets.get(name) for name in wanted) or not left:
            break
        sleep(10)               # GitHub may still be computing a digest
    wrong = [f'{name}: the release page has {assets.get(name)}, checked was sha256:{digest}'
             for name, digest in wanted.items() if not digest or assets.get(name) != f'sha256:{digest}']
    if wrong:
        ci.fail('; '.join(wrong))
    ci.ok(f'the release page has the {len(wanted)} files that were checked')


def write_manifest(out, version, commit, run_id, attempt, listing):
    sums = ci.parse_sums(listing)
    missing = [p for p in published_files(version) if p not in sums]
    if missing:
        ci.fail(f'no digest of {missing}')
    with open(out, 'w', encoding='utf-8', newline='\n') as f:
        json.dump({'version': version, 'commit': commit, 'run_id': int(run_id), 'run_attempt': int(attempt),
                   'files': [{'name': p, 'sha256': sums[p]} for p in published_files(version)]}, f, indent=1)
        f.write('\n')


def add_note(path, reuse):
    with open(path, 'a', encoding='utf-8', newline='\n') as f:
        f.write(f'\nWindows 的檔案取自[第 {reuse["number"]} 次建置（第 {reuse["attempt"]} 次嘗試）]({reuse["url"]})。'
                '那次建置用同一個 commit，通過了所有測試。\n')


def tell(text, env):
    """One line where a person looks first: the summary of the run."""
    print(text, flush=True)
    if env.get('GITHUB_STEP_SUMMARY'):
        with open(env['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(text.replace('\n', ' ') + '\n')


def output(env, **values):
    with open(env['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
        for name, value in values.items():
            f.write(f'{name}<<END-OF-OUTPUT\n{value}\nEND-OF-OUTPUT\n')


def main(argv=None, env=os.environ, api=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('command', choices=('manifest', 'find', 'decide', 'fetch', 'check-release', 'add-note'))
    p.add_argument('path', nargs='?')
    args = p.parse_args(argv)
    api = api or Api(env.get('GITHUB_REPOSITORY', ''))
    if args.command == 'manifest':
        write_manifest(args.path, env['VERSION'], env['COMMIT'], env['GITHUB_RUN_ID'], env['GITHUB_RUN_ATTEMPT'],
                       env['HANDOFF'])
    elif args.command == 'find':
        try:
            found = find(api, env['TAG'], env['COMMIT'], env['REPOSITORY_ID'], env.get('BUILD_EVERYTHING', ''))
        except BuildEverything as e:
            tell(f'Windows: everything is built and tested in this run, because {e}.', env)
            output(env, reuse='false')
        else:
            tell(f'Windows: the files of run {found["number"]}, attempt {found["attempt"]}, are published: '
                 f'{found["url"]}', env)
            output(env, reuse='true', run=json.dumps(found), files='\n'.join(found['files']))
    elif args.command == 'decide':
        mode, bad = decide(json.loads(env['NEEDS']))
        for line in bad:
            print(f'::error::{line}')
        if bad:
            tell('Windows: nothing is published. ' + '; '.join(bad), env)
            sys.exit(1)
        output(env, mode=mode)
    elif args.command == 'fetch':
        fetch(api, json.loads(env['REUSE']))
    elif args.command == 'check-release':
        check_release(api, env['TAG'], env['VERSION'], env['HANDOFF'])
    else:
        add_note(args.path, json.loads(env['REUSE']))


if __name__ == '__main__':
    main()
