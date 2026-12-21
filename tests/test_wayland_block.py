# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「Wayland」 block of the settings window (#49 step 7, ui/wayland_block.py): the paste permission's
state, the button that asks for it, a state change that comes from a worker thread, and where the
block appears (a Wayland session on Linux only, top of Recording options).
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

from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.ui import wayland_block  # noqa: E402
from whisperwriter.ui.wayland_block import WaylandBlock  # noqa: E402
from whisperwriter.wayland import remote_keys, session  # noqa: E402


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
        """#237: it is the tooltip of the title and of the button, in the states with a button."""
        block = self.block(remote_keys.NOT_ASKED)
        for widget in (block.header, block.button):
            self.assertIn('Allow Remote Interaction', widget.toolTip())
        other = self.block(remote_keys.NOT_ASKED, gnome=False)
        for widget in (other.header, other.button):
            self.assertNotIn('Allow Remote Interaction', widget.toolTip())
            self.assertIn('asks once whether', widget.toolTip())
        self.assertFalse([w for w in block.findChildren(QLabel) if 'Remote Desktop' in w.text()],
                         'no paragraph beside the button')

    def test_no_tooltip_while_there_is_nothing_to_ask_for(self):
        block = self.block(remote_keys.ALLOWED)
        self.assertEqual((block.header.toolTip(), block.button.toolTip()), ('', ''))
        self.remote.change(remote_keys.REFUSED)
        assert_within(self, lambda: block.button.toolTip() != '', 'the tip comes back')
        self.assertEqual(block.header.toolTip(), block.button.toolTip())

    def test_why_the_desktop_asks_again(self):
        block = self.block(remote_keys.ASKING, reason=remote_keys.TOKEN_LOST)
        self.assertIn('no longer knew', block.state_label.text())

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
