# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.media: the FFmpeg wrapper of the offline transcriber (#14, plan Task 3).

Two kinds of test:

* FakeFfmpeg*: tests/fake_ffmpeg.py stands in for ffmpeg, so command lines, progress parsing,
  cancel and error mapping are checked on any machine.
* RealFfmpeg: a real ffmpeg decodes the synthetic files in tests/fixtures/transcripts. These
  are NEVER skipped: a machine without ffmpeg fails them with the install hint, because a
  skipped decode test is how a broken decoder ships (docs/dev-setup.md lists the package).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_media -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import math
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whispernib.transcripts import media  # noqa: E402

FAKE = os.path.join(REPO, 'tests', 'fake_ffmpeg.py')
FIXTURES = os.path.join(REPO, 'tests', 'fixtures', 'transcripts')
SAMPLE_RATE = 16000


def pattern(n):
    return bytes(i % 251 for i in range(n))


def peak_dbfs(samples):
    peak = int(np.abs(samples.astype(np.int32)).max()) if len(samples) else 0
    return -math.inf if peak == 0 else 20 * math.log10(peak / 32768)


def pcm_file_samples(path):
    return np.fromfile(path, dtype=np.int16)


def pid_gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class FakeFfmpegCase(unittest.TestCase):
    """Runs tests/fake_ffmpeg.py as the ffmpeg binary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.record = os.path.join(self.tmp.name, 'record.jsonl')
        self.pid_file = os.path.join(self.tmp.name, 'fake.pid')
        self.out = os.path.join(self.tmp.name, 'out.pcm')

    def fake(self, **control):
        """The path of a launcher that behaves as `control` says."""
        control.setdefault('record', self.record)
        control.setdefault('pid_file', self.pid_file)
        ctl = os.path.join(self.tmp.name, 'control.json')
        with open(ctl, 'w', encoding='utf-8') as f:
            json.dump(control, f)
        binary = os.path.join(self.tmp.name, 'ffmpeg')
        with open(binary, 'w', encoding='utf-8') as f:
            f.write(f'#!{sys.executable}\nimport runpy, sys\n'
                    f'sys.argv[1:1] = ["--fake-control", {ctl!r}]\n'
                    f'runpy.run_path({FAKE!r}, run_name="__main__")\n')
        os.chmod(binary, os.stat(binary).st_mode | stat.S_IXUSR)
        return binary

    def argv(self):
        with open(self.record, encoding='utf-8') as f:
            return [json.loads(line)['argv'] for line in f][-1]

    def decode(self, ffmpeg, on_progress=None, cancelled=None, path='in.mp4'):
        return media.decode_to_pcm(path, ffmpeg, self.out, on_progress or (lambda s: None),
                                   cancelled or (lambda: False))


class FfmpegPath(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.empty = os.path.join(self.dir, 'empty')
        os.mkdir(self.empty)

    def touch(self, *parts, executable=False):
        path = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb'):
            pass
        if executable:
            os.chmod(path, 0o755)
        return path

    def test_ffmpeg_path_frozen_prefers_install_dir(self):
        """Each system has its own name for the file (#509: the AppImage never found its FFmpeg)."""
        env_file = self.touch('other', 'ffmpeg')
        on_path = self.touch('bin', 'ffmpeg', executable=True)
        environ = {media.FFMPEG_ENV: env_file, 'PATH': os.path.dirname(on_path)}
        for platform, name, program in (('win32', 'ffmpeg.exe', 'WhisperNib.exe'), ('linux', 'ffmpeg', 'WhisperNib')):
            with self.subTest(platform), mock.patch.object(sys, 'platform', platform):
                bundled = self.touch(platform, 'ffmpeg', name)
                got = media.ffmpeg_path(frozen=True, executable=os.path.join(self.dir, platform, program),
                                        environ=environ)
                self.assertEqual(got, bundled)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the loader variable of Linux')
    def test_the_bundled_one_gets_no_library_folder_of_the_user(self):
        """Its libraries lie beside it, and LD_LIBRARY_PATH would go first (#509). Another FFmpeg may need it."""
        bundled = self.touch('app', 'ffmpeg', 'ffmpeg')
        with (mock.patch.object(sys, 'frozen', True, create=True),
              mock.patch.object(sys, 'executable', os.path.join(self.dir, 'app', 'WhisperNib')),
              mock.patch.dict(os.environ, LD_LIBRARY_PATH='/somewhere', KEPT='yes')):
            environ = media.ffmpeg_environment(bundled)
            self.assertNotIn('LD_LIBRARY_PATH', environ)
            self.assertEqual(environ['KEPT'], 'yes')
            self.assertIsNone(media.ffmpeg_environment(self.touch('bin', 'ffmpeg')), 'as it is inherited')
            with mock.patch.object(media.pdeathsig, 'spawn') as spawn, mock.patch.object(media.win_job, 'bind_to_app'):
                media._spawn([bundled])
        self.assertEqual(spawn.call_args.kwargs['env'], environ)

    def test_ffmpeg_path_frozen_without_bundled_file_falls_through(self):
        env_file = self.touch('other', 'ffmpeg')
        got = media.ffmpeg_path(frozen=True, executable=os.path.join(self.dir, 'app', 'WhisperNib.exe'),
                                environ={media.FFMPEG_ENV: env_file, 'PATH': self.empty})
        self.assertEqual(got, env_file)

    def test_ffmpeg_path_env_override(self):
        env_file = self.touch('other', 'my-ffmpeg')
        on_path = self.touch('bin', 'ffmpeg', executable=True)
        got = media.ffmpeg_path(frozen=False, environ={media.FFMPEG_ENV: env_file,
                                                       'PATH': os.path.dirname(on_path)})
        self.assertEqual(got, env_file)

    def test_ffmpeg_path_env_pointing_at_nothing_is_ignored(self):
        on_path = self.touch('bin', 'ffmpeg', executable=True)
        got = media.ffmpeg_path(frozen=False, environ={media.FFMPEG_ENV: os.path.join(self.dir, 'nope'),
                                                       'PATH': os.path.dirname(on_path)})
        self.assertEqual(os.path.realpath(got), os.path.realpath(on_path))

    def test_ffmpeg_path_finds_ffmpeg_on_path(self):
        on_path = self.touch('bin', 'ffmpeg', executable=True)
        got = media.ffmpeg_path(frozen=False, environ={'PATH': os.path.dirname(on_path)})
        self.assertEqual(os.path.realpath(got), os.path.realpath(on_path))

    def test_ffmpeg_path_none_when_missing(self):
        self.assertIsNone(media.ffmpeg_path(frozen=False, environ={'PATH': self.empty}))
        self.assertIsNone(media.ffmpeg_path(frozen=False, environ={}))


class Probe(FakeFfmpegCase):
    def test_probe_command_line(self):
        ffmpeg = self.fake(stderr='  Duration: 00:00:01.00, start: 0\n  Stream #0:0: Audio: aac\n', exit=1)
        media.probe_duration('in.mp4', ffmpeg)
        self.assertEqual(self.argv(), ['-nostdin', '-hide_banner', '-i', 'in.mp4'])

    def test_duration_parsed_from_stderr(self):
        ffmpeg = self.fake(exit=1, stderr=(
            "Input #0, matroska,webm, from 'in.mkv':\n"
            '  Duration: 01:02:03.50, start: 0.000000, bitrate: 128 kb/s\n'
            '  Stream #0:0(eng): Video: h264, yuv420p, 1920x1080\n'
            '  Stream #0:1(eng): Audio: aac (LC), 44100 Hz, stereo\n'
            'At least one output file must be specified\n'))
        self.assertAlmostEqual(media.probe_duration('in.mkv', ffmpeg), 3723.5)

    def test_duration_na_is_none(self):
        ffmpeg = self.fake(exit=1, stderr=(
            "Input #0, mpegts, from 'live.ts':\n  Duration: N/A, bitrate: N/A\n"
            '  Stream #0:0: Audio: aac (LC), 48000 Hz, stereo\n'))
        self.assertIsNone(media.probe_duration('live.ts', ffmpeg))

    def test_file_without_an_audio_stream_is_no_audio(self):
        ffmpeg = self.fake(exit=1, stderr=(
            "Input #0, mov,mp4, from 'in.mp4':\n  Duration: 00:00:06.00, bitrate: 3 kb/s\n"
            '  Stream #0:0: Video: h264, yuv420p, 64x64\n'))
        with self.assertRaises(media.MediaError) as cm:
            media.probe_duration('in.mp4', ffmpeg)
        self.assertEqual(cm.exception.kind, 'no_audio')

    def test_a_stream_title_that_says_audio_is_not_an_audio_stream(self):
        ffmpeg = self.fake(exit=1, stderr=(
            "Input #0, mov,mp4, from 'in.mp4':\n  Metadata:\n    title           : Audio: notes\n"
            '  Duration: 00:00:06.00, bitrate: 3 kb/s\n  Stream #0:0: Video: h264, yuv420p, 64x64\n'))
        with self.assertRaises(media.MediaError) as cm:
            media.probe_duration('in.mp4', ffmpeg)
        self.assertEqual(cm.exception.kind, 'no_audio')

    def test_unreadable_input_is_decode_failed_not_no_audio(self):
        ffmpeg = self.fake(exit=1, stderr='in.mp4: No such file or directory\n')
        with self.assertRaises(media.MediaError) as cm:
            media.probe_duration('in.mp4', ffmpeg)
        self.assertEqual(cm.exception.kind, 'decode_failed')
        self.assertEqual(cm.exception.detail, 'in.mp4: No such file or directory')

    def test_missing_binary_is_no_ffmpeg(self):
        for binary in (None, os.path.join(self.tmp.name, 'absent')):
            with self.subTest(binary=binary), self.assertRaises(media.MediaError) as cm:
                media.probe_duration('in.mp4', binary)
            self.assertEqual(cm.exception.kind, 'no_ffmpeg')


class Decode(FakeFfmpegCase):
    def test_command_line(self):
        ffmpeg = self.fake(write_bytes=4)
        self.decode(ffmpeg, path='會議 錄影.mp4')
        self.assertEqual(self.argv(), [
            '-nostdin', '-hide_banner', '-v', 'error', '-y', '-i', '會議 錄影.mp4', '-map', '0:a:0',
            '-vn', '-ac', '1', '-ar', '16000', '-f', 's16le', '-progress', 'pipe:1', '-nostats',
            self.out])

    def test_returns_the_sample_count(self):
        ffmpeg = self.fake(write_bytes=64000)
        self.assertEqual(self.decode(ffmpeg), 32000)
        self.assertEqual(os.path.getsize(self.out), 64000)

    def test_progress_reported_from_out_time_us(self):
        ffmpeg = self.fake(write_bytes=2, progress_us=[500000, 1500000, 'N/A', -9223372036854775807, 2500000])
        seen = []
        self.decode(ffmpeg, on_progress=seen.append)
        self.assertEqual(seen, [0.5, 1.5, 2.5])

    def test_cancel_terminates_and_raises_cancelled(self):
        ffmpeg = self.fake(write_bytes=2, progress_us=[500000], hang=True)
        seen = []
        started = time.monotonic()
        with self.assertRaises(media.MediaError) as cm:
            self.decode(ffmpeg, on_progress=seen.append, cancelled=lambda: bool(seen))
        self.assertEqual(cm.exception.kind, 'cancelled')
        self.assertLess(time.monotonic() - started, 1.5)        # SIGTERM was enough
        with open(self.pid_file, encoding='utf-8') as f:
            self.assertTrue(pid_gone(int(f.read())))
        self.assertFalse(os.path.exists(self.out))              # no half-written PCM left behind

    def test_cancel_kills_when_terminate_is_ignored(self):
        ffmpeg = self.fake(write_bytes=2, progress_us=[500000], hang=True, ignore_term=True)
        seen = []
        started = time.monotonic()
        with self.assertRaises(media.MediaError) as cm:
            self.decode(ffmpeg, on_progress=seen.append, cancelled=lambda: bool(seen))
        self.assertEqual(cm.exception.kind, 'cancelled')
        self.assertGreaterEqual(time.monotonic() - started, 1.9)    # waited the 2 s grace first
        self.assertLess(time.monotonic() - started, 6.0)
        with open(self.pid_file, encoding='utf-8') as f:
            self.assertTrue(pid_gone(int(f.read())))

    def test_cancel_is_noticed_while_ffmpeg_prints_nothing(self):
        ffmpeg = self.fake(hang=True)
        calls = []

        def cancelled():
            calls.append(1)
            return len(calls) > 3
        with self.assertRaises(media.MediaError) as cm:
            self.decode(ffmpeg, cancelled=cancelled)
        self.assertEqual(cm.exception.kind, 'cancelled')

    def test_no_stream_maps_to_no_audio(self):
        # ffmpeg 9 prints an empty name here; older builds print '0:a:0'
        for name in ('', '0:a:0'):
            with self.subTest(name=name):
                ffmpeg = self.fake(exit=234, stderr=(
                    f"Stream map '{name}' matches no streams.\nTo ignore this, add a trailing '?' to the map.\n"
                    "Failed to set value '0:a:0' for option 'map': Invalid argument\n"))
                with self.assertRaises(media.MediaError) as cm:
                    self.decode(ffmpeg)
                self.assertEqual(cm.exception.kind, 'no_audio')

    def test_failure_carries_last_stderr_line(self):
        ffmpeg = self.fake(exit=1, stderr='first\nin.mp4: Invalid data found when processing input\n\n')
        with self.assertRaises(media.MediaError) as cm:
            self.decode(ffmpeg)
        self.assertEqual(cm.exception.kind, 'decode_failed')
        self.assertEqual(cm.exception.detail, 'in.mp4: Invalid data found when processing input')

    def test_failure_removes_the_partial_output(self):
        ffmpeg = self.fake(exit=1, write_bytes=100, stderr='boom\n')
        with self.assertRaises(media.MediaError):
            self.decode(ffmpeg)
        self.assertFalse(os.path.exists(self.out))

    def test_missing_binary_is_no_ffmpeg(self):
        for binary in (None, os.path.join(self.tmp.name, 'absent')):
            with self.subTest(binary=binary), self.assertRaises(media.MediaError) as cm:
                self.decode(binary)
            self.assertEqual(cm.exception.kind, 'no_ffmpeg')


@unittest.skipUnless(os.name == 'posix', 'the temporary folder of Windows is the user\'s own')
class OnlyTheOwnerReadsIt(FakeFfmpegCase):
    """#354: the decoded sound stands in a folder that all users of the computer share."""

    def modes(self, **control):
        """The mode of the file before FFmpeg starts, while it runs, and at the end."""
        old = os.umask(0o000)
        self.addCleanup(os.umask, old)
        seen, spawn = [], media._spawn

        def look():
            seen.append(stat.S_IMODE(os.stat(self.out).st_mode))
            return False

        def start(*args, **kwargs):
            look()
            return spawn(*args, **kwargs)
        with mock.patch.object(media, '_spawn', start):
            self.decode(self.fake(write_bytes=64, progress_us=[1, 2], progress_delay_s=0.05, **control),
                        cancelled=look)
        look()
        self.assertEqual(os.path.getsize(self.out), 64)
        return seen

    def test_from_the_moment_that_it_exists(self):
        seen = self.modes()
        self.assertGreater(len(seen), 2)
        self.assertEqual(set(seen), {0o600})

    def test_also_one_that_was_there(self):
        with open(self.out, 'wb') as f:
            f.write(b'old' * 100)
        os.chmod(self.out, 0o644)
        self.assertEqual(set(self.modes()), {0o600})

    def test_nothing_stays_when_ffmpeg_does_not_start(self):
        with self.assertRaises(media.MediaError) as cm:
            self.decode(None)
        self.assertEqual(cm.exception.kind, 'no_ffmpeg')
        self.assertFalse(os.path.exists(self.out))


class Clip(FakeFfmpegCase):
    def test_command_line_and_bytes(self):
        ffmpeg = self.fake(write_bytes=3200)
        data = media.decode_clip('會議 錄影.mp4', ffmpeg, 12.5, 0.1)
        self.assertEqual(data, pattern(3200))
        self.assertEqual(self.argv(), [
            '-nostdin', '-hide_banner', '-v', 'error', '-ss', '12.500', '-i', '會議 錄影.mp4',
            '-t', '0.100', '-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1'])

    def test_a_start_hours_into_the_file_is_exact(self):
        """Six digits are 0.1 s at 10,000 s and 1 s at 100,000 s."""
        for start_s in (10000.123, 100000.456):
            with self.subTest(start_s=start_s):
                media.decode_clip('in.mp4', self.fake(write_bytes=2), start_s, 1.5)
                argv = self.argv()
                self.assertEqual(argv[argv.index('-ss') + 1], f'{start_s:.3f}')
                self.assertEqual(argv[argv.index('-t') + 1], '1.500')

    def test_no_stream_maps_to_no_audio(self):
        ffmpeg = self.fake(exit=234, stderr="Stream map '' matches no streams.\n")
        with self.assertRaises(media.MediaError) as cm:
            media.decode_clip('in.mp4', ffmpeg, 0.0, 1.0)
        self.assertEqual(cm.exception.kind, 'no_audio')

    def test_failure_carries_last_stderr_line(self):
        ffmpeg = self.fake(exit=1, stderr='in.mp4: Invalid data found when processing input\n')
        with self.assertRaises(media.MediaError) as cm:
            media.decode_clip('in.mp4', ffmpeg, 0.0, 1.0)
        self.assertEqual(cm.exception.kind, 'decode_failed')
        self.assertIn('Invalid data', cm.exception.detail)

    def test_missing_binary_is_no_ffmpeg(self):
        with self.assertRaises(media.MediaError) as cm:
            media.decode_clip('in.mp4', None, 0.0, 1.0)
        self.assertEqual(cm.exception.kind, 'no_ffmpeg')


class TempFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def touch(self, name):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(b'\0\0')
        return path

    def test_temp_pcm_path_names_the_pid_and_is_unique(self):
        a, b = media.temp_pcm_path(), media.temp_pcm_path()
        self.assertNotEqual(a, b)
        self.assertEqual(os.path.dirname(a), tempfile.gettempdir())
        self.assertRegex(os.path.basename(a), rf'^whispernib-transcript-{os.getpid()}-[0-9a-f]+\.pcm$')

    def test_sweep_stale_temp_files(self):
        dead = self.touch('whispernib-transcript-999999-abc123.pcm')
        mine = self.touch(f'whispernib-transcript-{os.getpid()}-abc123.pcm')
        other = self.touch('notes.pcm')
        similar = self.touch('whispernib-transcript-999999-abc123.pcm.keep')
        removed = media.sweep_stale_temp(alive=lambda pid: pid == os.getpid(), directory=self.dir)
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(dead))
        for kept in (mine, other, similar):
            self.assertTrue(os.path.exists(kept), kept)

    @unittest.skipUnless(os.name == 'posix', 'the temporary folder of Windows is the user\'s own')
    def test_the_file_of_another_user_is_left_alone(self):                      # #354
        theirs = self.touch('whispernib-transcript-999999-abc123.pcm')
        with mock.patch.object(media.os, 'getuid', return_value=os.getuid() + 1):
            self.assertEqual(media.sweep_stale_temp(alive=lambda pid: False, directory=self.dir), 0)
        self.assertTrue(os.path.exists(theirs))
        self.assertEqual(media.sweep_stale_temp(alive=lambda pid: False, directory=self.dir), 1)

    def test_pid_alive_knows_this_process_and_a_dead_one(self):
        self.assertTrue(media.pid_alive(os.getpid()))
        proc = None
        try:
            import subprocess
            proc = subprocess.Popen([sys.executable, '-c', 'pass'])
            proc.wait()
            self.assertFalse(media.pid_alive(proc.pid))
        finally:
            if proc is not None:
                proc.wait()

    def test_default_sweep_leaves_a_live_process_file_alone(self):
        mine = self.touch(f'whispernib-transcript-{os.getpid()}-ff.pcm')
        self.assertEqual(media.sweep_stale_temp(directory=self.dir), 0)
        self.assertTrue(os.path.exists(mine))


