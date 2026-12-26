# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#349: drive the real floating label through random states and look at its colour whenever it has settled.

    label_colour_drive.py [--seed N] [--minutes M] [--fault NAME]

States, the pointer, hide and show, notices, the transcript box, the opacity, the styles, two screens and
the scale of a screen change at random moments, also half-way through a fade, and the event loop stalls
for 150 to 700 ms. Time is counted, not waited for. After SETTLE_MS without a change:

- the plain fill holds the colour of this file's own table (it asks the label nothing);
- the window's picture is the one that a full paint with empty caches gives.

The opacity is changed as the settings window changes it, with no paint asked for here: the label has to
see it itself (#356).

Prints one line of JSON. The offscreen platform has no compositor: what Windows makes of a right picture
is not tested here.
"""
import argparse
import json
import math
import os
import random
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'tests'))
import sandboxed  # noqa: E402,F401
sys.path.insert(0, os.path.join(REPO, 'src'))

args = argparse.ArgumentParser()
args.add_argument('--seed', type=int, default=1)
args.add_argument('--minutes', type=float, default=5)
args.add_argument('--fault', default='')
args = args.parse_args()


def screen(name, x, width, height, dpr):
    return {'name': name, 'x': x, 'y': 0, 'width': width, 'height': height, 'logicalDpi': 96,
            'logicalBaseDpi': 96, 'dpr': dpr}


with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as handle:
    json.dump({'synchronousWindowSystemEvents': True, 'windowFrameMargins': False,
               'screens': [screen('large', 0, 2560, 1440, 1.0), screen('small', 2560, 1920, 1080, 1.25),
                           screen('plain', 4480, 1920, 1080, 1.0)]}, handle)
os.environ['QT_QPA_PLATFORM'] = f'offscreen:configfile={handle.name}'

import numpy as np  # noqa: E402
from PySide6.QtCore import QPoint, QPointF  # noqa: E402
from PySide6.QtGui import QColor, QCursor, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
os.unlink(handle.name)

from fomantic_qt import frames  # noqa: E402
from work_counter import FrameClock  # noqa: E402
from whisperwriter import streaming_partials  # noqa: E402
from whisperwriter.ui import motion, rec_indicator, round_label  # noqa: E402
from whisperwriter.ui.label_style import SPECTRUM_BANDS, STYLES, LabelStyle  # noqa: E402

RED, GREY, GREEN = (219, 40, 40), (232, 232, 232), (33, 186, 69)
FILLS = {'recording': RED, 'transcribing': GREY, 'error': RED, 'notice': GREEN}
UNDER_POINTER = 0.25
SETTLE_MS = 1600
FRAME_MS = 16
FILL_POINT_RADIUS = 0.58        # of a round label's disc: beside the logo, inside the ring
LOOKS = {**STYLES, 'time': LabelStyle(round=True), 'still': LabelStyle(round=True, wave=False)}
motion.motion_reduced = lambda: False
streaming_partials.current_take = lambda: 1


# -- planted faults --------------------------------------------------------------------------------

def fault_half_hover():
    """A fade under the pointer is given up where it is."""
    def forget(self):
        self._hover_to, self._hover_started = 0.0, None
    rec_indicator.RecIndicator._reset_hover = forget


def fault_half_morph():
    """A change of state that was stopped half-way leaves its colour."""
    def background(self):
        return rec_indicator._blend(self._morph_from[1], QColor(self._background), self._morph_progress) \
            if self._status == 'transcribing' and self._morph_from[0] else QColor(self._background)
    rec_indicator.RecIndicator.background_color = background


def fault_twice():
    """The opacity counts twice."""
    fill = rec_indicator.RecIndicator._label_fill

    def twice(self):
        colour = fill(self)
        colour.setAlphaF(colour.alphaF() * self.background_opacity())
        return colour
    rec_indicator.RecIndicator._label_fill = twice


def fault_old_picture():
    """The disc's kept picture is used for another colour."""
    picture = round_label.RoundFace._disc_pixmap

    def kept(self, radius, dpr, fill, carved, tones):
        if self._disc is not None and self._disc[0][:2] == (radius, dpr):
            return self._disc[1]
        return picture(self, radius, dpr, fill, carved, tones)
    round_label.RoundFace._disc_pixmap = kept


def fault_unnoticed_opacity():
    """A new opacity asks for no paint (#356 as it was)."""
    rec_indicator.RecIndicator._tick_opacity = lambda self: None


if args.fault:
    globals()[f'fault_{args.fault}']()


# -- the label, its timers moved by hand -----------------------------------------------------------

class HandTimer:
    """A QTimer that the drive fires."""

    def __init__(self, single, ms, fire):
        self._fire, self._single, self._ms, self.left = fire, single, ms, None

    def start(self, ms=None):
        self._ms = self._ms if ms is None else ms
        self.left = self._ms

    def stop(self):
        self.left = None

    def interval(self):
        return self._ms

    def setInterval(self, ms):  # noqa: N802
        self._ms = ms
        if self.left is not None:
            self.left = ms

    def isActive(self):  # noqa: N802
        return self.left is not None

    def remainingTime(self):  # noqa: N802
        return -1 if self.left is None else int(self.left)

    def move(self, ms):
        if self.left is None:
            return
        self.left -= ms
        if self.left <= 0:          # a timer that is late fires once
            self.left = None if self._single else self._ms
            self._fire()


class HandBeat(HandTimer):
    """A ScreenBeat that the drive fires."""

    def __init__(self, beat, fire):
        self._paces = {False: round(1000 / beat.rate()), True: round(1000 / frames.FRAMES_DEFAULT)}
        super().__init__(False, self._paces[False], fire)

    def set_moving(self, moving):
        if self._ms != self._paces[moving]:
            self.setInterval(self._paces[moving])


rng = random.Random(args.seed)
clock = FrameClock(app)
clock.__enter__()
want = {'opacity': 85, 'style': LOOKS['bar'], 'position': 'top'}
state = None                # what the label was last told to show
label = rec_indicator.RecIndicator(
    position_source=lambda: want['position'], playful_source=lambda: False,
    opacity_source=lambda: want['opacity'], clock=lambda: clock.now_ms / 1000,
    transcript_typing_source=lambda: 0, style_source=lambda: want['style'])
label._hide_timer, label._held_check = (
    HandTimer(timer.isSingleShot(), timer.interval(), fire)
    for timer, fire in ((label._hide_timer, label.hide), (label._held_check, label._check_held)))
label._level_timer = HandBeat(label._level_timer, label._repaint_levels)
TIMERS = (label._hide_timer, label._held_check, label._level_timer)


def move(ms):
    """`ms` later. More than a frame is a stall: nothing ran in between."""
    if label.style().round:         # its own timer moves this one, by the clock
        clock._held = [held for held in clock._held if held is not label.morph]
    if rng.random() < 0.5:          # who comes first after a stall is not fixed
        clock.frame(ms)
        for timer in TIMERS:
            timer.move(ms)
    else:
        clock.now_ms += ms
        for timer in TIMERS:
            timer.move(ms)
        clock.now_ms -= ms
        clock.frame(ms)
    clock.settle(1)


def tell(status):
    global state
    label.updateStatus(status)
    state = status if status in FILLS else None


def notice():
    label.show_notice('文字', '#21BA45', hide_ms=6000)      # (during a take beside the label, #434)


def note_the_notice():
    global state
    if label.isVisible() and label.text() == '文字':
        state = 'notice'


def fill_point():
    """A point (logical px) where nothing is ever drawn over the fill: in the bar label's left padding,
    away from the edge that fades into the transcript box; in a round label beside the logo."""
    if label.style().round:
        return label._disc_centre() + QPointF(FILL_POINT_RADIUS * label._disc_radius(), 0)
    share = {None: 0.5, 'bottom': 0.25, 'top': 0.75}[label.shared_edge()]
    return QPointF(rec_indicator.LABEL_PADDING_EM[1] * label._em() / 2, label.height() * share)


def painted_pixel(point):
    """The premultiplied (r, g, b, a) in the window's picture at `point` (logical px)."""
    dpr = label.devicePixelRatioF()
    colour = label.backingStore().paintDevice().pixelColor(math.floor(point.x() * dpr),
                                                           math.floor(point.y() * dpr))
    return tuple(round(c * colour.alphaF())
                 for c in (colour.red(), colour.green(), colour.blue(), 255))


def pointer_on():
    if label.isVisible():
        QCursor.setPos(label.mapToGlobal(fill_point().toPoint()))


def pointer_off():
    screen_ = rng.choice(app.screens()).geometry()
    QCursor.setPos(screen_.topLeft() + QPoint(5, screen_.height() // 2 + 300))


def level():
    for _ in range(rng.randint(1, 20)):
        label.push_level(rng.random())
        label.push_bands([rng.random()] * SPECTRUM_BANDS)


def other_opacity():
    """As the settings window does it: the value changes and nothing tells the label."""
    want['opacity'] = rng.choice((25, 60, 80, 85, 100))


def other_style():
    want['style'] = rng.choice(list(LOOKS.values()))


ACTIONS = (
    (6, lambda: tell('recording')), (6, lambda: tell('transcribing')), (2, lambda: tell('error')),
    (3, lambda: tell('idle')), (1, notice), (1, label.hide), (5, pointer_on), (4, pointer_off), (4, level),
    (2, lambda: label.set_progress(rng.random())), (1, lambda: label.set_progress(None)),
    (2, lambda: label.set_session_text(rng.choice(('', '甲乙', '甲乙丙丁' * 9)))),
    (1, label.end_session_text), (1, lambda: label.set_recognising(rng.random() < 0.5)),
    (1, lambda: label.set_preview(1, '甲', rng.choice(('', '乙丙')))),
    (1, other_opacity), (1, other_style),
    (1, lambda: want.update(position=rng.choice(rec_indicator.POSITIONS))),
)
WEIGHTS = [weight for weight, _act in ACTIONS]


def picture():
    clock.settle()
    return QImage(label.backingStore().paintDevice()).copy()


def expected():
    """The premultiplied fill from the table above."""
    shown = GREY if want_round() and state in ('error', 'notice') else FILLS[state]
    alpha = want['opacity'] / 100 * (UNDER_POINTER if label.geometry().contains(QCursor.pos())
                                     and over_shape() else 1)
    return [round(c * alpha) for c in (*shown, 255)]


def want_round():
    return label.style().round


def over_shape():
    return not want_round() or label.label_region().contains(label.mapFromGlobal(QCursor.pos()))


def empty_caches():
    label._logo_cache = label._icon_cache = label._water_brush = None
    face = label._face
    face._disc = face._raised = face._engraved = face._tones = face._rings_size = None


looks, wrong, changes, stalls, on_screens = 0, [], 0, 0, {}
end = args.minutes * 60_000
while clock.now_ms < end:
    for _ in range(rng.randint(1, 8)):
        act = rng.choices(ACTIONS, WEIGHTS)[0][1]
        act()
        changes += 1
        for _ in range(rng.choice((0, 1, 5, 9, 20, 45))):
            if rng.random() < 0.05:
                stalls += 1
                move(rng.randint(150, 700))
            else:
                move(FRAME_MS)
    for _ in range(SETTLE_MS // FRAME_MS):
        move(FRAME_MS)
    note_the_notice()
    if not label.isVisible():
        continue
    looks += 1
    key = f'{label.screen().name()} {"round" if want_round() else "bar"} {state}'
    on_screens[key] = on_screens.get(key, 0) + 1
    painted = painted_pixel(fill_point())
    if any(abs(p - e) > 3 for p, e in zip(painted, expected())):
        wrong.append(('fill', key, painted, expected()))
    label._repaint_levels()         # what moves by the clock stands where it is now
    before = picture()
    empty_caches()
    label.update()
    after = picture()
    if after != before:
        difference = np.abs(np.asarray(after.constBits(), np.int16) - np.asarray(before.constBits(), np.int16))
        wrong.append(('picture', key, int((difference > 3).sum()), int(difference.max())))

print(json.dumps({'minutes': args.minutes, 'looks': looks, 'changes': changes, 'stalls': stalls,
                  'where': on_screens, 'wrong': len(wrong), 'first': wrong[:3],
                  'kinds': sorted({w[0] for w in wrong})}, ensure_ascii=False))
