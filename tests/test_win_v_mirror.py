# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#32: neutral `vX.Y.Z` release tags, and the `win-vX.Y.Z` mirror CI keeps until 0.4.0 for the apps
whose updater only knows win-v tags (.github/workflows/windows-msi.yml, job `win-v-mirror`;
packaging/windows/ci.py `win-mirror-assets` / `win-mirror-sums`).

What is pinned:

  - which assets the mirror holds: EXACTLY what the old updaters fetch (OLD_UPDATERS below, read
    from the released sources with `git show win-vX.Y.Z:<file>`), and the current updater picks a
    release made of nothing else;
  - the mirror job: runs after the build, only for a v tag, only with the job's GITHUB_TOKEN (a tag
    pushed with it starts no workflow, so the mirror cannot loop; a personal token would), and its
    script copies the assets from the v release with verified digests, creates the win-v tag on the
    same commit, flags the release like the v one, uploads SHA256SUMS.txt last and reads the files
    back, all run here against a stand-in `gh` and `git`;
  - the stop: the mirror ends at 0.4.0, and these tests fail once pyproject.toml reaches it while
    the mirror is still wired in.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_win_v_mirror
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

import ci  # noqa: E402
from whisperwriter import updater  # noqa: E402

WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml')
JOB = 'win-v-mirror'

# What every installed updater of the win-v era fetches from a release, read from the released
# sources (`git show win-v0.2.4:src/whisperwriter/updater.py` and the others). Every one lists
# the releases of the repository, takes win-vX.Y.Z (and -rc.N on beta) tags, and fetches the app
# MSI named below plus SHA256SUMS.txt, whose line for that MSI name it verifies against.
#
#   0.2.0        src/updater.py: TAG_RE/RC_TAG_RE 54-55, msi_asset_name 128-130 (the old name
#                only), fetch_variant=APP_VARIANT 528/548
#   0.2.1        src/whisperwriter/updater.py: TAG_RE 57-58, msi_asset_names 152-158 (the new name
#                first, then the old one), fetch_variant=APP_VARIANT 593/613
#   0.2.2-0.2.4  src/whisperwriter/updater.py: TAG_RE 91-92, msi_asset_names 196-202,
#                fetch_variant=APP_VARIANT 689/707
#
# 0.1.3 / 0.1.4 (src/updater.py: TAG_RE 45, msi_asset_name 90-92, pick_update 117-141) fetch
# `WhisperWriter-zhTW-<version>-<q8_0|f16>.msi`, the MSI of the variant they are installed with.
# No release since 0.2.1 has carried that name (release_assets: the full MSI is published under
# the new name only, the f16 one below 0.2.1), so those installs are not served by any release
# today and the mirror serves them no differently; they update by hand to 0.2.x first.
OLD_UPDATERS = {
    '0.2.0': ('WhisperWriter-zhTW-{v}-app.msi',),
    '0.2.1': ('WhisperNib-{v}-app.msi', 'WhisperWriter-zhTW-{v}-app.msi'),
    '0.2.2-0.2.4': ('WhisperNib-{v}-app.msi', 'WhisperWriter-zhTW-{v}-app.msi'),
}
SUMS = 'SHA256SUMS.txt'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def workflow():
    return yaml.safe_load(read(WORKFLOW))


def triggers(wf):
    return wf['on'] if 'on' in wf else wf[True]


def project_version():
    with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
        return tomllib.load(f)['project']['version']


def digest(data):
    return hashlib.sha256(data).hexdigest()


def quiet_ci(fn, *args, **kwargs):
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


