# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
"Exit" says that it waits, once it has waited 2 s for the last text (#528, exit_sign.py).

main's own end of the typing and the real typing worker; the clock, the wait of the route and the program
that shows the notification are the test's, so no test waits for a time.

Run:  python -m unittest tests.test_exit_sign -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whispernib import early_notice, exit_sign, main  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402

SENTENCE = 'Finishing the last text. WhisperNib closes right after.'
JOINS_WITHIN_S = 30
LIMIT_S = 12.0


class Clock:
    now = 100.0

    def monotonic(self):
        return self.now


class Child:
    """gdbus. It has `no wait()` and no `communicate()`: who waited for it would fail."""

    def __init__(self, command, ended):
        self.command, self.killed = command, False
        self.returncode = 0 if ended else None
        self.stdout = io.StringIO('(uint32 7,)\n')

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True


class TheSign(unittest.TestCase):
    def setUp(self):
        self.clock, self.children, self.ended, self.terminated = Clock(), [], True, False
        for patch in (mock.patch.object(exit_sign, 'time', self.clock),
                      mock.patch.object(main, 'time', self.clock),
                      mock.patch.object(exit_sign, '_backend', self.backend),
                      mock.patch.object(exit_sign.sigterm, 'received', lambda: self.terminated)):
            patch.start()
            self.addCleanup(patch.stop)
        self.typist = OrderedWorker('typing')
        self.go_on = threading.Event()
        self.addCleanup(self.the_worker_ends)
        self.asked = []      # the answer of each question of the wait, with the time of it
        route = types.SimpleNamespace(begin_the_end=lambda: None, not_read_yet=lambda: False,
                                      wait_at_the_end=self.wait, WAITS_WHILE_DELETING=True)
        self.simulator = types.SimpleNamespace(
            route=route, until=lambda deadline, work, *args, **kwargs: work(*args, **kwargs),
            typewrite=lambda text: None, limit_what_has_not_begun=lambda deadline: False)
        self.host = types.SimpleNamespace(typist=self.typist, input_simulator=self.simulator, _exit_chosen=True)

    def the_worker_ends(self):
        self.go_on.set()
        self.typist.close()
        if self.typist._thread is not None:
            self.typist._thread.join(JOINS_WITHIN_S)

    def backend(self):
        def popen(command, **_more):
            self.children.append(Child(command, self.ended))
            return self.children[-1]
        return early_notice.LinuxBackend('/usr/bin/gdbus', icon='icon', popen=popen)

    def wait(self, done, seconds):
        """The route's wait: asks at each of `self.moments`; the text is through after the last one."""
        self.seconds, begun = seconds, self.clock.now
        for moment in self.moments:
            self.clock.now = begun + moment
            self.asked.append((moment, done(), len(self.shown())))
        self.go_on.set()
        self.assertTrue(self.typist.drain(JOINS_WITHIN_S))
        self.asked.append((None, done(), len(self.shown())))

    def end(self, *moments):
        self.moments = moments
        self.typist.submit(lambda: self.go_on.wait(JOINS_WITHIN_S))
        self.typist.submit(self.simulator.typewrite, 'LAST')
        main._end_typing(self.host, LIMIT_S)

    def shown(self):
        return [child for child in self.children if early_notice.NOTIFICATIONS + '.Notify' in child.command]

    def closed(self):
        return [child for child in self.children
                if early_notice.NOTIFICATIONS + '.CloseNotification' in child.command]

    def test_shown_once_after_2_s_and_taken_away_when_through(self):
        self.end(0.1, 1.9, 2.1, 2.5, 9.0)
        self.assertEqual([count for _, _, count in self.asked], [0, 0, 1, 1, 1, 1])
        command = self.shown()[0].command
        self.assertIn(f"'{SENTENCE}'", command)
        self.assertIn("'WhisperNib'", command)
        self.assertEqual(command[command.index('0') + 1], "''")         # no picture: the box stays small
        self.assertEqual(command[-1], str(int((LIMIT_S - 2.1) * 1000)))     # gone with the limit at the latest
        self.assertEqual([child.command[-1] for child in self.closed()], ['7'])

    def test_not_shown_when_it_takes_1_s(self):
        self.end(0.1, 1.0)
        self.assertEqual((self.asked[-1][:2], self.children), ((None, True), []))

    def test_not_shown_at_a_sigterm(self):
        self.terminated = True
        self.end(2.1, 4.0)
        self.assertEqual((len(self.asked), self.children), (3, []))     # (the control is the first test)

    def test_not_shown_when_nobody_chose_exit(self):
        del self.host._exit_chosen
        self.end(2.1, 4.0)
        self.assertEqual((len(self.asked), self.children), (3, []))

    def test_the_wait_is_the_same_with_it_and_nothing_waits_for_the_notification(self):
        answers = {}
        for chosen in (False, True):
            self.asked.clear()
            self.go_on.clear()
            self.typist.close()
            self.typist = self.host.typist = OrderedWorker('typing')
            self.host._exit_chosen, self.host._typing_ends, self.ended = chosen, False, False
            self.end(2.1, 3.0)
            answers[chosen] = (self.seconds, [answer for _, answer, _ in self.asked])
        self.assertEqual(answers[True], answers[False])
        self.assertEqual(len(self.shown()), 1)              # control: the second end had a sign
        self.assertTrue(self.shown()[0].killed)             # a `gdbus` that hangs does not stay

    def test_a_sign_that_cannot_be_shown_changes_nothing(self):
        def fail():
            raise OSError('no program')
        with mock.patch.object(exit_sign, '_backend', fail), self.assertLogs(exit_sign._log, 'WARNING') as log:
            self.end(2.1, 3.0, 4.0)
        self.assertEqual([answer for _, answer, _ in self.asked], [False, False, False, True])
        self.assertEqual(len(log.output), 1)


class WhoChooses(unittest.TestCase):
    def test_exit_says_so_before_the_clean_up(self):
        seen = []
        app = types.SimpleNamespace(_may_end=lambda question: True)
        app.cleanup = lambda: seen.append(getattr(app, '_exit_chosen', False))
        with mock.patch.object(main.QApplication, 'quit'), mock.patch.object(main, '_say_ending'):
            main.WhisperWriterApp.exit_app(app)
        self.assertEqual(seen, [True])


if __name__ == '__main__':
    unittest.main()
