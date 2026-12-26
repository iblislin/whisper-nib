# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the Windows MSI build (one-folder bundle). See docs/windows-msi.md.
#
#   pyinstaller --noconfirm --clean packaging/windows/whisperwriter.spec \
#       --distpath build/dist --workpath build/pyi
#
# Needs WW_DEFAULT_CONFIG: the path of a file named default-config.yaml, written by
# tools/make_windows_default_config.py, WW_BUILD_INFO and WW_CANDIDATE_MODEL (below). whisper.cpp and the
# speech models are NOT part of this
# bundle; `packaging/windows/ci.py stage` copies them next to the executable afterwards. The
# whisper.cpp folder is the fork's build (build-whispercpp.ps1: v1.9.6 + packaging/whisper.cpp/patches,
# #168): its server ships, the test programs of the patches (whisper-stream-*.exe) are left out by
# `stage`, and nothing of it is a PyInstaller input, so this spec needs no entry for it.
import os

from PyInstaller.utils.hooks import (collect_all, collect_data_files, collect_dynamic_libs,
                                     collect_submodules, copy_metadata)

ROOT = os.path.abspath(os.path.join(SPECPATH, '..', '..'))
SRC = os.path.join(ROOT, 'src')
ASSETS = os.path.join(ROOT, 'assets')
TRANSLATIONS = os.path.join(ROOT, 'translations')
# Qt's own catalogue for the standard texts of its widgets (context menus, ...): inside the
# PySide6 wheel. The layout differs by platform: PySide6/Qt/translations on Linux, but
# PySide6/translations on Windows (the Windows wheel has no Qt/ subdirectory; CI run
# 47557764167 failed on the Linux-only path). Found without importing PySide6 into the spec.
import importlib.util  # noqa: E402
_PYSIDE6 = os.path.dirname(importlib.util.find_spec('PySide6').origin)
_QT_TRANSLATION_DIRS = [os.path.join(_PYSIDE6, 'translations'),
                        os.path.join(_PYSIDE6, 'Qt', 'translations')]
QT_TRANSLATIONS = next((d for d in _QT_TRANSLATION_DIRS
                        if os.path.isfile(os.path.join(d, 'qtbase_zh_TW.qm'))), None)
if QT_TRANSLATIONS is None:
    raise SystemExit('qtbase_zh_TW.qm not found in any of: ' + ', '.join(_QT_TRANSLATION_DIRS))

default_config = os.environ['WW_DEFAULT_CONFIG']
if os.path.basename(default_config) != 'default-config.yaml':
    raise SystemExit('WW_DEFAULT_CONFIG must point at a file named default-config.yaml')
# The version the updater compares against (src/whisperwriter/updater.py), written by ci.py build-info.
build_info = os.environ['WW_BUILD_INFO']
if os.path.basename(build_info) != 'build-info.json':
    raise SystemExit('WW_BUILD_INFO must point at a file named build-info.json')
# The language model of the list of candidates (#275, CC BY-SA 4.0), read next to its module. It is not in git:
# both builds download it by its pin and name the verified file here. Its name is
# homophone_candidates.MODEL_FILE (tests/test_candidate_model.py).
candidate_model = os.environ['WW_CANDIDATE_MODEL']
if not candidate_model.endswith('.ngram') or not os.path.isfile(candidate_model):
    raise SystemExit('WW_CANDIDATE_MODEL must point at the .ngram file of packaging/linux/pins.env')

