# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#33: what the app does differently inside the Linux AppImage (src/whisperwriter/appimage.py), and
that the source install and the frozen Windows build do not change.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_appimage
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import appimage  # noqa: E402
from whisperwriter import input_simulation  # noqa: E402
from whisperwriter import updater  # noqa: E402

BUNDLE = '/tmp/.mount_WhispA/usr/lib/whispernib/_internal'


class Restart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.image = os.path.join(tmp.name, 'WhisperNib.AppImage')
        with open(self.image, 'w'):
            pass

    def environ(self, appdir):
        return {'APPIMAGE': self.image, 'APPDIR': appdir, 'HOME': '/home/u'}

    def test_a_mounted_image_is_started_through_its_file(self):
        got = appimage.restart_command('/tmp/.mount_WhispA/usr/lib/whispernib/WhisperNib', ['-x'],
                                       self.environ('/tmp/.mount_WhispA'))
        self.assertEqual(got, (self.image, ['-x'], '/home/u', {}))

    def test_an_unpacked_run_is_unpacked_again(self):
        appdir = '/tmp/appimage_extracted_0123'
        got = appimage.restart_command(appdir + '/usr/lib/whispernib/WhisperNib', [],
                                       self.environ(appdir))
        self.assertEqual(got[3], {'APPIMAGE_EXTRACT_AND_RUN': '1'})

    def test_the_variables_of_another_appimage_are_ignored(self):
        # e.g. started from a terminal that is an AppImage itself
        exe = '/opt/squashfs-root/usr/lib/whispernib/WhisperNib'
        for appdir in ('/tmp/.mount_Term', '/opt/squash'):
            self.assertIsNone(appimage.appimage_file(exe, self.environ(appdir)))

    def test_a_file_that_is_gone_is_not_started(self):
        environ = dict(self.environ('/m'), APPIMAGE=self.image + '.moved')
        self.assertIsNone(appimage.appimage_file('/m/WhisperNib', environ))

    def test_no_appimage(self):
        self.assertEqual(appimage.restart_command('/opt/w/WhisperNib', ['-x'], {'HOME': '/h'}),
                         ('/opt/w/WhisperNib', ['-x'], '/h', {}))


class ChildEnvironment(unittest.TestCase):
    def clean(self, **environ):
        appimage.clean_child_environment(BUNDLE, environ)
        return environ

    def test_the_callers_value_comes_back(self):
        got = self.clean(LD_LIBRARY_PATH=BUNDLE + ':/opt/lib', LD_LIBRARY_PATH_ORIG='/opt/lib')
        self.assertEqual(got, {'LD_LIBRARY_PATH': '/opt/lib'})

    def test_a_variable_the_caller_did_not_have_goes(self):
        self.assertEqual(self.clean(LD_LIBRARY_PATH=BUNDLE), {})

    def test_the_users_own_value_stays(self):
        self.assertEqual(self.clean(LD_LIBRARY_PATH='/opt/lib', QT_PLUGIN_PATH='/opt/qt'),
                         {'LD_LIBRARY_PATH': '/opt/lib', 'QT_PLUGIN_PATH': '/opt/qt'})

    def test_qt_paths_into_the_bundle_go(self):
        self.assertEqual(self.clean(QT_PLUGIN_PATH=BUNDLE + '/PySide6/Qt/plugins',
                                    QML2_IMPORT_PATH=BUNDLE + '/PySide6/Qt/qml:/opt/qml'),
                         {'QML2_IMPORT_PATH': '/opt/qml'})

    def test_a_folder_that_only_starts_like_the_bundle_is_not_the_bundle(self):
        self.assertEqual(self.clean(LD_LIBRARY_PATH=BUNDLE + '2'), {'LD_LIBRARY_PATH': BUNDLE + '2'})


class InheritedFiles(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'linux', '/proc')
    def test_a_child_gets_stdin_stdout_stderr_and_nothing_else(self):
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, read_end)
        self.addCleanup(os.close, write_end)
        os.set_inheritable(write_end, True)         # as the AppImage runtime leaves its pipe
        before = {fd: os.get_inheritable(fd) for fd in (0, 1, 2)}
        appimage.close_files_in_children()
        self.assertFalse(os.get_inheritable(write_end))
        self.assertEqual({fd: os.get_inheritable(fd) for fd in (0, 1, 2)}, before)


class PreparedEnvironment(unittest.TestCase):
    """prepare_frozen_environment() cleans the environment on frozen Linux only."""

    def prepared(self, platform, frozen=True):
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, app_paths.DEFAULT_CONFIG_FILE), 'w') as f:
            f.write('misc: {}\n')
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        with mock.patch.object(app_paths, 'is_frozen', return_value=frozen), \
                mock.patch.object(app_paths, 'bundle_dir', return_value=tmp), \
                mock.patch.object(app_paths.sys, 'platform', platform), \
                mock.patch.dict(os.environ, {'APPDATA': tmp, 'LD_LIBRARY_PATH': tmp}):
            app_paths.prepare_frozen_environment()
            return 'LD_LIBRARY_PATH' in os.environ      # (never print the environment itself)

    def test_frozen_linux(self):
        self.assertFalse(self.prepared('linux'))

    def test_frozen_windows_and_the_source_install_are_untouched(self):
        self.assertTrue(self.prepared('win32'))
        self.assertTrue(self.prepared('linux', frozen=False))


class ClipboardIsPutBack(unittest.TestCase):
    """The AppImage carries xsel, not xclip: the text to put back after a paste is read with it."""

    def read(self, frozen, xclip, returncode=0, stdout=b'OLD'):
        commands = []

        def run(argv, **_kwargs):
            commands.append(argv[0])
            return mock.Mock(returncode=returncode, stdout=stdout)

        with mock.patch.object(input_simulation, '_qt_owned_clipboard_text', return_value=None), \
                mock.patch.object(input_simulation.sys, 'platform', 'linux'), \
                mock.patch.object(sys, 'frozen', frozen, create=True), \
                mock.patch.object(input_simulation.shutil, 'which',
                                  return_value='/usr/bin/xclip' if xclip else None), \
                mock.patch.object(input_simulation.subprocess, 'run', side_effect=run):
            return input_simulation.read_clipboard_for_restore(), commands

    def test_with_the_bundled_xsel(self):
        self.assertEqual(self.read(True, xclip=False), ('OLD', ['xsel']))
        self.assertEqual(self.read(True, xclip=False, stdout=b''), (None, ['xsel']))

    def test_the_hosts_xclip_comes_first(self):
        self.assertEqual(self.read(True, xclip=True), ('OLD', ['xclip']))

    def test_the_source_install_asks_xclip_only(self):
        self.assertEqual(self.read(False, xclip=False), ('OLD', ['xclip']))
        self.assertEqual(self.read(False, xclip=True, stdout=b''), ('', ['xclip']))


class UpdaterIsOff(unittest.TestCase):
    def test_the_appimage_is_never_offered_an_msi(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'models'))
            with open(os.path.join(tmp, 'models', 'variant.txt'), 'w') as f:
                f.write('appimage\n')
            variant = updater.installed_variant(tmp)
        self.assertEqual(variant, 'appimage')
        enabled, reason = updater.availability(True, {'version': '0.3.2'}, variant)
        self.assertFalse(enabled)
        self.assertIn('AppImage', reason)
        # control: the same facts with a Windows variant are enabled
        self.assertEqual(updater.availability(True, {'version': '0.3.2'}, 'app'), (True, 'enabled'))


if __name__ == '__main__':
    unittest.main()
