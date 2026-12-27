# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_toggle_ink.py (#249): build every window of the app that has a toggle,
at the screen scale of QT_SCALE_FACTOR, and report for every toggle whether something cuts the
edge of its knob. Prints one JSON line.

    QT_SCALE_FACTOR=1.5 python tests/fixtures/toggle_ink_probe.py <repo> [<output dir>]

The windows are the scenes of tools/semantic_gap.py with a transcripts page (three synthetic files;
the page exists only with a queue), plus the Windows-only section of the Misc page and the sign-out
modal. A toggle that is hidden now (the scope line of a
setting, the transcript's export toolbox) is shown first.

  toggles     one record each: scene, name, `site` (the file and line of the `Toggle(...)` call),
              `cut` (each ancestor that cuts the ink margin and by how much: top, right, bottom,
              left; the ancestors inside a scroll area, whose viewport may cut what is scrolled
              away), `answered` and `shown` (just before the pictures: no answer of a worker is on its way
              to the page, and the toggle is on it) and `lost` ({state: the largest difference of a colour channel between the
              toggle on the page and the same toggle painted whole})
  sites       every `Toggle(...)` call in the package's source
  control     `cut` and `lost` of a toggle that IS cut: the probe can see one
With <output dir>: `geometry.json` (the rectangle of every visible widget in its page) and one
picture per page, to compare two versions of the app.
"""
import ast
import json
import math
import os
import shutil
import sys
import tempfile
import time
from unittest import mock

repo = os.path.abspath(sys.argv[1])
out = sys.argv[2] if len(sys.argv) > 2 else None
scale = float(os.environ.get('QT_SCALE_FACTOR', '1'))
sys.argv = sys.argv[:1]
SRC = os.path.join(repo, 'src')
sys.path[:0] = [SRC, os.path.join(repo, 'tools')]
import tab_switch_probe as probe  # noqa: E402

root = tempfile.mkdtemp(prefix='toggle-ink-')
tempfile.tempdir = root     # what the scenes make goes with it: os._exit cleans nothing up
probe.shared.isolate_environment(root)
os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(scale, root)
os.environ['QT_SCALE_FACTOR'] = str(scale)

from fomantic_qt.form import FormField  # noqa: E402
from PySide6.QtCore import QPoint, QRect, QSize  # noqa: E402
from PySide6.QtGui import QPainter  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractScrollArea, QApplication, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

app = QApplication(sys.argv)
from whispernib import i18n  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.ui.widgets import toggle as toggle_module  # noqa: E402
import semantic_gap as gap  # noqa: E402

Toggle = toggle_module.Toggle
SETTLE = 5      # passes of the event loop: the layouts need them, no timer or thread is waited for
LATE_S = 0.3    # how late the page 「詞庫」 gets its answer (`answer_late`)


def call_sites():
    """'path:line' of every `Toggle(...)` call in the package."""
    found = []
    for folder, _dirs, files in os.walk(os.path.join(SRC, 'whispernib')):
        for name in files:
            if name.endswith('.py'):
                path = os.path.join(folder, name)
                with open(path, encoding='utf-8') as f:
                    source = f.read()
                if 'Toggle' not in source:
                    continue            # parsing all of the package takes a second or two
                tree = ast.parse(source)
                found += [f'{os.path.relpath(path, SRC)}:{node.lineno}' for node in ast.walk(tree)
                          if isinstance(node, ast.Call)
                          and getattr(node.func, 'id', getattr(node.func, 'attr', '')) == 'Toggle']
    return sorted(found)


original_init = Toggle.__init__


def recording_init(self, *args, **kwargs):
    frame = sys._getframe(1)
    self.made_at = f'{os.path.relpath(frame.f_code.co_filename, SRC)}:{frame.f_lineno}'
    original_init(self, *args, **kwargs)


class_paint = Toggle.paintEvent


def paint_unless_left_out(self, event):
    if not self.unpainted:
        class_paint(self, event)


Toggle.unpainted = False
Toggle.paintEvent = paint_unless_left_out
Toggle.__init__ = recording_init


def scenes(holder):
    from whispernib.ui.api_account import SignOutModal
    from whispernib.ui.transcripts_view import TranscriptsView
    for name, window, _extra, pages in holder.build():
        if pages:
            window.resize(1100, 800)
            store, queue = probe.synthetic_transcripts(root, past=2, queued=1)
            view = TranscriptsView(queue, store, lambda: None, lambda: None, lambda: None,
                                   ffmpeg=lambda: None)
            window.transcriptsRequested.connect(lambda: window.set_transcripts_view(view))
            keep.extend((store, queue, view))
            # the 「詞庫」 page has a switch in each row (#224)
            window.dictionary_page.set_dictionary(probe.synthetic_dictionary(root, 3))
            window.show()       # the page asks its worker thread for the rows when it is seen, not before
            window.tabs.setCurrentIndex(window.dictionary_index)
            if not probe.wait_until(app, lambda: len(window.dictionary_page.switches) == 3, timeout_s=60):
                raise RuntimeError('the dictionary page did not show its three rows within 60 s')
            # the section of the Misc page that only Windows shows
            window.environment = window.environment._replace(platform='win32')
            window.build_run_as_admin_block(system=mock.MagicMock())
        yield name, window, pages
        if scale != 1.0 and not out:
            break       # the other windows have no toggle: that is checked once, at 1.0
    modal = SignOutModal()
    modal.show_modal()
    keep.append(modal)
    yield 'modal / sign out', modal.window(), ()
    from whispernib.ui.model_list import delete_dialog
    modal, _toggle = delete_dialog(None, 'r6 q8_0', 874_000_000, True, ('r6', 47_000_000))
    modal.show_modal()
    keep.append(modal)
    yield 'modal / delete a model', modal.window(), ()


def answer_late():
    """The worker of the page 「詞庫」 answers after the layouts have settled, in every run: its answer hides the
    switch for Chewing where there is no Chewing, so one that comes after `reveal` leaves a page without it."""
    from whispernib.ui.dictionary_page import DictionaryPage
    work = DictionaryPage._work

    def late(*args):
        time.sleep(LATE_S)
        work(*args)
    DictionaryPage._work = staticmethod(late)


def answered(window, page):
    """No answer that could change `page` is on its way."""
    words = getattr(window, 'dictionary_page', None)
    if words is None or not (words is page or page.isAncestorOf(words)):
        return True
    return words.answer is not None and words.answer.number == words._asked


def reveal(widget, page):
    while widget is not None and widget is not page:
        if widget.isHidden():
            widget.show()
        widget = widget.parentWidget()


def bring_into_view(toggle, page):
    """The tab of the page that holds the toggle, and the scroll areas inside the page (#224)."""
    child, moved = toggle, False
    while child is not None and child is not page:
        parent = child.parentWidget()
        if isinstance(parent, QStackedWidget) and parent.currentWidget() is not child:
            parent.setCurrentWidget(child)
            moved = True
        elif isinstance(parent, QScrollArea) and parent is not page.parentWidget():
            parent.ensureWidgetVisible(toggle)
        child = parent
    if moved:
        probe.settle(app, SETTLE)
        finish(toggle)


def finish(toggle):
    for track in toggle.tracks():
        track.jump(track.end)


def cuts(toggle):
    """[ancestor, [top, right, bottom, left]] for every ancestor that cuts the toggle's rectangle
    (its label box and its ink margin), up to the scroll area or the window that holds it."""
    found, parent = [], toggle.parentWidget()
    while parent is not None:
        if isinstance(parent.parentWidget(), QAbstractScrollArea):
            break
        at = QRect(toggle.mapTo(parent, QPoint(0, 0)), toggle.size())
        over = [max(0, v) for v in (-at.y(), at.x() + at.width() - parent.width(),
                                    at.y() + at.height() - parent.height(), -at.x())]
        if any(over):
            found.append([f'{type(parent).__name__} {parent.objectName()}'.strip(), over])
        if parent.isWindow():
            break
        parent = parent.parentWidget()
    return found


def lost(toggle, page):
    """The largest difference of a colour channel, over the lane and its ink margin, between the
    page as it is and the page without the toggle with the whole toggle painted on it."""
    at = toggle.mapTo(page, QPoint(0, 0))
    lane = QRect(at, QSize(toggle.margins()[3] + math.ceil(toggle_module.toggle_size().width()),
                           toggle.height()))
    # from a multiple of 4 px, which is a whole device pixel at 1.25 and 1.5 as well
    corner = QPoint((lane.x() - 4) // 4 * 4, (lane.y() - 4) // 4 * 4)
    area = QRect(corner, lane.bottomRight() + QPoint(4, 4))
    shown = page.grab(area).toImage()
    toggle.unpainted = True
    whole = page.grab(area)
    toggle.unpainted = False
    painter = QPainter(whole)
    toggle.render(painter, at - corner, renderFlags=QWidget.RenderFlag.DrawChildren)
    painter.end()
    whole = whole.toImage()
    if shown == whole:
        return 0
    ratio = shown.devicePixelRatio()
    worst = 0
    for y in range(shown.height()):
        for x in range(shown.width()):
            if lane.contains(corner + QPoint(int(x / ratio), int(y / ratio))):
                a, b = shown.pixelColor(x, y), whole.pixelColor(x, y)
                worst = max(worst, abs(a.red() - b.red()), abs(a.green() - b.green()),
                            abs(a.blue() - b.blue()))
    return worst


def examine(toggle, page, window):
    """`lost` in each state; the toggle's signals are off, so nothing is saved or rebuilt."""
    result = {}
    checked = toggle.isChecked()
    toggle.blockSignals(True)
    for state in (False, True):
        toggle.setChecked(state)
        toggle._restyle()       # what the blocked `toggled` signal would have started
        finish(toggle)
        result['on' if state else 'off'] = lost(toggle, page)
        if toggle.isEnabled():
            window.activateWindow()
            toggle.setFocus()
            finish(toggle)
            result[('on' if state else 'off') + ' focus'] = \
                lost(toggle, page) if toggle.hasFocus() else 'no focus'
            toggle.clearFocus()
    toggle.setChecked(checked)
    toggle._restyle()
    finish(toggle)
    toggle.blockSignals(False)
    return result


keep, records, geometry = [], [], {}
i18n.install(os.environ.get('TOGGLE_INK_LANGUAGE', 'zh_TW'), app, [os.path.join(repo, 'translations')])
theme.apply_theme(app)
holder = gap.Scenes()
patches = holder.patches()
for patch in patches:
    patch.start()
answer_late()
for name, window, pages in scenes(holder):
    window.show()
    for index, title in enumerate([title for title, _page in pages] or ['']):
        page = window
        if pages:
            window.tabs.setCurrentIndex(index)
            page = window.tabs.widget(index).widget()
        # a visit of the page 「詞庫」 asks its worker again, and the answer shows and hides switches
        if not probe.wait_until(app, lambda: answered(window, page), timeout_s=60):
            raise RuntimeError('the dictionary page did not get its answer within 60 s')
        probe.settle(app, SETTLE)
        toggles = page.findChildren(Toggle)
        if not toggles and not out:
            continue
        for toggle in toggles:
            reveal(toggle, page)
        probe.settle(app, SETTLE)
        for toggle in toggles:
            finish(toggle)
        scene = f'{name} / {title}' if title else name
        if out:
            geometry[f'{scene} / page'] = ['page', 0, 0, page.width(), page.height()]
            for number, widget in enumerate(page.findChildren(QWidget)):
                if widget is not page and widget.isVisibleTo(page):
                    at = widget.mapTo(page, QPoint(0, 0))
                    geometry[f'{scene} / {number} {widget.objectName()}'] = [
                        type(widget).__name__, at.x(), at.y(), widget.width(), widget.height()]
            os.makedirs(out, exist_ok=True)
            page.grab().save(os.path.join(out, scene.replace(' / ', '_').replace('/', '_') + '.png'))
        for toggle in toggles:
            bring_into_view(toggle, page)
            records.append({'scene': scene, 'name': toggle.objectName() or toggle.text(),
                            'site': toggle.made_at, 'margins': toggle.margins(),
                            'answered': answered(window, page), 'shown': toggle.isVisibleTo(page),
                            'label_row': isinstance(toggle.parentWidget(), FormField),
                            'cut': cuts(toggle), 'lost': examine(toggle, page, window)})
if out:
    with open(os.path.join(out, 'geometry.json'), 'w', encoding='utf-8') as f:
        json.dump(geometry, f, indent=0, ensure_ascii=False)
# the control: a toggle in a container as narrow as itself, which cuts it
window = QWidget()
box = QVBoxLayout(window)
narrow = QWidget()
inner = QVBoxLayout(narrow)
inner.setContentsMargins(0, 0, 0, 0)
cut_toggle = Toggle('cut')
inner.addWidget(cut_toggle)
box.addWidget(narrow)
window.show()
probe.settle(app)
control = {'cut': cuts(cut_toggle), 'lost': examine(cut_toggle, window, window)}
print(json.dumps({'toggles': records, 'sites': call_sites(), 'control': control}), flush=True)
shutil.rmtree(root, ignore_errors=True)
os._exit(0)     # the windows are not torn down one by one: the process ends here
