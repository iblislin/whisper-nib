# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The generic Semantic UI components in src/whisperwriter/semantic_qt/: self-contained, keyboard-operable,
wheel-safe, and the list editor's round trip.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_semantic_qt.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
from wait_support import assert_within  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import semantic_qt  # noqa: E402
from whisperwriter.semantic_qt import (  # noqa: E402
    ButtonGroup, Column, DecimalInput, Dropdown, Field, FocusFade, ListEditor, NumberInput,
    TextArea, TOGGLE, Toggle, has_error_state,
)
from whisperwriter.semantic_qt import tokens  # noqa: E402

PACKAGE = os.path.join(REPO, 'src', 'whisperwriter', 'semantic_qt')


def wheel(widget, steps=1):
    """Send a wheel event (one notch per step, upwards) to widget."""
    event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(0, 0),
                        QPoint(0, 120 * steps), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event


class SelfContained(unittest.TestCase):
    """The package is meant to be extracted as its own library: PySide6 + stdlib only."""

    def test_imports_only_pyside6_stdlib_and_itself(self):
        allowed_roots = {'PySide6', 'html', 'math', 're', 'os', 'sys', 'enum', 'typing', 'functools',
                         'shutil', 'subprocess', 'ctypes',      # motion.py: the OS motion setting
                         'importlib'}                           # __init__: the lazy moved names
        # #16 (Task A2): the modules that moved to whisperwriter.ui leave an alias behind, and
        # form.py takes the colour helpers from their new home. These are the ONLY files that
        # may name whisperwriter.ui, until Task Z deletes the package; any other file doing so
        # is a new dependency on the app and fails here.
        temporary_ui_imports = {
            'app.py', 'chip_editor.py', 'flow_layout.py', 'fonts.py', 'form.py', 'icons.py',
            'list_editor.py', 'motion.py', 'path_field.py', 'scrollbar.py', 'stylesheet.py',
            'tokens.py', 'waveform.py',
        }
        files = [f for f in os.listdir(PACKAGE) if f.endswith('.py')]
        self.assertGreaterEqual(len(files), 7, 'control: the package files are found')
        names_ui = set()
        for name in files:
            with open(os.path.join(PACKAGE, name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = {a.name.split('.')[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom):
                    if node.level:      # relative: inside the package
                        continue
                    if node.module.startswith('whisperwriter.ui'):
                        names_ui.add(name)
                        continue
                    roots = {node.module.split('.')[0]}
                else:
                    continue
                self.assertLessEqual(roots, allowed_roots, f'{name}: {roots}')
        self.assertEqual(names_ui, temporary_ui_imports)

    def test_every_file_carries_the_apache_header(self):
        for name in sorted(os.listdir(PACKAGE)):
            if not name.endswith(('.py', '.md')):
                continue
            with open(os.path.join(PACKAGE, name), encoding='utf-8') as f:
                head = f.read().split('\n')[:2]
            self.assertIn('Copyright 2026 Iblis Lin <iblis@apache.org>', head[0], name)
            self.assertIn('SPDX-License-Identifier: Apache-2.0', head[1], name)

    def test_readme_lists_every_exported_component(self):
        with open(os.path.join(PACKAGE, 'README.md'), encoding='utf-8') as f:
            readme = f.read()
        for name in ('Toggle', 'ButtonGroup', 'ListEditor', 'TextArea', 'NumberInput',
                     'DecimalInput', 'Dropdown', 'Field', 'PromptLabel', 'FocusFade', 'popup_text',
                     'ChipEditor', 'LabeledInput', 'PathField', 'Progress', 'Modal',
                     'ScrollbarFade', 'install_theme_helpers'):
            self.assertIn(f'`{name}`', readme, name)
            self.assertIn(name, semantic_qt.__all__ + ['PromptLabel'], name)


class ToggleSwitch(unittest.TestCase):
    def test_space_toggles_and_knob_follows(self):
        t = Toggle('Use api')
        self.addCleanup(t.deleteLater)
        self.assertFalse(t.isChecked())
        self.assertEqual(t.knob_position(), 0.0)
        QTest.keyClick(t, Qt.Key_Space)
        self.assertTrue(t.isChecked())
        self.assertEqual(t.knob_position(), 1.0)   # hidden widget: no animation, jumps
        self.assertEqual(t.focusPolicy() & Qt.TabFocus, Qt.TabFocus)

    def test_size_is_semantic_track_plus_label(self):
        t = Toggle('x')
        self.addCleanup(t.deleteLater)
        base = t.fontInfo().pixelSize()
        self.assertGreaterEqual(t.sizeHint().width(), tokens.px(tokens.TOGGLE_LABEL_PADDING_REM, base))
        self.assertGreaterEqual(t.sizeHint().height(), tokens.px(tokens.TOGGLE_TRACK_REM[1], base))


class ButtonGroupKeyboard(unittest.TestCase):
    def setUp(self):
        self.group = ButtonGroup(['auto', 'on', 'off'], 'on')
        self.addCleanup(self.group.deleteLater)
        self.seen = []
        self.group.valueChanged.connect(self.seen.append)

    def test_one_tab_stop_and_buttons_are_not_focusable(self):
        self.assertEqual(self.group.focusPolicy(), Qt.StrongFocus)
        for button in self.group.buttons:
            self.assertEqual(button.focusPolicy(), Qt.NoFocus)

    def test_left_right_home_end(self):
        QTest.keyClick(self.group, Qt.Key_Right)
        self.assertEqual(self.group.value(), 'off')
        QTest.keyClick(self.group, Qt.Key_Right)          # stays at the end
        self.assertEqual(self.group.value(), 'off')
        QTest.keyClick(self.group, Qt.Key_Left)
        self.assertEqual(self.group.value(), 'on')
        QTest.keyClick(self.group, Qt.Key_Home)
        self.assertEqual(self.group.value(), 'auto')
        QTest.keyClick(self.group, Qt.Key_End)
        self.assertEqual(self.group.value(), 'off')
        self.assertEqual(self.seen, ['off', 'on', 'auto', 'off'])

    def test_selected_is_primary_and_click_selects(self):
        self.group.buttons[0].click()
        self.assertEqual(self.group.value(), 'auto')
        variants = [b.property('semantic') for b in self.group.buttons]
        self.assertEqual(variants, ['primary', None, None])
        positions = [b.property('semanticGroup') for b in self.group.buttons]
        self.assertEqual(positions, ['first', 'middle', 'last'])


class WheelOnlyWhenFocused(unittest.TestCase):
    def setUp(self):
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        layout = QVBoxLayout(self.host)
        self.number = NumberInput(0, 100, 1, 50)
        self.decimal = DecimalInput(0.0, 1.0, 0.1, 1, 0.5)
        self.dropdown = Dropdown(['a', 'b', 'c'], 'b')
        self.other = QLineEdit()
        for w in (self.number, self.decimal, self.dropdown, self.other):
            layout.addWidget(w)
        self.host.show()
        self.other.setFocus()
        APP.processEvents()

    def test_unfocused_wheel_changes_nothing_and_is_passed_on(self):
        for widget, value in ((self.number, lambda: self.number.value()),
                              (self.decimal, lambda: self.decimal.value()),
                              (self.dropdown, lambda: self.dropdown.value())):
            before = value()
            event = wheel(widget)
            self.assertEqual(value(), before, type(widget).__name__)
            self.assertFalse(event.isAccepted(), 'ignored, so the scroll area scrolls')
            self.assertEqual(widget.focusPolicy(), Qt.StrongFocus)

    def test_focused_wheel_edits(self):
        self.number.setFocus()
        APP.processEvents()
        if not self.number.hasFocus():
            self.skipTest('offscreen platform gave no focus')
        wheel(self.number)
        self.assertEqual(self.number.value(), 51)


class Inputs(unittest.TestCase):
    def test_dropdown_values_and_labels(self):
        d = Dropdown([(None, '自動偵測'), ('zh', '中文（zh）')], 'zh')
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.value(), 'zh')
        self.assertEqual(d.currentText(), '中文（zh）')
        d.set_value(None)
        self.assertIsNone(d.value())

    def test_editable_dropdown_accepts_free_text(self):
        d = Dropdown(['whisper-1', 'gpt-4o-transcribe'], 'my-local-model', editable=True)
        self.addCleanup(d.deleteLater)
        self.assertTrue(d.isEditable())
        self.assertEqual(d.value(), 'my-local-model')
        d.set_value('gpt-4o-transcribe')
        self.assertEqual(d.value(), 'gpt-4o-transcribe')

    def test_textarea_is_rows_tall_and_tab_moves_focus(self):
        short, tall = TextArea(rows=2), TextArea(rows=6)
        self.addCleanup(short.deleteLater)
        self.addCleanup(tall.deleteLater)
        self.assertLess(short.height(), tall.height())
        self.assertTrue(short.tabChangesFocus())
        self.assertEqual(short.property('semanticRole'), 'textarea')


class SpinBoxShowAnnouncement(unittest.TestCase):
    """#88: showing a spin box announces its text only when the show rewrote it (a validator
    would keep a stale verdict); a settled text announced on every show ran the whole settings
    validation three times when the Recording tab opened."""

    def shown(self, widget, before=None):
        seen = []
        widget.lineEdit().textChanged.connect(seen.append)
        if before is not None:
            widget.lineEdit().setText(before)    # half-typed text the value does not match
            seen.clear()
        widget.show()
        APP.processEvents()
        widget.hide()
        return seen

    def test_a_settled_text_is_not_announced_on_show(self):
        self.assertEqual(self.shown(NumberInput(0, 100, 1, 50)), [])
        self.assertEqual(self.shown(DecimalInput(0.0, 1.0, 0.1, 2, 0.5)), [])

    def test_a_rewritten_text_is_announced_on_show(self):
        number = NumberInput(0, 100, 1, 50)
        self.assertEqual(self.shown(number, before='500'), ['50'])   # above the range
        decimal = DecimalInput(0.0, 1.0, 0.1, 2, 0.5)
        self.assertEqual(self.shown(decimal, before='7'), ['0.50'])


class FieldStates(unittest.TestCase):
    def test_error_state_and_prompt(self):
        edit = QLineEdit()
        field = Field('Base url', edit, 'help')
        self.addCleanup(field.deleteLater)
        field.set_error('網址要以 http:// 或 https:// 開頭')
        self.assertTrue(has_error_state(edit))
        self.assertFalse(field.prompt.isHidden())
        self.assertEqual(field.prompt.text(), '網址要以 http:// 或 https:// 開頭')
        field.set_error(None)
        self.assertFalse(has_error_state(edit))
        self.assertTrue(field.prompt.isHidden())

    def test_tooltip_on_label_and_input_and_whatsthis_cursor(self):
        edit = QLineEdit()
        field = Field('Label', edit, 'what it does')
        self.addCleanup(field.deleteLater)
        self.assertIn('what it does', edit.toolTip())
        self.assertIn('what it does', field.label.toolTip())
        self.assertEqual(field.label.cursor().shape(), Qt.WhatsThisCursor)

    def test_bar_is_a_colour_strip_on_the_left_edge_until_removed(self):
        field = Field('Label', QLineEdit(), '')
        self.addCleanup(field.deleteLater)
        field.resize(300, 80)
        field.show()
        QApplication.processEvents()
        self.assertIsNone(field.bar_colour())
        field.set_bar(tokens.ORANGE)
        self.assertEqual(field.bar_colour(), tokens.ORANGE)
        image = field.grab().toImage()
        self.assertEqual(image.pixelColor(0, field.height() // 2).name().upper(),
                         tokens.ORANGE.upper(), 'the bar starts at the left edge')
        field.set_bar(None)
        self.assertIsNone(field.bar_colour())

    def test_disable_with_reason_keeps_the_value(self):
        edit = QLineEdit('kept')
        field = Field('Label', edit, 'help')
        self.addCleanup(field.deleteLater)
        field.set_enabled_with_reason(False, '只對中文有作用')
        self.assertFalse(edit.isEnabled())
        self.assertIn('只對中文有作用', edit.toolTip())
        self.assertEqual(edit.text(), 'kept')
        field.set_enabled_with_reason(True)
        self.assertTrue(edit.isEnabled())
        self.assertNotIn('只對中文有作用', edit.toolTip())

    def test_min_control_height_strut(self):
        t = Toggle('x')
        field = Field(None, t, '', min_control_height=60, stretch_control=False)
        self.addCleanup(field.deleteLater)
        field.show()
        APP.processEvents()
        self.assertGreaterEqual(field.body.height(), 60)
        field.hide()


class FocusFadeHelper(unittest.TestCase):
    def test_fades_in_on_focus_and_returns_to_the_app_stylesheet(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        a, b = QLineEdit(), QLineEdit()
        layout.addWidget(a)
        layout.addWidget(b)
        fade = FocusFade.install(a)
        host.show()
        b.setFocus()
        APP.processEvents()
        a.setFocus()
        APP.processEvents()
        if not a.hasFocus():
            self.skipTest('offscreen platform gave no focus')
        self.assertTrue(fade.is_animating())
        self.assertEqual(fade.animation.duration(), tokens.FOCUS_FADE_MS)
        assert_within(self, lambda: not fade.is_animating() and 'border-color' in a.styleSheet(),
                      'the focus fade to end holding the focus colour')
        self.assertIn('border-color', a.styleSheet())      # focused: holds the focus colour
        b.setFocus()
        assert_within(self, lambda: a.styleSheet() == '',
                      'the fade out to give the app stylesheet back')
        self.assertEqual(a.styleSheet(), '')                # at rest: the app stylesheet again


class ListEditorRoundTrip(unittest.TestCase):
    def editor(self, **kw):
        e = ListEditor(**kw)
        self.addCleanup(e.deleteLater)
        return e

    def test_untouched_text_is_returned_byte_for_byte(self):
        e = self.editor()
        e.set_text('a,b ,  c')
        self.assertEqual(e.rows(), [('a',), ('b',), ('c',)])
        self.assertEqual(e.text(), 'a,b ,  c')

    def test_add_delete_reorder_serialise_in_order(self):
        e = self.editor()
        e.set_text('a, b, c')
        self.assertIsNone(e.add_row(('d',)))
        e.move_row(3, 0)
        e.remove_row(2)
        e.flush()
        self.assertEqual(e.text(), 'd, a, c')
        self.assertEqual(e.count_label.text(), '共 3 項')

    def test_enter_in_the_adder_adds(self):
        e = self.editor()
        e.set_text('')
        edit = e.add_inputs[0][1]
        edit.setText('Kafka')
        QTest.keyClick(edit, Qt.Key_Return)
        self.assertEqual(e.rows(), [('Kafka',)])
        self.assertEqual(edit.text(), '')

    def test_rejected_row_is_not_added_and_shows_why(self):
        e = self.editor(validate_row=lambda row: '不能包含逗號' if ',' in row[0] else None)
        e.set_text('')
        edit = e.add_inputs[0][1]
        edit.setText('a,b')
        e.add_from_inputs()
        self.assertEqual(e.rows(), [])
        self.assertEqual(e.add_prompt.text(), '不能包含逗號')
        self.assertTrue(has_error_state(edit))

    def test_unique_rejects_duplicates(self):
        e = self.editor(unique=True)
        e.set_text('a')
        self.assertEqual(e.add_row(('a',)), '重複的項目')

    def test_invalid_existing_row_makes_the_editor_invalid(self):
        e = self.editor(validate_row=lambda row: 'bad' if row[0] == 'x' else None)
        e.set_text('a, x')
        self.assertFalse(e.is_valid())
        self.assertEqual(e.error(), '第 2 項：bad')
        e.remove_row(1)
        e.flush()
        self.assertTrue(e.is_valid())

    def test_toggle_column(self):
        e = self.editor(columns=[Column('a'), Column('loose', kind=TOGGLE)],
                        parse=lambda t: [(p, False) for p in t.split(',') if p],
                        serialise=lambda rows: ','.join(('~' if l else '') + a for a, l in rows))
        e.set_text('x,y')
        e.set_cell(1, 1, True)
        e.flush()
        self.assertEqual(e.text(), 'x,~y')

    def test_drag_reorder_is_enabled_and_drops_land_between_rows(self):
        e = self.editor()
        e.set_text('a, b')
        self.assertEqual(e.view.dragDropMode(), e.view.DragDropMode.InternalMove)
        item = e.view.topLevelItem(0)
        self.assertTrue(item.flags() & Qt.ItemIsDragEnabled)
        self.assertFalse(item.flags() & Qt.ItemIsDropEnabled)


if __name__ == '__main__':
    unittest.main()
