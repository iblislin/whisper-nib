# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#44 step 3, Q7: the Linux names (bin/whispernib, systemd/whispernib.service) and
tools/migrate-linux-names.sh, run against a fake HOME with a fake `systemctl` on PATH that
records every call and keeps its links in the fake unit directory. Nothing outside the temp
directory is read or written.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_migrate_linux_names
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO, 'tools', 'migrate-linux-names.sh')

# A systemctl stand-in: logs its arguments; disable/link/enable act on $UNIT_DIR like the real
# one for user units; is-active says inactive unless FAKE_ACTIVE names the unit.
FAKE_SYSTEMCTL = r'''#!/bin/sh
printf '%s\n' "$*" >> "$FAKE_LOG"
UNIT_DIR="$HOME/.config/systemd/user"
[ "$1" = --user ] || exit 9
shift
cmd=$1; shift
[ "${1:-}" = -- ] && shift
case "$cmd" in
  disable) rm -f "$UNIT_DIR/$1" "$UNIT_DIR"/*.wants/"$1" ;;
  link) ln -s "$1" "$UNIT_DIR/$(basename "$1")" ;;
  enable) mkdir -p "$UNIT_DIR/graphical-session.target.wants"
          ln -s "$UNIT_DIR/$1" "$UNIT_DIR/graphical-session.target.wants/$1" ;;
  daemon-reload) ;;
  is-active) case " $* " in *" ${FAKE_ACTIVE:-@none@} "*) exit 0 ;; *) exit 3 ;; esac ;;
  *) exit 8 ;;
esac
'''
MUTATING = ('disable', 'link', 'enable', 'daemon-reload')


def tree(root):
    """Every path under `root` with what it is: a link's target, a file's bytes."""
    out = {}
    for d, dirs, files in os.walk(root):
        for name in dirs + files:
            p = os.path.join(d, name)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = ('link', os.readlink(p))
            elif os.path.isfile(p):
                with open(p, 'rb') as f:
                    out[rel] = ('file', f.read())
    return out


