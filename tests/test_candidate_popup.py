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
import gzip
import pathlib
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QClipboard, QContextMenuEvent, QInputMethodEvent, QKeyEvent, QMouseEvent, QTextCursor, QWheelEvent,
)
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import learned_corrections, simulate  # noqa: E402
from whispernib.audio_player import AudioPlayer  # noqa: E402
from whispernib.lexicon import JoinedWords  # noqa: E402
from whispernib.terms import Term, TermSource  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui.correction_popup import CorrectionPopup  # noqa: E402
from whispernib.ui.widgets import anchored_popup, candidate_popup  # noqa: E402
from whispernib.ui.widgets.candidate_popup import CandidatePopup  # noqa: E402
from label_writes import workers_done  # noqa: E402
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
    dictionary_is_read = True       # before the test begins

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
        if self.dictionary_is_read:
            # The worker reads it from the first showing on. A double click before it is there
            # selects the character, not the word: on a slow machine a test met that by chance.
            assert_within(self, lambda: self.panel.candidates.lexicon is not None,
                          'the dictionary is read')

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
        workers_done()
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


class BeforeTheIdleQueue(Case):
    """#373: a list that is opened before the idle queue came to read the dictionary."""
    dictionary_is_read = False

    def make_engine(self):
        self.read = []

        def lexicon():
            self.read.append(1)
            return hc.Lexicon(hc.parse_cedict(CEDICT_LINES))
        return hc.CandidateEngine(lexicon, lambda: FakeRanker(('問題',)), None)

    def test_it_opens_and_the_queue_changes_nothing_on_it(self):
        self.select(3, 5)
        self.panel.ask_candidates()
        rows = self.list_open().rows()
        self.assertEqual(rows[0], ('問題', cpn.tr('same sound')))
        with mock.patch.object(cpn, 'default_candidate_engine', lambda: self.panel.candidates):
            cpn.prepare_candidates()
        self.settle()
        self.assertTrue(self.is_open())
        self.assertEqual(self.panel.candidate_popup.rows(), rows)
        self.assertEqual(self.read, [1], 'the dictionary is read once')
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), FIXED)


class Opening(Case):
    def test_a_double_click_selects_the_word_and_opens_its_list(self):
        for position in (3, 4):
            self.double_click(position)
            popup = self.list_open()
            self.assertEqual(popup.rows()[0], ('問題', cpn.tr('same sound')))
            self.assertEqual(popup.active(), 0)
            self.assertEqual(self.selected(), DRAFT[position],
                             'the list replaces 問提, the selection does not jump')
            self.assertTrue(self.edit.hasFocus(), 'the box keeps the keyboard')
            self.key(Qt.Key_Escape)

    def test_a_double_click_selects_no_word_that_only_another_source_has(self):
        """#556: the window cuts with the dictionary alone, as the engine does."""
        more = hc.Lexicon([('問提', ['wen4', 'ti2']), ('覺得問提', ['jue2', 'de5', 'wen4', 'ti2'])])
        engine_ = self.panel.candidates
        with mock.patch.object(engine_, 'lexicon', JoinedWords(engine_.lexicon, {'more': more})):
            self.assertIn('問提', engine_.lexicon, 'control')
            self.double_click(4)
            self.settle()
            self.assertEqual(self.selected(), '提')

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

    def test_a_word_is_selected_at_once_and_without_candidates_too(self):
        # 時間: a word; nothing in this dictionary sounds like it
        self.edit.setPlainText('我好時間好')
        asked = []
        with mock.patch.object(self.panel, 'ask_candidates', asked.append):
            self.double_click(3)
            QApplication.processEvents()
            self.assertEqual(asked, [3])
            self.assertEqual(self.selected(), '時間', 'before any answer')
        self.double_click(3)
        self.settle()
        self.assertFalse(self.is_open())
        self.assertEqual(self.selected(), '時間')

    def test_an_emoji_before_the_word_does_not_shift_the_selection(self):
        self.edit.setPlainText('\U0001f600' + DRAFT)
        self.double_click(6)        # 提: Qt counts the emoji as two
        self.list_open()
        self.assertEqual(self.selected(), '提')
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
        self.assertEqual(self.rows(), [], 'the first Enter submits nothing')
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
        self.drag(3, 5)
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

    def test_a_digit_beyond_the_list_closes_it_and_the_next_one_is_typed(self):
        self.assertLess(self.popup.count(), 9)
        self.key(Qt.Key_9)
        self.assertEqual((self.edit.toPlainText(), self.selected(), self.is_open()), (DRAFT, '問提', False))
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
        assert_within(self, lambda: self.is_open() and self.selected() == '提', 'the next list')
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
        with mock.patch.object(cpn, 'append_rows', side_effect=OSError('disk full')), \
                mock.patch.object(cpn.error_log, 'report'):
            self.panel.label_only()
            workers_done()
        self.panel.label_only()
        self.assert_recorded(shown)

    def test_an_edit_without_a_pick_has_no_choices_field(self):
        self.edit.setPlainText('我覺得問題很好')
        self.panel.submit()
        self.assertEqual(self.rows()[-1]['action'], 'edit')
        self.assertNotIn('choices', self.rows()[-1])


class CloseSound(Case):
    """The row apart, the key 0 (#406): one word that sounds different and fits clearly better."""
    fits = 9.0          # nats of the sentence for it

    def make_engine(self):
        fits = self.fits

        class Ranker(FakeRanker):
            def score(self, texts):
                return [n + fits * ('問低' in t) for n, t in zip(super().score(texts), texts)]
        lines = CEDICT_LINES + ['低 低 [di1] /low/']
        return hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(lines)), lambda: Ranker(('問題',)),
                                  close={('initial', 'd', 't'): -1.0}, narrow={})

    def setUp(self):
        super().setUp()
        self.drag(3, 5)
        self.popup = self.list_open()

    def test_zero_picks_it_with_alt_and_on_the_keypad_too(self):
        self.assertTrue(self.popup.has_apart())
        self.assertEqual(self.popup.rows()[-1], ('問低', cpn.tr('near sound')))
        self.assertEqual(self.popup.rows()[0][0], '問題', 'the other rows are as they were')
        for modifiers in (Qt.NoModifier, Qt.AltModifier, Qt.KeypadModifier):
            self.key(Qt.Key_0, modifiers)
            self.assertEqual(self.edit.toPlainText(), '我覺得問低不好')
            self.assertFalse(self.is_open())
            self.edit.undo()
            self.drag(3, 5)
            self.list_open()

    def test_its_place_in_the_list_is_no_digit_of_the_others(self):
        others = self.popup.count() - 1
        self.assertLess(others, 9)
        self.key(Qt.Key_1 + others)
        self.assertEqual((self.edit.toPlainText(), self.is_open()), (DRAFT, False), 'as beyond every list')

    def test_the_arrows_enter_and_a_click_reach_it(self):
        self.key(Qt.Key_Up)
        self.assertEqual(self.popup.active(), self.popup.count() - 1)
        self.key(Qt.Key_Return)
        self.assertEqual(self.edit.toPlainText(), '我覺得問低不好')
        self.edit.undo()
        self.drag(3, 5)
        self.list_open()
        assert_within(self, lambda: self.popup.phase() == 'shown', 'the list has come in')
        rows = self.popup.widget()
        QTest.mouseClick(rows, Qt.LeftButton, Qt.NoModifier, rows.row_rect(self.popup.count() - 1).center())
        self.assertEqual(self.edit.toPlainText(), '我覺得問低不好')

    def test_the_record_says_which_row_it_was_and_how_many_there_were(self):
        shown = self.popup.count()
        self.key(Qt.Key_0)
        self.key(Qt.Key_Return)
        (choice,) = self.rows()[-1]['choices']
        self.assertEqual({k: choice[k] for k in ('old', 'new', 'rank', 'shown', 'sound', 'learned')},
                         {'old': '問提', 'new': '問低', 'rank': 0, 'shown': shown, 'sound': 'close',
                          'learned': False})

    def test_the_hint_names_the_key(self):
        self.key(Qt.Key_Escape)
        for locale, keys in (('en_US', '0-9 or Alt+0-9'), ('zh_TW', 'Alt+0-9; 0-9 when not in Zhuyin')):
            method = mock.Mock()
            method.locale.return_value.name.return_value = locale
            self.select(0, 0)       # a press on the selection would drag the text away
            with mock.patch('PySide6.QtGui.QGuiApplication.inputMethod', lambda: method):
                self.drag(3, 5)
                self.assertEqual(self.list_open().hint(), cpn.tr(keys), locale)
            self.key(Qt.Key_Escape)

    def test_an_input_methods_zero_goes_its_own_way(self):
        # as with the other digits: what a Zhuyin input method takes never comes as a key
        QApplication.sendEvent(self.edit, QInputMethodEvent('ㄢ', []))
        self.assertFalse(self.is_open())


