# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Running WhisperNib as administrator on Windows (#159, run_as_admin.py): the RUNASADMIN layer, the
logon task, and the restart that keeps (or drops) the elevation.

All of it runs on Linux: winreg, subprocess.run / Popen and the Win32 calls are fakes. The real
calls were checked on the Windows test machine (the measurements are in the module and the issue).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_as_admin -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import unittest
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import run_as_admin as ra  # noqa: E402

EXE = r'C:\Users\someone\AppData\Local\Programs\WhisperNib\WhisperNib.exe'
ENV = {'USERNAME': 'someone', 'USERDOMAIN': 'PC'}


def winerror(code, text='failed'):
    """An OSError as Windows raises it (`winerror` set; the 4th argument does that on Windows only)."""
    error = OSError(0, text)
    error.winerror = code
    return error


class FakeKey:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    """The current user's Layers key, in memory: {value name: (data, kind)}."""
    HKEY_CURRENT_USER = 'HKCU'
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1
    REG_EXPAND_SZ = 2
    REG_DWORD = 4

    def __init__(self, values=None, key_exists=True):
        self.values = dict(values or {})
        self.key_exists = key_exists
        self.writes = []

    def OpenKey(self, root, path, reserved, access):
        assert (root, path) == ('HKCU', ra.LAYERS_KEY), (root, path)
        if not self.key_exists:
            raise FileNotFoundError(path)
        return FakeKey()

    def CreateKeyEx(self, root, path, reserved, access):
        assert (root, path) == ('HKCU', ra.LAYERS_KEY), (root, path)
        assert access & self.KEY_SET_VALUE
        self.key_exists = True
        return FakeKey()

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name]

    def EnumValue(self, key, index):
        if index >= len(self.values):
            raise OSError('no more data')       # as winreg ends the list
        name = list(self.values)[index]
        return (name, *self.values[name])

    def SetValueEx(self, key, name, reserved, kind, value):
        self.writes.append(('set', name, kind, value))
        self.values[name] = (value, kind)

    def DeleteValue(self, key, name):
        self.writes.append(('delete', name))
        del self.values[name]


class FakeSystem:
    def __init__(self, elevated=False, admin=True, cancel_shell=False, unelevated_error=None,
                 run_code=0, run_error=None):
        self.elevated, self.admin = elevated, admin
        self.cancel_shell, self.unelevated_error = cancel_shell, unelevated_error
        self.run_code, self.run_error = run_code, run_error
        self.calls = []

    def own_elevated(self):
        return self.elevated

    def is_admin_account(self):
        return self.admin

    def shell_execute(self, exe, params='', cwd=None, verb='open', show=None):
        self.calls.append(('shell', exe, params, verb))
        if self.cancel_shell:
            raise winerror(ra.ERROR_CANCELLED, 'cancelled')

    def start_unelevated(self, exe, params='', cwd=None):
        self.calls.append(('unelevated', exe, params))
        if self.unelevated_error is not None:
            raise self.unelevated_error
        return 4242

    def run_elevated(self, exe, params=''):
        self.calls.append(('runas', exe, params))
        if self.run_error is not None:
            raise self.run_error
        return self.run_code


