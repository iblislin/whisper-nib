# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_toggle_ink.py (#249): build, show, hide, resize and destroy the containers
of the app that give a toggle room, with the garbage collector running all the time and also INSIDE
the layout passes. Qt calls Python overrides there (size hints, height for width), and one that
raises ends the process: PySide 6.12.1 then takes a reference too many from the override functions
of the other widgets of the same pass, until one is freed while its class still points to it.

    python tests/fixtures/ink_room_stress.py <repo> <rounds> [--window] [--seed N] [--raise]

  default     one of each container per round (toggle fields, a scope line, the cursor trace block,
              the run-as-administrator block, the export toolbox)
  --window    the whole main window per round: every tab visited, then destroyed
  --raise     the control: one override raises, and the process has to die or report it

Prints `rounds N overrides N collected N lost N` and exits 0. `overrides` counts the size questions
answered, `collected` the collections made in the middle of one, `lost` the references the override
functions lost (a crash that has not happened yet). Works on a checkout from before #249 as well.
"""
import argparse
import gc
import os
import random
import shutil
import sys
import tempfile
from unittest import mock

parser = argparse.ArgumentParser()
parser.add_argument('repo')
parser.add_argument('rounds', type=int)
parser.add_argument('--window', action='store_true')
parser.add_argument('--seed', type=int, default=0)
parser.add_argument('--raise', dest='raises', action='store_true')
options = parser.parse_args()
repo = os.path.abspath(options.repo)
sys.argv = sys.argv[:1]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tools')]
import tab_switch_probe as probe  # noqa: E402

root = tempfile.mkdtemp(prefix='ink-stress-')
tempfile.tempdir = root     # what the scenes make goes with it: os._exit cleans nothing up
probe.shared.isolate_environment(root)
os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(1.0, root)

from fomantic_qt.form import FormField  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

app = QApplication(sys.argv)
from whisperwriter.ui import theme  # noqa: E402
from whisperwriter.ui.widgets import form, toggle as toggle_module  # noqa: E402
from whisperwriter.ui.widgets.action_row import ActionRowLayout  # noqa: E402
import semantic_gap as gap  # noqa: E402

theme.apply_theme(app)
rng = random.Random(options.seed)
MIDDLE = 0.001 if options.window else 0.02      # a window has many more objects to walk
overrides = collected = 0
watched = {}        # (class, method): the function Qt's lookups find


def disturbed(cls, name):
    """`cls.name` with a collection now and then before it answers."""
    inner = getattr(cls, name)

    def override(self, *args):
        global overrides, collected
        overrides += 1
        if rng.random() < MIDDLE:
            collected += 1
            gc.collect()
        if options.raises and rng.random() < 0.5:
            raise ValueError('the control')
        return inner(self, *args)
    setattr(cls, name, override)
    watched[cls, name] = override


InkRoom = getattr(toggle_module, 'InkRoom', QWidget)
InkColumn = getattr(toggle_module, 'InkColumn', QVBoxLayout)
targets = [(FormField, 'sizeHint'), (FormField, 'heightForWidth'), (ActionRowLayout, 'heightForWidth'),
           (toggle_module.Toggle, 'sizeHint')]
if InkRoom is not QWidget:
    targets += [(form._ToggleForm, 'heightForWidth'), (InkRoom, 'sizeHint'), (InkRoom, 'heightForWidth'),
                (InkColumn, 'heightForWidth'), (InkColumn, 'minimumHeightForWidth')]
for target in targets:
    disturbed(*target)


def turn():
    app.processEvents()
    if rng.random() < 0.3:
        gc.collect()


def destroy(widget):
    widget.hide()
    widget.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def scope_line():
    """What `Setting.build_scope` puts under a field."""
    line = InkRoom()
    layout = InkColumn(line)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(toggle_module.Toggle('Only for this model'))
    text = QLabel('where the value comes from, in a sentence that has to wrap in a narrow page')
    text.setWordWrap(True)
    layout.addWidget(text)
    return line


def containers():
    from whisperwriter.ui.cursor_trace_block import CursorTraceBlock
    from whisperwriter.ui.export_toolbox import ExportToolbox
    from whisperwriter.ui.run_as_admin_block import RunAsAdminBlock
    page = QWidget()
    column = QVBoxLayout(page)
    fields = [form.Field(None, toggle_module.Toggle('a toggle'), stretch_control=False)
              for _ in range(6)]
    fields[0].add_line(scope_line())
    fields[1].set_badge('restart')
    blocks = [*fields, CursorTraceBlock(), RunAsAdminBlock(None, mock.MagicMock()), ExportToolbox()]
    for block in blocks:
        column.addWidget(block)
    page.resize(700, 900)
    page.show()
    turn()
    for _ in range(4):
        for block in rng.sample(blocks, 5):
            block.setVisible(block.isHidden())
        page.resize(rng.randint(300, 1100), rng.randint(500, 1200))
        turn()
    if rng.random() < 0.5:
        destroy(blocks.pop(rng.randrange(len(blocks))))      # one goes while the others stay
        turn()
    destroy(page)


def main_window():
    from whisperwriter.ui.app_window import AppWindow
    window = AppWindow()
    window.show()
    turn()
    order = list(range(window.tabs.count()))
    rng.shuffle(order)
    for index in order:
        window.tabs.setCurrentIndex(index)
        turn()
        if rng.random() < 0.3:
            window.resize(rng.randint(900, 1500), rng.randint(600, 1000))
            app.processEvents()
        page = window.tabs.widget(index).widget()
        for part in rng.sample(page.findChildren(form.Field), min(3, len(page.findChildren(form.Field)))):
            part.setVisible(part.isHidden())
        app.processEvents()
    destroy(window)


holder = gap.Scenes()
for patch in holder.patches():
    patch.start()
once = main_window if options.window else containers
gc.collect()
gc.freeze()         # the modules are not walked again by every collection: that was most of the time
once()              # imports, caches: what is made once does not count as lost
gc.collect()
gc.freeze()
before = {key: sys.getrefcount(function) for key, function in watched.items()}
gc.set_threshold(1)
for _ in range(options.rounds):
    once()
gc.set_threshold(700)
gc.collect()
lost = sum(max(0, before[key] - sys.getrefcount(function)) for key, function in watched.items())
print(f'rounds {options.rounds} overrides {overrides} collected {collected} lost {lost}', flush=True)
shutil.rmtree(root, ignore_errors=True)
os._exit(0)
