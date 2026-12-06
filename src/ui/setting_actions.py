# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Buttons that sit beside a setting's control and DO something, drawn from the generic field
metadata `ui(action='<name>')` (rc.6 item 14): the settings window never names a setting, it
only asks `attach(name, field)` for the action the field declares.

    preview_sound   「試聽」 (Phosphor `play`): plays the completion chime once. The button does
                    not touch the setting's value; when the sound cannot be played the reason
                    shows under the setting (the field's hint) and goes away on the next success.

A new action is one entry in ACTIONS: its label and tooltip (English source, translated like
the window's own texts), its Phosphor icon and the function run when the button is clicked.
"""
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QPushButton

import icons
from i18n import QT_TRANSLATE_NOOP, translate
from semantic_qt.form import qcolor
from ui import theme

CONTEXT = 'setting_actions'
PREVIEW_SOUND = 'preview_sound'

_chime = None       # one player for every preview; made when the first one is asked for


def preview_chime():
    """The shared Chime of the previews (a Chime owns an AudioPlayer, so it needs the app)."""
    global _chime
    if _chime is None:
        from audio_player import Chime
        _chime = Chime()
    return _chime


def run_preview_sound(field):
    """Play the chime; show why it did not play under the field, or clear an old reason."""
    chime = preview_chime()
    if chime.play():
        field.set_hint('')
    else:
        field.set_hint(translate('setting_actions', 'The sound cannot be played: {reason}').format(
            reason=chime.last_error or '?'))


ACTIONS = {
    PREVIEW_SOUND: {
        'text': QT_TRANSLATE_NOOP('setting_actions', 'Preview'),
        'tooltip': QT_TRANSLATE_NOOP('setting_actions', 'Play the sound once'),
        'icon': 'play',
        'run': run_preview_sound,
    },
}


def attach(name, field):
    """Add the button of action `name` to `field`; None for a name nobody defined."""
    action = ACTIONS.get(name)
    if action is None:
        return None
    button = QPushButton(translate(CONTEXT, action['text']))
    button.setToolTip(translate(CONTEXT, action['tooltip']))
    button.setObjectName(f'{name}_button')
    side = max(1, button.fontInfo().pixelSize())
    button.setIcon(icons.icon(action['icon'], side, qcolor(theme.BUTTON_TEXT)))
    button.setIconSize(QSize(side, side))
    button.clicked.connect(lambda _checked=False: action['run'](field))
    return field.add_action_button(button)
