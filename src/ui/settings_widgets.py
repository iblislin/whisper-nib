# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
WhisperWriter-specific settings widgets, composed from the generic `semantic_qt` components:

- KeyCaptureButton: 「錄製」 records a hotkey with the app's own key listener (key_capture.py);
- HotkeyListEditor: activation_key, a list of recorded chords;
- WinHotkeyInput: correction_popup.hotkey, one recorded Windows hotkey;
- SoundDeviceInput: the present input devices plus 系統預設（目前：<name>）, with a refresh;
- SettingPathField: a path chosen with the native picker, never typed (semantic_qt.PathField),
  with a note while an environment variable overrides it;
- the parse / serialise / validate functions that make semantic_qt.ListEditor edit hotwords,
  opencc_keep and the replacements DSL without changing their stored format.
"""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QWidget

import sound_devices
from key_capture import (
    ChordRecorder, chord_labels, chord_name, unknown_key_names, win_hotkey_name,
)
from semantic_qt import (
    ChipEditor, Column, Dropdown, FocusFade, ListEditor, Message, PathField, TOGGLE,
)
from semantic_qt.stylesheet import PRIMARY_VARIANT, VARIANT

# -- plain comma lists (hotwords, opencc_keep) ---------------------------------------------------

COMMA_MESSAGE = '不能包含逗號（,），逗號是項目之間的分隔'


def parse_comma_list(text):
    """'a, b,c' -> [('a',), ('b',), ('c',)]; empty items are dropped, as the readers do."""
    return [(part.strip(),) for part in (text or '').split(',') if part.strip()]


def serialise_comma_list(rows):
    return ', '.join(row[0] for row in rows)


def validate_comma_item(row):
    value = row[0]
    if value is None or not value.strip():
        return '不能是空白'
    if ',' in value:
        return COMMA_MESSAGE
    return None


# -- replacements (docs/replacements-dsl.md) -----------------------------------------------------

def _dsl():
    # Imported lazily: transcription pulls in numpy, soundfile and the OpenAI client.
    import transcription
    return transcription


def replacement_item(row):
    """(wrong, right, loose) -> one DSL item; right None (no '=>' yet) gives just the pattern."""
    wrong, right, loose = row
    pattern = ('~' if loose else '') + (wrong or '')
    return pattern if right is None else f'{pattern}=>{right}'


def parse_replacements(text):
    """Rows for the pair-list editor, from the DSL's own parser.

    Items the DSL ignores still get a row, so the user sees and can fix them: an item without
    '=>' becomes (item, None, False), a loose rule with a non-ASCII pattern keeps its toggle
    on. Empty items (a trailing comma) carry nothing and are dropped.
    """
    t = _dsl()
    rows = []
    for item in (text or '').split(','):
        if not item.strip():
            continue
        rules, problems = t.parse_replacement_rules(item)
        if rules:
            rows.append(rules[0])
            continue
        raw = problems[0][0] if problems else item.strip()
        if '=>' in raw:
            wrong, right = (p.strip() for p in raw.split('=>', 1))
            loose = wrong.startswith('~')
            rows.append((wrong[1:].strip() if loose else wrong, right, loose))
        else:
            loose = raw.startswith('~')
            rows.append((raw[1:].strip() if loose else raw, None, loose))
    return rows


def serialise_replacements(rows):
    return ', '.join(replacement_item(row) for row in rows)


def validate_replacement(row):
    """None when the DSL accepts exactly this rule, else a zh-TW message (what is wrong and
    what is allowed). The check IS the DSL parser: the rule is written out as one item and
    parsed back; anything the grammar would read differently is rejected."""
    t = _dsl()
    wrong, right, loose = row
    wrong = (wrong or '').strip()
    if right is None:
        return '缺少「=>」：請在「正確」欄填入要換成的字'
    if not wrong:
        return '「錯的」欄不能是空白'
    if ',' in wrong or ',' in right:
        return COMMA_MESSAGE
    rules, problems = t.parse_replacement_rules(replacement_item((wrong, right.strip(), loose)))
    for _item, reason in problems:
        if reason == t.REPLACEMENT_LOOSE_NON_ASCII:
            return '寬鬆比對（~）只能用於英數字的詞；中文請關掉「寬鬆」'
        return '格式不正確：每條規則是「錯的 => 正確」'
    if len(rules) != 1 or rules[0] != (wrong, right.strip(), loose):
        if '=>' in wrong:
            return '「錯的」欄不能包含 =>'
        if wrong.startswith('~'):
            return '「錯的」欄不能以 ~ 開頭；要寬鬆比對請打開「寬鬆」'
        return '格式不正確：每條規則是「錯的 => 正確」'
    return None


def make_list_editor(kind):
    """The shared list editor configured for one `list:` kind of the schema."""
    if kind == 'replacements':
        return ListEditor(
            columns=[Column('錯的', placeholder='錯的（例如 Darker）'),
                     Column('正確', placeholder='正確（例如 Docker）'),
                     Column('寬鬆 ~', kind=TOGGLE)],
            parse=parse_replacements, serialise=serialise_replacements,
            validate_row=validate_replacement, count_text=lambda n: f'共 {n} 條規則',
            visible_rows=8)
    # 'set' (opencc_keep) and 'ordered' (hotwords: duplicates allowed, the order is what
    # matters): single values, so the chip grid in 3 equal columns (rc.4).
    return ChipEditor(parse=parse_comma_list, serialise=serialise_comma_list,
                      validate_row=validate_comma_item, unique=kind == 'set', columns=3,
                      count_text=lambda n: f'共 {n} 個詞')


# -- key capture -----------------------------------------------------------------------------------

class _Relay(QObject):
    """Carries key events from the listener's thread to the GUI thread (queued signal)."""
    event = Signal(object, bool)


