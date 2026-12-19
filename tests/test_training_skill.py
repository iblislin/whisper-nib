# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#68: the personal model training skill (`tools/gpu-train/skill/whisper-personal-training/`) is
packaged, zipped, installed into Claude Code and removed exactly like the server setup skill
(skill_export.py / skill_install.py with `skill=skill_export.TRAINING`; the server skill's own
behaviour is tests/test_skill_export.py and tests/test_skill_install.py).

What is pinned: the folder is an Agent Skills folder (SKILL.md front matter with the folder's
name, a description within the format's 1,024 characters, the version line `stamp` needs; every
script and reference SKILL.md names exists); its zip has one top folder `whisper-personal-training/`
with exactly its files, LF only, SKILL.md stamped; it installs to `skills/whisper-personal-training`
and is inspected and removed there without touching the server skill beside it; the Windows spec
and CI count its files; .gitattributes keeps it LF; the SKILL.md states the rules the maintainer
asked for (asking where to train, excluded records, no PRC weights, no upload).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_training_skill
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import re
import tempfile
import unittest
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

from whisperwriter import selftest, skill_export, skill_install  # noqa: E402

TOP = 'whisper-personal-training'
REPO_SKILL = os.path.join(REPO, 'tools', 'gpu-train', 'skill', TOP)
TRAINING = skill_export.TRAINING


def repo_files(root=REPO_SKILL):
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        found += [os.path.relpath(os.path.join(folder, n), root).replace(os.sep, '/')
                  for n in names if not n.endswith('.pyc')]
    return sorted(found)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def front_matter(text):
    end = text.find('\n---', 4)
    return text[4:end]


