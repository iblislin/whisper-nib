# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85: Shift+Enter finds the pasted text in its field and replaces exactly that. From correction_paste.py
through the Windows route to a program with a text field, on the fake Windows of
fake_windows_clipboard.py. The module that asks the program (whisperwriter/accessibility) has its own
tests, tests/test_accessibility.py; here a stand-in gives each of its answers.

Run:  python -m unittest tests.test_exact_replace -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from fake_windows_clipboard import WORD  # noqa: E402
from test_windows_clipboard_bounded import RETURNS_WITHIN_S  # noqa: E402
from test_windows_clipboard_bounded import Case as RouteCase  # noqa: E402
from whisperwriter import input_simulation, main  # noqa: E402
from whisperwriter.accessibility.rules import CARET_BEHIND, Answer, core  # noqa: E402
from whisperwriter.correction_paste import paste_correction  # noqa: E402
from whisperwriter.input_simulation import InputSimulator, Key  # noqa: E402
from whisperwriter.key_listener import KeyCode  # noqa: E402
from whisperwriter.typing_worker import OrderedWorker  # noqa: E402
from whisperwriter.ui.correction_panel import Submission  # noqa: E402

SAID, FIXED = 'the dictated text ', 'the corrected text '


class StandIn:
    """In place of accessibility.replacer.Replacer: it knows the field, and says what the test wants."""

    def __init__(self, case):
        self.case, self.calls, self.says, self.sees = case, [], 'selected', True
        self.on_select = lambda: None

    def pasted(self, text, window):
        self.calls.append(('pasted', text, window))

    def forget(self):
        self.calls.append(('forget',))

    def select(self, old, window):
        self.calls.append(('select', old, window))
        if self.says == 'selected':
            self.case.selected = core(old)
        self.on_select()
        return Answer(self.says)

    def still_selected(self):
        return self.case.selected is not None

    def cancel(self):
        self.calls.append(('cancel',))
        self.case.selected = None

    def arrived(self, new, untouched):
        self.untouched = untouched
        return self.sees if new in self.case.field else False

    def close(self):
        self.calls.append(('close',))


