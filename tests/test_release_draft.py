# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#561, tools/release_draft.py: the files of a tag wait in a draft, and the last of the three workflows makes the
page public. A stand-in for `gh` (tests/fake_github_releases.py) holds the repository; the workflows' own scripts
run against it too.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import itertools
import json
import random
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in (('tools',), ('packaging', 'windows'), ('src',)):
    sys.path.insert(0, os.path.join(REPO, *folder))

import ci  # noqa: E402
import fake_github_releases  # noqa: E402
import release_draft  # noqa: E402
from whispernib import updater  # noqa: E402

VERSION, TAG, COMMIT, OLD = '0.6.0', 'v0.6.0', 'c' * 40, 'd' * 40
NOTES = '# WhisperNib\n\n這一版的說明。\n'
WINDOWS, LINUX, SERVER = 'windows', 'linux', 'server'
SUMS = {name: part.sums for name, part in release_draft.PARTS.items()}


def workflow(name):
    with open(os.path.join(REPO, '.github', 'workflows', name), encoding='utf-8') as f:
        return yaml.safe_load(f)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='release-draft-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.fake = fake_github_releases.FakeGitHub()
        self.fake.state['tags'][TAG] = COMMIT
        self.waits = []
        self.gh = release_draft.GitHub('o/r', runner=self.fake.run, sleep=self.waits.append)

    def files(self, name, build='1', tag=TAG):
        folder = os.path.join(self.tmp, f'{name}-{build}')
        os.makedirs(folder, exist_ok=True)
        paths = []
        for n in release_draft.parts_of(tag)[name].files:
            paths.append(os.path.join(folder, n))
            with open(paths[-1], 'w') as f:
                f.write(f'{n} of build {build}')
        return paths

    def quiet(self, function, *args, **kwargs):
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out):
            return function(*args, **kwargs)

    def attach(self, name, build='1', commit=COMMIT, gh=None, files=None, **more):
        if name == WINDOWS:
            more.setdefault('notes', NOTES)
        release_draft.attach(gh or self.gh, name, TAG, commit, files or self.files(name, build), **more)

    def finish(self, **more):
        return self.quiet(release_draft.finish, self.gh, TAG, more.pop('commit', COMMIT), **more)

    def job(self, name, build='1', commit=COMMIT, gh=None):
        """The two steps of a publishing job."""
        self.attach(name, build, commit, gh)
        return release_draft.finish(gh or self.gh, TAG, commit)

    def red(self, text, function, *args, **kwargs):
        with self.assertRaises(release_draft.Red) as caught:
            self.quiet(function, *args, **kwargs)
        self.assertIn(text, str(caught.exception))

    @property
    def releases(self):
        return self.fake.state['releases']

    def asset(self, name, release=0):
        return next(a for a in self.releases[release]['assets'] if a['name'] == name)

    def spoil(self, name, text):
        """Replace a file on the page, with a digest that fits the new content."""
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        self.releases[0]['assets'].remove(self.asset(name))
        self.assertEqual(self.fake.put(self.releases[0], path)[0], 200)

    def content(self, name):
        return self.gh.content(self.asset(name)).decode()

    def assert_whole_and_public(self, commit=COMMIT):
        """The page that everybody sees has every file of the list, of one build each, with sums that fit."""
        self.assertEqual(len(self.releases), 1)
        (page,) = self.fake.public()
        assets = {a['name']: a for a in page['assets']}
        wanted = {n for p in release_draft.parts_of(TAG).values() for n in (p.sums, *p.files)}
        self.assertEqual(set(assets), wanted)
        for part in release_draft.parts_of(TAG).values():
            text = self.content(part.sums)
            self.assertTrue(text.startswith(f'# commit {commit}\n'))
            listed = updater.parse_sums(text)           # as the program reads it
            self.assertEqual(set(listed), set(part.files))
            for name, digest in listed.items():
                self.assertEqual(assets[name]['digest'], f'sha256:{digest}')
        self.assertEqual((page['tag_name'], page['name'], page['prerelease']), (TAG, 'WhisperNib 0.6.0', True))


class Together(Case):
    def test_every_order_the_last_one_publishes(self):
        for order in itertools.permutations((WINDOWS, LINUX, SERVER)):
            with self.subTest(order=order):
                self.fake.state['releases'] = []
                answers = []
                for name in order:
                    self.assertEqual(self.fake.public(), [])
                    answers.append(self.quiet(self.job, name))
                self.assertEqual(answers, [False, False, True])
                self.assert_whole_and_public()
                self.assertEqual(release_draft.text_state(self.releases[0]['body']), 'text')
                self.assertIn('這一版的說明', self.releases[0]['body'])

    def test_it_is_a_prerelease_and_nothing_makes_it_latest(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.job, name)
        text = ' '.join(self.fake.state['calls'])
        self.assertNotIn('latest', text)
        self.assertIs(self.releases[0]['prerelease'], True)
        with open(release_draft.__file__, encoding='utf-8') as f:
            self.assertNotIn('make_latest', f.read())
        self.assertEqual(release_draft.version_of('v0.6.0-rc.2'), '0.6.0-rc.2')

    def test_the_sums_go_up_after_the_files_of_their_part_and_the_text(self):
        self.quiet(self.attach, WINDOWS)
        changes = [c for c in self.fake.state['calls'] if '-X' in c]
        self.assertEqual(len([c for c in changes if 'uploads.' in c]), 6)
        self.assertIn('?name=SHA256SUMS.txt ', changes[-1])

    def test_what_it_waits_for_is_said(self):
        self.quiet(self.attach, LINUX)
        self.assertFalse(self.finish())
        self.assertIn('windows: SHA256SUMS.txt is not there', self.out.getvalue())
        self.assertIn('server: SHA256SUMS-server.txt is not there', self.out.getvalue())
        self.assertNotIn('linux:', self.out.getvalue())
        self.assertEqual(self.waits, [10, 10], 'the list may lag')

    def test_a_list_that_lags_is_looked_at_again(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.attach, name)
        late = self.releases[0]['assets'].pop()
        self.gh.sleep = lambda s: self.releases[0]['assets'].append(late) if late not in self.releases[0]['assets'] else None
        self.assertTrue(self.finish())

    def test_a_repeated_run_changes_nothing(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.job, name)
        before = json.dumps(self.releases)
        self.fake.state['calls'].clear()
        for name in (SERVER, WINDOWS, LINUX):
            self.assertTrue(self.quiet(self.job, name))
        self.assertEqual(json.dumps(self.releases), before)
        self.assertEqual([c for c in self.fake.state['calls'] if '-X' in c], [])


