# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the Windows MSI build (one-folder bundle). See docs/windows-msi.md.
#
#   pyinstaller --noconfirm --clean packaging/windows/whisperwriter.spec \
#       --distpath build/dist --workpath build/pyi
#
# Needs WW_DEFAULT_CONFIG: the path of a file named default-config.yaml, written by
# tools/make_windows_default_config.py. whisper.cpp and the models are NOT part of this
# bundle; packaging/windows/stage.ps1 copies them next to the executable afterwards.
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = os.path.abspath(os.path.join(SPECPATH, '..', '..'))
SRC = os.path.join(ROOT, 'src')
ASSETS = os.path.join(ROOT, 'assets')

default_config = os.environ['WW_DEFAULT_CONFIG']
if os.path.basename(default_config) != 'default-config.yaml':
    raise SystemExit('WW_DEFAULT_CONFIG must point at a file named default-config.yaml')
# The version the updater compares against (src/updater.py), written by ci.py build-info.
build_info = os.environ['WW_BUILD_INFO']
if os.path.basename(build_info) != 'build-info.json':
    raise SystemExit('WW_BUILD_INFO must point at a file named build-info.json')
# Optional: the read-only update token, a file named update-token that the workflow writes
# from the WW_UPDATE_TOKEN secret. Without it the updater is disabled ("update token absent").
update_token = os.environ.get('WW_UPDATE_TOKEN_FILE')
if update_token and os.path.basename(update_token) != 'update-token':
    raise SystemExit('WW_UPDATE_TOKEN_FILE must point at a file named update-token')

datas = [
    (os.path.join(SRC, 'config_schema.yaml'), '.'),
    (default_config, '.'),
    (build_info, '.'),
    (os.path.join(ASSETS, '*.png'), 'assets'),
    (os.path.join(ASSETS, 'beep.wav'), 'assets'),
    (os.path.join(ASSETS, 'ww-logo.ico'), 'assets'),
]
if update_token:
    datas.append((update_token, '.'))
# OpenCC's dictionaries (.ocd2) and config JSON live inside the package.
datas += collect_data_files('opencc')
binaries = collect_dynamic_libs('opencc')

hiddenimports = [
    # imported inside functions or under `if __name__ == '__main__'`
    'app_paths', 'selftest', 'whispercpp_backend', 'win_hotkey', 'win_job', 'updater',
    'update_ui',
    # src/ui has no __init__.py (namespace package)
    'ui.base_window', 'ui.correction_popup', 'ui.main_window', 'ui.rec_indicator',
    'ui.settings_window', 'ui.status_window',
    # pynput picks its backend by platform at run time
    'pynput.keyboard._win32', 'pynput.mouse._win32', 'pynput._util.win32',
    'opencc',
]

excludes = [
    # never shipped: the whisper.cpp backend replaces the whole CUDA/CTranslate2 stack
    'faster_whisper', 'ctranslate2', 'torch', 'onnxruntime', 'av', 'huggingface_hub',
    'tokenizers',
    # Linux-only or unused
    'evdev', 'Xlib', 'audioplayer', 'tkinter', 'matplotlib', 'IPython',
]

a = Analysis(
    [os.path.join(SRC, 'main.py')],
    pathex=[SRC],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='WhisperWriter',
    console=False,              # tray app; output goes to %APPDATA%\WhisperWriter\whisperwriter.log
    icon=os.path.join(ASSETS, 'ww-logo.ico'),
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name='WhisperWriter',
    upx=False,
)
