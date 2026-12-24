# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#327: an entry that leaves the correction list (deleted here or in the other view, pushed out by
the limit) hands the selection to the next older one, at the end to the one above, and the list
stays where it stands. The menu entry that deletes has a red ground of its own.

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
    def test_in_the_middle_the_next_older_one_and_no_scroll(self):
        panel = self.shown()
        row = self.stand(panel, 100, 95)
        self.delete(panel)
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (row, 99, 95))
        self.assertEqual(panel.edit.toPlainText(), '句子99')
        self.assertIs(panel.window().focusWidget(), panel.list)

    def test_the_top_row_of_the_view(self):
        panel = self.shown()
        row = self.stand(panel, 100, 99)        # row 99 is entry 100
        self.delete(panel)
        self.assertEqual((panel.list.currentRow(), self.number(panel), self.top(panel)),
                         (row, 99, 99))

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
        self.assertEqual((self.number(panel), self.top(panel)), (99, 95))
        self.assertEqual(panel.list.currentRow(), row)
        row = self.stand(panel, 101, 95)        # now the only one: the header goes with it
        self.delete(panel)
        self.assertEqual((self.number(panel), self.top(panel)), (99, 95))
        self.assertEqual(panel.list.currentRow(), row - 1)
        self.assertFalse(any(panel.list.item(r).data(cpn.HEADER_ROLE)
                             for r in range(panel.list.count())))

    def test_the_older_neighbour_is_a_header_row_away(self):
        panel = self.shown(sessions=[[98, 99]])     # header, 99, 98 under entry 100
        self.stand(panel, 100, 95)
        self.delete(panel)
        self.assertEqual((self.number(panel), self.top(panel)), (99, 95))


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
                         (row, 99, 95))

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
                         (row, 99, 95))


class NextListed(unittest.TestCase):
    def test_older_then_above_then_nothing(self):
        order = ['e', 'd', 'c', 'b', 'a']
        self.assertEqual(cpn.next_listed(order, 'c', {'e', 'd', 'b', 'a'}), 'b')
        self.assertEqual(cpn.next_listed(order, 'c', {'e', 'd'}), 'd')
        self.assertIsNone(cpn.next_listed(order, 'c', set()))
        self.assertIsNone(cpn.next_listed(order, 'x', {'a'}))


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
