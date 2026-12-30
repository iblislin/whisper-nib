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
from wait_support import assert_within  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import install_files as files  # noqa: E402
from whispernib import update_ui  # noqa: E402
from whispernib import updater  # noqa: E402
from whispernib.ui import tokens  # noqa: E402
from updater_support import end_controller  # noqa: E402

FOLDER = r'C:\Users\someone\AppData\Local\Programs\WhisperNib'
LIBRARY = FOLDER + r'\_internal\base_library.zip'
TEMP = FOLDER + r'\_internal\TBM2A37.tmp'
NOISE = [
    r'\??\C:\Program Files\Mozilla Firefox\tobedeleted\moz1a2b.tmp', '',
    r'\??\C:\Windows\fonts\OFFSYMXL.TTF', '',
    r'\??\C:\Config.Msi\d7cf42c0.rbf', '',
    r'\??\C:\ProgramData\Microsoft\EdgeUpdate\Log\MicrosoftEdgeUpdate.log',
    r'!\??\C:\ProgramData\Microsoft\EdgeUpdate\Log\MicrosoftEdgeUpdate.log.bak',
    r'\??\C:\Users\someone\AppData\Local\Programs\WhisperNib-other\x.dll', '',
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
        short = r'C:\Users\someone\AppData\Local\Programs\WHISPE~1'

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


TEMP_NAME = 'TBM2A37.tmp'


class Rig:
    """An install folder of real files and a queue over them. The default is what docs/windows-msi.md
    records: 0.2.4's library waits as TBM2A37.tmp, `delete base_library.zip, rename the .tmp to it`
    (no '!'). `queue` is (source, target) pairs of names in _internal, or whole paths; a target
    with a leading '!' replaces an existing file."""
    QUEUE = [('base_library.zip', ''), (TEMP_NAME, 'base_library.zip')]

    def __init__(self, testcase, queue=None, old=(TEMP_NAME,)):
        tmp = tempfile.TemporaryDirectory()
        testcase.addCleanup(tmp.cleanup)
        self.outside = tmp.name
        self.folder = os.path.join(tmp.name, 'WhisperNib')
        self.internal = os.path.join(self.folder, '_internal')
        os.makedirs(self.internal)
        self.good = self.library('base_library.zip', importlib.util.MAGIC_NUMBER, 'now')
        self.old = [self.library(name, OLD_PYTHON, name) for name in old]
        self.strings = list(NOISE)
        for source, target in queue or self.QUEUE:
            flag, target = ('!', target[1:]) if target.startswith('!') else ('', target)
            self.strings += ['\\??\\' + self.path(source), flag + '\\??\\' + self.path(target) if target else '']
        self.reads = 0

    def path(self, name):
        return os.path.join(self.internal, name)      # an absolute `name` stays as it is

    def library(self, name, mark, text):
        with zipfile.ZipFile(self.path(name), 'w') as z:
            z.writestr('encodings/__init__.pyc', mark + text.encode() * 2000)
        return self.bytes(name)

    def bytes(self, name):
        with open(self.path(name), 'rb') as f:
            return f.read()

    def names(self):
        return sorted(os.listdir(self.internal))

    def read(self):
        self.reads += 1
        return files.parse_operations(self.strings)

    def broken(self):
        return files.broken_by_restart(self.read(), self.folder)

    def repair(self):
        return silent(files.repair, self.folder, self.read)

    def restart(self):
        """What Windows does with the queue, strictly: a rename without '!' does not replace an
        existing file. Written apart from install_files, as the judge of it."""
        pairs, self.strings = list(zip(self.strings[::2], self.strings[1::2])), []
        for source, target in pairs:
            source, replace, target = source[4:], target.startswith('!'), target.lstrip('!')[4:]
            if not os.path.exists(source):
                continue
            if not target:
                os.remove(source)
            elif replace or not os.path.exists(target):
                os.replace(source, target)


class RepairBeforeTheRestart(unittest.TestCase):
    """#133: the waiting file gets the installed one's bytes."""

    def test_the_recorded_case_breaks_without_the_repair(self):
        rig = Rig(self)
        self.assertEqual(rig.broken(), [rig.path('base_library.zip')])
        rig.restart()
        self.assertEqual(rig.bytes('base_library.zip'), rig.old[0], 'control: the old library is back')

    def test_the_recorded_case_is_harmless_after_it(self):
        rig = Rig(self)
        self.assertEqual(files.repair_plan(rig.read(), rig.folder),
                         {rig.path(TEMP_NAME): rig.path('base_library.zip')})
        rig.reads = 0
        self.assertTrue(rig.repair())
        self.assertEqual(rig.reads, 2, 'the queue is read again afterwards')
        self.assertEqual(rig.names(), [TEMP_NAME, 'base_library.zip'], 'no copy is left over')
        self.assertEqual(rig.bytes(TEMP_NAME), rig.good)
        self.assertEqual(rig.broken(), [], 'the next start of the program warns of nothing')
        self.assertTrue(rig.repair(), 'a second repair has nothing to do')
        with mock.patch.object(files, 'read_operations', rig.read), self.assertRaises(updater.UpdateError):
            silent(updater.check_nothing_queued, rig.folder)
        rig.restart()
        self.assertEqual((rig.names(), rig.bytes('base_library.zip')), (['base_library.zip'], rig.good))
        with mock.patch.object(files, 'read_operations', rig.read):
            updater.check_nothing_queued(rig.folder)         # an update may run again

    def test_an_installation_after_the_repair_makes_it_stale_and_is_seen(self):
        # why check_nothing_queued keeps refusing: the repaired copy is the old version again
        rig = Rig(self)
        self.assertTrue(rig.repair())
        with mock.patch.object(files.importlib.util, 'MAGIC_NUMBER', b'\x99\x0e\r\n'):
            newer = rig.library('base_library.zip', b'\x99\x0e\r\n', 'a later Python')
            self.assertEqual(rig.broken(), [rig.path('base_library.zip')])
            self.assertTrue(rig.repair(), 'and a manual installation can be repaired again')
        rig.restart()
        self.assertEqual(rig.bytes('base_library.zip'), newer)

    def test_a_newer_version_installed_under_the_running_program_is_repaired_too(self):
        # its library is of another Python than the one that runs now; the same bytes are as good
        rig = Rig(self)
        newer = rig.library('base_library.zip', b'\x99\x0e\r\n', 'a later Python')
        self.assertTrue(rig.repair())
        rig.restart()
        self.assertEqual(rig.bytes('base_library.zip'), newer)

    def test_every_file_that_lands_on_the_library_is_rewritten(self):
        # two updates, both queued; Windows does not replace without '!', so either may win
        two = ['TBM1.tmp', 'TBM2.tmp']
        for queue in ([('base_library.zip', ''), ('TBM1.tmp', 'base_library.zip'),
                       ('base_library.zip', ''), ('TBM2.tmp', 'base_library.zip')],
                      [('base_library.zip', ''), ('TBM1.tmp', 'base_library.zip'),
                       ('TBM2.tmp', 'base_library.zip')],
                      [('base_library.zip', ''), ('TBM1.tmp', '!base_library.zip'),
                       ('TBM2.tmp', '!base_library.zip')]):
            with self.subTest(queue=queue):
                rig = Rig(self, queue, two)
                self.assertTrue(rig.repair())
                self.assertEqual([rig.bytes(name) for name in two], [rig.good] * 2)
                rig.restart()
                self.assertEqual(rig.bytes('base_library.zip'), rig.good)

    def test_a_waiting_file_moved_in_two_steps(self):
        rig = Rig(self, [('TBM1.tmp', 'TBM2.tmp'), ('base_library.zip', ''), ('TBM2.tmp', 'base_library.zip')],
                  ['TBM1.tmp'])
        self.assertTrue(rig.repair())
        rig.restart()
        self.assertEqual(rig.bytes('base_library.zip'), rig.good)

    def test_another_file_of_the_program(self):
        rig = Rig(self, [('python314.dll', ''), ('TBM7.tmp', 'python314.dll')], ['TBM7.tmp'])
        with open(rig.path('python314.dll'), 'wb') as f:
            f.write(b'the installed one')
        self.assertTrue(rig.repair())
        rig.restart()
        self.assertEqual(rig.bytes('python314.dll'), b'the installed one')

    def test_a_waiting_file_that_is_gone_is_put_back(self):
        rig = Rig(self, old=())
        self.assertEqual(rig.broken(), [rig.path('base_library.zip')], 'only the deletion would work')
        self.assertTrue(rig.repair())
        rig.restart()
        self.assertEqual(rig.bytes('base_library.zip'), rig.good)

    def refused(self, rig):
        before = {name: rig.bytes(name) for name in rig.names() if os.path.isfile(rig.path(name))}
        self.assertTrue(rig.broken(), 'control: the restart does break it')
        self.assertEqual(files.repair_plan(rig.read(), rig.folder), {})
        with mock.patch.object(files.tempfile, 'mkstemp', side_effect=AssertionError('wrote')):
            self.assertFalse(rig.repair())
        self.assertEqual({name: rig.bytes(name) for name in before}, before)

    def test_what_cannot_be_repaired_is_left_alone(self):
        for why, queue in (
                ('only a deletion', [('base_library.zip', '')]),
                ('the deletion comes last', [(TEMP_NAME, '!base_library.zip'), ('base_library.zip', '')]),
                ('the waiting file is deleted first', [(TEMP_NAME, ''), *Rig.QUEUE]),
                ('moved out of the folder', [('base_library.zip', '/elsewhere/base_library.zip')]),
                ('one of two files has only a deletion', [*Rig.QUEUE, ('other.dll', '')]),
                ('a source with ..', [('base_library.zip', ''),
                                      (os.path.join('..', '_internal', TEMP_NAME), 'base_library.zip')])):
            with self.subTest(why=why):
                rig = Rig(self, queue)
                with open(rig.path('other.dll'), 'wb') as f:
                    f.write(b'x')
                self.refused(rig)

    def test_a_file_of_the_program_is_never_written(self):
        rig = Rig(self, [('base_library.zip', ''), ('vital.dll', 'base_library.zip')], ['vital.dll'])
        self.refused(rig)

    def test_a_file_outside_the_folder_is_never_written(self):
        rig = Rig(self)
        stranger = os.path.join(rig.outside, 'TBM2A37.tmp')
        rig.library(stranger, OLD_PYTHON, 'elsewhere')
        rig = Rig(self, [('base_library.zip', ''), (stranger, 'base_library.zip')])
        self.refused(rig)

    def test_a_link_is_never_followed(self):
        for what in ('the file', 'a folder on the way'):
            with self.subTest(what=what):
                if what == 'the file':
                    rig = Rig(self, old=())
                    secret = rig.library(os.path.join(rig.outside, 'theirs'), OLD_PYTHON, 'theirs')
                    os.symlink(os.path.join(rig.outside, 'theirs'), rig.path(TEMP_NAME))
                else:
                    rig = Rig(self, [('base_library.zip', ''), (os.path.join('sub', 'theirs.tmp'),
                                                                'base_library.zip')], ())
                    os.mkdir(os.path.join(rig.outside, 'real'))
                    secret = rig.library(os.path.join(rig.outside, 'real', 'theirs.tmp'), OLD_PYTHON, 'theirs')
                    os.symlink(os.path.join(rig.outside, 'real'), rig.path('sub'))
                self.refused(rig)
                found = os.path.join(rig.outside, *(('theirs',) if what == 'the file' else ('real', 'theirs.tmp')))
                self.assertEqual(rig.bytes(found), secret)

    def test_a_windows_reparse_point_counts_as_a_link(self):
        rig, real = Rig(self), os.lstat
        point = files.stat.FILE_ATTRIBUTE_REPARSE_POINT

        def lstat(path):
            info = real(path)
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=point if path == rig.internal else 0)
        with mock.patch.object(files.os, 'lstat', lstat):
            self.assertEqual(files.repair_plan(rig.read(), rig.folder), {})
            point = 0
            self.assertNotEqual(files.repair_plan(rig.read(), rig.folder), {}, 'control')

    def test_a_folder_in_place_of_the_waiting_file(self):
        rig = Rig(self, old=())
        os.mkdir(rig.path(TEMP_NAME))
        self.assertEqual(files.repair_plan(rig.read(), rig.folder), {})

    def test_a_failure_at_any_step_leaves_everything_as_it_was(self):
        def broken_copy(source, out):
            out.write(b'half')
            raise OSError(28, 'No space left on device')
        steps = {
            'no copy can be created': (files.tempfile, 'mkstemp', {'side_effect': PermissionError()}),
            'the disk is full': (files.shutil, 'copyfileobj', {'side_effect': broken_copy}),
            'the copy is not flushed': (files.os, 'fsync', {'side_effect': OSError()}),
            'the copy is wrong': (files.shutil, 'copyfileobj',
                                  {'side_effect': lambda source, out: out.write(b'wrong')}),
            # what Windows answers while another program holds the waiting file open
            'the waiting file is held open': (files.os, 'replace', {'side_effect': PermissionError()}),
        }
        for step, (where, name, failure) in steps.items():
            with self.subTest(step=step):
                rig = Rig(self)
                with mock.patch.object(where, name, **failure) as failed:
                    self.assertFalse(rig.repair())
                failed.assert_called()
                self.assertEqual(rig.names(), [TEMP_NAME, 'base_library.zip'])
                self.assertEqual((rig.bytes(TEMP_NAME), rig.bytes('base_library.zip')), (rig.old[0], rig.good))
                self.assertTrue(rig.repair(), 'and it works once the reason is gone')

    def test_nothing_is_replaced_before_every_copy_is_good(self):
        queue = [('base_library.zip', ''), ('TBM1.tmp', 'base_library.zip'), ('TBM2.tmp', 'base_library.zip')]
        rig = Rig(self, queue, ['TBM1.tmp', 'TBM2.tmp'])
        real, calls = files.shutil.copyfileobj, []

        def second_fails(source, out):
            calls.append(1)
            if len(calls) == 2:
                raise OSError()
            real(source, out)
        with mock.patch.object(files.shutil, 'copyfileobj', second_fails):
            self.assertFalse(rig.repair())
        self.assertEqual([rig.bytes('TBM1.tmp'), rig.bytes('TBM2.tmp')], rig.old)
        self.assertEqual(rig.names(), ['TBM1.tmp', 'TBM2.tmp', 'base_library.zip'])

    def test_success_is_claimed_only_for_what_the_queue_says_afterwards(self):
        rig = Rig(self)
        first, answers = rig.read(), []
        later = files.parse_operations(['\\??\\' + rig.path('base_library.zip'), ''])
        answers[:] = [first, first + later]          # something else was queued meanwhile
        self.assertFalse(silent(files.repair, rig.folder, lambda: answers.pop(0)))
        self.assertFalse(silent(files.repair, rig.folder, lambda: []), 'a queue that cannot be read proves nothing')


