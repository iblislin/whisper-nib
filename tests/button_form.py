# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""What tests ask of a button's form (#450, ui-design.md section Look): a button with an icon and
a text is a labeled icon button. `wrong_forms` walks built widgets."""
import re

from PySide6.QtWidgets import QAbstractButton

from whisperwriter.ui.widgets.buttons import Button

# arrows, technical and geometric signs, dingbats, the full-width plus, pictographs
SIGN = re.compile('[\u2190-\u21ff\u2300-\u23ff\u25a0-\u27bf\u2b00-\u2bff\uff0b'
                  '\U0001f300-\U0001faff]')
# plain Qt buttons that are no `ui button` (class names)
NOT_UI_BUTTONS = {'_TabButton', '_DeleteButton'}


def sign_in(text):
    """A sign where an icon stands: at an end of the text. 「0.3 → 0.4」 is writing."""
    ends = text.strip()
    return bool(ends and (SIGN.match(ends[0]) or SIGN.match(ends[-1])))


def has_square(button):
    """The darker square of `ui labeled icon button` is painted."""
    return button.icon_background().alpha() > 0


def is_labeled(button):
    return has_square(button) and button.icon_rect().width() > 0


def wrong_forms(root):
    """[(button, why)] of every button under `root`, shown or not, that has an icon and a text in
    another form than the labeled one, or a sign in its text."""
    found = []
    for button in root.findChildren(QAbstractButton):
        text = button.text()
        if isinstance(button, Button):
            if sign_in(text):
                found.append((button, f'a sign in the text {text!r}'))
            elif button.icon_name() and text and not button.is_loading() and not is_labeled(button):
                found.append((button, f'{text!r} with {button.icon_name()!r} is not labeled'))
        elif (type(button).__name__ not in NOT_UI_BUTTONS and text
                and not button.icon().isNull()):
            found.append((button, f'a {type(button).__name__} with an icon and {text!r}'))
    return found
