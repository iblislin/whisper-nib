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


def crlf_copy(dest, extra=None):
    """A copy of the repository's skill folder as a Windows checkout makes it (#126): every text
    file with CRLF line ends. `extra` is {relative name: bytes} put in as it is."""
    for name in repo_files():
        path = os.path.join(dest, *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(os.path.join(REPO_SKILL, *name.split('/')), 'rb') as f:
            data = f.read()
        with open(path, 'wb') as f:
            f.write(data.replace(b'\n', b'\r\n'))
    for name, data in (extra or {}).items():
        path = os.path.join(dest, *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
    return dest


def zip_entries(path):
    with zipfile.ZipFile(path) as z:
        return {info.filename: z.read(info) for info in z.infolist()}


class FromACrlfCheckout(unittest.TestCase):
    """#126: the Windows runner's checkout turns the skill's text files into CRLF and the MSI
    packages them that way; `stamp` needs `---\\n` and a CRLF `.sh` does not run on Linux. A
    release build (a version to stamp) failed with "SKILL.md has no front matter", a dev build
    (no version, no stamp) quietly wrote CRLF scripts."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.crlf = crlf_copy(os.path.join(self.tmp.name, 'crlf'))
        self.zip_lf = os.path.join(self.tmp.name, 'lf.zip')
        self.zip_crlf = os.path.join(self.tmp.name, 'crlf.zip')

    def test_control_the_copy_really_has_crlf_and_the_repository_does_not(self):
        for name in repo_files():
            with open(os.path.join(self.crlf, *name.split('/')), 'rb') as f:
                self.assertIn(b'\r\n', f.read(), name)
            with open(os.path.join(REPO_SKILL, *name.split('/')), 'rb') as f:
                self.assertNotIn(b'\r', f.read(), name)

    def test_the_zip_from_a_crlf_copy_is_the_zip_from_the_lf_folder_and_has_no_cr(self):
        skill_export.write_zip(self.zip_lf, '0.3.1')
        skill_export.write_zip(self.zip_crlf, '0.3.1', root=self.crlf)
        lf, crlf = zip_entries(self.zip_lf), zip_entries(self.zip_crlf)
        self.assertGreater(len(lf), 3)                      # control: entries were compared
        self.assertEqual(sorted(crlf), sorted(lf))
        for name, data in crlf.items():
            self.assertNotIn(b'\r', data, name)
            self.assertEqual(data, lf[name], name)

    def test_a_dev_build_gets_lf_scripts_too(self):
        skill_export.write_zip(self.zip_crlf, None, root=self.crlf)
        entries = zip_entries(self.zip_crlf)
        self.assertTrue(any(name.endswith('.sh') for name in entries))
        for name, data in entries.items():
            self.assertNotIn(b'\r', data, name)

    def test_the_rule_is_one_for_the_zip_and_the_install(self):
        from whisperwriter import skill_install
        skill_export.write_zip(self.zip_lf, '0.3.1')
        dest = os.path.join(self.tmp.name, 'installed')
        skill_install.install('0.3.1', dest, root=self.crlf)
        installed = {}
        for folder, _dirs, names in os.walk(dest):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, 'rb') as f:
                    installed[f'{skill_export.SKILL_NAME}/'
                              + os.path.relpath(path, dest).replace(os.sep, '/')] = f.read()
        # the install's manifest (#128) is its own file; the zip does not hold one
        manifest = f'{skill_export.SKILL_NAME}/{skill_install.MANIFEST_NAME}'
        self.assertIn(manifest, installed)
        del installed[manifest]
        self.assertEqual(installed, zip_entries(self.zip_lf))

    def test_a_file_that_is_not_text_is_never_touched(self):
        # the rule is by name, so that a binary file added to the skill later is not corrupted:
        # its CR LF bytes are data. A binary file stays byte for byte, a text one is normalised.
        png = b'\x89PNG\r\n\x1a\n\x00\x00\r\n'
        crlf_copy(self.crlf, {'assets/logo.png': png, 'assets/note.txt': b'a\r\nb\r\n'})
        skill_export.write_zip(self.zip_crlf, '0.3.1', root=self.crlf)
        entries = zip_entries(self.zip_crlf)
        self.assertEqual(entries[f'{TOP}/assets/logo.png'], png)
        self.assertEqual(entries[f'{TOP}/assets/note.txt'], b'a\nb\n')

    def test_which_files_are_text_is_decided_by_the_name(self):
        for name in ('SKILL.md', 'scripts/a.sh', 'assets/compose.cpu.yaml', 'assets/x.conf',
                     'a.json', 'A.MD'):
            self.assertTrue(skill_export.is_text(name), name)
        for name in ('assets/logo.png', 'a.bin', 'noextension', 'a.zip'):
            self.assertFalse(skill_export.is_text(name), name)
        for name in repo_files():           # control: every file of the skill today is text
            self.assertTrue(skill_export.is_text(name), name)

    def test_a_lone_cr_is_not_a_line_end_of_a_crlf_file_and_stays(self):
        self.assertEqual(skill_export.to_lf('a.sh', b'a\r\nb\rc\n'), b'a\nb\rc\n')
        self.assertEqual(skill_export.to_lf('a.png', b'a\r\nb'), b'a\r\nb')

    def test_stamp_still_refuses_a_file_without_front_matter(self):
        for text in ('# no front matter\n', '\r\n---\nname: x\n---\n', ''):
            with self.assertRaises(ValueError, msg=repr(text)):
                skill_export.stamp(text, '0.3.1')

    def test_stamp_itself_does_not_accept_crlf_the_caller_normalises_first(self):
        # the contract the fix relies on: `stamp` is strict, `skill_contents` hands it LF only
        with open(os.path.join(self.crlf, 'SKILL.md'), encoding='utf-8', newline='') as f:
            crlf_text = f.read()
        self.assertIn('\r\n', crlf_text)
        with self.assertRaises(ValueError):
            skill_export.stamp(crlf_text, '0.3.1')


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


class TheSelftestExportsTheSkill(unittest.TestCase):
    """#126: the selftest does a real export with an explicit release version (the frozen app's
    own version is None on a dev build, which skips the stamp: the reason a CRLF skill went
    unnoticed) and reports whether it worked and whether any text entry holds a CR."""

    def probe(self):
        report = {}
        with contextlib.redirect_stdout(io.StringIO()):
            selftest.add_skill(report)
        return report

    def test_a_good_bundle_exports_with_no_cr_and_every_file(self):
        report = self.probe()
        self.assertIs(report['skill_export_ok'], True)
        self.assertIsNone(report['skill_export_error'])
        self.assertEqual(report['skill_export_entries'], len(repo_files()))
        self.assertEqual(report['skill_export_cr'], 0)
        self.assertIs(report['skill_export_stamped'], True)

    def test_the_export_is_made_with_a_version_even_when_the_build_has_none(self):
        seen = []
        real = skill_export.write_zip

        def spy(dest, version, root=None):
            seen.append(version)
            return real(dest, version, root)

        with mock.patch.object(skill_export, 'app_version', return_value=None), \
                mock.patch.object(skill_export, 'write_zip', spy):
            self.probe()
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0])                       # a version, not None

    def test_a_bundle_with_crlf_files_still_exports_because_the_export_normalises(self):
        with tempfile.TemporaryDirectory() as bundle:
            crlf_copy(os.path.join(bundle, 'server', 'skill', TOP))
            with mock.patch.object(app_paths, 'bundle_dir', return_value=bundle):
                report = self.probe()
        self.assertIs(report['skill_export_ok'], True)
        self.assertEqual(report['skill_export_cr'], 0)

    def test_a_cr_in_an_entry_is_counted(self):
        # control for the zero above: the counter sees a CR when one is there
        real = skill_export.skill_contents

        def leaky(version, root=None):
            for name, data, mode in real(version, root):
                yield name, (data + b'\r' if name.endswith('.sh') else data), mode

        with mock.patch.object(skill_export, 'skill_contents', leaky):
            report = self.probe()
        self.assertIs(report['skill_export_ok'], True)
        self.assertGreaterEqual(report['skill_export_cr'], 3)       # the scripts

    def test_a_failed_export_is_reported_with_its_type_and_message_not_raised(self):
        with mock.patch.object(skill_export, 'write_zip', side_effect=ValueError('no front matter')):
            report = self.probe()
        self.assertIs(report['skill_export_ok'], False)
        self.assertIn('ValueError', report['skill_export_error'])
        self.assertIn('no front matter', report['skill_export_error'])
        self.assertEqual(report['skill_export_entries'], 0)


class TheGitAttributes(unittest.TestCase):
    """#126: the checkout keeps the skill's files LF, so a Windows runner packages what Linux runs."""

    def attr(self, path):
        import subprocess
        out = subprocess.run(['git', '-C', REPO, 'check-attr', 'text', 'eol', '--', path],
                             capture_output=True, text=True, check=True).stdout
        return dict(line.split(': ')[1:] for line in out.strip().splitlines())

    def test_skill_md_and_the_scripts_are_text_with_lf(self):
        names = [f'server/skill/{TOP}/{name}' for name in repo_files()]
        self.assertGreater(len(names), 3)
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(self.attr(name), {'text': 'set', 'eol': 'lf'})

    def test_control_a_file_outside_the_skill_has_no_such_rule(self):
        self.assertEqual(self.attr('README.md')['eol'], 'unspecified')


if __name__ == '__main__':
    unittest.main()