class KeyCaptureButton(QPushButton):
    """「錄製」: records the next key or chord.

    With a capture source (the live key listener) the recording uses exactly the backend that
    will later listen for the hotkey; without one (first run, before the listener exists) it
    falls back to Qt key events on the button, which cannot tell left from right modifiers.
    Click again to cancel.
    """

    live = Signal(str)          # the chord being held, while recording
    captured = Signal(object)   # the recorded key set (frozenset of KeyCode)
    cancelled = Signal()

    IDLE_TEXT = '錄製'
    RECORDING_TEXT = '按下按鍵…（再按一下取消）'

    def __init__(self, source_provider=lambda: None, namer=chord_name, parent=None):
        super().__init__(self.IDLE_TEXT, parent)
        self.source_provider = source_provider
        self.namer = namer
        self.recorder = None
        self._source = None
        self._relay = _Relay()
        self._relay.event.connect(self.feed, Qt.QueuedConnection)
        self.clicked.connect(self.toggle_recording)

    def is_recording(self):
        return self.recorder is not None

    def toggle_recording(self):
        if self.is_recording():
            self.stop(cancel=True)
        else:
            self.start()

    def start(self):
        self.recorder = ChordRecorder()
        self.setText(self.RECORDING_TEXT)
        self.setDown(True)
        self._source = self.source_provider()
        if self._source is not None:
            self._source.begin(lambda key, pressed: self._relay.event.emit(key, pressed))
        else:
            self.grabKeyboard()

    def stop(self, cancel=False):
        if self._source is not None:
            self._source.end()
            self._source = None
        else:
            self.releaseKeyboard()
        recorder, self.recorder = self.recorder, None
        self.setText(self.IDLE_TEXT)
        self.setDown(False)
        if cancel or recorder is None or not recorder.largest:
            self.cancelled.emit()
        else:
            self.captured.emit(recorder.largest)

    def feed(self, key, pressed):
        """One key event (GUI thread). Also the entry point tests drive."""
        if self.recorder is None or key is None:
            return
        if pressed:
            self.recorder.press(key)
        else:
            self.recorder.release(key)
        self.live.emit(self.namer(self.recorder.current()))
        if self.recorder.done:
            self.stop()

    # Qt fallback -------------------------------------------------------------------------------
    def keyPressEvent(self, event):
        if self.is_recording() and self._source is None:
            if not event.isAutoRepeat():
                self.feed(qt_key_to_keycode(event), True)
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self.is_recording() and self._source is None:
            if not event.isAutoRepeat():
                self.feed(qt_key_to_keycode(event), False)
            return
        super().keyReleaseEvent(event)


