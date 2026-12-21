# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#234: the live preview settles without deleting and retyping.

Measured cause: in a continuous session the preview worker sends an EMPTY preview when the
recorder cuts a segment; the box dropped the grey words at once and, when the segment's text
arrived a moment later, typed the same words again in black. Now:

- the preview of a cut segment is HELD in the box until that segment's text arrives, so settling
  is a colour change of characters that stay where they are (a DURATION_FAST_MS fade, at once with
  less motion);
- the box keeps the longest common prefix of what it shows and the new text, replaces a changed
  tail in place (the old characters fade out where they were) and types only what is new;
- an empty or shorter preview never closes the box during a take.

The recorded sequences (tests/fixtures/preview_emits/, made by tools/preview_emit_capture.py from
Common Voice clips) are replayed into a real RecIndicator by tools/preview_replay.py on a virtual
clock, and every tick is checked.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_preview_settling
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import preview_replay  # noqa: E402
from whisperwriter import streaming_partials as sp  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.tokens import DURATION_FAST_MS  # noqa: E402

FIXTURES = sorted(glob.glob(os.path.join(REPO, 'tests', 'fixtures', 'preview_emits', '*.json')))


def replayed(timeline, **kwargs):
    replay = preview_replay.Replay(timeline, **kwargs)
    try:
        replay.run()
        return replay.metrics(), replay
    finally:
        replay.close()


class A_RecordedSequences(unittest.TestCase):
    """Every recorded sequence, every tick of its replay."""

    def test_the_fixtures_are_there(self):
        names = {os.path.basename(path) for path in FIXTURES}
        self.assertTrue({'continuous.json', 'mixed_long.json', 'mixed_long_continuous.json'} <= names,
                        names)

    def check(self, path, **kwargs):
        metrics, replay = replayed(preview_replay.load(path), **kwargs)
        self.assertGreater(metrics['new'], 0, 'nothing appeared: the replay did not run')
        self.assertEqual(metrics['lost_settled'], 0, metrics)
        self.assertEqual(metrics['retyped'], 0, metrics)
        self.assertEqual(metrics['typed'], metrics['new'], metrics)
        self.assertEqual(metrics['emptied'], 0, metrics)
        self.assertTrue(replay.states[-1].visible)

    def test_no_settled_character_leaves_and_nothing_is_typed_twice(self):
        for path in FIXTURES:
            with self.subTest(os.path.basename(path)):
                self.check(path)

    def test_the_same_with_less_motion(self):
        for path in FIXTURES:
            with self.subTest(os.path.basename(path)):
                self.check(path, less_motion=True)


class B_TheMeasureSeesWhatItLooksFor(unittest.TestCase):
    """Positive control: a sequence that deletes settled text, empties the box and retypes is
    counted as such (the old box did this to every cut segment)."""

    def test_a_deletion_and_a_retype_are_counted(self):
        timeline = {'mode': 'continuous', 'seconds': 3.0, 'events': [
            {'t': 0.0, 'kind': 'session', 'text': '今天天氣好'},
            {'t': 1.0, 'kind': 'session', 'text': ''},
            {'t': 2.0, 'kind': 'session', 'text': '今天天氣好'},
        ]}
        metrics, _replay = replayed(timeline)
        self.assertGreaterEqual(metrics['lost_settled'], 5, metrics)
        self.assertGreaterEqual(metrics['emptied'], 1, metrics)
        self.assertEqual(metrics['retyped'], 5, metrics)
        self.assertEqual(metrics['new'], 5, metrics)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Indicator(unittest.TestCase):
    def setUp(self):
        from test_transcript_box import FakeScreen
        self.clock = Clock()
        self.badge = rec_indicator.RecIndicator(
            compositor_probe=lambda: False, position_source=lambda: 'top',
            playful_source=lambda: False, transcript_font_source=lambda: 'label',
            transcript_typing_source=lambda: 20, opacity_source=lambda: 100)
        self.badge._screen_for_label = lambda: FakeScreen(QRect(0, 0, 1600, 900))
        self.box = self.badge.transcript_box()
        self.box._clock = self.clock
        self.box._reduced_motion = lambda: False
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.box.hide)
        self.take = sp.begin_take()
        self.badge.updateStatus('recording')

    def type_all(self):
        while self.box.advance_typing():
            pass


