# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every window is themed (ui-design.md, "theme coverage", decided 2026-12-05): no
platform-native widget look may remain inside our windows.

Two checks:

- static: every QWidget class named in the code under src/ is styled by the application
  stylesheet (a rule whose subject is that class or one of its Qt base classes, with no
  property qualifier), is a plain container, is replaced by an app widget (ui/widgets), or is
  on an explicit exception list;
- live: every widget in the live widget tree of each window (settings, main, status,
  correction popup, the eval tool's two windows, and the ui/widgets components) is reached by
  a stylesheet rule -- the app's or one its ancestors set -- matched on its class chain, its
  dynamic properties and its object name, or is a plain container.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_theme_coverage
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import re
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
# the application package (#18): what is walked and what paths are relative to
PACKAGE = os.path.join(SRC, 'whispernib')
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtWidgets  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_theme import themed  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.ui.widgets.checkbox import RowCheck  # noqa: E402
from whispernib.ui.widgets.tiny_progress import TinyProgress  # noqa: E402

# Containers with no look of their own: they show the page / window background.
CONTAINERS = {'QWidget', 'QMainWindow', 'QFrame', 'QStackedWidget', 'QScrollArea', 'QSplitter'}

# Native on purpose (ui-design.md "Allowed native exceptions"): users expect the OS file picker.
# The tray icon is not a QWidget; its QMenu is styled.
NATIVE = {'QFileDialog': 'the OS file picker, native on purpose'}

# Named only inside the ui/widgets component that themes it.
REPLACED = {'QAbstractButton': {'ui/widgets/checkbox.py'}}      # RowCheck (#460)

# Still unstyled, each with the wave that removes it. The test fails when an entry is no
# longer used, so the list cannot go stale.
PENDING = {
    # (empty since rc.4 wave E: QMessageBox call sites use the themed Modal, the updater
    # download a progress bar inside a Modal)
}


# -- the stylesheet as (subject, ancestors) rules ------------------------------------------------

_COMPOUND = re.compile(r'^(?P<type>[A-Za-z_]\w*)?(?P<rest>.*)$')


def parse_compound(text):
    """'QLabel[semanticRole="count"]:disabled' -> ('QLabel', {'semanticRole': 'count'}, None)."""
    text = text.split('::', 1)[0]
    m = _COMPOUND.match(text)
    kind = m.group('type') or ''
    rest = m.group('rest')
    attrs = dict(re.findall(r'\[(\w+)="([^"]*)"\]', rest))
    ident = re.search(r'#([\w-]+)', rest)
    return kind, attrs, ident.group(1) if ident else None


def parse_rules(sheet):
    """[(subject compound, [ancestor compounds])] of a stylesheet; a sheet with no selectors
    at all (a widget's bare declarations) yields [None], meaning 'this widget itself'."""
    sheet = re.sub(r'/\*.*?\*/', '', sheet or '', flags=re.S)
    if sheet.strip() and '{' not in sheet:
        return [None]
    rules = []
    for block in sheet.split('}'):
        if '{' not in block:
            continue
        selectors = block.split('{', 1)[0]
        for selector in selectors.split(','):
            parts = [p for p in re.split(r'\s*>\s*|\s+', selector.strip()) if p]
            if parts:
                rules.append((parse_compound(parts[-1]), [parse_compound(p) for p in parts[:-1]]))
    return rules


def class_chain(widget):
    """Class names from the widget's own (Python or Qt) class up to QObject."""
    names = []
    meta = widget.metaObject()
    while meta is not None:
        names.append(meta.className())
        meta = meta.superClass()
    return names


def _matches(widget, compound):
    kind, attrs, ident = compound
    if kind and kind != '*' and kind not in class_chain(widget):
        return False
    if ident and widget.objectName() != ident:
        return False
    for name, value in attrs.items():
        actual = widget.property(name)
        if isinstance(actual, bool):
            actual = 'true' if actual else 'false'
        if actual is None or str(actual) != value:
            return False
    return True


def _ancestors(widget):
    parent = widget.parentWidget()
    while parent is not None:
        yield parent
        parent = parent.parentWidget()


def styled_by(widget, rules):
    for subject, ancestors in rules:
        if subject is None or not _matches(widget, subject):
            continue
        chain = list(_ancestors(widget))
        if all(any(_matches(a, c) for a in chain) for c in ancestors):
            return True
    return False


def is_styled(widget, app_rules):
    if styled_by(widget, app_rules):
        return True
    for owner in [widget] + list(_ancestors(widget)):
        rules = parse_rules(owner.styleSheet())
        if rules == [None]:
            if owner is widget:
                return True
            continue
        if styled_by(widget, rules):
            return True
    return False


def qt_classes(widget):
    return [n for n in class_chain(widget) if hasattr(QtWidgets, n)]


def is_fomantic(widget):
    """A fomantic_qt widget (or the app's adapter over one) paints itself and takes no QSS, even
    when its Qt base is a button (#198: the toggle is a `QAbstractButton`). So does `RowCheck`, which
    shows pictures of one (#460; tests/test_transcripts_view.py compares the pixels)."""
    return isinstance(widget, RowCheck) or any(c.__module__.startswith('fomantic_qt.') for c in type(widget).__mro__)


def unstyled(windows, app_rules):
    """{qt class: [example object paths]} of widgets in windows that no rule reaches."""
    found = {}
    for name, window in windows.items():
        for widget in [window] + window.findChildren(QWidget):
            classes = qt_classes(widget)
            if not classes or classes[0] in CONTAINERS or is_styled(widget, app_rules):
                continue
            if is_fomantic(widget):
                continue
            found.setdefault(classes[0], []).append(
                f'{name}: {widget.metaObject().className()} {widget.objectName()!r}')
    return found


# -- static scan ----------------------------------------------------------------------------------

def widget_classes_in_code():
    """{QtWidgets QWidget class name: {files}} named in code (not comments or strings)."""
    used = {}
    for root, _dirs, files in os.walk(PACKAGE):
        for file_name in files:
            if not file_name.endswith('.py'):
                continue
            path = os.path.join(root, file_name)
            rel = os.path.relpath(path, PACKAGE).replace(os.sep, '/')
            with open(path, encoding='utf-8') as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Name):
                    name = node.id
                elif isinstance(node, ast.Attribute):
                    name = node.attr
                elif isinstance(node, ast.alias):
                    name = node.name
                else:
                    continue
                cls = getattr(QtWidgets, name, None)
                if isinstance(cls, type) and issubclass(cls, QWidget) and not name.startswith('QAbstract'):
                    used.setdefault(name, set()).add(rel)
    return used


