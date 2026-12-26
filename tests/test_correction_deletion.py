# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#327: an entry that leaves the correction list (deleted here or in the other view, pushed out by
the limit) hands the selection on, and the list stays where it stands. #392: to the next newer one,
the one above; at the top to the one below. The menu entry that deletes has a red ground of its own.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_deletion
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_correction_history import APP, Shown, cpn, wav_name  # noqa: E402

from PySide6.QtCore import QPoint  # noqa: E402

from theme_support import apply_theme_fresh  # noqa: E402
from whisperwriter.ui import theme, tokens  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402

COUNT = 200


class Scrolled(Shown):
    def shown(self, sessions=(), length=COUNT):
        self.write_index(COUNT)
        self.write_sessions(list(sessions))
        panel = self.panel(length)
        panel.ask_delete = lambda: True
        return panel

    @staticmethod
    def number(panel, row=None):
        """The entry number (COUNT - 1 is the newest) of list row `row`, the current by default."""
        key = panel._entries_wav(panel.list.currentRow() if row is None else row)
        return next(i for i in range(COUNT + 5) if wav_name(i) == key)

    def stand(self, panel, i, top):
        """Entry `i` selected, with list row `top` first."""
        panel.list.setCurrentRow(panel._row_of_entry(
            [wav for wav, _ in panel.entries].index(wav_name(i))))
        panel.list.verticalScrollBar().setValue(top)
        self.assertEqual(panel.list.verticalScrollBar().value(), top)
        return panel.list.currentRow()

    def delete(self, panel):
        key = panel._shown_wav
        panel.list.setFocus()
        self.assertTrue(panel.delete_record(key))

    def top(self, panel):
        return panel.list.verticalScrollBar().value()


class Deleting(Scrolled):
    def test_in_the_middle_the_next_newer_one_and_no_scroll(self):
        panel = self.shown()
        row = self.stand(panel, 100, 95)
        self.delete(panel)
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (row - 1, 101, 95))
        self.assertEqual(panel.edit.toPlainText(), '句子101')
        self.assertIs(panel.window().focusWidget(), panel.list)

    def test_the_top_row_of_the_view(self):
        panel = self.shown()
        row = self.stand(panel, 100, 99)        # row 99 is entry 100
        self.delete(panel)
        # the one after it is in sight too, and the list moves no more than that takes
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (row - 1, 101, row - 2))

    def test_the_first(self):
        panel = self.shown()
        self.stand(panel, COUNT - 1, 0)
        self.delete(panel)
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (0, COUNT - 2, 0))

    def test_the_last_takes_the_one_above(self):
        panel = self.shown()
        panel.list.scrollToBottom()
        bottom = self.top(panel)
        self.stand(panel, 0, bottom)
        self.delete(panel)
        self.assertEqual((self.number(panel), self.top(panel)), (1, bottom - 1))

    def test_the_last_segment_of_a_session_never_selects_a_header(self):
        # entries 100 and 101 are one session: header, 101, 100
        panel = self.shown(sessions=[[100, 101]])
        row = self.stand(panel, 100, 95)
        self.delete(panel)
        self.assertEqual((self.number(panel), self.top(panel)), (101, 95))
        self.assertEqual(panel.list.currentRow(), row - 1)
        self.delete(panel)                      # now the only one: the header goes with it
        self.assertEqual((self.number(panel), self.top(panel)), (102, 95))
        self.assertEqual(panel.list.currentRow(), row - 3)
        self.assertFalse(any(panel.list.item(r).data(cpn.HEADER_ROLE)
                             for r in range(panel.list.count())))

    def test_the_newer_neighbour_is_a_header_row_away(self):
        panel = self.shown(sessions=[[98, 99]])     # header, 99, 98 under entry 100
        self.stand(panel, 99, 95)
        self.delete(panel)
        self.assertEqual((self.number(panel), self.top(panel)), (100, 95))

    def test_a_recording_entered_from_above_begins_at_its_first_sentence(self):
        panel = self.shown(sessions=[[196, 197, 198]])
        self.stand(panel, COUNT - 1, 0)
        for expected in (196, 197, 198, 195):
            self.delete(panel)
            self.assertEqual(self.number(panel), expected)


