# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The confirmation and the message of the program as a Fomantic `ui tiny modal` (#16 F6, #203):
fomantic-qt's `Modal` (a dimmer over the window and the box scaling in) behind the call shape
the program has always used.

    if Modal.confirm(parent, '刪除？', '確定要刪除嗎？', yes='刪除', no='取消'): ...
    Modal.message(parent, '更新失敗', '連線逾時')

    m = Modal('有尚未套用的修改', '要怎麼處理？', parent)
    m.add_action('捨棄', 'discard')
    m.add_action('繼續編輯', REJECT)
    m.add_action('套用並關閉', 'apply', primary=True)
    m.exec()                     # Modal.Accepted / Modal.Rejected, blocks in a local event loop
    m.clicked_role()             # 'apply'; None after Esc or a click on the dimmer

Where it is shown
- Over the window `parent` belongs to, when that window is on screen: the dimmer covers it, the
  box is centred in it and the other windows of the program stay usable (a QDialog blocked all of
  them). Closing that window ends `exec()`.
- With no parent, or when the window is not on screen (hidden to the tray, not shown yet), in a
  frameless window of its own around the box, centred on the primary screen (the early start-up
  message of main.py). There is no page to dim then, so only the box is drawn: a Fomantic modal
  without a dimmer, and its window is no bigger than the box and its shadow.

What it takes and does not
- Title and text are painted plain text (newlines break lines): no links, no bold, not
  selectable. A modal that needs those, a widget in its content, a title or text that change while
  it is up, or a window that does not block, is a `ContentModal` (content_modal.py): fomantic-qt's
  `Modal` has no slot for a widget and no rich text.
- The actions are fomantic-qt `Button`s (`add_action` returns one); the primary action takes the
  keyboard when the box has scaled in, so Enter chooses it, Tab stays inside the modal, Esc
  rejects.
- `exec()` waits for the box to scale out (500 ms), and with the system's animations off the box
  appears and goes at once.
