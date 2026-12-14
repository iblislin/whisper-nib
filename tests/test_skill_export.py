# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#67: the server setup skill (`server/skill/whisper-server-setup/`) saved as a zip from the app,
without network access (src/whisperwriter/skill_export.py, the pure half; the button is
tests/test_settings_skill_download.py).

What is pinned here: the zip holds exactly the skill folder's files under one top folder
`whisper-server-setup/`; the shell scripts keep an executable bit in the zip's external attributes
whatever the source files' modes (a Windows build has none); the zipped SKILL.md carries the app's
version in `metadata.whispernib-version` and the repository's copy is never touched; a write that
fails leaves no file behind; the selftest counts the skill's files in the frozen bundle and CI
fails a build whose count differs from the repository's (a build that forgot the spec's `datas`).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_skill_export
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import re
import stat
import tempfile
import unittest
import zipfile
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

from whisperwriter import app_paths, selftest, skill_export  # noqa: E402

TOP = 'whisper-server-setup'
REPO_SKILL = os.path.join(REPO, 'server', 'skill', TOP)


def repo_files():
    """The skill's files as a walk of the repository finds them (independent of skill_export)."""
    found = []
    for folder, dirs, names in os.walk(REPO_SKILL):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in names:
            found.append(os.path.relpath(os.path.join(folder, name), REPO_SKILL).replace(os.sep, '/'))
    return sorted(found)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class TheSkillFolder(unittest.TestCase):
    def test_control_the_repository_skill_is_a_real_folder_of_files(self):
        files = repo_files()
        self.assertGreater(len(files), 3, files)           # SKILL.md, 3 scripts, 3 assets
        self.assertIn('SKILL.md', files)
        self.assertTrue(any(name.endswith('.sh') for name in files))

    def test_a_source_run_finds_the_skill_in_the_repository(self):
        self.assertEqual(os.path.realpath(skill_export.skill_dir()), os.path.realpath(REPO_SKILL))
        self.assertEqual(skill_export.skill_files(), repo_files())

    def test_a_frozen_run_finds_it_in_the_bundle(self):
        with tempfile.TemporaryDirectory() as bundle:
            folder = os.path.join(bundle, 'server', 'skill', TOP)
            os.makedirs(folder)
            with mock.patch.object(app_paths, 'bundle_dir', return_value=bundle):
                self.assertEqual(skill_export.skill_dir(), folder)

    def test_bytecode_and_hidden_clutter_is_not_a_file_of_the_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('SKILL.md', 'scripts/a.sh', 'scripts/__pycache__/a.cpython-314.pyc'):
                path = os.path.join(tmp, *name.split('/'))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w') as f:
                    f.write('x')
            self.assertEqual(skill_export.skill_files(tmp), ['SKILL.md', 'scripts/a.sh'])


