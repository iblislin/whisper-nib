# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#258: the correction window has the system's own frame (title bar and X, no minimise, no maximise)
and can be resized: where the room goes, what is remembered, and the way back to the default size.

What a window manager makes of it cannot be seen offscreen; `tools/wm-test/` looks at that.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_correction_window
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QResizeEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from whisperwriter.ui import correction_popup as cp  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from test_correction_popup import FakeStream, make_recordings  # noqa: E402

BIG = QRect(0, 0, 3000, 2000)


class Case(unittest.TestCase):
    free = True         # as on Windows; False: as elsewhere

    def setUp(self):
        free = mock.patch.object(cp, 'FREE_SIZE', self.free)
        free.start()
        self.addCleanup(free.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {
            cp.RECORDINGS_DIR_ENV: tmp.name, 'APPDATA': os.path.join(tmp.name, 'appdata')})
        env.start()
        self.addCleanup(env.stop)
        make_recordings(tmp.name)
        active = mock.patch.object(cp, 'active_window_id', lambda: '0xACTIVE')
        active.start()
        self.addCleanup(active.stop)
        self.popup = cp.CorrectionPopup(player=AudioPlayer(
            stream_factory=lambda *args: FakeStream(*args)))
        self.addCleanup(QApplication.processEvents)
        self.addCleanup(self.popup.deleteLater)
        self.addCleanup(self.popup.close)

    def open(self, screen=BIG, settle=True):
        with mock.patch.object(cp, 'available_geometry', return_value=screen):
            self.popup.open_popup()
        if settle:
            wait_out_timers(self, cp.SETTLE_MS, "the window manager's own placement")

    def saved(self):
        try:
            with open(cp.position_path(), encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def size_to(self, width, height):
        """What dragging an edge does."""
        self.popup.resize(width, height)
        QApplication.processEvents()


class TheFrame(Case):
    def test_a_dialog_with_a_title_and_an_x_and_nothing_else(self):
        flags = self.popup.windowFlags()
        self.assertEqual(flags & Qt.WindowType_Mask, Qt.Dialog, 'what a tiling manager floats')
        for part in (Qt.WindowTitleHint, Qt.WindowCloseButtonHint, Qt.CustomizeWindowHint):
            self.assertTrue(flags & part, part)
        for part in (Qt.FramelessWindowHint, Qt.WindowMinimizeButtonHint,
                     Qt.WindowMaximizeButtonHint, Qt.WindowStaysOnTopHint):
            self.assertFalse(flags & part, part)

    def test_windows_shows_the_title_in_the_interface_language(self):
        with mock.patch.object(cp.sys, 'platform', 'win32'):
            popup = cp.CorrectionPopup(player=AudioPlayer(
                stream_factory=lambda *args: FakeStream(*args)))
        self.addCleanup(popup.deleteLater)
        self.assertEqual(popup.windowTitle(), cp.tr(cp.TITLE_TEXT))
        self.assertEqual(self.popup.windowTitle(), cp.WINDOW_TITLE, 'elsewhere rules match it')

    def test_the_x_keeps_an_edit_as_a_draft_like_esc(self):
        for close in (self.popup.close, lambda: QTest.keyClick(self.popup.edit, Qt.Key_Escape)):
            self.open(settle=False)
            self.popup.edit.setPlainText('half done')
            close()
            self.assertFalse(self.popup.isVisible())
            self.open(settle=False)
            self.assertEqual(self.popup.edit.toPlainText(), 'half done')
            self.popup.edit.setPlainText('')
            self.popup.close()
            self.popup.state.drafts.clear()

    def test_a_maximise_from_the_window_manager_is_taken_back_and_not_remembered(self):
        self.open()
        size = self.popup.size()
        self.popup.resize(1500, 1300)       # X11 may tell the new size before the new state
        self.popup.setWindowState(Qt.WindowMaximized)
        assert_within(self, lambda: not self.popup.isMaximized() and self.popup.size() == size,
                      'the maximise is taken back')
        self.popup.close()
        self.assertNotIn('w', self.saved() or {})

    def test_a_maximise_the_window_manager_does_not_take_back_is_not_remembered(self):
        # awesome: the window keeps the size of the screen
        self.open()
        with mock.patch.object(self.popup, 'fit_to_screen') as fit:
            self.popup.resize(1500, 1300)
            self.popup.setWindowState(Qt.WindowMaximized)
            assert_within(self, lambda: fit.called, 'the size is asked for')
            self.popup.close()
        self.assertNotIn('w', self.saved() or {})

    def test_the_hotkey_brings_a_minimised_window_back(self):
        self.open()
        self.popup.setWindowState(Qt.WindowMinimized)
        self.popup.open_popup()
        self.assertFalse(self.popup.isMinimized())


class TheRoom(Case):
    def heights(self):
        return self.popup.list.height(), self.popup.committed.height(), self.popup.edit.height()

    def assert_whole(self):
        """Every part is inside the window and the list shows whole rows only."""
        popup = self.popup
        for widget in (popup.list, popup.committed, popup.edit, popup.timeline,
                       popup.verify_button, popup.shortcuts):
            rect = QRect(widget.mapTo(popup, QPoint(0, 0)), widget.size())
            self.assertTrue(popup.rect().contains(rect), (widget, rect))
            self.assertGreaterEqual(widget.height(), widget.minimumSizeHint().height()
                                    if widget is popup.shortcuts else widget.minimumHeight())
        self.assertEqual(popup.list.viewport().height(), popup.visible_rows() * popup._row_px)
        self.assertLessEqual(abs(popup.committed.height() - popup.edit.height()), 1)      # #96

    def test_the_default_size_shows_ten_rows(self):
        self.open()
        self.assertEqual(self.popup.size(), self.popup.default_size())
        self.assertEqual(self.popup.visible_rows(), cp.VISIBLE_ROWS)
        self.assert_whole()
        self.assertTrue(self.popup.reset_button.isHidden())

    def test_the_smallest_size_is_still_usable(self):
        self.open()
        self.size_to(1, 1)
        self.assertEqual(self.popup.size(), self.popup.minimumSize())
        self.assertLess(self.popup.height(), self.popup.default_size().height() - 100)
        self.assertEqual(self.popup.visible_rows(), cp.MIN_VISIBLE_ROWS)
        self.assert_whole()

    def test_a_higher_window_gives_the_room_to_the_list_and_the_boxes(self):
        self.open()
        before, rows = self.heights(), self.popup.visible_rows()
        fixed = self.popup.timeline.height(), self.popup.shortcuts.height()
        default = self.popup.default_size()
        self.size_to(default.width(), default.height() + 400)
        self.assert_whole()
        grown = [b - a for a, b in zip(before, self.heights())]
        self.assertEqual(sum(grown), 400)
        self.assertEqual(self.popup.visible_rows(), rows + 200 // self.popup._row_px)
        self.assertGreater(grown[2], 90, 'the text box too')
        self.assertEqual((self.popup.timeline.height(), self.popup.shortcuts.height()), fixed)

    def test_every_height_on_the_way_keeps_everything_whole(self):
        self.open()
        width = self.popup.minimumWidth()
        rows = []
        for height in range(self.popup.minimumHeight(), 1100, 37):
            self.size_to(width, height)
            self.assert_whole()
            rows.append(self.popup.visible_rows())
        self.assertEqual(rows, sorted(rows), 'the list never shrinks in a growing window')

    def test_a_wider_window_gives_the_width_to_the_content(self):
        self.open()
        self.size_to(1400, self.popup.height())
        self.assert_whole()
        self.assertGreater(self.popup.edit.width(), 1300)
        self.assertGreater(self.popup.list.width(), 1300)

    def test_a_size_event_before_the_window_is_built_raises_nothing(self):
        popup = cp.CorrectionPopup.__new__(cp.CorrectionPopup)
        cp.QWidget.__init__(popup)
        self.addCleanup(popup.deleteLater)
        popup.resizeEvent(QResizeEvent(QSize(5, 5), QSize(4, 4)))
        self.assertFalse(popup._changed_by_user())


class NotOnWindows(Case):
    """The size hints are fixed, which a tiling window manager needs to float the window, and every
    open is at the default size at the pointer (maintainer, 2026-12-23)."""
    free = False
    assert_whole = TheRoom.assert_whole

    def test_which_systems(self):
        import importlib.util
        for platform, free in (('win32', True), ('linux', False), ('darwin', False)):
            with mock.patch.object(sys, 'platform', platform):
                spec = importlib.util.spec_from_file_location('popup_again', cp.__file__)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            self.assertEqual(module.FREE_SIZE, free, platform)

    def test_the_size_is_fixed_and_every_open_is_at_the_default(self):
        for _ in range(2):
            self.open()
            self.assertEqual(self.popup.minimumSize(), self.popup.maximumSize())
            self.assertEqual(self.popup.size(), self.popup.default_size())
            self.assert_whole()
            self.popup.setFixedSize(900, 800)       # a window manager's own resize
            QApplication.processEvents()
            self.popup.close()

    def test_a_size_from_the_window_manager_is_followed(self):
        self.open()
        row = self.popup._row_px
        for width, height, rows in (
                (1000, self.popup.default_size().height() + 12 * row, cp.VISIBLE_ROWS + 6),
                (760, self.popup._smallest.height(), cp.MIN_VISIBLE_ROWS)):
            self.popup.setFixedSize(width, height)
            QApplication.processEvents()
            self.assert_whole()
            self.assertEqual(self.popup.visible_rows(), rows)
            self.assertTrue(self.popup.reset_button.isHidden())

    def test_nothing_is_remembered_and_nothing_saved_is_used(self):
        self.open()
        self.popup.move(30, 40)
        self.popup.setFixedSize(900, 800)
        wait_out_timers(self, cp.SAVE_POSITION_DELAY_MS, 'a write of the position')
        self.popup.close()
        self.assertIsNone(self.saved())
        cp.save_position(QPoint(1, 2), QSize(900, 800))
        cp.QCursor.setPos(300, 60)
        self.open()
        self.assertEqual(self.popup.size(), self.popup.default_size())
        self.assertNotEqual(self.popup.pos(), QPoint(1, 2))
        self.assertTrue(self.popup.geometry().contains(cp.QCursor.pos()))

    def test_there_is_no_way_back_to_offer(self):
        self.open()
        self.popup.setFixedSize(900, 800)
        QTest.keyClick(self.popup.edit, Qt.Key_0, Qt.ControlModifier)
        QApplication.processEvents()
        self.assertEqual(self.popup.size(), QSize(900, 800))


class Remembered(Case):
    def test_a_size_the_user_drags_is_there_on_the_next_open(self):
        self.open()
        self.size_to(900, 800)
        self.popup.close()
        saved = self.saved()
        self.assertEqual((saved['w'], saved['h']), (900, 800))
        self.open()
        self.assertEqual(self.popup.size(), QSize(900, 800))
        self.assertFalse(self.popup.reset_button.isHidden())

    def test_dragged_back_to_the_default_size_it_is_the_default_again(self):
        self.open()
        self.size_to(900, 800)
        self.size_to(self.popup.default_size().width(), self.popup.default_size().height())
        self.popup.close()
        self.assertEqual(set(self.saved()), {'x', 'y'})

    def test_it_is_written_soon_after_the_drag_too(self):
        self.open()
        self.size_to(900, 800)
        assert_within(self, lambda: (self.saved() or {}).get('w') == 900, 'the size is written')

    def test_a_move_alone_remembers_no_size(self):
        self.open()
        self.popup.move(11, 12)
        self.popup.close()
        self.assertEqual(self.saved(), {'x': 11, 'y': 12})

    def test_what_happens_while_it_opens_is_not_the_users(self):
        self.open(settle=False)
        self.size_to(900, 800)
        self.popup.close()
        self.assertIsNone(self.saved())

    def test_a_size_cut_to_a_small_screen_is_not_the_users(self):
        small = QRect(0, 0, 1280, 520)
        self.open(small)
        self.assertLessEqual(self.popup.frameGeometry().height(), 520)
        self.popup.move(3, 4)
        self.popup.close()
        self.assertEqual(self.saved(), {'x': 3, 'y': 4})
        self.open(BIG)
        self.assertEqual(self.popup.size(), self.popup.default_size())

    def test_a_saved_size_too_large_for_the_screen_is_cut_and_kept(self):
        self.open()     # from its first show on it knows the size of its frame
        self.popup.close()
        cp.save_position(QPoint(0, 0), QSize(1500, 1400))
        self.open(QRect(0, 0, 1280, 688))
        self.assertLessEqual(self.popup.frameGeometry().width(), 1280)
        self.assertLessEqual(self.popup.frameGeometry().height(), 688)
        self.popup.close()
        self.assertEqual(cp.load_size(), QSize(1500, 1400), 'the large screen gets it back')

    def test_a_saved_size_below_the_smallest_is_raised(self):
        cp.save_position(QPoint(0, 0), QSize(10, 10))
        self.open()
        self.assertEqual(self.popup.size(), self.popup.minimumSize())

    def test_a_file_from_before_the_frame_still_places_the_window(self):
        os.makedirs(os.path.dirname(cp.position_path()))
        with open(cp.position_path(), 'w', encoding='utf-8') as f:
            f.write('{"x": 21, "y": 22}')
        self.open()
        self.assertEqual(self.popup.pos(), QPoint(21, 22))
        self.assertEqual(self.popup.size(), self.popup.default_size())

    def test_an_unusable_size_is_the_default(self):
        os.makedirs(os.path.dirname(cp.position_path()))
        for text in ('{"x": 1, "y": 2, "w": "9", "h": 9}', '{"x": 1, "y": 2, "w": -5, "h": 900}',
                     '{"x": 1, "y": 2, "w": 900}'):
            with open(cp.position_path(), 'w', encoding='utf-8') as f:
                f.write(text)
            self.assertIsNone(cp.load_size(), text)
            self.assertEqual(cp.load_position(), QPoint(1, 2))

    def test_a_wayland_window_remembers_its_size_only(self):
        self.open()
        with mock.patch.object(cp.QGuiApplication, 'platformName', return_value='wayland'):
            self.size_to(900, 800)
            self.popup.close()
        self.assertEqual(self.saved(), {'w': 900, 'h': 800})
        self.assertIsNone(cp.load_position())


class TheWayBack(Case):
    def test_the_button_and_the_key_go_back_to_the_default_size(self):
        self.open()
        for back in (lambda: QTest.mouseClick(self.popup.reset_button, Qt.LeftButton),
                     lambda: QTest.keyClick(self.popup.edit, Qt.Key_0, Qt.ControlModifier)):
            self.size_to(900, 800)
            self.assertFalse(self.popup.reset_button.isHidden())
            back()
            QApplication.processEvents()
            screen = QApplication.primaryScreen().availableGeometry()
            self.assertEqual(self.popup.width(), self.popup.default_size().width())
            self.assertLessEqual(self.popup.frameGeometry().height(), screen.height())
            self.assertTrue(self.popup.reset_button.isHidden())
            assert_within(self, lambda: 'w' not in (self.saved() or {'w': 0}),
                          'the default is remembered')
            wait_out_timers(self, cp.SETTLE_MS, 'our own change')

    def test_the_button_says_what_it_does_and_takes_no_focus(self):
        button = self.popup.reset_button
        self.assertEqual(button.toolTip(), cp.tr(cp.RESET_TEXT))
        self.assertEqual(button.accessibleName(), button.toolTip())
        self.assertEqual(button.focusPolicy(), Qt.NoFocus)


class Costs(Case):
    def test_a_drag_does_no_more_per_step_with_a_long_history(self):
        self.open()
        calls = []
        real = self.popup.panel.set_visible_rows
        with mock.patch.object(self.popup.panel, 'set_visible_rows',
                               side_effect=lambda rows: (calls.append(rows), real(rows))), \
                mock.patch.object(cp, 'save_position') as save, \
                mock.patch.object(self.popup.panel, '_rebuild') as rebuild:
            height = self.popup.height()
            for step in range(1, 40):
                self.size_to(900, height + step)
        self.assertLessEqual(len(calls), 1, 'only when the number of rows changes')
        save.assert_not_called()
        rebuild.assert_not_called()

    def test_an_activation_event_is_still_noticed(self):
        self.open()
        with mock.patch.object(self.popup, '_note_keyboard_state') as note:
            self.popup.changeEvent(QEvent(QEvent.ActivationChange))
        note.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
