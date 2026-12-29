# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The files of the Windows install folder: who holds them, and what Windows has queued for them at
the next restart (#130; docs/windows-msi.md, "重新開機後打不開").

What happened. Windows Installer moves a DLL or EXE that is in use out of the way and puts the new
one in its place. It cannot do that with a file another program holds OPEN (without
FILE_SHARE_DELETE): it then queues "delete it, then rename TBMxxxx.tmp over it" for the next
restart (PendingFileRenameOperations) and ends with 3010. Nobody takes such an entry back: later
updates replace the file directly and end with 0, and the next restart still puts the OLD file
over the new one. With _internal\\base_library.zip, the standard library of the bundled Python,
that is the end of the program when the two versions have different Pythons.

Who held it: the program itself, for its whole life. importlib.metadata opens every zip on sys.path
to look for *.dist-info and keeps it open in a cache; PyInstaller's run-time hook for setuptools
asks it for a version before main.py runs. It was the only file of the folder held that way. Hence,
in this order:

  leave_library_closed()   the program never keeps the zip open, so an MSI run over a running
                           program replaces everything in place (measured: exit code 0, nothing
                           queued in our folder)
  held_files()             ... nor any other file of the folder: 0.5.0-rc.1 to rc.8 mapped two data
                           files, and an MSI with administrator rights over a program that it had not
                           closed cost both of them at the next restart (#533, shared_file.py)
  wait_until_free()        the in-app update starts msiexec only once no other program uses a
                           file of the folder (Restart Manager, what msiexec itself asks)
  queued_here()            a queued operation on our folder stops the next in-app update
  broken_by_restart()      ... and is warned about when it would stop the program from starting
  repair()                 ... and is made harmless when the user asks for it (#133): the waiting
                           TBMxxxx.tmp gets the bytes of the installed file, so that the restart
                           puts the same content back

Everything here does nothing off Windows. Nothing here needs administrator rights, and nothing
tries to change the queue, which would. Never call the registry or Restart Manager functions, or
repair(), on the GUI thread or during start-up.
"""
import collections
import filecmp
import importlib.util
import ntpath
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import zipfile

LIBRARY = 'base_library.zip'       # PyInstaller's name for the bundled standard library
SESSION_MANAGER_KEY = r'SYSTEM\CurrentControlSet\Control\Session Manager'
QUEUE_VALUES = ('PendingFileRenameOperations', 'PendingFileRenameOperations2')

# One queued operation, as plain Windows paths; target '' means "delete the source".
Operation = collections.namedtuple('Operation', 'source target')


def _on_windows():
    return sys.platform == 'win32'


# --- the program's own handle ---------------------------------------------------------------

def leave_library_closed():
    """
    Keep importlib.metadata from holding base_library.zip open: its search of that one zip is
    answered with "no packages in there", which is true (PyInstaller puts the *.dist-info folders
    next to it). True when done. It has to run before anything asks for a package's metadata, so
    packaging/windows/rth_library_closed.py calls it, ahead of PyInstaller's own run-time hooks.

    The name patched is not a public one; a Python without it leaves things as they are, and the
    selftest's `library_held` then fails the Windows build (ci.check_library_not_held).
    """
    if not (_on_windows() and getattr(sys, 'frozen', False)):
        return False
    return _skip_library(_fast_path())


def _fast_path():
    import importlib.metadata
    return getattr(importlib.metadata, 'FastPath', None)


def _skip_library(fast_path):
    search_zip = getattr(fast_path, 'zip_children', None)
    if search_zip is None:
        return False

    def zip_children(self):
        if ntpath.basename(str(self.root)).lower() == LIBRARY:
            return {}
        return search_zip(self)
    fast_path.zip_children = zip_children
    return True


# --- who uses the files ---------------------------------------------------------------------

def programs_using(files):
    """{pid: name} of the programs that have any of `files` open or loaded, this one included,
    from the Restart Manager, which is what Windows Installer asks too. {} off Windows and when
    it cannot be asked (nobody is blocked because of that)."""
    files = list(files)
    if not _on_windows() or not files:
        return {}
    import ctypes
    from ctypes import wintypes

    class UniqueProcess(ctypes.Structure):
        _fields_ = [('pid', wintypes.DWORD), ('started', wintypes.FILETIME)]

    class ProcessInfo(ctypes.Structure):
        _fields_ = [('process', UniqueProcess), ('name', wintypes.WCHAR * 256),
                    ('service', wintypes.WCHAR * 64), ('kind', ctypes.c_int),
                    ('status', wintypes.ULONG), ('session', wintypes.DWORD),
                    ('restartable', wintypes.BOOL)]

    rm = ctypes.WinDLL('rstrtmgr')
    session = wintypes.DWORD(0)
    key = ctypes.create_unicode_buffer(33)           # CCH_RM_SESSION_KEY + 1
    if rm.RmStartSession(ctypes.byref(session), 0, key):
        return {}
    try:
        names = (wintypes.LPCWSTR * len(files))(*files)
        if rm.RmRegisterResources(session, len(files), names, 0, None, 0, None):
            return {}
        room = 16
        for _ in range(5):                           # the list may grow between two calls
            needed, count = wintypes.UINT(0), wintypes.UINT(room)
            reason = wintypes.DWORD(0)
            found = (ProcessInfo * room)()
            code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), found,
                                ctypes.byref(reason))
            if code == 0:
                return {p.process.pid: p.name for p in found[:count.value]}
            if code != 234:                          # ERROR_MORE_DATA
                return {}
            room = needed.value + 8
        return {}
    finally:
        rm.RmEndSession(session)


def files_in(folder):
    return [os.path.join(where, name) for where, _dirs, names in os.walk(folder) for name in names]


DELETE_ACCESS, SHARE_ALL, OPEN_EXISTING = 0x00010000, 0x7, 3
ERROR_SHARING_VIOLATION = 32


def _move_error(path):
    """What Windows answers when `path` is opened for a move or a deletion: 0, or its error number."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k.CreateFileW(path, DELETE_ACCESS, SHARE_ALL, None, OPEN_EXISTING, 0x80, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error()
    k.CloseHandle(handle)
    return 0


def held_files(folder, move_error=None):
    """The files of `folder` that somebody, this process included, has open without FILE_SHARE_DELETE (#533): the
    ones that Windows Installer cannot move out of the way. A DLL or EXE in use is not among them. Nothing is
    moved. [] off Windows."""
    if move_error is None:
        if not _on_windows():
            return []
        move_error = _move_error
    return [path for path in files_in(folder) if move_error(path) == ERROR_SHARING_VIOLATION]


def own_children(folder):
    """psutil.Process of every process this one started from `folder` (whisper-server, ffmpeg)."""
    import psutil
    found = []
    try:
        children = psutil.Process().children(recursive=True)
    except psutil.Error as e:                        # then they count as other programs
        print(f'install files: could not list our child processes: {type(e).__name__}')
        return found
    for child in children:
        try:
            if _inside(child.exe(), _folder_forms(folder)):
                found.append(child)
        except psutil.Error:                         # gone, or not ours to look at
            pass
    return found


def wait_until_free(folder, timeout, ignore=(), clock=time.monotonic, sleep=time.sleep,
                    on_wait=None):
    """
    Wait until no other program uses a file of `folder`, for at most `timeout` seconds. Returns
    the names of those that still do ([] = free). This process does not count (it ends right after
    msiexec starts, and leave_library_closed() keeps it from holding a file), nor do the pids in
    `ignore`. `on_wait(names)` is called before it waits, and again when the names change.
    """
    if not _on_windows():
        return []
    skip = {os.getpid(), *ignore}
    files = files_in(folder)
    deadline = clock() + timeout
    said = None
    while True:
        left = {pid: name for pid, name in programs_using(files).items() if pid not in skip}
        names = sorted(set(left.values()))
        if not left or clock() >= deadline:
            return names
        if on_wait is not None and names != said:
            said = names
            on_wait(names)
        sleep(0.25)


# --- what is queued for the next restart ------------------------------------------------------

# "\??\C:\x", "!\??\C:\x" (replace an existing target), "*1\??\C:\x" (one of several volumes' lists)
_PREFIX = re.compile(r'^(?:!|\*\d+)*(?:\\\?\?\\|\\\\\?\\)?')


def parse_operations(values):
    """[Operation] from one REG_MULTI_SZ value's strings: source, target, source, target, ...;
    an empty target deletes the source. A last source without its target is a deletion too."""
    strings = [_PREFIX.sub('', text or '') for text in values or ()]
    if len(strings) % 2:
        strings.append('')
    return [Operation(source, target) for source, target in zip(strings[::2], strings[1::2])
            if source]


def read_operations(winreg=None):
    """[Operation] of everything queued for the next restart, in the order Windows applies it; []
    off Windows, and when nothing is queued or it cannot be read. A read needs no rights."""
    if winreg is None:
        if not _on_windows():
            return []
        import winreg
    found = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SESSION_MANAGER_KEY) as key:
            for name in QUEUE_VALUES:
                try:
                    values, _kind = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    continue
                if isinstance(values, (list, tuple)):
                    found += parse_operations(values)
    except OSError as e:
        print(f'install files: could not read what is queued for the restart: {type(e).__name__}')
    return found


def _other_name(path, call):
    """GetLongPathNameW / GetShortPathNameW of an existing path; `path` itself otherwise."""
    if not _on_windows():
        return path
    import ctypes
    buf = ctypes.create_unicode_buffer(32768)
    length = getattr(ctypes.windll.kernel32, call)(path, buf, len(buf))
    return buf.value if 0 < length < len(buf) else path


def _long_name(path):
    """`path` with 8.3 names (C:\\Users\\LONGNA~1\\...) spelled out. The file itself may be gone,
    so the folder is asked when it is."""
    if '~' not in path:
        return path
    full = _other_name(path, 'GetLongPathNameW')
    if full != path:
        return full
    head, tail = ntpath.split(path)
    return ntpath.join(_other_name(head, 'GetLongPathNameW'), tail) if tail else path


def _norm(path):
    return ntpath.normcase(ntpath.normpath(_long_name(path)))


def _folder_forms(folder):
    return {_norm(folder), ntpath.normcase(ntpath.normpath(folder))}


def _inside(path, forms):
    path = _norm(path) if path else ''
    return any(path == form or path.startswith(form.rstrip('\\') + '\\') for form in forms)


def queued_here(operations, folder):
    """The operations that replace, delete or move a file inside `folder`."""
    forms = _folder_forms(folder)
    return [op for op in operations if _inside(op.source, forms) or _inside(op.target, forms)]


def broken_by_restart(operations, folder, rewritten=None):
    """
    The files of `folder` the program would lose or get back in another version at the next
    restart: the queue is played through in its order on paper. Empty when the restart only
    finishes the installed version's own update. `rewritten` ({waiting file: installed file}, see
    repair_plan) asks what would happen if each waiting file held the installed one's bytes.

    The bundled library counts by its Python version, not by its bytes: the running program proves
    that the one in place works, so one of the same Python starts as well, and one of another
    Python does not start at all.
    """
    forms = _folder_forms(folder)
    content, shown, moved = {}, {}, set()    # normalized path -> whose bytes it will hold, or None
    rewritten = {_norm(waiting): installed for waiting, installed in (rewritten or {}).items()}
    for op in queued_here(operations, folder):
        source = _norm(op.source)
        shown.setdefault(source, op.source)
        origin = content.get(source, rewritten.get(source) or (
            op.source if os.path.exists(op.source) else None))
        content[source] = None
        if not op.target:
            continue
        if origin is None:
            continue                         # nothing left to move: Windows skips the entry
        target = _norm(op.target)
        shown.setdefault(target, op.target)
        content[target] = origin
        moved.discard(target)
        if _inside(op.target, forms):
            moved.add(source)                # the installer's temporary file, not a loss
    return [shown[path] for path, origin in content.items()
            if path not in moved and _inside(path, forms) and os.path.exists(shown[path])
            and not _as_good(origin, shown[path])]


def _as_good(origin, path):
    if origin is None:
        return False
    if _norm(origin) == _norm(path):
        return True
    if (ntpath.basename(path).lower() == LIBRARY
            and library_python(origin) == importlib.util.MAGIC_NUMBER):
        return True
    return _same_bytes(origin, path)


def _same_bytes(one, other):
    filecmp.clear_cache()        # it remembers answers by size and time stamp; repair() needs today's
    try:
        return filecmp.cmp(one, other, shallow=False)
    except OSError:
        return False


def library_python(path):
    """The Python version mark (pyc magic) of a base_library.zip, or None when unreadable."""
    try:
        with zipfile.ZipFile(path) as library:
            name = next(n for n in library.namelist() if n.endswith('.pyc'))
            return library.read(name)[:4]
    except (OSError, StopIteration, zipfile.BadZipFile):
        return None


# --- making it harmless before the restart (#133) -----------------------------------------------
#
# The queue belongs to the administrator, but the file it moves over ours (TBMxxxx.tmp) lies in the
# user's own folder. Once that file holds the installed file's bytes, the restart deletes the
# installed file and puts the same content back.
#
# EVERY file that the queue moves onto a broken one is rewritten, not only the last: whether a
# rename succeeds depends on details this module does not model (one without '!' fails when the
# target exists), and with the same bytes in all of them it does not matter which one wins.
#
# What creating a file can do. A queued rename whose waiting file is gone (a cleaning tool took the
# *.tmp) is skipped by Windows, so the delete before it is what breaks the program; putting the
# waiting file back gives the rename its work again, and the repair does that. With ONLY a delete
# queued nothing we create helps: no operation after it would move a copy into place, and adding one
# needs administrator rights. Trying to make the installed file undeletable (read-only, an access
# rule) is not done: whether the session manager, running as SYSTEM, respects it is not documented
# and not tested, and it would get in the way of the next update and the uninstall.

def repair_plan(operations, folder):
    """{waiting file: installed file whose bytes it must hold} that makes the next restart
    harmless, or {} when nothing is broken or not all of it can be repaired (all or nothing: one
    file left broken still stops the program)."""
    landing = _landing(operations, folder)
    plan = {}
    for installed in broken_by_restart(operations, folder):
        for waiting in landing.get(_norm(installed), {}).values():
            if _norm(waiting) == _norm(installed):
                continue                          # moved away and back again
            if not _may_write(waiting, folder) or plan.get(waiting, installed) != installed:
                return {}
            plan[waiting] = installed
    return plan if plan and not broken_by_restart(operations, folder, plan) else {}


def restart_outlook(folder, operations=None):
    """(the files of `folder` the next restart breaks, whether repair() can prevent it), for the
    warning. Files and registry: never on the GUI thread."""
    operations = read_operations() if operations is None else operations
    files = broken_by_restart(operations, folder)
    return files, bool(files and repair_plan(operations, folder))


def _landing(operations, folder):
    """{normalized target: {normalized path: path}} of the files whose bytes reach that target at
    any point of the queue, as if each of them existed."""
    holds, landing = {}, {}
    for op in queued_here(operations, folder):
        source = _norm(op.source)
        origin = holds.get(source, op.source)
        holds[source] = None
        if op.target and origin is not None:
            holds[_norm(op.target)] = origin
            landing.setdefault(_norm(op.target), {})[_norm(origin)] = origin
    return landing


def _may_write(path, folder):
    """Whether `path` is an installer's temporary file of ours (there or missing): *.tmp, which no
    file of the program is, inside `folder`, with no link or other reparse point on the way that
    could lead out of it."""
    forms = _folder_forms(folder)
    if '..' in re.split(r'[\\/]', path) or not path.lower().endswith('.tmp'):
        return False
    where = path
    while _norm(where) not in forms:
        parent = os.path.dirname(where)
        if _is_link(where) or parent == where:    # at the top without meeting `folder`: outside
            return False
        where = parent
    return os.path.isfile(path) or not os.path.lexists(path)


def _is_link(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True                               # cannot tell: leave it alone
    return (stat.S_ISLNK(info.st_mode)
            or bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def repair(folder, read=None):
    """
    Make what Windows has queued for `folder` harmless. True only when the queue, read again
    afterwards, breaks nothing any more.

    Each copy is written beside its waiting file, flushed to the disk (a restart is about to
    follow) and compared with the installed file; only when all copies are good are they put in
    place, one atomic replace each. Until then no waiting file has changed, and one that was
    replaced before a later one failed holds good bytes. Files and registry: never on the GUI
    thread.
    """
    read = read or read_operations
    operations = read()
    if not broken_by_restart(operations, folder):
        return bool(operations)                   # an empty answer may be a failed read
    plan = repair_plan(operations, folder)
    if not plan:
        return False
    copies = {}
    try:
        for waiting, installed in plan.items():
            copies[waiting] = _copy_beside(waiting, installed)
        for waiting, copy in copies.items():
            os.replace(copy, waiting)
            print(f'install files: {ntpath.basename(waiting)} now holds the installed '
                  f'{ntpath.basename(plan[waiting])}')
    except OSError as e:
        print(f'install files: could not repair what is queued for the restart: {type(e).__name__}')
        return False
    finally:
        for copy in copies.values():
            _remove(copy)                         # gone already when it was put in place
    return not broken_by_restart(operations, folder) and not broken_by_restart(read(), folder)


def _copy_beside(waiting, installed):
    """A verified copy of `installed` in the folder of `waiting`; OSError, and nothing left
    behind, when it cannot be made."""
    handle, copy = tempfile.mkstemp(prefix='whispernib-repair-', suffix='.tmp',
                                    dir=os.path.dirname(waiting))
    try:
        with os.fdopen(handle, 'wb') as out, open(installed, 'rb') as source:
            shutil.copyfileobj(source, out)
            out.flush()
            os.fsync(out.fileno())
        if not _same_bytes(copy, installed):
            raise OSError('the copy differs from the installed file')
    except BaseException:
        _remove(copy)
        raise
    return copy


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
