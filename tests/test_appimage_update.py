# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#33: the AppImage replaces itself (src/whisperwriter/appimage_update.py, appimage_update_ui.py).

The files are real and so are the processes: a "version" is a shell script that answers --version
as AppRun does and reports, fails or hangs as the real program would. The whole step with two real
AppImages is packaging/linux/smoke/update.sh.

Run:  ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_appimage_update
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import errno
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.dont_write_bytecode = True

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

APP = QApplication.instance() or QApplication([])

from updater_support import FullDisk  # noqa: E402
from whisperwriter import appimage  # noqa: E402
from whisperwriter import appimage_update as au  # noqa: E402
from whisperwriter import appimage_update_ui as ui  # noqa: E402
from whisperwriter import updater  # noqa: E402

OLD, NEW = '0.3.3', '0.3.4'
SUMS = updater.APPIMAGE_SUMS_NAME


def program(version, body='exit 0'):
    """An "AppImage": $DATA is the folder of the update's record."""
    return (f'#!/bin/sh\nif [ "$1" = --version ]; then echo "WhisperNib {version} (abc)"; exit 0; fi\n'
            f'{body}\n').encode()


REPORTS = 'rm "$DATA/pending-update.json"; sleep 30'


def asset(name, size=1, number=1, **extra):
    return {'id': number, 'name': name, 'size': size, 'state': 'uploaded', **extra}


def release(version, *names, tag=None):
    return {'tag_name': tag or f'v{version}', 'html_url': f'https://example.invalid/v{version}',
            'assets': [asset(n, number=i) for i, n in enumerate(names)]}


def linux_release(version):
    return release(version, updater.appimage_asset_name(version), SUMS)


class FakeUpdater(updater.Updater):
    """The real download and verification, reading from a dict instead of the network."""

    def __init__(self, files, installed=OLD):
        super().__init__(None, installed, 'appimage', log=lambda _m: None)
        self.files = files

    def open_asset(self, wanted):
        import io
        response = io.BytesIO(self.files[wanted['name']])
        response.headers = {}
        return response


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.folder = os.path.join(self.root, 'Apps 應用')
        self.data = os.path.join(self.root, 'updates')
        os.makedirs(self.folder)
        os.makedirs(self.data)
        self.image = os.path.join(self.folder, 'WhisperNib.AppImage')
        self.write(self.image, program(OLD))
        os.chmod(self.image, 0o750)
        self.environ = {'PATH': os.environ['PATH'], 'HOME': self.root, 'DATA': self.data}
        self.processes = []
        self.addCleanup(self.end_processes)

    def end_processes(self):
        for process in self.processes:
            if process.poll() is None:
                process.kill()
            process.wait()

    def write(self, path, data):
        with open(path, 'wb') as f:
            f.write(data)

    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def running(self, path=None):
        running = appimage.RunningFile(path or self.image)
        self.addCleanup(running.close)
        return running

    def offer(self, data, digest=None):
        name = updater.appimage_asset_name(NEW)
        digest = digest or hashlib.sha256(data).hexdigest()
        upd = FakeUpdater({name: data, SUMS: f'{digest}  {name}\n'.encode()})
        return upd, updater.Update(NEW, f'v{NEW}', '', asset(name, len(data)), asset(SUMS, number=2))

    def download(self, data=None, running=None, **kw):
        upd, update = self.offer(program(NEW) if data is None else data, kw.pop('digest', None))
        return au.download(upd, update, running or self.running(), self.environ, **kw)

    def names(self):
        return sorted(os.listdir(self.folder))

    def assert_untouched(self):
        self.assertEqual(self.names(), [os.path.basename(self.image)])
        self.assertEqual(self.read(self.image), program(OLD))


