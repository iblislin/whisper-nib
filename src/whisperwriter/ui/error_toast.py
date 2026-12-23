# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The toast that says a failure happened (0.3.0 #69): fomantic-qt's `Toast` (Fomantic's `$.toast`),
in the top right corner of the screen, with the reason in plain words as its title, what to do as
its one line of message and 「［詳細］」 at the end of that line; a click on it asks for the 診斷
page (`detailsRequested`), where the failure is listed with its traceback.

What it is made of
- A window of its own, because the program is mostly a tray icon and the dictation target is
  another program's window: frameless, always on top, never activated, no taskbar entry.
  `X11BypassWindowManagerHint` + `WindowDoesNotAcceptFocus` + `WA_ShowWithoutActivating`, the
  label's three properties (rec_indicator.py): this user's window manager follows the pointer, so
  an ordinary window the pointer crosses would take the focus out of the window being typed into.
  Unlike the label it takes mouse input (the click on the toast), so it is NOT transparent for
  input, and it is only as big as the toast with its shadow, up in the corner, for the few
  seconds it is shown.
- One toast at a time: a second failure of another category replaces the first (the diagnostics
  page lists both). fomantic-qt's `Toast` stacks since 0.4.0, and this window has room for one, so
  a failure that arrives while one is up gets a `Toast` of its own in its place (`_free_toast`).
  The same category within MERGE_WINDOW_S is one toast with a count after the title
  (`ToastMerger`): 「GPU 無法使用 ×3」.
- The message is one line, as the window's size is: the hint is cut with an ellipsis before the
  link when it is wider than the line, so the link never goes missing.
- Red (`error`) for a failure, yellow (`warning`) for one that was handled (the take was retried
  on the CPU and went through). Stays TOAST_DISPLAY_MS; hovering pauses it, a click closes it.

Without a compositing manager (X11, `rec_indicator.needs_mask`) a translucent window shows black
corners, so the window is cut to the toast's box instead: its shadow is lost there.

