# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#564: Win+Q brings a correction window that is open on another virtual desktop or another monitor to the
user, and closes it only where they can see it and it has the keyboard.

Here the window system is a stand-in that says where the window is; what the real window managers say and do
is tried by `tools/wm-test/run.sh --summon`.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_correction_summon
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import window_here  # noqa: E402
from whispernib.audio_player import AudioPlayer  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402
from whispernib.window_here import AWAY, HERE  # noqa: E402
from label_writes import workers_done  # noqa: E402
from test_correction_popup import FakeStream, make_recordings  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from widget_support import close_and_delete  # noqa: E402

LEFT, RIGHT = QRect(0, 0, 1600, 1200), QRect(1600, 0, 2000, 1400)
# Windows of other programs. Offscreen, Qt numbers the windows of this process 1, 2, 3 ...: a small number here is one
# day that of a window of ours, and the popup takes the "other program" for it (88 did, on GitHub, 2026-12-30).
OTHER = '900000077'        # the one that is in front
SECOND, THIRD = '900000088', '900000055'


class Screen:
    def __init__(self, area):
        self.area = area

    def geometry(self):
        return self.area

    availableGeometry = geometry

    def devicePixelRatio(self):
        return 1.0


class TwoMonitors:
    """In the place of QApplication in correction_popup: two screens; the rest is the real one's."""
    both = [Screen(LEFT), Screen(RIGHT)]

    def __getattr__(self, name):
        return getattr(QApplication, name)

    def screens(self):
        return self.both

    def primaryScreen(self):
        return self.both[0]

    def screenAt(self, point):
        return next((screen for screen in self.both if screen.area.contains(point)), None)


class Pointer:
    def __init__(self):
        self.at = QPoint(300, 300)

    def pos(self):
        return self.at

    def setPos(self, point):
        self.at = point


class Desktops:
    """The window system: where the popup is, where the window in front is, whether it can be brought."""
    can_tell = True

    def foreground(self):
        return None

    def __init__(self):
        self.where, self.front_place, self.answer = HERE, (100, 100, 800, 600), True
        self.brought = []

    def look(self, window, front):
        return self.where

    def place_of(self, window):
        return self.front_place if window else None

    def bring(self, window, front):
        self.brought.append(front)
        if self.answer:
            self.where = HERE
        return lambda: self.answer


