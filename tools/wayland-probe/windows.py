#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which kinds of window work natively on Wayland, and ways to keep the status label on XWayland (or
on layer-shell) while Qt's own windows are native (#236, docs/research/wayland-windows.md).

    windows.py [--label qt|x11|layer|process|none] [--popup S] [--again S] [--no-main] [--fullscreen]
               [--keep S]

A main window with an edit box opens first, on the platform QT_QPA_PLATFORM names. After 1.5 s the
label opens at the top centre of the screen and repaints 30 times a second:

  qt       a QWidget with the flags of RecIndicator, on Qt's own platform
  x11      no second Qt platform: Qt paints a QImage, and this process shows it in an
           override-redirect X11 window of its own through python-xlib
  layer    the same QImage on a wlr-layer-shell surface through whisperwriter.wayland.wire
  process  the QWidget in a second process that runs on xcb, driven by lines on its stdin

--popup S opens, S seconds after the start, a second window as the correction window does (frameless
dialog, placed at 60,60, activateWindow); --again S asks for the focus once more, as a second press of
its hotkey does while another program is in front. --no-main leaves the main window out;
--fullscreen makes it full-screen, so the label is over it, and a click there must reach it.
One line per fact goes to stdout: seconds since the start, then the words.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

STARTED = time.monotonic()
if '--child' in sys.argv:
    os.environ['QT_QPA_PLATFORM'] = 'xcb'

from PySide6.QtCore import QObject, QPoint, QSocketNotifier, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

SIZE = (240, 40)
TOP = 20
FPS = 30


def say(*words):
    print(f'{time.monotonic() - STARTED:.3f}', *words, flush=True)


def memory(pid='self'):
    rows = {}
    for line in Path(f'/proc/{pid}/smaps_rollup').read_text().splitlines()[1:]:
        name, value = line.split(':')
        rows[name] = int(value.split()[0]) / 1024
    private = rows['Private_Clean'] + rows['Private_Dirty']
    return f'rss={rows["Rss"]:.0f} pss={rows["Pss"]:.0f} private={private:.0f} MB'


def paint(painter, frame):
    """The label: a red pill with a bar that moves, so a stopped label can be seen."""
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(219, 40, 40))
    painter.drawRoundedRect(0, 0, *SIZE, 12, 12)
    painter.setBrush(QColor('white'))
    painter.drawRect(20 + frame % 200, 10, 6, 20)


