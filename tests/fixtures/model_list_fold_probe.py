# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_model_list_fold_work.py (#328): the settings window on the Model page,
whisper.cpp, with none, two or all of the model files on the disk. The group of older rounds is
opened and closed once to settle, then opened and closed again, frame by frame (work_counter.py),
and opened once more with the old whole blur put back (whole_blur.py). Prints one JSON line:
{'first': {...}, 'open': {...}, 'close': {...}, 'late': {...}, 'fault': {...}, 'control': {...}}, what
each did; 'late' is an opening during which the page gets a line, 'control' a refresh and another width,
the blur still put back.

    python tests/fixtures/model_list_fold_probe.py <repo> <none|reported|all>

Synthetic files only: no network, nothing of the user's.
"""
import json
import os
import shutil
import sys
import tempfile
import threading
from unittest import mock

repo, present = os.path.abspath(sys.argv[1]), sys.argv[2]
sys.argv = sys.argv[:1]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tools'), os.path.join(repo, 'tests')]
import tab_switch_probe as probe  # noqa: E402

root = tempfile.mkdtemp(prefix='model-list-fold-')
probe.shared.isolate_environment(root)
os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(1.0, root)

import numpy  # noqa: E402
from fomantic_qt import table as fomantic_table  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

app = QApplication(sys.argv)
from whisperwriter import app_paths, i18n, models, prompt_budget, update_ui  # noqa: E402
from whisperwriter.ui.theme import apply_theme  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
import whole_blur  # noqa: E402
from work_counter import FrameClock, WorkCounter  # noqa: E402

apply_theme(app)
i18n.install('zh_TW', app, [os.path.join(repo, 'translations')])
folder = os.path.join(root, 'models')
os.makedirs(folder)
for patcher in (mock.patch.object(models, 'model_dirs', lambda environ=None: [folder]),
                mock.patch.object(app_paths, 'install_dir',
                                  lambda *a, **k: os.path.join(root, 'install'))):
    patcher.start()
os.chdir(repo)
ConfigManager.initialize()
from whisperwriter.ui import model_list, motion  # noqa: E402
from whisperwriter.ui.app_window import AppWindow  # noqa: E402
from whisperwriter.ui.widgets.attached_segment import AttachedSegment  # noqa: E402

controller = update_ui.ModelController(
    lambda: (None, 'none'), lambda t, m: None, lambda p: None, models_dir=lambda: folder,
    digests=models.DigestCache(), release_cache=models.ResponseCache())
controller.held = lambda: {}
controller.can_download = lambda: True
controller.ensure_listing = controller.start_checks = lambda: None
IN_USE = 'r7.1-q8_0'
keys = {'none': [], 'reported': [IN_USE, 'r6-q8_0'],
        'all': [asset.key for asset in models.downloadable_assets()]}[present]
for key in keys:
    path = os.path.join(folder, models.asset_by_key(key).file)
    with open(path, 'wb') as handle:
        handle.truncate(874_000_000)
    controller._set_check(key, models.LocalCheck('verified', path))
    if key == IN_USE:
        ConfigManager.set_config_value(path, 'model_options', 'whispercpp', 'model_path')

motion.motion_reduced = lambda: False      # else Linux asks the desktop
# The tokens of the word list are counted on a worker, whose answer adds a line to the page. It waits for
# the slide 'late': by itself it came in the middle of any of them on a slow computer.
may_count, tokenizer_for = threading.Event(), prompt_budget.tokenizer_for


def late_tokenizer(*args, **named):
    may_count.wait()
    return tokenizer_for(*args, **named)


prompt_budget.tokenizer_for = late_tokenizer
clock = FrameClock(app)
clock.__enter__()
window = AppWindow()
window.set_model_controller(controller)
window.show()
window.resize(1100, 900)
window.show_model_settings()
clock.run()
[panel] = window.findChildren(model_list.ModelList)
area = panel
while not isinstance(area, QScrollArea):
    area = area.parentWidget()
area.verticalScrollBar().setValue(panel.mapTo(area.widget(), panel.rect().topLeft()).y())
clock.run()
table, row = panel.table, panel.fold_row

METHODS = {
    # fomantic-qt blurs with numpy, one call per direction
    'blurred_px': [(numpy, 'apply_along_axis', lambda f, axis, a, *r, **k: a.size)],
    'table_layouts': [(fomantic_table, 'layout')],
    'refreshes': [(model_list.ModelList, 'refresh')],
    'file_calls': [(os, 'stat'), (os, 'listdir'), (os, 'scandir')],
}


def count_the_tokens():
    may_count.set()
    window.token_budget.flush()


def slide(meanwhile=None):
    """One opening or closing, and what it did. `meanwhile()` is called after its fifth frame."""
    heights = set()
    with WorkCounter(app, METHODS) as work:
        table.toggle_group(row)
        frames = 0
        while panel.fold_phase() in ('opening', 'closing'):
            clock.frame()
            frames += 1
            if frames == 5 and meanwhile is not None:
                meanwhile()
            heights.add(area.verticalScrollBar().maximum())     # it follows the height that is shown
            assert frames < 100, 'the slide did not end'
        clock.run()
    segments = [s for s in window.findChildren(AttachedSegment) if s.isVisible()]
    return dict(work.totals(), frames=frames, heights=len(heights), phase=panel.fold_phase(),
                segment_paints=max(work.counts['paints', f'AttachedSegment#{s.objectName()}']
                                   for s in segments),
                segment_px=max(s.width() * s.height() for s in segments))


if panel.folded_open():
    table.close_group(row, animate=False)
    clock.run()
result = {'first': slide()}
slide()
result['open'] = slide()
result['close'] = slide()
page = area.widget().height()
result['late'] = slide(count_the_tokens)
table.close_group(row, animate=False)
clock.run()
result['late']['page_grew'] = area.widget().height() - page
# the old fault, put back: the same slide blurs the whole segment, so the count of a slide can fail
undo = whole_blur.put_back()
result['fault'] = slide()
# the control: each counter does count (another width has a shadow and a layout of its own; a shadow
# is blurred again only with the fault, see whole_blur.py)
with WorkCounter(app, METHODS) as work:
    panel.refresh()
    window.resize(window.width() + 37, window.height())
    clock.run()
undo()
result['control'] = work.totals()
print(json.dumps(result), flush=True)
shutil.rmtree(root, ignore_errors=True)
os._exit(0)     # the window is not torn down: the process ends here
