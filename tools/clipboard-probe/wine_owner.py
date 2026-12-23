# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#278 without Windows: the real win_clipboard.Win32 under Wine, and how long EmptyClipboard takes when
the caller keeps the GIL (as PySide does) or not. Wine is not Windows: it shows that the calls work and that
the deadlock is there; its 5 s are Wine's own limit. windows_owner.py is the probe for Windows.

Wine shares the clipboard with the X server, so give it one of its own, never your desktop's. With the
"embeddable package" of Python for Windows (python.org) in a folder:

    env -u WAYLAND_DISPLAY WINEPREFIX=<a new folder> WINEDEBUG=-all xvfb-run -a \\
        wine <folder>/python.exe wine_owner.py Z:<checkout>/src

Seen on 2026-12-23 (Wine 11.23, Python 3.14.2), 0.4.0-rc.1 and with the repair:

    after a paste, the GIL kept                      5000.5 ms      0.1 ms
    during a loan, the GIL free                         0.1 ms      0.2 ms
    during a loan, the GIL kept                      5000.4 ms   5000.2 ms   (hence clipboard_calls.py)
    our thread waits to open it meanwhile, GIL free    452 ms       2.8 ms
"""
import ctypes
import faulthandler
import sys
import threading
import time
import types

package = types.ModuleType('whisperwriter')         # without the program's own imports
package.__path__ = [sys.argv[1] + '/whisperwriter']
sys.modules['whisperwriter'] = package
from whisperwriter import win_clipboard  # noqa: E402

FREE, KEPT = ctypes.WinDLL('user32'), ctypes.PyDLL('user32')
for library in (FREE, KEPT):
    library.OpenClipboard.argtypes = [ctypes.c_void_p]
FREE.GetClipboardOwner.restype = ctypes.c_void_p


def take(library, before_it=lambda: None):
    """Take the clipboard as another window of this program does; how long it stood, in ms."""
    while not FREE.OpenClipboard(None):
        time.sleep(0.002)
    before_it()
    began = time.perf_counter()
    library.EmptyClipboard()
    took = (time.perf_counter() - began) * 1000
    FREE.CloseClipboard()
    return f'{took:.1f} ms'


faulthandler.dump_traceback_later(60, exit=True)
clipboard = win_clipboard.Clipboard()
clipboard.put('old')
number = clipboard._api.sequence()
print('after put(): owner', FREE.GetClipboardOwner(), '| ours', clipboard.is_owner())
loan = clipboard.lend('new')
print('lent: has an owner', FREE.GetClipboardOwner() is not None, '| ours', loan.ours())
print('given back', loan.give_back(), '| owner', FREE.GetClipboardOwner())
print('after a paste, the GIL kept:', take(KEPT), flush=True)
for name, how in (('free', FREE), ('kept', KEPT)):
    clipboard.put('old')
    clipboard.lend('new')
    print(f'during a loan, the GIL {name}:', take(how), flush=True)

clipboard.put('old')
loan = clipboard.lend('new')


def give_back():
    try:
        print('  (given back over it:', loan.give_back(), end=')\n')
    except win_clipboard.Busy:
        print('  (gave up)')


def let_our_thread_wait():
    thread.start()
    time.sleep(0.05)


thread = threading.Thread(target=give_back)
print('our thread waits to open it meanwhile, GIL free:', take(FREE, let_our_thread_wait), flush=True)
thread.join()
