# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#242: in the correction box, a double click on a wrong word or a selection made with the mouse opens
a numbered list of candidates; picking one replaces the selection, and the submission records the
pick (its rank, how it sounds, what ordered the list) in corrections.jsonl next to the edit. The box
keeps the keyboard all the time, so whoever wants to type just types.

Synthetic recordings and a test dictionary only; no real dictation text.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_candidate_popup
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QInputMethodEvent, QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import learned_corrections  # noqa: E402
from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.ui.correction_popup import CorrectionPopup  # noqa: E402
from whisperwriter.ui.widgets.candidate_popup import CandidatePopup  # noqa: E402
from wait_support import assert_within  # noqa: E402
from test_correction_popup import FakeStream, read_jsonl, write_wav  # noqa: E402
from test_homophone_candidates import CEDICT_LINES, FakeRanker  # noqa: E402

WAV = '20261023-101500-123.wav'
OLDER = '20261023-101400-123.wav'
DRAFT = '我覺得問提不好'
FIXED = '我覺得問題不好'


def engine(liked=('問題',), learned=None):
    return hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(CEDICT_LINES)),
                              lambda: FakeRanker(liked), learned)


def player():
    return AudioPlayer(stream_factory=lambda samplerate, channels, callback: FakeStream(
        samplerate, channels, callback))


class Case(unittest.TestCase):
    draft = DRAFT

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.tmp
        with open(os.path.join(self.tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
            f.write(f'{OLDER}\t1.50\t我好 \n{WAV}\t1.50\t{self.draft} \n')
        for wav in (WAV, OLDER):
            write_wav(os.path.join(self.tmp, wav))
        self.state = cpn.CorrectionState()
        self.build()
        self.edit = self.panel.edit
        self.state.reload()
        self.panel.list.setCurrentRow(0)
        self.window.activateWindow()
        self.edit.setFocus()
        assert_within(self, self.edit.hasFocus, 'the box has the keyboard')
        self.assertEqual(self.edit.toPlainText(), self.draft)

    def build(self):
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=player(), candidates=self.make_engine())
        self.window = self.panel
        self.window.resize(700, 700)
        self.window.show()

    def make_engine(self):
        return engine()

    def tearDown(self):
        # the worker answers nothing more into the next test (tests-waiting.md rule 5)
        self.settle()
        self.window.close()
        self.window.deleteLater()
        QApplication.processEvents()
        os.environ.pop(cpn.RECORDINGS_DIR_ENV, None)
        self._tmp.cleanup()

    def settle(self):
        """Every request made so far has been answered, and the answer has been looked at."""
        QApplication.processEvents()        # the mouse's own zero timer
        QApplication.processEvents()
        cpn._candidate_pool().submit(lambda: None).result(10)
        QApplication.processEvents()
        QApplication.processEvents()

    # -- what the user does ------------------------------------------------------------------

    def point(self, position):
        """The middle of the character at `position`."""
        rects = []
        for at in (position, position + 1):
            cursor = QTextCursor(self.edit.document())
            cursor.setPosition(at)
            rects.append(self.edit.cursorRect(cursor))
        return QPoint((rects[0].left() + rects[1].left()) // 2, rects[0].center().y())

    def double_click(self, position):
        # what the platform sends: press, release, double click, release
        view, point = self.edit.viewport(), self.point(position)
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, point)
        QTest.mouseDClick(view, Qt.LeftButton, Qt.NoModifier, point)
        QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, point)

    def drag(self, start, end):
        view = self.edit.viewport()
        step = QPoint(self.point(start + 1).x() - self.point(start).x(), 0) / 2
        QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, self.point(start) - step)
        QTest.mouseMove(view, self.point(end - 1) + step)
        QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, self.point(end - 1) + step)

    def key(self, key, modifiers=Qt.NoModifier):
        QTest.keyClick(self.edit, key, modifiers)

    def select(self, start, end):
        cursor = self.edit.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        self.edit.setTextCursor(cursor)

    # -- what the user sees -------------------------------------------------------------------

    def is_open(self):
        popup = self.panel.candidate_popup
        return popup is not None and popup.is_open() and popup.count() > 0

    def list_open(self):
        assert_within(self, self.is_open, 'the list opens')
        return self.panel.candidate_popup

    def selected(self):
        return self.edit.textCursor().selectedText()

    def rows(self, name='corrections.jsonl'):
        return read_jsonl(os.path.join(self.tmp, name))