class C_SettlingIsAColourChange(Indicator):
    def cut_segment(self):
        self.badge.set_session_text('第一句')
        self.type_all()
        self.badge.set_recognising(True)
        self.badge.set_preview(self.take, '', '第二句')
        self.type_all()
        self.badge.set_preview(self.take, '', '')       # the recorder cut the segment

    def test_a_cut_segments_preview_stays_until_its_text_arrives(self):
        self.cut_segment()
        self.assertEqual(self.box.shown_text(), '第一句第二句')
        self.assertEqual(self.box.provisional(), '第二句')
        self.assertEqual(self.badge.held_previews(), [('', '第二句')])
        self.badge.set_session_text('第一句第二句')
        self.assertEqual(self.badge.held_previews(), [])
        self.assertEqual(self.box.shown_text(), '第一句第二句')       # nothing retyped
        self.assertFalse(self.box.typing_pending())

    def test_the_settling_characters_fade_to_the_normal_colour(self):
        self.cut_segment()
        self.badge.set_session_text('第一句第二句')
        self.assertEqual(self.box.settled_weights()[3:], [0.0, 0.0, 0.0])
        self.assertTrue(self.box._fade_timer.isActive())
        self.clock.now += DURATION_FAST_MS / 2000.0
        middle = self.box.settled_weights()[3:]
        self.assertTrue(all(0.0 < w < 1.0 for w in middle), middle)
        self.clock.now += DURATION_FAST_MS / 2000.0
        self.assertEqual(self.box.settled_weights(), [1.0] * 6)
        self.assertFalse(self.box.fading())

    def test_with_less_motion_the_colour_changes_at_once(self):
        self.box._reduced_motion = lambda: True
        self.cut_segment()
        self.badge.set_session_text('第一句第二句')
        self.assertEqual(self.box.settled_weights(), [1.0] * 6)
        self.assertIsNone(self.box._ghost)

    def test_no_segment_in_flight_lets_the_held_preview_go(self):
        self.cut_segment()
        self.badge.set_recognising(False)
        self.assertEqual(self.badge.held_previews(), [])
        self.assertEqual(self.box.text(), '第一句')


class D_TheEmptyPreviewRace(Indicator):
    """The cut (spinner count) and the worker's empty preview come from two threads."""

    def test_an_empty_preview_before_the_cut_is_kept_once_the_cut_arrives(self):
        self.badge.set_session_text('第一句')
        self.badge.set_preview(self.take, '', '第二句')
        self.badge.set_preview(self.take, '', '')
        self.assertTrue(self.badge._held_check.isActive())
        self.badge.set_recognising(True)
        self.badge._check_held()
        self.assertEqual(self.badge.held_previews(), [('', '第二句')])

    def test_an_empty_preview_after_its_text_arrived_goes_after_the_check(self):
        self.badge.set_session_text('第一句')
        self.badge.set_preview(self.take, '', '第一句')
        self.badge.set_preview(self.take, '', '')
        self.assertEqual(self.badge.held_previews(), [('', '第一句')])
        self.badge._check_held()
        self.assertEqual(self.badge.held_previews(), [])
        self.assertEqual(self.box.text(), '第一句')


class E_OneTakeNeverEmpties(Indicator):
    def test_an_empty_or_shorter_preview_keeps_the_box_open_until_the_take_ends(self):
        self.badge.set_preview(self.take, '今天', '天氣很好')
        self.type_all()
        self.badge.set_preview(self.take, '今天', '')
        self.assertTrue(self.box.isVisible())
        self.badge.set_preview(self.take, '', '')
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.text(), '今天')
        self.assertFalse(self.badge._held_check.isActive())     # no session text: kept for the take
        self.badge.updateStatus('transcribing')
        self.assertFalse(self.box.isVisible())


class F_OnlyWhatChangedMoves(Indicator):
    def place(self, text, provisional=''):
        self.box.place(text, self.box.font(), QRect(700, 0, 200, 40), False, QRect(0, 0, 1600, 900),
                       typing_ms=20, provisional=provisional)

    def test_the_common_prefix_stays_and_a_changed_tail_is_replaced_in_place(self):
        self.place('今天', '好')
        self.type_all()
        self.place('今天', '壞了')
        self.assertEqual(self.box.shown_text(), '今天壞')         # replaced at once where '好' was
        self.assertTrue(self.box.typing_pending())                # only '了' is new
        self.assertEqual(self.box._ghost[:2], ('好', 2))
        self.assertEqual(self.box.ghost_position()[0], 0)
        self.box.advance_typing()
        self.assertEqual(self.box.shown_text(), '今天壞了')
        self.clock.now += DURATION_FAST_MS / 1000.0
        self.assertFalse(self.box.fading())

    def test_a_provisional_character_that_becomes_final_only_changes_colour(self):
        self.place('今天', '好')
        self.type_all()
        self.place('今天好', '')
        self.assertEqual(self.box.shown_text(), '今天好')
        self.assertFalse(self.box.typing_pending())
        self.assertIsNone(self.box._ghost)
        self.assertEqual(self.box.settled_weights()[2], 0.0)
        self.clock.now += DURATION_FAST_MS / 1000.0
        self.assertEqual(self.box.settled_weights()[2], 1.0)

    def test_grey_stretches_need_not_be_at_the_end(self):
        self.box.place('甲乙丙丁', self.box.font(), QRect(700, 0, 200, 40), False,
                       QRect(0, 0, 1600, 900), typing_ms=0, grey=[(1, 3)])
        self.assertEqual(self.box.line_runs(0), [('甲', False), ('乙丙', True), ('丁', False)])
        self.assertEqual(self.box.provisional(), '乙丙')


if __name__ == '__main__':
    unittest.main(verbosity=2)