class Layers(unittest.TestCase):
    def test_on_adds_the_layer_after_the_user_flag(self):
        self.assertEqual(ra.merged_layers(None, True), '~ RUNASADMIN')

    def test_on_keeps_other_layers(self):
        self.assertEqual(ra.merged_layers('~ HIGHDPIAWARE', True), '~ HIGHDPIAWARE RUNASADMIN')
        self.assertEqual(ra.merged_layers('WIN7RTM', True), '~ WIN7RTM RUNASADMIN')

    def test_on_twice_does_not_double_it(self):
        self.assertEqual(ra.merged_layers('~ RUNASADMIN', True), '~ RUNASADMIN')
        self.assertEqual(ra.merged_layers('~ runasadmin HIGHDPIAWARE', True), '~ HIGHDPIAWARE RUNASADMIN')

    def test_off_keeps_other_layers_and_the_flag(self):
        self.assertEqual(ra.merged_layers('~ HIGHDPIAWARE RUNASADMIN', False), '~ HIGHDPIAWARE')
        self.assertEqual(ra.merged_layers('WIN7RTM RUNASADMIN', False), 'WIN7RTM')

    def test_off_with_nothing_left_removes_the_value(self):
        self.assertIsNone(ra.merged_layers('~ RUNASADMIN', False))
        self.assertIsNone(ra.merged_layers(None, False))

    def test_set_writes_a_string_value_named_by_the_full_path(self):
        reg = FakeWinreg(key_exists=False)
        self.assertEqual(ra.set_layer(EXE, True, winreg=reg), '~ RUNASADMIN')
        self.assertEqual(reg.writes, [('set', EXE, FakeWinreg.REG_SZ, '~ RUNASADMIN')])
        self.assertTrue(ra.layer_set(EXE, winreg=reg))

    def test_clear_removes_the_value_and_keeps_others(self):
        reg = FakeWinreg({EXE: ('~ RUNASADMIN', 1), r'C:\Other.exe': ('~ RUNASADMIN', 1)})
        self.assertIsNone(ra.set_layer(EXE, False, winreg=reg))
        self.assertEqual(reg.writes, [('delete', EXE)])
        self.assertFalse(ra.layer_set(EXE, winreg=reg))
        self.assertIn(r'C:\Other.exe', reg.values)

    def test_clear_keeps_another_layer_of_the_same_program(self):
        reg = FakeWinreg({EXE: ('~ HIGHDPIAWARE RUNASADMIN', 1)})
        ra.set_layer(EXE, False, winreg=reg)
        self.assertEqual(reg.values[EXE], ('~ HIGHDPIAWARE', 1))

    def test_nothing_is_written_when_nothing_changes(self):
        reg = FakeWinreg({EXE: ('~ RUNASADMIN', 1)})
        ra.set_layer(EXE, True, winreg=reg)
        empty = FakeWinreg(key_exists=False)
        ra.set_layer(EXE, False, winreg=empty)
        self.assertEqual(reg.writes + empty.writes, [])

    def test_read_without_the_key(self):
        self.assertFalse(ra.layer_set(EXE, winreg=FakeWinreg(key_exists=False)))

    def test_another_layer_alone_is_not_run_as_administrator(self):
        self.assertFalse(ra.layer_set(EXE, winreg=FakeWinreg({EXE: ('~ HIGHDPIAWARE', 1)})))

    def test_a_value_of_another_type_is_ignored(self):
        self.assertFalse(ra.layer_set(EXE, winreg=FakeWinreg({EXE: (1, FakeWinreg.REG_DWORD)})))


MOVED = r'D:\tools\WhisperNib\WhisperNib.exe'        # where the folder was before


class LayersOfAnotherFolder(unittest.TestCase):
    """#475: the layer is kept under the program's full path, so a moved or deleted folder leaves it."""

    def stale(self, values, present=(), exe=EXE, **reg):
        return ra.stale_layers(exe, FakeWinreg(values, **reg), exists=lambda path: path in present)

    def test_a_folder_that_is_gone(self):
        self.assertEqual(self.stale({MOVED: ('~ RUNASADMIN', 1)}), [MOVED])

    def test_the_name_is_compared_as_windows_does(self):
        other = MOVED.replace('WhisperNib.exe', 'WHISPERNIB.EXE')
        self.assertEqual(self.stale({other: ('RUNASADMIN', 1)}), [other])

    def test_a_program_that_is_still_there_keeps_its_setting(self):
        self.assertEqual(self.stale({MOVED: ('~ RUNASADMIN', 1)}, present={MOVED}), [])

    def test_nothing_else_is_taken(self):
        self.assertEqual(self.stale({
            EXE: ('~ RUNASADMIN', 1),                               # this program: its own switch
            EXE.upper(): ('~ RUNASADMIN', 1),                       # the same file, written differently
            r'D:\gone\other.exe': ('~ RUNASADMIN', 1),              # another program
            r'D:\gone\WhisperNib.exe': ('~ WIN8RTM', 1),            # no RUNASADMIN
            r'E:\gone\WhisperNib.exe': (1, 4),                      # not a text
            'SIGN.MEDIA=1A WhisperNib.exe': ('RUNASADMIN', 1),      # not a path
        }), [])

    def test_no_layers_key_at_all(self):
        self.assertEqual(self.stale({}, key_exists=False), [])


