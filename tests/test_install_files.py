# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#130: an MSI that finds base_library.zip open queues its replacement for the next restart of
Windows, later updates do not take that back, and the restart then puts the old file over the new
one. The program keeps the file closed, an update waits for other programs, a queued operation
stops an update and is warned about. The queue below is the real one of the test VM (2026-12-15),
shortened: `delete, then rename TBMxxxx.tmp`, with no '!' on the rename.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py tests/test_install_files.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.metadata
import importlib.util
import io
import runpy
import subprocess
import tempfile
import threading
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import install_files as files  # noqa: E402
from whisperwriter import update_ui  # noqa: E402
from whisperwriter import updater  # noqa: E402

FOLDER = r'C:\Users\A38767\AppData\Local\Programs\WhisperNib'
LIBRARY = FOLDER + r'\_internal\base_library.zip'
TEMP = FOLDER + r'\_internal\TBM2A37.tmp'
NOISE = [
    r'\??\C:\Program Files\Mozilla Firefox\tobedeleted\moz1a2b.tmp', '',
    r'\??\C:\Windows\fonts\OFFSYMXL.TTF', '',
    r'\??\C:\Config.Msi\d7cf42c0.rbf', '',
    r'\??\C:\ProgramData\Microsoft\EdgeUpdate\Log\MicrosoftEdgeUpdate.log',
    r'!\??\C:\ProgramData\Microsoft\EdgeUpdate\Log\MicrosoftEdgeUpdate.log.bak',
    r'\??\C:\Users\A38767\AppData\Local\Programs\WhisperNib-other\x.dll', '',
]
STALE = NOISE + ['\\??\\' + LIBRARY, '', '\\??\\' + TEMP, '\\??\\' + LIBRARY]
OLD_PYTHON = (3531).to_bytes(2, 'little') + b'\r\n'       # 3.12, what 0.2.4 bundled


def silent(fn, *args, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kw)


class FakeWinreg:
    """OpenKey / QueryValueEx over {value name: strings}; records every read and its thread."""
    HKEY_LOCAL_MACHINE = 'HKLM'

    def __init__(self, values=None, denied=False):
        self.values, self.denied, self.reads = values or {}, denied, []

    @contextlib.contextmanager
    def OpenKey(self, root, path):
        self.reads.append((root, path, threading.current_thread()))
        if self.denied:
            raise PermissionError('denied')
        yield 'key'

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], 7


class Disk:
    """The files the fake queue talks about: {path: Python mark of the library, or bytes}."""

    def __init__(self, testcase, content):
        self.content = {files._norm(path): what for path, what in content.items()}
        for patch in (mock.patch.object(files.os.path, 'exists', lambda p: files._norm(p) in self.content),
                      mock.patch.object(files, 'library_python', lambda p: self.content.get(files._norm(p))),
                      mock.patch.object(files.filecmp, 'cmp', lambda a, b, shallow: self.content[
                          files._norm(a)] == self.content[files._norm(b)])):
            patch.start()
            testcase.addCleanup(patch.stop)


class Parsing(unittest.TestCase):
    def test_pairs_prefixes_and_deletions(self):
        ops = files.parse_operations(STALE)
        self.assertEqual(len(ops), 7)
        self.assertEqual(ops[0], (r'C:\Program Files\Mozilla Firefox\tobedeleted\moz1a2b.tmp', ''))
        self.assertTrue(ops[3].target.startswith(r'C:\ProgramData'), 'the ! (replace) is not part of the path')
        self.assertEqual(ops[-2:], [(LIBRARY, ''), (TEMP, LIBRARY)])

    def test_volume_markers_and_odd_lists(self):
        for prefix in ('*1\\??\\', '*2\\??\\', '!*1\\??\\', '\\\\?\\', ''):
            with self.subTest(prefix=prefix):
                self.assertEqual(files.parse_operations([prefix + TEMP, prefix + LIBRARY]), [(TEMP, LIBRARY)])
        self.assertEqual(files.parse_operations([LIBRARY]), [(LIBRARY, '')], 'a cut-off last pair is a deletion')
        self.assertEqual(files.parse_operations(None), [])
        self.assertEqual(files.parse_operations(['', '']), [])

    def test_both_values_are_read_in_order_and_a_missing_one_is_nothing(self):
        reg = FakeWinreg({'PendingFileRenameOperations': ['\\??\\' + TEMP, ''],
                          'PendingFileRenameOperations2': ['\\??\\' + LIBRARY, '']})
        self.assertEqual(files.read_operations(reg), [(TEMP, ''), (LIBRARY, '')])
        self.assertEqual(reg.reads[0][:2], ('HKLM', r'SYSTEM\CurrentControlSet\Control\Session Manager'))
        self.assertEqual(files.read_operations(FakeWinreg()), [])
        self.assertEqual(silent(files.read_operations, FakeWinreg(denied=True)), [])