datas = [
    # (no config_schema.yaml since 0.2.0-rc.4: the schema is src/whisperwriter/config_models.py, code)
    (default_config, '.'),
    (build_info, '.'),
    # the models' recommended settings (0.2.1 #13): model_recommendations.FILE is read next to
    # the module, which is <bundle>/whisperwriter in a frozen build (#18)
    (os.path.join(SRC, 'whisperwriter', 'model_recommendations.yaml'), 'whisperwriter'),
    # the words OpenCC mis-converts, read by postprocess.py when it is imported (next to the module)
    (os.path.join(SRC, 'whisperwriter', 'opencc_builtin_keep.json'), 'whisperwriter'),
    # which characters are Simplified or Traditional only (#303), read by taiwan_script.py likewise
    (os.path.join(SRC, 'whisperwriter', 'opencc_tables.json'), 'whisperwriter'),
    # the pronunciation dictionary of the list of candidates (#373, CC BY-SA 4.0: notices.py has its text)
    (os.path.join(SRC, 'whisperwriter', 'lexicon-1.bin'), 'whisperwriter'),
    (candidate_model, 'whisperwriter'),
    (os.path.join(ASSETS, '*.png'), 'assets'),
    # the completion chime (rc.6 item 14; tools/make_chime.py makes it): audio_player.chime_path
    (os.path.join(ASSETS, 'chime.wav'), 'assets'),
    # the multilingual Whisper tokenizer (MIT, openai/whisper-large-v3-turbo) the token counters
    # use when there is no model cache (rc.6 item 5): prompt_budget.bundled_tokenizer_file
    (os.path.join(ASSETS, 'whisper-tokenizer.json'), 'assets'),
    # the same vocabulary as a table that is searched and not read (#381; tools/make_token_table.py makes it):
    # token_table.shipped
    (os.path.join(ASSETS, 'whisper-tokens.bin'), 'assets'),
    (os.path.join(ASSETS, 'whispernib-logo.ico'), 'assets'),
    # Phosphor Icons (MIT): the SVGs src/whisperwriter/icons.py and the correction popup render at run time,
    # plus the licence notice.
    (os.path.join(ASSETS, 'phosphor', '*.svg'), os.path.join('assets', 'phosphor')),
    (os.path.join(ASSETS, 'phosphor', 'LICENSE'), os.path.join('assets', 'phosphor')),
    # The project's own icons (Apache-2.0, #82): the Santa hat icons.svg_path reads at run time
    # for the REC label's 20-30 December icons; ship their notice with them.
    (os.path.join(ASSETS, 'icons', '*.svg'), os.path.join('assets', 'icons')),
    (os.path.join(ASSETS, 'icons', 'LICENSE'), os.path.join('assets', 'icons')),
    # The app logo (Apache-2.0): logo.svg is read at run time for the indicator's engraved
    # glyph, logo-small.svg (the heavier flat artwork below 33 px) for the tray icon (#77); ship
    # its notice with them.
    (os.path.join(ASSETS, 'logo', 'logo.svg'), os.path.join('assets', 'logo')),
    (os.path.join(ASSETS, 'logo', 'logo-small.svg'), os.path.join('assets', 'logo')),
    (os.path.join(ASSETS, 'logo', 'LICENSE'), os.path.join('assets', 'logo')),
    # The floating label's font while the playful status text is on (#71) and the transcript
    # box's (#89): the whole Iansui-derived Light font, SIL OFL 1.1; rec_indicator loads it at run
    # time. The OFL.txt (upstream notice + the renaming's line) must ship with it.
    (os.path.join(ASSETS, 'fonts', 'WhisperNibLabel-Light.ttf'), os.path.join('assets', 'fonts')),
    (os.path.join(ASSETS, 'fonts', 'OFL.txt'), os.path.join('assets', 'fonts')),
    # The interface translation (rc.4 wave F, src/whisperwriter/i18n.py loads <bundle>/translations): our
    # catalogues, compiled by tools/update_translations.py --release in the workflow, and Qt's
    # zh_TW catalogue for its standard texts.
    (os.path.join(TRANSLATIONS, 'whisperwriter_*.qm'), 'translations'),
    (os.path.join(QT_TRANSLATIONS, 'qtbase_zh_TW.qm'), 'translations'),
]
# The server setup skill (#67): Settings > API saves it as a zip WITHOUT network access
# (skill_export.skill_dir reads <bundle>/server/skill/whisper-server-setup), so the whole folder is
# bundled, file by file (the same relative layout; bytecode is not part of it). The selftest counts
# the files the frozen app finds and CI fails the build unless that equals the repository's
# (selftest.add_skill, ci.check_skill). The personal model training skill (#68, the 修正 page) is
# bundled the same way from tools/gpu-train/skill/whisper-personal-training (skill_export.TRAINING).
SKILL_FOLDERS = (('server', 'skill', 'whisper-server-setup'),
                 ('tools', 'gpu-train', 'skill', 'whisper-personal-training'))