class Races(Case):
    """Jobs side by side, each call to GitHub a turn. A job that sleeps lets the others go on first. The
    concurrency group of the workflows makes them take turns; this is what holds without it."""

    def side_by_side(self, jobs, choose):
        """Run `jobs`, {name: function(gh)}. `choose(names)` says who makes the next call."""
        state, results = {}, {}
        turn = threading.Condition()

        def wait_for_turn(name, as_what):
            with turn:
                state[name] = as_what
                turn.notify_all()
                if not turn.wait_for(lambda: state[name] == 'go', timeout=60):
                    raise AssertionError(f'{name} never got its turn')

        def run(name, function):
            def runner(argv, **more):
                wait_for_turn(name, 'ready')
                return self.fake.run(argv, **more)
            try:
                results[name] = function(release_draft.GitHub('o/r', runner, lambda s: wait_for_turn(name, 'sleeps')))
            except BaseException as e:      # noqa: BLE001 the test looks at it
                results[name] = e
            with turn:
                state[name] = 'done'
                turn.notify_all()

        with contextlib.redirect_stdout(io.StringIO()):
            threads = [threading.Thread(target=run, args=job) for job in jobs.items()]
            state.update(dict.fromkeys(jobs, 'go'))
            for t in threads:
                t.start()
                self.addCleanup(t.join, 60)
            while True:
                with turn:
                    self.assertTrue(turn.wait_for(lambda: 'go' not in state.values(), timeout=60), state)
                    names = [n for n in jobs if state[n] == 'ready'] or [n for n in jobs if state[n] == 'sleeps']
                    if not names:
                        return results
                    state[choose(names)] = 'go'
                    turn.notify_all()

    def two(self, first, second, pause):
        """`first` stops before its call number `pause`; `second` runs to its end; then `first` goes on."""
        made = itertools.count()

        def choose(names):
            if second in names and (first not in names or self.calls_of_first >= pause):
                return second
            if first in names:
                self.calls_of_first = next(made) + 1
                return first
            return names[0]
        self.calls_of_first = 0
        return self.side_by_side({n: lambda gh, n=n: self.job(n, gh=gh) for n in (first, second)}, choose)

    def test_two_that_finish_together_wherever_the_first_is_held_up(self):
        for first, second in ((WINDOWS, LINUX), (LINUX, WINDOWS)):
            for pause in range(40):
                with self.subTest(first=first, pause=pause):
                    self.fake.state['releases'] = []
                    self.quiet(self.attach, SERVER)
                    results = self.two(first, second, pause)
                    self.assertIn(True, results.values(), results)
                    self.assertLessEqual(set(results.values()), {True, False}, results)
                    self.assert_whole_and_public()
            self.assertGreater(pause, self.calls_of_first, 'control: the last pause is behind the last call')

    def test_three_that_start_at_the_same_moment_in_any_order(self):
        """As if the queue of the workflows did nothing at all."""
        drafts = set()
        for seed in range(150):
            with self.subTest(seed=seed):
                self.fake.state.update(releases=[], calls=[])
                results = self.side_by_side({n: lambda gh, n=n: self.job(n, gh=gh) for n in (WINDOWS, LINUX, SERVER)},
                                            random.Random(seed).choice)
                self.assertIn(True, results.values(), results)
                self.assertLessEqual(set(results.values()), {True, False}, results)
                self.assert_whole_and_public()
                drafts.add(sum(c.startswith('api repos/o/r/releases -X POST') for c in self.fake.state['calls']))
        self.assertIn(3, drafts, 'control: three drafts were made in some of the runs')