class CloseSoundAmongTheRows(CloseSound):
    """#543: a word of a close sound can also be an ordinary row, beside the row apart or without it."""

    def make_engine(self):
        made = super().make_engine()
        suggest = made.suggest

        def last_row_is_close(*args, **more):
            found = suggest(*args, **more)
            return [s._replace(sound='close') if s.rank == len(found) - 1 else s for s in found]
        made.suggest = last_row_is_close
        return made

    def test_it_has_its_own_digit_and_its_note_and_the_record_says_so(self):
        last = self.popup.count() - 1
        self.assertGreater(last, 1)
        word, note = self.popup.rows()[last - 1]
        self.assertEqual(note, cpn.tr('near sound'))
        self.assertEqual(self.popup.rows()[-1][0], '問低', 'and the row apart is the one with the rank 0')
        shown = self.popup.count()
        self.key(Qt.Key_0 + last)
        self.assertEqual(self.edit.toPlainText(), DRAFT.replace('問提', word))
        self.key(Qt.Key_Return)
        (choice,) = self.rows()[-1]['choices']
        self.assertEqual({k: choice[k] for k in ('new', 'rank', 'shown', 'sound')},
                         {'new': word, 'rank': last, 'shown': shown, 'sound': 'close'})


class WordOfTheUser(Case):
    """The row apart with a word of the user (#440), which may replace more than the other rows."""

    def make_engine(self):
        class Taught(TermSource):
            words = (Term('文體我', 0.0, ('wen4 ti2 bu4',), 'user'),)

            def terms(self):
                return self.words
        return hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(CEDICT_LINES)),
                                  lambda: FakeRanker(('問題',)), taught=Taught())

    def test_zero_replaces_the_whole_name_after_a_click_on_one_character(self):
        for position in (3, 4, 5):
            self.double_click(position)
            popup = self.list_open()
            self.assertEqual((popup.has_apart(), popup.rows()[-1]), (True, ('文體我', cpn.tr('my word'))))
            self.assertEqual(self.selected(), DRAFT[position], 'the selection does not jump')
            self.key(Qt.Key_0)
            self.assertEqual(self.edit.toPlainText(), '我覺得文體我好')
            self.edit.undo()
            self.assertEqual(self.edit.toPlainText(), DRAFT, 'one step')

    def test_the_first_row_replaces_what_it_did_before(self):
        self.double_click(3)
        self.list_open()
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), FIXED)

    def test_the_record_says_what_was_replaced(self):
        self.double_click(3)
        self.list_open()
        self.key(Qt.Key_0)
        self.key(Qt.Key_Return)
        (choice,) = self.rows()[-1]['choices']
        self.assertEqual({k: choice[k] for k in ('start', 'end', 'old', 'new', 'rank', 'sound', 'learned')},
                         {'start': 3, 'end': 6, 'old': '問提不', 'new': '文體我', 'rank': 0, 'sound': 'taught',
                          'learned': False})


class NoCloseSound(CloseSound):
    """The same list without a word that is clearly better."""
    fits = 2.0
    test_zero_picks_it_with_alt_and_on_the_keypad_too = None
    test_its_place_in_the_list_is_no_digit_of_the_others = None
    test_the_arrows_enter_and_a_click_reach_it = None
    test_the_record_says_which_row_it_was_and_how_many_there_were = None
    test_the_hint_names_the_key = None

    def test_ctrl_0_is_not_the_lists(self):
        event = QKeyEvent(QEvent.KeyPress, Qt.Key_0, Qt.ControlModifier)
        self.assertFalse(self.panel._candidate_key(event))
        self.assertTrue(self.is_open())


class ADigitWithoutARow(Case):
    """The user looked for a row that is not there: the list closes and nothing is typed over the word. The next
    digit is text again."""

    def open_with(self, rows):
        found = [hc.Suggestion(3, 5, f'字{n}', n, 'homophone', '', 1.0, False) for n in range(1, rows + 1)]
        patch = mock.patch.object(self.panel.candidates, 'suggest', lambda *_a, **_k: found)
        patch.start()
        self.addCleanup(patch.stop)
        self.select(0, 0)
        self.drag(3, 5)
        popup = self.list_open()
        self.assertEqual((popup.count(), popup.has_apart()), (rows, False))
        self.assertNotIn('0', popup.hint(), 'the hint names 0 only with a tenth row')

    def check(self, key, digit):
        for modifiers in (Qt.NoModifier, Qt.KeypadModifier, Qt.AltModifier):
            with self.subTest(modifiers):
                event = QKeyEvent(QEvent.KeyPress, key, modifiers, digit)
                self.assertTrue(self.panel.eventFilter(self.edit, event), 'taken: nobody else gets it')
                self.assertEqual((self.edit.toPlainText(), self.selected(), self.is_open()), (DRAFT, '問提', False))
                held = QKeyEvent(QEvent.KeyPress, key, modifiers, digit, True)
                self.assertTrue(self.panel.eventFilter(self.edit, held), 'a held key is still the same press')
                self.select(0, 0)
                self.drag(3, 5)
                self.list_open()
        self.key(key)
        self.key(key)
        self.assertEqual(self.edit.toPlainText(), f'我覺得{digit}不好')

    def test_nine_rows_and_0(self):
        self.open_with(9)
        self.check(Qt.Key_0, '0')

    def test_five_rows_and_7(self):
        self.open_with(5)
        self.check(Qt.Key_7, '7')

    def test_the_last_row_has_its_digit(self):
        for rows, key in ((9, Qt.Key_9), (5, Qt.Key_5)):
            self.open_with(rows)
            self.key(key)
            self.assertEqual(self.edit.toPlainText(), f'我覺得字{rows}不好')
            self.edit.undo()


class LearnsFromTheUser(Case):
    def make_engine(self):
        return engine(liked=(), learned=learned_corrections.LearnedFile(cpn.recordings_dir).get)

    def test_a_submitted_correction_is_row_0_of_the_next_list_and_says_so(self):
        self.drag(3, 5)
        self.assertEqual(self.list_open().rows()[0][0], '問題')
        self.key(Qt.Key_Escape)
        cpn.append_jsonl('corrections.jsonl', {
            'wav': OLDER, 'draft': '好問提', 'corrected': '好文體', 'action': 'edit',
            'ts': cpn.utc_ts()})
        self.double_click(4)
        assert_within(self, lambda: self.is_open() and self.panel.candidate_popup.rows()[-1]
                      == ('文體', cpn.tr('corrected before')), 'the correction is there')
        self.assertTrue(self.panel.candidate_popup.has_apart())
        self.assertEqual(self.panel.candidate_popup.rows()[0][0], '問題', "row 1 is everybody's best word")
        self.key(Qt.Key_Return)
        self.assertEqual(self.edit.toPlainText(), '我覺得文體不好', 'Enter repeats the correction')

    def test_a_correction_of_another_text_to_the_same_word_highlights_nothing(self):
        cpn.append_jsonl('corrections.jsonl', {
            'wav': OLDER, 'draft': '好聞題', 'corrected': '好文體', 'action': 'edit', 'ts': cpn.utc_ts()})
        self.drag(3, 5)
        popup = self.list_open()
        self.assertNotIn(cpn.tr('corrected before'), [note for _, note in popup.rows()])
        self.assertEqual(popup.widget().number(popup.active()), 1)
        self.key(Qt.Key_Return)
        self.assertEqual(self.edit.toPlainText(), FIXED)


class AnOwnWordThatIsEverybodysBest(Case):
    """#537: whoever puts a frequent word into 「詞庫」 gets it with Enter, as before."""

    def make_engine(self):
        class Own(TermSource):
            def terms(self, words=(Term('問題', 1.8, (), 'user'), Term('聞題', 1.8, (), 'user'))):
                return words
        return hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(CEDICT_LINES)), lambda: FakeRanker(('問題',)),
                                  own=Own())

    def test_enter_takes_it(self):
        self.drag(3, 5)
        popup = self.list_open()
        self.assertEqual(popup.rows()[0], ('問題', cpn.tr('same sound')))
        self.assertEqual([text for text, _ in popup.rows()].count('問題'), 1)
        self.key(Qt.Key_Return)
        self.assertEqual(self.edit.toPlainText(), FIXED)


