# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the renamed Windows install (#44 step 3, docs/project-rename-design.md Q3) carries over
from the install it replaced.

The MSI moved the program from

    %LOCALAPPDATA%\\Programs\\WhisperWriter-zhTW\\WhisperWriter.exe
to
    %LOCALAPPDATA%\\Programs\\WhisperNib\\WhisperNib.exe

(an upgrade leaves a small shim at the old path that starts the new one). Windows keys the
per-application GPU choice of Settings > Display > Graphics by the executable's full path, in
HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences: one REG_SZ value per program, named by
its path ("GpuPreference=2;" = high performance). copy_gpu_preferences() gives the new paths
the values the old paths had -- the app and the whisper-server it starts -- with three rules:

- never overwrite: a value the new path already has (the user chose it) is kept;
- never delete: the old values stay where they are;
- at most once per old value: what was copied is remembered under HKCU\\Software\\WhisperNib\\App,
  so a value the user later removes from the new path does not come back at the next start.

Everything is a function of its arguments; `registry` is the small interface WinRegistry
implements with winreg, so the rules are tested on Linux with a dictionary.
"""
import ntpath

GPU_PREFS_KEY = r'Software\Microsoft\DirectX\UserGpuPreferences'
APP_KEY = r'Software\WhisperNib\App'
COPIED_VALUE = 'GpuPreferencesCopied'

LEGACY_INSTALL_DIR_NAME = 'WhisperWriter-zhTW'
LEGACY_EXE_NAME = 'WhisperWriter.exe'
SERVER_RELATIVE = ntpath.join('whisper.cpp', 'whisper-server.exe')


def _key(path):
    """How two value names are compared: Windows paths, case-insensitive, normalised."""
    return ntpath.normcase(ntpath.normpath(path))


def legacy_install_dir(install_dir):
    """The old install folder next to `install_dir` (both under %LOCALAPPDATA%\\Programs)."""
    return ntpath.join(ntpath.dirname(ntpath.normpath(install_dir)), LEGACY_INSTALL_DIR_NAME)


def path_pairs(install_dir, executable):
    """[(old path, new path)] whose GPU preference carries over: the app and its whisper-server.
    Empty when the program still runs from the old folder (nothing was renamed)."""
    old_dir = legacy_install_dir(install_dir)
    if _key(old_dir) == _key(install_dir):
        return []
    return [(ntpath.join(old_dir, LEGACY_EXE_NAME), executable),
            (ntpath.join(old_dir, SERVER_RELATIVE), ntpath.join(install_dir, SERVER_RELATIVE))]


def copy_gpu_preferences(registry, install_dir, executable, log=print):
    """
    Copy the GPU preference of each old path to its new path (see the module docstring).

    Returns [(old, new, outcome)] with outcome 'copied' or 'kept' (the new path had its own
    value); pairs with nothing to do (no old value, or copied before) are left out.
    """
    values = registry.values(GPU_PREFS_KEY)              # {name: (data, type)}
    by_key = {_key(name): name for name in values}
    done = {_key(p) for p in registry.copied()}
    results = []
    newly_done = []
    for old, new in path_pairs(install_dir, executable):
        if _key(old) in done:
            continue
        old_name = by_key.get(_key(old))
        if old_name is None:
            continue
        if _key(new) in by_key:
            outcome = 'kept'
        else:
            data, kind = values[old_name]
            registry.set_value(GPU_PREFS_KEY, new, data, kind)
            outcome = 'copied'
        newly_done.append(old)
        results.append((old, new, outcome))
        log(f'GPU preference of {old} {outcome} for {new}')
    if newly_done:
        registry.set_copied(sorted(set(registry.copied()) | set(newly_done)))
    return results


class WinRegistry:
    """HKEY_CURRENT_USER through winreg (Windows only)."""

    def __init__(self):
        import winreg
        self.winreg = winreg

    def values(self, key):
        w = self.winreg
        out = {}
        try:
            with w.OpenKey(w.HKEY_CURRENT_USER, key) as k:
                i = 0
                while True:
                    try:
                        name, data, kind = w.EnumValue(k, i)
                    except OSError:
                        break
                    out[name] = (data, kind)
                    i += 1
        except FileNotFoundError:
            pass
        return out

    def set_value(self, key, name, data, kind):
        w = self.winreg
        with w.CreateKeyEx(w.HKEY_CURRENT_USER, key, 0, w.KEY_SET_VALUE) as k:
            w.SetValueEx(k, name, 0, kind, data)

    def copied(self):
        w = self.winreg
        try:
            with w.OpenKey(w.HKEY_CURRENT_USER, APP_KEY) as k:
                data, _ = w.QueryValueEx(k, COPIED_VALUE)
        except FileNotFoundError:
            return []
        return list(data) if isinstance(data, (list, tuple)) else []

    def set_copied(self, paths):
        w = self.winreg
        with w.CreateKeyEx(w.HKEY_CURRENT_USER, APP_KEY, 0, w.KEY_SET_VALUE) as k:
            w.SetValueEx(k, COPIED_VALUE, 0, w.REG_MULTI_SZ, list(paths))


def carry_over(install_dir, executable, log=print):
    """At start of the frozen Windows app: copy_gpu_preferences() on the real registry. Never
    raises: a registry problem is logged and the app starts as usual."""
    try:
        return copy_gpu_preferences(WinRegistry(), install_dir, executable, log=log)
    except Exception as e:      # noqa: BLE001 -- a convenience, never a reason not to start
        log(f'GPU preferences not carried over: {e!r}')
        return []
