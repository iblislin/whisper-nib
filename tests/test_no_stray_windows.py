# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
No stray top-level window is shown (#14, 0.3.0-rc.12 on Windows).

The maintainer saw many small windows, each with a native title bar and of different sizes, flash
up when files were dropped on the 逐字稿 page and again when 「取消」 was pressed. A widget that
has no parent is a top-level window, and showing it (or a child of it) even for one frame is
visible on Windows; the offscreen platform shows no frame, so nothing else in the suite saw it.

An application-wide event filter records every `QEvent.Show` of a widget for which `isWindow()`
is true. The page is driven as the user drove it (several files dropped, the first running, one
cancelled while running, one cancelled while waiting) with the real TranscriptQueue over the fake
FFmpeg, and the only window allowed to be shown is the one under test. A frameless tool window
(`error_toast`, the floating label) or a popup/tooltip is a window of the program's own design and
is not what was seen: what the user saw has a native title bar, i.e. a plain `Qt.Window`.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tests/test_no_stray_windows.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import transcript_job_support as support  # noqa: E402
from shown_windows_support import ShownWindows  # noqa: E402
from test_theme import themed  # noqa: E402
from whispernib import engine_gate, gui_thread  # noqa: E402
from whispernib.transcription import TimedText  # noqa: E402
from whispernib.transcripts import job  # noqa: E402
from whispernib.transcripts import queue as tqueue  # noqa: E402
from whispernib.transcripts.store import TranscriptStore  # noqa: E402
from whispernib.ui import export_toolbox  # noqa: E402
from whispernib.ui import transcripts_view as tw  # noqa: E402

class Blocker:
    """A FakeTranscribe answer that stops the engine at call number `at` until released."""

    def __init__(self, at):
        self.at = at
        self.reached = threading.Event()
        self.release = threading.Event()

    def __call__(self, index, audio):
        if index == self.at:
            self.reached.set()
            if not self.release.wait(30):
                raise AssertionError('the test never released the engine')
        return [TimedText(0.2, 1.8, f'句{index}')]


def settle(rounds=20):
    for _ in range(rounds):
        APP.processEvents()
        time.sleep(0.005)


def wait_until(condition, timeout=30.0, what='the condition'):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f'timed out waiting for {what}')
        APP.processEvents()
        time.sleep(0.005)


class TranscriptsPageShowsNoStrayWindow(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        themed(cls)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        temp_dir = os.path.join(self.tmp, 'tmp')
        os.makedirs(temp_dir)
        for patcher in (
                mock.patch.object(tempfile, 'tempdir', temp_dir),
                mock.patch.object(job, 'WAIT_RETRY_S', 0.01),
                mock.patch.object(export_toolbox.ui_state.app_paths, 'ui_state_path',
                                  return_value=os.path.join(self.tmp, 'ui-state.json'))):
            patcher.start()
            self.addCleanup(patcher.stop)
        was_strict = gui_thread.strict
        gui_thread.strict = True
        self.addCleanup(setattr, gui_thread, 'strict', was_strict)
        pcm = support.tone_pcm()
        self.ffmpeg = support.FakeFfmpegDir(self.tmp).make(pcm, duration_s=len(pcm) // 2 / 16000)
        self.store = TranscriptStore(root=os.path.join(self.tmp, 'transcripts'))
        self.blocker = Blocker(at=1)
        self.addCleanup(self.blocker.release.set)
        self.queue = tqueue.TranscriptQueue(
            self.store, ffmpeg=self.ffmpeg, engine=lambda: 'model-a', unavailable=lambda: None,
            engine_info=lambda: ('ggml-small.bin', 'whisper.cpp'), gate=engine_gate.EngineGate(),
            transcribe=support.FakeTranscribe(self.blocker))
        self.view = tw.TranscriptsView(
            self.queue, self.store, lambda: None, lambda: None, lambda: None,
            ffmpeg=lambda: self.ffmpeg)
        self.addCleanup(self.dispose)

    def dispose(self):
        self.blocker.release.set()
        wait_until(lambda: not self.queue.active(), what='the queue to go idle')
        self.view.close()
        settle()
        self.view.deleteLater()
        self.queue.deleteLater()
        self.store.deleteLater()        # its timer may run: not left to Python's collector (#513)
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def media(self, n):
        paths = []
        for i in range(n):
            path = os.path.join(self.tmp, f'錄影 {i}.mp4')
            with open(path, 'wb') as f:
                f.write(b'media %d' % i)
            paths.append(path)
        return paths

    def test_the_recorder_sees_a_plain_window(self):
        """The control: a top-level widget with a native frame, shown, is reported; and a
        frameless tool window is not."""
        with ShownWindows() as shown:
            plain = QWidget()
            plain.show()
            settle(2)
            plain.hide()
            tool = QWidget()
            tool.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
            tool.show()
            settle(2)
            tool.hide()
        self.assertEqual(len(shown.seen), 1, shown.seen)
        self.assertIn('QWidget', shown.seen[0])

    def test_adding_files_and_cancelling_show_no_window(self):
        self.view.show()
        settle()
        with ShownWindows(allowed=[self.view.window()]) as shown:
            ids = self.view.add_files(self.media(4))        # the way a drop ends
            self.assertEqual(len(ids), 4)
            wait_until(self.blocker.reached.is_set, what='the second sentence of the first file')
            settle()
            self.assertTrue(self.queue.cancel(ids[2]))      # a waiting file
            settle()
            self.assertTrue(self.queue.cancel(ids[0]))      # the running file
            self.blocker.release.set()
            wait_until(lambda: self.queue.current_id() != ids[0], what='the next file to start')
            settle()
            self.view.open_transcript(ids[1])
            settle()
        self.assertFalse(shown.seen, 'top-level windows were shown on this page: '
                         + shown.report())


if __name__ == '__main__':
    unittest.main()
