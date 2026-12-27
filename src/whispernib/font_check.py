# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Whether Qt, on the REAL platform of this system, loads every font file that the program brings, and
paints a tick (#483: 0.5.0-rc.1 ended on Windows at the first tick, because Qt does not load
fomantic-qt's Checkbox.woff there, and no test saw it: "offscreen" has another font engine).

    WhisperNib.exe --font-check <report.json>       (CI only)

The self-test starts it as a process of its own (`run`): it needs a QApplication, and a paintEvent that
raises can end the process (0xc0000409). So the report is written after each step, and what stands in it
when the process has died says how far it came:

    platform   what Qt runs on: 'windows'
    fonts      {file name: id of addApplicationFont, -1 when Qt does not load it}
    boxes      {'ticked', 'dashed', 'disabled': dark points of the mark that the same box without a mark lacks}
    errors     exceptions that nobody caught, those of a paintEvent above all, which Qt only prints
    step       what was under way; 'done' at the end
"""
import json
import os
import subprocess
import sys
import tempfile

FLAG = '--font-check'
FONT_SUFFIXES = ('.ttf', '.otf', '.ttc', '.woff', '.woff2')
TIMEOUT_S = 60.0
PAINTS = 5              # the process of #483 ended after some paints, not at the first
MARK_IS_BELOW = 160     # lightness: a disabled mark has about 134, the darkest border 178, the box 255


def font_files():
    """Every font file of the program and of fomantic-qt."""
    import fomantic_qt
    from whispernib import app_paths
    found = []
    for root in (os.path.join(app_paths.bundle_dir(), 'assets'),
                 os.path.dirname(os.path.abspath(fomantic_qt.__file__))):
        for folder, _dirs, names in os.walk(root):
            found += [os.path.join(folder, n) for n in names if n.lower().endswith(FONT_SUFFIXES)]
    return sorted(found)


def _dark_points(box):
    """The dark points of the box as grab() paints it, on white. It has no text: only a mark is dark."""
    image = box.grab().toImage()
    return {(x, y) for y in range(image.height()) for x in range(image.width())
            if image.pixelColor(x, y).lightness() < MARK_IS_BELOW}


def _box(state, enabled):
    from PySide6.QtGui import QColor, QPalette
    from whispernib.ui.widgets.checkbox import Checkbox
    box = Checkbox()
    palette = box.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor('white'))
    box.setPalette(palette)
    box.setCheckState(state)
    box.setEnabled(enabled)
    box.resize(box.sizeHint())
    return box


def check(path):
    """All of it, written to `path` after each step."""
    report = {'platform': None, 'fonts': {}, 'boxes': {}, 'errors': [], 'step': 'start'}

    def step(name):
        report['step'] = name
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False)

    def note(kind, value):
        report['errors'].append(f'{getattr(kind, "__name__", kind)}: {value}')
        step(report['step'])

    step('start')
    sys.excepthook = lambda kind, value, _trace: note(kind, value)
    sys.unraisablehook = lambda what: note(what.exc_type, what.exc_value)

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    report['platform'] = app.platformName()
    for font in font_files():
        step(f'font {os.path.basename(font)}')
        report['fonts'][os.path.basename(font)] = QFontDatabase.addApplicationFont(font)
    states = Qt.CheckState
    for name, state, enabled in (('ticked', states.Checked, True), ('dashed', states.PartiallyChecked, True),
                                 ('disabled', states.Checked, False)):
        step(f'box {name}')
        plain, marked = _box(states.Unchecked, enabled), _box(state, enabled)
        for _ in range(PAINTS):
            report['boxes'][name] = len(_dark_points(marked) - _dark_points(plain))
    step('done')


def cli_main(argv):
    check(argv[argv.index(FLAG) + 1])
    return 0


def command():
    """This program again: the exe of a frozen build, `python -m whispernib` from source."""
    from whispernib import app_paths
    return [sys.executable] if app_paths.is_frozen() else [sys.executable, '-m', 'whispernib']


def run(cmd=None, platform='windows', timeout=TIMEOUT_S):
    """The report of a process of its own, with `exit`: its exit code, or what went wrong with it. Never
    raises: without a report there is only `exit`."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'fonts.json')
        try:
            code = subprocess.run([*(cmd or command()), FLAG, path], timeout=timeout, stdin=subprocess.DEVNULL,
                                  env={**os.environ, 'QT_QPA_PLATFORM': platform}).returncode
        except (OSError, subprocess.SubprocessError) as e:
            code = f'{type(e).__name__}: {e}'
        try:
            with open(path, encoding='utf-8') as f:
                report = json.load(f)
        except (OSError, ValueError):
            report = {}
    return {**report, 'exit': code}