class Case(unittest.TestCase):
    free = False        # True: as on Windows, where place and size are the user's

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pointer, self.desktops, self.front = Pointer(), Desktops(), OTHER
        for patch in (mock.patch.object(cp, 'FREE_SIZE', self.free),
                      mock.patch.object(cp, 'QApplication', TwoMonitors()),
                      mock.patch.object(cp, 'QCursor', self.pointer),
                      mock.patch.object(cp, 'active_window_id', lambda: self.front),
                      mock.patch.dict(os.environ, {
                          cp.RECORDINGS_DIR_ENV: tmp.name, 'APPDATA': os.path.join(tmp.name, 'appdata')})):
            patch.start()
            self.addCleanup(patch.stop)
        make_recordings(tmp.name)
        self.popup = cp.CorrectionPopup(player=AudioPlayer(stream_factory=lambda *args: FakeStream(*args)))
        self.popup.desktops = self.desktops
        self.active = False
        self.popup.isActiveWindow = lambda: self.active
        self.addCleanup(workers_done)
        self.addCleanup(close_and_delete, self.popup)
        self.popup.open_popup()
        wait_out_timers(self, cp.SETTLE_MS, "the window manager's own placement")

    def own(self):
        return str(int(self.popup.winId()))

    def saved(self):
        try:
            with open(cp.position_path(), encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def monitor(self):
        return LEFT if LEFT.contains(self.popup.frameGeometry().center()) else RIGHT

    def user_goes_right(self):
        self.desktops.front_place = (2000, 100, 800, 600)
        self.pointer.at = QPoint(2100, 400)


class TheTable(Case):
    """The rows of the issue, for the key."""

    def test_closed_it_opens(self):
        self.popup.close()
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.desktops.brought, [])

    def test_here_with_the_keyboard_it_is_closed(self):
        self.front = self.own()
        self.popup.toggle()
        self.assertFalse(self.popup.isVisible())

    def test_here_without_the_keyboard_it_gets_it_and_does_not_move(self):
        before = self.popup.pos()
        with mock.patch.object(self.popup, 'activateWindow') as activate:
            self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        activate.assert_called_once_with()
        self.assertEqual((self.popup.pos(), self.desktops.brought), (before, []))

    def test_on_another_desktop_it_comes_and_gets_the_keyboard(self):
        self.desktops.where = AWAY
        with mock.patch.object(self.popup, 'activateWindow') as activate:
            self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.desktops.brought, [OTHER])
        activate.assert_called_once_with()

    def test_on_another_desktop_it_is_not_closed_when_qt_calls_it_active(self):
        # Qt does so after a request for the keyboard that awesome or i3 refused
        self.desktops.where, self.active = AWAY, True
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.desktops.brought, [OTHER])

    def test_here_it_is_not_closed_when_only_qt_calls_it_active(self):
        self.active = True
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())

    def test_nor_when_the_system_names_no_active_window(self):
        self.front, self.active = None, True
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())

    def test_without_xdotool_the_system_is_asked_for_the_window_in_front(self):
        self.front, self.desktops.foreground = None, self.own
        self.popup.toggle()
        self.assertFalse(self.popup.isVisible())

    def test_without_an_answer_it_comes(self):
        self.desktops.where, self.active = None, True
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.desktops.brought, [OTHER])

    def test_without_an_answer_the_key_still_closes_it_when_it_has_the_keyboard(self):
        self.desktops.where, self.front = None, self.own()
        self.popup.toggle()
        self.assertFalse(self.popup.isVisible())

    def test_on_another_monitor_it_comes_to_that_of_the_window_in_front(self):
        self.assertEqual(self.monitor(), LEFT)      # control
        self.user_goes_right()
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.monitor(), RIGHT)

    def test_the_window_in_front_goes_before_the_pointer(self):
        self.pointer.at = QPoint(2100, 400)
        self.popup.toggle()
        self.assertEqual(self.monitor(), LEFT)

    def test_with_no_window_in_front_it_comes_to_the_monitor_of_the_pointer(self):
        self.front, self.pointer.at = None, QPoint(2100, 400)
        self.popup.toggle()
        self.assertEqual(self.monitor(), RIGHT)

    def test_with_the_keyboard_it_is_closed_wherever_the_pointer_is(self):
        self.front, self.desktops.front_place = self.own(), None
        self.pointer.at = QPoint(2100, 400)
        self.popup.toggle()
        self.assertFalse(self.popup.isVisible())

    def test_minimised_it_is_restored_here(self):
        self.popup.setWindowState(Qt.WindowMinimized)
        self.desktops.where = AWAY
        self.popup.toggle()
        self.assertFalse(self.popup.isMinimized())
        self.assertTrue(self.popup.isVisible())

    def test_on_a_system_that_cannot_be_asked_it_is_as_before(self):
        self.user_goes_right()
        self.desktops.where = AWAY
        self.desktops.can_tell = False
        before = self.popup.pos()
        self.popup.toggle()         # without the keyboard: gets it, where it is
        self.assertEqual((self.popup.isVisible(), self.popup.pos(), self.desktops.brought), (True, before, []))
        self.active = True
        self.popup.toggle()         # Qt's word counts there: a Wayland window has no other
        self.assertFalse(self.popup.isVisible())


