# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The checks of `tools/wm-test/run.sh --view` (#254): the view that places the status label, on a real
X server under one window manager, driven with xdotool as a user would. check.py starts the window
manager and calls `run`.

Where a window is, is asked from the X server (python-xlib), never from Qt or from the program, which
knows only the place it asked for. Another program's window lies under everything and is clicked first.
"""
import subprocess
import sys

BORDER = 1          # awesome draws one around every window
STEPS = 30          # of one drag
STEP_MS = 16        # between two of them, about one frame
OTHER = """
from PySide6.QtWidgets import QApplication, QWidget
app = QApplication([])
w = QWidget(); w.setWindowTitle('other program'); w.resize(1500, 1000); w.show()
app.exec()
"""
EYE = """
import select, sys, time
from Xlib import display
d = display.Display(); root = d.screen().root; window = d.create_resource_object('window', int(sys.argv[1]))
print('ready', flush=True)
last = None
while not select.select([sys.stdin], [], [], 0.001)[0]:
    p, w = root.query_pointer(), root.translate_coords(window, 0, 0)
    now = p.root_x, p.root_y, w.x, w.y
    if now != last:
        print(time.monotonic(), *now); last = now
"""


def run(checks, app, qwait, xdo):
    """`checks`: check.py's Checks; `qwait(ms)` runs the event loop; `xdo(*args)` runs a command and
    gives its output."""
    from PySide6.QtCore import QPoint, QRect
    from Xlib import X, display, error
    from whispernib.ui.label_editor import LabelEditor, Start
    from whispernib.ui.label_place import DEFAULT_PLACE, Place, place_near, spot
    from whispernib.ui.label_style import STYLES
    from whispernib.ui.tokens import SNAP_PX

    server = display.Display()
    root = server.screen().root
    screen = app.primaryScreen()
    area = screen.availableGeometry()
    check = checks.check
    checks.note(f'available area {area.getRect()}')

    # -- what the X server says

    def real(xid):
        """The rectangle of a window on the screen, None when it is gone."""
        try:
            window = server.create_resource_object('window', xid)
            size, at = window.get_geometry(), root.translate_coords(window, 0, 0)
            return QRect(at.x, at.y, size.width, size.height)
        except error.XError:
            return None

    def viewable(xid):
        try:
            window = server.create_resource_object('window', xid)
            return window.get_attributes().map_state == X.IsViewable
        except error.XError:
            return False

    def pointer():
        at = root.query_pointer()
        return QPoint(at.root_x, at.root_y)

    def colour(point):
        image = root.get_image(point.x(), point.y(), 1, 1, X.ZPixmap, 0xffffffff)
        blue, green, red = image.data[0], image.data[1], image.data[2]
        return red, green, blue

    def near(rect, other, by=BORDER):
        return (rect is not None and rect.size() == other.size()
                and max(abs(rect.x() - other.x()), abs(rect.y() - other.y())) <= by)

    # -- what a user does

    def key(*names):
        for name in names:
            xdo('xdotool', 'key', name)
        qwait(150)

    def click(point):
        xdo('xdotool', 'mousemove', point.x(), point.y())
        qwait(80)
        xdo('xdotool', 'click', 1)
        qwait(250)

    def drag(start, end):
        xdo('xdotool', 'mousemove', start.x(), start.y())
        qwait(100)
        xdo('xdotool', 'mousedown', 1)
        qwait(60)
        moves = []
        for step in range(1, STEPS + 1):
            at = start + (end - start) * (step / STEPS)
            moves += ['mousemove', str(at.x()), str(at.y()), 'sleep', str(STEP_MS / 1000)]
        hand = subprocess.Popen(['xdotool', *moves])    # the program runs on while the mouse moves
        while hand.poll() is None:
            qwait(1)
        qwait(200)
        xdo('xdotool', 'mouseup', 1)
        qwait(150)

    def watched_drag(xid, start, end):
        """A drag, and [(seconds, pointer, corner of the window)] as another process saw them on the
        X server: each time that one of the two changed."""
        eye = subprocess.Popen([sys.executable, '-c', EYE, str(xid)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
        eye.stdout.readline()                           # it is there
        drag(start, end)
        lines = eye.communicate('')[0].splitlines()     # the end of its input ends it
        rows = [line.split() for line in lines]
        return [(float(t), QPoint(int(px), int(py)), QPoint(int(wx), int(wy)))
                for t, px, py, wx, wy in rows]

    other = subprocess.Popen([sys.executable, '-c', OTHER], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)

    def other_id():
        found = xdo('xdotool', 'search', '--name', '^other program$').split()
        return int(found[-1]) if found else 0
    for _ in range(100):
        if other_id() and viewable(other_id()):
            break
        qwait(100)
    qwait(500)
    ground = real(other_id())
    check('control: another program has a large window', ground is not None and ground.width() > 700,
          ground and ground.getRect())

    class View:
        """The view, open, and what it said."""

        def __init__(self, place=(.31, .4), percent=40, style='bar'):
            click(ground.bottomLeft() + QPoint(30, -30))        # the user was in the other program
            self.editor, self.heard = LabelEditor(), []
            self.editor.done.connect(lambda place, percent: self.heard.append(('done', place, percent)))
            self.editor.ended.connect(lambda: self.heard.append('ended'))
            # asked for anew, as the settings window does: PySide lets go of a QScreen's wrapper with the
            # widget that asked for its screen last, here a slider of the view before this one
            self.editor.open(Start(Place(*place), percent, STYLES[style], 80, app.primaryScreen()))
            self.label, self.box, self.bar = self.editor.windows()
            self.ids = [int(window.winId()) for window in self.editor.windows()]
            qwait(700)

        def rects(self):
            return [real(xid) for xid in self.ids]

        def asked(self):
            return [window.asked() for window in (self.label, self.box, self.bar)]

        def in_place(self):
            return all(near(rect, asked) for rect, asked in zip(self.rects(), self.asked()))

        def by_the_formula(self):
            """The label's rectangle as label_place has it for the place that the view reports."""
            room, margin, size, corner = self.label.room()
            return QRect(spot(room, margin, self.editor.place(), size) + corner, self.label.asked().size())

        def clear(self):
            label, box, bar = self.rects()
            return not bar.intersects(label) and not bar.intersects(box)

        def on_its_side(self):
            label, box, _bar = self.rects()
            if self.label.style().round:        # the box keeps clear of the room around the disc
                label = self.label.room_taken()
            lower_half = self.editor.place().y > .5
            gap = label.top() - box.bottom() if lower_half else box.top() - label.bottom()
            return abs(gap - 1) <= 2 * BORDER

        def moved_by(self, *names):
            """How far the keys move the label on the screen."""
            before = real(self.ids[0]).topLeft()
            key(*names)
            return (real(self.ids[0]).topLeft() - before).toTuple()

        def gone(self):
            return not any(viewable(xid) for xid in self.ids)

        def wait_gone(self):
            for _ in range(50):
                if self.gone():
                    break
                qwait(40)
            qwait(200)
            return self.gone()

    # -- 1. opening

    view = View()
    checks.shot('view-open')
    check('the view is where the program asked for', view.in_place(),
          [r and r.getRect() for r in view.rects()])
    check('and that is the place of the formula', near(view.rects()[0], view.by_the_formula()))
    checks.note(f'asked again: {[2 - w._tries for w in (view.label, view.box, view.bar)]} (label, box, card)')
    check('the label has the keyboard at once', view.moved_by('Right') == (1, 0))

    def on_top():
        """Seen on the picture of the screen: the label's red, the box's grey, the toolbar's white."""
        label, box, bar = view.rects()
        red = colour(label.topLeft() + QPoint(12, label.height() // 2))
        grey = colour(box.topLeft() + QPoint(6, box.height() // 2))
        white = colour(bar.topLeft() + QPoint(6, bar.height() // 2))
        return (red[0] > 180 and max(red[1:]) < 90 and min(grey) > 200 and max(grey) < 250
                and min(white) > 250), (red, grey, white)
    check('all three are above the other window', *on_top())
    free = ground.bottomRight() - QPoint(30, 30)
    check('control: there is a free spot to click', not any(r.contains(free) for r in view.rects()))
    click(free)
    active = int(xdo('xdotool', 'getactivewindow').strip() or 0)
    check('control: the click makes the other window the active one', active == other_id())
    check('and still above it after that click', *on_top())
    check('a key goes to the other window now', view.moved_by('Right') == (0, 0))
    click(view.rects()[0].center())
    check('a click on the label brings the keyboard back', view.moved_by('Right') == (1, 0))

    # -- 2. and 5. dragging the label

    def drag_label(view, name, end, wanted, held=True):
        """Take the label at a point of its own and bring that point to `end`. `held`: the label can
        go there, so the pointer is still on it."""
        grab = QPoint(view.label.width() // 3, view.label.height() // 2)
        start = view.rects()[0].topLeft() + grab
        room, margin, size, corner = view.label.room()

        def off(at, where):
            """How far the label is from where it belongs for the pointer `at`, px."""
            due = spot(room, margin, place_near(room, margin, at - grab - corner, size, SNAP_PX), size)
            return max(abs((where - due - corner).x()), abs((where - due - corner).y()))
        seen = watched_drag(view.ids[0], start, end)
        while seen and seen[0][1] != start:                 # on the way to the label
            seen.pop(0)
        while len(seen) > 1 and seen[1][1] == start:
            seen.pop(0)
        places = len({where.toTuple() for _t, _at, where in seen})
        apart = [off(at, where) for _t, at, where in seen]
        # each time the pointer came to a new spot: how long until the label was there, or None when
        # the pointer had gone on before that
        delays, came = [], None
        for index, (when, at, where) in enumerate(seen):
            if index and at != seen[index - 1][1]:
                if came is not None:
                    delays.append(None)
                came = when
            if came is not None and off(at, where) <= BORDER:
                delays.append((when - came) * 1000)
                came = None
        there = sorted(delay for delay in delays if delay is not None) or [float('inf')]
        label = view.rects()[0]
        check(f'{name}: the label went along', places > STEPS // 2, f'{places} places in {STEPS} steps')
        checks.note(f'{name}: {(end - start).manhattanLength()} px in {STEPS} steps; pointer and label '
                    f'at most {max(apart)} px apart, {apart[-1]} at the end; the label is there after '
                    f'{there[len(there) // 2]:.1f} ms (median), {there[-1]:.1f} ms (worst); '
                    f'{delays.count(None)} steps of {len(delays)} were over before that')
        check(f'{name}: the place', view.editor.place() == wanted, tuple(view.editor.place()))
        check(f'{name}: the rectangle of the formula', near(label, view.by_the_formula()), label.getRect())
        check(f'{name}: box and toolbar where they belong', view.in_place())
        check(f'{name}: the pointer is on the label', label.contains(pointer()) == held)
        check(f'{name}: the box touches the label on the right side', view.on_its_side())
        check(f'{name}: the toolbar covers nothing', view.clear())

    def corner_for(view, place):
        room, margin, size, corner = view.label.room()
        grab = QPoint(view.label.width() // 3, view.label.height() // 2)
        return spot(room, margin, Place(*place), size) + corner + grab

    def share_down(view, y):
        """The share down the screen of the label whose hold comes to `y`."""
        room, margin, size, corner = view.label.room()
        return place_near(room, margin, QPoint(0, y - view.label.height() // 2) - corner, size, SNAP_PX).y

    drag_label(view, 'to the lower right corner', corner_for(view, (1., 1.)), (1., 1.))
    checks.shot('view-corner')
    drag_label(view, 'to the middle', corner_for(view, (.5, .5)) + QPoint(5, -4), (.5, .5))
    checks.shot('view-middle')
    drag_label(view, 'past the left edge', QPoint(area.left() + 2, area.top() + 300),
               (0., share_down(view, area.top() + 300)), held=False)

    # -- 3. the edge of the box, the keys

    click(view.rects()[0].center())
    view.editor._move_to(Place(.5, .2))
    qwait(200)
    for name, side, by in (('the right edge', 1, 150), ('the left edge', 0, 90)):
        box, percent = view.rects()[1], view.editor.percent()
        start = QPoint(box.right() - 3 if side else box.left() + 3, box.center().y())
        drag(start, start + QPoint(by, 0))
        after = view.rects()[1]
        edge = (after.right() - box.right()) if side else (after.left() - box.left())
        check(f'{name} of the box follows the pointer', abs(edge - by) <= area.width() / 100 + BORDER,
              f'{edge} px of {by}, {percent} to {view.editor.percent()} %')
        check(f'{name}: all in place, nothing covered', view.in_place() and view.clear())
    label, box, bar = view.rects()
    for name, point in (('the box', box.center()), ('the card', bar.topLeft() + QPoint(5, 5)),
                        ('the label', label.center())):
        click(point)
        moves = name != 'the card'      # an arrow moves the label only from a sample (#506)
        check(f'after a click on {name}: the arrows',
              view.moved_by('Right', 'Down', 'Down') == ((1, 2) if moves else (0, 0)))
        check(f'after a click on {name}: with Shift',
              view.moved_by('shift+Left') == ((-10, 0) if moves else (0, 0)))
        percent = view.editor.percent()
        key('ctrl+Left', 'ctrl+Left', 'ctrl+Right')
        check(f'after a click on {name}: Ctrl changes the width', view.editor.percent() == percent - 1)
        check(f'after a click on {name}: all in place', view.in_place())

    # The sliders of the card (#506), with the mouse and with the keyboard.
    for name, of, value in (('the size', 'size_slider', view.editor.size),
                            ('the opacity', 'opacity_slider', view.editor.opacity),
                            ('the width', 'width_slider', view.editor.percent)):
        slider, stood, before = getattr(view.bar, of).slider, view.rects()[2], value()
        thumb = slider.mapToGlobal(slider.thumb_rect().center().toPoint())
        held = []
        slider.valueChanged.connect(lambda *_: held.append(view.bar.asked()))
        drag(thumb, thumb - QPoint(40, 0))
        check(f'{name} follows its slider', value() < before, f'{before} to {value()} %')
        check(f'{name}: the card stays while the slider is held', len(held) > 3
              and all(near(stood, rect) for rect in held[:-1]), f'{len(held)} steps')
        check(f'{name}: all in place, nothing covered', view.in_place() and view.clear())
    click(view.rects()[0].center())
    for name, value in (('size', view.editor.size), ('opacity', view.editor.opacity),
                        ('width', view.editor.percent)):
        before, at = value(), view.editor.place()
        key('Tab')
        key('Right')
        check(f'Tab and an arrow change the {name} and move nothing',
              (value(), view.editor.place()) == (before + 1, at), f'{before} to {value()} %')
    view.editor._card.size_slider.setValue(100)
    click(view.rects()[0].center())

    # Alt taken during a drag: no snapping. (Before the press openbox moves the window itself.)
    grab = QPoint(view.label.width() // 3, view.label.height() // 2)
    middle = corner_for(view, (.5, .5))
    xdo('xdotool', 'mousemove', *(view.rects()[0].topLeft() + grab).toTuple())
    qwait(100)
    xdo('xdotool', 'mousedown', 1)
    xdo('xdotool', 'keydown', 'alt')
    for step in range(12, 1, -1):
        xdo('xdotool', 'mousemove', middle.x() + step, middle.y() + step)
        qwait(STEP_MS)
    qwait(200)
    off = real(view.ids[0]).topLeft() + grab - middle
    xdo('xdotool', 'mouseup', 1)
    xdo('xdotool', 'keyup', 'alt')
    qwait(150)
    check('Alt during a drag stops the snapping', max(abs(off.x() - 2), abs(off.y() - 2)) <= BORDER,
          off.toTuple())

    # -- 4. the ends

    def centre_of(button):
        return button.mapToGlobal(button.rect().center())

    def ended(name, view, end, kept):
        check(f'{name}: control: the three windows are there', all(viewable(xid) for xid in view.ids))
        place, percent = view.editor.place(), view.editor.percent()
        end()
        gone = view.wait_gone()
        check(f'{name}: no window of the view is left', gone)
        wanted = ([('done', place, percent)] if kept else []) + ['ended']
        check(f'{name}: it says so once', view.heard == wanted, view.heard)
        qwait(100)
        names = xdo('xwininfo', '-root', '-tree')
        check(f'{name}: the X server knows none of them', not any(hex(xid) in names for xid in view.ids))
        check(f'{name}: the programs live', other.poll() is None and app.primaryScreen() is not None)

    ended('Esc', view, lambda: key('Escape'), False)
    view = View()
    ended('Enter', view, lambda: key('Return'), True)
    view = View()
    ended('Done', view, lambda: click(centre_of(view.bar.done)), True)
    view = View()
    ended('Cancel', view, lambda: click(centre_of(view.bar.cancel)), False)
    for index, name in enumerate(('label', 'box', 'toolbar')):
        view = View()
        ended(f'the window manager closes the {name}', view,
              lambda: xdo('wmctrl', '-i', '-c', hex(view.ids[index])), False)
    view = View((1., 1.), 30)
    click(centre_of(view.bar.reset))
    check('Restore default: the top centre, 100 %',
          view.editor.is_open() and (view.editor.place(), view.editor.percent()) == (DEFAULT_PLACE, 100))
    check('Restore default: all in place, nothing covered', view.in_place() and view.clear())
    check('Restore default: Enter still keeps', (key('Return'), view.heard[-2:])[1]
          == [('done', DEFAULT_PLACE, 100), 'ended'], view.heard)

    # -- a round label

    view = View((.5, .3), 40, 'ring')
    checks.shot('view-round')
    check('round: in place', view.in_place() and near(view.rects()[0], view.by_the_formula()))
    drag_label(view, 'round, to the lower left corner', corner_for(view, (0., 1.)), (0., 1.))
    ended('round, Esc', view, lambda: key('Escape'), False)
    other.terminate()
    other.wait(10)
