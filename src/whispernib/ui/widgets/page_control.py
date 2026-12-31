# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control that turns the pages of a list, 「‹ 1/3 ›」 (#537; candidate_popup.py).

It is fomantic-qt's `ui mini labeled button`: an icon button, a label that is not a link, and a second icon button.
Its size and its font are those of the library's `mini`, which follows the font that the theme configures
(11/14 of it, the size of the list's small print). Its owner knows the size hint, which is the same on every page,
`set_page`, and the signal `turned`.

It never takes the keyboard. A turn of the wheel over it goes on to its parent; a click on the number or on a
disabled arrow goes nowhere.
"""
from fomantic_qt.button import LabeledButton
from PySide6.QtCore import QCoreApplication, QSize, Qt, Signal
from PySide6.QtWidgets import QWidget

FIGURE_SPACE = '\u2007'     # about as wide as a digit


class PageControl(QWidget):
    turned = Signal(int)        # -1: the page before, 1: the next one

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.NoFocus)
        self._pair = LabeledButton(icon='chevron left', label_link=False, size='mini', parent=self)
        self._pair.add_button(icon='chevron right')
        self._size = QSize()
        back, on = self.arrows()
        back.setAccessibleName(QCoreApplication.translate('widgets', 'Previous page'))
        on.setAccessibleName(QCoreApplication.translate('widgets', 'Next page'))
        for arrow in (back, on):
            arrow.setFocusPolicy(Qt.NoFocus)
        self._pair.clicked.connect(self._go_back)
        on.clicked.connect(self._go_on)
        self.set_page(0, 2)

    def _go_back(self):
        self.turned.emit(-1)

    def _go_on(self):
        self.turned.emit(1)

    def arrows(self):
        """The two parts to click, back and on."""
        return self._pair.button, self._pair.second_button

    def number(self):
        return self._pair.label_widget

    def set_page(self, page, pages):
        """Show page `page` (from 0) of `pages`; at the first and the last one an arrow is disabled."""
        # The size is that of the widest number. The number has as many places as that one, so that the label
        # hardly changes; what is left, a pixel, goes to the arrows (the library's "a wider widget").
        self._pair.set_label(f'{pages}/{pages}')
        self._size = self._pair.sizeHint()
        self._pair.set_label(f'{page + 1:{FIGURE_SPACE}>{len(str(pages))}}/{pages}')
        self.number().setAccessibleName(page_text(page, pages))
        back, on = self.arrows()
        back.setEnabled(page > 0)
        on.setEnabled(page < pages - 1)
        self.updateGeometry()

    def sizeHint(self):  # noqa: N802
        return self._size

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._pair.resize(self.size())

    def mousePressEvent(self, event):  # noqa: N802
        event.accept()          # the number, or a disabled arrow: no row and nothing behind it is meant

    def mouseReleaseEvent(self, event):  # noqa: N802
        event.accept()


def page_text(page, pages):
    """What a screen reader says of the number."""
    return QCoreApplication.translate('widgets', 'Page {page} of {pages}').format(page=page + 1, pages=pages)
