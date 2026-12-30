# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Running WhisperNib as administrator on Windows (#159): the two settings and the restart that keeps them.

Windows does not pass the hotkey's low-level hook the keys pressed while a program run as
administrator is in front, unless WhisperNib runs as administrator too (elevated_window.py). Until a
signed uiAccess build exists (#174) the way out is to run elevated, and the settings window offers it
in two forms:

1. **Run as administrator** (`layer_set` / `set_layer`). The per-user compatibility layer RUNASADMIN
   on the installed exe: the value named by the exe's full path under
   HKCU\\Software\\Microsoft\\Windows NT\\CurrentVersion\\AppCompatFlags\\Layers, data `~ RUNASADMIN`
   (other layers already in the value are kept). It is what the Compatibility tab's 「以系統管理員身分
   執行此程式」 writes for the current user, needs no administrator rights to write, and makes every
   start through the shell (Start menu, shortcut, ShellExecute) ask UAC. A start through
   CreateProcess fails instead (ERROR_ELEVATION_REQUIRED, 740) unless the caller is elevated, so
   every start WhisperNib makes of itself goes through ShellExecute (`relaunch`).
2. **Start at logon with highest privileges** (`create_task` / `delete_task`). A Task Scheduler task
   for the current user with a logon trigger and RunLevel HighestAvailable: no prompt at logon, but
   only an administrator account gets an elevated token from it (a standard account's highest
   privileges are the standard ones), so the settings offer it only to an administrator account
   (`System.is_admin_account`). Creating and deleting it needs elevation: schtasks runs through
   ShellExecuteEx with the `runas` verb, one UAC prompt per change. WhisperNib has no autostart
   entry of its own (the MSI writes none), so there is nothing to replace or restore.

The restart (`relaunch`):

- the layer is set, or the task is on and this process is elevated: ShellExecute, so the layer
  elevates (an elevated caller's child is elevated anyway);
- this process is elevated and neither asks for it any more: the new process is started with the
  token of the desktop shell (CreateProcessWithTokenW), which is the user's own unelevated token,
  so turning the setting off takes effect at the restart; when that fails, ShellExecute;
- the user refuses the UAC prompt: the program starts again without elevation (CreateProcess with
  `__COMPAT_LAYER=RunAsInvoker`, which overrides the layer for that one start), so a restart never
  leaves the user with no program. The variable is dropped again before the next start of our own.

Pure logic takes `winreg`, `run` (subprocess.run) and a `System` (the Win32 calls) as arguments, so
it is tested with fakes on Linux (tests/test_run_as_admin.py); only `_Win32` calls Windows, and only
`default_system()` on Windows builds one. No Qt import: the settings block (ui/run_as_admin_block.py)
and the restart in main.py use it.
"""
import logging
import ntpath
import os
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

_log = logging.getLogger(__name__)

LAYERS_KEY = r'Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers'
LAYER = 'RUNASADMIN'
# The flag the Compatibility tab puts first since Windows 8: the layers were chosen by the user.
USER_FLAG = '~'
COMPAT_ENV = '__COMPAT_LAYER'
RUN_AS_INVOKER = 'RunAsInvoker'

ERROR_FILE_NOT_FOUND = 2
ERROR_CANCELLED = 1223              # the user said no to UAC
ERROR_ELEVATION_REQUIRED = 740

TASK_NAME = 'WhisperNib at logon ({user})'


# -- 1. the compatibility layer ---------------------------------------------------------------------

def merged_layers(current, on):
    """The Layers data after turning RUNASADMIN on or off in `current` (None: no value), or None
    when nothing is left to keep (the value is then deleted). Other layers and their order stay."""
    tokens = (current or '').split()
    flagged = bool(tokens) and tokens[0] == USER_FLAG
    others = [t for t in tokens if t != USER_FLAG and t.upper() != LAYER]
    if on:
        return ' '.join([USER_FLAG, *others, LAYER])
    if not others:
        return None
    return ' '.join(([USER_FLAG] if flagged else []) + others)


def _winreg(winreg):
    if winreg is None:
        import winreg  # noqa: PLC0415 - Windows-only module
    return winreg


def read_layers(exe, winreg=None):
    """The current user's Layers data for `exe`, or None when there is none."""
    winreg = _winreg(winreg)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LAYERS_KEY, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, exe)
    except FileNotFoundError:
        return None
    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(value, str):
        return None
    return value


def layer_set(exe, winreg=None):
    """Whether the current user's layers make `exe` run as administrator."""
    current = read_layers(exe, winreg)
    return LAYER in (current or '').upper().split()


def set_layer(exe, on, winreg=None):
    """Turn RUNASADMIN on or off for `exe` (current user; no administrator rights needed). Returns
    the data written, or None when the value was removed (or there was none to remove)."""
    winreg = _winreg(winreg)
    current = read_layers(exe, winreg)
    new = merged_layers(current, on)
    if new == current:
        return new
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, LAYERS_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        if new is None:
            if current is not None:
                winreg.DeleteValue(key, exe)
        else:
            winreg.SetValueEx(key, exe, 0, winreg.REG_SZ, new)
    _log.info('run as administrator %s for %s', 'on' if on else 'off', exe)
    return new


def stale_layers(exe, winreg=None, exists=os.path.isfile):
    """The other paths, of a program named as `exe`, that still run as administrator and are gone
    (#475): the layer is kept under the full path, so a moved or deleted folder leaves it behind.
    A program that is still there is left alone: it has a switch of its own."""
    winreg = _winreg(winreg)
    name, own = ntpath.basename(exe).casefold(), ntpath.normcase(exe).casefold()
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LAYERS_KEY, 0, winreg.KEY_READ) as key:
            index = 0
            while True:
                try:
                    path, value, kind = winreg.EnumValue(key, index)
                except OSError:         # no more values
                    break
                index += 1
                if (ntpath.isabs(path) and ntpath.basename(path).casefold() == name
                        and ntpath.normcase(path).casefold() != own
                        and kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and isinstance(value, str)
                        and LAYER in value.upper().split() and not exists(path)):
                    found.append(path)
    except FileNotFoundError:
        pass
    return found


