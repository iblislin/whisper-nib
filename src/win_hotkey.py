"""
Windows global hotkey for the correction popup (Win+Q).

On Linux the window manager binds a key to `bin/whisper-correct`. Windows shortcut hotkeys
cannot use the Win key, so the app registers Win+Q itself with RegisterHotKey. Explorer
owns Win+Q (Search) and RegisterHotKey fails while it does; the user frees it with

    reg add HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\Advanced /v DisabledHotkeys /t REG_SZ /d Q /f

and an Explorer restart. Receiving WM_HOTKEY also grants this process the right to take the
foreground, so the popup comes to the front.
"""
import ctypes
from ctypes import wintypes

from PyQt5.QtCore import QAbstractNativeEventFilter

MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x5757  # any id unique within this thread
VK_Q = 0x51


class WinHotkey(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback
        self.registered = False

    def register(self, app):
        """Register Win+Q on the GUI thread; return False if something else holds it."""
        app.installNativeEventFilter(self)
        # hwnd NULL posts WM_HOTKEY to this thread's queue, which Qt's dispatcher reads.
        self.registered = bool(ctypes.windll.user32.RegisterHotKey(
            None, HOTKEY_ID, MOD_WIN | MOD_NOREPEAT, VK_Q))
        return self.registered

    def unregister(self):
        if self.registered:
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
            self.registered = False

    def nativeEventFilter(self, event_type, message):
        if event_type == b'windows_generic_MSG':
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.callback()
                return True, 0
        return False, 0