class Cancelled(Case):
    """GitHub ends a job: while it waits for its turn (without `queue: max` it does that to the second of two that
    wait), or in the middle. Nothing half-made is public, and the job run again finishes the page."""

    class Stopped(BaseException):
        pass

    def stopped_at(self, number, name):
        """Run the job of `name` until its call `number`. True when it was stopped, False when it ended before."""
        calls = itertools.count()

        def stop(_call):
            if next(calls) == number:
                raise self.Stopped
        self.fake.before = stop
        try:
            self.quiet(self.job, name)
            return False
        except self.Stopped:
            return True
        finally:
            self.fake.before = lambda call: None

    def test_a_job_that_never_got_its_turn(self):
        for name in (WINDOWS, LINUX, SERVER):
            with self.subTest(name):
                self.fake.state['releases'] = []
                for other in {WINDOWS, LINUX, SERVER} - {name}:
                    self.assertFalse(self.quiet(self.job, other))
                self.assertEqual((len(self.releases), self.fake.public()), (1, []))
                self.assertTrue(self.quiet(self.job, name))
                self.assert_whole_and_public()

    def test_a_job_that_is_stopped_at_any_call(self):
        for name in (WINDOWS, LINUX, SERVER):
            others = [n for n in (WINDOWS, LINUX, SERVER) if n != name]
            for first in (True, False):
                stopped = True
                for number in range(60):
                    with self.subTest(name=name, first=first, number=number):
                        self.fake.state['releases'] = []
                        for other in others if not first else ():
                            self.quiet(self.job, other)
                        stopped = self.stopped_at(number, name)
                        if self.fake.public():
                            self.assert_whole_and_public()
                        for again in [name, *(others if first else ())]:
                            answer = self.quiet(self.job, again)
                        self.assertTrue(answer)
                        self.assert_whole_and_public()
                    if not stopped:
                        break
                self.assertFalse(stopped, 'control: the last round is behind the last call')
                self.assertGreater(number, 10, 'control: it was stopped in the middle')


class SecondDraft(Case):
    def draft(self, number, **more):
        self.releases.append({'id': number, 'tag_name': TAG, 'name': 'x', 'draft': True, 'prerelease': True, 'body': '',
                              'assets': [], 'html_url': f'https://example.org/releases/{number}',
                              'upload_url': f'https://uploads.example.org/{number}/assets{{?name,label}}', **more})

    def test_two_drafts_stop_the_job_before_it_uploads(self):
        self.draft(7), self.draft(8)
        self.red('has 2 drafts: https://example.org/releases/7, https://example.org/releases/8', self.attach, LINUX)
        self.red('has 2 drafts', self.finish)
        self.assertEqual([r['assets'] for r in self.releases], [[], []])

    def test_a_draft_that_appears_beside_ours_and_stays_stops_the_job(self):
        def appear(call):
            if call.endswith('releases -X POST --input -'):
                self.draft(9000)
        self.fake.before = appear
        self.red('has 2 drafts', self.attach, LINUX)

    def test_our_own_newer_draft_goes_when_an_older_one_appears(self):
        def appear(call):
            if call.endswith('releases -X POST --input -'):
                self.draft(7)
        self.fake.before = appear
        self.quiet(self.attach, LINUX)
        self.assertEqual([r['id'] for r in self.releases], [7])
        self.assertEqual(len(self.releases[0]['assets']), 2)

    def test_the_answer_of_the_creation_is_lost(self):
        run = self.fake.run

        def lossy(argv, **more):
            done = run(argv, **more)
            return subprocess.CompletedProcess(argv, 1, b'', b'timeout') if 'POST' in argv else done
        self.gh.runner = lossy
        self.quiet(self.attach, LINUX)
        self.assertEqual(len(self.releases), 1)

    def test_a_draft_that_a_person_prepared_is_used_with_its_text(self):
        self.draft(7, body='My own text')
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.job, name)
        self.assertEqual((len(self.releases), self.releases[0]['draft'], self.releases[0]['body']), (1, False, 'My own text'))


class TheText(Case):
    def body(self):
        return self.releases[0]['body']

    def test_the_placeholder_gives_way_and_our_own_text_too(self):
        self.quiet(self.attach, LINUX)
        self.assertEqual(release_draft.text_state(self.body()), 'placeholder')
        self.quiet(self.attach, WINDOWS)
        self.assertIn('這一版的說明', self.body())
        self.quiet(self.attach, WINDOWS, '2', notes='Another size')
        self.assertIn('Another size', self.body())
        self.assertNotIn('這一版的說明', self.body())
        self.quiet(self.attach, SERVER)
        self.assertIn('Another size', self.body())

    def test_an_edited_text_stays(self):
        self.quiet(self.attach, WINDOWS)
        for edited in (self.body().replace('說明', '介紹'), 'All new', self.body() + '\nOne more line'):
            self.releases[0]['body'] = edited
            self.quiet(self.attach, WINDOWS, '2')
            self.assertEqual(self.body(), edited)
            self.assertIn('stays', self.out.getvalue())
        for name in (LINUX, SERVER):
            self.quiet(self.job, name)
        self.assertEqual((self.body(), self.releases[0]['draft']), (edited, False))

    def test_publishing_sends_nothing_but_that(self):
        sent = []
        run = self.fake.run

        def note(argv, input=None, **more):
            if 'PATCH' in argv:
                sent.append(json.loads(input))
            return run(argv, input=input, **more)
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.attach, name)
        self.releases[0]['name'] = 'My title'
        self.gh.runner = note
        self.assertTrue(self.finish())
        self.assertEqual([set(body) for body in sent], [{'draft', 'tag_name'}])     # no text and no title
        self.assertEqual(self.releases[0]['name'], 'My title')

    def test_what_a_browser_does_to_a_text_is_no_edit(self):
        text = release_draft.stamp('a \nb\n')
        self.assertEqual(release_draft.text_state(text), 'text')
        self.assertEqual(release_draft.text_state(text.replace('\n', '\r\n').rstrip()), 'text')
        self.assertEqual(release_draft.text_state(text.replace('b', 'c')), 'edited')
        self.assertEqual(release_draft.text_state(None), 'empty')
        self.assertEqual(release_draft.text_state(release_draft.PLACEHOLDER), 'placeholder', 'also without its last line')

    def test_a_page_without_a_text_is_not_published(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.attach, name)
        self.releases[0]['body'] = ''
        self.red('has no text yet', self.finish)
        self.assertEqual(self.fake.public(), [])