# -- 2. the logon task ------------------------------------------------------------------------------

def user_id(environ=None):
    """`DOMAIN\\user` of the current user, as Task Scheduler names a principal."""
    environ = os.environ if environ is None else environ
    user = environ.get('USERNAME') or ''
    domain = environ.get('USERDOMAIN') or ''
    return f'{domain}\\{user}' if domain else user


def task_name(environ=None):
    """One task per user: a task name is machine-wide."""
    environ = os.environ if environ is None else environ
    return TASK_NAME.format(user=environ.get('USERNAME') or 'user')


def task_xml(exe, user):
    """The task definition: logon trigger for `user`, highest privileges, normal priority, no time
    limit, started on battery as well, never a second copy."""
    folder = ntpath.dirname(exe)
    return f'''<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts WhisperNib at logon with highest privileges. Set in WhisperNib's settings; turn it off there.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <WorkingDirectory>{escape(folder)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
'''


def _no_window():
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def task_exists(name, run=subprocess.run):
    """Whether the task `name` exists (schtasks /Query, which needs no elevation)."""
    done = run(['schtasks', '/Query', '/TN', name], capture_output=True,
               creationflags=_no_window())
    return done.returncode == 0


def create_task(exe, system, environ=None, folder=None):
    """Register the logon task (one UAC prompt). Returns schtasks' exit code; raises OSError with
    winerror ERROR_CANCELLED when the user said no."""
    environ = os.environ if environ is None else environ
    fd, path = tempfile.mkstemp(prefix='whispernib-task-', suffix='.xml', dir=folder)
    try:
        with os.fdopen(fd, 'w', encoding='utf-16') as f:
            f.write(task_xml(exe, user_id(environ)))
        return system.run_elevated('schtasks.exe', subprocess.list2cmdline(
            ['/Create', '/TN', task_name(environ), '/XML', path, '/F']))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def delete_task(system, environ=None):
    """Remove the logon task (one UAC prompt). Returns schtasks' exit code."""
    return system.run_elevated('schtasks.exe', subprocess.list2cmdline(
        ['/Delete', '/TN', task_name(environ), '/F']))


# -- the restart --------------------------------------------------------------------------------------

def wants_elevation(exe, own_elevated, task_on, winreg=None):
    """Whether the next start should run as administrator: the layer asks for it, or this process
    runs elevated and the logon task (which made it so) is on."""
    return layer_set(exe, winreg) or (own_elevated and task_on)


