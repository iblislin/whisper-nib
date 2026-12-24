# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_model_list_fold_work.py (#328): the settings window on the Model page,
whisper.cpp, with none, two or all of the model files on the disk. The group of older rounds is
opened and closed once to settle, then opened and closed again in FRAMES steps, one after another
whatever the speed of the machine. Prints one JSON line: {'first': {...}, 'open': {...},
'close': {...}, 'control': {...}}, what each did; 'control' is a refresh and another width.

    python tests/fixtures/model_list_fold_probe.py <repo> <none|reported|all>

Synthetic files only: no network, nothing of the user's.
"""
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from unittest import mock

repo, present = os.path.abspath(sys.argv[1]), sys.argv[2]
sys.argv = sys.argv[:1]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tools')]
import tab_switch_probe as probe  # noqa: E402

root = tempfile.mkdtemp(prefix='model-list-fold-')
probe.shared.isolate_environment(root)
os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(1.0, root)

import numpy  # noqa: E402
from fomantic_qt import table as fomantic_table  # noqa: E402
from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

app = QApplication(sys.argv)
from whisperwriter import app_paths, i18n, models, update_ui  # noqa: E402
from whisperwriter.ui.theme import apply_theme  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

FRAMES = 20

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
from whisperwriter.ui import model_list  # noqa: E402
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
ConfigManager.set_config_value('whispercpp', 'model_options', 'local', 'backend')

window = AppWindow()
window.set_model_controller(controller)
window.show()
window.resize(1100, 900)
window.show_model_settings()
probe.settle(app)
panel = next(p for p in window.findChildren(model_list.ModelList)
             if type(p) is model_list.ModelList)
area = panel
while not isinstance(area, QScrollArea):
    area = area.parentWidget()
area.verticalScrollBar().setValue(panel.mapTo(area.widget(), panel.rect().topLeft()).y())
probe.settle(app)
table, row = panel.table, panel.fold_row

count = Counter()


def counted(owner, name, label, amount=lambda *a, **k: 1):
    original = getattr(owner, name)

    def wrapper(*args, **kwargs):
        count[label] += amount(*args, **kwargs)
        return original(*args, **kwargs)
    setattr(owner, name, wrapper)


# fomantic-qt blurs with numpy, one call per direction
counted(numpy, 'apply_along_axis', 'blurred_px', lambda f, axis, a, *r, **k: a.size)
counted(fomantic_table, 'layout', 'table_layouts')
counted(model_list.ModelList, 'refresh', 'refreshes')
for name in ('stat', 'listdir', 'scandir'):
    counted(os, name, 'file_calls')


class Paints(QObject):
    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() == QEvent.Paint and isinstance(watched, AttachedSegment):
            count[f'paints {watched.objectName()}'] += 1
        return False


paints = Paints()
app.installEventFilter(paints)


def slide():
    """One opening or closing in FRAMES steps, and what it did."""
    before = table.height()
    count.clear()
    table.toggle_group(row)
    animation = table.group_animation(row)
    animation.pause()
    heights = set()
    for step in range(1, FRAMES):
        animation.setCurrentTime(animation.duration() * step // FRAMES)
        probe.settle(app, 2)
        heights.add(table.height())
    animation.resume()
    if not probe.wait_until(app, lambda: panel.fold_phase() in ('open', 'closed')):
        raise SystemExit('the slide did not end')
    probe.settle(app, 2)
    painted = [n for name, n in count.items() if name.startswith('paints')]
    return dict({name: n for name, n in count.items() if not name.startswith('paints')},
                heights=len(heights), before=before, after=table.height(),
                segment_paints=max(painted, default=0),
                segment_px=max(s.width() * s.height()
                               for s in window.findChildren(AttachedSegment) if s.isVisible()),
                phase=panel.fold_phase())


if panel.folded_open():
    table.close_group(row, animate=False)
    probe.settle(app)
result = {'first': slide()}
slide()
result['open'] = slide()
result['close'] = slide()
# the control: each counter does count (another width has a shadow and a layout of its own)
count.clear()
panel.refresh()
window.resize(window.width() + 37, window.height())
probe.settle(app)
result['control'] = {name: n for name, n in count.items() if not name.startswith('paints')}
print(json.dumps(result), flush=True)
shutil.rmtree(root, ignore_errors=True)
os._exit(0)     # the window is not torn down: the process ends here
