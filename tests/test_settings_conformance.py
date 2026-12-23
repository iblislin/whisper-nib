# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 1: the settings form conforms to the rules table of .claude/rules/ui-design.md.

The settings window is built under fake win32 AND linux environments and every setting is
walked: the widget class must be the one the rules table gives for the setting's type and its
EFFECTIVE option count (the options this platform offers: another platform's options are not
there; one whose requirement is missing is greyed, not removed, and counts), the fonts are the
base font, and no length or colour in the settings code is a literal.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_settings_conformance.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import re
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QRect  # noqa: E402
from PySide6.QtGui import QFont, QFontInfo  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView, QApplication, QComboBox, QHeaderView, QLineEdit, QPlainTextEdit,
    QPushButton, QSpinBox, QDoubleSpinBox, QWidget,
)

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter import config_models  # noqa: E402
from whisperwriter import i18n  # noqa: E402
from i18n_support import back_to_source, use_language  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402
from whisperwriter.ui.widgets.buttons import Button, ButtonGroup  # noqa: E402
from whisperwriter.ui.widgets.number_input import DecimalInput, NumberInput  # noqa: E402
from whisperwriter.ui.widgets.attached_segment import AttachedSegment  # noqa: E402
from whisperwriter.ui.widgets.chip_editor import ChipEditor  # noqa: E402
from whisperwriter.ui.widgets.list_editor import ListEditor  # noqa: E402
from whisperwriter.ui.widgets.path_field import PathField  # noqa: E402
from whisperwriter.ui.widgets.text_area import TextArea  # noqa: E402
from whisperwriter.ui.widgets.inputs import Dropdown, EditableDropdown, TextInput  # noqa: E402
from whisperwriter.ui.widgets.slider import LabeledSlider  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter.ui import settings_widgets  # noqa: E402
from whisperwriter.ui.style_cards import StyleCards  # noqa: E402
from whisperwriter.ui.place_button import PlaceButton  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402

ENVIRONMENTS = {
    'win32': config_models.Environment('win32', frozenset({'updater', 'ctranslate2',
                                                           'placed_windows'})),
    'linux (nothing installed)': config_models.Environment(
        'linux', frozenset({'ctranslate2', 'placed_windows'})),
    'linux (all tools)': config_models.Environment(
        'linux', frozenset({'ctranslate2', 'ydotool', 'dotool', 'placed_windows'})),
}


def themed(testcase):
    """Apply the theme to the shared QApplication and undo it after the test, so the other
    test modules in the same run keep Qt's defaults."""
    font, palette, sheet = APP.font(), APP.palette(), APP.styleSheet()

    def restore():
        theme.remove_theme_helpers(APP)
        set_style_sheet(APP, sheet)
        APP.setPalette(palette)
        APP.setFont(font)

    testcase.addCleanup(restore)
    # fomantic-qt's em size is frozen once any of its widgets exists, and an earlier test in the
    # same process may have built one (test_gui_thread_routing before test_max_duration): the
    # configuration is reset first (tests/theme_support.py), so a module passes in any order.
    return apply_theme_fresh(APP)


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so every settings window this helper builds would stay alive and each
    later theme restyle would walk all of them."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def env_window(testcase, environment, **overrides):
    """A settings window on a screen big enough not to cap it: the minimum width the rules
    talk about is the nominal one (the form's MINIMUM_SIZE plus the column of tabs), which a
    small test screen would undercut."""
    patched_config(testcase, **overrides)
    screen = mock.MagicMock()
    screen.availableGeometry.return_value = QRect(0, 0, 1920, 1080)
    with mock.patch.object(sw.QGuiApplication, 'primaryScreen', return_value=screen):
        w = sw.SettingsWindow(environment=environment)
    testcase.addCleanup(dispose, w)
    return w


def offered_options(keys, meta, environment):
    """The options the platform offers for a setting (the rules table counts these)."""
    availability = config_models.option_availability(keys, environment)
    return [o for o in meta['options'] if not availability[o].hidden]


