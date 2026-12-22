# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The single-instance guard (0.2.1 issue #5; design in docs/single-instance-design.md).

In-process tests pin the lock (Linux flock, Windows named mutex through a fake kernel32) and the
claim loop's decisions with a fake clock. Process tests run tests/single_instance_helper.py,
which uses the real module: raced launch pairs end with exactly one primary every time, a
SIGKILLed holder does not block the next launch, and a hung primary gives NOT_RESPONDING within
a bounded time.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import correction_ipc  # noqa: E402
from whisperwriter import early_notice  # noqa: E402
from whisperwriter import single_instance  # noqa: E402
from whisperwriter.single_instance import (  # noqa: E402
    NOT_RESPONDING, PRIMARY, STILL_STARTING, WAITING, WOKE)
from wait_support import assert_within, sleep_pump, wait_for  # noqa: E402

HELPER = os.path.join(REPO, 'tests', 'single_instance_helper.py')
POSIX = os.name == 'posix'


# --------------------------------------------------------------------------------------------
# where the lock lives
# --------------------------------------------------------------------------------------------

@unittest.skipUnless(POSIX, 'the POSIX path rule')
class InstancePathSpec(unittest.TestCase):
    """The lock and the socket: a function of the uid (and, round 3, the host) alone."""

    def setUp(self):
        # round 5: the derivation is memoized per process; every test here starts clean
        correction_ipc.reset_cache()
        self.addCleanup(correction_ipc.reset_cache)

    def test_the_derivation_runs_once_per_process(self):
        # Round 5 (code review, nit 5): one warning, and lock and socket can never come from
        # two different derivations within one run.
        calls = []
        real = correction_ipc._passwd_home
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(correction_ipc, '_passwd_home',
                                  lambda uid: calls.append(uid) or real(uid)):
            first = correction_ipc.default_posix_paths()
            self.assertEqual(correction_ipc.default_posix_paths(), first)
            self.assertEqual(correction_ipc.ipc_name(), first[0])
            self.assertEqual(single_instance.lock_path(), first[1])
        self.assertEqual(len(calls), 1)

    def test_the_test_seams_bypass_the_cache(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            real = correction_ipc.default_posix_paths()
        env = {'WHISPERWRITER_TEST_PASSWD_HOME': '/seam/a',
               'WHISPERWRITER_TEST_HOST_ID': 'machine-id:a'}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(correction_ipc.default_posix_paths()[1].startswith('/seam/a/'))
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(correction_ipc.default_posix_paths(), real)

    def test_the_fallback_warning_is_printed_once(self):
        lines = []
        with mock.patch('pwd.getpwuid', side_effect=KeyError('uid not found')), \
                mock.patch.dict(os.environ, {'HOME': '/fallback/home'}, clear=True), \
                mock.patch.object(correction_ipc, '_note', lines.append):
            for _ in range(3):
                correction_ipc.ipc_name()
                single_instance.lock_path()
        self.assertEqual(len(lines), 1, lines)

    def test_the_windows_user_is_asked_once_unless_given_its_dlls(self):
        correction_ipc.reset_cache()
        with mock.patch.dict(os.environ, {'USERNAME': 'first'}):
            first = correction_ipc.windows_user()          # no windll here: the variable
        with mock.patch.dict(os.environ, {'USERNAME': 'second'}):
            self.assertEqual(correction_ipc.windows_user(), first)
            # explicit dlls (tests) bypass the cache
            self.assertEqual(correction_ipc.windows_user(FakeSecur32('D\\x'), FakeAdvapi32('x')),
                             'D\\x')

    def passwd_home(self):
        import pwd
        try:
            return pwd.getpwuid(os.getuid()).pw_dir
        except KeyError:
            self.skipTest('this uid has no passwd entry')

    def test_the_production_derivation_ignores_the_whole_environment(self):
        # Round 3, I3: default_posix_paths() itself, with an environment that would move any
        # $HOME / $TMPDIR / $XDG_RUNTIME_DIR-based rule (clear=True also drops the test seams).
        uid, host = os.getuid(), correction_ipc.host_id()
        want = correction_ipc.posix_paths(uid, self.passwd_home(), host)
        hostile = {'HOME': '/elsewhere', 'TMPDIR': '/var/tmp', 'XDG_RUNTIME_DIR': '/tmp',
                   'APPDATA': '/x', 'XDG_CONFIG_HOME': '/y', 'USER': 'nobody'}
        for env in ({}, hostile):
            with mock.patch.dict(os.environ, env, clear=True):
                correction_ipc.reset_cache()      # round 5: derive afresh in THIS environment
                self.assertEqual(correction_ipc.default_posix_paths(), want)
                self.assertEqual(correction_ipc.ipc_name(), want[0])
                self.assertEqual(single_instance.lock_path(), want[1])

    def test_lock_and_socket_sit_together_under_the_passwd_home(self):
        uid, tag = os.getuid(), correction_ipc.host_tag('machine-id:abc')
        sock, lock = correction_ipc.posix_paths(uid, '/home/a', 'machine-id:abc')
        self.assertEqual(sock, f'/home/a/.config/WhisperWriter/whisperwriter-{uid}-{tag}.sock')
        self.assertEqual(lock, f'/home/a/.config/WhisperWriter/whisperwriter-{uid}-{tag}.lock')

    def test_another_uid_has_its_own_lock_and_socket(self):
        mine = correction_ipc.posix_paths(1000, '/home/a', 'h')
        theirs = correction_ipc.posix_paths(1001, '/home/b', 'h')
        self.assertTrue(set(mine).isdisjoint(theirs))
        # even with a shared home directory the uid keeps them apart
        self.assertTrue(set(mine).isdisjoint(correction_ipc.posix_paths(1001, '/home/a', 'h')))

    def test_another_host_sharing_the_home_has_its_own_lock_and_socket(self):
        # Round 3, I2: an NFS home is shared, a Unix socket is not; a lock seen from another
        # host would say "running" about a primary this host can never reach.
        a = correction_ipc.posix_paths(1000, '/home/a', 'alpha')
        b = correction_ipc.posix_paths(1000, '/home/a', 'beta')
        self.assertTrue(set(a).isdisjoint(b))
        self.assertEqual(a, correction_ipc.posix_paths(1000, '/home/a', 'alpha'))

    def test_the_host_tag_is_a_short_fixed_length_hash_never_the_raw_identity(self):
        # Round 4, n2: machine-id is confidential (machine-id(5)); a salted hash names the host.
        tag = correction_ipc.host_tag('machine-id:0123456789abcdef0123456789abcdef')
        self.assertRegex(tag, r'^[0-9a-f]{12}$')
        self.assertNotIn('0123456789ab', tag)
        self.assertEqual(tag, correction_ipc.host_tag('machine-id:0123456789abcdef0123456789abcdef'))
        self.assertNotEqual(tag, correction_ipc.host_tag('machine-id:0123456789abcdef0123456789abcdee'))
        self.assertEqual(len(correction_ipc.host_tag('hostname:' + 'h' * 300)), 12)

    def test_the_host_identity_prefers_machine_id_then_the_dbus_copy_then_the_name(self):
        with tempfile.TemporaryDirectory() as d:
            etc, dbus = os.path.join(d, 'etc-machine-id'), os.path.join(d, 'dbus-machine-id')
            with mock.patch.dict(os.environ, {}, clear=True):
                with open(dbus, 'w') as f:
                    f.write('dbusid\n')
                self.assertEqual(correction_ipc.host_id((etc, dbus)), 'machine-id:dbusid')
                with open(etc, 'w') as f:
                    f.write('etcid\n')
                self.assertEqual(correction_ipc.host_id((etc, dbus)), 'machine-id:etcid')
                with open(etc, 'w') as f:
                    f.write('uninitialized\n')      # systemd's placeholder during first boot
                self.assertEqual(correction_ipc.host_id((etc, dbus)), 'machine-id:dbusid')
                with open(etc, 'w') as f:
                    f.write('\n')
                os.remove(dbus)
                with mock.patch('socket.gethostname', return_value='box'):
                    self.assertEqual(correction_ipc.host_id((etc, dbus)), 'hostname:box')

    def test_the_host_identity_survives_a_rename_where_a_machine_id_exists(self):
        with tempfile.TemporaryDirectory() as d:
            etc = os.path.join(d, 'machine-id')
            with open(etc, 'w') as f:
                f.write('etcid\n')
            with mock.patch.dict(os.environ, {}, clear=True):
                with mock.patch('socket.gethostname', return_value='old-name'):
                    before = correction_ipc.host_id((etc,))
                with mock.patch('socket.gethostname', return_value='new-name'):
                    self.assertEqual(correction_ipc.host_id((etc,)), before)

    def test_the_socket_is_an_absolute_path_so_tmpdir_cannot_move_it(self):
        self.assertTrue(os.path.isabs(correction_ipc.ipc_name(environ={}, platform='linux')))

    def test_a_home_too_long_for_a_unix_socket_falls_back_to_the_users_run_dir(self):
        home = '/h/' + 'x' * 120
        run = '/run/user/1000'
        tag = correction_ipc.host_tag('hh')
        sock, lock = correction_ipc.posix_paths(1000, home, 'hh',
                                                run_dir_ok=lambda d: d == run)
        self.assertEqual(sock, f'{run}/whisperwriter-1000-{tag}.sock')
        self.assertEqual(lock, f'{home}/.config/WhisperWriter/whisperwriter-1000-{tag}.lock')

    def test_no_usable_place_for_the_socket_means_no_socket_never_a_bare_name(self):
        # Round 4, n4: a bare name would land in Qt's (shared) temp dir.
        home = '/h/' + 'x' * 120
        sock, lock = correction_ipc.posix_paths(1000, home, 'hh', run_dir_ok=lambda d: False)
        self.assertIsNone(sock)
        self.assertTrue(lock.startswith(home))          # the lock still guards
        with mock.patch.object(correction_ipc, 'default_posix_paths', return_value=(None, lock)):
            self.assertIsNone(correction_ipc.ipc_name(environ={}, platform='linux'))

    def test_the_longest_socket_path_qt_accepts_is_used_as_the_bound(self):
        # measured with PySide6 6.12.1: 106 bytes listen, 107 "Name error"
        self.assertEqual(correction_ipc.MAX_SOCKET_PATH, 106)
        tag = correction_ipc.host_tag('h')
        tail = f'/.config/WhisperWriter/whisperwriter-7-{tag}.sock'
        home = '/h/' + 'y' * (106 - len('/h/') - len(tail))
        sock, _ = correction_ipc.posix_paths(7, home, 'h', run_dir_ok=lambda d: False)
        self.assertEqual(sock, home + tail)
        self.assertEqual(len(sock.encode()), 106)
        sock, _ = correction_ipc.posix_paths(7, home + 'y', 'h', run_dir_ok=lambda d: False)
        self.assertIsNone(sock)                          # one byte over

    def test_no_passwd_entry_falls_back_and_never_raises(self):
        # Round 3, B2a: a container run with --user $(id -u), or a failed LDAP/SSSD lookup
        lines = []
        with mock.patch('pwd.getpwuid', side_effect=KeyError('getpwuid(): uid not found')), \
                mock.patch.dict(os.environ, {'HOME': '/fallback/home'}, clear=True), \
                mock.patch.object(correction_ipc, '_note', lines.append):
            self.assertEqual(correction_ipc._passwd_home(4242), '/fallback/home')
            sock, lock = correction_ipc.default_posix_paths()
            self.assertTrue(sock.startswith('/fallback/home/.config/WhisperWriter/'))
            self.assertTrue(correction_ipc.ipc_name().startswith('/fallback/home/'))
        self.assertTrue(any('passwd' in line for line in lines), lines)

    def test_no_passwd_entry_and_no_home_turns_the_guard_and_socket_off_never_tmp(self):
        # Round 3 security review: a predictable name in the shared temp dir could be
        # pre-created (or symlinked) by another local user to hold our lock or redirect our
        # writes. With no home at all there is no path: the guard and the socket are off.
        # Round 4: every call that could create or open a file is spied on (the real calls
        # still run), and nothing may touch the temp dir. Not patching gettempdir: the code no
        # longer calls it, so a patched value could not make this test fail.
        import builtins
        shared_tmp = os.path.realpath(tempfile.gettempdir())
        touched = []

        def spy(real):
            def call(path, *args, **kwargs):
                touched.append(os.fspath(path) if isinstance(path, (str, bytes, os.PathLike))
                               else path)
                return real(path, *args, **kwargs)
            return call

        uid, lines = os.getuid(), []
        with mock.patch('pwd.getpwuid', side_effect=KeyError('uid not found')), \
                mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(correction_ipc, '_note', lines.append), \
                mock.patch.object(os, 'open', spy(os.open)), \
                mock.patch.object(os, 'makedirs', spy(os.makedirs)), \
                mock.patch.object(os, 'mkdir', spy(os.mkdir)), \
                mock.patch.object(builtins, 'open', spy(builtins.open)):
            self.assertIsNone(correction_ipc._passwd_home(uid))
            self.assertIsNone(correction_ipc.default_posix_paths())
            self.assertIsNone(correction_ipc.ipc_name())
            with self.assertRaises(OSError):
                single_instance.lock_path()
            outcome = single_instance.claim(timeout_s=1.0, waker=FakeWaker(),
                                            sleep=lambda s: None, log=lines.append)
        self.assertEqual(outcome, PRIMARY)
        self.assertIsNone(single_instance.held())
        self.assertTrue(any('guard is off' in line for line in lines), lines)
        in_tmp = [p for p in touched if isinstance(p, str)
                  and os.path.realpath(p).startswith(shared_tmp + os.sep)]
        self.assertEqual(in_tmp, [])
        # control: the spy does see a file opened in the temp dir
        with tempfile.NamedTemporaryFile(dir=shared_tmp) as probe, \
                mock.patch.object(builtins, 'open', spy(builtins.open)):
            touched.clear()
            open(probe.name).close()
        self.assertEqual(touched, [probe.name])

    def test_the_test_seams_are_distinct_from_the_override(self):
        env = {'WHISPERWRITER_TEST_PASSWD_HOME': '/seam/home',
               'WHISPERWRITER_TEST_HOST_ID': 'seamhost'}
        with mock.patch.dict(os.environ, env, clear=True):
            sock, lock = correction_ipc.default_posix_paths()
        uid, tag = os.getuid(), correction_ipc.host_tag('seamhost')
        self.assertEqual(lock, f'/seam/home/.config/WhisperWriter/whisperwriter-{uid}-{tag}.lock')
        self.assertEqual(os.path.dirname(sock), os.path.dirname(lock))

    def test_every_variable_correction_ipc_reads_is_shown_on_the_diagnostics_page(self):
        # Round 4, n5: a seam left set by accident must be visible where users look.
        from whisperwriter import diagnostics
        for name in (correction_ipc.IPC_NAME_ENV, correction_ipc.TEST_PASSWD_HOME_ENV,
                     correction_ipc.TEST_HOST_ID_ENV):
            self.assertIn(name, diagnostics.ENV_ALLOW)

    def test_the_test_override_is_a_socket_path_with_its_lock_beside_it(self):
        env = {'WHISPERWRITER_IPC_NAME': '/tmp/t/ww'}
        self.assertEqual(correction_ipc.ipc_name(environ=env), '/tmp/t/ww')
        self.assertEqual(single_instance.lock_path(environ=env), '/tmp/t/ww.lock')

    def test_run_dir_is_usable_only_when_ours_and_private(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o700)
            self.assertTrue(correction_ipc.run_dir_usable(d))
            os.chmod(d, 0o755)
            self.assertFalse(correction_ipc.run_dir_usable(d))
        self.assertFalse(correction_ipc.run_dir_usable('/nonexistent/run/user/1'))


class FakeSecur32:
    def __init__(self, value):
        self.value = value

    def GetUserNameExW(self, form, buffer, size):
        if self.value is None:
            return 0
        assert form == correction_ipc.NAME_SAM_COMPATIBLE
        buffer.value = self.value
        return 1


class FakeAdvapi32:
    def __init__(self, value):
        self.value = value

    def GetUserNameW(self, buffer, size):
        if self.value is None:
            return 0
        buffer.value = self.value
        return 1


class WindowsNameSpec(unittest.TestCase):
    def test_the_user_comes_from_the_token_not_the_environment(self):
        with mock.patch.object(correction_ipc, 'windows_user', return_value='alice'):
            name = correction_ipc.ipc_name(environ={'USERNAME': 'mallory'}, platform='win32')
        self.assertEqual(name, 'whisperwriter-alice')
        self.assertEqual(single_instance.mutex_name(name), 'Local\\whisperwriter-alice')

    def test_the_domain_is_part_of_the_user(self):
        # Round 3, m6: a local bob and DOMAIN\bob in one session must not share a name.
        self.assertEqual(correction_ipc.windows_user(FakeSecur32('CORP\\bob'), FakeAdvapi32('bob')),
                         'CORP\\bob')
        with mock.patch.object(correction_ipc, 'windows_user', return_value='CORP\\bob'):
            name = correction_ipc.ipc_name(environ={}, platform='win32')
        self.assertEqual(name, 'whisperwriter-CORP_bob')        # no backslash in a pipe name
        local = correction_ipc.windows_user(FakeSecur32('BOX\\bob'), FakeAdvapi32('bob'))
        self.assertNotEqual(local, 'CORP\\bob')

    def test_a_call_that_succeeds_with_an_empty_name_counts_as_a_failure(self):
        # Round 4, n1: fall through to the next source rather than name the pipe "whisperwriter-".
        self.assertEqual(correction_ipc.windows_user(FakeSecur32(''), FakeAdvapi32('bob')), 'bob')
        with mock.patch.dict(os.environ, {'USERNAME': 'fromenv'}):
            self.assertEqual(correction_ipc.windows_user(FakeSecur32(''), FakeAdvapi32('')),
                             'fromenv')
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(correction_ipc.windows_user(FakeSecur32(''), FakeAdvapi32('')),
                             'user')

    def test_without_the_domain_call_the_plain_user_name_then_the_variable(self):
        self.assertEqual(correction_ipc.windows_user(FakeSecur32(None), FakeAdvapi32('bob')),
                         'bob')
        with mock.patch.dict(os.environ, {'USERNAME': 'fromenv'}):
            self.assertEqual(
                correction_ipc.windows_user(FakeSecur32(None), FakeAdvapi32(None)), 'fromenv')

    def test_the_mutex_name_is_session_local_and_has_no_backslash_after_the_prefix(self):
        self.assertEqual(single_instance.mutex_name('whisperwriter-bob'),
                         'Local\\whisperwriter-bob')
        self.assertEqual(single_instance.mutex_name('a\\b'), 'Local\\a_b')


# --------------------------------------------------------------------------------------------
# the Linux lock
# --------------------------------------------------------------------------------------------

@unittest.skipUnless(POSIX, 'flock is the POSIX lock')
class PosixLockSpec(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, 'sub', 'ww.lock')

    def lock(self):
        lock = single_instance.PosixLock(self.path)
        self.addCleanup(lock.release)
        return lock

    def test_first_takes_it_second_is_refused_until_released(self):
        a, b = self.lock(), self.lock()
        self.assertTrue(a.try_acquire())
        self.assertFalse(b.try_acquire())
        self.assertIsNone(b.fd)                 # the loser holds nothing while it retries
        a.release()
        self.assertTrue(b.try_acquire())

    def test_the_holder_writes_its_pid_and_the_file_is_never_removed(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        with open(self.path, encoding='ascii') as f:
            self.assertEqual(f.read().split(), [str(os.getpid()), 'starting'])
        a.release()
        self.assertTrue(os.path.exists(self.path))

    # The phase line (#137): "<pid>\n<phase>\n", written under the lock by whoever holds it.
    def dead_pid(self):
        p = subprocess.Popen([sys.executable, '-c', 'pass'])
        p.wait(30)
        return p.pid                    # reaped: no process has it now (until the OS reuses it)

    def other(self):
        return single_instance.PosixLock(self.path)     # a second launch's view of the file

    def test_a_holder_is_starting_until_it_says_ready(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertTrue(self.other().is_starting())
        a.mark_ready()
        self.assertFalse(self.other().is_starting())
        with open(self.path, encoding='ascii') as f:
            self.assertEqual(f.read().split(), [str(os.getpid()), 'ready'])

    def test_a_new_holder_replaces_the_phase_of_the_one_before(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        a.release()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, 'w', encoding='ascii') as f:       # a long leftover from a dead holder
            f.write(f'{self.dead_pid()}\nstarting\nand a much longer tail than the new text\n')
        b = self.lock()
        self.assertTrue(b.try_acquire())
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(), f'{os.getpid()}\nstarting\n'.encode('ascii'))

    def test_a_starting_line_of_a_dead_process_is_not_believed(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w', encoding='ascii') as f:
            f.write(f'{self.dead_pid()}\nstarting\n')
        self.assertFalse(self.other().is_starting())
        # control: the same file with a live pid (this process) is believed
        with open(self.path, 'w', encoding='ascii') as f:
            f.write(f'{os.getpid()}\nstarting\n')
        self.assertTrue(self.other().is_starting())

    def test_a_holder_from_before_the_phase_line_is_never_starting(self):
        os.makedirs(os.path.dirname(self.path))
        for text in (f'{os.getpid()}\n', '', 'x', f'{os.getpid()}\nbogus\n', 'abc\nstarting\n',
                     '\x00' * 8):
            with open(self.path, 'w', encoding='ascii') as f:
                f.write(text)
            self.assertFalse(self.other().is_starting(), repr(text))

    def test_a_missing_file_or_folder_is_not_starting(self):
        self.assertFalse(self.other().is_starting())

    def test_a_phase_that_cannot_be_written_still_takes_the_lock_and_says_nothing(self):
        # a full disk: the holder keeps the lock; a second launch sees no phase and waits as
        # it did before #137
        a = self.lock()
        with mock.patch.object(os, 'pwrite', side_effect=OSError(28, 'no space')):
            self.assertTrue(a.try_acquire())
            a.mark_ready()                      # harmless too
        self.assertFalse(self.other().try_acquire())
        self.assertFalse(self.other().is_starting())

    def test_the_waiters_lock_has_no_phase(self):
        waiter = single_instance.PosixLock(self.path, phases=False)
        self.addCleanup(waiter.release)
        self.assertTrue(waiter.try_acquire())
        with open(self.path, encoding='ascii') as f:
            self.assertEqual(f.read().split(), [str(os.getpid())])
        self.assertFalse(single_instance.PosixLock(self.path, phases=False).is_starting())

    def test_the_file_is_private_to_the_user(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertEqual(os.stat(self.path).st_mode & 0o077, 0)

    def test_the_lock_fd_is_not_inherited_by_child_processes(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertFalse(os.get_inheritable(a.fd))

    def test_release_twice_and_acquire_twice_are_harmless(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertTrue(a.try_acquire())
        a.release()
        a.release()

    def test_an_unexpected_error_is_raised_not_reported_as_busy(self):
        with open(os.path.join(self.dir.name, 'file'), 'w'):
            pass
        lock = single_instance.PosixLock(os.path.join(self.dir.name, 'file', 'ww.lock'))
        with self.assertRaises(OSError):
            lock.try_acquire()


# --------------------------------------------------------------------------------------------
# the Windows lock (a fake kernel32, so it runs on Linux)
# --------------------------------------------------------------------------------------------

class FakeKernel32:
    """Named mutexes as a dict of name -> open handle count, like the object manager."""

    def __init__(self):
        self.objects = {}
        self.handles = {}
        self.next = 100
        self.last_error = 0
        self.fail_with = None
        self.fail_only = None               # fail CreateMutexW for this one name only
        self.open_fails_with = None
        self.calls = []

    def CreateMutexW(self, attrs, initial_owner, name):
        self.calls.append(('CreateMutexW', attrs, initial_owner, name))
        if self.fail_with is not None and self.fail_only in (None, name):
            self.last_error = self.fail_with
            return None
        existed = self.objects.get(name, 0) > 0
        self.objects[name] = self.objects.get(name, 0) + 1
        self.next += 1
        self.handles[self.next] = name
        self.last_error = single_instance.ERROR_ALREADY_EXISTS if existed else 0
        return self.next

    def OpenMutexW(self, access, inherit, name):
        """Opens an existing object only; never creates one (the real call's contract)."""
        self.calls.append(('OpenMutexW', access, inherit, name))
        if self.open_fails_with is not None:
            self.last_error = self.open_fails_with
            return None
        if self.objects.get(name, 0) <= 0:
            self.last_error = 2             # ERROR_FILE_NOT_FOUND
            return None
        self.objects[name] += 1
        self.next += 1
        self.handles[self.next] = name
        return self.next

    def CloseHandle(self, handle):
        self.calls.append(('CloseHandle', handle))
        name = self.handles.pop(handle)
        self.objects[name] -= 1
        return 1

    def get_last_error(self):
        return self.last_error

    def kill_process_holding(self, handle):
        """The kernel closes every handle of a dead process."""
        self.CloseHandle(handle)


class WindowsMutexSpec(unittest.TestCase):
    def setUp(self):
        self.k = FakeKernel32()

    def mutex(self):
        return single_instance.WindowsMutex('Local\\ww-test', kernel32=self.k)

    def test_created_not_owned_not_inheritable(self):
        m = self.mutex()
        self.assertTrue(m.try_acquire())
        self.assertEqual(self.k.calls[0], ('CreateMutexW', None, False, 'Local\\ww-test'))

    def test_already_exists_is_busy_and_the_losers_handle_is_closed_at_once(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        self.assertFalse(b.try_acquire())
        self.assertIsNone(b.handle)
        self.assertEqual(self.k.objects['Local\\ww-test'], 1)    # only the holder's handle

    def test_a_retrying_loser_gets_it_once_the_holder_dies(self):
        # Without closing the loser's handle, its own handle would keep the object alive and
        # every retry would see ERROR_ALREADY_EXISTS: the hand-over would deadlock on itself.
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        for _ in range(3):
            self.assertFalse(b.try_acquire())
        self.k.kill_process_holding(a.handle)
        self.assertTrue(b.try_acquire())

    def test_release_closes_the_handle(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        a.release()
        a.release()
        self.assertTrue(b.try_acquire())

    def test_access_denied_means_someone_else_has_it(self):
        self.k.fail_with = single_instance.ERROR_ACCESS_DENIED
        self.assertFalse(self.mutex().try_acquire())

    def test_any_other_failure_is_an_error(self):
        self.k.fail_with = 87     # ERROR_INVALID_PARAMETER
        with self.assertRaises(OSError):
            self.mutex().try_acquire()

    # The starting marker (#137): a second named mutex the holder keeps open until it is ready.
    STARTING = 'Local\\ww-test-starting'

    def test_the_holder_keeps_a_starting_mutex_until_it_says_ready(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        self.assertEqual(self.k.objects[self.STARTING], 1)
        self.assertFalse(b.try_acquire())
        self.assertTrue(b.is_starting())
        self.assertEqual(self.k.objects[self.STARTING], 1)       # the probe's handle is closed
        a.mark_ready()
        self.assertFalse(b.is_starting())
        self.assertEqual(self.k.objects[self.STARTING], 0)
        self.assertEqual(self.k.objects['Local\\ww-test'], 1)    # the lock itself is kept

    def test_the_probe_only_opens_and_never_creates(self):
        b = self.mutex()
        self.assertFalse(b.is_starting())
        self.assertNotIn(self.STARTING, self.k.objects)
        self.assertEqual([c[0] for c in self.k.calls], ['OpenMutexW'])

    def test_a_holder_that_dies_while_starting_takes_the_marker_with_it(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        self.k.kill_process_holding(a.starting_handle)
        self.k.kill_process_holding(a.handle)
        self.assertFalse(b.is_starting())
        self.assertTrue(b.try_acquire())

    def test_release_closes_the_marker_too(self):
        a = self.mutex()
        self.assertTrue(a.try_acquire())
        a.release()
        self.assertEqual(self.k.objects[self.STARTING], 0)
        self.assertEqual(self.k.objects['Local\\ww-test'], 0)

    def test_a_marker_name_that_is_taken_gives_no_marker_but_the_lock(self):
        squatter = single_instance.WindowsMutex(self.STARTING, kernel32=self.k, phases=False)
        self.assertTrue(squatter.try_acquire())
        a = self.mutex()
        self.assertTrue(a.try_acquire())
        self.assertIsNone(a.starting_handle)
        self.assertEqual(self.k.objects[self.STARTING], 1)       # only the squatter's handle
        a.mark_ready()
        self.assertEqual(self.k.objects[self.STARTING], 1)       # not ours to close

    def test_a_marker_that_cannot_be_made_still_gives_the_lock(self):
        self.k.fail_with, self.k.fail_only = 5, self.STARTING
        a = self.mutex()
        self.assertTrue(a.try_acquire())
        self.assertIsNone(a.starting_handle)

    def test_a_probe_that_fails_means_not_starting(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        self.k.open_fails_with = 5      # ERROR_ACCESS_DENIED: a squatter's object, not ours
        self.assertFalse(b.is_starting())

    def test_the_waiters_mutex_makes_no_marker(self):
        w = single_instance.WindowsMutex('Local\\ww-test-waiter', kernel32=self.k, phases=False)
        self.assertTrue(w.try_acquire())
        self.assertEqual(list(self.k.objects), ['Local\\ww-test-waiter'])

    def test_the_probe_asks_for_the_synchronize_right_only(self):
        a, b = self.mutex(), self.mutex()
        a.try_acquire()
        b.is_starting()
        call = [c for c in self.k.calls if c[0] == 'OpenMutexW'][0]
        self.assertEqual(call, ('OpenMutexW', single_instance.SYNCHRONIZE, False, self.STARTING))


class MakeLockSpec(unittest.TestCase):
    def test_windows_gets_the_mutex_others_the_flock(self):
        k = FakeKernel32()
        env = {'WHISPERWRITER_IPC_NAME': 'ww-n'}
        lock = single_instance.make_lock(platform='win32', environ=env, kernel32=k)
        self.assertIsInstance(lock, single_instance.WindowsMutex)
        self.assertEqual(lock.name, 'Local\\ww-n')
        env = {'WHISPERWRITER_IPC_NAME': '/tmp/somewhere/ww-n'}
        lock = single_instance.make_lock(platform='linux', environ=env)
        self.assertIsInstance(lock, single_instance.PosixLock)
        self.assertEqual(lock.path, '/tmp/somewhere/ww-n.lock')

    def test_the_waiters_lock_sits_beside_the_primarys_with_no_phase(self):
        env = {'WHISPERWRITER_IPC_NAME': 'ww-n'}
        lock = single_instance.make_waiter_lock(platform='win32', environ=env)
        self.assertIsInstance(lock, single_instance.NewestWaiter)
        self.assertEqual(lock.name, 'Local\\ww-n-newest-waiter')
        env ={'WHISPERWRITER_IPC_NAME': '/tmp/somewhere/ww-n'}
        lock = single_instance.make_waiter_lock(platform='linux', environ=env)
        self.assertEqual(lock.path, '/tmp/somewhere/ww-n.lock.wait')
        self.assertFalse(lock.phases)


class SharedPages:
    """Named shared memory: every page opened under one name shows the same bytes, and the name is
    gone with the last page closed."""

    def __init__(self):
        self.memory, self.open_count = {}, {}

    def open(self, name):
        pages = self
        memory = self.memory.setdefault(name, bytearray(single_instance.NewestWaiter.SIZE))
        self.open_count[name] = self.open_count.get(name, 0) + 1

        class Page:
            def __getitem__(self, key):
                return bytes(memory[key])

            def __setitem__(self, key, value):
                memory[key] = value

            def close(self):
                pages.open_count[name] -= 1
                if not pages.open_count[name]:
                    del pages.memory[name]
        return Page()


class NewestWaiterSpec(unittest.TestCase):
    def setUp(self):
        self.pages = SharedPages()

    def waiter(self, pid):
        return single_instance.NewestWaiter('Local\\ww-test', pid=pid, open_page=self.pages.open)

    def test_a_newer_one_replaces_every_earlier_one_and_is_not_replaced_itself(self):
        waiters = [self.waiter(pid) for pid in (11, 22, 33)]
        for waiter in waiters:
            self.assertFalse(waiter.replaced())         # before it waits
            self.assertTrue(waiter.try_acquire())
            self.assertFalse(waiter.replaced())
        self.assertEqual([w.replaced() for w in waiters], [True, True, False])

    def test_nothing_is_left_when_the_last_one_has_gone(self):
        first, second = self.waiter(11), self.waiter(22)
        first.try_acquire()
        second.try_acquire()
        first.release()
        self.assertFalse(second.replaced())
        second.release()
        second.release()                                # harmless twice
        self.assertEqual(self.pages.memory, {})


# --------------------------------------------------------------------------------------------
# the claim loop's decisions (fake lock, fake waker, fake clock)
# --------------------------------------------------------------------------------------------

class FakeLock:
    def __init__(self, free_after=None, error=None):
        self.free_after = free_after      # attempts refused before it is free; None: never
        self.error = error
        self.attempts = 0
        self.released = 0

    def try_acquire(self):
        self.attempts += 1
        if self.error:
            raise self.error
        return self.free_after is not None and self.attempts > self.free_after

    def release(self):
        self.released += 1


class StartingLock(FakeLock):
    """A holder whose phase is read from a script: `phases` is a list of is_starting() answers,
    one per look, the last one repeating; `clock_phases` instead gives (until, answer) pairs on
    the fake clock."""

    def __init__(self, phases, free_after=None, clock=None, by_time=None):
        super().__init__(free_after=free_after)
        self.phases = list(phases)
        self.looks = 0
        self.clock = clock
        self.by_time = by_time          # [(time the answer starts to hold, answer)]

    def is_starting(self):
        self.looks += 1
        if self.by_time is not None:
            answer = False
            for since, value in self.by_time:
                if self.clock() >= since:
                    answer = value
            return answer
        return self.phases[min(self.looks, len(self.phases)) - 1]


class FakeWaker:
    def __init__(self, ack_after=None):
        self.ack_after = ack_after        # steps before the primary answers; None: never
        self.steps = 0
        self.closed = False

    def step(self):
        self.steps += 1
        return self.ack_after is not None and self.steps > self.ack_after

    def close(self):
        self.closed = True


class ScriptedSocket:
    """QLocalSocket as Waker.step() uses it. `script` holds one answer per reading: bytes, or
    'gone' for a server that went away. `show_takes` is the number of waits for the disconnection
    that pass before the primary, having answered, closes the connection; None: never."""

    class LocalSocketState:
        ConnectedState = 'connected'

    UnconnectedState = 'unconnected'

    def __init__(self, order, script, show_takes=0, listening=True, passed=lambda ms: None):
        self.order, self.script, self.show_takes = order, script, show_takes
        self.listening, self.passed = listening, passed
        self.now = 'connected'

    def connectToServer(self, name):
        pass

    def waitForConnected(self, ms):
        if self.listening:
            self.order.append('connected')
        return self.listening

    def write(self, data):
        self.order.append(bytes(data))

    def waitForBytesWritten(self, ms):
        return True

    def waitForReadyRead(self, ms):
        return True

    def readAll(self):
        answer = self.script.pop(0)
        if answer == 'gone':
            self.now = self.UnconnectedState
            return b''
        return answer

    def waitForDisconnected(self, ms):
        self.passed(ms)
        if self.show_takes is None:
            return False
        self.show_takes -= 1
        if self.show_takes <= 0:
            self.now = self.UnconnectedState
        return self.now != 'connected'

    def state(self):
        return self.now

    def abort(self):
        pass


class WakerForegroundSpec(unittest.TestCase):
    """Windows lets only the process the user just started take the foreground, and it may pass
    that right on. The right is gone after the next click and after any other process passes one
    on, so it is passed on when it is used (design note §6.4, #137)."""

    def setUp(self):
        self.order = []
        self.now = 0.0

    def waker(self, *sockets, platform='win32'):
        sockets = list(sockets)

        class Socket:
            UnconnectedState = ScriptedSocket.UnconnectedState

            def __new__(cls):
                return sockets.pop(0)

        for patch in (mock.patch('PySide6.QtNetwork.QLocalSocket', Socket),
                      mock.patch.object(sys, 'platform', platform)):
            patch.start()
            self.addCleanup(patch.stop)
        waker = single_instance.Waker('ww', ensure_app=lambda: None, clock=lambda: self.now,
                                      allow_foreground=lambda pid='allow': self.order.append(pid))
        waker.before_show = lambda: self.order.append('notification closed')
        return waker

    def socket(self, script, **more):
        return ScriptedSocket(self.order, script, **more)

    def test_connected_then_notification_closed_then_the_right_then_show(self):
        waker = self.waker(self.socket([b''], listening=False), self.socket([b'ok\n']))
        self.assertFalse(waker.step())
        self.order.clear()                         # nobody to pass it to yet
        self.assertTrue(waker.step())
        self.assertEqual(self.order[:4], ['connected', 'notification closed', 'allow', b'show\n'])

    def test_a_connection_made_anew_gets_the_right_anew(self):
        waker = self.waker(self.socket(['gone']), self.socket([b'ok\n']))
        self.assertFalse(waker.step())
        self.order.clear()
        self.assertTrue(waker.step())
        self.assertEqual(self.order[:4], ['connected', 'notification closed', 'allow', b'show\n'])

    def test_it_is_passed_on_again_while_the_primary_has_not_answered(self):
        waker = self.waker(self.socket([b'', b'', b'ok\n']))
        self.assertFalse(waker.step())
        self.order.clear()
        self.assertFalse(waker.step())
        self.assertEqual(self.order, ['allow'])    # asked once, the right renewed

    def test_it_is_kept_alive_after_the_answer_until_the_window_is_up(self):
        # the primary answers, builds its window for seconds, and then closes the connection
        waker = self.waker(self.socket([b'ok\n'], show_takes=5))
        self.assertTrue(waker.step())
        after_show = self.order[self.order.index(b'show\n') + 1:]
        self.assertEqual(after_show, ['allow'] * 5)

    def test_a_primary_that_never_closes_the_connection_does_not_hold_the_launch_for_ever(self):
        def passed(ms):
            self.now += ms / 1000
        waker = self.waker(self.socket([b'ok\n'], show_takes=None, passed=passed))
        self.assertTrue(waker.step())              # answered: woken, whatever the window does
        self.assertGreaterEqual(self.now, single_instance.SHOWN_LIMIT_S)
        self.assertLess(self.now, single_instance.SHOWN_LIMIT_S + 1)

    def test_elsewhere_nothing_waits_after_the_answer(self):
        waited = []
        waker = self.waker(self.socket([b'ok\n'], show_takes=5, passed=waited.append),
                           platform='linux')
        self.assertTrue(waker.step())
        self.assertEqual(waited, [])

    def test_allow_foreground_does_nothing_off_windows(self):
        with mock.patch.object(sys, 'platform', 'linux'):
            single_instance.allow_foreground()     # must not touch ctypes.windll

    def test_a_connection_the_server_dropped_is_aborted_not_just_forgotten(self):
        # Round 5 (code review, nit 4)
        made = []

        class DroppedSocket:
            UnconnectedState = 'unconnected'

            def __init__(self):
                self.calls = []
                made.append(self)

            def connectToServer(self, name):
                self.calls.append('connect')

            def waitForConnected(self, ms):
                return True

            def write(self, data):
                pass

            def waitForBytesWritten(self, ms):
                return True

            def waitForReadyRead(self, ms):
                return False

            def readAll(self):
                return b''

            def state(self):
                return self.UnconnectedState

            def abort(self):
                self.calls.append('abort')

        waker = single_instance.Waker('ww', ensure_app=lambda: None,
                                      allow_foreground=lambda pid=None: None)
        with mock.patch('PySide6.QtNetwork.QLocalSocket', DroppedSocket):
            self.assertFalse(waker.step())
        self.assertIsNone(waker.sock)
        self.assertEqual(made[0].calls, ['connect', 'abort'])


class EntryClaimSpec(unittest.TestCase):
    """claim_at_entry: the claim main.py runs before its heavy imports (#57)."""

    def test_a_gui_launch_is_guarded(self):
        for argv in ([], ['--debug-trace'], ['config.yaml']):
            self.assertTrue(single_instance.guarded(argv), argv)

    def test_headless_modes_and_replay_guests_are_not(self):
        for argv in (['--selftest'], ['--json', '--selftest'], ['--update-check'],
                     ['--replay', 'a.wav'], ['--replay=a.wav'], ['--replay', 'a', '--replay-exit']):
            self.assertFalse(single_instance.guarded(argv), argv)

    def test_the_guest_flag_is_debug_traces(self):
        from whisperwriter import debug_trace
        self.assertEqual(single_instance.GUEST_FLAG, debug_trace.REPLAY_FLAG)

    def test_an_unguarded_launch_never_claims(self):
        calls = []
        self.assertIsNone(single_instance.claim_at_entry(
            ['--selftest'], claim_fn=lambda: calls.append(1) or WOKE))
        self.assertEqual(calls, [])
        self.assertEqual(single_instance.claim_at_entry([], claim_fn=lambda: WOKE), WOKE)

    def test_a_guarded_launch_keeps_its_right_to_the_foreground_before_it_claims(self):
        # The right a process is started with wears off within 30 to 45 s; passed on to itself
        # it lasts through the whole wait (§6.4). A failure never stops the start.
        order = []
        with mock.patch.object(single_instance, 'allow_foreground', order.append):
            single_instance.claim_at_entry(['--selftest'], claim_fn=lambda: order.append('claim'))
            self.assertEqual(order, [])
            single_instance.claim_at_entry([], claim_fn=lambda: order.append('claim'))
        self.assertEqual(order, [os.getpid(), 'claim'])
        with mock.patch.object(single_instance, 'allow_foreground', side_effect=OSError('no')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(single_instance.claim_at_entry([], claim_fn=lambda: WOKE), WOKE)

    def test_the_waker_makes_the_app_before_it_imports_qt_networking(self):
        # On Windows _ensure_qt_app loads the MSVC runtime before any Qt module (main.py's
        # ctranslate2 import, which now comes after the claim), so step() must call it first.
        import builtins
        order = []
        real_import = builtins.__import__

        def spy(name, *args, **kwargs):
            if name == 'PySide6.QtNetwork':
                order.append('import QtNetwork')
            return real_import(name, *args, **kwargs)

        waker = single_instance.Waker('wwtest-nobody-listens-here',
                                      ensure_app=lambda: order.append('app'),
                                      allow_foreground=lambda pid=None: None)
        with mock.patch.object(builtins, '__import__', spy):
            waker.step()
        waker.close()
        self.assertEqual(order[:2], ['app', 'import QtNetwork'])

    def test_the_msvc_runtime_is_loaded_only_on_windows(self):
        loaded = []

        class Finder:
            def find_spec(self, name, path=None, target=None):
                if name == 'ctranslate2':
                    loaded.append(name)
                    raise ImportError('not in this test')
                return None

        saved = sys.modules.pop('ctranslate2', None)
        self.addCleanup(lambda: saved is not None and sys.modules.__setitem__('ctranslate2', saved))
        with mock.patch.object(sys, 'meta_path', [Finder()] + sys.meta_path):
            with mock.patch.object(sys, 'platform', 'linux'):
                single_instance._load_msvc_runtime_before_qt()
            self.assertEqual(loaded, [])
            with mock.patch.object(sys, 'platform', 'win32'):
                single_instance._load_msvc_runtime_before_qt()     # ImportError is swallowed
            self.assertEqual(loaded, ['ctranslate2'])


class ClaimSpec(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.lines = []
        self.sleeps = []
        self.addCleanup(single_instance.release)

    def claim(self, lock, waker, timeout_s=20.0, **more):
        def sleep(s):
            self.sleeps.append(s)
            self.now += s
        # a waiter lock of our own, so a test never touches the real files
        more.setdefault('waiter_lock', FakeLock(free_after=0))
        # and no real notification from a unit test: the fake clock runs far past its delay
        more.setdefault('notice_factory', lambda now: None)
        return single_instance.claim(timeout_s=timeout_s, lock=lock, waker=waker,
                                     clock=lambda: self.now, sleep=sleep,
                                     log=self.lines.append, **more)

    def test_a_free_lock_makes_this_launch_the_primary_without_touching_the_socket(self):
        lock, waker = FakeLock(free_after=0), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertEqual(waker.steps, 0)
        self.assertIs(single_instance.held(), lock)

    def test_a_running_primary_that_answers_means_woke(self):
        lock, waker = FakeLock(), FakeWaker(ack_after=2)
        self.assertEqual(self.claim(lock, waker), WOKE)
        self.assertTrue(waker.closed)
        self.assertIsNone(single_instance.held())

    def test_a_primary_that_quits_meanwhile_hands_over_the_lock(self):
        # restart / update: the old process is exiting, its socket already closed
        lock, waker = FakeLock(free_after=5), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertTrue(waker.closed)

    def test_nobody_answering_ends_not_responding_at_the_deadline_never_silently(self):
        lock, waker = FakeLock(), FakeWaker()
        self.assertEqual(self.claim(lock, waker, timeout_s=3.0), NOT_RESPONDING)
        self.assertGreaterEqual(self.now, 3.0)
        self.assertLess(self.now, 3.0 + 2 * single_instance.RETRY_INTERVAL_S)
        self.assertTrue(waker.closed)
        self.assertTrue(any('not responding' in line for line in self.lines), self.lines)

    def test_the_lock_is_tried_once_more_at_the_deadline(self):
        lock = FakeLock(free_after=None)
        waker = FakeWaker()
        self.claim(lock, waker, timeout_s=1.0)
        self.assertEqual(lock.attempts, waker.steps + 1)

    def test_a_lock_that_cannot_be_taken_at_all_fails_open(self):
        lock, waker = FakeLock(error=PermissionError(13, 'denied')), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertIsNone(single_instance.held())
        self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    def test_a_lock_that_cannot_even_be_built_fails_open(self):
        # Round 3, B2a: make_lock() runs inside the guarded part of claim(); any exception,
        # not only OSError (pwd raises KeyError), turns the guard off for this run.
        for error in (KeyError('getpwuid(): uid not found: 4242'), RuntimeError('odd')):
            self.lines.clear()
            with mock.patch.object(single_instance, 'make_lock', side_effect=error):
                outcome = single_instance.claim(timeout_s=1.0, waker=FakeWaker(),
                                                clock=lambda: self.now, sleep=lambda s: None,
                                                log=self.lines.append)
            self.assertEqual(outcome, PRIMARY)
            self.assertIsNone(single_instance.held())
            self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    @unittest.skipUnless(POSIX and os.getuid() != 0, 'needs a directory this user cannot write')
    def test_an_unwritable_config_directory_fails_open(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o500)
            try:
                lock = single_instance.PosixLock(os.path.join(d, 'WhisperWriter', 'ww.lock'))
                self.assertEqual(self.claim(lock, FakeWaker()), PRIMARY)
            finally:
                os.chmod(d, 0o700)
        self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    def test_any_exception_from_trying_the_lock_fails_open(self):
        lock, waker = FakeLock(error=RuntimeError('odd')), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    def test_a_held_lock_with_no_wake_channel_is_reported_at_once_never_a_traceback(self):
        # Round 5 (code review, important 1): ipc_name() is None (socket path too long, no
        # private /run/user/<uid>); a second launch must not build a Waker on None.
        lock = FakeLock()
        with mock.patch.object(single_instance, 'instance_name', return_value=None):
            outcome = self.claim(lock, None)
        self.assertEqual(outcome, single_instance.CANNOT_WAKE)
        self.assertEqual(self.now, 0.0)                    # at once: no retry loop
        self.assertTrue(any('cannot be woken' in line for line in self.lines), self.lines)

    @unittest.skipUnless(POSIX, 'the POSIX lock')
    def test_a_long_passwd_home_second_launch_gets_cannot_wake_with_the_real_lock(self):
        with tempfile.TemporaryDirectory() as d:
            home = os.path.join(d, 'x' * 90)
            env = {'WHISPERWRITER_TEST_PASSWD_HOME': home,
                   'WHISPERWRITER_TEST_HOST_ID': 'machine-id:round5'}
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(correction_ipc, 'run_dir_usable', return_value=False):
                correction_ipc.reset_cache()
                self.addCleanup(correction_ipc.reset_cache)
                self.assertIsNone(correction_ipc.ipc_name())
                holder = single_instance.PosixLock(single_instance.lock_path())
                self.assertTrue(holder.try_acquire())          # the "first launch"
                try:
                    outcome = single_instance.claim(timeout_s=1.0, sleep=lambda s: None,
                                                    log=self.lines.append)
                finally:
                    holder.release()
        self.assertEqual(outcome, single_instance.CANNOT_WAKE)

    def test_a_waker_that_cannot_be_built_fails_open(self):
        # Round 5 (code review, important 2)
        with mock.patch.object(single_instance, 'Waker', side_effect=RuntimeError('no Qt')), \
                mock.patch.object(single_instance, 'instance_name', return_value='ww'):
            outcome = self.claim(FakeLock(), None)
        self.assertEqual(outcome, PRIMARY)
        self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    def test_a_waker_step_that_raises_fails_open(self):
        class Broken(FakeWaker):
            def step(self):
                raise RuntimeError('QLocalSocket exploded')
        waker = Broken()
        self.assertEqual(self.claim(FakeLock(), waker), PRIMARY)
        self.assertTrue(waker.closed)
        self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    def test_release_lets_go_of_the_held_lock_once(self):
        lock = FakeLock(free_after=0)
        self.claim(lock, FakeWaker())
        single_instance.release()
        single_instance.release()
        self.assertEqual(lock.released, 1)
        self.assertIsNone(single_instance.held())


class StartingClaimSpec(ClaimSpec):
    """#137: a holder that says it is starting is waited for longer, and by one launch only.
    ClaimSpec's own tests are not run again here (see the loop below the class)."""

    def test_a_starting_holder_is_waited_for_far_past_the_usual_limit_then_still_starting(self):
        lock, waker = StartingLock([True]), FakeWaker()
        outcome = self.claim(lock, waker, timeout_s=20.0, starting_timeout_s=120.0)
        self.assertEqual(outcome, STILL_STARTING)
        self.assertGreaterEqual(self.now, 120.0)
        self.assertLess(self.now, 120.0 + 2 * single_instance.STARTING_RETRY_INTERVAL_S)
        self.assertTrue(any('still starting' in line for line in self.lines), self.lines)
        self.assertFalse(any('not responding' in line for line in self.lines), self.lines)

    def test_a_starting_holder_that_answers_at_last_is_woken_quietly(self):
        lock = StartingLock([True])
        waker = FakeWaker(ack_after=100)              # 50 s at the starting retry
        self.assertEqual(self.claim(lock, waker), WOKE)
        self.assertGreater(self.now, 20.0)            # past the usual limit, still waiting

    def test_the_wait_is_a_poll_of_the_starting_interval_not_the_usual_one(self):
        self.claim(StartingLock([True]), FakeWaker(), starting_timeout_s=3.0)
        self.assertEqual(set(self.sleeps), {single_instance.STARTING_RETRY_INTERVAL_S})
        self.sleeps.clear()
        self.claim(FakeLock(), FakeWaker(), timeout_s=1.0)
        self.assertEqual(set(self.sleeps), {single_instance.RETRY_INTERVAL_S})

    def test_a_holder_that_was_starting_and_then_hangs_is_reported_as_fast_as_before(self):
        # starting until t = 30 s; ready from then on and never answering. The usual limit counts
        # from the moment it said ready: 30 + 20, not 120 and not 20.
        lock = StartingLock([], clock=lambda: self.now, by_time=[(0.0, True), (30.0, False)])
        outcome = self.claim(lock, FakeWaker(), timeout_s=20.0)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertGreaterEqual(self.now, 50.0)
        self.assertLess(self.now, 50.0 + 2 * single_instance.STARTING_RETRY_INTERVAL_S)

    def test_a_holder_that_is_ready_from_the_first_look_keeps_the_usual_limit(self):
        lock = StartingLock([False])
        waker = FakeWaker()
        self.assertEqual(self.claim(lock, waker, timeout_s=3.0), NOT_RESPONDING)
        self.assertLess(self.now, 3.0 + 2 * single_instance.RETRY_INTERVAL_S)

    def test_a_holder_that_dies_while_starting_hands_the_lock_over(self):
        lock = StartingLock([True], free_after=40)    # gone after about 20 s of waiting
        self.assertEqual(self.claim(lock, FakeWaker()), PRIMARY)
        self.assertGreater(self.now, 10.0)
        self.assertIs(single_instance.held(), lock)

    def test_only_one_launch_waits_a_further_one_leaves_at_once_with_nothing_asked(self):
        waiter = FakeLock()                           # taken by someone else
        waker = FakeWaker()
        outcome = self.claim(StartingLock([True]), waker, waiter_lock=waiter)
        self.assertEqual(outcome, WAITING)
        self.assertEqual(self.now, 0.0)
        self.assertEqual(waker.steps, 0)
        self.assertEqual(waiter.released, 0)          # it never held it

    def test_a_waiting_launch_holds_the_waiter_lock_and_lets_go_whatever_the_outcome(self):
        for lock, waker, expected in (
                (StartingLock([True]), FakeWaker(ack_after=2), WOKE),
                (StartingLock([True]), FakeWaker(), STILL_STARTING),
                (StartingLock([True], free_after=3), FakeWaker(), PRIMARY)):
            waiter = FakeLock(free_after=0)
            self.now = 0.0
            self.assertEqual(self.claim(lock, waker, starting_timeout_s=10.0,
                                        waiter_lock=waiter), expected)
            self.assertEqual((waiter.attempts, waiter.released), (1, 1), expected)

    def test_a_holder_that_is_not_starting_never_touches_the_waiter_lock(self):
        waiter = FakeLock(free_after=0)
        self.claim(StartingLock([False]), FakeWaker(), timeout_s=1.0, waiter_lock=waiter)
        self.assertEqual(waiter.attempts, 0)

    def test_a_waiter_lock_that_cannot_be_taken_does_not_stop_the_wait(self):
        waiter = FakeLock(error=PermissionError(13, 'denied'))
        outcome = self.claim(StartingLock([True]), FakeWaker(ack_after=4), waiter_lock=waiter)
        self.assertEqual(outcome, WOKE)
        self.assertTrue(any('waiter lock' in line for line in self.lines), self.lines)

    def test_a_phase_that_cannot_be_read_counts_as_ready(self):
        class Broken(StartingLock):
            def is_starting(self):
                raise OSError('unreadable')
        self.assertEqual(self.claim(Broken([]), FakeWaker(), timeout_s=2.0), NOT_RESPONDING)

    def test_a_holder_that_flaps_back_to_starting_does_not_lose_its_own_waiter_lock(self):
        # ready, then another holder starts (the lock changed hands): the waiter lock this
        # launch holds is kept, not asked for a second time (it would find itself busy)
        lock = StartingLock([], clock=lambda: self.now,
                            by_time=[(0.0, True), (2.0, False), (4.0, True)])
        waiter = FakeLock(free_after=0)
        outcome = self.claim(lock, FakeWaker(), timeout_s=5.0, starting_timeout_s=8.0,
                             waiter_lock=waiter)
        self.assertEqual(outcome, STILL_STARTING)
        self.assertEqual(waiter.attempts, 1)

    def test_a_launch_with_no_socket_reports_at_once_and_never_waits(self):
        waiter = FakeLock(free_after=0)
        with mock.patch.object(single_instance, 'instance_name', return_value=None):
            outcome = self.claim(StartingLock([True]), None, waiter_lock=waiter)
        self.assertEqual(outcome, single_instance.CANNOT_WAKE)
        self.assertEqual(waiter.attempts, 0)

    def test_the_limits_are_what_the_measurement_justifies(self):
        # 72 s measured from claim to window (issue #137); the starting limit leaves room above it
        self.assertGreater(single_instance.STARTING_TIMEOUT_S, 72.0)
        self.assertEqual(single_instance.WAKE_TIMEOUT_S, 20.0)       # unchanged for a hang

    def test_mark_ready_tells_the_held_lock_and_is_harmless_without_one(self):
        single_instance.mark_ready()                  # nothing held
        lock = FakeLock(free_after=0)
        lock.ready = 0
        lock.mark_ready = lambda: setattr(lock, 'ready', lock.ready + 1)
        self.claim(lock, FakeWaker())
        single_instance.mark_ready()
        self.assertEqual(lock.ready, 1)
        lock.mark_ready = mock.Mock(side_effect=OSError('x'))
        with mock.patch('builtins.print') as printed:
            single_instance.mark_ready()              # never raises, says so
        self.assertIn('cannot mark', printed.call_args[0][0])


class NoticeBackend:
    """Records what the notice does, with the fake clock's time at each call."""

    def __init__(self, clock, show_error=None):
        self.clock = clock
        self.show_error = show_error
        self.shown_at, self.closed_at = [], []

    def show(self, title, text):
        self.shown_at.append(self.clock())
        if self.show_error:
            raise self.show_error

    def poll(self, now):
        pass

    def close(self):
        self.closed_at.append(self.clock())


class NoticeClaimSpec(ClaimSpec):
    """#138: the one waiting launch shows one notification after a short delay, and takes it
    away whichever way the wait ends. (ClaimSpec's own tests are not run again here.)"""

    def setUp(self):
        super().setUp()
        self.backend = NoticeBackend(lambda: self.now)
        self.factory_calls = []

    def factory(self, now):
        self.factory_calls.append(now)
        return single_instance_notice(self.backend, now)

    def run_claim(self, lock, waker, **more):
        return self.claim(lock, waker, notice_factory=self.factory, **more)

    def test_it_appears_once_after_the_delay_and_not_before(self):
        outcome = self.run_claim(StartingLock([True]), FakeWaker(ack_after=20))     # 10 s
        self.assertEqual(outcome, WOKE)
        self.assertEqual(len(self.backend.shown_at), 1)
        shown = self.backend.shown_at[0]
        self.assertGreaterEqual(shown, early_notice.NOTICE_DELAY_S)
        # the loop ticks every STARTING_RETRY_INTERVAL_S: at most one tick late
        self.assertLessEqual(shown, early_notice.NOTICE_DELAY_S
                             + single_instance.STARTING_RETRY_INTERVAL_S)

    def test_a_copy_that_is_ready_at_once_shows_nothing(self):
        lock = StartingLock([], clock=lambda: self.now, by_time=[(0.0, True), (1.0, False)])
        self.assertEqual(self.run_claim(lock, FakeWaker(ack_after=3)), WOKE)
        self.assertEqual((self.backend.shown_at, self.backend.closed_at), ([], []))
        self.assertEqual(len(self.factory_calls), 1)      # it was made, and quietly dropped

    def test_it_is_taken_away_when_the_holder_says_ready_and_never_shown_again(self):
        lock = StartingLock([], clock=lambda: self.now,
                            by_time=[(0.0, True), (3.0, False), (6.0, True)])
        outcome = self.run_claim(lock, FakeWaker(), timeout_s=5.0, starting_timeout_s=9.0)
        self.assertEqual(outcome, STILL_STARTING)
        self.assertEqual(len(self.backend.shown_at), 1)   # once, not again when it flaps back
        self.assertEqual(len(self.backend.closed_at), 1)
        self.assertGreaterEqual(self.backend.closed_at[0], 3.0)
        self.assertLess(self.backend.closed_at[0], 4.0)

    def test_it_is_taken_away_at_every_way_out(self):
        class Raising(FakeWaker):
            def step(self):
                self.steps += 1
                if self.steps > 6:              # after the notice is up (1.5 s = 3 ticks)
                    raise RuntimeError('QLocalSocket exploded')
                return False
        cases = (('woke', StartingLock([True]), FakeWaker(ack_after=10), WOKE),
                 ('still starting', StartingLock([True]), FakeWaker(), STILL_STARTING),
                 ('primary', StartingLock([True], free_after=14), FakeWaker(), PRIMARY),
                 ('fail-open on an exception', StartingLock([True]), Raising(), PRIMARY))
        for name, lock, waker, expected in cases:
            self.now = 0.0
            self.backend = NoticeBackend(lambda: self.now)
            self.assertEqual(self.run_claim(lock, waker, starting_timeout_s=10.0), expected, name)
            self.assertEqual((len(self.backend.shown_at), len(self.backend.closed_at)),
                             (1, 1), name)

    def test_it_is_gone_before_the_still_starting_dialog_can_be_shown(self):
        events = []
        self.backend.close = lambda: events.append('closed')
        outcome = self.run_claim(StartingLock([True]), FakeWaker(), starting_timeout_s=5.0)
        events.append(outcome)
        self.assertEqual(events, ['closed', STILL_STARTING])

    def test_windows_a_newer_launch_takes_the_waiting_over_with_its_notification(self):
        # The right to the foreground is with the launch of the last click (§6.4): the earlier
        # one leaves, quietly and before it asks anything more, and takes its notification along.
        pages = SharedPages()
        earlier, newer = (single_instance.NewestWaiter('n', pid=pid, open_page=pages.open)
                          for pid in (11, 22))

        class Waker(FakeWaker):
            def step(waker):
                if waker.steps == 9:                    # 4.5 s: the user clicks again
                    newer.try_acquire()
                return super().step()
        waker = Waker()
        self.assertEqual(self.run_claim(StartingLock([True]), waker, waiter_lock=earlier), WAITING)
        self.assertEqual((self.now, waker.steps), (5.0, 10))
        self.assertEqual((len(self.backend.shown_at), self.backend.closed_at), (1, [5.0]))
        self.assertFalse(newer.replaced())

    def claim_connected_at_the_tenth_try(self, platform):
        """The outcome with a starting holder that accepts the connection at 4.5 s and answers at
        14.5 s; the waker tells at the connection, as Waker.step() does."""
        class Connecting(FakeWaker):
            before_show = staticmethod(lambda: None)

            def step(self):
                if self.steps == 9:
                    self.before_show()
                return super().step()
        with mock.patch.object(sys, 'platform', platform):
            return self.run_claim(StartingLock([True]), Connecting(ack_after=29))

    def test_windows_it_is_gone_once_connected_and_does_not_come_back(self):
        # The shell takes the right to the foreground away when it handles a notification, so
        # none may be shown or closed after the right was passed on (§6.4).
        self.assertEqual(self.claim_connected_at_the_tenth_try('win32'), WOKE)
        self.assertEqual(len(self.backend.shown_at), 1)
        self.assertEqual(self.backend.closed_at, [4.5])
        self.assertEqual(self.now, 14.5)

    def test_elsewhere_it_stays_until_the_wait_is_over(self):
        self.assertEqual(self.claim_connected_at_the_tenth_try('linux'), WOKE)
        self.assertEqual(self.backend.closed_at, [14.5])

    def test_a_third_launch_shows_nothing_it_does_not_even_make_one(self):
        outcome = self.run_claim(StartingLock([True]), FakeWaker(),
                                 waiter_lock=FakeLock())          # the waiter lock is taken
        self.assertEqual(outcome, WAITING)
        self.assertEqual(self.factory_calls, [])
        self.assertEqual(self.backend.shown_at, [])

    def test_a_launch_that_could_not_take_the_waiter_lock_for_another_reason_shows_nothing(self):
        outcome = self.run_claim(StartingLock([True]), FakeWaker(ack_after=10),
                                 waiter_lock=FakeLock(error=PermissionError(13, 'denied')))
        self.assertEqual(outcome, WOKE)                  # it still waits
        self.assertEqual(self.factory_calls, [])

    def test_a_holder_that_is_not_starting_makes_no_notice(self):
        self.assertEqual(self.run_claim(FakeLock(), FakeWaker(), timeout_s=3.0), NOT_RESPONDING)
        self.assertEqual(self.factory_calls, [])

    def test_a_notice_that_cannot_be_made_or_shown_changes_nothing(self):
        def broken(now):
            raise RuntimeError('no notification service')
        lines_before = list(self.lines)
        self.assertEqual(self.claim(StartingLock([True]), FakeWaker(ack_after=6),
                                    notice_factory=broken), WOKE)
        none = self.claim(StartingLock([True]), FakeWaker(ack_after=6),
                          notice_factory=lambda now: None)
        self.assertEqual(none, WOKE)
        self.backend = NoticeBackend(lambda: self.now, show_error=OSError('daemon gone'))
        self.now = 0.0
        self.assertEqual(self.run_claim(StartingLock([True]), FakeWaker(ack_after=10)), WOKE)
        self.assertEqual(len(self.backend.shown_at), 1)          # tried once, silently
        self.assertEqual(self.lines[:len(lines_before)], lines_before)

    def test_the_default_factory_is_the_real_one_and_a_launch_that_never_waits_never_loads_it(self):
        with mock.patch.dict(sys.modules):
            sys.modules.pop('whisperwriter.early_notice', None)
            single_instance.claim(timeout_s=1.0, lock=FakeLock(free_after=0), waker=FakeWaker(),
                                  clock=lambda: self.now, sleep=lambda s: None,
                                  log=self.lines.append)         # primary at once
            self.assertNotIn('whisperwriter.early_notice', sys.modules)
        made = []
        with mock.patch.object(early_notice, 'make_notice',
                               lambda now: made.append(now)):    # the default path
            self.assertEqual(single_instance.claim(
                timeout_s=20.0, lock=StartingLock([True]), waker=FakeWaker(ack_after=2),
                clock=lambda: self.now, sleep=lambda s: None, log=self.lines.append,
                waiter_lock=FakeLock(free_after=0)), WOKE)
        self.assertEqual(made, [0.0])


def single_instance_notice(backend, now):
    return early_notice.StartingNotice(backend, now, language=lambda: 'en')


for _name in [n for n in vars(ClaimSpec) if n.startswith('test_')]:
    setattr(StartingClaimSpec, _name, None)     # not inherited: ClaimSpec runs them once
    setattr(NoticeClaimSpec, _name, None)


# --------------------------------------------------------------------------------------------
# real processes
# --------------------------------------------------------------------------------------------

@unittest.skipUnless(POSIX, 'process tests use SIGKILL and a POSIX lock directory')
class ProcessSpec(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.procs = []
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for p in self.procs:            # only PIDs this test spawned
            if p.poll() is None:
                p.kill()
            p.wait(5)
            if p.stdout:
                p.stdout.close()
            if p.stdin:
                try:
                    p.stdin.close()
                except OSError:         # a helper killed with the pipe still holding a line
                    pass

    def env(self, tag):
        env = dict(os.environ)
        # The test identity: an absolute socket path, with the lock beside it. The lock and
        # socket never depend on XDG_RUNTIME_DIR, TMPDIR or HOME (InstancePathSpec, and the
        # environment-variation test below).
        env['WHISPERWRITER_IPC_NAME'] = os.path.join(self.dir.name, f'ww-{tag}')
        env['QT_QPA_PLATFORM'] = 'offscreen'
        return env

    def spawn(self, tag, mode='serve', timeout=5.0, stay=3.0, start_at=0.0, env=None,
              delay=0.0, starting=0.0, starting_timeout=None, old_version=False,
              log_file=None, stdin=False, notice_delay=None):
        """`stdin=True` gives the helper a pipe: with `starting=-1` it stays in its starting
        phase until the test calls end_starting(p). `notice_delay` (seconds) lets the launch show
        the real early notification (#138); without it a launch never shows one."""
        command = [sys.executable, HELPER, '--mode', mode, '--timeout', str(timeout),
                   '--stay', str(stay), '--start-at', repr(start_at), '--delay', str(delay),
                   '--starting', str(starting)]
        if starting_timeout is not None:
            command += ['--starting-timeout', str(starting_timeout)]
        if notice_delay is not None:
            command += ['--notice', '--notice-delay', str(notice_delay)]
        if old_version:
            command.append('--old-version')
        if log_file:
            command += ['--log-file', log_file]
        p = subprocess.Popen(
            command, env=env or self.env(tag), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            stdin=subprocess.PIPE if stdin else None, text=True,
            cwd=self.dir.name)          # never the checkout's src/config.yaml (the notice's language)
        self.procs.append(p)
        return p

    @staticmethod
    def end_starting(p):
        """The holder's "start-up" is over: it marks itself ready."""
        p.stdin.write('\n')
        p.stdin.flush()

    def log_file(self, name):
        return os.path.join(self.dir.name, f'{name}.log')

    def wait_for_log(self, path, text):
        """Wait until a launch has logged `text`: the launch is then in the state the line
        reports (the line is written after it), so nothing here guesses a time."""
        def seen():
            try:
                with open(path, encoding='utf-8') as f:
                    return text in f.read()
            except FileNotFoundError:
                return False
        assert_within(self, seen, f'a launch to log {text!r}', pump=sleep_pump)

    @staticmethod
    def outcome(p, wait=30):
        """[outcome, claim start (epoch s), spin entered (epoch s)]"""
        line = p.stdout.readline().split()
        p.wait(wait)
        return line

    # The race is proven, not assumed: every helper must have been spinning before the start
    # instant, and the two claims of a pair must start within RACE_SKEW_S of each other.
    # Measured on this machine under load from sibling test suites: max 38.9 ms, median 4.9 ms
    # over 40 pairs; unloaded, max 7.3 ms, median 0.3 ms. A batch that misses either bound is
    # run again (up to RACE_RETRIES times), each time with twice the lead before the start: on an
    # overloaded host the helpers were not ready after 1.5 s. A wrong outcome is never retried.
    RACE_SKEW_S = 0.050
    RACE_RETRIES = 4
    RACE_LEAD_S = 1.5       # for the helpers to import PySide6

    def spawn_racer(self, start_at, env):
        """A launch of a raced pair. Its primary serves until the test closes its stdin (#160):
        one that left after a fixed time handed its lock to a partner held up longer than that
        (a loaded machine, swapping), which then became PRIMARY in its own right. That is a
        correct hand-over, but the pair then read [primary, primary], twice in full suites."""
        return self.spawn('', start_at=start_at, env=env, stay=-1, stdin=True)

    def finish_pair(self, a, b):
        """Both outcome lines, then let the primary go and wait for both."""
        lines = [p.stdout.readline().split() for p in (a, b)]
        for p in (a, b):
            p.stdin.close()             # the primary quits; the other launch has exited already
        for p in (a, b):
            p.wait(30)
        return lines

    def run_race_batch(self, first, batch, lead):
        start_at = time.time() + lead
        running = []
        for i in range(first, first + batch):
            env = self.env(f'race{i}-{start_at:.3f}')
            running.append((self.spawn_racer(start_at, env), self.spawn_racer(start_at, env)))
        skews, late = [], 0
        for i, (a, b) in enumerate(running, start=first):
            lines = self.finish_pair(a, b)
            (oa, ta, sa), (ob, tb, sb) = lines
            self.assertEqual(sorted([oa, ob]), sorted([PRIMARY, WOKE]),
                             f'pair {i}: {lines}, start instant {start_at:.6f}')
            late += sum(float(s) >= start_at for s in (sa, sb))
            skews.append(abs(float(ta) - float(tb)))
        return skews, late

    def test_raced_launch_pairs_always_end_with_exactly_one_primary(self):
        pairs, batch = 40, 8
        all_skews, reruns = [], 0
        for first in range(0, pairs, batch):
            for attempt in range(self.RACE_RETRIES + 1):
                skews, late = self.run_race_batch(first, batch, self.RACE_LEAD_S * 2 ** attempt)
                if late == 0 and max(skews) <= self.RACE_SKEW_S:
                    all_skews += skews
                    break
                reruns += 1
            else:
                self.fail(f'batch {first}: no run raced within {self.RACE_SKEW_S * 1000:.0f} ms '
                          f'with every helper spinning before the start (last: {late} late, '
                          f'max skew {max(skews) * 1000:.1f} ms)')
        all_skews.sort()
        print(f'\n  {pairs} raced pairs, claim start skew: max {all_skews[-1] * 1000:.1f} ms, '
              f'median {all_skews[len(all_skews) // 2] * 1000:.1f} ms; batches rerun: {reruns}',
              file=sys.stderr)

    # Longer than the 3 s the race primary used to stay (#160), with a margin for a slow exit.
    HELD_S = 4.5

    def test_a_raced_launch_held_up_longer_than_the_old_stay_still_wakes_its_primary(self):
        """#160, deterministically: one launch of a raced pair is stopped (SIGSTOP, only this
        test's own process) before its claim and resumed HELD_S after the other became primary.
        It must wake that primary. With the race primary of before #160 (`--stay 3.0`) it found
        the lock free and reported PRIMARY too: the [primary, primary] seen in full suites,
        which was two launches one after the other, never two at once."""
        start_at = time.time() + 1.5
        env = self.env(f'held-{start_at:.3f}')
        primary = self.spawn_racer(start_at, env)
        held = self.spawn_racer(start_at, env)
        os.kill(held.pid, signal.SIGSTOP)
        self.addCleanup(self.resume, held)        # before kill_all (cleanups run in reverse)
        outcome, claimed, _ = primary.stdout.readline().split()
        self.assertEqual(outcome, PRIMARY)
        time.sleep(self.HELD_S)                   # the stimulus: how long the launch is held up
        os.kill(held.pid, signal.SIGCONT)
        late, held_claimed, _ = held.stdout.readline().split()
        primary.stdin.close()
        held.stdin.close()
        primary.wait(30)
        held.wait(30)
        # the held launch claimed only after the old stay was over: the scenario is the right one
        self.assertGreater(float(held_claimed) - float(claimed), 3.0)
        self.assertEqual(late, WOKE)

    @staticmethod
    def resume(p):
        if p.poll() is None:
            os.kill(p.pid, signal.SIGCONT)

    def test_a_sigkilled_holder_does_not_block_the_next_launch(self):
        holder = self.spawn('kill', mode='hold', stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        # control: while it lives, a launch cannot become primary (it holds, never answers)
        self.assertEqual(self.outcome(self.spawn('kill', timeout=1.0))[0], NOT_RESPONDING)
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(5)
        nxt = self.spawn('kill', timeout=5.0, stay=0.1)
        outcome, started, _ = nxt.stdout.readline().split()
        elapsed = time.time() - float(started)
        nxt.wait(10)
        self.assertEqual(outcome, PRIMARY)
        self.assertLess(elapsed, 1.0)             # at once: the kernel dropped the dead lock

    def test_a_hung_primary_gives_not_responding_within_a_bounded_time(self):
        primary = self.spawn('hang', mode='hang', stay=30)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        # It is listening (but never runs its event loop): the helper says so on its next line.
        self.assertEqual(primary.stdout.readline().strip(), 'listening')
        second = self.spawn('hang', timeout=2.0)
        outcome, started, _ = second.stdout.readline().split()
        # measured from the moment the launch started claiming, so interpreter start-up
        # under a loaded machine does not count
        elapsed = time.time() - float(started)
        second.wait(10)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertGreaterEqual(elapsed, 2.0)
        self.assertLess(elapsed, 2.0 + 1.5)       # the timeout plus one retry step and slack
        self.assertIsNone(primary.poll())         # never killed by the second launch

    def test_a_holder_that_exits_without_serving_hands_the_lock_to_the_waiting_launch(self):
        # restart / update hand-over: the holder never listens and exits after 1.5 s
        holder = self.spawn('handover', mode='hold', stay=1.5)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.spawn('handover', timeout=6.0, stay=0.1)
        self.assertEqual(self.outcome(second)[0], PRIMARY)

    def test_a_primary_that_listens_only_after_its_startup_is_woken_not_reported_hung(self):
        # the primary takes the lock, "loads the model" for 1.5 s with no socket, then serves
        # (a holder from before #137: it never says it is starting; the new behaviour is tested
        # below)
        primary = self.spawn('late', mode='serve', delay=1.5, stay=4.0, old_version=True)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        t0 = time.monotonic()
        second = self.spawn('late', timeout=8.0)
        self.assertEqual(self.outcome(second)[0], WOKE)
        self.assertLess(time.monotonic() - t0, 8.0)
        self.assertIsNone(primary.poll())

    # ---- #137: a holder that says it is starting -------------------------------------------
    # The holder's "start-up" ends when the test says so (end_starting), never after a guessed
    # time. A launch that waits says so in its log file once it holds the waiter lock.

    def waiting_launch(self, tag, name, **kwargs):
        log = self.log_file(name)
        second = self.spawn(tag, log_file=log, **kwargs)
        self.wait_for_log(log, 'still starting; waiting up to')
        return second

    def test_a_launch_during_a_slow_start_waits_past_the_usual_limit_then_wakes_it(self):
        holder = self.spawn('slow', mode='serve', starting=-1, stdin=True, stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        # the usual limit would end this launch after 0.5 s
        second = self.waiting_launch('slow', 'second', timeout=0.5, starting_timeout=60.0)
        began = time.monotonic()
        assert_within(self, lambda: time.monotonic() - began > 3.0,
                      'six times the usual limit to pass', pump=sleep_pump)
        self.assertIsNone(second.poll())            # still waiting, quietly
        self.end_starting(holder)                   # the holder's event loop runs now
        self.assertEqual(self.outcome(second)[0], WOKE)
        self.assertEqual(holder.stdout.readline().strip(), 'ready')
        self.assertIsNone(holder.poll())

    def test_a_start_that_outlasts_the_starting_limit_is_reported_as_still_starting(self):
        holder = self.spawn('long', mode='hold', starting=-1, stdin=True, stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.spawn('long', timeout=0.5, starting_timeout=2.0)
        outcome, started, _ = second.stdout.readline().split()
        elapsed = time.time() - float(started)
        second.wait(30)
        self.assertEqual(outcome, STILL_STARTING)
        self.assertGreaterEqual(elapsed, 2.0)       # waited the starting limit, not the usual one
        self.assertIsNone(holder.poll())            # never killed

    def test_a_holder_that_was_ready_and_hangs_is_reported_by_the_usual_limit(self):
        primary = self.spawn('hung', mode='hang', stay=60)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        self.assertEqual(primary.stdout.readline().strip(), 'listening')   # after mark_ready
        second = self.spawn('hung', timeout=1.0, starting_timeout=30.0)
        outcome, started, _ = second.stdout.readline().split()
        elapsed = time.time() - float(started)
        second.wait(60)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertGreaterEqual(elapsed, 1.0)
        self.assertLess(elapsed, 30.0)              # nowhere near the starting limit

    def test_a_start_that_ends_in_a_hang_is_reported_by_the_usual_limit_counted_from_ready(self):
        holder = self.spawn('endhang', mode='hang', starting=-1, stdin=True, stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.waiting_launch('endhang', 'second', timeout=1.0, starting_timeout=60.0)
        self.end_starting(holder)                   # ready, and then it never answers
        outcome, started, _ = second.stdout.readline().split()
        elapsed = time.time() - float(started)
        second.wait(60)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertLess(elapsed, 60.0)

    def test_a_holder_that_dies_while_starting_makes_the_waiting_launch_the_primary(self):
        holder = self.spawn('dies', mode='hold', starting=-1, stdin=True, stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.waiting_launch('dies', 'second', timeout=1.0, starting_timeout=60.0,
                                     mode='hold', stay=0.1)
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(5)
        self.assertEqual(self.outcome(second)[0], PRIMARY)

    # ---- #138: the early notification, with a stand-in `gdbus` that records its calls --------

    def fake_gdbus(self, name):
        """A directory with an executable `gdbus` that appends its arguments to <dir>/calls and
        answers Notify with a notification id, as the real one prints it."""
        directory = os.path.join(self.dir.name, f'bin-{name}')
        os.makedirs(directory)
        path = os.path.join(directory, 'gdbus')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('#!/bin/sh\necho "$@" >> "$(dirname "$0")/calls"\n'
                    'case "$*" in *Notifications.Notify*) echo "(uint32 7,)";; esac\n')
        os.chmod(path, 0o755)
        return directory

    def notice_env(self, tag, directory):
        env = self.env(tag)
        env['PATH'] = directory + os.pathsep + env['PATH']
        env['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=/nonexistent'     # only has to be set
        for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES'):
            env.pop(name, None)
        env['LANG'] = 'C'
        return env

    def gdbus_calls(self, directory, method=''):
        try:
            with open(os.path.join(directory, 'calls'), encoding='utf-8') as f:
                return [line for line in f.read().splitlines() if method in line]
        except FileNotFoundError:
            return []

    def test_a_waiting_launch_shows_one_notification_and_closes_it_when_it_wakes_the_window(self):
        directory = self.fake_gdbus('wake')
        env = self.notice_env('notice', directory)
        holder = self.spawn('notice', mode='serve', starting=-1, stdin=True, stay=60, env=env)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        waiter = self.waiting_launch('notice', 'second', timeout=5.0, starting_timeout=60.0,
                                     notice_delay=0.2, env=env)
        assert_within(self, lambda: self.gdbus_calls(directory, 'Notify'),
                      'the waiting launch to ask for its notification', pump=sleep_pump)
        call = self.gdbus_calls(directory, 'Notify')[0]
        self.assertIn('WhisperNib', call)
        self.assertIn('WhisperNib is starting', call)          # LANG=C: the English source
        # a third and a fourth launch while it is up: nothing more is shown
        for n in range(2):
            self.assertEqual(self.outcome(self.spawn('notice', timeout=5.0, starting_timeout=60.0,
                                                     notice_delay=0.0, env=env))[0], WAITING, n)
        self.assertEqual(len(self.gdbus_calls(directory, 'Notify')), 1)
        self.assertEqual(self.gdbus_calls(directory, 'CloseNotification'), [])
        self.end_starting(holder)
        self.assertEqual(self.outcome(waiter)[0], WOKE)
        assert_within(self, lambda: self.gdbus_calls(directory, 'CloseNotification'),
                      'the notification to be closed', pump=sleep_pump)
        close = self.gdbus_calls(directory, 'CloseNotification')
        self.assertEqual(len(close), 1)
        self.assertTrue(close[0].endswith(' 7'), close[0])      # the id gdbus answered with

    def test_a_copy_that_is_ready_before_the_delay_shows_no_notification(self):
        directory = self.fake_gdbus('quick')
        env = self.notice_env('quick', directory)
        holder = self.spawn('quick', mode='serve', starting=-1, stdin=True, stay=60, env=env)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        # a delay no test comes near: the wait ends first
        waiter = self.waiting_launch('quick', 'second', timeout=5.0, starting_timeout=60.0,
                                     notice_delay=300.0, env=env)
        self.end_starting(holder)
        self.assertEqual(self.outcome(waiter)[0], WOKE)
        self.assertEqual(self.gdbus_calls(directory), [])       # not asked at all

    def test_a_launch_without_a_notification_tool_waits_exactly_the_same(self):
        env = self.notice_env('plain', self.fake_gdbus('unused'))
        env['PATH'] = os.path.dirname(sys.executable)           # no gdbus, no notify-send
        holder = self.spawn('plain', mode='serve', starting=-1, stdin=True, stay=60, env=env)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        waiter = self.waiting_launch('plain', 'second', timeout=5.0, starting_timeout=60.0,
                                     notice_delay=0.0, env=env)
        self.end_starting(holder)
        self.assertEqual(self.outcome(waiter)[0], WOKE)

    def test_a_holder_from_before_the_phase_line_is_waited_for_as_before(self):
        holder = self.spawn('old', mode='hold', old_version=True, stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.spawn('old', timeout=1.0, starting_timeout=30.0)
        outcome, started, _ = second.stdout.readline().split()
        elapsed = time.time() - float(started)
        second.wait(60)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertGreaterEqual(elapsed, 1.0)
        self.assertLess(elapsed, 30.0)

    def test_more_launches_during_the_wait_leave_at_once_and_one_wakes_the_window(self):
        holder = self.spawn('pile', mode='serve', starting=-1, stdin=True, stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        waiter = self.waiting_launch('pile', 'waiter', timeout=5.0, starting_timeout=60.0)
        # the third and the fourth launch: nothing to do, they say so and exit
        for n in range(2):
            self.assertEqual(self.outcome(self.spawn('pile', timeout=5.0,
                                                     starting_timeout=60.0))[0], WAITING, n)
        self.assertIsNone(waiter.poll())
        self.end_starting(holder)
        self.assertEqual(self.outcome(waiter)[0], WOKE)
        # control: the waiter lock was let go; a later launch is no waiter's business
        self.assertEqual(self.outcome(self.spawn('pile', timeout=5.0))[0], WOKE)

    def production_env(self, host, **changes):
        """The PRODUCTION derivation (default_posix_paths), no WHISPERWRITER_IPC_NAME override.

        Two test-only seams stand in for what a test cannot change: the passwd home (a
        temporary directory, never the real one) and the host identity, which replaces the
        machine-id / host name (unique per test, so runs and the user's real instance never
        meet). Everything else comes from `changes`."""
        env = dict(os.environ)
        env.pop('WHISPERWRITER_IPC_NAME', None)
        env['QT_QPA_PLATFORM'] = 'offscreen'
        env['WHISPERWRITER_TEST_PASSWD_HOME'] = os.path.join(self.dir.name, 'passwd-home')
        env['WHISPERWRITER_TEST_HOST_ID'] = f'machine-id:{host}-{os.getpid()}'
        # never the real home, whichever rule a mutation might switch to
        env['HOME'] = tempfile.mkdtemp(dir=self.dir.name)
        for key, value in changes.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env

    def test_the_environment_does_not_change_the_lock_or_the_socket(self):
        # B1 / m1 / round 3 I3, through default_posix_paths(): one launch with
        # XDG_RUNTIME_DIR, the other without it and with another TMPDIR and HOME.
        def first(host):
            return self.production_env(host, XDG_RUNTIME_DIR=tempfile.mkdtemp(dir=self.dir.name))

        def second(host):
            return self.production_env(host, XDG_RUNTIME_DIR=None,
                                       TMPDIR=tempfile.mkdtemp(dir=self.dir.name))
        primary = self.spawn('', mode='serve', stay=4.0, env=first('seq'))
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        self.assertEqual(self.outcome(self.spawn('', timeout=5.0, env=second('seq')))[0], WOKE)
        # and raced, both ways round
        for n, order in enumerate(((first, second), (second, first))):
            start_at = time.time() + 1.5
            a = self.spawn('', start_at=start_at, env=order[0](f'race{n}'))
            b = self.spawn('', start_at=start_at, env=order[1](f'race{n}'))
            self.assertEqual(sorted([self.outcome(a)[0], self.outcome(b)[0]]),
                             sorted([PRIMARY, WOKE]))

    def test_another_host_sharing_the_home_is_its_own_primary(self):
        # Round 3, I2: an NFS home seen from two hosts (same uid, same passwd home); round 4:
        # two hosts are two machine-ids
        a = self.spawn('', mode='hold', stay=10, env=self.production_env('hostA'))
        self.assertEqual(a.stdout.readline().split()[0], PRIMARY)
        b = self.spawn('', mode='hold', stay=0.1, timeout=2.0, env=self.production_env('hostB'))
        self.assertEqual(self.outcome(b)[0], PRIMARY)
        # control: the same machine is the same instance
        c = self.spawn('', timeout=1.0, env=self.production_env('hostA'))
        self.assertEqual(self.outcome(c)[0], NOT_RESPONDING)       # A holds and never serves


# The real entry point, `python -m whisperwriter` (#18: whisperwriter/__main__.py runs
# whisperwriter.main as __main__): a second launch must wake the primary BEFORE the heavy imports
# (#57; on Windows they took 3.9 s of a 3.9 s wake). run_module(..., alter_sys=True) on the
# package is what `python -m` itself does, so the package's __init__ is part of what is measured.
ENTRY_PROBE = r'''
import json, runpy, sys
sys.path.insert(0, sys.argv[1])
sys.argv = ['whisperwriter']
code = 'returned'
try:
    runpy.run_module('whisperwriter', run_name='__main__', alter_sys=True)
except SystemExit as e:
    code = e.code
print(json.dumps({'code': code, 'modules': sorted(sys.modules)}))
'''

# What the wake path must not load: the engine, the UI, the widget toolkit.
HEAVY_MODULES = ('whisperwriter.transcription', 'whisperwriter.ui.app_window', 'PySide6.QtWidgets',
                 'ctranslate2', 'faster_whisper', 'whisperwriter.ui.widgets')


@unittest.skipUnless(POSIX, 'a POSIX lock directory and a fake primary on a Unix socket')
class EntryWakeSpec(ProcessSpec):
    """Reuses ProcessSpec's fake primary (spawn/env); its own tests are not re-run here."""

    def launch_main(self, tag):
        """`python -m whisperwriter` in a fresh interpreter, with a temporary HOME and the test
        socket; prints its exit status and the modules it had loaded."""
        import json
        env = self.env(tag)
        # The X authority file is found through HOME; keep the display usable for a launch
        # that (before #57) imported pynput on the way to the claim.
        env.setdefault('XAUTHORITY', os.path.expanduser('~/.Xauthority'))
        env['HOME'] = tempfile.mkdtemp(dir=self.dir.name)
        env['XDG_CONFIG_HOME'] = os.path.join(env['HOME'], '.config')
        env['WHISPERWRITER_TEST_PASSWD_HOME'] = env['HOME']
        p = subprocess.run(
            [sys.executable, '-c', ENTRY_PROBE, os.path.join(REPO, 'src')],
            cwd=REPO, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_a_second_launch_wakes_the_primary_before_the_heavy_imports(self):
        primary = self.spawn('entry', mode='serve', stay=30.0)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        result = self.launch_main('entry')
        self.assertEqual(result['code'], 0)                 # WOKE ends the launch with 0
        # control: the probe really ran the claim, so the list below is not empty by accident
        self.assertIn('whisperwriter.single_instance', result['modules'])
        loaded = [m for m in HEAVY_MODULES if m in result['modules']]
        self.assertEqual(loaded, [])
        self.assertIsNone(primary.poll())


    def test_a_launch_that_waits_and_then_wins_leaves_no_core_app_behind(self):
        # A restart's hand-over: the holder never listens and exits after 1.5 s, so this launch
        # makes a QCoreApplication for its socket, then becomes the primary. That object must be
        # gone, or WhisperWriterApp could not create the QApplication it needs (#57).
        holder = self.spawn('coreapp', mode='hold', stay=1.5)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        probe = r'''
import sys
sys.path.insert(0, sys.argv[1])
from whisperwriter import single_instance
outcome = single_instance.claim(timeout_s=8.0)
from PySide6.QtCore import QCoreApplication
left = QCoreApplication.instance()
from PySide6.QtWidgets import QApplication
app = QApplication(sys.argv)
print(outcome, 'waited' if 'PySide6.QtNetwork' in sys.modules else 'first-try',
      left is None, type(QApplication.instance()).__name__)
'''
        p = subprocess.run([sys.executable, '-c', probe, os.path.join(REPO, 'src')],
                           env=self.env('coreapp'), capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        # 'waited' is the control: the launch really went through the socket path
        self.assertEqual(p.stdout.split(), [PRIMARY, 'waited', 'True', 'QApplication'])


for _name in [n for n in vars(ProcessSpec) if n.startswith('test_')]:
    setattr(EntryWakeSpec, _name, None)     # not inherited: ProcessSpec runs them once


if __name__ == '__main__':
    unittest.main()
