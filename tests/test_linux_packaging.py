# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#33: the AppImage's packaging (packaging/linux/, docs/linux-appimage.md), as far as it can be checked
without building one: the pins agree with the Windows build, the exported requirements with
poetry.lock, the default configuration with the schema, and the rules that decide what the bundle
leaves out do what they say.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_linux_packaging
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINUX = os.path.join(REPO, 'packaging', 'linux')
for folder in (os.path.join(REPO, 'src'), os.path.join(REPO, 'tools'), LINUX,
               os.path.join(LINUX, 'smoke'), os.path.join(REPO, 'tests')):
    sys.path.insert(0, folder)
sys.dont_write_bytecode = True

import check_bundle  # noqa: E402
import check_report  # noqa: E402
import linux_bundle_prune as prune  # noqa: E402
import linux_notices  # noqa: E402
import make_linux_default_config as linux_config  # noqa: E402
import make_windows_default_config as windows_config  # noqa: E402
import test_poetry_lock as lock_tools  # noqa: E402
from whispernib import config_models, correction_ipc  # noqa: E402


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class Pins(unittest.TestCase):
    def test_the_engine_and_python_are_the_windows_builds(self):
        env = yaml.safe_load(read('.github', 'workflows', 'windows-msi.yml'))['env']
        pins = linux_notices.pins()
        for name in ('WHISPER_CPP_TAG', 'WHISPER_CPP_SHA', 'WHISPER_CPP_PATCHED_TREE',
                     'VULKAN_SDK_VERSION', 'PYTHON_VERSION', 'FFMPEG_VERSION', 'FFMPEG_SHA256'):
            self.assertEqual(pins[name], str(env[name]), name)

    def test_the_urls_name_the_pinned_versions_and_have_a_digest(self):
        pins = linux_notices.pins()
        self.assertIn(pins['VULKAN_SDK_VERSION'], pins['VULKAN_SDK_URL'])
        self.assertIn('cpython-' + pins['PYTHON_VERSION'] + '+', pins['PYTHON_URL'])
        urls = [name for name in pins if name.endswith('_URL')]
        self.assertGreater(len(urls), 5)
        for name in urls:
            self.assertRegex(pins[name[:-4] + '_SHA256'], r'^[0-9a-f]{64}$', name)

    def test_the_base_image_is_pinned_by_digest(self):
        self.assertRegex(read('packaging', 'linux', 'Dockerfile'),
                         r'(?m)^FROM ubuntu:22\.04@sha256:[0-9a-f]{64}$')

    def test_ffmpeg_has_the_components_of_the_windows_build(self):
        def components(text):
            text = re.sub(r'(?m)^#.*$', '', text)
            return sorted(re.findall(
                r'--enable-(?:protocol|demuxer|decoder|parser|filter|muxer|encoder)=\S+', text))
        windows = components(read('packaging', 'windows', 'build-ffmpeg.sh'))
        self.assertGreater(len(windows), 5)
        self.assertEqual(components(read('packaging', 'linux', 'build-native.sh')), windows)

    def test_ffmpeg_lies_where_the_program_looks(self):
        """#509: the program looked for ffmpeg.exe."""
        from whispernib.transcripts import media
        script = read('packaging', 'linux', 'build-native.sh')
        folder = re.search(r'url="https://ffmpeg\.org/.* out="\$OUT/(\w+)"', script).group(1)
        name = re.search(r'cp "\$WORK/ffmpeg-dest/usr/local/bin/([\w.]+)" "\$out/"', script).group(1)
        self.assertEqual(media.BUNDLED_FFMPEG['linux'], (folder, name))


class Requirements(unittest.TestCase):
    GROUPS = {'main', 'appimage', 'build'}
    REGENERATE = ('poetry export --only main,appimage,build '
                  '-o packaging/linux/requirements.txt')

    def setUp(self):
        self.lock = lock_tools.lock_entries(read('poetry.lock'), self.GROUPS)
        self.export = lock_tools.export_entries(read('packaging', 'linux', 'requirements.txt'))

    def test_the_export_is_the_lock(self):
        self.assertIn(('pyside6-essentials', '6.12.1'), self.lock)      # control, both sides
        self.assertIn(('pyside6-essentials', '6.12.1'), self.export)
        self.assertEqual(sorted(self.export), sorted(self.lock), f'run: {self.REGENERATE}')
        stale = [k for k in self.lock if self.lock[k][1] != self.export[k][1]]
        self.assertEqual(stale, [], f'hashes differ; run: {self.REGENERATE}')

    def test_what_is_installed_on_linux(self):
        names = {name for name, _version in linux_notices.locked_packages()}
        for name in ('evdev', 'python-xlib', 'truststore', 'secretstorage', 'pyinstaller'):
            self.assertIn(name, names)
        for name in ('faster-whisper', 'ctranslate2', 'nvidia-cublas-cu12', 'nvidia-cudnn-cu12',
                     'onnxruntime', 'av', 'pywin32-ctypes'):
            self.assertNotIn(name, names)

    def test_the_same_versions_as_the_source_install(self):
        linux = lock_tools.lock_entries(read('poetry.lock'), {'linux'})
        appimage = lock_tools.lock_entries(read('poetry.lock'), {'appimage'})
        shared = {n for n, _ in linux} & {n for n, _ in appimage}
        self.assertIn('evdev', shared)
        self.assertEqual({k for k in linux if k[0] in shared}, {k for k in appimage if k[0] in shared})