class Ours(unittest.TestCase):
    def test_only_our_folder_whatever_the_case(self):
        ops = files.parse_operations(STALE)
        self.assertEqual(files.queued_here(ops, FOLDER), [(LIBRARY, ''), (TEMP, LIBRARY)])
        self.assertEqual(files.queued_here(ops, FOLDER.upper() + '\\'), [(LIBRARY, ''), (TEMP, LIBRARY)])
        self.assertEqual(files.queued_here(files.parse_operations(NOISE), FOLDER), [],
                         'WhisperNib-other is another folder')

    def test_short_names_are_spelled_out(self):
        short = r'C:\Users\A38767\AppData\Local\Programs\WHISPE~1'

        def long_name(path, call):
            return path.replace('WHISPE~1', 'WhisperNib') if 'gone' not in path else path
        with mock.patch.object(files, '_other_name', long_name):
            op = files.Operation(short + r'\_internal\base_library.zip', '')
            gone = files.Operation(short + r'\_internal\gone.dll', '')       # only its folder is left
            self.assertEqual(files.queued_here([op, gone], FOLDER), [op, gone])
            self.assertEqual(files.queued_here([files.Operation(LIBRARY, '')], short), [(LIBRARY, '')])


class AfterTheRestart(unittest.TestCase):
    NOW = importlib.util.MAGIC_NUMBER

    def broken(self, content, strings=STALE):
        Disk(self, content)
        return files.broken_by_restart(files.parse_operations(strings), FOLDER)

    def test_the_real_case_an_old_pythons_library_comes_back(self):
        self.assertEqual(self.broken({LIBRARY: self.NOW, TEMP: OLD_PYTHON}), [LIBRARY])

    def test_a_restart_that_only_finishes_an_update_of_the_same_python_is_fine(self):
        self.assertEqual(self.broken({LIBRARY: self.NOW, TEMP: self.NOW}), [])

    def test_a_deletion_with_nothing_to_put_back_breaks(self):
        self.assertEqual(self.broken({LIBRARY: self.NOW}), [LIBRARY], 'the temporary file is gone')
        self.assertEqual(self.broken({LIBRARY: self.NOW}, ['\\??\\' + LIBRARY, '']), [LIBRARY])

    def test_the_last_operation_on_a_file_wins(self):
        newer = FOLDER + r'\_internal\TBM9999.tmp'
        later = STALE + ['\\??\\' + LIBRARY, '', '\\??\\' + newer, '\\??\\' + LIBRARY]
        self.assertEqual(self.broken({LIBRARY: self.NOW, TEMP: OLD_PYTHON, newer: self.NOW}, later), [])

    def test_another_file_counts_by_its_bytes(self):
        dll = FOLDER + r'\_internal\python314.dll'
        replace = ['\\??\\' + TEMP, '!\\??\\' + dll]
        self.assertEqual(self.broken({dll: b'new', TEMP: b'old'}, replace), [dll])
        self.assertEqual(self.broken({dll: b'new', TEMP: b'new'}, replace), [])

    def test_a_file_that_is_not_there_any_more_is_no_loss(self):
        self.assertEqual(self.broken({}, ['\\??\\' + FOLDER + r'\old.dll', '']), [])

    def test_a_file_moved_out_of_the_folder_is_lost(self):
        dll = FOLDER + r'\a.dll'
        self.assertEqual(self.broken({dll: b'x'}, ['\\??\\' + dll, r'\??\C:\elsewhere\a.dll']), [dll])

    def test_the_mark_is_read_from_a_real_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'base_library.zip')
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('encodings/__init__.pyc', OLD_PYTHON + b'\0' * 12)
            self.assertEqual(files.library_python(path), OLD_PYTHON)
            with open(path, 'wb') as f:
                f.write(b'not a zip')
            self.assertIsNone(files.library_python(path))