class LogonTask(unittest.TestCase):
    def test_the_definition(self):
        root = ET.fromstring(ra.task_xml(EXE, r'PC\someone').split('?>', 1)[1])
        ns = {'t': 'http://schemas.microsoft.com/windows/2004/02/mit/task'}
        self.assertEqual(root.find('t:Principals/t:Principal/t:RunLevel', ns).text, 'HighestAvailable')
        self.assertEqual(root.find('t:Principals/t:Principal/t:LogonType', ns).text, 'InteractiveToken')
        self.assertEqual(root.find('t:Triggers/t:LogonTrigger/t:UserId', ns).text, r'PC\someone')
        self.assertEqual(root.find('t:Actions/t:Exec/t:Command', ns).text, EXE)
        self.assertEqual(root.find('t:Actions/t:Exec/t:WorkingDirectory', ns).text,
                         r'C:\Users\someone\AppData\Local\Programs\WhisperNib')
        settings = root.find('t:Settings', ns)
        # Task Scheduler's defaults would stop it after 3 days, on battery, and at a low priority
        self.assertEqual(settings.find('t:ExecutionTimeLimit', ns).text, 'PT0S')
        self.assertEqual(settings.find('t:DisallowStartIfOnBatteries', ns).text, 'false')
        self.assertEqual(settings.find('t:StopIfGoingOnBatteries', ns).text, 'false')
        self.assertEqual(settings.find('t:Priority', ns).text, '4')

    def test_markup_in_a_path_is_escaped(self):
        text = ra.task_xml(r'C:\A&B\<x>\WhisperNib.exe', 'PC\\a&b')
        root = ET.fromstring(text.split('?>', 1)[1])
        self.assertIn('A&B', ET.tostring(root, encoding='unicode').replace('&amp;', '&'))

    def test_one_task_per_user(self):
        self.assertEqual(ra.task_name(ENV), 'WhisperNib at logon (someone)')
        self.assertNotEqual(ra.task_name(ENV), ra.task_name({'USERNAME': 'other'}))
        self.assertEqual(ra.user_id(ENV), r'PC\someone')
        self.assertEqual(ra.user_id({'USERNAME': 'someone'}), 'someone')

    def test_exists_asks_schtasks(self):
        seen = []

        def run(argv, **kwargs):
            seen.append(argv)
            return subprocess.CompletedProcess(argv, 0 if argv[-1] == 'there' else 1)
        self.assertTrue(ra.task_exists('there', run))
        self.assertFalse(ra.task_exists('gone', run))
        self.assertEqual(seen[0], ['schtasks', '/Query', '/TN', 'there'])

    def test_create_runs_schtasks_elevated_with_a_definition_file_it_removes(self):
        system = FakeSystem()
        kept = []
        orig = system.run_elevated

        def run_elevated(exe, params=''):
            path = params.split('/XML ', 1)[1].split(' /F')[0].strip('"')
            with open(path, encoding='utf-16') as f:
                kept.append((path, f.read()))
            return orig(exe, params)
        system.run_elevated = run_elevated
        self.assertEqual(ra.create_task(EXE, system, ENV), 0)
        exe, params = system.calls[0][1:]
        self.assertEqual(exe, 'schtasks.exe')
        self.assertIn('/Create /TN "WhisperNib at logon (someone)" /XML', params)
        path, text = kept[0]
        self.assertIn('<RunLevel>HighestAvailable</RunLevel>', text)
        self.assertFalse(os.path.exists(path))

    def test_create_removes_the_file_when_uac_is_refused(self):
        system = FakeSystem(run_error=winerror(ra.ERROR_CANCELLED, 'cancelled'))
        before = set(os.listdir(os.environ.get('TMPDIR', '/tmp')))
        with self.assertRaises(OSError):
            ra.create_task(EXE, system, ENV)
        after = set(os.listdir(os.environ.get('TMPDIR', '/tmp')))
        self.assertEqual([n for n in after - before if n.startswith('whispernib-task-')], [])

    def test_delete(self):
        system = FakeSystem(run_code=1)
        self.assertEqual(ra.delete_task(system, ENV), 1)
        self.assertEqual(system.calls, [('runas', 'schtasks.exe',
                                         '/Delete /TN "WhisperNib at logon (someone)" /F')])