class Names(unittest.TestCase):
    def test_bin_whisperwriter_is_a_git_symlink_to_the_real_script(self):
        out = subprocess.run(['git', '-C', REPO, 'ls-files', '-s', 'bin/whisperwriter', 'bin/whispernib'],
                             capture_output=True, text=True, check=True).stdout.splitlines()
        modes = {line.split('\t')[1]: line.split()[0] for line in out}
        self.assertEqual(modes, {'bin/whisperwriter': '120000', 'bin/whispernib': '100755'})
        self.assertEqual(os.readlink(os.path.join(REPO, 'bin', 'whisperwriter')), 'whispernib')
        self.assertTrue(os.path.samefile(os.path.join(REPO, 'bin', 'whisperwriter'),
                                         os.path.join(REPO, 'bin', 'whispernib')))

    def test_the_unit_is_renamed_and_tags_its_journal_lines(self):
        self.assertFalse(os.path.exists(os.path.join(REPO, 'systemd', 'whisperwriter.service')))
        with open(os.path.join(REPO, 'systemd', 'whispernib.service'), encoding='utf-8') as f:
            unit = f.read()
        self.assertIn('\nExecStart=%h/bin/whispernib\n', unit)
        self.assertIn('\nSyslogIdentifier=whispernib\n', unit)
        self.assertIn('\nRestartPreventExitStatus=3\n', unit)

    def test_no_unit_names_a_home_directory(self):
        for name in sorted(os.listdir(os.path.join(REPO, 'systemd'))):
            with open(os.path.join(REPO, 'systemd', name), encoding='utf-8') as f:
                text = f.read()
            with self.subTest(unit=name):
                self.assertNotRegex(text, r'^Documentation=file:', 'no file:// URI with a home path')
                self.assertNotIn('/home/', text)

    def test_the_journal_readers_take_both_tags_and_both_units(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader('review_web', os.path.join(REPO, 'bin', 'whisper-review-web'))
        spec = importlib.util.spec_from_loader('review_web', loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        for tag in ('whispernib', 'whisperwriter'):
            line = f'2026-12-08T10:00:00+08:00 host {tag}[123]: x Post-processed line: 你好'
            with self.subTest(tag=tag):
                m = mod.JOURNAL_LINE_RE.match(line)
                self.assertIsNotNone(m)
                self.assertEqual(m.group('text'), '你好')
        self.assertIsNone(mod.JOURNAL_LINE_RE.match(
            '2026-12-08T10:00:00+08:00 host python[1]: Post-processed line: x'))
        self.assertEqual(mod.JOURNAL_UNITS, ('whispernib.service', 'whisperwriter.service'))
        with open(os.path.join(REPO, 'tools', 'dictation_stats.py'), encoding='utf-8') as f:
            self.assertIn("'-u', 'whispernib.service', '-u', 'whisperwriter.service'", f.read())

    def test_the_tools_restart_the_new_unit(self):
        with open(os.path.join(REPO, 'bin', 'whisper-profile'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('systemctl --user restart whispernib.service', text)
        self.assertNotRegex(text, r'(?m)^[^#]*whisperwriter\.service')


@unittest.skipUnless(shutil.which('sh') and shutil.which('readlink'), 'needs sh and GNU readlink')
class MigrateScript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, 'home')
        self.units = os.path.join(self.home, '.config', 'systemd', 'user')
        self.bin = os.path.join(self.home, 'bin')
        fakebin = os.path.join(self.tmp.name, 'fakebin')
        os.makedirs(fakebin)
        with open(os.path.join(fakebin, 'systemctl'), 'w') as f:
            f.write(FAKE_SYSTEMCTL)
        os.chmod(os.path.join(fakebin, 'systemctl'), 0o755)
        self.log = os.path.join(self.tmp.name, 'systemctl.log')
        self.env = {'HOME': self.home, 'PATH': fakebin + os.pathsep + '/usr/bin:/bin',
                    'FAKE_LOG': self.log, 'LC_ALL': 'C.UTF-8'}

    def install_old(self, enabled=True, xinitrc=True):
        """What a machine set up before the rename has (docs/NOTES-zh-TW.md)."""
        os.makedirs(self.bin)
        os.symlink(os.path.join(REPO, 'bin', 'whisperwriter'), os.path.join(self.bin, 'whisperwriter'))
        os.symlink(os.path.join(REPO, 'bin', 'whisper-correct'), os.path.join(self.bin, 'whisper-correct'))
        os.makedirs(self.units)
        old = os.path.join(self.units, 'whisperwriter.service')
        os.symlink(os.path.join(REPO, 'systemd', 'whisperwriter.service'), old)     # dangling now
        if enabled:
            wants = os.path.join(self.units, 'graphical-session.target.wants')
            os.makedirs(wants)
            os.symlink(old, os.path.join(wants, 'whisperwriter.service'))
        if xinitrc:
            with open(os.path.join(self.home, '.xinitrc'), 'w', encoding='utf-8') as f:
                f.write('xrdb ~/.Xresources\nsystemctl --user start whisperwriter.service &\nexec i3\n')

    def run_script(self, *args, active=None):
        env = dict(self.env)
        if active:
            env['FAKE_ACTIVE'] = active
        if os.path.exists(self.log):
            os.remove(self.log)
        r = subprocess.run(['sh', SCRIPT, *args], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = []
        if os.path.exists(self.log):
            with open(self.log) as f:
                calls = f.read().splitlines()
        return r.stdout, calls

    def mutating(self, calls):
        return [c for c in calls if c.split()[1] in MUTATING]

    def test_the_default_is_a_dry_run_that_changes_nothing(self):
        self.install_old()
        before = tree(self.home)
        out, calls = self.run_script()
        self.assertEqual(tree(self.home), before)
        self.assertEqual(self.mutating(calls), [], calls)
        self.assertIn('would run: systemctl --user disable -- whisperwriter.service', out)
        self.assertIn('would run: systemctl --user link -- ' + os.path.join(REPO, 'systemd', 'whispernib.service'), out)
        self.assertIn('dry run:', out)

    def test_apply_moves_the_links_and_the_unit_and_keeps_it_enabled(self):
        self.install_old()
        with open(os.path.join(self.home, '.xinitrc'), 'rb') as f:
            xinitrc = f.read()
        out, calls = self.run_script('--apply')
        self.assertEqual(os.readlink(os.path.join(self.bin, 'whisperwriter')), os.path.join(REPO, 'bin', 'whispernib'))
        self.assertEqual(os.readlink(os.path.join(self.bin, 'whispernib')), os.path.join(REPO, 'bin', 'whispernib'))
        self.assertEqual(os.readlink(os.path.join(self.bin, 'whisper-correct')),
                         os.path.join(REPO, 'bin', 'whisper-correct'), 'other links untouched')
        self.assertFalse(os.path.lexists(os.path.join(self.units, 'whisperwriter.service')))
        self.assertFalse(os.path.lexists(os.path.join(self.units, 'graphical-session.target.wants', 'whisperwriter.service')))
        self.assertEqual(os.readlink(os.path.join(self.units, 'whispernib.service')),
                         os.path.join(REPO, 'systemd', 'whispernib.service'))
        self.assertTrue(os.path.lexists(os.path.join(self.units, 'graphical-session.target.wants', 'whispernib.service')))
        self.assertEqual(self.mutating(calls), [
            '--user disable -- whisperwriter.service',
            '--user link -- ' + os.path.join(REPO, 'systemd', 'whispernib.service'),
            '--user daemon-reload',
            '--user enable -- whispernib.service'])
        with open(os.path.join(self.home, '.xinitrc'), 'rb') as f:
            self.assertEqual(f.read(), xinitrc, 'dotfiles are never edited')
        self.assertIn('edit by hand: ' + os.path.join(self.home, '.xinitrc') + ':2', out)
        self.assertIn('new:  systemctl --user start whispernib.service &', out)

    def test_a_second_run_changes_nothing(self):
        self.install_old()
        self.run_script('--apply')
        before = tree(self.home)
        out, calls = self.run_script('--apply')
        self.assertEqual(tree(self.home), before)
        self.assertEqual(self.mutating(calls), [], calls)
        self.assertIn('nothing to change', out)

    def test_a_unit_that_was_not_enabled_is_not_enabled(self):
        self.install_old(enabled=False)
        _, calls = self.run_script('--apply')
        self.assertNotIn('--user enable -- whispernib.service', calls)
        self.assertIn('--user link -- ' + os.path.join(REPO, 'systemd', 'whispernib.service'), calls)

    def test_things_it_did_not_install_are_left_alone(self):
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, 'whisperwriter'), 'w') as f:
            f.write('#!/bin/sh\n')
        os.makedirs(self.units)
        os.symlink('/elsewhere/whisperwriter.service', os.path.join(self.units, 'whisperwriter.service'))
        before = tree(self.home)
        out, calls = self.run_script('--apply')
        self.assertEqual(tree(self.home), before)
        self.assertEqual(self.mutating(calls), [])
        self.assertEqual(len(re.findall(r'^note: .*left alone$', out, re.M)), 2, out)

    def test_a_machine_without_the_old_install_gets_nothing(self):
        os.makedirs(self.home)
        out, calls = self.run_script('--apply')
        self.assertEqual(tree(self.home), {})
        self.assertEqual(self.mutating(calls), [])
        self.assertIn('nothing to change', out)

    def test_a_running_old_unit_is_reported_not_restarted(self):
        self.install_old()
        out, calls = self.run_script('--apply', active='whisperwriter.service')
        self.assertIn('systemctl --user stop whisperwriter.service && systemctl --user start whispernib.service', out)
        for c in calls:
            self.assertNotRegex(c, r'\b(start|stop|restart)\b')

    def test_unknown_arguments_are_refused(self):
        os.makedirs(self.home)
        r = subprocess.run(['sh', SCRIPT, '--force'], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)


if __name__ == '__main__':
    unittest.main()
