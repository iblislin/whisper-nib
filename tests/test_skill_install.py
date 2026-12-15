# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#112, #128: installing the server setup skill into Claude Code's skills folder, telling what is
installed, updating it and removing it (src/whisperwriter/skill_install.py).

What is pinned: the target folder follows CLAUDE_CONFIG_DIR (else ~/.claude, which here is the
sandbox's HOME, never the user's); a fresh install writes exactly the zip's files with SKILL.md
stamped and the scripts executable, and a manifest (`.whispernib-skill.json`: format, version,
sha256 per file) that the zip does not hold; inspect() names every state (not installed, current,
older, newer, unknown) with release-candidate order right, tells an edited copy and which files
differ, and takes the OS's droppings for no edit; an existing folder is replaced, not merged: an
unedited one is deleted, an edited one, one with extra files and one without a usable manifest
are kept in `whispernib-skill-backups/` beside `skills` (never inside it, never overwriting an
earlier backup); a link (a symlink, or a junction) is never written through or followed into a
delete; remove() deletes an unedited folder and moves any other to the backup place; a failure in
the middle of any of them leaves the old folder exactly as it was; both actions look at the
folder at the moment they act; an empty or missing skill folder raises instead of making an empty
zip or an empty install.

Run: ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_skill_install
"""
import datetime
import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import simulate, skill_export, skill_install  # noqa: E402

MANIFEST = skill_install.MANIFEST_NAME
NOW = datetime.datetime(2026, 12, 16, 15, 30, 12)
STAMP = '20261216-153012'


def tree(root):
    """{relative path: bytes} of every file under `root`."""
    found = {}
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, 'rb') as f:
                found[os.path.relpath(path, root).replace(os.sep, '/')] = f.read()
    return found


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = os.path.join(self.tmp.name, 'claude')
        self.skills = os.path.join(self.config, 'skills')
        self.dest = os.path.join(self.skills, 'whisper-server-setup')
        self.backups = os.path.join(self.config, skill_install.BACKUP_DIR)
        self.root = self.make_root('0.0.0')

    def make_root(self, marker, folder='app-skill'):
        """A small skill folder of the app's own: SKILL.md with a version line, a script and an
        asset, whose text says `marker`, so a test can make "this app's content" differ."""
        root = os.path.join(self.tmp.name, folder)
        write(os.path.join(root, 'SKILL.md'),
              '---\nname: whisper-server-setup\nmetadata:\n  whispernib-version: "0.0.0"\n---\n'
              f'body {marker}\n')
        write(os.path.join(root, 'scripts', 'run.sh'), f'echo {marker}\n')
        write(os.path.join(root, 'assets', 'a.yaml'), f'a: {marker}\n')
        return root

    def install(self, version='0.3.1', root=None, now=NOW):
        return skill_install.install(version, self.dest, root or self.root, now)

    def inspect(self, app_version='0.3.1', root=None):
        return skill_install.inspect(app_version, self.dest, root or self.root)

    def siblings(self):
        return sorted(os.listdir(self.skills))

    def backup_names(self):
        return sorted(os.listdir(self.backups)) if os.path.isdir(self.backups) else []

    def plant_old(self):
        """A folder somebody made by hand: no manifest."""
        for name, text in (('SKILL.md', 'old skill'), ('scripts/old.sh', 'old script'),
                           ('notes.txt', 'the old folder had this file too')):
            write(os.path.join(self.dest, *name.split('/')), text)
        return tree(self.dest)

    def edit(self, name='scripts/run.sh', text='my own change\n'):
        write(os.path.join(self.dest, *name.split('/')), text)

    def manifest(self):
        with open(os.path.join(self.dest, MANIFEST), encoding='utf-8') as f:
            return json.load(f)

    def write_manifest(self, data):
        with open(os.path.join(self.dest, MANIFEST), 'w', encoding='utf-8') as f:
            f.write(data if isinstance(data, str) else json.dumps(data))


class Target(unittest.TestCase):
    def test_claude_config_dir_is_respected(self):
        env = {'CLAUDE_CONFIG_DIR': '/somewhere/else'}
        self.assertEqual(skill_install.target(env),
                         os.path.join('/somewhere/else', 'skills', 'whisper-server-setup'))

    def test_without_it_the_folder_is_dot_claude_in_the_home(self):
        self.assertEqual(skill_install.target({}),
                         os.path.join(os.path.expanduser('~'), '.claude', 'skills', 'whisper-server-setup'))
        self.assertEqual(skill_install.target({'CLAUDE_CONFIG_DIR': '   '}), skill_install.target({}))

    def test_a_tilde_in_it_is_the_home(self):
        self.assertEqual(skill_install.config_dir({'CLAUDE_CONFIG_DIR': '~/.config/claude-alt'}),
                         os.path.join(os.path.expanduser('~'), '.config', 'claude-alt'))

    def test_the_default_target_is_inside_the_sandbox_not_the_users_real_home(self):
        # control for every test of this file: the sandbox is on, so ~ is a throwaway directory
        root = os.path.realpath(sandboxed.ROOT)
        self.assertTrue(os.path.realpath(skill_install.target({})).startswith(root + os.sep),
                        (skill_install.target({}), root))

    def test_the_live_environment_variable_is_what_target_reads(self):
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '/x/y'}):
            self.assertEqual(skill_install.target(), os.path.join('/x', 'y', 'skills', 'whisper-server-setup'))

    def test_the_backup_place_is_beside_the_skills_folder_not_inside_it(self):
        dest = os.path.join('/x', 'y', 'skills', 'whisper-server-setup')
        self.assertEqual(skill_install.backups_dir(dest), os.path.join('/x', 'y', 'whispernib-skill-backups'))


class Fresh(Case):
    def test_a_fresh_install_writes_the_zips_files_stamped_and_executable(self):
        result = skill_install.install('0.3.0-rc.12', self.dest)
        self.assertEqual(result, skill_install.Installed(self.dest, False, None, None))
        files = tree(self.dest)
        self.assertEqual(sorted(files), sorted(skill_export.skill_files() + [MANIFEST]))
        self.assertIn(b'whispernib-version: "0.3.0-rc.12"', files['SKILL.md'])
        expected = {name: data for name, data, _mode in skill_export.skill_contents('0.3.0-rc.12')}
        self.assertEqual({n: d for n, d in files.items() if n != MANIFEST}, expected)    # byte for byte
        if os.name == 'posix':
            for name in files:
                executable = os.access(os.path.join(self.dest, *name.split('/')), os.X_OK)
                self.assertEqual(executable, name.endswith('.sh'), name)

    def test_the_skills_folder_is_made_when_it_is_missing(self):
        self.assertFalse(os.path.exists(self.skills))
        skill_install.install(None, self.dest)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, 'SKILL.md')))

    def test_no_version_keeps_the_skills_own(self):
        skill_install.install(None, self.dest)
        self.assertEqual(tree(self.dest)['SKILL.md'],
                         open(os.path.join(skill_export.skill_dir(), 'SKILL.md'), 'rb').read())

    def test_nothing_else_is_left_in_the_skills_folder(self):
        skill_install.install('0.3.0', self.dest)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])
        self.assertFalse(os.path.exists(self.backups))

    def test_exists(self):
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.config}):
            self.assertFalse(skill_install.exists())
            skill_install.install('0.3.0')
            self.assertTrue(skill_install.exists())
            self.assertEqual(skill_install.target(), self.dest)


class TheManifest(Case):
    def test_it_holds_the_format_the_version_and_the_sha256_of_every_file_as_written(self):
        self.install('0.3.1')
        files = tree(self.dest)
        manifest = self.manifest()
        self.assertEqual(manifest['format'], 1)
        self.assertEqual(manifest['version'], '0.3.1')
        self.assertEqual(manifest['files'],
                         {name: sha(data) for name, data in files.items() if name != MANIFEST})
        self.assertNotIn(MANIFEST, manifest['files'])

    def test_a_build_without_a_version_writes_null(self):
        self.install(None)
        self.assertIsNone(self.manifest()['version'])

    def test_it_is_a_dot_file_that_the_skill_itself_never_lists(self):
        self.assertTrue(MANIFEST.startswith('.'))
        self.assertNotIn(MANIFEST, skill_export.skill_files())
        self.assertNotIn(MANIFEST, open(os.path.join(skill_export.skill_dir(), 'SKILL.md'),
                                        encoding='utf-8').read())

    def test_the_zip_does_not_hold_it(self):
        dest = os.path.join(self.tmp.name, 'skill.zip')
        skill_export.write_zip(dest, '0.3.1')
        with zipfile.ZipFile(dest) as z:
            names = z.namelist()
        self.assertTrue(names)                               # control: the zip has files
        self.assertFalse([n for n in names if n.endswith(MANIFEST)])

    def test_the_stamped_version_of_a_skill_md_can_be_read_back(self):
        text = skill_export.stamp(open(os.path.join(self.root, 'SKILL.md'), encoding='utf-8').read(), '0.3.1-rc.2')
        self.assertEqual(skill_export.stamped_version(text), '0.3.1-rc.2')
        self.assertIsNone(skill_export.stamped_version('no front matter'))
        self.assertIsNone(skill_export.stamped_version('---\nname: x\n---\nbody\n'))
        self.assertIsNone(skill_export.stamped_version('---\nname: x\nmetadata:\n  whispernib-version: ""\n---\n'))


class VersionOrder(unittest.TestCase):
    def test_release_candidates_order_by_their_number_not_their_text(self):
        order = ['0.3.0', '0.3.1-rc.1', '0.3.1-rc.2', '0.3.1-rc.10', '0.3.1', '0.3.2-rc.1', '0.4.0', '1.0.0']
        for i, small in enumerate(order):
            for j, big in enumerate(order):
                with self.subTest(small=small, big=big):
                    self.assertEqual(skill_install.compare_versions(small, big),
                                     (i > j) - (i < j))

    def test_what_is_not_a_release_has_no_order(self):
        for left, right in (('dev (abc1234)', '0.3.1'), ('0.3.1', None), (None, None), ('0.3', '0.3.1'),
                            ('0.3.1-beta.1', '0.3.1')):
            self.assertIsNone(skill_install.compare_versions(left, right), (left, right))


class InspectStates(Case):
    def test_nothing_there_is_not_installed(self):
        found = self.inspect()
        self.assertEqual((found.state, found.installed, found.edited), (skill_install.NOT_INSTALLED, False, False))
        self.assertEqual(found.app_version, '0.3.1')

    def test_the_same_version_and_content_is_current(self):
        self.install('0.3.1')
        found = self.inspect('0.3.1')
        self.assertEqual(found.state, skill_install.CURRENT)
        self.assertEqual((found.installed_version, found.edited, found.touched()), ('0.3.1', False, ()))
        self.assertEqual(found.manifest, skill_install.MANIFEST_OK)

    def test_an_older_version_is_older_whatever_its_content(self):
        self.install('0.3.0')
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.installed_version, found.same_version),
                         (skill_install.OLDER, '0.3.0', False))

    def test_a_release_candidate_is_older_than_its_release_and_rc_10_is_newer_than_rc_2(self):
        self.install('0.3.1-rc.2')
        self.assertEqual(self.inspect('0.3.1').state, skill_install.OLDER)
        self.assertEqual(self.inspect('0.3.1-rc.10').state, skill_install.OLDER)
        self.assertEqual(self.inspect('0.3.1-rc.1').state, skill_install.NEWER)     # control: both ways
        self.install('0.3.1-rc.10')
        self.assertEqual(self.inspect('0.3.1-rc.2').state, skill_install.NEWER)
        self.assertEqual(self.inspect('0.3.1-rc.10').state, skill_install.CURRENT)

    def test_a_newer_version_than_the_app_is_newer(self):
        self.install('0.3.2')
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.installed_version), (skill_install.NEWER, '0.3.2'))

    def test_the_same_version_with_other_content_is_decided_by_the_content(self):
        self.install('0.3.1')
        other = self.make_root('a later edit of the skill', 'other-skill')
        found = self.inspect('0.3.1', root=other)
        self.assertEqual((found.state, found.same_version, found.edited),
                         (skill_install.OLDER, True, False))

    def test_a_build_without_a_version_is_decided_by_the_content(self):
        self.install(None)
        self.assertEqual(self.inspect(None).state, skill_install.CURRENT)
        other = self.make_root('changed', 'other-skill')
        self.assertEqual(self.inspect(None, root=other).state, skill_install.OLDER)

    def test_an_installed_dev_copy_against_a_released_app_is_decided_by_the_content(self):
        self.install(None)
        self.assertEqual(self.inspect('0.3.1').state, skill_install.OLDER)       # SKILL.md is stamped now
        self.assertIsNone(self.inspect('0.3.1').installed_version)

    def test_the_same_version_and_content_but_an_edited_file_is_current_and_edited(self):
        self.install('0.3.1')
        self.edit()
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.edited, found.changed), (skill_install.CURRENT, True, ('scripts/run.sh',)))

    def test_an_older_edited_copy_is_older_and_edited(self):
        self.install('0.3.0')
        self.edit()
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.edited), (skill_install.OLDER, True))

    def test_changed_removed_and_added_files_are_told_apart(self):
        self.install('0.3.1')
        self.edit('SKILL.md', 'mine')
        os.remove(os.path.join(self.dest, 'assets', 'a.yaml'))
        write(os.path.join(self.dest, 'notes', 'todo.txt'), 'x')
        found = self.inspect('0.3.1')
        self.assertEqual((found.changed, found.removed, found.added),
                         (('SKILL.md',), ('assets/a.yaml',), ('notes/todo.txt',)))
        self.assertEqual(found.touched(), ('SKILL.md', 'assets/a.yaml', 'notes/todo.txt'))
        self.assertTrue(found.edited)

    def test_what_the_os_and_claude_code_drop_in_is_not_an_edit(self):
        self.install('0.3.1')
        for name in ('.DS_Store', 'Thumbs.db', 'desktop.ini', 'scripts/.DS_Store',
                     '__pycache__/x.cpython-314.pyc', 'scripts/__pycache__/y.pyc', 'scripts/z.pyc'):
            write(os.path.join(self.dest, *name.split('/')), 'dropping')
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.edited, found.touched()), (skill_install.CURRENT, False, ()))
        write(os.path.join(self.dest, 'scripts', 'real.sh'), 'not a dropping')      # control: a real file counts
        self.assertEqual(self.inspect('0.3.1').added, ('scripts/real.sh',))

    def test_a_dropping_that_was_edited_out_of_the_manifest_cannot_hide_a_real_change(self):
        self.install('0.3.1')
        self.edit('scripts/run.sh', 'x')
        write(os.path.join(self.dest, 'Thumbs.db'), 'y')
        self.assertEqual(self.inspect('0.3.1').changed, ('scripts/run.sh',))

    def test_the_manifest_itself_is_never_listed_as_a_change(self):
        self.install('0.3.1')
        self.assertEqual(self.inspect('0.3.1').added, ())

    def test_a_folder_without_a_manifest_is_unknown_and_its_version_comes_from_skill_md(self):
        skill_install.install('0.3.0-rc.2', self.dest, self.root)
        os.remove(os.path.join(self.dest, MANIFEST))
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.installed_version, found.edited, found.manifest),
                         (skill_install.UNKNOWN, '0.3.0-rc.2', True, skill_install.MANIFEST_MISSING))

    def test_a_hand_made_folder_is_unknown_with_no_version(self):
        self.plant_old()
        found = self.inspect()
        self.assertEqual((found.state, found.installed_version), (skill_install.UNKNOWN, None))

    def test_a_manifest_that_cannot_be_used_counts_as_none(self):
        for label, text in (
                ('not json', 'this is {not json'),
                ('not utf-8', b'\xff\xfe\x00bad'),
                ('a list', '[1, 2]'),
                ('no format', '{"version": "0.3.1", "files": {}}'),
                ('format is a string', '{"format": "1", "version": null, "files": {}}'),
                ('format is a bool', '{"format": true, "version": null, "files": {}}'),
                ('format is zero', '{"format": 0, "version": null, "files": {}}'),
                ('files is a list', '{"format": 1, "version": null, "files": []}'),
                ('version is a number', '{"format": 1, "version": 3, "files": {}}'),
                ('a digest is short', '{"format": 1, "version": null, "files": {"SKILL.md": "abc"}}'),
                ('a digest is upper case', '{"format": 1, "version": null, "files": {"SKILL.md": "%s"}}' % ('A' * 64)),
                ('a name climbs out', '{"format": 1, "version": null, "files": {"../x": "%s"}}' % ('a' * 64)),
                ('a name is absolute', '{"format": 1, "version": null, "files": {"/etc/x": "%s"}}' % ('a' * 64)),
                ('a name has a back slash', '{"format": 1, "version": null, "files": {"a\\\\b": "%s"}}' % ('a' * 64)),
                ('empty', '')):
            with self.subTest(label):
                self.install('0.3.1')
                path = os.path.join(self.dest, MANIFEST)
                with open(path, 'wb') as f:
                    f.write(text if isinstance(text, bytes) else text.encode('utf-8'))
                found = self.inspect('0.3.1')
                self.assertEqual((found.state, found.manifest, found.edited),
                                 (skill_install.UNKNOWN, skill_install.MANIFEST_UNREADABLE, True))
                self.assertEqual(found.installed_version, '0.3.1')       # SKILL.md still says

    def test_a_manifest_that_is_far_too_long_is_not_read(self):
        self.install('0.3.1')
        self.write_manifest('{"format": 1, "version": null, "files": {}, "pad": "%s"}' % ('x' * (2 << 20)))
        self.assertEqual(self.inspect('0.3.1').manifest, skill_install.MANIFEST_UNREADABLE)

    def test_a_manifest_from_the_future_is_unknown_and_says_so(self):
        self.install('0.3.1')
        self.write_manifest({'format': 2, 'version': '0.9.9', 'files': {}, 'new': 'field'})
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.manifest, found.edited),
                         (skill_install.UNKNOWN, skill_install.MANIFEST_NEWER_FORMAT, True))

    def test_a_manifest_that_is_a_link_is_not_followed(self):
        if os.name != 'posix':
            self.skipTest('symlinks need POSIX here')
        self.install('0.3.1')
        outside = os.path.join(self.tmp.name, 'outside.json')
        os.replace(os.path.join(self.dest, MANIFEST), outside)
        os.symlink(outside, os.path.join(self.dest, MANIFEST))
        self.assertEqual(self.inspect('0.3.1').manifest, skill_install.MANIFEST_UNREADABLE)

    def test_extra_keys_of_a_manifest_are_ignored(self):
        self.install('0.3.1')
        data = self.manifest()
        data['written_by'] = 'a later app'
        self.write_manifest(data)
        self.assertEqual(self.inspect('0.3.1').state, skill_install.CURRENT)

    def test_a_file_where_the_folder_should_be_is_unknown(self):
        write(self.dest, 'not a folder')
        found = self.inspect()
        self.assertEqual((found.state, found.edited, found.link), (skill_install.UNKNOWN, True, False))

    def test_a_symlink_inside_the_folder_is_an_edit_and_is_not_followed(self):
        if os.name != 'posix':
            self.skipTest('symlinks need POSIX here')
        self.install('0.3.1')
        outside = os.path.join(self.tmp.name, 'outside')
        write(os.path.join(outside, 'secret.txt'), 'x')
        os.symlink(outside, os.path.join(self.dest, 'linked'))
        found = self.inspect('0.3.1')
        self.assertEqual(found.added, ('linked',))          # the link, not outside/secret.txt

    def test_the_apps_own_missing_skill_raises(self):
        self.install('0.3.1')
        with self.assertRaises(ValueError):
            skill_install.inspect('0.3.1', self.dest, os.path.join(self.tmp.name, 'no-such-folder'))
        # a caller that only wants what the folder holds does not read the app's skill
        found = skill_install.inspect('0.3.1', self.dest, os.path.join(self.tmp.name, 'no-such-folder'),
                                      compare_content=False)
        self.assertEqual(found.state, skill_install.CURRENT)


@unittest.skipUnless(os.name == 'posix', 'symlinks need POSIX here')
class InspectLinks(Case):
    def make_link(self):
        """A developer's checkout, linked in: the skill's files with a file of their own."""
        self.checkout = os.path.join(self.tmp.name, 'checkout')
        write(os.path.join(self.checkout, 'SKILL.md'),
              '---\nname: x\nmetadata:\n  whispernib-version: "0.2.9"\n---\nmine\n')
        write(os.path.join(self.checkout, 'scripts', 'dev.sh'), 'dev')
        os.makedirs(self.skills)
        os.symlink(self.checkout, self.dest)
        self.before = tree(self.checkout)

    def test_a_linked_folder_is_unknown_and_names_its_target(self):
        self.make_link()
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.link, found.edited, found.installed_version),
                         (skill_install.UNKNOWN, True, True, '0.2.9'))
        self.assertEqual(found.link_target, os.path.realpath(self.checkout))
        self.assertEqual(tree(self.checkout), self.before)        # looking changes nothing

    def test_a_link_that_points_nowhere_is_unknown_not_missing(self):
        os.makedirs(self.skills)
        os.symlink(os.path.join(self.tmp.name, 'gone'), self.dest)
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.link, found.installed_version), (skill_install.UNKNOWN, True, None))


class Overwrite(Case):
    def test_an_existing_unedited_folder_is_replaced_not_merged_and_deleted(self):
        self.install('0.3.0')
        write(os.path.join(self.dest, '.DS_Store'), 'a dropping is not an edit')
        result = self.install('0.3.1')
        self.assertEqual((result.path, result.replaced, result.leftover, result.backup),
                         (self.dest, True, None, None))
        files = tree(self.dest)
        self.assertEqual(sorted(files), sorted(skill_export.skill_files(self.root) + [MANIFEST]))
        self.assertEqual(self.manifest()['version'], '0.3.1')
        self.assertEqual(self.siblings(), ['whisper-server-setup'])          # no .bak, no hidden folder
        self.assertFalse(os.path.exists(self.backups))                       # nothing was worth keeping

    def test_an_edited_folder_is_kept_in_the_backup_place_and_replaced(self):
        self.install('0.3.0')
        self.edit()
        write(os.path.join(self.dest, 'mine.txt'), 'my notes')
        before = tree(self.dest)
        result = self.install('0.3.1')
        expected = os.path.join(self.backups, 'whisper-server-setup-' + STAMP)
        self.assertEqual(result.backup, expected)
        self.assertEqual(tree(expected), before)                             # whole, as it was
        self.assertEqual(self.manifest()['version'], '0.3.1')
        self.assertNotIn('mine.txt', tree(self.dest))
        self.assertEqual(self.siblings(), ['whisper-server-setup'])          # not inside `skills`
        self.assertEqual(self.backup_names(), ['whisper-server-setup-' + STAMP])

    def test_one_extra_file_is_enough_to_keep_the_folder(self):
        self.install('0.3.0')
        write(os.path.join(self.dest, 'extra.txt'), 'x')
        self.assertEqual(os.path.basename(self.install('0.3.1').backup), 'whisper-server-setup-' + STAMP)

    def test_a_missing_file_is_enough_to_keep_the_folder(self):
        self.install('0.3.0')
        os.remove(os.path.join(self.dest, 'assets', 'a.yaml'))
        self.assertIsNotNone(self.install('0.3.1').backup)

    def test_a_folder_without_a_manifest_is_kept_too(self):
        old = self.plant_old()
        result = self.install('0.3.1')
        self.assertEqual(tree(result.backup), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_a_manifest_that_cannot_be_read_keeps_the_folder(self):
        self.install('0.3.0')
        self.write_manifest('{')
        self.assertIsNotNone(self.install('0.3.1').backup)

    def test_a_file_where_the_folder_was_is_kept_as_well(self):
        write(self.dest, 'a file')
        result = self.install('0.3.1')
        with open(result.backup, encoding='utf-8') as f:
            self.assertEqual(f.read(), 'a file')

    def test_a_backup_never_overwrites_an_earlier_one(self):
        names = []
        for count in range(3):
            self.install('0.3.0')
            self.edit(text=f'edit {count}\n')
            names.append(self.install('0.3.1', now=NOW).backup)          # the same second each time
        self.assertEqual(len(set(names)), 3, names)
        self.assertEqual([os.path.basename(n) for n in names],
                         ['whisper-server-setup-' + STAMP, 'whisper-server-setup-' + STAMP + '-2',
                          'whisper-server-setup-' + STAMP + '-3'])
        for count, name in enumerate(names):
            self.assertEqual(tree(name)['scripts/run.sh'], f'edit {count}\n'.encode())

    def test_a_backup_made_before_is_left_alone(self):
        write(os.path.join(self.backups, 'whisper-server-setup-' + STAMP, 'keep.txt'), 'earlier')
        self.install('0.3.0')
        self.edit()
        result = self.install('0.3.1')
        self.assertTrue(result.backup.endswith('-2'))
        self.assertEqual(tree(os.path.join(self.backups, 'whisper-server-setup-' + STAMP)),
                         {'keep.txt': b'earlier'})

    def test_a_stale_backup_of_an_earlier_crash_does_not_block_the_next_install(self):
        self.install('0.3.0')
        os.makedirs(self.dest + '.bak')
        write(os.path.join(self.dest + '.bak', 'x'), 'stale')
        self.install('0.3.1')
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_a_backup_that_cannot_be_removed_is_told_to_the_caller(self):
        self.install('0.3.0')
        real = skill_install._remove
        calls = []

        def remove(path):
            calls.append(path)
            if path.endswith('.bak') and len(calls) > 2:        # the removal after the swap
                raise PermissionError('held open')
            return real(path)
        with mock.patch.object(skill_install, '_remove', side_effect=remove):
            result = self.install('0.3.1')
        self.assertEqual(result.leftover, self.dest + '.bak')
        self.assertEqual(sorted(tree(self.dest)), sorted(skill_export.skill_files(self.root) + [MANIFEST]))


class Failures(Case):
    def test_a_failure_in_the_middle_of_the_copy_keeps_the_old_folder_untouched(self):
        old = self.plant_old()
        real_open = open
        opened = []

        def failing_open(path, *args, **kwargs):
            if '.whisper-server-setup.new' in str(path) and 'w' in (args[0] if args else kwargs.get('mode', '')):
                opened.append(path)
                if len(opened) == 3:
                    raise OSError(28, 'No space left on device', path)
            return real_open(path, *args, **kwargs)
        with mock.patch('builtins.open', side_effect=failing_open):
            with self.assertRaises(OSError):
                skill_install.install('0.3.0', self.dest)
        self.assertGreaterEqual(len(opened), 3)                 # control: it did fail MID-copy
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])   # the half copy is gone too
        self.assertFalse(os.path.exists(self.backups))

    def test_the_simulated_full_disk_leaves_the_old_folder_and_is_spent_after_one_use(self):
        old = self.plant_old()
        self.addCleanup(simulate.disarm)
        simulate.arm('export')
        with self.assertRaises(OSError):
            skill_install.install('0.3.0', self.dest)
        self.assertEqual(tree(self.dest), old)
        skill_install.install('0.3.0', self.dest)               # control: the next one works
        self.assertEqual(sorted(tree(self.dest)), sorted(skill_export.skill_files() + [MANIFEST]))

    def test_a_failed_rename_into_place_puts_an_unedited_folder_back(self):
        self.install('0.3.0')
        old = tree(self.dest)
        real = os.rename

        def rename(src, dst):
            if os.path.basename(src).startswith('.whisper-server-setup.new'):
                raise PermissionError('denied')       # the rollback (backup -> dest) goes through
            return real(src, dst)
        with mock.patch.object(skill_install.os, 'rename', side_effect=rename):
            with self.assertRaises(PermissionError):
                self.install('0.3.1')
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_a_failed_rename_into_place_puts_an_edited_folder_back_from_the_backup_place(self):
        self.install('0.3.0')
        self.edit()
        old = tree(self.dest)
        real = os.rename

        def rename(src, dst):
            if os.path.basename(src).startswith('.whisper-server-setup.new'):
                raise PermissionError('denied')
            return real(src, dst)
        with mock.patch.object(skill_install.os, 'rename', side_effect=rename):
            with self.assertRaises(PermissionError):
                self.install('0.3.1')
        self.assertEqual(tree(self.dest), old)                  # back where it was, edits and all
        self.assertEqual(self.siblings(), ['whisper-server-setup'])
        self.assertEqual(self.backup_names(), [])               # nothing half-kept

    def test_a_folder_that_cannot_be_moved_aside_stays_and_leaves_no_backup_place(self):
        self.install('0.3.0')
        self.edit()
        old = tree(self.dest)
        real = os.rename

        def rename(src, dst):
            if src == self.dest:
                raise PermissionError('a file is open')
            return real(src, dst)
        with mock.patch.object(skill_install.os, 'rename', side_effect=rename):
            with self.assertRaises(PermissionError):
                self.install('0.3.1')
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])
        self.assertFalse(os.path.exists(self.backups))          # an empty one made for it is taken away

    def test_a_skill_md_without_its_version_line_raises_and_changes_nothing(self):
        old = self.plant_old()
        with tempfile.TemporaryDirectory() as root:
            write(os.path.join(root, 'SKILL.md'), '---\nname: x\n---\nno version line\n')
            with self.assertRaises(ValueError):
                skill_install.install('0.3.0', self.dest, root=root)
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'needs POSIX permissions and not root')
    def test_a_folder_that_cannot_be_written_is_a_permission_error_and_nothing_is_made(self):
        os.makedirs(self.skills)
        os.chmod(self.skills, 0o500)
        self.addCleanup(os.chmod, self.skills, 0o700)
        with self.assertRaises(PermissionError):
            skill_install.install('0.3.0', self.dest)
        self.assertEqual(self.siblings(), [])


class AnEmptySkillFolder(Case):
    """The parent hit this silently: a missing or empty skill folder made an empty zip."""

    def missing(self):
        return os.path.join(self.tmp.name, 'no-such-skill')

    def empty(self):
        path = os.path.join(self.tmp.name, 'empty-skill')
        os.makedirs(os.path.join(path, 'scripts'))             # folders, no file
        return path

    def test_the_contents_of_a_missing_or_empty_folder_raise(self):
        for label, root in (('missing', self.missing()), ('empty', self.empty())):
            with self.subTest(label), self.assertRaises(ValueError):
                list(skill_export.skill_contents('0.3.1', root))

    def test_control_the_real_folder_and_a_made_one_give_files(self):
        self.assertTrue(list(skill_export.skill_contents('0.3.1')))
        self.assertTrue(list(skill_export.skill_contents('0.3.1', self.root)))

    def test_a_zip_is_not_written_and_nothing_is_left_behind(self):
        for label, root in (('missing', self.missing()), ('empty', self.empty())):
            with self.subTest(label):
                dest = os.path.join(self.tmp.name, f'{label}.zip')
                with self.assertRaises(ValueError):
                    skill_export.write_zip(dest, '0.3.1', root)
                self.assertEqual([n for n in os.listdir(self.tmp.name) if n.startswith(f'{label}.zip')], [])

    def test_an_install_raises_and_leaves_the_old_folder_and_makes_no_new_one(self):
        old = self.plant_old()
        with self.assertRaises(ValueError):
            skill_install.install('0.3.1', self.dest, self.empty())
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])
        self.assertFalse(os.path.exists(self.backups))

    def test_a_fresh_install_of_an_empty_skill_makes_nothing(self):
        with self.assertRaises(ValueError):
            skill_install.install('0.3.1', self.dest, self.missing())
        self.assertFalse(os.path.lexists(self.dest))
        self.assertEqual(self.siblings(), [])


class Linked(Case):
    """A symlink (a developer's checkout) or a junction stands for another folder."""

    def setUp(self):
        super().setUp()
        if os.name != 'posix':
            self.skipTest('symlinks need POSIX here')
        self.checkout = os.path.join(self.tmp.name, 'checkout')
        write(os.path.join(self.checkout, 'SKILL.md'), 'my checkout')
        write(os.path.join(self.checkout, 'scripts', 'dev.sh'), 'dev')
        self.before = tree(self.checkout)
        os.makedirs(self.skills)
        os.symlink(self.checkout, self.dest)

    def test_remove_removes_the_link_and_never_touches_the_target(self):
        result = skill_install.remove(self.dest, NOW)
        self.assertEqual((result.action, result.backup, result.link_target),
                         (skill_install.UNLINKED, None, os.path.realpath(self.checkout)))
        self.assertFalse(os.path.lexists(self.dest))
        self.assertEqual(tree(self.checkout), self.before)
        self.assertFalse(os.path.exists(self.backups))

    def test_update_replaces_the_link_and_writes_nothing_through_it(self):
        result = self.install('0.3.1')
        self.assertIsNone(result.backup)                         # the checkout is not ours to keep
        self.assertFalse(os.path.islink(self.dest))
        self.assertEqual(tree(self.checkout), self.before)       # not a file added, changed or removed
        self.assertEqual(self.manifest()['version'], '0.3.1')
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_a_link_to_a_folder_that_is_gone_is_replaced_and_removed_the_same_way(self):
        os.remove(self.dest)
        os.symlink(os.path.join(self.tmp.name, 'gone'), self.dest)
        self.assertEqual(skill_install.remove(self.dest, NOW).action, skill_install.UNLINKED)
        self.assertFalse(os.path.lexists(self.dest))
        os.symlink(os.path.join(self.tmp.name, 'gone'), self.dest)
        self.assertFalse(self.install('0.3.1').backup)
        self.assertFalse(os.path.islink(self.dest))

    def test_a_link_to_a_file_is_removed_as_a_link(self):
        os.remove(self.dest)
        target_file = os.path.join(self.tmp.name, 'file.txt')
        write(target_file, 'keep me')
        os.symlink(target_file, self.dest)
        self.assertEqual(skill_install.remove(self.dest, NOW).action, skill_install.UNLINKED)
        self.assertEqual(open(target_file, encoding='utf-8').read(), 'keep me')

    def test_a_failure_to_remove_the_link_leaves_it(self):
        with mock.patch.object(skill_install.os, 'unlink', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                skill_install.remove(self.dest, NOW)
        self.assertTrue(os.path.islink(self.dest))
        self.assertEqual(tree(self.checkout), self.before)


class AJunction(Case):
    """A junction cannot be made on Linux: `is_link` is the one place that tells (and it is
    replaced here), so a plain folder stands in for the junction's target and must never be
    emptied through it."""

    def setUp(self):
        super().setUp()
        write(os.path.join(self.dest, 'SKILL.md'), 'what the junction shows')
        write(os.path.join(self.dest, 'scripts', 'dev.sh'), 'dev')
        self.before = tree(self.dest)
        real = skill_install.is_link
        # the folder, and the name it is parked under for an instant: a renamed junction is still one
        patch = mock.patch.object(skill_install, 'is_link',
                                  side_effect=lambda p: (os.path.lexists(p) and p in (self.dest, self.dest + '.bak'))
                                  or real(p))
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_is_inspected_as_a_link_and_not_read_as_a_manifest_folder(self):
        found = self.inspect('0.3.1')
        self.assertEqual((found.state, found.link), (skill_install.UNKNOWN, True))

    def test_remove_never_deletes_what_is_in_it(self):
        # an empty junction goes with `rmdir`; one that shows files would need a recursive
        # delete, which is exactly what is refused: the error is raised and nothing is lost
        with self.assertRaises(OSError):
            skill_install.remove(self.dest, NOW)
        self.assertEqual(tree(self.dest), self.before)
        self.assertFalse(os.path.exists(self.backups))

    def test_an_empty_one_is_removed_with_rmdir(self):
        empty = os.path.join(self.skills, 'other')
        os.makedirs(empty)
        with mock.patch.object(skill_install, 'is_link', side_effect=lambda p: p == empty):
            result = skill_install.remove(empty, NOW)
        self.assertEqual(result.action, skill_install.UNLINKED)
        self.assertFalse(os.path.lexists(empty))

    def test_update_does_not_write_through_it_nor_delete_what_it_shows(self):
        result = self.install('0.3.1')
        self.assertIsNone(result.backup)
        self.assertEqual(tree(self.dest + '.bak'), self.before)  # the "junction" is parked, not emptied...
        self.assertEqual(result.leftover, self.dest + '.bak')    # ...and said so, for the caller to tell
        self.assertEqual(self.manifest()['version'], '0.3.1')    # the new folder is a real one
        self.assertNotIn('scripts/dev.sh', tree(self.dest))


class RemoveStates(Case):
    def remove(self, now=NOW):
        return skill_install.remove(self.dest, now)

    def test_nothing_there_is_absent(self):
        self.assertEqual(self.remove(), skill_install.Removed(self.dest, skill_install.ABSENT))

    def test_an_unedited_folder_is_deleted_and_leaves_nothing_anywhere(self):
        self.install('0.3.1')
        result = self.remove()
        self.assertEqual((result.action, result.backup, result.leftover), (skill_install.DELETED, None, None))
        self.assertFalse(os.path.lexists(self.dest))
        self.assertEqual(self.siblings(), [])
        self.assertFalse(os.path.exists(self.backups))

    def test_the_droppings_do_not_make_it_edited(self):
        self.install('0.3.1')
        write(os.path.join(self.dest, '.DS_Store'), 'x')
        write(os.path.join(self.dest, '__pycache__', 'a.pyc'), 'x')
        self.assertEqual(self.remove().action, skill_install.DELETED)

    def test_an_edited_folder_is_moved_to_the_backup_place(self):
        self.install('0.3.1')
        self.edit()
        before = tree(self.dest)
        result = self.remove()
        self.assertEqual(result.action, skill_install.MOVED)
        self.assertEqual(result.backup, os.path.join(self.backups, 'whisper-server-setup-' + STAMP))
        self.assertEqual(tree(result.backup), before)
        self.assertFalse(os.path.lexists(self.dest))
        self.assertEqual(self.siblings(), [])

    def test_extra_files_and_missing_files_move_it_too(self):
        for change in ('extra', 'missing'):
            with self.subTest(change):
                self.install('0.3.1')
                if change == 'extra':
                    write(os.path.join(self.dest, 'mine.txt'), 'x')
                else:
                    os.remove(os.path.join(self.dest, 'assets', 'a.yaml'))
                self.assertEqual(self.remove(now=NOW + datetime.timedelta(seconds=len(self.backup_names()))).action,
                                 skill_install.MOVED)

    def test_a_folder_with_no_manifest_is_moved_not_deleted(self):
        old = self.plant_old()
        result = self.remove()
        self.assertEqual((result.action, tree(result.backup)), (skill_install.MOVED, old))

    def test_a_manifest_from_the_future_is_moved_not_deleted(self):
        self.install('0.3.1')
        self.write_manifest({'format': 7, 'files': {}})
        self.assertEqual(self.remove().action, skill_install.MOVED)

    def test_a_backup_made_by_a_removal_never_overwrites_an_earlier_one(self):
        backups = []
        for count in range(2):
            self.install('0.3.1')
            self.edit(text=f'edit {count}\n')
            backups.append(self.remove().backup)
        self.assertEqual(len(set(backups)), 2)
        for count, path in enumerate(backups):
            self.assertEqual(tree(path)['scripts/run.sh'], f'edit {count}\n'.encode())

    def test_it_looks_at_the_folder_when_it_acts_not_when_the_page_looked(self):
        self.install('0.3.1')
        self.assertEqual(self.inspect('0.3.1').edited, False)    # what a page read earlier: unedited
        self.edit()                                              # ... and then the user edited a file
        result = self.remove()
        self.assertEqual(result.action, skill_install.MOVED)     # so it was kept, not deleted
        self.assertEqual(tree(result.backup)['scripts/run.sh'], b'my own change\n')

    def test_an_update_looks_at_the_folder_when_it_acts_too(self):
        self.install('0.3.0')
        self.assertFalse(self.inspect('0.3.1').edited)
        self.edit()
        self.assertIsNotNone(self.install('0.3.1').backup)

    def test_what_was_installed_by_the_removal_of_a_file_is_never_outside_the_two_places(self):
        other = os.path.join(self.skills, 'another-skill')
        write(os.path.join(other, 'SKILL.md'), 'not ours')
        sibling = os.path.join(self.config, 'settings.json')
        write(sibling, '{}')
        self.install('0.3.1')
        self.edit()
        self.remove()
        self.assertEqual(tree(other), {'SKILL.md': b'not ours'})
        self.assertEqual(open(sibling, encoding='utf-8').read(), '{}')
        self.assertEqual(sorted(os.listdir(self.config)), ['settings.json', 'skills', skill_install.BACKUP_DIR])

    def test_the_simulated_failure_leaves_the_folder_as_it_was_and_is_spent_after_one_use(self):
        self.install('0.3.1')
        before = tree(self.dest)
        self.addCleanup(simulate.disarm)
        simulate.arm('skill-remove')
        with self.assertRaises(PermissionError):
            self.remove()
        self.assertEqual(tree(self.dest), before)
        self.assertEqual(self.remove().action, skill_install.DELETED)     # control: the next one works


class RemoveFailures(Case):
    def test_a_folder_that_cannot_be_moved_out_stays_whole_and_leaves_no_backup_place(self):
        self.install('0.3.1')
        before = tree(self.dest)
        real = os.rename

        def rename(src, dst):
            if src == self.dest:
                raise PermissionError('a file is open')
            return real(src, dst)
        with mock.patch.object(skill_install.os, 'rename', side_effect=rename):
            with self.assertRaises(PermissionError):
                skill_install.remove(self.dest, NOW)
        self.assertEqual(tree(self.dest), before)
        self.assertFalse(os.path.exists(self.backups))

    def test_an_edited_folder_that_cannot_be_moved_stays_whole(self):
        self.install('0.3.1')
        self.edit()
        before = tree(self.dest)
        real = os.rename

        def rename(src, dst):
            if src == self.dest:
                raise PermissionError('a file is open')
            return real(src, dst)
        with mock.patch.object(skill_install.os, 'rename', side_effect=rename):
            with self.assertRaises(PermissionError):
                skill_install.remove(self.dest, NOW)
        self.assertEqual(tree(self.dest), before)
        self.assertFalse(os.path.exists(self.backups))

    def test_a_delete_that_stops_half_way_is_outside_skills_and_told(self):
        self.install('0.3.1')
        with mock.patch.object(skill_install.shutil, 'rmtree', side_effect=PermissionError('locked')):
            result = skill_install.remove(self.dest, NOW)
        self.assertEqual(result.action, skill_install.DELETED)
        self.assertIsNotNone(result.leftover)
        self.assertTrue(os.path.isdir(result.leftover))
        self.assertEqual(os.path.dirname(result.leftover), self.backups)    # not in `skills`
        self.assertEqual(self.siblings(), [])                               # no second skill to load
        self.assertFalse(os.path.lexists(self.dest))

    def test_a_failed_audit_is_not_taken_for_an_unedited_folder(self):
        self.install('0.3.1')
        with mock.patch.object(skill_install, '_audit', side_effect=PermissionError('unreadable')):
            result = skill_install.remove(self.dest, NOW)
        self.assertEqual(result.action, skill_install.MOVED)                # kept: it was not proved clean


if __name__ == '__main__':
    unittest.main()