"""
import dataclasses
import math

from fomantic_qt import modal as fomantic_modal
from fomantic_qt._textflow import lu_floor, wrap
from fomantic_qt.button import Button
from fomantic_qt.config import css_px
from PySide6.QtCore import QCoreApplication, QEventLoop, QPointF, Qt
from PySide6.QtGui import QGuiApplication, QPainter, QRegion
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from whisperwriter.ui import motion
from whisperwriter.ui.rec_indicator import needs_mask, x11_compositor_running

ACCEPT = 'accept'
REJECT = 'reject'

# The window width the box is sized for when it has no window to measure: modal.css picks the tiny
# modal's width from the window's (a tablet and a phone get a share of it), and 1000 is a
# desktop's, where the width is the tiny modal's own 510 px.
STANDALONE_WINDOW_WIDTH = 1000
DESKTOP_WINDOW_WIDTH = 992          # modal.css: from here the width is a px token, not a share
TABLET_WINDOW_WIDTH = 800           # a width inside modal.css's tablet tier (768-991)
TINY_RATIO = 0.6                    # the tiny modal's share of a full-size one (modal.py _RATIOS)
MOBILE_SHARE = 0.95                 # the most of the window a box may take


class StandaloneHost(QWidget):
    """The window of a modal that has no window to be in: transparent, as big as the box and its
    shadow, and cut to the box where the desktop cannot blend (X11 without a compositor)."""

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        platform = QGuiApplication.platformName()
        self.masked = needs_mask(platform, x11_compositor_running() if platform == 'xcb' else True)
        self.setAttribute(Qt.WA_TranslucentBackground, not self.masked)


class Modal(fomantic_modal.Modal):
    """See the module docstring."""

    Accepted = 1        # what exec() returns, the values QDialog's constants have
    Rejected = 0
    _running = []       # the modals whose exec() is waiting, the newest last

    def __init__(self, title, text='', parent=None):
        window = parent.window() if parent is not None else None
        if window is not None and not (window.isVisible() and not window.isMinimized()):
            window = None
        self._standalone = StandaloneHost() if window is None else None
        super().__init__(self._standalone or window, title, text, (), 'tiny')
        if self._standalone is not None:
            self._standalone.setWindowTitle(title)
        self._role = None
        self._result = self.Rejected
        self._primary = None
        self.phaseChanged.connect(self._phase_changed)
        if motion.motion_reduced():
            for animation in self.animations():
                animation.setDuration(0)

    # actions -------------------------------------------------------------------------------
    def add_action(self, text, role=REJECT, primary=False):
        """A button in the actions bar; clicking it closes the modal with `role` ('accept'
        accepts, anything else rejects; `clicked_role()` says which)."""
        button = Button(text, 'primary' if primary else 'default', self._box)
        button.clicked.connect(lambda _checked=False, r=role: self._choose(r))
        self.buttons.append(button)
        if primary:
            self._primary = button
        if self.phase() != 'hidden':
            self.relayout()
            button.show()
        return button

    def text(self):
        return self._text

    def title(self):
        return self._title

    def windowTitle(self):
        return self._title        # a widget in a window: the name of what it asks, for tests and tools

    def actions(self):
        return list(self.buttons)

    def primary_button(self):
        if self._primary is not None:
            return self._primary
        return self.buttons[-1] if self.buttons else None

    def clicked_role(self):
        """The role of the action that closed the modal; None after Esc or a click on the
        dimmer."""
        return self._role

    def result(self):
        return self._result

    def _choose(self, role):
        self._role = role
        self._result = self.Accepted if role == ACCEPT else self.Rejected
        self.hide_modal()

    def accept(self):
        self._result = self.Accepted
        self.hide_modal()

    def reject(self):
        self._result = self.Rejected
        self.hide_modal()

    # showing -------------------------------------------------------------------------------
    def show_modal(self):
        if self._standalone is not None:
            self._place_standalone()
            self._standalone.show()    # a shown window is activated by the window system
        super().show_modal()

    @classmethod
    def running(cls):
        """The modal whose `exec()` is waiting now (the newest), or None: what a QDialog's
        `QApplication.activeModalWidget()` was."""
        return Modal._running[-1] if Modal._running else None

    def exec(self):
        self._role = None
        self._result = self.Rejected
        loop = QEventLoop(self)
        waiting = [True]

        def quit_loop(*_args):
            if waiting[0]:
                loop.quit()

        def phase(name):
            if name == 'hidden':
                quit_loop()

        self.phaseChanged.connect(phase)
        # the window the modal is in goes away (closed, the program quits): nothing to wait for
        host = self._standalone or self.parentWidget()
        host.destroyed.connect(quit_loop)
        Modal._running.append(self)
        self.show_modal()
        if self.phase() != 'hidden':
            loop.exec()
        waiting[0] = False
        if self in Modal._running:
            Modal._running.remove(self)
        if isValid(self):
            self.phaseChanged.disconnect(phase)
        return self._result

    def _phase_changed(self, name):
        if name == 'shown':
            primary = self.primary_button()
            if primary is not None:
                primary.setFocus(Qt.TabFocusReason)     # the main action takes the keyboard
        elif name == 'hidden' and self._standalone is not None:
            self._standalone.hide()

    def _compute_layout(self):
        """fomantic-qt's layout with the three things the program's texts need and its
        `layout()` does not do: the width follows the configured em like the text does (its px
        widths are the design's, 510 px for the tiny modal at a 14 px root, and three buttons of
        the program's 17 px text do not fit that), a newline ends a line (an error text and
        paragraphs), and a word wider than a line (a path) is broken instead of painted past
        the box."""
        if self._standalone is None:
            window, container = self.window().width(), self.parentWidget().width()
        else:
            window = container = STANDALONE_WINDOW_WIDTH
        width = fomantic_modal.modal_width(self._size, window, container)
        if window >= DESKTOP_WINDOW_WIDTH:
            width = min(css_px(width), MOBILE_SHARE * container)
        sizes = [b.sizeHint() for b in self.buttons]
        # `layout()` takes the width from the window's tier: the tablet tier is a share of the
        # container, which is how `width` is passed in
        share = fomantic_modal.TABLET_WIDTH * TINY_RATIO
        base = fomantic_modal.layout(self._size, TABLET_WINDOW_WIDTH, width / share, self._title,
                                     '', sizes)
        style = fomantic_modal.resolve(self._size)
        lines = wrap(self._text, base.width - 2 * style.content_pad, style.content_px, 400,
                     hard_breaks=True, overflow_wrap='anywhere')
        content_h = 2 * style.content_pad + len(lines) * lu_floor(style.content_line_height)
        moved = content_h - base.content_h
        return dataclasses.replace(
            base, content_lines=lines, content_h=content_h,
            buttons=[rect.translated(0, moved) for rect in base.buttons])

    def _place_standalone(self):
        """Size the window to the box and its shadow and centre it on the primary screen."""
        host = self._standalone
        layout = self._compute_layout()
        outset = fomantic_modal.OUTSET
        host.resize(math.ceil(layout.width) + 2 * outset, math.ceil(layout.height) + 2 * outset)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            host.move(area.center() - host.rect().center())
        if host.masked:
            host.setMask(QRegion(outset, outset, math.ceil(layout.width), math.ceil(layout.height)))

    # painting and mouse ---------------------------------------------------------------------
    def paintEvent(self, event):
        if self._standalone is None:
            super().paintEvent(event)
            return
        # nothing to dim: only the box while it scales and fades in and out (at rest it paints itself)
        if self.phase() == 'hidden' or self._snapshot is None:
            return
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        ox, oy = fomantic_modal.SETTINGS['origin']
        box = self.box_geometry()
        origin = QPointF(box.x() + box.width() * ox, box.y() + box.height() * oy)
        painter.translate(origin)
        painter.scale(self._scale, self._scale)
        painter.translate(-origin)
        painter.drawImage(self._box.geometry().topLeft(), self._snapshot)
        painter.end()

    def mouseReleaseEvent(self, event):
        if self._standalone is None:
            super().mouseReleaseEvent(event)
        else:
            event.accept()      # the margin round the box is its shadow, not a dimmer to click

    def deleteLater(self):
        standalone, self._standalone = self._standalone, None
        super().deleteLater()
        if standalone is not None:
            standalone.hide()
            standalone.deleteLater()

    # helpers -------------------------------------------------------------------------------
    @classmethod
    def confirm(cls, parent, title, text, yes=None, no=None):
        """Ask; True when the primary action (`yes`, default OK) was chosen."""
        yes = yes if yes is not None else QCoreApplication.translate('semantic_qt', 'OK')
        no = no if no is not None else QCoreApplication.translate('semantic_qt', 'Cancel')
        m = cls(title, text, parent)
        m.add_action(no, REJECT)
        m.add_action(yes, ACCEPT, primary=True)
        try:
            return m.exec() == cls.Accepted
        finally:
            m.deleteLater()

    @classmethod
    def message(cls, parent, title, text, ok=None):
        """Tell; one primary action (default OK) closes it."""
        ok = ok if ok is not None else QCoreApplication.translate('semantic_qt', 'OK')
        m = cls(title, text, parent)
        m.add_action(ok, ACCEPT, primary=True)
        try:
            m.exec()
        finally:
            m.deleteLater()
