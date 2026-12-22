# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Drive the windows of msiexec on the CI runner (#139): list them, read their controls, press real
keys, take screenshots. Standard library only (ctypes), Windows only; used by first_install_ci.py.

What a person sees is what is checked: visible top-level windows of msiexec processes and their
visible child controls, with the name and the state a screen reader is given. Keys go through
keybd_event to the foreground window, so the tab order, the default button and Esc are tested,
not simulated.
"""
import collections
import ctypes
import os
import struct
import subprocess
import time
import zlib

Window = collections.namedtuple('Window', 'hwnd pid cls title')
Control = collections.namedtuple('Control', 'hwnd cls text enabled')

KEYS = {'tab': 0x09, 'enter': 0x0D, 'esc': 0x1B, 'space': 0x20, 'alt': 0x12, 'f4': 0x73}
ROLES = {33: 'List', 40: 'Graphic', 41: 'Text', 43: 'Button', 44: 'CheckBox', 48: 'ProgressBar'}     # MSAA
WM_GETTEXT = 0x000D
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _user32():
    u = ctypes.windll.user32
    u.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
    for name in ('GetWindowTextW', 'GetClassNameW'):
        getattr(u, name).argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    for name in ('IsWindowVisible', 'IsWindowEnabled', 'SetForegroundWindow', 'GetWindowDC'):
        getattr(u, name).argtypes = [ctypes.c_void_p]
    u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u.GetForegroundWindow.restype = ctypes.c_void_p
    return u


def process_name(pid):
    """The exe name of a process, lower case; '' when it cannot be asked."""
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ''
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_uint32(1024)
        if not k.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, buf, ctypes.byref(size)):
            return ''
        return buf.value.rsplit('\\', 1)[-1].lower()
    finally:
        k.CloseHandle(ctypes.c_void_p(handle))


def _enumerate(call):
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    callback = proto(lambda hwnd, _: found.append(hwnd) or 1)
    call(callback)
    return found


def _text_of(u, hwnd):
    # WM_GETTEXT with a timeout: GetWindowText returns nothing for another process's control
    buf = ctypes.create_unicode_buffer(1024)
    done = ctypes.c_size_t()
    u.SendMessageTimeoutW(hwnd, WM_GETTEXT, 1024, ctypes.cast(buf, ctypes.c_void_p), 2, 2000,
                          ctypes.byref(done))
    return buf.value


def _class_of(u, hwnd):
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    return buf.value


def windows(exe='msiexec.exe'):
    """The visible top-level windows of every `exe` process."""
    u = _user32()
    out = []
    for hwnd in _enumerate(lambda cb: u.EnumWindows(cb, None)):
        if not u.IsWindowVisible(hwnd):
            continue
        pid = ctypes.c_uint32()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if exe is None or process_name(pid.value) == exe:
            out.append(Window(hwnd, pid.value, _class_of(u, hwnd), _text_of(u, hwnd)))
    return out


def controls(hwnd):
    """The visible child controls of a window, in z-order (which is the tab order)."""
    u = _user32()
    return [Control(h, _class_of(u, h), _text_of(u, h), bool(u.IsWindowEnabled(h)))
            for h in _enumerate(lambda cb: u.EnumChildWindows(ctypes.c_void_p(hwnd), cb, None))
            if u.IsWindowVisible(h)]


def is_foreground(hwnd):
    return _user32().GetForegroundWindow() == hwnd


def focused_text(hwnd):
    """The text of the control that has the keyboard focus in the window's thread."""
    class GuiThreadInfo(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint32), ('flags', ctypes.c_uint32), ('active', ctypes.c_void_p),
                    ('focus', ctypes.c_void_p), ('capture', ctypes.c_void_p), ('menu', ctypes.c_void_p),
                    ('move', ctypes.c_void_p), ('caret', ctypes.c_void_p), ('rect', ctypes.c_long * 4)]
    u = _user32()
    info = GuiThreadInfo(size=ctypes.sizeof(GuiThreadInfo))
    thread = u.GetWindowThreadProcessId(hwnd, None)
    if not u.GetGUIThreadInfo(thread, ctypes.byref(info)) or not info.focus:
        return None
    return _text_of(u, info.focus)


def to_front(hwnd):
    u = _user32()
    for _ in range(20):
        if u.GetForegroundWindow() == hwnd:
            return True
        # an Alt press lets a background process take the foreground
        u.keybd_event(KEYS['alt'], 0, 0, 0)
        u.keybd_event(KEYS['alt'], 0, 2, 0)
        u.SetForegroundWindow(hwnd)
        time.sleep(0.1)
    return u.GetForegroundWindow() == hwnd


def press(*names):
    """Press keys together ('alt', 'D' is Alt+D), as a keyboard does."""
    u = _user32()
    codes = [KEYS.get(n) or ord(n.upper()) for n in names]
    for code in codes:
        u.keybd_event(code, 0, 0, 0)
    for code in reversed(codes):
        u.keybd_event(code, 0, 2, 0)
    time.sleep(0.3)


class _Variant(ctypes.Structure):
    _fields_ = [('vt', ctypes.c_ushort), ('reserved', ctypes.c_ushort * 3), ('value', ctypes.c_longlong),
                ('more', ctypes.c_longlong)]