class Opening(Case):
    def test_a_double_click_selects_the_word_and_opens_its_list(self):
        for position in (3, 4):
            self.double_click(position)
            popup = self.list_open()
            self.assertEqual(self.selected(), '問提')
            self.assertEqual(popup.rows()[0], ('問題', cpn.tr('same sound')))
            self.assertEqual(popup.active(), 0)
            self.assertTrue(self.edit.hasFocus(), 'the box keeps the keyboard')
            self.key(Qt.Key_Escape)

    def test_a_dragged_selection_opens_its_list(self):
        self.drag(3, 5)
        self.assertEqual(self.selected(), '問提')
        self.assertEqual(self.list_open().rows()[0][0], '問題')

    def test_a_selection_one_character_too_long_keeps_that_character(self):
        self.drag(2, 5)
        self.assertEqual(self.list_open().rows()[0][0], '得問題')
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), FIXED)

    def test_a_single_click_opens_nothing(self):
        QTest.mouseClick(self.edit.viewport(), Qt.LeftButton, Qt.NoModifier, self.point(4))
        self.settle()
        self.assertFalse(self.is_open())
        self.double_click(4)        # positive control
        self.list_open()

    def test_the_menu_key_asks_for_the_selection_or_the_word_at_the_caret(self):
        for start, end in ((3, 5), (4, 4)):
            self.select(start, end)
            QApplication.sendEvent(self.edit, QContextMenuEvent(
                QContextMenuEvent.Keyboard, QPoint(1, 1), self.edit.mapToGlobal(QPoint(1, 1))))
            self.assertEqual(self.list_open().rows()[0][0], '問題')
            self.assertEqual(self.selected(), '問提')
            self.key(Qt.Key_Escape)

    def test_a_word_without_candidates_is_selected_for_typing(self):
        self.edit.setPlainText('我覺得hello不好')
        self.double_click(4)
        self.settle()
        self.assertFalse(self.is_open())
        self.assertEqual(self.selected(), 'hello')
        self.edit.setPlainText('我覺得好好')     # 好: no other word sounds like it here
        self.double_click(3)
        self.settle()
        self.assertFalse(self.is_open())
        self.assertEqual(self.selected(), '好', 'the character, not the whole run of them')

    def test_an_emoji_before_the_word_does_not_shift_the_selection(self):
        self.edit.setPlainText('\U0001f600' + DRAFT)
        self.double_click(6)        # 提: Qt counts the emoji as two
        self.list_open()
        self.assertEqual(self.selected(), '問提')
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), '\U0001f600' + FIXED)


