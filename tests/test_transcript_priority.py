# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Low priority for batch transcription (#79): transcripts.priority and the FFmpeg spawn flags.

Fakes only: the exact flags and calls are asserted, no test depends on a real scheduler
priority. The thread's call is checked in test_transcript_queue, the job's pass-through in
test_transcript_job, the child's preexec in test_pdeathsig.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_priority -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter.transcripts import media, priority  # noqa: E402

NO_WINDOW = 0x08000000


class Constants(unittest.TestCase):
    def test_the_values_the_issue_names(self):
        self.assertEqual(priority.LINUX_NICE, 10)
        self.assertEqual(priority.BELOW_NORMAL_PRIORITY_CLASS, 0x00004000)
        self.assertEqual(priority.THREAD_PRIORITY_BELOW_NORMAL, -1)


class ChildOptions(unittest.TestCase):
    def test_windows_gets_the_below_normal_class_and_no_nice(self):
        self.assertEqual(priority.child_creationflags('win32'), 0x4000)
        self.assertIsNone(priority.child_nice('win32'))

    def test_linux_gets_nice_10_and_no_class(self):
        self.assertEqual(priority.child_nice('linux'), 10)
        self.assertEqual(priority.child_creationflags('linux'), 0)

    def test_other_platforms_get_nothing(self):
        self.assertIsNone(priority.child_nice('darwin'))
        self.assertEqual(priority.child_creationflags('darwin'), 0)


class LowerCurrentThread(unittest.TestCase):
    def test_linux_sets_the_nice_of_this_thread_only(self):
        setpriority = mock.Mock()
        self.assertTrue(priority.lower_current_thread(
            'linux', setpriority=setpriority, native_id=lambda: 4242))
        setpriority.assert_called_once_with(0, 4242, 10)     # PRIO_PROCESS is 0; the id is a tid

    def test_windows_sets_below_normal_on_the_current_thread_handle(self):
        kernel32 = mock.Mock()
        kernel32.GetCurrentThread.return_value = -2
        kernel32.SetThreadPriority.return_value = 1
        self.assertTrue(priority.lower_current_thread('win32', kernel32=kernel32))
        kernel32.SetThreadPriority.assert_called_once_with(-2, -1)

    def test_windows_reports_a_refused_call(self):
        kernel32 = mock.Mock()
        kernel32.SetThreadPriority.return_value = 0
        self.assertFalse(priority.lower_current_thread('win32', kernel32=kernel32))

    def test_a_refusal_on_linux_is_not_an_error(self):
        setpriority = mock.Mock(side_effect=PermissionError('no'))
        self.assertFalse(priority.lower_current_thread(
            'linux', setpriority=setpriority, native_id=lambda: 1))

    def test_other_platforms_do_nothing(self):
        setpriority, kernel32 = mock.Mock(), mock.Mock()
        self.assertFalse(priority.lower_current_thread(
            'darwin', setpriority=setpriority, kernel32=kernel32))
        setpriority.assert_not_called()
        kernel32.SetThreadPriority.assert_not_called()


class SpawnFlags(unittest.TestCase):
    """What media._spawn hands to Popen (through pdeathsig.spawn)."""

    def spawn(self, platform, **kwargs):
        no_window = NO_WINDOW if platform == 'win32' else 0     # subprocess has it on Windows only
        with mock.patch.object(media.sys, 'platform', platform), \
                mock.patch.object(media.subprocess, 'CREATE_NO_WINDOW', no_window, create=True), \
                mock.patch.object(media.pdeathsig, 'spawn') as spawn, \
                mock.patch.object(media.win_job, 'bind_to_app'):
            media._spawn(['ffmpeg', '-i', 'x'], stdout=subprocess.PIPE, **kwargs)
        return spawn.call_args

    def test_windows_low_priority_adds_below_normal_to_the_creation_flags(self):
        call = self.spawn('win32', low_priority=True)
        self.assertEqual(call.args, (subprocess.Popen, ['ffmpeg', '-i', 'x']))
        self.assertEqual(call.kwargs, dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           creationflags=NO_WINDOW | 0x4000))

    def test_linux_low_priority_asks_for_nice_10_in_the_child(self):
        call = self.spawn('linux', low_priority=True)
        self.assertEqual(call.kwargs, dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                           creationflags=0, child_nice=10))

    def test_normal_priority_is_what_it_was(self):
        self.assertEqual(self.spawn('win32').kwargs, dict(
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, creationflags=NO_WINDOW))
        self.assertEqual(self.spawn('linux').kwargs, dict(
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, creationflags=0))


class OnlyTheBatchIsLow(unittest.TestCase):
    def spawned_with(self, call):
        with mock.patch.object(media, '_spawn', side_effect=media.MediaError('no_ffmpeg')) as spawn:
            with self.assertRaises(media.MediaError):
                call()
        return spawn.call_args.kwargs.get('low_priority', False)

    def test_probe_and_decode_follow_the_flag(self):
        for low in (True, False):
            self.assertIs(self.spawned_with(
                lambda: media.probe_duration('in.mp4', 'ffmpeg', low_priority=low)), low)
            self.assertIs(self.spawned_with(
                lambda: media.decode_to_pcm('in.mp4', 'ffmpeg', 'out.pcm', lambda s: None,
                                            lambda: False, low_priority=low)), low)

    def test_the_default_is_normal_priority(self):
        self.assertIs(self.spawned_with(lambda: media.probe_duration('in.mp4', 'ffmpeg')), False)

    def test_a_correction_panel_clip_is_never_low(self):
        self.assertIs(self.spawned_with(
            lambda: media.decode_clip('in.mp4', 'ffmpeg', 0.0, 1.0)), False)


if __name__ == '__main__':
    unittest.main()