class TheLibraryStaysClosed(unittest.TestCase):
    """importlib.metadata is what held base_library.zip for the program's whole life (an audit
    hook in the frozen 0.3.0 showed the one open() that was not closed)."""
    PROBE = '''
import importlib.metadata, os, sys, zipfile
sys.path.insert(0, {src!r})
from whispernib import install_files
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

    def test_a_restart_that_breaks_the_program_is_never_asked_for(self):
        for queue, repairable in ((None, True), ([('base_library.zip', '')], False)):
            rig = Rig(self, queue)
            with self.subTest(repairable=repairable), mock.patch.object(files, 'read_operations', rig.read), \
                    self.assertRaises(updater.RestartBreaks) as cm:
                silent(updater.check_nothing_queued, rig.folder)
            self.assertEqual((cm.exception.files, cm.exception.repairable),
                             ([rig.path('base_library.zip')], repairable))
            self.assertIn('要先修復才能更新', str(cm.exception))       # --update-from-file's report
            self.assertNotIn('請先重新開機', str(cm.exception))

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
    def setUp(self):
        # the warning is a modal whose box scales in and out over 300 ms
        patch = mock.patch.object(tokens, 'DURATION_FAST_MS', 0)
        patch.start()
        self.addCleanup(patch.stop)

    def controller(self, install_dir=FOLDER):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ctl = update_ui.UpdateController(lambda t, m: None, lambda: None, upd=None, installed='0.3.0',
                                         updates_dir=tmp.name, install_dir=install_dir)
        self.addCleanup(end_controller, ctl)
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
                modal = update_ui.RestartWarning('0.3.0')
                self.addCleanup(modal.deleteLater)
                modal.warn(False)
                self.assertEqual(modal.windowTitle(), title)
                self.assertTrue(modal.repair_button.isHidden(), 'nothing is offered that cannot be done')
                self.assertIs(modal.primary_button(), modal.close_button)      # what Enter chooses
                for word in (*words, update_ui.DOWNLOAD_PAGE):
                    self.assertIn(word, modal.text())
                self.assertFalse(modal.isModal(), 'it does not block the program')

    def test_it_is_shown_once_and_only_when_something_breaks(self):
        ctl = self.controller()
        for nothing in (([], False), None):              # None: the check itself failed
            ctl.on_restart_checked(nothing)
            self.assertIsNone(ctl.restart_modal)
        silent(ctl.on_restart_checked, ([LIBRARY], False))
        shown = ctl.restart_modal
        self.assertTrue(shown.isVisible())
        shown.close()
        silent(ctl.on_restart_checked, ([LIBRARY], False))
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

    # #133: 「立即修復」, with real files

    def warned(self, rig):
        """A controller whose check found what `rig` has queued, after the real worker's answer."""
        patch = mock.patch.object(files, 'read_operations', rig.read)
        patch.start()
        self.addCleanup(patch.stop)
        ctl = self.controller(rig.folder)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)
        ctl.check_restart()
        assert_within(self, lambda: ctl.restart_modal is not None, 'the warning')
        return ctl

    def test_a_repair_from_the_button_makes_the_restart_safe_and_says_so(self):
        rig = Rig(self)
        ctl = self.warned(rig)
        modal, threads = ctl.restart_modal, []
        self.assertEqual(modal.repair_button.text(), '立即修復')
        self.assertIn('不需要系統管理員權限', modal.text())
        self.assertNotIn('再安裝一次', modal.text())
        real = files.repair

        def repair(folder):
            threads.append(threading.current_thread())
            return real(folder)
        with mock.patch.object(files, 'repair', repair):
            modal.repair_button.click()
            self.assertTrue(modal.isVisible(), 'it stays open while the repair runs')
            self.assertTrue(modal.repair_button.is_loading())
            modal.repair_button.click()                  # a second click does nothing
            assert_within(self, lambda: not modal.repair_button.is_loading(), 'the repair')
        self.assertEqual(len(threads), 1)
        self.assertIsNot(threads[0], threading.main_thread())
        self.assertEqual(modal.windowTitle(), '已修復，現在可以放心重新開機')
        self.assertEqual(modal.title(), modal.windowTitle())
        self.assertIn('照常啟動', modal.text())
        self.assertFalse(modal.repair_button.isVisible())
        self.assertEqual(rig.bytes(TEMP_NAME), rig.good)
        modal.close_button.click()
        self.assertFalse(modal.isVisible())

    def test_a_failed_repair_keeps_the_advice_to_install_again(self):
        ctl = self.warned(Rig(self))
        modal = ctl.restart_modal
        for failure in ({'return_value': False}, {'side_effect': RuntimeError('x')}):
            with self.subTest(failure=failure), mock.patch.object(files, 'repair', **failure), \
                    contextlib.redirect_stderr(io.StringIO()):
                modal.repair_button.click()
                assert_within(self, lambda: not modal.repair_button.is_loading(), 'the repair')
                text = modal.text()
                for words in ('修復沒有成功', '再安裝一次 <b>0.3.0</b>', update_ui.DOWNLOAD_PAGE):
                    self.assertIn(words, text)
                self.assertEqual(modal.windowTitle(), '下次重新開機後，WhisperNib 會打不開')

    def test_a_dialog_closed_during_the_repair_comes_back_with_the_result(self):
        ctl = self.warned(Rig(self))
        modal = ctl.restart_modal
        go = threading.Event()
        with mock.patch.object(files, 'repair', lambda folder: go.wait(10)):
            modal.repair_button.click()
            modal.close_button.click()
            self.assertFalse(modal.isVisible())
            go.set()
            assert_within(self, modal.isVisible, 'the dialog with the result')
        self.assertEqual(modal.windowTitle(), '已修復，現在可以放心重新開機')

    def test_nothing_is_offered_for_a_mere_deletion(self):
        ctl = self.warned(Rig(self, queue=[('base_library.zip', '')]))
        self.assertTrue(ctl.restart_modal.repair_button.isHidden())
        self.assertIn('再安裝一次', ctl.restart_modal.text())

    # an update refused because something of ours is queued (#133)

    def refuse(self, rig, ctl=None):
        """Confirm an update in `ctl` (made here: no check has run yet) with `rig` queued, through
        the real worker. Returns (controller, the notices, the reason the Updates page shows)."""
        patch = mock.patch.object(files, 'read_operations', rig.read)
        patch.start()
        self.addCleanup(patch.stop)
        ctl = ctl or self.controller(rig.folder)
        notices = []
        ctl.notify = lambda title, text: notices.append(text)
        ctl.notify_click = lambda title, text, on_click: notices.append(text)
        ctl.updater = SimpleNamespace(installed='0.3.0', download=mock.Mock(side_effect=AssertionError('downloaded')))
        ctl.pending = SimpleNamespace(version='0.3.1', size=1, msi={'name': 'a.msi'})
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.start_update()
            ctl.confirm()
            self.assertEqual(ctl.state, 'downloading', 'control: the update did start')
            assert_within(self, lambda: ctl.state == 'failed', 'the refusal')
        return ctl, notices, ctl.failure

    def assertWarnedInstead(self, refused, button):
        ctl, notices, reason = refused
        self.assertEqual(notices, [], 'no notification beside the warning')
        self.assertNotIn(self.RESTART_FIRST, reason, 'the very restart that breaks the program')
        self.assertTrue(ctl.restart_modal.isVisible())
        self.assertEqual(ctl.restart_modal.windowTitle(), '下次重新開機後，WhisperNib 會打不開')
        self.assertEqual(ctl.restart_modal.repair_button.isVisible(), button)
        return ctl

    RESTART_FIRST = '請先重新開機再更新'

    def test_a_harmless_queue_still_asks_for_the_restart(self):
        rig = Rig(self)
        rig.library(TEMP_NAME, importlib.util.MAGIC_NUMBER, 'the same Python')
        ctl, notices, reason = self.refuse(rig)
        self.assertEqual(len(notices), 1)
        self.assertIn(self.RESTART_FIRST, notices[0])
        self.assertIn(self.RESTART_FIRST, reason)
        self.assertIsNone(ctl.restart_modal)

    def test_before_the_first_check_a_refusal_opens_the_warning_and_the_check_adds_nothing(self):
        ctl = self.assertWarnedInstead(self.refuse(Rig(self)), button=True)
        modal = ctl.restart_modal
        modal.close_button.click()
        silent(ctl.on_restart_checked, ([LIBRARY], True))       # the check 20 s after the start
        self.assertIs(ctl.restart_modal, modal)
        self.assertFalse(modal.isVisible(), 'the user has seen it and closed it')

    def test_a_refusal_with_nothing_to_repair_gives_the_advice(self):
        ctl = self.assertWarnedInstead(self.refuse(Rig(self, queue=[('base_library.zip', '')])), button=False)
        self.assertIn('再安裝一次 <b>0.3.0</b>', ctl.restart_modal.text())

    def test_every_refusal_brings_the_one_warning_back(self):
        rig = Rig(self)
        ctl = self.warned(rig)
        modal = ctl.restart_modal
        with mock.patch.object(modal.window(), 'raise_') as front, \
                mock.patch.object(modal.window(), 'activateWindow') as active:
            self.assertWarnedInstead(self.refuse(rig, ctl), button=True)            # it was open
            self.assertEqual((front.call_count, active.call_count), (1, 1))
            for _ in range(2):
                modal.close_button.click()
                self.assertFalse(modal.isVisible())
                self.assertWarnedInstead(self.refuse(rig, ctl), button=True)        # it was closed
        self.assertIs(ctl.restart_modal, modal)

    def test_a_refusal_after_a_failed_repair_offers_it_again(self):
        rig = Rig(self)
        ctl = self.warned(rig)
        modal = ctl.restart_modal
        with mock.patch.object(files, 'repair', return_value=False):
            modal.repair_button.click()
            assert_within(self, modal.repair_button.isHidden, 'the failed repair')
        self.assertWarnedInstead(self.refuse(rig, ctl), button=True)
        self.assertNotIn('修復沒有成功', modal.text())
        self.assertIs(modal.primary_button(), modal.repair_button)

    def test_after_the_repair_a_refusal_asks_for_the_restart_again(self):
        rig = Rig(self)
        ctl = self.assertWarnedInstead(self.refuse(rig), button=True)
        modal = ctl.restart_modal
        with contextlib.redirect_stdout(io.StringIO()):
            modal.repair_button.click()
            assert_within(self, modal.repair_button.isHidden, 'the repair')
        self.assertEqual(modal.windowTitle(), '已修復，現在可以放心重新開機')
        self.assertIn('下一次更新要等 Windows 重新開機之後才能安裝', modal.text())
        modal.close_button.click()
        _ctl, notices, _reason = self.refuse(rig, ctl)
        self.assertIn(self.RESTART_FIRST, notices[0])
        self.assertFalse(modal.isVisible())

    def test_a_refusal_during_the_repair_leaves_it_running(self):
        rig = Rig(self)
        ctl = self.warned(rig)
        modal, go = ctl.restart_modal, threading.Event()
        self.addCleanup(go.set)
        with mock.patch.object(files, 'repair', lambda folder: go.wait(20)):
            modal.repair_button.click()
            self.refuse(rig, ctl)
            modal.warn(False)           # an answer taken in the middle of the repair
            self.assertTrue(modal.repair_button.is_loading())
            self.assertTrue(modal.repair_button.isVisible())
            go.set()
            assert_within(self, modal.repair_button.isHidden, 'the repair')
        self.assertEqual(modal.windowTitle(), '已修復，現在可以放心重新開機')

    def test_a_cancelled_update_still_warns(self):
        ctl = self.controller()
        ctl.notify = mock.Mock()
        ctl.cancel_event = threading.Event()
        ctl.cancel_event.set()
        silent(ctl.on_download_finished, None, updater.RestartBreaks([LIBRARY], True))
        self.assertTrue(ctl.restart_modal.isVisible())
        ctl.notify.assert_not_called()

    def test_the_workers_hold_neither_the_controller_nor_the_dialog(self):
        ctl = self.warned(Rig(self))
        for start, signal in ((ctl.check_restart, '_restartChecked'), (ctl.repair_restart, '_restartRepaired')):
            with mock.patch.object(updater, 'Worker') as worker:
                start()
            work, done = worker.call_args.args
            self.assertEqual((work.args, work.func.__module__), ((ctl.install_dir,), files.__name__))
            self.assertEqual((done.args, done.func), ((signal,), ctl._relay.send))
        self.assertIsNone(ctl._relay.parent())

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
        with mock.patch.object(updater, 'Worker') as worker:
            silent(ctl.start_update)
            silent(ctl.confirm)
        work = worker.call_args.args[0]
        with mock.patch.object(updater, 'check_nothing_queued', lambda f: order.append('queue')), \
                mock.patch.object(updater, 'check_files_free',
                                  lambda f, children_too, on_wait: order.append(('free', children_too))):
            self.assertEqual(work(), '/x/a.msi')
        self.assertEqual(order, ['queue', 'download', 'queue', 'model', ('free', False)])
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
                mock.patch.object(update_ui.Modal, 'message', lambda *a: said.append(a[2])), \
                contextlib.redirect_stdout(io.StringIO()):
            silent(ctl.install, '/x/a.msi')
            ctl._handover.released = True           # what the real one is by then
            assert_within(self, lambda: quits, 'the program to quit')
        self.assertEqual(install.call_args.kwargs['install_dir'], FOLDER)
        self.assertEqual((said, quits),
                         (['更新沒有完成，WhisperNib 即將結束。請再開啟一次。\n\n原因：使用中'], [1]))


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

    @unittest.skipUnless(sys.platform.startswith('linux'), 'reads /proc')
    def test_the_queue_repair_step_runs_and_notices_a_repair_that_does_nothing(self):
        """`ci.py queue-repair-test`, with a fake queue and Windows' refusal to replace an open file."""
        library = os.path.join(tempfile.mkdtemp(), 'base_library.zip')
        self.addCleanup(lambda: (os.remove(library), os.rmdir(os.path.dirname(library))))
        with zipfile.ZipFile(library, 'w') as z:
            z.writestr('encodings/__init__.pyc', importlib.util.MAGIC_NUMBER + b'\0' * 12)
        real = os.replace

        def replace(source, target):
            held = set()
            for fd in os.listdir('/proc/self/fd'):
                with contextlib.suppress(OSError):
                    held.add(os.readlink('/proc/self/fd/' + fd))
            if target in held:
                raise PermissionError(target)
            real(source, target)

        def run():
            queue = []
            with tempfile.TemporaryDirectory() as root, \
                    mock.patch.object(files.os, 'replace', replace), \
                    mock.patch.object(files, 'read_operations', lambda: list(queue)):
                return silent(self.ci.queue_repair_problems, library, root, lambda source, target: queue.append(
                    files.Operation(source, target or '')), os.symlink)
        self.assertEqual(run(), [])
        with mock.patch.object(files, 'repair', lambda folder: True):
            self.assertIn('the waiting file holds the installed library: False, expected True', run())

    def test_the_workflow_runs_the_queue_repair_step_on_the_staged_library(self):
        import yaml
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            steps = yaml.safe_load(f)['jobs']['trials']['steps']
        names = [s.get('name', '') for s in steps]
        i = names.index('Repair a replace queued for the next restart')
        self.assertIn('ci.py queue-repair-test build/stage/_internal/base_library.zip', steps[i]['run'])
        self.assertGreater(i, names.index('Check and unpack the staged package'))
        self.assertNotIn('if', steps[i])

    def test_the_selftest_reports_it_with_a_control(self):
        from whispernib import app_paths
        from whispernib import selftest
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

    def test_ci_refuses_any_held_file_and_an_unseen_control(self):
        silent(self.ci.check_no_file_held, {'files_held': []})
        for bad in ({'files_held': ['a.bin']}, {'files_held': None}, {}):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                silent(self.ci.check_no_file_held, bad)

    def test_both_selftest_checks_ask_for_it(self):
        with open(self.ci.__file__, encoding='utf-8') as f:
            self.assertEqual(f.read().count('    check_no_file_held(rep)\n'), 2)

    def test_the_selftest_uses_both_files_of_the_candidates_while_it_looks(self):
        from whispernib import app_paths
        from whispernib import homophone_candidates as hc
        from whispernib import selftest
        library, open_now, looked = os.path.join('app', '_internal', files.LIBRARY), set(), []

        class Used:
            def __init__(self, name):
                self.name = name
                open_now.add(name)

            def close(self):
                open_now.remove(self.name)

        def run(*answers):
            answers, report = iter(answers), {}

            def held(folder):
                looked.append((folder, sorted(open_now)))
                return next(answers)
            with mock.patch.object(app_paths, 'is_frozen', return_value=True), \
                    mock.patch.object(app_paths, 'bundle_dir', return_value=os.path.dirname(library)), \
                    mock.patch.object(selftest.sys, 'platform', 'win32'), \
                    mock.patch.object(selftest.sys, 'executable', os.path.join('app', 'WhisperNib.exe')), \
                    mock.patch.object(selftest, 'open', mock.mock_open(), create=True), \
                    mock.patch.object(hc, 'open_lexicon', lambda path: Used('dictionary')), \
                    mock.patch.object(hc, 'load_ranker', lambda path: SimpleNamespace(model=Used('model'))), \
                    mock.patch.object(files, 'held_files', held):
                silent(selftest.add_files_held, report)
            self.assertEqual(open_now, set(), 'let go of afterwards')
            return report['files_held']
        self.assertEqual(run([library], []), [])
        self.assertEqual(looked, [('app', ['dictionary', 'model'])] * 2)
        self.assertEqual(run([library], [os.path.join('app', 'b'), os.path.join('app', 'a')]), ['a', 'b'])
        self.assertIsNone(run([]), 'the control was not seen')
        report = {}
        silent(selftest.add_files_held, report)
        self.assertEqual(report, {'files_held': None}, 'from source')

    def test_the_workflow_updates_over_a_program_that_is_not_closed(self):
        import yaml
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            jobs = yaml.safe_load(f)['jobs']
        steps = [s for job in jobs.values() for s in job.get('steps', ()) if 'unclosed-update-test' in s.get('run', '')]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]['if'], "matrix.suite == 'chain'")

    def test_the_spec_names_the_module(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            self.assertIn("'whispernib.install_files'", f.read())


if __name__ == '__main__':
    unittest.main()
