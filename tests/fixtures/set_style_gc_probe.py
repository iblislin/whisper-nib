# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_set_style_gc.py (#119): change the application's style or
stylesheet once, with a GC pass due part-way through it and widgets alive only through garbage
reference cycles. Prints `survived <margin>` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/set_style_gc_probe.py <repo> <margin> <call>

`call` is what is changed, and how:
    style          widget_lists.set_style(app, 'Fusion')            (the collector held off)
    sheet          widget_lists.set_style_sheet(app, <first sheet>)  (Qt then calls setStyle)
    raw_style      app.setStyle('Fusion') with the collector on
    raw_sheet      app.setStyleSheet(<first sheet>) with the collector on
The raw calls are the unprotected ones, which die here (RAW_MEASURED in the test). Run them by
hand; the test runs only the helpers, so the suite leaves no core dump behind. Replacing a sheet
that is already set (Qt repolishes the widgets it styled instead of calling setStyle) did not
crash here at any margin (2026-12-14, 15/15 survived), so it has no arm: a test of it could not
fail.

This is one way for a widget to die inside the walk, not the one the suite hit: the 2026-12-14
core (1523562) and its repeat through the helpers (417635) were a widget whose last reference was
a worker thread's (#131, worker_last_ref_probe.py beside this file).

Why these arms crash: QApplication::setStyle takes a copy of Qt's widget list (`allWidgets()`) first,
then unpolishes, repolishes and sends every widget in the copy a StyleChange event.
`setStyleSheet` ends in that same `setStyle` when it sets the first sheet or removes the last
one (it tail-calls it). Those calls reach Python overrides (`event`, `changeEvent`, ...), and Python code is
where a due GC pass runs: if it frees a Python-owned widget held only by a dead cycle, ~QWidget
removes it from Qt's own set but not from setStyle's copy, and the next StyleChange goes to
freed memory (SIGSEGV in QCoreApplication::notifyInternal2 under QApplication::setStyle).
"""
import gc
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
margin = int(sys.argv[2])
call = sys.argv[3]
sys.path.insert(0, os.path.join(repo, 'src'))

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from whisperwriter.ui.widgets.widget_lists import set_style, set_style_sheet  # noqa: E402

FIRST_SHEET = 'QWidget { color: #010203; }'

app = QApplication([])
app.style()                        # the old style setStyle unpolishes and replaces


class Talker(QWidget):
    """A widget whose events run Python code, as every app widget with an override does."""

    def event(self, e):
        self.seen = [e.type()]     # an allocation: a due pass runs right here
        return super().event(e)


keep = [Talker() for _ in range(40)]
run = {'style': lambda: set_style(app, 'Fusion'),
       'sheet': lambda: set_style_sheet(app, FIRST_SHEET),
       'raw_style': lambda: app.setStyle('Fusion'),
       'raw_sheet': lambda: app.setStyleSheet(FIRST_SHEET)}[call]

gc.collect()
holder = []
for _ in range(40):
    orphan = QWidget()
    orphan.cycle = orphan          # Python-owned; soon reachable only from its own cycle
    holder.append(orphan)
del orphan
gc.set_threshold(gc.get_count()[0] + margin)   # the orphans are young: such a pass finds them
holder.clear()                     # garbage now; clearing allocates nothing
run()
gc.set_threshold(2000, 10, 10)
gc.collect()
print(f'survived {margin}', flush=True)