def unqualified_subjects(rules):
    return {subject[0] for subject, _anc in rules if subject and subject[0] and not subject[1]}


class Static(unittest.TestCase):
    def setUp(self):
        self.used = widget_classes_in_code()
        self.subjects = unqualified_subjects(parse_rules(theme.build_stylesheet(17)))

    def test_the_scan_sees_the_code(self):
        # control: classes known to be used are found, a comment-only name is not
        self.assertIn('QPushButton', self.used)
        self.assertIn('QStackedWidget', self.used)
        self.assertIn('QPushButton', self.subjects, 'control: the stylesheet parses')
        self.assertGreater(len(self.used), 10)

    def styled(self, name):
        cls = getattr(QtWidgets, name)
        return any(base.__name__ in self.subjects for base in cls.__mro__
                   if base.__name__.startswith('Q') and base is not QWidget)

    def test_every_widget_class_is_themed_or_listed(self):
        problems = []
        for name, files in sorted(self.used.items()):
            if name in CONTAINERS or name in NATIVE or name in PENDING or self.styled(name):
                continue
            if name in REPLACED and files <= REPLACED[name] | {'ui/stylesheet.py'}:
                continue
            problems.append(f'{name} in {sorted(files)}')
        self.assertEqual(problems, [], 'style it in ui/stylesheet.py, replace it with a '
                                       'ui/widgets component, or list it with a reason')

    def test_pending_entries_are_still_needed(self):
        stale = [name for name in PENDING if name in self.subjects or name not in self.used]
        self.assertEqual(stale, [], 'remove these from PENDING: they are themed or gone')