def flat(tree, trail=()):
    out = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(flat(value, trail + (key,)))
        else:
            out[trail + (key,)] = value
    return out


class DefaultConfig(unittest.TestCase):
    def test_the_differences_from_the_windows_default(self):
        linux, windows = flat(linux_config.build_config()), flat(windows_config.build_config())
        self.assertEqual({k: linux[k] for k in linux if linux[k] != windows.get(k)},
                         {('model_options', 'whispercpp', 'server_path'): 'whisper.cpp/whisper-server'})
        self.assertEqual(set(windows) - set(linux), {('correction_popup', 'hotkey')})

    def test_what_a_new_user_gets(self):
        config = flat(linux_config.build_config())
        self.assertEqual(config['recording_options', 'recording_mode'], 'continuous')
        self.assertEqual(config['recording_options', 'input_backend'], 'pynput')
        self.assertEqual(config['model_options', 'local', 'backend'], 'whispercpp')
        self.assertIs(config['model_options', 'use_api'], False)

    def test_the_rendered_file_is_a_current_valid_configuration(self):
        data = yaml.safe_load(linux_config.render(linux_config.build_config(), 'abc', '2026-12-15'))
        self.assertEqual(data.pop('schema_version'), config_models.SCHEMA_VERSION)
        config_models.Config.model_validate(data)


class Prune(unittest.TestCase):
    KEPT = ('PySide6/Qt/plugins/platforms/libqxcb.so', 'PySide6/Qt/plugins/platforms/libqwayland.so',
            'PySide6/Qt/plugins/platforms/libqoffscreen.so',
            'PySide6/Qt/plugins/platforminputcontexts/libibusplatforminputcontextplugin.so',
            'PySide6/Qt/plugins/platformthemes/libqxdgdesktopportal.so',
            'PySide6/Qt/plugins/wayland-shell-integration/libxdg-shell.so',
            'PySide6/Qt/lib/libQt6Svg.so.6', 'libxcb-cursor.so.0', 'libxkbcommon.so.0',
            'libportaudio.so.2', 'libpython3.14.so.1.0', 'opencc/clib/share/opencc/s2tw.json',
            'assets/whispernib-logo.ico')
    DROPPED = ('libstdc++.so.6', 'libX11.so.6', 'libxcb.so.1', 'libglib-2.0.so.0', 'libasound.so.2',
               'libfontconfig.so.1', 'PySide6/Qt/plugins/platformthemes/libqgtk3.so',
               'PySide6/Qt/plugins/tls/libqopensslbackend.so',
               'PySide6/Qt/plugins/xcbglintegrations/libqxcb-glx-integration.so',
               'PySide6/Qt/lib/libQt6OpenGL.so.6', 'opencc/clib/bin/opencc')

    def test_keep(self):
        self.assertEqual([p for p in self.KEPT if not prune.keep(p)], [])
        self.assertEqual([p for p in self.DROPPED if prune.keep(p)], [])

    def test_orphans_go_and_what_is_still_needed_stays(self):
        needs = {'/w/a.so': ['libk.so.1'], '/usr/lib/libk.so.1': ['libl.so.1'],
                 '/usr/lib/libl.so.1': [], '/usr/lib/libmount.so.1': ['libblkid.so.1'],
                 '/usr/lib/libblkid.so.1': []}
        entries = [(path.rsplit('/', 1)[-1], path, 'BINARY') for path in needs]
        kept = prune.drop_orphans(entries, needed=needs.__getitem__)
        self.assertEqual([e[0] for e in kept], ['a.so', 'libk.so.1', 'libl.so.1'])


OBJDUMP = '''
Dynamic Section:
  NEEDED               libc.so.6
  NEEDED               libfoo.so.1
  SONAME               libbar.so.2

Version definitions:
1 0x01 0x0c1d2e3f GLIBC_2.99

Version References:
  required from libc.so.6:
    0x09691a75 0x00 03 GLIBC_2.2.5
    0x069691b5 0x00 02 GLIBC_2.35
'''


class CheckBundle(unittest.TestCase):
    def test_objdump_output(self):
        needed, soname, glibc = check_bundle.parse_objdump(OBJDUMP)
        self.assertEqual((needed, soname), (['libc.so.6', 'libfoo.so.1'], 'libbar.so.2'))
        self.assertEqual(glibc, ['2.2.5', '2.35'])      # references, never its own definitions

    def test_an_incomplete_bundle_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            problems, _host, _newest, count = check_bundle.check(tmp, '2.35')
        self.assertEqual(count, 0)
        self.assertIn('no ELF file under ' + tmp, problems)
        self.assertIn('tools/xdotool is missing', problems)