class TheFiles(Case):
    def test_not_the_files_of_the_list(self):
        files = self.files(SERVER)
        self.red(f"Missing: ['{os.path.basename(files[2])}']", self.attach, SERVER, files=files[:2] + files[3:])
        extra = os.path.join(self.tmp, 'notes.txt')
        open(extra, 'w').close()
        self.red("unknown: ['notes.txt']", self.attach, SERVER, files=[*files, extra])
        self.assertEqual(self.fake.state['calls'], [], 'before any call')

    def test_the_sums_that_the_build_wrote_have_to_fit(self):
        files = self.files(LINUX)
        sums = os.path.join(self.tmp, SUMS[LINUX])
        for text, why in ((f'{"a" * 64}  {os.path.basename(files[0])}\n', 'another SHA-256'),
                          (f'{"a" * 64}  other\n', 'names files that are not here'), ('nonsense\n', 'not a line')):
            with open(sums, 'w') as f:
                f.write(text)
            self.red(why, self.attach, LINUX, files=[*files, sums])
        self.assertEqual(self.releases, [])

    def test_the_files_are_those_that_were_tested(self):
        files = self.files(WINDOWS)
        tested = [f'{release_draft.sha256(f)}  out/{os.path.basename(f)}' for f in files if not f.endswith('-src.zip')]
        jfk = f'{"b" * 64}  wcpp-out/samples/jfk.wav'
        self.red('no test names these files', self.attach, WINDOWS, tested='')
        self.red('no test names these files', self.attach, WINDOWS, tested='\n'.join([*tested[1:], jfk]))
        self.red('another SHA-256', self.attach, WINDOWS, tested='\n'.join(['a' * 64 + tested[0][64:], *tested[1:]]))
        self.assertEqual(self.releases, [])
        self.quiet(self.attach, WINDOWS, tested='\n'.join(['', *tested, jfk, '']))
        self.assertEqual(len(self.releases[0]['assets']), 6)

    def test_the_files_go_up_at_the_same_time_and_the_sums_alone(self):
        together = threading.Barrier(4)
        real, running, seen = self.gh.upload, set(), {}
        files = self.files(WINDOWS)
        first = {os.path.basename(f) for f in files[:4]}

        def upload(page, path):
            name = os.path.basename(path)
            running.add(name)
            if name in first:
                together.wait(30)               # breaks unless four are here at once
            seen[name] = set(running)
            real(page, path)
            running.discard(name)
        with mock.patch.object(self.gh, 'upload', upload):
            self.attach(WINDOWS, files=files)
        self.assertEqual(seen['SHA256SUMS.txt'], {'SHA256SUMS.txt'})
        self.assertEqual(len(seen), 6)

    def test_an_upload_that_breaks_in_the_middle_is_done_again(self):
        self.fake.break_upload['whisper-server-gateway-0.6.0.spdx.json'] = 2
        self.quiet(self.attach, SERVER)
        self.assertEqual({a['state'] for a in self.releases[0]['assets']}, {'uploaded'})
        self.assertEqual(len(self.releases[0]['assets']), 5)

    def test_an_upload_that_stays_broken_leaves_no_sums_and_the_next_run_repairs_it(self):
        self.quiet(self.attach, WINDOWS), self.quiet(self.attach, LINUX)
        name = 'whisper-server-gateway-0.6.0.spdx.json'
        self.fake.break_upload[name] = 3
        self.red(f"not uploaded: ['{name}'", self.attach, SERVER)
        self.assertNotIn(SUMS[SERVER], self.fake.names())
        self.assertFalse(self.finish())
        self.assertEqual(self.fake.public(), [])
        self.assertTrue(self.quiet(self.job, SERVER))
        self.assert_whole_and_public()

    def test_the_sums_themselves_break(self):
        self.quiet(self.attach, WINDOWS), self.quiet(self.attach, SERVER)
        self.fake.break_upload[SUMS[LINUX]] = 3
        self.red('not uploaded', self.attach, LINUX)
        self.assertFalse(self.finish())
        self.assertTrue(self.quiet(self.job, LINUX))

    def test_a_part_that_changes_loses_its_sums_first(self):
        self.quiet(self.attach, SERVER)
        self.fake.state['calls'].clear()
        sums = self.asset(SUMS[SERVER])['id']
        self.quiet(self.attach, SERVER, '2')
        gone = [c for c in self.fake.state['calls'] if 'DELETE' in c]
        self.assertIn(f'assets/{sums} ', gone[0])
        self.assertEqual(len(gone), 5)
        self.assertIn('of build 2', self.content('whisper-server-compose-0.6.0.tar.gz'))

    def test_one_file_that_is_gone_takes_the_sums_with_it(self):
        self.quiet(self.attach, SERVER)
        self.releases[0]['assets'].remove(self.asset('whisper-server-compose-0.6.0.tar.gz'))
        self.fake.state['calls'].clear()
        self.quiet(self.attach, SERVER)
        order = [c for c in self.fake.state['calls'] if 'DELETE' in c or 'upload' in c]
        self.assertEqual(['DELETE' in c for c in order], [True, False, False])

    def test_a_public_file_is_never_replaced(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.job, name)
        before = json.dumps(self.releases)
        self.red('A public file is never replaced', self.attach, LINUX, '2')
        self.assertEqual(json.dumps(self.releases), before)

    def test_the_page_becomes_public_while_a_job_begins_to_replace(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.attach, name)

        def publish(call):
            if call.endswith(f'releases/{self.releases[0]["id"]}'):
                self.releases[0]['draft'] = False
        self.fake.before = publish
        self.red('A public file is never replaced', self.attach, LINUX, '2')
        self.assertIn('of build 1', self.content('WhisperNib-0.6.0-x86_64.AppImage'))