class Case(RouteCase):
    """A field with `before`, the dictation, and `after`, which the user typed behind it."""

    def setUp(self):
        super().setUp()
        self.field, self.selected, self.front, self.keys = 'before ', None, str(WORD), []
        self.exact, self.on = StandIn(self), True
        self.announced, self.reports = [], []
        for name, value in (('active_window_id', lambda: self.front),
                            ('wayland_session', types.SimpleNamespace(is_wayland=lambda: False))):
            patch = mock.patch.object(input_simulation, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.sim.exact_replace_on = lambda: self.on
        self.sim._replacer = self.exact
        self.sim.keyboard.press.side_effect = self.key
        self.dictate()

    def dictate(self):
        self.assertIsNone(self.on_worker(lambda: self.sim.typewrite(SAID)))
        self.exact.calls.clear()
        self.keys.clear()

    def key(self, key):
        self.keys.append(key)
        if key == Key.backspace:
            self.field = self.field[:-1]
        elif key == 'v':
            text = self.windows.paste(WORD)
            if self.selected is not None:
                self.field, self.selected = self.field.replace(self.selected, text), None
            else:
                self.field += text

    def user_types(self, text):
        self.field += text
        self.sim.last_paste._quiet_until = 0
        self.sim.last_paste.on_activity('key', KeyCode.A, True)

    def on_worker(self, work):
        box = []

        def run():
            try:
                work()
            except BaseException as error:      # noqa: BLE001 -- handed back to the test
                box.append(error)
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(RETURNS_WITHIN_S)
        self.assertFalse(worker.is_alive())
        return box[0] if box else None

    def correct(self, text=FIXED, original=SAID, row=0, target=str(WORD), **session):
        submission = Submission(True, row, original, **session)
        return self.on_worker(lambda: paste_correction(
            self.sim, text, target, submission, False,
            lambda kind, message: self.announced.append((kind, message)), self.reports.append))

    def backspaces(self):
        return self.keys.count(Key.backspace)


class ItIsReplacedWhereItIs(Case):
    def test_after_the_user_typed_on(self):
        self.user_types('and more')
        self.assertIsNone(self.correct())
        self.assertEqual(self.field, 'before the corrected text and more')
        self.assertEqual(self.backspaces(), 0)
        self.assertEqual([kind for kind, _ in self.announced], ['replaced'])
        self.assertEqual(self.reports, [])
        self.assertEqual(self.windows.text(), 'OLD', 'the clipboard is the user\'s again')

    def test_a_caret_that_could_not_go_back_is_said_and_nothing_else_changes(self):
        for sees, said in ((True, False), (CARET_BEHIND, True)):
            with self.subTest(sees):
                self.exact.sees = sees
                self.field = 'before '
                self.dictate()
                self.user_types('and more')
                self.announced.clear()
                self.assertIsNone(self.correct())
                self.assertEqual(self.field, 'before the corrected text and more')
                (kind, message), = self.announced
                self.assertEqual(kind, 'replaced')
                self.assertIn(f'replaced {len(SAID)} chars', message)
                self.assertEqual('the cursor is now behind the corrected text' in message, said)
                self.assertEqual(self.reports, [], 'the correction did not fail')
                self.assertEqual(self.windows.text(), 'OLD')
                self.assertFalse(self.sim.last_paste.armed)

    def test_a_key_of_the_user_after_the_paste_is_told_to_the_replacer(self):
        # it may ask for the caret again only while nobody touched the field (#280)
        self.user_types('and more')
        self.correct()
        self.assertTrue(self.exact.untouched(), 'our own Ctrl+V does not count')
        self.user_types('!')
        self.assertFalse(self.exact.untouched())

    def test_a_second_correction_finds_the_first(self):
        self.user_types('and more')
        self.correct()
        self.correct(text='the last text ')
        self.assertEqual(self.field, 'before the last text and more')
        self.assertEqual(self.exact.calls[-1][:2], ('select', FIXED))

    def test_a_whole_continuous_recording_twice(self):      # #321
        self.sim.last_paste.note_session_paste(3, 'SID')
        self.user_types('and more')
        self.correct(session_id='SID', segments=3)
        self.assertEqual(self.field, 'before the corrected text and more')
        self.correct(text='the last text ', session_id='SID', segments=3)
        self.assertEqual((self.field, self.backspaces()), ('before the last text and more', 0))

    def test_no_backspace_can_follow_it(self):
        # the caret is where the user left it, not behind the correction
        self.user_types('and more')
        self.correct()
        self.assertFalse(self.sim.last_paste.armed)
        self.exact.says = 'not-available'
        self.correct(text='the last text ')
        self.assertEqual(self.backspaces(), 0)
        self.assertTrue(self.field.startswith('before the corrected text and more'))

    def test_with_the_setting_off_it_is_as_before(self):
        self.on = False
        self.correct()
        self.assertEqual(self.field, 'before ' + FIXED)
        self.assertEqual(self.backspaces(), len(SAID))
        self.assertEqual(self.exact.calls, [('close',)], 'and its thread has ended')


class WhatItMayNotTouch(Case):
    def test_it_is_not_asked(self):
        for name, asked, how in (('control', True, {}), ('an older entry', False, {'row': 1}),
                                 ('another window', False, {'target': '999'}),
                                 ('another text', False, {'original': 'something else'}),
                                 ("nobody sees the user's keys", False, {})):
            with self.subTest(name):
                self.sim.target_window_id = self.front = str(WORD)
                self.sim.last_paste.monitor_ok = lambda name=name: not name.startswith('nobody')
                self.dictate()
                self.front = how.get('target', str(WORD))
                self.correct(**how)
                self.assertEqual('select' in [call[0] for call in self.exact.calls], asked)

    def test_several_lines_are_not_tried(self):
        self.correct(text='one\ntwo ')
        self.assertNotIn('select', [call[0] for call in self.exact.calls])


class EachAnswer(Case):
    def test_nothing_known_is_todays_way(self):
        self.exact.says = 'program-not-listed'
        self.correct()
        self.assertEqual((self.field, self.backspaces()), ('before ' + FIXED, len(SAID)))
        self.assertEqual(self.announced[0][0], 'replaced')

    def test_nothing_known_and_the_caret_has_moved(self):
        self.exact.says = 'too-slow'
        self.user_types('and more')
        self.correct()
        self.assertEqual((self.field, self.backspaces()), (f'before {SAID}and more{FIXED}', 0))
        self.assertEqual(self.announced[0][0], 'plain')
        self.assertIn('a key was pressed', str(self.reports[0]))

    def test_a_text_that_changed_gets_no_backspace_although_it_is_armed(self):
        self.assertTrue(self.sim.last_paste.armed, 'control')
        for reason in ('changed', 'more-than-one', 'selection-failed'):
            with self.subTest(reason):
                self.exact.says = reason
                self.keys.clear()
                self.correct(original=self.sim.last_paste.correction_of or SAID)
                self.assertEqual(self.backspaces(), 0)
                self.assertIn('v', self.keys)
                self.assertEqual(str(self.reports[-1]), reason)

    def test_an_unknown_state_gets_no_key_at_all(self):
        self.exact.says = 'unknown-state'
        self.correct()
        self.assertEqual(self.keys, [])
        self.assertEqual(self.windows.text(), FIXED)
        self.assertEqual(self.announced[0][0], 'plain')
        self.assertFalse(self.sim.last_paste.armed)


class BetweenTheSelectionAndV(Case):
    def refused(self):
        self.correct()
        self.assertIn(('cancel',), self.exact.calls)
        self.assertEqual(self.backspaces(), 0)
        self.assertEqual(self.announced[0][0], 'plain')
        self.assertIn(SAID.strip(), self.field, 'the old text is still there')
        self.assertEqual(self.windows.text(), 'OLD')

    def test_a_key_of_the_user(self):
        self.exact.on_select = lambda: self.user_types('x')
        self.refused()

    def test_another_window_in_front(self):
        seen = []

        def front():
            seen.append(1)
            return str(WORD) if len(seen) < 2 else '999'
        # #353: the ordinary paste that comes instead does not go into the other window either
        with mock.patch.object(input_simulation, 'active_window_id', front), \
                mock.patch.object(input_simulation, 'window_exists', lambda window: True):
            self.assertIsInstance(self.correct(), input_simulation.PasteNotSent)
        self.assertIn(('cancel',), self.exact.calls)
        self.assertEqual((self.backspaces(), self.windows.text()), (0, FIXED))
        self.assertIn(SAID.strip(), self.field, 'the old text is still there')

    def test_a_selection_that_is_gone(self):
        self.exact.on_select = lambda: setattr(self, 'selected', None)
        self.refused()


class ADictationMeanwhile(Case):
    """The other program is slow to answer, and the user goes on speaking."""

    def meanwhile(self):
        """(set when the old text is selected; lets the program answer; what happened, in order)"""
        selected, go_on, order = threading.Event(), threading.Event(), []
        self.addCleanup(go_on.set)

        def slow():
            order.append('selected')
            selected.set()
            go_on.wait(RETURNS_WITHIN_S)
        self.exact.on_select = slow
        real = self.windows.paste

        def paste(window, **how):
            text = real(window, **how)
            order.append((text.strip(), 'over the selection' if self.selected else 'at the caret'))
            return text
        self.windows.paste = paste
        self.user_types('and more ')
        return selected, go_on, order

    def check(self, order):
        self.assertEqual(order, ['selected', (FIXED.strip(), 'over the selection'),
                                 ('spoken meanwhile', 'at the caret')])
        self.assertEqual(self.field, 'before the corrected text and more spoken meanwhile ')

    def test_it_waits_its_turn_on_the_typing_worker(self):
        selected, go_on, order = self.meanwhile()
        typist = OrderedWorker('typing')
        self.addCleanup(typist.close)
        submission = Submission(True, 0, SAID)
        typist.submit(paste_correction, self.sim, FIXED, str(WORD), submission, False, lambda *said: None)
        self.assertTrue(selected.wait(RETURNS_WITHIN_S))
        typist.submit(self.sim.typewrite, 'spoken meanwhile ')
        self.assertFalse(typist.drain(0.3), 'control: the program has not answered yet')
        self.assertEqual(order, ['selected'], 'no key into the selection')
        go_on.set()
        self.assertTrue(typist.drain(RETURNS_WITHIN_S))
        self.check(order)

    def test_and_from_any_other_thread(self):
        selected, go_on, order = self.meanwhile()
        correction = threading.Thread(target=self.correct, daemon=True)
        correction.start()
        self.assertTrue(selected.wait(RETURNS_WITHIN_S))
        other = threading.Thread(target=self.sim.typewrite, args=('spoken meanwhile ',), daemon=True)
        other.start()
        other.join(0.3)
        self.assertTrue(other.is_alive(), 'control: it waits')
        self.assertEqual(order, ['selected'])
        go_on.set()
        correction.join(RETURNS_WITHIN_S)
        other.join(RETURNS_WITHIN_S)
        self.check(order)


class NotSeenAfterThePaste(Case):
    def test_nothing_more_is_sent_and_the_user_is_told(self):
        self.exact.sees = False
        self.correct()
        self.assertEqual([k for k in self.keys if k != Key.ctrl], ['v'], 'one paste, no undo, no more')
        self.assertEqual(self.announced[0][0], 'plain')
        self.assertIn('not seen', str(self.reports[0]))
        self.assertEqual(self.windows.text(), FIXED.strip())
        self.assertFalse(self.sim.last_paste.armed)

    def test_a_key_that_fails(self):
        def fails(key):
            if key == 'v':
                raise OSError('SendInput failed')
        self.sim.keyboard.press.side_effect = fails
        self.assertIsInstance(self.correct(), OSError)
        self.assertIn(('forget',), self.exact.calls)
        self.assertFalse(self.sim.last_paste.armed)


class WhatItIsTold(Case):
    def test_every_paste_and_its_window(self):
        self.on_worker(lambda: self.sim.typewrite('next '))
        self.assertEqual(self.exact.calls, [('pasted', 'next ', WORD)])

    def test_not_an_exact_replacement_it_did_itself(self):
        self.correct()
        self.assertEqual([call[0] for call in self.exact.calls], ['select'])


class TheSetting(unittest.TestCase):
    def simulator(self, method='clipboard'):
        sim = InputSimulator.__new__(InputSimulator)
        sim.input_method = method
        self.addCleanup(lambda: sim._replacer and sim._replacer.close())
        return sim

    def test_it_is_read_for_each_paste(self):
        values = [False, True, True, False]
        sim = self.simulator()
        with mock.patch.object(input_simulation.sys, 'platform', 'win32'), \
                mock.patch.object(input_simulation.ConfigManager, 'get_config_value',
                                  lambda *keys: values.pop(0)):
            got = [sim._exact_replacer() for _ in range(4)]
        self.assertIsNone(got[0])
        self.assertIsNotNone(got[1])
        self.assertIs(got[2], got[1])
        self.assertIsNone(got[3])
        self.assertTrue(got[1]._closed)

    def test_where_it_means_nothing(self):
        with mock.patch.object(input_simulation.ConfigManager, 'get_config_value', lambda *keys: True):
            with mock.patch.object(input_simulation.sys, 'platform', 'win32'):
                self.assertTrue(self.simulator().exact_replace_on(), 'control')
                self.assertFalse(self.simulator('pynput').exact_replace_on())
            with mock.patch.object(input_simulation.sys, 'platform', 'linux'):
                self.assertFalse(self.simulator().exact_replace_on())

    def test_off_nothing_of_it_is_imported(self):
        import subprocess
        code = ('import sys; from whisperwriter import input_simulation, correction_paste; '
                'print([m for m in sys.modules if "accessibility" in m or "comtypes" in m])')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                              env={**os.environ, 'PYTHONPATH': os.path.join(
                                  os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')})
        self.assertEqual(done.stdout.strip().splitlines()[-1:], ['[]'], done.stderr[-500:])


class OnWhichThread(unittest.TestCase):
    """The other program may take seconds to answer: never on the GUI thread."""

    def paste(self, on):
        app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(app)
        app.input_simulator = types.SimpleNamespace(waits_for_the_clipboard=lambda: on)
        app.correction_popup = types.SimpleNamespace(submission='SUB')
        app.typist, app._on_gui, app.announce_paste = mock.Mock(), mock.Mock(), mock.Mock()
        with mock.patch.object(main, 'paste_correction') as paste, \
                mock.patch.object(main.ConfigManager, 'get_config_value', lambda *keys: True):
            app.paste_correction('text', '7')
            here = paste.called
            if on:
                app.correction_popup.submission = None          # the popup forgets it
                work, *arguments = app.typist.submit.call_args.args
                work(*arguments)
            _sim, text, target, submission, _space, announce, _report = paste.call_args.args
        announce('plain', 'said')
        self.assertEqual((text, target, submission), ('text', '7', 'SUB'))
        return app, here

    def test_the_typing_worker_on_windows(self):       # with the setting on or off; see test_correction_in_turn
        app, here = self.paste(True)
        self.assertFalse(here)
        app.announce_paste.assert_not_called()
        app._on_gui.call_args.args[0]()
        app.announce_paste.assert_called_once_with('plain', 'said')

    def test_the_gui_thread_as_before_elsewhere(self):
        app, here = self.paste(False)
        self.assertTrue(here)
        app.typist.submit.assert_not_called()
        app.announce_paste.assert_called_once_with('plain', 'said')


if __name__ == '__main__':
    unittest.main()