class Notices(unittest.TestCase):
    def test_every_library_is_spoken_for(self):
        covered = ('_internal/numpy/_core/_multiarray_umath.cpython-314-x86_64-linux-gnu.so',
                   '_internal/numpy.libs/libgfortran-83c28eba.so.5.0.0', 'ffmpeg/libavcodec.so.63',
                   'whisper.cpp/libggml-cpu-zen4.so', 'whisper.cpp/libwhisper.so.1',
                   '_internal/PySide6/Qt/lib/libQt6Core.so.6', '_internal/libpython3.14.so.1.0',
                   '_internal/PySide6/Qt/plugins/platforms/libqxcb.so')
        by_name = ('_internal/PySide6/Qt/lib/libicuuc.so.73', 'tools/libbsd.so.0')
        with tempfile.TemporaryDirectory() as stage:
            for path in (*covered, *by_name, 'tools/readme.txt'):
                os.makedirs(os.path.join(stage, os.path.dirname(path)), exist_ok=True)
                open(os.path.join(stage, path), 'w').close()
            self.assertEqual(linux_notices.unnamed_libraries(stage, 'nothing'), sorted(by_name))
            self.assertEqual(linux_notices.unnamed_libraries(
                stage, 'ICU (libicuuc.so.73) and libbsd0 (libbsd.so.0)'), [])

    def test_qt_and_icu_have_a_source_and_a_text(self):
        qt, icu = linux_notices.qt_entries()
        self.assertRegex(qt.source, r'^https://download\.qt\.io/.*/6\.\d+/6\.\d+\.\d+/submodules/$')
        self.assertIn('LGPL-3.0', qt.licence)
        self.assertIn('UNICODE', icu.texts[0][1])


class SpecFollowsTheWindowsSpec(unittest.TestCase):
    """whispernib.spec runs the top of the Windows spec; these are its assumptions about it."""

    def setUp(self):
        self.windows = read('packaging', 'windows', 'whisperwriter.spec')
        self.linux = read('packaging', 'linux', 'whispernib.spec')

    def test_the_cut_is_where_the_lists_are_complete(self):
        marker = '\na = Analysis('
        self.assertEqual(self.windows.count(marker), 1)
        top = self.windows.split(marker)[0]
        for name in ('ROOT =', 'SRC =', 'ASSETS =', 'datas = [', 'binaries =', 'hiddenimports = [',
                     'excludes = ['):
            self.assertIn('\n' + name, top)
        compile(top, 'whisperwriter.spec', 'exec')

    def test_the_windows_only_imports_are_still_in_it(self):
        names = re.findall(r"'([^']+)'", self.linux.split('WINDOWS_ONLY = (')[1].split(')')[0])
        self.assertGreater(len(names), 3)
        for name in names:
            self.assertIn(f"'{name}'", self.windows)

    def test_the_packed_models_need_zstd_on_both(self):            # #274
        for name in ('whispernib.packed_model', 'compression.zstd', '_zstd'):
            self.assertIn(f"'{name}'", self.windows)
            self.assertNotIn(f"'{name}'", self.linux)              # not taken out there
        self.assertTrue(prune.keep('lib-dynload/_zstd.cpython-314-x86_64-linux-gnu.so'))