class TheFolder(unittest.TestCase):
    def test_control_the_folder_has_the_skill_and_its_scripts(self):
        files = repo_files()
        for name in ('SKILL.md', 'scripts/check_data.py', 'scripts/detect_gpu.py',
                     'scripts/compare_models.py', 'references/training-run.md',
                     'references/install.md'):
            self.assertIn(name, files)

    def test_skill_export_points_at_it(self):
        self.assertEqual(os.path.realpath(skill_export.skill_dir(TRAINING)), os.path.realpath(REPO_SKILL))
        self.assertEqual(skill_export.skill_files(skill=TRAINING), repo_files())

    def test_the_front_matter_is_an_agent_skill_with_its_folder_name(self):
        text = read(os.path.join(REPO_SKILL, 'SKILL.md'))
        self.assertTrue(text.startswith('---\n'))
        head = front_matter(text)
        self.assertRegex(head, r'(?m)^name: whisper-personal-training$')
        description = re.search(r'(?m)^description: (.+)$', head).group(1)
        self.assertLessEqual(len(description), 1024)        # the Agent Skills limit
        self.assertGreater(len(description), 100)
        self.assertRegex(head, r'(?m)^license: Apache-2\.0$')
        self.assertIsNotNone(skill_export.stamped_version(text))

    def test_every_path_skill_md_names_exists(self):
        text = read(os.path.join(REPO_SKILL, 'SKILL.md'))
        named = set(re.findall(r'`((?:scripts|references)/[A-Za-z0-9_-]+\.[a-z]+)`', text))
        self.assertGreater(len(named), 3, named)            # control: the pattern finds them
        for path in named:
            self.assertTrue(os.path.isfile(os.path.join(REPO_SKILL, path)), path)

    def test_every_release_path_the_skill_names_exists_in_the_repository(self):
        """The skill runs the release's own tools: each one it names must be in this checkout."""
        text = ''.join(read(os.path.join(REPO_SKILL, n)) for n in repo_files() if n.endswith('.md'))
        named = set(re.findall(r'(tools/(?:gpu-train/)?[A-Za-z0-9_]+\.(?:py|sh))', text))
        self.assertGreater(len(named), 5, named)
        for path in named:
            self.assertTrue(os.path.isfile(os.path.join(REPO, path)), path)

    def test_the_maintainers_rules_are_stated(self):
        text = read(os.path.join(REPO_SKILL, 'SKILL.md'))
        for phrase in ('AskUserQuestion', 'Never pick one yourself', 'Excluded records are never used',
                       'No weights or data made in the PRC', 'Never upload them', 'shred -u',
                       'one speaker', '5.98 %', '4.07 %', '6.64 GB', 'Vulkan',
                       'If the public set got worse, say so', 'not switched on'):
            self.assertIn(phrase, text)

    def test_the_scripts_import_nothing_outside_the_standard_library_at_the_top(self):
        """check_data.py and detect_gpu.py run before anything is installed."""
        for name in ('check_data.py', 'detect_gpu.py', 'compare_models.py'):
            text = read(os.path.join(REPO_SKILL, 'scripts', name))
            top = [ln for ln in text.splitlines() if re.match(r'(import|from) ', ln)]
            mods = {re.match(r'(?:import|from) ([a-z_]+)', ln).group(1) for ln in top}
            self.assertTrue(mods <= set(sys.stdlib_module_names), (name, mods))

    def test_gitattributes_keeps_the_folder_lf(self):
        self.assertIn('tools/gpu-train/skill/** text eol=lf', read(os.path.join(REPO, '.gitattributes')))

    def test_the_windows_spec_bundles_it(self):
        spec = read(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'))
        self.assertIn("('tools', 'gpu-train', 'skill', 'whisper-personal-training')", spec)

    def test_the_layout_rule_has_a_row_for_it(self):
        rule = read(os.path.join(REPO, '.claude', 'rules', 'repo-layout.md'))
        self.assertIn('tools/gpu-train/skill/whisper-personal-training/', rule)


class TheZip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = os.path.join(tmp.name, 'training.zip')

    def entries(self):
        with zipfile.ZipFile(self.dest) as z:
            return {info.filename: z.read(info) for info in z.infolist()}

    def test_one_top_folder_with_exactly_the_files_lf_and_stamped(self):
        skill_export.write_zip(self.dest, '0.3.5-rc.9', skill=TRAINING)
        entries = self.entries()
        self.assertEqual(sorted(entries), [f'{TOP}/{n}' for n in repo_files()])
        self.assertEqual([n for n, d in entries.items() if b'\r' in d], [])
        self.assertIn(b'whispernib-version: "0.3.5-rc.9"', entries[f'{TOP}/SKILL.md'])

    def test_control_the_server_zip_is_still_the_server_skill(self):
        """Mutation guard: a skill= that were ignored would write the server skill here."""
        skill_export.write_zip(self.dest, '0.3.5', skill=TRAINING)
        training = set(self.entries())
        skill_export.write_zip(self.dest, '0.3.5')
        server = set(self.entries())
        self.assertTrue(all(n.startswith('whisper-server-setup/') for n in server), server)
        self.assertFalse(training & server)

    def test_a_crlf_script_is_written_with_lf(self):
        """#126 for the training skill: its .py scripts are text (TEXT_SUFFIXES)."""
        self.assertTrue(skill_export.is_text('scripts/check_data.py'))
        self.assertEqual(skill_export.to_lf('scripts/x.py', b'a\r\nb'), b'a\nb')

    def test_the_default_name_names_the_skill(self):
        self.assertEqual(skill_export.default_name('0.3.5', TRAINING), f'{TOP}-0.3.5.zip')
        self.assertEqual(skill_export.default_name('0.3.5'), 'whisper-server-setup-0.3.5.zip')

    def test_the_selftest_probe_exports_it(self):
        with contextlib.redirect_stdout(io.StringIO()):
            report = {}
            selftest.add_skill(report)
        self.assertEqual(report['training_skill_files'], len(repo_files()))
        self.assertIs(report['training_skill_export_ok'], True)
        self.assertEqual(report['training_skill_export_entries'], len(repo_files()))
        self.assertEqual(report['training_skill_export_cr'], 0)
        self.assertIs(report['training_skill_export_stamped'], True)


class InstallBesideTheServerSkill(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env = {'CLAUDE_CONFIG_DIR': tmp.name}
        self.config = tmp.name

    def test_the_target_is_its_own_folder(self):
        self.assertEqual(skill_install.target(self.env, TRAINING),
                         os.path.join(self.config, 'skills', TOP))
        self.assertEqual(skill_install.target(self.env),
                         os.path.join(self.config, 'skills', 'whisper-server-setup'))

    def test_install_inspect_remove_touch_only_the_training_skill(self):
        server = skill_install.install('0.3.5', skill_install.target(self.env))
        dest = skill_install.target(self.env, TRAINING)
        self.assertEqual(skill_install.inspect('0.3.5', dest, skill=TRAINING).state,
                         skill_install.NOT_INSTALLED)
        result = skill_install.install('0.3.5', dest, skill=TRAINING)
        self.assertFalse(result.replaced)
        self.assertEqual(sorted(os.listdir(os.path.join(self.config, 'skills'))),
                         sorted([TOP, 'whisper-server-setup']))
        self.assertTrue(os.path.isfile(os.path.join(dest, 'scripts', 'check_data.py')))
        now = skill_install.inspect('0.3.5', dest, skill=TRAINING)
        self.assertEqual((now.state, now.edited), (skill_install.CURRENT, False))
        # control: compared with the SERVER skill's content, the same folder is not current
        self.assertEqual(skill_install.inspect('0.3.5', dest).state, skill_install.OLDER)
        removed = skill_install.remove(dest, skill=TRAINING)
        self.assertEqual(removed.action, skill_install.DELETED)
        self.assertFalse(os.path.exists(dest))
        self.assertTrue(os.path.isdir(server.path))

    def test_same_version_other_content_is_not_current_when_compared_with_the_right_skill(self):
        """Mutation guard for `skill=` in inspect: the server skill in the training folder's place
        reads as OLDER (same version, other files) when compared with the training skill."""
        dest = skill_install.target(self.env, TRAINING)
        skill_install.install('0.3.5', dest)                 # the SERVER skill, in the wrong folder
        now = skill_install.inspect('0.3.5', dest, skill=TRAINING)
        self.assertEqual((now.state, now.same_version), (skill_install.OLDER, True))
        self.assertEqual(skill_install.inspect('0.3.5', dest).state, skill_install.CURRENT)


class TheCiCount(unittest.TestCase):
    def test_ci_counts_the_training_skill_like_the_app(self):
        import ci
        self.assertEqual(ci.repo_skill_files(ci.TRAINING_SKILL), len(repo_files()))

    def test_ci_fails_a_bundle_without_it(self):
        import ci
        n = ci.repo_skill_files(ci.TRAINING_SKILL)
        good = {'training_skill_files': n, 'training_skill_export_ok': True,
                'training_skill_export_error': None, 'training_skill_export_entries': n,
                'training_skill_export_cr': 0, 'training_skill_export_stamped': True}
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_training_skill(good)
            for change in ({'training_skill_files': 0}, {'training_skill_export_ok': False},
                           {'training_skill_export_cr': 1}, {'training_skill_export_entries': n - 1},
                           {'training_skill_export_stamped': False}):
                with self.assertRaises(SystemExit, msg=change):
                    ci.check_training_skill(dict(good, **change))


if __name__ == '__main__':
    unittest.main()