def option_labels(setting, options):
    """{language: [label]} of a setting's options in English and zh-TW."""
    return {language: [sw.option_label(setting.path, setting.meta, o, language) for o in options]
            for language in i18n.LANGUAGES}


def width_of(labels):
    """The width a ButtonGroup of these labels asks for."""
    group = ButtonGroup(labels)
    group.ensurePolished()
    for button in group.buttons:
        button.ensurePolished()
    width = group.sizeHint().width()
    group.deleteLater()
    return width


def nearest_segment(widget):
    """The innermost mode segment (ui.widgets.attached_segment.AttachedSegment) holding `widget`, or None."""
    from whisperwriter.ui.widgets.attached_segment import AttachedSegment
    parent = widget.parentWidget()
    while parent is not None and not isinstance(parent, AttachedSegment):
        parent = parent.parentWidget()
    return parent


def minimum_control_width(testcase, window):
    """The width a stretched control really gets with the window at its minimum width."""
    window.resize(window.minimumSize())
    window.show()
    testcase.addCleanup(window.hide)
    APP.processEvents()
    # a field on the page itself: one inside a mode's attached segment (0.2.1 #59) is narrower
    # by the segment's padding, and the 4-option rule measures the page's control width
    segments = list(getattr(window, 'mode_segments', {}).values())
    widths = [s.field.body.width() for s in window.settings.values()
              if s.kind in ('dropdown', 'line_edit', 'textarea') and s.field.body.width() > 0
              and not any(segment.isAncestorOf(s.field) for segment in segments)]
    return min(widths)