class Workflow(unittest.TestCase):
    """The rules of the workflow's header. How the page of a release is made: tests/test_release_draft.py."""

    def setUp(self):
        self.text = read('.github', 'workflows', 'linux-appimage.yml')
        self.doc = yaml.safe_load(self.text)
        self.runs = '\n'.join(step.get('run', '') for job in self.doc['jobs'].values()
                              for step in job['steps'])

    def test_it_writes_neither_the_text_of_the_page_nor_the_windows_checksums(self):
        self.assertIn('release_draft.py attach linux "out/$image" out/SHA256SUMS-linux.txt', self.runs)
        for forbidden in ('--notes', 'gh release', 'SHA256SUMS.txt'):
            self.assertNotIn(forbidden, self.runs)

    def test_it_waits_for_no_other_workflow(self):
        self.assertNotRegex(self.runs, r'sleep|until ')
        self.assertLessEqual(self.doc['jobs']['release']['timeout-minutes'], 30)

    def test_only_a_v_tag_publishes(self):
        triggers = self.doc[True]       # YAML 1.1 reads the key `on` as a boolean
        self.assertEqual(triggers['push']['tags'], ['v*'])
        # the one branch that starts it (to fill the caches), and no release from it
        self.assertEqual(triggers['push']['branches'], ['main'])
        release = self.doc['jobs']['release']['if']
        self.assertIn("github.event_name == 'push'", release)
        self.assertIn("github.ref_type == 'tag'", release)
        self.assertEqual(self.doc['permissions'], {'contents': 'read'})

    # #241: the caches

    def steps(self, job, action):
        return [s for s in self.doc['jobs'][job]['steps'] if s.get('uses', '').startswith(action + '@')]

    def native_key_files(self):
        keys = {s['with']['key'] for s in self.steps('build', 'actions/cache/restore')
                if s['with']['key'].startswith('appimage-native-')}
        self.assertEqual(len(keys), 1)
        return re.findall(r"'([^']+)'", keys.pop())

    def test_the_native_cache_key_covers_every_input_of_the_native_parts(self):
        files = self.native_key_files()
        # what build.sh hashes into the folder name of the native parts, and build.sh itself
        hashed = re.search(r'cat "\$LINUX_DIR"/\{([^}]+)\}', read('packaging', 'linux', 'build.sh')).group(1)
        wanted = {f'packaging/linux/{name}' for name in hashed.split(',') + ['pins.env', 'build.sh']}
        wanted.add('packaging/whisper.cpp/patches/*.patch')
        # whispernib-engine (#465) is a native part too; build.sh hashes the whole folder
        wanted.add('engine/**')
        self.assertIn('find "$REPO/engine" -type f', read('packaging', 'linux', 'build.sh'))
        self.assertEqual(set(files), wanted)
        # the base image is pinned by digest inside one of them
        self.assertRegex(read('packaging', 'linux', 'Dockerfile'), r'(?m)^FROM \S+@sha256:[0-9a-f]{64}$')

    def test_a_push_to_main_warms_the_cache_when_an_input_of_its_key_changes(self):
        paths = self.doc[True]['push']['paths']
        image_files = {f for key in self.image_keys().values() for f in re.findall(r"'([^']+)'", key)}
        self.assertEqual(set(paths), set(self.native_key_files()) | image_files
                         | {'.github/workflows/linux-appimage.yml'})
        self.assertIn('schedule', self.doc[True])
        self.assertIn('${{ github.event_name }}', self.doc['concurrency']['group'])

    def test_a_tag_run_saves_no_cache(self):
        saves = [s for job in self.doc['jobs'] for s in self.steps(job, 'actions/cache/save')]
        self.assertEqual(len(saves), 4)
        for step in saves:
            self.assertIn("github.ref_type != 'tag'", step['if'], step['name'])
        self.assertEqual([u for u in re.findall(r'uses: (actions/cache)@', self.text)], [])    # it saves too

    def image_keys(self):
        return {s['with']['path'].rsplit('/', 1)[1]: s['with']['key']
                for s in self.steps('smoke', 'actions/cache/restore') if 'smoke-images/' in s['with']['path']}

    def test_the_smoke_images_are_kept_for_a_week_and_follow_their_inputs(self):
        keys = self.image_keys()
        self.assertEqual(set(keys), {'display.tar.zst', '${{ matrix.distro }}.tar.zst'})
        for name, key in keys.items():
            digest = 'display' if name.startswith('display') else 'distro'
            self.assertIn('${{ steps.images.outputs.week }}', key)
            self.assertIn('${{ steps.images.outputs.%s }}' % digest, key)
            self.assertIn("hashFiles('packaging/linux/smoke/Dockerfile', 'packaging/linux/smoke/run.sh')", key)
        script = [s['run'] for s in self.doc['jobs']['smoke']['steps'] if s.get('id') == 'images'][0]
        self.assertIn('date -u +%G-W%V', script)
        self.assertIn('imagetools inspect', script)
        # the digest asked for is of the image the display is built from
        done = subprocess.run([os.path.join(LINUX, 'smoke', 'run.sh'), '--base-of', 'display'],
                              capture_output=True, text=True, check=True)
        self.assertIn(f'\nFROM {done.stdout.strip()} AS display\n', read('packaging', 'linux', 'smoke', 'Dockerfile'))

    def test_a_run_that_only_fills_the_caches_tests_nothing_and_needs_no_gate(self):
        steps = self.doc['jobs']['smoke']['steps']
        self.assertNotIn('if', self.doc['jobs']['smoke'])
        only_full = [s['name'] for s in steps if "needs.build.outputs.full == 'true'" in s.get('if', '')]
        names = [s['name'] for s in steps]
        self.assertEqual(only_full, names[names.index('Download the AppImage'):])
        self.assertIn('Load or build the smoke images', names[:names.index('Download the AppImage')])
        self.assertIn("needs.build.outputs.full == 'true'", self.doc['jobs']['smoke-gate']['if'])

    # #241: one smoke job per distribution, and the gate

    def distributions(self):
        script = read('packaging', 'linux', 'smoke', 'run.sh')
        return re.search(r'distros=\(([a-z][^)]*)\)', script).group(1).split()

    def test_every_distribution_has_its_job_and_the_release_needs_them_all(self):
        jobs = self.doc['jobs']
        self.assertEqual(len(self.distributions()), 4)
        self.assertEqual(jobs['smoke']['strategy']['matrix'], {'distro': self.distributions()})
        self.assertIs(jobs['smoke']['strategy']['fail-fast'], False)
        self.assertEqual(set(jobs['release']['needs']), {'build', 'smoke', 'smoke-gate'})
        self.assertNotIn('continue-on-error', self.text)
        run = [s['run'] for s in jobs['smoke']['steps'] if 'smoke/run.sh --image "' in s.get('run', '')]
        self.assertEqual(len(run), 1)
        self.assertIn('"$DISTRO"', run[0])
        for job in ('smoke', 'release'):
            checked = [s for s in jobs[job]['steps'] if '$SHA256  ' in s.get('run', '')]
            self.assertEqual(len(checked), 1, job)
            self.assertIn('sha256sum -c -', checked[0]['run'])
            self.assertEqual(checked[0]['env']['SHA256'], '${{ needs.build.outputs.sha256 }}')

    def test_the_gate_is_red_unless_every_distribution_passed_this_file(self):
        """The gate's own script, over pass files of the test's."""
        gate = self.doc['jobs']['smoke-gate']
        self.assertIn('!cancelled()', gate['if'])      # it must run when a smoke job failed
        script = gate['steps'][-1]['run']
        every = self.distributions()

        def run(passed, result='success', sha='abc'):
            with tempfile.TemporaryDirectory() as tmp:
                os.mkdir(os.path.join(tmp, 'passed'))
                for distro, value in passed.items():
                    with open(os.path.join(tmp, 'passed', distro), 'w') as f:
                        f.write(value + '\n')
                return subprocess.run(['bash', '-c', script], cwd=tmp, capture_output=True, text=True,
                                      env={'PATH': '/usr/bin:/bin', 'SHA256': sha, 'SMOKE_RESULT': result})

        good = dict.fromkeys(every, 'abc')
        self.assertEqual(run(good).returncode, 0, run(good).stdout)
        for distro in every:
            done = run({d: v for d, v in good.items() if d != distro})
            self.assertEqual(done.returncode, 1, distro)
            self.assertIn(f'on {distro}', done.stdout)
            self.assertEqual(run(dict(good, **{distro: 'another file'})).returncode, 1, distro)
        self.assertEqual(run(good, result='failure').returncode, 1)
        self.assertEqual(run(dict.fromkeys(every, ''), sha='').returncode, 1)

    def test_every_action_is_pinned_as_in_the_other_workflows(self):
        uses = re.findall(r'uses: (\S+@[0-9a-f]{40} # v\S+)', self.text)
        self.assertEqual(len(uses), self.text.count('uses:'))
        others = read('.github', 'workflows', 'windows-msi.yml')
        self.assertEqual([u for u in set(uses) if u not in others], [])


