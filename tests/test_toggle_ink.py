# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#249: every toggle of the app is drawn whole. The knob of a toggle that is off, and the shadow of
every knob, hang outside the box its layout sees, and Qt cuts a widget at the edge of every
ancestor; so a container as narrow as its toggle cuts the knob (`ui/widgets/toggle.py`, `InkRoom`).

`EveryToggleIsWhole` runs tests/fixtures/toggle_ink_probe.py at 1.0, 1.25 and 1.5: every window
with a toggle, every toggle in it, off and on, with and without the focus. It also fails when the
source makes a toggle that the probe never sees: add its window to the probe's `scenes`.
`TheRoomCostsNothing` pins that a container with the room takes the same space as one without.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_toggle_ink
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from fomantic_qt.checkbox import Checkbox  # noqa: E402
from fomantic_qt.form import FormField  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.form import Field  # noqa: E402
from whispernib.ui.widgets.toggle import InkColumn, InkOverhang, InkRoom, Toggle  # noqa: E402

SCALES = ('1.0', '1.25', '1.5')
PROBE = os.path.join(REPO, 'tests', 'fixtures', 'toggle_ink_probe.py')
SEEN = 2        # a difference of a colour channel up to this is a shadow's last pixel, not a cut


class EveryToggleIsWhole(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runs = {scale: subprocess.Popen(
            [sys.executable, PROBE, REPO], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=dict(os.environ, QT_SCALE_FACTOR=scale)) for scale in SCALES}
        cls.results = {}
        try:
            for scale, run in runs.items():
                out, err = run.communicate(timeout=280)
                lines = [line for line in out.splitlines() if line.startswith('{')]
                if run.returncode or not lines:
                    raise AssertionError(f'the probe failed at {scale}:\n{out[-2000:]}\n{err[-4000:]}')
                cls.results[scale] = json.loads(lines[-1])
        finally:
            for run in runs.values():
                if run.poll() is None:
                    run.kill()
                    run.communicate()

    def test_the_probe_sees_a_toggle_that_is_cut(self):
        for scale, result in self.results.items():
            with self.subTest(scale=scale):
                self.assertEqual(result['control']['cut'][0][0], 'QWidget')
                self.assertGreater(result['control']['lost']['off'], 5 * SEEN)

    def test_every_toggle_of_the_source_was_looked_at(self):
        for scale, result in self.results.items():
            with self.subTest(scale=scale):
                self.assertGreater(len(result['sites']), 5, 'control: the source makes toggles')
                self.assertEqual(set(result['sites']) - {t['site'] for t in result['toggles']}, set())
                self.assertTrue(all(t['margins'][3] > 0 for t in result['toggles']),
                                'control: a toggle has an ink margin')

    def test_every_toggle_was_on_a_page_that_had_its_answer(self):
        """The page 「詞庫」 hides a switch when its worker answers. An answer between `reveal` and the pictures left
        a page without the switch, and that looked as if it were cut (2026-12-27, now and then on GitHub)."""
        for scale, result in self.results.items():
            early = [f"{t['scene']}: {t['name']}" for t in result['toggles'] if not (t['answered'] and t['shown'])]
            self.assertEqual(early, [], f'at {scale}')

    def test_no_ancestor_cuts_the_ink_margin(self):
        for scale, result in self.results.items():
            cut = [f"{t['scene']}: {t['name']} is cut by {t['cut']}"
                   for t in result['toggles'] if t['cut']]
            self.assertEqual(cut, [], f'at {scale}')

    def test_the_page_shows_the_whole_toggle_off_on_and_focused(self):
        for scale, result in self.results.items():
            focused = [t for t in result['toggles'] if 'off focus' in t['lost']]
            self.assertGreater(len(focused), 15, 'control: the enabled toggles were given the focus')
            bad = [f"{t['scene']}: {t['name']} {t['lost']}" for t in result['toggles']
                   if any(value == 'no focus' or value > SEEN for value in t['lost'].values())]
            self.assertEqual(bad, [], f'at {scale}')


class TheRoomCostsNothing(unittest.TestCase):
    TEXT = 'a line of text that is long enough to wrap in a narrow column, more than once'

    def column(self, room):
        """A page with a container (a toggle over a label that wraps) between two labels."""
        page = QWidget()
        self.addCleanup(page.deleteLater)
        layout = QVBoxLayout(page)
        container = InkRoom() if room else QWidget()
        inside = InkColumn(container) if room else QVBoxLayout(container)
        inside.setContentsMargins(0, 0, 0, 0)
        toggle, text = Toggle('Use api'), QLabel(self.TEXT)
        text.setWordWrap(True)
        inside.addWidget(toggle, 0, Qt.AlignLeft)
        inside.addWidget(text)
        above, below = QLabel('above'), QLabel('below')
        for widget in (above, container, below):
            layout.addWidget(widget)
        layout.addStretch(1)
        page.resize(200, 400)
        page.show()
        APP.processEvents()
        places = [(w.mapTo(page, QPoint(0, 0)).toTuple(), w.size().toTuple())
                  for w in (above, toggle, text, below)]
        return page, container, places

    def test_nothing_moves_when_a_container_gets_the_room(self):
        plain_page, plain, before = self.column(room=False)
        page, room, after = self.column(room=True)
        self.assertGreater(before[2][1][1], 2 * before[0][1][1], 'control: the label wraps')
        self.assertEqual(after, before)
        self.assertEqual(page.sizeHint(), plain_page.sizeHint())
        self.assertEqual(page.minimumSizeHint(), plain_page.minimumSizeHint())
        self.assertGreater(room.width(), plain.width(), 'control: the container is the larger one')

    def test_a_toggle_field_never_asks_for_less_than_its_row(self):
        # FormField's minimum is made from its size hint: the margin must come off once, not twice
        field = Field(None, Toggle('Use api'), min_control_height=40, stretch_control=False)
        self.addCleanup(field.deleteLater)
        plain = Field(None, QLabel('Use api'), min_control_height=40, stretch_control=False)
        self.addCleanup(plain.deleteLater)
        for size in ('sizeHint', 'minimumSizeHint'):
            self.assertEqual(getattr(field, size)().height(), getattr(plain, size)().height(), size)


class NoNameHidesAnother(unittest.TestCase):
    """A method `margins` in the mixin hid BoxWidget's tuple `margins`: `heightForWidth` raised in the
    middle of Qt's layout pass, and an exception there ends the process with a segmentation fault."""

    QT_OVERRIDES = {'sizeHint', 'minimumSizeHint', 'heightForWidth', 'moveEvent', 'resizeEvent'}

    def test_the_overhang_hides_only_the_qt_methods_it_overrides(self):
        own = {name for name in vars(InkOverhang) if not name.startswith('__')}
        self.assertLessEqual(self.QT_OVERRIDES, own, 'control: the overrides are found')
        self.assertTrue(hasattr(FormField, 'margins'), 'control: the name that was hidden')
        for widget in (Checkbox, FormField, QWidget):
            hidden = {name for name in own if hasattr(widget, name)}
            self.assertEqual(hidden, self.QT_OVERRIDES, widget.__name__)


class TheOverridesSurviveTheLayoutPass(unittest.TestCase):
    """The containers built, resized and destroyed with the collector running inside the layout
    passes: one round here. The long run is by hand, after a change to an override or a new PySide,
    each line for `--seed` 1 to 6 (minutes each; every run has to end with `lost 0`):

        QT_QPA_PLATFORM=offscreen taskset -c 8 python tests/fixtures/ink_room_stress.py . 60 --seed 1
        QT_QPA_PLATFORM=offscreen taskset -c 8 python tests/fixtures/ink_room_stress.py . 17 --seed 1 --window
    """

    def stress(self, *arguments):
        # in a folder of its own: the control crashes, and leaves its files and perhaps a core there
        with tempfile.TemporaryDirectory(prefix='ink-room-') as folder:
            return subprocess.run(
                [sys.executable, os.path.join(REPO, 'tests', 'fixtures', 'ink_room_stress.py'), REPO,
                 *arguments], capture_output=True, text=True, timeout=250, cwd=folder,
                env=dict(os.environ, TMPDIR=folder, TEMP=folder, TMP=folder))

    def test_no_override_raises_and_none_loses_a_reference(self):
        done = self.stress('1')
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertNotIn('Error calling Python override', done.stderr)
        words = done.stdout.split()
        result = dict(zip(words[-8::2], map(int, words[-7::2])))
        self.assertGreater(result['overrides'], 1000, 'control: Qt did ask the overrides')
        self.assertGreater(result['collected'], 10, 'control: the collector ran inside them')
        self.assertEqual(result['lost'], 0)

    def test_an_override_that_raises_does_not_pass(self):
        self.assertNotEqual(self.stress('1', '--raise').returncode, 0)


if __name__ == '__main__':
    unittest.main()
