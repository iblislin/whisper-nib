# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「Wayland」 at the top of the Recording options tab (#49 steps 7 and 8, docs/wayland-design.md
section 7), only in a Wayland session on Linux:

- the recording hotkey: whether it is seen in front of every program on THIS desktop, what does not
  work, and what to do about it (whisperwriter/wayland/shortcut.py);
- the paste permission of the RemoteDesktop portal, its state, and the button that asks for it. This
  half shows only where the desktop offers the portal (GNOME, KDE): elsewhere the paste needs no
  permission (sway, Hyprland) or cannot have one (whisperwriter/wayland/remote_keys.py).

The block only shows the states and starts set_up(). Before one of the desktop's dialogs opens, the
tooltip of the button says what it will look like, in the desktop's own words (GNOME's dialog may not
name the program; #237: it is a tooltip, not a paragraph beside the button).
"""
import functools
import os

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whisperwriter import key_capture
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.clipboard_calls import copy_text
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.flow_layout import FlowLayout
from whisperwriter.ui.widgets.header import DividingHeader
from whisperwriter.ui.widgets.inputs import TextInput
from whisperwriter.ui.widgets.worker_relay import WorkerRelay
from whisperwriter.wayland import remote_keys, shortcut

CONTEXT = 'wayland_block'
HEADER = QT_TRANSLATE_NOOP('wayland_block', 'Wayland')
PASTE = QT_TRANSLATE_NOOP('wayland_block', 'Paste into other programs: {state}')
STATES = {
    remote_keys.NOT_ASKED: QT_TRANSLATE_NOOP('wayland_block', 'not set up.'),
    remote_keys.ASKING: QT_TRANSLATE_NOOP(
        'wayland_block', 'answer the window the desktop has opened.'),
    remote_keys.ALLOWED: QT_TRANSLATE_NOOP('wayland_block', 'ready.'),
    remote_keys.ALLOWED_ONCE: QT_TRANSLATE_NOOP(
        'wayland_block', 'ready until WhisperNib ends: the desktop was told not to remember it.'),
    remote_keys.REFUSED: QT_TRANSLATE_NOOP(
        'wayland_block', 'not allowed. Dictated text stays on the clipboard.'),
}
REASONS = {
    remote_keys.TOKEN_LOST: QT_TRANSLATE_NOOP(
        'wayland_block', 'The desktop no longer knew the permission it gave, so it asks again.'),
    remote_keys.SESSION_ENDED: QT_TRANSLATE_NOOP(
        'wayland_block', 'The desktop ended the permission it gave for this run only.'),
    remote_keys.NEW_NAME: QT_TRANSLATE_NOOP(
        'wayland_block', 'The desktop now knows WhisperNib by its name, and permissions belong to '
        'the name, so it asks once more.'),
}
HINT_GNOME = QT_TRANSLATE_NOOP(
    'wayland_block', 'GNOME opens a window titled 「Remote Desktop」, which may not name WhisperNib. '
    'Turn on 「Allow Remote Interaction」, keep 「Remember This Selection」 ticked and choose '
    '「Share」: GNOME then does not ask again. While a dictation is pasted, the top bar shows a '
    'sharing indicator for a moment.')
HINT_OTHER = QT_TRANSLATE_NOOP(
    'wayland_block', 'The desktop asks once whether WhisperNib may press keys. Allow it, and let '
    'the desktop remember the choice.')
SET_UP = QT_TRANSLATE_NOOP('wayland_block', 'Set up')
ASK_AGAIN = QT_TRANSLATE_NOOP('wayland_block', 'Ask again')
BUTTONS = {remote_keys.NOT_ASKED: SET_UP, remote_keys.ASKING: SET_UP,
           remote_keys.REFUSED: ASK_AGAIN, remote_keys.ALLOWED_ONCE: ASK_AGAIN}

HOTKEY = QT_TRANSLATE_NOOP('wayland_block', 'Recording hotkey: {state}')
ONLY_X11 = QT_TRANSLATE_NOOP(
    'wayland_block', 'The key is seen only while a program that uses X11 is in front.')
HOTKEY_STATES = {
    shortcut.LISTENER: QT_TRANSLATE_NOOP('wayland_block', 'ready in every program.'),
    shortcut.NOT_ASKED: QT_TRANSLATE_NOOP('wayland_block', 'not set up.'),
    shortcut.ASKING: QT_TRANSLATE_NOOP(
        'wayland_block', 'answer the window the desktop has opened.'),
    shortcut.REFUSED: QT_TRANSLATE_NOOP('wayland_block', 'not allowed.'),
    shortcut.BOUND: QT_TRANSLATE_NOOP('wayland_block', 'ready in every program.'),
    shortcut.NO_KEY: QT_TRANSLATE_NOOP('wayland_block', 'the desktop has no key for it yet.'),
    shortcut.UNSUPPORTED: QT_TRANSLATE_NOOP(
        'wayland_block', 'this desktop does not pass one to programs.'),
    shortcut.TAKEN: QT_TRANSLATE_NOOP('wayland_block', 'the desktop uses this key itself.'),
}
USED_BY_DESKTOP = {
    shortcut.SETTINGS: QT_TRANSLATE_NOOP(
        'wayland_block', '{keys}: the desktop opens its settings with this key, so a press does not '
        'reach WhisperNib.'),
    shortcut.SCREENSHOT: QT_TRANSLATE_NOOP(
        'wayland_block', '{keys}: the desktop takes a screenshot with this key, so a press does not '
        'reach WhisperNib.'),
}
CHOOSE_ANOTHER = QT_TRANSLATE_NOOP(
    'wayland_block', 'Choose another key below, for example F14 to F18 or the right Ctrl. If a foot '
    'pedal sends this key, set the pedal to one of those.')
HOTKEY_REASONS = {
    shortcut.KEY_CHANGED: QT_TRANSLATE_NOOP(
        'wayland_block', 'You chose another key, which the desktop does not know yet.'),
    shortcut.UNKNOWN_PROGRAM: QT_TRANSLATE_NOOP(
        'wayland_block', 'The desktop does not recognise WhisperNib. Press "Set up"; if that does '
        'not help, start WhisperNib from the application menu and press it again.'),
    shortcut.NO_ENTRY: QT_TRANSLATE_NOOP(
        'wayland_block', 'WhisperNib could not add itself to the application menu.'),
    shortcut.NOT_POSSIBLE: QT_TRANSLATE_NOOP(
        'wayland_block', 'The desktop cannot be told this key. Choose another one below, for '
        'example the right Ctrl or F9.'),
    shortcut.LOST: QT_TRANSLATE_NOOP(
        'wayland_block', 'The connection to the desktop was lost. WhisperNib tries it again.'),
}
DESKTOP_KEY = QT_TRANSLATE_NOOP('wayland_block', 'The desktop says: {keys}.')
NO_RELEASE = QT_TRANSLATE_NOOP(
    'wayland_block', 'This desktop does not report when the key is let go. In the recording mode '
    'Hold, press once to start and once more to end.')
OTHER_KEYS = QT_TRANSLATE_NOOP(
    'wayland_block', '{keys}: seen only while a program that uses X11 is in front.')
NO_KEY_CONFIGURE = QT_TRANSLATE_NOOP('wayland_block', 'Choose one in the system settings.')
LINES = {
    'hyprland': QT_TRANSLATE_NOOP('wayland_block', 'Put this line into hyprland.lua:'),
    'sway': QT_TRANSLATE_NOOP('wayland_block', 'Put this line into the configuration of sway:'),
    '': QT_TRANSLATE_NOOP(
        'wayland_block', 'Bind this command to a key in the keyboard settings of the desktop:'),
}
HOTKEY_HINT = QT_TRANSLATE_NOOP(
    'wayland_block', 'The desktop gives a hotkey only to a program it knows. So WhisperNib first '
    'adds itself to the application menu (the file io.github.iblislin.whispernib.desktop in your '
    'home folder).')
HOTKEY_HINT_GNOME = QT_TRANSLATE_NOOP(
    'wayland_block', 'GNOME then opens a window titled 「Add Keyboard Shortcuts」 with your key '
    'filled in. Choose 「Add」. It does not ask again unless you choose another key.')
HOTKEY_HINT_OTHER = QT_TRANSLATE_NOOP(
    'wayland_block', 'The desktop may then ask whether WhisperNib may have the key. It does not '
    'ask again unless you choose another key.')
CONFIGURE = QT_TRANSLATE_NOOP('wayland_block', 'Change in the system settings')
COPY = QT_TRANSLATE_NOOP('wayland_block', 'Copy')
HOTKEY_BUTTONS = {shortcut.NOT_ASKED: SET_UP, shortcut.ASKING: SET_UP, shortcut.REFUSED: ASK_AGAIN}


def _post(relay, state, reason):
    """remote_keys' listener, on whichever thread changed the state: it holds the relay, never the
    block (.claude/rules/pyside-pitfalls.md, ui/widgets/worker_relay.py)."""
    relay.deliver((state, reason))


def is_gnome(environ=None):
    environ = os.environ if environ is None else environ
    return 'GNOME' in (environ.get('XDG_CURRENT_DESKTOP') or '').upper().split(':')


class WaylandBlock(QWidget):
    def __init__(self, remote, gnome=None, parent=None, keys=None, program=None):
        """remote: the RemoteKeys; keys: the ShortcutKeys, or None; program: a callable giving the
        file that starts this program (default: desktop_entry.program_file)."""
        super().__init__(parent)
        self.setObjectName('wayland_block')
        self.remote, self.keys = remote, keys
        if program is None:
            from whisperwriter.desktop_entry import program_file as program
        self._program = program
        gnome = is_gnome() if gnome is None else gnome
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.header = DividingHeader(translate(CONTEXT, HEADER))
        layout.addWidget(self.header)

        self.hotkey_label = self._line_of_state('wayland_hotkey_state')
        layout.addWidget(self.hotkey_label)
        self.line = TextInput()
        self.line.setObjectName('wayland_hotkey_line')
        self.line.setReadOnly(True)
        layout.addWidget(self.line)
        self.hotkey_button = self._button('wayland_hotkey_set_up', lambda: self.keys.set_up())
        self.hotkey_button.setToolTip('\n\n'.join(
            translate(CONTEXT, text)
            for text in (HOTKEY_HINT, HOTKEY_HINT_GNOME if gnome else HOTKEY_HINT_OTHER)))
        self.configure_button = self._button('wayland_hotkey_configure',
                                             lambda: self.keys.configure(), CONFIGURE)
        self.copy_button = self._button('wayland_hotkey_copy', self._copy_line, COPY)
        self.hotkey_row = QWidget()
        flow = FlowLayout(self.hotkey_row, spacing=layout.spacing())
        for button in (self.hotkey_button, self.configure_button, self.copy_button):
            flow.addWidget(button)
        layout.addWidget(self.hotkey_row)

        self.state_label = self._line_of_state('wayland_paste_state')
        layout.addWidget(self.state_label)
        # what the desktop will ask (#237): the tooltip of the state and of the button, while
        # there is something to ask for; plain text, so a Fomantic popup
        self.hint = translate(CONTEXT, HINT_GNOME if gnome else HINT_OTHER)
        self.paste_row = QWidget()
        row = QHBoxLayout(self.paste_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.button = self._button('wayland_paste_set_up', self.set_up)
        row.addWidget(self.button)
        row.addStretch(1)
        layout.addWidget(self.paste_row)

        self._relay = WorkerRelay()
        self._relay.ready.connect(self._changed)
        remote.listeners.append(functools.partial(_post, self._relay))
        self._hotkey_relay = WorkerRelay()
        if keys is not None:
            self._hotkey_relay.ready.connect(self.show_hotkey)
            keys.listeners.append(self._hotkey_relay.deliver)
        self.show_hotkey(keys.status if keys is not None else shortcut.Status())
        self.show_state(remote.state, remote.reason)

    @staticmethod
    def _line_of_state(name):
        label = QLabel()
        label.setObjectName(name)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _button(name, clicked, text=None):
        button = Button(translate(CONTEXT, text) if text else '')
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.clicked.connect(clicked)
        return button

    def set_up(self):
        self.remote.set_up()

    def _copy_line(self):
        copy_text(self.line.text())

    def _changed(self, message):
        self.show_state(*message)

    def _show_block(self):
        """Hidden while neither answer of the desktop is known, or neither half applies."""
        self.setVisible(self._paste_known or self._hotkey_known)

    # -- the hotkey ------------------------------------------------------------------------------

    def show_hotkey(self, status):
        state = status.state
        self._hotkey_known = state in HOTKEY_STATES
        line = self._line_for(status) if self._hotkey_known else None
        self.hotkey_label.setVisible(self._hotkey_known)
        self.line.setVisible(line is not None)
        self.copy_button.setVisible(line is not None)
        ask = state in HOTKEY_BUTTONS and status.reason != shortcut.NOT_POSSIBLE
        self.hotkey_button.setVisible(ask)
        self.hotkey_button.setEnabled(state != shortcut.ASKING)
        if ask:
            self.hotkey_button.setText(translate(CONTEXT, HOTKEY_BUTTONS[state]))
        configure = (status.configure and line is None
                     and state in (shortcut.BOUND, shortcut.NO_KEY, shortcut.TAKEN))
        self.configure_button.setVisible(configure)
        self.hotkey_row.setVisible(ask or configure or line is not None)
        if self._hotkey_known:
            self.hotkey_label.setText('\n'.join(self._sentences(status, line)))
        if line is not None:
            self.line.setText(line)
        self._paste_known = getattr(self, '_paste_known', False)
        self._show_block()

    def _line_for(self, status):
        """What the user has to bind where the desktop gives no key by itself, or None."""
        if status.state == shortcut.UNSUPPORTED or (
                status.state == shortcut.NO_KEY and self.keys.desktop == 'hyprland'):
            return shortcut.configuration_line(self.keys.desktop, self.keys.first_trigger(),
                                               self._program())
        return None

    def _sentences(self, status, line):
        state, reason = status.state, status.reason
        yield translate(CONTEXT, HOTKEY).format(state=translate(CONTEXT, HOTKEY_STATES[state]))
        if reason in HOTKEY_REASONS:
            yield translate(CONTEXT, HOTKEY_REASONS[reason])
        if not status.only_taken and state in (shortcut.NOT_ASKED, shortcut.REFUSED,
                                               shortcut.UNSUPPORTED, shortcut.NO_KEY):
            yield translate(CONTEXT, ONLY_X11)
        if state != shortcut.ASKING:
            for chord, use in status.taken:
                yield translate(CONTEXT, USED_BY_DESKTOP[use]).format(
                    keys=key_capture.chord_text(chord))
            if status.taken:
                yield translate(CONTEXT, CHOOSE_ANOTHER)
        if state == shortcut.BOUND:
            if status.keys:
                separator = translate(CONTEXT, ', ', 'between the keys')
                yield translate(CONTEXT, DESKTOP_KEY).format(keys=separator.join(status.keys))
            if status.no_release:
                yield translate(CONTEXT, NO_RELEASE)
            if status.other:
                separator = translate(CONTEXT, ', ', 'between the keys')
                yield translate(CONTEXT, OTHER_KEYS).format(
                    keys=separator.join(key_capture.chord_text(chord) for chord in status.other))
        if line is not None:
            yield translate(CONTEXT, LINES.get(self.keys.desktop, LINES['']))
        elif state == shortcut.NO_KEY and status.configure:
            yield translate(CONTEXT, NO_KEY_CONFIGURE)

    # -- the paste -------------------------------------------------------------------------------

    def show_state(self, state, reason=None):
        """Hidden while the desktop's answer is not known, and where it offers no portal."""
        self._paste_known = state in STATES
        self.state_label.setVisible(self._paste_known)
        self.paste_row.setVisible(state in BUTTONS)
        self._show_block()
        if not self._paste_known:
            return
        text = translate(CONTEXT, PASTE).format(state=translate(CONTEXT, STATES[state]))
        if reason in REASONS:
            text = f'{text} {translate(CONTEXT, REASONS[reason])}'
        self.state_label.setText(text)
        tip = self.hint if state in BUTTONS else ''
        self.state_label.setToolTip(tip)
        self.button.setToolTip(tip)
        self.button.setVisible(state in BUTTONS)
        self.button.setEnabled(state != remote_keys.ASKING)
        if state in BUTTONS:
            self.button.setText(translate(CONTEXT, BUTTONS[state]))