class MirrorAssets(unittest.TestCase):
    """packaging/windows/ci.py: the file names of the mirror release."""

    def test_the_app_msi_under_both_names_and_nothing_else(self):
        for version in ('0.3.0', '0.3.0-rc.1', '0.3.7'):
            with self.subTest(version=version):
                self.assertEqual(ci.win_mirror_assets(version),
                                 [f'WhisperNib-{version}-app.msi', f'WhisperWriter-zhTW-{version}-app.msi'])

    def test_it_is_exactly_what_the_old_updaters_fetch(self):
        # a missing name strands one generation of installs; an extra one is a download nobody asked for
        needed = set()
        for label, names in OLD_UPDATERS.items():
            with self.subTest(updater=label):
                for name in names:
                    self.assertIn(name.format(v='0.3.0'), ci.win_mirror_assets('0.3.0'), label)
                needed |= {n.format(v='0.3.0') for n in names}
        self.assertEqual(set(ci.win_mirror_assets('0.3.0')), needed)

    def test_the_names_are_the_ones_the_release_job_uploads(self):
        uploaded = {os.path.basename(p) for p in ci.release_assets('0.3.0', False)}
        self.assertLessEqual(set(ci.win_mirror_assets('0.3.0')), uploaded)

    def test_the_mirror_ends_at_0_4_0(self):
        self.assertEqual(ci.WIN_MIRROR_ENDS_AT, (0, 4, 0))
        for version in ('0.3.0', '0.3.0-rc.2', '0.3.99'):
            quiet_ci(ci.win_mirror_assets, version)         # does not raise
        for version in ('0.4.0', '0.4.0-rc.1', '0.4.1', '1.0.0', '0.10.0'):
            with self.subTest(version=version), self.assertRaises(SystemExit):
                quiet_ci(ci.win_mirror_assets, version)

    def test_a_bad_version_is_refused(self):
        for version in ('', '0.3', 'v0.3.0', '0.3.0-beta.1', 'win-v0.3.0'):
            with self.subTest(version=version), self.assertRaises(SystemExit):
                quiet_ci(ci.win_mirror_assets, version)


