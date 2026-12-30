# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#539, packaging/windows/reuse_run.py: a tag publishes the files of a green run by hand. A stand-in for
GitHub's API holds one good run, which is taken; each test spoils one thing. Which jobs run then is in
tests/test_windows_ci_jobs.py (class Runs).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import copy
import datetime
import hashlib
import io
import json
import re
import subprocess
import tempfile
import unittest
import zipfile
from types import SimpleNamespace

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402
import reuse_run  # noqa: E402

VERSION, COMMIT, REPOSITORY = '0.6.0-rc.1', 'c' * 40, 77
NOW = datetime.datetime(2027, 1, 2, 12, tzinfo=datetime.timezone.utc)
APP, FULL = f'out/WhisperNib-{VERSION}-app.msi', f'out/WhisperNib-{VERSION}-q8_0.msi'
ZIP, ZIP_FULL = f'out/WhisperNib-{VERSION}-portable.zip', f'out/WhisperNib-{VERSION}-q8_0-portable.zip'
CONTENT = {APP: b'app', FULL: b'full', ZIP: b'zip', ZIP_FULL: b'zip with the model'}


def zipped(members):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        for name, content in members.items():
            z.writestr(name, content)
    return data.getvalue()


def quiet(function, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return function(*args, **kwargs)


class GitHub:
    """The good state: run 9 (number 212) by hand on main, its artifacts, and the releases."""

    def __init__(self):
        ours = {'id': REPOSITORY}
        self.run = {'id': 9, 'run_number': 212, 'run_attempt': 1, 'path': '.github/workflows/windows-msi.yml',
                    'event': 'workflow_dispatch', 'head_branch': 'main', 'head_sha': COMMIT, 'status': 'completed',
                    'conclusion': 'success', 'created_at': '2027-01-02T10:00:00Z', 'repository': ours,
                    'head_repository': dict(ours), 'html_url': 'https://example.invalid/runs/9'}
        self.runs = [self.run]
        self.releases = [
            {'tag_name': 'v0.5.0', 'published_at': '2027-01-01T08:00:00Z', 'updated_at': '2027-01-01T09:00:00Z'},
            {'tag_name': 'v0.6.0-rc.0', 'prerelease': True, 'published_at': '2027-01-02T11:00:00Z'},
            {'tag_name': 'models-whisper-1', 'published_at': '2027-01-02T11:00:00Z'}]
        self.manifest = {'version': VERSION, 'commit': COMMIT, 'run_id': 9, 'run_attempt': 1, 'files': [
            {'name': n, 'sha256': hashlib.sha256(c).hexdigest()} for n, c in CONTENT.items()]}
        self.zips, self.artifacts = {}, []
        self.add('windows-app-msi-212', {APP[4:]: b'app'})
        self.add('windows-full-msi-212', {FULL: b'full', 'wcpp-out/samples/jfk.wav': b'sound'})
        self.add('windows-portable-zips-212', {ZIP[4:]: CONTENT[ZIP], ZIP_FULL[4:]: CONTENT[ZIP_FULL]})
        self.add('windows-manifest-212', {})
        self.page = {os.path.basename(n): 'sha256:' + hashlib.sha256(c).hexdigest() for n, c in CONTENT.items()}
        self.down, self.asked = (), []

    def add(self, name, members):
        number = len(self.zips) + 1
        self.zips[number] = zipped(members)
        self.artifacts.append({'id': number, 'name': name, 'expired': False, 'expires_at': '2027-01-05T10:00:00Z'})

    def artifact(self, name):
        return next(a for a in self.artifacts if a['name'].startswith(name))

    def seal(self):
        """GitHub's digests; a test that spoils bytes does it after this."""
        self.zips[self.artifact('windows-manifest')['id']] = zipped({'manifest.json': json.dumps(self.manifest)})
        for a in self.artifacts:
            a.setdefault('digest', 'sha256:' + hashlib.sha256(self.zips[a['id']]).hexdigest())
        return self

    def json(self, path):
        self.asked.append(path)
        if any(part in path for part in self.down):
            raise reuse_run.ApiError(f'{path}: 502')
        if path.startswith('actions/workflows/'):
            return {'workflow_runs': copy.deepcopy(self.runs)}
        if path.startswith('actions/runs/'):
            return {'artifacts': copy.deepcopy(self.artifacts) if path.startswith('actions/runs/9/') else []}
        if path.startswith('releases/tags/'):
            return {'assets': [{'name': n, 'digest': d} for n, d in self.page.items()]}
        return copy.deepcopy(self.releases)

    def download(self, path, target):
        self.asked.append(path)
        if any(part in path for part in self.down):
            raise reuse_run.ApiError(f'{path}: 502')
        with open(target, 'wb') as f:
            f.write(self.zips[int(path.split('/')[2])])


class Case(unittest.TestCase):
    def setUp(self):
        self.github = GitHub()

    def loud_find(self, tag=f'v{VERSION}', commit=COMMIT, switch=''):
        return reuse_run.find(self.github, tag, commit, str(REPOSITORY), switch, now=NOW)

    def find(self, **kwargs):
        return quiet(self.loud_find, **kwargs)

    def builds(self, reason, **kwargs):
        with self.assertRaises(reuse_run.BuildEverything) as e:
            self.find(**kwargs)
        self.assertIn(reason, str(e.exception))

    def red(self, reason, function=None, *args, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), self.assertRaises(SystemExit) as e:
            (function or self.loud_find)(*args, **kwargs)
        self.assertNotIn(e.exception.code, (0, None))
        self.assertIn(reason, out.getvalue() + str(e.exception.code))


class Find(Case):
    def test_the_good_run_is_taken(self):
        self.github.seal()
        found = self.find()
        self.assertEqual((found['number'], found['attempt'], found['url']), (212, 1, 'https://example.invalid/runs/9'))
        self.assertEqual({a['name']: a['to'] for a in found['artifacts']}, {
            'windows-app-msi-212': 'out', 'windows-full-msi-212': '.', 'windows-portable-zips-212': 'out'})
        self.assertEqual(ci.parse_sums('\n'.join(found['files'])),
                         {n: hashlib.sha256(c).hexdigest() for n, c in CONTENT.items()})
        self.assertIn(f'head_sha={COMMIT}', self.github.asked[0])
        self.assertEqual(self.find(tag=f'win-v{VERSION}')['number'], 212, 'the old name of a tag')

    # -- everything is built: nothing to take ------------------------------------------------------

    def test_a_run_that_is_not_the_one_is_not_taken(self):
        for field, value, reason in (
                ('head_sha', 'd' * 40, 'the commit is'), ('head_branch', 'a-branch', 'the branch is a-branch'),
                ('event', 'push', 'the event is push'), ('path', '.github/workflows/tests.yml', 'the workflow file is'),
                ('conclusion', 'failure', 'the conclusion is failure'), ('conclusion', 'cancelled', 'is cancelled'),
                ('conclusion', None, 'the conclusion is None'), ('status', 'in_progress', 'the status is in_progress'),
                ('repository', {'id': 1}, 'the repository is'), ('head_repository', {'id': 1}, 'the repository is'),
                ('head_repository', None, 'the repository is')):
            with self.subTest(field=field, value=value):
                self.github = GitHub()
                self.github.run[field] = value
                self.github.seal()
                self.builds(reason)

    def test_no_run_of_this_commit(self):
        self.github.seal().runs.clear()
        self.builds('there is no run by hand of this commit')

    def test_a_red_attempt_after_a_green_one(self):
        # the API's run is its last attempt; the green attempt's manifest is still there
        self.github.seal().run.update(run_attempt=2, conclusion='failure')
        self.builds('the conclusion is failure')

    def test_a_run_older_than_the_newest_final_release(self):
        for spoil in ({'published_at': '2027-01-02T10:30:00Z'}, {'updated_at': '2027-01-02T10:30:00Z'}):
            with self.subTest(**spoil):
                self.github = GitHub().seal()
                self.github.releases[0].update(spoil)
                self.builds('older than the newest final release')

    def test_another_version(self):
        self.github.manifest['version'] = '0.0.212'
        self.github.seal()
        self.builds('it was made for version 0.0.212')

    def test_the_next_run_is_looked_at(self):
        self.github.runs.insert(0, {**self.github.run, 'id': 10, 'run_number': 213, 'created_at': '2027-01-02T11:00:00Z'})
        self.github.seal()
        self.assertEqual(self.find()['number'], 212, 'the newer one has no manifest')
        self.github.run['conclusion'] = 'failure'
        self.builds('run 213: it has no artifact windows-manifest-213; run 212: the conclusion is failure')

    def test_an_artifact_that_is_missing_or_expires(self):
        for name in ('windows-manifest', 'windows-app-msi', 'windows-full-msi', 'windows-portable-zips'):
            for spoil, reason in (({'expired': True}, 'has expired'), ({'expires_at': '2027-01-02T13:00:00Z'}, 'has expired'),
                                  ({'digest': None}, 'gives no digest'), ({'name': 'x'}, 'has no artifact')):
                with self.subTest(artifact=name, **spoil):
                    self.github = GitHub().seal()
                    self.github.artifact(name).update(spoil)
                    self.builds(reason)

    def test_an_error_of_the_api(self):
        for part in ('actions/workflows/', 'releases?', 'actions/runs/', '/zip'):
            with self.subTest(part=part):
                self.github = GitHub().seal()
                self.github.down = (part,)
                self.builds('GitHub did not answer')

    def test_an_answer_of_another_shape_is_an_error_of_the_api(self):
        self.github.seal().releases = {'message': 'no'}
        self.builds('GitHub did not answer')

    def test_the_switch(self):
        self.github.seal()
        for value in ('true', '1', 'yes', ' True '):
            self.builds('the variable WINDOWS_BUILD_EVERYTHING of the repository is set', switch=value)
        self.assertEqual(self.github.asked, [])
        for value in ('', 'false', 'False', ' '):
            self.assertEqual(self.find(switch=value)['number'], 212, repr(value))

    def test_a_version_with_an_f16_package(self):
        self.builds('f16', tag='v0.2.0')

    # -- red: something is there and does not fit -----------------------------------------------------

    def test_a_manifest_whose_bytes_are_not_those_that_github_names(self):
        number = self.github.seal().artifact('windows-manifest')['id']
        self.github.zips[number] += b' '
        self.red('GitHub says sha256:')

    def test_a_manifest_that_does_not_fit_its_run(self):
        good = self.github.manifest['files']
        for spoil, reason in (
                ({'commit': 'd' * 40}, 'the manifest says commit'), ({'run_id': 8}, 'the manifest says run_id 8'),
                ({'run_attempt': 2}, 'the manifest says run_attempt 2'),
                ({'files': good[:3]}, 'the manifest names'), ({'files': good + [{'name': 'x', 'sha256': 'a' * 64}]}, 'names'),
                ({'files': good + good[:1]}, 'cannot be read'), ({'files': [{'name': 'x', 'sha256': 'y'}]}, 'cannot be read'),
                ({'files': None}, 'cannot be read')):
            with self.subTest(**spoil):
                self.github = GitHub()
                self.github.manifest.update(spoil)
                self.github.seal()
                self.red(reason)

    def test_the_manifest_of_an_older_attempt(self):
        self.github.seal().run['run_attempt'] = 2           # green again, and nobody wrote the manifest anew
        self.red('the manifest says run_attempt 1, the run 2')

    def test_two_artifacts_of_one_name(self):
        self.github.add('windows-app-msi-212', {APP[4:]: b'another'})
        self.github.seal()
        self.red('2 artifacts windows-app-msi-212')


class Fetch(Case):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)

    def take(self, spoil=None):
        """fetch, then the step after it."""
        self.github.seal()
        found = self.find()
        if spoil:
            spoil(found)
        reuse_run.fetch(self.github, found)
        ci.handoff_check('\n'.join(found['files']))

    def test_the_files_are_there_unchanged_and_nothing_else(self):
        quiet(self.take)
        there = {os.path.relpath(os.path.join(d, f), '.').replace(os.sep, '/') for d, _, fs in os.walk('.') for f in fs}
        self.assertEqual(there, set(CONTENT))
        for name, content in CONTENT.items():
            with open(name, 'rb') as f:
                self.assertEqual(f.read(), content)

    def test_an_artifact_that_changed_after_it_was_looked_at(self):
        for name in ('windows-app-msi', 'windows-full-msi', 'windows-portable-zips'):
            with self.subTest(artifact=name):
                self.github = GitHub()

                def spoil(found, name=name):
                    self.github.zips[self.github.artifact(name)['id']] += b' '
                self.red('GitHub says sha256:', self.take, spoil)

    def test_a_file_that_is_not_the_one_of_the_manifest(self):
        # the artifact and GitHub's digest agree; only the manifest shows it
        for name, member, artifact in ((APP, APP[4:], 1), (FULL, FULL, 2)):
            with self.subTest(file=name):
                self.github = GitHub()
                self.github.zips[artifact] = zipped({member: b'changed'})
                self.red('the build job made', self.take)

    def test_a_file_that_is_missing_or_there_twice(self):
        self.github.zips[1] = zipped({'other.msi': b'app'})
        self.red(f"not in the artifacts: ['{APP}']", self.take)
        self.github = GitHub()
        self.github.zips[2] = zipped({FULL: b'full', APP: b'app'})
        self.red(f'{APP} is in two artifacts', self.take)

    def test_a_member_with_another_path_is_not_written(self):
        self.github.zips[1] = zipped({APP[4:]: b'app', '../../outside': b'x', 'more.msi': b'y'})
        quiet(self.take)
        self.assertEqual(sorted(os.listdir('out')), sorted(os.path.basename(n) for n in CONTENT))

    def test_an_artifact_that_cannot_be_downloaded_is_red(self):
        self.red('cannot be downloaded', self.take, lambda found: setattr(self.github, 'down', ('/zip',)))