class WhichRelease(unittest.TestCase):
    def pick(self, releases, installed=OLD, variant='appimage', channel='stable'):
        got = updater.pick_update(releases, installed, variant, channel)
        return got and (got.version, got.msi['name'], got.sums['name'])

    def test_the_appimage_and_its_own_checksums(self):
        both = release(NEW, 'WhisperNib-0.3.4-app.msi', 'SHA256SUMS.txt',
                       'WhisperNib-0.3.4-x86_64.AppImage', SUMS)
        self.assertEqual(self.pick([both]), (NEW, 'WhisperNib-0.3.4-x86_64.AppImage', SUMS))
        self.assertEqual(self.pick([both], variant='app'),
                         (NEW, 'WhisperNib-0.3.4-app.msi', 'SHA256SUMS.txt'))

    def test_a_release_whose_linux_half_is_missing_or_unfinished_is_skipped(self):
        windows = release('0.3.5', 'WhisperNib-0.3.5-app.msi', 'SHA256SUMS.txt')
        unfinished = release('0.3.6', 'WhisperNib-0.3.6-x86_64.AppImage', 'SHA256SUMS.txt')
        self.assertEqual(self.pick([unfinished, windows, linux_release(NEW)])[0], NEW)
        self.assertIsNone(self.pick([unfinished, windows]))

    def test_the_channels(self):
        candidate = linux_release('0.3.5-rc.1')
        self.assertIsNone(self.pick([candidate]))
        self.assertEqual(self.pick([candidate], channel='beta')[0], '0.3.5-rc.1')

    def test_a_complete_release_without_the_file_is_an_error_that_does_not_speak_of_an_msi(self):
        with self.assertRaises(updater.UpdateError) as caught:
            self.pick([release(NEW, SUMS)])
        self.assertIn('AppImage', str(caught.exception))
        self.assertNotIn('MSI', str(caught.exception))


class Download(Files):
    def test_beside_the_old_file_verified_and_executable(self):
        new = self.download()
        self.assertEqual(os.path.dirname(new), self.folder)
        self.assertTrue(os.path.basename(new).startswith('.'))
        self.assertEqual(self.read(new), program(NEW))
        self.assertEqual(os.stat(new).st_mode & 0o777, 0o750)       # the old file's
        self.assertEqual(self.read(self.image), program(OLD))

    def test_a_wrong_checksum_leaves_nothing(self):
        with self.assertRaisesRegex(updater.UpdateError, 'SHA-256'):
            self.download(digest='0' * 64)
        self.assert_untouched()

    def test_cancel_leaves_nothing(self):
        event = threading.Event()
        with self.assertRaises(updater.Cancelled):
            self.download(cancel=event, progress=lambda done, total: event.set())
        self.assert_untouched()

    def test_a_full_disk(self):
        usage = SimpleNamespace(free=1000)
        with self.assertRaisesRegex(updater.UpdateError, 'GB'):
            self.download(disk_usage=lambda _folder: usage)
        self.assert_untouched()

    def test_a_disk_that_fills_up_while_downloading(self):
        real = open

        def full(path, mode='r', *args, **kwargs):
            f = real(path, mode, *args, **kwargs)
            if 'w' in mode and str(path).endswith('.part'):
                f.write = mock.Mock(side_effect=OSError(errno.ENOSPC, 'No space left on device'))
                return mock.MagicMock(__enter__=lambda _s: f, __exit__=lambda *_a: f.close())
            return f
        with mock.patch('builtins.open', full), self.assertRaisesRegex(updater.UpdateError, 'space'):
            self.download()
        self.assert_untouched()

    def test_a_file_that_does_not_run_here_or_is_another_version(self):
        for data in (b'not a program', program('9.9.9'), b'#!/bin/sh\nexit 1\n'):
            with self.subTest(data=data), self.assertRaises(updater.UpdateError):
                self.download(data)
            self.assert_untouched()

    def test_the_new_file_gets_nothing_of_this_mount(self):
        environ = {'PATH': '/tmp/.mount_A/tools:/usr/bin', 'APPIMAGE': '/a', 'APPDIR': '/tmp/.mount_A'}
        self.assertEqual(appimage.environment_for_a_new_start(environ), {'PATH': '/usr/bin'})
        environ['APPDIR'] = '/tmp/appimage_extracted_12'
        self.assertEqual(appimage.environment_for_a_new_start(environ)['APPIMAGE_EXTRACT_AND_RUN'], '1')


