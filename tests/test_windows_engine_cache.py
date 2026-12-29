# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#539, the cache of whisper.cpp's build in windows-msi.yml (the job `engine`): its key changes with
everything that decides the build, main makes it, and nobody else writes what main reads.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import hashlib
import re
import shutil
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(REPO, '.github', 'workflows')
SCRIPT = 'packaging/windows/build-whispercpp.ps1'
ONLY_THE_CACHE = "github.event_name == 'workflow_dispatch' || github.ref_type == 'tag'"
NOT_REUSED = "needs.reuse.outputs.reuse != 'true'"       # the job `reuse`, tests/test_reuse_run.py


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


def hash_files(root, patterns):
    """As GitHub's hashFiles(): the SHA-256 over the SHA-256 of each file that a pattern names."""
    names = sorted({p for pattern in patterns for p in glob.glob(os.path.join(root, pattern))})
    if not names:
        return ''
    total = hashlib.sha256()
    for name in names:
        with open(name, 'rb') as f:
            total.update(hashlib.sha256(f.read()).digest())
    return total.hexdigest()


def key_of(expression, env, tools, root):
    """The key that the expression gives. An expression of an unknown shape is an error."""
    def value(match):
        inner = match.group(1).strip()
        if inner == 'steps.tools.outputs.digest':
            return tools
        if m := re.fullmatch(r'env\.(\w+)', inner):
            return str(env[m.group(1)])
        if m := re.fullmatch(r"hashFiles\(('[^']+'(?:, '[^']+')*)\)", inner):
            return hash_files(root, re.findall(r"'([^']+)'", m.group(1)))
        raise ValueError(inner)
    return re.sub(r'\$\{\{(.*?)\}\}', value, expression)


