# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #36: a key cap of the hotkey editor never clips its text. Its width is its text's width
plus the cap's own padding at the current font; when the row is too narrow the keys wrap onto
the next line (or the chips use fewer columns) -- nothing is squeezed or truncated.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_keycap_fit.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.stylesheet import build_stylesheet  # noqa: E402
from whisperwriter.ui import settings_widgets as widgets  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402

SCALES = (1.0, 1.25, 1.5, 2.0)
LONG_CHORD = 'ctrl+alt+shift+scroll_lock'

# Run in a child process: a screen's scale factor is fixed per process. Prints, per key cap of
# the Recording tab at the window's minimum width, its width and what it needs.
CHILD = r'''
import json, os, sys
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
repo = sys.argv[1]
sys.path.insert(0, os.path.join(repo, 'src')); sys.path.insert(0, os.path.join(repo, 'tests'))
from PySide6.QtWidgets import QApplication
app = QApplication([])
from i18n_support import use_language
use_language('zh_TW')
from whisperwriter.ui import theme
theme.apply_theme(app)
from whisperwriter import sound_devices
sound_devices.list_input_devices = lambda *a, **k: (['A'], 'A')
from whisperwriter.ui import settings_window as sw
from whisperwriter.ui import settings_widgets as widgets
from whisperwriter.utils import ConfigManager
cm = ConfigManager(); cm.schema = cm.load_config_schema(); cm.config = cm.load_default_config()
ConfigManager._instance = cm
win = sw.SettingsWindow(); win.show()
win.tabs.setCurrentIndex(win.tab_categories.index('recording_options'))
# the window's real minimum width (fit_to_screen lowers the minimum on a screen too small for it,
# which this virtual screen is at 150 % and 200 %, so ask for the unclamped one)
width = sw.MINIMUM_SIZE[0] + win.tabs.column_reserve()
win.setMinimumWidth(0); win.resize(width, win.height()); app.processEvents()
scroll = win.tabs.widget(win.tab_categories.index('recording_options'))
editor = win.findChildren(widgets.HotkeyListEditor)[0].editor
editor.set_text(sys.argv[2])
from PySide6.QtTest import QTest
def geometry():
    return [(chip.geometry(), [cap.geometry() for cap in chip.key_labels]) for chip in editor.chips]
# the layout settles on the event loop: wait until it has not moved for three rounds, because a
# loaded machine (the suite runs 12 shards) can take longer than any fixed wait (#90)
before, calm = None, 0
for _ in range(200):
    QTest.qWait(50)
    now = geometry()
    calm = calm + 1 if now == before else 0
    before = now
    if calm >= 3:
        break
out = []
for chip in editor.chips:
    for cap in chip.key_labels:
        out.append(dict(text=cap.text(), width=cap.width(), hint=cap.sizeHint().width(),
                        advance=cap.fontMetrics().horizontalAdvance(cap.text()),
                        inside=chip.rect().contains(cap.mapTo(chip, cap.rect().topLeft()))
                        and chip.rect().contains(cap.mapTo(chip, cap.rect().bottomRight())),
                        visible=cap.mapTo(scroll.viewport(), cap.rect().bottomRight()).x() < scroll.viewport().width()))
print(json.dumps(dict(dpr=app.primaryScreen().devicePixelRatio(), window=win.width(),
                      width=width, caps=out)))
'''


def cap_padding():
    """The cap's horizontal padding + border on both sides, in px at the current base font."""
    base = max(1, QFontInfo(APP.font()).pixelSize())
    font_px = tokens.px(tokens.KEYCAP_FONT_EM, base)
    return 2 * (tokens.px(tokens.KEYCAP_PADDING_EM[1], font_px) + 1)