class WhatItKeeps(Case):
    def test_the_work_is_as_it_was(self):
        self.popup.list.setCurrentRow(3)
        edit = self.popup.edit
        edit.setPlainText('改到一半的句子')
        cursor = edit.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText('。')
        cursor.setPosition(1)
        cursor.setPosition(3, QTextCursor.KeepAnchor)
        edit.setTextCursor(cursor)

        def work():
            cursor = edit.textCursor()
            return (self.popup.list.currentRow(), edit.toPlainText(), cursor.anchor(), cursor.position(),
                    edit.document().isUndoAvailable(), self.popup.focusWidget())
        before = work()
        self.assertEqual(before, (3, '改到一半的句子。', 1, 3, True, edit))      # control
        for how, answer in (('it is brought', True), ('it is shown anew', False)):
            with self.subTest(how):
                self.desktops.where, self.desktops.answer = AWAY, answer
                self.user_goes_right()
                self.popup.toggle()
                self.assertEqual(work(), before)

    def test_the_key_on_a_window_that_is_here_keeps_the_selection(self):
        edit = self.popup.edit
        edit.setPlainText('改到一半的句子')
        cursor = edit.textCursor()
        cursor.setPosition(1)
        cursor.setPosition(3, QTextCursor.KeepAnchor)
        edit.setTextCursor(cursor)
        for part in (edit, self.popup.list):
            with self.subTest(part=type(part).__name__):
                part.setFocus()
                self.assertIs(self.popup.focusWidget(), part)       # control
                with mock.patch.object(self.popup, 'activateWindow') as activate:
                    self.popup.toggle()
                activate.assert_called_once_with()      # control: it asked for the keyboard, it was not closed
                self.assertEqual((edit.textCursor().anchor(), edit.textCursor().position(), self.popup.focusWidget()),
                                 (1, 3, part))

    def test_what_it_plays_goes_on(self):
        for how, answer in (('it is brought', True), ('it is shown anew', False)):
            with self.subTest(how), mock.patch.object(self.popup.player, 'stop') as stop:
                self.desktops.where, self.desktops.answer = AWAY, answer
                self.popup.toggle()
                stop.assert_not_called()
        with mock.patch.object(self.popup.player, 'stop') as stop:
            self.popup.close()
        stop.assert_called_once_with()      # control: a real end stops it

    def test_the_next_paste_goes_into_the_window_in_front(self):
        self.desktops.where, self.front = AWAY, SECOND
        self.popup.toggle()
        self.assertEqual((self.popup._prev, self.popup._not_meant), (SECOND, False))

    def test_with_nothing_in_front_the_target_stays(self):
        self.desktops.where, self.front = AWAY, None
        self.popup.toggle()
        self.assertEqual(self.popup._prev, OTHER)


class TheTray(Case):
    def test_it_comes_and_pastes_as_an_open_from_the_tray_does(self):
        self.desktops.where = AWAY
        self.popup.open_popup(THIRD, from_tray=True)
        self.assertEqual(self.desktops.brought, [OTHER])
        self.assertEqual((self.popup._prev, self.popup._not_meant), (THIRD, True))

    def test_it_comes_to_the_monitor_of_the_pointer(self):
        self.pointer.at = QPoint(2100, 400)     # the window in front is still the one on the left
        self.popup.open_popup(THIRD, from_tray=True)
        self.assertEqual(self.monitor(), RIGHT)

    def test_with_the_keyboard_it_is_never_closed_and_never_its_own_target(self):
        self.front, self.pointer.at = self.own(), QPoint(2100, 400)
        self.popup.open_popup(None, from_tray=True)     # nobody knows where the newest entry went
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.monitor(), RIGHT)         # control: it was brought
        self.assertEqual((self.popup._prev, self.popup._not_meant), (OTHER, False))

    def test_here_it_only_gets_the_keyboard(self):
        self.popup.open_popup(THIRD, from_tray=True)
        self.assertEqual((self.desktops.brought, self.popup._prev), ([], OTHER))


