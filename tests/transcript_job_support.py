# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Shared fakes of tests/test_transcript_job.py and tests/test_transcript_queue.py (#14, Task 8).

* `tone_pcm(...)`: 16 kHz mono int16 audio made of tone bursts between silences, so the energy
  segmenter finds exactly the sentences the test put there.
* `FakeFfmpegDir`: launchers for tests/fake_ffmpeg.py that "decode" such a PCM file; a source
  whose path contains `CORRUPT` (upper case: temp names are lower case) fails the way FFmpeg does on a corrupt file.
* `FakeTranscribe`: a `transcribe(audio, model, context=None)` that answers one TimedText per
  call and records what it was given.
* `Recorder`: collects every JobEvents signal as (name, args).

For tests/test_live_job.py (#218): `LiveRecorder` and `LiveWorld`, a recording that grows in the
time of a fake clock, with fakes of the reader and of the segmenter.
"""
import json
import os
import stat
import sys
import threading
import weakref

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE = os.path.join(REPO, 'tests', 'fake_ffmpeg.py')
SAMPLE_RATE = 16000


def tone_pcm(bursts=(2.0, 2.0, 2.0), gap_s=1.0, lead_s=0.5, amplitude=8000):
    """Bytes of int16 audio: `lead_s` of silence, then each burst (seconds of a 440 Hz tone)
    followed by `gap_s` of silence."""
    parts = [np.zeros(int(lead_s * SAMPLE_RATE), dtype=np.int16)]
    for length in bursts:
        t = np.arange(int(length * SAMPLE_RATE)) / SAMPLE_RATE
        parts.append((amplitude * np.sin(2 * np.pi * 440 * t)).astype(np.int16))
        parts.append(np.zeros(int(gap_s * SAMPLE_RATE), dtype=np.int16))
    return np.concatenate(parts).tobytes()


def probe_text(seconds):
    return (f"Input #0, mov,mp4, from 'x':\n  Duration: 00:00:{seconds:05.2f}, start: 0.0\n"
            '  Stream #0:0: Audio: aac (LC), 44100 Hz, mono\n')


class FakeFfmpegDir:
    """Launchers in `folder` that behave as FFmpeg for tests/fake_ffmpeg.py."""

    def __init__(self, folder):
        self.folder = folder
        self._n = 0

    def make(self, pcm=None, duration_s=10.0, **control):
        """The launcher path. With `pcm` (bytes) it decodes to exactly those bytes."""
        self._n += 1
        control.setdefault('stderr', probe_text(duration_s))
        if pcm is not None:
            source = os.path.join(self.folder, f'audio{self._n}.pcm')
            with open(source, 'wb') as f:
                f.write(pcm)
            control['write_from'] = source
        ctl = os.path.join(self.folder, f'control{self._n}.json')
        with open(ctl, 'w', encoding='utf-8') as f:
            json.dump(control, f)
        # The probe (no `-map`) only prints the stream lines: a hung or failing decode must not
        # hang or fail it too.
        probe_ctl = os.path.join(self.folder, f'probe{self._n}.json')
        with open(probe_ctl, 'w', encoding='utf-8') as f:
            json.dump({'stderr': control['stderr']}, f)
        binary = os.path.join(self.folder, f'ffmpeg{self._n}')
        bad_stderr = probe_text(duration_s) + 'Invalid data found when processing input\n'
        with open(binary, 'w', encoding='utf-8') as f:
            f.write(f'#!{sys.executable}\nimport runpy, sys\n'
                    f'if any("CORRUPT" in a for a in sys.argv[1:]):\n'
                    f'    sys.stderr.write({bad_stderr!r})\n    sys.exit(1)\n'
                    f'control = {ctl!r} if "-map" in sys.argv else {probe_ctl!r}\n'
                    f'sys.argv[1:1] = ["--fake-control", control]\n'
                    f'runpy.run_path({FAKE!r}, run_name="__main__")\n')
        os.chmod(binary, os.stat(binary).st_mode | stat.S_IXUSR)
        return binary


class FakeTranscribe:
    """transcribe(audio, model, context=None) -> [TimedText(...)]; one answer per call.

    `answer(index, audio)` returns the pieces (default: one 0.2-1.8 s piece whose text is the
    call index). `calls` holds (audio length, model, context) per call."""

    def __init__(self, answer=None):
        from whisperwriter.transcription import TimedText
        self._timed = TimedText
        self.answer = answer
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, audio, model, context=None):
        with self.lock:
            index = len(self.calls)
            self.calls.append((len(audio), model, context))
        if self.answer is not None:
            return self.answer(index, audio)
        return [self._timed(0.2, 1.8, f'句{index}')]


class Recorder:
    """Connects to every JobEvents signal and keeps (name, args) in order. The connections are
    direct, so a job run on the calling thread is recorded as it emits."""

    NAMES = ('phase', 'progress', 'waiting', 'engineChanged', 'cues', 'finished')

    def __init__(self, events):
        self.events = []
        self.lock = threading.Lock()
        for name in self.NAMES:
            getattr(events, name).connect(self._slot(name), type=_DIRECT)

    def _slot(self, name):
        def slot(*args):
            with self.lock:
                self.events.append((name, args))
        return slot

    def of(self, name):
        with self.lock:
            return [args for n, args in self.events if n == name]

    def cues(self):
        return [cue for (batch, _processed) in self.of('cues') for cue in batch]


class LiveRecorder(Recorder):
    """The same for live_job.LiveEvents (#218)."""

    NAMES = ('waiting', 'engineChanged', 'sentence', 'reviewed', 'lag', 'finished')

    def cues(self):
        return [cue for (batch, _processed, _span) in self.of('sentence') for cue in batch]

    def lags(self):
        return [value for (value,) in self.of('lag')]


def live_sound(start, end):
    """The sound of a LiveWorld from sample `start` to `end`: each sample says where it is."""
    return (np.arange(start, end, dtype=np.int64) % 30011).astype(np.int16)


class GrowingFakeReader:
    """session_audio.GrowingReader over live_sound(): `available()` samples are in the file.
    The last TAIL samples come only from finish(), as those of the resampler do."""

    TAIL = 100

    def __init__(self, available, ended):
        self._available, self._ended = available, ended
        self.position = 0
        self.finished = 0
        self.closed = False

    def read(self, max_samples):
        assert not self.closed and not self.finished
        end = min(self.position + max_samples, self._available() - self.TAIL)
        out = live_sound(self.position, max(end, self.position))
        self.position += len(out)
        return out

    def finish(self):
        assert self._ended() and not self.closed
        assert self.position == max(0, self._available() - self.TAIL), 'sound was not read'
        self.finished += 1
        out = live_sound(self.position, self._available())
        self.position += len(out)
        return out

    def close(self):
        self.closed = True


class ScriptedSegmenter:
    """live_segmenter.LiveSegmenter that knows the sentences beforehand, in seconds. Each comes
    out when half a second of pause followed it. It checks that it hears the sound in order."""

    PAUSE = SAMPLE_RATE // 2

    def __init__(self, sentences, start_at=0):
        from whisperwriter.transcripts.segmenter import Span
        self._left = [Span(round(a * SAMPLE_RATE), round(b * SAMPLE_RATE)) for a, b in sentences]
        self._left = [span for span in self._left if span.end > start_at]
        self.position = 0

    @property
    def settled(self):
        return min([self.position] + [span.start for span in self._left])

    def push(self, samples):
        assert np.array_equal(samples, live_sound(self.position, self.position + len(samples)))
        self.position += len(samples)
        return self._take(self.position - self.PAUSE)

    def finish(self):
        return self._take(self.position)

    def _take(self, limit):
        out = [span for span in self._left if span.end <= limit]
        self._left = self._left[len(out):]
        return out


class LiveWorld:
    """A recording of `total_s` seconds in the time of a fake clock, on the calling thread: time
    passes only while the job sleeps (`wait`) or the engine works (`engine_s`)."""

    MAX_WAITS = 200000      # a job that never ends fails the test instead of hanging it

    def __init__(self, sentences, total_s, *, answer=None, engine_s=lambda audio_s: 0.0,
                 start_at=0, now=0.0):
        self.now = now
        self.total_s = total_s
        self.sentences = list(sentences)
        self.engine_s = engine_s
        self.waits = 0
        self.fake = FakeTranscribe(answer)
        self.reader = GrowingFakeReader(self.available, self.ended)
        self.segmenter = ScriptedSegmenter(sentences, start_at)
        self.requests = []          # (start_s, end_s) of each request, from the sound itself
        self.sent_at = []           # the clock when each request started
        self._spans = {}
        self.last = lambda: None    # a weak reference to the sound that was read last

    def available(self):
        return round(min(self.now, self.total_s) * SAMPLE_RATE)

    def ended(self):
        return self.now >= self.total_s

    def clock(self):
        return self.now

    def wait(self, seconds, cancelled):
        self.waits += 1
        assert self.waits < self.MAX_WAITS, 'the job never ends'
        self.now += seconds

    def read_span(self, start, end):
        assert end <= self.reader.position, 'sound that the reader has not returned yet'
        assert self.last() is None, 'the job still holds the sound of another request'
        sound = live_sound(start, end)
        self._spans[id(sound)] = (start / SAMPLE_RATE, end / SAMPLE_RATE)
        self.last = weakref.ref(sound)
        return sound

    def transcribe(self, audio, model, context=None):
        assert audio is self.last(), 'not the sound that was read last'
        self.requests.append(self._spans[id(audio)])
        self.sent_at.append(self.now)
        self.now += self.engine_s(len(audio) / SAMPLE_RATE)
        return self.fake(audio, model, context)

    def arguments(self):
        return dict(recording_ended=self.ended, segmenter=self.segmenter, clock=self.clock,
                    wait=self.wait, read_span=self.read_span, transcribe=self.transcribe)


class FakeKeeper:
    """recording_files.FlacKeeper for the queue and the session: it notes what it was asked, and
    what the transcript was like at that moment."""

    def __init__(self, transcript_store):
        self._store = transcript_store
        self.kept = []              # (transcript id, its status then)
        self.released = []

    def keep(self, tid):
        self.kept.append((tid, self._store.load(tid).status))

    def release(self, tid):
        self.released.append(tid)


from PySide6.QtCore import Qt  # noqa: E402

_DIRECT = Qt.ConnectionType.DirectConnection