class RealFfmpeg(unittest.TestCase):
    """A real ffmpeg on the synthetic fixtures. Never skipped (see the module docstring)."""

    @classmethod
    def setUpClass(cls):
        cls.ffmpeg = media.ffmpeg_path()
        if cls.ffmpeg is None:
            raise AssertionError('no ffmpeg found: install ffmpeg (docs/dev-setup.md), or set '
                                 f'{media.FFMPEG_ENV} to its path')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def decode(self, path):
        out = os.path.join(self.dir, 'out.pcm')
        count = media.decode_to_pcm(path, self.ffmpeg, out, lambda s: None, lambda: False)
        self.assertEqual(os.path.getsize(out), count * 2)
        return count, pcm_file_samples(out)

    def test_the_fixture_set_is_complete(self):
        have = set(os.listdir(FIXTURES))
        want = {'tones.mp4', 'tones.mkv', 'tones.m4a', 'tones.mp3', 'tones.wav', 'tones.flac',
                'tones.ogg', 'two-tracks.mkv', 'video-no-audio.mp4'}
        self.assertEqual(want - have, set())
        for name in want:
            self.assertLessEqual(os.path.getsize(os.path.join(FIXTURES, name)), 100 * 1000, name)

    def test_decodes_every_fixture(self):
        names = ['tones.mp4', 'tones.mkv', 'tones.m4a', 'tones.mp3', 'tones.wav', 'tones.flac',
                 'tones.ogg', 'two-tracks.mkv']
        for name in names:
            with self.subTest(name=name):
                count, samples = self.decode(os.path.join(FIXTURES, name))
                self.assertAlmostEqual(count / SAMPLE_RATE, 6.0, delta=0.05)
                self.assertGreater(peak_dbfs(samples), -30)

    def test_a_file_already_at_the_output_path_is_replaced(self):
        # Without `-y`, FFmpeg refuses an existing output file: 9.0 printed "already exists.
        # Exiting." and exited 0 (the stale bytes stayed, read as a fresh decode), 9.1 exits 239.
        # Both must end with the new decode in the file.
        out = os.path.join(self.dir, 'out.pcm')
        with open(out, 'wb') as f:
            f.write(b'\x01\x02' * 1000)
        count = media.decode_to_pcm(os.path.join(FIXTURES, 'tones.wav'), self.ffmpeg, out,
                                    lambda s: None, lambda: False)
        self.assertAlmostEqual(count / SAMPLE_RATE, 6.0, delta=0.05)
        self.assertEqual(os.path.getsize(out), count * 2)
        self.assertGreater(peak_dbfs(pcm_file_samples(out)), -30)

    def test_the_tone_pattern_survives_the_decode(self):
        _, samples = self.decode(os.path.join(FIXTURES, 'tones.wav'))
        second = lambda a, b: samples[int(a * SAMPLE_RATE):int(b * SAMPLE_RATE)]   # noqa: E731
        self.assertGreater(peak_dbfs(second(0.1, 0.9)), -30)       # 1 s tone
        self.assertLess(peak_dbfs(second(1.1, 1.9)), -60)          # 1 s silence
        self.assertGreater(peak_dbfs(second(2.1, 3.9)), -30)       # 2 s tone
        self.assertLess(peak_dbfs(second(4.1, 5.9)), -60)          # 2 s silence

    def test_first_audio_track_is_used(self):
        _, samples = self.decode(os.path.join(FIXTURES, 'two-tracks.mkv'))
        self.assertGreater(peak_dbfs(samples), -30)

    def test_probe_duration(self):
        for name in ('tones.mp4', 'tones.mkv', 'tones.wav'):
            with self.subTest(name=name):
                got = media.probe_duration(os.path.join(FIXTURES, name), self.ffmpeg)
                self.assertAlmostEqual(got, 6.0, delta=0.05)

    def test_video_without_audio_is_no_audio(self):
        path = os.path.join(FIXTURES, 'video-no-audio.mp4')
        with self.assertRaises(media.MediaError) as cm:
            media.probe_duration(path, self.ffmpeg)
        self.assertEqual(cm.exception.kind, 'no_audio')
        with self.assertRaises(media.MediaError) as cm:
            self.decode(path)
        self.assertEqual(cm.exception.kind, 'no_audio')
        with self.assertRaises(media.MediaError) as cm:
            media.decode_clip(path, self.ffmpeg, 0.0, 1.0)
        self.assertEqual(cm.exception.kind, 'no_audio')

    def test_a_file_that_is_not_media_is_decode_failed(self):
        path = os.path.join(self.dir, 'notes.mp4')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('this is not a media file\n' * 20)
        with self.assertRaises(media.MediaError) as cm:
            self.decode(path)
        self.assertEqual(cm.exception.kind, 'decode_failed')
        self.assertTrue(cm.exception.detail)

    def test_decode_non_ascii_path_with_spaces(self):
        folder = os.path.join(self.dir, '會議 錄影')
        os.makedirs(folder)
        path = os.path.join(folder, '第 3 次.mp4')
        shutil.copyfile(os.path.join(FIXTURES, 'tones.mp4'), path)
        self.assertAlmostEqual(media.probe_duration(path, self.ffmpeg), 6.0, delta=0.05)
        count, samples = self.decode(path)
        self.assertAlmostEqual(count / SAMPLE_RATE, 6.0, delta=0.05)
        self.assertGreater(peak_dbfs(samples), -30)
        clip = np.frombuffer(media.decode_clip(path, self.ffmpeg, 2.0, 1.0), dtype=np.int16)
        self.assertGreater(peak_dbfs(clip), -30)

    def test_decode_clip_seeks(self):
        path = os.path.join(FIXTURES, 'tones.mp4')
        tone = np.frombuffer(media.decode_clip(path, self.ffmpeg, 2.0, 1.0), dtype=np.int16)
        quiet = np.frombuffer(media.decode_clip(path, self.ffmpeg, 1.0, 1.0), dtype=np.int16)
        self.assertAlmostEqual(len(tone) / SAMPLE_RATE, 1.0, delta=0.05)
        self.assertAlmostEqual(len(quiet) / SAMPLE_RATE, 1.0, delta=0.05)
        self.assertGreater(peak_dbfs(tone[1600:-1600]), -30)
        self.assertLess(peak_dbfs(quiet[1600:-1600]), -60)

    def test_real_cancel(self):
        out = os.path.join(self.dir, 'out.pcm')
        with self.assertRaises(media.MediaError) as cm:
            media.decode_to_pcm(os.path.join(FIXTURES, 'tones.mp4'), self.ffmpeg, out,
                                lambda s: None, lambda: True)
        self.assertEqual(cm.exception.kind, 'cancelled')
        self.assertFalse(os.path.exists(out))


if __name__ == '__main__':
    unittest.main()