def _without(word, value):
    """The words of a layer value but `word`, in any case, as Windows reads them."""
    return [w for w in value.split() if w.upper() != word.upper()]


def _drop_override(environ):
    """Take our own word out of the variable, and the RunAsAdmin that Windows put beside it for the layer in
    the registry (#486): inherited, that one would ask again after the setting was switched off, and while it
    is on Windows adds it at the next start by itself. Other words are the user's and stay; without our own
    nothing is touched."""
    value = environ.get(COMPAT_ENV) or ''
    others = _without(RUN_AS_INVOKER, value)
    if len(others) == len(value.split()):
        return
    others = _without(LAYER, ' '.join(others))
    if others:
        environ[COMPAT_ENV] = ' '.join(others)
    else:
        del environ[COMPAT_ENV]


def relaunch(exe, args, system, winreg=None, task_on=False, cwd=None, environ=None,
             popen=subprocess.Popen):
    """Start `exe` with `args` again, elevated or not as the settings now ask (module docstring).
    Returns how: 'shell', 'unelevated' or 'invoker' (UAC refused: started without elevation)."""
    environ = os.environ if environ is None else environ
    _drop_override(environ)         # from an earlier refusal; not again
    params = subprocess.list2cmdline(args)
    own = bool(system.own_elevated())
    if own and not wants_elevation(exe, own, task_on, winreg):
        try:
            system.start_unelevated(exe, params, cwd)
            return 'unelevated'
        except OSError as error:
            _log.warning('starting without elevation failed (%s); starting through the shell', error)
    try:
        system.shell_execute(exe, params, cwd)
        return 'shell'
    except OSError as error:
        if getattr(error, 'winerror', None) != ERROR_CANCELLED:
            raise
    _log.info('the UAC prompt was refused; starting without elevation')
    env = dict(environ)
    # the user's own words go on; RunAsAdmin would ask for what was just refused
    env[COMPAT_ENV] = ' '.join([RUN_AS_INVOKER, *_without(LAYER, env.get(COMPAT_ENV) or '')])
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    popen([exe, *args], env=env, cwd=cwd, creationflags=flags, close_fds=True)
    return 'invoker'


def start_again(args, exe=None, system=None, winreg=None, run=None):
    """relaunch() of this program, with the logon task read from schtasks: the restart from the
    settings (main.py), and after an update that never began (updater.py, #211). True when it
    started; False without the Win32 calls or when the start failed, which is printed."""
    system = system if system is not None else default_system()
    if system is None:
        return False
    try:
        task_on = task_exists(task_name(), run or subprocess.run)
    except OSError:
        task_on = False
    try:
        how = relaunch(exe or sys.executable, args, system, winreg=winreg, task_on=task_on)
    except OSError as error:
        print(f'Restart: starting through the shell failed: {error!r}')
        return False
    print(f'Restart: started again ({how})')
    return True


class StartedProcess:
    """A process that the shell started, as subprocess.Popen shows one: `pid` and `poll()`. The
    handle is kept until this process ends."""

    def __init__(self, handle, pid, exit_code):
        self.pid, self._handle, self._exit_code = pid, handle, exit_code

    def poll(self):
        return self._exit_code(self._handle)


# -- the Win32 calls --------------------------------------------------------------------------------

