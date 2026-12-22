# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#180: in a Wayland session the program's windows go through XWayland, whatever launched it.

With Qt's own Wayland plugin the REC label takes the keyboard focus when it opens: no window type
keeps it off (measured in tools/gnome-test on GNOME 51: Tool and SplashScreen windows are focused,
ToolTip and Popup are not shown at all without a parent window), so the first dictation was judged
`own-window` and not pasted. packaging/linux/AppRun chose XWayland for the AppImage; a source
install (bin/whispernib, `python -m whisperwriter`) did not, until the program chose it itself.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import diagnostics  # noqa: E402
from whisperwriter.wayland import session  # noqa: E402

WAYLAND = {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'wayland-0', 'DISPLAY': ':0'}


class TheChoice(unittest.TestCase):
    def test_a_wayland_session_with_xwayland_gets_xcb(self):
        environ = dict(WAYLAND)
        self.assertEqual(session.prefer_xwayland(environ), 'xcb')
        self.assertEqual(environ['QT_QPA_PLATFORM'], 'xcb')

    def test_a_platform_the_user_chose_wins(self):
        for chosen in ('wayland', 'offscreen', 'xcb'):
            environ = dict(WAYLAND, QT_QPA_PLATFORM=chosen)
            self.assertIsNone(session.prefer_xwayland(environ))
            self.assertEqual(environ['QT_QPA_PLATFORM'], chosen)

    def test_without_xwayland_nothing_is_chosen(self):
        environ = {k: v for k, v in WAYLAND.items() if k != 'DISPLAY'}
        self.assertIsNone(session.prefer_xwayland(environ))
        self.assertNotIn('QT_QPA_PLATFORM', environ)

    def test_an_x11_session_is_left_alone(self):
        environ = {'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0'}
        self.assertIsNone(session.prefer_xwayland(environ))
        self.assertNotIn('QT_QPA_PLATFORM', environ)

    def test_an_empty_choice_counts_as_none(self):
        environ = dict(WAYLAND, QT_QPA_PLATFORM='')
        self.assertEqual(session.prefer_xwayland(environ), 'xcb')


class WhatTheWindowsRunOn(unittest.TestCase):
    """#236: the diagnostics page says it, in a Wayland session only."""

    def test_the_platform_plugin_decides_not_the_session(self):
        self.assertEqual(session.windows_on('xcb', WAYLAND), 'xwayland')
        self.assertEqual(session.windows_on('wayland', WAYLAND), 'wayland')
        self.assertIsNone(session.windows_on('offscreen', WAYLAND))

    def test_an_x11_session_and_windows_have_nothing_to_say(self):
        self.assertIsNone(session.windows_on('xcb', {'XDG_SESSION_TYPE': 'x11', 'DISPLAY': ':0'}))
        self.assertIsNone(session.windows_on('windows', {}))

    def test_the_diagnostics_page_has_the_row(self):
        def row(where):
            return dict(diagnostics.environment_rows(None, {'windows_on': where})).get(
                'Windows of this program')
        self.assertIn('other X11 programs can read what you type', row('xwayland'))
        self.assertIn('the status label takes the focus', row('wayland'))
        self.assertIsNone(row(None))


class TheProgramChoosesBeforeQt(unittest.TestCase):
    """The program's entry block makes the choice before anything creates a QApplication."""

    def test_the_main_block_calls_it_first(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as file:
            tree = ast.parse(file.read())
        block = next(node for node in tree.body if isinstance(node, ast.If)
                     and ast.unparse(node.test) == "__name__ == '__main__'")
        calls = [ast.unparse(node.func) for statement in block.body
                 for node in ast.walk(statement) if isinstance(node, ast.Call)]
        self.assertIn('wayland_session.prefer_xwayland', calls)
        first = calls.index('wayland_session.prefer_xwayland')
        for later in ('WhisperWriterApp', 'report_not_responding', 'report_still_starting',
                      'report_cannot_wake'):
            self.assertLess(first, calls.index(later), later)


if __name__ == '__main__':
    unittest.main()