class HowItComes(Case):
    def test_on_its_monitor_it_stays_while_the_pointer_is_inside(self):
        self.pointer.at = self.popup.geometry().center()
        before = self.popup.pos()
        for front in (OTHER, None):
            with self.subTest(front=front):
                self.desktops.where, self.front = AWAY, front
                self.popup.toggle()
                self.assertEqual(self.popup.pos(), before)

    def test_else_it_comes_to_the_pointer(self):
        self.pointer.at = QPoint(100, 100)
        self.desktops.where = AWAY
        self.popup.toggle()
        self.assertTrue(self.popup.geometry().contains(self.pointer.at))
        self.assertEqual(self.pointer.at, QPoint(100, 100))

    def test_the_place_is_asked_for_after_the_desktop_when_nothing_is_in_front(self):
        # awesome takes it to the first monitor then. Qt asks only for a place that differs from the last one.
        self.front, self.pointer.at = None, self.popup.geometry().center()
        places, bring = [self.popup.pos()], self.desktops.bring
        self.desktops.where = AWAY
        self.desktops.bring = lambda *asked: (places.append(self.popup.pos()), bring(*asked))[1]
        self.popup.toggle()
        self.assertEqual(self.popup.pos(), places[0])
        self.assertNotEqual(places[1], self.popup.pos())

    def test_a_system_that_cannot_be_asked_shows_it_anew(self):
        self.desktops.where, self.desktops.answer = AWAY, False
        with mock.patch.object(self.popup, 'show', wraps=self.popup.show) as show:
            self.popup.toggle()
        show.assert_called_once_with()
        self.assertTrue(self.popup.isVisible())

    def test_a_manager_that_takes_no_notice_gets_it_anew(self):
        self.desktops.where = AWAY
        self.desktops.bring = lambda window, front: lambda: True
        with mock.patch.object(self.popup, 'show', wraps=self.popup.show) as show:
            self.popup.toggle()
            show.assert_not_called()
            assert_within(self, lambda: show.called, 'it is shown anew')
        self.assertTrue(self.popup.isVisible())

    def test_one_that_has_come_is_left_alone(self):
        self.desktops.where = AWAY
        with mock.patch.object(self.popup, 'show', wraps=self.popup.show) as show:
            self.popup.toggle()
            wait_out_timers(self, cp.ARRIVED_MS, 'the second look')
        show.assert_not_called()

    def test_closed_while_the_system_thinks_it_stays_closed(self):
        answer = [None]
        self.desktops.where = AWAY
        self.desktops.bring = lambda window, front: lambda: answer[0]
        self.popup.toggle()
        self.popup.close()
        answer[0] = False
        wait_out_timers(self, cp.BRING_MS, 'the answer')
        self.assertFalse(self.popup.isVisible())

    def test_a_system_that_never_answers_does_not_hold_the_keyboard_back(self):
        self.desktops.where = AWAY
        self.desktops.bring = lambda window, front: lambda: None
        with mock.patch.object(self.popup, 'activateWindow') as activate:
            self.popup.toggle()
            activate.assert_not_called()
            assert_within(self, lambda: activate.called, 'it asks for the keyboard')


class TheUsersPlace(Case):
    """Windows: position and size are remembered, and only what the user did."""
    free = True

    def test_it_comes_to_the_same_spot_of_the_other_monitor_and_that_is_not_remembered(self):
        self.popup.move(QPoint(0, 0))
        assert_within(self, lambda: self.saved() is not None, 'the place of the user is written')
        self.assertEqual((self.saved()['x'], self.saved()['y']), (0, 0))        # control
        self.user_goes_right()
        self.popup.toggle()
        self.assertEqual(self.popup.pos(), RIGHT.topLeft())
        wait_out_timers(self, cp.SETTLE_MS, 'the move of the program')
        self.popup.close()
        self.assertEqual((self.saved()['x'], self.saved()['y']), (0, 0))

    def test_a_move_of_the_user_just_before_is_still_written(self):
        self.popup.move(QPoint(40, 50))
        self.assertTrue(self.popup._save_timer.isActive())      # control
        self.user_goes_right()
        self.popup.toggle()
        self.assertEqual((self.saved()['x'], self.saved()['y']), (40, 50))

    def test_a_remembered_place_on_the_monitor_of_the_user_is_taken(self):
        cp.save_position(QPoint(1700, 120))
        self.user_goes_right()
        self.popup.toggle()
        self.assertEqual(self.popup.pos(), QPoint(1700, 120))

    def test_on_another_desktop_of_its_monitor_it_does_not_move(self):
        before, self.pointer.at = self.popup.pos(), QPoint(5, 1190)
        self.desktops.where = AWAY
        self.popup.toggle()
        self.assertEqual((self.popup.pos(), self.pointer.at), (before, QPoint(5, 1190)))

    def test_the_same_spot(self):
        for frame, size, expected in (
                (QRect(0, 0, 800, 600), QSize(800, 600), QPoint(1600, 0)),
                (QRect(800, 600, 800, 600), QSize(800, 600), QPoint(2800, 800)),       # the far corner
                (QRect(400, 300, 800, 600), QSize(800, 600), QPoint(2200, 400)),       # the middle
                (QRect(-50, 900, 800, 600), QSize(800, 600), QPoint(1600, 800)),       # partly outside
                (QRect(0, 0, 1600, 1200), QSize(1600, 1200), QPoint(1600, 0)),         # no room at all
                (QRect(400, 300, 800, 600), QSize(2100, 1500), QPoint(1600, 0))):      # too large
            with self.subTest(frame=frame, size=size):
                self.assertEqual(cp.same_spot(frame, LEFT, RIGHT, size), expected)