class TheLibraryStaysClosed(unittest.TestCase):
    """importlib.metadata is what held base_library.zip for the program's whole life (an audit
    hook in the frozen 0.3.0 showed the one open() that was not closed)."""
    PROBE = '''
import importlib.metadata, os, sys, zipfile
sys.path.insert(0, {src!r})
from whisperwriter import install_files
library = os.path.join({tmp!r}, 'base_library.zip')
other = os.path.join({tmp!r}, 'other.zip')
for name in (library, other):
    with zipfile.ZipFile(name, 'w') as z:
        z.writestr('thing-1.0.dist-info/METADATA', 'Name: thing\\nVersion: 1.0\\n')
if {patched}:
    assert install_files._skip_library(install_files._fast_path())
sys.path[:0] = [library, other]
print(importlib.metadata.version('thing'))
list(importlib.metadata.entry_points())
held = set()
for fd in os.listdir('/proc/self/fd'):
    try:
        held.add(os.path.basename(os.readlink('/proc/self/fd/' + fd)))
    except OSError:
        pass
print(library and 'base_library.zip' in held, 'other.zip' in held)
'''

    def probe(self, patched):
        with tempfile.TemporaryDirectory() as tmp:
            code = self.PROBE.format(src=os.path.join(REPO, 'src'), tmp=tmp, patched=patched)
            return subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                                  timeout=60, check=True).stdout.split()

    @unittest.skipUnless(sys.platform.startswith('linux'), 'reads /proc')
    def test_the_metadata_search_leaves_it_closed_and_others_work(self):
        self.assertEqual(self.probe(False), ['1.0', 'True', 'True'], 'control: the standard library holds it')
        self.assertEqual(self.probe(True), ['1.0', 'False', 'True'])

    def test_nothing_is_patched_off_windows_or_from_source(self):
        before = importlib.metadata.FastPath.zip_children
        self.assertFalse(files.leave_library_closed())
        with mock.patch.object(files.sys, 'platform', 'win32'):
            self.assertFalse(files.leave_library_closed(), 'not frozen')
        self.assertIs(importlib.metadata.FastPath.zip_children, before)
        self.assertFalse(files._skip_library(None), 'a Python without the private name')

    HOOK = os.path.join(REPO, 'packaging', 'windows', 'rth_library_closed.py')

    def test_a_run_time_hook_of_the_frozen_build_does_it(self):
        # main.py is too late: PyInstaller's run-time hook for setuptools opens the zip before it
        # (the first 0.3.1-rc.3 build). PyInstaller runs the spec's hooks before its own.
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            self.assertIn("runtime_hooks=[os.path.join(SPECPATH, 'rth_library_closed.py')]", f.read())
        with mock.patch.object(files, 'leave_library_closed') as close:
            runpy.run_path(self.HOOK)
        close.assert_called_once_with()

    def test_a_failure_of_the_hook_does_not_stop_the_start(self):
        with mock.patch.object(files, 'leave_library_closed', side_effect=RuntimeError):
            runpy.run_path(self.HOOK)


class Waiting(unittest.TestCase):
    def wait(self, answers, timeout=15, ignore=()):
        self.now = 0.0
        answers = iter(answers)
        last = [{}]

        def ask(_files):
            last[0] = next(answers, last[0])
            return last[0]

        def sleep(seconds):
            self.now += seconds
        with mock.patch.object(files.sys, 'platform', 'win32'), \
                mock.patch.object(files, 'programs_using', ask):
            return files.wait_until_free(FOLDER, timeout, ignore=ignore, clock=lambda: self.now, sleep=sleep)

    def test_it_waits_for_the_others_and_not_for_itself(self):
        me = {os.getpid(): 'WhisperNib'}
        self.assertEqual(self.wait([{**me, 7: 'whisper-server.exe'}, {**me, 7: 'whisper-server.exe'}, me]), [])
        self.assertEqual(self.now, 0.5)
        self.assertEqual(self.wait([{7: 'whisper-server.exe'}], ignore=[7]), [])
        self.assertEqual(self.now, 0.0)

    def test_it_gives_up_and_names_them(self):
        self.assertEqual(self.wait([{8: 'Backup', 9: 'Backup', 5: 'Editor'}]), ['Backup', 'Editor'])
        self.assertEqual(self.now, 15)

    def test_off_windows_nothing_is_asked(self):
        with mock.patch.object(files.os, 'walk', side_effect=AssertionError('looked')):
            self.assertEqual(files.wait_until_free(FOLDER, 15), [])
        self.assertEqual(files.programs_using(['x']), {})
        self.assertEqual(files.read_operations(), [])


