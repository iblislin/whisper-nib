# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every modal of the program as a Fomantic `ui tiny modal` (#16 F6, #203): fomantic-qt's `Modal`
(a dimmer over the window and the box scaling in) behind the call shape the program has always
used. It takes fomantic-qt's public API only (0.9.0): no private name of the library is read.

    if Modal.confirm(parent, '刪除？', '確定要刪除嗎？', yes='刪除', no='取消'): ...
    Modal.message(parent, '更新失敗', '連線逾時')

    m = Modal('有尚未套用的修改', '要怎麼處理？', parent)
    m.add_action('捨棄', 'discard')
    m.add_action('繼續編輯', REJECT)
    m.add_action('套用並關閉', 'apply', primary=True)
    m.exec()                     # Modal.Accepted / Modal.Rejected, blocks in a local event loop
    m.clicked_role()             # 'apply'; None after Esc

A modal with widgets, links or a text that changes is the same class: `content=` takes a widget,
`rich=True` allows links and bold (a text that looks like HTML is rich anyway, as a QLabel's
auto text was), `set_text` / `set_title` change what it says, and
`blocking=False` makes one that does not stop the program (`show_modal()` instead of `exec()`).

Where it is shown
- Over the window `parent` belongs to, when that window is on screen: the dimmer covers it, the
  box is centred in it and the other windows of the program stay usable (a QDialog blocked all of
  them). Closing that window ends `exec()`.
- With no parent, or when the window is not on screen (hidden to the tray, not shown yet), in a
  frameless window of its own, centred on the primary screen (the early start-up message of
  main.py). There is no page to dim then, so only the box is drawn (`dimmer=False`). The window is
  as wide as modal.css's computer width needs and cut to the box and its shadow (`setMask`).

