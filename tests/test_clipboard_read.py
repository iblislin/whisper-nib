"""read_clipboard_for_restore: never block the GUI thread on the clipboard (2026-10-23).

Run: DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_clipboard_read
"""
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PyQt5.QtWidgets import QApplication  # noqa: E402

import input_simulation  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)


class ReadClipboardTests(unittest.TestCase):
    def test_own_clipboard_is_read_from_qt_without_running_xclip(self):
        # The deadlock: Qt owned the clipboard and the GUI thread was waiting on xclip.
        fake = mock.Mock()
        fake.ownsClipboard.return_value = True
        fake.text.return_value = 'qt owned text'
        with mock.patch.object(QApplication, 'clipboard', return_value=fake), \
                mock.patch.object(input_simulation.subprocess, 'run') as run:
            self.assertEqual(input_simulation.read_clipboard_for_restore(), 'qt owned text')
            run.assert_not_called()

    def test_a_silent_owner_times_out_instead_of_hanging(self):
        def hang(*a, **k):
            raise subprocess.TimeoutExpired(cmd=a[0], timeout=k.get('timeout'))
        with mock.patch.object(input_simulation.subprocess, 'run', side_effect=hang) as run:
            self.assertIsNone(input_simulation.read_clipboard_for_restore())
            self.assertEqual(run.call_args.kwargs['timeout'], input_simulation.CLIPBOARD_READ_TIMEOUT_S)

    def test_text_is_read_through_xclip(self):
        done = subprocess.CompletedProcess(['xclip'], 0, stdout='剪貼簿 text'.encode(), stderr=b'')
        with mock.patch.object(input_simulation.subprocess, 'run', return_value=done):
            self.assertEqual(input_simulation.read_clipboard_for_restore(), '剪貼簿 text')

    def test_non_text_clipboard_is_not_restored(self):
        png = subprocess.CompletedProcess(['xclip'], 0, stdout=b'\x89PNG\r\n', stderr=b'')
        with mock.patch.object(input_simulation.subprocess, 'run', return_value=png):
            self.assertIsNone(input_simulation.read_clipboard_for_restore())


if __name__ == '__main__':
    unittest.main(verbosity=2)