def qt_key_to_keycode(event):
    """A Qt key event as a key_listener.KeyCode (fallback capture; modifiers read as left)."""
    from key_listener import KeyCode
    key = event.key()
    special = {
        Qt.Key_Control: KeyCode.CTRL_LEFT, Qt.Key_Shift: KeyCode.SHIFT_LEFT,
        Qt.Key_Alt: KeyCode.ALT_LEFT, Qt.Key_AltGr: KeyCode.ALT_RIGHT,
        Qt.Key_Meta: KeyCode.META_LEFT, Qt.Key_Super_L: KeyCode.META_LEFT,
        Qt.Key_Super_R: KeyCode.META_RIGHT, Qt.Key_Space: KeyCode.SPACE,
        Qt.Key_Return: KeyCode.ENTER, Qt.Key_Enter: KeyCode.NUMPAD_ENTER, Qt.Key_Tab: KeyCode.TAB,
        Qt.Key_Backspace: KeyCode.BACKSPACE, Qt.Key_Escape: KeyCode.ESC,
        Qt.Key_Insert: KeyCode.INSERT, Qt.Key_Delete: KeyCode.DELETE, Qt.Key_Home: KeyCode.HOME,
        Qt.Key_End: KeyCode.END, Qt.Key_PageUp: KeyCode.PAGE_UP, Qt.Key_PageDown: KeyCode.PAGE_DOWN,
        Qt.Key_CapsLock: KeyCode.CAPS_LOCK, Qt.Key_NumLock: KeyCode.NUM_LOCK,
        Qt.Key_ScrollLock: KeyCode.SCROLL_LOCK, Qt.Key_Pause: KeyCode.PAUSE,
        Qt.Key_Print: KeyCode.PRINT_SCREEN, Qt.Key_Up: KeyCode.UP, Qt.Key_Down: KeyCode.DOWN,
        Qt.Key_Left: KeyCode.LEFT, Qt.Key_Right: KeyCode.RIGHT,
    }
    if key in special:
        return special[key]
    if Qt.Key_F1 <= key <= Qt.Key_F24:
        return KeyCode[f'F{key - Qt.Key_F1 + 1}']
    if Qt.Key_A <= key <= Qt.Key_Z:
        return KeyCode[chr(key)]
    digits = ('ZERO', 'ONE', 'TWO', 'THREE', 'FOUR', 'FIVE', 'SIX', 'SEVEN', 'EIGHT', 'NINE')
    if Qt.Key_0 <= key <= Qt.Key_9:
        return KeyCode[digits[key - Qt.Key_0]]
    return None


