# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The settings window's rules (.claude/rules/ui-design.md), pinned: the widget is chosen by the
setting's schema type and metadata, the list editors keep the stored formats, the replacements
editor rejects what the DSL rejects, hotkeys are recorded with the key listener (largest set
held), conditional settings grey out live, an invalid field disables Save, and sound_device
stores a name while still accepting an old index.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_settings_widgets.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QToolButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from whispernib import sound_devices  # noqa: E402
from whispernib import transcription  # noqa: E402
from whispernib.key_capture import ChordRecorder, ListenerCaptureSource, chord_name, win_hotkey_name  # noqa: E402
from whispernib.key_listener import (  # noqa: E402
    InputEvent, KeyChord, KeyCode, KeyListener, parse_key_names,
)
from whispernib.ui.widgets.buttons import ButtonGroup  # noqa: E402
from whispernib.ui.widgets.number_input import DecimalInput, NumberInput  # noqa: E402
from whispernib.ui.widgets.list_editor import ListEditor  # noqa: E402
from whispernib.ui.widgets.text_area import TextArea  # noqa: E402
from whispernib.ui.widgets.inputs import Dropdown, EditableDropdown, TextInput  # noqa: E402
from whispernib.ui.widgets.slider import LabeledSlider  # noqa: E402
from whispernib.ui.widgets.toggle import Toggle  # noqa: E402
from whispernib.ui.style_cards import StyleCards  # noqa: E402
from whispernib.ui.place_button import PlaceButton  # noqa: E402
from whispernib.ui import settings_widgets as widgets  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from whispernib.whisper_languages import language_options  # noqa: E402

DEVICES = (['Built-in Mic', 'USB Mic', 'Headset'], 'Built-in Mic')