for _relative in SKILL_FOLDERS:
    SKILL_SRC = os.path.join(ROOT, *_relative)
    for _folder, _dirs, _names in os.walk(SKILL_SRC):
        _dirs[:] = sorted(d for d in _dirs if d != '__pycache__')
        for _name in sorted(_names):
            if not _name.endswith('.pyc'):
                datas.append((os.path.join(_folder, _name),
                              os.path.normpath(os.path.join(
                                  *_relative, os.path.relpath(_folder, SKILL_SRC)))))
# OpenCC's dictionaries (.ocd2) and config JSON live inside the package.
datas += collect_data_files('opencc')
binaries = collect_dynamic_libs('opencc')
# The config models (src/whisperwriter/config_models.py) run on pydantic, whose validator core is the
# compiled pydantic_core extension: collect it whole rather than trust import discovery.
# The selftest imports it and CI fails the build if it is missing.
_pc_datas, _pc_binaries, _pc_hidden = collect_all('pydantic_core')
datas += _pc_datas
binaries += _pc_binaries
# fomantic-qt (#16) reads its FQT Latin fonts (Lato as TrueType), Phosphor icons, check-mark font, divider image and flag
# images from files next to its modules (assets/, icons/, noto/): collect them all, and list every
# module as a hidden import (each family imports its own submodule, so none is found by analysis
# until it is adopted). The selftest counts these files in the frozen app and CI fails the build
# if any kind is missing (selftest.add_fomantic, ci.check_fomantic).
datas += collect_data_files('fomantic_qt')
# keyring (#48) finds its backends through the `keyring.backends` entry points of its own
# dist-info. A bundle without that metadata gets the `fail` backend WITHOUT AN ERROR, and the app
# then keeps keys in a 0600 file: the selftest reports the backend class and CI fails the build
# unless it is WinVaultKeyring (smoke-expect.json, ci.check_keyring).
datas += copy_metadata('keyring')

