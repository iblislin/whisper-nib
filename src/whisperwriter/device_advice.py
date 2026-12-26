# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the program says about the integrated graphics of this computer (#307): the row 「運算裝置」 of the
「狀態」 page, the question there whether to compute on the processor, and one notice about it.

device_check.py decides and measures; this is the state between it and the page. main.py makes it only
when the engine computes on an integrated GPU, or on the processor after such a measurement. Everywhere
else it does not exist, so nothing here costs those computers anything.

- The user decides, because the live preview goes with the GPU. A click writes the setting, as in the
  settings.
- The result is kept in ui-state.json (KEY), with the answer.
- After the change, the next dictations are compared with those before it: `before` is the usual time on
  the GPU at the click. Slower: the page says so and offers the way back.

GUI thread only, but for the worker and for `stop()`.
"""
import datetime
import math
import os

from PySide6.QtCore import QObject, QTimer, Signal

from whisperwriter import device_check, engine_gate, ui_state, updater
from whisperwriter.device_check import CHANGED, KEPT
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit

KEY = 'device_check'
TRIES = 3                           # a day, in one run of the program

NOTICE = QT_TRANSLATE_NOOP(
    'device_advice', 'This computer transcribes faster on the CPU, at about {speed} times the speed. Click '
                     'here to see it.')
OFFER = QT_TRANSLATE_NOOP(
    'device_advice', 'This computer transcribes faster on the CPU, at about {speed} times the speed of the '
                     'integrated graphics.')
OFFER_PREVIEW = QT_TRANSLATE_NOOP('device_advice', 'On the CPU there is no live preview while you record.')
SLOWER = QT_TRANSLATE_NOOP('device_advice', 'In real use the CPU is not faster.')
ROW_INTEGRATED = QT_TRANSLATE_NOOP('device_advice', '{name} (integrated graphics)')
ROW_STAYS = QT_TRANSLATE_NOOP('device_advice', '{device}. Measured: the CPU would not be clearly faster.')
ROW_KEPT = QT_TRANSLATE_NOOP(
    'device_advice', '{device}. The CPU has about {speed} times the speed, you chose the GPU.')
ROW_CPU = QT_TRANSLATE_NOOP(
    'device_advice', 'CPU. Measured: about {speed} times the speed of the integrated graphics.')
ROW_SLOWER = QT_TRANSLATE_NOOP('device_advice', 'CPU. In real use it is not faster.')
TO_CPU = QT_TRANSLATE_NOOP('device_advice', 'Change to the CPU')
KEEP_GPU = QT_TRANSLATE_NOOP('device_advice', 'Keep the GPU')
BACK_TO_GPU = QT_TRANSLATE_NOOP('device_advice', 'Change back to the GPU')
KEEP_CPU = QT_TRANSLATE_NOOP('device_advice', 'Keep the CPU')


def tr(text):
    return translate('device_advice', text)


def concerns(engine):
    """Whether there is something to say about `engine` at all. Reads the state file only for one that
    computes on the processor because the settings say so."""
    if getattr(engine, 'integrated', False):
        return True
    opts = getattr(engine, 'opts', None)
    if not isinstance(opts, dict) or opts.get('use_gpu', True) or not hasattr(engine, 'takes'):
        return False
    record = ui_state.read().get(KEY)
    return isinstance(record, dict) and record.get('answer') == CHANGED


class DeviceAdvice(QObject):
    """`engine()` gives the engine that runs, or None. `free()`: nothing is recorded, transcribed or
    loaded. `fixed()`: something else than the settings file sets the device (a profile).
    `tell(message)` shows a notice."""

    changed = Signal()                          # the row or the question is another one
    _measured = Signal(object, object, object)  # the Measurement, its speed or None, an error

    def __init__(self, engine, free, fixed, tell, parent=None, today=datetime.date.today,
                 measurement=device_check.Measurement, quiet=device_check.quiet):
        super().__init__(parent)
        self._engine, self._free, self._fixed, self._tell = engine, free, fixed, tell
        self._today, self._measurement, self._quiet = today, measurement, quiet
        self._record = None                     # of ui-state.json, when it is about this engine
        self._any = None                        # the record there, whatever it is about
        self._running = None                    # the Measurement under way, and what it is about
        self._wanted = None
        self._tries = (None, 0)
        self._measured.connect(self._on_measured)
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._from_worker)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(device_check.QUIET_S * 1000)
        self._timer.timeout.connect(self._look)

    def _from_worker(self, message):
        reemit(self, message)

    # -- what happens in the program ---------------------------------------------------------------
    def engine_changed(self):
        """Another engine runs, or none."""
        self.stop()
        self._timer.stop()
        engine = self._engine()
        self._any = record = ui_state.read().get(KEY)
        self._record = None
        if engine is not None and hasattr(engine, 'takes'):
            wanted = device_check.subject(engine, engine.device_name if engine.integrated else None)
            if device_check.about(record, wanted) and not device_check.too_old(record, self._today()):
                self._record = record
                if engine.integrated and record.get('answer') == CHANGED:
                    self._answer(KEPT)          # the GPU again, by hand or by 「改回 GPU」
        self.changed.emit()

    def dictated(self):
        """A dictation has its text."""
        engine = self._engine()
        if engine is None or not hasattr(engine, 'takes'):
            return
        if engine.integrated:
            if self._record is None:
                if device_check.worth_it(engine.takes) and not self._fixed():
                    self._timer.start()         # (again from the beginning with each dictation)
            elif self._to_tell():
                self._timer.start()             # (this dictation is still under way)
        elif self._after_the_change(engine) and 'after' not in self._record:
            took = device_check.usual(engine.takes)
            if took is not None:
                self._save(after=round(took, 3))

    def stop(self):
        """Work begins, or the program ends: nothing is measured any more. Any thread, waits for nothing."""
        running = self._running
        if running is not None:
            running.stop()

    # -- measuring ---------------------------------------------------------------------------------
    def _look(self):
        """QUIET_S after the last dictation."""
        if self._record is not None:
            self._say_it()
            return
        engine, today = self._engine(), self._today()
        if (engine is None or not getattr(engine, 'integrated', False) or self._running is not None or self._fixed() or not self._free()):
            return
        day, tries = self._tries
        tries = tries if day == today else 0
        if tries >= TRIES:
            return
        self._tries = (today, tries + 1)
        taken = device_check.of_engine(engine)
        self._running = running = self._measurement(taken)
        self._wanted = device_check.subject(engine, engine.device_name)
        engine_gate.GATE.on_work = running.stop
        updater.Worker(*_work(running, taken.model, self._quiet, self._relay)).start()

    def _on_measured(self, running, speed, error):
        if running is not self._running:
            return
        self._running = None
        engine_gate.GATE.on_work = None
        engine = self._engine()
        if speed is None or error is not None or engine is None or not getattr(engine, 'integrated', False) \
                or not device_check.about({'speed': speed, 'subject': self._wanted},
                                          device_check.subject(engine, engine.device_name)):
            return                              # the row stays as it is, and a later dictation tries again
        self._any = self._record = device_check.new_record(speed, self._wanted, self._today(), self._any)
        self._save(before=device_check.usual(engine.takes))
        self._say_it()
        self.changed.emit()

    def _to_tell(self):
        return (self._faster() and not self._record.get('told') and self._record.get('answer') is None
                and not self._fixed())

    def _say_it(self):
        """The one notice of a measurement, never while something is recorded or transcribed: then it
        comes after the next dictation."""
        if self._to_tell() and self._free():
            self._save(told=True)
            self._tell(tr(NOTICE).format(speed=self._speed()))

    # -- the answers -------------------------------------------------------------------------------
    def answer(self, what):
        """A button of the page: CHANGED or KEPT for the question whether to use the CPU, and 'back' or
        'stay' after it turned out slower. Whether the setting has to change: 'cpu', 'gpu' or None."""
        if self._record is None:
            return None
        if what == CHANGED:
            engine = self._engine()
            # (after a new start of the program there are none: then the time at the measurement counts)
            self._save(answer=CHANGED, before=device_check.usual(getattr(engine, 'takes', ()))
                       or self._record.get('before'))
            return 'cpu'
        if what == KEPT:
            self._answer(KEPT)
        elif what == 'back':
            return 'gpu'
        elif what == 'stay':
            self._save(stay=True)
        self.changed.emit()
        return None

    def not_changed(self, what):
        """The setting could not be saved after `answer(what)`: the question is open again."""
        if self._record is not None and what == CHANGED:
            self._answer(None)
        self.changed.emit()

    def _answer(self, answer):
        for key in ('after', 'stay'):
            self._record.pop(key, None)
        self._save(answer=answer)

    def _save(self, **values):
        self._record.update(values)
        ui_state.remember(KEY, self._record)    # (a file that cannot be written: said again next time)
        if 'after' in values:
            self.changed.emit()

    # -- what the page shows -----------------------------------------------------------------------
    def _faster(self):
        return self._record is not None and self._record['speed'] >= device_check.FASTER

    def _speed(self):
        return f"{math.floor(self._record['speed'] * 10) / 10:.1f}"

    def _after_the_change(self, engine):
        """Whether it computes on the processor because the user said so here."""
        return (self._record is not None and self._record.get('answer') == CHANGED
                and not engine.opts.get('use_gpu', True))

    def _slower(self):
        before, after = self._record.get('before'), self._record.get('after')
        return before is not None and after is not None and after > before

    def row(self, device):
        """What the row 「運算裝置」 says, for an engine that names its device `device`."""
        engine = self._engine()
        if engine is None or not device:
            return device
        if getattr(engine, 'integrated', False):
            name = tr(ROW_INTEGRATED).format(name=device)
            if self._record is None:
                return name
            if not self._faster():
                return tr(ROW_STAYS).format(device=name)
            if self._record.get('answer') == KEPT:
                return tr(ROW_KEPT).format(device=name, speed=self._speed())
            return name
        if self._after_the_change(engine):
            return tr(ROW_SLOWER) if self._slower() else tr(ROW_CPU).format(speed=self._speed())
        return device

    def question(self):
        """(text, [(button, what `answer()` gets)]) for the page, the button that changes something
        first; None when there is nothing to ask."""
        engine = self._engine()
        if engine is None or self._record is None or self._fixed():
            return None
        if getattr(engine, 'integrated', False):
            if not self._faster() or self._record.get('answer') is not None:
                return None
            text = tr(OFFER).format(speed=self._speed())
            if getattr(getattr(engine, 'preview', None), 'ready', False):
                text += '\n' + tr(OFFER_PREVIEW)
            return text, [(tr(TO_CPU), CHANGED), (tr(KEEP_GPU), KEPT)]
        if self._after_the_change(engine) and self._slower() and not self._record.get('stay'):
            return tr(SLOWER), [(tr(BACK_TO_GPU), 'back'), (tr(KEEP_CPU), 'stay')]
        return None


def _work(running, model, quiet, relay):
    """(what the worker does, how it reports): plain values and the relay, never the QObject."""
    def measure():
        try:
            size = os.path.getsize(model)
        except OSError:
            return None
        return running.run() if quiet(size, running.stopped) else None

    def done(speed, error):
        relay.send('_measured', running, speed, error)
    return measure, done