class Relaunch(unittest.TestCase):
    def relaunch(self, system, layer=False, task_on=False, environ=None):
        reg = FakeWinreg({EXE: ('~ RUNASADMIN', 1)} if layer else {})
        self.popen_calls = []
        environ = dict(ENV) if environ is None else environ
        how = ra.relaunch(EXE, ['--x'], system, winreg=reg, task_on=task_on, environ=environ,
                          popen=lambda argv, **kw: self.popen_calls.append((argv, kw)))
        return how, environ

    def test_not_elevated_goes_through_the_shell_so_the_layer_applies(self):
        system = FakeSystem(elevated=False)
        self.assertEqual(self.relaunch(system, layer=True)[0], 'shell')
        self.assertEqual(system.calls, [('shell', EXE, '--x', 'open')])

    def test_elevated_with_the_layer_stays_elevated(self):
        system = FakeSystem(elevated=True)
        self.assertEqual(self.relaunch(system, layer=True)[0], 'shell')

    def test_elevated_by_the_logon_task_stays_elevated(self):
        system = FakeSystem(elevated=True)
        self.assertEqual(self.relaunch(system, task_on=True)[0], 'shell')
        self.assertEqual([c[0] for c in system.calls], ['shell'])

    def test_elevated_and_turned_off_starts_unelevated(self):
        system = FakeSystem(elevated=True)
        self.assertEqual(self.relaunch(system)[0], 'unelevated')
        self.assertEqual(system.calls, [('unelevated', EXE, '--x')])

    def test_unelevated_start_failing_falls_back_to_the_shell(self):
        system = FakeSystem(elevated=True, unelevated_error=OSError(5, 'denied'))
        with self.assertLogs('whispernib.run_as_admin', 'WARNING'):
            self.assertEqual(self.relaunch(system)[0], 'shell')

    def test_refused_uac_starts_without_elevation(self):
        system = FakeSystem(elevated=False, cancel_shell=True)
        how, environ = self.relaunch(system, layer=True)
        self.assertEqual(how, 'invoker')
        argv, kwargs = self.popen_calls[0]
        self.assertEqual(argv, [EXE, '--x'])
        self.assertEqual(kwargs['env'][ra.COMPAT_ENV], ra.RUN_AS_INVOKER)
        self.assertNotIn(ra.COMPAT_ENV, environ)        # only the child gets it

    def test_another_shell_failure_is_raised(self):
        system = FakeSystem()

        def fail(*args, **kwargs):
            raise winerror(ra.ERROR_FILE_NOT_FOUND, 'no')
        system.shell_execute = fail
        with self.assertRaises(OSError):
            self.relaunch(system, layer=True)
        self.assertEqual(self.popen_calls, [])

    def test_our_own_override_is_dropped_before_the_next_start(self):
        environ = dict(ENV, **{ra.COMPAT_ENV: ra.RUN_AS_INVOKER})
        _, environ = self.relaunch(FakeSystem(), layer=True, environ=environ)
        self.assertNotIn(ra.COMPAT_ENV, environ)

    def test_our_own_override_is_dropped_from_among_other_words(self):
        """Windows adds `RunAsAdmin` to it, for the layer in the registry (#486): the whole value was not ours
        any more, so every later restart inherited the override and started without asking."""
        for there, left in (('RunAsInvoker RunAsAdmin', None),
                            ('RunAsAdmin RunAsInvoker', None),
                            ('HighDpiAware RunAsInvoker Win7RTM', 'HighDpiAware Win7RTM'),
                            ('HighDpiAware RUNASINVOKER runasadmin Win7RTM runasinvoker', 'HighDpiAware Win7RTM'),
                            (' runasinvoker ', None)):
            with self.subTest(there):
                how, environ = self.relaunch(FakeSystem(), layer=True, environ=dict(ENV, **{ra.COMPAT_ENV: there}))
                self.assertEqual((how, environ.get(ra.COMPAT_ENV)), ('shell', left))

    def test_after_a_no_the_switch_alone_decides_whether_windows_asks_again(self):
        """Windows asks when the layer is in the registry or in the variable that the new process inherits."""
        for switch in (True, False):
            with self.subTest(switch_on=switch):
                environ = dict(ENV, **{ra.COMPAT_ENV: 'RunAsInvoker RunAsAdmin'})      # as seen after a No
                system, inherited = FakeSystem(), []
                start = system.shell_execute
                system.shell_execute = lambda *args: (inherited.append(environ.get(ra.COMPAT_ENV) or ''), start(*args))
                self.assertEqual(self.relaunch(system, layer=switch, environ=environ)[0], 'shell')
                words = inherited[0].upper().split()
                self.assertNotIn(ra.RUN_AS_INVOKER.upper(), words)
                self.assertEqual(switch or ra.LAYER in words, switch)

    def test_a_compat_layer_set_by_someone_else_is_left_alone(self):
        for there in ('HighDpiAware', '~ Win7RTM  HighDpiAware', 'RunAsInvokerX', 'RunAsAdmin', ''):
            with self.subTest(there):
                _, environ = self.relaunch(FakeSystem(), layer=True, environ=dict(ENV, **{ra.COMPAT_ENV: there}))
                self.assertEqual(environ[ra.COMPAT_ENV], there)

    def test_after_a_refusal_the_users_own_words_go_on(self):
        for there, given in (('HighDpiAware Win7RTM', 'RunAsInvoker HighDpiAware Win7RTM'),
                             ('RunAsInvoker RunAsAdmin', 'RunAsInvoker'),       # the second No
                             ('runasadmin HighDpiAware', 'RunAsInvoker HighDpiAware')):
            with self.subTest(there):
                how, _ = self.relaunch(FakeSystem(cancel_shell=True), layer=True,
                                       environ=dict(ENV, **{ra.COMPAT_ENV: there}))
                self.assertEqual((how, self.popen_calls[0][1]['env'][ra.COMPAT_ENV]), ('invoker', given))