class TheMouse(Case):
    """The selection at every moment of a double click and what follows it (the maintainer,
    2026-12-23: the whole sentence flashed before the word was selected)."""
    draft = '我好時間好這樣，問題好'       # 我|好|時間|好|這樣|，|問題|好
    now = 1000

    def mouse(self, kind, position, buttons=Qt.LeftButton, modifiers=Qt.NoModifier, after=20):
        """One mouse event at the character `position`, `after` ms later than the last one."""
        self.now += after
        view, point = self.edit.viewport(), QPointF(self.point(position))
        event = QMouseEvent(
            kind, point, QPointF(view.mapToGlobal(point.toPoint())),
            Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton,
            Qt.NoButton if kind == QEvent.MouseButtonRelease else buttons, modifiers)
        event.setTimestamp(self.now)
        QApplication.sendEvent(view, event)

    def click(self, position, **more):
        self.mouse(QEvent.MouseButtonPress, position, **more)
        self.mouse(QEvent.MouseButtonRelease, position)

    def press_twice(self, position):
        self.click(position)
        self.mouse(QEvent.MouseButtonDblClick, position)

    def release(self, position):
        self.mouse(QEvent.MouseButtonRelease, position)

    def drag_to(self, position):
        self.mouse(QEvent.MouseMove, position)

    def test_every_frame_of_a_double_click_shows_nothing_or_the_word(self):
        frames, changes = [], []
        self.edit.selectionChanged.connect(lambda: changes.append(self.selected()))
        for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                     QEvent.MouseButtonDblClick, QEvent.MouseMove, QEvent.MouseButtonRelease):
            self.mouse(kind, 3)
            self.edit.viewport().grab()
            frames.append(self.selected())
        self.settle()
        frames.append(self.selected())
        self.assertEqual(frames, ['', '', '時間', '時間', '時間', '時間'])
        self.assertLessEqual(set(changes), {'', '時間'}, 'nor anything else between two frames')

    def test_the_selection_does_not_grow_with_the_answer(self):
        self.edit.setPlainText(DRAFT)
        seen = []
        self.press_twice(4)
        self.edit.selectionChanged.connect(lambda: seen.append(self.selected()))
        self.release(4)
        self.assertEqual(self.list_open().rows()[0][0], '問題')
        self.assertEqual((self.selected(), seen), ('提', []))
        self.key(Qt.Key_1)
        self.assertEqual(self.edit.toPlainText(), FIXED, 'the pick replaces the longer span')

    def test_a_drag_goes_on_by_whole_words_in_both_directions(self):
        self.press_twice(3)
        for position, selected in ((3, '時間'), (4, '時間好'), (5, '時間好這樣'),
                                   (7, '時間好這樣'), (8, '時間好這樣，問題'), (4, '時間好'),
                                   (2, '時間'), (1, '好時間'), (0, '我好時間'), (3, '時間')):
            self.drag_to(position)
            self.assertEqual(self.selected(), selected, position)
        cursor = self.edit.textCursor()
        self.assertLess(cursor.anchor(), cursor.position())
        self.drag_to(0)
        cursor = self.edit.textCursor()
        self.assertGreater(cursor.anchor(), cursor.position(), 'the caret is at the pointer')
        self.release(0)
        self.drag_to(8)         # the button is up: nothing more
        self.assertEqual(self.selected(), '我好時間')

    def test_what_is_asked_for_after_the_release(self):
        asked = []
        with mock.patch.object(self.panel, 'ask_candidates', asked.append):
            for moves, expected in (((), [3]), ((5, 3), [3]), ((5,), [None])):
                self.press_twice(3)
                for position in moves:
                    self.drag_to(position)
                self.assertEqual(asked, [], 'not while the button is held')
                self.release(3)
                QApplication.processEvents()
                self.assertEqual(asked, expected)
                asked.clear()

    def test_a_third_press_selects_the_line(self):
        self.edit.setPlainText('我好\n時間好這樣\n問題')
        self.press_twice(3)
        self.release(3)
        self.mouse(QEvent.MouseButtonPress, 3)
        self.assertEqual(self.selected(), '時間好這樣')
        self.drag_to(1)
        self.assertEqual(self.selected(), '我好\u2029時間好這樣')
        self.release(1)
        for late in (dict(after=QApplication.doubleClickInterval() + 1),
                     dict(modifiers=Qt.ShiftModifier)):
            self.press_twice(3)
            self.release(3)
            self.click(3, **late)       # control: no third press of a triple click
            self.assertNotEqual(self.selected(), '時間好這樣')

    def test_a_third_press_elsewhere_is_a_new_click(self):
        self.press_twice(3)
        self.release(3)
        self.click(8)
        self.assertEqual((self.selected(), self.edit.textCursor().position() in (8, 9)),
                         ('', True))

    def test_shift_and_a_click_extend_from_the_word(self):
        self.press_twice(2)
        self.release(2)
        self.click(5, modifiers=Qt.ShiftModifier, after=1000)
        self.assertTrue(self.selected().startswith('時間好'))

    def test_a_double_click_on_a_selection_and_on_a_mark(self):
        self.select(0, 6)
        self.press_twice(3)
        self.assertEqual(self.selected(), '時間')
        self.release(3)
        self.assertEqual(self.selected(), '時間')
        self.edit.setPlainText('。 ，好')
        self.press_twice(2)
        self.release(2)
        self.assertEqual(self.selected(), '，')
        self.settle()
        popup = self.panel.candidate_popup
        self.assertFalse(popup is not None and popup.is_open())
        self.edit.setPlainText('')
        self.press_twice(0)
        self.release(0)
        self.assertEqual(self.selected(), '')

    def test_the_selected_text_can_still_be_dragged_away(self):
        self.press_twice(3)
        self.release(3)
        self.mouse(QEvent.MouseButtonPress, 3, after=1000)
        self.assertEqual(self.selected(), '時間', 'a press on the selection keeps it')
        self.release(3)
        self.assertEqual(self.selected(), '', 'and a click there lets go of it')

    def test_x11s_primary_selection_gets_the_word(self):
        clipboard = mock.Mock()
        clipboard.supportsSelection.return_value = True
        with mock.patch.object(cpn.QApplication, 'clipboard', lambda: clipboard):
            self.press_twice(3)
            self.release(3)
        clipboard.setText.assert_called_once_with('時間', QClipboard.Selection)

    def test_the_press_gives_the_box_the_focus(self):
        self.panel.list.setFocus()
        self.mouse(QEvent.MouseButtonDblClick, 3)
        self.assertTrue(self.edit.hasFocus())
        self.release(3)


class DictionaryOnItsWay(Case):
    """The first double click while the worker still reads the dictionary."""
    draft = '我好時間好'
    dictionary_is_read = False

    def make_engine(self):
        self.release = threading.Event()
        self.addCleanup(self.release.set)

        def load():
            self.release.wait(10)
            if self.fails:
                raise OSError('offline')
            return hc.Lexicon(hc.parse_cedict(CEDICT_LINES))
        self.fails = False
        return hc.CandidateEngine(load, FakeRanker, can_warm=lambda: False)

    def test_the_character_is_selected_and_the_word_once_it_is_read(self):
        self.double_click(3)
        QApplication.processEvents()
        self.assertFalse(self.release.is_set(), 'the click did not wait for the dictionary')
        self.assertEqual(self.selected(), '間')
        self.assertTrue(self.panel.candidate_popup.is_open(), 'the line that says it is read')
        self.release.set()
        self.settle()
        self.assertEqual(self.selected(), '時間')
        self.assertEqual(self.panel.candidate_popup.message(), cpn.tr(cpn.CANDIDATES_NONE))

    def test_a_dictionary_that_cannot_be_had_leaves_the_character(self):
        self.fails = True
        self.release.set()
        self.double_click(3)
        self.settle()
        self.assertEqual(self.selected(), '間')