class MirrorSums(unittest.TestCase):

    FULL = ('{a}  WhisperNib-0.3.0-app.msi\n{b}  WhisperWriter-zhTW-0.3.0-app.msi\n'
            '{c}  WhisperNib-0.3.0-q8_0.msi\n{d} *WhisperNib-0.3.0-portable.zip\n{e}  whisper-nib-0.3.0-src.zip\n')

    def sums(self, **kw):
        values = dict(a='a' * 64, b='a' * 64, c='c' * 64, d='d' * 64, e='e' * 64)
        values.update(kw)
        return self.FULL.format(**values)

    def test_only_the_mirror_files_are_kept_with_their_digests(self):
        out = ci.win_mirror_sums(self.sums(), '0.3.0')
        self.assertEqual(out, f'{"a" * 64}  WhisperNib-0.3.0-app.msi\n{"a" * 64}  WhisperWriter-zhTW-0.3.0-app.msi\n')

    def test_the_result_reads_back_through_the_updaters_parser(self):
        parsed = updater.parse_sums(ci.win_mirror_sums(self.sums(), '0.3.0'))
        self.assertEqual(parsed, {'WhisperNib-0.3.0-app.msi': 'a' * 64,
                                  'WhisperWriter-zhTW-0.3.0-app.msi': 'a' * 64})

    def test_a_file_the_release_does_not_list_is_an_error(self):
        for drop in ('WhisperNib-0.3.0-app.msi', 'WhisperWriter-zhTW-0.3.0-app.msi'):
            text = ''.join(line + '\n' for line in self.sums().splitlines() if drop not in line)
            with self.subTest(drop=drop), self.assertRaises(SystemExit):
                quiet_ci(ci.win_mirror_sums, text, '0.3.0')
        with self.assertRaises(SystemExit):
            quiet_ci(ci.win_mirror_sums, '', '0.3.0')

    def test_the_two_names_of_the_app_msi_must_agree(self):
        # one file, two names: two digests would mean two different files
        with self.assertRaises(SystemExit):
            quiet_ci(ci.win_mirror_sums, self.sums(b='b' * 64), '0.3.0')

    def test_the_command_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = os.path.join(tmp, 'in.txt'), os.path.join(tmp, 'out.txt')
            with open(src, 'w', encoding='utf-8') as f:
                f.write(self.sums())
            quiet_ci(ci.main, ['win-mirror-sums', '--sums', src, '--version', '0.3.0', '--out', out])
            self.assertEqual(read(out), ci.win_mirror_sums(self.sums(), '0.3.0'))

    def test_the_names_command_prints_them_one_per_line(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.main(['win-mirror-assets', '--version', '0.3.0'])
        self.assertEqual(out.getvalue().split(), ci.win_mirror_assets('0.3.0'))


class OldUpdatersFindTheMirror(unittest.TestCase):
    """A release of exactly the mirror's assets is what every old updater picks."""

    def mirror_release(self, version, tag=None):
        names = ci.win_mirror_assets(version) + [SUMS]
        assets = [{'id': 10 + i, 'name': n, 'size': 5, 'state': 'uploaded',
                   'url': f'https://api.github.com/repos/x/y/releases/assets/{10 + i}'}
                  for i, n in enumerate(names)]
        tag = tag or f'win-v{version}'
        return {'tag_name': tag, 'draft': False, 'prerelease': True,
                'html_url': f'https://github.com/x/y/releases/tag/{tag}', 'assets': assets}

    def old_pick(self, label, releases, installed, channel='stable'):
        """The 0.2.x updaters: the current logic, with the asset names that generation knows."""
        names = lambda v, variant: tuple(n.format(v=v) for n in OLD_UPDATERS[label])  # noqa: E731
        with mock.patch.object(updater, 'msi_asset_names', names), \
                mock.patch.object(updater, 'V_TAG_RE', re.compile(r'(?!)')), \
                mock.patch.object(updater, 'V_RC_TAG_RE', re.compile(r'(?!)')):
            return updater.pick_update(releases, installed, 'app', channel)

    def test_every_old_generation_picks_the_mirror(self):
        for label in OLD_UPDATERS:
            for version, installed, channel in (('0.3.0', '0.2.4', 'stable'), ('0.3.0', '0.2.0', 'stable'),
                                                ('0.3.0-rc.3', '0.2.4', 'beta')):
                with self.subTest(updater=label, version=version, channel=channel):
                    up = self.old_pick(label, [self.mirror_release(version)], installed, channel)
                    self.assertIsNotNone(up)
                    self.assertEqual((up.version, up.tag), (version, f'win-v{version}'))
                    self.assertIn(up.msi['name'], [n.format(v=version) for n in OLD_UPDATERS[label]])

    def test_an_old_updater_does_not_see_the_v_release(self):
        # only the mirror exists for them: a v release alone is not an update to an old build
        for label in OLD_UPDATERS:
            self.assertIsNone(self.old_pick(label, [self.mirror_release('0.3.0', tag='v0.3.0')], '0.2.4'), label)

    def test_a_stable_old_updater_does_not_take_an_rc_mirror(self):
        for label in OLD_UPDATERS:
            self.assertIsNone(self.old_pick(label, [self.mirror_release('0.3.0-rc.3')], '0.2.4', 'stable'), label)

    def test_every_name_an_updater_may_verify_has_a_digest_line_in_the_mirror_sums(self):
        sums = updater.parse_sums(ci.win_mirror_sums(
            ''.join(f'{"a" * 64}  {n}\n' for n in ci.win_mirror_assets('0.3.0')), '0.3.0'))
        for label, names in OLD_UPDATERS.items():
            for name in names:
                self.assertIn(name.format(v='0.3.0'), sums, label)

    def test_the_current_updater_prefers_the_v_release_to_the_mirror_it_made(self):
        v = self.mirror_release('0.3.0', tag='v0.3.0')
        mirror = self.mirror_release('0.3.0')
        for listing in ([v, mirror], [mirror, v]):
            up = updater.pick_update(listing, '0.2.4', 'app')
            self.assertEqual(up.tag, 'v0.3.0')


class MirrorJobStatic(unittest.TestCase):
    """The shape of the workflow: what runs, when, and with which credential."""

    def setUp(self):
        self.wf = workflow()
        self.job = self.wf['jobs'].get(JOB)

    def test_the_job_exists_and_waits_for_the_build(self):
        self.assertIsNotNone(self.job)
        needs = self.job['needs']
        self.assertEqual({needs} if isinstance(needs, str) else set(needs), {'release'})

    def test_it_runs_only_for_a_v_tag_never_a_win_v_one_or_a_branch(self):
        condition = str(self.job['if'])
        self.assertIn("github.ref_type == 'tag'", condition)
        self.assertIn("startsWith(github.ref_name, 'v')", condition)
        self.assertNotIn('win-v', condition)
        self.assertNotIn('||', condition)
        self.assertNotRegex(condition, r'refs/heads|ref_type == .branch|workflow_dispatch')
        # a plain `v` prefix cannot match the win-v tag the job itself creates
        self.assertFalse('win-v0.3.0'.startswith('v'))

    def test_the_tag_triggers_are_v_and_win_v(self):
        self.assertEqual(triggers(self.wf)['push']['tags'], ['v*', 'win-v*'])

    def test_only_this_job_writes_to_the_release_with_only_the_workflow_token(self):
        self.assertEqual(self.job['permissions'], {'contents': 'write'})
        text = json.dumps(self.job)
        # GitHub starts no workflow for an event made with GITHUB_TOKEN, so the win-v tag this job
        # creates cannot start windows-msi.yml or server.yml again; a personal access token would,
        # and the tag would rebuild the release. No other secret may be reachable from here.
        self.assertNotRegex(text, r'secrets\.(?!GITHUB_TOKEN\b)')
        self.assertNotRegex(text, r'(?i)\bPAT\b|personal')
        envs = [s.get('env', {}) for s in self.job['steps']]
        tokens = [v for env in envs for k, v in env.items() if k in ('GH_TOKEN', 'GITHUB_TOKEN')]
        self.assertTrue(tokens)
        for value in tokens:
            self.assertIn(value, ('${{ github.token }}', '${{ secrets.GITHUB_TOKEN }}'))

    def test_the_script_takes_its_file_names_and_sums_from_ci_py(self):
        script = self.mirror_script()
        self.assertIn('packaging/windows/ci.py win-mirror-assets', script)
        self.assertIn('packaging/windows/ci.py win-mirror-sums', script)
        # no asset name spelt out in the workflow: the one list lives in ci.py
        self.assertNotRegex(script, r'WhisperNib-|WhisperWriter-zhTW')

    def test_no_expression_is_pasted_into_the_script(self):
        self.assertNotIn('${{', self.mirror_script())

    def mirror_script(self):
        found = [s for s in self.job['steps'] if s.get('id') == 'mirror']
        self.assertEqual(len(found), 1)
        return found[0]['run']

    def test_the_msi_job_makes_the_release_titled_without_windows_and_strips_either_prefix(self):
        text = read(WORKFLOW)
        self.assertNotIn('(Windows)', text)
        self.assertIn('--title "WhisperNib $env:VERSION"', text)
        strip = re.search(r"\$version = \$env:REF_NAME -replace '([^']+)', ''", text).group(1)
        for ref, version in (('win-v0.3.0', '0.3.0'), ('v0.3.0', '0.3.0'), ('v0.3.0-rc.1', '0.3.0-rc.1'),
                             ('win-v0.3.0-rc.1', '0.3.0-rc.1')):
            self.assertEqual(re.sub(strip, '', ref), version, ref)
        # nothing is eaten from a version that merely contains a v
        self.assertEqual(re.sub(strip, '', 'v0.3.0-rv.1'), '0.3.0-rv.1')

    def test_the_mirror_is_still_off_the_hook_for_a_hand_pushed_win_v_tag(self):
        # a win-v tag starts the same build and publishes the same release as before; only a v tag
        # asks for a mirror
        self.assertEqual(self.wf['jobs']['msi'].get('if'), None)
        release = self.wf['jobs']['release']
        self.assertEqual(release['if'], "needs.msi.outputs.release == 'true'")
        self.assertEqual([s['name'] for s in release['steps'] if s.get('name', '').startswith('Publish the MSIs')],
                         ['Publish the MSIs, source zip, checksums and notes'])


class StopAt040(unittest.TestCase):
    """The mirror must not be forgotten: pyproject.toml at 0.4.0 or above fails here while it is on."""

    def test_the_version_is_below_the_end_of_the_mirror_or_the_job_is_gone(self):
        core = tuple(int(n) for n in re.match(r'(\d+)\.(\d+)\.(\d+)', project_version()).groups())
        mirror_on = JOB in workflow()['jobs']
        if core >= ci.WIN_MIRROR_ENDS_AT:
            self.assertFalse(mirror_on,
                             f'pyproject.toml is at {project_version()}: the win-v mirror ends at '
                             f'{".".join(map(str, ci.WIN_MIRROR_ENDS_AT))} (#32). Remove the `{JOB}` job '
                             'from .github/workflows/windows-msi.yml (and from the job list in '
                             'tests/test_ci_app_only.py), ci.py win-mirror-*, and this file.')
        else:
            self.assertTrue(mirror_on, 'the mirror job is missing before 0.4.0')

    def test_the_comment_in_the_workflow_says_when_it_ends(self):
        self.assertRegex(read(WORKFLOW), r'(?i)win-v mirror[^\n]*0\.4\.0|0\.4\.0[^\n]*win-v mirror')


# --- the job's script, run against stand-ins -------------------------------------------------

GH_SHIM = r'''#!__PYTHON__
"""A `gh` over a directory of releases: <state>/<tag>/{files..., .prerelease}. Only what the job uses."""
import json, os, shutil, sys
state = os.environ['GH_STATE']
log = os.environ['SHIM_LOG']
args = sys.argv[1:]
with open(log, 'a') as f:
    f.write('gh ' + ' '.join(args) + '\n')

def rel(tag):
    return os.path.join(state, tag)

def flag(name):
    return name in args

def value(name):
    return args[args.index(name) + 1] if name in args else None

def values(name):
    return [args[i + 1] for i, a in enumerate(args) if a == name]

if args[:2] == ['release', 'view']:
    tag = args[2]
    if not os.path.isdir(rel(tag)):
        sys.exit(1)
    if flag('--json'):
        what = value('--json')
        if what == 'isPrerelease':
            print('true' if os.path.exists(os.path.join(rel(tag), '.prerelease')) else 'false')
        elif what == 'assets':
            for n in sorted(os.listdir(rel(tag))):
                if not n.startswith('.'):
                    print(n + '\t' + str(os.path.getsize(os.path.join(rel(tag), n))))
    sys.exit(0)
if args[:2] == ['release', 'download']:
    tag, dest = args[2], value('-D')
    if not os.path.isdir(rel(tag)):
        sys.exit(1)
    os.makedirs(dest, exist_ok=True)
    for name in values('-p'):
        src = os.path.join(rel(tag), name)
        if not os.path.exists(src):
            print('no assets match the file pattern', file=sys.stderr)
            sys.exit(1)
        shutil.copyfile(src, os.path.join(dest, name))
    sys.exit(0)
if args[:2] == ['release', 'create']:
    tag = args[2]
    if os.path.isdir(rel(tag)):
        sys.exit(1)
    os.makedirs(rel(tag))
    if flag('--prerelease'):
        open(os.path.join(rel(tag), '.prerelease'), 'w').close()
    with open(os.path.join(rel(tag), '.meta'), 'w') as f:
        json.dump({'title': value('--title'), 'notes': value('--notes'), 'target': value('--target'),
                   'latest': [a for a in args if a.startswith('--latest')]}, f)
    sys.exit(0)
if args[:2] == ['release', 'edit']:
    tag = args[2]
    marker = os.path.join(rel(tag), '.prerelease')
    for a in args:
        if a == '--prerelease=true':
            open(marker, 'w').close()
        if a == '--prerelease=false' and os.path.exists(marker):
            os.remove(marker)
    sys.exit(0)
if args[:2] == ['release', 'upload']:
    tag = args[2]
    if not os.path.isdir(rel(tag)):
        sys.exit(1)
    files = [a for a in args[3:] if os.path.isfile(a)]
    for src in files:
        data = open(src, 'rb').read()
        if os.environ.get('GH_CORRUPT_UPLOAD') and src.endswith('.msi'):
            data = data + b'!'
        with open(os.path.join(rel(tag), os.path.basename(src)), 'wb') as out:
            out.write(data)
    sys.exit(0)
print('gh shim: unexpected ' + ' '.join(args), file=sys.stderr)
sys.exit(3)
'''

GIT_SHIM = r'''#!/bin/bash
echo "git $*" >> "$SHIM_LOG"
case "$1" in
  rev-parse) echo "$FAKE_COMMIT" ;;
  ls-remote) printf '%b' "${FAKE_LS_REMOTE:-}" ;;
  *) echo "git shim: unexpected $*" >&2; exit 3 ;;
esac
'''

PYTHON3_SHIM = '#!/bin/bash\nexec "__PYTHON__" "$@"\n'


def write_executable(directory, name, text):
    path = os.path.join(directory, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text.replace('__PYTHON__', sys.executable))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)


