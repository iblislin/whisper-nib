# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 18: WhisperWriter's own animation durations come from one scale, and the scale is
written down where the next contributor looks (the UI rules and the theme doc). Item 17's
scroll rule is pinned here too.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_duration_scale
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.semantic_qt import tokens  # noqa: E402

SCALE = {'DURATION_FAST_MS': 300, 'DURATION_BASE_MS': 600, 'DURATION_SLOW_MS': 1200,
         'DURATION_EXTRA_SLOW_MS': 2400}


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class DurationScale(unittest.TestCase):
    def test_the_four_steps_have_the_agreed_values(self):
        for name, value in SCALE.items():
            self.assertEqual(getattr(tokens, name, None), value, name)

    def test_the_steps_are_ascending(self):
        values = [getattr(tokens, name) for name in SCALE]
        self.assertEqual(values, sorted(set(values)))

    def test_the_recording_pulse_uses_the_extra_slow_step(self):
        self.assertEqual(tokens.PULSE_MS, tokens.DURATION_EXTRA_SLOW_MS)
        from whisperwriter.ui import rec_indicator
        self.assertEqual(rec_indicator.PULSE_MS, 2400)

    def test_the_tokens_say_the_scale_is_ours_not_fomantic_s(self):
        source = read('src', 'whisperwriter', 'ui', 'tokens.py')
        start = source.index('DURATION_FAST_MS')
        self.assertIn("WhisperWriter's own", source[max(0, start - 600):start])

    def test_the_scale_is_recorded_in_the_rules_and_the_theme_doc(self):
        for parts in (('.claude', 'rules', 'ui-design.md'), ('docs', 'ui-theme.md')):
            text = read(*parts)
            for name in SCALE:
                self.assertTrue(name in text, (parts[-1], name))   # (assertIn would print the file)


class ScrollRule(unittest.TestCase):
    def test_rules_keep_the_qt_default_wheel_without_smooth_scroll(self):
        text = read('.claude', 'rules', 'ui-design.md')
        at = text.index('smooth-scroll')
        self.assertIn('2026-12-06', text[at - 400:at + 400])


if __name__ == '__main__':
    unittest.main()
