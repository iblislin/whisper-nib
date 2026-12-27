#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Render the pictures README.md (zh-TW) and README.en.md (English) show, from synthetic data (#81).
Run it from the repository root before a release and commit the PNGs it writes:

    ~/venv/whisper-nib-314/bin/python tools/readme_screenshots.py --out docs/images

With no `--lang` it renders both languages, and each language in two child processes: the
hero picture at pixel ratio 2.0 (hi-dpi, the README shows it at 720 px) and every other
picture at 1.0 (the README shows those at their own size). One process is one language and
one pixel ratio, because Qt reads QT_SCALE_FACTOR when the QApplication is created.

    docs/images/main-window.<lang>.png     hero: the Status page, scale 2.0
    docs/images/<lang>-status.png          the Status page
    docs/images/<lang>-recording.png       Settings > Recording
    docs/images/<lang>-continuous.png      the continuous-mode REC label and its transcript box
                                           (typed text and the engraved nib spinner)
    docs/images/<lang>-round-label.png     the round status label (style `ring`, #311): recording,
                                           transcribing and done side by side on a transparent
                                           background, at pixel ratio 2 whatever the process has
    docs/images/<lang>-correction.png      the Correction page: diff highlight, the label
                                           statistics row with its ratio bar
    docs/images/<lang>-candidates.png      the correction window with the list of words that sound
                                           the same (#275); needs the language model of
                                           tools/fetch_candidate_model.py
    docs/images/<lang>-transcripts.png     the Transcripts page: drop zone, export toolbox
    docs/images/<lang>-api.png             Settings > Model with the API on: sign-in and the
                                           server-setup-skill button

The PNGs are stored in Git LFS (`.gitattributes`, from #81): run `git lfs install` once in a
clone, then commit them as usual (`git add docs/images`) and git stores pointers. Without LFS in
the clone they are 130-byte pointer files (docs/dev-setup.md).

`<lang>` is `zh-TW` or `en`. `--lang`, `--scale` and `--shot NAME` (repeatable; the names are the
words after `<lang>-`, and `main-window` for the hero) render only those, in this process.

Everything on the pictures is synthetic and nothing of the machine it runs on is read: HOME,
APPDATA, LOCALAPPDATA, the XDG folders, the recordings folder, the transcript folder and the
credential store all point into one fresh temporary directory (readme_screenshot.py
`isolate_environment`, plus an in-memory keyring), removed afterwards; the configuration is the
schema's defaults; the sentences, file names and server address are made up (`example.com`).
The images are written with the lossless settings of ImageMagick's `magick` when it is installed
(no optimiser is a dependency of the tool).
"""
import argparse
import contextlib
import datetime
import itertools
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform, ...)

LANGUAGES = {'zh_TW': 'zh-TW', 'en': 'en'}     # UI language -> the name in the file names
HERO = 'main-window'
PAGE_SHOTS = ('status', 'recording', 'continuous', 'correction', 'candidates', 'transcripts', 'api',
              'round-label')
HERO_SCALE = 2.0
PAGE_SCALE = 1.0

# The day of the synthetic recordings, of the transcripts' Date column and of the REC label: fixed,
# and outside the label's holiday icons (seasonal.py, #82), so a retake does not depend on today.
DAY = datetime.date(2026, 12, 14)
SERVER = 'https://asr.example.com/v1'   # the example server of the API picture
ROUND_LABEL_SCALE = 2         # the pixel ratio of the round label's picture: sharp at 200 %
ROUND_CAPTION_COLOUR = '#7d7d7d'  # a grey that reads on GitHub's white page and on its dark one
ROUND_CAPTION_PX = 22
WAVE_LEVELS = 100             # levels of one turn of the waveform, 30 ms each
SETTLE_S = 5.0
TRANSITION_S = 0.8            # longer than the fomantic-qt default transition (0.1 s) with a wide margin
BACKDROP = '#f4f4f4'            # what the REC label and its box are drawn on (they float over any window)
TRANSCRIPTS_HEIGHT = 1340     # the page is long (one column): drop zone, queue, list, the open
                               # transcript and, last, its export toolbox
CORRECTION_HEIGHT = 1000     # the page grew in 0.3.6 (training skill buttons and a note above the statistics)
STATUS_HEIGHT = 1075         # logical px: tall enough for the heatmap, the table and the chart

# The dictations of the picture of the candidate list, the newest first: the first has a wrong word of the
# right sound, and its character number CANDIDATES_AT is double-clicked.
CANDIDATES_HISTORY = (
    '這份報告請你明天在檢查一次',
    '下午的簡報我已經整理好了，等一下寄給大家',
    '請幫我預約明天上午十點的會議室',
    '記得把投影機的線帶過去',
)
CANDIDATES_AT = 8

# What the pictures say. One synthetic text set per language: neutral office sentences.
TEXTS = {
    'zh_TW': {
        'history': [
            '下午的簡報我已經整理好了，等一下寄給大家',
            '請幫我預約明天上午十點的會議室',
            '這個版本的測試報告下週一前完成',
            '我們把週三的進度會議改到下午兩點，地點在三樓的會議室',
            '晚上的聚餐訂在六點半，大概有八個人',
            '記得把投影機的線帶過去',
            '這份文件需要再確認一下數字',
            '明天早上先開一個十五分鐘的站立會議',
        ],
        'shown': 3,         # which of the history (0 = newest) the Correction picture selects
        'corrected': '我們把週四的進度會議改到下午三點，地點在三樓的小會議室',
        'session': '今天先從上週的待辦事項開始，大家確認一下進度',
        'media': ['週會錄影 第 12 次.mp4', '產品說明會.mkv', '訪談錄音.m4a'],
        'cues': ['大家好，今天先跟大家說明這個月的進度。', '第一部分是上個月留下來的項目，已經全部完成了。',
                 '接下來是新的需求，我們預計下週開始評估。', '如果有任何問題，歡迎在會後隨時提出來。',
                 '那我們就從第一個議題開始。', '謝謝大家，今天的會議就到這裡。'],
    },
    'en': {
        'history': [
            'I finished the slides for this afternoon, I will send them in a minute',
            'Please book the meeting room for tomorrow at ten in the morning',
            'The test report for this build will be done before next Monday',
            "Let's move the Wednesday progress meeting to two in the afternoon, in the third floor "
            'conference room',
            'Dinner is at half past six, about eight people are coming',
            "Don't forget to bring the projector cable",
            'This document needs another check of the numbers',
            "Let's start tomorrow with a fifteen minute stand-up meeting",
        ],
        'shown': 3,
        'corrected': "Let's move the Thursday progress meeting to three in the afternoon, in the "
                     'third floor small conference room',
        'session': "Let's start with last week's open items",
        'media': ['weekly-meeting-12.mp4', 'product-briefing.mkv', 'interview.m4a'],
        'cues': ["Hello everyone, let's start with this month's progress.",
                 'The first part is what was left from last month, and all of it is done.',
                 'Next are the new requests, which we plan to start assessing next week.',
                 'If you have any questions, feel free to raise them after the meeting.',
                 "Let's begin with the first topic.",
                 "Thank you all, that is the end of today's meeting."],
    },
}


# -- the synthetic recordings folder (the Correction page reads it) ---------------------------------

def write_wav(path, seconds, seed):
    """A mono 16 kHz wav of `seconds` whose loudness rises and falls like speech (a tone under a
    slow, uneven envelope), so the waveform of the picture has some shape."""
    rate = 16000
    frames = bytearray()
    for n in range(int(seconds * rate)):
        t = n / rate
        envelope = (0.5 + 0.5 * math.sin(2 * math.pi * (1.3 + 0.2 * seed) * t + seed)) ** 2
        envelope *= 0.6 + 0.4 * math.sin(2 * math.pi * 0.37 * t + 2 * seed)
        sample = envelope * math.sin(2 * math.pi * (180 + 40 * (seed % 3)) * t)
        frames += struct.pack('<h', int(9000 * sample))
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


def write_recordings(folder, language):
    """`folder` gets index.tsv, `corrections.jsonl` and the wavs of the history of `language`.
    Returns the list of wav names, oldest first. Eight dictations (the last `shown` of them the
    picture selects) and, as older ones that only count in the statistics, twenty-two more:
    the statistics read every labelled clip, not only the listed ones."""
    texts = TEXTS[language]
    history = list(reversed(texts['history']))          # oldest first
    os.makedirs(folder, exist_ok=True)
    names = [f'{DAY:%Y%m%d}-{9 + i // 2:02d}{(i % 2) * 24 + 5:02d}{10 + i:02d}-{100 + i:03d}.wav'
             for i in range(len(history))]
    with open(os.path.join(folder, 'index.tsv'), 'w', encoding='utf-8') as f:
        for i, (name, text) in enumerate(zip(names, history)):
            f.write(f'{name}\t{3.0 + 0.2 * i:.2f}\t{text} \n')
    for i, name in enumerate(names):
        write_wav(os.path.join(folder, name), 3.0 + 0.2 * i, i)
    shown_name = names[-1 - texts['shown']]
    rows = []
    for k in range(22):                                 # earlier days: only counted
        name = f'{DAY - datetime.timedelta(days=1 + k // 4):%Y%m%d}-1{k % 4}3000-{k:03d}.wav'
        if k % 7 in (0, 2, 5):                          # 3 of 7 corrected, the rest exact
            rows.append({'wav': name, 'draft': 'x', 'corrected': 'y', 'action': 'edit'})
        else:
            rows.append({'wav': name, 'draft': 'x', 'corrected': 'x', 'action': 'accept'})
        write_wav(os.path.join(folder, name), 4.0 + (k % 5), k)
    draft = texts['history'][texts['shown']]
    rows.append({'wav': shown_name, 'draft': draft, 'corrected': texts['corrected'],
                 'action': 'edit', 'source': 'inline', 'ts': f'{DAY}T09:30:00Z'})
    for name in names[:3]:
        rows.append({'wav': name, 'draft': 'x', 'corrected': 'x', 'action': 'accept'})
    with open(os.path.join(folder, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return names


def synthetic_rates(count):
    """The last `count` output token rates (tokens per second) of a healthy GPU setup: steady
    around 40 with some spread, from a fixed seed."""
    rng = random.Random(shared.SEED)
    return [max(8.0, rng.gauss(40, 7)) for _ in range(count)]


def deep_update(target, values):
    """`target` (a dict) with the keys of `values` laid over it; nested dicts merge."""
    for key, value in values.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            deep_update(target[key], value)
        else:
            target[key] = value


# -- the process ---------------------------------------------------------------------------------

class Shooter:
    """The Qt side of one process: one language, one pixel ratio, one temporary folder."""

    def __init__(self, language, scale, root):
        self.language = language
        self.scale = scale
        self.root = root
        self.app = None

    # setup ---------------------------------------------------------------------------------------
    def start(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication(sys.argv)
        from whispernib import i18n
        from whispernib.ui.theme import apply_theme
        apply_theme(self.app)
        loaded = i18n.install(self.language, self.app, [os.path.join(REPO, 'translations')])
        if 'whispernib' not in loaded:
            raise RuntimeError(f'translations/whispernib_{self.language}.qm did not load')

    def pump(self, rounds=5):
        for _ in range(rounds):
            self.app.processEvents()

    def wait(self, condition, what):
        end = time.monotonic() + SETTLE_S
        while not condition():
            if time.monotonic() > end:
                raise RuntimeError(f'timed out waiting for {what}')
            self.app.processEvents()
            time.sleep(0.01)
        self.pump()

    @contextlib.contextmanager
    def configured(self, **sections):
        """The schema's defaults (never a user's file) with `section={key: value}` laid over them,
        and a fixed list of sound devices, for the duration of the block."""
        from unittest import mock
        from whispernib import sound_devices
        from whispernib.utils import ConfigManager
        manager = ConfigManager()
        manager.schema = manager.load_config_schema()
        manager.config = manager.load_default_config()
        manager.config['recording_options']['activation_key'] = shared.ACTIVATION_KEY
        for section, values in sections.items():
            deep_update(manager.config[section], values)
        with mock.patch.object(ConfigManager, '_instance', manager), \
                mock.patch.object(ConfigManager, 'reload_config', lambda: None), \
                mock.patch.object(sound_devices, 'list_input_devices',
                                  return_value=shared.SOUND_DEVICES):
            yield manager

    @contextlib.contextmanager
    def main_window(self, height=None, width=None, **sections):
        """The real main window over the synthetic Status data, shown; hidden afterwards. It has
        its natural size, or `width` x `height` logical pixels."""
        from PySide6.QtCore import QObject, Signal
        from whispernib import app_info
        from whispernib.ui.app_window import AppWindow

        class Sampler(QObject):
            sampled = Signal(object)

            def request(self):
                self.sampled.emit(shared.synthetic_snapshot())

        with self.configured(**sections):
            window = AppWindow()
            facts = shared.status_facts()
            facts['mode'] = app_info.mode_text(
                {'model_options': {'use_api': False, 'local': {'backend': 'whispercpp'}}})
            window.set_status_provider(lambda: facts)
            sampler = Sampler()
            window.set_resource_sampler(sampler)
            window.set_token_rate_source(synthetic_rates)
            window.show()
            if height is not None or width is not None:
                window.resize(width or window.width(), height or window.height())
            window.status_page.heatmap.set_days(shared.synthetic_days(datetime.date.today()))
            window.status_page.refresh_facts()
            window.status_page.token_rate_chart.refresh()
            sampler.request()
            self.pump()
            try:
                yield window
            finally:
                window.hide()
                window.deleteLater()
                sampler.deleteLater()
                self.pump()

    def open_tab(self, window, widget):
        """Show the tab that holds `widget` (a page of the window), then let it lay out."""
        for index in range(window.tabs.count()):
            if window.tabs.widget(index) is widget:
                window.tabs.setCurrentIndex(index)
                self.pump(8)
                return
        raise RuntimeError('no such tab')

    def grab(self, widget, settle_s=TRANSITION_S):
        """The widget as an image, after its transitions ran out: fomantic-qt fades a menu item's
        background and colour when the current page changes (0.14.0), so a grab right after the
        switch caught the old sidebar row still lit and the new one half drawn."""
        self.pump(8)
        end = time.monotonic() + settle_s
        while time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        return widget.grab().toImage()

    # the shots -----------------------------------------------------------------------------------
    def shot_status(self):
        with self.main_window(height=STATUS_HEIGHT) as window:
            return self.grab(window)

    def shot_main_window(self):
        """The hero above the table of contents: the Status page at the window's natural size."""
        with self.main_window() as window:
            return self.grab(window)

    def shot_recording(self):
        with self.main_window() as window:
            self.open_tab(window, window.tab_pages['recording_options'])
            return self.grab(window)

    def shot_correction(self):
        from whispernib.ui import correction_panel as cpn
        folder = os.environ[cpn.RECORDINGS_DIR_ENV]
        write_recordings(folder, self.language)
        with self.main_window(height=CORRECTION_HEIGHT) as window:
            page = window.correction_page
            self.open_tab(window, window.tabs.widget(window.correction_index))
            panel = page.panel
            self.wait(lambda: panel.list.count() >= len(TEXTS[self.language]['history']),
                      'the history list')
            panel.list.setCurrentRow(self.row_of_shown(panel))
            self.wait(lambda: bool(panel.edit.toPlainText()), 'the correction text')
            self.wait(lambda: page.label_stats.isVisible() and self.stats_ready(page.label_stats),
                      'the label statistics')
            return self.grab(window)

    def shot_candidates(self):
        """The Win+Q window with the list of words that sound the same, after a double click (#275). The
        text is Chinese in both languages. The list is ordered by the program's language model."""
        from unittest import mock
        from PySide6.QtCore import QPoint, QRect, Qt
        from PySide6.QtGui import QImage, QPainter, QTextCursor
        from PySide6.QtTest import QTest
        from whispernib import homophone_candidates
        from whispernib.ui import correction_panel as cpn
        from whispernib.ui.correction_popup import CorrectionPopup
        if not os.path.exists(homophone_candidates.model_path()):
            raise RuntimeError('the language model of the list is missing: tools/fetch_candidate_model.py')
        folder = os.path.join(self.root, 'candidates')
        os.makedirs(folder)
        with open(os.path.join(folder, 'index.tsv'), 'w', encoding='utf-8') as f:
            for i, text in enumerate(reversed(CANDIDATES_HISTORY)):
                name = f'{DAY:%Y%m%d}-10{i:02d}00-{i:03d}.wav'
                write_wav(os.path.join(folder, name), 3.0, i)
                f.write(f'{name}\t3.00\t{text} \n')
        with mock.patch.dict(os.environ, {cpn.RECORDINGS_DIR_ENV: folder}), self.configured():
            window = CorrectionPopup()
            try:
                panel, edit = window.panel, window.panel.edit
                window.open_popup()
                self.wait(lambda: edit.toPlainText().strip() == CANDIDATES_HISTORY[0], 'the correction text')
                self.wait(lambda: panel.candidates.lexicon is not None, 'the dictionary')
                cursor = QTextCursor(edit.document())
                cursor.setPosition(CANDIDATES_AT)
                left = edit.cursorRect(cursor)
                cursor.setPosition(CANDIDATES_AT + 1)
                point = QPoint((left.x() + edit.cursorRect(cursor).x()) // 2, left.center().y())
                view = edit.viewport()
                QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, point)
                QTest.mouseDClick(view, Qt.LeftButton, Qt.NoModifier, point)
                QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, point)
                self.wait(lambda: panel.candidate_popup is not None and panel.candidate_popup.is_open()
                          and panel.candidate_popup.count(), 'the list')
                below = self.grab(window)
                popup = panel.candidate_popup
                above = popup.grab().toImage()
                origin = window.mapToGlobal(QPoint(0, 0))
                box = QRect(QPoint(0, 0), window.size())
                place = QRect(popup.mapToGlobal(QPoint(0, 0)) - origin, popup.size())
                whole = box.united(place)
                ratio = below.devicePixelRatio()
                out = QImage(whole.size() * ratio, QImage.Format_ARGB32_Premultiplied)
                out.setDevicePixelRatio(ratio)
                out.fill(Qt.transparent)
                painter = QPainter(out)
                painter.drawImage(box.topLeft() - whole.topLeft(), below)
                painter.drawImage(place.topLeft() - whole.topLeft(), above)
                painter.end()
                return out
            finally:
                window.close()
                window.deleteLater()
                self.pump()

    def row_of_shown(self, panel):
        """The list row of the dictation the picture shows (the newest row is 0)."""
        return TEXTS[self.language]['shown']

    @staticmethod
    def stats_ready(stats):
        from PySide6.QtWidgets import QLineEdit
        return any(edit.text() not in ('', '0') for edit in stats.findChildren(QLineEdit))

    def shot_api(self):
        import keyring
        import keyring.backend
        from unittest import mock
        from PySide6.QtWidgets import QLineEdit
        from whispernib import credentials, server_version

        class MemoryKeyring(keyring.backend.KeyringBackend):
            priority = 5

            def __init__(self):
                super().__init__()
                self.data = {}

            def get_password(self, service, username):
                return self.data.get((service, username))

            def set_password(self, service, username, password):
                self.data[(service, username)] = password

            def delete_password(self, service, username):
                self.data.pop((service, username), None)

        saved = keyring.get_keyring()
        keyring.set_keyring(MemoryKeyring())
        credentials.reset()
        os.environ.pop('OPENAI_API_KEY', None)
        server_version.reset()
        server_version.record(SERVER, {'version': '0.3.0', 'capabilities': ['accounts'],
                                       'accounts': {'url': 'https://asr.example.com',
                                                    'app_sign_in': True}})
        try:
            with mock.patch.object(credentials, 'file_path',
                                   lambda: os.path.join(self.root, 'credentials.json')), \
                    mock.patch.object(server_version, 'prefetch'):
                with self.main_window(model_options={
                        'use_api': True, 'api': {'base_url': SERVER}}) as window:
                    self.open_tab(window, window.tab_pages['model_options'])
                    # a field that was filled in by code shows its end: show its start
                    for edit in window.settings['model_options.api.base_url'].field \
                            .findChildren(QLineEdit):
                        edit.setCursorPosition(0)
                    return self.grab(window)
        finally:
            keyring.set_keyring(saved)
            credentials.reset()
            server_version.reset()

    def shot_transcripts(self):
        """The Transcripts page: the drop zone, one file being transcribed, the list of finished
        transcripts, and one of them open with its export toolbox."""
        return self.transcripts_page()

    def transcripts_page(self, width=None, height=TRANSCRIPTS_HEIGHT, export=False,
                         advanced=False):
        """The Transcripts page as `shot_transcripts` draws it, at `width` x `height` logical px
        (the window's natural width without `width`); `export` has the open transcript exported
        first (the folder button joins 「匯出字幕」), `advanced` shows the style controls."""
        from PySide6.QtCore import QObject, Signal
        sys.path.insert(0, os.path.join(REPO, 'tests'))
        import transcript_job_support as support
        from whispernib.transcripts import store as tstore
        from whispernib.ui import transcripts_view as tw

        class Queue(QObject):
            """What the page uses of a TranscriptQueue: its signals and a few readers."""
            queueChanged = Signal()
            jobProgress = Signal(str, float, float)
            jobFinished = Signal(str, str)
            engineNotice = Signal(str)

            def __init__(self):
                super().__init__()
                self.current, self.queued = None, []

            def active(self):
                return self.current is not None or bool(self.queued)

            def queued_ids(self):
                return list(self.queued)

            def current_id(self):
                return self.current

            def phase(self):
                return ''

            def remaining_s(self):
                return 95.0

            def add(self, paths):
                return []

            def cancel(self, tid):
                return True

            def resume(self, tid):
                return True

            def cancel_all(self):
                pass

        texts = TEXTS[self.language]
        media = os.path.join(self.root, 'media')
        os.makedirs(media, exist_ok=True)
        noon = time.mktime(datetime.datetime.combine(DAY, datetime.time(12)).timetuple())
        ticks = itertools.count(int(noon), 60)      # a minute apart: the list keeps its order
        store = tstore.TranscriptStore(root=os.path.join(self.root, 'transcripts'),
                                       clock=lambda: float(next(ticks)))

        def make(name, cues, status, duration):
            path = os.path.join(media, name)
            with open(path, 'wb') as f:
                f.write(b'\0' * 1024)
            record = store.create(path, duration, shared.MODEL_NAME, 'whisper.cpp')
            store.append_cues(record.id, [
                tstore.TranscriptCue(5.0 * i, 5.0 * i + 4.0, text) for i, text in enumerate(cues)],
                5.0 * len(cues))
            store.set_status(record.id, status)
            return record

        older = make(texts['media'][2], texts['cues'][:4], tstore.DONE, 1260.0)
        shown = make(texts['media'][0], texts['cues'], tstore.DONE, 2710.0)
        running = make(texts['media'][1], texts['cues'][:2], tstore.RUNNING, 300.0)
        queue = Queue()
        queue.current = running.id
        ffmpeg = support.FakeFfmpegDir(self.root).make(pcm=support.tone_pcm(), duration_s=30.0)
        with self.main_window(height=height, width=width) as window:
            view = tw.TranscriptsView(queue, store, lambda: None, lambda: None, lambda: None,
                                      ffmpeg=lambda: ffmpeg)
            window.set_transcripts_view(view)
            scroll = window.tabs.widget(window.transcripts_index)
            self.open_tab(window, scroll)
            queue.queueChanged.emit()
            queue.jobProgress.emit(running.id, 120.0, 300.0)
            view.open_transcript(shown.id)
            self.wait(lambda: view.panel is not None and view.panel.list.count() > 0,
                      'the subtitle list')
            view.panel.list.setCurrentRow(1)
            view.toolbox.set_advanced(advanced)
            if export:
                folder = os.path.join(self.root, 'exports')
                for name in (os.path.splitext(texts['media'][0])[0] + ext
                             for ext in ('.srt', '.vtt')):
                    view.toolbox.export = lambda p=os.path.join(folder, name): p
                    view.export()
            self.pump(20)
            scroll.verticalScrollBar().setValue(0)      # opening a transcript scrolled to it
            self.pump(8)
            try:
                return self.grab(window)
            finally:
                view.close()
                if view.source is not None:
                    view.source.wait_for_clips()

    def shot_continuous(self):
        """The floating REC label of a continuous session with its transcript box under it: the
        text so far and, at its end, the engraved nib spinner of the segment being recognised.
        The two are windows of their own; each is grabbed and drawn on a plain backdrop at its
        place on the (virtual) screen."""
        from PySide6.QtCore import QAbstractAnimation, QPoint, QRect
        from PySide6.QtGui import QColor, QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from unittest import mock
        from whispernib.ui import rec_indicator
        from whispernib.ui.rec_indicator import RecIndicator, WAVE_PEAKS

        # the label at its reference size (#253), not the one of the virtual screen
        with self.configured(misc={'transcript_typing_ms': 0}), \
                mock.patch.object(rec_indicator, 'label_scale', lambda _geometry: 1.0):
            badge = RecIndicator(today_source=lambda: DAY)
            badge.updateStatus('recording')
            rng = random.Random(shared.SEED)
            level = 0.3
            for _ in range(WAVE_PEAKS):
                level = min(1.0, max(0.05, level + rng.uniform(-0.25, 0.25)))
                badge.push_level(level)
            badge.set_session_text(TEXTS[self.language]['session'])
            badge.set_recognising(True)
            box = badge.transcript_box()
            self.pump(10)
            # An endless animation at its first frame, as the window shots do. Below the application
            # too: some animations are no children of their widget (window_screenshots.all_animations).
            for top in (badge, box, QApplication.instance()):
                for animation in top.findChildren(QAbstractAnimation):
                    if animation.state() != QAbstractAnimation.State.Stopped \
                            and animation.totalDuration() < 0:
                        animation.setCurrentTime(0)
                        animation.pause()
            self.pump(5)
            try:
                parts = [(widget.frameGeometry().topLeft(), widget.grab())
                         for widget in (badge, box) if widget.isVisible()]
                if len(parts) != 2:
                    raise RuntimeError('the label and its transcript box were not both shown')
                margin = 24                                 # logical px of backdrop around them
                rect = QRect()
                for widget in (badge, box):
                    rect = rect.united(widget.frameGeometry())
                rect.adjust(-margin, -margin, margin, margin)
                image = QImage(rect.size() * self.scale, QImage.Format_ARGB32)
                image.setDevicePixelRatio(self.scale)
                image.fill(QColor(BACKDROP))
                painter = QPainter(image)
                for position, pixmap in parts:
                    painter.drawPixmap(position - rect.topLeft() + QPoint(0, 0), pixmap)
                painter.end()
                return image
            finally:
                badge.updateStatus('idle')
                badge.end_session_text()
                box.hide()
                badge.deleteLater()
                self.pump()

    def round_states(self):
        """The real round label (style `ring`) taken through one long take: [(caption, picture,
        bottom)] for recording, transcribing and done. A picture is the label's window as it paints
        itself, `bottom` how far below the disc's centre it has drawn something. The clock and the
        speech are invented; `done` is the full ring that the label keeps for a moment before it
        goes (the program shows no word there)."""
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QImage, QPainter
        from whispernib.i18n import translate
        from whispernib.ui import preview_wave
        from whispernib.ui.label_style import SPECTRUM_BANDS, STYLES
        from whispernib.ui.rec_indicator import RecIndicator
        from whispernib.ui.theme import BADGE_BACKGROUND_OPACITY_DEFAULT_PCT

        now = [100.0]
        captions = {'zh_TW': ('錄音中', translate('rec_indicator', 'Transcribing'), '完成'),
                    'en': ('Recording', translate('rec_indicator', 'Transcribing'), 'Done')}
        with self.configured():
            badge = RecIndicator(platform_name='xcb', compositor_probe=lambda: True,
                                 position_source=lambda: 'top', playful_source=lambda: False,
                                 opacity_source=lambda: BADGE_BACKGROUND_OPACITY_DEFAULT_PCT,
                                 cursor_source=lambda: QPoint(-10 ** 6, -10 ** 6),
                                 clock=lambda: now[0], today_source=lambda: DAY,
                                 style_source=lambda: STYLES['ring'])
            badge._size_on = lambda _screen: 1.0        # its reference size (#253)
            badge.face()._rng = random.Random(shared.SEED)

            def tick(seconds):
                now[0] += seconds
                badge._repaint_levels()

            def picture(caption):
                image = QImage(badge.size() * ROUND_LABEL_SCALE, QImage.Format_ARGB32_Premultiplied)
                image.setDevicePixelRatio(ROUND_LABEL_SCALE)
                image.fill(Qt.transparent)
                painter = QPainter(image)
                badge._paint_label(painter)
                painter.end()
                return caption, image, badge._disc_centre()

            try:
                badge.updateStatus('recording')
                voice = preview_wave.InventedBands(SPECTRUM_BANDS, shared.SEED)
                speech = preview_wave.stressed_speech_stream(shared.SEED)
                for count in range(1000):
                    level = next(speech)
                    badge.push_level(level)
                    badge.push_bands(voice.next(level))
                    tick(0.03)
                    # one turn of the waveform is full, and two ripples or more are on their way
                    # but none far out yet: a far one would push the names away from the discs
                    face = badge.face()
                    far = max((face._reach_of(r, now[0]) for r in face.ripples), default=0.0)
                    # (and in the middle of a word: the spectrum's bars stand high)
                    if count >= 3 * WAVE_LEVELS and len(face.ripples) >= 2 and 1.15 < far < 1.35 \
                            and level > 0.15:       # (a peak is a bar's height squared)
                        break
                else:
                    raise RuntimeError('the invented speech sent no ripples')
                states = [picture(captions[self.language][0])]
                badge.updateStatus('transcribing')
                tick(1.0)                       # the change of colour has run out
                badge.set_progress(0.6)
                tick(1.0)                       # the ring has glided there
                states.append(picture(captions[self.language][1]))
                badge.set_progress(None)        # what the program sends at the end of a long take
                badge.updateStatus('idle')
                # the ring fills in DURATION_FAST_MS (0.3 s), then stays CLOSE_DWELL_MS
                tick(0.35)                      # it is full; the label is still there
                if not badge.isVisible() or badge.progress_shown() != 1.0:
                    raise RuntimeError('the label did not keep its full ring')
                states.append(picture(captions[self.language][2]))
                return states
            finally:
                badge.updateStatus('idle')
                badge.hide()
                badge.deleteLater()
                self.pump()

    def shot_round_label(self):
        """The three states of the round label side by side, each with its name below, on a
        transparent background: the README is read on a white page and on a dark one."""
        from PySide6.QtCore import QRect, QRectF, QSize, Qt
        from PySide6.QtGui import QColor, QFont, QImage, QPainter
        states = self.round_states()
        ratio = ROUND_LABEL_SCALE
        drawn = []                                  # each picture's painted rectangle, logical px
        for _caption, image, _centre in states:
            box = painted_rect(image)               # the faintest ripple included
            drawn.append(QRectF(box.x() / ratio, box.y() / ratio,
                                box.width() / ratio, box.height() / ratio))
        # one column width, and every disc's centre at the same height
        half = math.ceil(max(max(centre.x() - box.left(), box.right() - centre.x())
                             for (_c, _i, centre), box in zip(states, drawn)))
        above = math.ceil(max(centre.y() - box.top() for (_c, _i, centre), box in zip(states, drawn)))
        below = math.ceil(max(box.bottom() - centre.y() for (_c, _i, centre), box in zip(states, drawn)))
        margin, gap = 8, 10                         # around the whole, and above the names
        font = QFont(self.app.font())
        font.setPixelSize(ROUND_CAPTION_PX)
        font.setBold(True)
        line = 2 * ROUND_CAPTION_PX
        size = QSize(2 * margin + len(states) * 2 * half, 2 * margin + above + below + gap + line)
        out = QImage(size * ratio, QImage.Format_ARGB32_Premultiplied)
        out.setDevicePixelRatio(ratio)
        out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setFont(font)
        painter.setPen(QColor(ROUND_CAPTION_COLOUR))
        for index, (caption, image, centre) in enumerate(states):
            middle = margin + (2 * index + 1) * half
            painter.drawImage(QRectF(middle - centre.x(), margin + above - centre.y(),
                                     image.width() / ratio, image.height() / ratio),
                              image, QRectF(image.rect()))
            painter.drawText(QRect(middle - half, margin + above + below + gap, 2 * half, line),
                             Qt.AlignHCenter | Qt.AlignTop, caption)
        painter.end()
        return out


def painted_rect(image):
    """The smallest QRect of `image` (pixels) outside which it is fully transparent."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage
    alpha = image.convertToFormat(QImage.Format_Alpha8)
    data = bytes(alpha.constBits())
    stride, width = alpha.bytesPerLine(), alpha.width()
    rows = [data[y * stride:y * stride + width] for y in range(alpha.height())]
    used = [y for y, row in enumerate(rows) if any(row)]
    left = min(len(rows[y]) - len(rows[y].lstrip(b'\0')) for y in used)
    right = max(len(rows[y].rstrip(b'\0')) for y in used)
    return QRect(left, used[0], right - left, used[-1] - used[0] + 1)


def optimise(path):
    """Rewrite the PNG losslessly (no metadata, best deflate) when ImageMagick is installed."""
    magick = shutil.which('magick')
    if magick is None:
        return
    temporary = path + '.opt.png'
    subprocess.run([magick, path, '-strip', '-define', 'png:compression-level=9',
                    '-define', 'png:compression-filter=5', temporary], check=True)
    if os.path.getsize(temporary) < os.path.getsize(path):
        os.replace(temporary, path)
    else:
        os.remove(temporary)


def file_name(language, shot):
    tag = LANGUAGES[language]
    return f'{HERO}.{tag}.png' if shot == HERO else f'{tag}-{shot}.png'


def render(language, scale, shots, out):
    """Write the pictures of `shots` in `language` at pixel ratio `scale` into the folder `out`.
    Returns [(path, width, height)]. Must run in a process with no QApplication yet."""
    root = tempfile.mkdtemp(prefix='readme-shots-')
    try:
        shared.isolate_environment(root)
        # pynput (imported by the correction popup) connects to $DISPLAY on import; the fresh HOME
        # hides ~/.Xauthority from Xlib, so name it (the file is only read)
        xauthority = os.path.join(os.path.expanduser('~'), '.Xauthority')
        if 'XAUTHORITY' not in os.environ and os.path.isfile(xauthority):
            os.environ['XAUTHORITY'] = xauthority
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(scale, root)
        os.environ['QT_SCALE_FACTOR'] = str(scale)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        shooter = Shooter(language, scale, root)
        shooter.start()
        os.makedirs(out, exist_ok=True)
        written = []
        for shot in shots:
            image = getattr(shooter, 'shot_' + shot.replace('-', '_'))()
            path = os.path.join(out, file_name(language, shot))
            if not image.save(path, 'PNG'):
                raise RuntimeError(f'could not write {path}')
            optimise(path)
            written.append((path, image.width(), image.height()))
        return written
    finally:
        shutil.rmtree(root, ignore_errors=True)


def run_children(out, languages):
    """The default run: one child process per language and pixel ratio."""
    for language in languages:
        for scale, shots in ((HERO_SCALE, (HERO,)), (PAGE_SCALE, PAGE_SHOTS)):
            command = [sys.executable, os.path.abspath(__file__), '--lang', language,
                       '--scale', str(scale), '--out', out]
            for shot in shots:
                command += ['--shot', shot]
            subprocess.run(command, check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    parser.add_argument('--lang', choices=sorted(LANGUAGES),
                        help='render this language in this process (default: both, in children)')
    parser.add_argument('--scale', type=float, choices=(1.0, 2.0), default=PAGE_SCALE,
                        help='device pixel ratio of this process (with --lang; default 1.0)')
    parser.add_argument('--shot', action='append', choices=(HERO,) + PAGE_SHOTS,
                        help='render only this picture (repeatable; with --lang)')
    args = parser.parse_args(argv)
    if args.lang is None:
        if args.shot:
            parser.error('--shot needs --lang')
        run_children(args.out, sorted(LANGUAGES))
        return 0
    for path, width, height in render(args.lang, args.scale, args.shot or PAGE_SHOTS, args.out):
        print(f'{path}: {width} x {height} px, {os.path.getsize(path)} bytes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