class Decide(unittest.TestCase):
    WORK = ('engine', 'freeze', 'install-gate')

    def decide(self, answer, work, **always):
        needs = {n: {'result': always.get(n.replace('-', '_'), 'success'), 'outputs': {}} for n in reuse_run.ALWAYS}
        needs['reuse']['outputs'] = {} if answer is None else {'reuse': answer}
        return reuse_run.decide({**needs, **{n: {'result': r, 'outputs': {}} for n, r in zip(self.WORK, work)}})[0]

    def test_every_combination(self):
        results = ('success', 'failure', 'cancelled', 'skipped')
        taken = []
        for answer in ('true', 'false', '', None, 'yes'):
            for a in results:
                for b in results:
                    for c in results:
                        mode = self.decide(answer, (a, b, c))
                        if mode:
                            taken.append((answer, a, b, c, mode))
        self.assertEqual(taken, [('true', *['skipped'] * 3, 'reuse'), ('false', *['success'] * 3, 'build')])

    def test_what_a_tag_always_runs(self):
        for name in reuse_run.ALWAYS:
            for result in ('failure', 'cancelled', 'skipped'):
                for answer, work in (('true', 'skipped'), ('false', 'success')):
                    self.assertIsNone(self.decide(answer, [work] * 3, **{name.replace('-', '_'): result}))
            missing = {n: {'result': 'success', 'outputs': {'reuse': 'false'}} for n in (*reuse_run.ALWAYS, 'engine')}
            self.assertEqual(reuse_run.decide(missing)[0], 'build')                              # control
            del missing[name]
            self.assertIsNone(reuse_run.decide(missing)[0])

    def test_no_job_that_works_is_named(self):
        self.assertIsNone(self.decide('true', ()))
        self.assertIsNone(self.decide('false', ()))