class WidgetKindRules(unittest.TestCase):
    """Every setting gets the widget the rules table names, on every platform."""

    def expected(self, setting, environment):
        meta = setting.meta
        keys = tuple(setting.path.split('.'))
        kind = meta['type']
        if kind == 'bool':
            # 0.2.1 #59: a bool that switches a mode is two attached buttons
            return (ButtonGroup,) if meta.get('mode_switch') else (Toggle,)
        unit = (meta.get('suffix') or '').strip()
        if kind == 'place':
            return (PlaceButton,)          # #254: the button 「調整位置」
        if kind == 'int' and meta.get('slider'):
            return (LabeledSlider,)       # #10: a percentage judged by eye between hard bounds
        if kind == 'int':
            return (NumberInput,)      # a unit is its right label
        if kind == 'float':
            return (DecimalInput,)
        if meta.get('list') == 'hotkeys':
            return (settings_widgets.HotkeyListEditor,)
        if meta.get('list'):
            return (ChipEditor, ListEditor)
        if meta.get('hotkey'):
            return (settings_widgets.WinHotkeyInput,)
        if meta.get('options_from') == 'sound_devices':
            return (settings_widgets.SoundDeviceInput,)
        if meta.get('options_from'):
            return (Dropdown,)
        if meta.get('style_cards'):
            return (StyleCards,)       # #255: chosen by a moving picture
        if 'options' in meta:
            # #51: options that follow another setting (`option_when`) are counted per value
            # of it; one kind must hold for every value (one list without option_when)
            states = config_models.option_states(keys, environment)
            if len(states) == 1:     # cross-check: the same count as the platform rule alone
                self.assertEqual(states[0], offered_options(keys, meta, environment))
            largest = max(len(state) for state in states)
            if largest < 4:
                return (ButtonGroup,)
            if largest == 4:
                # one kind must hold for every value of the other setting: the intersection of
                # what each four-option state allows
                allowed = set((ButtonGroup, Dropdown))
                for state in states:
                    if len(state) == 4:
                        allowed &= set(self.four_option_kinds(setting, state))
                self.assertTrue(allowed, 'no one widget kind fits every state')
                return tuple(kind for kind in (ButtonGroup, Dropdown) if kind in allowed)
            return (Dropdown,)
        if meta.get('suggestions'):
            return (EditableDropdown,)
        if meta.get('rows'):
            return (TextArea,)
        if meta.get('path'):
            return (PathField,)
        return (TextInput,)

    def four_option_kinds(self, setting, options):
        """The 4-option exception: a button group when the labels fit one row at the minimum
        window width in every language, else a dropdown. Two budgets bound the answer. The one
        measured on a real window at that width (`self.budget`, per segment) is what the control
        truly gets: wider than that must be a dropdown. The window decides BEFORE it is laid out,
        from `control_width_at_minimum()` less its segments' padding, which is a deliberate
        estimate and is smaller than the measured width (15 px on this form, with the platform's
        font and with Lato alike): narrower than THAT must be a button group, and a label set
        between the two may go either way, since both answers fit (#50: Lato puts the compute
        type's labels, 403 px, into that band, 396 < 403 <= 411, where the platform's font gave
        424 and a plain dropdown)."""
        measured = self.budgets.get(nearest_segment(setting.field), self.budget)
        window = self.window
        depth = 0
        parent = setting.field.parentWidget()
        while parent is not None:
            depth += isinstance(parent, AttachedSegment)
            parent = parent.parentWidget()
        estimate = window.control_width_at_minimum() - depth * window.segment_overhead()
        widest = max(width_of(labels) for labels in option_labels(setting, options).values())
        if widest <= estimate:
            return (ButtonGroup,)
        if widest <= measured:
            return (ButtonGroup, Dropdown)
        return (Dropdown,)

    def check_window(self, name, environment):
        themed(self)
        w = env_window(self, environment)
        self.window = w
        self.budget = minimum_control_width(self, w)
        # 0.2.1 #59: inside a mode segment a control gets less; measured there the same way
        # (the narrowest stretched control in the same segment, window at its minimum width)
        self.budgets = {}
        for s in w.settings.values():
            segment = nearest_segment(s.field)
            if segment is not None and s.kind in ('dropdown', 'line_edit', 'textarea') \
                    and s.field.body.width() > 0:
                self.budgets[segment] = min(self.budgets.get(segment, 10 ** 6),
                                            s.field.body.width())
        # #58: the rule is ONE exact one. The width the window's own decision reads before
        # layout (control_width_at_minimum, less one segment_overhead per enclosing mode segment)
        # is the width the real layout gives, so the widget kind chosen from the estimate is the
        # kind the measurement here asks for
        self.assertEqual(self.budget, w.control_width_at_minimum(), name)
        # the local model's segment sits two mode segments deep (a hidden mode's fields were
        # never laid out, so only a segment whose control is shown is compared)
        local = nearest_segment(w.settings['model_options.local.compute_type'].field)
        self.assertIn(local, self.budgets, name)          # control: it was measured
        self.assertEqual(self.budgets[local],
                         w.control_width_at_minimum() - 2 * w.segment_overhead(), name)
        self.assertGreater(len(w.settings), 40, name)     # control: the walk is not empty
        for path, setting in w.settings.items():
            expected = self.expected(setting, environment)
            self.assertIsInstance(setting.widget, expected, f'{name}: {path}')
            if isinstance(setting.widget, (Dropdown, EditableDropdown)):
                self.assertEqual(isinstance(setting.widget, EditableDropdown),
                                 'suggestions' in setting.meta and 'options' not in setting.meta,
                                 f'{name}: {path}')

    def test_win32(self):
        self.check_window('win32', ENVIRONMENTS['win32'])

    def test_linux_nothing_installed(self):
        self.check_window('linux', ENVIRONMENTS['linux (nothing installed)'])

    def test_linux_all_tools(self):
        self.check_window('linux', ENVIRONMENTS['linux (all tools)'])

    def test_input_method_counts_the_options_the_platform_offers(self):
        # Windows offers pynput and clipboard only: two options, so a button group, though the
        # schema lists four (rc.4 showed a dropdown).
        w = env_window(self, ENVIRONMENTS['win32'])
        self.assertIsInstance(w.settings['post_processing.input_method'].widget, ButtonGroup)
        self.assertEqual(w.settings['post_processing.input_method'].widget.options(),
                         ['pynput', 'clipboard'])

    def test_compute_type_is_one_kind_in_both_languages_for_every_device(self):
        # #51: four options while Device can be CUDA (預設｜FP16｜INT8+FP16｜FP32), three on the
        # CPU. The four do NOT fit one row two mode segments deep at the minimum width
        # (measured 2026-12-10: 440 px English, 411 px zh-TW, budget 396 px), so the setting
        # is a dropdown, the same in both languages and for every Device value.
        themed(self)
        for language in ('en', 'zh_TW'):
            if language == 'zh_TW':
                use_language('zh_TW')
                self.addCleanup(back_to_source)
            for name, environment in ENVIRONMENTS.items():
                for device, count in (('cuda', 4), ('auto', 4), ('cpu', 3)):
                    with self.subTest(language=language, environment=name, device=device):
                        w = env_window(self, environment,
                                       **{'model_options.local.device': device})
                        setting = w.settings['model_options.local.compute_type']
                        self.assertIsInstance(setting.widget, Dropdown)
                        self.assertEqual(len(setting.shown_options()), count)

    def test_a_group_never_overflows_its_row(self):
        """Every button group fits the width the control gets at the minimum window width, in
        both languages (a group wider than its row would be clipped or widen the whole tab)."""
        for language in ('en', 'zh_TW'):
            for name, environment in ENVIRONMENTS.items():
                with self.subTest(language=language, environment=name):
                    if language == 'zh_TW':
                        use_language('zh_TW')
                        self.addCleanup(back_to_source)
                    w = env_window(self, environment)
                    budget = minimum_control_width(self, w)
                    for path, setting in w.settings.items():
                        if isinstance(setting.widget, ButtonGroup) and not setting.field.isHidden():
                            self.assertLessEqual(setting.widget.sizeHint().width(), budget,
                                                 f'{language}/{name}: {path}')