class NothingToOffer(Case):
    """One quiet line instead of nothing, which the maintainer took for a fault (2026-12-23)."""
    draft = '我好時間好，好。hello。我好hello'

    def line(self):
        popup = self.panel.candidate_popup
        return popup.message() if popup is not None and popup.is_open() else None

    def test_a_double_click_and_a_mouse_selection_say_so(self):
        for ask in (lambda: self.double_click(3), lambda: self.double_click(9),
                    lambda: self.drag(2, 4)):
            ask()
            self.settle()
            self.assertEqual(self.line(), cpn.tr('No suggestions; just type'))
            self.assertTrue(self.edit.hasFocus())
            self.assertFalse(self.is_open(), 'nothing to pick')
            self.panel._close_candidates()

    def test_any_key_closes_it_and_still_does_its_own_work(self):
        self.double_click(3)
        self.settle()
        self.assertIsNotNone(self.line())
        self.key(Qt.Key_1)
        self.assertIsNone(self.line())
        self.assertTrue(self.edit.toPlainText().startswith('我好1好'), 'the digit is typed')
        self.edit.setPlainText(self.draft)
        self.double_click(3)
        self.settle()
        self.assertIsNotNone(self.line())
        event = QKeyEvent(QEvent.KeyPress, Qt.Key_Shift, Qt.NoModifier)
        self.assertFalse(self.panel.eventFilter(self.edit, event), 'the key goes on')
        self.assertIsNone(self.line())

    def test_escape_closes_only_the_line_and_a_second_one_goes_on(self):
        self.double_click(3)
        self.settle()
        for taken in (True, False):
            self.assertEqual(self.line() is not None, taken)
            event = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
            self.assertEqual(self.panel.eventFilter(self.edit, event), taken)
        self.assertIsNone(self.line())

    def test_a_click_and_the_wheel_close_it(self):
        def wheel():
            view = self.edit.viewport()
            at = QPointF(self.point(0))
            QApplication.sendEvent(view, QWheelEvent(
                at, QPointF(view.mapToGlobal(self.point(0))), QPoint(), QPoint(0, -120),
                Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
        for leave in (wheel, lambda: QTest.mouseClick(
                self.edit.viewport(), Qt.LeftButton, Qt.NoModifier, self.point(0))):
            self.double_click(3)
            self.settle()
            self.assertIsNotNone(self.line())
            leave()
            self.assertIsNone(self.line())

    def test_no_line_for_marks_and_for_a_whole_sentence(self):
        for start, end in ((5, 6), (6, 8), (8, 13), (8, 14)):    # ，  好。  hello  hello。
            self.drag(start, end)
            self.settle()
            self.assertIsNone(self.line(), (start, end))
        self.drag(16, 21)       # control: the same word in a longer sentence
        self.settle()
        self.assertIsNotNone(self.line())

    def test_marks_do_not_even_ask(self):
        with mock.patch.object(cpn.CorrectionPanel, '_open_candidates') as opened:
            self.panel.candidates.lexicon = None        # as before the dictionary is read
            self.drag(5, 6)
            QApplication.processEvents()
            opened.assert_not_called()
            self.drag(2, 4)
            QApplication.processEvents()
            opened.assert_called_with([], cpn.tr(cpn.CANDIDATES_LOADING))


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
    """It cannot be read, and a network would not help."""
    dictionary_is_read = False
    error, says = OSError, cpn.CANDIDATES_FAILED

    def make_engine(self):
        self.release = threading.Event()
        self.addCleanup(self.release.set)

        def download():
            self.release.wait(10)
            raise self.error('no file')
        return hc.CandidateEngine(download, can_warm=lambda: False)

    def test_the_wait_and_the_failure_are_said_and_typing_goes_on(self):
        self.double_click(4)
        popup = lambda: self.panel.candidate_popup  # noqa: E731
        assert_within(self, lambda: popup() is not None and popup().is_open(), 'the wait is said')
        self.assertEqual(popup().message(), cpn.tr(cpn.CANDIDATES_LOADING))
        with mock.patch('builtins.print'):
            self.release.set()
            assert_within(self, lambda: popup().message() == cpn.tr(self.says), 'the failure is said')
            self.key(Qt.Key_1)
            self.assertEqual(self.edit.toPlainText(), '我覺得問1不好')
            self.assertFalse(popup().is_open())
            self.double_click(1)        # within the minute it is not asked for again, and says the same
            assert_within(self, lambda: popup().is_open() and popup().message() == cpn.tr(self.says),
                          'the same reason again')


class NoDownload(NoDictionary):
    """The program's file is missing or damaged, and the network does not give another one."""
    error, says = hc.DownloadFailed, cpn.CANDIDATES_NO_DOWNLOAD

    def test_the_two_reasons_have_two_texts(self):
        self.assertNotEqual(cpn.tr(cpn.CANDIDATES_NO_DOWNLOAD), cpn.tr(cpn.CANDIDATES_FAILED))


class TheProgramsDictionaryIsRefused(Case):
    """In this order: another one is made from the download, and nobody is told; without a network the text says
    so; "install again" comes only when the way out cannot be tried."""
    dictionary_is_read = False

    def make_engine(self):
        self.folder = os.path.join(self.tmp, 'dictionaries')
        damaged = os.path.join(self.tmp, 'damaged.bin')
        with open(hc.shipped_lexicon_path(), 'rb') as f:
            data = bytearray(f.read())
        data[-1] ^= 1           # the head is right
        with open(damaged, 'wb') as f:
            f.write(data)
        self.page = os.path.join(self.tmp, 'cedict.txt.gz')     # what the network gives, when it is there
        for name, value in (('shipped_lexicon_path', lambda: damaged), ('dictionary_dir', lambda: self.folder)):
            patch = mock.patch.object(hc, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        fetch = hc.ensure_cedict
        self.said = []
        said = mock.patch('builtins.print', lambda *words, **_: self.said.append(' '.join(map(str, words))))
        said.start()
        self.addCleanup(said.stop)
        return hc.CandidateEngine(
            lambda: hc.load_lexicon(cedict=lambda: fetch(url=pathlib.Path(self.page).as_uri())),
            can_warm=lambda: False)

    def network(self):
        with gzip.open(self.page, 'wt', encoding='utf-8') as f:
            f.write('\n'.join(CEDICT_LINES) + '\n')

    def messages(self):
        """Double-click, wait for the answer; every message that was shown on the way."""
        shown, open_list = [], self.panel._open_candidates

        def note(rows, message='', **more):
            shown.append(message)
            return open_list(rows, message, **more)
        with mock.patch.object(self.panel, '_open_candidates', note):
            self.drag(3, 5)
            self.settle()
        self.assertTrue(any('cannot be read' in line for line in self.said), 'control: it was refused')
        return [m for m in shown if m and m != cpn.tr(cpn.CANDIDATES_LOADING)]

    def test_the_download_works_a_list_and_no_message(self):
        self.network()
        self.assertEqual(self.messages(), [])
        self.assertIn('問題', [text for text, _ in self.list_open().rows()])
        self.assertIn(hc.LEXICON_FILE, os.listdir(self.folder))

    def test_the_download_fails_the_text_is_about_the_network(self):
        self.assertEqual(self.messages(), [cpn.tr(cpn.CANDIDATES_NO_DOWNLOAD)])

    def test_it_cannot_be_tried_the_text_is_about_the_installation(self):
        self.network()
        with open(self.folder, 'w'):        # a file where the folder has to be
            pass
        self.assertEqual(self.messages(), [cpn.tr(cpn.CANDIDATES_FAILED)])


class InTheCorrectionWindow(Case):
    """The Win+Q window: Esc closes the list first and the window second; the list is a window of its
    own that can take neither the focus nor the activation, and it goes with the Win+Q window."""

    def build(self):
        with mock.patch.object(cpn, 'default_candidate_engine', self.make_engine):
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

    def test_the_list_is_a_window_that_never_takes_the_keyboard(self):
        self.double_click(4)
        popup = self.list_open()
        flags = popup.windowFlags()
        self.assertEqual(flags & Qt.WindowType_Mask, Qt.ToolTip, 'no task bar entry')
        for flag in (Qt.WindowDoesNotAcceptFocus, Qt.FramelessWindowHint):
            self.assertTrue(flags & flag, flag)
        self.assertFalse(flags & Qt.WindowTransparentForInput, 'the mouse picks')
        self.assertTrue(popup.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertFalse(popup.testAttribute(Qt.WA_QuitOnClose))
        self.assertIs(popup.parentWidget(), self.window, 'it dies with the window')
        for widget in (popup, popup.widget()):
            self.assertEqual(widget.focusPolicy(), Qt.NoFocus)
        self.assertTrue(self.window.isActiveWindow() and self.edit.hasFocus())

    def test_it_never_refuses_to_be_closed(self):
        # QApplication.quit() asks every window to close and gives up when one says no: with the
        # list up the program went on (about every second time, by the order of the windows).
        for phase in ('in', 'shown', 'out'):
            self.double_click(4)
            popup = self.list_open()
            popup._finish_fading()
            if phase != 'shown':
                popup.close_list()
            if phase == 'in':       # opened again here, so no time passes before the look
                popup.open_list(popup._anchor, popup.rows())
            self.assertEqual(popup.phase(), phase)
            self.assertTrue(popup.windowHandle().close(), phase)
            self.assertFalse(popup.isVisible(), phase)
            self.assertFalse(popup.is_open())
        self.double_click(4)
        self.assertGreater(self.list_open().count(), 0, 'and it opens again')

    def test_it_closes_when_the_window_moves_changes_its_size_or_closes(self):
        for change in (lambda: self.window.move(self.window.pos() + QPoint(9, 9)),
                       lambda: self.window.setFixedHeight(self.window.height() + 9),
                       self.window.close):
            self.double_click(4)
            popup = self.list_open()
            change()
            QApplication.processEvents()
            self.assertFalse(popup.is_open())
            assert_within(self, lambda: not popup.isVisible(), 'the list has faded')

    def test_the_text_box_is_low_in_the_window_and_the_list_goes_past_its_edge(self):
        # The case the maintainer met on Windows: the window in the middle of a 1080p screen.
        screen = QRect(0, 0, 1920, 1032)
        with mock.patch.object(anchored_popup, 'available_area', lambda *_: screen):
            self.window.move(500, 180)
            QApplication.processEvents()
            self.double_click(4)
            popup = self.list_open()
        box = popup.screen_box()
        self.assertFalse(popup.upwards(), 'row 1 is next to the word')
        self.assertEqual(popup.count(), len(popup.rows()))
        word = self.edit.viewport().mapToGlobal(self.point(4))
        self.assertGreater(box.top(), word.y())
        self.assertLess(box.top() - word.y(), 40)

    def test_the_list_says_that_alt_and_a_digit_picks_too(self):
        for locale, keys in (('en_US', '1-9 or Alt+1-9'), ('zh_CN', '1-9 or Alt+1-9'),
                             ('zh_TW', 'Alt+1-9; 1-9 when not in Zhuyin')):
            method = mock.Mock()
            method.locale.return_value.name.return_value = locale
            with mock.patch('PySide6.QtGui.QGuiApplication.inputMethod', lambda: method):
                self.double_click(4)
                self.assertEqual(self.list_open().hint(), cpn.tr(keys), locale)
            self.key(Qt.Key_Escape)


class Room(unittest.TestCase):
    """Where the list goes: number 1 next to the word, or right after the row apart; wholly on the word's screen."""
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

    def open(self, popup, word, screen, rows=ROWS, **more):
        """Open the list for the word at `word`, a QRect in screen coordinates, with the screens
        `screen` (one QRect, or several)."""
        screens = [screen] if isinstance(screen, QRect) else screen

        def area(point, _widget):
            return next(s for s in screens if s.contains(point))
        target = popup.target()
        with mock.patch.object(anchored_popup, 'available_area', area):
            return popup.open_list(QRect(target.mapFromGlobal(word.topLeft()), word.size()), rows,
                                   **more)

    def assert_next_to(self, popup, word, screen, below):
        """The whole list is on `screen`, on the right side of the word; from the word on: the row apart if there
        is one, row 1, and the others in order."""
        box = popup.screen_box()
        self.assertTrue(screen.contains(box), (screen, box))
        self.assertEqual(popup.upwards(), not below)
        if below:
            self.assertGreater(box.top(), word.bottom())
        else:
            self.assertLess(box.bottom(), word.top())
        order = [*range(popup.count())]
        if popup.has_apart():
            order.insert(0, order.pop())
        rows = [popup.mapToGlobal(popup.row_rect(row).center()).y() for row in order]
        self.assertEqual(rows, sorted(rows, reverse=not below))
        self.assertTrue(all(box.top() < y < box.bottom() for y in rows))
        self.assertLess(abs(rows[0] - word.center().y()), 70, 'the first of them is at the word')

    SCREEN = QRect(0, 0, 1920, 1032)       # 1080p without its task bar

    def test_below_the_word_past_the_edge_of_the_window(self):
        window, popup = self.window(at=QPoint(400, 100))
        word = QRect(440, 700, 34, 24)
        self.assertTrue(self.open(popup, word, self.SCREEN))
        self.assert_next_to(popup, word, self.SCREEN, below=True)
        self.assertEqual(popup.count(), 9)
        self.assertGreater(popup.screen_box().bottom(), window.geometry().bottom())

    def test_above_it_turned_round_when_the_screen_ends_below(self):
        _window, popup = self.window(at=QPoint(400, 300))
        word = QRect(440, 900, 34, 24)
        self.assertTrue(self.open(popup, word, self.SCREEN))
        self.assert_next_to(popup, word, self.SCREEN, below=False)
        self.assertEqual(popup.count(), 9)
        self.assertEqual(popup.rows()[0][0], '字0', 'the digits stay with their candidates')

    def test_the_arrows_go_as_the_eye_sees_the_rows(self):
        _window, popup = self.window()
        for y, one_down, one_up in ((100, 1, 8), (900, 8, 1)):
            word = QRect(440, y, 34, 24)
            self.open(popup, word, self.SCREEN)
            self.assertEqual(popup.active(), 0)
            popup.step(1)
            self.assertEqual(popup.active(), one_down)
            popup.step(-1)
            popup.step(-1)
            self.assertEqual(popup.active(), one_up)
            popup.close_list()

    def test_both_sides_short_the_one_with_more_rows(self):
        _window, popup = self.window()
        for screen, word, below in ((QRect(0, 0, 900, 400), QRect(40, 150, 34, 24), True),
                                    (QRect(0, 0, 900, 400), QRect(40, 230, 34, 24), False)):
            self.assertTrue(self.open(popup, word, screen))
            self.assert_next_to(popup, word, screen, below)
            self.assertLess(popup.count(), 9)
            self.assertGreaterEqual(popup.count(), 3)
            popup.close_list()
        self.assertFalse(self.open(popup, QRect(40, 70, 34, 24), QRect(0, 0, 900, 160)))
        self.assertFalse(popup.is_open(), 'no room for three rows')

    def test_shifted_to_be_wholly_on_the_screen(self):
        _window, popup = self.window()
        for x in (0, 3, 900, 1880, 1900):
            for y in (100, 900):
                word = QRect(x, y, 20, 24)
                self.assertTrue(self.open(popup, word, self.SCREEN))
                self.assert_next_to(popup, word, self.SCREEN, below=y == 100)
                popup.close_list()

    def test_the_screen_the_word_is_on_counts(self):
        # the second screen, at another scale, is lower and smaller in logical pixels
        left, right = QRect(0, 0, 1920, 1032), QRect(1920, 200, 1280, 672)
        _window, popup = self.window()
        for word, screen, below in ((QRect(1800, 700, 34, 24), left, True),
                                    (QRect(1960, 700, 34, 24), right, False),
                                    (QRect(3170, 300, 20, 24), right, True)):
            self.assertTrue(self.open(popup, word, [left, right]))
            self.assert_next_to(popup, word, screen, below)
            popup.close_list()

    def test_it_stays_on_its_side_while_it_is_open(self):
        _window, popup = self.window()
        word = QRect(440, 850, 34, 24)
        self.open(popup, word, self.SCREEN, self.ROWS[:3])
        self.assert_next_to(popup, word, self.SCREEN, below=True)
        self.open(popup, word, self.SCREEN)
        self.assert_next_to(popup, word, self.SCREEN, below=True)
        self.assertLess(popup.count(), 9, 'control: opened now, nine rows go above')
        popup.close_list()
        self.open(popup, word, self.SCREEN)
        self.assert_next_to(popup, word, self.SCREEN, below=False)
        self.open(popup, word, self.SCREEN, self.ROWS[:3])
        self.assert_next_to(popup, word, self.SCREEN, below=False)

    def test_the_line_before_a_list_is_where_the_list_will_be(self):
        _window, popup = self.window()
        word = QRect(440, 900, 34, 24)
        self.open(popup, word, self.SCREEN, [], message='loading')
        self.assertLess(popup.screen_box().bottom(), word.top())
        self.open(popup, word, self.SCREEN)
        self.assert_next_to(popup, word, self.SCREEN, below=False)
        self.assertEqual(popup.count(), 9)

    def test_the_arrows_with_the_row_apart(self):
        """The highlight begins on row 1, so Enter picks what it picks without that row. One step towards the word is
        the key 0, and the ends meet."""
        _window, popup = self.window()
        for y, to_the_word in ((100, -1), (900, 1)):
            with self.subTest(y=y):
                self.open(popup, QRect(440, y, 34, 24), self.SCREEN, apart=self.APART)
                rows = popup.widget()
                self.assertEqual(rows.number(popup.active()), 1)
                seen = []
                for _ in range(11):
                    popup.step(to_the_word)
                    seen.append(rows.number(popup.active()))
                self.assertEqual(seen, [0, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0])
                popup.step(-to_the_word)
                popup.step(-to_the_word)
                self.assertEqual(rows.number(popup.active()), 2)
                popup.close_list()

    def test_every_step_goes_to_the_row_beside_it(self):
        """As drawn, on both sides, with the row apart and without it, and only at the ends over the whole list."""
        _window, popup = self.window()
        for y in (100, 900):
            for apart in (None, self.APART):
                self.open(popup, QRect(440, y, 34, 24), self.SCREEN, apart=apart)
                drawn = sorted(range(popup.count()), key=lambda row: popup.row_rect(row).top())
                for by in (1, -1):
                    for _ in range(popup.count()):
                        at = drawn.index(popup.active())
                        popup.step(by)
                        self.assertEqual(popup.active(), drawn[(at + by) % len(drawn)], (y, apart, by))
                popup.close_list()

    def test_the_hint_is_at_the_end_away_from_the_word(self):
        _window, popup = self.window()
        for y in (100, 900):
            word = QRect(440, y, 34, 24)
            self.open(popup, word, self.SCREEN, hint='keys')
            self.assert_next_to(popup, word, self.SCREEN, below=y == 100)
            hint = popup.widget().hint_rect()
            self.assertFalse(any(hint.intersects(popup.widget().row_rect(r)) for r in range(9)))
            self.assertEqual(hint.top() > popup.widget().row_rect(8).top(), y == 100)
            popup.close_list()

    APART = ('住', 'near sound', 'all keys')

    def test_the_row_apart_is_next_to_the_word_and_row_1_right_after_it(self):
        """The maintainer, 2026-12-29: it was the farthest one before, with its digit 0 far from the 1."""
        _window, popup = self.window()
        for y in (100, 900):
            word = QRect(440, y, 34, 24)
            places = []
            for apart in (None, self.APART):
                self.assertTrue(self.open(popup, word, self.SCREEN, hint='keys', apart=apart))
                self.assert_next_to(popup, word, self.SCREEN, below=y == 100)
                self.assertEqual((popup.count(), popup.has_apart()), (10, True) if apart else (9, False))
                self.assertEqual(popup.hint(), 'all keys' if apart else 'keys')
                nearest = popup.row_rect(9 if apart else 0)
                places.append(popup.mapToGlobal(nearest.topLeft()).y())
                rows = popup.widget()
                rects = [rows.row_rect(row) for row in range(popup.count())] + [rows.hint_rect()]
                self.assertFalse(any(a.intersects(b) for i, a in enumerate(rects) for b in rects[:i]))
                self.assertTrue(all(rows.rect().contains(rect) for rect in rects))
                if apart:
                    first, zero = rects[0], rects[9]
                    self.assertEqual(zero.top() < first.top(), y == 100, 'between the word and row 1')
                    gap = max(zero.top() - first.bottom(), first.top() - zero.bottom()) - 1
                    self.assertGreater(gap, rows.row_px / 8, 'it stands a little apart')
                    self.assertLess(gap, rows.row_px)
                    self.assertTrue(self.line_between(rows, zero, first), 'the thin line is in that gap')
                    self.assertEqual([rows.number(r) for r in range(10)], [1, 2, 3, 4, 5, 6, 7, 8, 9, 0])
                    self.assertTrue(popup.accessibleDescription().startswith('0 住, 1 字0, 2 字1'))
                popup.close_list()
            self.assertEqual(places[0], places[1], 'it takes the place that row 1 has without it')

    def line_between(self, rows, one, other):
        """Whether the pixels between the two rows hold a line that the gap beside another pair has not."""
        picture = rows.grab().toImage()
        ratio, x = picture.devicePixelRatio(), rows.width() // 2
        top, bottom = min(one.bottom(), other.bottom()) + 1, max(one.top(), other.top())
        found = {picture.pixelColor(round(x * ratio), y).name() for y in range(round(top * ratio), round(bottom * ratio))}
        return len(found) > 1

    def test_with_too_little_room_the_row_apart_goes_first(self):
        _window, popup = self.window()
        word = QRect(40, 40, 34, 24)
        seen = set()
        for height in range(200, 520, 4):
            screen = QRect(0, 0, 900, height)
            if self.open(popup, word, screen, hint='keys', apart=self.APART):
                self.assert_next_to(popup, word, screen, below=True)
                if popup.has_apart():
                    self.assertEqual(popup.count(), 10, height)
                if popup.count() > 3:       # below that the hint makes room
                    self.assertEqual(popup.hint(), 'all keys' if popup.has_apart() else 'keys')
                seen.add((popup.count(), popup.has_apart()))
            popup.close_list()
        self.assertTrue({(2, False), (3, False), (9, False), (10, True)} <= seen, seen)

    def test_with_too_little_room_a_word_of_the_user_stays(self):
        _window, popup = self.window()
        seen = set()
        for height in range(200, 520, 4):
            screen = QRect(0, 0, 900, height)
            if self.open(popup, QRect(40, 40, 34, 24), screen, hint='keys', apart=self.APART, keep_apart=True):
                self.assert_next_to(popup, QRect(40, 40, 34, 24), screen, below=True)
                self.assertTrue(popup.has_apart(), height)
                seen.add(popup.count())
            popup.close_list()
        self.assertTrue({3, 10} <= seen, seen)

    def test_the_row_apart_alone(self):
        _window, popup = self.window()
        for y in (100, 1000):
            word = QRect(440, y, 34, 20)
            self.assertTrue(self.open(popup, word, self.SCREEN, [], apart=self.APART))
            self.assertEqual((popup.count(), popup.rows(), popup.has_apart()), (1, [self.APART[:2]], True))
            self.assertEqual(popup.widget().number(0), 0)
            self.assertEqual(popup.widget().row_rect(0).height(), popup.widget().row_px)
            popup.close_list()

    def test_without_a_compositor_it_is_cut_to_its_box_and_does_not_fade(self):
        with mock.patch.object(candidate_popup, 'needs_mask', return_value=True):
            _window, popup = self.window()
        for y in (100, 900):
            self.open(popup, QRect(440, y, 34, 24), self.SCREEN)
            self.assertEqual(popup.phase(), 'shown')
            mask = popup.mask()
            self.assertTrue(mask.contains(popup.box_rect().center().toPoint()))
            self.assertFalse(mask.contains(QPoint(1, 1)), 'the margin of the shadow is not there')
            popup.close_list()
            self.assertEqual(popup.phase(), 'hidden')

    def test_in_a_wayland_session_it_stays_inside_the_window(self):
        with mock.patch.object(candidate_popup.QGuiApplication, 'platformName',
                               return_value='wayland'):
            window, popup = self.window()
        self.assertFalse(popup.isWindow())
        for y in (10, 660):
            self.assertTrue(popup.open_list(QRect(10, y, 20, 24), self.ROWS))
            box = popup.box_rect().translated(popup.pos()).toAlignedRect()
            self.assertTrue(window.rect().contains(box))
            self.assertEqual(popup.upwards(), y == 660)
            self.assertFalse(popup.testAttribute(Qt.WA_TransparentForMouseEvents))
            popup.close_list()
            self.assertTrue(popup.testAttribute(Qt.WA_TransparentForMouseEvents), 'fading')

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
        self.assertEqual((popup.is_open(), popup.phase()), (False, 'out'))
        self.assertTrue(popup.open_list(QRect(10, 10, 20, 24), self.ROWS))
        self.assertTrue(popup.is_open())
        self.assertFalse(popup.windowFlags() & Qt.WindowTransparentForInput)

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


class Pages(Room):
    """#537: more rows than one page holds."""
    WORDS = [(f'字{n}', 'same sound') for n in range(1, 24)]
    HIGH, LOW = QRect(440, 100, 34, 24), QRect(440, 900, 34, 24)     # the word: the list is below, above
    BELOW = True

    def setUp(self):
        _window, self.popup = self.window()
        self.rows = self.popup.widget()

    def start(self, word=HIGH, rows=WORDS, **more):
        self.popup.close_list()
        self.assertTrue(self.open(self.popup, word, self.SCREEN, rows, hint='keys', **more))
        assert_within(self, lambda: self.popup.phase() == 'shown', 'the list has come in')

    def texts(self):
        return [text for text, _ in self.popup.rows()]

    def wheel(self, *steps, x=0, at=None):
        """Turns of the wheel over row 1, or at a place of the list."""
        at = QPointF(self.rows.row_rect(0).center() if at is None else at)
        out = []
        for by in steps:
            event = QWheelEvent(at, QPointF(self.rows.mapToGlobal(at.toPoint())), QPoint(), QPoint(x, by), Qt.NoButton,
                                Qt.NoModifier, Qt.NoScrollPhase, False)
            QApplication.sendEvent(self.rows, event)
            out.append(event.isAccepted())
        return out

    def click(self, part):
        QTest.mouseClick(part, Qt.LeftButton, Qt.NoModifier, part.rect().center())

    def test_they_turn_and_stop_at_the_ends(self):
        for word in (self.HIGH, self.LOW):
            self.start(word)
            self.assertEqual(self.popup.pages(), 3)
            seen = [self.texts()]
            for by, page in ((-1, 0), (1, 1), (1, 2), (1, 2), (-1, 1)):
                self.popup.turn(by)
                self.assertEqual(self.popup.page(), page)
                seen.append(self.texts())
            self.assertEqual(seen[0], [f'字{n}' for n in range(1, 10)])
            self.assertEqual(seen[2], [f'字{n}' for n in range(10, 19)], 'next is what is less likely')
            self.assertEqual(seen[3], [f'字{n}' for n in range(19, 24)])

    def test_nothing_moves_and_row_0_and_the_digits_stay(self):
        wide = [*self.WORDS[:-1], ('一個很長的字', 'a long note about it')]
        for word in (self.HIGH, self.LOW):
            for apart in (None, self.APART):
                self.start(word, wide, apart=apart)
                boxes, places = [], []
                for _ in range(3):
                    boxes.append(self.popup.screen_box())
                    first = self.popup.row_rect(0)
                    places.append((first, self.rows._control.geometry()))
                    self.assertEqual((self.popup.active(), self.rows.number(0)), (0, 1))
                    self.assertEqual(self.popup.has_apart(), apart is not None)
                    if apart:
                        self.assertEqual((self.texts()[-1], self.rows.number(self.popup.count() - 1)), ('住', 0))
                    self.assert_next_to(self.popup, word, self.SCREEN, below=word == self.HIGH)
                    self.popup.step(1)
                    self.popup.turn(1)
                self.assertEqual((len(set(map(str, boxes))), len(set(map(str, places)))), (1, 1))

    def test_the_control_is_farthest_from_the_word_and_covers_nothing(self):
        for word in (self.HIGH, self.LOW):
            self.start(word, apart=self.APART)
            control = self.rows._control
            self.assertTrue(control.isVisible())
            others = [self.rows.row_rect(row) for row in range(self.popup.count())] + [self.rows.hint_rect()]
            self.assertFalse(any(control.geometry().intersects(rect) for rect in others))
            self.assertTrue(self.rows.rect().contains(control.geometry()))
            self.assertEqual(control.y() > max(r.top() for r in others), word == self.HIGH)
            self.assertEqual(control.geometry().right(), self.rows.width() - 1)

    def test_one_page_has_no_control_and_takes_no_turn(self):
        self.start(rows=self.ROWS)
        self.assertEqual((self.popup.pages(), self.rows._control.isVisible()), (1, False))
        self.assertEqual(self.rows.height(), 10 * self.rows.row_px, 'nine rows and the hint')
        self.popup.turn(1)
        self.assertEqual(self.wheel(-120), [True])
        self.assertEqual(self.popup.page(), 0)
        self.start()
        self.assertGreater(self.rows.height(), 10 * self.rows.row_px, 'control')

    def test_the_highlight_can_begin_on_row_0_below_and_above(self):
        for word in (self.HIGH, self.LOW):
            for apart, begin, number in ((self.APART, True, 0), (self.APART, False, 1), (None, True, 1)):
                self.start(word, apart=apart, keep_apart=True, begin_apart=begin)
                self.assertEqual(self.rows.number(self.popup.active()), number)
                away = 1 if word == self.HIGH else -1
                self.popup.step(away)
                self.assertEqual(self.rows.number(self.popup.active()), number + 1)
                self.popup.step(-away)
                self.assertEqual(self.rows.number(self.popup.active()), number)

    def test_a_low_screen_makes_more_pages_of_the_same_words(self):
        seen = {}
        for height in range(200, 460, 4):
            self.popup.close_list()
            if not self.open(self.popup, QRect(40, 40, 34, 24), QRect(0, 0, 900, height), self.WORDS, hint='keys'):
                continue
            words = []
            for _ in range(self.popup.pages()):
                words += self.texts()
                self.popup.turn(1)
            self.assertEqual(words, [text for text, _ in self.WORDS], height)
            self.assertTrue(QRect(0, 0, 900, height).contains(self.popup.screen_box()))
            seen[self.popup.rows_of_a_page()] = bool(self.popup.hint())
        self.assertEqual(sorted(seen), [2, 3, 4, 5, 6, 7, 8, 9])
        self.assertEqual((seen[2], seen[4]), (False, True), 'the hint goes first')

    def test_the_wheel_down_is_the_next_page(self):
        for word in (self.HIGH, self.LOW):
            self.start(word)
            pages = []
            for by in (-120, -120, -120, 120, 120, 120):
                self.assertEqual(self.wheel(by), [True], 'the text behind does not get it, at the ends neither')
                pages.append(self.popup.page())
            self.assertEqual(pages, [1, 2, 2, 1, 0, 0])
            self.assertTrue(self.popup.is_open())

    def test_the_wheel_over_the_edge_and_over_the_control_too(self):
        """Through the window, as the platform sends it: only such an event goes on from a part to its parent."""
        self.start()
        box = self.popup.box_rect()
        edge = QPointF(box.left() + 3, box.center().y())
        for at in (edge, *(QPointF(part.mapTo(self.popup, part.rect().center()))
                           for part in (*self.rows._control.arrows(), self.rows._control.number(), self.rows))):
            for by, page in ((-120, 1), (120, 0)):
                QTest.wheelEvent(self.popup.windowHandle(), at, QPoint(0, by))
                assert_within(self, lambda: self.popup.page() == page, 'the page turns')
                self.assertTrue(self.popup.is_open())

    def test_the_small_steps_of_a_touchpad_add_up(self):
        self.start()
        self.wheel(*[-15] * 7)
        self.assertEqual(self.popup.page(), 0)
        self.wheel(-15)
        self.assertEqual(self.popup.page(), 1)
        self.wheel(*[-15] * 7, 15, -15)
        self.assertEqual(self.popup.page(), 1, 'the other way begins anew')
        self.wheel(*[-15] * 7)
        self.assertEqual(self.popup.page(), 2)
        self.wheel(*[-15] * 30)
        self.wheel(120)
        self.assertEqual(self.popup.page(), 1, 'what was turned past the end is not kept')
        self.wheel(0, 0, x=-240)
        self.assertEqual(self.popup.page(), 1, 'sideways is nothing')

    def test_the_pointer_that_stands_there_highlights_nothing_until_it_moves(self):
        self.start()
        at = QPointF(self.rows.row_rect(4).center())

        def move(to):
            QApplication.sendEvent(self.rows, QMouseEvent(
                QEvent.MouseMove, to, QPointF(self.rows.mapToGlobal(to.toPoint())), Qt.NoButton, Qt.NoButton,
                Qt.NoModifier))
        move(at)
        self.assertEqual(self.popup.active(), 4, 'control')
        for turn in (lambda: self.wheel(-120, at=at.toPoint()), lambda: self.popup.turn(1)):
            turn()
            self.assertEqual(self.popup.active(), 0)
            move(at)
            self.assertEqual(self.popup.active(), 0, 'Qt says where the pointer is; nobody has moved it')
        move(at + QPointF(3, 0))
        self.assertEqual(self.popup.active(), 4)

    def test_the_arrows_turn_and_pick_nothing(self):
        picked = []
        self.popup.chosen.connect(picked.append)
        self.start()
        back, on = self.rows._control.arrows()
        self.assertEqual((back.isEnabled(), on.isEnabled()), (False, True))
        for part, page in ((back, 0), (on, 1), (self.rows._control.number(), 1), (on, 2), (on, 2), (back, 1)):
            self.click(part)
            self.assertEqual(self.popup.page(), page)
        self.assertEqual((picked, self.popup.is_open()), ([], True))
        for part in (self.rows._control, *self.rows._control.findChildren(QWidget)):
            self.assertEqual(part.focusPolicy(), Qt.NoFocus)
        blank = self.rows.row_rect(0).center()
        self.popup.turn(1)
        blank.setY(self.rows.row_rect(8).center().y())
        QTest.mouseClick(self.rows, Qt.LeftButton, Qt.NoModifier, blank)
        self.assertEqual(picked, [], 'a place without a row on the last page')

    def test_a_press_that_a_turn_came_into_picks_nothing(self):
        picked = []
        self.popup.chosen.connect(picked.append)
        self.start()
        at = self.rows.row_rect(2).center()
        QTest.mousePress(self.rows, Qt.LeftButton, Qt.NoModifier, at)
        self.popup.turn(1)
        QTest.mouseRelease(self.rows, Qt.LeftButton, Qt.NoModifier, at)
        self.assertEqual(picked, [])

    def test_what_a_screen_reader_says(self):
        self.start(apart=self.APART)
        self.assertTrue(self.popup.accessibleDescription().startswith('Page 1 of 3: 0 住, 1 字1, 2 字2'))
        self.popup.turn(1)
        self.assertTrue(self.popup.accessibleDescription().startswith('Page 2 of 3: 0 住, 1 字10'))
        control = self.rows._control
        self.assertEqual([part.accessibleName() for part in (control.arrows()[0], control.number(), control.arrows()[1])],
                         ['Previous page', 'Page 2 of 3', 'Next page'])
        self.start(rows=self.ROWS)
        self.assertTrue(self.popup.accessibleDescription().startswith('1 字0'), 'one page: as before')

    def test_no_picture_is_made_while_it_is_painted(self):
        self.start()
        with mock.patch('fomantic_qt.icon.render', side_effect=AssertionError('made')), \
                mock.patch('fomantic_qt.icon.svg_path', side_effect=AssertionError('read')):
            for _ in range(3):
                self.assertFalse(self.rows.grab().isNull())
                self.popup.turn(1)


# only the helpers of Room are wanted there
for _name in [name for name in vars(Room) if name.startswith('test_')]:
    setattr(Pages, _name, None)


class PagesByKey(Case):
    """The keys that turn, in the correction box."""
    ROWS = 23
    apart = False

    def setUp(self):
        super().setUp()
        found = [hc.Suggestion(3, 5, f'字{n}', n, 'homophone', '', 1.0, False) for n in range(1, self.ROWS + 1)]
        self.zero = hc.Suggestion(3, 5, '零', hc.CLOSE_RANK, 'taught', 'same', 0.0, True, True)
        patch = mock.patch.object(self.panel.candidates, 'suggest', lambda *_a, **_k: [*found, self.zero])
        patch.start()
        self.addCleanup(patch.stop)
        self.again()

    def again(self):
        self.select(0, 0)
        self.drag(3, 5)
        self.popup = self.list_open()

    def test_they_turn_with_two_pages_or_more(self):
        self.assertEqual(self.popup.pages(), 3)
        for on, back in ((Qt.Key_PageDown, Qt.Key_PageUp), (Qt.Key_Right, Qt.Key_Left)):
            pages = []
            for key in (back, on, on, on, back, back):
                self.key(key)
                pages.append(self.popup.page())
            self.assertEqual(pages, [0, 1, 2, 2, 1, 0])
            self.assertEqual((self.edit.toPlainText(), self.selected()), (DRAFT, '問提'), 'the caret stays')
        self.key(Qt.Key_PageDown, Qt.KeypadModifier)
        self.assertEqual(self.popup.page(), 1)

    def test_a_held_key_goes_on(self):
        for _ in range(3):
            QApplication.sendEvent(self.edit, QKeyEvent(QEvent.KeyPress, Qt.Key_Right, Qt.NoModifier, '', True))
        self.assertEqual((self.popup.page(), self.selected()), (2, '問提'))

    def test_the_digits_and_enter_pick_from_the_page_on_show(self):
        for turns, key, word, rank in ((1, Qt.Key_1, '字10', 10), (1, Qt.Key_9, '字18', 18), (2, Qt.Key_5, '字23', 23),
                                       (2, Qt.Key_0, '零', 0), (2, Qt.Key_Return, '字19', 19)):
            for _ in range(turns):
                self.key(Qt.Key_PageDown)
            with mock.patch.object(self.state, 'pick') as pick:
                self.key(key)
            self.assertEqual(self.edit.toPlainText(), f'我覺得{word}不好')
            self.assertEqual(pick.call_args[0][2]['rank'], rank)
            self.edit.undo()
            self.again()
        self.assertEqual(self.popup.page(), 0, 'a new list begins with the first one')

    def test_a_digit_without_a_row_on_the_last_page(self):
        self.key(Qt.Key_Right)
        self.key(Qt.Key_Right)
        self.key(Qt.Key_6)
        self.assertEqual((self.edit.toPlainText(), self.is_open()), (DRAFT, False))

    def test_a_click_on_a_row_of_the_second_page(self):
        assert_within(self, lambda: self.popup.phase() == 'shown', 'the list has come in')
        rows = self.popup.widget()
        on = rows._control.arrows()[1]
        QTest.mouseClick(on, Qt.LeftButton, Qt.NoModifier, on.rect().center())
        self.assertTrue(self.edit.hasFocus())
        self.assertEqual(self.edit.toPlainText(), DRAFT)
        QTest.mouseClick(rows, Qt.LeftButton, Qt.NoModifier, rows.row_rect(1).center())
        self.assertEqual(self.edit.toPlainText(), '我覺得字11不好')

    def test_after_escape_they_move_the_caret(self):
        self.key(Qt.Key_Escape)
        self.key(Qt.Key_Right)
        self.assertEqual((self.selected(), self.edit.textCursor().position()), ('', 5))

    def test_with_shift_and_with_ctrl_they_are_the_boxs(self):
        for modifiers in (Qt.ShiftModifier, Qt.ControlModifier, Qt.AltModifier):
            for key in (Qt.Key_Right, Qt.Key_Left, Qt.Key_PageDown, Qt.Key_PageUp):
                self.assertFalse(self.panel._candidate_key(QKeyEvent(QEvent.KeyPress, key, modifiers)))
        self.key(Qt.Key_Right, Qt.ShiftModifier)
        self.assertEqual(self.selected(), '問提不')

    def test_the_highlight_begins_on_row_0_only_for_a_word_corrected_before(self):
        rows = self.popup.widget()
        self.assertEqual(self.popup.rows()[-1], ('零', cpn.tr('corrected before')))
        self.assertEqual(rows.number(self.popup.active()), 0)
        below = not self.popup.upwards()
        self.key(Qt.Key_Down if below else Qt.Key_Up)
        self.assertEqual(rows.number(self.popup.active()), 1, 'away from the word')
        self.key(Qt.Key_Up if below else Qt.Key_Down)
        self.assertEqual(rows.number(self.popup.active()), 0, 'and back')
        self.key(Qt.Key_Right)
        self.key(Qt.Key_Left)
        self.assertEqual(rows.number(self.popup.active()), 1, 'after a turn on row 1')
        self.key(Qt.Key_Escape)
        for changed in ({'first': False}, {'learned': False}, {'sound': 'close'}):
            self.zero = self.zero._replace(**changed)
            self.again()
            self.assertTrue(self.popup.has_apart())
            self.assertEqual(rows.number(self.popup.active()), 1)
            self.key(Qt.Key_Escape)


class OnePageByKey(PagesByKey):
    """With one page they do what they did before."""
    ROWS = 9

    def test_they_are_not_the_lists(self):
        for key in (Qt.Key_PageDown, Qt.Key_PageUp, Qt.Key_Right, Qt.Key_Left):
            self.assertFalse(self.panel._candidate_key(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier)))
        self.key(Qt.Key_Right)
        self.assertEqual((self.selected(), self.is_open()), ('', False))


for _name in [name for name in vars(PagesByKey) if name.startswith('test_')]:
    setattr(OnePageByKey, _name, None)


class ForEverybody(unittest.TestCase):
    """#275: the list needs no developer mode (the maintainer, 2026-12-27)."""

    def setUp(self):
        self.assertFalse(simulate.dev_mode(), 'as a user starts the program')

    def test_a_panel_has_the_program_s_own_list(self):
        made = object()
        with mock.patch.object(cpn, 'default_candidate_engine', lambda: made):
            panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False)
        self.addCleanup(panel.deleteLater)
        self.assertIs(panel.candidates, made)

    def test_a_panel_that_wants_none_has_none(self):
        panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False,
                                    candidates=False)
        self.addCleanup(panel.deleteLater)
        self.assertIsNone(panel.candidates)
        self.assertFalse(panel.eventFilter(panel.edit, QContextMenuEvent(
            QContextMenuEvent.Keyboard, QPoint(1, 1))), "the menu key keeps Qt's own menu")
        panel.ask_candidates()
        self.assertIsNone(panel.candidate_popup)


if __name__ == '__main__':
    unittest.main()
