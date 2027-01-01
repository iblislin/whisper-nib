# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts/session_audio (#216): the sound file of a recording that is still running. All sound here
is synthetic, and no test makes a large file.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_session_audio
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import contextlib
import errno
import io
import random
import stat
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import audio_clip as ac
from whispernib.transcripts import media
from whispernib.transcripts import session_audio as sa

HEADER = 44
Usage = collections.namedtuple('Usage', 'total used free')
PLENTY = Usage(10 ** 13, 0, 10 ** 13)


def noise(frames, channels, seed=1):
    return np.random.default_rng(seed).integers(-32768, 32768, (frames, channels)).astype('<i2')


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


class FailingFile:
    """The writer's file, whose write() fails after `room` more bytes, in the middle of a call."""

    def __init__(self, file, room, code):
        self._file, self.room, self.code = file, room, code

    def __getattr__(self, name):
        return getattr(self._file, name)

    def write(self, data):
        fits = min(len(data), self.room)
        self._file.write(bytes(data[:fits]))
        self.room -= fits
        if fits < len(data):
            raise OSError(self.code, os.strerror(self.code))
        return fits


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.path = os.path.join(self.dir, 'audio.wav')

    def writer(self, rate=48000, channels=2, max_s=3600, path=None, **options):
        options.setdefault('disk_usage', lambda _folder: PLENTY)
        writer = sa.SessionWriter(path or self.path, rate, channels, max_s=max_s, **options)
        self.addCleanup(writer.close)
        return writer

    def recorded(self, sound, rate=48000, path=None):
        writer = self.writer(rate, sound.shape[1], path=path)
        self.assertIsNone(writer.append(sound.tobytes()))
        writer.close()
        return path or self.path

    def contents(self, path=None):
        with open(path or self.path, 'rb') as f:
            return f.read()

    def assert_sound(self, expected, path=None):
        got = ac.read_original(path or self.path).samples
        self.assertEqual(got.shape, expected.shape)
        self.assertTrue(np.array_equal(got, expected))