class Picking(Case):
    def setUp(self):
        super().setUp()
        self.double_click(4)
        self.popup = self.list_open()

    def test_a_digit_picks_closes_and_leaves_the_caret_behind_the_word(self):
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), FIXED)
        self.assertFalse(self.is_open())
        self.assertEqual(self.edit.textCursor().position(), 5)
        self.assertFalse(self.edit.textCursor().hasSelection())
        self.assertTrue(self.edit.hasFocus())

    def test_the_other_digits_the_keypad_and_alt(self):
        second = self.popup.rows()[1][0]
        for key, modifiers in ((Qt.Key_2, Qt.NoModifier), (Qt.Key_2, Qt.KeypadModifier),
                               (Qt.Key_2, Qt.AltModifier)):
            self.key(key, modifiers)
            self.assertEqual(self.edit.toPlainText(), f'我覺得{second}不好')
            self.edit.undo()
            self.double_click(4)
            self.list_open()

    def test_enter_takes_the_highlighted_row_and_the_next_enter_submits(self):
        self.key(Qt.Key_Return)
        self.assertEqual(self.edit.toPlainText(), FIXED)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'corrections.jsonl')),
                         'the first Enter submits nothing')
        self.key(Qt.Key_Return)
        self.assertEqual(self.rows()[-1]['corrected'], FIXED)

    def test_up_and_down_move_the_highlight_round_the_ends(self):
        count = self.popup.count()
        self.assertGreater(count, 1)
        self.key(Qt.Key_Up)
        self.assertEqual(self.popup.active(), count - 1)
        self.key(Qt.Key_Down)
        self.key(Qt.Key_Down)
        self.assertEqual(self.popup.active(), 1)
        second = self.popup.rows()[1][0]
        self.key(Qt.Key_Enter, Qt.KeypadModifier)
        self.assertEqual(self.edit.toPlainText(), f'我覺得{second}不好')

    def test_a_click_on_a_row_picks_it(self):
        assert_within(self, lambda: self.popup.phase() == 'shown', 'the list has come in')
        second = self.popup.rows()[1][0]
        rows = self.popup.widget()
        QTest.mouseClick(rows, Qt.LeftButton, Qt.NoModifier, rows.row_rect(1).center())
        self.assertEqual(self.edit.toPlainText(), f'我覺得{second}不好')
        self.assertTrue(self.edit.hasFocus())
        self.assertFalse(self.is_open())

    def test_one_undo_takes_the_pick_back_and_out_of_the_record(self):
        self.key(Qt.Key_1)
        self.edit.undo()
        self.assertEqual(self.edit.toPlainText(), DRAFT)
        self.edit.setPlainText('我覺得問題很好')
        self.panel.submit()
        self.assertNotIn('choices', self.rows()[-1])


class TypingGoesOn(Case):
    def setUp(self):
        super().setUp()
        self.double_click(4)
        self.popup = self.list_open()

    def test_typing_replaces_the_selection_and_closes_the_list(self):
        QTest.keyClicks(self.edit, 'ab')
        self.assertEqual(self.edit.toPlainText(), '我覺得ab不好')
        self.assertFalse(self.is_open())

    def test_an_input_method_replaces_the_selection_and_closes_the_list(self):
        QApplication.sendEvent(self.edit, QInputMethodEvent('ㄨ', []))
        self.assertFalse(self.is_open(), 'a composition has begun')
        commit = QInputMethodEvent()
        commit.setCommitString('文題')
        QApplication.sendEvent(self.edit, commit)
        self.assertEqual(self.edit.toPlainText(), '我覺得文題不好')

    def test_a_digit_beyond_the_list_is_typed(self):
        self.assertLess(self.popup.count(), 9)
        self.key(Qt.Key_9)
        self.assertEqual(self.edit.toPlainText(), '我覺得9不好')

    def test_escape_closes_the_list_and_keeps_the_selection(self):
        self.key(Qt.Key_Escape)
        self.assertFalse(self.is_open())
        self.assertEqual(self.selected(), '問提')
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), '我覺得1不好', 'digits are text again')

    def test_shift_enter_submits_the_text_as_it_is(self):
        self.key(Qt.Key_Return, Qt.ShiftModifier)
        self.assertFalse(self.is_open())
        self.assertEqual(self.rows()[-1]['action'], 'accept')

    def test_shift_and_an_arrow_change_the_word_and_the_list_follows(self):
        self.key(Qt.Key_Left, Qt.ShiftModifier)
        self.assertEqual(self.selected(), '問')
        self.key(Qt.Key_1)
        self.assertIn(self.edit.toPlainText(), (DRAFT,), 'the old rows cannot be picked any more')
        assert_within(self, lambda: '問題' not in [t for t, _ in self.popup.rows()]
                      or not self.is_open(), 'the list is about 問 alone')

    def test_a_click_elsewhere_lets_go_of_the_selection_and_the_list(self):
        QTest.mouseClick(self.edit.viewport(), Qt.LeftButton, Qt.NoModifier, self.point(1))
        self.settle()
        self.assertFalse(self.is_open())
        self.assertFalse(self.edit.textCursor().hasSelection())

    def test_a_click_outside_the_box_closes_the_list(self):
        QTest.mousePress(self.panel.timeline, Qt.LeftButton, Qt.NoModifier, QPoint(2, 2))
        self.assertFalse(self.is_open())
        QTest.mouseRelease(self.panel.timeline, Qt.LeftButton, Qt.NoModifier, QPoint(2, 2))

    def test_the_keyboard_leaving_the_box_closes_the_list(self):
        self.key(Qt.Key_Tab)
        self.assertTrue(self.panel.list.hasFocus())
        self.assertFalse(self.is_open())

    def test_another_row_and_a_hidden_window_close_the_list(self):
        self.key(Qt.Key_Down, Qt.AltModifier)
        self.assertEqual(self.edit.toPlainText(), '我好')
        self.assertFalse(self.is_open())
        self.key(Qt.Key_Up, Qt.AltModifier)
        self.double_click(4)
        self.list_open()
        self.panel.hide()
        self.assertFalse(self.is_open())