The options the program chose (the defaults of fomantic-qt are Fomantic's)
- `closable=False`: a click beside the box does nothing, as the program's dimmer always did. Esc
  closes, also after such a click: while a blocking modal waits, its window gets no key (`eventFilter`).
- `blocking=True` (the default) for what blocked before; `blocking=False` for the two notices
  that never blocked (the restart warning and the Wayland notice).
- `duration` is 300 ms (`tokens.DURATION_FAST_MS`), the maintainer's wish of 2026-12-27; Fomantic's
  own is 500 ms. With the system's animations off it is 0. `exec()` returns when the box starts to
  scale OUT, so the answer does not wait 300 ms; `confirm` and `message` delete the modal when it has
  gone (`dispose()`).
- `selectable=True`: every text can be selected and copied (an error message), as before.
- `width_follows_em=True`: the box grows with the program's larger text (3 actions fit).
- The primary action takes the keyboard (`default_button`), so Enter chooses it.

While the box scales and the dimmer fades, a picture of the page lies between them and the page
(`page_picture.PageBackdrop`, #345): without it Qt paints the whole page again for each frame. What
changes in the page during these 300 ms shows when they are over.
"""
import math

from fomantic_qt import modal as fomantic_modal
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QRegion, QTransform
from PySide6.QtGui import Qt as QtGuiNamespace      # `mightBeRichText` is in this one
from PySide6.QtWidgets import QLabel, QWidget
from shiboken6 import isValid

from whispernib.ui import motion, tokens
from whispernib.ui.rec_indicator import needs_mask, x11_compositor_running
from whispernib.ui.widgets.colour import qcolor
from whispernib.ui.widgets.page_picture import WindowPicture, fade_over_picture, to_window_pixels
from whispernib.ui.widgets.wrapping_text import WrappingText

ACCEPT = 'accept'
REJECT = 'reject'
PICTURE = QEvent.Type(QEvent.registerEventType())       # to itself: take the picture of the page now

# A window of its own is as wide as modal.css's `computer` tier (from 992 px the box has a px
# width, not a share of the window) and as tall as the box and its shadow.
STANDALONE_WINDOW_WIDTH = 1000


def _asked(anywhere):
    """`anywhere` for the class that `confirm` and `message` make, only when it is asked for: a subclass or a
    stand-in without it goes on working."""
    return {'anywhere': True} if anywhere else {}


class StandaloneHost(QWidget):
    """The window of a modal that has no window to be in: transparent, cut to the box, and cut to
    the box without its shadow where the desktop cannot blend (X11 without a compositor)."""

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

    def __init__(self, title, text='', parent=None, *, content=None, rich=False, blocking=True, anywhere=False):
        if anywhere and (rich or content is not None):
            raise ValueError('a text that breaks anywhere is plain, and is the content')
        self._body = None
        if anywhere:
            content = WrappingText('')
        window = parent.window() if parent is not None else None
        if window is not None and not (window.isVisible() and not window.isMinimized()):
            window = None
        self._standalone = StandaloneHost() if window is None else None
        self._blocks = blocking         # it takes the input of its window, and dims it
        # the picture of the box while it scales and fades (Qt may send a resize before the rest is there)
        self._box_picture = None
        if self._standalone is not None:
            self._standalone.resize(STANDALONE_WINDOW_WIDTH, STANDALONE_WINDOW_WIDTH)
        is_rich = not anywhere and (rich or QtGuiNamespace.mightBeRichText(text))
        super().__init__(
            self._standalone or window, title, '' if anywhere else text, (), 'tiny', content=content,
            text_format='rich' if is_rich else 'plain', selectable=True, open_links=True,
            closable=False, duration=0 if motion.motion_reduced() else tokens.DURATION_FAST_MS,
            dimmer=self._standalone is None, blocking=blocking,
            scrolling=self._standalone is None, width_follows_em=True)
        if anywhere:
            # the label that the library made, and leaves empty here, has the font and the colour
            self._body = content
            content.set_line_height(f"{float(fomantic_modal.TOKENS['contentLineHeight']) * 100:g}%")
            content.look_like(self.findChild(QLabel))
            content.say(text)
            self.setAccessibleDescription(text)
        if self._standalone is not None:
            self._standalone.setWindowTitle(title)
        self._role = None
        self._result = self.Rejected
        self._primary = None
        self._backdrop = None           # and that of the page
        self.phaseChanged.connect(self._phase_changed)

    # actions -------------------------------------------------------------------------------
    def add_action(self, text, role=REJECT, primary=False, *, variant=None, default=False):
        """A button in the actions bar; clicking it closes the modal with `role` ('accept'
        accepts, anything else rejects; `clicked_role()` says which). The primary one is a
        primary button and takes the keyboard; `default` gives the keyboard to a button that is
        not primary (「取消」 beside a destructive one), and `variant` names another look ('red')."""
        button = self.add_button(text, variant or ('primary' if primary else 'default'))
        button.clicked.connect(lambda _checked=False, r=role: self.finish_with(r))
        if primary or default:
            self._primary = button
            self.set_default_button(button)
        self._refit()
        return button

    def actions(self):
        return list(self.buttons)

    def primary_button(self):
        if self._primary is not None:
            return self._primary
        return self.buttons[-1] if self.buttons else None

    def clicked_role(self):
        """The role of the action that closed the modal; None after Esc."""
        return self._role

    def result(self):
        return self._result

    def finish_with(self, role):
        """Close as if the action of `role` was clicked."""
        self._role = role
        self._result = self.Accepted if role == ACCEPT else self.Rejected
        self.hide_modal()

    def accept(self):
        self._result = self.Accepted
        self.hide_modal()

    def reject(self):
        self._result = self.Rejected
        self.hide_modal()

    def windowTitle(self):
        return self.title()         # a widget in a window: the name of what it asks

    # what the modal says and holds change the size of its window ------------------------------
    def set_title(self, title):
        super().set_title(title)
        self._refit()

    def text(self):
        return self._body.said() if self._body is not None else super().text()

    def set_text(self, text):
        if self._body is None:
            super().set_text(text)
        else:
            self._body.say(text)
            self.setAccessibleDescription(text)
            self.relayout()
        self._refit()

    def set_content(self, widget):
        super().set_content(widget)
        self._refit()

    def set_button_visible(self, button, visible):
        super().set_button_visible(button, visible)
        self._refit()

    # showing -------------------------------------------------------------------------------
    def show_modal(self):
        if self._standalone is not None:
            self._place_standalone()
            self._standalone.show()    # a shown window is activated by the window system
        opens = self.phase() in ('hidden', 'out')
        super().show_modal()
        self._cut_standalone()
        if opens:
            self._drop_pictures()
            if self.phase() == 'in':
                # the text has its height only now: without this a scroll bar shows until the end
                QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
                self._box_picture = self._picture_of_the_box()
                self._over_picture()

    def hide_modal(self):
        if self.phase() == 'in':            # as fomantic-qt does: first it is wholly there
            for animation in self.animations():
                animation.setCurrentTime(animation.duration())
        if self.phase() != 'shown':
            return
        box = self._picture_of_the_box()
        super().hide_modal()
        if self.phase() == 'out':
            self._box_picture = box
            if self not in Modal._running:      # (else when `exec` has returned)
                self._picture_soon()

    # keys that come to the window behind it ------------------------------------------------
    def eventFilter(self, obj, event):  # noqa: N802
        """fomantic-qt makes the modal an event filter of its window. A click on the title or on the
        dimmed page leaves no widget with the focus, and Qt then gives the keys to the window: its Esc
        and its Enter are not for a question that waits in front of it. Nor are its shortcuts: Qt asks
        with a ShortcutOverride first, and who accepts that gets a key press in place of the shortcut."""
        if event.type() in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) and self._blocks \
                and self.phase() in ('in', 'shown') and obj is self.parentWidget():
            if event.type() == QEvent.Type.ShortcutOverride:
                event.accept()
                return True
            key = event.key()
            if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                self.focusNextPrevChild(key == Qt.Key.Key_Tab)
            elif key == Qt.Key.Key_Escape and self.phase() == 'shown' and not event.isAutoRepeat():
                self.reject()
            return True
        return super().eventFilter(obj, event)

    # scaling and fading (#345) -------------------------------------------------------------
    def _picture_of_the_box(self):
        """The box and its shadow in device pixels, or None in a window of its own."""
        boxes = self.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
        if self._standalone is not None or len(boxes) != 1:
            return None
        box = boxes[0]
        return WindowPicture(self.window(), QRect(self.mapTo(self.window(), box.pos()), box.size()),
                             lambda painter: box.render(painter, self.mapTo(self.window(), box.pos()),
                                                        QRegion(), QWidget.RenderFlag.DrawChildren),
                             see_through=True)

    def _picture_soon(self):
        """The picture of the page when who asked has acted on the answer: a row that is gone is not
        shown again. An event and no timer: Qt paints after its events and before its timers, and one
        frame without the picture costs the whole page."""
        QCoreApplication.postEvent(self, QEvent(PICTURE))

    def event(self, event):
        if event.type() == PICTURE:
            if self._backdrop is None:
                # first the layouts that the answer has asked for
                QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
                self._over_picture()
            return True
        return super().event(event)

    def _over_picture(self):
        """While it scales and fades, the page behind it is a picture."""
        if self.phase() in ('in', 'out') and self._standalone is None and self.isVisible():
            self._backdrop = fade_over_picture(self)

    def _drop_pictures(self):
        self._box_picture = None
        backdrop, self._backdrop = self._backdrop, None
        if backdrop is not None and isValid(backdrop):
            backdrop.remove()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._box_picture = None        # perhaps another width: fomantic-qt paints the rest of the way

    def paintEvent(self, event):  # noqa: N802
        """fomantic-qt paints a layer as large as the window for each frame, and scales it up to the
        pixels of a screen with 150 %. The same colours come from a layer as large as the box."""
        picture = self._box_picture
        if picture is None or self.phase() not in ('in', 'out'):
            super().paintEvent(event)
            return
        parts, box = self.frame_parts(), self.box_geometry()
        dimmed = float(parts['dimmer']['opacity']) if self._blocks else 1.0
        opacity = float(parts['modal']['opacity'])
        scale = float(parts['modal']['transform'].partition('(')[2].partition(',')[0])
        ratio, at = picture.ratio, self.mapTo(self.window(), QPoint(0, 0))
        share = fomantic_modal.SETTINGS['origin']       # what stays in its place while the box scales
        origin = QPointF((at.x() + box.x() + box.width() * share[0]) * ratio,
                         (at.y() + box.y() + box.height() * share[1]) * ratio)
        turn = QTransform().translate(origin.x(), origin.y()).scale(scale, scale).translate(
            -origin.x(), -origin.y())
        here = QRectF(at.x() * ratio, at.y() * ratio, self.width() * ratio, self.height() * ratio).toAlignedRect()
        part = turn.mapRect(QRectF(picture.left, picture.top, picture.image.width(), picture.image.height())
                            ).toAlignedRect().adjusted(-1, -1, 1, 1).intersected(here)
        ground = qcolor(fomantic_modal.DIMMER['backgroundColor']) if self._blocks else Qt.GlobalColor.transparent

        layer = QImage(part.size(), QImage.Format.Format_ARGB32_Premultiplied)
        layer.fill(ground)
        painter = QPainter(layer)
        painter.translate(-part.left(), -part.top())
        painter.setOpacity(opacity)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setTransform(turn, True)
        painter.drawImage(QPoint(picture.left, picture.top), picture.image)
        painter.end()

        painter = QPainter(self)
        to_window_pixels(painter, self, ratio)
        painter.setOpacity(dimmed)
        for rest in QRegion(here).subtracted(QRegion(part)):
            painter.fillRect(rest, ground)
        painter.drawImage(part.topLeft(), layer)
        painter.end()

    @classmethod
    def running(cls):
        """The modal whose `exec()` is waiting now (the newest), or None: what a QDialog's
        `QApplication.activeModalWidget()` was."""
        return Modal._running[-1] if Modal._running else None

    def exec(self):
        self._role = None
        self._result = self.Rejected
        # No parent: the window can be deleted while the loop runs, and would take it along (#268).
        loop = QEventLoop()
        waiting = [True]

        def quit_loop(*_args):
            if waiting[0]:
                loop.quit()

        def phase(name):
            if name in ('out', 'hidden'):       # the answer is in: do not wait for the fade
                quit_loop()

        self.phaseChanged.connect(phase)
        # the window the modal is in goes away (closed, the program quits): nothing to wait for
        host = self._standalone or self.parentWidget()
        host.destroyed.connect(quit_loop)
        Modal._running.append(self)
        self.show_modal()
        if self.phase() not in ('out', 'hidden'):
            loop.exec()
        waiting[0] = False
        if self in Modal._running:
            Modal._running.remove(self)
        if isValid(self):
            self.phaseChanged.disconnect(phase)
            if self.phase() == 'out':
                self._picture_soon()
        return self._result

    def _phase_changed(self, name):
        if name in ('shown', 'hidden'):
            self._drop_pictures()
        if name == 'hidden' and self._standalone is not None:
            self._standalone.hide()

    def _context(self):
        return QSize(STANDALONE_WINDOW_WIDTH, STANDALONE_WINDOW_WIDTH)

    def _place_standalone(self):
        """Size the window to the box and its shadow and centre it on the primary screen."""
        host = self._standalone
        size = self.box_size(self._context())
        host.resize(STANDALONE_WINDOW_WIDTH,
                    math.ceil(size.height()) + 2 * fomantic_modal.OUTSET)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            host.move(screen.availableGeometry().center() - host.rect().center())

    def _cut_standalone(self):
        """The window is the box and its shadow: the rest of it is transparent and takes no click."""
        if self._standalone is None or self.phase() == 'hidden':
            return
        outset = fomantic_modal.OUTSET
        box = self.box_geometry().toAlignedRect()
        if not self._standalone.masked:
            box = box.adjusted(-outset, -outset, outset, outset)
        self._standalone.setMask(QRegion(box))

    def _refit(self):
        """The text, the title or the actions changed in a modal that is open: the window follows."""
        self._box_picture = None
        if self._standalone is not None and self.phase() != 'hidden':
            centre = self._standalone.geometry().center()
            size = self.box_size(self._context())
            self._standalone.resize(STANDALONE_WINDOW_WIDTH,
                                    math.ceil(size.height()) + 2 * fomantic_modal.OUTSET)
            self._standalone.move(centre - self._standalone.rect().center())
            self.relayout()
            self._cut_standalone()

    def deleteLater(self):
        self._drop_pictures()
        standalone, self._standalone = self._standalone, None
        super().deleteLater()
        if standalone is not None:
            standalone.hide()
            standalone.deleteLater()

    def dispose(self):
        """Delete the modal when it has gone: `exec()` returns as the box starts to scale out."""
        if self.phase() == 'hidden':
            self.deleteLater()
            return

        def gone(name):
            if name == 'hidden':
                self.deleteLater()
        self.phaseChanged.connect(gone)

    # helpers -------------------------------------------------------------------------------
    @classmethod
    def confirm(cls, parent, title, text, yes=None, no=None, *, variant=None, anywhere=False):
        """Ask; True when the primary action (`yes`, default OK) was chosen. `variant`: the look of
        that button, 'red' when it deletes (ui-design.md). `anywhere`: the text names a path (#510)."""
        yes = yes if yes is not None else QCoreApplication.translate('widgets', 'OK')
        no = no if no is not None else QCoreApplication.translate('widgets', 'Cancel')
        m = cls(title, text, parent, **_asked(anywhere))
        m.add_action(no, REJECT)
        m.add_action(yes, ACCEPT, primary=True, variant=variant)
        try:
            return m.exec() == cls.Accepted
        finally:
            m.dispose()

    @classmethod
    def message(cls, parent, title, text, ok=None, *, anywhere=False):
        """Tell; one primary action (default OK) closes it. `anywhere`: the text names a path (#510)."""
        ok = ok if ok is not None else QCoreApplication.translate('widgets', 'OK')
        m = cls(title, text, parent, **_asked(anywhere))
        m.add_action(ok, ACCEPT, primary=True)
        try:
            m.exec()
        finally:
            m.dispose()