hiddenimports = [
    # imported inside functions or under `if __name__ == '__main__'`
    'whisperwriter.app_paths', 'whisperwriter.selftest', 'whisperwriter.whispercpp_backend',
    'whisperwriter.win_hotkey', 'whisperwriter.win_job', 'whisperwriter.updater',
    # #130: who uses the install folder's files, and what is queued for the next restart
    'whisperwriter.install_files',
    # rc.8 item 7: the --replay debug flag's microphone stand-in (debug_trace imports it lazily)
    'whisperwriter.replay_input',
    # #120: the --trace-cursor flag (main.py imports the trace inside a function); stdlib ctypes only
    'whisperwriter.cursor_trace',
    # 0.2.0: HTTPS verified by the OS (src/whisperwriter/tls.py imports truststore inside a function)
    'whisperwriter.tls', 'truststore',
    # 0.2.1: one WhisperWriter per user (src/whisperwriter/single_instance.py, used from the __main__ path)
    'whisperwriter.single_instance',
    # 0.2.2 #44: the GPU preferences of the old exe paths (imported in the __main__ path)
    'whisperwriter.legacy_install',
    # rc.5 item 22: the model folder, resolution and download (imported inside functions)
    'whisperwriter.models', 'whisperwriter.resumable',
    'whisperwriter.update_ui', 'whisperwriter.key_capture', 'whisperwriter.sound_devices',
    'whisperwriter.whisper_languages', 'whisperwriter.config_models',
    'pydantic', *_pc_hidden,
    # #274: packed model files; zstd (standard library) and its C part are imported inside functions.
    # The selftest packs and unpacks with them and fails without (selftest.add_packed_model).
    'whisperwriter.packed_model', 'compression.zstd', '_zstd',
    # the 「關於」 / 「診斷」 sections of the app window (rc.4 wave E)
    'whisperwriter.app_info', 'whisperwriter.diagnostics',
    # the interface language and translators (rc.4 wave F)
    'whisperwriter.i18n',
    # rc.4 wave E: ui.app_window and ui.window_base replace the removed ui.main_window and
    # ui.base_window
    'whisperwriter.ui.app_window', 'whisperwriter.ui.window_base',
    'whisperwriter.ui.correction_popup', 'whisperwriter.ui.rec_indicator',
    'whisperwriter.ui.settings_window', 'whisperwriter.ui.settings_widgets',
    'whisperwriter.ui.theme',
    'whisperwriter.ui.widgets.table',      # #205: the app's table over fomantic-qt's
    # #16 A2, #207: the app-owned widgets and helpers
    'whisperwriter.ui.tokens', 'whisperwriter.ui.stylesheet', 'whisperwriter.ui.motion',
    'whisperwriter.ui.widgets', 'whisperwriter.ui.widgets.colour',
    'whisperwriter.ui.widgets.fonts', 'whisperwriter.ui.widgets.theme_helpers',
    'whisperwriter.ui.widgets.scrollbar', 'whisperwriter.ui.widgets.icons',
    'whisperwriter.ui.widgets.flow_layout', 'whisperwriter.ui.widgets.waveform',
    'whisperwriter.ui.widgets.list_editor', 'whisperwriter.ui.widgets.chip_editor',
    'whisperwriter.ui.widgets.path_field', 'whisperwriter.ui.widgets.header',
    'whisperwriter.ui.widgets.vertical_tabs', 'whisperwriter.ui.widgets.toggle',
    'whisperwriter.ui.widgets.slider',
    'whisperwriter.ui.widgets.detach', 'whisperwriter.ui.widgets.text_area',
    'whisperwriter.ui.widgets.number_input', 'whisperwriter.ui.widgets.stat_input',
    'whisperwriter.ui.widgets.attached_segment',
    # #16 F4: the form states of the stylesheet inputs and the row of side-by-side fields
    'whisperwriter.ui.widgets.form', 'whisperwriter.ui.widgets.form_state',
    'whisperwriter.ui.widgets.field_row',
    # #16 F3: the dropdown and the text input (fomantic-qt's Dropdown and Input)
    'whisperwriter.ui.widgets.inputs',
    # #16 F2: the buttons, the button groups and the loading button over fomantic-qt's Button
    'whisperwriter.ui.widgets.buttons',
    # #16 F6: every modal (fomantic-qt's Modal) and the rows of the settings upgrade
    'whisperwriter.ui.widgets.modal', 'whisperwriter.ui.widgets.choice_modal',
    # #16 F5 (#202): the progress bars, the reload overlay's dimmer and loader
    'whisperwriter.ui.widgets.tiny_progress', 'whisperwriter.ui.widgets.labelled_progress',
    'whisperwriter.ui.widgets.dimmer', 'whisperwriter.ui.widgets.loader',
    'whisperwriter.ui.widgets.message',
    # rc.5 item 21: the 「狀態」 page and its measurements; psutil is imported inside functions
    'whisperwriter.ui.status_page', 'whisperwriter.resources', 'psutil',
    # rc.6 item 5: the prompt-token counters; `tokenizers` is imported inside a function
    'whisperwriter.prompt_budget', 'tokenizers',
    # icons (QtSvg) and the sounddevice wav player for the correction popup
    'whisperwriter.icons', 'whisperwriter.audio_player', 'PySide6.QtSvg',
    # pynput picks its backend by platform at run time
    'pynput.keyboard._win32', 'pynput.mouse._win32', 'pynput._util.win32',
    'opencc',
    # #16: the widget library, every module (see the comment at collect_data_files above)
    *collect_submodules('fomantic_qt'),
    # #48: sign-in and the credential store. The app's modules are imported inside functions; the
    # Windows backend of keyring is loaded by entry point, and it reaches the Credential Manager
    # through pywin32-ctypes (win32ctypes), neither of which the analysis sees by itself.
    'whisperwriter.credentials', 'whisperwriter.app_sign_in', 'whisperwriter.sign_in_loopback',
    'whisperwriter.key_health', 'whisperwriter.ui.api_account',
    'keyring.backends.Windows', 'win32ctypes.pywin32.pywintypes', 'win32ctypes.pywin32.win32cred',
    'jaraco.classes', 'jaraco.functools', 'jaraco.context', 'more_itertools',
    # #85: the exact replacement of a correction, imported inside functions while the setting is on
    'whisperwriter.accessibility.replacer', 'whisperwriter.accessibility.uia',
    'whisperwriter.accessibility.uia_com', 'comtypes',
]

