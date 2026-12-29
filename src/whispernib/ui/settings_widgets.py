# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
WhisperWriter-specific settings widgets, composed from the generic `ui.widgets` components:

- KeyCaptureButton: 「錄製」 records a hotkey with the app's own key listener (key_capture.py);
- HotkeyListEditor: activation_key, a list of recorded chords;
- WinHotkeyInput: correction_popup.hotkey, one recorded Windows hotkey;
- SoundDeviceInput: the present input devices plus 系統預設（目前：<name>）, with a refresh;
- SettingPathField: a path chosen with the native picker, never typed (ui.widgets.path_field.PathField),
  with a note while an environment variable overrides it;
- the parse / serialise / validate functions that make ui.widgets.list_editor.ListEditor edit hotwords,
  opencc_keep and the replacements DSL: they load and save a list of items (rc.8: the stored
  form of these settings); a comma-separated string is still read, as the loader reads it.
"""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from whispernib import config_models
from whispernib import postprocess
from whispernib import sound_devices
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.key_capture import (
    ChordRecorder, chord_labels, chord_name, chord_text, unknown_key_names, win_hotkey_name,
)
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.inputs import Dropdown, TextInput
from whispernib.ui.widgets.chip_editor import ChipEditor
from whispernib.ui.widgets.list_editor import Column, ListEditor, TOGGLE
from whispernib.ui.widgets.path_field import PathField

# -- plain comma lists (hotwords, opencc_keep) ---------------------------------------------------

COMMA_MESSAGE = QT_TRANSLATE_NOOP(
    'settings_widgets', 'Cannot contain a comma (,): commas separate the items')


def _comma_message():
    return translate('settings_widgets', COMMA_MESSAGE)


def parse_comma_list(items):
    """['a', 'b'] -> [('a',), ('b',)]; blank items are dropped, as the readers do. A legacy
    comma-separated string ('a, b,c') is split into its items first."""
    return [(item,) for item in config_models.list_items(items)]


def serialise_comma_list(rows):
    """The list of items the rows hold (what is stored)."""
    return [row[0] for row in rows]


def validate_comma_item(row):
    value = row[0]
    if value is None or not value.strip():
        return translate('settings_widgets', 'Cannot be blank')
    if ',' in value:
        return _comma_message()
    return None


# -- replacements (docs/replacements-dsl.md) -----------------------------------------------------

def _dsl():
    # Imported lazily: transcription pulls in numpy, soundfile and the OpenAI client.
    from whispernib import transcription
    return transcription


def replacement_item(row):
    """(wrong, right, loose) -> one DSL item; right None (no '=>' yet) gives just the pattern."""
    wrong, right, loose = row
    pattern = ('~' if loose else '') + (wrong or '')
    return pattern if right is None else f'{pattern}=>{right}'


def parse_replacements(items):
    """Rows for the pair-list editor, from the DSL's own parser: one row per item.

    Items the DSL ignores still get a row, so the user sees and can fix them: an item without
    '=>' becomes (item, None, False), a loose rule with a non-ASCII pattern keeps its toggle
    on. Blank items carry nothing and are dropped. A legacy comma-separated string is split
    on its commas first (the list form has no such restriction inside an item).
    """
    t = _dsl()
    rows = []
    for item in t.replacement_items(items):
        if not item.strip():
            continue
        rules, problems = t.parse_replacement_rules([item])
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
    """The list of DSL items the rows hold (what is stored)."""
    return [replacement_item(row) for row in rows]


def validate_replacement(row):
    """None when the DSL accepts exactly this rule, else a zh-TW message (what is wrong and
    what is allowed). The check IS the DSL parser: the rule is written out as one item and
    parsed back; anything the grammar would read differently is rejected."""
    t = _dsl()
    wrong, right, loose = row
    wrong = (wrong or '').strip()
    if right is None:
        return translate('settings_widgets',
                         'Missing "=>": enter the replacement in the "Right" column')
    if not wrong:
        return translate('settings_widgets', 'The "Wrong" column cannot be blank')
    if postprocess.has_control(wrong + right.strip()):
        return translate('settings_widgets', 'A rule cannot contain a line break or a tab')
    rules, problems = t.parse_replacement_rules([replacement_item((wrong, right.strip(), loose))])
    for _item, reason in problems:
        if reason == t.REPLACEMENT_LOOSE_NON_ASCII:
            return translate('settings_widgets',
                             'Loose match only works for Latin letters and digits; '
                             'turn "Loose match" off for Chinese')
        return translate('settings_widgets', 'Wrong format: each rule is "wrong => right"')
    if len(rules) != 1 or rules[0] != (wrong, right.strip(), loose):
        if '=>' in wrong:
            return translate('settings_widgets', 'The "Wrong" column cannot contain =>')
        if wrong.startswith('~'):
            return translate('settings_widgets',
                             'The "Wrong" column cannot start with ~; turn "Loose match" on for '
                             'loose matching')
        return translate('settings_widgets', 'Wrong format: each rule is "wrong => right"')
    return None


WRONG_TIP = QT_TRANSLATE_NOOP(
    'settings_widgets', 'What the model writes when it gets the word wrong. It is replaced in every '
                        'dictation, whatever stands around it, so add only a form you have really '
                        'seen.')
RIGHT_TIP = QT_TRANSLATE_NOOP('settings_widgets', 'What is written instead, exactly as you type it.')
LOOSE_TIP = QT_TRANSLATE_NOOP(
    'settings_widgets', 'Capitals do not matter, and a space may be missing or doubled. For Latin '
                        'letters and digits only, not for Chinese.')


def make_list_editor(kind, fill=False):
    """The shared list editor configured for one `list:` kind of the schema. `fill`: ListEditor's."""
    if kind == 'replacements':
        return ListEditor(
            columns=[Column(translate('settings_widgets', 'Wrong'),
                            placeholder=translate('settings_widgets', 'Wrong (e.g. Darker)'),
                            tip=translate('settings_widgets', WRONG_TIP)),
                     Column(translate('settings_widgets', 'Right'),
                            placeholder=translate('settings_widgets', 'Right (e.g. Docker)'),
                            tip=translate('settings_widgets', RIGHT_TIP)),
                     Column(translate('settings_widgets', 'Loose match'), kind=TOGGLE,
                            tip=translate('settings_widgets', LOOSE_TIP))],
            parse=parse_replacements, serialise=serialise_replacements,
            validate_row=validate_replacement,
            count_text=lambda n: translate('settings_widgets', '%n rule(s)', '', n),
            visible_rows=8, fill=fill)
    # 'set' (opencc_keep) and 'ordered' (duplicates allowed, the order matters; no setting of the
    # form since #224 moved the hotwords to the 「詞庫」 page): single values, so the chip grid in 3 equal columns (rc.4).
    return ChipEditor(parse=parse_comma_list, serialise=serialise_comma_list,
                      validate_row=validate_comma_item, unique=kind == 'set', columns=3,
                      count_text=lambda n: translate('settings_widgets', '%n word(s)', '', n))