class Writing(Folder):
    def test_the_open_file_is_readable(self):
        for rate, channels in ((48000, 2), (44100, 1), (16000, 1)):
            with self.subTest(rate=rate, channels=channels):
                path = os.path.join(self.dir, f'{rate}.wav')
                sound = noise(rate * 2, channels)
                writer = self.writer(rate, channels, path=path)
                writer.append(sound.tobytes() + b'\x55')        # and the first byte of a frame
                part = sound[rate:rate + rate // 2]
                self.assert_sound(sound, path)
                got = ac.read_original(path, 1.0, 0.5)
                self.assertEqual(got.rate, rate)
                self.assertTrue(np.array_equal(got.samples, part))
                ffmpeg = media.ffmpeg_path()
                if ffmpeg:
                    cut = os.path.join(self.dir, 'cut.wav')
                    media.cut_clip(path, ffmpeg, 1.0, 0.5, cut, 'wav')
                    self.assert_sound(part, cut)

    def test_a_closed_file_says_its_true_length(self):
        sound = noise(1001, 2)
        writer = self.writer()
        writer.append(sound.tobytes())
        self.assertEqual((writer.frames, writer.seconds), (1001, 1001 / 48000))
        writer.close()
        writer.close()
        self.assertIsNone(writer.append(b'\0' * 4))
        data = self.contents()
        self.assertEqual(len(data), HEADER + 4004)
        self.assertEqual(int.from_bytes(data[40:44], 'little'), 4004)
        self.assertEqual(int.from_bytes(data[4:8], 'little'), 4004 + 36)
        self.assert_sound(sound)

    def test_a_block_may_end_inside_a_frame(self):
        sound = noise(5000, 2)
        pcm, rng, at = sound.tobytes(), random.Random(3), 0
        writer = self.writer()
        while at < len(pcm):
            size = rng.randint(0, 99)
            writer.append(pcm[at:at + size])
            at += size
            self.assertEqual(os.path.getsize(self.path), HEADER + min(at, len(pcm)) // 4 * 4)
        self.assert_sound(sound)

    def test_silence_starts_a_new_run_of_whole_frames(self):
        sound = noise(100, 2)
        writer = self.writer()
        writer.append(sound.tobytes() + b'\x55\x55\x55')        # its source died inside a frame
        writer.append_silence(600000)                           # more than one piece
        writer.append(sound.tobytes())
        self.assert_sound(np.concatenate((sound, np.zeros((600000, 2), '<i2'), sound)))

    def test_an_existing_recording_is_never_overwritten(self):
        self.recorded(noise(10, 2))
        before = self.contents()
        with self.assertRaises(sa.SessionAudioError) as caught:
            self.writer()
        self.assertEqual(self.contents(), before)
        self.assertNotIn(self.dir, str(caught.exception))       # it may be logged

    @unittest.skipIf(sys.platform == 'win32', 'POSIX permissions')
    def test_the_folder_is_private(self):
        folder = os.path.join(self.dir, 'new')
        self.writer(path=os.path.join(folder, 'audio.wav'))
        self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)


class Stopping(Folder):
    def test_disk_full_in_a_write(self):
        sound = noise(1000, 2)
        for room in (0, 1, 2, 3, 4, 1001, 3999):
            with self.subTest(room=room):
                path = os.path.join(self.dir, f'{room}.wav')
                writer = self.writer(path=path)
                self.assertIsNone(writer.append(sound.tobytes()))
                writer._file = FailingFile(writer._file, room, errno.ENOSPC)
                self.assertEqual(writer.append(sound.tobytes()), sa.STOP_DISK)
                writer._file.room = 10 ** 6             # somebody makes room: still stopped
                self.assertIsNone(writer.append(sound.tobytes()))
                self.assertIsNone(writer.append_silence(10))
                expected = np.concatenate((sound, sound[:room // 4]))
                self.assertEqual(writer.frames, len(expected))
                self.assert_sound(expected, path)
                writer.close()
                self.assertEqual(os.path.getsize(path), HEADER + expected.nbytes)
                self.assert_sound(expected, path)

    def test_disk_full_when_it_is_synced(self):
        def fsync(_fd):
            raise OSError(errno.ENOSPC, 'full')
        sound = noise(100, 2)
        writer = self.writer(sync_every_s=0, fsync=fsync)
        self.assertIsNone(writer.append(sound.tobytes()))
        writer._syncing.join()
        self.assertEqual(writer.append(sound.tobytes()), sa.STOP_DISK)      # the next block tells
        self.assertIsNone(writer.append(sound.tobytes()))
        writer.close()
        self.assert_sound(np.concatenate((sound, sound)))

    def test_too_little_free_space_stops_before_the_disk_is_full(self):
        free = [sa.MIN_FREE_BYTES]
        asked = []

        def usage(folder):
            asked.append(folder)
            return Usage(0, 0, free[0])
        writer = self.writer(disk_usage=usage)
        self.assertIsNone(writer.append(b'\1\0' * 200))
        free[0] -= 1
        self.assertEqual(writer.append(b'\1\0' * 200), sa.STOP_DISK)
        self.assertIsNone(writer.append(b'\1\0' * 200))
        self.assertEqual(writer.frames, 200)
        self.assertEqual(set(asked), {self.dir})

    def test_another_failure_is_an_error_once(self):
        sound = noise(100, 2)
        writer = self.writer()
        writer._file = FailingFile(writer._file, 41, errno.EIO)
        with self.assertRaises(sa.SessionAudioError) as caught:
            writer.append(sound.tobytes())
        self.assertEqual(caught.exception.kind, 'io')
        self.assertIsNone(writer.append(sound.tobytes()))
        writer.close()
        self.assert_sound(sound[:10])

    def test_the_limit_stops_at_max_s(self):
        sound = noise(16000, 1)
        writer = self.writer(16000, 1, max_s=0.75)
        self.assertIsNone(writer.append(sound[:11999].tobytes()))
        self.assertEqual(writer.append(sound[11999:].tobytes()), sa.STOP_LIMIT)
        self.assertIsNone(writer.append(sound.tobytes()))
        self.assertEqual(writer.seconds, 0.75)
        writer.close()
        self.assert_sound(sound[:12000])

    def test_a_block_that_ends_at_the_limit_stops_at_once(self):
        writer = self.writer(16000, 1, max_s=0.75)
        self.assertEqual(writer.append(bytes(24000)), sa.STOP_LIMIT)
        self.assertEqual(writer.seconds, 0.75)

    def test_the_limit_stops_silence_too(self):
        writer = self.writer(max_s=20)
        self.assertEqual(writer.append_silence(48000 * 60), sa.STOP_LIMIT)
        self.assertEqual(writer.seconds, 20)

    def test_a_file_system_with_a_smaller_limit(self):
        """FAT32 takes 4 GB less one byte."""
        sound = noise(300, 2)
        writer = self.writer(max_s=None)
        writer._file = FailingFile(writer._file, 1003, errno.EFBIG)
        self.assertEqual(writer.append(sound.tobytes()), sa.STOP_FILE_FULL)
        self.assertIsNone(writer.append(sound.tobytes()))
        writer.close()
        self.assert_sound(sound[:250])

    def test_fsync_at_most_every_5_s(self):
        clock, synced = Clock(), []
        writer = self.writer(monotonic=clock, fsync=lambda _fd: synced.append(clock.now))
        for _ in range(200):                            # 20 s in blocks of 0.1 s
            clock.now = round(clock.now + 0.1, 1)
            writer.append(bytes(400))
            if writer._syncing is not None:
                writer._syncing.join()
        self.assertEqual(synced, [105.0, 110.0, 115.0, 120.0])
        writer.close()
        writer._syncing.join()
        self.assertEqual(len(synced), 5)


class SlowDisk(Folder):
    """An fsync can take seconds. Nobody waits for it: neither the capture's thread nor, through its
    lock, the GUI thread that stops the recording."""

    def setUp(self):
        super().setUp()
        self.began, self.go_on = threading.Semaphore(0), threading.Semaphore(0)
        self.seen, self.ended = [], []
        self.running, self.most = 0, 0

    def fsync(self, fd):
        self.running += 1
        self.most = max(self.most, self.running)
        self.seen.append((os.fstat(fd), fd, self.contents()))
        self.began.release()
        self.go_on.acquire(timeout=5)           # a limit: a wrong writer waits here for ever
        self.running -= 1
        self.ended.append(fd)

    def slow_writer(self, **options):
        writer = self.writer(fsync=self.fsync, **options)
        self.addCleanup(lambda: writer._syncing and writer._syncing.join())
        self.addCleanup(self.go_on.release, 100)
        return writer

    def test_nobody_waits_for_a_sync(self):
        sound = noise(3000, 2)
        writer = self.slow_writer(sync_every_s=0)
        for first in (0, 1000, 2000):
            self.assertIsNone(writer.append(sound[first:first + 1000].tobytes()))
        self.assertTrue(self.began.acquire(timeout=20))
        writer.close()
        self.assertEqual(self.ended, [])
        # whoever reads it now has all of it, with its true length
        self.assertEqual(int.from_bytes(self.contents()[40:44], 'little'), sound.nbytes)
        self.assert_sound(sound)

    def test_the_last_sync_comes_after_the_others_and_sees_everything(self):
        sound = noise(2000, 2)
        writer = self.slow_writer(sync_every_s=0)
        writer.append(sound[:1000].tobytes())
        self.assertTrue(self.began.acquire(timeout=20))
        writer.append(sound[1000:].tobytes())
        writer.close()
        self.assertFalse(self.began.acquire(timeout=0.3), 'the last one began beside the first')
        self.go_on.release()
        self.assertTrue(self.began.acquire(timeout=20))
        self.go_on.release()
        writer._syncing.join(20)
        self.assertEqual((len(self.seen), self.most), (2, 1))
        self.assertEqual(self.seen[-1][2], self.contents())
        self.assertEqual(len(self.contents()), HEADER + sound.nbytes)

    def test_a_sync_has_the_file_and_a_descriptor_of_its_own(self):
        writer = self.slow_writer(sync_every_s=0)
        own = writer._file.fileno()
        writer.append(bytes(4000))
        self.assertTrue(self.began.acquire(timeout=20))
        writer.close()
        self.go_on.release(2)
        writer._syncing.join(20)
        self.assertEqual(len(self.seen), 2)
        for info, fd, _contents in self.seen:
            self.assertTrue(os.path.samestat(info, os.stat(self.path)))
        self.assertNotEqual(self.seen[0][1], own)
        with self.assertRaises(OSError):
            os.fstat(self.seen[-1][1])                  # closed again

    def test_a_file_that_is_gone_is_not_synced(self):
        writer = self.slow_writer(sync_every_s=0)
        writer.append(bytes(4000))
        self.assertTrue(self.began.acquire(timeout=20))
        writer.close()
        os.remove(self.path)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.go_on.release(2)
            writer._syncing.join(20)
        self.assertEqual((len(self.seen), err.getvalue()), (1, ''))

    def test_a_sync_that_cannot_open_the_file_ends_no_recording(self):
        writer = self.slow_writer(sync_every_s=0)
        with mock.patch.object(sa.os, 'open', side_effect=OSError(errno.EMFILE, 'too many')) as opened:
            for _ in range(3):
                self.assertIsNone(writer.append(bytes(4000)))
                writer._syncing.join(20)
        self.assertEqual((opened.call_count, self.seen, writer.frames), (3, [], 3000))

    def test_a_recording_without_a_frame_is_not_synced(self):
        """It is deleted at once, which Windows refuses while it is open."""
        writer = self.slow_writer()
        writer.close()
        self.assertIsNone(writer._syncing)

    def test_the_flac_waits_for_it_before_the_wav_goes(self):
        sound = noise(1000, 2)
        writer = self.slow_writer()
        writer.append(sound.tobytes())
        writer.close()
        self.assertTrue(self.began.acquire(timeout=20))
        removed, remove = [], os.remove

        def noted(path):
            if path == self.path:
                removed.append(len(self.ended))
            remove(path)
        renamed, replace = threading.Event(), os.replace

        def noted_replace(*args):
            replace(*args)
            renamed.set()
        with mock.patch.object(sa.os, 'remove', noted), \
                mock.patch.object(sa.os, 'replace', noted_replace), \
                mock.patch.object(sa.os, 'fsync', lambda _fd: None):
            worker = threading.Thread(target=sa.to_flac, args=(self.path,))
            worker.start()
            self.assertTrue(renamed.wait(20))
            worker.join(0.3)
            self.assertEqual((removed, worker.is_alive()), ([], True))
            self.go_on.release()
            worker.join(20)
        self.assertEqual(removed, [1])
        self.assert_sound(sound, os.path.join(self.dir, 'audio.flac'))


class Repair(Folder):
    def test_a_file_cut_at_any_byte_gives_every_whole_frame(self):
        sound = noise(3000, 2)
        writer = self.writer()
        writer.append(sound.tobytes())
        whole = self.contents()                         # as a killed writer leaves it
        writer.close()
        rng = random.Random(5)
        cuts = [0, 1, 43, 44, 45, 47, 48, len(whole)]
        cuts += [rng.randint(0, 43) for _ in range(12)]
        cuts += [rng.randint(44, len(whole)) for _ in range(180)]
        self.assertEqual(len(cuts), 200)
        path = os.path.join(self.dir, 'cut.wav')
        for cut in cuts:
            with self.subTest(cut=cut):
                with open(path, 'wb') as f:
                    f.write(whole[:cut])
                if cut < HEADER:
                    with self.assertRaises(sa.SessionAudioError) as caught:
                        sa.repair(path)
                    self.assertEqual(caught.exception.kind, 'bad_file')
                    self.assertEqual(self.contents(path), whole[:cut])
                    continue
                frames = (cut - HEADER) // 4
                self.assertEqual(sa.repair(path), frames)
                self.assert_sound(sound[:frames], path)
                data = self.contents(path)
                self.assertEqual(len(data), HEADER + frames * 4)
                self.assertEqual(int.from_bytes(data[40:44], 'little'), frames * 4)

    def test_a_file_that_is_in_order_is_not_written(self):
        self.recorded(noise(100, 2))
        os.utime(self.path, (1000, 1000))
        self.assertEqual(sa.repair(self.path), 100)
        self.assertEqual(os.path.getmtime(self.path), 1000)

    def test_another_file_is_refused_and_kept(self):
        for name, data in (('text', b'no sound at all ' * 10), ('zeros', bytes(200))):
            with self.subTest(name):
                with open(self.path, 'wb') as f:
                    f.write(data)
                with self.assertRaises(sa.SessionAudioError):
                    sa.repair(self.path)
                self.assertEqual(self.contents(), data)
        with self.assertRaises(sa.SessionAudioError):
            sa.repair(os.path.join(self.dir, 'missing.wav'))


class WatchedFile:
    """The writer's file; `states` holds the whole file after every write, as a kill there leaves it."""

    def __init__(self, file, path):
        self._file, self._path, self.states = file, path, []

    def __getattr__(self, name):
        return getattr(self._file, name)

    def write(self, data):
        count = self._file.write(data)
        with open(self._path, 'rb') as f:
            self.states.append(f.read())
        return count


class PastFourGigabytes(Folder):
    """A plain WAV cannot say more than 4 GB. Here it can say MOST bytes of sound; the last test uses
    the real number, on a file with a hole."""

    MOST = 4000                                         # 1000 stereo frames
    LONG = 80                                           # the header with the reserved chunk

    def small(self):
        patch = mock.patch.object(sa, '_MAX_RIFF', self.LONG - 8 + self.MOST)
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_recording_that_stays_below_is_the_wav_of_before(self):
        sound = noise(1000, 2)
        with wave.open(os.path.join(self.dir, 'plain.wav'), 'wb') as f:
            f.setparams((2, 2, 48000, 0, 'NONE', ''))
            f.writeframes(sound.tobytes())
        writer = self.writer(max_s=4 * 3600)
        writer.append(sound.tobytes())
        writer.close()
        self.assertEqual(self.contents(), self.contents(os.path.join(self.dir, 'plain.wav')))

    def test_only_a_recording_that_can_pass_reserves_the_place(self):
        for rate, max_s, size in ((48000, 6 * 3600, 44), (48000, 7 * 3600, 80), (96000, 4 * 3600, 80),
                                  (48000, None, 80)):
            with self.subTest(rate=rate, max_s=max_s):
                path = os.path.join(self.dir, f'{rate}-{max_s}.wav')
                self.writer(rate, max_s=max_s, path=path).close()
                self.assertEqual(os.path.getsize(path), size)
                self.assertEqual(ac.info(path).frames, 0)

    def test_without_a_limit_below_4_gb_it_is_a_plain_wav(self):
        sound = noise(1001, 2)
        writer = self.writer(max_s=None)
        writer.append(sound.tobytes())
        self.assert_sound(sound)
        writer.close()
        self.assertEqual(self.contents()[:4], b'RIFF')
        self.assert_sound(sound)
        with wave.open(self.path) as f:                 # a reader that knows no RF64
            self.assertEqual(f.readframes(9999), sound.tobytes())

    def test_it_is_readable_on_both_sides(self):
        self.small()
        sound = noise(48000, 2)
        writer = self.writer(max_s=None)
        reader = sa.GrowingReader(self.path)            # opened before the file is long
        self.addCleanup(reader.close)
        ffmpeg, pieces = media.ffmpeg_path(), []
        for first, last, form in ((0, 999, b'RIFF'), (999, 1000, b'RIFF'), (1000, 1001, b'RF64'),
                                  (1001, 48000, b'RF64')):
            with self.subTest(frames=last):
                self.assertIsNone(writer.append(sound[first:last].tobytes()))
                self.assertEqual(self.contents()[:4], form)
                self.assert_sound(sound[:last])
                pieces.append(reader.read(10 ** 6))
                if ffmpeg:
                    cut = os.path.join(self.dir, 'cut.wav')
                    media.cut_clip(self.path, ffmpeg, 0.01, 60, cut, 'wav')
                    self.assert_sound(sound[480:last], cut)
                    self.assertAlmostEqual(media.probe_duration(self.path, ffmpeg), last / 48000,
                                           delta=0.011)     # FFmpeg prints hundredths
        writer.append(b'\x55')
        writer.close()
        self.assertEqual(self.contents()[:4], b'RF64')
        self.assertEqual(os.path.getsize(self.path), self.LONG + sound.nbytes)
        self.assert_sound(sound)
        if ffmpeg:
            self.assertAlmostEqual(media.probe_duration(self.path, ffmpeg), 1.0, delta=0.01)
        got = np.concatenate(pieces + [reader.finish()])
        self.assertTrue(np.array_equal(got, ac.read_model(self.path)))

    def test_a_kill_at_any_moment(self):
        self.small()
        sound = noise(1200, 2)
        writer = self.writer(max_s=None)
        writer._file = WatchedFile(writer._file, self.path)
        pcm = sound.tobytes()
        for at in range(3900, 4100, 50):                # in the middle of frames
            writer.append(pcm[:at] if at == 3900 else pcm[at - 50:at])
        states = writer._file.states
        writer.close()                                  # adds its own
        forms = [state[:4] for state in states]
        self.assertEqual((forms[0], forms[-1]), (b'RIFF', b'RF64'))
        path = os.path.join(self.dir, 'killed.wav')
        for number, state in enumerate(states):
            with self.subTest(number=number):
                self.check_killed(path, state, sound)

    def check_killed(self, path, state, sound, readable=True):
        frames = (len(state) - self.LONG) // 4
        with open(path, 'wb') as f:
            f.write(state)
        if readable:
            self.assert_sound(sound[:frames], path)     # also when nobody repaired it
        self.assertEqual(sa.repair(path), frames)
        self.assert_sound(sound[:frames], path)
        self.assertEqual(self.contents(path)[:4], b'RF64' if frames * 4 > self.MOST else b'RIFF')
        self.assertEqual(os.path.getsize(path), self.LONG + frames * 4)
        os.utime(path, (1000, 1000))
        self.assertEqual(sa.repair(path), frames)
        self.assertEqual(os.path.getmtime(path), 1000)

    def test_a_power_cut_may_lose_the_header_or_the_sound(self):
        self.small()
        sound = noise(1200, 2)
        writer = self.writer(max_s=None)
        writer.append(sound[:10].tobytes())
        plain = self.contents()[:self.LONG]
        writer.append(sound[10:].tobytes())
        long = self.contents()[:self.LONG]
        self.assertEqual((plain[:4], long[:4]), (b'RIFF', b'RF64'))
        path = os.path.join(self.dir, 'cut.wav')
        for header in (plain, long):
            for size in (0, 1, 3999, 4000, 4001, 4004, 4800):
                with self.subTest(header=header[:4], size=size):
                    self.check_killed(path, header + sound.tobytes()[:size], sound,
                                      readable=header is long or size < 4004)
        for size in (12, 44, 79):                       # cut off inside the header
            with open(path, 'wb') as f:
                f.write(long[:size])
            with self.assertRaises(sa.SessionAudioError):
                sa.repair(path)

    def test_the_new_length_is_on_the_disk_before_the_sound(self):
        self.small()
        sizes = []
        writer = self.writer(max_s=None, sync_every_s=10 ** 9,
                             fsync=lambda _fd: sizes.append((self.contents()[:4], len(self.contents()))))
        writer.append(bytes(4000))
        self.assertEqual(sizes, [])
        writer.append(bytes(400))
        self.assertEqual(sizes, [(b'RF64', self.LONG + 4000)])

    def test_a_full_disk_when_the_header_changes(self):
        self.small()
        sound = noise(1200, 2)
        writer = self.writer(max_s=None)
        writer.append(sound[:1000].tobytes())
        writer._file = FailingFile(writer._file, 0, errno.ENOSPC)
        self.assertEqual(writer.append(sound[1000:].tobytes()), sa.STOP_DISK)
        writer.close()
        self.assert_sound(sound[:1000])

    def test_the_time_limit_holds_beyond_it(self):
        self.small()
        sound = noise(3000, 2)
        writer = self.writer(max_s=0.05)
        self.assertEqual(writer.append(sound.tobytes()), sa.STOP_LIMIT)
        writer.close()
        self.assert_sound(sound[:2400])

    def test_its_flac(self):
        self.small()
        sound = noise(5000, 2)
        writer = self.writer(max_s=None)
        writer.append(sound.tobytes())
        writer.close()
        self.assert_sound(sound, sa.to_flac(self.path))
        self.assertFalse(os.path.exists(self.path))

    @unittest.skipIf(sys.platform == 'win32', 'NTFS would write 4 GB: the hole is no hole there')
    def test_the_real_number(self):
        probe = os.path.join(self.dir, 'hole')
        with open(probe, 'wb') as f:
            f.truncate(1 << 24)
        if os.stat(probe).st_blocks * 512 > 1 << 20:
            self.skipTest('this file system has no holes')
        sound = noise(4800, 2)
        most = 0xFFFFFFFF - 72
        most -= most % 4
        writer = self.writer(max_s=None)
        writer._file.truncate(80 + most - 2400 * 4)
        writer._file.seek(0, os.SEEK_END)
        writer.frames = most // 4 - 2400
        self.assertIsNone(writer.append(sound[:2400].tobytes()))
        frames = most // 4
        for more, form in ((0, b'RIFF'), (2400, b'RF64')):
            if more:
                self.assertIsNone(writer.append(sound[2400:].tobytes()))
            self.check_the_end(frames + more, sound[:2400 + more], form)
        writer.close()
        self.check_the_end(frames + 2400, sound, b'RF64')
        self.assertEqual(sa.repair(self.path), frames + 2400)
        self.assertLess(os.stat(self.path).st_blocks * 512, 1 << 24)        # no gigabytes written

    def check_the_end(self, frames, tail, form):
        with open(self.path, 'rb') as f:
            self.assertEqual(f.read(4), form)
        self.assertEqual(ac.info(self.path).frames, frames)
        start_s = (frames - len(tail)) // 48 / 1000     # a whole millisecond before the tail
        skip = frames - len(tail) - round(start_s * 48000)
        got = ac.read_original(self.path, start_s).samples
        self.assertTrue(np.array_equal(got[skip:], tail))
        ffmpeg = media.ffmpeg_path()
        if ffmpeg:
            cut = os.path.join(self.dir, 'cut.wav')
            deadline = time.monotonic() + 60            # it can hang on a wrong header
            media.cut_clip(self.path, ffmpeg, start_s, 60, cut, 'wav',
                           cancelled=lambda: time.monotonic() > deadline)
            self.assert_sound(got, cut)
        start_at = ac.output_length(frames, 48000) - 1000
        reader = sa.GrowingReader(self.path, start_at=start_at)
        self.addCleanup(reader.close)
        self.assertTrue(np.array_equal(np.concatenate((reader.read(10 ** 5), reader.finish())),
                                       ac.read_model(self.path, start_at / 16000)))


class Reading(Folder):
    SOURCES = ((48000, 2), (44100, 1), (16000, 1), (16000, 2), (8000, 1))

    def reader(self, path=None, **options):
        reader = sa.GrowingReader(path or self.path, **options)
        self.addCleanup(reader.close)
        return reader

    def test_reader_equals_read_model(self):
        for number, (rate, channels) in enumerate(self.SOURCES):
            with self.subTest(rate=rate, channels=channels):
                rng = random.Random(number)
                path = os.path.join(self.dir, f'{number}.wav')
                pcm = noise(rate * 3 + 17, channels, seed=number).tobytes()
                writer = self.writer(rate, channels, path=path)
                reader = self.reader(path)
                pieces, at, early = [], 0, 0
                while at < len(pcm):
                    size = rng.randint(1, len(pcm) // 20)
                    writer.append(pcm[at:at + size])
                    at += size
                    for _ in range(rng.randint(0, 3)):
                        most = rng.randint(1, 5000)
                        pieces.append(reader.read(most))
                        self.assertLessEqual(len(pieces[-1]), most)
                        early += len(pieces[-1])
                        self.assertEqual(reader.position, early)
                writer.close()
                expected = ac.read_model(path)
                self.assertGreater(early, len(expected) // 4)       # it did follow the writer
                pieces.append(reader.finish())
                got = np.concatenate(pieces)
                self.assertEqual((got.dtype, got.ndim), (np.int16, 1))
                self.assertTrue(np.array_equal(got, expected))
                self.assertEqual(reader.position, len(expected))
                self.assertEqual((len(reader.read(10)), len(reader.finish())), (0, 0))

    def test_a_start_in_the_middle_gives_the_same_tail(self):
        for number, (rate, channels) in enumerate(self.SOURCES):
            path = self.recorded(noise(rate + 5, channels), rate, os.path.join(self.dir, f'{number}.wav'))
            expected = ac.read_model(path)
            for start in (0, 1, 7, 160, 8001, len(expected) - 1, len(expected), len(expected) + 1,
                          len(expected) + 5000):
                with self.subTest(rate=rate, channels=channels, start=start):
                    reader = self.reader(path, start_at=start)
                    self.assertEqual(reader.position, start)
                    got = np.concatenate((reader.read(3000), reader.finish()))
                    self.assertTrue(np.array_equal(got, expected[start:]))
                    self.assertEqual(reader.position, start + len(got))

    def test_read_gives_all_it_can(self):
        """Empty means that nothing new is there: a caller may wait then."""
        writer = self.writer()
        reader = self.reader()
        self.assertEqual(len(reader.read(100)), 0)
        writer.append(noise(48000, 2).tobytes())
        self.assertEqual(len(reader.read(10000)), 10000)
        rest = reader.read(10000)
        self.assertGreater(len(rest), 5900)             # all but the resampler's latency
        self.assertEqual(len(reader.read(10000)), 0)
        writer.append(noise(48000, 2).tobytes())
        self.assertEqual(len(reader.read(100)), 100)

    def test_a_file_that_is_not_a_recording(self):
        with open(self.path, 'wb') as f:
            f.write(b'RIFF')
        for path in (self.path, os.path.join(self.dir, 'missing.wav')):
            with self.assertRaises(sa.SessionAudioError):
                sa.GrowingReader(path)


class Flac(Folder):
    def setUp(self):
        super().setUp()
        self.flac = os.path.join(self.dir, 'audio.flac')
        self.part = self.flac + '.part'
        self.sound = noise(150000, 2)                   # more than two blocks
        self.recorded(self.sound)

    def assert_only_the_wav(self):
        self.assertEqual(os.listdir(self.dir), ['audio.wav'])
        self.assert_sound(self.sound)

    def refused(self, kind, **options):
        with self.assertRaises(sa.SessionAudioError) as caught:
            sa.to_flac(self.path, **options)
        self.assertEqual(caught.exception.kind, kind)
        self.assertNotIn(self.dir, str(caught.exception))

    def test_flac_ok_removes_the_wav(self):
        self.assertEqual(sa.to_flac(self.path), self.flac)
        self.assertEqual(os.listdir(self.dir), ['audio.flac'])
        self.assert_sound(self.sound, self.flac)
        self.assertEqual(ac.info(self.flac), ac.Info(48000, 2, 150000, 'PCM_16'))

    def test_flac_that_differs_keeps_the_wav(self):
        encode = sa._encode
        for at in (0, 65536, 149999):
            def flipped(sound, part, cancelled):
                encode(sound, part, cancelled)
                samples, rate = sf.read(part, dtype='int16')
                samples[at, 1] ^= 1
                sf.write(part, samples, rate, format='FLAC')
            with self.subTest(at=at), mock.patch.object(sa, '_encode', flipped):
                self.refused('differs')
                self.assert_only_the_wav()

    def test_flac_of_another_length_keeps_the_wav(self):
        encode = sa._encode
        for frames in (149999, 150001):
            def other(sound, part, cancelled):
                encode(sound, part, cancelled)
                sf.write(part, np.resize(self.sound, (frames, 2)), 48000, format='FLAC')
            with self.subTest(frames=frames), mock.patch.object(sa, '_encode', other):
                self.refused('differs')
                self.assert_only_the_wav()

    def test_cancelled_at_any_moment_keeps_the_wav(self):
        asked = []

        def never():
            asked.append(True)
            return False
        path = self.recorded(self.sound, path=os.path.join(self.dir, 'count', 'audio.wav'))
        sa.to_flac(path, cancelled=never)
        os.remove(os.path.join(self.dir, 'count', 'audio.flac'))
        os.rmdir(os.path.join(self.dir, 'count'))
        self.assertGreater(len(asked), 5)               # while it encodes and while it compares
        for moment in range(len(asked)):
            with self.subTest(moment=moment):
                left = [moment]

                def cancelled():
                    left[0] -= 1
                    return left[0] < 0
                self.refused('cancelled', cancelled=cancelled)
                self.assert_only_the_wav()

    def test_no_room_for_the_flac_keeps_the_wav(self):
        with mock.patch.object(sa.shutil, 'disk_usage', return_value=Usage(0, 0, 1000)):
            self.refused('disk_full')
        self.assert_only_the_wav()

    def test_a_wav_that_cannot_be_removed_stays_the_only_file(self):
        """On Windows while a player has it open. The transcript still names the WAV then."""
        remove = os.remove

        def refuse(path):
            if path == self.path:
                raise PermissionError(errno.EACCES, 'in use', path)
            remove(path)
        with mock.patch.object(sa.os, 'remove', refuse):
            self.refused('in_use')          # its own kind: it is tried again (#574)
        self.assert_only_the_wav()

    def test_a_rename_that_fails_keeps_the_wav(self):
        with mock.patch.object(sa.os, 'replace', side_effect=PermissionError(errno.EACCES, 'in use')):
            self.refused('io')
        self.assert_only_the_wav()

    def test_a_part_file_from_a_crash_is_removed_and_redone(self):
        with open(self.part, 'wb') as f:
            f.write(b'fLaC half of it')
        self.assertEqual(sa.clean_parts(self.dir), ['audio.flac.part'])
        self.assert_only_the_wav()
        with open(self.part, 'wb') as f:                # and when nobody cleaned up before
            f.write(b'fLaC half of it' * 100000)
        sa.to_flac(self.path)
        self.assertEqual(os.listdir(self.dir), ['audio.flac'])
        self.assert_sound(self.sound, self.flac)

    def test_clean_parts_of_a_missing_folder(self):
        self.assertEqual(sa.clean_parts(os.path.join(self.dir, 'none')), [])

    def test_a_recording_without_a_frame(self):
        path = self.recorded(self.sound[:0], path=os.path.join(self.dir, 'empty.wav'))
        self.assertEqual(ac.info(path).frames, 0)
        with self.assertRaises(sa.SessionAudioError):
            sa.to_flac(path)
        self.assertTrue(os.path.exists(path))

    def test_bytes_needed(self):
        """The table of the design: 4 h of 48 kHz stereo are 2.8 GB, and about 4.1 GB with the FLAC."""
        self.assertAlmostEqual(sa.bytes_needed(48000, 2, 4 * 3600) / 1e9, 4.1, delta=0.05)
        self.assertGreater(sa.bytes_needed(16000, 1, 1), 32000)
        self.assertIsInstance(sa.bytes_needed(44100, 1, 0.3), int)


if __name__ == '__main__':
    unittest.main()