class ReleasePage(Case):
    LISTING = '\n'.join(f'{hashlib.sha256(c).hexdigest()}  {n}' for n, c in CONTENT.items()) + '\n' + 'a' * 64 + '  wcpp-out/samples/jfk.wav'

    def check(self, listing=LISTING):
        self.waits = []
        reuse_run.check_release(self.github, f'v{VERSION}', VERSION, listing, sleep=self.waits.append)

    def test_the_same_bytes(self):
        quiet(self.check)
        self.assertEqual(self.waits, [])

    def test_another_byte_a_missing_file_and_no_digest(self):
        name = os.path.basename(FULL)
        for value in ('sha256:' + 'b' * 64, None):
            self.github.page[name] = value
            self.red(f'{name}: the release page has', self.check)
        self.assertEqual(self.waits, [10] * 5, 'GitHub may still be computing it')
        del self.github.page[name]
        self.red(f'{name}: the release page has None', self.check)

    def test_a_list_without_a_file_that_is_published(self):
        self.red(os.path.basename(ZIP), self.check, '\n'.join(self.LISTING.splitlines()[:2]))

    def test_no_answer(self):
        self.github.down = ('releases/tags',)
        self.red('cannot be read', self.check)


class Commands(Case):
    """What the workflow's steps run, with files for GitHub's outputs and summary."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.env = {'GITHUB_OUTPUT': 'output', 'GITHUB_STEP_SUMMARY': 'summary', 'TAG': f'v{VERSION}', 'COMMIT': COMMIT,
                    'REPOSITORY_ID': str(REPOSITORY), 'VERSION': VERSION, 'GITHUB_RUN_ID': '9', 'GITHUB_RUN_ATTEMPT': '1',
                    'HANDOFF': ReleasePage.LISTING}

    def read(self, name):
        with open(name, encoding='utf-8') as f:
            return f.read()

    def outputs(self):
        return dict(re.findall(r'(\w+)<<END-OF-OUTPUT\n(.*?)\nEND-OF-OUTPUT\n', self.read('output'), re.S))

    def test_a_manifest_that_is_written_is_one_that_is_taken(self):
        quiet(reuse_run.main, ['manifest', 'manifest.json'], self.env, self.github)
        self.assertNotIn('jfk', self.read('manifest.json'))
        self.github.manifest = json.loads(self.read('manifest.json'))
        self.github.seal()
        self.assertEqual(self.find()['number'], 212)
        self.env['HANDOFF'] = self.env['HANDOFF'].splitlines()[0]
        self.red('no digest of', reuse_run.main, ['manifest', 'manifest.json'], self.env, self.github)

    def far(self):
        for a in self.github.artifacts:
            a['expires_at'] = '2999-01-01T00:00:00Z'
        self.github.seal()

    def test_find_says_in_one_line_which_it_was(self):
        self.far()
        quiet(reuse_run.main, ['find'], self.env, self.github)
        found = self.outputs()
        self.assertEqual(found['reuse'], 'true')
        self.assertEqual(json.loads(found['run'])['files'], found['files'].splitlines())
        self.assertEqual(self.read('summary'), 'Windows: the files of run 212, attempt 1, are published: '
                                               'https://example.invalid/runs/9\n')

    def test_find_says_in_one_line_why_it_builds(self):
        self.env['BUILD_EVERYTHING'] = 'true'
        quiet(reuse_run.main, ['find'], self.env, self.github)
        self.assertEqual(self.outputs(), {'reuse': 'false'})
        self.assertEqual(self.read('summary'), 'Windows: everything is built and tested in this run, because the variable '
                                               'WINDOWS_BUILD_EVERYTHING of the repository is set.\n')

    def test_a_red_find_gives_no_answer(self):
        self.github.manifest['run_id'] = 8
        self.far()
        self.red('run_id', reuse_run.main, ['find'], self.env, self.github)
        self.assertFalse(os.path.exists('output'))

    def test_decide_answers_or_is_red(self):
        needs = {n: {'result': 'success', 'outputs': {'reuse': 'false'}} for n in (*reuse_run.ALWAYS, 'engine')}
        quiet(reuse_run.main, ['decide'], {**self.env, 'NEEDS': json.dumps(needs)}, self.github)
        self.assertEqual(self.outputs(), {'mode': 'build'})
        os.remove('output')
        needs['engine']['result'] = 'skipped'
        self.red('::error::engine: skipped, not success', reuse_run.main, ['decide'],
                 {**self.env, 'NEEDS': json.dumps(needs)}, self.github)
        self.assertFalse(os.path.exists('output'))

    def test_the_note_names_run_attempt_and_link(self):
        self.github.seal()
        with open('notes.md', 'w', encoding='utf-8') as f:
            f.write('text\n')
        quiet(reuse_run.main, ['add-note', 'notes.md'], {**self.env, 'REUSE': json.dumps(self.find())}, self.github)
        text = self.read('notes.md')
        self.assertTrue(text.startswith('text\n\n'))
        self.assertIn('[第 212 次建置（第 1 次嘗試）](https://example.invalid/runs/9)', text)

    def test_gh_is_asked_again_and_then_it_is_an_error(self):
        calls, sleeps = [], []

        def runner(cmd, stdout, stderr):
            calls.append(cmd)
            if hasattr(stdout, 'write'):
                stdout.write(b'half')
                stdout.flush()
            good = len(calls) == answers_at
            return SimpleNamespace(returncode=0 if good else 1, stdout=b'{"a": 1}', stderr=b'HTTP 502')
        api = reuse_run.Api('o/r', runner, sleeps.append)
        answers_at = 3
        self.assertEqual(api.json('x'), {'a': 1})
        self.assertEqual((calls[0], len(calls), sleeps), (['gh', 'api', 'repos/o/r/x'], 3, [5, 5]))
        calls.clear()
        api.download('y', 'file')
        self.assertEqual(self.read('file'), 'half', 'not what a broken download left')
        answers_at = 99
        with self.assertRaisesRegex(reuse_run.ApiError, 'HTTP 502'):
            api.json('x')


class Wiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.text = f.read()
        cls.doc = yaml.safe_load(cls.text)
        cls.jobs = cls.doc['jobs']

    def test_no_new_right_to_write(self):
        self.assertEqual(self.jobs['reuse']['permissions'], {'contents': 'read', 'actions': 'read'})
        self.assertEqual(self.jobs['release']['permissions'], {'contents': 'write', 'actions': 'read'})
        for name in ('manifest', 'publish-gate'):
            self.assertNotIn('permissions', self.jobs[name], 'the workflow gives contents: read')

    def test_the_artifacts_are_those_of_the_workflow_and_lie_where_the_release_expects_them(self):
        uploads = {s['with']['name'] for j in self.jobs.values() for s in j['steps']
                   if s.get('uses', '').startswith('actions/upload-artifact@')}
        number = '${{ github.run_number }}'
        self.assertIn(reuse_run.MANIFEST_ARTIFACT.format(number=number), uploads)
        downloads = {s['with']['name']: s['with']['path'] for s in self.jobs['release']['steps']
                     if s.get('uses', '').startswith('actions/download-artifact@')}
        self.assertEqual({n.format(number=number): f for n, f in reuse_run.ARTIFACTS.items()}, downloads)
        self.assertLessEqual(set(downloads), uploads)

    def test_the_manifest_has_the_digests_that_the_tests_checked(self):
        write = self.jobs['manifest']['steps'][1]
        self.assertEqual(write['env']['HANDOFF'].splitlines(),
                         ['${{ needs.msi.outputs.installers }}', '${{ needs.msi.outputs.zips }}'])
        self.assertIn('reuse_run.py manifest manifest.json', write['run'])

    def test_the_job_of_the_tag(self):
        steps = self.jobs['reuse']['steps']
        (find,) = [s for s in steps if s.get('id') == 'find']
        self.assertEqual(find['env']['BUILD_EVERYTHING'], '${{ vars.WINDOWS_BUILD_EVERYTHING }}')
        self.assertEqual(find['env']['REPOSITORY_ID'], '${{ github.repository_id }}')
        self.assertEqual(self.jobs['reuse']['outputs'], {k: '${{ steps.find.outputs.%s }}' % k for k in ('reuse', 'run', 'files')})
        with open(os.path.join(REPO, 'docs', 'windows-msi.md'), encoding='utf-8') as f:
            self.assertIn('WINDOWS_BUILD_EVERYTHING', f.read())

    def test_the_python_of_a_reused_run_is_checked_as_for_a_release(self):
        (check,) = [s for s in self.jobs['reuse']['steps'] if 'python_currency.py' in s.get('run', '')]
        self.assertEqual(check['if'], "steps.find.outputs.reuse == 'true'")
        self.assertEqual(check['run'], 'python3 tools/python_currency.py windows --pinned "$PYTHON_VERSION" --mode release')

    def test_the_version_of_a_tag_is_the_one_of_the_job_version(self):
        run = next(s['run'] for s in self.jobs['version']['steps'] if s.get('id') == 'v')
        self.assertIn("-replace '^(win-)?v', ''", run)
        with open(reuse_run.__file__, encoding='utf-8') as f:
            self.assertIn("re.sub(r'^(win-)?v', '', tag)", f.read())

    def test_the_script_needs_the_standard_library_only(self):
        result = subprocess.run([sys.executable, '-I', '-S', '-c', 'import sys; sys.dont_write_bytecode = True; '
                                 'sys.path.insert(0, sys.argv[1]); import reuse_run; reuse_run.published_files("0.6.0")',
                                 os.path.join(REPO, 'packaging', 'windows')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