class TheLook(Case):
    """What `finish` refuses. The draft is complete before each test spoils one thing."""

    def setUp(self):
        super().setUp()
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.attach, name)

    def tearDown(self):
        self.assertEqual(self.fake.public(), [])

    def test_a_missing_file(self):
        self.releases[0]['assets'].remove(self.asset('WhisperNib-0.6.0-app.msi'))
        self.red('WhisperNib-0.6.0-app.msi is not on the page', self.finish)

    def test_a_file_with_another_checksum(self):
        self.spoil('WhisperNib-0.6.0-app.msi', 'other bytes')
        self.red('WhisperNib-0.6.0-app.msi is not the file that SHA256SUMS.txt names', self.finish)

    def test_a_file_that_is_not_uploaded_to_the_end(self):
        self.asset('WhisperNib-0.6.0-app.msi')['state'] = 'starter'
        self.red('WhisperNib-0.6.0-app.msi is not the file', self.finish)

    def test_sums_that_name_less(self):
        text = self.content(SUMS[WINDOWS]).splitlines(keepends=True)
        self.spoil(SUMS[WINDOWS], ''.join(t for t in text if '-app.msi' not in t))
        self.red('SHA256SUMS.txt does not name WhisperNib-0.6.0-app.msi', self.finish)

    def test_sums_that_name_more_or_nonsense(self):
        text = self.content(SUMS[WINDOWS])
        self.spoil(SUMS[WINDOWS], text + f'{"a" * 64}  more.msi\n')
        self.red('names more.msi, which the list does not have', self.finish)
        self.spoil(SUMS[WINDOWS], text + 'nonsense\n')
        self.red('not a line of a checksum file', self.finish)

    def test_a_file_that_nobody_knows(self):
        path = os.path.join(self.tmp, 'left.txt')
        open(path, 'w').close()
        self.fake.put(self.releases[0], path)
        self.red("no part knows: ['left.txt']", self.finish)

    def test_the_chart_counts_when_it_is_there(self):
        path = os.path.join(self.tmp, 'whisper-server-0.6.0.tgz')
        with open(path, 'w') as f:
            f.write('chart')
        self.fake.put(self.releases[0], path)
        self.red('whisper-server-0.6.0.tgz is on the page and not in SHA256SUMS-server.txt', self.finish)
        self.quiet(self.attach, SERVER, files=[*self.files(SERVER), path])
        self.assertEqual(release_draft.look(self.gh, self.releases[0], release_draft.parts_of(TAG), COMMIT), ({}, {}, []))
        self.quiet(self.attach, SERVER)                 # the switch is off again: the chart goes
        self.assertNotIn('whisper-server-0.6.0.tgz', self.fake.names())

    def test_a_part_of_another_commit(self):
        self.spoil(SUMS[LINUX], self.content(SUMS[LINUX]).replace(COMMIT, OLD))
        self.assertFalse(self.finish())
        self.assertIn(f'linux: its files are of commit {OLD}', self.out.getvalue())
        self.spoil(SUMS[LINUX], self.content(SUMS[LINUX]).split('\n', 1)[1])
        self.assertFalse(self.finish())
        self.assertIn('(none named)', self.out.getvalue())

    def test_a_tag_that_is_gone_or_moved(self):
        del self.fake.state['tags'][TAG]
        self.red('is gone', self.finish)
        self.assertNotIn(TAG, self.fake.state['tags'], 'GitHub would have made it on main')
        self.fake.state['tags'][TAG] = OLD
        self.red(f'points to {OLD}', self.finish)

    def test_a_tag_that_goes_during_the_look(self):
        self.fake.before = lambda call: self.fake.state['tags'].pop(TAG, None) if 'octet-stream' in call else None
        self.red('is gone', self.finish)


class MovedTag(Case):
    def test_the_old_run_puts_nothing_there(self):
        self.red('points to', self.attach, LINUX, commit=OLD)
        self.assertEqual(self.releases, [])

    def test_a_tag_that_moves_during_the_upload_leaves_no_sums(self):
        self.fake.before = lambda call: self.fake.state['tags'].update({TAG: OLD}) if 'upload' in call else None
        self.red('points to', self.attach, LINUX)
        self.assertNotIn(SUMS[LINUX], self.fake.names())

    def test_the_new_runs_replace_the_files_of_the_old_commit(self):
        for name in (WINDOWS, LINUX, SERVER):
            self.quiet(self.attach, name)
        self.fake.state['tags'][TAG] = OLD              # here the new one
        self.assertFalse(self.quiet(self.job, SERVER, '2', OLD))
        self.assertFalse(self.quiet(self.job, WINDOWS, '2', OLD))
        self.assertEqual(self.fake.public(), [])
        self.assertTrue(self.quiet(self.job, LINUX, '2', OLD))
        self.assert_whole_and_public(OLD)


