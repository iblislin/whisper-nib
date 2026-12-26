# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_fold_slide.py (#328): what a slide of FoldSlide shows, at the scale of
QT_SCALE_FACTOR. Prints one JSON line: {case: {'open' / 'close': {...}}} with, in pixels that differ,

    start      the first picture against the page before the click
    end        the picture with the group wholly open or closed against the page after the slide
    unlike     each frame against the same frame of fomantic-qt's own slide of the same page. For text
               with grey edges only: where a system gives text coloured edges (subpixel text), Qt draws
               what fades in grey, so fomantic-qt's rows lose the colours and get them back at the end;
               the pictures keep them all the way

    QT_SCALE_FACTOR=1.5 python tests/fixtures/fold_slide_probe.py
"""
import json
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(here, '..'), os.path.join(here, '..', '..', 'src')]
import sandboxed  # noqa: E402,F401
os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

from fold_page import FoldPage, difference  # noqa: E402
from whisperwriter.ui import motion  # noqa: E402
from whisperwriter.ui.theme import apply_theme  # noqa: E402
from whisperwriter.ui.widgets import table as our_table  # noqa: E402
from work_counter import FrameClock  # noqa: E402

apply_theme(app)
motion.motion_reduced = lambda: False
CASES = {       # the page, and whether it is scrolled to the title before it closes
    'in the middle': (dict(), False),
    'near the end': (dict(rows=6, above=5, below=3), True),     # closed, the page is too short for that
    'higher than the view': (dict(rows=30), False),
    'all in view': (dict(rows=3, below=1, size=(500, 700)), False),
}
clock = FrameClock(app)
clock.__enter__()


def own_slide(page):
    """fomantic-qt's slide, the page following each frame: as it was until 0.4.0-rc.10."""
    our_table.grow_at_once(page.table)
    clock.settle()


def run(arguments, to_title):
    page, model = FoldPage(**arguments), FoldPage(**arguments, grow=False)
    result = {}
    for name in ('open', 'close'):
        for each in (page, model):
            clock.settle()
            title = each.table.y() + int(each.table.cell_rect(each.row, 0).top())
            each.bar.setValue(title - 10 if to_title and name == 'close' else 120 if to_title else 40)
        clock.settle()
        before, scrolled = page.grab(), page.bar.value()
        for each in (page, model):
            each.toggle()
        slide = page.table.slide()
        found = {'start': difference(page.grab(), before), 'unlike': [], 'bar': [],
                 # pixels that are not grey: the page has none but at the edges of its text
                 'coloured': int((before.max(axis=2) - before.min(axis=2) > 6).sum())}
        while page.phase in ('opening', 'closing'):
            clock.frame()
            own_slide(model)
            if page.table.slide() is not None:
                found['unlike'].append(difference(page.grab(), model.grab()))
                found['bar'].append(abs(page.bar.value() - model.bar.value())
                                    + abs(page.bar.maximum() - model.bar.maximum()))
            if slide._part in (0.0, 1.0) and page.table.slide() is not None:
                raise AssertionError('the slide went on after its last frame')
        # its last picture, which the end hides at once
        page.toggle()
        page.table.end_slide()
        page.toggle()
        again = page.table.slide()
        again.animation.pause()
        again._step(1.0 if name == 'open' else 0.0)
        again._turned = float(name == 'open')
        last = page.grab()
        page.table.end_slide()
        clock.settle()
        found['end'] = difference(last, page.grab())
        found['height'], found['width'] = last.shape[:2]
        found['apart'] = difference(before, page.grab())        # the control: the pictures do differ
        found['scrolled_back'] = scrolled - page.bar.value()
        found['phase'] = page.phase
        result[name] = found
    page.window.close()
    model.window.close()
    return result


print(json.dumps({name: run(*case) for name, case in CASES.items()}), flush=True)
os._exit(0)