class HotkeyListEditor(QWidget):
    """activation_key: keycap chips, one recorded chord each (every key its own keycap with a
    readable name), added with 「錄製」."""

    def __init__(self, source_provider=lambda: None, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.capture = KeyCaptureButton(source_provider)
        # 2 columns, not 3: a chord of three keycaps (Ctrl + Shift + Space) does not fit a
        # third of the form's width (seen clipped in the offscreen screenshot).
        self.editor = ChipEditor(keycap=True, adder=False, add_widget=self.capture, columns=2,
                                 parse=parse_comma_list, serialise=serialise_comma_list,
                                 validate_row=self.validate_chord, unique=True,
                                 duplicate_message='這組按鍵已經在清單裡', parts=chord_labels,
                                 count_text=lambda n: f'共 {n} 組快捷鍵')
        layout.addWidget(self.editor)
        self.live_label = QLabel('')
        self.editor.tools.insertWidget(self.editor.tools.indexOf(self.capture) + 1,
                                       self.live_label, 1)
        self.capture.live.connect(self.live_label.setText)
        self.capture.captured.connect(self.add_chord)
        self.capture.cancelled.connect(lambda: self.live_label.setText(''))

    @staticmethod
    def validate_chord(row):
        unknown = unknown_key_names(row[0] or '')
        if unknown == ['']:
            return '不能是空白'
        if unknown:
            return '無法辨識的按鍵：' + '、'.join(u.lower() for u in unknown)
        return None

    def add_chord(self, keys):
        message = self.editor.add_row((chord_name(keys),))
        self.live_label.setText(message or '')
        if message:
            self.editor.set_add_error(message)
        else:
            self.editor.set_add_error('')

    def text(self):
        return self.editor.text()

    def set_text(self, text):
        self.editor.set_text(text)


class WinHotkeyInput(QWidget):
    """correction_popup.hotkey: the recorded combination, shown in a read-only box."""

    changed = Signal()

    def __init__(self, source_provider=lambda: None, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.display = QLineEdit()
        self.display.setReadOnly(True)
        FocusFade.install(self.display)
        self.capture = KeyCaptureButton(source_provider, namer=win_hotkey_name)
        layout.addWidget(self.display, 1)
        layout.addWidget(self.capture, 0)
        self._value = ''
        self.capture.live.connect(self.display.setText)
        self.capture.captured.connect(lambda keys: self.set_text(win_hotkey_name(keys)))
        self.capture.cancelled.connect(lambda: self.set_text(self._value))

    def text(self):
        return self._value

    def set_text(self, value):
        changed = (value or '') != self._value
        self._value = value or ''
        self.display.setText(self._value)
        if changed:
            self.changed.emit()

    def error(self):
        import config_models
        return config_models.win_hotkey_error(self._value)    # the loader's own check


# The registry path is one long "word": a zero-width space after each backslash lets the label
# wrap it instead of widening the whole settings tab (seen in the offscreen screenshot).
_REG_PATH = '\\​'.join(
    ('HKEY_CURRENT_USER', 'Software', 'Microsoft', 'Windows', 'CurrentVersion', 'Explorer',
     'Advanced'))
WIN_LETTER_EXPLANATION = (
    'Windows 的檔案總管預設佔用 Win+{letter}{purpose}。按下「讓 Win+{letter} 可以使用…」會在登錄檔 '
    + _REG_PATH + ' 的 '
    'DisabledHotkeys 加入 {letter}（原有的字母會保留，不需要系統管理員權限），再重新載入'
    '「檔案總管」（Windows 的桌面和工作列）。這不是重新開機：工作列和桌面圖示會消失一兩秒再出現，'
    '其他程式不受影響，只有已開啟的檔案總管資料夾視窗會被關閉。')
WIN_LETTER_PURPOSE = {'Q': '（開啟搜尋；之後搜尋請改用 Win+S）'}
RESTORE_TEXT = ('把 {letter} 從 DisabledHotkeys 移除並重新載入檔案總管，Win+{letter} 會還給 '
                'Windows。修正視窗會改用 Ctrl+Alt+Q（或你設定的其他快捷鍵）。')


class WinHotkeyPanel(QWidget):
    """Settings → Correction popup (Windows): a Fomantic message naming the hotkey actually
    registered and why it is not the configured one, 「讓 Win+<letter> 可以使用…」 while the
    configured Win+letter is not registered, and 「還原」 while the letter is in
    DisabledHotkeys. The work is win_hotkey.HotkeyController's; this only shows it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.controller = None
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.message = Message(None, '', variant='info')
        layout.addWidget(self.message)
        self.free_button = QPushButton('')
        self.free_button.setProperty(VARIANT, PRIMARY_VARIANT)
        self.free_button.clicked.connect(self.free)
        self.restore_button = QPushButton('還原')
        self.restore_button.clicked.connect(self.restore)
        self.message.add_action(self.free_button)
        self.message.add_action(self.restore_button)
        self.refresh()

    def set_controller(self, controller):
        if self.controller is not None:
            self.controller.changed.disconnect(self.refresh)
        self.controller = controller
        if controller is not None:
            controller.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        c = self.controller
        if c is None:
            self.message.set_header('')
            self.free_button.hide()
            self.restore_button.hide()
            return
        header, variant = c.explain()
        letter = c.win_letter()
        offer = bool(letter) and not c.in_use_as_configured()
        self.message.set_header(header)
        self.message.set_variant(variant)
        self.message.setText(WIN_LETTER_EXPLANATION.format(
            letter=letter, purpose=WIN_LETTER_PURPOSE.get(letter, '')) if offer else '')
        self.free_button.setText(f'讓 Win+{letter} 可以使用…' if letter else '')
        self.free_button.setVisible(offer)
        self.restore_button.setVisible(bool(letter) and c.letter_freed())

    def free(self):
        from semantic_qt import Modal
        letter = self.controller.win_letter()
        title = f'讓 Win+{letter} 可以使用'
        text = (WIN_LETTER_EXPLANATION.format(letter=letter,
                                              purpose=WIN_LETTER_PURPOSE.get(letter, ''))
                + '\n\n要繼續嗎？')
        if not Modal.confirm(self, title, text, yes='繼續', no='取消'):
            return
        try:
            self.controller.free_letter()
        except (OSError, ValueError) as e:
            Modal.message(self, title, f'無法完成：{e}')

    def restore(self):
        from semantic_qt import Modal
        letter = self.controller.win_letter()
        title = f'還原 Win+{letter}'
        if not Modal.confirm(self, title, RESTORE_TEXT.format(letter=letter),
                             yes='還原', no='取消'):
            return
        try:
            self.controller.restore_letter()
        except (OSError, ValueError) as e:
            Modal.message(self, title, f'無法完成：{e}')


class SoundDeviceInput(QWidget):
    """recording_options.sound_device: a dropdown of the present input devices."""

    changed = Signal()
    DEFAULT_LABEL = '系統預設（目前：{name}）'
    NO_DEFAULT_LABEL = '系統預設'

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.dropdown = Dropdown()
        self.refresh_button = QPushButton('重新整理')
        self.refresh_button.setToolTip('重新列出目前接上的錄音裝置')
        layout.addWidget(self.dropdown, 1)
        layout.addWidget(self.refresh_button, 0)
        self._stored = None
        self.refresh_button.clicked.connect(self.refresh)
        self.dropdown.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.refresh()

    def refresh(self):
        """List the devices present now; keep the current choice (marking it if absent)."""
        current = self.value() if self.dropdown.count() else self._stored
        names, default = sound_devices.list_input_devices()
        items = [(None, self.DEFAULT_LABEL.format(name=default) if default else self.NO_DEFAULT_LABEL)]
        items += [(name, name) for name in names]
        if current is not None and current not in names:
            items.append((current, f'{current}（未連接）'))
        self.dropdown.blockSignals(True)
        self.dropdown.set_items(items)
        self.dropdown.set_value(current)
        self.dropdown.blockSignals(False)

    def set_value(self, value):
        """A stored value: None, a device name, or an old index (shown as its device's name)."""
        name = sound_devices.stored_device_name(value)
        if name is None and value not in (None, ''):
            name = str(value)    # an index that refers to nothing now: keep it as it was
        self._stored = name
        self.dropdown.blockSignals(True)
        self.dropdown.set_items([])
        self.dropdown.blockSignals(False)
        self.refresh()
        self.changed.emit()

    def value(self):
        return self.dropdown.value()


ENV_OVERRIDE_NOTE = '目前由環境變數 {name} 決定（{value}），這裡的設定要等該變數取消後才會生效。'


class SettingPathField(PathField):
    """A path setting (ui-design.md: never typed): semantic_qt.PathField, whose null value
    says what it resolves to, plus a note under it while an environment variable overrides
    the setting (precedence env var > config > default).

    `default_text` (callable) is the resolved default, shown as 「預設（目前：…）」; a setting
    with no default passes `unset_text` instead, shown as it is.
    """

    def __init__(self, mode, default_text=None, unset_text=None, env=None, environ=None,
                 parent=None):
        import app_paths
        check = app_paths.folder_problem if mode == 'directory' else app_paths.file_problem
        super().__init__(mode=mode, default_text=default_text or (lambda: unset_text),
                         validate=check, parent=parent)
        if unset_text and default_text is None:
            self.DEFAULT_TEXT = '{path}'
            self._refresh()
        self.env = env
        self._environ = environ
        self.note = Message(None, '', variant='info')     # Fomantic `ui info message`
        self.layout().addWidget(self.note)
        self.refresh_note()

    def refresh_note(self):
        import os
        environ = os.environ if self._environ is None else self._environ
        value = environ.get(self.env) if self.env else None
        self.note.setText(ENV_OVERRIDE_NOTE.format(name=self.env, value=value) if value else '')
        self.note.setVisible(bool(value))

    def text(self):
        return self.value() or ''
