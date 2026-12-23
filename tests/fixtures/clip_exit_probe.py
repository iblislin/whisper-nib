# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Probe (#268, the clip jobs' side of #183): the program exits while the clip jobs of `TranscriptSource`s
still report. Exit 0 when the process survives its own exit. One run is one exit: run it several times.

    python -I tests/fixtures/clip_exit_probe.py <repo> [how: app|raw] [sources] [jobs]

Every source has its own pool of two threads and a queue of `jobs` requests. The first decodes wait for
the last line of `main`, then the pools report without a pause through PySide's clean-up (a request the
user has left is answered without a decode). The sources are children of a window that Python holds, as
in the app.

`raw` is the control: the relays belong to nobody but Python and the jobs emit `ready` themselves, which
the close of ui/widgets/worker_relay.py cannot see. Some of its runs die, or the probe proves nothing.
Run by tests/test_transcript_source_clip.py.
"""
import os
import sys
import tempfile
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
how = sys.argv[2] if len(sys.argv) > 2 else 'app'
sources = int(sys.argv[3]) if len(sys.argv) > 3 else 8
jobs = int(sys.argv[4]) if len(sys.argv) > 4 else 1000
sys.path.insert(0, os.path.join(repo, 'src'))

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from whisperwriter.transcripts.store import TranscriptCue, TranscriptStore  # noqa: E402
from whisperwriter.ui.transcript_source import TranscriptSource  # noqa: E402


class RawRelay:
    """What a job reports on in the control: `relay`, without the gate of `deliver`."""

    def __init__(self, relay):
        self.relay = relay

    def deliver(self, value):
        self.relay.ready.emit(value)


def main(state):
    app = QApplication([])
    os.environ['APPDATA'] = state       # nothing the store writes may land in a real profile
    store = TranscriptStore(root=os.path.join(state, 'transcripts'))
    media_path = os.path.join(state, 'talk.mp4')
    with open(media_path, 'wb') as f:
        f.write(b'x' * 1000)
    record = store.create(media_path, 10.0, 'model.bin', 'whisper.cpp')
    store.append_cues(record.id, [TranscriptCue(1.0, 2.5, 'cue')], 0.0)

    sys.setswitchinterval(1e-6)         # the threads take turns as often as possible
    window = QWidget()
    gate = threading.Event()

    def loader(*_clip):
        gate.wait(30)
        return b'\0\0' * 100

    made = [TranscriptSource(store, record.id, parent=window, clip_loader=loader) for _ in range(sources)]
    if how == 'raw':
        for source in made:
            source._relay.setParent(None)
            source._relay = RawRelay(source._relay)
    for _ in range(jobs):
        for source in made:
            source.load_audio('0', lambda *answer: None)
    running = sum(not source.wait_for_clips(0) for source in made)
    print(f'exiting {how}: {running} of {sources} pools are busy', flush=True)
    gate.set()
    return app, window, made            # held until the interpreter ends, as main.py holds its own


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='wwclip-exit') as folder:
        held = main(folder)
