# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_all_widgets_gc.py (#115): apply the theme's widget walk
(`install_theme_helpers`) once, with a GC pass due part-way through it and widgets alive only
through garbage reference cycles. Prints `survived <margin>` and exits 0, or dies of SIGSEGV.

    python -I tests/fixtures/all_widgets_gc_probe.py <repo> <margin> [walk]

`walk` (default `theme`) picks the call made while the pass is due; see below (#116).

Why it crashed: QApplication.allWidgets() copies Qt's widget set into a C++ list, and PySide
then builds a Python wrapper for each entry. A GC pass can run in the middle of that, delete
a Python-owned widget held only by a dead cycle, and leave its pointer in the copied list; the
next conversion reads freed memory (SIGSEGV in QObject::property under
PySide::getWrapperForQObject).

How a pass gets in there (measured 2026-12-14, PySide6 6.12, Python 3.14): an allocation only
schedules a pass, which runs at the next Python bytecode boundary. Converting a widget whose
Python class PySide has not used yet in this process (a Qt-made child whose nearest public
class is, say, QFrame) runs Python code (`enum.py` was on the stack when the pass ran; presumably
PySide setting the class up on first use): that is the boundary. A widget whose class was used
before converts with no Python code (measured: a second walk in the same process never
crashed). So the window opens once per class per process, which is why this is
one fresh process per attempt, and `margin` (allocations after the current young-generation
count) picks where the pass gets scheduled.
"""
import gc
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
margin = int(sys.argv[2])
walk = sys.argv[3] if len(sys.argv) > 3 else 'theme'
sys.path.insert(0, os.path.join(repo, 'src'))

from PySide6.QtWidgets import QApplication, QComboBox, QTabWidget, QWidget  # noqa: E402

app = QApplication([])
# The walk taken while the pass is due (#116 added the last two):
#   theme                   install_theme_helpers (allWidgets() through the helper; #115)
#   top_level_widgets       the helper's twin for topLevelWidgets()
#   raw_top_level_widgets   app.topLevelWidgets() with the collector on: the unprotected call,
#                           which dies here (see RAW_MEASURED). Run it by hand to see the window
#                           is still open; the test runs only the protected walks, so the suite
#                           leaves no core dump behind.
# The two top-level walks import only widget_lists: the theme's modules wrap Qt classes on
# import (the popup's QFrame among them), and a class already wrapped converts with no Python
# code, which closes the window (measured: with theme_helpers imported, the raw walk survived
# every margin, 0/25 runs).
RAW_MEASURED = ('2026-12-14, PySide6 6.12, Python 3.14: margins 0, 25 and 100 crashed 5/5 each, '
                '200 and 2000 survived 5/5; the combo boxes\' popup frames are top-level and of '
                'a class not yet wrapped')
if walk == 'theme':
    from whisperwriter.ui.widgets.theme_helpers import install_theme_helpers
    run_walk = lambda: install_theme_helpers(app)  # noqa: E731
else:
    from whisperwriter.ui.widgets.widget_lists import top_level_widgets
    run_walk = {'top_level_widgets': lambda: top_level_widgets(app),
                'raw_top_level_widgets': lambda: app.topLevelWidgets()}[walk]

# Containers made from Python; the children Qt makes inside them (a combo box's popup frame
# and list view, a tab widget's bar, stack and scroll buttons) have no wrapper yet, and some of
# their classes have never been used from Python in this process.
keep = []
for _ in range(10):
    combo = QComboBox()
    combo.addItems(['a', 'b'])
    keep += [combo, QTabWidget()]
del combo

gc.collect()
holder = []
for _ in range(20):
    orphan = QWidget()
    orphan.cycle = orphan          # Python-owned; soon reachable only from its own cycle
    holder.append(orphan)
del orphan
gc.set_threshold(gc.get_count()[0] + margin)   # the orphans are young: such a pass finds them
holder.clear()                     # garbage now; clearing allocates nothing
run_walk()
gc.set_threshold(2000, 10, 10)
gc.collect()
print(f'survived {margin}', flush=True)