class OtherReasons(Scrolled):
    def test_deleted_in_the_other_view(self):
        panel = self.shown()
        other = self.panel(COUNT)
        other.state.deleteLater()
        other = cpn.CorrectionPanel(state=panel.state, candidates=False)
        self.addCleanup(other.deleteLater)
        row = self.stand(panel, 100, 95)
        panel.state.delete(wav_name(100))
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (row - 1, 101, 95))

    def test_pushed_out_by_the_limit(self):
        panel = self.shown(length=100)
        panel.list.scrollToBottom()
        bottom = self.top(panel)
        self.stand(panel, COUNT - 100, bottom)      # the oldest listed
        self.append(COUNT, '新的')
        panel.state.reload()
        self.assertEqual(self.number(panel), COUNT - 99)    # the one above
        self.assertEqual(self.top(panel), bottom)

    def test_a_dictation_does_not_move_a_list_the_user_scrolled(self):
        panel = self.shown(length=COUNT + 10)
        self.stand(panel, 100, 95)
        first = self.number(panel, 95)
        self.append(COUNT, '新的')
        panel.state.reload()
        self.assertEqual((self.number(panel, self.top(panel)), self.number(panel)), (first, 100))
        panel.list.verticalScrollBar().setValue(150)    # the selection is out of sight
        first = self.number(panel, 150)
        self.append(COUNT + 1, '再新的')
        panel.state.reload()
        self.assertEqual(self.number(panel, self.top(panel)), first)

    def test_at_the_top_a_dictation_is_seen(self):
        panel = self.shown(length=COUNT + 10)
        self.append(COUNT, '新的')
        panel.state.reload()
        self.assertEqual(self.top(panel), 0)

    def test_a_label_with_the_switch_on_leaves_the_list_where_it_stands(self):
        panel = self.shown()
        panel.set_unlabelled_only(True)
        row = self.stand(panel, 100, 95)
        panel.label_only()
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (row - 1, 101, 95))


class NextListed(unittest.TestCase):
    ORDER = ['f', 'e', 'd', 'c', 'b', 'a']

    def test_newer_then_older_then_nothing(self):
        for listed, expected in (('fedba', 'd'), ('fba', 'f'), ('ba', 'b'), ('a', 'a'), ('', None)):
            self.assertEqual(cpn.next_listed(self.ORDER, 'c', set(listed), {}), expected)
        self.assertIsNone(cpn.next_listed(self.ORDER, 'x', {'a'}, {}))

    def test_a_recording_from_above_begins_at_the_bottom_and_from_below_too(self):
        sessions = dict.fromkeys('edc', 1)
        self.assertEqual(cpn.next_listed(self.ORDER, 'f', set('edcba'), sessions), 'c')
        self.assertEqual(cpn.next_listed(self.ORDER, 'f', set('edba'), sessions), 'd')
        self.assertEqual(cpn.next_listed(self.ORDER, 'b', set('fedca'), sessions), 'c')
        # inside it, with nothing newer: down, one by one, for who began at its top
        self.assertEqual(cpn.next_listed(self.ORDER, 'e', set('dcba'), sessions), 'd')
        # another recording under it is entered at ITS bottom, and no further
        sessions = {'e': 1, 'd': 2, 'c': 2, 'b': 3, 'a': 2}
        self.assertEqual(cpn.next_listed(self.ORDER, 'e', set('dcba'), sessions), 'c')


class TheMenuEntry(Scrolled):
    def setUp(self):
        super().setUp()
        font, palette, sheet = APP.font(), APP.palette(), APP.styleSheet()

        def restore():
            theme.remove_theme_helpers(APP)
            set_style_sheet(APP, sheet)
            APP.setPalette(palette)
            APP.setFont(font)

        self.addCleanup(restore)
        apply_theme_fresh(APP)

    def menu(self, panel):
        panel._prepare_record_menu(panel._shown_wav)
        menu = panel.record_menu
        menu.popup(QPoint(10, 10))
        self.addCleanup(menu.close)
        return menu

    @staticmethod
    def ground(menu, action):
        """The colour of the entry's ground, at its right end where there is no text."""
        rect = menu.actionGeometry(action)
        return menu.grab().toImage().pixelColor(
            int((rect.right() - 6) * menu.devicePixelRatioF()),
            int(rect.center().y() * menu.devicePixelRatioF())).name().upper()

    def test_only_it_is_red_and_stronger_when_chosen(self):
        panel = self.shown()
        menu = self.menu(panel)
        self.assertEqual(self.ground(menu, panel.delete_action), tokens.ERROR_BACKGROUND)
        self.assertNotIn(self.ground(menu, panel.exclude_action),
                         (tokens.ERROR_BACKGROUND, tokens.ERROR_ITEM_HOVER_BACKGROUND))
        menu.setActiveAction(panel.delete_action)
        self.assertEqual(self.ground(menu, panel.delete_action),
                         tokens.ERROR_ITEM_HOVER_BACKGROUND)
        menu.setActiveAction(panel.exclude_action)
        self.assertEqual(self.ground(menu, panel.delete_action), tokens.ERROR_BACKGROUND)

    def test_the_entries_keep_one_height(self):
        panel = self.shown()
        menu = self.menu(panel)
        self.assertEqual(menu.actionGeometry(panel.delete_action).height(),
                         menu.actionGeometry(panel.exclude_action).height())

    def test_the_confirmations_delete_button_is_red(self):
        from whisperwriter.ui.widgets.modal import Modal
        panel = self.shown()
        del panel.ask_delete
        seen = []

        def look(box):
            seen.extend((b.text(), b.variant) for b in box.actions())
            return Modal.Rejected
        from unittest import mock
        with mock.patch.object(Modal, 'exec', look):
            self.assertFalse(panel.ask_delete())
        self.assertEqual([variant for _text, variant in seen], ['default', 'red'])


if __name__ == '__main__':
    unittest.main()