class ForkPatches(unittest.TestCase):
    """#168, #208: every build of whisper.cpp applies packaging/whisper.cpp/patches and asserts the tree."""

    def test_the_pin_is_a_tree_and_the_series_has_no_gap(self):
        self.assertRegex(linux_notices.pins()['WHISPER_CPP_PATCHED_TREE'], r'^[0-9a-f]{40}$')
        names = sorted(n for n in os.listdir(os.path.join(REPO, 'packaging', 'whisper.cpp', 'patches'))
                       if n.endswith('.patch'))
        self.assertGreaterEqual(len(names), 13)                          # control: the folder was read
        self.assertEqual([n[:4] for n in names], ['%04d' % i for i in range(1, len(names) + 1)])

    def test_every_build_applies_the_series_and_the_cache_keys_follow_it(self):
        common, native = read('packaging', 'linux', 'common.sh'), read('packaging', 'linux', 'build-native.sh')
        self.assertIn('apply_wcpp_patches "$src"', native)
        self.assertIn('am --quiet', common)
        self.assertIn('"$WHISPER_CPP_PATCHED_TREE"', common)
        # a changed patch must rebuild: the container build's key, and both workflows' cache keys
        self.assertIn('packaging/whisper.cpp/patches/0*.patch', read('packaging', 'linux', 'build.sh'))
        for workflow, script in (('linux-appimage.yml', 'build-native.sh'), ('windows-msi.yml', 'build-whispercpp.ps1')):
            self.assertIn("'packaging/whisper.cpp/patches/*.patch'", read('.github', 'workflows', workflow), workflow)
        ps1 = read('packaging', 'windows', 'build-whispercpp.ps1')
        for needle in (' am --quiet', 'WHISPER_CPP_PATCHED_TREE', 'core.autocrlf=false', '-TestPrograms',
                       'whisper.cpp-fork.txt'):
            self.assertIn(needle, ps1)

    def test_the_patches_are_checked_out_with_lf_on_every_platform(self):
        self.assertRegex(read('.gitattributes'), r'(?m)^packaging/whisper\.cpp/patches/\*\.patch text eol=lf$')

    def test_the_test_programs_never_reach_the_appimage(self):
        native = read('packaging', 'linux', 'build-native.sh')
        self.assertIn('WCPP_TEST_PROGRAMS', native)
        app = read('packaging', 'linux', 'build-app.sh')
        self.assertIn('cp "$NATIVE"/whisper.cpp/whisper-server', app)
        self.assertNotIn('whisper-stream', app)
        # and the container run of the AppImage build does not even pass the variable on
        build = read('packaging', 'linux', 'build.sh')
        self.assertEqual(build.count('WCPP_TEST_PROGRAMS="${WCPP_TEST_PROGRAMS:-}"'), 1)
        self.assertLess(build.index('if [ -n "$wcpp_only" ]; then\n    mkdir'),
                        build.index('WCPP_TEST_PROGRAMS="${WCPP_TEST_PROGRAMS:-}"'))

    def test_the_from_source_script_runs_the_appimage_step_and_is_documented(self):
        script = os.path.join(REPO, 'tools', 'build-whispercpp-fork.sh')
        self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(subprocess.run(['bash', '-n', script], capture_output=True).returncode, 0)
        text = read('tools', 'build-whispercpp-fork.sh')
        self.assertIn('packaging/linux/build.sh" --whispercpp-only', text)
        self.assertIn('NATIVE_STEPS=whispercpp', read('packaging', 'linux', 'build.sh'))
        doc = read('docs', 'whispercpp-backend.md')
        self.assertIn('tools/build-whispercpp-fork.sh', doc)
        self.assertIn('server_path', doc)

    def test_its_help_is_the_text_at_its_top(self):
        script = os.path.join(REPO, 'tools', 'build-whispercpp-fork.sh')
        told = subprocess.run(['bash', script, '--help'], capture_output=True, text=True)
        self.assertEqual((told.returncode, told.stdout), (2, ''))
        lines = told.stderr.splitlines()
        self.assertTrue(lines[0].startswith('# Build the fork of whisper.cpp'), lines[:2])
        self.assertIn('--test-programs', told.stderr)
        self.assertIn('vad_model_path', lines[-1])

    # --- apply_wcpp_patches itself, on a throwaway repository ------------------------------------

    GIT = ['git', '-c', 'user.name=t', '-c', 'user.email=t@invalid', '-c', 'commit.gpgsign=false']

    def git(self, cwd, *args):
        done = subprocess.run(self.GIT + list(args), cwd=cwd, capture_output=True, text=True,
                              env=dict(os.environ, HOME=self.tmp.name, GIT_CONFIG_NOSYSTEM='1'))
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = os.path.join(self.tmp.name, 'src')
        self.patches = os.path.join(self.tmp.name, 'patches')
        os.makedirs(self.src)
        os.makedirs(self.patches)
        self.git(self.src, 'init', '-q')
        with open(os.path.join(self.src, 'a.txt'), 'w') as f:
            f.write('one\ntwo\nthree\n')
        self.git(self.src, 'add', 'a.txt')
        self.git(self.src, 'commit', '-q', '-m', 'base')
        self.base = self.git(self.src, 'rev-parse', 'HEAD')
        for i, line in enumerate(('one\nTWO\nthree\n', 'one\nTWO\nthree\nfour\n'), 1):
            with open(os.path.join(self.src, 'a.txt'), 'w') as f:
                f.write(line)
            self.git(self.src, 'commit', '-q', '-am', f'change {i}')
        self.tree = self.git(self.src, 'rev-parse', 'HEAD^{tree}')
        self.git(self.src, 'format-patch', '-q', '-2', '-o', self.patches)
        self.git(self.src, 'reset', '-q', '--hard', self.base)

    def apply(self, tree=None):
        script = (f'. "{LINUX}/common.sh"; WHISPER_CPP_TAG=v0 WHISPER_CPP_SHA={self.base} '
                  f'WHISPER_CPP_PATCHED_TREE={tree or self.tree}; apply_wcpp_patches "{self.src}"')
        return subprocess.run(['bash', '-c', script], capture_output=True, text=True,
                              env=dict(os.environ, DOWNLOADS=self.tmp.name, WCPP_PATCH_DIR=self.patches,
                                       HOME=self.tmp.name, GIT_CONFIG_NOSYSTEM='1'))

    def test_the_series_is_applied_and_described(self):
        done = self.apply()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(),
                         [f'whisper.cpp v0 {self.base}', f'tree: {self.tree}',
                          'patch: 0001-change-1.patch', 'patch: 0002-change-2.patch'])
        with open(os.path.join(self.src, 'a.txt')) as f:
            self.assertEqual(f.read(), 'one\nTWO\nthree\nfour\n')

    def test_a_checkout_left_by_an_earlier_run_is_patched_again_from_the_commit(self):
        self.assertEqual(self.apply().returncode, 0)
        done = self.apply()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.git(self.src, 'rev-parse', 'HEAD~2'), self.base)

    def test_another_tree_stops_the_build_and_names_both(self):
        done = self.apply(tree='0' * 40)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(self.tree, done.stderr)
        self.assertIn('WHISPER_CPP_PATCHED_TREE', done.stderr)

    def test_a_patch_that_does_not_apply_stops_the_build_and_leaves_no_half_applied_series(self):
        second = os.path.join(self.patches, '0002-change-2.patch')
        with open(second) as f:
            text = f.read()
        with open(second, 'w') as f:
            f.write(text.replace(' three\n+four', ' nothing\n+four'))
        done = self.apply()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('does not apply', done.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.src, '.git', 'rebase-apply')))

    def test_an_empty_patch_folder_is_an_error_not_an_unpatched_build(self):
        os.remove(os.path.join(self.patches, '0001-change-1.patch'))
        os.remove(os.path.join(self.patches, '0002-change-2.patch'))
        done = self.apply()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('no patches', done.stderr)