class CannotReplace(Files):
    def test_an_unpacked_copy(self):
        self.assertTrue(au.problem(None))

    def test_a_folder_that_cannot_be_written(self):
        running = self.running()
        self.assertIsNone(au.problem(running))
        with mock.patch.object(au.os, 'access', return_value=False):
            self.assertIn(self.folder, au.problem(running))
        if os.geteuid():
            os.chmod(self.folder, 0o500)
            self.addCleanup(os.chmod, self.folder, 0o700)
            self.assertIn(self.folder, au.problem(running))

    def test_a_renamed_or_moved_file_is_followed(self):
        running = self.running()
        moved = os.path.join(self.root, 'other.AppImage')
        os.rename(self.image, moved)
        self.assertIsNone(au.problem(running))
        self.assertEqual(running.path(), moved)

    def test_a_deleted_file_and_one_replaced_by_another_copy(self):
        running = self.running()
        os.remove(self.image)
        self.assertIn(self.image, au.problem(running))
        self.write(self.image, program('0.3.9'))            # e.g. another copy updated it
        self.assertIn(self.image, au.problem(running))
        with self.assertRaises(updater.UpdateError):
            self.download(running=running)
        self.assertEqual(self.read(self.image), program('0.3.9'))

    def test_through_a_link_the_file_is_replaced_and_the_link_stays(self):
        link = os.path.join(self.root, 'whispernib')
        os.symlink(self.image, link)
        running = self.running(link)
        au.replace(running, self.download(running=running), NEW, OLD, self.data)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(self.read(link), program(NEW))


class Replace(Files):
    def replaced(self):
        running = self.running()
        new = self.download(running=running)
        return au.replace(running, new, NEW, OLD, self.data)

    def test_the_new_file_has_the_old_name_and_the_old_file_is_kept(self):
        self.assertEqual(self.replaced(), self.image)
        self.assertEqual(self.read(self.image), program(NEW))
        self.assertEqual(self.read(self.image + '.previous'), program(OLD))
        self.assertEqual(len(self.names()), 2)

    def test_on_a_disk_without_hard_links(self):
        with mock.patch.object(au.os, 'link', side_effect=OSError(errno.EPERM, 'no links')):
            self.replaced()
        self.assertEqual(self.read(self.image + '.previous'), program(OLD))
        self.assertEqual(os.stat(self.image + '.previous').st_mode & 0o777, 0o750)

    def test_the_name_is_never_missing(self):
        seen = []
        real = os.replace

        def spy(source, target):
            seen.append(os.path.exists(self.image))
            real(source, target)
            seen.append(os.path.exists(self.image))
        with mock.patch.object(au.os, 'replace', side_effect=spy):
            self.replaced()
        self.assertTrue(seen and all(seen), seen)

    def test_a_failed_rename_changes_nothing(self):
        running = self.running()
        new = self.download(running=running)
        real = os.replace

        def refuse(source, target):
            if source == new:
                raise OSError(errno.EPERM, 'Operation not permitted')
            real(source, target)
        with mock.patch.object(au.os, 'replace', side_effect=refuse), \
                self.assertRaisesRegex(updater.UpdateError, 'not permitted'):
            au.replace(running, new, NEW, OLD, self.data)
        self.assert_untouched()
        self.assertEqual(os.listdir(self.data), [])


class Outcome(Files):
    def update(self, version=NEW):
        running = self.running()
        au.replace(running, self.download(running=running), version, OLD, self.data)

    def outcome(self, installed, image=None):
        """What the start tells, and then the end of the update."""
        told = au.outcome(self.data, installed, image or self.image)
        au.finish(self.data, image or self.image)
        return told

    def test_nothing_happened(self):
        self.assertIsNone(self.outcome(OLD))

    def test_the_new_version_reports_and_the_old_file_goes(self):
        self.update()
        ok, message = self.outcome(NEW)
        self.assertTrue(ok)
        self.assertIn(NEW, message)
        self.assertEqual((self.names(), os.listdir(self.data)), (['WhisperNib.AppImage'], []))
        self.assertIsNone(self.outcome(NEW))            # said once

    def test_a_name_with_the_old_version_in_it_is_explained(self):
        renamed = os.path.join(self.folder, 'WhisperNib-0.3.3-x86_64.AppImage')
        os.rename(self.image, renamed)
        self.image = renamed
        self.update()
        self.assertIn('WhisperNib-0.3.3-x86_64.AppImage', self.outcome(NEW)[1])

    def test_put_back(self):
        self.update()
        self.assertTrue(au.put_back(self.image, self.data, 1))
        self.assertEqual(self.read(self.image), program(OLD))
        ok, message = self.outcome(OLD)
        self.assertFalse(ok)
        self.assertIn(NEW, message)
        self.assert_untouched()

    def test_interrupted_before_the_rename(self):
        # power lost between the second name and the rename: three names, the old program starts
        self.download()
        au._write_pending(self.data, {'version': NEW, 'from_version': OLD, 'image': self.image})
        os.link(self.image, self.image + '.previous')
        self.assertFalse(self.outcome(OLD)[0])
        self.assert_untouched()

    def test_another_copy_leaves_the_record_alone(self):
        self.update()
        other = os.path.join(self.root, 'second.AppImage')
        self.write(other, program(OLD))
        self.assertIsNone(self.outcome(OLD, other))
        self.assertEqual(len(self.names()), 2)
        self.assertTrue(self.outcome(NEW)[0])
        # unless the file it is about is gone
        self.update_record_of_a_missing_file(other)

    def update_record_of_a_missing_file(self, other):
        au._write_pending(self.data, {'version': NEW, 'image': self.image + '.gone'})
        self.assertIsNone(self.outcome(OLD, other))
        self.assertEqual(os.listdir(self.data), [])

    def test_an_unreadable_record(self):
        for text in ('', '[]', '{"image": 3}'):
            self.write(updater.pending_path(self.data), text.encode())
            self.assertIsNone(self.outcome(OLD))
            self.assertEqual(os.listdir(self.data), [])