class TwoErrors(Case):
    draft = '四問提不好'

    def make_engine(self):
        return engine(liked=('問題', '是'))

    def test_two_errors_are_two_double_clicks_and_two_digits(self):
        self.double_click(0)
        self.list_open()
        self.key(Qt.Key_1)
        self.double_click(2)
        assert_within(self, lambda: self.is_open() and self.selected() == '問提', 'the next list')
        self.key(Qt.Key_1)
        self.key(Qt.Key_Return)
        row = self.rows()[-1]
        self.assertEqual(row['corrected'], '是問題不好')
        self.assertEqual([c['new'] for c in row['choices']], ['是', '問題'])


class Recording(Case):
    CHOICE = {'kind': 'candidate', 'start': 3, 'end': 5, 'old': '問提', 'new': '問題', 'rank': 1,
              'sound': 'homophone', 'change': 'same', 'learned': False, 'source': 'cedict+fake'}

    def pick(self):
        self.double_click(4)
        shown = self.list_open().count()
        self.key(Qt.Key_1)
        return shown

    def assert_recorded(self, shown):
        row = self.rows()[-1]
        self.assertEqual((row['action'], row['corrected']), ('edit', FIXED))
        (choice,) = row['choices']
        self.assertEqual({k: choice[k] for k in self.CHOICE}, self.CHOICE)
        self.assertEqual(choice['shown'], shown)

    def test_a_submission_records_the_pick(self):
        shown = self.pick()
        self.key(Qt.Key_Return)
        self.assert_recorded(shown)

    def test_the_label_button_records_it_too(self):
        shown = self.pick()
        self.panel.label_only()
        self.assert_recorded(shown)

    def test_the_other_view_records_it_when_that_one_submits(self):
        other = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                    player=player(), candidates=False)
        self.addCleanup(other.deleteLater)
        other.show()
        other.show_history()
        self.window.activateWindow()
        assert_within(self, self.edit.hasFocus, 'the first view has the keyboard again')
        shown = self.pick()
        self.assertEqual(other.edit.toPlainText(), FIXED)
        other.submit()
        self.assert_recorded(shown)

    def test_a_label_that_could_not_be_written_keeps_the_pick_for_the_next_try(self):
        shown = self.pick()
        with mock.patch.object(cpn, 'record_edit', side_effect=OSError('disk full')):
            self.panel.label_only()
        self.panel.label_only()
        self.assert_recorded(shown)

    def test_an_edit_without_a_pick_has_no_choices_field(self):
        self.edit.setPlainText('我覺得問題很好')
        self.panel.submit()
        self.assertEqual(self.rows()[-1]['action'], 'edit')
        self.assertNotIn('choices', self.rows()[-1])


class LearnsFromTheUser(Case):
    def make_engine(self):
        return engine(liked=(), learned=learned_corrections.LearnedFile(cpn.recordings_dir).get)

    def test_a_submitted_correction_leads_the_next_list_and_says_so(self):
        self.double_click(4)
        self.assertEqual(self.list_open().rows()[0][0], '問題')
        self.key(Qt.Key_Escape)
        cpn.append_jsonl('corrections.jsonl', {
            'wav': OLDER, 'draft': '好問提', 'corrected': '好文體', 'action': 'edit',
            'ts': cpn.utc_ts()})
        self.double_click(4)
        assert_within(self, lambda: self.is_open() and self.panel.candidate_popup.rows()[0]
                      == ('文體', cpn.tr('corrected before')), 'the correction leads the list')