excludes = [
    # never shipped: a developer's scripts use them, the program does not (#272)
    # (`tokenizers` ships since rc.6 for the prompt-token counters; it imports huggingface_hub
    # only for from_pretrained, which the app never calls, so that stays out)
    'faster_whisper', 'ctranslate2', 'torch', 'onnxruntime', 'av', 'huggingface_hub',
    # Linux-only or unused
    'evdev', 'Xlib', 'tkinter', 'matplotlib', 'IPython',
    # #85: comtypes.client writes the modules it generates into <install folder>\_internal\comtypes\gen.
    # accessibility/uia_com.py does without it; left out, nothing can bring it back unnoticed.
    'comtypes.client', 'comtypes.gen', 'comtypes.server', 'comtypes.test', 'comtypes.tools',
    # The GUI is PySide6 (QtCore, QtGui, QtWidgets, QtNetwork). Never let an unused PySide6
    # module that something imports opportunistically into the bundle. (A second Qt binding
    # cannot get in: the hash-locked requirements.txt installs none, and PyInstaller itself
    # refuses to collect two.)
    'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets', 'PySide6.QtOpenGL',
    'PySide6.QtOpenGLWidgets', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtSql',
    # (QtSvg is NOT excluded: icons are rendered from SVG with QSvgRenderer.)
    'PySide6.QtSvgWidgets', 'PySide6.QtDesigner', 'PySide6.QtUiTools',
    'PySide6.QtHelp', 'PySide6.QtPrintSupport', 'PySide6.QtXml', 'PySide6.QtConcurrent',
    'PySide6.QtDBus', 'PySide6.QtTest',
]

a = Analysis(
    # The script is whisperwriter/main.py itself, run as __main__ exactly as main.py was when it
    # sat at the top of src/ before #18 (sys.argv[0] stays the executable). From source `python -m whisperwriter` runs
    # the same module as __main__ through whisperwriter/__main__.py; the frozen build does not
    # go through runpy. main.py imports only the absolute `whisperwriter.*` names, which the
    # analysis finds through pathex=[SRC].
    [os.path.join(SRC, 'whisperwriter', 'main.py')],
    pathex=[SRC],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    # #130: before PyInstaller's own hooks; the one for setuptools would open base_library.zip for good
    runtime_hooks=[os.path.join(SPECPATH, 'rth_library_closed.py')],
    noarchive=False,
)

# PyInstaller's hooks also collect files the app never loads (unused Qt DLLs and plugins, ...).
# The rules are packaging/windows/bundle_prune.py, tested off Windows in tests/test_windows_ci.py.
import sys  # noqa: E402
sys.path.insert(0, SPECPATH)
import bundle_prune  # noqa: E402

_before = {e[0] for e in a.binaries} | {e[0] for e in a.datas}
a.binaries = [e for e in a.binaries if bundle_prune.keep(e[0])]
a.datas = [e for e in a.datas if bundle_prune.keep(e[0])]
_dropped = sorted(_before - {e[0] for e in a.binaries} - {e[0] for e in a.datas})
print(f'whisperwriter.spec: dropped {len(_dropped)} unused files:', *_dropped, sep='\n  ')

pyz = PYZ(a.pure)

# #44 step 3: the program is WhisperNib.exe (the MSI installs it to Programs\WhisperNib and leaves
# a shim at the old WhisperWriter.exe path, packaging/windows/shim/). Its version resource names
# it in Task Manager and the file's Properties (packaging/windows/exe_version.py).
import json  # noqa: E402
import exe_version  # noqa: E402   (SPECPATH is on sys.path, above)
with open(build_info, encoding='utf-8') as _f:
    _version = json.load(_f)['version']
_version_file = os.path.join(workpath, 'exe-version.txt')
os.makedirs(workpath, exist_ok=True)
with open(_version_file, 'w', encoding='utf-8') as _f:
    _f.write(exe_version.version_text(_version))
APP_NAME = exe_version.PRODUCT

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,              # tray app; output goes to whisperwriter.log in the user data folder
    icon=os.path.join(ASSETS, 'whispernib-logo.ico'),
    version=_version_file,
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name=APP_NAME,
    upx=False,
)