class Live(unittest.TestCase):
    """The live widget tree of each window, after apply_theme."""

    @classmethod
    def setUpClass(cls):
        cls.addCleanup = cls.addClassCleanup     # for themed() and patched_config()
        themed(cls)
        patched_config(cls)
        cls.app_rules = parse_rules(APP.styleSheet())
        cls.windows = cls.build_windows()
        for window in cls.windows.values():
            window.show()
        APP.processEvents()

    @classmethod
    def tearDownClass(cls):
        for window in cls.windows.values():
            window.hide()
            window.deleteLater()
        # deleteLater() alone waits for an event loop that unittest never runs: flush it now,
        # or every window built here stays alive and each later theme restyle walks it.
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    @classmethod
    def build_windows(cls):
        from whispernib.ui.widgets.number_input import number_with_unit
        from whispernib.ui.widgets.chip_editor import ChipEditor
        from whispernib.ui.widgets.path_field import PathField
        from PySide6.QtWidgets import QVBoxLayout
        from whispernib.ui import correction_popup as cp
        from whispernib.evalset import ui as eval_ui
        from whispernib.ui.app_window import AppWindow
        from whispernib.ui.settings_window import SettingsWindow
        rec_dir = tempfile.mkdtemp(prefix='ww-coverage-')
        script = os.path.join(rec_dir, 'script.txt')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('一句測試用的句子\n')
        # rc.4 wave E: the one window (settings + header + 關於 + 診斷), with the Updates page's
        # question and download in it (#144)
        app_window = AppWindow()
        app_window.diagnostics_page.refresh()
        windows = {
            'settings': SettingsWindow(), 'app window': app_window,
            'correction popup': cp.CorrectionPopup(),
            'eval listen': eval_ui.ListenWindow(rec_dir),
            'eval read': eval_ui.ReadWindow(rec_dir, script),
        }
        modal = QWidget()          # what a modal's content holds (the modal itself is fomantic-qt's)
        column = QVBoxLayout(modal)
        progress = TinyProgress()
        progress.set_percent(40)
        column.addWidget(progress)
        chips = ChipEditor()
        chips.set_text('a, b')
        column.addWidget(chips)
        keys = ChipEditor(keycap=True, adder=False, add_widget=QPushButton('錄製'))
        keys.set_text('ctrl+shift+space')
        column.addWidget(keys)
        column.addWidget(PathField(default_text=lambda: '/tmp'))
        column.addWidget(number_with_unit(0, 10, 1, 5, '秒'))
        windows['ui/widgets components'] = modal
        return windows

    def test_the_matcher_sees_styled_and_unstyled_widgets(self):
        # control: a stylesheet-covered widget passes, a widget no rule names fails
        self.assertTrue(is_styled(QPushButton('x'), self.app_rules))
        self.assertFalse(is_styled(QtWidgets.QCalendarWidget(), self.app_rules))
        self.assertGreater(sum(len(w.findChildren(QWidget)) for w in self.windows.values()), 100)

    def test_a_fomantic_widget_needs_no_rule_but_a_plain_button_base_does(self):
        # stand-ins with the modules of the real classes (a real fomantic_qt widget would freeze
        # the process-wide fomantic-qt configuration); #198: the toggle is a QAbstractButton
        base = type('Checkbox', (QtWidgets.QAbstractButton,), {'__module__': 'fomantic_qt.checkbox'})
        adapter = type('Toggle', (base,), {'__module__': 'whispernib.ui.widgets.toggle'})
        plain = type('Custom', (QtWidgets.QAbstractButton,), {'__module__': 'whispernib.x'})
        host = QWidget()
        self.addCleanup(host.deleteLater)
        adapter(host), plain(host)
        found = unstyled({'host': host}, self.app_rules)
        self.assertEqual(list(found), ['QAbstractButton'])
        self.assertEqual(len(found['QAbstractButton']), 1, found)
        self.assertIn('Custom', found['QAbstractButton'][0])

    def test_every_widget_of_every_window_is_themed(self):
        self.assertEqual(unstyled(self.windows, self.app_rules), {})


if __name__ == '__main__':
    unittest.main()
