# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The routes of a clipboard paste (#49, docs/wayland-design.md sections 3 and 4): the order in which
InputSimulator asks a route for each step.

What X11Route and WindowsRoute do is pinned by tests/rewrite_specs/test_input_simulation_spec.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import input_simulation as sim_mod  # noqa: E402
from whisperwriter.input_simulation import InputSimulator, PasteNotSent  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


class RouteCase(unittest.TestCase):
    """Fakes around an InputSimulator; everything that happens is in `events`, in order."""

    def setUp(self):
        self.events, self.reasons = [], [None]

        def blocked():
            self.events.append('blocked?')
            return self.reasons.pop(0) if len(self.reasons) > 1 else self.reasons[0]
        self.patch(sim_mod, 'blocked_reason', blocked)
        self.patch(sim_mod, 'wait_for_modifiers_released', lambda: True)
        self.patch(sim_mod, 'window_class', lambda window: '')
        self.patch(sim_mod.time, 'sleep', lambda s: self.events.append(('sleep', s)))
        self.patch(ConfigManager, 'get_config_value', lambda *keys: {
            'input_method': 'clipboard', 'writing_key_press_delay': 0.0}.get(keys[-1]))
        self.patch(ConfigManager, 'console_print', lambda message: None)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def simulator(self, route):
        self.patch(sim_mod, 'route_for_session', lambda: route)
        return InputSimulator()


class FakeRoute:
    def __init__(self, events, window='7', saved='OLD'):
        self.events, self.window, self.saved = events, window, saved

    def target(self):
        self.events.append('target')
        return self.window

    def read_selections(self):
        self.events.append('read')
        return self.saved

    def press_paste(self, typist, text, target, paste_key, erase, replace, note):
        self.events.append(('press', text, target, paste_key, erase))
        return True, 0, note

    def paste_key(self, target):
        return 'some+key'

    def __getattr__(self, name):        # activate, set_selections, settle, restore
        return lambda *args: self.events.append((name, *args))


class TheStepsOfAPaste(RouteCase):
    def test_every_question_goes_to_the_route_in_this_order(self):
        typist = self.simulator(FakeRoute(self.events))
        self.assertTrue(typist.typewrite('你好').pasted)
        self.assertEqual(self.events, [
            'blocked?', 'read', 'target', ('activate', '7'), ('set_selections', '你好'), ('settle',),
            ('press', '你好', '7', 'some+key', 0), ('sleep', sim_mod.CLIPBOARD_RESTORE_DELAY),
            ('restore', 'OLD')])

    def test_nothing_read_is_nothing_put_back_and_no_window_is_not_activated(self):
        typist = self.simulator(FakeRoute(self.events, window=None, saved=None))
        self.assertTrue(typist.typewrite('你好').pasted)
        self.assertEqual(self.events, ['blocked?', 'read', 'target', ('set_selections', '你好'),
                                       ('settle',), ('press', '你好', None, 'some+key', 0)])

    def test_a_refused_paste_leaves_the_text_through_the_route(self):
        self.reasons = ['screen-locked']
        with self.assertRaises(PasteNotSent):
            self.simulator(FakeRoute(self.events)).typewrite('你好')
        self.assertEqual(self.events, ['blocked?', ('set_selections', '你好')])

    def test_the_window_a_recording_starts_in_is_the_routes_answer(self):
        typist = self.simulator(FakeRoute(self.events, window='42'))
        typist.remember_target_window()
        self.assertEqual(typist.target_window_id, '42')


class TheRouteOfASession(unittest.TestCase):
    def test_by_platform(self):
        for platform, route in (('win32', sim_mod.WindowsRoute), ('linux', sim_mod.X11Route)):
            with mock.patch.object(sim_mod.sys, 'platform', platform), \
                    mock.patch.object(sim_mod.wayland_session, 'is_wayland', lambda: False):
                self.assertIs(type(sim_mod.route_for_session()), route)


if __name__ == '__main__':
    unittest.main()