class TheUpdater(unittest.TestCase):
    def test_a_queued_operation_in_our_folder_stops_an_update(self):
        with mock.patch.object(files, 'read_operations', return_value=files.parse_operations(STALE)):
            with self.assertRaises(updater.UpdateError) as cm:
                silent(updater.check_nothing_queued, FOLDER)
        self.assertEqual(str(cm.exception), 'Windows 還有先前安裝的檔案要等重新開機才能處理，請先重新開機再更新')
        with mock.patch.object(files, 'read_operations', return_value=files.parse_operations(NOISE)):
            updater.check_nothing_queued(FOLDER)

    def children(self, *pids):
        self.killed = []
        return [SimpleNamespace(pid=pid, kill=lambda pid=pid: self.killed.append(pid)) for pid in pids]

    def test_our_own_server_counts_only_after_the_release(self):
        seen = []

        def wait(folder, timeout, ignore):
            seen.append(list(ignore))
            return []
        with mock.patch.object(files, 'own_children', return_value=self.children(7)), \
                mock.patch.object(updater.sys, 'platform', 'win32'), \
                mock.patch.object(files, 'wait_until_free', wait):
            updater.check_files_free(FOLDER, children_too=False)
            self.assertEqual((seen, self.killed), ([[7]], []))
            updater.check_files_free(FOLDER)
        self.assertEqual((seen, self.killed), ([[7], []], [7]), 'one that outlived its release is ended')

    def install(self, users):
        order = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(files, 'wait_until_free',
                                  side_effect=lambda *a, **k: order.append('wait') or users), \
                mock.patch.object(updater, 'installer_present', return_value=True):
            silent(updater.install_and_exit, 'a.msi', '0.3.1', '0.3.0', tmp, log_dir=tmp,
                   prepare_exit=lambda: order.append('release'),
                   on_launch_failed=lambda e: order.append(str(e)),
                   popen=lambda *a, **k: order.append('msiexec') or SimpleNamespace(pid=1),
                   exit_=lambda code: order.append('exit'), install_dir=FOLDER)
            return order, os.path.exists(updater.pending_path(tmp))

    def test_msiexec_starts_only_once_the_files_are_free(self):
        self.assertEqual(self.install([]), (['release', 'wait', 'msiexec', 'exit'], True))
        self.assertEqual(self.install(['Backup']), (
            ['release', 'wait', '還有其他程式正在使用 WhisperNib 的檔案：Backup。請先關閉它們，再更新一次'], False))