class SlowAnswers(Case):
    """An answer for a text or a selection that was changed while the worker looked is dropped."""

    def make_engine(self):
        self.release = threading.Event()
        self.started = threading.Event()
        inner = engine()
        inner.ready()
        release, started = self.release, self.started

        class Slow:
            source = 'slow'
            lexicon = inner.lexicon

            def warm(self):
                pass

            def suggest(self, *args):
                started.set()
                release.wait(10)
                return inner.suggest(*args)
        self.addCleanup(self.release.set)
        return Slow()

    def ask(self):
        self.double_click(4)
        assert_within(self, self.started.is_set, 'the worker looks')

    def finish(self):
        self.release.set()
        self.settle()

    def test_an_unchanged_text_gets_its_list(self):     # positive control
        self.ask()
        self.finish()
        self.list_open()

    def test_a_changed_text_gets_no_list(self):
        self.ask()
        QTest.keyClicks(self.edit, 'x')
        self.finish()
        self.assertFalse(self.is_open())
        self.assertEqual(self.edit.toPlainText(), '我覺得問x不好')

    def test_a_changed_selection_gets_no_list(self):
        self.ask()
        self.select(0, 1)
        self.finish()
        self.assertFalse(self.is_open())
        self.assertEqual(self.selected(), '我')

    def test_a_box_without_the_keyboard_gets_no_list(self):
        self.ask()
        self.panel.list.setFocus()
        self.finish()
        self.assertFalse(self.is_open())


class NoDictionary(Case):
    def make_engine(self):
        self.release = threading.Event()
        self.addCleanup(self.release.set)

        def download():
            self.release.wait(10)
            raise OSError('offline')
        return hc.CandidateEngine(download, can_warm=lambda: False)

    def test_the_wait_and_the_failure_are_said_and_typing_goes_on(self):
        self.double_click(4)
        popup = lambda: self.panel.candidate_popup  # noqa: E731
        assert_within(self, lambda: popup() is not None and popup().is_open(), 'the wait is said')
        self.assertEqual(popup().message(), cpn.tr(cpn.CANDIDATES_LOADING))
        with mock.patch('builtins.print'):
            self.release.set()
            assert_within(self, lambda: popup().message() == cpn.tr(cpn.CANDIDATES_FAILED),
                          'the failure is said')
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), '我覺得問1不好')
        self.assertFalse(popup().is_open())


class InTheCorrectionWindow(Case):
    """The Win+Q window: Esc closes the list first and the window second, and the list is a part of
    the window (it can take neither the focus nor the activation) wherever the window is."""

    def build(self):
        with mock.patch.object(cpn, 'candidates_enabled', lambda: True), \
                mock.patch.object(cpn, 'default_candidate_engine', self.make_engine):
            self.window = CorrectionPopup(player=player(), state=self.state)
        self.panel = self.window.panel
        self.window.show()

    def test_escape_closes_the_list_then_the_window(self):
        self.double_click(4)
        self.list_open()
        self.key(Qt.Key_Escape)
        self.assertFalse(self.is_open())
        self.assertTrue(self.window.isVisible())
        self.key(Qt.Key_Escape)
        self.assertFalse(self.window.isVisible())

    def test_the_list_is_no_window(self):
        self.double_click(4)
        popup = self.list_open()
        self.assertFalse(popup.isWindow())
        self.assertIs(popup.window(), self.window)
        self.assertEqual(popup.focusPolicy(), Qt.NoFocus)
        self.assertEqual(popup.widget().focusPolicy(), Qt.NoFocus)


