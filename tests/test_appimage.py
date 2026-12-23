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
import contextlib
import os
import subprocess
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
                mock.patch.object(input_simulation.x11_clipboard, 'read', return_value=None), \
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


class UpdaterForTheAppImage(unittest.TestCase):
    """(The installation itself: tests/test_appimage_update.py.)"""

    def test_it_fetches_the_appimage_and_the_msi_install_still_the_app_only_msi(self):
        for variant, fetched in (('appimage', 'appimage'), ('q8_0', 'app')):
            with tempfile.TemporaryDirectory() as tmp:
                os.makedirs(os.path.join(tmp, 'models'))
                with open(os.path.join(tmp, 'models', 'variant.txt'), 'w') as f:
                    f.write(variant + '\n')
                with open(os.path.join(tmp, updater.BUILD_INFO_FILE), 'w') as f:
                    f.write('{"version": "0.3.3"}')
                with mock.patch.object(app_paths, 'bundle_dir', return_value=tmp), \
                        mock.patch.object(app_paths, 'install_dir', return_value=tmp):
                    upd, _reason = updater.from_environment(log=lambda _m: None, frozen=True)
            self.assertEqual((upd.variant, upd.fetch_variant), (variant, fetched))


@contextlib.contextmanager
def bundle():
    """This process as PyInstaller's bootloader leaves it."""
    with mock.patch.object(sys, 'frozen', True, create=True), \
            mock.patch.object(sys, '_MEIPASS', BUNDLE, create=True):
        yield


@unittest.skipUnless(sys.platform == 'linux', 'the AppImage is Linux only')
class ApartFromASourceInstall(unittest.TestCase):
    """The maintainer's decision of 2026-12-16: nothing of a source install is read or written."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        # what a source install, old or new, leaves in the home folder
        for name in ('WhisperNib', 'WhisperWriter'):
            os.makedirs(os.path.join(self.home, '.config', name, 'recordings'))
            os.makedirs(os.path.join(self.home, '.config', name, 'models'))
        self.own = os.path.join(self.home, '.config', 'WhisperNib-AppImage')
        patch = mock.patch.dict(os.environ, {'HOME': self.home})
        patch.start()
        self.addCleanup(patch.stop)
        for name in ('XDG_CONFIG_HOME', 'APPDATA', 'LOCALAPPDATA', 'WHISPER_STATS_TSV',
                     'WHISPERWRITER_PROFILES_DIR', 'WHISPER_RECORDINGS_DIR'):
            os.environ.pop(name, None)

    def folders(self):
        from whisperwriter import credentials, daily_stats, models
        return {
            'config': app_paths.user_config_path(), 'recordings': app_paths.recordings_dir(None),
            'logs': app_paths.log_dir(configured=None), 'statistics': app_paths.daily_stats_path(),
            'windows': app_paths.ui_state_path(), 'models': models.models_dir(),
            'profiles': app_paths.user_profiles_dir(), 'updates': updater.updates_dir(),
            'key file': credentials.file_path(), 'old statistics': daily_stats.legacy_tsv_path(),
            'key store': credentials.service()}

    def test_everything_is_in_one_folder_of_its_own(self):
        with bundle():
            got = self.folders()
            self.assertEqual(updater.updates_dirs(), [got['updates']])
        self.assertEqual(got.pop('key store'), 'WhisperNib-AppImage')
        self.assertIsNone(got.pop('old statistics'))
        for what, path in got.items():
            self.assertTrue(path.startswith(self.own + os.sep), f'{what}: {path}')

    def test_the_source_install_has_none_of_it(self):
        got = self.folders()
        self.assertEqual(got.pop('key store'), 'WhisperNib')
        for what, path in got.items():
            self.assertNotIn('AppImage', path, what)

    def test_xdg_config_home_moves_it_unless_it_is_relative(self):
        with bundle():
            self.assertEqual(app_paths.user_data_dir({'XDG_CONFIG_HOME': '/x'}), '/x/WhisperNib-AppImage')
            self.assertEqual(app_paths.user_data_dir({'XDG_CONFIG_HOME': 'x'}), self.own)

    def test_the_lock_and_the_socket_are_shared(self):
        """Two programs on one hotkey type every dictation twice: whichever kind, only one runs."""
        from whisperwriter import correction_ipc, single_instance
        source = single_instance.lock_path({}), correction_ipc.ipc_name({})
        with bundle():
            self.assertEqual((single_instance.lock_path({}), correction_ipc.ipc_name({})), source)


HOLDER = """
import fcntl, os, socket, sys
f = open(sys.argv[1], 'w+')
fcntl.flock(f, fcntl.LOCK_EX)
f.write(sys.argv[2].replace('PID', str(os.getpid())))
f.flush()
if sys.argv[3] != '-':
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(sys.argv[3])
    listener.listen()
