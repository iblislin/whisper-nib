# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control of a place on the screen (#254, `ui(place=True)`): the button 「調整位置」. It holds the
value, {x, y}; it shows nothing of it and opens nothing itself (its owner connects `clicked`).

It follows the choice it stands beside (`ui(beside=...)`): the first time `custom` is chosen, while
the place is still the default, it takes the place of the fixed position shown before, so that
choosing 「自訂」 moves nothing.
"""
from PySide6.QtCore import Signal

from whisperwriter.i18n import translate
from whisperwriter.ui.label_place import CUSTOM, DEFAULT_PLACE, PLACES, read_place
from whisperwriter.ui.widgets.buttons import Button

CONTEXT = 'place_button'


class PlaceButton(Button):
    changed = Signal()          # the value is another one

    def __init__(self, value=None, parent=None):
        super().__init__(translate('place_button', 'Adjust the position'), parent=parent)
        self.setAutoDefault(False)
        self._value = read_place(value)._asdict()
        self._beside = None         # the option of the setting it stands beside, last seen

    def value(self):
        return dict(self._value)

    def set_value(self, value):
        """Hold `value`; anything that is no place is the default (label_place.read_place)."""
        value = read_place(value)._asdict()
        if value != self._value:
            self._value = value
            self.changed.emit()

    def follow(self, option):
        """The setting beside it now shows `option`."""
        before, self._beside = self._beside, option
        if option == CUSTOM and before in PLACES and read_place(self._value) == DEFAULT_PLACE:
            self.set_value(PLACES[before]._asdict())
