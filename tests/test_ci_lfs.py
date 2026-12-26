# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The pictures of docs/images are in Git LFS, and what a CI job fetches from there counts against the
account's monthly traffic (10 GiB). Until #408 nine jobs of tests.yml fetched all of them on every push.

What is pinned: at most one job of a workflow fetches LFS files; in tests.yml it is the job that runs
`--shard timing`, and every test module that reads the files of docs/images declares
`NEEDS_LFS_PICTURES = True`, which sends it there (tools/run_tests_parallel.py); such a module says so
when it finds a pointer instead of a picture.

Run: ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_ci_lfs
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import re
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import run_tests_parallel as rtp  # noqa: E402

WORKFLOWS = os.path.join(REPO, '.github', 'workflows')
READS_PICTURES = re.compile(r"""['"]docs['"],\s*['"]images['"]|open\([^)\n]*docs/images""")


def lfs_jobs(workflow):
    """The names of the jobs that fetch LFS files, one entry for each job of a matrix."""
    found = []
    for name, job in workflow['jobs'].items():
        steps = job.get('steps', [])
        if any(str(step.get('with', {}).get('lfs', False)).lower() == 'true'
               or re.search(r'\bgit lfs (pull|fetch|checkout)\b', step.get('run', '')) for step in steps):
            matrix = job.get('strategy', {}).get('matrix', {})
            count = 1
            for values in matrix.values() if isinstance(matrix, dict) else ():
                count *= len(values) if isinstance(values, list) else 1
            found += [name] * count
    return found


def load(path):
    with open(path, encoding='utf-8') as handle:
        return yaml.safe_load(handle)


class OneJobFetches(unittest.TestCase):
    def test_at_most_one_job_of_a_workflow_fetches_the_lfs_files(self):
        paths = sorted(glob.glob(os.path.join(WORKFLOWS, '*.yml')))
        self.assertGreater(len(paths), 4)
        for path in paths:
            with self.subTest(os.path.basename(path)):
                jobs = lfs_jobs(load(path))
                self.assertLessEqual(len(jobs), 1, (
                    f'{jobs} fetch the LFS files: every fetch counts against the 10 GiB a month of the '
                    'account, on every push. Let one job fetch them and run what needs them there'))

    def test_the_count_sees_a_matrix_an_input_and_a_command(self):
        def workflow(step, **job):
            return {'jobs': {'a': {'steps': [step], **job}, 'b': {'steps': [{'run': 'git lfs ls-files'}]}}}
        self.assertEqual(lfs_jobs(workflow({'with': {'lfs': True}})), ['a'])
        self.assertEqual(lfs_jobs(workflow({'with': {'lfs': True}}, strategy={'matrix': {'n': [1, 2, 3]}})),
                         ['a'] * 3)
        self.assertEqual(lfs_jobs(workflow({'run': 'cd x\ngit lfs pull\n'})), ['a'])
        self.assertEqual(lfs_jobs(workflow({'with': {'lfs': False}})), [])

    def test_the_job_that_fetches_them_is_the_one_that_runs_the_modules(self):
        workflow = load(os.path.join(WORKFLOWS, 'tests.yml'))
        self.assertEqual(lfs_jobs(workflow), ['timing'])
        commands = [step.get('run', '') for step in workflow['jobs']['timing']['steps']]
        pull = next(i for i, c in enumerate(commands) if 'git lfs pull' in c)
        run = next(i for i, c in enumerate(commands) if f'--shard {rtp.TIMING_SHARD}' in c)
        self.assertLess(pull, run)


class TheModulesAreMarked(unittest.TestCase):
    def test_every_module_that_reads_the_pictures_is_marked(self):
        modules = rtp.discover_modules()
        readers = []
        for name in modules:
            if name == 'test_ci_lfs':
                continue
            with open(rtp.module_path(name), encoding='utf-8') as handle:
                if READS_PICTURES.search(handle.read()):
                    readers.append(name)
        self.assertIn('test_readme_screenshots', readers)        # control: the search finds one
        self.assertEqual(rtp.picture_modules(modules), readers, (
            'a module that reads docs/images declares NEEDS_LFS_PICTURES = True: only the job '
            f'`{rtp.TIMING_SHARD}` of tests.yml has the pictures, the others have pointer files'))

    def test_a_marked_module_is_in_no_other_shard(self):
        modules = rtp.discover_modules()
        own = rtp.timing_job_modules(modules)
        for name in rtp.picture_modules(modules):
            self.assertIn(name, own)
            for index in range(1, 9):
                self.assertNotIn(name, rtp.select_shard(modules, own, dict.fromkeys(modules, 1.0), index, 8))


if __name__ == '__main__':
    unittest.main()