class KeycapFit(unittest.TestCase):
    def setUp(self):
        # what the process had before the theme, to put back afterwards: the font read here is
        # the old one, `self.font` below the themed one. Restoring the themed font (as this did
        # until #50) left the application in Lato for every later module of the shard, which made
        # test_label_font and test_rec_indicator pass or fail with the order of the modules.
        self.before = (APP.font(), APP.palette(), APP.styleSheet())
        self.addCleanup(self.restore)
        apply_theme_fresh(APP)        # the real base font and stylesheet
        self.font = APP.font()

    def restore(self):
        font, palette, sheet = self.before
        theme.remove_theme_helpers(APP)
        set_style_sheet(APP, sheet)
        APP.setPalette(palette)
        APP.setFont(font)

    def scale_to(self, scale):
        """The stylesheet and font of a screen at `scale` times the base size."""
        font = APP.font()
        font.setPixelSize(round(QFontInfo(self.font).pixelSize() * scale))
        APP.setFont(font)
        set_style_sheet(APP, build_stylesheet(QFontInfo(font).pixelSize()))

    def editor(self, text, width):
        theme_editor = widgets.HotkeyListEditor()
        self.addCleanup(theme_editor.deleteLater)
        editor = theme_editor.editor
        editor.set_text(text)
        theme_editor.resize(width, theme_editor.sizeHint().height())
        theme_editor.show()
        APP.processEvents()
        theme_editor.resize(width, max(theme_editor.height(), theme_editor.layout().heightForWidth(width)))
        APP.processEvents()
        return editor

    def assertCapsComplete(self, editor, label):
        pad = cap_padding()
        caps = [cap for chip in editor.chips for cap in chip.key_labels]
        self.assertTrue(caps, label)
        for cap in caps:
            need = cap.fontMetrics().horizontalAdvance(cap.text()) + pad
            self.assertGreaterEqual(cap.width(), need, f'{label}: {cap.text()!r} is clipped')
            self.assertGreaterEqual(cap.width(), cap.sizeHint().width(), f'{label}: {cap.text()!r}')

    def test_every_cap_is_as_wide_as_its_text_at_every_scale(self):
        for scale in SCALES:
            self.scale_to(scale)
            base = QFontInfo(APP.font()).pixelSize()
            for width in (base * 40, base * 25):
                editor = self.editor('ctrl+shift+space, f13', width)
                self.assertCapsComplete(editor, f'x{scale} width {width}')

    def test_a_long_chord_wraps_instead_of_clipping_at_a_narrow_width(self):
        for scale in SCALES:
            self.scale_to(scale)
            base = QFontInfo(APP.font()).pixelSize()
            editor = self.editor(LONG_CHORD, base * 14)       # narrower than the chord in one line
            self.assertCapsComplete(editor, f'x{scale}')
            chip = editor.chips[0]
            tops = {cap.mapTo(chip, cap.rect().topLeft()).y() for cap in chip.key_labels}
            self.assertGreater(len(tops), 1, 'the keys should have wrapped onto a second line')
            for cap in chip.key_labels:      # and every cap is inside its chip
                self.assertTrue(chip.rect().contains(cap.mapTo(chip, cap.rect().topLeft())), cap.text())
                self.assertTrue(chip.rect().contains(cap.mapTo(chip, cap.rect().bottomRight())), cap.text())

    def test_narrow_area_uses_fewer_columns_and_a_wide_one_keeps_two(self):
        base = QFontInfo(APP.font()).pixelSize()
        wide = self.editor('ctrl+shift+space, f13', base * 60)
        self.assertEqual(wide.effective_columns(wide.area.width()), 2)
        narrow = self.editor('ctrl+shift+space, f13', base * 20)
        self.assertEqual(narrow.effective_columns(narrow.area.width()), 1)

    def test_the_real_window_at_its_minimum_width_shows_every_cap_in_full(self):
        # A chord of four keys, in a real settings window shrunk to its minimum width, at the
        # scale factors of a real screen (the child process sets QT_SCALE_FACTOR).
        for scale in SCALES:
            env = dict(os.environ, QT_SCALE_FACTOR=str(scale), QT_QPA_PLATFORM='offscreen')
            done = subprocess.run([sys.executable, '-c', CHILD, REPO, f'{LONG_CHORD}, ctrl+shift+space'],
                                  env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            found = json.loads(done.stdout.strip().splitlines()[-1])
            self.assertEqual(found['dpr'], scale)
            self.assertEqual(len(found['caps']), 7, found)
            for cap in found['caps']:
                self.assertGreaterEqual(cap['width'], cap['advance'] + 2, (scale, cap))
                self.assertGreaterEqual(cap['width'], cap['hint'], (scale, cap))
                self.assertTrue(cap['inside'], (scale, cap))
                self.assertTrue(cap['visible'], (scale, cap))


if __name__ == '__main__':
    unittest.main()
