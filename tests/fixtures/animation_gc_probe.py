# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_live_animation.py: a window that only a reference cycle refers to is
freed inside a tick of its own animation. Prints `survived <arm> <windows freed>` and exits 0, or
dies of SIGSEGV.

    python animation_gc_probe.py <arm> [rounds]

It runs the collector at the entry of the slot, at the animation's last frame. That is where CPython
runs a pass that is due (measured with 3.14.10: `gc.callbacks` finds the slot's frame at its RESUME).

Why it crashed: the animation was a C++ child of the widget, so it died with the window while Qt was
emitting its `valueChanged`. At the last frame QAbstractAnimation::setCurrentTime then calls stop() on
the freed object. The windows are never shown, so no paint or event handler takes part: a window
collected inside one of those is another fault (an owner must hold its window).

Run it with MALLOC_PERTURB_=165 (glibc): freed memory is overwritten, and luck plays no part.
"""
import faulthandler
import gc
import os
import sys
import weakref

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
if sys.platform != 'win32':
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))    # a crash here is no news: leave no core
faulthandler.enable()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLineEdit, QListWidget, QScrollArea, QScrollBar, QVBoxLayout, QWidget,
)

app = QApplication([])

from whisperwriter.transcripts import live_session  # noqa: E402
from whisperwriter.ui import app_window, block_glide, capture_label, motion  # noqa: E402
from whisperwriter.ui import ratio_bar, rec_indicator, theme  # noqa: E402
from whisperwriter.ui.widgets import (  # noqa: E402
    fold_slide, form_state, leaving_rows, screen_beat, scrollbar, table, vertical_tabs,
)

DURATION_MS = 40
LIMIT_MS = 1000             # for one window; 50 of them stay below the 240 s of the test


class Window(QWidget):
    pass


def glide(window):
    window.glide = motion.Glide(DURATION_MS, theme.EASE_IN_OUT, window)
    window.glide.start(100)
    return window.glide.animation


def logo(window):
    banner = app_window.LogoBanner(window, spin=True)
    banner._spin.start()
    return banner._spin


def light(window):
    banner = app_window.LogoBanner(window, light=True)
    banner.light.glide.start(30)
    return banner.light.glide.animation


def ratio(window):
    bar = ratio_bar.RatioBar((theme.BLUE, theme.GREEN), window)
    bar.set_counts(1, 9)
    bar.set_counts(9, 1)
    return bar._animation


def tab(window):
    owner = vertical_tabs.VerticalTabs()
    owner.setParent(window)
    owner.addTab(QWidget(), 'One', window.windowIcon())
    button = owner.findChild(vertical_tabs._TabButton)
    button._fade.start()
    return button._fade


def scroll(window):
    fade = scrollbar.ScrollbarFade.install(QScrollBar(window))
    fade.set_hovered(True)
    return fade.animation


def focus(window):
    edit = QLineEdit(window)
    fade = form_state.FocusFade.install(edit)
    fade._current = fade.focus_color()      # as if it had the focus until now
    fade.refresh(animate=True)
    return fade.animation


def morph(window):
    window.badge = rec_indicator.RecIndicator()
    window.badge.setParent(window)
    window.badge.morph.start()
    return window.badge.morph


def pulse(window):
    window.badge = rec_indicator.RecIndicator()
    window.badge.setParent(window)
    window.badge.pulse.setLoopCount(1)      # an endless one has no last frame
    window.badge.pulse.start()
    return window.badge.pulse


def fold(window):
    area = QScrollArea(window)
    area.setWidgetResizable(True)
    page = QWidget()
    lines = table.Table(('Name', 'State'), parent=page)
    lines.set_rows([table.group('Older', collapsible=True), ('one', '1'), ('two', '2')])
    column = QVBoxLayout(page)
    column.addWidget(lines)
    column.addStretch()
    area.setWidget(page)
    area.resize(400, 400)
    area.grab()                 # (it lays the page of a window out that is not shown)
    return fold_slide.FoldSlide.start(lines, 0, area, True, lambda opening: lines.open_group(0, False),
                                      table.grow_at_once).animation


def leaving(window):
    rows = leaving_rows.LeavingRows(QListWidget(window), theme.qcolor(theme.PAGE_BACKGROUND))
    rows._running = True                    # as `play` does for a list that is on the screen
    app.installEventFilter(rows)
    rows._go()
    return rows.animation


def block(window):
    area = QScrollArea(window)
    page = QWidget()
    moved = QWidget(page)
    moved.resize(100, 40)
    page.resize(300, 300)
    area.setWidget(page)
    area.resize(400, 400)
    before = block_glide._Page(area, moved)     # as `start` does for a page that is on the screen
    moved.move(0, 100)
    return block_glide.BlockGlide(area, before, block_glide._Page(area, moved)).animation


class Recorded(QObject):
    """What capture_label.CaptureLabel asks of a recording."""
    changed = Signal()

    def recording(self):
        return True

    def source(self):
        return live_session.AudioSource('m', 'Islet Meeting', True)

    def state(self):
        return live_session.SessionState(phase=live_session.RECORDING)


def aside(window):
    window.recorded = Recorded(window)
    window.small = capture_label.CaptureLabel(window.recorded)
    window.small.setParent(window)
    window.small.glide.start()
    return window.small.glide


def beat(window):
    """The timer of a movement that a widget draws from its own clock (#407)."""
    window.beat = screen_beat.ScreenBeat(window)
    window.beat.start()
    return window.beat.animation


class Ticking(QWidget):
    """The control for a QTimer: a child of its widget, deleted inside its own timeout."""

    def __init__(self, parent):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._timer_slot)
        self.timer.start(10)

    def _timer_slot(self):
        pass


def timer(window):
    window.ticking = Ticking(window)


ARMS = {'glide': glide, 'logo': logo, 'light': light, 'ratio': ratio, 'tab': tab, 'scroll': scroll, 'focus': focus,
        'morph': morph, 'pulse': pulse, 'fold': fold, 'leaving': leaving, 'block': block,
        'aside': aside, 'beat': beat, 'timer': timer}
SLOTS = {'_tick', '_set_nib_angle', '_eased', '_fade_tick', '_apply', '_morph_frame', '_breathe',
         '_step', '_glided', '_timer_slot', 'slot'}


def loop(ms, done=lambda: False):
    """Run Qt's events for `ms`, or until `done()`."""
    run = QEventLoop()
    look = QTimer()
    look.timeout.connect(lambda: done() and run.quit())
    look.start(5)
    QTimer.singleShot(ms, run.quit)
    run.exec()


def collect_at(animation):
    """Run the collector at the entry of the first slot called at the animation's last frame: by Qt in
    `loop` (a QTimer), or by the frame clock of fomantic-qt in its `_move`."""
    def entered(frame, event, _arg):
        if event != 'call' or frame.f_code.co_name not in SLOTS or not (
                frame.f_back.f_code is loop.__code__ or frame.f_back.f_code.co_name == '_move'):
            return
        if animation is not None and animation.currentTime() < animation.duration():
            return
        sys.setprofile(None)
        gc.collect()
    sys.setprofile(entered)


def main(arm, rounds):
    freed = 0
    gc.collect()
    gc.disable()                            # the scene says when the collector runs
    # Not every window dies inside a tick on a slow machine: `pulse` ends with the value it starts with,
    # so an animation that skips the frames between has no last tick. Then another window has its turn.
    for _ in range(10 * rounds):
        if freed == rounds:
            break
        window = Window()
        window.me = window
        animation = ARMS[arm](window)
        if animation is not None:
            animation.setDuration(DURATION_MS)
        gone = weakref.ref(window)
        collect_at(animation)
        del window, animation
        loop(LIMIT_MS,lambda: gone() is None)
        sys.setprofile(None)
        freed += gone() is None
        gc.collect()
        loop(1)
    print(f'survived {arm} {freed}', flush=True)


if __name__ == '__main__':
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 5)
