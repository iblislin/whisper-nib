#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Pictures of the 「逐字稿」 page with 「錄製視窗的聲音」 in it (#376), in each of its states. It records
nothing.

    ~/venv/whisper-nib-314/bin/python tools/appaudio_sketches.py --out build/appaudio-sketches

writes `<out>/<state>-<size>-<language>.png` and prints each path with its size in logical pixels.
Page and block are the real ones (`TranscriptsView` with its `CaptureBlock`, in an `AppWindow`),
offscreen, with invented files, programs and sentences. Nothing of the machine's configuration or
recordings is read. (The first version of this file drew the block itself, for the maintainer to choose.)

At the end it prints what lies where a button was that has just been clicked, in the picture before, and
how much of the button that is: a second click there must not do anything (ui/block_glide.py ClickGuard).

Sizes: `narrow` is the window's own smallest width in that language, `wide` is `WIDE` (Chinese only).
"""
import argparse
import array
import datetime
import os
import random
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform)

WIDE = (1500, 900)
NARROW_HEIGHT = 860
SCALE = 1.5
SEED = 376

STATES = START, LIST, CHOSEN, FIRST, RECORDING, SILENT, QUEUED, NOTHING = (
    'start', 'list', 'chosen', 'first', 'recording', 'silent', 'queued', 'nothing')
# (name, the seconds that the disk has room for)
ROOMS = {'room-too-little': 100.0, 'room-less': 6700.0}
# (name, why the recording ended (live_session.STOP_*), the transcript's status)
ENDS = {'end-closed': ('target_exited', 'running'), 'end-limit': ('limit', 'running'),
        'end-disk-full': ('disk_full', 'running'), 'end-file-full': ('file_full', 'running'),
        'end-disk-error': ('io', 'running'), 'end-no-capture': ('capture_failed', 'running'),
        'end-other-program': ('violation', 'running'), 'end-waits': ('disk_full', 'interrupted'),
        'end-no-sound': ('target_exited', 'failed')}
GONE, SETTING = 'sound-gone', 'setting'
MORE = (*ROOMS, *ENDS, GONE, SETTING)       # narrow only
LIVE = (RECORDING, SILENT)
NOW = datetime.datetime(2026, 12, 25, 14, 5)
ELAPSED_S, SILENT_S = 751.0, 45.0

# (Chinese, English): the invented names
WORDS = {
    'meeting': ('小島會議', 'Islet Meeting'),
    'browser': ('山雀瀏覽器（所有分頁）', 'Finch Browser (all tabs)'),
    'player': ('晴天播放器', 'Fairday Player'),
    'file_1': ('讀書會第三次.mp4', 'book-club-3.mp4'),
    'file_2': ('專訪上半場.m4a', 'interview-part-1.m4a'),
}
SENTENCES = {
    'zh_TW': ('大家好，今天我們來聊第三章。', '這一章的重點是怎麼安排時間。', '有人想先分享自己的做法嗎？',
              '我習慣前一天晚上先列出三件事。', '早上起來就照順序做。', '這樣很好，那遇到臨時的事怎麼辦？',
              '我會留一個小時不排任何事情。', '下一次我們接著看第四章。'),
    'en': ('Hello everyone, today we talk about chapter three.', 'It is about how to plan your time.',
           'Would anybody like to go first?', 'I write down three things the evening before.'),
}


class Words:
    def __init__(self, language):
        self.index = 0 if language == 'zh_TW' else 1

    def __call__(self, key):
        return WORDS[key][self.index]


# -- the page with invented data ----------------------------------------------------------------------

def make_store(root, language, state):
    """(store, queue): two files and an earlier recording in the list; in `QUEUED` the new
    recording is being transcribed."""
    import tab_switch_probe as probe
    from whisperwriter.transcripts import store as tstore
    words, clock = Words(language), [0.0]
    store = tstore.TranscriptStore(root=os.path.join(root, 'transcripts'), clock=lambda: clock[0])

    def finish(transcript):
        cues = [tstore.TranscriptCue(4.0 * k, 4.0 * k + 3.4, text)
                for k, text in enumerate(SENTENCES[language])]
        store.append_cues(transcript.id, cues, cues[-1].end)
        store.set_status(transcript.id, tstore.DONE)

    def recording(when, seconds):
        clock[0] = when.timestamp()
        made = store.create_recording(f"{words('meeting')} {when:%Y-%m-%d %H:%M}", 'model.bin', 'whisper.cpp')
        with open(os.path.join(store.folder(made.id), 'audio.wav'), 'wb') as f:
            f.write(b'x' * 100)
        store.set_audio(made.id, 'audio.wav', seconds)
        return made

    for back, key, seconds in ((9, 'file_1', 3127.0), (6, 'file_2', 1804.0)):
        path = os.path.join(root, words(key))
        write_sound(path)
        clock[0] = (NOW - datetime.timedelta(days=back)).timestamp()
        finish(store.create(path, seconds, 'model.bin', 'whisper.cpp'))
    finish(recording(NOW - datetime.timedelta(days=3, hours=4), 2830.0))
    current = None
    if state == GONE:
        os.remove(os.path.join(store.folder(store.list()[0].id), 'audio.wav'))
    if state == QUEUED or state in ENDS:
        made = recording(NOW, ELAPSED_S)
        status = ENDS[state][1] if state in ENDS else tstore.RUNNING
        store.set_status(made.id, status, *(('no_audio',) if status == tstore.FAILED else ()))
        current = made.id if status == tstore.RUNNING else None
    return store, probe.FakeQueue(current, [])


def levels(count=900):
    """Invented peaks of speech (0..1), oldest first."""
    rng, out = random.Random(SEED), []
    while len(out) < count:
        loud = rng.uniform(0.35, 1.0)
        out += [loud * rng.uniform(0.25, 1.0) for _ in range(rng.randrange(6, 22))]
        out += [rng.uniform(0.0, 0.08) for _ in range(rng.randrange(2, 8))]
    return out[:count]


def write_sound(path, seconds=35, rate=8000):
    """Noise that rises and falls like speech, as WAV whatever the name says: the open transcript
    shows its waveform. FFmpeg looks at the content."""
    import wave
    rng, samples = random.Random(SEED), array.array('h')
    for level in levels(seconds * 20):
        samples.extend(int(9000 * level * rng.uniform(-1, 1)) for _ in range(rate // 20))
    with wave.open(path, 'wb') as f:
        f.setparams((1, 2, rate, 0, 'NONE', ''))
        f.writeframes(samples.tobytes())


# -- the pictures -------------------------------------------------------------------------------------

def draw(app, state, size, language, out):
    """One picture in a window of its own. Returns (path, width, height, places): logical pixels, and
    `places` is where in the window each thing lies that can be clicked."""
    import semantic_gap as gap
    import tab_switch_probe as probe
    import window_screenshots as shots

    from whisperwriter import app_paths
    from whisperwriter.transcripts import session_audio
    from whisperwriter.transcripts.program_recording import Room
    from whisperwriter.ui import capture_block
    from whisperwriter.ui.failure_words import ended_words
    from whisperwriter.ui.transcripts_view import TranscriptsView
    from whisperwriter.ui.widgets.waveform import Waveform

    root = tempfile.mkdtemp(prefix='appaudio-')
    scenes = gap.Scenes()
    patches = scenes.patches()
    for patch in patches:
        patch.start()
    try:
        window = probe.build_window(app, scenes)
        store, queue = make_store(root, language, state)
        words = Words(language)
        names = () if state == NOTHING else (words('meeting'), words('player'), words('browser'))
        recording = probe.still_recording(names, live=state in LIVE, elapsed_s=ELAPSED_S,
                                          silent_s=SILENT_S if state == SILENT else None)
        if state != FIRST:
            capture_block.remember_notice()         # forgotten again after each picture
        view = TranscriptsView(queue, store, lambda: None, lambda: None, lambda: None,
                               ffmpeg=lambda: shutil.which('ffmpeg'), recording=recording)
        window.set_transcripts_view(view)
        window.tabs.setCurrentIndex(window.transcripts_index)
        width, height = WIDE if size == 'wide' else (window.minimumWidth(), NARROW_HEIGHT)
        window.resize(width, height)
        probe.settle(app)
        if queue.current is not None:
            queue.jobProgress.emit(queue.current, 173.0, ELAPSED_S)
        if size == 'wide':
            view.open_transcript(store.list()[-1].id)
            wave = view.findChild(Waveform)
            if not probe.wait_until(app, lambda: wave.duration() > 0, 20.0):
                raise RuntimeError('the sound of the open transcript was not read (is FFmpeg installed?)')
        block = view.capture_block
        if state in ROOMS:
            recording.on_disk = Room(ROOMS[state], 4 * 3600.0, session_audio.bytes_needed(48000, 2, 1))
        if state in (CHOSEN, FIRST) or state in ROOMS:
            block.dropdown.set_value('program-0')
        if state in ENDS:
            block.show_end(ended_words(*ENDS[state]))
        elif state == GONE:
            view.open_transcript(store.list()[0].id)
        elif state == SETTING:
            page = window.tab_pages['misc']
            window.tabs.setCurrentIndex(window.tabs.indexOf(page))
            probe.settle(app)
            page.verticalScrollBar().setValue(page.verticalScrollBar().maximum())
        if state == RECORDING:
            for level in levels(capture_block.LEVELS):
                recording.level = capture_block.QUIET_DBFS + level * (
                    capture_block.LOUD_DBFS - capture_block.QUIET_DBFS)
                recording.changed.emit()
        elif state == SILENT:
            for _ in range(capture_block.LEVELS):
                recording.changed.emit()
        probe.settle(app)
        if state == LIST:
            block.dropdown.open()
        shots._settle(app, [window])
        shots._settle(app, [window])        # what the first round started
        if (window.width(), window.height()) != (width, height):
            raise RuntimeError(f'the window is {window.width()} x {window.height()}, not {width} x {height}')
        for body in (view.queue_column, view.detail_column):
            if body.minimumSizeHint().width() > body.width():
                raise RuntimeError(f'{state} {size}: the page is wider than its column')
        needs = block.layout().totalHeightForWidth(block.width())
        if block.height() < needs:
            raise RuntimeError(f'{state} {size}: the block is {block.height()} px high, needs {needs}')
        path = os.path.join(out, f'{state}-{size}-{"zh" if language == "zh_TW" else "en"}.png')
        if not window.grab().save(path, 'PNG'):
            raise RuntimeError(f'could not write {path}')
        return path, width, height, places(window, view)
    finally:
        for patch in patches:
            patch.stop()
        scenes.close()
        shutil.rmtree(root, ignore_errors=True)
        state_file = app_paths.ui_state_path()      # in the tool's own data folder
        if os.path.exists(state_file):
            os.remove(state_file)


def places(window, view):
    from PySide6.QtCore import QPoint, QRect
    block = view.capture_block
    things = {'start': block.start_button, 'stop': block.stop_button,
              'choose files': view.drop_zone.choose_button, 'the programs': block.dropdown,
              'add files': view.add_button, 'delete selected': view.delete_button,
              'the list of transcripts': view.past_table}
    return {name: QRect(thing.mapTo(window, QPoint(0, 0)), thing.size())
            for name, thing in things.items() if thing.isVisible()}


def say_what_a_second_click_hits(found, size):
    """A click on 'start' and on 'stop' puts another page under the pointer."""
    for before, button, after in ((CHOSEN, 'start', RECORDING), (RECORDING, 'stop', QUEUED)):
        if before not in found or after not in found:
            continue
        rect, hit = found[before][button], []
        for name, other in found[after].items():
            both = other.intersected(rect)
            if not both.isEmpty():
                share = both.width() * both.height() / (rect.width() * rect.height())
                hit.append(f'{name} (under {share:.0%} of the button)')
        print(f'{size}: where {button!r} was, {after} has: {", ".join(hit) or "nothing to click"}')


def render(out, language, jobs):
    """Every (state, size) of `jobs` in one language: one process, one language."""
    root = tempfile.mkdtemp(prefix='appaudio-home-')
    try:
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(SCALE, root)
        os.environ['QT_SCALE_FACTOR'] = str(SCALE)
        os.environ['PYNPUT_BACKEND'] = 'dummy'      # no key listener here, and no X server
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from PySide6.QtWidgets import QApplication

        from whisperwriter import app_capture, i18n
        from whisperwriter.ui import theme
        app_capture.available = lambda: True        # the setting is hidden where nothing can record
        app = QApplication.instance() or QApplication(sys.argv)
        if 'whisperwriter' not in i18n.install(language, app, [os.path.join(REPO, 'translations')]):
            raise RuntimeError(f'translations/whisperwriter_{language}.qm did not load')
        theme.apply_theme(app)
        found = {}
        for state, size in jobs:
            path, width, height, where = draw(app, state, size, language, out)
            found.setdefault(size, {})[state] = where
            print(f'{path}: {width} x {height}', flush=True)
        for size, pages in found.items():
            say_what_a_second_click_hits(pages, f'{language} {size}')
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    parser.add_argument('--state', choices=STATES + MORE, action='append', help='this state instead of all')
    parser.add_argument('--lang', choices=('zh_TW', 'en'), help='one language (the tool starts itself with it)')
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    if args.lang is None:       # the language is installed once in a process
        given = list(sys.argv[1:] if argv is None else argv)
        for language in ('zh_TW', 'en'):
            done = subprocess.run([sys.executable, os.path.abspath(__file__), *given, '--lang', language])
            if done.returncode:
                return done.returncode
        return 0
    jobs = [(state, size) for size in (('narrow', 'wide') if args.lang == 'zh_TW' else ('narrow',))
            for state in STATES + (MORE if size == 'narrow' else ())
            if not args.state or state in args.state]
    render(out, args.lang, jobs)
    return 0


if __name__ == '__main__':
    sys.exit(main())