class FontRules(unittest.TestCase):
    """One base font everywhere in the form, whatever the platform theme says about the font of
    item views (Windows has its own for list and tree views, which would shrink a table)."""

    def pollute_class_fonts(self):
        small = QFont(APP.font())
        small.setPointSize(theme.BASE_FONT_PT - 4)
        for class_name in ('QTreeView', 'QListView', 'QAbstractItemView', 'QHeaderView'):
            APP.setFont(small, class_name)

    @staticmethod
    def drawn_px(widget):
        """The pixel size the widget's text is drawn at (the stylesheet states sizes in px,
        applied when the widget is polished)."""
        widget.ensurePolished()
        return QFontInfo(widget.font()).pixelSize()

    def base_px(self):
        self.assertEqual(APP.font().pointSize(), theme.BASE_FONT_PT)     # control: the theme is on
        return QFontInfo(APP.font()).pixelSize()

    def test_every_text_widget_is_at_the_base_font(self):
        themed(self)
        self.pollute_class_fonts()
        base = self.base_px()
        checked = 0
        for name, environment in ENVIRONMENTS.items():
            w = env_window(self, environment)
            for path, setting in w.settings.items():
                widgets = [setting.widget] + setting.widget.findChildren(QWidget)
                for widget in widgets:
                    if not isinstance(widget, (QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox,
                                               QPlainTextEdit, QAbstractItemView, QHeaderView,
                                               QPushButton, Button)):
                        continue
                    checked += 1
                    self.assertEqual(self.drawn_px(widget), base,
                                     f'{name}: {path}: {type(widget).__name__}')
                    if isinstance(widget, QComboBox):
                        self.assertEqual(self.drawn_px(widget.view()), base,
                                         f'{name}: {path}: the dropdown list')
        self.assertGreater(checked, 100)     # control: the walk looked at something

    def test_the_replacements_table_is_at_the_base_font(self):
        # rc.5 item 9: the pair table (view, header and the add row) uses the base font.
        themed(self)
        self.pollute_class_fonts()
        base = self.base_px()
        table = settings_widgets.make_list_editor('replacements', fill=True)    # 「詞庫」 (#224)
        self.addCleanup(table.deleteLater)
        table.set_value(['Darker=>Docker', '~cloud code=>Claude Code'])
        table.show()
        self.assertIsInstance(table, ListEditor)
        self.assertEqual(table.view.topLevelItemCount(), 2)     # control: rows are there
        self.assertFalse(table.view.isHeaderHidden())           # control: the header is a header
        self.assertEqual(self.drawn_px(table.view), base)
        self.assertEqual(self.drawn_px(table.view.header()), base)
        for _column, edit in table.add_inputs:
            self.assertEqual(self.drawn_px(edit), base)

    def test_labels_are_one_point_larger_by_the_theme_token(self):
        # The one deliberate deviation: field labels are LABEL_FONT_PT (base + 1), via a token.
        self.assertEqual(theme.LABEL_FONT_PT, theme.BASE_FONT_PT + 1)


