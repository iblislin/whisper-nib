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
"""
import json
import os
import stat
import sys
import threading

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


from PySide6.QtCore import Qt  # noqa: E402

_DIRECT = Qt.ConnectionType.DirectConnection