class SmokeReport(unittest.TestCase):
    def report(self, **changes):
        with open(check_report.EXPECT, encoding='utf-8') as f:
            expected = json.load(f)
        good = {'frozen': True, 'variant': 'appimage', 'version': '0.3.2', 'backend': 'whispercpp',
                'use_api': False, 'update_token': 'absent', 'chime_found': True, 'status': 0,
                'model_source': 'models_dir', 'skill_files': check_report.skill_files(),
                'training_skill_files': check_report.skill_files(check_report.TRAINING_SKILL),
                'training_skill_export_ok': True, 'training_skill_export_cr': 0,
                'packed_model_problems': [], 'dictionary': check_report.digest(check_report.DICTIONARY),
                'candidate_model': check_report.candidate_model_pin(), 'opencc_probe': expected['opencc_probe'],
                'token_probe_count': expected['token_probe_count'], 'token_probe_table': True,
                'fomantic_qt': {'fonts': 3, 'checkbox_font': True, 'divider_image': True,
                                'icons': 40, 'noto_flags': 10},
                'raw_text': 'what your country can do for you', 'transcript': self.TRANSCRIPT}
        return check_report.selftest_problems(dict(good, **changes), expected, '0.3.2')

    TRANSCRIPT = {'ffmpeg': 'bundled', 'own_libraries': 5, 'other_libraries': [], 'status': 'done', 'error': None,
                  'text': 'what your country can do for you'}

    def test_a_file_that_was_not_transcribed_with_the_bundled_ffmpeg_is_named(self):
        """#509: the AppImage carried an FFmpeg that the program never found."""
        for change in ({'ffmpeg': None}, {'ffmpeg': '/usr/bin/ffmpeg'}, {'own_libraries': 0},
                       {'other_libraries': ['/usr/lib/libavutil.so.61']}, {'status': 'failed'}, {'text': ''}):
            self.assertEqual(len(self.report(transcript=dict(self.TRANSCRIPT, **change))), 1, change)
        self.assertEqual(self.report(transcript=None), ['no file was transcribed'])

    def test_a_good_report_passes_and_each_fault_is_named(self):
        self.assertEqual(self.report(), [])
        self.assertGreater(check_report.skill_files(), 3)       # control: the folder was counted
        self.assertGreater(check_report.skill_files(check_report.TRAINING_SKILL), 3)     # #68
        for change in ({'variant': None}, {'version': '0.3.1'}, {'opencc_probe': ''},
                       {'skill_files': 0}, {'raw_text': ''}, {'status': 2},
                       {'training_skill_files': 0}, {'training_skill_export_ok': False},
                       {'training_skill_export_cr': 2}, {'packed_model_problems': None},
                       {'dictionary': None}, {'candidate_model': None}):
            self.assertEqual(len(self.report(**change)), 1, change)
        self.assertEqual(self.report(error='boom'), ['boom'])
        self.assertEqual(len(self.report(fomantic_qt={'fonts': 3})), 4)

    def test_pasted_text(self):
        self.assertEqual(check_report.pasted_problems('for your Country.\n'), [])
        self.assertEqual(len(check_report.pasted_problems('')), 1)


