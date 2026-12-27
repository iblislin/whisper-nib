# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「Wayland」 block of the settings window (#49 step 7, ui/wayland_block.py): the paste permission's
state, the button that asks for it, a state change that comes from a worker thread, and where the
block appears (a Wayland session on Linux only, top of Recording options). Its hotkey half (step 8):
what each state says and offers.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import desktop_entry  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import wayland_block  # noqa: E402
from whispernib.ui.wayland_block import WaylandBlock  # noqa: E402
from whispernib.wayland import remote_keys, session, shortcut  # noqa: E402
from whispernib.wayland.shortcut import Status  # noqa: E402


class FakeRemote:
    def __init__(self, state=None, reason=None):
        self.state, self.reason, self.listeners, self.asked = state, reason, [], 0

    def set_up(self):
        self.asked += 1

    def change(self, state, reason=None):
        self.state, self.reason = state, reason
        for listener in self.listeners:
            listener(state, reason)


class TheBlock(unittest.TestCase):
    def block(self, state=None, gnome=True, reason=None):
        """The block on a page that is shown, as in the settings window (showing the page does not
        show a block that hid itself)."""
        self.remote = FakeRemote(state, reason)
        page = QWidget()
        self.addCleanup(page.deleteLater)
        block = WaylandBlock(self.remote, gnome=gnome, parent=page)
        QVBoxLayout(page).addWidget(block)
        page.show()
        return block

    def test_hidden_until_the_desktop_has_answered_and_where_it_has_no_portal(self):
        for state in (None, remote_keys.UNSUPPORTED):
            with self.subTest(state=state):
                self.assertFalse(self.block(state).isVisible())

    def test_each_state_and_its_button(self):
        for state, button in ((remote_keys.NOT_ASKED, 'Set up'), (remote_keys.REFUSED, 'Ask again'),
                              (remote_keys.ALLOWED_ONCE, 'Ask again'), (remote_keys.ALLOWED, None),
                              (remote_keys.ASKING, 'Set up')):
            with self.subTest(state=state):
                block = self.block(state)
                self.assertTrue(block.isVisible())
                self.assertIn('Paste into other programs', block.state_label.text())
                self.assertEqual(block.button.isVisible(), button is not None)
                if button:
                    self.assertEqual(block.button.text(), button)

    def test_no_second_request_while_the_dialog_is_open(self):
        block = self.block(remote_keys.ASKING)
        self.assertFalse(block.button.isEnabled())

    def test_the_button_asks_the_desktop(self):
        self.block(remote_keys.NOT_ASKED).button.click()
        self.assertEqual(self.remote.asked, 1)

    def test_what_gnomes_dialog_will_look_like_is_said_first(self):
        """#237: it is the tooltip of the state and of the button, in the states with a button (the
        header is over the hotkey too, step 8)."""
        block = self.block(remote_keys.NOT_ASKED)
        for widget in (block.state_label, block.button):
            self.assertIn('Allow Remote Interaction', widget.toolTip())
        other = self.block(remote_keys.NOT_ASKED, gnome=False)
        for widget in (other.state_label, other.button):
            self.assertNotIn('Allow Remote Interaction', widget.toolTip())
            self.assertIn('asks once whether', widget.toolTip())
        self.assertFalse([w for w in block.findChildren(QLabel) if 'Remote Desktop' in w.text()],
                         'no paragraph beside the button')

    def test_no_tooltip_while_there_is_nothing_to_ask_for(self):
        block = self.block(remote_keys.ALLOWED)
        self.assertEqual((block.state_label.toolTip(), block.button.toolTip()), ('', ''))
        self.remote.change(remote_keys.REFUSED)
        assert_within(self, lambda: block.button.toolTip() != '', 'the tip comes back')
        self.assertEqual(block.state_label.toolTip(), block.button.toolTip())

    def test_why_the_desktop_asks_again(self):
        block = self.block(remote_keys.ASKING, reason=remote_keys.TOKEN_LOST)
        self.assertIn('opened. The desktop no longer knew', block.state_label.text())

    def test_no_blank_between_chinese_sentences(self):
        self.addCleanup(back_to_source)
        use_language('zh_TW')
        text = self.block(remote_keys.ASKING, reason=remote_keys.TOKEN_LOST).state_label.text()
        self.assertIn('。桌面已不記得', text)

    def test_a_change_on_a_worker_thread_reaches_the_label(self):
        block = self.block(remote_keys.NOT_ASKED)
        worker = threading.Thread(target=self.remote.change, args=(remote_keys.ALLOWED,))
        worker.start()
        worker.join()
        assert_within(self, lambda: 'ready.' in block.state_label.text(), 'the new state')
        self.assertFalse(block.button.isVisible())

    def test_the_listener_holds_no_widget(self):
        self.block(remote_keys.NOT_ASKED)
        listener = self.remote.listeners[0]
        self.assertIs(listener.func, wayland_block._post)
        self.assertFalse([a for a in listener.args if isinstance(a, WaylandBlock)])


