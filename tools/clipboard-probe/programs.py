#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#256, Windows test machines: programs that are awkward with the clipboard. ctypes only.

  programs.py reader --delay MS [--null]
      a window whose Ctrl+V reads the clipboard only MS milliseconds later, as Word does while it is
      busy. Its title is `clipboard-probe reader:` and then what it has pasted so far. --null opens
      the clipboard without naming a window, so that nobody can tell who reads.
  programs.py holder --hold MS [--wait MS]
      keeps the clipboard open for MS milliseconds, --wait after every change of it, as a clipboard
      manager does. Title `clipboard-probe holder`; it never becomes the window in front.

  programs.py manager --wait MS [--null]
      reads the text MS milliseconds after every change of the clipboard, as a clipboard manager or a
      translator does, and forgets it. Run it with a copy of pythonw.exe under another name: a program of
      the same file as the target counts as the target.

  programs.py owner --after MS [--busy]
      copies a picture and a text (`OWNER`), and hands the picture over only MS milliseconds after
      somebody asks for it, as a program that fetches it over the network does. --busy: until then its
      thread answers nothing at all, as a program that hangs.

Close the window, or end the process, to stop. Neither writes what it reads anywhere but into its
own title.
"""
import argparse
import ctypes
import struct
import time
from ctypes import wintypes as W

user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
WM_DESTROY, WM_KEYDOWN, WM_TIMER, WM_CLIPBOARDUPDATE = 0x2, 0x100, 0x113, 0x31D
WM_RENDERFORMAT = 0x305
VK_CONTROL, CF_DIB, CF_UNICODETEXT = 0x11, 8, 13


class WNDCLASS(ctypes.Structure):
    _fields_ = [('style', W.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', ctypes.c_int),
                ('cbWndExtra', ctypes.c_int), ('hInstance', W.HINSTANCE), ('hIcon', W.HICON),
                ('hCursor', W.HANDLE), ('hbrBackground', W.HBRUSH), ('lpszMenuName', W.LPCWSTR),
                ('lpszClassName', W.LPCWSTR)]


user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.CreateWindowExW.restype = W.HWND
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD] + [ctypes.c_int] * 4 + [
    W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.GetKeyState.restype = ctypes.c_short         # the sign says whether the key is down
user32.SetTimer.argtypes = [W.HWND, ctypes.c_size_t, W.UINT, ctypes.c_void_p]
user32.KillTimer.argtypes = [W.HWND, ctypes.c_size_t]
user32.OpenClipboard.argtypes = user32.AddClipboardFormatListener.argtypes = [W.HWND]
user32.GetClipboardData.restype = W.HANDLE
user32.SetClipboardData.argtypes = [W.UINT, ctypes.c_void_p]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [W.UINT, ctypes.c_size_t]
user32.SetWindowTextW.argtypes = [W.HWND, W.LPCWSTR]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GetModuleHandleW.restype = W.HMODULE
kernel32.GetModuleHandleW.argtypes = [W.LPCWSTR]

READER, HOLDER, MANAGER = 'clipboard-probe reader:', 'clipboard-probe holder', 'clipboard-probe manager'
OWNER = 'clipboard-probe owner'


def run(title, handle, visible):
    """A window with `handle(window, message, wparam)`; returns when it is closed."""
    def procedure(window, message, wparam, lparam):
        if message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        if handle(window, message, wparam):
            return 0
        return user32.DefWindowProcW(window, message, wparam, lparam)

    keep = WNDPROC(procedure)
    instance = kernel32.GetModuleHandleW(None)
    kind = WNDCLASS(lpfnWndProc=keep, hInstance=instance, lpszClassName='ClipboardProbe',
                    hbrBackground=6)
    user32.RegisterClassW(ctypes.byref(kind))
    style = 0x10CF0000 if visible else 0            # WS_OVERLAPPEDWINDOW | WS_VISIBLE
    window = user32.CreateWindowExW(0, 'ClipboardProbe', title, style, 100, 100, 700, 200, None, None,
                                    instance, None)
    handle(window, None, 0)
    message = W.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(message))
        user32.DispatchMessageW(ctypes.byref(message))


def read_text(window):
    """The clipboard's text; '<busy>' when it cannot be opened: like Notepad, no second try."""
    if not user32.OpenClipboard(window):
        return '<busy>'
    try:
        data = user32.GetClipboardData(CF_UNICODETEXT)
        place = kernel32.GlobalLock(data) if data else None
        if not place:
            return '<nothing>'
        try:
            return ctypes.wstring_at(place)
        finally:
            kernel32.GlobalUnlock(data)
    finally:
        user32.CloseClipboard()


