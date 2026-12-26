# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#361: a letter that is typed and undone leaves the correction view as it was: no draft that nobody wrote, no
label, and nothing that is hidden behind it. With the real keys, on the page and in the Win+Q window. All texts
are made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_typed_and_undone
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from label_writes import workers_done  # noqa: E402
from test_send_session import APP, Case, cpn, wav  # noqa: E402

RECOGNISED, CORRECTION = '第二段話', '改過的第二段'
ROW = wav(2)


class TypedAndUndone(Case):
    def setUp(self):
        super().setUp()
        self.open()
        self.page.show()
        self.state.reload()
        self.views = (self.popup.panel, self.page)
        self.select(2)

    def select(self, number, *views):
        for view in views or self.views:
            view.list.setCurrentRow(view._row_of_entry(
                [name for name, _text in self.state.entries].index(wav(number))))
        APP.processEvents()

    def boxes(self):
        return [view.edit.toPlainText().strip() for view in self.views]

    def label(self, text=None):
        if text is not None:
            self.type_text(text)
        self.views[0].label_only()
        workers_done()          # the tests read the label's file

    def type_text(self, text, view=None):
        view = view or self.views[0]
        view.edit.selectAll()
        view.edit.insertPlainText(text)
        APP.processEvents()

    def mark(self, on=True):
        self.state.set_no_speech(ROW, RECOGNISED, on)
        APP.processEvents()

    def type_and_undo(self, view, how):
        before = view.edit.toPlainText()
        # at the other end of the text: Qt makes one step for undo of two insertions that touch
        QTest.keyClick(view.edit, Qt.Key_Home, Qt.ControlModifier)
        QTest.keyClick(view.edit, Qt.Key_X)
        APP.processEvents()
        self.assertNotEqual(view.edit.toPlainText(), before, 'the control: the key arrived')
        self.assertIn(ROW, self.state.drafts, 'the control: it is a draft now')
        if how == 'undo':
            QTest.keyClick(view.edit, Qt.Key_Z, Qt.ControlModifier)
        else:
            QTest.keyClick(view.edit, Qt.Key_Backspace)
        APP.processEvents()
        self.assertEqual(view.edit.toPlainText(), before)

    def each(self, test):
        """`test(view, how)` for a key in each view, taken back with Ctrl+Z and with BackSpace, each in a new
        history."""
        for index in range(2):
            for how in ('undo', 'backspace'):
                with self.subTest(view=index, how=how):
                    self.doCleanups()
                    self.setUp()
                    test(self.views[index], how)

    # -- under the mark -------------------------------------------------------------------------

    def test_the_correction_comes_back_when_the_mark_is_taken_away(self):
        def check(view, how):
            self.label(CORRECTION)
            self.mark()
            self.assertEqual(self.boxes(), [RECOGNISED] * 2)
            self.type_and_undo(view, how)
            self.assertNotIn(ROW, self.state.drafts)
            self.mark(False)
            self.assertEqual(self.boxes(), [CORRECTION] * 2)
            self.assertNotIn(ROW, self.state.drafts)
        self.each(check)

    def test_also_with_other_rows_in_between(self):
        def check(view, how):
            self.label(CORRECTION)
            self.mark()
            QTest.keyClick(view.edit, Qt.Key_X)
            self.select(3)
            self.select(2)
            self.assertEqual(self.boxes(), [RECOGNISED + 'x'] * 2, 'the control: a draft stays')
            QTest.keyClick(view.edit, Qt.Key_Backspace)     # Ctrl+Z does not go back over the change of rows
            APP.processEvents()
            self.select(1)
            self.mark(False)
            self.select(2)
            self.assertEqual(self.boxes(), [CORRECTION] * 2)
        self.each(check)

    def test_the_whole_recording_leaves_it_out(self):
        def check(view, how):
            self.label(CORRECTION)
            self.mark()
            self.type_and_undo(view, how)
            self.select(3)
            self.send()
            self.assertEqual(self.sent[-1][0], '第一段話 第三段話 ')
            self.assertEqual(cpn.label_statuses([ROW])[ROW], 'silence')
        self.each(check)

    def test_a_draft_older_than_the_mark_stays_one(self):
        """It is not pasted over the mark, although a key was pressed in it since."""
        def check(view, how):
            self.label(CORRECTION)
            self.type_text('打到一半')
            self.mark()
            self.type_and_undo(view, how)
            self.assertEqual(self.state.drafts[ROW], '打到一半')
            self.select(3)
            self.send()
            self.assertEqual(self.sent[-1][0], '第一段話 第三段話 ')
            self.assertEqual(cpn.label_statuses([ROW])[ROW], 'silence')
        self.each(check)

    def test_control_what_is_typed_after_the_mark_is_sent(self):
        self.label(CORRECTION)
        self.type_text('打到一半')
        self.mark()
        self.type_text('其實有說話')
        self.select(3)
        self.send()
        self.assertEqual(self.sent[-1][0], '第一段話 其實有說話 第三段話 ')

    def test_the_recognised_text_on_purpose(self):
        """Typed back before the mark (#350), or under the mark in the place of another draft."""
        for before, under in ((RECOGNISED, None), ('打到一半', RECOGNISED)):
            for touch in (False, True):
                with self.subTest(before=before, touch=touch):
                    self.doCleanups()
                    self.setUp()
                    self.label(CORRECTION)
                    self.type_text(before)
                    self.mark()
                    if under:
                        self.type_text(under)
                    if touch:
                        self.type_and_undo(self.views[1], 'undo')
                    self.mark(False)
                    self.assertEqual(self.boxes(), [RECOGNISED] * 2)
                    self.assertEqual(self.state.drafts.get(ROW), RECOGNISED)

    def test_a_second_mark_does_not_remember_the_draft_of_the_first(self):
        self.type_text('打到一半')
        self.mark()
        self.mark(False)
        self.label(CORRECTION)
        self.mark()
        self.type_and_undo(self.views[0], 'undo')
        self.mark(False)
        self.assertEqual(self.boxes(), [CORRECTION] * 2)

    # -- without a mark ---------------------------------------------------------------------------

    def test_after_a_label(self):
        """After a correction, after 「標註」 on the text as it is, and with no label at all."""
        def check(view, how):
            for text, wanted in ((None, RECOGNISED), (CORRECTION, CORRECTION)):
                self.label(text)
                action = cpn.label_statuses([ROW])[ROW]
                self.type_and_undo(view, how)
                self.assertNotIn(ROW, self.state.drafts)
                self.select(3)
                self.select(2)
                self.assertEqual(self.boxes(), [wanted] * 2)
                self.assertEqual(cpn.label_statuses([ROW])[ROW], action)
        self.each(check)

    def test_with_a_pick_from_the_candidates(self):
        """The pick stays with the correction that it is in, and goes with the text that is undone."""
        def check(view, how):
            choice = {'from': '第二', 'to': '第三', 'rank': 1}
            self.state.pick(ROW, RECOGNISED, choice)
            self.type_text('第三段話', view)
            self.type_and_undo(view, how)
            self.assertEqual(self.state.picks[ROW], [(RECOGNISED, choice)])
            for _ in range(4):          # the key and its BackSpace are steps of their own
                if view.edit.toPlainText().strip() != RECOGNISED:
                    view.edit.undo()
            APP.processEvents()
            self.assertEqual((view.edit.toPlainText().strip(), self.state.picks[ROW]), (RECOGNISED, []))
            self.assertNotIn(ROW, self.state.drafts)
            self.mark()
            self.mark(False)
            self.assertEqual(self.boxes(), [RECOGNISED] * 2)
        self.each(check)


if __name__ == '__main__':
    import unittest
    unittest.main()