class ByHand(Case):
    def publish(self, *without):
        return self.finish(by_hand=True, without=without)

    def test_without_a_platform_which_follows_later(self):
        self.quiet(self.attach, WINDOWS), self.quiet(self.attach, SERVER)
        self.red('linux: SHA256SUMS-linux.txt is not there', self.publish)
        self.assertEqual(self.fake.public(), [])
        self.assertTrue(self.publish(LINUX))
        self.assertEqual(len(self.fake.public()), 1)
        self.assertNotIn(SUMS[LINUX], self.fake.names())
        self.assertTrue(self.quiet(self.job, LINUX))
        self.assert_whole_and_public()

    def test_what_a_broken_upload_left_is_not_published(self):
        self.quiet(self.attach, WINDOWS), self.quiet(self.attach, SERVER)
        self.fake.put(self.releases[0], self.files(LINUX)[0])
        self.publish(LINUX)
        self.assertNotIn('WhisperNib-0.6.0-x86_64.AppImage', self.fake.names())
        self.assertEqual(len(self.fake.names()), 11)

    def test_the_text_that_still_names_the_missing_file(self):
        self.quiet(self.attach, WINDOWS, notes='Get WhisperNib-0.6.0-x86_64.AppImage'), self.quiet(self.attach, SERVER)
        self.publish(LINUX)
        self.assertIn('::warning::The text of the page still names files of linux', self.out.getvalue())

    def test_the_others_are_checked_as_strictly(self):
        self.quiet(self.attach, WINDOWS), self.quiet(self.attach, SERVER)
        self.spoil('WhisperNib-0.6.0-app.msi', 'other bytes')
        self.red('WhisperNib-0.6.0-app.msi is not the file', self.publish, LINUX)
        self.assertEqual(self.fake.public(), [])

    def test_what_it_refuses(self):
        self.quiet(self.attach, LINUX), self.quiet(self.attach, SERVER)
        self.red('has no text yet', self.publish, WINDOWS)          # the placeholder
        self.quiet(self.attach, WINDOWS)
        self.red("['linux'] is complete", self.publish, LINUX)
        self.red('--without takes some of', self.publish, 'mac')
        self.red('--without takes some of', self.publish, WINDOWS, LINUX, SERVER)
        self.assertEqual(self.fake.public(), [])
        self.assertTrue(self.publish())

    def test_there_is_no_draft(self):
        self.red('has no page yet', self.publish)

    def test_a_draft_that_lost_its_tag_is_named_and_no_second_one_is_made(self):
        self.attach(WINDOWS)
        number = self.releases[0]['id']
        self.fake.api('PATCH', f'releases/{number}', {'body': 'by another program'}, [])
        self.assertEqual(self.releases[0]['tag_name'], f'untagged-{number}')
        for job in (self.finish, self.publish, lambda: self.attach(LINUX)):
            self.red(f'gh api -X PATCH repos/o/r/releases/{number} -f tag_name={TAG}', job)
        self.assertEqual(len(self.releases), 1)
        # the command that it prints
        self.fake.api('PATCH', f'releases/{number}', {'tag_name': TAG}, [])
        self.assertFalse(self.finish())

    def test_a_draft_of_another_version_without_a_tag_is_not_ours(self):
        self.attach(WINDOWS)
        self.releases[0].update(tag_name='untagged-1', name='WhisperNib 0.5.9')
        self.red('has no page yet', self.finish)


class TheUpdateButton(Case):
    """What the program offers, from the list that GitHub gives without a login, and from one with the draft in
    it. 0.4.3 and 0.5.0 have the same `pick_update` (compared on 2026-12-30)."""

    def offers(self, releases):
        found = {}
        for variant in ('app', 'appimage'):
            update = updater.pick_update(releases, '0.5.0', 'q8_0' if variant == 'app' else variant)
            found[variant] = update and update.version
        return found

    def everything(self):
        """With the draft, as somebody who may write sees it."""
        return [self.fake.shown(r) for r in self.releases]

    def test_nothing_before_the_page_is_public(self):
        nothing = {'app': None, 'appimage': None}
        for name in (LINUX, WINDOWS, SERVER):
            self.quiet(self.attach, name)
            self.assertEqual(self.offers(self.fake.public()), nothing)
            self.assertEqual(self.offers(self.everything()), nothing)
        self.assertTrue(self.finish())
        self.assertEqual(self.offers(self.fake.public()), {'app': VERSION, 'appimage': VERSION})

    def test_a_page_without_linux_and_then_with_it(self):
        for name in (WINDOWS, SERVER):
            self.quiet(self.attach, name)
        self.finish(by_hand=True, without=[LINUX])
        self.assertEqual(self.offers(self.fake.public()), {'app': VERSION, 'appimage': None})
        self.quiet(self.attach, LINUX)
        self.assertEqual(self.offers(self.fake.public()), {'app': VERSION, 'appimage': VERSION})

    def test_a_page_without_windows(self):
        for name in (LINUX, SERVER):
            self.quiet(self.attach, name)
        self.releases[0]['body'] = 'Linux only'
        self.finish(by_hand=True, without=[WINDOWS])
        self.assertEqual(self.offers(self.fake.public()), {'app': None, 'appimage': VERSION})