class FakeKeys:
    def __init__(self, status, desktop='gnome'):
        self.status, self.desktop, self.listeners, self.calls = status, desktop, [], []

    def first_trigger(self):
        return 'Control_R'

    def set_up(self):
        self.calls.append('set up')

    def configure(self):
        self.calls.append('configure')

    def change(self, status):
        self.status = status
        for listener in self.listeners:
            listener(status)


class TheHotkey(unittest.TestCase):
    """#49 step 8: what works on this desktop and what does not."""

    def block(self, state, reason=None, desktop='gnome', paste=remote_keys.UNSUPPORTED,
              program='/apps/W', **more):
        self.keys = FakeKeys(Status(state, reason, **more), desktop)
        page = QWidget()
        self.addCleanup(page.deleteLater)
        block = WaylandBlock(FakeRemote(paste), gnome=desktop == 'gnome', parent=page,
                             keys=self.keys, program=lambda: program)
        QVBoxLayout(page).addWidget(block)
        page.show()
        return block

    def shown(self, block):
        return {name for name in ('hotkey_button', 'configure_button', 'copy_button', 'line')
                if getattr(block, name).isVisible()}

    def test_what_each_state_offers(self):
        for state, reason, desktop, more, expected in (
                (shortcut.NOT_ASKED, None, 'gnome', {}, {'hotkey_button'}),
                (shortcut.NOT_ASKED, shortcut.NOT_POSSIBLE, 'gnome', {}, set()),
                (shortcut.ASKING, None, 'gnome', {}, {'hotkey_button'}),
                (shortcut.REFUSED, None, 'gnome', {}, {'hotkey_button'}),
                (shortcut.BOUND, None, 'gnome', {'configure': True}, {'configure_button'}),
                (shortcut.BOUND, None, 'gnome', {}, set()),
                (shortcut.LISTENER, None, 'kde', {'configure': True}, set()),
                (shortcut.NO_KEY, None, 'kde', {'configure': True}, {'configure_button'}),
                (shortcut.NO_KEY, None, 'hyprland', {}, {'copy_button', 'line'}),
                (shortcut.UNSUPPORTED, None, 'sway', {}, {'copy_button', 'line'})):
            with self.subTest(state=state, reason=reason, desktop=desktop):
                block = self.block(state, reason, desktop, **more)
                self.assertTrue(block.isVisible())
                self.assertEqual(self.shown(block), expected)

    def test_it_never_says_ready_where_only_x11_programs_work(self):
        for state in (shortcut.NOT_ASKED, shortcut.REFUSED, shortcut.UNSUPPORTED, shortcut.NO_KEY):
            with self.subTest(state=state):
                text = self.block(state).hotkey_label.text()
                self.assertIn('only while a program that uses X11 is in front', text)
                self.assertNotIn('ready', text)
        for state in (shortcut.BOUND, shortcut.LISTENER):
            with self.subTest(state=state):
                text = self.block(state).hotkey_label.text()
                self.assertIn('ready in every program', text)
                self.assertNotIn('X11', text)

    def test_no_release_the_desktops_key_and_a_key_it_cannot_take(self):
        text = self.block(shortcut.BOUND, keys=('Press Control_R',), no_release=True,
                          other=('mouse_back',)).hotkey_label.text()
        self.assertIn('Press Control_R', text)
        self.assertIn('press once to start and once more to end', text)
        self.assertRegex(text, r'Mouse Back.*only while')

    def test_a_key_the_desktop_uses_itself_is_not_called_ready(self):
        taken = (('f13', shortcut.SETTINGS),)
        for state in (shortcut.NOT_ASKED, shortcut.TAKEN):
            with self.subTest(state=state):
                text = self.block(state, taken=taken, only_taken=True).hotkey_label.text()
                self.assertIn('F13: the desktop opens its settings with this key', text)
                self.assertIn('F14 to F18 or the right Ctrl', text)
                self.assertIn('foot pedal', text)
                self.assertNotIn('ready', text)
                self.assertNotIn('X11', text, 'not even there does a press arrive')
        self.assertEqual(self.shown(self.block(shortcut.TAKEN, configure=True, taken=taken)),
                         {'configure_button'})

    def test_a_taken_key_beside_one_that_works(self):
        text = self.block(shortcut.BOUND, taken=(('print_screen', shortcut.SCREENSHOT),),
                          ).hotkey_label.text()
        self.assertIn('ready in every program', text)
        self.assertRegex(text, r'\n.*: the desktop takes a screenshot with this key')

    def test_the_line_and_its_copy(self):
        block = self.block(shortcut.UNSUPPORTED, desktop='sway')
        block.copy_button.click()
        self.assertEqual(QApplication.clipboard().text(),
                         'bindsym Control_R exec /apps/W --record toggle')

    def test_no_line_without_a_program_file(self):
        self.assertEqual(self.shown(self.block(shortcut.UNSUPPORTED, desktop='sway', program=None)),
                         set())

    def test_the_buttons_ask_the_desktop(self):
        self.block(shortcut.NOT_ASKED).hotkey_button.click()
        self.assertEqual(self.keys.calls, ['set up'])
        self.block(shortcut.BOUND, configure=True).configure_button.click()
        self.assertEqual(self.keys.calls, ['configure'])

    def test_the_file_and_gnomes_window_are_announced_on_the_button(self):
        tip = self.block(shortcut.NOT_ASKED).hotkey_button.toolTip()
        self.assertIn(desktop_entry.FILE_NAME, tip)
        self.assertIn('Add Keyboard Shortcuts', tip)

    def test_a_change_on_a_worker_thread_reaches_the_label(self):
        block = self.block(shortcut.ASKING)
        self.assertFalse(block.hotkey_button.isEnabled())
        worker = threading.Thread(target=self.keys.change, args=(Status(shortcut.BOUND),))
        worker.start()
        worker.join()
        assert_within(self, lambda: 'ready' in block.hotkey_label.text(), 'the new state')
        self.assertEqual(self.shown(block), set())

    def test_each_half_shows_by_itself(self):
        block = self.block(None, paste=remote_keys.ALLOWED)
        self.assertTrue(block.isVisible())
        self.assertFalse(block.hotkey_label.isVisible())
        block = self.block(shortcut.LISTENER)
        self.assertFalse(block.state_label.isVisible())
        self.assertFalse(self.block(None).isVisible())


class WhereItIs(unittest.TestCase):
    def window(self, environment, wayland):
        remote = FakeRemote(remote_keys.NOT_ASKED)
        with mock.patch.object(session, 'is_wayland', lambda environ=None: wayland), \
                mock.patch.object(remote_keys, 'shared', lambda: remote):
            return env_window(self, environment)

    def test_top_of_recording_options_in_a_wayland_session_on_linux(self):
        w = self.window(ENVIRONMENTS['linux (all tools)'], True)
        layout = w.tab_pages[sw.WAYLAND_TAB].widget().layout()
        self.assertIs(layout.itemAt(0).widget(), w.wayland_block)

    def test_not_in_an_x11_session_nor_on_windows(self):
        for environment, wayland in ((ENVIRONMENTS['linux (all tools)'], False),
                                     (ENVIRONMENTS['win32'], True)):
            with self.subTest(environment=environment.platform, wayland=wayland):
                self.assertIsNone(self.window(environment, wayland).wayland_block)


if __name__ == '__main__':
    unittest.main()