class TheTray(unittest.TestCase):
    def controller(self, install_dir=FOLDER):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctl = update_ui.UpdateController(lambda t, m: None, lambda: None, upd=None, installed='0.3.0',
                                         updates_dir=tmp.name, install_dir=install_dir)
        self.addCleanup(lambda: ctl.restart_modal and ctl.restart_modal.deleteLater())
        return ctl

    def test_the_warning_says_what_and_how_to_repair_in_both_languages(self):
        for language, title, words in (
                ('zh_TW', '下次重新開機後，WhisperNib 會打不開', ('重新開機之後', '再安裝一次 <b>0.3.0</b>', '沒有用')),
                ('en', 'WhisperNib will not start after the next restart',
                 ('After the restart', 'install version <b>0.3.0</b> again', 'does not help'))):
            with self.subTest(language=language):
                use_language(language)
                self.addCleanup(use_language, 'zh_TW')
                modal = update_ui.restart_warning_modal('0.3.0')
                self.addCleanup(modal.deleteLater)
                self.assertEqual(modal.windowTitle(), title)
                for word in (*words, update_ui.DOWNLOAD_PAGE):
                    self.assertIn(word, modal.text_label.text())
                self.assertFalse(modal.isModal(), 'it does not block the program')

    def test_it_is_shown_once_and_only_when_something_breaks(self):
        ctl = self.controller()
        ctl.on_restart_checked([])
        self.assertIsNone(ctl.restart_modal)
        silent(ctl.on_restart_checked, [LIBRARY])
        shown = ctl.restart_modal
        self.assertTrue(shown.isVisible())
        shown.close()
        silent(ctl.on_restart_checked, [LIBRARY])
        self.assertIs(ctl.restart_modal, shown)
        self.assertFalse(shown.isVisible(), 'once per session')

    def test_the_registry_is_read_on_a_worker_thread(self):
        reg = FakeWinreg({'PendingFileRenameOperations': STALE})
        Disk(self, {LIBRARY: importlib.util.MAGIC_NUMBER, TEMP: OLD_PYTHON})
        ctl, real = self.controller(), files.read_operations
        workers = []

        def worker(fn, done):
            thread = updater.threading.Thread(target=lambda: done(fn(), None))
            workers.append(thread)
            return thread
        with mock.patch.object(files, 'read_operations', lambda: real(reg)), \
                mock.patch.object(updater, 'Worker', worker):
            ctl.check_restart()
            workers[0].join(10)
        self.assertEqual([r[2] for r in reg.reads], workers)
        self.assertIsNone(ctl.restart_modal, 'the answer is delivered by the event loop')
        silent(APP.processEvents)
        self.assertIsNotNone(ctl.restart_modal)

    def start(self, platform, install_dir=FOLDER):
        ctl = self.controller(install_dir)
        with mock.patch.object(update_ui.sys, 'platform', platform), \
                mock.patch.object(update_ui.QTimer, 'singleShot') as later, \
                mock.patch.object(files, 'read_operations', side_effect=AssertionError('read at start-up')):
            ctl.start()
        return [call.args for call in later.call_args_list], ctl

    def test_the_start_only_schedules_it_and_only_on_windows(self):
        calls, ctl = self.start('win32')
        self.assertEqual(calls, [(update_ui.RESTART_CHECK_DELAY_S * 1000, ctl, ctl.check_restart)])
        self.assertEqual(self.start('linux')[0], [])
        self.assertEqual(self.start('win32', install_dir=None)[0], [])

    def test_an_update_asks_before_the_download_and_again_before_the_install(self):
        ctl = self.controller()
        order = []
        ctl.updater = SimpleNamespace(installed='0.3.0',
                                      download=lambda *a, **k: order.append('download') or '/x/a.msi')
        ctl.pending = SimpleNamespace(version='0.3.1', size=1, msi={'name': 'a.msi'})
        ctl.before_install = lambda: order.append('model')
        with mock.patch.object(update_ui, 'confirm_update', return_value=True), \
                mock.patch.object(updater, 'Worker') as worker:
            silent(ctl.start_update)
        self.addCleanup(ctl._close_progress)
        work = worker.call_args.args[0]
        with mock.patch.object(updater, 'check_nothing_queued', lambda f: order.append('queue')), \
                mock.patch.object(updater, 'check_files_free',
                                  lambda f, children_too: order.append(('free', children_too))):
            self.assertEqual(work(), '/x/a.msi')
        self.assertEqual(order, ['queue', 'download', 'model', ('free', False)])
        order.clear()
        with mock.patch.object(files, 'read_operations', return_value=files.parse_operations(STALE)):
            with self.assertRaises(updater.UpdateError):
                silent(work)
        self.assertEqual(order, [], 'nothing is downloaded while a restart is due')

    def test_files_still_in_use_after_the_release_are_said_in_a_dialog(self):
        ctl = self.controller()
        ctl.pending = SimpleNamespace(version='0.3.1')
        said, quits = [], []
        ctl.quit_app = lambda: quits.append(1)
        with mock.patch.object(updater, 'install_and_exit', side_effect=lambda *a, on_launch_failed, **k:
                               on_launch_failed(updater.UpdateError('使用中'))) as install, \
                mock.patch.object(update_ui.Modal, 'message', lambda *a: said.append(a[2])):
            silent(ctl.install, '/x/a.msi')
        self.assertEqual(install.call_args.kwargs['install_dir'], FOLDER)
        self.assertEqual((said, quits), (['更新失敗：使用中。仍使用目前的版本。'], [1]))


class TheWindowsBuild(unittest.TestCase):
    """CI asks the frozen program itself whether it holds the library."""

    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        import ci
        self.ci = ci

    def test_ci_refuses_a_program_that_holds_it_or_cannot_tell(self):
        silent(self.ci.check_library_not_held, {'library_held': False})
        for bad in ({'library_held': True}, {'library_held': None}, {}):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                silent(self.ci.check_library_not_held, bad)

    def test_the_selftest_reports_it_with_a_control(self):
        from whisperwriter import app_paths
        from whisperwriter import selftest
        me = {os.getpid(): 'WhisperNib'}
        for exe, library, expected in ((me, {}, False), (me, me, True), ({}, {}, None)):
            report = {}
            with mock.patch.object(app_paths, 'is_frozen', return_value=True), \
                    mock.patch.object(selftest.sys, 'platform', 'win32'), \
                    mock.patch.object(files, 'programs_using', side_effect=[exe, library]):
                silent(selftest.add_library_held, report)
            self.assertEqual(report, {'library_held': expected})
        report = {}
        silent(selftest.add_library_held, report)
        self.assertEqual(report, {'library_held': None}, 'from source')

    def test_the_spec_names_the_module(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            self.assertIn("'whisperwriter.install_files'", f.read())


if __name__ == '__main__':
    unittest.main()