class _Win32:
    """The Windows calls this module makes (Windows only)."""

    TOKEN_QUERY = 0x0008
    TOKEN_DUPLICATE = 0x0002
    TOKEN_ASSIGN_PRIMARY = 0x0001
    TOKEN_ADJUST_DEFAULT = 0x0080
    TOKEN_ADJUST_SESSIONID = 0x0100
    TOKEN_ELEVATION_TYPE = 18
    TOKEN_ELEVATION = 20
    PROCESS_QUERY_INFORMATION = 0x0400
    SECURITY_IMPERSONATION = 2
    TOKEN_PRIMARY = 1
    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SEE_MASK_NOASYNC = 0x00000100
    SEE_MASK_FLAG_NO_UI = 0x00000400
    SW_HIDE = 0
    SW_SHOWNORMAL = 1
    INFINITE = 0xFFFFFFFF
    WAIT_TIMEOUT = 0x102

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self._c = ctypes
        self._w = wintypes

        class SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [('cbSize', wintypes.DWORD), ('fMask', ctypes.c_ulong),
                        ('hwnd', wintypes.HWND), ('lpVerb', wintypes.LPCWSTR),
                        ('lpFile', wintypes.LPCWSTR), ('lpParameters', wintypes.LPCWSTR),
                        ('lpDirectory', wintypes.LPCWSTR), ('nShow', ctypes.c_int),
                        ('hInstApp', wintypes.HINSTANCE), ('lpIDList', ctypes.c_void_p),
                        ('lpClass', wintypes.LPCWSTR), ('hkeyClass', wintypes.HKEY),
                        ('dwHotKey', wintypes.DWORD), ('hIconOrMonitor', wintypes.HANDLE),
                        ('hProcess', wintypes.HANDLE)]

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('lpReserved', wintypes.LPWSTR),
                        ('lpDesktop', wintypes.LPWSTR), ('lpTitle', wintypes.LPWSTR),
                        ('dwX', wintypes.DWORD), ('dwY', wintypes.DWORD),
                        ('dwXSize', wintypes.DWORD), ('dwYSize', wintypes.DWORD),
                        ('dwXCountChars', wintypes.DWORD), ('dwYCountChars', wintypes.DWORD),
                        ('dwFillAttribute', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                        ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD),
                        ('lpReserved2', ctypes.c_void_p), ('hStdInput', wintypes.HANDLE),
                        ('hStdOutput', wintypes.HANDLE), ('hStdError', wintypes.HANDLE)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [('hProcess', wintypes.HANDLE), ('hThread', wintypes.HANDLE),
                        ('dwProcessId', wintypes.DWORD), ('dwThreadId', wintypes.DWORD)]

        self.SHELLEXECUTEINFOW = SHELLEXECUTEINFOW
        self.STARTUPINFOW = STARTUPINFOW
        self.PROCESS_INFORMATION = PROCESS_INFORMATION
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        a = ctypes.WinDLL('advapi32', use_last_error=True)
        s = ctypes.WinDLL('shell32', use_last_error=True)
        u = ctypes.WinDLL('user32', use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.WaitForSingleObject.restype = wintypes.DWORD
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetProcessId.argtypes = [wintypes.HANDLE]
        k.GetProcessId.restype = wintypes.DWORD
        a.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        a.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                          wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        a.DuplicateTokenEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int,
                                       ctypes.c_int, ctypes.POINTER(wintypes.HANDLE)]
        a.CreateProcessWithTokenW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(STARTUPINFOW),
            ctypes.POINTER(PROCESS_INFORMATION)]
        s.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
        s.IsUserAnAdmin.restype = wintypes.BOOL
        u.GetShellWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self._k, self._a, self._s, self._u = k, a, s, u

    def _error(self):
        return self._c.WinError(self._c.get_last_error())

    def _token_dword(self, token_class):
        c, w = self._c, self._w
        token = w.HANDLE()
        if not self._a.OpenProcessToken(self._k.GetCurrentProcess(), self.TOKEN_QUERY, c.byref(token)):
            raise self._error()
        try:
            value, size = w.DWORD(), w.DWORD()
            if not self._a.GetTokenInformation(token, token_class, c.byref(value), c.sizeof(value),
                                               c.byref(size)):
                raise self._error()
            return value.value
        finally:
            self._k.CloseHandle(token)

    def own_elevated(self):
        return bool(self._token_dword(self.TOKEN_ELEVATION))

    def is_admin_account(self):
        """An administrator account: a split token (TokenElevationTypeFull or Limited), or a full
        administrator without UAC's split (IsUserAnAdmin)."""
        if self._token_dword(self.TOKEN_ELEVATION_TYPE) in (2, 3):
            return True
        return bool(self._s.IsUserAnAdmin())

    def _shell_execute(self, verb, exe, params, cwd, show, wait):
        c = self._c
        info = self.SHELLEXECUTEINFOW()
        info.cbSize = c.sizeof(info)
        info.fMask = self.SEE_MASK_NOASYNC | (self.SEE_MASK_NOCLOSEPROCESS if wait else 0)
        info.lpVerb = verb
        info.lpFile = exe
        info.lpParameters = params or None
        info.lpDirectory = cwd
        info.nShow = show
        if not self._s.ShellExecuteExW(c.byref(info)):
            raise self._error()
        return info.hProcess

    def shell_execute(self, exe, params='', cwd=None, verb='open', show=None):
        """Start `exe` as Explorer would (the compatibility layer applies); `verb` 'runas' asks for
        elevation. Returns once it started (after the UAC prompt, if any)."""
        self._shell_execute(verb, exe, params, cwd, self.SW_SHOWNORMAL if show is None else show,
                            wait=False)

    def shell_start(self, exe, params='', cwd=None, verb='open'):
        """shell_execute() that returns the StartedProcess, None when the shell gives no handle."""
        handle = self._shell_execute(verb, exe, params, cwd, self.SW_SHOWNORMAL, wait=True)
        if not handle:
            return None
        return StartedProcess(handle, self._k.GetProcessId(handle), self._exit_code)

    def _exit_code(self, process):
        """The exit code, None while it runs."""
        if self._k.WaitForSingleObject(process, 0) == self.WAIT_TIMEOUT:
            return None
        code = self._w.DWORD()
        if not self._k.GetExitCodeProcess(process, self._c.byref(code)):
            raise self._error()
        return code.value

    def run_elevated(self, exe, params=''):
        """Run `exe` elevated (UAC asks unless this process is elevated), hidden, and wait for it.
        Returns its exit code; OSError(ERROR_CANCELLED) when the user said no."""
        c, w = self._c, self._w
        process = self._shell_execute('runas', exe, params, None, self.SW_HIDE, wait=True)
        if not process:
            raise OSError(0, f'{exe}: no process handle')
        try:
            self._k.WaitForSingleObject(process, self.INFINITE)
            code = w.DWORD()
            if not self._k.GetExitCodeProcess(process, c.byref(code)):
                raise self._error()
            return code.value
        finally:
            self._k.CloseHandle(process)

    def start_unelevated(self, exe, params='', cwd=None):
        """Start `exe` with the desktop shell's token: the user's own, unelevated one. Needs
        SeImpersonatePrivilege, which an elevated administrator has. Returns the process id."""
        c, w = self._c, self._w
        shell = self._u.GetShellWindow()
        if not shell:
            raise OSError(ERROR_FILE_NOT_FOUND, 'no desktop shell window')
        pid = w.DWORD()
        self._u.GetWindowThreadProcessId(shell, c.byref(pid))
        process = self._k.OpenProcess(self.PROCESS_QUERY_INFORMATION, False, pid.value)
        if not process:
            raise self._error()
        token, primary = w.HANDLE(), w.HANDLE()
        try:
            if not self._a.OpenProcessToken(process, self.TOKEN_DUPLICATE, c.byref(token)):
                raise self._error()
            access = (self.TOKEN_QUERY | self.TOKEN_ASSIGN_PRIMARY | self.TOKEN_DUPLICATE
                      | self.TOKEN_ADJUST_DEFAULT | self.TOKEN_ADJUST_SESSIONID)
            if not self._a.DuplicateTokenEx(token, access, None, self.SECURITY_IMPERSONATION,
                                            self.TOKEN_PRIMARY, c.byref(primary)):
                raise self._error()
            startup = self.STARTUPINFOW()
            startup.cb = c.sizeof(startup)
            info = self.PROCESS_INFORMATION()
            command = c.create_unicode_buffer(subprocess.list2cmdline([exe]) + (' ' + params if params else ''))
            if not self._a.CreateProcessWithTokenW(primary, 0, exe, command, 0, None, cwd,
                                                   c.byref(startup), c.byref(info)):
                raise self._error()
            self._k.CloseHandle(info.hThread)
            self._k.CloseHandle(info.hProcess)
            return info.dwProcessId
        finally:
            for handle in (primary, token):
                if handle:
                    self._k.CloseHandle(handle)
            self._k.CloseHandle(process)


def default_system():
    """The real Windows calls on Windows, None elsewhere."""
    return _Win32() if sys.platform == 'win32' else None


def installed_exe(frozen=None, executable=None):
    """The program the settings apply to: this frozen WhisperNib.exe, or None when running from
    source (the layer would then name python.exe)."""
    from whispernib import app_paths
    if not app_paths.is_frozen(frozen):
        return None
    return os.path.abspath(executable or sys.executable)


def portable(exe):
    """Whether `exe` (installed_exe()'s answer, None from source) is the portable version (#475): both
    settings keep its full path, and its folder can be moved or deleted."""
    from whispernib import app_paths
    return exe is not None and app_paths.is_portable(True, exe)
