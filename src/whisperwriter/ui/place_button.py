# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control of a place on the screen (#254, `ui(place=True)`): the button 「調整位置」. It holds the
value, {x, y}; it shows nothing of it and opens nothing itself (its owner connects `clicked`).

It follows the choice it stands beside (`ui(beside=...)`): the first time `custom` is chosen, while
the place is still the default, it takes the place of the fixed position in force, so that choosing
「自訂」 moves nothing.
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
        self._replaced = None       # what the place taken from a fixed position replaced

    def value(self):
        return dict(self._value)

    def set_value(self, value):
        """Hold `value`; anything that is no place is the default (label_place.read_place). It is
        the user's or the file's: it stays when `custom` is left again."""
        self._replaced = None
        self._hold(read_place(value)._asdict())

    def settle(self):
        """What it holds is applied, so it is the file's now."""
        self._replaced = None

    def follow(self, option, applied):
        """The setting beside it now shows `option`; `applied` is its value in force, where the label
        stands. (Not the option shown before: a key goes through 右方 to 「自訂」.) A place taken from a
        fixed position goes again when `custom` is left, so that a look at 「自訂」 leaves nothing to
        apply."""
        before, self._beside = self._beside, option
        if (option == CUSTOM and before not in (None, CUSTOM) and applied in PLACES
                and read_place(self._value) == DEFAULT_PLACE):
            self._replaced = self.value()
            self._hold(PLACES[applied]._asdict())
        elif option != CUSTOM and self._replaced is not None:
            replaced, self._replaced = self._replaced, None
            self._hold(replaced)

    def _hold(self, value):
        if value != self._value:
            self._value = value
            self.changed.emit()
