# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec of the Linux AppImage (one-folder bundle, #33). See docs/linux-appimage.md.
#
#   pyinstaller --noconfirm --clean packaging/linux/whispernib.spec --distpath D --workpath W
#
# The data files, hidden imports and excludes are the Windows spec's own lists: this file runs the
# part of packaging/windows/whisperwriter.spec above its Analysis(...) call and changes only what
# the platform changes. A data file added for Windows is therefore in the AppImage too.
#
# Needs WW_DEFAULT_CONFIG and WW_BUILD_INFO (as the Windows spec) and WW_PORTAUDIO, the
# libportaudio.so.2 that build-native.sh built.
import os
import sys

HERE = SPECPATH
WINDOWS = os.path.join(os.path.dirname(HERE), 'windows')
ANALYSIS = '\na = Analysis('

with open(os.path.join(WINDOWS, 'whisperwriter.spec'), encoding='utf-8') as f:
    _text = f.read()
if _text.count(ANALYSIS) != 1:
    raise SystemExit(f'whisperwriter.spec has {_text.count(ANALYSIS)} Analysis calls, not one')
_shared = {'SPECPATH': WINDOWS, '__name__': 'whisperwriter_spec'}
exec(compile(_text.split(ANALYSIS)[0], 'whisperwriter.spec', 'exec'), _shared)
ROOT, SRC, ASSETS = _shared['ROOT'], _shared['SRC'], _shared['ASSETS']

WINDOWS_ONLY = ('pynput.keyboard._win32', 'pynput.mouse._win32', 'pynput._util.win32',
                'keyring.backends.Windows', 'win32ctypes.pywin32.pywintypes',
                'win32ctypes.pywin32.win32cred')
LINUX_ONLY = (
    'whisperwriter.appimage', 'whisperwriter.pdeathsig',
    'pynput.keyboard._xorg', 'pynput.mouse._xorg', 'pynput._util.xorg',
    # key_listener's Wayland backend and input_simulation import these inside functions
    'evdev', 'Xlib', 'Xlib.display', 'Xlib.keysymdef',
    # the Secret Service backend of keyring, loaded by entry point
    'keyring.backends.SecretService', 'keyring.backends.kwallet', 'keyring.backends.chainer',
    'keyring.backends.fail', 'secretstorage', 'jeepney', 'jeepney.io.blocking',
    # the status page's NVIDIA rows (resources.py); reads the host's libnvidia-ml
    'pynvml',
)
missing = [m for m in WINDOWS_ONLY if m not in _shared['hiddenimports']]
if missing:
    raise SystemExit(f'no longer in whisperwriter.spec, remove them here: {missing}')
hiddenimports = [m for m in _shared['hiddenimports'] if m not in WINDOWS_ONLY] + list(LINUX_ONLY)
excludes = [m for m in _shared['excludes'] if m not in ('evdev', 'Xlib')]

binaries = _shared['binaries'] + [(os.environ['WW_PORTAUDIO'], '.')]

a = Analysis(
    [os.path.join(SRC, 'whisperwriter', 'main.py')],
    pathex=[SRC],
    binaries=binaries,
    datas=_shared['datas'],
    hiddenimports=hiddenimports,
    excludes=excludes,
    runtime_hooks=[os.path.join(HERE, 'rthook_portaudio.py')],
    noarchive=False,
)

sys.path.insert(0, HERE)
import linux_bundle_prune  # noqa: E402

_before = {e[0] for e in a.binaries} | {e[0] for e in a.datas}
a.binaries = linux_bundle_prune.drop_orphans(
    [e for e in a.binaries if linux_bundle_prune.keep(e[0])])
a.datas = [e for e in a.datas if linux_bundle_prune.keep(e[0])]
_dropped = sorted(_before - {e[0] for e in a.binaries} - {e[0] for e in a.datas})
print(f'whispernib.spec: dropped {len(_dropped)} files:', *_dropped, sep='\n  ')

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    # python -u, as PYTHONUNBUFFERED in systemd/whispernib.service: a frozen program ignores that
    # variable, and the log would reach the journal or a file only in blocks
    [('u', None, 'OPTION')],
    exclude_binaries=True,
    name='WhisperNib',
    console=True,       # no windowed mode on Linux: output goes to the terminal or the journal
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name='WhisperNib', upx=False)