Behaviour is pinned by tests/test_error_toast.py.
"""
from fomantic_qt import toast as fomantic_toast
from fomantic_qt.config import css_px
from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QCursor, QFontMetricsF, QGuiApplication, QRegion
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from whisperwriter import error_log
from whisperwriter.ui.widgets.detach import detach
from whisperwriter.ui.rec_indicator import needs_mask, x11_compositor_running
from whisperwriter.ui.tokens import TOAST_DISPLAY_MS

ELLIPSIS = '…'
TIMES = '×'


def fit_message(hint, link, room, width_of):
    """`hint` and `link` as one line no wider than `room` (px, measured by `width_of(text)`): the
    hint cut with an ellipsis, never the link, when they do not fit together."""
    line = f'{hint} {link}'
    if width_of(line) <= room:
        return line
    cut = hint
    while cut and width_of(f'{cut}{ELLIPSIS} {link}') > room:
        cut = cut[:-1]
    return f'{cut.rstrip()}{ELLIPSIS} {link}'


class ErrorToaster(QWidget):
    """Shows one failure at a time as a toast; see the module docstring.

    clock: seconds (default time.monotonic) for the 60 s merge, a test's seam; screen_source: a
    callable returning the QRect of the screen's available area to sit in (default: the screen
    under the pointer); compositor_probe: asked once on xcb, as the label's is."""

    detailsRequested = Signal()

    def __init__(self, clock=None, screen_source=None, compositor_probe=x11_compositor_running):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.X11BypassWindowManagerHint | Qt.WindowDoesNotAcceptFocus
                            | Qt.Tool)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        platform = QGuiApplication.platformName()
        self.masked = needs_mask(platform, compositor_probe() if platform == 'xcb' else True)
        self.setAttribute(Qt.WA_TranslucentBackground, not self.masked)
        self._merger = error_log.ToastMerger(**({'clock': clock} if clock else {}))
        self._screen_source = screen_source or self._screen_under_pointer
        self._shown = {}
        # The host rectangle of fomantic-qt's toast: the box plus Fomantic's container distance
        # from the corner, on the two sides the corner touches.
        probe = fomantic_toast.layout(1000.0, 1000.0, 'top right', True, False, margin=0.0)
        self._distance = 1000.0 - probe.box.right()
        self._host = (probe.box.width() + 2 * self._distance,
                      probe.container.height() + 2 * self._distance)
        QVBoxLayout(self).setContentsMargins(0, 0, 0, 0)
        self.toast = self._new_toast()

    def _new_toast(self):
        toast = fomantic_toast.Toast(*self._host, 'top right', self)
        self.layout().addWidget(toast)
        toast.show()        # now: a layout counts a child that is not shown yet as empty (_place)
        toast.clicked.connect(self.detailsRequested)
        toast.phaseChanged.connect(self._phase_changed)
        return toast

    def _free_toast(self):
        """A `Toast` with nothing on it: the one there is, or, while that one still shows a failure
        (it would stack the next one under it, outside this window), a new one in its place."""
        if self.toast.boxes():
            self.toast.phaseChanged.disconnect(self._phase_changed)     # its end is not ours
            detach(self.toast, delete=True)
            self.toast = self._new_toast()

    # -- showing ---------------------------------------------------------------------------------
    def notify(self, entry):
        """Show `entry` (an error_log entry): a new toast, or the running one counted up when
        it is the same category again within a minute."""
        self._free_toast()
        count = self._merger.count(entry['category'])
        title = error_log.entry_title(entry)
        if count > 1:
            title = f'{title} {TIMES}{count}'
        message = fit_message(error_log.entry_hint(entry), error_log.details_link(),
                              self.text_room(), self.text_width)
        cls = ('warning' if entry.get('fallback') or entry.get('code') in error_log.WARNING_CODES
               else 'error')
        self._shown = {'title': title, 'message': message, 'cls': cls}
        self.toast.show_toast(message, title=title, cls=cls, display_time=TOAST_DISPLAY_MS)
        self._place()
        if self.masked:
            self.setMask(QRegion(self.toast_box_local().toRect()))
        self.show()
        self.raise_()

    def shown(self):
        """{'title', 'message', 'cls'} of the toast last shown (empty before the first)."""
        return dict(self._shown)

    def display_time_ms(self):
        return TOAST_DISPLAY_MS

    def _phase_changed(self, phase):
        # 'collapse' (since fomantic-qt 0.4.0): faded out, only its place is still closing. The
        # window would stand there empty for half a second, black without a compositor.
        if phase in ('collapse', 'gone'):
            self.hide()

    # -- geometry ----------------------------------------------------------------------------------
    @staticmethod
    def _screen_under_pointer():
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        return screen.availableGeometry()

    def _place(self):
        """The host rectangle's top right corner on the screen's: the toast then sits the
        container distance in from both edges, as Fomantic's `top right` container does."""
        area = QRect(self._screen_source())
        outset = self.toast.margins[3]
        self.adjustSize()
        host_w = self.toast.sizeHint().width() - self.toast.margins[1] - outset
        self.move(QPoint(area.right() + 1 - round(host_w) - round(outset),
                         area.top() - round(self.toast.margins[0])))

    def toast_box_local(self):
        """The toast's box in this window's coordinates (QRectF)."""
        return QRectF(self.toast.layout().box).translated(self.toast.pos())

    def toast_box_global(self):
        """The toast's box on the screen (QRect)."""
        rect = self.toast_box_local()
        return QRect(self.mapToGlobal(rect.topLeft().toPoint()), rect.size().toSize())

    # -- text ---------------------------------------------------------------------------------------
    def text_room(self):
        """The width of the toast's one line of text, px."""
        return self.toast.layout().message.width()

    @staticmethod
    def text_width(text, title=False):
        """How wide `text` is drawn in the toast: the message's font, or the (bold, larger)
        title's."""
        if title:
            font = fomantic_toast.font(css_px(fomantic_toast.HEADER_PX),
                                       fomantic_toast.HEADER_WEIGHT)
        else:
            font = fomantic_toast.font(css_px(14.0), 400)
        return QFontMetricsF(font).horizontalAdvance(text)