class SmokeImages(unittest.TestCase):
    """#241: run.sh makes its images from the files CI keeps, over a docker of the test's own."""

    def run_sh(self, tmp, *args, present=''):
        docker = os.path.join(tmp, 'docker')
        with open(docker, 'w') as f:
            f.write('#!/bin/sh\nprintf "%s\\n" "$*" >> "$LOG"\n'
                    'case "$1 $2" in "image inspect") [ -n "$PRESENT" ] || exit 1 ;; '
                    '"save "*) echo "saved $2" ;; "load "*) cat > /dev/null ;; esac\n')
        os.chmod(docker, 0o755)
        log = os.path.join(tmp, 'log')
        open(log, 'w').close()
        done = subprocess.run([os.path.join(LINUX, 'smoke', 'run.sh'), *args], capture_output=True, text=True,
                              env={'PATH': f'{tmp}:/usr/bin:/bin', 'HOME': tmp, 'LOG': log, 'PRESENT': present})
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(log) as f:
            return [line.split()[0] for line in f], done

    @unittest.skipUnless(shutil.which('zstd'), 'zstd packs the kept images')
    def test_an_image_is_built_and_saved_once_and_then_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            images = os.path.join(tmp, 'images')
            args = ('--images-only', '--image-cache', images, 'fedora')
            calls, _ = self.run_sh(tmp, *args)
            self.assertEqual(calls, ['build', 'save', 'build', 'save'])
            self.assertEqual(sorted(os.listdir(images)), ['display.tar.zst', 'fedora.tar.zst'])
            calls, _ = self.run_sh(tmp, *args)
            self.assertEqual(calls, ['load', 'load'])

    def test_reuse_takes_the_image_that_is_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = ('--images-only', '--image-cache', os.path.join(tmp, 'images'), '--reuse-images', 'debian-12')
            calls, _ = self.run_sh(tmp, *args, present='1')
            self.assertEqual(calls, ['image', 'image'])