class NoHardCodedLiterals(unittest.TestCase):
    """ui-design.md: no hard-coded colours, radii, paddings or font sizes in widgets; every
    length is an em token converted from the base font."""

    SIZE_CALLS = {
        'setFixedSize', 'setFixedWidth', 'setFixedHeight', 'setMinimumSize', 'setMinimumWidth',
        'setMinimumHeight', 'setMaximumSize', 'setMaximumWidth', 'setMaximumHeight', 'resize',
        'setContentsMargins', 'setSpacing', 'setPointSize', 'setPixelSize', 'setPointSizeF',
        'setIconSize', 'QSize', 'QSpacerItem', 'addSpacing', 'setIndentation', 'setColumnWidth',
        'resizeSection', 'setHorizontalSpacing', 'setVerticalSpacing',
    }
    COLOUR = re.compile(r'#[0-9A-Fa-f]{3,8}\b|\brgba?\(\s*\d')
    FILES = ['whisperwriter/ui/settings_window.py', 'whisperwriter/ui/settings_widgets.py'] + [
        'whisperwriter/ui/widgets/stat_input.py',
    ] + [
        'whisperwriter/ui/stylesheet.py', 'whisperwriter/ui/motion.py',
    ] + [
        f'whisperwriter/ui/widgets/{name}'
        for name in sorted(os.listdir(os.path.join(SRC, 'whisperwriter', 'ui', 'widgets')))
        if name.endswith('.py')]

    @staticmethod
    def call_name(node):
        func = node.func
        return func.attr if isinstance(func, ast.Attribute) else getattr(func, 'id', '')

    @staticmethod
    def docstrings(tree):
        out = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                body = node.body
                if body and isinstance(body[0], ast.Expr) and isinstance(
                        body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                    out.add(id(body[0].value))
        return out

    def hits(self, relative):
        with open(os.path.join(SRC, relative), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        docs = self.docstrings(tree)
        out = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and self.call_name(node) in self.SIZE_CALLS:
                # A literal that IS an argument; one inside px(0.4, base) / max(1, n) / an index
                # is an em value being converted, or arithmetic, and is how tokens are used.
                literals = [a for a in node.args if isinstance(a, ast.Constant)
                            and isinstance(a.value, (int, float)) and not isinstance(a.value, bool)
                            and a.value != 0]
                if literals:
                    out.append(f'{relative}:{node.lineno}: {self.call_name(node)}() with the '
                               f'literal {literals[0].value}')
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and id(node) not in docs and self.COLOUR.search(node.value):
                out.append(f'{relative}:{node.lineno}: a colour literal in {node.value[:40]!r}')
        return out

    def test_no_literal_sizes_or_colours(self):
        out = []
        scanned = 0
        for relative in self.FILES:
            out += self.hits(relative)
            scanned += 1
        self.assertGreater(scanned, 10)      # control: the scan covered the widgets
        self.assertEqual(out, [])

    def test_the_scan_sees_a_literal(self):
        # control: the same scan flags a planted literal (a zero hit must be able to be a miss)
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'planted.py')
            with open(path, 'w', encoding='utf-8') as f:
                f.write("def f(w):\n    w.setFixedHeight(96)\n    return 'color: #FF0000;'\n")
            saved = globals()['SRC']
            try:
                globals()['SRC'] = tmp
                out = self.hits('planted.py')
            finally:
                globals()['SRC'] = saved
        self.assertEqual(len(out), 2, out)


if __name__ == '__main__':
    unittest.main()