class TheZip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'out.zip')

    def test_the_file_list_is_exactly_the_skills_under_one_top_folder(self):
        skill_export.write_zip(self.path, '0.3.1')
        with zipfile.ZipFile(self.path) as z:
            names = sorted(z.namelist())
            self.assertIsNone(z.testzip())
        self.assertEqual(names, [f'{TOP}/{name}' for name in repo_files()])
        self.assertTrue(all(name.startswith(TOP + '/') for name in names))

    def test_shell_scripts_are_executable_and_nothing_else_is(self):
        skill_export.write_zip(self.path, '0.3.1')
        scripts = 0
        with zipfile.ZipFile(self.path) as z:
            for info in z.infolist():
                mode = info.external_attr >> 16
                self.assertEqual(info.create_system, 3, info.filename)     # Unix: the mode counts
                self.assertTrue(stat.S_ISREG(mode), info.filename)
                if info.filename.endswith('.sh'):
                    scripts += 1
                    self.assertEqual(stat.S_IMODE(mode), 0o755, info.filename)
                else:
                    self.assertEqual(stat.S_IMODE(mode), 0o644, info.filename)
        self.assertGreaterEqual(scripts, 3)                # control: the scripts were seen

    def test_the_bit_does_not_depend_on_the_source_files_mode(self):
        # a Windows build's copy of the skill has no executable bits at all
        with tempfile.TemporaryDirectory() as src:
            for name, mode in (('SKILL.md', 0o600), ('scripts/run.sh', 0o644)):
                path = os.path.join(src, *name.split('/'))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w') as f:
                    f.write('---\nmetadata:\n  whispernib-version: "0.3.0"\n---\n')
                os.chmod(path, mode)
            skill_export.write_zip(self.path, '0.3.1', root=src)
        with zipfile.ZipFile(self.path) as z:
            modes = {i.filename: stat.S_IMODE(i.external_attr >> 16) for i in z.infolist()}
        self.assertEqual(modes, {f'{TOP}/SKILL.md': 0o644, f'{TOP}/scripts/run.sh': 0o755})

    def test_every_file_but_the_skill_md_is_byte_for_byte_the_repositorys(self):
        skill_export.write_zip(self.path, '0.3.1')
        compared = 0
        with zipfile.ZipFile(self.path) as z:
            for name in repo_files():
                if name == 'SKILL.md':
                    continue
                with open(os.path.join(REPO_SKILL, *name.split('/')), 'rb') as f:
                    self.assertEqual(z.read(f'{TOP}/{name}'), f.read(), name)
                compared += 1
        self.assertGreaterEqual(compared, 6)

    def test_the_zipped_skill_md_carries_the_apps_version_and_nothing_else_changes(self):
        before = read(os.path.join(REPO_SKILL, 'SKILL.md'))
        skill_export.write_zip(self.path, '0.3.1-rc.2')
        with zipfile.ZipFile(self.path) as z:
            zipped = z.read(f'{TOP}/SKILL.md').decode('utf-8')
        self.assertRegex(zipped, r'(?m)^  whispernib-version: "0.3.1-rc.2"$')
        self.assertNotIn('whispernib-version: "0.3.0"', zipped)       # control: the repo value is gone
        self.assertEqual(zipped.replace('"0.3.1-rc.2"', '"0.3.0"', 1), before)
        self.assertEqual(read(os.path.join(REPO_SKILL, 'SKILL.md')), before)    # repo copy untouched

    def test_the_repository_skill_md_has_the_line_the_stamp_replaces(self):
        text = read(os.path.join(REPO_SKILL, 'SKILL.md'))
        self.assertEqual(len(re.findall(r'(?m)^  whispernib-version: ', text)), 1)
        self.assertTrue(text.startswith('---\n'))

    def test_a_skill_md_without_the_line_is_refused_not_silently_unstamped(self):
        with self.assertRaises(ValueError):
            skill_export.stamp('---\nname: x\n---\n# body\n', '0.3.1')

    def test_the_stamp_is_only_looked_for_in_the_front_matter(self):
        text = '---\nname: x\n---\nmetadata:\n  whispernib-version: "0.3.0"\n'
        with self.assertRaises(ValueError):
            skill_export.stamp(text, '0.3.1')

    def test_a_dev_build_keeps_the_skills_own_version(self):
        skill_export.write_zip(self.path, None)
        with zipfile.ZipFile(self.path) as z:
            zipped = z.read(f'{TOP}/SKILL.md').decode('utf-8')
        self.assertEqual(zipped, read(os.path.join(REPO_SKILL, 'SKILL.md')))

    def test_a_failed_write_leaves_neither_the_file_nor_a_half_written_one(self):
        # the destination is a folder: the final step cannot succeed
        folder = os.path.join(self.tmp.name, 'taken')
        os.mkdir(folder)
        with self.assertRaises(OSError):
            skill_export.write_zip(folder, '0.3.1')
        self.assertEqual(os.listdir(self.tmp.name), ['taken'])
        self.assertEqual(os.listdir(folder), [])

    def test_a_write_that_breaks_half_way_leaves_nothing(self):
        real = zipfile.ZipFile.writestr
        calls = []

        def breaks_on_the_third(self_, *args, **kwargs):
            calls.append(1)
            if len(calls) == 3:
                raise OSError(28, 'No space left on device')
            return real(self_, *args, **kwargs)

        with mock.patch.object(zipfile.ZipFile, 'writestr', breaks_on_the_third):
            with self.assertRaises(OSError):
                skill_export.write_zip(self.path, '0.3.1')
        self.assertGreaterEqual(len(calls), 3)               # control: the break was reached
        self.assertEqual(os.listdir(self.tmp.name), [])


class TheVersion(unittest.TestCase):
    def test_a_release_version_is_taken_as_it_is_spelled(self):
        for raw, want in (('0.3.0', '0.3.0'), ('0.3.0-rc.11', '0.3.0-rc.11'),
                          ('win-v0.3.0-rc.11', '0.3.0-rc.11'), ('v0.3.0', '0.3.0')):
            self.assertEqual(skill_export.release_version(raw), want, raw)

    def test_what_is_not_a_release_has_no_version(self):
        for raw in (None, '', 'dev', 'dev (abc1234)', 'win-v0.3.0-rc.11-5-gabc1234',
                    'win-v0.3.0-rc.11-dirty', 'Unknown'):
            self.assertIsNone(skill_export.release_version(raw), raw)

    def test_the_default_name_carries_the_version_or_dev(self):
        self.assertEqual(skill_export.default_name('0.3.0-rc.11'),
                         'whisper-server-setup-0.3.0-rc.11.zip')
        self.assertEqual(skill_export.default_name(None), 'whisper-server-setup-dev.zip')

    def test_the_apps_version_comes_from_the_build_info(self):
        with mock.patch('whisperwriter.app_info.current_build',
                        return_value={'version': 'win-v0.3.0-rc.11'}):
            self.assertEqual(skill_export.app_version(), '0.3.0-rc.11')
        with mock.patch('whisperwriter.app_info.current_build', side_effect=OSError('no git')):
            self.assertIsNone(skill_export.app_version())


class TheSelftestCountsTheSkill(unittest.TestCase):
    def test_the_selftest_reports_how_many_files_the_bundle_has(self):
        report = {}
        with contextlib.redirect_stdout(io.StringIO()):
            selftest.add_skill(report)
        self.assertEqual(report['skill_files'], len(repo_files()))
        self.assertGreater(report['skill_files'], 3)

    def test_a_bundle_without_the_skill_reports_zero_not_an_error(self):
        with tempfile.TemporaryDirectory() as bundle, \
                mock.patch.object(app_paths, 'bundle_dir', return_value=bundle):
            report = {}
            with contextlib.redirect_stdout(io.StringIO()):
                selftest.add_skill(report)
        self.assertEqual(report['skill_files'], 0)


if __name__ == '__main__':
    unittest.main()