# -- key capture -----------------------------------------------------------------------------------

class _Relay(QObject):
    """Carries key events from the listener's thread to the GUI thread (queued signal)."""
    keyEvent = Signal(object, bool)     # (`event` is the method through which Qt delivers to this object)


class KeyCaptureButton(Button):
    """「錄製」: records the next key or chord.

    With a capture source (the live key listener) the recording uses exactly the backend that
    will later listen for the hotkey; without one (first run, before the listener exists) it
    falls back to Qt key events on the button, which cannot tell left from right modifiers.
    Click again to cancel.
    """

    live = Signal(str)          # the chord being held, while recording
    captured = Signal(object)   # the recorded key set (frozenset of KeyCode)
    cancelled = Signal()

    IDLE_TEXT = QT_TRANSLATE_NOOP('settings_widgets', 'Record')
    RECORDING_TEXT = QT_TRANSLATE_NOOP('settings_widgets', 'Press the keys (click again to cancel)')

    def __init__(self, source_provider=lambda: None, namer=chord_name, parent=None):
        super().__init__(translate('settings_widgets', self.IDLE_TEXT), parent=parent)
        self.source_provider = source_provider
        self.namer = namer
        self.recorder = None
        self._source = None
        self._relay = _Relay()
        self._relay.keyEvent.connect(self.feed, Qt.QueuedConnection)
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
        self.setText(translate('settings_widgets', self.RECORDING_TEXT))
        self.setDown(True)
        self._source = self.source_provider()
        if self._source is not None:
            relay = self._relay         # the listener's thread holds this, not the button (#134)
            self._source.begin(lambda key, pressed: relay.keyEvent.emit(key, pressed))
        else:
            self.grabKeyboard()

    def stop(self, cancel=False):
        if self._source is not None:
            self._source.end()
            self._source = None
        else:
            self.releaseKeyboard()
        recorder, self.recorder = self.recorder, None
        self.setText(translate('settings_widgets', self.IDLE_TEXT))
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
    from whispernib.key_listener import KeyCode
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
        # Up to 2 columns: the editor uses fewer when a chord's keys would not fit one line in
        # a column, and a key never clips -- the keys wrap instead (0.2.1 #36).
        self.editor = ChipEditor(keycap=True, adder=False, add_widget=self.capture, columns=2,
                                 parse=parse_comma_list, serialise=serialise_comma_list,
                                 validate_row=self.validate_chord, unique=True,
                                 duplicate_message=translate(
                                     'settings_widgets', 'This key combination is already listed'),
                                 parts=chord_labels,
                                 count_text=lambda n: translate('settings_widgets',
                                                                '%n hotkey(s)', '', n))
        layout.addWidget(self.editor)
        self.live_label = QLabel('')
        self.editor.tools.insertWidget(self.editor.tools.indexOf(self.capture) + 1,
                                       self.live_label, 1)
        self.capture.live.connect(lambda name: self.live_label.setText(chord_text(name)))
        self.capture.captured.connect(self.add_chord)
        self.capture.cancelled.connect(lambda: self.live_label.setText(''))

    @staticmethod
    def validate_chord(row):
        unknown = unknown_key_names(row[0] or '')
        if unknown == ['']:
            return translate('settings_widgets', 'Cannot be blank')
        if unknown:
            return translate('settings_widgets', 'Unknown keys: {keys}').format(
                keys=translate('settings_widgets', ', ', 'list separator').join(u.lower() for u in unknown))
        return None

    def add_chord(self, keys):
        message = self.editor.add_row((chord_name(keys),))
        self.live_label.setText(message or '')
        if message:
            self.editor.set_add_error(message)
        else:
            self.editor.set_add_error('')

    def value(self):
        return self.editor.value()

    def set_value(self, value):
        self.editor.set_value(value)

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
        self.display = TextInput()
        self.display.setReadOnly(True)
        self.capture = KeyCaptureButton(source_provider, namer=win_hotkey_name)
        self.display.set_action(self.capture)       # `ui action input`: one bar, no gap (#460)
        layout.addWidget(self.display, 1)
        self._value = ''
        self.capture.live.connect(lambda name: self.display.setText(self._shown(name)))
        self.capture.captured.connect(lambda keys: self.set_text(win_hotkey_name(keys)))
        self.capture.cancelled.connect(lambda: self.set_text(self._value))

    @staticmethod
    def _shown(name):
        """A stored or recorded hotkey as it reads on the keys ('ctrl+slash' -> 'Ctrl+/'); what
        is not a hotkey (yet) is shown as it is, and the error line says why (#161)."""
        from whispernib.win_hotkey import display_hotkey    # lazily: it imports PySide6
        try:
            return display_hotkey(name)
        except ValueError:
            return name

    def text(self):
        return self._value

    def set_text(self, value):
        changed = (value or '') != self._value
        self._value = value or ''
        self.display.setText(self._shown(self._value))
        if changed:
            self.changed.emit()

    def error(self):
        from whispernib import config_models
        return config_models.win_hotkey_error(self._value)    # the loader's own check


