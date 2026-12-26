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

    def refreshRate(self):    # noqa: N802
        return 60.0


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

    def __init__(self, timeline, typing_ms=None, frame_ms=50, tail_ms=3000, on_frame=None,
                 less_motion=False, make=make_indicator):
        """`make(typing_ms, clock)` builds the label (tools/readme_demo.py has one of its own size)."""
        from whisperwriter import streaming_partials
        from whisperwriter.ui.tokens import TYPING_CHAR_MS
        QApplication.instance() or QApplication([])
        self.timeline = timeline
        self.frame_ms = frame_ms
        self.tail_ms = tail_ms
        self.on_frame = on_frame
        self.clock = VirtualClock()
        self.badge = make(TYPING_CHAR_MS if typing_ms is None else typing_ms, self.clock)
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
        self.steps = []             # (plan number, step, screen before, screen after), every step
        self.plan = 0               # how many times the box planned a new text
        if hasattr(self.box, 'pending_steps'):
            take_new_text = self.box._take_new_text

            def counted(*args):
                self.plan += 1
                take_new_text(*args)
            self.box._take_new_text = counted

    def close(self):
        self.box.hide()
        self.badge.hide()
        self.badge.deleteLater()

    def _screen(self):
        if hasattr(self.box, '_screen'):
            return [tuple(cell) for cell in self.box._screen]
        mask = self.frame().settled
        return [(c, mask[i]) for i, c in enumerate(self.box.shown_text())]

    def _type_one(self):
        pending = self.box.pending_steps() if hasattr(self.box, 'pending_steps') else [None]
        if not pending:             # the call after the final text's dwell: it closes the box
            self.box.advance_typing()
            self._record()
            return
        step = pending[0]
        before = self._screen()
        if self.box.advance_typing():
            after = self._screen()
            self.steps.append((self.plan, step, before, after))
            if step is None or step[0] == 'insert':
                self.typed.append(step)
            self._record()

    def _apply(self, event):
        kind = event['kind']
        if kind == 'preview':
            self.badge.set_preview(self.take, event['final'], event['provisional'])
        elif kind == 'session':
            self.badge.set_session_text(event['text'])
        elif kind == 'recognising':
            self.badge.set_recognising(event['on'])
        elif kind == 'status':          # the end of a take (#234 round 3)
            self.badge.updateStatus(event['status'])
        elif kind == 'result':          # a one-take's final text, as main.py hands it over
            if hasattr(self.badge, 'take_result'):      # (before #234 round 3 the box never saw it)
                self.badge.take_result(event['text'])
        elif kind == 'session_end':     # a continuous session's paste, as main.py ends it
            self.badge.end_session_text()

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

    def start(self):
        """Begin the take: the label shows, and every event of the timeline waits for its time."""
        self.waiting = sorted(self.timeline['events'], key=lambda e: e['t'])
        self.badge.updateStatus('recording')

    def catch_up(self):
        """Do what is due at the clock's time: the events, then the timers. Returns the Frame."""
        while self.waiting and self.waiting[0]['t'] * 1000 <= self.clock.ms:
            self._apply(self.waiting.pop(0))
        for timer in self.timers:
            while timer.fire_if_due():      # a step shorter than a tick fires more than once
                pass
        return self._record()

    def run(self):
        self.start()
        end_ms = int(round(self.timeline['seconds'] * 1000)) + self.tail_ms
        while self.clock.ms <= end_ms:
            state = self.catch_up()
            if self.clock.ms % self.frame_ms == 0:
                frame = state
                self.frames.append(frame)
                if self.on_frame is not None:
                    self.on_frame(frame, self)
            self.clock.ms += TICK_MS
        return self.frames

    def _record(self):
        """Note what the box shows now when it differs from the last state noted."""
        state = self.frame()
        if not self.states or (state.text, state.settled, state.visible) != (
                self.states[-1].text, self.states[-1].settled, self.states[-1].visible):
            self.states.append(state)
        return state

    def metrics(self):
        """What #234 counts, over every change of the screen (each step and each tick), comparing
        consecutive screens character by character with difflib (so a character that only shifted
        because something was inserted or removed before it is not counted):
        - lost: characters that left the screen; lost_settled: of them, those drawn as settled;
        - emptied: changes that closed the box after it had text;
        - new: characters that came onto the screen; retyped: of them, a character put back at a
          place where the same character had been taken away earlier;
        - typed: the characters the box inserted step by step (insert mode); overtyped: the ones it
          replaced in place (replace mode). Animated, typed + overtyped == new."""
        import difflib
        lost = lost_settled = emptied = new = retyped = 0
        removed = set()
        for before, after in zip(self.states, self.states[1:]):
            emptied += bool(before.text) and not after.visible
            matcher = difflib.SequenceMatcher(None, before.text, after.text, autojunk=False)
            for tag, i1, i2, j1, j2 in matcher.get_opcodes():
                if tag == 'equal':
                    continue
                lost += i2 - i1
                lost_settled += sum(before.settled[i1:i2])
                removed.update((i, before.text[i]) for i in range(i1, i2))
                new += j2 - j1
                retyped += sum((j, after.text[j]) in removed for j in range(j1, j2))
        if len(self.states) > 1 and self.states[-2].text and not self.states[-1].visible:
            # the box closing at the end of the take is its last state, not characters lost
            lost -= len(self.states[-2].text)
            lost_settled -= sum(self.states[-2].settled)
        overtyped = sum(1 for _plan, step, _b, _a in self.steps if step and step[0] == 'put')
        return {'lost': lost, 'lost_settled': lost_settled, 'emptied': emptied,
                'typed': len(self.typed), 'overtyped': overtyped, 'retyped': retyped, 'new': new}

    def ending(self):
        """How the take ended on screen (#234 round 3): the final text the timeline gave (the
        one-take result, or the session's text at its end), the screens that closed the box after
        it had text (each a state index), and the last screen before the box closed."""
        final = None
        for event in self.timeline['events']:
            if event['kind'] == 'result':
                final = ' '.join(event['text'].split())
            elif event['kind'] == 'session':
                final = event['text']
        closings = [i for i in range(1, len(self.states))
                    if self.states[i - 1].text and not self.states[i].visible]
        last = self.states[closings[-1] - 1] if closings else None
        return {'final': final, 'closings': closings, 'states': len(self.states), 'last': last}

    def step_violations(self):
        """What #234's second round forbids, step by step (empty when none):
        - a step that changes more than its one character: everything before its index stays,
          everything after it stays or shifts by exactly the one inserted or removed;
        - replace mode before insert mode: within one plan, after an insert or a delete, an
          overtype or a recolouring comes only further right (a later span), and the steps of a
          plan go left to right (a delete steps back one at a time inside its span)."""
        bad = []
        previous = None
        for plan, step, before, after in self.steps:
            kind, i = step[0], step[1]
            if before[:i] != after[:i]:
                bad.append(('prefix moved', step))
            if kind in ('colour', 'put'):
                ok = after[i + 1:] == before[i + 1:] and len(after) == len(before)
            elif kind == 'insert':
                ok = after[i + 1:] == before[i:] and len(after) == len(before) + 1
            else:
                ok = after[i:] == before[i + 1:] and len(after) == len(before) - 1
            if not ok:
                bad.append(('more than one character changed', step))
            if previous is not None and previous[0] == plan:
                pkind, pi = previous[1][0], previous[1][1]
                if kind in ('colour', 'put') and not (i > pi or (pkind == 'delete' and i >= pi)):
                    bad.append(('overtype after insert or out of order', previous[1], step))
                if kind == 'insert' and not i > pi:
                    bad.append(('insert out of order', previous[1], step))
                if kind == 'delete' and not (i >= pi or (pkind == 'delete' and i == pi - 1)):
                    bad.append(('delete out of order', previous[1], step))
            previous = (plan, step)
        return bad


def main(argv):
    for path in argv:
        replay = Replay(load(path))
        replay.run()
        print(os.path.basename(path), replay.metrics())
        replay.close()


if __name__ == '__main__':
    main(sys.argv[1:])