class WhichMonitor(unittest.TestCase):
    def test_the_one_that_it_covers_most_of(self):
        both = [(0, 0, 1600, 1200), (1600, 0, 2000, 1400)]
        for place, expected in (((100, 100, 800, 600), 0), ((1700, 100, 800, 600), 1),
                                ((1300, 100, 800, 600), 1), ((1000, 100, 800, 600), 0),
                                ((0, 0, 1600, 1200), 0), ((-8, -8, 1616, 1216), 0),
                                ((0, 0, 3600, 1400), None),         # a desktop's background
                                ((5000, 0, 100, 100), None), (None, None)):
            with self.subTest(place):
                self.assertEqual(window_here.monitor_of(place, both), expected)


class FakeX:
    """A display of python-xlib with one window."""

    def __init__(self, viewable=True, its=0, shown=0):
        self.properties = {'_NET_WM_DESKTOP': its, '_NET_CURRENT_DESKTOP': shown}
        self.viewable, self.sent, self.window_id = viewable, [], None
        self.names = list(self.properties)

    def intern_atom(self, name):
        return self.names.index(name)

    def __window__(self):
        return self.window_id

    def screen(self):
        return SimpleNamespace(root=self)

    def create_resource_object(self, kind, number):
        self.window_id = number
        return self

    def get_attributes(self):
        from Xlib import X
        return SimpleNamespace(map_state=X.IsViewable if self.viewable else X.IsUnviewable)

    def get_full_property(self, name, kind):
        value = self.properties[self.names[name]]
        return None if value is None else SimpleNamespace(value=[value])

    def send_event(self, event, event_mask):
        self.sent.append((event, event_mask))

    def sync(self):
        pass

    def close(self):
        pass


@unittest.skipIf(sys.platform == 'win32', 'python-xlib')
class UnderX11(unittest.TestCase):
    def test_where_it_is(self):
        everywhere = window_here.EVERYWHERE
        for viewable, its, shown, front, expected in (
                (True, 0, 0, OTHER, HERE), (True, 0, 0, None, HERE),
                (False, 0, 2, OTHER, AWAY),
                (False, 0, 0, None, AWAY),          # awesome: another monitor's number; or minimised
                (True, 0, 2, OTHER, AWAY),          # KWin leaves it viewable
                (True, 0, 50, '5', HERE),           # it is in front itself
                (True, everywhere, 2, OTHER, HERE), (False, everywhere, 2, OTHER, AWAY),
                (True, None, 2, OTHER, HERE), (True, 0, None, OTHER, HERE)):
            with self.subTest(viewable=viewable, its=its, shown=shown, front=front):
                x = FakeX(viewable, its, shown)
                self.assertEqual(window_here.X11Desktops(open_display=lambda: x).look('5', front), expected)

    def test_a_question_that_fails_is_not_an_answer(self):
        def broken():
            raise OSError('no display')
        desktops = window_here.X11Desktops(open_display=broken)
        self.assertIsNone(desktops.look('5', OTHER))
        self.assertIsNone(desktops.place_of(OTHER))
        self.assertIs(desktops.bring('5', OTHER)(), False)

    def test_what_is_asked_for(self):
        from Xlib import X
        x = FakeX(its=0, shown=7)
        self.assertIs(window_here.X11Desktops(open_display=lambda: x).bring('5', OTHER)(), True)
        (event, mask), = x.sent
        self.assertEqual((x.window_id, x.names[event.client_type], list(event.data[1])[:2]), (5, '_NET_WM_DESKTOP', [7, 1]))
        self.assertEqual(mask, X.SubstructureRedirectMask | X.SubstructureNotifyMask)

    def test_a_window_on_every_desktop_stays_there(self):
        x = FakeX(viewable=False, its=window_here.EVERYWHERE, shown=7)
        self.assertIs(window_here.X11Desktops(open_display=lambda: x).bring('5', OTHER)(), True)
        self.assertEqual(x.sent, [])

    def test_a_manager_without_numbers_cannot_be_asked(self):
        x = FakeX(viewable=False, its=None, shown=None)
        self.assertIs(window_here.X11Desktops(open_display=lambda: x).bring('5', OTHER)(), False)


