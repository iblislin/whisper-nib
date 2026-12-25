#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Pictures of the 「逐字稿」 page with "record the sound of one program" in it (#376), to choose from
before anything is built. It changes nothing in the app and captures no sound.

    ~/venv/whisper-nib-314/bin/python tools/appaudio_sketches.py --out build/appaudio-sketches

writes `<out>/<alternative>-<state>-<size>-<language>.png` and prints each path with its size in
logical pixels. The page is the real one (`TranscriptsView` in an `AppWindow`), offscreen, with
invented files, programs and sentences; only the new part is made here, from the program's own
widgets. Nothing of the machine's configuration or recordings is read.

The alternatives (`--only strip`, `dialog`, `tab`)
- strip: a dropdown and 「開始錄製」 under the drop zone, always on the page;
- dialog: a button beside 「加入檔案」 opens a box with the list of programs;
- tab: the place of the drop zone has two tabs, files and programs, and each program in the list
  has its own 「錄製」 button.

The recording itself looks the same in all of them (`RecordingBar`): a sign, the program, the time,
the level, 「停止錄製」, and one line that says whether sound arrives.

Sizes: `narrow` is the window's own smallest width in that language, `wide` is `WIDE`. Chinese is
drawn for all, English for the alternative `--english` names (default: strip) at the narrow size.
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

STRIP, DIALOG, TAB = ALTERNATIVES = ('strip', 'dialog', 'tab')
START, FIRST, LIST, CHOSEN, RECORDING, SILENT, QUEUED, NOTHING = (
    'start', 'first', 'list', 'chosen', 'recording', 'silent', 'queued', 'nothing')
STATES = {
    STRIP: (START, LIST, CHOSEN, FIRST, RECORDING, SILENT, QUEUED, NOTHING),
    DIALOG: (START, LIST, CHOSEN, RECORDING, SILENT, QUEUED, NOTHING),
    TAB: (START, LIST, RECORDING, SILENT, QUEUED, NOTHING),     # its list has nothing to choose first
}
LIVE = (RECORDING, SILENT)
NOW = datetime.datetime(2026, 12, 25, 14, 5)