# The registry path is one long "word": a zero-width space after each backslash lets the label
# wrap it instead of widening the whole settings tab (seen in the offscreen screenshot).
_REG_PATH = '\\​'.join(
    ('HKEY_CURRENT_USER', 'Software', 'Microsoft', 'Windows', 'CurrentVersion', 'Explorer',
     'Advanced'))
WIN_LETTER_EXPLANATION = QT_TRANSLATE_NOOP(
    'settings_widgets',
    "Windows Explorer holds Win+{letter} by default{purpose}. "
    '"Make Win+{letter} available" adds {letter} to DisabledHotkeys in the registry key '
    '{registry} (the letters already there are kept; no administrator rights needed), then '
    'reloads Explorer (the Windows desktop and taskbar). This is not a restart: the taskbar '
    'and desktop icons disappear for a second or two and come back, other programs are not '
    'affected, and only open Explorer folder windows are closed.')
WIN_LETTER_PURPOSE = {'Q': QT_TRANSLATE_NOOP(
    'settings_widgets', ' (it opens Search; use Win+S for Search afterwards)')}
RESTORE_TEXT = QT_TRANSLATE_NOOP(
    'settings_widgets',
    'Removes {letter} from DisabledHotkeys and reloads Explorer; Win+{letter} goes back to '
    'Windows. The correction popup then uses Ctrl+Alt+Q (or the other hotkey you set).')


