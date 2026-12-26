# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows notification that stays while an update is installed (#250): between the end of this
program and the start of the new one nothing of WhisperNib is on the screen but the installer's
small window, for half a minute.

A tray balloon goes away with the tray icon, so with the process. A toast belongs to the system: it
is shown through the Windows Runtime (`ToastNotificationManager`), called with ctypes, because the
program ships no WinRT package and a script or a helper program looks like malware to an antivirus
(#77). `scenario="reminder"` keeps it on the screen until it is closed; Windows honours
that only for a toast with a button, hence 「關閉」.

- A toast needs an application id (AUMID) that Windows knows. An unpackaged program registers one
  under HKCU\\Software\\Classes\\AppUserModelId. It is registered for the update only, and the first
  start afterwards (`clear_old`) removes it, together with the toast.
- The picture is a COPY of the logo in the updates folder: Windows reads it whenever it likes, and a
  file of the install folder that is being read when msiexec replaces it is left to the next
  restart of Windows (#130).
- Best effort: every failure is logged and nothing else happens; the update goes on. So it does when
  Windows does not answer: the calls are made on a thread of their own, for which the installation
  waits WAIT_S at most. (ShellExecute, which may follow, does not find this module's apartment there
  either.) No Qt here.
"""
import contextlib
import os
import shutil
import sys
import threading
from xml.sax.saxutils import escape, quoteattr

APP_ID = 'WhisperNib.Update'
KEY = 'Software\\Classes\\AppUserModelId\\' + APP_ID
ICON_FILE = 'update-notice.png'

XML_DOCUMENT = 'Windows.Data.Xml.Dom.XmlDocument'
TOAST = 'Windows.UI.Notifications.ToastNotification'
MANAGER = 'Windows.UI.Notifications.ToastNotificationManager'

IID_XML_IO = '{6cd0e74e-ee65-4489-9ebf-ca43e87ba637}'               # IXmlDocumentIO
IID_XML_DOCUMENT = '{f7f3a506-1e87-42d6-bcfb-b8c809fa5494}'         # IXmlDocument
IID_TOAST_FACTORY = '{04124b20-82c6-4229-b109-fd9ed4662b53}'        # IToastNotificationFactory
IID_MANAGER = '{50ac103f-d235-4598-bbef-98fe4d1a3ad4}'              # ...ManagerStatics
IID_MANAGER_2 = '{7ab93c52-0e48-4750-ba9d-1a4113981847}'            # ...ManagerStatics2

# The place of each method in its interface's table; 0-2 are IUnknown, 3-5 IInspectable.
QUERY_INTERFACE, RELEASE = 0, 2
LOAD_XML = 6                        # IXmlDocumentIO
CREATE_TOAST = 6                    # IToastNotificationFactory
CREATE_NOTIFIER_WITH_ID = 7         # IToastNotificationManagerStatics
GET_HISTORY = 6                     # IToastNotificationManagerStatics2
SHOW = 6                            # IToastNotifier
CLEAR_WITH_ID = 12                  # IToastNotificationHistory

RO_INIT_MULTITHREADED = 1

WAIT_S = 3.0        # the engine, the tray icon and the hotkey are gone while the installation waits


def toast_xml(title, text, close):
    """The toast's content. The button is the system's own Dismiss with our word on it: it starts
    nothing (the program is gone)."""
    return (
        '<toast scenario="reminder"><visual><binding template="ToastGeneric">'
        f'<text>{escape(title)}</text><text>{escape(text)}</text></binding></visual>'
        '<actions><action activationType="system" arguments="dismiss" '
        f'content={quoteattr(close)}/></actions><audio silent="true"/></toast>')


class _Runtime:
    """The few Windows Runtime calls, on one thread, between __enter__ and __exit__."""

    def __init__(self):
        import ctypes
        self.c = ctypes
        self.dll = ctypes.WinDLL('combase')
        # restype HRESULT: ctypes raises OSError for a failure
        self.dll.RoInitialize.argtypes = [ctypes.c_uint]
        self.dll.RoInitialize.restype = ctypes.HRESULT
        self.dll.RoUninitialize.argtypes, self.dll.RoUninitialize.restype = [], None
        self.dll.WindowsCreateString.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        self.dll.WindowsCreateString.restype = ctypes.HRESULT
        self.dll.WindowsDeleteString.argtypes = [ctypes.c_void_p]
        self.dll.RoGetActivationFactory.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        self.dll.RoGetActivationFactory.restype = ctypes.HRESULT
        self.dll.RoActivateInstance.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        self.dll.RoActivateInstance.restype = ctypes.HRESULT
        self._objects, self._strings = [], []

    def __enter__(self):
        self.dll.RoInitialize(RO_INIT_MULTITHREADED)
        return self

    def __exit__(self, *_exc):
        for pointer in reversed(self._objects):
            self.call(pointer, RELEASE, result=self.c.c_ulong)
        for string in self._strings:
            self.dll.WindowsDeleteString(string)
        self.dll.RoUninitialize()

    def string(self, text):
        handle = self.c.c_void_p()
        # the length is in UTF-16 units
        self.dll.WindowsCreateString(text, len(text.encode('utf-16-le')) // 2,
                                     self.c.byref(handle))
        self._strings.append(handle)
        return handle

    def iid(self, text):
        guid = (self.c.c_ubyte * 16)()
        import uuid
        guid[:] = uuid.UUID(text).bytes_le
        return guid

    def call(self, pointer, index, *args, result=None):
        table = self.c.cast(pointer, self.c.POINTER(self.c.POINTER(self.c.c_void_p)))[0]
        prototype = self.c.WINFUNCTYPE(result or self.c.HRESULT, self.c.c_void_p,
                                       *[self.c.c_void_p] * len(args))
        return prototype(table[index])(pointer, *args)

    def _out(self, fill):
        pointer = self.c.c_void_p()
        fill(self.c.byref(pointer))
        self._objects.append(pointer)
        return pointer

    def get(self, pointer, index, *args):
        """The object the method returns through its last parameter."""
        return self._out(lambda out: self.call(pointer, index, *args, out))

    def query(self, pointer, iid):
        return self.get(pointer, QUERY_INTERFACE, self.iid(iid))

    def factory(self, name, iid):
        return self._out(lambda out: self.dll.RoGetActivationFactory(
            self.string(name), self.iid(iid), out))

    def new(self, name):
        return self._out(lambda out: self.dll.RoActivateInstance(self.string(name), out))


def _show(xml):
    with _Runtime() as run:
        document = run.new(XML_DOCUMENT)
        run.call(run.query(document, IID_XML_IO), LOAD_XML, run.string(xml))
        toast = run.get(run.factory(TOAST, IID_TOAST_FACTORY), CREATE_TOAST,
                        run.query(document, IID_XML_DOCUMENT))
        notifier = run.get(run.factory(MANAGER, IID_MANAGER), CREATE_NOTIFIER_WITH_ID,
                           run.string(APP_ID))
        run.call(notifier, SHOW, toast)


def _clear():
    with _Runtime() as run:
        history = run.get(run.factory(MANAGER, IID_MANAGER_2), GET_HISTORY)
        run.call(history, CLEAR_WITH_ID, run.string(APP_ID))


def _register(name, icon):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        winreg.SetValueEx(key, 'DisplayName', 0, winreg.REG_SZ, name)
        if icon:
            winreg.SetValueEx(key, 'IconUri', 0, winreg.REG_SZ, icon)


def _registered_icon():
    """The registered picture's path ('' without one), or None when nothing is registered."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            try:
                return winreg.QueryValueEx(key, 'IconUri')[0]
            except OSError:
                return ''
    except OSError:
        return None


def _unregister():
    import winreg
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, KEY)


def _on_windows():
    return sys.platform == 'win32'


def _bounded(work):
    """Run `work()` on a thread of its own and wait WAIT_S for it at most; it ends with the process."""
    thread = threading.Thread(target=work, name='update-notice', daemon=True)
    thread.start()
    thread.join(WAIT_S)
    if thread.is_alive():
        print(f'updater: Windows did not answer for the notification in {WAIT_S:.0f} s; going on without')


class Notice:
    """The notification of one update. `folder` keeps the copy of the picture. show() and clear()
    are called on the installation's worker thread, and come back in any case."""

    def __init__(self, title, text, close, folder):
        self.title, self.text, self.close, self.folder = title, text, close, folder

    def show(self):
        if _on_windows():
            _bounded(self._show)

    def _show(self):
        try:
            _register('WhisperNib', self._copy_icon())
            _show(toast_xml(self.title, self.text, self.close))
        except Exception as error:      # noqa: BLE001 -- best effort (module docstring)
            print(f'updater: no notification: {type(error).__name__}: {error}')

    def _copy_icon(self):
        from whisperwriter import app_paths
        target = os.path.join(self.folder, ICON_FILE)
        try:
            shutil.copyfile(os.path.join(app_paths.bundle_dir(), 'assets', 'whispernib-logo.png'),
                            target)
        except OSError:
            return ''                   # Windows shows its default picture
        return target

    def clear(self):
        if _on_windows():
            _bounded(clear)


def clear():
    """Take the notification away, and all that was registered for it. Nothing to do, and next to
    nothing done, when there is none."""
    if not _on_windows():
        return
    try:
        icon = _registered_icon()
        if icon is None:
            return
        try:
            _clear()
        finally:
            _unregister()
            if os.path.basename(icon) == ICON_FILE:
                with contextlib.suppress(OSError):
                    os.remove(icon)
    except Exception as error:          # noqa: BLE001 -- best effort (module docstring)
        print(f'updater: the notification was not removed: {type(error).__name__}: {error}')


def clear_old():
    """At start-up: the notification of the update this program came from. On a thread of its own:
    the system's notification service may be slow to answer after a sign-in."""
    if _on_windows():
        threading.Thread(target=clear, name='update-notice', daemon=True).start()
