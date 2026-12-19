# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows probe for #159: does a low-level keyboard hook see right Ctrl while some window is in front?

Subcommands (each writes plain text lines into --out, appending):
  hook    install WH_KEYBOARD_LL and log every event (tick, msg, vk, flags, foreground pid)
          --eat: return 1 without calling CallNextHookEx (a hook that does not pass keys on)
  target  a small top-level window titled --title; --swallow drops every Ctrl key message in
          its message loop and window procedure, as Visual Basic or MFC code might
  inject  bring the window titled --title (or of class --cls) to the front, then SendInput
          --n taps of right Ctrl; logs the ticks around it and SendInput's return values
  probe   say whether the foreground window belongs to an elevated process, as seen from this
          process (OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) + TokenElevation)
  whoami  this process's integrity level and elevation

Every process runs until --stop (a file path) exists or --secs pass. Run with pythonw.exe so that
no console window takes the foreground. scenarios.ps1 starts the processes at the integrity levels
each case needs and analyse.py counts what every hook saw; the results are in issue #159.
"""
import argparse
import ctypes
import os
import sys
import time
from ctypes import wintypes as W

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
advapi32 = ctypes.WinDLL('advapi32', use_last_error=True)

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, W.WPARAM, W.LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

WH_KEYBOARD_LL = 13
VK_CONTROL, VK_RCONTROL = 0x11, 0xA3
KEY_MSGS = (0x100, 0x101, 0x104, 0x105)
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x1, 0x2
INPUT_KEYBOARD = 1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x8
TokenElevation, TokenIntegrityLevel = 20, 25


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [('vkCode', W.DWORD), ('scanCode', W.DWORD), ('flags', W.DWORD),
                ('time', W.DWORD), ('dwExtraInfo', ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', W.WORD), ('wScan', W.WORD), ('dwFlags', W.DWORD), ('time', W.DWORD),
                ('dwExtraInfo', ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', W.LONG), ('dy', W.LONG), ('mouseData', W.DWORD), ('dwFlags', W.DWORD),
                ('time', W.DWORD), ('dwExtraInfo', ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [('ki', KEYBDINPUT), ('mi', MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [('type', W.DWORD), ('u', _U)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [('cbSize', W.UINT), ('style', W.UINT), ('lpfnWndProc', WNDPROC),
                ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int), ('hInstance', W.HINSTANCE),
                ('hIcon', W.HICON), ('hCursor', W.HANDLE), ('hbrBackground', W.HBRUSH),
                ('lpszMenuName', W.LPCWSTR), ('lpszClassName', W.LPCWSTR), ('hIconSm', W.HICON)]


class TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', W.DWORD)]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
user32.SetWindowsHookExW.restype = W.HHOOK
user32.CallNextHookEx.argtypes = [W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.CreateWindowExW.restype = W.HWND
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.GetForegroundWindow.restype = W.HWND
user32.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
user32.FindWindowW.restype = W.HWND
user32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
user32.GetWindowThreadProcessId.restype = W.DWORD
user32.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
user32.SetForegroundWindow.argtypes = [W.HWND]
user32.SendInput.argtypes = [W.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.PeekMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
user32.MsgWaitForMultipleObjects.argtypes = [W.DWORD, ctypes.c_void_p, W.BOOL, W.DWORD, W.DWORD]
kernel32.OpenProcess.restype = W.HANDLE
kernel32.GetModuleHandleW.argtypes = [W.LPCWSTR]
kernel32.GetModuleHandleW.restype = W.HMODULE
kernel32.GetCurrentProcess.restype = W.HANDLE
advapi32.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
advapi32.GetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
                                         ctypes.POINTER(W.DWORD)]
advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, W.DWORD]
advapi32.GetSidSubAuthority.restype = ctypes.POINTER(W.DWORD)
kernel32.CloseHandle.argtypes = [W.HANDLE]


class Out:
    def __init__(self, path, tag):
        self.f = open(path, 'a', encoding='utf-8', buffering=1)
        self.tag = tag

    def __call__(self, *words):
        self.f.write(f'{kernel32.GetTickCount()} {self.tag} ' + ' '.join(str(w) for w in words) + '\n')


def fg_pid():
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
    return pid.value


def token_info(token):
    elev = W.DWORD()
    size = W.DWORD()
    ok = advapi32.GetTokenInformation(token, TokenElevation, ctypes.byref(elev), 4, ctypes.byref(size))
    buf = ctypes.create_string_buffer(64)
    il = None
    if advapi32.GetTokenInformation(token, TokenIntegrityLevel, buf, 64, ctypes.byref(size)):
        sid = TOKEN_MANDATORY_LABEL.from_buffer(buf).Sid
        n = advapi32.GetSidSubAuthorityCount(sid)[0]
        il = hex(advapi32.GetSidSubAuthority(sid, n - 1)[0])
    return (elev.value if ok else f'err{ctypes.get_last_error()}'), il


def whoami():
    token = W.HANDLE()
    advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token))
    elev, il = token_info(token)
    kernel32.CloseHandle(token)
    return f'pid={os.getpid()} elevated={elev} integrity={il}'


def probe_pid(pid):
    """What a non-elevated WhisperNib would learn: 'elevated', 'not', or 'denied:<step>:<error>'."""
    process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        return f'denied:OpenProcess:{ctypes.get_last_error()}'
    token = W.HANDLE()
    try:
        if not advapi32.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
            return f'denied:OpenProcessToken:{ctypes.get_last_error()}'
        elev, il = token_info(token)
        kernel32.CloseHandle(token)
        return f'elevation={elev} integrity={il}'
    finally:
        kernel32.CloseHandle(process)


def pump(stop, secs, on_msg=None):
    end = time.monotonic() + secs
    msg = W.MSG()
    while time.monotonic() < end and not (stop and os.path.exists(stop)):
        user32.MsgWaitForMultipleObjects(0, None, False, 100, 0x04FF)
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            if on_msg and on_msg(msg):
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def cmd_hook(a, out):
    out('start', whoami(), 'eat' if a.eat else 'pass')

    @HOOKPROC
    def proc(code, wparam, lparam):
        if code == 0:
            kb = KBDLLHOOKSTRUCT.from_address(lparam)
            out('key', f'time={kb.time} msg={wparam:x} vk={kb.vkCode:x} flags={kb.flags:x} fg={fg_pid()}')
            if a.eat:
                return 1
        return user32.CallNextHookEx(None, code, wparam, lparam)

    hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, proc, kernel32.GetModuleHandleW(None), 0)
    out('hooked', bool(hook), ctypes.get_last_error())
    pump(a.stop, a.secs)
    user32.UnhookWindowsHookEx(hook)
    out('end')


def cmd_target(a, out):
    out('start', whoami(), 'swallow' if a.swallow else 'plain')
    counts = {'seen': 0, 'swallowed': 0}

    def drop(msg):
        if a.swallow and msg.message in KEY_MSGS and msg.wParam in (VK_CONTROL, VK_RCONTROL):
            counts['swallowed'] += 1
            out('loop-swallowed', f'msg={msg.message:x} vk={msg.wParam:x}')
            return True
        return False

    @WNDPROC
    def wndproc(hwnd, msg, wparam, lparam):
        if msg in KEY_MSGS:
            if a.swallow and wparam in (VK_CONTROL, VK_RCONTROL):
                counts['swallowed'] += 1
                out('proc-swallowed', f'msg={msg:x} vk={wparam:x}')
                return 0
            counts['seen'] += 1
            out('proc-key', f'msg={msg:x} vk={wparam:x}')
        if msg == 0x0002:   # WM_DESTROY
            user32.PostQuitMessage(0)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=wndproc, hInstance=hinst,
                     hbrBackground=6, lpszClassName='nib159probe')
    user32.RegisterClassExW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(0, 'nib159probe', a.title, 0x10CF0000, 200, 200, 420, 160,
                                  None, None, hinst, None)
    out('window', bool(hwnd), 'foreground' if user32.GetForegroundWindow() == hwnd else 'background')
    pump(a.stop, a.secs, drop)
    out('end', f"seen={counts['seen']} swallowed={counts['swallowed']}")


def key(vk, up, scan=0x1D):
    i = INPUT(type=INPUT_KEYBOARD)
    extended = KEYEVENTF_EXTENDEDKEY if vk == VK_RCONTROL else 0
    i.u.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=extended | (KEYEVENTF_KEYUP if up else 0))
    return i


def attach_front(hwnd):
    """Share the input state of the foreground thread for a moment, then take the foreground (a
    process the Task Scheduler started may not take it with SetForegroundWindow alone; this fails
    across integrity levels, so a window in front of an elevated one is brought up from an elevated
    process)."""
    fg_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    me = kernel32.GetCurrentThreadId()
    attached = user32.AttachThreadInput(me, fg_thread, True)
    user32.BringWindowToTop(hwnd)
    ok = user32.SetForegroundWindow(hwnd)
    if attached:
        user32.AttachThreadInput(me, fg_thread, False)
    return f'attached={attached} set={ok}'


def alt_front(hwnd):
    """A tap of Alt makes this process the last to have input, which lifts the foreground lock."""
    r = [user32.SendInput(1, ctypes.byref(key(0x12, up, 0)), ctypes.sizeof(INPUT)) for up in (False, True)]
    return f'alt={r} set={user32.SetForegroundWindow(hwnd)}'


def cmd_inject(a, out):
    hwnd = user32.FindWindowW(a.cls, a.title)
    out('start', whoami(), f'hwnd={bool(hwnd)}')
    if not hwnd:
        return
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if user32.GetForegroundWindow() != hwnd:
        ok = user32.SetForegroundWindow(hwnd)
        time.sleep(0.3)
        out('setforeground', ok, ctypes.get_last_error())
    if user32.GetForegroundWindow() != hwnd:
        out('attach', attach_front(hwnd))
        time.sleep(0.3)
    if user32.GetForegroundWindow() != hwnd:
        out('alt', alt_front(hwnd))
        time.sleep(0.3)
    front = user32.GetForegroundWindow() == hwnd
    out('front', front, f'target_pid={pid.value} fg_pid={fg_pid()}')
    if not front or a.n == 0:
        return
    sent = []
    t0 = kernel32.GetTickCount()
    for _ in range(a.n):
        for up in (False, True):
            k = key(VK_RCONTROL, up)
            ctypes.set_last_error(0)
            sent.append((user32.SendInput(1, ctypes.byref(k), ctypes.sizeof(INPUT)), ctypes.get_last_error()))
            time.sleep(0.05)
        time.sleep(0.1)
    time.sleep(0.3)
    out('sent', f'from={t0} to={kernel32.GetTickCount()} n={a.n}',
        'returns=' + ','.join(f'{r}/{e}' for r, e in sent), 'still_front=', user32.GetForegroundWindow() == hwnd)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('cmd', choices=['hook', 'target', 'inject', 'probe', 'whoami'])
    p.add_argument('--out', required=True)
    p.add_argument('--tag', default='-')
    p.add_argument('--stop')
    p.add_argument('--secs', type=float, default=600)
    p.add_argument('--eat', action='store_true')
    p.add_argument('--swallow', action='store_true')
    p.add_argument('--title')
    p.add_argument('--cls')
    p.add_argument('--n', type=int, default=5)
    a = p.parse_args()
    out = Out(a.out, a.tag)
    try:
        if a.cmd == 'hook':
            cmd_hook(a, out)
        elif a.cmd == 'target':
            cmd_target(a, out)
        elif a.cmd == 'inject':
            cmd_inject(a, out)
        elif a.cmd == 'probe':
            pid = fg_pid()
            out('probe', whoami(), f'fg_pid={pid}', probe_pid(pid))
        else:
            out('whoami', whoami())
    except Exception as error:      # the log is the only place a pythonw failure shows
        out('error', repr(error))
        raise


if __name__ == '__main__':
    sys.exit(main())