def win_letter_explanation(letter):
    """The explanation of freeing Win+<letter>, in the interface language."""
    purpose = WIN_LETTER_PURPOSE.get(letter)
    return translate('settings_widgets', WIN_LETTER_EXPLANATION).format(
        letter=letter, registry=_REG_PATH,
        purpose=translate('settings_widgets', purpose) if purpose else '')


class WinHotkeyPanel(QWidget):
    """Settings → Correction popup (Windows): a Fomantic message naming the hotkey actually
    registered and why it is not the configured one, 「讓 Win+<letter> 可以使用」 while the
    configured Win+letter is not registered, and 「還原」 while the letter is in
    DisabledHotkeys. The work is win_hotkey.HotkeyController's; this only shows it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.controller = None
        # The height policy stays Qt's Preferred: with Maximum or Fixed a layout gives a widget whose height
        # follows its width no more than sizeHint(), the height at another width, and cuts it off.
        self.message = Message(None, '', variant='info')
        layout.addWidget(self.message)
        self.free_button = Button('', 'primary')
        self.free_button.clicked.connect(self.free)
        self.restore_button = Button(translate('settings_widgets', 'Restore'))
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
        self.message.setText(win_letter_explanation(letter) if offer else '')
        self.free_button.setText(
            translate('settings_widgets', 'Make Win+{letter} available').format(letter=letter)
            if letter else '')
        self.free_button.setVisible(offer)
        self.restore_button.setVisible(bool(letter) and c.letter_freed())

    def free(self):
        from whispernib.ui.widgets.modal import Modal
        letter = self.controller.win_letter()
        title = translate('settings_widgets', 'Make Win+{letter} available').format(letter=letter)
        text = (win_letter_explanation(letter) + '\n\n'
                + translate('settings_widgets', 'Continue?'))
        if not Modal.confirm(self, title, text, yes=translate('settings_widgets', 'Continue'),
                             no=translate('settings_widgets', 'Cancel')):
            return
        try:
            self.controller.free_letter()
        except (OSError, ValueError) as e:
            Modal.message(self, title,
                          translate('settings_widgets', 'Could not finish: {error}').format(error=e))

    def restore(self):
        from whispernib.ui.widgets.modal import Modal
        letter = self.controller.win_letter()
        title = translate('settings_widgets', 'Restore Win+{letter}').format(letter=letter)
        text = translate('settings_widgets', RESTORE_TEXT).format(letter=letter)
        if not Modal.confirm(self, title, text, yes=translate('settings_widgets', 'Restore'),
                             no=translate('settings_widgets', 'Cancel')):
            return
        try:
            self.controller.restore_letter()
        except (OSError, ValueError) as e:
            Modal.message(self, title,
                          translate('settings_widgets', 'Could not finish: {error}').format(error=e))


class SoundDeviceInput(QWidget):
    """recording_options.sound_device: a dropdown of the present input devices."""

    changed = Signal()
    DEFAULT_LABEL = QT_TRANSLATE_NOOP('settings_widgets', 'System default (now: {name})')
    NO_DEFAULT_LABEL = QT_TRANSLATE_NOOP('settings_widgets', 'System default')

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.dropdown = Dropdown(scrolling=True)
        # rc.6 item 18 (c): an icon button; the word is its tooltip and its accessible name
        refresh = translate('settings_widgets', 'Refresh')
        self.refresh_button = Button(icon='arrows-clockwise')
        # as tall as the dropdown beside it (Fomantic's button box is a little shorter than its
        # input): the button fills the row, and the row is fixed at the dropdown's height, so
        # a tall window does not stretch it
        self.refresh_button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.refresh_button.setToolTip(refresh)
        self.refresh_button.setAccessibleName(refresh)
        self.refresh_button.setAccessibleDescription(
            translate('settings_widgets', 'List the recording devices connected now again'))
        layout.addWidget(self.dropdown, 1)
        layout.addWidget(self.refresh_button, 0)
        self.prefix_icon = None             # set_prefix_icon
        self._stored = None
        self.refresh_button.clicked.connect(self.refresh)
        self.dropdown.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.refresh()

    def set_prefix_icon(self, name):
        """`ui(prefix_icon=<Phosphor name>)`: a Fomantic `ui labeled input` label holding only
        that icon before the dropdown (1em, in the label's text colour)."""
        self.prefix_icon = name
        self.dropdown.set_label_icon(name)

    def error_parts(self):
        return [self.dropdown]

    def refresh(self):
        """List the devices present now; keep the current choice (marking it if absent)."""
        current = self.value() if self.dropdown.count() else self._stored
        names, default = sound_devices.list_input_devices()
        items = [(None, translate('settings_widgets', self.DEFAULT_LABEL).format(name=default)
                  if default else translate('settings_widgets', self.NO_DEFAULT_LABEL))]
        items += [(name, name) for name in names]
        if current is not None and current not in names:
            items.append((current, translate('settings_widgets', '{name} (not connected)').format(
                name=current)))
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


ENV_OVERRIDE_NOTE = QT_TRANSLATE_NOOP(
    'settings_widgets',
    'The environment variable {name} decides this now ({value}); the setting here takes '
    'effect only once that variable is unset.')


class SettingPathField(PathField):
    """A path setting (ui-design.md: never typed): ui.widgets.path_field.PathField, whose null value
    says what it resolves to, plus a note under it while an environment variable overrides
    the setting (precedence env var > config > default).

    `default_text` (callable) is the resolved default, shown as 「預設（目前：…）」; a setting
    with no default passes `unset_text` instead, shown as it is.
    """

    def __init__(self, mode, default_text=None, unset_text=None, env=None, environ=None,
                 start_folder=None, parent=None):
        from whispernib import app_paths
        # `mode` is the setting's `path` metadata: what its picker chooses and how the value
        # is checked.
        check = app_paths.folder_problem if mode == 'directory' else app_paths.file_problem
        # unset_text comes from the config models' metadata (English source, context
        # 'config_models'), translated here where it is shown.
        shown_unset = translate('config_models', unset_text) if unset_text else unset_text
        super().__init__(mode=mode, default_text=default_text or (lambda: shown_unset),
                         validate=check, start_folder=start_folder, parent=parent)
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
        self.note.setText(translate('settings_widgets', ENV_OVERRIDE_NOTE).format(
            name=self.env, value=value) if value else '')
        self.note.setVisible(bool(value))

    def text(self):
        return self.value() or ''
