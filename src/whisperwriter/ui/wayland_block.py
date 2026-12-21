# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「Wayland」 at the top of the Recording options tab (#49 step 7, docs/wayland-design.md section 7):
the paste permission of the RemoteDesktop portal, its state, and the button that asks for it.

Shown only in a Wayland session on Linux, and only once the desktop is known to offer the portal
(GNOME, KDE): elsewhere the paste needs no permission (sway, Hyprland) or cannot have one. The
permission itself is whisperwriter/wayland/remote_keys.py; this block only shows it and starts
set_up(). Before the desktop's dialog opens, the tooltip of the title and of the button says what
it will look like, in the desktop's own words (GNOME's dialog may not name the program; #237: it
is a tooltip, not a paragraph beside the button).
"""
import functools
import os

from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.header import DividingHeader
from whisperwriter.ui.widgets.worker_relay import WorkerRelay
from whisperwriter.wayland import remote_keys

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


def _post(relay, state, reason):
    """remote_keys' listener, on whichever thread changed the state: it holds the relay, never the
    block (.claude/rules/pyside-pitfalls.md, ui/widgets/worker_relay.py)."""
    relay.deliver((state, reason))


def is_gnome(environ=None):
    environ = os.environ if environ is None else environ
    return 'GNOME' in (environ.get('XDG_CURRENT_DESKTOP') or '').upper().split(':')


class WaylandBlock(QWidget):
    def __init__(self, remote, gnome=None, parent=None):
        super().__init__(parent)
        self.setObjectName('wayland_block')
        self.remote = remote
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.header = DividingHeader(translate(CONTEXT, HEADER))
        layout.addWidget(self.header)
        self.state_label = QLabel()
        self.state_label.setObjectName('wayland_paste_state')
        self.state_label.setWordWrap(True)
        layout.addWidget(self.state_label)
        # what the desktop will ask (#237): the tooltip of the title and of the button, while
        # there is something to ask for; plain text, so a Fomantic popup
        self.hint = translate(CONTEXT, HINT_GNOME if (is_gnome() if gnome is None else gnome)
                              else HINT_OTHER)
        row = QHBoxLayout()
        self.button = Button()
        self.button.setObjectName('wayland_paste_set_up')
        self.button.setAutoDefault(False)
        self.button.clicked.connect(self.set_up)
        row.addWidget(self.button)
        row.addStretch(1)
        layout.addLayout(row)
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._changed)
        remote.listeners.append(functools.partial(_post, self._relay))
        self.show_state(remote.state, remote.reason)

    def set_up(self):
        self.remote.set_up()

    def _changed(self, message):
        self.show_state(*message)

    def show_state(self, state, reason=None):
        """Hidden while the desktop's answer is not known, and where it offers no portal."""
        known = state in STATES
        self.setVisible(known)
        if not known:
            return
        text = translate(CONTEXT, PASTE).format(state=translate(CONTEXT, STATES[state]))
        if reason in REASONS:
            text = f'{text} {translate(CONTEXT, REASONS[reason])}'
        self.state_label.setText(text)
        tip = self.hint if state in BUTTONS else ''
        self.header.setToolTip(tip)
        self.button.setToolTip(tip)
        self.button.setVisible(state in BUTTONS)
        self.button.setEnabled(state != remote_keys.ASKING)
        if state in BUTTONS:
            self.button.setText(translate(CONTEXT, BUTTONS[state]))
