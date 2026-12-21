# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Replay a recorded live-preview timeline (#234) into the REC label's transcript box, on a virtual
clock, and look at what the box shows every frame.

A timeline is what `tools/preview_emit_capture.py` writes (tests/fixtures/preview_emits/*.json):
`preview` events (final, provisional), and in a continuous session `session` (the session's text
so far) and `recognising` (the spinner) events, each at its audio time. The replay hands them to a
real `RecIndicator` exactly as the recorder's signals would, types the box's characters on the
virtual clock (the box's typing timer is replaced by one that only notes when it is due) and takes a
`Frame` every `frame_ms`. `Replay.metrics()` counts what #234 is about: characters that left the
screen, settled characters that left it, and characters typed that had already been shown.

    python tools/preview_replay.py tests/fixtures/preview_emits/continuous.json [...]

prints the metrics; `tools/preview_replay_frames.py` saves the frames as PNGs.
"""
import json
import os
import sys
from dataclasses import dataclass, field

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

TICK_MS = 5


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


class VirtualClock:
    def __init__(self):
        self.ms = 0

    def seconds(self):
        return self.ms / 1000.0


class DueTimer:
    """Stands in for a single-shot QTimer: `start(ms)` notes when it is due on the virtual clock;
    the replay fires it (calls `target`) once that time is reached."""

    def __init__(self, clock, target):
        self.clock, self.target, self.due = clock, target, None

    def start(self, ms=None):
        self.due = self.clock.ms + (ms or 0)

    def stop(self):
        self.due = None

    def isActive(self):     # noqa: N802
        return self.due is not None

    def fire_if_due(self):
        if self.due is not None and self.clock.ms >= self.due:
            self.due = None
            self.target()
            return True
        return False


class FakeScreen:
    def __init__(self, rect):
        self.rect = rect

    def availableGeometry(self):    # noqa: N802
        return self.rect

    def geometry(self):
        return self.rect


@dataclass
class Frame:
    ms: int
    visible: bool
    text: str                       # the characters on screen, in order
    settled: list                   # per character: True when it is (or is fading to) settled text
    weights: list = field(default_factory=list)     # per character: how settled it looks, 0..1


def make_indicator(typing_ms, clock):
    from whisperwriter.ui.rec_indicator import RecIndicator
    badge = RecIndicator(compositor_probe=lambda: False, position_source=lambda: 'top',
                         playful_source=lambda: False, transcript_font_source=lambda: 'label',
                         transcript_typing_source=lambda: typing_ms, opacity_source=lambda: 100,
                         clock=clock.seconds)
    badge._screen_for_label = lambda: FakeScreen(QRect(0, 0, 1600, 900))
    return badge


class Replay:
    """One timeline into one indicator. `run()` returns the frames; `typed` lists every character
    the box typed, as (index, character)."""

    def __init__(self, timeline, typing_ms=None, frame_ms=50, tail_ms=1500, on_frame=None,
                 less_motion=False):
        from whisperwriter import streaming_partials
        from whisperwriter.ui.tokens import TYPING_CHAR_MS
        QApplication.instance() or QApplication([])
        self.timeline = timeline
        self.frame_ms = frame_ms
        self.tail_ms = tail_ms
        self.on_frame = on_frame
        self.clock = VirtualClock()
        self.badge = make_indicator(TYPING_CHAR_MS if typing_ms is None else typing_ms, self.clock)
        self.box = self.badge.transcript_box()
        self.box._clock = self.clock.seconds
        if hasattr(self.box, '_reduced_motion'):
            self.box._reduced_motion = lambda: less_motion
        self.timers = [DueTimer(self.clock, self._type_one)]
        self.box._timer = self.timers[0]
        if hasattr(self.badge, '_held_check'):
            self.badge._held_check.stop()
            self.badge._held_check = DueTimer(self.clock, self.badge._check_held)
            self.timers.append(self.badge._held_check)
        self.take = streaming_partials.begin_take()
        self.typed = []
        self.frames = []
        self.states = []
        self.retyped = 0
        self._ever = set()          # (index, character) of every tick so far

    def close(self):
        self.box.hide()
        self.badge.hide()
        self.badge.deleteLater()

    def _type_one(self):
        before = self.box.shown_text()
        if self.box.advance_typing():
            after = self.box.shown_text()
            for i in range(len(before), len(after)):
                self.typed.append((i, after[i]))
                self.retyped += (i, after[i]) in self._ever

    def _apply(self, event):
        kind = event['kind']
        if kind == 'preview':
            self.badge.set_preview(self.take, event['final'], event['provisional'])
        elif kind == 'session':
            self.badge.set_session_text(event['text'])
        elif kind == 'recognising':
            self.badge.set_recognising(event['on'])

    def frame(self):
        box = self.box
        text = box.shown_text() if box.isVisible() else ''
        if not text:
            return Frame(self.clock.ms, box.isVisible(), '', [], [])
        if hasattr(box, 'settled_mask'):
            settled, weights = box.settled_mask(), box.settled_weights()
        else:       # the box before #234: one split between settled and provisional
            settled = [i < box._final_len for i in range(len(text))]
            weights = [float(s) for s in settled]
        return Frame(self.clock.ms, box.isVisible(), text, settled, weights)

    def run(self):
        events = sorted(self.timeline['events'], key=lambda e: e['t'])
        self.badge.updateStatus('recording')
        end_ms = int(round(self.timeline['seconds'] * 1000)) + self.tail_ms
        i = 0
        while self.clock.ms <= end_ms:
            while i < len(events) and events[i]['t'] * 1000 <= self.clock.ms:
                self._apply(events[i])
                i += 1
            for timer in self.timers:
                timer.fire_if_due()
            state = self.frame()
            if not self.states or (state.text, state.settled, state.visible) != (
                    self.states[-1].text, self.states[-1].settled, self.states[-1].visible):
                self.states.append(state)
            self._ever.update(enumerate(state.text))
            if self.clock.ms % self.frame_ms == 0:
                frame = state
                self.frames.append(frame)
                if self.on_frame is not None:
                    self.on_frame(frame, self)
            self.clock.ms += TICK_MS
        return self.frames

    def metrics(self):
        """What #234 counts, over every tick of the virtual clock (not only the frames):
        - lost: characters on screen at one tick that are not there (same place, same character)
          at the next; lost_settled: of them, those drawn as settled;
        - emptied: ticks at which the box closed after having had text;
        - typed: characters the box typed; retyped: of them, those whose place and character an
          earlier tick had already shown;
        - new: counted from the screen alone, the characters that appeared past the end of what the
          tick before showed, at a place that never showed that character before."""
        lost = lost_settled = emptied = new = 0
        ever = set(enumerate(self.states[0].text)) if self.states else set()
        for before, after in zip(self.states, self.states[1:]):
            common = _common_prefix(before.text, after.text)
            lost += len(before.text) - common
            lost_settled += sum(before.settled[common:])
            emptied += bool(before.text) and not after.visible
            new += sum((i, after.text[i]) not in ever
                       for i in range(max(common, len(before.text)), len(after.text)))
            ever.update(enumerate(after.text))
        return {'lost': lost, 'lost_settled': lost_settled, 'emptied': emptied,
                'typed': len(self.typed), 'retyped': self.retyped, 'new': new}


def _common_prefix(a, b):
    n, limit = 0, min(len(a), len(b))
    while n < limit and a[n] == b[n]:
        n += 1
    return n


def main(argv):
    for path in argv:
        replay = Replay(load(path))
        replay.run()
        print(os.path.basename(path), replay.metrics())
        replay.close()


if __name__ == '__main__':
    main(sys.argv[1:])
