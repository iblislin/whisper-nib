# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#234: the live preview settles without deleting and retyping.

Measured cause: in a continuous session the preview worker sends an EMPTY preview when the
recorder cuts a segment; the box dropped the grey words at once and, when the segment's text
arrived a moment later, typed the same words again in black. Now:

- the preview of a cut segment is HELD in the box until that segment's text arrives;
- the box animates like an editor's replace mode, then insert mode, in user-perceived characters
  (the maintainer's criterion, 2026-12-21): every common run of what it shows and the new text
  (the longest common prefix and suffix included) stays; each changed span, left to right, is
  overtyped in place for the positions both have, then the extra characters are inserted (what
  follows shifts right) or the leftover removed from the span's end (what follows closes up);
  settling (grey to the normal colour) recolours character by character, left to right, at the
  typing pace; with less motion every change is at once;
- an empty or shorter preview never closes the box during a take.

The recorded sequences (tests/fixtures/preview_emits/, made by tools/preview_emit_capture.py from
Common Voice clips) are replayed into a real RecIndicator by tools/preview_replay.py on a virtual
clock, and every step and tick is checked.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_preview_settling
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import unittest
from unittest import mock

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
from whisperwriter.ui import rec_indicator, transcript_box  # noqa: E402

FIXTURES = sorted(glob.glob(os.path.join(REPO, 'tests', 'fixtures', 'preview_emits', '*.json')))


def replayed(timeline, **kwargs):
    replay = preview_replay.Replay(timeline, **kwargs)
    try:
        replay.run()
        return replay.metrics(), replay
    finally:
        replay.close()


class A_RecordedSequences(unittest.TestCase):
    """Every recorded sequence, every step and tick of its replay."""

    def test_the_fixtures_are_there(self):
        names = {os.path.basename(path) for path in FIXTURES}
        self.assertTrue({'continuous.json', 'mixed_long.json', 'mixed_long_continuous.json'} <= names,
                        names)

    def check(self, path, **kwargs):
        metrics, replay = replayed(preview_replay.load(path), **kwargs)
        self.assertGreater(metrics['new'], 0, 'nothing appeared: the replay did not run')
        self.assertEqual(metrics['lost_settled'], 0, metrics)
        self.assertEqual(metrics['retyped'], 0, metrics)
        # round 3: the box closes once, at the end; animated, after the take's final text is whole
        # and settled (with less motion there is nothing to animate and it closes at once)
        ending = replay.ending()
        self.assertEqual(metrics['emptied'], 1, metrics)
        self.assertEqual(ending['closings'], [ending['states'] - 1], ending)
        self.assertTrue(ending['final'])
        if not kwargs.get('less_motion'):
            self.assertEqual(ending['last'].text, ending['final'])
            self.assertTrue(all(ending['last'].settled), ending['last'])
        return metrics, replay

    def test_every_fixture_ends_its_take(self):
        for path in FIXTURES:
            with self.subTest(os.path.basename(path)):
                kinds = [e['kind'] for e in preview_replay.load(path)['events']]
                self.assertIn('status', kinds)
                self.assertTrue({'result', 'session_end'} & set(kinds), kinds)

    def test_the_maintainers_case_one_piece_no_cut_hotkey_right_away(self):
        # #234 round 3 repro: one quick sentence, no pause for the VAD to cut, the hotkey at once.
        # Before: the take end's 'transcribing' dropped the only preview piece (the box closed at
        # 4.30 s) and the final text was typed again from the first character.
        for name in ('quick_take.json', 'quick_continuous.json'):
            with self.subTest(name):
                path = os.path.join(REPO, 'tests', 'fixtures', 'preview_emits', name)
                events = preview_replay.load(path)['events']
                self.assertEqual(sum(e['kind'] == 'preview' and bool(e['provisional'] or e['final'])
                                     for e in events), 1, 'one preview piece')
                self.assertFalse([e for e in events if e['kind'] == 'preview'
                                  and not (e['provisional'] or e['final'])], 'no VAD cut')
                metrics, replay = self.check(path)
                self.assertEqual(metrics['retyped'], 0, metrics)
                end_ms = min(e['t'] for e in events if e['kind'] == 'status') * 1000
                shown = [s.text for s in replay.states if s.ms >= end_ms and s.visible]
                self.assertTrue(shown and shown[0].startswith('出席人員可否增加為一百二十人'), shown[:1])

    def test_the_take_end_is_one_more_update(self):
        # the last preview on screen turns into the final text by steps, never via an empty box
        for path in FIXTURES:
            with self.subTest(os.path.basename(path)):
                _metrics, replay = self.check(path)
                events = preview_replay.load(path)['events']
                end_ms = min(e['t'] for e in events if e['kind'] == 'status') * 1000
                before = [s for s in replay.states if s.ms < end_ms]
                after = [s for s in replay.states if s.ms >= end_ms]
                self.assertTrue(before[-1].text, 'text on screen when the take ends')
                # every screen from the take's end to the closing one shows text
                self.assertTrue(all(s.text for s in after[:-1]), after)
                self.assertFalse(after[-1].visible)

    def test_replace_then_insert_and_nothing_else_moves_at_any_step(self):
        for path in FIXTURES:
            with self.subTest(os.path.basename(path)):
                metrics, replay = self.check(path)
                self.assertGreater(len(replay.steps), 0)
                self.assertEqual(replay.step_violations(), [])
                # every character that came onto the screen was overtyped or inserted, one a step
                self.assertEqual(metrics['typed'] + metrics['overtyped'], metrics['new'], metrics)

    def test_with_less_motion_every_change_is_at_once(self):
        for path in FIXTURES:
            with self.subTest(os.path.basename(path)):
                metrics, replay = self.check(path, less_motion=True)
                self.assertEqual(replay.steps, [])
                self.assertEqual(metrics['typed'], 0, metrics)


class B_TheMeasureSeesWhatItLooksFor(unittest.TestCase):
    """Positive controls: the measures count what they look for."""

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
        self.assertEqual(metrics['new'], 10, metrics)

    def test_insert_before_overtype_is_a_violation(self):
        real = transcript_box.plan_steps

        def insert_first(screen, graphemes, settled):
            steps = real(screen, graphemes, settled)
            return sorted(steps, key=lambda s: s[0] != 'insert')    # inserts jump the queue
        timeline = {'mode': 'take', 'seconds': 2.0, 'events': [
            {'t': 0.0, 'kind': 'preview', 'final': '', 'provisional': '我們明天去'},
            {'t': 1.0, 'kind': 'preview', 'final': '', 'provisional': '我們後天要再去'},
        ]}
        with mock.patch.object(transcript_box, 'plan_steps', insert_first):
            _metrics, replay = replayed(timeline)
        self.assertNotEqual(replay.step_violations(), [])
        _metrics, replay = replayed(timeline)
        self.assertEqual(replay.step_violations(), [])


class Indicator(unittest.TestCase):
    def setUp(self):
        from test_transcript_box import FakeScreen
        self.badge = rec_indicator.RecIndicator(
            compositor_probe=lambda: False, position_source=lambda: 'top',
            playful_source=lambda: False, transcript_font_source=lambda: 'label',
            transcript_typing_source=lambda: 20, opacity_source=lambda: 100)
        self.badge._screen_for_label = lambda: FakeScreen(QRect(0, 0, 1600, 900))
        self.box = self.badge.transcript_box()
        self.box._reduced_motion = lambda: False
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.box.hide)
        self.take = sp.begin_take()
        self.badge.updateStatus('recording')

    def type_all(self):
        while self.box.advance_typing():
            pass

    def frames(self):
        """Every screen until the plan is done: (text, settled mask), the first one now."""
        seen = [(self.box.shown_text(), self.box.settled_mask())]
        while self.box.advance_typing():
            seen.append((self.box.shown_text(), self.box.settled_mask()))
        return seen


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

    def test_settling_recolours_one_character_a_step_left_to_right(self):
        self.cut_segment()
        self.badge.set_session_text('第一句第二句')
        self.assertEqual([step[:2] for step in self.box.pending_steps()],
                         [('colour', 3), ('colour', 4), ('colour', 5)])
        self.assertEqual(self.frames(), [
            ('第一句第二句', [True, True, True, False, False, False]),
            ('第一句第二句', [True, True, True, True, False, False]),
            ('第一句第二句', [True, True, True, True, True, False]),
            ('第一句第二句', [True] * 6),
        ])

    def test_with_less_motion_the_colour_changes_at_once(self):
        self.box._reduced_motion = lambda: True
        self.cut_segment()
        self.badge.set_session_text('第一句第二句')
        self.assertEqual(self.box.settled_mask(), [True] * 6)
        self.assertFalse(self.box.typing_pending())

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
        self.assertTrue(self.box.isVisible())                    # round 3: kept for the result too
        self.badge.updateStatus('error')                         # a failed pass ends it
        self.assertFalse(self.box.isVisible())