class MirrorScript(unittest.TestCase):
    """The `mirror` step's script, as it is, with `gh`, `git` and `python3` standing in."""

    COMMIT = '0123456789abcdef0123456789abcdef01234567'
    OTHER = 'fedcba9876543210fedcba9876543210fedcba98'
    APP = b'app msi bytes ' * 50

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='win-v-mirror-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, 'bin')
        self.state = os.path.join(self.tmp, 'releases')
        self.runner = os.path.join(self.tmp, 'runner')
        for d in (self.bin, self.state, self.runner):
            os.mkdir(d)
        self.log = os.path.join(self.tmp, 'shim.log')
        open(self.log, 'w').close()
        write_executable(self.bin, 'gh', GH_SHIM)
        write_executable(self.bin, 'git', GIT_SHIM)
        write_executable(self.bin, 'python3', PYTHON3_SHIM)
        steps = workflow()['jobs'][JOB]['steps']
        self.script = [s for s in steps if s.get('id') == 'mirror'][0]['run']

    def make_v_release(self, tag='v0.3.0', version='0.3.0', prerelease=True, app=None, sums_app=None,
                       drop=(), extra=True):
        """The v release the build job publishes: both app names, the full MSI, zips, SHA256SUMS.txt."""
        app = self.APP if app is None else app
        files = {f'WhisperNib-{version}-app.msi': app, f'WhisperWriter-zhTW-{version}-app.msi': app}
        if extra:
            files.update({f'WhisperNib-{version}-q8_0.msi': b'full msi ' * 100,
                          f'WhisperNib-{version}-portable.zip': b'zip',
                          f'whisper-server-compose-{version}.tar.gz': b'compose'})
        lines = []
        for name, data in files.items():
            listed = sums_app if (sums_app is not None and name.endswith('-app.msi')) else data
            lines.append(f'{digest(listed)}  {name}')
        files[SUMS] = ('\n'.join(lines) + '\n').encode()
        release = os.path.join(self.state, tag)
        os.makedirs(release)
        for name, data in files.items():
            if name not in drop:
                with open(os.path.join(release, name), 'wb') as f:
                    f.write(data)
        if prerelease:
            open(os.path.join(release, '.prerelease'), 'w').close()
        return release

    def run_script(self, tag='v0.3.0', ls_remote='', corrupt=False, expect_ok=True):
        env = {'PATH': self.bin + os.pathsep + os.environ['PATH'], 'HOME': self.tmp,
               'SHIM_LOG': self.log, 'GH_STATE': self.state, 'FAKE_COMMIT': self.COMMIT,
               'FAKE_LS_REMOTE': ls_remote, 'GH_TOKEN': 'not-a-token', 'TAG': tag,
               'GITHUB_REPOSITORY': 'exampleowner/example-repo', 'GITHUB_SERVER_URL': 'https://github.com',
               'RUNNER_TEMP': self.runner}
        if corrupt:
            env['GH_CORRUPT_UPLOAD'] = '1'
        done = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', self.script],
                              env=env, cwd=REPO, capture_output=True, text=True, timeout=120)
        if expect_ok:
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def meta(self, tag='win-v0.3.0'):
        with open(os.path.join(self.state, tag, '.meta'), encoding='utf-8') as f:
            return json.load(f)

    def calls(self, prefix):
        return [c for c in read(self.log).splitlines() if c.startswith(prefix)]

    def release_files(self, tag='win-v0.3.0'):
        folder = os.path.join(self.state, tag)
        return sorted(n for n in os.listdir(folder) if not n.startswith('.')) if os.path.isdir(folder) else None

    def test_a_v_release_gets_a_win_v_mirror_with_exactly_the_old_updaters_assets(self):
        self.make_v_release()
        self.run_script()
        self.assertEqual(self.release_files(), sorted(ci.win_mirror_assets('0.3.0') + [SUMS]))

    def test_the_mirror_files_are_the_bytes_of_the_v_release_and_the_sums_list_both_names(self):
        v = self.make_v_release()
        self.run_script()
        mirror = os.path.join(self.state, 'win-v0.3.0')
        for name in ci.win_mirror_assets('0.3.0'):
            with open(os.path.join(mirror, name), 'rb') as f:
                self.assertEqual(f.read(), self.APP, name)
        sums = updater.parse_sums(read(os.path.join(mirror, SUMS)))
        self.assertEqual(sums, {n: digest(self.APP) for n in ci.win_mirror_assets('0.3.0')})
        # and the digests are the ones the v release published
        v_sums = updater.parse_sums(read(os.path.join(v, SUMS)))
        for name, value in sums.items():
            self.assertEqual(value, v_sums[name])

    def test_the_tag_is_made_by_the_release_on_the_same_commit_with_the_v_release_flags(self):
        self.make_v_release()
        self.run_script()
        meta = self.meta()
        self.assertEqual(meta['target'], self.COMMIT)
        self.assertEqual(meta['latest'], ['--latest=false'])
        self.assertTrue(os.path.exists(os.path.join(self.state, 'win-v0.3.0', '.prerelease')))
        created = self.calls('gh release create')
        self.assertEqual(len(created), 1)
        self.assertIn('--prerelease', created[0])
        # the tag comes from the release (GITHUB_TOKEN): never a git push, which would be a second path
        self.assertEqual(self.calls('git push'), [])
        self.assertNotIn('git push', self.script)

    def test_a_release_that_is_not_a_prerelease_is_mirrored_as_not_a_prerelease(self):
        self.make_v_release(prerelease=False)
        self.run_script()
        self.assertFalse(os.path.exists(os.path.join(self.state, 'win-v0.3.0', '.prerelease')))
        self.assertNotIn('--prerelease', self.calls('gh release create')[0])

    def test_the_notes_are_one_line_pointing_at_the_v_release(self):
        self.make_v_release()
        self.run_script()
        meta = self.meta()
        self.assertEqual(len(meta['notes'].splitlines()), 1)
        self.assertIn('https://github.com/exampleowner/example-repo/releases/tag/v0.3.0', meta['notes'])
        self.assertIn('0.4.0', meta['notes'])
        self.assertNotIn('(Windows)', meta['title'])
        self.assertIn('0.3.0', meta['title'])

    def test_a_release_candidate_is_mirrored_under_its_own_win_v_rc_tag(self):
        self.make_v_release(tag='v0.3.0-rc.3', version='0.3.0-rc.3')
        self.run_script(tag='v0.3.0-rc.3')
        self.assertEqual(self.release_files('win-v0.3.0-rc.3'),
                         sorted(ci.win_mirror_assets('0.3.0-rc.3') + [SUMS]))

    def test_the_sums_go_up_last_so_an_old_updater_never_sees_half_a_release(self):
        self.make_v_release()
        self.run_script()
        uploads = [c for c in self.calls('gh release upload') if ' win-v0.3.0 ' in c]
        self.assertGreaterEqual(len(uploads), 2)
        self.assertNotIn(SUMS, ' '.join(uploads[:-1]))
        self.assertIn(SUMS, uploads[-1])
        self.assertTrue(all('--clobber' in c for c in uploads))

    def test_the_uploaded_files_are_read_back_and_a_difference_stops_the_job(self):
        self.make_v_release()
        done = self.run_script(corrupt=True, expect_ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertTrue(self.calls('gh release download win-v0.3.0'), 'it did not read the mirror back')

    def test_a_rerun_updates_the_release_instead_of_creating_another(self):
        self.make_v_release()
        self.run_script()
        open(self.log, 'w').close()
        self.run_script(ls_remote=f'{self.COMMIT}\trefs/tags/win-v0.3.0\n')
        self.assertEqual(self.calls('gh release create'), [])
        self.assertEqual(len(self.calls('gh release edit')), 1)
        self.assertEqual(self.release_files(), sorted(ci.win_mirror_assets('0.3.0') + [SUMS]))

    def test_a_rerun_follows_the_v_release_when_the_maintainer_made_it_a_regular_release(self):
        v = self.make_v_release()
        self.run_script()
        os.remove(os.path.join(v, '.prerelease'))
        self.run_script(ls_remote=f'{self.COMMIT}\trefs/tags/win-v0.3.0\n')
        self.assertFalse(os.path.exists(os.path.join(self.state, 'win-v0.3.0', '.prerelease')))
        self.assertIn('--prerelease=false', self.calls('gh release edit')[0])

    def test_an_existing_win_v_tag_on_another_commit_stops_the_job_and_moves_nothing(self):
        self.make_v_release()
        done = self.run_script(ls_remote=f'{self.OTHER}\trefs/tags/win-v0.3.0\n', expect_ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(self.OTHER, done.stdout + done.stderr)
        self.assertEqual(self.calls('gh release create'), [])
        self.assertEqual(self.calls('gh release upload'), [])

    def test_an_annotated_win_v_tag_is_compared_by_the_commit_it_points_at(self):
        self.make_v_release()
        self.run_script(ls_remote=(f'{self.OTHER}\trefs/tags/win-v0.3.0\n'
                                   f'{self.COMMIT}\trefs/tags/win-v0.3.0^{{}}\n'))

    def test_a_digest_that_does_not_match_the_v_release_sums_stops_before_anything_is_created(self):
        self.make_v_release(sums_app=b'something else')
        done = self.run_script(expect_ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.calls('gh release create'), [])
        self.assertEqual(self.calls('gh release upload'), [])

    def test_a_missing_asset_stops_before_anything_is_created(self):
        for drop in ('WhisperNib-0.3.0-app.msi', 'WhisperWriter-zhTW-0.3.0-app.msi', SUMS):
            with self.subTest(drop=drop):
                shutil.rmtree(self.state)
                os.mkdir(self.state)
                self.make_v_release(drop=(drop,))
                done = self.run_script(expect_ok=False)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(self.release_files(), None)

    def test_the_mirror_does_not_run_for_0_4_0(self):
        self.make_v_release(tag='v0.4.0', version='0.4.0')
        done = self.run_script(tag='v0.4.0', expect_ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.calls('gh release create'), [])


if __name__ == '__main__':
    unittest.main()