def accessible(hwnd):
    """
    What a screen reader gets from one control: {type, name, focus, checked}, through MSAA
    (IAccessible of its client area). For these classic controls UI Automation is a bridge over
    the same object; both were compared on the runner for the ticked and the cleared box (#139).
    .NET's UI Automation client is no use here: it calls every one of them a Pane.
    """
    iid = (ctypes.c_ubyte * 16).from_buffer_copy(                 # IID_IAccessible
        struct.pack('<IHH', 0x618736E0, 0x3C3D, 0x11CF) + bytes.fromhex('810C00AA00389B71'))
    ctypes.windll.ole32.CoInitialize(None)
    obj = ctypes.c_void_p()
    ctypes.oledll.oleacc.AccessibleObjectFromWindow(ctypes.c_void_p(hwnd), ctypes.c_uint32(0xFFFFFFFC),
                                                    ctypes.byref(iid), ctypes.byref(obj))
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    myself = _Variant(vt=3)                                       # VT_I4 CHILDID_SELF

    def ask(slot, out):
        call = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, _Variant, ctypes.c_void_p)(table[slot])
        return call(obj, myself, ctypes.byref(out))
    try:
        name, role, state = ctypes.c_void_p(), _Variant(), _Variant()
        ask(10, name)                                             # get_accName, _accRole, _accState
        ask(13, role)
        ask(14, state)
        text = ctypes.wstring_at(name.value) if name.value else ''
        ctypes.windll.oleaut32.SysFreeString(name)
    finally:
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)        # Release
    return {'type': ROLES.get(role.value, str(role.value)), 'name': text,
            'focus': bool(state.value & 0x4), 'checked': bool(state.value & 0x10)}


def watch(proc, react, shots, label, timeout=300, timeline=None):
    """
    Follow the windows of msiexec until `proc` ends. Every change (a window, or the texts in one)
    is printed and screenshotted as <shots>/<label>-NN.png; react(window, button_texts) is called
    once for each set of buttons a window shows, when all of them have their captions. Returns every (title, class, texts) seen, in order.

    `timeline`, when given, is filled with [state, samples] runs: every consecutive run of equal
    samples (an empty state too) and how many samples it lasted, ending with one sample taken
    after msiexec ended. `seen` forgets order and duration; a window caught while it was being
    built or torn down can be judged only against the sample that follows it (#227).
    """
    seen, last, reacted, n = [], None, set(), 0
    deadline = time.monotonic() + timeout
    while True:
        ended = proc.poll() is not None
        if not ended and time.monotonic() > deadline:
            screenshot(os.path.join(shots, f'{label}-timeout.png'))
            subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)])
            raise TimeoutError(f'{label}: msiexec still runs after {timeout} s; windows seen: {seen}')
        now = []
        for w in windows():
            children = controls(w.hwnd)
            if w.title or children:
                now.append((w, [(c.cls, c.text) for c in children]))
        state = [(w.title, w.cls, tuple(texts)) for w, texts in now]
        if timeline is not None:
            if timeline and timeline[-1][0] == state:
                timeline[-1][1] += 1
            else:
                timeline.append([state, 1])
        if state != last:
            last = state
            seen += [s for s in state if s not in seen]
            if state:
                n += 1
                print(f'  [{label}-{n:02d}] {state}', flush=True)
                time.sleep(0.15)                      # let it paint
                screenshot(os.path.join(shots, f'{label}-{n:02d}.png'))
        for w, texts in now:
            # by its texts too: Windows may give the second page the first one's handle
            key = (w.hwnd, tuple(text for cls, text in texts if cls == 'Button'))
            # a button without a caption: the dialog is still being built. Answering it then
            # closes a page before it was read (#240, the last page on a fresh runner)
            if key[1] and all(key[1]) and key not in reacted:
                reacted.add(key)
                react(w, list(key[1]))
        if ended:
            break                                     # the sample above was taken after it ended
        time.sleep(0.05)
    return seen


def png(width, height, rgb):
    """The bytes of an 8-bit RGB PNG; `rgb` holds the rows from the top."""
    rows = b''.join(b'\0' + rgb[y * width * 3:(y + 1) * width * 3] for y in range(height))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows, 6)) + chunk(b'IEND', b''))


def screenshot(path):
    """The whole screen as a PNG."""
    u, g = _user32(), ctypes.windll.gdi32
    for name in ('CreateCompatibleDC', 'CreateCompatibleBitmap', 'SelectObject'):
        getattr(g, name).restype = ctypes.c_void_p
    u.GetDC.restype = ctypes.c_void_p
    width, height = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    screen = ctypes.c_void_p(u.GetDC(None))
    memory = ctypes.c_void_p(g.CreateCompatibleDC(screen))
    bitmap = ctypes.c_void_p(g.CreateCompatibleBitmap(screen, width, height))
    try:
        g.SelectObject(memory, bitmap)
        g.BitBlt(memory, 0, 0, width, height, screen, 0, 0, 0x40CC0020)      # SRCCOPY | CAPTUREBLT
        # top-down 32-bit BGRX
        header = struct.pack('<IiiHHIIiiII', 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        data = ctypes.create_string_buffer(width * height * 4)
        g.GetDIBits(memory, bitmap, 0, height, data, header, 0)
    finally:
        g.DeleteDC(memory)
        g.DeleteObject(bitmap)
        u.ReleaseDC(None, screen)
    raw = data.raw
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = raw[2::4], raw[1::4], raw[0::4]
    with open(path, 'wb') as f:
        f.write(png(width, height, bytes(rgb)))