class G_TheEndOfATakeIsOneMoreUpdate(Indicator):
    """#234 round 3: the preview on screen when a take ends stays, with the spinner, while the full
    pass runs, then becomes the final text by the same steps, settles, and the box closes."""

    def end_take(self, final, provisional):
        self.badge.set_preview(self.take, final, provisional)
        self.type_all()
        self.badge.updateStatus('transcribing')
        self.badge.updateStatus('idle')         # ResultThread: 'idle', then the result

    def test_one_take_the_preview_becomes_the_result_and_never_empties(self):
        self.end_take('今天天氣', '很好嗎')
        self.assertTrue(self.box.isVisible())
        self.assertTrue(self.box.recognising())
        self.assertEqual(self.box.shown_text(), '今天天氣很好嗎')
        self.badge.take_result('今天天氣真好嗎？')
        self.assertFalse(self.box.recognising())
        frames = self.frames()
        self.assertFalse(self.box.isVisible())          # closed after its last step
        texts = [text for text, _mask in frames]
        self.assertEqual(texts[0], '今天天氣很好嗎')
        self.assertTrue(all(text for text in texts))    # never empty on the way
        self.assertEqual(frames[-1], ('今天天氣真好嗎？', [True] * 8))
        self.assertIn('今天天氣真好嗎', texts)              # 很 overtyped by 真 in place, ？ inserted
        self.assertNotIn('', texts)

    def test_the_settling_goes_left_to_right_one_character_a_step(self):
        self.end_take('', '好的')
        self.badge.take_result('好的')
        self.assertEqual(self.frames(), [('好的', [False, False]), ('好的', [True, False]),
                                         ('好的', [True, True])])
        self.assertFalse(self.box.isVisible())

    def test_a_take_with_no_preview_shows_nothing_at_its_end(self):
        self.badge.updateStatus('transcribing')
        self.badge.updateStatus('idle')
        self.badge.take_result('好的')
        self.assertFalse(self.box.isVisible())

    def test_a_cancelled_take_closes_the_box(self):
        self.end_take('', '好的')
        self.badge.end_session_text()               # main.stop_result_thread
        self.assertFalse(self.box.isVisible())

    def test_a_new_take_during_the_settling_starts_clean(self):
        self.end_take('', '好的')
        self.badge.take_result('好的')
        self.badge.updateStatus('recording')
        self.assertFalse(self.box.isVisible())
        self.assertFalse(self.badge.finishing())

    def test_a_session_ends_with_its_last_segment_settling_then_closes(self):
        self.badge.set_session_text('第一句')
        self.type_all()
        self.badge.set_recognising(True)
        self.end_take('', '第二句')                 # the hotkey: the last segment is in flight
        self.assertEqual(self.box.shown_text(), '第一句第二句')
        self.badge.set_session_text('第一句第二句')
        self.badge.set_recognising(False)
        self.badge.end_session_text()               # the paste
        self.assertEqual(self.badge.session_text(), '')
        self.assertTrue(self.box.isVisible())
        frames = self.frames()
        self.assertEqual(frames[-1], ('第一句第二句', [True] * 6))
        self.assertFalse(self.box.isVisible())