class WaitingForTheReport(Files):
    def test_each_answer(self):
        record, now, process = updater.pending_path(self.data), [100.0], mock.Mock()
        self.write(record, b'{}')
        process.poll.return_value = None
        watch = au.Watch(process, self.data, clock=lambda: now[0])
        self.assertEqual(watch.state(), au.WAITING)
        now[0] += au.REPORT_TIMEOUT_S - 1
        self.assertEqual(watch.state(), au.WAITING)
        now[0] += 1
        self.assertEqual(watch.state(), au.UNKNOWN)
        for status, expected in ((1, au.FAILED), (-11, au.FAILED), (0, au.UNKNOWN), (3, au.UNKNOWN)):
            process.poll.return_value = status
            self.assertEqual(watch.state(), expected, status)
        os.remove(record)           # it reported, whatever became of it since
        self.assertEqual(watch.state(), au.STARTED)


class CommandLine(Files):
    """--update-from-file, which the test with two real AppImages uses, does what the tray does."""

    def install(self, body):
        new, sums, report = (os.path.join(self.root, n) for n in ('new.AppImage', 'sums.txt', 'report.json'))
        self.write(new, program(NEW, body))
        self.write(sums, f'{hashlib.sha256(program(NEW, body)).hexdigest()}  new.AppImage\n'.encode())
        with mock.patch.object(appimage, 'running_file', lambda: self.running()), \
                mock.patch.object(updater, 'updates_dir', lambda: self.data):
            code = au.cli_install_main([updater.CLI_INSTALL_FLAG, new, '--sums', sums, '--version', NEW,
                                        '--report', report], environ=self.environ)
        with open(report, encoding='utf-8') as f:
            return code, json.load(f)

    def test_a_new_version_that_cannot_be_started_is_taken_back(self):
        started, real = [], au.start

        def refuses_the_new_one(image, *args, **kwargs):
            started.append(self.read(image))
            if started[-1] == program(NEW):
                raise OSError(errno.ETXTBSY, 'Text file busy')
            self.processes.append(real(image, *args, **kwargs))
            return self.processes[-1]
        with mock.patch.object(au, 'start', refuses_the_new_one):
            code, report = self.install('exit 0')
        self.assertEqual(code, 1)
        self.assertEqual(started, [program(NEW), program(OLD)])
        self.assertEqual((report['state'], report['put_back']), (au.FAILED, True))
        self.assertEqual(self.read(self.image), program(OLD))


