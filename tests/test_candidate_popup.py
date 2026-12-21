# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#242 prototype: in the correction box, a click or a selection opens the homophone candidates as a
numbered menu; picking one replaces the span and the submission records the choice (its rank, how
it sounds and what ranked it) in corrections.jsonl next to the edit.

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

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from wait_support import assert_within  # noqa: E402
from test_correction_popup import FakeStream, read_jsonl, write_wav  # noqa: E402
from test_homophone_candidates import CEDICT_LINES, FakeRanker  # noqa: E402

WAV = '20261023-101500-123.wav'
DRAFT = '我覺得問提不好'


def engine(liked=('問題',)):
    return hc.CandidateEngine(lambda: hc.Lexicon(hc.parse_cedict(CEDICT_LINES)),
                              lambda: FakeRanker(liked))


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.tmp
        with open(os.path.join(self.tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
            f.write(f'{WAV}\t1.50\t{DRAFT} \n')
        write_wav(os.path.join(self.tmp, WAV))
        self.state = cpn.CorrectionState()
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory),
                                         candidates=self.make_engine())
        self.panel.show()
        self.state.reload()
        self.panel.list.setCurrentRow(0)

    def make_engine(self):
        return engine()

    def tearDown(self):
        # the worker answers nothing more into the next test (tests-waiting.md rule 5)
        cpn._candidate_pool().submit(lambda: None).result(10)
        if self.panel.candidate_menu is not None:
            self.panel.candidate_menu.close()
        self.panel.close()
        self.panel.deleteLater()
        QApplication.processEvents()
        os.environ.pop(cpn.RECORDINGS_DIR_ENV, None)
        self._tmp.cleanup()

    def select(self, start, end):
        cursor = self.panel.edit.textCursor()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.KeepAnchor)
        self.panel.edit.setTextCursor(cursor)

    def menu_open(self):
        menu = self.panel.candidate_menu
        assert_within(self, lambda: menu.isVisible() and menu.actions(), 'the candidates menu opens')
        return menu