class Room(unittest.TestCase):
    """The list stays inside the window and the screen, with fewer rows when it must."""
    ROWS = [(f'字{n}', 'same sound') for n in range(9)]

    def window(self, width=500, height=700, at=QPoint(0, 0)):
        window = QWidget()
        box = QWidget()
        layout = QVBoxLayout(window)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(box)
        window.resize(width, height)
        window.move(at)
        window.show()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        popup = CandidatePopup(box, cpn.panel_font())
        return window, popup

    def on_screen(self, window, popup):
        """The list's box in the window's coordinates, checked against window and screen."""
        rect = popup.box_rect().translated(popup.pos()).toAlignedRect()
        area = window.rect().intersected(QRect(
            window.mapFromGlobal(window.screen().availableGeometry().topLeft()),
            window.screen().availableGeometry().size()))
        self.assertTrue(area.adjusted(-2, -2, 2, 2).contains(rect), (area, rect))
        return rect

    def test_below_the_word_above_it_at_the_bottom_and_never_past_the_sides(self):
        window, popup = self.window()
        for x, y in ((10, 10), (10, 660), (470, 10), (470, 660)):
            anchor = QRect(x, y, 20, 24)
            self.assertTrue(popup.open_list(anchor, self.ROWS))
            self.assertEqual(popup.count(), 9)
            rect = self.on_screen(window, popup)
            self.assertFalse(rect.intersects(anchor), 'the word stays in sight')
            self.assertEqual(rect.top() > anchor.bottom(), y == 10)

    def test_a_low_window_gets_fewer_rows_and_a_tiny_one_no_list(self):
        window, popup = self.window(height=220)
        self.assertTrue(popup.open_list(QRect(10, 10, 20, 24), self.ROWS))
        self.assertLess(popup.count(), 9)
        self.assertGreaterEqual(popup.count(), 3)
        self.on_screen(window, popup)
        _window, popup = self.window(height=80)
        self.assertFalse(popup.open_list(QRect(10, 10, 20, 24), self.ROWS))
        self.assertFalse(popup.is_open())

    def test_a_window_half_off_the_screen(self):
        bottom = QApplication.primaryScreen().availableGeometry().bottom()
        window, popup = self.window(height=700, at=QPoint(0, bottom - 400))
        self.assertTrue(popup.open_list(QRect(10, 330, 20, 24), self.ROWS))
        rect = self.on_screen(window, popup)
        self.assertLess(rect.bottom(), 330, 'above: below is off the screen')

    def test_a_list_changed_in_place_is_not_animated_again(self):
        _window, popup = self.window()
        popup.open_list(QRect(10, 10, 20, 24), self.ROWS)
        assert_within(self, lambda: popup.phase() == 'shown', 'the list has come in')
        popup.open_list(QRect(60, 10, 20, 24), self.ROWS[:2])
        self.assertEqual((popup.phase(), popup.count()), ('shown', 2))

    def test_a_list_opened_while_the_last_one_fades_is_open(self):
        _window, popup = self.window()
        popup.open_list(QRect(10, 10, 20, 24), self.ROWS)
        popup.close_list()
        self.assertFalse(popup.is_open())
        self.assertTrue(popup.testAttribute(Qt.WA_TransparentForMouseEvents), 'fading')
        self.assertTrue(popup.open_list(QRect(10, 10, 20, 24), self.ROWS))
        self.assertTrue(popup.is_open())
        self.assertFalse(popup.testAttribute(Qt.WA_TransparentForMouseEvents))

    def test_the_window_losing_the_activation_closes_it(self):
        window, popup = self.window()
        other = QWidget()
        self.addCleanup(other.deleteLater)
        self.addCleanup(other.close)
        window.activateWindow()
        assert_within(self, window.isActiveWindow, 'the window is active')
        popup.open_list(QRect(10, 10, 20, 24), self.ROWS)
        other.show()
        other.activateWindow()
        assert_within(self, lambda: not popup.is_open(), 'the list is gone')


class OffByDefault(unittest.TestCase):
    def test_without_dev_mode_the_panel_has_no_candidates(self):
        os.environ.pop('WHISPERNIB_DEV', None)
        self.assertFalse(cpn.candidates_enabled())
        panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False)
        self.addCleanup(panel.deleteLater)
        self.assertIsNone(panel.candidates)
        self.assertFalse(panel.edit.candidates_on)
        panel.ask_candidates()
        self.assertIsNone(panel.candidate_popup)

    def test_false_turns_it_off_even_in_dev_mode(self):
        os.environ['WHISPERNIB_DEV'] = '1'
        self.addCleanup(os.environ.pop, 'WHISPERNIB_DEV', None)
        self.assertTrue(cpn.candidates_enabled())
        panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False,
                                    candidates=False)
        self.addCleanup(panel.deleteLater)
        self.assertIsNone(panel.candidates)


if __name__ == '__main__':
    unittest.main()
