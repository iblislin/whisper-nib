# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_model_list_geometry.py (#251): the settings window at its narrowest,
in one language and at the screen scale of QT_SCALE_FACTOR, with each backend's model list walked
through every row state. Prints one JSON line: {list: {step: [fault, ...]}}; a step with no fault
has an empty list.

    QT_SCALE_FACTOR=1.5 python tests/fixtures/model_list_geometry_probe.py <repo> <zh_TW|en>

A fault is what a user would see: a button outside its cell or the table, or not the width it
asks for; columns that a second layout would size differently (a stale width); a table with two
heights, or lying over the line under it; a page wider than its viewport.

Synthetic files and controller states only: no network, nothing of the user's.
"""
import json
import os
import shutil
import sys
import tempfile
from unittest import mock

repo, language = os.path.abspath(sys.argv[1]), sys.argv[2]
scale = float(os.environ.get('QT_SCALE_FACTOR', '1'))
sys.argv = sys.argv[:1]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tools')]
import tab_switch_probe as probe  # noqa: E402

root = tempfile.mkdtemp(prefix='model-list-geometry-')
probe.shared.isolate_environment(root)
os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(scale, root)
os.environ['QT_SCALE_FACTOR'] = str(scale)

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

app = QApplication(sys.argv)
from whisperwriter import app_paths, ct2_controller, ct2_models, i18n, models  # noqa: E402
from whisperwriter import update_ui  # noqa: E402
from whisperwriter.ui.theme import apply_theme  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

apply_theme(app)
i18n.install(language, app, [os.path.join(repo, 'translations')])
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


def put(relative, size):
    path = os.path.join(folder, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as handle:
        handle.truncate(size)
    return path


def wait():
    probe.settle(app)


def rect(widget, ref):
    return QRect(widget.mapTo(ref, QPoint(0, 0)), widget.size())


def faults(panel, area):
    table, found = panel.table, []
    for key in panel.keys():
        cell = table.cell_widget(panel.row_of[key], 3)
        cell = getattr(cell, 'widget', cell)
        for button in (panel.button(key), panel.delete_button(key)):
            if not button.isVisible():
                continue
            if not cell.rect().contains(rect(button, cell)):
                found.append(f'{key}: a button leaves its cell')
            if not table.rect().contains(rect(button, table)):
                found.append(f'{key}: a button leaves the table')
            if button.width() != button.sizeHint().width():
                found.append(f'{key}: a button is {button.width()} wide, '
                             f'asks {button.sizeHint().width()}')
    # a wrapped text is all there: a state, and a CT2 name
    texts = [(key, panel.status_label(key)) for key in panel.keys()]
    texts += [(key, table.cell_widget(panel.row_of[key], 0)) for key in panel.keys()]
    for key, label in texts:
        label = getattr(label, 'widget', label)
        if label is not None and label.isVisible() and label.wordWrap() \
                and label.height() < label.heightForWidth(label.width()):
            found.append(f'{key}: 「{label.text()}」 is cut ({label.width()} x {label.height()})')
    if table.minimumHeight() != table.maximumHeight():
        found.append(f'two heights {table.minimumHeight()} {table.maximumHeight()}')
    bottom, below = rect(table, panel).bottom(), rect(panel.open_button, panel).top()
    if below <= bottom:
        found.append(f'the line under the table starts at {below}, the table ends at {bottom}')
    if area.widget().minimumSizeHint().width() > area.viewport().width():
        from fomantic_qt.table import column_widths
        lowest = column_widths(table.headers, table.rows, table.celled, table.compact,
                               table.very_basic)[0]
        found.append(f'the page is wider than its viewport: it asks '
                     f'{area.widget().minimumSizeHint().width()} of {area.viewport().width()}, '
                     f'the table {table.width()}, its columns at least '
                     f'{[round(value) for value in lowest]}')
    # last: laying the table out again would repair what was looked for above
    before = [round(table.cell_rect(0, i).width()) for i in range(4)]
    table.relayout()
    wait()
    after = [round(table.cell_rect(0, i).width()) for i in range(4)]
    if before != after:
        found.append(f'stale column widths {before}, fresh {after}')
    return found


def window_with(backend, setter, controller):
    ConfigManager.set_config_value(backend, 'model_options', 'local', 'backend')
    window = AppWindow()
    getattr(window, setter)(controller)
    window.show()
    window.resize(window.minimumWidth(), 900)
    window.show_model_settings()
    wait()
    kind = model_list.ModelList if backend == 'whispercpp' else model_list.Ct2ModelList
    panel = next(p for p in window.findChildren(model_list.ModelList) if type(p) is kind)
    area = panel
    while not isinstance(area, QScrollArea):
        area = area.parentWidget()
    return window, panel, area


def walk(panel, area, controller, keys, downloaded_files, check):
    """Every state of a row, one change after another; {step: faults}. `keys`: (the row that
    downloads, the rows that wait, the row that gets a file); `check(key, path)` marks a file."""
    running, waiting, have = keys
    steps = {}

    def step(name):
        controller.stateChanged.emit()
        wait()
        steps[name] = faults(panel, area)

    step('absent, older rows folded')
    controller.download_key = running
    controller._progress[running] = (640_000_000, 1_600_000_000)
    controller.queue._running = (controller, running)
    if panel.fold_row is not None:
        # in the same turn as the change of state, with no slide: the order that left the line
        # under the list over its last rows
        controller.stateChanged.emit()
        panel.table.open_group(panel.fold_row, animate=False)
    step('downloading')
    for key in waiting:
        controller.queue.add(controller, key, lambda: None)
    step('waiting')
    controller._progress[running] = (1_600_000_000, 1_600_000_000)
    step('checking')
    controller.queue._waiting.clear()
    controller.queue._running = controller.download_key = None
    step('cancelled')
    path = downloaded_files()
    check(have, path)
    step('downloaded')
    controller._errors[waiting[0]] = 'x'
    step('failed')
    controller._errors.clear()
    shutil.rmtree(folder)
    os.makedirs(folder)
    controller._checks.clear()
    step('deleted')
    return steps


result = {}

whisper = update_ui.ModelController(
    lambda: (None, 'none'), lambda t, m: None, lambda p: None, models_dir=lambda: folder,
    digests=models.DigestCache(), release_cache=models.ResponseCache())
whisper.held = lambda: {}
whisper.can_download = lambda: True
whisper.ensure_listing = whisper.start_checks = lambda: None
in_use = put(models.asset_by_key('r7.1-q8_0').file, 874_000_000)
window, panel, area = window_with('whispercpp', 'set_model_controller', whisper)
result['whispercpp'] = walk(
    panel, area, whisper, ('r7.1-f16', ['r6-q8_0', 'r7.1-preview'], 'r6-q8_0'),
    lambda: (put(models.asset_by_key('r6-preview').file, 47_000_000),
             put(models.asset_by_key('r6-q8_0').file, 874_000_000))[1],
    lambda key, path: whisper._set_check(key, models.LocalCheck('verified', path)))
window.close()

ct2 = ct2_controller.Ct2ModelController(
    lambda: (None, 'none'), lambda t, m: None, lambda p: None, models_dir=lambda: folder,
    digests=models.DigestCache())
ct2.held = lambda: {}
ct2.can_download_key = lambda key: True
ct2.ensure_listing = ct2.start_checks = lambda: None
ConfigManager.set_config_value('base', 'model_options', 'local', 'model')
window, panel, area = window_with('ctranslate2', 'set_ct2_model_controller', ct2)
result['ctranslate2'] = walk(
    panel, area, ct2, ('small', ['tiny', 'medium'], 'tiny'),
    lambda: os.path.dirname(put(os.path.join(ct2_models.SUBDIR, 'tiny', 'model.bin'), 75_000_000)),
    lambda key, path: ct2._set_check(key, models.LocalCheck('verified', path)))

print(json.dumps(result), flush=True)
shutil.rmtree(root, ignore_errors=True)
os._exit(0)     # the windows are not torn down one by one: the process ends here