class TheList(unittest.TestCase):
    """PARTS is what the workflows upload."""

    def test_windows(self):
        part = release_draft.parts_of(TAG)[WINDOWS]
        self.assertEqual({f'out/{n}' for n in part.files}, set(ci.release_assets(VERSION, False)))
        run = next(s['run'] for s in workflow('windows-msi.yml')['jobs']['release']['steps']
                   if s['name'].startswith('Publish'))
        self.assertIn('release_draft.py attach windows --notes build/notes.md @assets out/SHA256SUMS.txt', run)

    def test_the_names_that_the_program_looks_for(self):
        parts = release_draft.parts_of(TAG)
        self.assertIn(updater.renamed_msi_asset_name(VERSION, 'app'), parts[WINDOWS].files)
        self.assertEqual(parts[LINUX].files, (updater.appimage_asset_name(VERSION),))
        self.assertEqual((parts[WINDOWS].sums, parts[LINUX].sums), (updater.SUMS_NAME, updater.APPIMAGE_SUMS_NAME))

    def test_the_old_tag_name_has_no_appimage(self):
        self.assertEqual(list(release_draft.parts_of('win-v0.6.0')), [WINDOWS, SERVER])
        self.assertEqual(workflow('linux-appimage.yml')[True]['push']['tags'], ['v*'])
        for tag in ('main', 'v0.6', 'v0.6.0-beta.1'):
            with self.assertRaises(release_draft.Red):
                release_draft.parts_of(tag)

    def test_the_sums_are_read_by_sha256sum_and_by_ci_py(self):
        text = f'# commit {COMMIT}\n{hashlib.sha256(b"x").hexdigest()}  f\n'
        with tempfile.TemporaryDirectory() as tmp:
            for name, content in (('f', 'x'), ('sums', text)):
                with open(os.path.join(tmp, name), 'w') as f:
                    f.write(content)
            if shutil.which('sha256sum'):
                self.assertEqual(subprocess.run(['sha256sum', '--strict', '-c', 'sums'], cwd=tmp, capture_output=True).returncode, 0)
        self.assertEqual(list(ci.parse_sums(text)), ['f'])


JOBS = {'windows-msi.yml': 'release', 'linux-appimage.yml': 'release', 'server.yml': 'release-assets',
        'release-page.yml': 'publish'}