class EngineCache(unittest.TestCase):
    def setUp(self):
        self.text = read('.github', 'workflows', 'windows-msi.yml')
        self.doc = yaml.safe_load(self.text)
        self.on = self.doc[True]            # YAML 1.1 reads the key `on` as a boolean
        self.jobs = self.doc['jobs']
        self.steps = self.jobs['engine']['steps']
        self.script = read(*SCRIPT.split('/'))
        self.restore = self.step('Restore whisper.cpp build')
        self.save = self.step('Save whisper.cpp build')
        self.files = re.findall(r"'([^']+)'", self.restore['with']['key'])

    def step(self, name):
        found = [s for s in self.steps if s['name'] == name]
        self.assertEqual(len(found), 1, name)
        return found[0]

    # -- what decides the build ---------------------------------------------------------------

    def pins(self):
        """The pins that decide the build: each parameter of the script that comes from the
        environment, and the SDK that the step before it installs."""
        block = self.script[self.script.index('\nparam('):self.script.index('\n)\n')]
        found = re.findall(r'= \$env:(\w+)', block)
        self.assertGreaterEqual(len(found), 4, 'control: the parameters were read')
        sdk = self.step('Install Vulkan SDK')['with']['vulkan_version']
        return found + [re.fullmatch(r'\$\{\{ env\.(\w+) \}\}', sdk).group(1)]

    def test_the_key_changes_with_everything_that_decides_the_build(self):
        env, expression = dict(self.doc['env']), self.restore['with']['key']
        with tempfile.TemporaryDirectory() as root:
            for pattern in self.files:
                for path in glob.glob(os.path.join(REPO, pattern)):
                    target = os.path.join(root, os.path.relpath(path, REPO))
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    shutil.copyfile(path, target)

            def key(tools='a', **changed):
                return key_of(expression, {**env, **changed}, tools, root)

            before = key()
            self.assertEqual(key(), before, 'control: nothing changed')
            self.assertEqual(key(PYTHON_VERSION='x'), before, 'control: not part of this build')
            for name in self.pins():
                self.assertNotEqual(key(**{name: 'x'}), before, name)
            self.assertNotEqual(key(tools='b'), before, "the runner's compiler")
            patches = os.path.join(root, 'packaging', 'whisper.cpp', 'patches')
            first = os.path.join(patches, sorted(os.listdir(patches))[0])
            for path in (first, os.path.join(root, SCRIPT),
                         os.path.join(root, 'packaging', 'windows', 'whisper-server.manifest')):
                with open(path, 'ab') as f:
                    f.write(b' ')
                self.assertNotEqual(key(), before, path)
                before = key()
            shutil.copyfile(first, os.path.join(patches, '9999-another.patch'))
            self.assertNotEqual(key(), before, 'one patch more')
            before = key()
            os.remove(first)
            self.assertNotEqual(key(), before, 'one patch less')
        self.assertNotIn(',', before, 'GitHub refuses a key with a comma')
        self.assertLessEqual(len(before), 512, "GitHub's limit for a key")

    def test_the_script_reads_no_other_file_and_no_other_variable(self):
        """What is new here has to go into the key, and then into this list."""
        self.assertEqual(re.findall(r"Join-Path \$PSScriptRoot '([^']+)'", self.script),
                         ['..\\whisper.cpp\\patches', 'whisper-server.manifest'])
        self.assertEqual(self.script.count('$PSScriptRoot'), 2)
        self.assertEqual(set(re.findall(r'\$env:(\w+)', self.script)) - set(self.pins()),
                         {'RUNNER_TEMP', 'NUMBER_OF_PROCESSORS', 'SystemRoot'})
        self.assertEqual(set(self.files), {SCRIPT, 'packaging/windows/whisper-server.manifest',
                                           'packaging/whisper.cpp/patches/*.patch'})
        # a switch given here would change the build and not the key
        self.assertEqual(self.step('Build whisper.cpp (Vulkan, all CPU variants)')['run'],
                         './packaging/windows/build-whispercpp.ps1 -Out wcpp-out')

    def test_the_runners_tools_are_named_by_the_script_that_uses_them(self):
        tools = self.step("Name the runner's tools that decide the build")
        self.assertEqual(tools['id'], 'tools')
        self.assertNotIn('if', tools)
        self.assertIn('build-whispercpp.ps1 -NameTools', tools['run'])
        self.assertLess(self.steps.index(tools), self.steps.index(self.restore))
        named = re.search(r'\n    "(msvc [^\n]+)"\n    return\n', self.script).group(1)
        for part in ('$msvc', '$($redist.Name)', '$sdks', '$($mt.FullName)', '$cmake'):
            self.assertIn(part, named)
        # found once: what is named is what the build takes
        for name in ('redist', 'mt', 'vs'):
            self.assertEqual(len(re.findall(rf'(?m)^\${name} = ', self.script)), 1, name)
        self.assertLess(self.script.index('if ($NameTools) {'), self.script.index("Step \"whisper.cpp $Tag\""))

    # -- who makes it, who writes it ------------------------------------------------------------

    def test_main_makes_it_when_an_input_of_the_key_changes_and_twice_a_week(self):
        self.assertEqual(self.on['push']['branches'], ['main'])
        self.assertEqual(set(self.on['push']['paths']), set(self.files) | {'.github/workflows/windows-msi.yml'})
        self.assertEqual(len(self.on['schedule']), 1)
        self.assertRegex(self.on['schedule'][0]['cron'], r'^\d+ \d+ \* \* 1,4$')
        self.assertEqual(self.jobs['engine']['if'], NOT_REUSED)     # true on main: only a tag can answer 'true'
        (find,) = [s for s in self.jobs['reuse']['steps'] if s.get('id') == 'find']
        self.assertEqual(find['if'], "github.ref_type == 'tag'")
        self.assertNotIn('if', self.jobs['reuse'])

    def test_such_a_run_does_nothing_else(self):
        """Every other job needs one of the two that do not run then, or says so itself."""
        self.assertEqual(self.jobs['version']['if'], ONLY_THE_CACHE)
        self.assertEqual(self.jobs['ffmpeg']['if'], f'({ONLY_THE_CACHE}) && {NOT_REUSED}')
        self.assertEqual(self.jobs['install-gate']['if'], '${{ always() && (%s) && %s }}' % (ONLY_THE_CACHE, NOT_REUSED))
        for name in ('publish-gate', 'milestone-close'):
            self.assertIn("github.ref_type == 'tag'", self.jobs[name]['if'])
        self.assertIn("needs.publish-gate.result == 'success'", self.jobs['release']['if'])
        for name, job in self.jobs.items():
            if name in ('milestone-gate', 'reuse', 'engine', 'ffmpeg', 'version', 'install-gate', 'publish-gate',
                        'release', 'milestone-close'):
                continue
            self.assertNotRegex(str(job.get('if', '')), r'always\(\)|cancelled\(\)|failure\(\)', name)
            todo, seen = [name], set()
            while todo:
                needs = self.jobs[todo.pop()].get('needs', [])
                for n in [needs] if isinstance(needs, str) else needs:
                    if n not in seen:
                        seen.add(n)
                        todo.append(n)
            self.assertIn('version', seen, name)

    def test_a_tag_and_a_pull_request_write_nothing_that_main_reads(self):
        # GitHub: a run writes caches for its own ref only. So main reads what a run of main wrote,
        # and a run of main comes from a push, the schedule or by hand
        self.assertEqual(set(self.on), {'workflow_dispatch', 'push', 'schedule'})
        self.assertEqual(self.save['if'], "steps.wcpp.outputs.cache-hit != 'true' && github.ref_type != 'tag'")
        self.assertEqual(self.save['with'], {'path': self.restore['with']['path'],
                                             'key': '${{ steps.wcpp.outputs.cache-primary-key }}'})
        self.assertNotIn('restore-keys', self.restore['with'])
        writers = []
        for name in sorted(os.listdir(WORKFLOWS)):
            for job in yaml.safe_load(read('.github', 'workflows', name))['jobs'].values():
                for s in job.get('steps', []):
                    if re.match(r'actions/cache(/save)?@', s.get('uses', '')) and 'wcpp' in str(s['with']):
                        writers.append((name, s['name']))
        self.assertEqual(writers, [('windows-msi.yml', 'Save whisper.cpp build')])

    def test_two_runs_of_one_tag_replace_each_other_and_two_kinds_on_main_do_not(self):
        self.assertEqual(self.doc['concurrency'], {
            'group': "windows-msi-${{ github.ref_type == 'tag' && 'tag' || github.event_name }}-${{ github.ref }}",
            'cancel-in-progress': True})

    # -- what the build gets ------------------------------------------------------------------

    def test_the_build_checks_the_files_against_the_digests_of_this_job(self):
        self.assertEqual(self.jobs['engine']['outputs'], {'files': '${{ steps.handoff.outputs.files }}'})
        upload = self.steps[-1]
        self.assertEqual((upload['with']['name'], upload['with']['path'], upload['with']['if-no-files-found']),
                         ('whispercpp-win64', 'wcpp-out', 'error'))
        users = [job for job in self.jobs.values()
                 if any((s.get('with') or {}).get('name') == 'whispercpp-win64'
                        and s['uses'].startswith('actions/download-artifact@') for s in job['steps'])]
        self.assertEqual(len(users), 1)
        self.assertIn('engine', users[0]['needs'])
        check = [s for s in users[0]['steps']
                 if s.get('env') == {'HANDOFF': '${{ needs.engine.outputs.files }}'}]
        self.assertEqual([s['run'] for s in check], ['python packaging/windows/ci.py handoff-check'])
        names = [s['name'] for s in users[0]['steps']]
        self.assertLess(names.index('Download the whisper.cpp build'), names.index(check[0]['name']))
        self.assertLess(names.index(check[0]['name']), names.index('Third-party notices'))


if __name__ == '__main__':
    unittest.main()