class ScriptsAndDesktopFile(unittest.TestCase):
    def test_the_shell_scripts_parse(self):
        for name, shell in (('build.sh', 'bash'), ('build-native.sh', 'bash'), ('common.sh', 'bash'),
                            ('build-app.sh', 'bash'), ('AppRun', 'sh'), ('smoke/run.sh', 'bash'),
                            ('smoke/in-container.sh', 'sh'), ('smoke/next-version.sh', 'bash'),
                            ('smoke/update-in-container.sh', 'sh')):
            done = subprocess.run([shell, '-n', os.path.join(LINUX, name)], capture_output=True,
                                  text=True)
            self.assertEqual(done.returncode, 0, name + done.stderr)

    def test_apprun_routes_fcitx_and_finds_the_tools(self):
        """Run AppRun itself over a stand-in program that prints what it was given."""
        with tempfile.TemporaryDirectory() as tmp:
            app = os.path.join(tmp, 'usr', 'lib', 'whispernib')
            os.makedirs(os.path.join(app, '_internal'))
            with open(os.path.join(app, '_internal', 'build-info.json'), 'w') as f:
                f.write('{"version": "0.3.2", "commit": "abc", "build_date": "2026-12-15"}\n')
            program = os.path.join(app, 'WhisperNib')
            with open(program, 'w') as f:
                f.write('#!/bin/sh\nprintf "%s\\n" "$QT_IM_MODULE" "$QT_QPA_PLATFORMTHEME" "$PATH" "$*" '
                        '"$QT_QPA_PLATFORM" "${APPDATA-}${LOCALAPPDATA-}${WHISPER_RECORDINGS_DIR-}'
                        '${WHISPER_STATS_TSV-}${WHISPERWRITER_PROFILE-}${WHISPERWRITER_PROFILES_DIR-}"\n')
            os.chmod(program, 0o755)
            apprun = os.path.join(tmp, 'AppRun')
            with open(apprun, 'w') as f:
                f.write(read('packaging', 'linux', 'AppRun'))
            os.chmod(apprun, 0o755)

            def run(*args, **environ):
                done = subprocess.run([apprun, *args], capture_output=True, text=True, check=True,
                                      env={'PATH': '/usr/bin:/bin', 'DISPLAY': ':9', **environ})
                return done.stdout.splitlines()

            real = os.path.realpath(app)
            self.assertEqual(run('--version', DISPLAY=''), ['WhisperNib 0.3.2 (abc)'])
            self.assertEqual(run('-a', 'b c', QT_IM_MODULE='fcitx')[:4], [
                'ibus', 'xdgdesktopportal',
                f'{real}/libexec/fake-ibus:{real}/tools:/usr/bin:/bin', '-a b c'])
            self.assertEqual(run(QT_IM_MODULE='ibus', QT_QPA_PLATFORMTHEME='kde')[:4], [
                'ibus', 'kde', f'{real}/tools:/usr/bin:/bin', ''])
            # Wayland: the windows go through XWayland, unless the user says otherwise
            self.assertEqual(run()[4], '')
            self.assertEqual(run(WAYLAND_DISPLAY='wayland-0')[4], 'xcb')
            self.assertEqual(run(WAYLAND_DISPLAY='wayland-0', QT_QPA_PLATFORM='wayland')[4], 'wayland')
            # nothing that leads into a source install's data gets through
            self.assertEqual(run(APPDATA='/a', LOCALAPPDATA='/b', WHISPER_RECORDINGS_DIR='/c',
                                 WHISPER_STATS_TSV='/d', WHISPERWRITER_PROFILE='e',
                                 WHISPERWRITER_PROFILES_DIR='/f')[5], '')
            # no X server at all: said in words, not a traceback
            # (with a notify-send of the test's own: never a real notification on this desktop)
            tools, told = os.path.join(tmp, 'tools'), os.path.join(tmp, 'told')
            os.makedirs(tools)
            for name in ('dirname', 'readlink'):
                os.symlink(shutil.which(name), os.path.join(tools, name))
            with open(os.path.join(tools, 'notify-send'), 'w') as f:
                f.write(f'#!/bin/sh\necho "$@" > "{told}"\n')
            os.chmod(os.path.join(tools, 'notify-send'), 0o755)
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                run(DISPLAY='', PATH=tools)
            self.assertIn('XWayland', caught.exception.stderr)
            with open(told, encoding='utf-8') as f:
                self.assertIn('XWayland', f.read())

    def test_apprun_sends_a_record_command_to_the_socket_of_the_program(self):
        """AppRun with a helper that only says what it was given (never the real socket)."""
        with tempfile.TemporaryDirectory() as tmp:
            libexec = os.path.join(tmp, 'usr', 'lib', 'whispernib', 'libexec')
            os.makedirs(libexec)
            helper, apprun = os.path.join(libexec, 'send-line'), os.path.join(tmp, 'AppRun')
            for path, text in ((apprun, read('packaging', 'linux', 'AppRun')),
                               (helper, '#!/bin/sh\nprintf "%s\\n" "$@"\nexit "${FAILS:-0}"\n')):
                with open(path, 'w') as f:
                    f.write(text)
                os.chmod(path, 0o755)

            def run(*args, **environ):      # no DISPLAY: a key binding may have none
                return subprocess.run([apprun, *args], capture_output=True, text=True,
                                      env={'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', **environ})

            with mock.patch.dict(os.environ):
                for name in (correction_ipc.IPC_NAME_ENV, correction_ipc.TEST_PASSWD_HOME_ENV,
                             correction_ipc.TEST_HOST_ID_ENV):
                    os.environ.pop(name, None)
                correction_ipc.reset_cache()
                self.addCleanup(correction_ipc.reset_cache)
                path = correction_ipc.ipc_name()
            for word in ('toggle', 'start', 'stop'):
                done = run('--record', word)
                self.assertEqual((done.stdout.splitlines(), done.returncode),
                                 ([path, f'record-{word}'], 0), done.stderr)
            self.assertEqual(run('--record', 'stop', WHISPERWRITER_IPC_NAME='/x.sock').stdout,
                             '/x.sock\nrecord-stop\n')
            done = run('--record', 'toggle', FAILS='1')
            self.assertEqual(done.returncode, 1)
            self.assertIn('not running', done.stderr)
            for wrong in ((), ('now',), ('toggle; ls',)):
                done = run('--record', *wrong)
                self.assertEqual((done.stdout, done.returncode), ('', 2))

    @unittest.skipUnless(shutil.which('gcc'), 'no C compiler')
    def test_the_helper_writes_one_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper, path = os.path.join(tmp, 'send-line'), os.path.join(tmp, 'sock')
            subprocess.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-o', helper,
                            os.path.join(LINUX, 'send-line.c')], check=True)
            self.assertEqual(subprocess.run([helper, path, 'record-stop']).returncode, 1)
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(path)
                server.listen()
                server.settimeout(20)
                self.assertEqual(subprocess.run([helper, path, 'record-stop']).returncode, 0)
                client, _address = server.accept()
                with client:
                    client.settimeout(20)
                    self.assertEqual(client.recv(100), b'record-stop\n')
                    self.assertEqual(client.recv(100), b'')
            for wrong in ((), (path,), (path, 'x' * 64), ('/' + 'x' * 120, 'record-stop')):
                self.assertEqual(subprocess.run([helper, *wrong]).returncode, 2)

    def test_the_desktop_file(self):
        text = read('packaging', 'linux', 'whispernib.desktop')
        for line in ('Type=Application', 'Exec=WhisperNib', 'Icon=whispernib', 'Terminal=false'):
            self.assertIn('\n' + line + '\n', text)


if __name__ == '__main__':
    unittest.main()