@unittest.skipUnless(shutil.which('bash'), 'needs bash')
class TheWorkflows(Case):
    def steps(self, name):
        return [s for s in workflow(name)['jobs'][JOBS[name]]['steps'] if 'tools/release_draft.py' in s.get('run', '')]

    def test_the_publishing_jobs_take_turns_and_only_they_may_write(self):
        for name, publishing in JOBS.items():
            with self.subTest(name):
                doc = workflow(name)
                self.assertEqual(doc['permissions'], {'contents': 'read'})
                self.assertEqual([j for j, job in doc['jobs'].items()
                                  if (job.get('permissions') or {}).get('contents') == 'write'], [publishing])
                self.assertEqual(doc['jobs'][publishing]['concurrency'],
                                 {'group': 'release-page-${{ github.ref_name }}', 'queue': 'max'})
                for step in self.steps(name):
                    self.assertEqual(step['env']['TAG'], '${{ github.ref_name }}')
                    # never github.sha, which may be the id of an annotated tag and not of its commit
                    self.assertEqual(step['env']['COMMIT'], '${{ needs.version.outputs.commit }}' if name == 'windows-msi.yml'
                                     else '${{ steps.commit.outputs.sha }}')
                if name != 'windows-msi.yml':
                    steps = doc['jobs'][publishing]['steps']
                    at = next(i for i, s in enumerate(steps) if s.get('id') == 'commit')
                    self.assertEqual(steps[at]['run'], 'echo "sha=$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"')
                    self.assertNotIn('if', steps[at])
                    self.assertTrue(any(s.get('uses', '').startswith('actions/checkout@') for s in steps[:at]))
                    self.assertLess(at, steps.index(self.steps(name)[0]))

    def test_each_job_attaches_and_then_finishes_and_says_whether_the_page_is_public(self):
        for name in list(JOBS)[:3]:
            with self.subTest(name):
                attach, finish = self.steps(name)
                job = workflow(name)['jobs'][JOBS[name]]
                self.assertEqual(job['steps'][-1], finish)
                self.assertRegex(attach['run'], r'release_draft\.py attach (windows|linux|server) ')
                self.assertRegex(finish['run'], r'^python3? tools/release_draft\.py finish$')
                self.assertEqual((finish['id'], job['outputs']['public']), ('page', '${{ steps.page.outputs.public }}'))
                self.assertEqual(attach.get('if'), finish.get('if'))
                self.assertNotIn('continue-on-error', str(job))

    def test_no_other_way_to_the_page(self):
        for name in sorted(os.listdir(os.path.join(REPO, '.github', 'workflows'))):
            for job in workflow(name)['jobs'].values():
                for step in job.get('steps', []):
                    self.assertNotRegex(str(step.get('run', '')), r'gh release (create|edit|upload|delete)', name)

    def test_by_hand(self):
        doc = workflow('release-page.yml')
        self.assertEqual(list(doc[True]), ['workflow_dispatch'])
        (step,) = self.steps('release-page.yml')
        self.assertEqual(step['env']['WITHOUT'], '${{ inputs.without }}')
        self.assertNotIn('${{', step['run'])

    def script(self, step, **env):
        """Run a step of a workflow in a folder of its own with `gh` played by the stand-in."""
        state = os.path.join(self.tmp, 'state.json')
        if not os.path.exists(state):
            with open(state, 'w') as f:
                json.dump(self.fake.state, f)
        tools = os.path.join(self.tmp, 'bin')
        os.makedirs(tools, exist_ok=True)
        with open(os.path.join(tools, 'gh'), 'w') as f:
            f.write(f'#!/bin/sh\nexec "{sys.executable}" "{fake_github_releases.__file__}" "{state}" "$@"\n')
        with open(os.path.join(tools, 'sleep'), 'w') as f:
            f.write('#!/bin/sh\n')
        for name in ('gh', 'sleep'):
            os.chmod(os.path.join(tools, name), 0o755)
        work = os.path.join(self.tmp, 'work')
        os.makedirs(work, exist_ok=True)
        if not os.path.exists(os.path.join(work, 'tools')):
            os.symlink(os.path.join(REPO, 'tools'), os.path.join(work, 'tools'))
        output = os.path.join(self.tmp, 'output')
        open(output, 'w').close()
        done = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', step['run']], cwd=work,
                              capture_output=True, text=True, timeout=120, env={
                                  'PATH': tools + os.pathsep + os.environ['PATH'], 'TAG': TAG, 'COMMIT': COMMIT,
                                  'GITHUB_REPOSITORY': 'o/r', 'GITHUB_OUTPUT': output, 'VERSION': VERSION,
                                  'PYTHONDONTWRITEBYTECODE': '1', **env})
        with open(state) as f:
            self.fake.state = json.load(f)
        with open(output) as f:
            return done, f.read()

    def test_the_scripts_of_linux_and_server_and_by_hand(self):
        self.quiet(self.attach, WINDOWS)
        out = os.path.join(self.tmp, 'work', 'out')
        shutil.copytree(os.path.dirname(self.files(LINUX)[0]), out)
        image = os.path.join(out, 'WhisperNib-0.6.0-x86_64.AppImage')
        attach, _ = self.steps('linux-appimage.yml')
        with open(os.path.join(out, 'SHA256SUMS-linux.txt'), 'w') as f:
            f.write(f'{release_draft.sha256(image)}  {os.path.basename(image)}\n')
        done, _ = self.script(attach, SHA256='a' * 64)
        self.assertNotEqual(done.returncode, 0, 'not the tested file')
        done, _ = self.script(attach, SHA256=release_draft.sha256(image))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

        release = os.path.join(self.tmp, 'runner', 'release')
        shutil.copytree(os.path.dirname(self.files(SERVER)[0]), release)
        with open(os.path.join(release, 'SHA256SUMS-server.txt'), 'w') as f:
            archive = os.path.join(release, 'whisper-server-compose-0.6.0.tar.gz')
            f.write(f'{release_draft.sha256(archive)}  {os.path.basename(archive)}\n')
        (by_hand,) = self.steps('release-page.yml')
        done, _ = self.script(by_hand, WITHOUT='linux')
        self.assertEqual(done.returncode, 1)
        self.assertIn('::error::', done.stdout)
        attach, finish = self.steps('server.yml')
        done, _ = self.script(attach, RUNNER_TEMP=os.path.join(self.tmp, 'runner'))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.fake.public(), [])
        done, output = self.script(finish)
        self.assertEqual((done.returncode, output), (0, 'public=true\n'), done.stdout + done.stderr)
        self.assert_whole_and_public()

    def test_the_command_line(self):
        output = os.path.join(self.tmp, 'out')
        env = {'TAG': TAG, 'COMMIT': COMMIT, 'GITHUB_OUTPUT': output, 'GITHUB_STEP_SUMMARY': ''}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.update({k: v}) for k, v in old.items()])
        self.assertEqual(self.quiet(release_draft.main, ['attach', LINUX, *self.files(LINUX)], self.gh), 0)
        self.assertEqual(self.quiet(release_draft.main, ['finish'], self.gh), 0)
        with open(output) as f:
            self.assertEqual(f.read(), 'public=false\n')
        self.assertEqual(self.quiet(release_draft.main, ['publish', '--without', 'windows, server'], self.gh), 1)
        self.assertIn('::error::', self.out.getvalue())                 # the placeholder
        os.environ['COMMIT'] = 'main'
        self.assertEqual(self.quiet(release_draft.main, ['finish'], self.gh), 1)

    def test_the_tool_needs_the_standard_library_only(self):
        result = subprocess.run([sys.executable, '-I', '-S', '-B', release_draft.__file__, '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


class TheDocuments(unittest.TestCase):
    def test_they_name_the_command_and_the_parts(self):
        with open(os.path.join(REPO, 'docs', 'server-release.md'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('gh workflow run release-page.yml --ref', text)
        for name in release_draft.PARTS:
            self.assertRegex(text, rf'`{re.escape(name)}`')


if __name__ == '__main__':
    unittest.main()
