# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#55: a structured tooltip (paragraphs, a bulleted list, the option list of a setting) fits its
popup and the popup fits its window, at screen scales 1.0 and 1.5, in English and zh-TW, in a
wide window and in one of the form's minimum width (where Fomantic's `wide` popup is its 250 px
one).

The popups are rendered in a child process per screen scale (a screen's ratio is fixed per
process; tests/fixtures/tip_list_probe.py). Per tooltip this checks: the popup's border box
lies inside the window; the box keeps Fomantic's max-width; the blocks are laid top to bottom
without overlap and inside the body; every line of a paragraph fits the block; a real render's
ink (text, bullets) lies inside the body rectangle; no character of a paragraph is lost.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tooltip_lists_layout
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

SCALES = (1.0, 1.5)
CASES = ('line_breaks', 'bullet_list', 'option_list_recording_mode', 'option_list_compute_type',
         'description_bullets_hotwords', 'description_bullets_max_duration')
# Painted text is a little narrower than the hinted advances the popup lays out with (up to 3 %
# measured by tests/test_tooltip_wrap.py); glyph ink overhangs its advance box by a pixel or two.
HINTING = 0.03
OVERHANG = 2.0
# The one tooltip that has no room: the hotwords' (three paragraphs and two bullets, about 550 px
# tall in the 250 px popup) in a window that is 580 px high. No position fits it, so it is the
# themed QToolTip, as every tooltip that does not fit has always been (tests/test_tooltip_popup.py).
NO_ROOM = {('description_bullets_hotwords', 'en', 'narrow')}


def render(scale):
    env = dict(os.environ, QT_SCALE_FACTOR=str(scale), QT_QPA_PLATFORM='offscreen')
    script = os.path.join(REPO, 'tests', 'fixtures', 'tip_list_probe.py')
    done = subprocess.run([sys.executable, '-I', script, REPO], env=env, capture_output=True,
                          text=True, timeout=400)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout.strip().splitlines()[-1])


def squeezed(text):
    return ''.join(text.split())


class StructuredTooltipsFit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = {scale: render(scale) for scale in SCALES}

    def each(self):
        for scale, records in self.records.items():
            for record in records:
                key = (record['case'], record['language'], record['window_kind'])
                if key in NO_ROOM:
                    continue
                yield f"{record['case']} / {record['language']} / {record['window_kind']} / x{scale}", \
                    scale, record

    def test_the_probe_shows_every_tooltip_in_both_languages_and_both_windows(self):
        # control: a record with no popup, a missing one, or one at the wrong scale would make
        # every other assertion vacuous
        for scale, records in self.records.items():
            self.assertEqual(
                sorted((r['case'], r['language'], r['window_kind']) for r in records),
                sorted((c, lang, kind) for c in CASES for lang in ('en', 'zh_TW')
                       for kind in ('wide', 'narrow')))
            for record in records:
                key = (record['case'], record['language'], record['window_kind'])
                self.assertEqual(record['popups'], 0 if key in NO_ROOM else 1, key)
                if record['popups']:
                    self.assertEqual(record['dpr'], scale, key)
                    self.assertIsNotNone(record['ink'], f'control: ink found in {key}')
                    self.assertGreater(len(record['blocks']), 1, key)

    def test_a_list_is_drawn_by_the_cases_that_have_one(self):
        # control: the list cases really hold a fomantic-qt List (and the line-break case none)
        for label, _scale, record in self.each():
            kinds = [b['kind'] for b in record['blocks']]
            if record['case'] == 'line_breaks':
                self.assertEqual(kinds, ['p', 'p', 'p'], label)
            else:
                self.assertIn('ul', kinds, label)

    def test_the_popup_lies_inside_its_window(self):
        for label, _scale, record in self.each():
            left, top, width, height = record['box']
            window_width, window_height = record['window']
            self.assertGreaterEqual(left, -1, label)
            self.assertGreaterEqual(top, -1, label)
            self.assertLessEqual(left + width, window_width + 1, label)
            self.assertLessEqual(top + height, window_height + 1, label)

    def test_the_box_keeps_fomantics_max_width(self):
        for label, _scale, record in self.each():
            self.assertLessEqual(record['box'][2], record['max_width'] + 1, label)

    def test_the_blocks_are_stacked_inside_the_body_without_overlap(self):
        for label, _scale, record in self.each():
            body_width, body_height = record['body']
            previous_bottom = -1
            for block in record['blocks']:
                x, y, width, height = block['geometry']
                self.assertGreaterEqual(y, previous_bottom, label)
                self.assertLessEqual(x + width, body_width + 1, label)
                self.assertLessEqual(y + height, body_height + 1, label)
                previous_bottom = y + height

    def test_every_line_of_a_paragraph_fits_its_block(self):
        for label, _scale, record in self.each():
            for block in record['blocks']:
                if block['kind'] != 'p':
                    continue
                width = block['geometry'][2]
                for line in block['lines']:
                    self.assertLessEqual(line['advance'], width * (1 + HINTING),
                                         f"{label}: {line['text']!r}")

    def test_the_rendered_ink_stays_inside_the_body(self):
        for label, _scale, record in self.each():
            left, top, right, bottom = record['ink']
            width, height = record['body']
            self.assertGreaterEqual(left, -OVERHANG, label)
            self.assertGreaterEqual(top, -OVERHANG, label)
            self.assertLessEqual(right, width * (1 + HINTING) + OVERHANG,
                                 f'{label}: ink right {right:.1f} of {width:.1f}')
            self.assertLessEqual(bottom, height + OVERHANG,
                                 f'{label}: ink bottom {bottom:.1f} of {height:.1f}')

    def test_no_character_of_a_paragraph_is_lost_or_added(self):
        checked = 0
        for label, _scale, record in self.each():
            if record['case'] != 'line_breaks':
                continue
            shown = ''.join(line['text'] for block in record['blocks'] if block['kind'] == 'p'
                            for line in block['lines'])
            self.assertEqual(squeezed(shown), squeezed(record['text']), label)
            checked += 1
        self.assertGreater(checked, 4)


if __name__ == '__main__':
    unittest.main()