print('held', flush=True)
sys.stdin.read()
"""


@unittest.skipUnless(sys.platform == 'linux', 'the AppImage is Linux only')
class ASourceInstallIsRunning(unittest.TestCase):
    """The AppImage neither passes the other program's window off as its own nor waits for it. The
    holder is a real process with the real lock; its program is this Python, a source install's."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lock = os.path.join(tmp.name, 'w.lock')
        self.socket = os.path.join(tmp.name, 'w.sock')
        self.log, self.slept, self.notices = [], [], []

    def hold(self, content='PID\nstarting\n', listen=False):
        process = subprocess.Popen(
            [sys.executable, '-I', '-c', HOLDER, self.lock, content, self.socket if listen else '-'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        self.assertEqual(process.stdout.readline(), 'held\n')
        return process

    def claim(self, frozen=True, own=False, woken=False):
        """claim() as the AppImage makes it; `own`: the holder is an AppImage too. The waker, the
        waiting and the notification are stand-ins, the clock runs 10 s per look."""
        from whisperwriter import single_instance
        now = [0.0]

        def sleep(seconds):
            self.slept.append(seconds)
            now[0] += 10
        waker = mock.Mock(sock=None)
        waker.step.return_value = woken
        program = os.path.realpath(sys.executable) if own else '/tmp/.mount_B/WhisperNib'
        with mock.patch.object(sys, 'frozen', frozen, create=True), \
                mock.patch.object(sys, 'executable', program), \
                mock.patch.object(single_instance, 'instance_name', return_value=self.socket), \
                mock.patch.object(single_instance, 'Waker', return_value=waker):
            return single_instance.claim(
                lock=single_instance.PosixLock(self.lock), log=self.log.append, sleep=sleep,
                clock=lambda: now[0], notice_factory=lambda _now: self.notices.append(1),
                waiter_lock=single_instance.PosixLock(self.lock + '.wait', phases=False))

    def assert_told_at_once(self):
        from whisperwriter import single_instance
        self.assertEqual(self.claim(), single_instance.OTHER_INSTALL)
        self.assertEqual((self.slept, self.notices), ([], []))          # no wait, no "it opens by itself"
        self.assertFalse(os.path.exists(self.lock + '.wait'))

    def test_one_that_is_still_starting_and_has_no_socket(self):
        self.hold()
        self.assert_told_at_once()

    def test_one_of_a_version_that_writes_its_pid_alone(self):
        self.hold('PID\n')
        self.assert_told_at_once()

    def test_one_whose_pid_is_not_in_the_file_is_known_from_its_socket(self):
        self.hold('', listen=True)
        self.assert_told_at_once()

    def test_an_appimage_that_is_still_starting_is_waited_for_and_woken(self):
        from whisperwriter import single_instance
        self.hold()
        self.assertEqual(self.claim(own=True, woken=True), single_instance.WOKE)
        self.assertEqual(self.notices, [1])

    def test_a_source_install_waits_for_whatever_starts(self):
        from whisperwriter import single_instance
        self.hold()
        self.assertEqual(self.claim(frozen=False, woken=True), single_instance.WOKE)
        self.assertEqual(self.notices, [1])

    def test_a_kind_that_cannot_be_told_keeps_the_usual_order(self):
        from whisperwriter import single_instance
        self.hold('')
        self.assertEqual(self.claim(), single_instance.NOT_RESPONDING)
        self.assertTrue(self.slept)

    def test_a_pid_that_does_not_hold_the_lock_names_nobody(self):
        from whisperwriter import single_instance
        lock = single_instance.PosixLock(self.lock)
        self.hold(f'{os.getpid()}\nstarting\n')         # alive, but left by an earlier holder
        self.assertIsNone(lock.holder_executable())
        for content in ('', 'x\n', '-1\n'):
            with open(self.lock, 'w') as f:
                f.write(content)
            self.assertIsNone(lock.holder_executable())

    def test_the_kernel_names_the_holder_and_the_listener(self):
        from whisperwriter import single_instance
        self.assertIsNone(single_instance.primary_executable(self.socket))
        self.assertIsNone(single_instance.PosixLock(self.lock).holder_executable())
        self.hold(listen=True)
        program = os.path.realpath(sys.executable)
        self.assertEqual(single_instance.primary_executable(self.socket), program)
        self.assertEqual(single_instance.PosixLock(self.lock).holder_executable(), program)


class StartingNotification(unittest.TestCase):
    """#138 inside the AppImage: the claim runs before main.py cleans the environment."""

    def spawned(self, frozen):
        from whisperwriter import early_notice
        popen = mock.Mock()
        patches = [mock.patch.dict(os.environ, {
            'LD_LIBRARY_PATH': BUNDLE + ':/opt/lib', 'LD_LIBRARY_PATH_ORIG': '/opt/lib',
            'QT_PLUGIN_PATH': BUNDLE + '/PySide6/Qt/plugins'}), mock.patch.object(sys, 'platform', 'linux')]
        if frozen:
            patches += [mock.patch.object(sys, 'frozen', True, create=True),
                        mock.patch.object(sys, '_MEIPASS', BUNDLE, create=True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        early_notice.LinuxBackend('/usr/bin/gdbus', icon='x', popen=popen).show('t', 'x')
        return popen.call_args[1]['env'], os.environ['LD_LIBRARY_PATH']

    def test_the_hosts_tool_gets_none_of_the_bundles_libraries(self):
        environ, own = self.spawned(frozen=True)
        self.assertEqual(environ['LD_LIBRARY_PATH'], '/opt/lib')
        self.assertNotIn('QT_PLUGIN_PATH', environ)
        self.assertNotIn('LD_LIBRARY_PATH_ORIG', environ)
        self.assertEqual(environ['PATH'], os.environ['PATH'])
        self.assertTrue(own.startswith(BUNDLE))         # this process's own is cleaned later, as before

    def test_the_source_install_hands_its_own_environment_on(self):
        self.assertIsNone(self.spawned(frozen=False)[0])


class WaylandNotice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name

    def environ(self, **session):
        return {'XDG_CONFIG_HOME': self.home, 'APPDATA': self.home, **session}

    def test_only_in_a_wayland_session(self):
        from whisperwriter import wayland_notice
        for session, expected in (
                ({'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0', 'DISPLAY': ':0'}, True),
                ({'WAYLAND_DISPLAY': 'wayland-1'}, True),
                ({'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0'}, False),
                ({'XDG_SESSION_TYPE': 'tty', 'DISPLAY': ':0'}, False),
                ({}, False)):
            self.assertIs(wayland_notice.pending(self.environ(**session)), expected, session)

    def test_once(self):
        from whisperwriter import model_notice, wayland_notice
        environ = self.environ(XDG_SESSION_TYPE='wayland')
        model_notice.dismiss('r4', environ)
        wayland_notice.dismiss(environ)
        self.assertFalse(wayland_notice.pending(environ))
        self.assertEqual(model_notice.load_state(environ), ['r4'])      # each keeps its own list

    def test_shown_by_the_appimage_only_and_not_twice(self):
        from types import SimpleNamespace
        from whisperwriter import main, wayland_notice
        shown = []
        with mock.patch.dict(os.environ, self.environ(XDG_SESSION_TYPE='wayland')), \
                mock.patch.object(wayland_notice, 'modal', lambda: SimpleNamespace(
                    show_modal=lambda: shown.append(1))):
            main._show_wayland_notice(SimpleNamespace())
            self.assertEqual(shown, [])
            with mock.patch.object(app_paths, 'is_appimage_build', return_value=True):
                main._show_wayland_notice(SimpleNamespace())
                main._show_wayland_notice(SimpleNamespace())
        self.assertEqual(shown, [1])

    def test_the_whole_text_is_visible_in_both_languages(self):
        from PySide6.QtWidgets import QApplication, QLabel
        app = QApplication.instance() or QApplication([])
        from whisperwriter import i18n, wayland_notice
        from theme_support import apply_theme_fresh
        apply_theme_fresh(app)
        self.addCleanup(i18n.apply, 'en', app)
        # (the dialogs' buttons are quoted as the desktop shows them in that language)
        for language, button in (('en', '「Allow Remote Interaction」'), ('zh_TW', '「允許遠端互動」')):
            self.assertEqual(i18n.apply(language, app), language)
            modal = wayland_notice.modal()
            modal.show_modal()
            app.processEvents()
            label = modal.findChildren(QLabel)[0]
            for part in ('KDE Plasma', 'GNOME', 'Sway', 'X11', button):
                self.assertIn(part, label.text(), language)
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), language)
            self.assertFalse(modal.isModal())
            modal.deleteLater()


if __name__ == '__main__':
    unittest.main()