class F_ReplaceModeThenInsertMode(Indicator):
    def place(self, text, provisional=''):
        self.box.place(text, self.box.font(), QRect(700, 0, 200, 40), False, QRect(0, 0, 1600, 900),
                       typing_ms=20, provisional=provisional)

    def shown(self, text, provisional=''):
        self.place(text, provisional)
        return [text for text, _mask in self.frames()]

    def test_a_longer_tail_is_overtyped_then_the_rest_inserted(self):
        self.shown('今天', '好')
        # the maintainer's example: 4 old characters corrected to 12: 4 overtyped, 8 inserted
        self.shown('今天', '甲乙丙丁')
        frames = self.shown('今天', 'ABCDEFGHIJKL')
        self.assertEqual(frames[:5], ['今天甲乙丙丁', '今天A乙丙丁', '今天AB丙丁', '今天ABC丁',
                                      '今天ABCD'])
        self.assertEqual(frames[5:], ['今天ABCD' + 'EFGHIJKL'[:n] for n in range(1, 9)])

    def test_a_shorter_tail_is_overtyped_then_the_leftover_removed_from_its_end(self):
        self.shown('今天', '甲乙丙丁')
        self.assertEqual(self.shown('今天', '子丑'),
                         ['今天甲乙丙丁', '今天子乙丙丁', '今天子丑丙丁', '今天子丑丙', '今天子丑'])

    def test_a_span_in_the_middle_moves_only_what_follows_it_by_the_count(self):
        self.shown('', '我們明天去台北玩')
        frames = self.shown('', '我們後天要去台北玩')     # 明 -> 後, then 要 inserted
        self.assertEqual(frames, ['我們明天去台北玩', '我們後天去台北玩', '我們後天要去台北玩'])
        for text in frames:
            self.assertTrue(text.startswith('我們'))
            self.assertTrue(text.endswith('去台北玩'))          # the suffix only shifted right
        frames = self.shown('', '我們天去台北玩')         # 後 and 要 removed, the suffix closes up
        self.assertEqual(frames, ['我們後天要去台北玩', '我們天要去台北玩', '我們天去台北玩'])

    def test_several_spans_go_left_to_right(self):
        self.shown('', '甲乙丙丁戊己')
        frames = self.shown('', '甲X丙丁Y己')
        self.assertEqual(frames, ['甲乙丙丁戊己', '甲X丙丁戊己', '甲X丙丁Y己'])

    def test_graphemes_not_code_points(self):
        self.shown('', 'a\U0001F44D\U0001F3FDb')
        frames = self.shown('', 'a\U0001F44Ec')
        self.assertEqual(frames, ['a\U0001F44D\U0001F3FDb', 'a\U0001F44Eb', 'a\U0001F44Ec'])

    def test_a_provisional_character_that_becomes_final_only_changes_colour(self):
        self.shown('今天', '好')
        self.place('今天好', '')
        self.assertEqual(self.box.pending_steps(), [('colour', 2, True)])
        self.assertEqual(self.frames(), [('今天好', [True, True, False]), ('今天好', [True] * 3)])

    def test_grey_stretches_need_not_be_at_the_end(self):
        self.box.place('甲乙丙丁', self.box.font(), QRect(700, 0, 200, 40), False,
                       QRect(0, 0, 1600, 900), typing_ms=0, grey=[(1, 3)])
        self.assertEqual(self.box.line_runs(0), [('甲', False), ('乙丙', True), ('丁', False)])
        self.assertEqual(self.box.provisional(), '乙丙')


if __name__ == '__main__':
    unittest.main(verbosity=2)
