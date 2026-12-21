# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.text.loader` in a dimmer: the ring and the words of the engine-reload overlay (#16 F5, #202).

fomantic-qt's `Loader` (0.10.0: a text of several lines, `set_text`) with the call shape the
program has always used. It reads fomantic-qt's public API only. The loader centres itself in its
parent, the dimmer, and the overlay changes its words twice a second without restarting the ring.

    loader = Loader(dimmer, 'Reloading the engine…\\n4 s', inverted=True)
    loader.set_text('Reloading the engine…\\n5 s')

The ring turns only while the loader is shown, so a hidden one costs no timer ticks.
"""
from fomantic_qt.loader import Loader as FomanticLoader
from PySide6.QtCore import QVariantAnimation


class Loader(FomanticLoader):
    def __init__(self, parent, text='', inverted=True):
        super().__init__(parent, text, context='inverted-dimmer' if inverted else 'dimmer')
        self.inverted = bool(inverted)
        if not self.isVisible():
            self.animations()[0].stop()     # it turns from the first show (showEvent)

    def is_running(self):
        return self.animations()[0].state() == QVariantAnimation.State.Running

    def showEvent(self, event):
        super().showEvent(event)
        if self.is_active():
            self.animations()[0].start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.animations()[0].stop()