class Shell:
    """IVirtualDesktopManager's stand-in."""

    def __init__(self, on_it=True, desktop='C'):
        self.on_it, self.desktop, self.moved, self.threads = on_it, desktop, [], set()

    def is_on_shown_desktop(self, window):
        self.threads.add(threading.current_thread())
        if isinstance(self.on_it, Exception):
            raise self.on_it
        return self.on_it

    def desktop_of(self, window):
        return self.desktop

    def move(self, window, desktop):
        self.moved.append((window, desktop))


class UnderWindows(unittest.TestCase):
    def desktops(self, shell, minimised=False):
        return self.closed_later(window_here.WindowsDesktops(
            manager=lambda: shell, user32=SimpleNamespace(is_minimised=lambda window: minimised)))

    def closed_later(self, desktops):
        self.addCleanup(desktops.close)
        return desktops

    def test_where_it_is(self):
        for on_it, minimised, expected in ((True, False, HERE), (False, False, AWAY), (True, True, AWAY),
                                           (OSError('the shell is gone'), False, None)):
            with self.subTest(on_it=on_it, minimised=minimised), mock.patch.object(window_here, 'LIMIT_S', 10):
                shell = Shell(on_it)
                self.assertEqual(self.desktops(shell, minimised).look('5', OTHER), expected)
                self.assertNotIn(threading.current_thread(), shell.threads)

    def test_a_shell_that_stands_still_does_not_hold_the_window(self):
        go_on = threading.Event()
        shell = Shell()
        shell.is_on_shown_desktop = lambda window: go_on.wait(60)
        desktops = self.desktops(shell)
        self.addCleanup(go_on.set)
        with mock.patch.object(window_here, 'LIMIT_S', 0.01):
            self.assertIsNone(desktops.look('5', OTHER))

    def test_it_goes_to_the_desktop_of_the_window_in_front(self):
        shell = Shell()
        answer = self.desktops(shell).bring('5', OTHER)
        assert_within(self, lambda: answer() is not None, 'the shell has answered')
        self.assertIs(answer(), True)
        self.assertEqual(shell.moved, [(5, 'C')])

    def test_with_nothing_in_front_it_cannot_be_asked(self):
        for front, desktop in ((None, 'C'), (OTHER, None)):
            with self.subTest(front=front):
                shell = Shell(desktop=desktop)
                answer = self.desktops(shell).bring('5', front)
                assert_within(self, lambda: answer() is not None, 'the shell has answered')
                self.assertEqual((answer(), shell.moved), (False, []))

    def test_after_an_error_it_is_asked_anew(self):
        shells = [Shell(OSError('gone')), Shell(True)]
        desktops = self.closed_later(window_here.WindowsDesktops(
            manager=lambda: shells.pop(0), user32=SimpleNamespace(is_minimised=lambda window: False)))
        with mock.patch.object(window_here, 'LIMIT_S', 10):
            self.assertIsNone(desktops.look('5', OTHER))
            self.assertEqual(desktops.look('5', OTHER), HERE)

    def test_the_numbers_of_the_interface(self):
        guid = window_here.Guid.of(window_here._DesktopManager.INTERFACE)
        self.assertEqual((hex(guid.a), hex(guid.b), hex(guid.c), bytes(guid.d).hex()),
                         ('0xa5cd92ff', '0x29be', '0x454c', '8d04d82879fb3f1b'))

    @unittest.skipUnless(sys.platform == 'win32', 'the real shell')
    def test_the_real_interface_can_be_made(self):
        window_here._User32()
        made = window_here._DesktopManager()
        with self.assertRaises(OSError):
            made.is_on_shown_desktop(0)


class WhichSystem(unittest.TestCase):
    def test_wayland_and_tests_cannot_be_asked(self):
        with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'wayland'}):
            self.assertIs(type(window_here.this_system('xcb')), window_here.UnknownDesktops)
            self.assertIs(type(window_here.this_system('wayland')), window_here.UnknownDesktops)
        with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'x11'}):
            self.assertIs(type(window_here.this_system('offscreen')), window_here.UnknownDesktops)
            self.assertIs(type(window_here.this_system('xcb')), window_here.X11Desktops)

    def test_nobody_can_tell(self):
        desktops = window_here.UnknownDesktops()
        self.assertEqual((desktops.look('5', OTHER), desktops.place_of(OTHER), desktops.bring('5', OTHER)()),
                         (None, None, False))


if __name__ == '__main__':
    unittest.main()
