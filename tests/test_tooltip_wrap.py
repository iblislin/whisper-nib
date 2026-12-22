# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A tooltip popup's text never leaves its box (maintainer report, 2026-12-10): the whispercpp
「Model path」 browse button's tooltip ran out of the box on its last line, and the CT2 model path
input's tooltip (a path has no spaces) ran out of it sideways.

fomantic-qt's `Popup` keeps a word wider than the line whole, as CSS's min-content does, and
draws it past the box (the widget clips it at its own edge). A tooltip's words are file names
and paths, so `TipPopup` breaks an overlong word: after a `/` or `\\` where it can, anywhere
otherwise (ui/widgets/tooltip_popup.py, `fit_text`).

The popups are rendered in a child process per screen scale (a screen's ratio is fixed per
process; tests/fixtures/tip_wrap_probe.py), in English and zh-TW, and this module checks each
against its own box: every laid-out line's painted width fits the content rectangle, the lines
fit its height, a real render's ink lies inside it, no character is lost or added, and the box
stays within Fomantic's max-width.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tooltip_wrap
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

SCALES = (1.0, 1.5)
CASES = ('browse_button_whispercpp_model_path', 'path_input_ct2_model_path', 'unbroken_string',
         'multi_line_cjk_latin')
# The popup lays a line out with hinted advances (Chromium's) and paints it unhinted: the two
# differ by up to 2 % of the line (measured 1.8 % in the offscreen platform's font, 4.5 px in 245),
# which the padding (about 17 px each side) holds. A word that overflows is 20 % or more over.
HINTING = 0.03
# Glyph ink overhangs its advance box by a pixel or two.
OVERHANG = 2.0


def render(scale):
    env = dict(os.environ, QT_SCALE_FACTOR=str(scale), QT_QPA_PLATFORM='offscreen')
    script = os.path.join(REPO, 'tests', 'fixtures', 'tip_wrap_probe.py')
    done = subprocess.run([sys.executable, '-I', script, REPO], env=env, capture_output=True,
                          text=True, timeout=240)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout.strip().splitlines()[-1])


def squeezed(text):
    return ''.join(text.split())


class TooltipTextStaysInItsBox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = {scale: render(scale) for scale in SCALES}

    def each(self):
        for scale, records in self.records.items():
            for record in records:
                yield f"{record['case']} / {record['language']} / x{scale}", scale, record

    def test_the_probe_shows_every_tooltip_in_both_languages_at_both_scales(self):
        # control: a record with no popup, or at the wrong scale, would make every other
        # assertion vacuous
        for scale, records in self.records.items():
            self.assertEqual(sorted((r['case'], r['language']) for r in records),
                             sorted((c, lang) for c in CASES for lang in ('en', 'zh_TW')))
            for record in records:
                self.assertEqual(record['popups'], 1, record['case'])
                self.assertEqual(record['dpr'], scale, record['case'])
                self.assertGreater(len(record['lines']), 0, record['case'])
                self.assertIsNotNone(record['ink'], f"control: ink found in {record['case']}")

    def test_the_two_tooltips_of_the_report_hold_the_text_they_were_given(self):
        # control: the texts are the real ones (a path, and the description naming a .bin)
        by_case = {r['case']: r for r in self.records[1.0] if r['language'] == 'en'}
        self.assertIn('ggml-whisper-turbo-zhtw-r3.2-q8_0', by_case['browse_button_whispercpp_model_path']['text'])
        self.assertTrue(by_case['path_input_ct2_model_path']['text'].startswith('/home/user/'))

    def test_every_line_fits_the_content_width(self):
        for label, _scale, record in self.each():
            width = record['content'][0]
            for line in record['lines']:
                self.assertLessEqual(line['painted'], width * (1 + HINTING),
                                     f"{label}: {line['text']!r} is {line['painted']:.1f} px "
                                     f"wide in a {width:.1f} px box")

    def test_the_lines_fit_the_content_height(self):
        for label, _scale, record in self.each():
            self.assertLessEqual(record['lines_height'], record['content'][1] + 0.5, label)

    def test_the_rendered_ink_stays_inside_the_content_rectangle(self):
        for label, _scale, record in self.each():
            left, top, right, bottom = record['ink']
            width, height = record['content']
            self.assertGreaterEqual(left, -OVERHANG, label)
            self.assertGreaterEqual(top, -OVERHANG, label)
            self.assertLessEqual(right, width * (1 + HINTING) + OVERHANG, f'{label}: ink right {right:.1f} of {width:.1f}')
            self.assertLessEqual(bottom, height + OVERHANG, f'{label}: ink bottom {bottom:.1f} of {height:.1f}')

    def test_no_character_is_lost_or_added(self):
        for label, _scale, record in self.each():
            self.assertEqual(squeezed(''.join(line['text'] for line in record['lines'])),
                             squeezed(record['text']), label)

    def test_the_box_keeps_fomantics_max_width(self):
        for label, _scale, record in self.each():
            self.assertLessEqual(record['box_width'], record['max_width'] + 1, label)


class FitText(unittest.TestCase):
    """`fit_text` on its own: it touches only a text with a word wider than the popup."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self):
        from test_theme import themed
        themed(self)
        from whisperwriter.ui.widgets.tooltip_popup import fit_text
        self.fit = fit_text

    def test_a_text_without_a_wide_word_is_returned_as_it_is(self):
        for text in ('Does the thing', 'word ' * 25, '這是一段很長的中文說明，沒有空白。' * 4,
                     'two\nlines', ''):
            self.assertEqual(self.fit(text), text)

    def test_a_long_path_breaks_after_a_slash(self):
        # No '-' or '_' in the folders: a break is allowed after those too, and which separator
        # is the last one that fits a line depends on the font's widths (Lato is narrower).
        path = '/home/user/.local/share/whispermodels/' + 'alongmodelnameq8.bin'
        lines = self.fit(path + path).split('\n')
        self.assertGreater(len(lines), 1)
        self.assertEqual(''.join(lines), path + path)
        self.assertTrue(lines[0].endswith('/'), lines[0])

    def test_a_windows_path_breaks_after_a_backslash(self):
        path = 'C:\\Users\\user\\AppData\\Local\\whisper-models\\subfolder\\another\\ggml-model.bin'
        lines = self.fit(path).split('\n')
        self.assertGreater(len(lines), 1)
        self.assertEqual(''.join(lines), path)
        self.assertTrue(lines[0].endswith('\\'), lines[0])

    def test_a_string_with_no_separator_breaks_anywhere(self):
        word = 'abcdefghij' * 14
        lines = self.fit(word).split('\n')
        self.assertGreater(len(lines), 1)
        self.assertEqual(''.join(lines), word)

    def test_the_other_words_of_the_line_keep_the_wrapping_of_the_library(self):
        text = 'The model file ' + 'abcdefghij' * 14 + ' is loaded.'
        lines = self.fit(text).split('\n')
        self.assertEqual(lines[0], 'The model file')
        self.assertEqual(lines[-1].split()[-2:], ['is', 'loaded.'])


if __name__ == '__main__':
    unittest.main()
