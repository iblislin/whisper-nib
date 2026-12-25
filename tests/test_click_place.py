# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#343: which clicks and window changes after a paste keep it replaceable, and which must not.

TheRules asks last_paste.py with the answers of click_place.py given; Windows asks click_place.py with
user32 played; OnX11 has a real X server of its own (Xvfb), never the user's display, and real clicks.

Run:  python -m unittest tests.test_click_place -v      (OnX11 needs Xvfb and xdotool)
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import subprocess
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from wait_support import assert_within  # noqa: E402
from whisperwriter import click_place, last_paste  # noqa: E402
from whisperwriter.click_place import OTHER, OWN, TASKBAR  # noqa: E402
from whisperwriter.key_listener import KeyCode as K, PynputBackend  # noqa: E402
from whisperwriter.last_paste import LastPaste  # noqa: E402

TARGET, POPUP = '111', '222'


class Desktop:
    def __init__(self):
        self.place, self.front, self.drag, self.touch = None, TARGET, False, False

    def at(self, x, y, target):
        assert target == TARGET
        return self.place

    def foreground(self):
        return self.front

    def dragging(self):
        return self.drag

    def unseen_input(self):
        return self.touch


class Rules(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.desktop = Desktop()
        self.popup = False
        self.paste = LastPaste(popup_active=lambda: self.popup, monitor_ok=lambda: True,
                               clock=lambda: self.now, desktop=self.desktop, sleep=self.sleep)
        self.paste.arm('text ', TARGET)
        # the look after an Alt+Tab, in this thread
        self.paste._start_watch = self.paste._watch_switch
        self.later = None

    def sleep(self, seconds):
        self.now += seconds
        if self.later:
            self.later()

    def mouse(self, place, press=True, button=K.MOUSE_LEFT):
        self.desktop.place = place
        self.paste.on_activity('mouse', button, press, point=(5, 5))

    def click(self, place, button=K.MOUSE_LEFT):
        self.mouse(place, True, button)
        self.mouse(place, False, button)

    def key(self, key, press=True):
        self.paste.on_activity('key', key, press)

    def tap(self, key):
        self.key(key)
        self.key(key, False)

    def kept(self, moves=0):
        self.assertIsNone(self.paste.replace_blocker('text ', TARGET, 0))
        self.assertEqual(self.paste.moves, moves)

    def refused(self, why='mouse was clicked'):
        self.assertIn(why, self.paste.replace_blocker('text ', TARGET, 0) or 'not refused')
        self.assertGreater(self.paste.moves, 0)     # the exact replacement (#85) hears of it as well


class AClick(Rules):
    def test_on_the_taskbar_keeps_the_paste(self):
        self.click(TASKBAR)
        self.kept()

    def test_on_a_window_of_ours_keeps_the_paste_with_any_button(self):
        for button in (K.MOUSE_LEFT, K.MOUSE_RIGHT, K.MOUSE_MIDDLE, None):
            self.click(OWN, button)
        self.kept()

    def test_our_tray_menu_keeps_the_paste(self):
        self.click(TASKBAR, K.MOUSE_RIGHT)
        self.click(OWN)
        self.kept()

    def test_a_menu_of_the_taskbar_refuses(self):
        self.click(TASKBAR, K.MOUSE_RIGHT)
        self.click(OTHER)
        self.refused()

    def test_no_further_button_is_excused_on_the_taskbar(self):
        for button in (K.MOUSE_MIDDLE, None):
            with self.subTest(button):
                self.paste.arm('text ', TARGET)
                self.click(TASKBAR, button)
                self.refused()

    def test_into_the_target_or_where_nobody_can_tell_refuses(self):
        self.click(None)
        self.refused()

    def test_in_another_program_refuses(self):
        self.click(OTHER)
        self.refused()

    def test_without_a_place_refuses(self):
        self.desktop.place = TASKBAR
        self.paste.on_activity('mouse', K.MOUSE_LEFT, True)
        self.refused()

    def test_taskbar_then_text_then_our_window_refuses(self):
        self.click(TASKBAR)
        self.popup = True           # it came to the front, and has the keyboard when the text is clicked
        self.mouse(None)
        self.popup = False
        self.mouse(None, False)
        self.click(OWN)
        self.popup = True
        self.refused()

    def test_into_the_target_refuses_although_the_popup_has_the_keyboard(self):
        self.popup = True
        self.click(None)
        self.refused()

    def test_elsewhere_while_the_popup_has_the_keyboard_keeps_the_paste(self):
        self.popup, self.desktop.front = True, POPUP    # an input method's candidates: a window of its own
        self.click(OTHER)
        self.kept()

    def test_with_a_touch_screen_a_click_is_no_proof(self):
        self.desktop.touch = True
        for place in (OWN, TASKBAR):
            self.paste.arm('text ', TARGET)
            self.click(place)
            self.refused()

    def test_with_a_touch_screen_the_popup_can_still_be_used(self):
        self.desktop.touch, self.popup, self.desktop.front = True, True, POPUP
        self.click(OWN)
        self.kept()

    def test_an_error_refuses(self):
        self.desktop.at = mock.Mock(side_effect=RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            self.click(OWN)
        self.assertFalse(self.paste.armed)


class AClickWhileWePaste(Rules):
    """Our own burst excuses the echo of our keys, never a click: we do not click."""

    def test_while_the_burst_begins(self):
        burst = self.paste.synthetic()
        self.addCleanup(burst.__exit__, None, None, None)

        def at(x, y, target):       # the burst starts while the server is asked whose window it is
            burst.__enter__()
        self.desktop.at = at
        self.mouse(None)
        self.refused()

    def test_in_the_time_of_the_echo(self):
        with self.paste.synthetic():
            pass
        self.click(None)
        self.refused()

    def test_between_the_paste_key_and_the_arming(self):
        with self.paste.synthetic():
            self.click(None)
            self.paste.arm('text ', TARGET)
        self.refused('while the text was pasted')

    def test_on_the_taskbar_meanwhile_keeps_the_paste(self):
        with self.paste.synthetic():
            self.click(TASKBAR)
            self.paste.arm('text ', TARGET)
        self.kept()

    def test_before_an_earlier_burst_does_not_count(self):
        self.click(None)
        with self.paste.synthetic():
            self.paste.arm('text ', TARGET)
        self.kept(moves=1)


class ThePopupHasJustLostTheKeyboard(Rules):
    """popup_active() goes on for 250 ms after that (IN_USE_GRACE_S)."""

    def setUp(self):
        super().setUp()
        self.popup = True

    def test_a_key_in_the_target_refuses(self):
        self.tap(K.LEFT)
        self.click(OWN)
        self.refused('key was pressed')

    def test_a_key_while_nobody_can_tell_the_window_refuses(self):
        self.desktop.front = None
        self.tap(K.LEFT)
        self.refused('key was pressed')

    def test_a_key_in_the_popup_keeps_the_paste(self):
        self.desktop.front = POPUP
        for key in (K.LEFT, K.ENTER, K.TAB):
            self.tap(key)
        self.kept()

    def test_a_click_on_the_candidates_of_an_input_method_for_the_target_refuses(self):
        self.click(OTHER)
        self.refused()


class NobodyWaitsForTheDesktop(Rules):
    """#343: the X server is asked without the lock, and what is asked for stops a replacement meanwhile."""

    def setUp(self):
        super().setUp()
        self.asked = []
        for name in ('at', 'foreground', 'dragging', 'unseen_input'):
            setattr(self.desktop, name, self.slow(name, getattr(self.desktop, name)))

    def slow(self, name, answer):
        def ask(*arguments):
            free = []

            def look():
                free.append(self.paste._lock.acquire(blocking=False))
                if free[0]:
                    self.paste._lock.release()
            thread = threading.Thread(target=look)
            thread.start()
            thread.join()
            self.asked.append((name, free[0], self.paste.replace_blocker('text ', TARGET, 0)))
            return answer(*arguments)
        return ask

    def test_each_question(self):
        self.click(TASKBAR)
        self.mouse(OWN)
        self.mouse(None, False)
        self.popup = True
        self.tap(K.A)
        self.assertEqual({name for name, _, _ in self.asked}, {'at', 'foreground', 'dragging', 'unseen_input'})
        self.assertEqual({free for _, free, _ in self.asked}, {True})
        self.assertNotIn(None, [blocker for _, _, blocker in self.asked])


class ADrag(Rules):
    def test_out_of_our_window_into_the_target_refuses(self):
        for popup in (False, True):
            with self.subTest(popup):
                self.popup = popup
                self.paste.arm('text ', TARGET)
                self.mouse(OWN)
                self.desktop.drag = True
                self.mouse(None, False)
                self.refused('dragged')

    def test_selecting_a_text_past_the_edge_of_our_window_keeps_the_paste(self):
        self.popup = True
        self.mouse(OWN)
        self.mouse(None, False)
        self.kept()

    def test_from_the_taskbar_into_the_target_refuses(self):
        self.mouse(TASKBAR)
        self.mouse(None, False)
        self.refused('dragged')


class AltTab(Rules):
    def switch(self, *keys, to=POPUP):
        self.key(K.ALT_LEFT)
        for key in keys or (K.TAB,):
            self.tap(key)
        self.later = lambda: setattr(self.desktop, 'front', to)
        self.key(K.ALT_LEFT, False)

    def test_that_changes_the_window_keeps_the_paste(self):
        for keys in ((K.TAB,), (K.TAB, K.TAB), (K.ESC,)):
            with self.subTest(keys):
                self.desktop.front = TARGET
                self.paste.arm('text ', TARGET)
                before = self.paste.moves
                self.switch(*keys)
                self.kept(moves=before + len(keys))     # an exact replacement under way has to stop

    def test_backwards_keeps_the_paste(self):
        self.key(K.SHIFT_LEFT)
        self.switch()
        self.kept(moves=1)

    def test_that_the_target_window_got_itself_refuses(self):
        self.switch(to=TARGET)
        self.refused('Alt+Tab did not change')

    def test_is_refused_until_the_other_window_is_seen(self):
        self.key(K.ALT_LEFT)
        self.tap(K.TAB)
        self.refused('not seen to change')

    def test_a_window_that_comes_much_later_is_no_proof(self):
        self.key(K.ALT_LEFT)
        self.tap(K.TAB)
        end = self.now + 2 * last_paste.SWITCH_LIMIT
        self.later = lambda: self.now > end and setattr(self.desktop, 'front', POPUP)
        self.key(K.ALT_LEFT, False)
        self.desktop.front = POPUP
        self.refused('Alt+Tab did not change')

    def test_an_unknown_window_in_front_refuses(self):
        self.desktop.front = None
        self.switch(to=None)
        self.refused('key was pressed')

    def test_with_a_touch_screen_refuses(self):
        self.desktop.touch = True
        self.switch()
        self.refused('key was pressed')

    def test_super_q_in_the_target_that_got_the_alt_tab_refuses(self):
        self.paste._start_watch = lambda switch: None       # it has not looked yet
        self.switch()
        self.key(K.META_LEFT)
        self.key(K.Q)
        self.desktop.front = POPUP
        self.refused('Alt+Tab was not seen')

    def test_a_click_on_ours_after_an_alt_tab_that_the_target_got_refuses(self):
        for place in (OWN, TASKBAR):
            with self.subTest(place):
                self.desktop.front, looks = TARGET, []
                self.paste.arm('text ', TARGET)
                self.paste._start_watch = looks.append
                self.key(K.ALT_LEFT)
                self.tap(K.TAB)
                self.key(K.ALT_LEFT, False)
                self.click(place)
                self.desktop.front = POPUP          # by the click, not by the Alt+Tab
                self.paste._watch_switch(looks[0])
                self.refused('Alt+Tab was not seen')

    def test_a_click_while_the_alt_tab_itself_is_being_judged_refuses(self):
        for question in ('unseen_input', 'foreground'):
            with self.subTest(question):
                self.desktop.front, looks = TARGET, []
                self.paste.arm('text ', TARGET)
                self.paste._start_watch = looks.append
                answer = getattr(self.desktop, question)

                def ask(question=question, answer=answer):      # the mouse listener's thread, meanwhile
                    setattr(self.desktop, question, answer)
                    self.click(TASKBAR)
                    return answer()
                self.key(K.ALT_LEFT)
                setattr(self.desktop, question, ask)
                self.tap(K.TAB)
                self.key(K.ALT_LEFT, False)
                self.desktop.front = POPUP
                for look in looks:
                    self.paste._watch_switch(look)
                self.refused('Alt+Tab was not seen')

    def test_an_alt_tab_while_a_click_is_being_judged_refuses(self):
        self.key(K.ALT_LEFT)

        def at(x, y, target):
            self.key(K.TAB)
            return TASKBAR
        self.desktop.at = at
        self.paste.on_activity('mouse', K.MOUSE_LEFT, True, point=(5, 5))
        self.refused('Alt+Tab was not seen')

    def test_the_same_when_the_window_is_seen_before_the_click_is_heard_of(self):
        self.key(K.ALT_LEFT)
        self.tap(K.TAB)
        self.desktop.front = POPUP                  # X11: the click has done it already
        self.later = lambda: self.click(OWN)        # and is told between two looks
        self.key(K.ALT_LEFT, False)
        self.refused('Alt+Tab was not seen')

    def test_typing_after_it_refuses(self):
        self.switch()
        self.tap(K.A)
        self.refused('key was pressed')

    def test_a_tab_without_alt_refuses(self):
        self.tap(K.ALT_LEFT)
        self.tap(K.TAB)
        self.refused('key was pressed')

    def test_a_tab_with_ctrl_and_alt_refuses(self):
        self.key(K.CTRL_LEFT)
        self.switch()
        self.refused('key was pressed')

    def test_another_key_with_alt_refuses(self):
        self.switch(K.F)
        self.refused('key was pressed')

    def test_an_alt_whose_release_was_lost_excuses_nothing(self):
        self.key(K.ALT_LEFT)
        self.now += last_paste.META_HOLD_TTL + 1
        self.tap(K.TAB)
        self.refused('key was pressed')

    def test_the_next_paste_does_not_wait_for_an_old_one(self):
        self.key(K.ALT_LEFT)
        self.tap(K.TAB)
        self.paste.arm('text ', TARGET)
        self.assertIsNone(self.paste.replace_blocker('text ', TARGET, 0))

    def test_the_look_runs_on_a_thread_of_its_own(self):
        del self.paste._start_watch
        self.switch()
        assert_within(self, lambda: self.paste._switch is None, 'the look at the window in front')
        self.assertTrue(self.paste.armed)


class User32:
    """window: (process, class, root)."""
    SHELL, TEXT, APP, US = 10, 20, 30, 40

    def __init__(self):
        self.windows = {
            1: (self.SHELL, 'Progman', 1), 2: (self.SHELL, 'Shell_TrayWnd', 2),
            3: (self.SHELL, 'MSTaskListWClass', 2), 4: (self.SHELL, 'TaskListThumbnailWnd', 4),
            5: (self.SHELL, 'NotifyIconOverflowWindow', 5), 6: (self.SHELL, 'CabinetWClass', 6),
            7: (self.TEXT, 'Notepad', 7), 8: (self.TEXT, 'Edit', 7), 9: (self.TEXT, '#32768', 9),
            10: (self.US, 'Qt6122QWindowIcon', 10), 11: (self.US, 'Qt6122QWindowToolSaveBits', 11),
            12: (self.APP, 'Shell_TrayWnd', 12), 13: (self.APP, 'Chrome_WidgetWin_1', 13),
            14: (self.APP, 'ApplicationFrameWindow', 14), 15: (self.TEXT, 'Windows.UI.Core.CoreWindow', 14),
            16: (self.US, 'CLIPBRDWNDCLASS', 16), 17: (self.SHELL, '#32768', 17),       # a menu
        }
        self.through, self.aware, self.captured, self.pens = {11}, True, 0, 0

    def window_from_point(self, x, y):
        return x

    def root_of(self, window):
        return self.windows[window][2] if window in self.windows else 0

    def process_of(self, window):
        return self.windows[window][0] if window in self.windows else 0

    def class_of(self, window):
        return self.windows[window][1]

    def mouse_goes_through(self, window):
        return window in self.through

    def capture(self):
        return self.captured

    def foreground(self):
        return 7

    def shell_window(self):
        return 1

    def digitizer(self):
        return self.pens

    def per_monitor_aware(self):
        return self.aware


class Windows(unittest.TestCase):
    def setUp(self):
        self.api = User32()
        self.desktop = click_place.WindowsDesktop(self.api, own_process=User32.US)

    def at(self, window, target='7'):
        return self.desktop.at(window, 0, target)

    def test_the_taskbar_its_buttons_and_its_previews(self):
        self.assertEqual([self.at(window) for window in (2, 3, 4, 5)], [TASKBAR] * 4)

    def test_what_acts_when_it_is_clicked_is_not_the_taskbar(self):
        self.assertEqual([self.at(window) for window in (6, 17)], [OTHER] * 2)

    def test_a_window_that_only_calls_itself_the_taskbar(self):
        self.assertEqual(self.at(12), OTHER)

    def test_our_windows(self):
        self.assertEqual(self.at(10), OWN)
        self.assertEqual(self.at(10, target=None), OWN)

    def test_our_windows_when_one_of_them_is_the_target(self):
        self.assertEqual([self.at(window, target='10') for window in (10, 16)], [None] * 2)
        self.assertEqual(self.at(2, target='10'), TASKBAR)

    def test_a_label_of_ours_that_lets_the_mouse_through(self):
        self.assertIsNone(self.at(11))

    def test_the_target_its_fields_and_its_menus(self):
        self.assertEqual([self.at(window) for window in (7, 8, 9)], [None] * 3)

    def test_a_store_app_whose_content_is_another_process(self):
        self.assertIsNone(self.at(15, target='14'))
        self.assertIsNone(self.at(15, target='7'))

    def test_the_taskbar_when_the_shell_itself_is_the_target(self):
        self.assertIsNone(self.at(2, target='6'))       # a file renamed in the Explorer

    def test_what_nobody_can_tell(self):
        self.assertIsNone(self.at(0))                   # no window there
        self.assertIsNone(self.at(99))                  # gone
        self.assertIsNone(self.at(2, target='99'))      # the target has gone
        self.assertIsNone(self.at(2, target=None))
        self.api.aware = False
        self.assertIsNone(self.at(2))

    def test_the_window_in_front_has_the_form_of_the_target(self):
        self.assertEqual(self.desktop.foreground(), '7')

    def test_a_drag_is_told_by_who_has_the_mouse(self):
        for window, drag in ((10, False), (16, True), (0, True), (13, True)):
            self.api.captured = window
            self.assertEqual(self.desktop.dragging(), drag, window)

    def test_touch_and_pen(self):
        self.assertFalse(self.desktop.unseen_input())
        self.api.pens = 0x80 | 0x02
        self.assertTrue(self.desktop.unseen_input())

    @unittest.skipUnless(sys.platform == 'win32', 'the real user32')
    def test_the_real_calls_answer(self):
        real = click_place.WindowsDesktop()
        real.at(0, 0, None)
        real.foreground()
        self.assertIsInstance(real.dragging(), bool)
        self.assertIsInstance(real.unseen_input(), bool)
        self.assertEqual(real._api.root_of(real._api.shell_window()), real._api.shell_window())
        self.assertTrue(real._api.class_of(real._api.shell_window()))


# `windows.py NAME...`: the windows of another program; prints their numbers. A name with "dock" has that
# type; "framed" gets a frame made by another client, 10 px high above it, as a title bar.
PROGRAM = r'''
import sys, time
from Xlib import X, Xatom, display
d, manager = display.Display(), display.Display()
for name in sys.argv[1:]:
    name, x, y, w, h = name.split(',')
    x, y, w, h = int(x), int(y), int(w), int(h)
    window = d.screen().root.create_window(x, y, w, h, 0, X.CopyFromParent)
    if name == 'dock':
        window.change_property(d.intern_atom('_NET_WM_WINDOW_TYPE'), Xatom.ATOM, 32,
                               [d.intern_atom('_NET_WM_WINDOW_TYPE_DOCK')])
    window.map()
    d.sync()
    print('window', window.id, flush=True)
time.sleep(1000)
'''


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('Xvfb') and shutil.which('xdotool'),
                     'needs Xvfb and xdotool')
class OnX11(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        read, write = os.pipe()
        cls.server = subprocess.Popen(
            ['Xvfb', '-displayfd', str(write), '-screen', '0', '800x600x24', '-nolisten', 'tcp',
             '-noreset'],
            pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(write)
        with os.fdopen(read) as pipe:
            cls.name = f':{int(pipe.readline())}'
        cls.addClassCleanup(cls.server.wait)
        cls.addClassCleanup(cls.server.kill)

    def setUp(self):
        from Xlib import display
        patch = mock.patch.dict(os.environ, {'DISPLAY': self.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.ours = display.Display()
        self.addCleanup(self.ours.close)
        self.desktop = click_place.X11Desktop()
        self.addCleanup(lambda: self.desktop._display and self.desktop._display.close())
        # the target, a panel and a third program
        self.target, = self.program('target,0,0,200,200')
        self.panel, = self.program('dock,0,560,800,40')
        self.third, = self.program('other,400,0,200,200')
        self.mine = self.window(200, 0, 200, 200)

    def program(self, *windows):
        process = subprocess.Popen([sys.executable, '-c', PROGRAM, *windows], stdout=subprocess.PIPE,
                                   text=True)

        def end():
            process.kill()
            process.wait()
            process.stdout.close()
        self.addCleanup(end)
        found = []
        for line in process.stdout:         # (python-xlib may print a warning first)
            if line.startswith('window'):
                found.append(line.split()[1])
            if len(found) == len(windows):
                return found
        self.fail('the other program did not start')

    def window(self, x, y, w, h, parent=None):
        from Xlib import X
        made = (parent or self.ours.screen().root).create_window(x, y, w, h, 0, X.CopyFromParent)
        made.map()
        self.ours.sync()
        return made

    def at(self, x, y, target=None):
        return self.desktop.at(x, y, target or self.target)

    def test_whose_window_it_is(self):
        self.assertEqual(self.at(300, 50), OWN)
        self.assertEqual(self.at(300, 580), TASKBAR)
        self.assertEqual(self.at(500, 50), OTHER)
        self.assertIsNone(self.at(50, 50))
        self.assertIsNone(self.at(700, 300))            # no window at all

    def test_another_window_of_the_targets_program(self):
        text, menu = self.program('target,0,300,100,100', 'dock,200,300,100,100')
        self.assertIsNone(self.at(250, 350, text))

    def test_our_label_that_lets_the_mouse_through(self):
        from Xlib.ext import shape
        label = self.window(0, 0, 100, 100)
        self.assertEqual(self.at(50, 50), OWN)
        label.shape_rectangles(shape.SO.Set, shape.SK.Input, 0, 0, 0, [])
        self.ours.sync()
        self.assertIsNone(self.at(50, 50))

    def test_a_title_bar_is_told_by_what_is_in_the_frame(self):
        from Xlib import display
        manager = display.Display()     # (the same process: only what is inside may answer)
        self.addCleanup(manager.close)
        frame, = self.program('frame,0,300,100,110')
        for window, answer in ((self.mine.id, OWN), (int(self.target), None), (int(self.third), OTHER)):
            manager.create_resource_object('window', window).reparent(
                manager.create_resource_object('window', int(frame)), 0, 10)
            manager.sync()
            self.assertEqual(self.at(50, 305), answer)
            manager.create_resource_object('window', window).reparent(manager.screen().root, 600, 300)
            manager.sync()

    def test_a_panel_that_holds_the_targets_tray_icon(self):
        icon = self.window(700, 0, 40, 40, self.ours.create_resource_object('window', int(self.panel)))
        self.assertEqual(self.at(300, 580), TASKBAR)
        self.assertEqual(self.at(710, 580), OWN)
        self.assertEqual(self.at(300, 580, self.third), TASKBAR)
        self.assertIsNone(self.at(710, 580, str(icon.id)))

    def test_the_target_has_gone_or_there_is_none(self):
        self.assertIsNone(self.desktop.at(300, 580, None))
        self.assertEqual(self.desktop.at(300, 50, None), OWN)

    def test_a_server_that_does_not_answer(self):
        broken = click_place.X11Desktop(mock.Mock(side_effect=OSError('no display')))
        self.assertIsNone(broken.at(1, 1, self.target))
        self.assertIsNone(broken.foreground())
        self.assertTrue(broken.dragging())
        self.assertTrue(broken.unseen_input())

    def test_the_window_in_front(self):
        self.assertIsNone(self.desktop.foreground())
        root = self.ours.screen().root
        root.change_property(self.ours.intern_atom('_NET_ACTIVE_WINDOW'), 33, 32, [int(self.target)])
        self.ours.sync()
        self.assertEqual(self.desktop.foreground(), self.target)

    def test_a_drag_out_of_our_window(self):
        from Xlib import X
        self.assertFalse(self.desktop.dragging())
        self.mine.set_selection_owner(self.ours.intern_atom('XdndSelection'), X.CurrentTime)
        self.ours.sync()
        self.assertTrue(self.desktop.dragging())

    def test_this_server_has_no_touch_screen(self):
        self.assertFalse(self.desktop.unseen_input())

    def test_real_clicks_through_the_real_listener(self):
        paste = LastPaste(monitor_ok=lambda: True, desktop=self.desktop)
        seen = []

        def activity(*args, **where):
            paste.on_activity(*args, **where)
            seen.append(args)
        backend = PynputBackend(platform='linux')
        backend.on_activity = activity
        backend.start()
        listeners = backend.keyboard_listener, backend.mouse_listener

        def end():
            backend.stop()
            limit = time.monotonic() + 20
            while any(each.is_alive() for each in listeners) and time.monotonic() < limit:
                # (pynput's thread sees that it was stopped at the next event)
                subprocess.run(['xdotool', 'key', 'shift', 'click', '1'], check=True)
                listeners[0].join(0.05)
        self.addCleanup(end)

        def click(x, y, button='1'):
            seen.clear()
            subprocess.run(['xdotool', 'mousemove', str(x), str(y), 'click', button], check=True)
            assert_within(self, lambda: len(seen) == 2, 'the listener to see the click')
        for spot, armed in (((300, 580), True), ((300, 50), True), ((50, 50), False), ((500, 50), False)):
            with self.subTest(spot):
                paste.arm('text ', self.target)
                click(*spot)
                self.assertEqual(paste.armed, armed)
        paste.arm('text ', self.target)
        click(300, 580)
        click(50, 50)
        click(300, 50)
        self.assertFalse(paste.armed)
        paste.arm('text ', self.target)
        click(300, 580, '2')
        self.assertFalse(paste.armed)

    def test_what_a_click_costs(self):
        self.at(300, 580)
        took = []
        for _ in range(200):
            start = time.perf_counter()
            self.at(300, 580)
            took.append(time.perf_counter() - start)
        print(f'\nX11 at(): median {sorted(took)[100] * 1000:.2f} ms, most {max(took) * 1000:.2f} ms')


class ThisDesktop(unittest.TestCase):
    def test_a_windows_without_the_calls_cannot_tell(self):
        with mock.patch.object(click_place, '_User32', side_effect=AttributeError), \
                mock.patch.object(click_place.sys, 'platform', 'win32'):
            self.assertIsNone(click_place.this_desktop().at(1, 1, TARGET))

    def test_a_wayland_session_cannot_tell(self):
        with mock.patch('whisperwriter.wayland.session.is_wayland', return_value=True), \
                mock.patch.object(click_place.sys, 'platform', 'linux'):
            desktop = click_place.this_desktop()
        self.assertIsNone(desktop.at(1, 1, TARGET))
        self.assertIsNone(desktop.foreground())


if __name__ == '__main__':
    unittest.main()