class QtLabel(QWidget):
    """The flags of RecIndicator (ui/rec_indicator.py)."""

    def __init__(self):
        super().__init__(None)
        self.setWindowTitle('probe label')
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                            | Qt.X11BypassWindowManagerHint | Qt.WindowTransparentForInput
                            | Qt.WindowDoesNotAcceptFocus | Qt.Tool)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.frame = 0

    def mousePressEvent(self, _event):
        say('the label got a click')

    def start(self):
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.setGeometry(area.center().x() - SIZE[0] // 2, area.top() + TOP, *SIZE)
        self.show()
        self.raise_()

    def step(self, frame):
        self.frame = frame
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        paint(painter, self.frame)
        painter.end()


class MainWindow(QWidget):
    def mousePressEvent(self, _event):
        say('the main window got a click')


class ImageLabel:
    """A label that Qt only paints; a subclass puts the picture on the screen."""

    def step(self, frame):
        image = QImage(*SIZE, QImage.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        paint(painter, frame)
        painter.end()
        self.put(bytes(image.constBits()))


class X11Label(ImageLabel):
    def start(self):
        from Xlib import X, Xatom, display
        from Xlib.ext import shape
        self.X = X
        self.display = display.Display()
        screen = self.display.screen()
        visual = next(v['visual_id'] for depth in screen.allowed_depths if depth['depth'] == 32
                      for v in depth['visuals'] if v['visual_class'] == X.TrueColor)
        colormap = screen.root.create_colormap(visual, X.AllocNone)
        self.window = screen.root.create_window(
            (screen.width_in_pixels - SIZE[0]) // 2, TOP, *SIZE, 0, 32, X.InputOutput, visual,
            override_redirect=True, background_pixel=0, border_pixel=0, colormap=colormap)
        self.window.set_wm_name('probe label')
        # Without a type sway gives an override-redirect window the keyboard when it is mapped.
        atom = self.display.intern_atom
        self.window.change_property(atom('_NET_WM_WINDOW_TYPE'), Xatom.ATOM, 32,
                                    [atom('_NET_WM_WINDOW_TYPE_UTILITY')])
        # an empty input shape: every click goes to the window below
        self.window.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, [])
        self.gc = self.window.create_gc()
        self.window.map()
        self.window.raise_window()
        self.display.sync()

    def put(self, data):
        self.window.put_image(self.gc, 0, 0, *SIZE, self.X.ZPixmap, 32, 0, data)
        self.display.flush()


class LayerLabel(ImageLabel):
    """zwlr_layer_shell_v1, layer "overlay", anchored to the top edge."""

    def start(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
        from whisperwriter.wayland.wire import Client, read_uint, string, uint
        self.uint = uint
        self.client = client = Client()
        compositor = client.bind('wl_compositor', 4)
        shm = client.bind('wl_shm', 1)
        shell = client.bind('zwlr_layer_shell_v1', 1)
        self.surface = client.new_id()
        client.send(compositor, 0, uint(self.surface))                  # create_surface
        region = client.new_id()
        client.send(compositor, 1, uint(region))                        # create_region: empty
        client.send(self.surface, 5, uint(region))                      # set_input_region
        layer = client.new_id(lambda opcode, body: opcode == 0 and client.send(
            layer, 6, uint(read_uint(body))))                           # configure -> ack
        client.send(shell, 0, uint(layer, self.surface, 0, 3) + string('whispernib-probe'))
        client.send(layer, 0, uint(*SIZE))                              # set_size
        client.send(layer, 1, uint(1))                                  # set_anchor: top
        client.send(layer, 3, uint(TOP, 0, 0, 0))                       # set_margin
        client.send(layer, 4, uint(0))                                  # no keyboard
        client.send(self.surface, 6)                                    # commit
        client.sync()
        size = SIZE[0] * SIZE[1] * 4
        self.file = tempfile.TemporaryFile()
        self.file.truncate(size)
        pool = client.new_id()
        client.send(shm, 0, uint(pool, size), fd=self.file.fileno())
        self.buffer = client.new_id()
        client.send(pool, 0, uint(self.buffer, 0, *SIZE, SIZE[0] * 4, 0))    # ARGB8888

    def put(self, data):
        # one buffer, written while it may be shown: enough for a probe, tears at worst
        os.pwrite(self.file.fileno(), data, 0)
        self.client.send(self.surface, 1, self.uint(self.buffer, 0, 0))
        self.client.send(self.surface, 9, self.uint(0, 0, *SIZE))
        self.client.send(self.surface, 6)
        self.client.sync()


class ProcessLabel(QObject):
    """The label's own process, and how long it takes to answer."""

    def start(self):
        self.asked = [time.monotonic()]
        self.child = subprocess.Popen([sys.executable, __file__, '--child'], text=True, bufsize=1,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.notifier = QSocketNotifier(self.child.stdout.fileno(), QSocketNotifier.Read, self)
        self.notifier.activated.connect(self._read)
        self.ready = False
        self.trips = []

    def _read(self):
        line = self.child.stdout.readline()
        if not line:
            self.notifier.setEnabled(False)
            say('the label process ended')
            return
        took = (time.monotonic() - self.asked.pop(0)) * 1000
        if not self.ready:
            self.ready = True
            say(f'label process ready after {took:.0f} ms;', memory(self.child.pid))
            return
        self.trips.append(took)
        if len(self.trips) == 60:
            self.trips.sort()
            say(f'round trip of a message: median {self.trips[30]:.2f} ms, '
                f'worst {self.trips[-1]:.2f} ms; the process:', memory(self.child.pid))

    def step(self, frame):
        if not self.ready:
            return
        self.asked.append(time.monotonic())
        self.child.stdin.write(json.dumps({'frame': frame}) + '\n')


def child():
    app = QApplication(sys.argv)
    label = QtLabel()
    label.start()
    print('ready', flush=True)

    def read():
        line = sys.stdin.readline()
        if not line:                    # the program ended: so does its label
            app.quit()
            return
        label.step(json.loads(line)['frame'])
        print('ok', flush=True)

    notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Read)
    notifier.activated.connect(read)
    app.exec()


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--label', choices=('qt', 'x11', 'layer', 'process', 'none'), default='qt')
    parser.add_argument('--popup', type=float)
    parser.add_argument('--again', type=float)
    parser.add_argument('--no-main', action='store_true')
    parser.add_argument('--fullscreen', action='store_true')
    parser.add_argument('--keep', type=float, default=8)
    options = parser.parse_args()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    say('platform', app.platformName(), memory())
    app.focusWindowChanged.connect(lambda w: say('focus', w.title() if w else 'none'))
    kept = []                           # Python references: a window without one is destroyed

    def window(kind, title, at):
        made = kind()
        kept.append(made)
        made.setWindowTitle(title)
        edit = QLineEdit(made)
        QVBoxLayout(made).addWidget(edit)
        # the count, never the text: these lines are pasted into reports
        edit.textEdited.connect(lambda text: say(f'{title}: {len(text)} characters typed'))
        made.resize(400, 160)
        made.move(at)
        QTimer.singleShot(700, lambda: say(
            f'{title}: asked for {at.x()},{at.y()}, Qt believes {made.x()},{made.y()}, '
            f'active={made.isActiveWindow()}'))
        return made

    if not options.no_main:
        made = window(MainWindow, 'probe main', QPoint(700, 300))
        made.showFullScreen() if options.fullscreen else made.show()

    def popup():
        made = window(QDialog, 'probe popup', QPoint(60, 60))
        made.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        made.show()
        made.raise_()
        made.activateWindow()
        if options.again is not None:
            QTimer.singleShot(int((options.again - options.popup) * 1000), lambda: again(made))

    def again(made):
        say('asking for the focus again; active now:', made.isActiveWindow())
        made.raise_()
        made.activateWindow()
        QTimer.singleShot(500, lambda: say('active 0.5 s later:', made.isActiveWindow()))

    if options.popup is not None:
        QTimer.singleShot(int(options.popup * 1000), popup)

    if options.label != 'none':
        label = {'qt': QtLabel, 'x11': X11Label, 'layer': LayerLabel,
                 'process': ProcessLabel}[options.label]()
        kept.append(label)
        frames, spent = 0, 0.0
        timer = QTimer(app)

        def step():
            nonlocal frames, spent
            before = time.perf_counter()
            label.step(frames)
            spent += time.perf_counter() - before
            frames += 1
            if frames == 90:
                say(f'90 frames, {spent / 90 * 1000:.2f} ms each in step();', memory())

        def start():
            before = time.perf_counter()
            try:
                label.start()
            except Exception as error:
                say('label failed:', repr(error))
                return
            say(f'label started in {(time.perf_counter() - before) * 1000:.0f} ms')
            timer.timeout.connect(step)
            timer.start(1000 // FPS)

        QTimer.singleShot(1500, start)

    QTimer.singleShot(int(options.keep * 1000), app.quit)
    app.exec()
    say('done')


if __name__ == '__main__':
    child() if '--child' in sys.argv else main()
