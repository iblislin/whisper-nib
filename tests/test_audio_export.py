# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.audio_export and media.cut_clip: the audio of each transcript segment as a file of
its own (#123).

* Names: zero-padded number, the `HH-MM-SS.mmm` stamp, the nested folder's `(2)`, `(3)`.
* `segments.csv`: columns, UTF-8 with a BOM, the text of a cue that has a comma, a quote, a line
  break or Chinese in it.
* FFmpeg command line, per format: the source's sample rate and channels are never named.
* FakeFfmpeg*: tests/fake_ffmpeg.py as the ffmpeg binary, for the run of the whole export:
  one file or a folder, cancel and failure leave nothing behind, a file the user agreed to replace
  stays until the new one is whole.
* RealFfmpeg: a real ffmpeg cuts the fixtures of tests/fixtures/transcripts, and the WAV and FLAC
  that come out are read back (`wave`, the FLAC STREAMINFO block): the rate and channels of each
  source survive. NEVER skipped, like tests/test_transcript_media.py: a machine without ffmpeg
  fails with the install hint.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_audio_export -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import stat
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whispernib.transcripts import audio_export as ae  # noqa: E402
from whispernib.transcripts import media, session_audio  # noqa: E402

FAKE = os.path.join(REPO, 'tests', 'fake_ffmpeg.py')
FIXTURES = os.path.join(REPO, 'tests', 'fixtures', 'transcripts')

CLIPS = [ae.Clip(1, 3.0, 5.5, '第一句'),
         ae.Clip(12, 3701.2, 3703.0, 'Second, with a comma and "quotes"'),
         ae.Clip(13, 3725.0, 3727.5, 'two\nlines')]


def pid_gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def flac_info(path):
    """(sample rate, channels, bits per sample, samples) from the STREAMINFO block of a FLAC file."""
    with open(path, 'rb') as f:
        head = f.read(34)
    if head[:4] != b'fLaC':
        raise AssertionError(f'{path} is not a FLAC file: {head[:4]!r}')
    packed = int.from_bytes(head[18:26], 'big')
    return packed >> 44, ((packed >> 41) & 7) + 1, ((packed >> 36) & 31) + 1, packed & (2 ** 36 - 1)


def wav_info(path):
    with wave.open(path, 'rb') as w:
        return w.getframerate(), w.getnchannels(), w.getsampwidth() * 8, w.getnframes()


class Names(unittest.TestCase):
    def test_a_stamp_is_hours_minutes_seconds_and_milliseconds_with_dashes(self):
        self.assertEqual(ae.file_stamp(221.2), '00-03-41.200')
        self.assertEqual(ae.file_stamp(3725.5), '01-02-05.500')
        self.assertEqual(ae.file_stamp(0), '00-00-00.000')
        self.assertEqual(ae.file_stamp(36000.001), '10-00-00.001')
        self.assertEqual(ae.csv_stamp(3725.5), '01:02:05.500')

    def test_a_stamp_rounds_to_the_millisecond_and_carries(self):
        self.assertEqual(ae.file_stamp(59.9996), '00-01-00.000')
        self.assertEqual(ae.file_stamp(-1), '00-00-00.000', 'a negative time is the start')

    def test_the_single_file_name_is_stem_number_and_start(self):
        clip = ae.Clip(12, 221.2, 224.0, 'x')
        self.assertEqual(ae.single_name('meeting', clip, 'wav'), 'meeting_0012_00-03-41.200.wav')
        self.assertEqual(ae.single_name('會議 錄影', clip, 'flac'), '會議 錄影_0012_00-03-41.200.flac')

    def test_a_clip_in_the_folder_is_number_and_start(self):
        self.assertEqual(ae.folder_clip_name(ae.Clip(1, 0.0, 2.0, ''), 'wav'), '0001_00-00-00.000.wav')
        self.assertEqual(ae.folder_clip_name(ae.Clip(1234, 5.0, 6.0, ''), 'flac'),
                         '1234_00-00-05.000.flac')

    def test_the_number_widens_past_four_digits_instead_of_wrapping(self):
        self.assertEqual(ae.number_text(12345), '12345')
        self.assertEqual(ae.number_text(7), '0007')
        self.assertEqual(ae.number_text(7, 12345), '00007', 'as wide as the last line')

    def test_a_clip_has_at_least_a_tenth_of_a_second(self):
        self.assertEqual(ae.Clip(1, 5.0, 5.0, '').duration, ae.MIN_CLIP_S)
        self.assertEqual(ae.Clip(1, 5.0, 4.0, '').duration, ae.MIN_CLIP_S)
        self.assertEqual(ae.Clip(1, 5.0, 7.5, '').duration, 2.5)


class NestedFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def test_the_first_export_takes_the_plain_name(self):
        path = ae.unique_folder(self.tmp, 'meeting audio segments')
        self.assertEqual(path, os.path.join(self.tmp, 'meeting audio segments'))
        self.assertTrue(os.path.isdir(path))

    def test_a_name_that_exists_gets_2_then_3_and_the_old_ones_are_untouched(self):
        first = ae.unique_folder(self.tmp, '會議 音訊片段')
        with open(os.path.join(first, 'keep.wav'), 'wb') as f:
            f.write(b'old')
        second = ae.unique_folder(self.tmp, '會議 音訊片段')
        third = ae.unique_folder(self.tmp, '會議 音訊片段')
        self.assertEqual([os.path.basename(p) for p in (first, second, third)],
                         ['會議 音訊片段', '會議 音訊片段 (2)', '會議 音訊片段 (3)'])
        self.assertEqual(os.listdir(first), ['keep.wav'], 'never entered, never overwritten')
        self.assertEqual(os.listdir(second), [])

    def test_a_file_with_that_name_is_not_replaced_either(self):
        with open(os.path.join(self.tmp, 'x'), 'wb') as f:
            f.write(b'a file')
        path = ae.unique_folder(self.tmp, 'x')
        self.assertEqual(os.path.basename(path), 'x (2)')
        with open(os.path.join(self.tmp, 'x'), 'rb') as f:
            self.assertEqual(f.read(), b'a file')

    def test_a_gap_in_the_numbers_is_taken_by_the_first_free_one(self):
        for name in ('f', 'f (2)', 'f (4)'):
            os.mkdir(os.path.join(self.tmp, name))
        self.assertEqual(os.path.basename(ae.unique_folder(self.tmp, 'f')), 'f (3)')


class SegmentsCsv(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, ae.CSV_NAME)

    def test_utf8_with_a_bom_so_excel_reads_the_chinese(self):
        ae.write_segments_csv(self.path, [('0001_00-00-03.000.wav', CLIPS[0])])
        with open(self.path, 'rb') as f:
            data = f.read()
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'), data[:8])
        self.assertIn('第一句'.encode('utf-8'), data)

    def test_the_columns_are_file_start_end_text(self):
        import csv
        rows = [(ae.folder_clip_name(c, 'wav'), c) for c in CLIPS]
        ae.write_segments_csv(self.path, rows)
        with open(self.path, encoding='utf-8-sig', newline='') as f:
            read = list(csv.reader(f))
        self.assertEqual(read[0], ['file', 'start', 'end', 'text'])
        self.assertEqual(read[1], ['0001_00-00-03.000.wav', '00:00:03.000', '00:00:05.500', '第一句'])
        self.assertEqual(read[2], ['0012_01-01-41.200.wav', '01:01:41.200', '01:01:43.000',
                                   'Second, with a comma and "quotes"'])
        self.assertEqual(read[3][3], 'two\nlines', 'a line break stays inside its cell')
        self.assertEqual(len(read), 4)


class CommandLine(unittest.TestCase):
    def command(self, fmt):
        return media.clip_command('ffmpeg', 'in.mp4', 83.5, 2.25, 'out.' + fmt, fmt)

    def test_wav_is_16_bit_pcm_and_flac_is_flac_and_each_names_its_muxer(self):
        wav, flac = self.command('wav'), self.command('flac')
        self.assertEqual(wav[wav.index('-c:a') + 1], 'pcm_s16le')
        self.assertEqual(wav[wav.index('-f') + 1], 'wav')
        self.assertEqual(flac[flac.index('-c:a') + 1], 'flac')
        self.assertEqual(flac[flac.index('-f') + 1], 'flac')
        for cmd in (wav, flac):
            self.assertEqual(cmd[cmd.index('-sample_fmt') + 1], 's16')

    def test_neither_format_names_a_sample_rate_or_a_channel_count(self):
        for fmt in ('wav', 'flac'):
            cmd = self.command(fmt)
            for option in ('-ar', '-ac', '-af', '-filter:a', '-ab', '-b:a'):
                with self.subTest(fmt=fmt, option=option):
                    self.assertNotIn(option, cmd, 'the source rate and channels are kept')

    def test_it_seeks_before_the_input_cuts_by_length_and_drops_the_video(self):
        cmd = self.command('wav')
        self.assertLess(cmd.index('-ss'), cmd.index('-i'))
        self.assertGreater(cmd.index('-t'), cmd.index('-i'))
        self.assertEqual(cmd[cmd.index('-ss') + 1], '83.500')
        self.assertEqual(cmd[cmd.index('-t') + 1], '2.250')
        self.assertIn('-vn', cmd)
        self.assertEqual(cmd[cmd.index('-map') + 1], '0:a:0')
        self.assertEqual(cmd[-1], 'out.wav')
        self.assertNotIn('copy', cmd, 'a stream copy would start on a frame boundary, not a sample')

    def test_only_a_supported_format_is_cut(self):
        with self.assertRaises(KeyError):
            media.clip_command('ffmpeg', 'in.mp4', 0, 1, 'out.mp3', 'mp3')


class FakeFfmpegCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.dest = os.path.join(self.tmp, 'dest')
        os.mkdir(self.dest)
        self.record = os.path.join(self.tmp, 'record.jsonl')
        self.pid_file = os.path.join(self.tmp, 'fake.pid')

    def fake(self, **control):
        control.setdefault('record', self.record)
        control.setdefault('pid_file', self.pid_file)
        ctl = os.path.join(self.tmp, 'control.json')
        with open(ctl, 'w', encoding='utf-8') as f:
            json.dump(control, f)
        binary = os.path.join(self.tmp, 'ffmpeg')
        with open(binary, 'w', encoding='utf-8') as f:
            f.write(f'#!{sys.executable}\nimport runpy, sys\n'
                    f'sys.argv[1:1] = ["--fake-control", {ctl!r}]\n'
                    f'runpy.run_path({FAKE!r}, run_name="__main__")\n')
        os.chmod(binary, os.stat(binary).st_mode | stat.S_IXUSR)
        return binary

    def ffmpeg_runs(self):
        """Whether the fake has started and said its pid: the moment to cancel, however slow the machine is."""
        try:
            with open(self.pid_file) as f:
                return bool(f.read())
        except FileNotFoundError:
            return False

    def argvs(self):
        with open(self.record, encoding='utf-8') as f:
            return [json.loads(line)['argv'] for line in f]


class FakeFfmpegSingle(FakeFfmpegCase):
    def test_one_clip_is_written_at_the_chosen_path_and_the_part_file_is_gone(self):
        target = os.path.join(self.dest, 'meeting_0001_00-00-03.000.wav')
        files = ae.export_single(CLIPS[0], 'in.mp4', self.fake(write_bytes=300), 'wav', target)
        self.assertEqual(files, [target])
        self.assertEqual(os.listdir(self.dest), [os.path.basename(target)])
        self.assertEqual(os.path.getsize(target), 300)
        argv = self.argvs()[0]
        self.assertEqual(argv[argv.index('-ss') + 1], '3.000')
        self.assertEqual(argv[argv.index('-t') + 1], '2.500')
        self.assertTrue(argv[-1].endswith(ae.PART_SUFFIX), 'FFmpeg writes the .part name first')

    def test_a_failed_cut_keeps_the_file_the_user_agreed_to_replace(self):
        target = os.path.join(self.dest, 'x.wav')
        with open(target, 'wb') as f:
            f.write(b'the old clip')
        ffmpeg = self.fake(write_bytes=50, exit=1, stderr='Error while decoding stream #0:0\n')
        with self.assertRaises(media.MediaError) as caught:
            ae.export_single(CLIPS[0], 'in.mp4', ffmpeg, 'wav', target)
        self.assertEqual(caught.exception.kind, 'decode_failed')
        with open(target, 'rb') as f:
            self.assertEqual(f.read(), b'the old clip')
        self.assertEqual(os.listdir(self.dest), ['x.wav'], 'no .part left')

    def test_a_file_of_the_user_with_the_name_of_the_part_file_stays(self):          # #359
        target = os.path.join(self.dest, 'x.wav')
        theirs = {target + '.part': b'a download', os.path.join(self.dest, 'x.wav (2).part'): b'another'}
        for path, content in theirs.items():
            with open(path, 'wb') as f:
                f.write(content)
        for name, fake, whole in (
                ('whole', lambda: self.fake(write_bytes=300), True),
                ('does not start', lambda: os.path.join(self.tmp, 'no such ffmpeg'), False),
                ('fails', lambda: self.fake(write_bytes=50, exit=1, stderr='Error\n'), False)):
            with self.subTest(name):
                ffmpeg = fake()
                if whole:
                    ae.export_single(CLIPS[0], 'in.mp4', ffmpeg, 'wav', target)
                    self.assertEqual(os.path.getsize(target), 300)
                    os.remove(target)
                else:
                    with self.assertRaises((media.MediaError, OSError)):
                        ae.export_single(CLIPS[0], 'in.mp4', ffmpeg, 'wav', target)
                for path, content in theirs.items():
                    with open(path, 'rb') as f:
                        self.assertEqual(f.read(), content)
                self.assertEqual(len(os.listdir(self.dest)), 2, 'and nothing of ours')

    def test_a_cancelled_cut_leaves_nothing_and_stops_ffmpeg(self):
        target = os.path.join(self.dest, 'x.wav')
        ffmpeg = self.fake(write_bytes=50, hang=True)
        with self.assertRaises(media.MediaError) as caught:
            ae.export_single(CLIPS[0], 'in.mp4', ffmpeg, 'wav', target, cancelled=self.ffmpeg_runs)
        self.assertEqual(caught.exception.kind, 'cancelled')
        self.assertEqual(os.listdir(self.dest), [])
        with open(self.pid_file) as f:
            pid = int(f.read())
        deadline = time.monotonic() + 5
        while not pid_gone(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(pid_gone(pid), 'FFmpeg was stopped')


class FakeFfmpegMany(FakeFfmpegCase):
    def export(self, ffmpeg, fmt='wav', **kwargs):
        return ae.export_many(CLIPS, 'in.mp4', ffmpeg, fmt, self.dest, 'meeting audio segments',
                              **kwargs)

    def test_a_new_folder_holds_every_clip_and_the_csv_last(self):
        progress = []
        files = self.export(self.fake(write_bytes=100), on_progress=lambda *a: progress.append(a))
        folder = os.path.join(self.dest, 'meeting audio segments')
        self.assertEqual([os.path.basename(f) for f in files],
                         ['0001_00-00-03.000.wav', '0012_01-01-41.200.wav',
                          '0013_01-02-05.000.wav', 'segments.csv'])
        self.assertEqual(sorted(os.listdir(folder)), sorted(os.path.basename(f) for f in files))
        self.assertEqual(os.listdir(self.dest), ['meeting audio segments'])
        self.assertEqual(progress, [(0, 3), (1, 3), (2, 3), (3, 3)])
        self.assertEqual([a[a.index('-ss') + 1] for a in self.argvs()],
                         ['3.000', '3701.200', '3725.000'])

    def test_a_second_export_of_the_same_transcript_makes_a_second_folder(self):
        ffmpeg = self.fake(write_bytes=10)
        first = self.export(ffmpeg)
        second = self.export(ffmpeg)
        self.assertEqual(os.path.dirname(first[0]), os.path.join(self.dest, 'meeting audio segments'))
        self.assertEqual(os.path.dirname(second[0]),
                         os.path.join(self.dest, 'meeting audio segments (2)'))
        self.assertEqual(len(os.listdir(os.path.dirname(first[0]))), 4, 'the first is untouched')

    def test_flac_clips_take_the_flac_extension_and_encoder(self):
        files = self.export(self.fake(write_bytes=10), fmt='flac')
        self.assertTrue(all(f.endswith('.flac') for f in files[:-1]))
        self.assertTrue(all(a[a.index('-c:a') + 1] == 'flac' for a in self.argvs()))

    def test_the_numbers_are_the_places_in_the_transcript_not_in_the_range(self):
        files = ae.export_many([ae.Clip(7, 1.0, 2.0, 'a'), ae.Clip(9, 3.0, 4.0, 'b')], 'in.mp4',
                               self.fake(write_bytes=10), 'wav', self.dest, 'f')
        self.assertEqual([os.path.basename(f) for f in files[:2]],
                         ['0007_00-00-01.000.wav', '0009_00-00-03.000.wav'])

    def test_cancel_between_clips_removes_the_folder_and_everything_in_it(self):
        flag = threading.Event()
        seen = []

        def on_progress(done, total):
            seen.append(done)
            if done == 2:
                flag.set()
        with self.assertRaises(media.MediaError) as caught:
            self.export(self.fake(write_bytes=10), on_progress=on_progress, cancelled=flag.is_set)
        self.assertEqual(caught.exception.kind, 'cancelled')
        self.assertEqual(seen[:3], [0, 1, 2])
        self.assertEqual(os.listdir(self.dest), [], 'two clips were written, then all were taken back')

    def test_cancel_while_ffmpeg_runs_removes_the_folder(self):
        with self.assertRaises(media.MediaError) as caught:
            self.export(self.fake(write_bytes=10, hang=True), cancelled=self.ffmpeg_runs)
        self.assertEqual(caught.exception.kind, 'cancelled')
        self.assertEqual(os.listdir(self.dest), [])

    def test_a_failing_clip_removes_the_folder_and_says_why(self):
        ffmpeg = self.fake(write_bytes=10, exit=1, stderr='Invalid data found when processing input\n')
        with self.assertRaises(media.MediaError) as caught:
            self.export(ffmpeg)
        self.assertEqual(caught.exception.kind, 'decode_failed')
        self.assertIn('Invalid data', caught.exception.detail)
        self.assertEqual(os.listdir(self.dest), [])

    def test_a_folder_that_cannot_be_made_raises_and_leaves_nothing(self):
        gone = os.path.join(self.dest, 'no-such-parent')
        with self.assertRaises(OSError):
            ae.export_many(CLIPS, 'in.mp4', self.fake(write_bytes=1), 'wav', gone, 'f')
        self.assertEqual(os.listdir(self.dest), [])

    def test_a_file_the_user_put_in_the_folder_meanwhile_keeps_it_from_being_removed(self):
        flag = threading.Event()

        def on_progress(done, total):
            if done == 1:
                with open(os.path.join(self.dest, 'meeting audio segments', 'mine.txt'), 'w') as f:
                    f.write('x')
                flag.set()
        with self.assertRaises(media.MediaError):
            self.export(self.fake(write_bytes=10), on_progress=on_progress, cancelled=flag.is_set)
        self.assertEqual(os.listdir(os.path.join(self.dest, 'meeting audio segments')), ['mine.txt'],
                         'only what this run wrote is taken back; rmdir refuses a folder with a file')

    def test_a_missing_ffmpeg_is_no_ffmpeg(self):
        with self.assertRaises(media.MediaError) as caught:
            self.export(None)
        self.assertEqual(caught.exception.kind, 'no_ffmpeg')
        self.assertEqual(os.listdir(self.dest), [])


class RealFfmpeg(unittest.TestCase):
    """A real ffmpeg cuts every kind of fixture; the file that comes out keeps the source's rate
    and channels. Never skipped (see the module docstring)."""

    # fixture -> (sample rate, channels) as `ffprobe` reads them
    SOURCES = {'tones.mp4': (44100, 2), 'tones.m4a': (44100, 2), 'tones.mp3': (44100, 2),
               'tones.ogg': (44100, 2), 'tones.mkv': (48000, 2), 'tones.wav': (8000, 1),
               'tones.flac': (44100, 1)}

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

    def test_wav_and_flac_keep_the_rate_and_channels_of_every_source(self):
        clip = ae.Clip(2, 1.0, 3.5, 'x')
        for name, (rate, channels) in self.SOURCES.items():
            for fmt, info in (('wav', wav_info), ('flac', flac_info)):
                with self.subTest(source=name, fmt=fmt):
                    out = os.path.join(self.dir, f'{name}.{fmt}')
                    ae.export_single(clip, os.path.join(FIXTURES, name), self.ffmpeg, fmt, out)
                    got_rate, got_channels, bits, frames = info(out)
                    self.assertEqual((got_rate, got_channels, bits), (rate, channels, 16))
                    self.assertAlmostEqual(frames / rate, 2.5, delta=0.05)

    def test_a_clip_of_a_video_is_audio_only(self):
        out = os.path.join(self.dir, 'v.wav')
        ae.export_single(ae.Clip(1, 0.5, 2.0, ''), os.path.join(FIXTURES, 'tones.mp4'), self.ffmpeg,
                         'wav', out)
        self.assertEqual(wav_info(out)[:2], (44100, 2))
        with open(out, 'rb') as f:
            self.assertEqual(f.read(4), b'RIFF')

    def test_an_export_of_several_lines_reads_back_whole(self):
        clips = [ae.Clip(i + 1, 0.5 + i, 1.5 + i, f'行{i}') for i in range(4)]
        files = ae.export_many(clips, os.path.join(FIXTURES, 'tones.mp4'), self.ffmpeg, 'flac',
                               self.dir, 'tones audio segments')
        self.assertEqual(len(files), 5)
        for path in files[:-1]:
            rate, channels, bits, frames = flac_info(path)
            self.assertEqual((rate, channels, bits), (44100, 2, 16))
            self.assertAlmostEqual(frames / rate, 1.0, delta=0.05)

    def test_a_start_inside_a_silence_and_one_past_the_end_do_not_fail(self):
        out = os.path.join(self.dir, 'late.wav')
        ae.export_single(ae.Clip(1, 5.9, 8.0, ''), os.path.join(FIXTURES, 'tones.wav'),
                         self.ffmpeg, 'wav', out)
        self.assertEqual(wav_info(out)[:2], (8000, 1))
        self.assertAlmostEqual(wav_info(out)[3] / 8000, 0.1, delta=0.05, msg='only what exists')


class TheSoundBecomesAFlac(unittest.TestCase):
    """#571: `session_audio.to_flac` replaces the WAV of a recording while an export of it runs, with the
    real FFmpeg. The change is made at the named moment, by the exporter's own calls, never by time."""

    CLIPS = [ae.Clip(i + 1, 0.0371 + 0.45 * i, 0.4139 + 0.45 * i, f'line {i}') for i in range(4)]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.ffmpeg = media.ffmpeg_path()
        self.wav = os.path.join(self.dir, 'audio.wav')
        self.flac = os.path.join(self.dir, 'audio.flac')
        sound = np.random.default_rng(1).integers(-9000, 9000, (48000 * 2, 2)).astype('<i2')
        with wave.open(self.wav, 'wb') as f:
            f.setparams((2, 2, 48000, 0, 'NONE', ''))
            f.writeframes(sound.tobytes())
        self.want = self.read(self.many())      # with the WAV there from the start to the end
        self.cuts = []                          # the source of every FFmpeg run from here on
        self.before_run = lambda run: None      # called with the number of the run, before FFmpeg starts
        real = media.cut_clip

        def cut_clip(path, *args):
            self.cuts.append(os.path.basename(path))
            self.before_run(len(self.cuts))     # the exporter has the name already
            return real(path, *args)

        patcher = mock.patch.object(media, 'cut_clip', cut_clip)
        patcher.start()
        self.addCleanup(patcher.stop)

    def find(self):
        return next((path for path in (self.wav, self.flac) if os.path.isfile(path)), None)

    def many(self, **kwargs):
        return ae.export_many(self.CLIPS, self.wav, self.ffmpeg, 'wav', self.dir, 'clips', find=self.find,
                              **kwargs)

    @staticmethod
    def read(paths):
        found = []
        for path in paths:
            with open(path, 'rb') as f:
                found.append((os.path.basename(path), f.read()))
        return found

    def convert(self):
        session_audio.to_flac(self.wav)
        self.assertFalse(os.path.exists(self.wav))

    def test_between_two_clips(self):
        self.assertEqual(self.read(self.many(
            on_progress=lambda done, _total: self.convert() if done == 2 else None)), self.want)
        self.assertEqual(self.cuts, ['audio.wav'] * 2 + ['audio.flac'] * 2)

    def test_after_the_name_was_taken_and_before_ffmpeg_opens_it(self):
        self.before_run = lambda run: self.convert() if run == 3 else None
        steps = []
        files = self.many(on_progress=lambda done, _total: steps.append(done))
        self.assertEqual(self.read(files), self.want)
        self.assertEqual(self.cuts, ['audio.wav'] * 3 + ['audio.flac'] * 2, 'the third one was read twice')
        self.assertEqual(steps, [0, 1, 2, 3, 4])
        self.assertEqual(sorted(os.listdir(os.path.dirname(files[0]))), sorted(name for name, _ in self.want))

    def test_one_line(self):
        self.before_run = lambda run: self.convert() if run == 1 else None
        target = os.path.join(self.dir, 'one.wav')
        ae.export_single(self.CLIPS[1], self.wav, self.ffmpeg, 'wav', target, find=self.find)
        self.assertEqual(self.read([target])[0][1], self.want[1][1])
        self.assertEqual(self.cuts, ['audio.wav', 'audio.flac'])
        self.assertNotIn('one.wav.part', os.listdir(self.dir))

    def test_a_sound_that_is_gone_fails_at_once(self):
        self.before_run = lambda run: os.remove(self.wav) if run == 2 else None
        with self.assertRaises(media.MediaError) as caught:
            self.many()
        self.assertEqual(caught.exception.kind, 'decode_failed')
        self.assertEqual(self.cuts, ['audio.wav'] * 2, 'no second try')
        self.assertEqual(os.listdir(self.dir), ['clips'], 'only the first export of setUp')

    def test_a_sound_that_cannot_be_read_under_its_new_name_either(self):
        def replace(run):
            if run == 1:
                os.remove(self.wav)
                with open(self.flac, 'wb') as f:
                    f.write(b'no sound')
        self.before_run = replace
        with self.assertRaises(media.MediaError):
            self.many()
        self.assertEqual(self.cuts, ['audio.wav', 'audio.flac'], 'one second try')

    def test_a_cancel_is_no_reason_to_look_again(self):
        stop = threading.Event()

        def replace(_run):
            self.convert()
            stop.set()
        self.before_run = replace
        with self.assertRaises(media.MediaError) as caught:
            self.many(cancelled=stop.is_set)
        self.assertEqual(caught.exception.kind, 'cancelled')
        self.assertEqual(self.cuts, ['audio.wav'])


if __name__ == '__main__':
    unittest.main()