class AProcessOfTheShell(unittest.TestCase):
    """#211: the updater sees when an elevated msiexec ends. The Win32 calls are fakes."""

    def shell(self, handle, waits, code=1618):
        import ctypes
        from types import SimpleNamespace
        shell = object.__new__(ra._Win32)
        shell._c, shell._w = ctypes, SimpleNamespace(DWORD=ctypes.c_ulong)

        def exit_code(_handle, into):
            into._obj.value = code
            return 1
        shell._k = SimpleNamespace(GetProcessId=lambda h: h * 10, GetExitCodeProcess=exit_code,
                                   WaitForSingleObject=lambda h, ms: waits.pop(0))
        shell.asked = []
        shell._shell_execute = lambda *args, **kw: shell.asked.append((args, kw)) or handle
        return shell

    def test_it_runs_and_then_has_its_exit_code(self):
        shell = self.shell(7, [ra._Win32.WAIT_TIMEOUT, 0])
        process = shell.shell_start('x.exe', '/i', None, verb='runas')
        self.assertEqual((process.pid, process.poll(), process.poll()), (70, None, 1618))
        self.assertEqual(shell.asked, [(('runas', 'x.exe', '/i', None, 1), {'wait': True})])

    def test_without_a_handle_there_is_no_process(self):
        self.assertIsNone(self.shell(None, []).shell_start('x.exe'))


class Platform(unittest.TestCase):
    def test_no_win32_calls_off_windows(self):
        if sys.platform != 'win32':
            self.assertIsNone(ra.default_system())

    def test_from_source_there_is_no_installed_exe(self):
        self.assertIsNone(ra.installed_exe(frozen=False))
        self.assertEqual(ra.installed_exe(frozen=True, executable='/x/WhisperNib.exe'),
                         os.path.abspath('/x/WhisperNib.exe'))


if __name__ == '__main__':
    unittest.main()