class Controller(Files):
    """The tray's side, with real processes as the new version."""

    def make(self, **kw):
        self.notes, self.events = [], []
        ctl = ui.AppImageUpdateController(
            lambda _title, message: self.notes.append(message), lambda: self.events.append('quit'),
            upd=kw.pop('upd', None), updates_dir=self.data, installed=OLD,
            prepare_exit=lambda: self.events.append('released'),
            exit_now=lambda code: self.events.append(f'exit {code}'),
            running=kw.pop('running', None) or self.running(), environ=self.environ, start_args=['--x'],
            **kw)

        def popen(argv, **options):
            self.events.append([os.path.basename(argv[0]), *argv[1:]])
            process = subprocess.Popen(argv, **options)
            self.processes.append(process)
            return process
        ctl._popen = popen
        menu = QMenu()
        ctl.add_actions(menu, menu)
        self.addCleanup(menu.deleteLater)
        self.addCleanup(ctl.deleteLater)
        return ctl

    def test_the_update_settings_apply_at_once(self):
        # #314: the settings window offers them in the AppImage; no restart is needed
        upd = FakeUpdater({})
        upd.channel = 'stable'
        ctl = self.make(upd=upd, auto_check=False)
        with mock.patch('whisperwriter.updater.Worker'):
            ctl.start()
            self.assertIsNone(ctl.timer)
            ctl.apply_settings(True, 'beta')
            self.assertTrue(ctl.timer.isActive() and ctl._first_check.isActive())
            self.assertEqual(upd.channel, 'beta')
            ctl.apply_settings(False, 'stable')
            self.assertFalse(ctl.timer.isActive() or ctl._first_check.isActive())
            self.assertEqual(upd.channel, 'stable')

    def spin(self, done, seconds=30):
        deadline = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), deadline, (self.events, self.notes))
            APP.processEvents()
            time.sleep(0.01)

    def run_update(self, body, before=lambda ctl: None, **kw):
        upd, update = self.offer(program(NEW, body))
        ctl = self.make(upd=upd, **kw)
        before(ctl)
        ctl.pending = update
        ctl.start_update()
        self.assertEqual(ctl.state, 'asking')
        ctl.confirm()
        self.spin(lambda: any(str(e).startswith('exit') for e in self.events) or self.notes)
        return ctl

    def test_the_settings_apply_live_here_too(self):
        # #209: the AppImage's controller is the same class underneath
        upd, _update = self.offer(program(NEW))
        ctl = self.make(upd=upd)
        ctl.start()
        self.assertTrue(ctl.timer.isActive(), 'control: the checks were on at the start')
        ctl.apply_settings(False, upd.channel)
        self.assertFalse(ctl.timer.isActive() or ctl._first_check.isActive())
        ctl.apply_settings(True, 'beta')
        self.assertTrue(ctl.timer.isActive() and ctl._first_check.isActive())
        self.assertEqual(upd.channel, 'beta')
        ctl.apply_settings(False, 'beta')
        self.assertFalse(ctl.timer.isActive() or ctl._first_check.isActive())

    def test_the_old_program_ends_when_the_new_one_has_reported(self):
        self.run_update(REPORTS)
        self.assertEqual(self.events, ['released', ['WhisperNib.AppImage', '--x'], 'exit 0'])
        self.assertIsNone(self.processes[0].poll())         # it outlives us
        self.assertEqual(os.getsid(self.processes[0].pid), self.processes[0].pid)
        self.assertEqual(self.read(self.image), program(NEW, REPORTS))
        self.assertEqual(self.read(self.image + '.previous'), program(OLD))     # the new one removes it

    def test_a_new_version_that_fails_is_taken_back_and_the_old_one_started(self):
        self.run_update('exit 7')
        self.assertEqual(self.events, ['released', ['WhisperNib.AppImage', '--x'],
                                       ['WhisperNib.AppImage', '--x'], 'exit 0'])
        self.assertEqual(self.read(self.image), program(OLD))
        with open(updater.pending_path(self.data), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['failed'], 7)
        self.assertFalse(au.outcome(self.data, OLD, self.image)[0])

    def test_a_new_version_that_cannot_be_started_is_taken_back_and_the_old_one_started(self):
        """#378: the system refuses to run it, so there is no process whose end could be seen."""
        starts, real = [], au.start

        def refuses_the_first(image, *args, **kwargs):
            starts.append(self.read(image))
            if len(starts) == 1:
                raise OSError(26, 'Text file busy')
            return real(image, *args, **kwargs)
        with mock.patch.object(au, 'start', refuses_the_first):
            self.run_update('exit 0')
        self.assertEqual(starts, [program(NEW, 'exit 0'), program(OLD)])
        self.assertEqual(self.events, ['released', ['WhisperNib.AppImage', '--x'], 'exit 0'])
        self.assertEqual(self.read(self.image), program(OLD))
        self.assertFalse(au.outcome(self.data, OLD, self.image)[0], 'the old one tells the user')

    def fail_and_keep(self, body='exit 7', loses=lambda previous: None):
        """The new version ends at once and the old file cannot be put back (#401); `loses` is done to it
        right before. Returns the message boxes."""
        real = os.replace

        def refuses(source, target):
            if source == self.image + '.previous':
                loses(source)
                raise PermissionError(errno.EACCES, 'Permission denied', source)
            return real(source, target)
        with mock.patch.object(au.os, 'replace', refuses), \
                mock.patch.object(ui.Modal, 'message') as message:
            self.run_update(body)
        self.assertEqual(self.read(self.image), program(NEW, body), 'control: it was not put back')
        self.assertEqual(self.events[-1], 'exit 0')
        return [call.args[2] for call in message.call_args_list]

    def test_an_old_file_that_cannot_be_put_back_is_started_where_it_is(self):
        self.assertEqual(self.fail_and_keep(), [])
        self.assertEqual(self.events, ['released', ['WhisperNib.AppImage', '--x'],
                                       ['WhisperNib.AppImage.previous', '--x'], 'exit 0'])
        previous = self.image + '.previous'
        self.assertEqual(self.read(previous), program(OLD))
        for start in range(2):              # said at each start until the user has done it
            with self.subTest(start=start):
                ok, message = au.outcome(self.data, OLD, previous)
                self.assertFalse(ok)
                for part in (NEW, OLD, previous, 'WhisperNib.AppImage'):
                    self.assertIn(part, message)
                au.finish(self.data, previous)
                self.assertEqual(self.read(previous), program(OLD), 'it does not delete itself')
        os.replace(previous, self.image)    # what the message asks for
        self.assertFalse(au.outcome(self.data, OLD, self.image)[0])
        au.finish(self.data, self.image)
        self.assert_untouched()
        self.assertIsNone(au.outcome(self.data, OLD, self.image))

    def test_an_old_file_that_is_gone_or_cannot_run_is_told_before_the_program_ends(self):
        for what, loses in (('gone', os.remove), ('not executable', lambda path: os.chmod(path, 0o600))):
            with self.subTest(what):
                for name in self.names():
                    os.remove(os.path.join(self.folder, name))
                self.write(self.image, program(OLD))
                os.chmod(self.image, 0o750)
                message, = self.fail_and_keep(loses=loses)
                self.assertIn(NEW, message)
                self.assertIn(self.image, message)
                self.assertEqual(self.image + '.previous' in message, what != 'gone')
                self.assertEqual([e for e in self.events if isinstance(e, list)], [['WhisperNib.AppImage', '--x']])

    def runs_as_previous(self, failed=True):
        """The controller of the old version that runs from its second name; a check would ask `asked`."""
        previous = self.image + '.previous'
        os.replace(self.image, previous)
        self.write(self.image, program(NEW, 'exit 7'))
        if failed:
            au._write_pending(self.data, {'version': NEW, 'from_version': OLD, 'image': self.image, 'failed': 7})
        upd, update = self.offer(program('0.3.5'))
        self.asked = []
        upd.check = lambda: (self.asked.append(1) or update, [])
        ctl = self.make(upd=upd, running=self.running(previous))
        return ctl, previous

    def test_the_automatic_check_offers_nothing_while_the_old_file_has_its_second_name(self):
        ctl, previous = self.runs_as_previous()
        ctl.check(manual=False)
        self.assertEqual((self.asked, self.notes, ctl.checking, ctl.pending, ctl.state),
                         ([], [], False, None, 'idle'))
        os.replace(previous, self.image)        # the user has done it: the open file is followed
        ctl.check(manual=False)
        self.spin(lambda: ctl.pending is not None)
        self.assertEqual(self.asked, [1])

    def test_a_check_by_hand_says_what_the_start_said(self):
        for failed in (True, False):
            with self.subTest(failed=failed):
                ctl, previous = self.runs_as_previous(failed)
                said = au.outcome(self.data, OLD, previous)
                ctl.check(manual=True)
                self.assertEqual((self.asked, ctl.pending, ctl.state), ([], None, 'idle'))
                message, = self.notes
                self.assertEqual(ctl.last_check, ('told', message))     # the page shows it
                self.assertIn(previous, message)
                if failed:
                    self.assertEqual(message, said[1])
                else:
                    self.assertIsNone(said, 'control: nothing is known of a failed update')
                os.replace(previous, self.image)
                updater.drop_pending(self.data)

    def test_one_that_was_put_back_and_does_not_start_is_told_too(self):
        real = au.start

        def only_the_new_one(image, *args, **kwargs):
            if self.read(image) == program(OLD):
                raise OSError(errno.EACCES, 'Permission denied')
            return real(image, *args, **kwargs)
        with mock.patch.object(au, 'start', only_the_new_one), mock.patch.object(ui.Modal, 'message') as message:
            self.run_update('exit 7')
        self.assertIn(self.image, message.call_args.args[2])
        self.assertEqual(self.events[-1], 'exit 0')

    # Every step after the replacement, made to fail (#401): a program runs at the end, or a word was said.

    def test_a_release_that_fails_starts_the_new_version_all_the_same(self):
        """The new file is in its place and this program is half shut down, its tray icon perhaps gone. It
        lets go of the lock, or the new version would find this one and end."""
        def fails():
            self.events.append('released')
            raise RuntimeError('the sound of a recording')
        with mock.patch.object(ui.single_instance, 'release') as release, \
                contextlib.redirect_stdout(io.StringIO()) as log:
            self.run_update(REPORTS, before=lambda ctl: setattr(ctl, 'prepare_exit', fails))
        self.assertEqual(self.events, ['released', ['WhisperNib.AppImage', '--x'], 'exit 0'])
        self.assertIsNone(self.processes[0].poll(), 'the new version runs')
        release.assert_called_once_with()
        self.assertIn('the sound of a recording', log.getvalue())

    def test_a_log_that_cannot_be_written_stops_no_step_after_the_replacement(self):
        for since in ('starting it', 'the new version', 'could not put', 'quitting'):
            for body, starts in ((REPORTS, 1), ('exit 7', 2)):
                with self.subTest(since=since, body=body):
                    self.new_files()
                    with contextlib.redirect_stdout(FullDisk(since)):
                        self.run_update(body)
                    self.assertEqual((len(self.processes), self.events[-1]), (starts, 'exit 0'))
                    self.assertEqual(self.read(self.image), program(NEW, body) if starts == 1 else program(OLD))
                    self.end_processes()

    def test_an_old_version_that_ends_with_an_error_when_it_is_started_again_is_told(self):
        """It ran a moment ago, but nobody else looks whether it comes up again."""
        self.new_files(old='exit 5')
        with mock.patch.object(ui.Modal, 'message') as message:
            self.run_update('exit 7')
        self.assertEqual(len(self.processes), 2, 'control: both were started')
        self.assertIn(self.image, message.call_args.args[2])
        self.assertEqual(self.events[-1], 'exit 0')

    def test_an_old_version_that_comes_up_again_is_left_alone(self):
        self.new_files(old=REPORTS)
        with mock.patch.object(ui.Modal, 'message') as message:
            self.run_update('exit 7')
        message.assert_not_called()
        self.assertIsNone(self.processes[1].poll())

    def test_a_look_for_a_dictation_that_fails_lets_dictations_begin_again(self):
        """Before anything is replaced: the program goes on, and must not refuse every dictation."""
        upd, update = self.offer(program(NEW))
        ctl = self.make(upd=upd)
        ctl.pending, held, new = update, [], self.download()
        ctl.hold_dictations = held.append
        ctl.find_blockers = mock.Mock(side_effect=RuntimeError('no such window'))
        ctl.install(new)
        self.assertEqual((held, self.events, ctl.state), ([True, False], [], 'failed'))
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(self.read(self.image), program(OLD))

    def new_files(self, old='exit 0'):
        for name in self.names():
            os.remove(os.path.join(self.folder, name))
        updater.drop_pending(self.data)
        self.processes.clear()
        self.write(self.image, program(OLD, old))
        os.chmod(self.image, 0o750)

    def test_a_copy_kept_by_hand_is_not_told_of_somebody_elses_update(self):
        """The new version is slow, not broken, and the user starts the old file meanwhile."""
        self.run_update('exit 0')
        self.assertIsNone(au.outcome(self.data, OLD, self.image + '.previous'))

    def test_one_that_found_another_whispernib_running_is_not_a_failure(self):
        self.run_update('exit 0')
        self.assertEqual(self.read(self.image), program(NEW, 'exit 0'))
        self.assertEqual(len(self.processes), 1)

    def test_one_that_neither_reports_nor_ends_is_left_running(self):
        with mock.patch.object(au, 'REPORT_TIMEOUT_S', 0.5):
            self.run_update('sleep 30')
        self.assertIsNone(self.processes[0].poll())
        self.assertEqual(self.events[-1], 'exit 0')
        self.assertEqual(self.read(self.image + '.previous'), program(OLD))

    def test_the_file_was_replaced_meanwhile_nothing_is_released(self):
        upd, update = self.offer(program(NEW))
        ctl = self.make(upd=upd)
        ctl.pending = update
        new = self.download()
        os.remove(self.image)
        ctl.install(new)
        self.assertEqual(self.events, [])
        self.assertIn(self.image, self.notes[0])

    def test_it_says_why_it_cannot_and_links_to_the_page_before_any_download(self):
        upd, update = self.offer(program(NEW))
        update.html_url = 'https://example.invalid/v0.3.4'
        ctl = self.make(upd=upd)
        running, ctl.running = ctl.running, None
        ctl.pending = update
        shown = []
        ctl.show_page = lambda: shown.append(ctl.state)
        ctl.start_update()
        self.assertEqual(shown, ['failed'])                 # on the page (#144), with no question
        self.assertIn('<a href="https://example.invalid/v0.3.4">', ctl.failure)
        ctl.retry()
        self.assertEqual(ctl.state, 'failed')
        ctl.running = running                               # put right: now it asks, it was never
        ctl.retry()                                         # confirmed
        self.assertEqual(ctl.state, 'asking')

    def test_an_update_waits_for_the_user_and_then_replaces_the_file_once(self):
        upd, update = self.offer(program(NEW, REPORTS))
        ctl = self.make(upd=upd)
        ctl.pending = update
        blockers = ['dictation']
        ctl.find_blockers = lambda: list(blockers)
        ctl.start_update()
        ctl.confirm()
        self.spin(lambda: ctl.state == 'waiting')
        self.assertEqual(self.read(self.image), program(OLD))
        self.assertEqual(self.events, [])
        blockers.clear()
        self.spin(lambda: 'exit 0' in self.events)
        self.assertEqual(self.read(self.image), program(NEW, REPORTS))

    def test_a_press_around_the_replacement_cannot_begin_a_dictation_that_is_cut_off(self):
        # #355: here the last look is in install(), before the file is replaced
        upd, update = self.offer(program(NEW))
        ctl = self.make(upd=upd)
        ctl.pending = update
        held = []
        ctl.hold_dictations = held.append
        # begun between the look after the download and the last one
        ctl.find_blockers = lambda: ['dictation'] if held[-1:] == [True] else []
        ctl.start_update()
        ctl.confirm()
        self.spin(lambda: ctl.state == 'waiting' or 'released' in self.events)
        self.assertEqual((ctl.state, self.events, held[:2]), ('waiting', [], [True, False]))
        self.assertEqual(self.read(self.image), program(OLD))
        ctl.cancel()

    def test_giving_up_a_waiting_update_removes_the_new_file(self):
        upd, update = self.offer(program(NEW))
        ctl = self.make(upd=upd)
        ctl.pending = update
        ctl.find_blockers = lambda: ['dictation']
        ctl.start_update()
        ctl.confirm()
        self.spin(lambda: ctl.state == 'waiting')
        self.assertEqual(len(self.names()), 2, 'control: the new file is there')
        ctl.cancel()
        self.assert_untouched()
        self.assertEqual(ctl.state, 'cancelled')

    def test_the_outcome_is_told_at_the_next_start(self):
        shutil.copy2(self.image, self.image + '.previous')
        au._write_pending(self.data, {'version': OLD, 'from_version': '0.3.2', 'image': self.image})
        ctl = self.make()
        ctl.start()
        self.assertIn(OLD, self.notes[0])
        self.assert_untouched()

    def test_the_old_version_can_come_back_until_the_engine_is_loaded(self):
        """The outcome is told with the tray icon, many seconds before the engine is there: a new
        version that dies in between must still be taken back."""
        shutil.copy2(self.image, self.image + '.previous')
        au._write_pending(self.data, {'version': OLD, 'from_version': '0.3.2', 'image': self.image})
        process = mock.Mock(**{'poll.return_value': None})
        watch = au.Watch(process, self.data)                # the old program's
        ctl = self.make()
        self.assertTrue(ctl.announce_outcome())
        self.assertEqual(watch.state(), au.WAITING)
        self.assertTrue(os.path.exists(self.image + '.previous'))
        process.poll.return_value = -9
        self.assertEqual(watch.state(), au.FAILED)
        ctl.start()                                         # the engine is loaded, or failed
        self.assertEqual(watch.state(), au.STARTED)
        self.assert_untouched()
        self.assertEqual(len(self.notes), 1, 'said once')


if __name__ == '__main__':
    unittest.main()