class TheMenu(Case):
    def test_a_selection_opens_the_numbered_candidates_best_first(self):
        self.assertEqual(self.panel.edit.toPlainText(), DRAFT)
        self.select(3, 5)
        self.panel.ask_candidates()
        texts = [a.text() for a in self.menu_open().actions()]
        self.assertTrue(texts[0].startswith('&1  問題\t'), texts)
        self.assertTrue(texts[1].startswith('&2  '), texts)

    def test_a_click_in_the_box_opens_it(self):
        edit = self.panel.edit
        cursor = QTextCursor(edit.document())
        cursor.setPosition(4)
        point = edit.cursorRect(cursor).center() + QPoint(1, 0)
        QTest.mouseClick(edit.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        self.assertTrue(self.menu_open().actions())

    def test_the_menu_key_opens_it(self):
        from PySide6.QtGui import QContextMenuEvent
        self.select(3, 5)
        edit = self.panel.edit
        QApplication.sendEvent(edit, QContextMenuEvent(QContextMenuEvent.Keyboard, QPoint(1, 1),
                                                         edit.mapToGlobal(QPoint(1, 1))))
        self.assertTrue(self.menu_open().actions())

    def test_a_digit_picks_and_the_choice_goes_into_the_record(self):
        self.select(3, 5)
        self.panel.ask_candidates()
        menu = self.menu_open()
        QTest.keyClick(menu, Qt.Key_1)
        assert_within(self, lambda: self.panel.edit.toPlainText() == '我覺得問題不好',
                      'the span is replaced')
        self.panel.submit()
        rows = read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))
        self.assertEqual(rows[-1]['action'], 'edit')
        self.assertEqual(rows[-1]['corrected'], '我覺得問題不好')
        (choice,) = rows[-1]['choices']
        self.assertEqual({k: choice[k] for k in ('kind', 'start', 'end', 'old', 'new', 'rank',
                                                  'sound', 'change', 'source')},
                         {'kind': 'candidate', 'start': 3, 'end': 5, 'old': '問提', 'new': '問題',
                          'rank': 1, 'sound': 'homophone', 'change': 'same',
                          'source': 'cedict+fake'})
        self.assertEqual(choice['shown'], len(menu.actions()))

    def test_the_second_digit_picks_the_second(self):
        self.select(3, 5)
        self.panel.ask_candidates()
        menu = self.menu_open()
        second = menu.actions()[1].text().split('  ')[1].split('\t')[0]
        QTest.keyClick(menu, Qt.Key_2)
        assert_within(self, lambda: self.panel.edit.toPlainText() == f'我覺得{second}不好',
                      'the second candidate replaces the span')

    def test_one_undo_takes_the_choice_back(self):
        self.select(3, 5)
        self.panel.ask_candidates()
        self.menu_open()
        self.panel.choose_candidate(0)
        self.assertEqual(self.panel.edit.toPlainText(), '我覺得問題不好')
        self.panel.edit.undo()
        self.assertEqual(self.panel.edit.toPlainText(), DRAFT)

    def test_an_edit_without_a_choice_has_no_choices_field(self):
        self.panel.edit.setPlainText('我覺得問題很好')
        self.panel.submit()
        rows = read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))
        self.assertEqual(rows[-1]['action'], 'edit')
        self.assertNotIn('choices', rows[-1])

    def test_nothing_opens_for_text_without_candidates(self):
        self.panel.edit.setPlainText('hello')
        self.select(0, 5)
        self.panel.ask_candidates()
        cpn._candidate_pool().submit(lambda: None).result(10)
        QApplication.processEvents()
        QApplication.processEvents()
        self.assertFalse(self.panel.candidate_menu.isVisible())
        # positive control: the same panel opens the menu for a span that has candidates
        self.panel.edit.setPlainText(DRAFT)
        self.select(3, 5)
        self.panel.ask_candidates()
        self.assertTrue(self.menu_open().actions())


class AStaleAnswer(Case):
    """An answer for a text that was changed while the worker looked is dropped."""

    def make_engine(self):
        self.release = threading.Event()
        self.started = threading.Event()
        inner = engine()
        release, started = self.release, self.started

        class Slow:
            source = inner.source

            def suggest(self, *args):
                started.set()
                release.wait(10)
                return inner.suggest(*args)
        self.addCleanup(self.release.set)
        return Slow()

    def test_a_changed_text_gets_no_menu(self):
        self.select(3, 5)
        self.panel.ask_candidates()
        self.assertTrue(self.started.wait(5))
        self.panel.edit.setPlainText('我覺得問提很好')
        self.release.set()
        cpn._candidate_pool().submit(lambda: None).result(10)
        QApplication.processEvents()
        QApplication.processEvents()
        self.assertFalse(self.panel.candidate_menu.isVisible())


class OffByDefault(unittest.TestCase):
    def test_without_dev_mode_the_panel_has_no_candidates(self):
        os.environ.pop('WHISPERNIB_DEV', None)
        self.assertFalse(cpn.candidates_enabled())
        panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False)
        self.addCleanup(panel.deleteLater)
        self.assertIsNone(panel.candidate_menu)
        self.assertIsNone(panel.candidates)
        self.assertFalse(panel.edit.candidates_on)

    def test_false_turns_it_off_even_in_dev_mode(self):
        os.environ['WHISPERNIB_DEV'] = '1'
        self.addCleanup(os.environ.pop, 'WHISPERNIB_DEV', None)
        self.assertTrue(cpn.candidates_enabled())
        panel = cpn.CorrectionPanel(state=cpn.CorrectionState(), pastes=False, shortcuts=False,
                                    candidates=False)
        self.addCleanup(panel.deleteLater)
        self.assertIsNone(panel.candidate_menu)


if __name__ == '__main__':
    unittest.main()