def reader(options):
    pasted = []

    def handle(window, message, wparam):
        if message == WM_KEYDOWN and wparam == ord('V') and user32.GetKeyState(VK_CONTROL) < 0:
            user32.SetTimer(window, 1, max(1, options.delay), None)
            return True
        if message == WM_KEYDOWN and wparam == 0x2E:            # Delete: start again
            pasted.clear()
            user32.SetWindowTextW(window, READER)
            return True
        if message == WM_TIMER:
            user32.KillTimer(window, 1)
            pasted.append(read_text(None if options.null else window))
            user32.SetWindowTextW(window, READER + ''.join(pasted))
            return True
        return False

    run(READER, handle, visible=True)


def holder(options):
    def hold(window):
        if user32.OpenClipboard(window):
            time.sleep(options.hold / 1000)
            user32.CloseClipboard()

    after_every_change(options.wait, hold, HOLDER)


def manager(options):
    after_every_change(options.wait, lambda window: read_text(None if options.null else window), MANAGER)


def after_every_change(wait, do, title):
    def handle(window, message, wparam):
        if message is None:
            user32.AddClipboardFormatListener(window)
        elif message == WM_CLIPBOARDUPDATE:
            user32.SetTimer(window, 1, max(1, wait), None)
        elif message == WM_TIMER:
            user32.KillTimer(window, 1)
            do(window)
            return True
        return False

    run(title, handle, visible=False)


def owner(options):
    def put(number, data):
        handle = kernel32.GlobalAlloc(2, len(data))         # GMEM_MOVEABLE
        ctypes.memmove(kernel32.GlobalLock(handle), data, len(data))
        kernel32.GlobalUnlock(handle)
        user32.SetClipboardData(number, handle)

    def handle(window, message, wparam):
        if message is None:
            while not user32.OpenClipboard(window):
                time.sleep(0.01)
            user32.EmptyClipboard()
            user32.SetClipboardData(CF_DIB, None)
            put(CF_UNICODETEXT, 'OWNER\0'.encode('utf-16-le'))
            user32.CloseClipboard()
        elif message == WM_RENDERFORMAT and wparam == CF_DIB:
            end, waiting = time.monotonic() + options.after / 1000, W.MSG()
            while time.monotonic() < end:
                if not options.busy:                        # looking for a message answers the sent ones
                    user32.PeekMessageW(ctypes.byref(waiting), None, 0, 0, 0)
                time.sleep(0.005)
            # BITMAPINFOHEADER of 1 x 1 pixel, 24 bits, and the pixel
            put(CF_DIB, struct.pack('<IiiHHIIiiII', 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0) + b'\x01\x02\x03\0')
            return True
        return False

    run(OWNER, handle, visible=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    kinds = parser.add_subparsers(dest='kind', required=True)
    one = kinds.add_parser('reader')
    one.add_argument('--delay', type=int, required=True)
    one.add_argument('--null', action='store_true')
    two = kinds.add_parser('holder')
    two.add_argument('--hold', type=int, required=True)
    two.add_argument('--wait', type=int, default=0)
    three = kinds.add_parser('manager')
    three.add_argument('--wait', type=int, required=True)
    three.add_argument('--null', action='store_true')
    four = kinds.add_parser('owner')
    four.add_argument('--after', type=int, required=True)
    four.add_argument('--busy', action='store_true')
    options = parser.parse_args()
    {'reader': reader, 'holder': holder, 'manager': manager, 'owner': owner}[options.kind](options)


if __name__ == '__main__':
    main()