def patched_config(testcase, **overrides):
    """Schema defaults (never the developer's real config), plus dotted-path overrides."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    for path, value in overrides.items():
        node = cm.config
        *parents, last = path.split('.')
        for key in parents:
            node = node[key]
        node[last] = value

    def reload_defaults():
        cm.config = cm.load_default_config()

    for p in (mock.patch.object(ConfigManager, '_instance', cm),
              mock.patch.object(ConfigManager, 'reload_config', reload_defaults),
              mock.patch.object(sound_devices, 'list_input_devices', return_value=DEVICES)):
        p.start()
        testcase.addCleanup(p.stop)
    return cm


def window(testcase, **overrides):
    patched_config(testcase, **overrides)
    w = sw.SettingsWindow()
    testcase.addCleanup(dispose, w)
    return w


def dispose(widget):
    """Hide and really delete a window now. deleteLater() alone waits for an event loop that
    unittest never runs: the 35 windows of this module (37,000 widgets) then all went at the first
    `qWait` of a later test, which took 38 s, because Qt's time for it grows with the square of
    their number (#259: one window takes 0.04 s)."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def flush(w):
    for s in w.settings.values():
        if isinstance(s.widget, ListEditor):
            s.widget.flush()
        elif hasattr(s.widget, 'editor'):
            s.widget.editor.flush()
    APP.processEvents()


# -- widget choice ---------------------------------------------------------------------------

class WidgetByRule(unittest.TestCase):
    def test_kind_follows_type_and_metadata_not_the_name(self):
        k = sw.widget_kind
        self.assertEqual(k({'type': 'bool'}), 'toggle')
        self.assertEqual(k({'type': 'int'}), 'number')
        self.assertEqual(k({'type': 'float'}), 'decimal')
        self.assertEqual(k({'type': 'str', 'options': ['a', 'b', 'c']}), 'button_group')
        self.assertEqual(k({'type': 'str', 'options': ['a', 'b', 'c', 'd']}), 'dropdown')
        self.assertEqual(k({'type': 'str', 'suggestions': ['a']}), 'editable_dropdown')
        self.assertEqual(k({'type': 'str', 'rows': 4}), 'textarea')
        self.assertEqual(k({'type': 'list', 'list': 'ordered'}), 'list')       # rc.8: a YAML list
        self.assertEqual(k({'type': 'list', 'list': 'hotkeys'}), 'hotkey_list')
        self.assertEqual(k({'type': 'str', 'list': 'ordered'}), 'list')        # and the old kind
        self.assertEqual(k({'type': 'str', 'list': 'hotkeys'}), 'hotkey_list')
        self.assertEqual(k({'type': 'str', 'hotkey': 'windows'}), 'hotkey')
        self.assertEqual(k({'type': 'str', 'path': 'file'}), 'path')
        self.assertEqual(k({'type': 'str', 'options_from': 'whisper_languages'}), 'dropdown')
        self.assertEqual(k({'type': 'str', 'options_from': 'sound_devices'}), 'sound_device')
        self.assertEqual(k({'type': 'str'}), 'line_edit')

    def test_every_schema_setting_gets_the_widget_of_its_kind(self):
        w = window(self)
        expected = {
            'toggle': Toggle, 'number': NumberInput, 'decimal': DecimalInput,
            'button_group': ButtonGroup, 'dropdown': Dropdown, 'editable_dropdown': EditableDropdown,
            'textarea': TextArea, 'list': ListEditor, 'hotkey_list': widgets.HotkeyListEditor,
            'hotkey': widgets.WinHotkeyInput, 'path': widgets.SettingPathField,
            'sound_device': widgets.SoundDeviceInput, 'line_edit': TextInput,
            'slider': LabeledSlider,      # #10
            'style_cards': StyleCards,    # #255
            'place': PlaceButton,         # #254
        }
        self.assertGreater(len(w.settings), 40, 'control: the schema settings were built')
        from whispernib.ui.widgets.chip_editor import ChipEditor
        for path, s in w.settings.items():
            self.assertEqual(s.kind == 'style_cards', path == 'misc.status_style')
            want = expected[s.kind]
            # rc.4 wave D: single-value lists are chip grids
            if s.kind == 'list' and s.meta['list'] != 'replacements':
                want = ChipEditor
            self.assertIsInstance(s.widget, want, path)
            if s.kind == 'dropdown':
                self.assertNotIsInstance(s.widget, EditableDropdown, path)
            if s.kind == 'editable_dropdown':
                self.assertIsInstance(s.widget, EditableDropdown, path)     # takes typed text

    def test_the_wishlist_fields(self):
        w = window(self)
        kinds = {p: s.kind for p, s in w.settings.items()}
        self.assertEqual(kinds['model_options.common.language'], 'dropdown')
        self.assertEqual(kinds['model_options.common.initial_prompt'], 'textarea')
        self.assertEqual(list(w.links), ['model_options.common.hotwords',      # #224
                                         'post_processing.replacements'])
        self.assertEqual(kinds['model_options.api.model'], 'editable_dropdown')
        self.assertEqual(kinds['post_processing.opencc_keep'], 'list')
        self.assertEqual(kinds['recording_options.activation_key'], 'hotkey_list')
        self.assertEqual(kinds['correction_popup.hotkey'], 'hotkey')
        self.assertEqual(kinds['recording_options.sound_device'], 'sound_device')
        for path in ('model_options.whispercpp.flash_attn', 'updates.channel',
                     'model_options.whispercpp.device'):
            self.assertEqual(kinds[path], 'button_group', path)
        numbers = [p for p, k in kinds.items() if k in ('number', 'decimal')]
        # 7 until sample_rate left (rc.4 wave D); rc.5 item 25 added one, 0.2.1 #60 max_duration,
        # 2026-12-14 misc.transcript_typing_ms, #184 post_processing.paste_key_hold_ms, #376
        # misc.capture_max_hours
        self.assertEqual(len(numbers), 11, numbers)

    def test_number_ranges(self):
        w = window(self)
        t = w.settings['model_options.common.temperature'].widget
        self.assertEqual((t.minimum(), t.maximum(), t.singleStep()), (0.0, 1.0, 0.1))
        keep = w.settings['misc.save_recordings'].widget
        self.assertEqual(keep.maximum(), 2 ** 31 - 1)
        for path, s in w.settings.items():
            if s.kind in ('number', 'decimal'):
                self.assertIn('min', s.meta, path)
                self.assertIn('max', s.meta, path)
                self.assertIn('step', s.meta, path)

    def test_language_list(self):
        options = language_options()
        self.assertEqual(options[0], (None, '自動偵測'))
        self.assertEqual([o[0] for o in options[1:5]], ['zh', 'en', 'ja', 'yue'])
        self.assertEqual(options[1][1], '中文（zh）')
        self.assertEqual(len(options), 101)     # auto + Whisper's 100 codes
        self.assertEqual(len({o[0] for o in options}), 101)

    def test_use_api_comes_first_then_the_api_settings(self):
        # 0.2.1 #59: the switch opens the Model tab (before: after the hotwords)
        w = window(self)
        order = [p for p in w.settings if p.startswith('model_options.')]
        self.assertEqual(order[0], 'model_options.use_api')
        self.assertEqual(order[order.index('model_options.common.initial_prompt') + 1],
                         'model_options.api.model')     # the hotwords between them are a link (#224)

    def test_no_help_buttons_tooltips_on_label_and_input(self):
        w = window(self)
        # (the tab bar's own scroll arrows are QToolButtons too; no other may exist)
        self.assertEqual([b.objectName() for b in w.findChildren(QToolButton)
                          if not b.objectName().startswith('Scroll')], [])
        s = w.settings['model_options.common.temperature']
        # the model's description and title, translated (zh_TW in this module; rc.4 wave F)
        self.assertIn('解碼器', s.widget.toolTip())
        self.assertIn('解碼器', s.field.form.toolTip())     # over the label (fomantic-qt's FormField)
        toggle = w.settings['model_options.local.vad_filter']
        self.assertIsNone(toggle.field.label_text())    # the toggle carries its own label text
        self.assertEqual(toggle.widget.text(), 'VAD 過濾')    # the field's title (rc.4 wave D)
        self.assertIn('語音活動偵測', toggle.widget.toolTip())
        # 0.2.1 #59: use_api is a mode switch's buttons now, under its own label
        switch = w.settings['model_options.use_api']
        self.assertEqual(switch.field.label_text(), '辨識方式')   # the status page's word
        self.assertIn('OpenAI API', switch.widget.toolTip())

    def test_labels_bold_and_larger_rows_never_thinner_than_an_input(self):
        theme_app = theme.build_stylesheet(17)
        self.assertRegex(theme_app, r'QLabel\[semanticRole="field-label"\] \{[^}]*font-weight: bold')
        w = window(self)
        w.show()
        APP.processEvents()
        self.addCleanup(w.hide)
        minimum = theme.row_min_height()
        for path in ('model_options.use_api', 'model_options.whispercpp.device'):
            self.assertGreaterEqual(w.settings[path].field.body.height(), minimum, path)
        self.assertEqual(theme.LABEL_FONT_PT, theme.BASE_FONT_PT + 1)

    def test_fields_are_hover_targets(self):
        w = window(self)
        field = w.settings['model_options.common.temperature'].field
        self.assertEqual(field.property('semanticRole'), 'field')
        self.assertTrue(field.testAttribute(Qt.WA_Hover))
        self.assertIn(f'QWidget[semanticRole="field"]:hover {{\n    background: {theme.ROW_HOVER};',
                      theme.build_stylesheet(17))


# -- list editors ------------------------------------------------------------------------------

class ListEditors(unittest.TestCase):
    """The hotwords and the replacements are edited on the 「詞庫」 page since #224
    (tests/test_dictionary_page.py); the replacements' editor is this one."""

    def rules(self, value=()):
        editor = widgets.make_list_editor('replacements', fill=True)
        self.addCleanup(editor.deleteLater)
        editor.set_value(value)
        return editor

    def test_a_list_round_trip_keeps_order_and_format(self):
        items = ['參數', '文件', '函數', '介面']
        w = window(self, **{'post_processing.opencc_keep': items})
        s = w.settings['post_processing.opencc_keep']
        self.assertEqual(s.widget.rows(), [(item,) for item in items])
        self.assertEqual(s.value(), items)              # untouched: the same list
        s.widget.move_row(3, 0)
        s.widget.add_row(('變數',))
        self.assertEqual(s.value(), ['介面', '參數', '文件', '函數', '變數'])
        self.assertIn('5', s.widget.count_label.text())

    def test_a_legacy_comma_string_loads_into_the_editor_as_its_items(self):
        w = window(self, **{'post_processing.opencc_keep': '參數, 文件,函數'})
        s = w.settings['post_processing.opencc_keep']
        self.assertEqual(s.widget.rows(), [('參數',), ('文件',), ('函數',)])
        s.widget.add_row(('介面',))
        self.assertEqual(s.value(), ['參數', '文件', '函數', '介面'])

    def test_an_emptied_list_is_the_empty_list_not_none(self):
        w = window(self, **{'post_processing.opencc_keep': ['文件']})
        s = w.settings['post_processing.opencc_keep']
        s.widget.remove_row(0)
        self.assertEqual(s.value(), [])

    def test_opencc_keep_is_set_like(self):
        w = window(self, **{'post_processing.opencc_keep': ['文件', '參數']})
        editor = w.settings['post_processing.opencc_keep'].widget
        self.assertIsNotNone(editor.add_row(('文件',)))
        self.assertIsNone(editor.add_row(('函數',)))
        self.assertEqual(w.settings['post_processing.opencc_keep'].value(), ['文件', '參數', '函數'])

    def test_replacements_round_trip_through_the_dsl_parser(self):
        spec = ['Darker=>Docker', '收按=>提案', '~cloud code=>Claude Code', '~clode=>Claude']
        editor = self.rules(spec)
        self.assertEqual(editor.rows(), [('Darker', 'Docker', False), ('收按', '提案', False),
                                         ('cloud code', 'Claude Code', True), ('clode', 'Claude', True)])
        self.assertEqual(editor.value(), spec)
        editor.move_row(0, 3)
        out = editor.value()
        self.assertEqual(out, ['收按=>提案', '~cloud code=>Claude Code', '~clode=>Claude',
                               'Darker=>Docker'])
        rules, problems = transcription.parse_replacement_rules(out)
        self.assertEqual(problems, [])
        self.assertEqual(rules, editor.rows())          # the order the rules apply in
        self.assertEqual(transcription.apply_replacements('Darker 收按', out), 'Docker 提案')

    def test_replacements_rejects_what_the_dsl_rejects(self):
        v = widgets.validate_replacement
        self.assertIsNone(v(('Darker', 'Docker', False)))
        self.assertIsNone(v(('收按', '', False)))                       # empty right is allowed
        self.assertIsNone(v(('a,b', 'c', False)))     # rc.8: a comma is part of the rule
        self.assertIsNone(v(('a', 'b,c', False)))
        self.assertIn('英數字', v(('收按', '提案', True)))              # loose needs ASCII
        self.assertIn('=>', v(('a=>b', 'c', False)))
        self.assertIn('~', v(('~a', 'b', False)))                     # ~ belongs in the toggle
        self.assertIn('=>', v(('foo', None, False)))                   # no '=>' at all
        self.assertIn('空白', v(('  ', 'x', False)))

    def test_invalid_stored_items_are_shown_not_dropped(self):
        editor = self.rules('Gira=>Jira, foo, ~收按=>提案')
        self.assertEqual(editor.rows(), [('Gira', 'Jira', False), ('foo', None, False), ('收按', '提案', True)])
        self.assertIn('第 2 項', editor.error())

    def test_adder_accepts_a_comma_in_a_replacement_rule(self):
        editor = self.rules()
        editor.add_inputs[0][1].setText('a,b')
        editor.add_inputs[1][1].setText('c')
        editor.add_from_inputs()
        self.assertEqual(editor.rows(), [('a,b', 'c', False)])
        editor.flush()
        self.assertEqual(editor.value(), ['a,b=>c'])          # one item, one rule
        self.assertTrue(editor.is_valid())

    def test_a_replacements_list_with_a_comma_in_an_item_loads_as_one_row(self):
        editor = self.rules(['a,b=>c, d', '~x=>y'])
        self.assertEqual(editor.rows(), [('a,b', 'c, d', False), ('x', 'y', True)])
        self.assertEqual(editor.value(), ['a,b=>c, d', '~x=>y'])

    def test_a_kept_word_still_cannot_contain_a_comma(self):
        # the iOS app and the exchange format split this list on commas (the hotwords too:
        # tests/test_dictionary_page.py)
        w = window(self)
        editor = w.settings['post_processing.opencc_keep'].widget
        self.assertIsNotNone(editor.add_row(('a,b',)))
        self.assertEqual(editor.rows(), [])


# -- key capture -------------------------------------------------------------------------------

def record(events):
    r = ChordRecorder()
    for key, pressed in events:
        (r.press if pressed else r.release)(key)
    return r


class TheXOfARow(unittest.TestCase):
    """#309: the x deletes a saved rule at once. It is grey at rest and red under the mouse; with the
    keyboard, where Delete removes the selected rows, theirs are red."""

    def setUp(self):
        self.editor = widgets.make_list_editor('replacements', fill=True)
        self.addCleanup(self.editor.deleteLater)
        self.editor.set_value([f'錯{n} => right{n}' for n in range(6)])
        self.editor.resize(700, 420)
        self.editor.show()
        self.addCleanup(self.editor.hide)
        self.editor.activateWindow()
        self.editor.add_inputs[0][1].setFocus()
        QApplication.processEvents()
        self.view, self.viewport = self.editor.view, self.editor.view.viewport()

    def cell(self, row):
        item = self.view.topLevelItem(row)
        return self.view.visualRect(self.view.indexFromItem(item, self.editor.delete_column))

    def mouse(self, where):
        """Move the mouse to the point `where` of the list, or out of it (None)."""
        if where is None:
            QApplication.sendEvent(self.viewport, QEvent(QEvent.Leave))
        else:
            QApplication.sendEvent(self.viewport, QMouseEvent(
                QEvent.MouseMove, QPointF(where), QPointF(self.viewport.mapToGlobal(where)),
                Qt.NoButton, Qt.NoButton, Qt.NoModifier))
        QApplication.processEvents()

    def red(self):
        """The rows whose x is drawn red now."""
        picture = self.viewport.grab().toImage()
        scale = picture.devicePixelRatio()
        found = []
        for row in range(self.view.topLevelItemCount()):
            rect = self.cell(row)
            colours = (picture.pixelColor(int(x * scale), int(y * scale))
                       for x in range(rect.left(), rect.right()) for y in range(rect.top(), rect.bottom()))
            if any(c.red() - max(c.green(), c.blue()) > 60 for c in colours):
                found.append(row)
        return found

    def test_the_mouse(self):
        self.assertEqual(self.red(), [])
        self.mouse(self.cell(2).center())
        self.assertEqual(self.red(), [2])
        self.mouse(self.cell(3).center())
        self.assertEqual(self.red(), [3])
        self.mouse(QPoint(20, self.cell(3).center().y()))       # the row, not its x
        self.assertEqual(self.red(), [])
        self.mouse(self.cell(3).center())
        self.mouse(None)
        self.assertEqual(self.red(), [])

    def test_the_next_row_comes_under_the_mouse_when_one_is_deleted(self):
        self.mouse(self.cell(2).center())
        self.editor.remove_row(2)
        QApplication.processEvents()
        self.assertEqual(self.red(), [2])

    def test_the_keyboard(self):
        """No key leads to the x itself; the rows that Delete would remove show it."""
        self.view.setFocus()
        self.view.setCurrentItem(self.view.topLevelItem(1))
        self.assertEqual(self.red(), [1])
        self.view.topLevelItem(4).setSelected(True)
        self.assertEqual(self.red(), [1, 4])
        self.editor.add_inputs[0][1].setFocus()
        self.assertEqual(self.red(), [])

    def test_the_mouse_repaints_no_more_than_its_row(self):
        """Qt repaints the row for each new cell under the mouse by itself; the x adds nothing."""
        painted = []

        class Watch(QObject):
            def eventFilter(self, _obj, event):
                if event.type() == QEvent.Paint:
                    painted.append(event.region().boundingRect())
                return False
        watch = Watch()
        row = self.cell(2)
        self.mouse(QPoint(20, row.center().y()))
        self.viewport.installEventFilter(watch)
        self.addCleanup(self.viewport.removeEventFilter, watch)
        self.mouse(row.center())
        self.assertTrue(painted)                    # the control: the watch sees a paint
        self.assertTrue(all(row.top() <= rect.top() and rect.bottom() <= row.bottom() + 1
                            for rect in painted), (row, painted))
        painted.clear()
        self.mouse(self.cell(2).center() + QPoint(1, 1))
        self.assertEqual(painted, [])               # within the x nothing changes


class KeyCapture(unittest.TestCase):
    def test_largest_set_held_at_once_wins(self):
        K = KeyCode
        r = record([(K.CTRL_LEFT, True), (K.SHIFT_LEFT, True), (K.SPACE, True),
                    (K.SPACE, False), (K.SHIFT_LEFT, False), (K.CTRL_LEFT, False)])
        self.assertTrue(r.done)
        self.assertEqual(chord_name(r.largest), 'ctrl_left+shift_left+space')
        # released in a different order, and a second smaller chord before letting go
        r = record([(K.CTRL_LEFT, True), (K.SHIFT_LEFT, True), (K.SPACE, True),
                    (K.CTRL_LEFT, False), (K.SPACE, False), (K.SPACE, True), (K.SPACE, False),
                    (K.SHIFT_LEFT, False)])
        self.assertEqual(chord_name(r.largest), 'ctrl_left+shift_left+space')

    def test_lone_right_ctrl_and_f13(self):
        K = KeyCode
        self.assertEqual(chord_name(record([(K.CTRL_RIGHT, True), (K.CTRL_RIGHT, False)]).largest),
                         'ctrl_right')
        self.assertEqual(chord_name(record([(K.F13, True), (K.F13, False)]).largest), 'f13')
        self.assertEqual(chord_name({K.SCROLL_LOCK}), 'scroll_lock')

    def test_every_modifier_keeps_its_side_in_every_chord(self):
        """#7: the side actually pressed is recorded, whatever else is held with it."""
        K = KeyCode
        self.assertEqual(chord_name({K.CTRL_RIGHT, K.SLASH}), 'ctrl_right+slash')
        self.assertEqual(chord_name({K.CTRL_LEFT, K.SLASH}), 'ctrl_left+slash')
        self.assertEqual(chord_name({K.SHIFT_RIGHT, K.CTRL_LEFT, K.SPACE}), 'ctrl_left+shift_right+space')
        self.assertEqual(chord_name({K.ALT_RIGHT, K.F9}), 'alt_right+f9')
        self.assertEqual(chord_name({K.META_LEFT, K.Q}), 'meta_left+q')
        # modifiers keep the stored order whichever side; several plain keys follow in key order
        self.assertEqual(chord_name({K.META_RIGHT, K.ALT_LEFT, K.SHIFT_LEFT, K.CTRL_RIGHT, K.A}),
                         'ctrl_right+shift_left+alt_left+meta_right+a')
        # a lone modifier, or only modifiers, is unchanged
        self.assertEqual(chord_name({K.CTRL_LEFT}), 'ctrl_left')
        self.assertEqual(chord_name({K.CTRL_LEFT, K.SHIFT_RIGHT}), 'ctrl_left+shift_right')

    def test_a_captured_sided_chord_fires_only_on_that_side(self):
        """Capture -> config string -> parse -> KeyChord: ctrl_right+slash ignores the left Ctrl."""
        K = KeyCode
        name = chord_name(record([(K.CTRL_RIGHT, True), (K.SLASH, True),
                                  (K.SLASH, False), (K.CTRL_RIGHT, False)]).largest)
        self.assertEqual(name, 'ctrl_right+slash')
        keys, unknown = parse_key_names(name)
        self.assertEqual((keys, unknown), ({K.CTRL_RIGHT, K.SLASH}, []))
        right = KeyChord(keys)
        right.update(K.CTRL_RIGHT, InputEvent.KEY_PRESS)
        self.assertTrue(right.update(K.SLASH, InputEvent.KEY_PRESS))
        left = KeyChord(keys)
        left.update(K.CTRL_LEFT, InputEvent.KEY_PRESS)
        self.assertFalse(left.update(K.SLASH, InputEvent.KEY_PRESS))

    def test_a_sided_chord_reads_like_the_keycaps(self):
        """The live line while recording shows readable names, not config names (#7)."""
        from whispernib.key_capture import chord_text
        self.assertEqual(chord_text('ctrl_right+slash', 'linux'), '右 Ctrl ＋ /')
        self.assertEqual(chord_text('ctrl_left+shift_left+space', 'linux'), '左 Ctrl ＋ 左 Shift ＋ Space')
        self.assertEqual(chord_text('f13', 'linux'), 'F13')
        self.assertEqual(chord_text('meta_right+q', 'win32'), '右 Win ＋ Q')

    def test_a_stored_sideless_chord_still_accepts_either_side(self):
        """No migration: an old 'ctrl+slash' keeps working on both Ctrl keys."""
        K = KeyCode
        keys, unknown = parse_key_names('ctrl+slash')
        self.assertEqual(unknown, [])
        for side in (K.CTRL_LEFT, K.CTRL_RIGHT):
            chord = KeyChord(keys)
            chord.update(side, InputEvent.KEY_PRESS)
            self.assertTrue(chord.update(K.SLASH, InputEvent.KEY_PRESS), side)

    def test_not_done_while_a_key_is_held_and_stray_releases_ignored(self):
        K = KeyCode
        r = record([(K.SPACE, False), (K.F13, True)])     # release of the clicking key first
        self.assertFalse(r.done)
        self.assertEqual(r.current(), frozenset({K.F13}))
        r.press(K.MOUSE_LEFT)
        self.assertEqual(r.largest, frozenset({K.F13}))   # mouse buttons are not keys

    def test_names_parse_back_to_the_same_keys(self):
        listener = KeyListener.__new__(KeyListener)
        K = KeyCode
        for keys in ({K.CTRL_LEFT, K.SHIFT_RIGHT, K.SPACE}, {K.CTRL_RIGHT}, {K.F13}):
            name = chord_name(keys)
            with mock.patch('builtins.print') as p:
                parsed = listener.parse_key_combination(name)
            p.assert_not_called()                      # no "Unknown key"
            self.assertTrue(parsed)

    def test_windows_hotkey_format(self):
        K = KeyCode
        self.assertEqual(win_hotkey_name({K.META_LEFT, K.Q}), 'win+q')
        self.assertEqual(win_hotkey_name({K.ALT_LEFT, K.CTRL_RIGHT, K.F9}), 'ctrl+alt+f9')
        self.assertEqual(win_hotkey_name({K.CTRL_LEFT, K.ONE}), 'ctrl+1')

    def test_listener_hook_suspends_the_activation_chord(self):
        listener = KeyListener.__new__(KeyListener)
        listener.callbacks = {'on_activate': [], 'on_deactivate': [], 'on_activity': []}
        listener.active_backend = object()
        listener.key_chord = KeyChord(listener.parse_key_combination('f13'))
        activated = []
        listener.add_callback('on_activate', lambda: activated.append(1))
        suspended, resumed, seen = [], [], []
        source = ListenerCaptureSource(listener, [lambda: suspended.append(1)], [lambda: resumed.append(1)])
        source.begin(lambda key, pressed: seen.append((key, pressed)))
        self.assertEqual(suspended, [1])
        listener.on_input_event((KeyCode.F13, InputEvent.KEY_PRESS))
        listener.on_input_event((KeyCode.F13, InputEvent.KEY_RELEASE))
        self.assertEqual(activated, [], 'the live hotkey did not fire while recording')
        self.assertEqual(seen, [(KeyCode.F13, True), (KeyCode.F13, False)])
        source.end()
        self.assertEqual(resumed, [1])
        self.assertIsNone(listener.capture_hook)
        listener.on_input_event((KeyCode.F13, InputEvent.KEY_PRESS))
        self.assertEqual(activated, [1], 'and fires again afterwards')

    def test_capture_button_with_a_fake_listener_thread(self):
        """Events arrive on another thread, as from pynput / evdev; the chord is added."""
        class FakeSource:
            def __init__(self):
                self.callback = None
                self.ended = False

            def begin(self, callback):
                self.callback = callback

            def end(self):
                self.ended = True

        source = FakeSource()
        w = window(self)
        w.set_capture_source(source)
        hotkeys = w.settings['recording_options.activation_key'].widget
        before = hotkeys.editor.rows()
        hotkeys.capture.click()
        self.assertTrue(hotkeys.capture.is_recording())
        K = KeyCode

        def press_from_listener_thread():
            for key, pressed in ((K.CTRL_RIGHT, True), (K.F5, True), (K.F5, False), (K.CTRL_RIGHT, False)):
                source.callback(key, pressed)
        t = threading.Thread(target=press_from_listener_thread)
        t.start()
        t.join()
        for _ in range(5):
            APP.processEvents()
        self.assertFalse(hotkeys.capture.is_recording())
        self.assertTrue(source.ended)
        hotkeys.editor.flush()
        self.assertEqual(hotkeys.editor.rows(), before + [('ctrl_right+f5',)])   # the side pressed (#7)
        self.assertEqual(w.settings['recording_options.activation_key'].value(),
                         ['ctrl+shift+space', 'ctrl_right+f5'])

    def test_capture_can_be_cancelled(self):
        w = window(self)
        w.set_capture_source(None)          # Qt fallback
        field = w.settings['correction_popup.hotkey'].widget
        field.capture.click()
        self.assertTrue(field.capture.is_recording())
        field.capture.click()
        self.assertFalse(field.capture.is_recording())
        self.assertEqual(field.text(), 'win+q')

    def test_the_box_and_the_record_button_are_one_bar(self):
        """#460: `ui action input`. The bar holds while it records too, when the button's text is long."""
        field = widgets.WinHotkeyInput()
        self.addCleanup(field.deleteLater)
        field.set_text('win+q')
        self.assertEqual(field.display.actions(), (field.capture,))
        self.assertIs(field.display.field.nextInFocusChain(), field.capture)
        field.resize(400, field.sizeHint().height())
        field.show()
        APP.processEvents()
        for recording in (False, True):
            with self.subTest(recording=recording):
                self.assertEqual(field.capture.is_recording(), recording)
                box, button = field.display.field_rect(), field.capture.geometry()
                self.assertEqual((round(box.right()), button.right() + 1),
                                 (button.left(), field.display.width()))
                self.assertGreaterEqual(button.width(), field.capture.sizeHint().width())
                self.assertGreater(box.width(), 100)
            if not recording:
                QTest.keyClick(field.capture, Qt.Key_Space)     # from the keyboard as before
                APP.processEvents()
        field.capture.click()                                   # cancelled
        self.assertEqual(field.text(), 'win+q')

    def test_a_recorded_punctuation_key_is_kept_and_shown_as_its_keycap(self):
        # #161: right Ctrl+/ is stored as 'ctrl+slash' (the side is not kept: RegisterHotKey
        # cannot tell it) and the box reads 'Ctrl+/', not the key's name.
        w = window(self)
        w.set_capture_source(None)          # Qt fallback; feed() is what its key events call
        s = w.settings['correction_popup.hotkey']
        field = s.widget
        field.capture.click()
        K = KeyCode
        for key, pressed in ((K.CTRL_RIGHT, True), (K.SLASH, True),
                             (K.SLASH, False), (K.CTRL_RIGHT, False)):
            field.capture.feed(key, pressed)
        self.assertFalse(field.capture.is_recording())
        self.assertEqual(field.text(), 'ctrl+slash')
        self.assertEqual(field.display.text(), 'Ctrl+/')
        self.assertIsNone(s.validate())

    def test_the_box_shows_the_keys_held_while_recording_as_keycaps(self):
        w = window(self)
        w.set_capture_source(None)
        field = w.settings['correction_popup.hotkey'].widget
        field.capture.click()
        field.capture.feed(KeyCode.CTRL_LEFT, True)
        self.assertEqual(field.display.text(), 'ctrl')          # no key yet: as recorded
        field.capture.feed(KeyCode.PERIOD, True)
        self.assertEqual(field.display.text(), 'Ctrl+.')
        field.capture.click()

    def test_the_setting_says_left_and_right_modifiers_are_not_told_apart(self):
        from whispernib import config_models
        from whispernib.i18n import translate
        text = config_models.CorrectionPopup.model_fields['hotkey'].description
        self.assertIn('Left and right Ctrl, Alt, Shift and Win cannot be told apart', text)
        self.assertIn('punctuation', text)
        shown = translate('config:correction_popup.hotkey', text)
        self.assertNotEqual(shown, text)                            # it has a zh-TW translation
        self.assertIn('左右', shown)

    def test_windows_hotkey_field_validates(self):
        w = window(self)
        s = w.settings['correction_popup.hotkey']
        self.assertIsNone(s.validate())
        s.widget.set_text('q')               # no modifier
        self.assertIn('Ctrl', s.validate())


# -- conditional disable ----------------------------------------------------------------------

class ConditionalDisable(unittest.TestCase):
    def state(self, w, path):
        return w.settings[path].field.control.isEnabled()

    def test_language_controls_opencc_and_cjk_spacing_live(self):
        w = window(self, **{'model_options.common.language': 'zh',
                            'post_processing.opencc_config': 's2twp'})
        lang = w.settings['model_options.common.language'].widget
        opencc = ('post_processing.opencc_config', 'post_processing.opencc_keep')
        cjk = 'post_processing.cjk_latin_spacing'
        for path in opencc + (cjk,):
            self.assertTrue(self.state(w, path), path)
        lang.set_value('en')
        for path in opencc + (cjk,):
            self.assertFalse(self.state(w, path), path)
            self.assertIn('語言', w.settings[path].widget.toolTip(), path)   # names Language
        self.assertEqual(w.settings['post_processing.opencc_config'].value(), 's2twp')  # kept
        lang.set_value('ja')
        self.assertTrue(self.state(w, cjk))
        self.assertFalse(self.state(w, opencc[0]))
        lang.set_value(None)                  # auto-detect: unknowable, keep enabled
        for path in opencc + (cjk,):
            self.assertTrue(self.state(w, path), path)


# -- validation -------------------------------------------------------------------------------

class Validation(unittest.TestCase):
    def test_invalid_field_disables_ok_and_names_it(self):
        w = window(self)
        save = w.findChild(Button, 'settings_ok_button')
        self.assertTrue(save.isEnabled())
        editor = w.settings['post_processing.opencc_keep'].widget
        editor.set_rows([('a,b',)])
        flush(w)
        self.assertFalse(save.isEnabled())
        self.assertIn('OpenCC 保留詞', save.toolTip())    # its title in zh_TW
        field = w.settings['post_processing.opencc_keep'].field
        self.assertTrue(field.error())
        self.assertEqual(field.form.prompt_text, field.error())     # the pointing prompt
        editor.set_rows([('ab',)])            # valid again
        flush(w)
        self.assertTrue(save.isEnabled())
        self.assertEqual(field.error(), '')

    def test_url_and_number_errors(self):
        w = window(self, **{'model_options.use_api': True})
        save = w.findChild(Button, 'settings_ok_button')
        url = w.settings['model_options.api.base_url']
        url.widget.setText('api.openai.com/v1')
        self.assertFalse(save.isEnabled())
        self.assertIn('https://', url.field.error())
        url.widget.setText('https://api.openai.com/v1')
        self.assertTrue(save.isEnabled())
        t = w.settings['model_options.common.temperature']
        t.widget.lineEdit().setText('')
        self.assertEqual(t.field.error(), '請輸入 0.0～1.0 之間的數字')
        self.assertFalse(save.isEnabled())

    def test_hidden_section_errors_do_not_block(self):
        w = window(self)          # use_api off: the api section is hidden
        w.settings['model_options.api.base_url'].widget.setText('nonsense')
        self.assertTrue(w.findChild(Button, 'settings_ok_button').isEnabled())

    def test_apply_refuses_while_invalid(self):
        w = window(self, **{'model_options.use_api': True})
        w.settings['model_options.api.base_url'].widget.setText('x')
        with mock.patch.object(ConfigManager, 'save_config') as save_config:
            w.apply_settings()
        save_config.assert_not_called()


class BaseUrlPlaceholder(unittest.TestCase):
    """#86: the API address is empty by default; OpenAI's address is only the placeholder."""
    PATH = 'model_options.api.base_url'
    OPENAI = 'https://api.openai.com/v1'

    def url(self, **overrides):
        w = window(self, **{'model_options.use_api': True, **overrides})
        return w, w.settings[self.PATH]

    def test_the_field_is_empty_and_shows_openais_address_as_its_placeholder(self):
        w, url = self.url()
        self.assertIsInstance(url.widget, TextInput)
        self.assertEqual(url.widget.text(), '')
        self.assertEqual(url.widget.placeholderText(), self.OPENAI)
        self.assertEqual(w.changed_paths(), [])
        self.assertIsNone(url.value())

    def test_an_empty_field_is_valid_and_can_be_applied(self):
        w, url = self.url()
        url.widget.setText('http://10.0.0.5:8000/v1')
        url.widget.setText('')
        self.assertIsNone(url.validate())
        self.assertTrue(w.findChild(Button, 'settings_ok_button').isEnabled())

    def test_a_stored_openai_address_shows_as_empty_and_is_not_an_unapplied_change(self):
        w, url = self.url(**{self.PATH: self.OPENAI})
        self.assertEqual(url.widget.text(), '')
        self.assertEqual(w.changed_paths(), [])

    def test_a_custom_address_is_shown_as_it_is(self):
        for custom in ('http://127.0.0.1:8080/v1', 'https://api.openai.com/v1/'):
            w, url = self.url(**{self.PATH: custom})
            self.assertEqual(url.widget.text(), custom)
            self.assertEqual(url.value(), custom)
            self.assertEqual(w.changed_paths(), [])


# -- sound device ------------------------------------------------------------------------------

class ModelPath(unittest.TestCase):
    def test_a_folder_is_no_model_file(self):
        from test_settings_conformance import ENVIRONMENTS, env_window
        window = env_window(self, ENVIRONMENTS['linux (all tools)'])
        field = window.settings['model_options.whispercpp.model_path'].widget
        with tempfile.TemporaryDirectory() as folder:
            field.set_value(folder)
            # #563: the model list under the field goes on to say which model is used instead, or that none is
            self.assertTrue(field.problem().startswith('找不到這個檔案'), field.problem())
            path = os.path.join(folder, 'ggml-x.bin')
            with open(path, 'wb') as f:
                f.write(b'x')
            field.set_value(path)
            self.assertEqual(field.problem(), '')


class FakeSd:
    def __init__(self):
        self.devices = [
            {'name': 'Speakers', 'max_input_channels': 0, 'hostapi': 0},
            {'name': 'Built-in Mic', 'max_input_channels': 2, 'hostapi': 0},
            {'name': 'USB Mic', 'max_input_channels': 1, 'hostapi': 0},
            {'name': 'USB Mic', 'max_input_channels': 1, 'hostapi': 1},
        ]

    def query_devices(self, device=None, kind=None):
        if kind == 'input':
            return self.devices[1]
        if device is None:
            return self.devices
        return self.devices[device]


class SoundDevice(unittest.TestCase):
    def test_listing_and_resolving(self):
        sd = FakeSd()
        self.assertEqual(sound_devices.list_input_devices(sd), (['Built-in Mic', 'USB Mic'], 'Built-in Mic'))
        self.assertIsNone(sound_devices.resolve_input_device(None, sd))
        self.assertEqual(sound_devices.resolve_input_device('USB Mic', sd), 2)   # default host API
        self.assertEqual(sound_devices.resolve_input_device(3, sd), 3)           # old index
        self.assertEqual(sound_devices.resolve_input_device('3', sd), 3)
        with mock.patch('builtins.print'):
            self.assertIsNone(sound_devices.resolve_input_device('Gone', sd))
        self.assertEqual(sound_devices.stored_device_name(2, sd), 'USB Mic')
        self.assertIsNone(sound_devices.stored_device_name(0, sd))               # not an input

    def test_dropdown_default_entry_old_index_and_absent_name(self):
        with mock.patch.object(sound_devices, 'stored_device_name', side_effect=lambda v: 'USB Mic' if v == 2 else v):
            w = window(self, **{'recording_options.sound_device': 2})
        s = w.settings['recording_options.sound_device']
        dropdown = s.widget.dropdown
        self.assertEqual(dropdown.itemText(0), '系統預設（目前：Built-in Mic）')
        self.assertIsNone(dropdown.itemData(0))
        self.assertEqual(s.value(), 'USB Mic')            # an old index is saved as its name
        s.widget.set_value('Old Mic')
        self.assertEqual(s.value(), 'Old Mic')            # kept, marked absent
        self.assertIn('未連接', dropdown.currentText())
        s.widget.set_value(None)
        self.assertIsNone(s.value())


# -- correction popup history ------------------------------------------------------------------

class PopupRows(unittest.TestCase):
    def test_exactly_visible_rows_no_partial_eleventh(self):
        import tempfile
        from whispernib.ui import correction_popup as cp
        tmp = tempfile.mkdtemp()
        with open(os.path.join(tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
            for i in range(12):
                f.write(f'20261205-10{i:02d}00-123.wav\t1.5\t合成的句子 {i}\n')
        with mock.patch.dict(os.environ, {cp.RECORDINGS_DIR_ENV: tmp}), \
                mock.patch.object(cp, 'active_window_id', return_value='0x1'):
            popup = cp.CorrectionPopup()
            self.addCleanup(dispose, popup)
            popup.open_popup()
            APP.processEvents()
            self.assertGreater(popup.list.count(), cp.VISIBLE_ROWS)
            viewport = popup.list.viewport().height()
            self.assertEqual(viewport, cp.VISIBLE_ROWS * popup._row_px)
            last = popup.list.visualItemRect(popup.list.item(cp.VISIBLE_ROWS - 1))
            nxt = popup.list.visualItemRect(popup.list.item(cp.VISIBLE_ROWS))
            self.assertEqual(last.bottom(), viewport - 1)   # the 10th row ends at the edge
            self.assertGreaterEqual(nxt.top(), viewport)    # nothing of the 11th shows
            popup.hide()


if __name__ == '__main__':
    unittest.main()