# (Chinese, English). They become translated texts of the program only when it is built.
WORDS = {
    'title': ('錄製程式的聲音', "Record a program's sound"),
    'placeholder': ('選擇程式', 'Choose a program'),
    'start': ('開始錄製', 'Start recording'),
    'stop': ('停止錄製', 'Stop recording'),
    'cancel': ('取消', 'Cancel'),
    'record': ('錄製', 'Record'),
    'understood': ('我知道了', 'Got it'),
    'playing': ('正在播放', 'playing'),
    'quiet': ('目前沒有聲音', 'silent now'),
    'item': ('{name}：{now}', '{name}: {now}'),
    'consent': ('會錄到別人說話時，請先告訴對方。不會錄到你的麥克風。',
                'Tell the others first if they will be recorded. Your microphone is not recorded.'),
    'first_header': ('第一次錄製之前', 'Before your first recording'),
    'nothing': ('沒有程式在播放聲音', 'No program is playing sound'),
    'nothing_help': ('先讓程式播放聲音，它就會出現在這裡。',
                     'Play something in the program, and it appears here.'),
    'recording': ('正在錄製「{name}」', 'Recording {name}'),
    'arrives': ('收得到聲音。停止之後會轉成逐字稿。',
                'Sound arrives. The transcript is made after you stop.'),
    'silent': ('已經 45 秒沒有聲音，還在錄製。', 'No sound for 45 seconds. Still recording.'),
    'mark': ('正在錄製', 'Recording'),
    'choose_text': ('選一個正在播放聲音的程式。', 'Choose a program that is playing sound.'),
    'col_program': ('程式', 'Program'),
    'col_now': ('現在', 'Now'),
    'tab_files': ('影音檔', 'Files'),
    'tab_programs': ('程式的聲音', 'Program sound'),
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

    def __call__(self, key, **values):
        return WORDS[key][self.index].format(**values)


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
    if state == QUEUED:
        made = recording(NOW, 751.0)
        store.set_status(made.id, tstore.RUNNING)
        current = made.id
    return store, probe.FakeQueue(current, [])


def write_sound(path, seconds=35, rate=8000):
    """Noise that rises and falls like speech, as WAV whatever the name says: the open transcript
    shows its waveform. FFmpeg looks at the content."""
    import wave
    rng, samples = random.Random(SEED), array.array('h')
    loudness = levels(RECORDING, seconds * 20)
    for level in loudness:
        samples.extend(int(9000 * level * rng.uniform(-1, 1)) for _ in range(rate // 20))
    with wave.open(path, 'wb') as f:
        f.setparams((1, 2, rate, 0, 'NONE', ''))
        f.writeframes(samples.tobytes())


def programs(words):
    """(name, what it does now) of each program in the list: three, one of them silent now."""
    return [(words('meeting'), words('playing')), (words('player'), words('playing')),
            (words('browser'), words('quiet'))]


def levels(state, count=900):
    """Invented peaks of speech (0..1), oldest first; all 0 when no sound arrives."""
    if state == SILENT:
        return [0.0] * count
    rng, out = random.Random(SEED), []
    while len(out) < count:
        loud = rng.uniform(0.35, 1.0)
        out += [loud * rng.uniform(0.25, 1.0) for _ in range(rng.randrange(6, 22))]
        out += [rng.uniform(0.0, 0.08) for _ in range(rng.randrange(2, 8))]
    return out[:count]


# -- the new part -------------------------------------------------------------------------------------
# Qt can be imported only after the environment is set, so the classes are made in a function.

def widgets():
    from types import SimpleNamespace

    from PySide6.QtCore import QRectF, QSize, Qt
    from PySide6.QtGui import QPainter
    from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

    from whisperwriter import icons
    from whisperwriter.ui import tokens
    from whisperwriter.ui.stylesheet import NOTE_LEVEL, ROLE
    from whisperwriter.ui.widgets.buttons import Button
    from whisperwriter.ui.widgets.colour import qcolor
    from whisperwriter.ui.widgets.inputs import Dropdown
    from whisperwriter.ui.widgets.message import Message
    from whisperwriter.ui.widgets.table import Table
    from whisperwriter.ui.widgets.waveform import paint_peak_bars

    def px(em, widget):
        return tokens.px(em, max(1, widget.fontInfo().pixelSize()))

    def label(text, role, wrap=True):
        made = QLabel(text)
        made.setProperty(ROLE, role)
        made.setWordWrap(wrap)
        return made

    class Level(QWidget):
        """The level of the last seconds, the newest at the right: the bars of the program's own live
        waveform. Silence is a dotted line."""

        def __init__(self, peaks, parent=None):
            super().__init__(parent)
            self.peaks = peaks
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        def sizeHint(self):
            return QSize(px(tokens.DROPDOWN_MIN_WIDTH_EM, self), px(tokens.STYLE_CARD_PADDING_EM, self))

        def paintEvent(self, _event):  # noqa: N802
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            ratio = max(1, self.fontInfo().pixelSize()) / tokens.SEMANTIC_REM_PX
            paint_peak_bars(painter, QRectF(self.rect()), self.peaks, tokens.WAVE_BAR_PX * ratio,
                            tokens.WAVE_GAP_PX * ratio, qcolor(tokens.PRIMARY))
            painter.end()

    class Box(QFrame):
        """The frame of the new part: the drop zone's ground with a solid border; while it records a
        strip of the recording label's red at the left edge."""

        def __init__(self, live=False, parent=None):
            super().__init__(parent)
            self.setObjectName('appaudio_box')
            bar = px(tokens.FIELD_BAR_EM, self)
            edge = f'border-left: {bar}px solid {tokens.RED};' if live else ''
            self.setStyleSheet(
                f'QFrame#appaudio_box {{ background: {tokens.PAGE_BACKGROUND if live else tokens.BODY_BACKGROUND};'
                f' border: 1px solid {tokens.BORDER_SEGMENT}; {edge}'
                f' border-radius: {tokens.RADIUS_PX}px; }}')
            # not Fixed: that caps the height at the hint, and a text that wraps once more is cut
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self.column = QVBoxLayout(self)
            pad = px(tokens.SEGMENT_PADDING_EM, self)
            self.column.setContentsMargins(pad, pad, pad, pad)
            self.column.setSpacing(px(tokens.DROP_ZONE_ICON_GAP_EM, self))

    class RecordingBar(Box):
        def __init__(self, words, state, parent=None):
            super().__init__(True, parent)
            side = px(tokens.VTAB_ICON_EM, self)
            sign = QLabel()
            sign.setPixmap(icons.pixmap('record', side, qcolor(tokens.RED), self.devicePixelRatioF()))
            sign.setFixedSize(QSize(side, side))
            time_label = label('0:12:31', 'field-label', wrap=False)
            head = QHBoxLayout()
            head.setSpacing(px(tokens.DROP_ZONE_ICON_GAP_EM, self))
            head.addWidget(sign)
            head.addWidget(label(words('recording', name=words('meeting')), 'field-label'), 1)
            head.addWidget(time_label)
            self.column.addLayout(head)
            row = QHBoxLayout()
            row.setSpacing(px(tokens.ACTION_GAP_EM, self))
            row.addWidget(Level(levels(state)), 1)
            row.addWidget(Button(words('stop'), 'primary'))
            self.column.addLayout(row)
            if state == SILENT:
                note = label(words('silent'), 'field-note')
                note.setProperty(NOTE_LEVEL, 'warning')
            else:
                note = label(words('arrives'), 'field-hint')
            self.column.addWidget(note)

    class Strip(Box):
        """The alternative `strip`: a dropdown of the programs and the button that starts."""

        def __init__(self, words, state, parent=None):
            super().__init__(False, parent)
            self.column.addWidget(label(words('title'), 'field-label'))
            row = QHBoxLayout()
            row.setSpacing(px(tokens.ACTION_GAP_EM, self))
            nothing = state == NOTHING
            entries = [('', words('nothing' if nothing else 'placeholder'))]
            if not nothing:
                entries += [(name, words('item', name=name, now=now)) for name, now in programs(words)]
            self.dropdown = Dropdown(entries, words('meeting') if state in (CHOSEN, FIRST) else '')
            self.dropdown.set_item_hidden(0, True)      # what the box says before a choice, no choice
            self.dropdown.setEnabled(not nothing)
            self.start_button = Button(words('start'), 'primary')
            self.start_button.setEnabled(state == CHOSEN)
            self.start_button.setFixedHeight(self.dropdown.sizeHint().height())     # one height in the row
            row.addWidget(self.dropdown, 1)
            row.addWidget(self.start_button)
            self.column.addLayout(row)
            if state == FIRST:
                note = Message(words('first_header'), words('consent'), variant='info')
                note.add_action(Button(words('understood'), 'primary'))
                self.column.addWidget(note)
            elif state == CHOSEN:
                self.column.addWidget(label(words('consent'), 'field-hint'))
            elif nothing:
                self.column.addWidget(label(words('nothing_help'), 'field-hint'))

    def program_table(words, buttons):
        """The programs as the program's table; with `buttons` each row starts its own recording."""
        table = Table([words('col_program'), words('col_now')] + ([''] if buttons else []),
                      collapsing=(1, 2) if buttons else (1,), overflow_wrap='anywhere')
        rows = []
        for name, now in programs(words):
            rows.append([name, now] + ([Button(words('record'))] if buttons else []))
        table.set_rows(rows)
        if not buttons:
            table.enable_row_activation()
        return table

    def pane(gap_em, *children):
        host = QWidget()
        column = QVBoxLayout(host)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(px(gap_em, host))
        for child in children:
            column.addWidget(child)
        return host

    return SimpleNamespace(RecordingBar=RecordingBar, Strip=Strip, Button=Button, label=label, px=px, pane=pane,
                           program_table=program_table, Message=Message, tokens=tokens, Qt=Qt)


def place(alternative, state, window, view, words):
    """Put the new part of `alternative` into the page, in `state`. Returns what must stay alive."""
    ui = widgets()
    column = view.queue_column.layout()
    keep = []
    if state in LIVE:
        view.drop_zone.set_compact(True)        # as with a file in the queue
        window.tabs.set_tab_mark(window.transcripts_index, ui.tokens.RED, words('mark'))

    if alternative == STRIP:
        part = (ui.RecordingBar if state in LIVE else ui.Strip)(words, state)
        column.insertWidget(column.indexOf(view.drop_zone) + 1, part)
        keep.append(part)
        if state == LIST:
            keep.append(lambda: part.dropdown.open())
    elif alternative == DIALOG:
        from PySide6.QtWidgets import QHBoxLayout, QWidget
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(ui.px(ui.tokens.ACTION_GAP_EM, view))
        at = column.indexOf(view.file_buttons)
        opener = ui.Button(words('title'), icon='record')
        opener.setEnabled(state not in LIVE)
        line.addWidget(view.file_buttons)
        line.addWidget(opener)
        line.addStretch(1)
        column.insertWidget(at, row)
        if state in LIVE:
            column.insertWidget(0, ui.RecordingBar(words, state))
        elif state in (LIST, CHOSEN, NOTHING):
            keep.append(lambda: keep.append(show_dialog(ui, state, window, words)))
    else:
        from whisperwriter.ui.widgets.tab_menu import TabMenu
        tabs = TabMenu([words('tab_files'), words('tab_programs')])
        column.insertWidget(0, tabs)
        if state in LIVE:
            part = ui.RecordingBar(words, state)
        elif state == NOTHING:
            part = ui.Message(words('nothing'), words('nothing_help'))
        else:
            part = ui.pane(ui.tokens.LABELS_GAP_EM, ui.program_table(words, True),
                           ui.label(words('consent'), 'field-hint'))
        column.insertWidget(1, part)
        on_programs = state != START
        tabs.set_active_index(int(on_programs))
        part.setVisible(on_programs)
        view.drop_zone.setVisible(not on_programs)
        keep.append(tabs)
    return keep


def show_dialog(ui, state, window, words):
    from whisperwriter.ui.widgets.modal import Modal
    if state == NOTHING:
        content = ui.Message(words('nothing'), words('nothing_help'))
    else:
        table = ui.program_table(words, False)
        if state == CHOSEN:
            table.set_active_row(0)
        content = ui.pane(ui.tokens.FIELD_MARGIN_EM, ui.label(words('choose_text'), 'plain'), table,
                          ui.label(words('consent'), 'field-hint'))
    modal = Modal(words('title'), '', window, content=content)
    modal.add_action(words('cancel'))
    modal.add_action(words('start'), 'accept', primary=True).setEnabled(state == CHOSEN)
    modal.show_modal()
    return modal


# -- the pictures -------------------------------------------------------------------------------------

def draw(app, alternative, state, size, language, out):
    """One picture in a window of its own. Returns (path, width, height), in logical pixels."""
    import semantic_gap as gap
    import tab_switch_probe as probe
    import window_screenshots as shots
    from PySide6.QtWidgets import QFrame

    from whisperwriter.ui.transcripts_view import TranscriptsView
    from whisperwriter.ui.widgets.waveform import Waveform

    root = tempfile.mkdtemp(prefix='appaudio-')
    scenes = gap.Scenes()
    patches = scenes.patches()
    for patch in patches:
        patch.start()
    try:
        words = Words(language)
        window = probe.build_window(app, scenes)
        store, queue = make_store(root, language, state)
        view = TranscriptsView(queue, store, lambda: None, lambda: None, lambda: None,
                               ffmpeg=lambda: shutil.which('ffmpeg'))
        window.set_transcripts_view(view)
        window.tabs.setCurrentIndex(window.transcripts_index)
        width, height = WIDE if size == 'wide' else (window.minimumWidth(), NARROW_HEIGHT)
        window.resize(width, height)
        probe.settle(app)
        if queue.current is not None:
            queue.jobProgress.emit(queue.current, 173.0, 751.0)
        if size == 'wide':
            view.open_transcript(store.list()[-1].id)
            wave = view.findChild(Waveform)
            if not probe.wait_until(app, lambda: wave.duration() > 0, 20.0):
                raise RuntimeError('the sound of the open transcript was not read (is FFmpeg installed?)')
        late = place(alternative, state, window, view, words)
        probe.settle(app)
        for step in [entry for entry in late if callable(entry) and not hasattr(entry, 'show')]:
            step()
        shots._settle(app, [window])
        shots._settle(app, [window])        # what the first round started
        if (window.width(), window.height()) != (width, height):
            raise RuntimeError(f'the window is {window.width()} x {window.height()}, not {width} x {height}')
        area = window.tabs.widget(window.transcripts_index)
        for body in (view.queue_column, view.detail_column):
            if body.minimumSizeHint().width() > body.width():
                raise RuntimeError(f'{alternative} {state} {size}: the page is wider than its column')
        for box in view.findChildren(QFrame, 'appaudio_box'):
            needs = box.layout().totalHeightForWidth(box.width())
            if box.height() < needs:
                raise RuntimeError(f'{alternative} {state} {size}: the part is {box.height()} px high, needs {needs}')
        path = os.path.join(out, f'{alternative}-{state}-{size}-{"zh" if language == "zh_TW" else "en"}.png')
        if area is None or not window.grab().save(path, 'PNG'):
            raise RuntimeError(f'could not write {path}')
        return path, width, height
    finally:
        for patch in patches:
            patch.stop()
        scenes.close()
        shutil.rmtree(root, ignore_errors=True)


def render(out, language, jobs):
    """Every (alternative, state, size) of `jobs` in one language: one process, one language."""
    root = tempfile.mkdtemp(prefix='appaudio-home-')
    try:
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(SCALE, root)
        os.environ['QT_SCALE_FACTOR'] = str(SCALE)
        os.environ['PYNPUT_BACKEND'] = 'dummy'      # no key listener here, and no X server
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from PySide6.QtWidgets import QApplication

        from whisperwriter import i18n
        from whisperwriter.ui import theme
        app = QApplication.instance() or QApplication(sys.argv)
        if 'whisperwriter' not in i18n.install(language, app, [os.path.join(REPO, 'translations')]):
            raise RuntimeError(f'translations/whisperwriter_{language}.qm did not load')
        theme.apply_theme(app)
        for alternative, state, size in jobs:
            path, width, height = draw(app, alternative, state, size, language, out)
            print(f'{path}: {width} x {height}', flush=True)
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    parser.add_argument('--only', choices=ALTERNATIVES, help='one alternative instead of all')
    parser.add_argument('--state', help='one state instead of all: ' + ', '.join(STATES[STRIP]))
    parser.add_argument('--english', choices=ALTERNATIVES, default=STRIP,
                        help='the alternative that is also drawn in English (default: %(default)s)')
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
    chosen = [args.only] if args.only else ALTERNATIVES
    if args.lang == 'en':
        chosen = [name for name in chosen if name == args.english]
    jobs = [(alternative, state, size) for alternative in chosen
            for size in (('narrow', 'wide') if args.lang == 'zh_TW' else ('narrow',))
            for state in STATES[alternative] if args.state in (None, state)]
    render(out, args.lang, jobs)
    return 0


if __name__ == '__main__':
    sys.exit(main())
