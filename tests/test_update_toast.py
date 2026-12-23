# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows notification of an update (#250, update_toast.py), as far as it runs without Windows:
its content, the order of what is registered and taken back, and that nothing of it can stop an
update. The calls into the Windows Runtime themselves need Windows.

Run:  ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_update_toast
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import subprocess
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ElementTree
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from whisperwriter import update_toast as toast  # noqa: E402


class Content(unittest.TestCase):
    def test_it_stays_and_its_button_starts_nothing(self):
        root = ElementTree.fromstring(toast.toast_xml('更新到 <1> & 2', 'x "y"', '關閉"'))
        self.assertEqual(root.get('scenario'), 'reminder')
        self.assertEqual([t.text for t in root.iter('text')], ['更新到 <1> & 2', 'x "y"'])
        action, = root.iter('action')
        self.assertEqual((action.get('activationType'), action.get('arguments'),
                          action.get('content')), ('system', 'dismiss', '關閉"'))
        self.assertEqual(root.find('audio').get('silent'), 'true')


class ShowAndClear(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.calls, self.registered = [], None
        self.out = io.StringIO()
        for name, stand_in in (
                ('_on_windows', lambda: True), ('_register', self.register),
                ('_registered_icon', lambda: self.registered),
                ('_unregister', self.unregister),
                ('_show', lambda xml: self.calls.append('show')),
                ('_clear', lambda: self.calls.append('clear'))):
            patch = mock.patch.object(toast, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.notice = toast.Notice('a', 'b', 'c', self.folder)

    def register(self, _name, icon):
        self.calls.append('register')
        self.registered = icon

    def unregister(self):
        self.calls.append('unregister')
        self.registered = None

    def run_quietly(self, function):
        with contextlib.redirect_stdout(self.out):
            function()

    def test_the_picture_is_a_copy_outside_the_install_folder_and_goes_again(self):
        self.run_quietly(self.notice.show)
        self.assertEqual(self.calls, ['register', 'show'])
        self.assertEqual(self.registered, os.path.join(self.folder, toast.ICON_FILE))
        self.assertTrue(os.path.exists(self.registered))
        self.run_quietly(toast.clear)
        self.assertEqual(self.calls[2:], ['clear', 'unregister'])
        self.assertEqual(os.listdir(self.folder), [])

    def test_with_nothing_registered_the_runtime_is_not_touched(self):
        self.run_quietly(toast.clear)
        self.assertEqual(self.calls, [])

    def test_no_failure_gets_out(self):
        with mock.patch.object(toast, '_show', side_effect=OSError('no service')):
            self.run_quietly(self.notice.show)
        with mock.patch.object(toast, '_clear', side_effect=OSError('no service')):
            self.run_quietly(toast.clear)
        self.assertIsNone(self.registered, 'the registration goes all the same')
        self.assertEqual(self.out.getvalue().count('no service'), 2)

    def test_a_windows_that_does_not_answer_does_not_stop_the_update(self):
        """By then the engine, the tray icon and the hotkey are gone."""
        gate, ended = threading.Event(), []

        def silent(*_args):
            gate.wait(60)
            ended.append(1)
        with mock.patch.object(toast, 'WAIT_S', 0.05), mock.patch.object(toast, '_show', silent), \
                mock.patch.object(toast, '_clear', silent):
            for step in (self.notice.show, self.notice.clear):
                self.run_quietly(step)
                self.assertEqual(ended, [], 'it came back although Windows is silent')
            waiting = [t for t in threading.enumerate() if t.name == 'update-notice']
            self.assertEqual([t.daemon for t in waiting], [True, True], 'they do not hold the process')
            gate.set()
            with contextlib.redirect_stdout(self.out):
                for thread in waiting:
                    thread.join(20)
        self.assertEqual(self.out.getvalue().count('did not answer'), 2)


class Import(unittest.TestCase):
    def test_it_loads_no_qt(self):
        code = ('import sys; import whisperwriter.update_toast; '
                'print(sorted(m for m in sys.modules if m.startswith("PySide6")))')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                              env={**os.environ, 'PYTHONPATH': os.path.join(REPO, 'src')})
        self.assertEqual(done.stdout.strip(), '[]', done.stderr)


if __name__ == '__main__':
    unittest.main()
