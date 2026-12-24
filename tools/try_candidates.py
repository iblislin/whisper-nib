#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Try the correction box's list of candidates (#242) without the app: one window with the correction
view, over a throw-away copy of the label files.

Nothing the installed app uses is touched: no hotkey, microphone, engine, setting or running copy.
Without --recordings the rows are a few synthetic sentences with one or two wrong words each. With
it, index.tsv and the correction files are copied into a temporary folder, so the list learns from
the real corrections, and the clips are played from where they are; the folder itself is only read.
What is submitted in this window is forgotten when it closes. `--recordings installed` finds the
folder the installed app uses.

At the end it prints counts (and appends them to --results): lists opened, how the picks were made
and at which place, how often the user typed instead; never a text.

    python tools/try_candidates.py [--recordings DIR|installed] [--cedict FILE] [--lm MODEL.klm]
        [--language zh_TW] [--results FILE] [--check]

A KenLM model for --lm needs the `kenlm` module (PYTHONPATH may name a folder that has it).
Without --cedict the
dictionary is the app's own, downloaded the first time. --check makes one pick by itself and ends:
is everything there?
"""
import argparse
import collections
import datetime
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import wave

import kept_out

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

SENTENCES = [
    '我今天再家裡寫程式',
    '這個問提明天在討論',
    '請把會議計錄寄給大家',
    '他以經把報告寫完了',
    '下午的檢報我已經整理好了',
    '我們要先確認一下需球',
]
COPIED = ('index.tsv', 'corrections.jsonl', 'corrections-weak.jsonl', 'sessions.tsv',
          'training-exclusions.jsonl')
HELP = {
    'zh_TW': '在下面的框裡，對錯字按兩下（或用滑鼠選一段），旁邊會列出讀音相同的詞。\n'
             '按 1 到 9 或用滑鼠點來選；按 Enter 選第一個，上、下鍵可以換。\n'
             '注音輸入法如果拿走數字鍵，改按 Alt＋數字。\n'
             '清單裡沒有要的字：直接打字就會取代選取的字。Esc 關閉清單。\n'
             '這是試用：送出的內容關閉視窗後就消失，不會改到你的資料。',
    'en': 'In the lower box, double click a wrong word (or select some text with the mouse).\n'
          'Pick with 1 to 9 or the mouse; Enter takes the first, Up and Down move.\n'
          'If your input method takes the digits, press Alt + the digit.\n'
          'Not in the list? Just type: it replaces the selection. Esc closes the list.\n'
          'This is a trial: what you submit is gone when the window closes.',
}


def write_synthetic(folder):
    """index.tsv and one second of silence for each sentence."""
    with open(os.path.join(folder, 'index.tsv'), 'w', encoding='utf-8', newline='\n') as index:
        for n, sentence in enumerate(reversed(SENTENCES)):
            name = f'20261222-1015{n:02d}-000.wav'
            index.write(f'{name}\t1.00\t{sentence} \n')
            with wave.open(os.path.join(folder, name), 'wb') as clip:
                clip.setnchannels(1)
                clip.setsampwidth(2)
                clip.setframerate(16000)
                clip.writeframes(bytes(32000))


def copy_recordings(source, folder):
    """Copy the text files; `source` is only read, and the clips stay there."""
    for name in COPIED:
        if os.path.exists(os.path.join(source, name)):
            shutil.copyfile(os.path.join(source, name), os.path.join(folder, name))


def installed_recordings():
    """The recordings folder of the installed app: misc.recordings_dir of its config.yaml when set
    (nothing else of the file is used), else `recordings` in its data folder."""
    import yaml
    from whisperwriter import app_paths
    data = app_paths.user_data_dir()
    chosen = None
    try:
        with open(os.path.join(data, app_paths.CONFIG_FILE), encoding='utf-8') as f:
            chosen = ((yaml.safe_load(f) or {}).get('misc') or {}).get('recordings_dir')
    except (OSError, yaml.YAMLError, AttributeError):
        pass
    if chosen:
        return os.path.expanduser(os.path.expandvars(chosen))
    return os.path.join(data, app_paths.RECORDINGS_DIR_NAME)


def label_count(folder):
    path = os.path.join(folder, 'corrections.jsonl')
    if not os.path.exists(path):
        return 0
    with open(path, encoding='utf-8') as f:
        return sum(1 for _ in f)


def submitted(folder, skip):
    """How many corrections were submitted after the first `skip` lines."""
    path = os.path.join(folder, 'corrections.jsonl')
    if not os.path.exists(path):
        return 0
    with open(path, encoding='utf-8') as f:
        return sum(json.loads(line).get('action') == 'edit' for line in list(f)[skip:])


def build(folder, cedict=None, lm=None, clips=None):
    """The correction view over `folder`, with its own engine; the clips are looked for in
    `folder`, then in `clips`. The view counts what the user does (`counts()`)."""
    from PySide6.QtCore import QEvent, Qt
    from whisperwriter import homophone_candidates as hc, learned_corrections
    from whisperwriter.ui.correction_panel import CorrectionPanel, CorrectionState

    class State(CorrectionState):
        def load_audio(self, key, done):
            for place in (clips, clips and os.path.join(clips, 'labeled')):
                if place and os.path.exists(os.path.join(place, key)):
                    done(key, os.path.join(place, key), '')
                    return
            return super().load_audio(key, done)

    class Engine(hc.CandidateEngine):
        times = ()

        def suggest(self, *args, **kwargs):
            self.ready()        # reading the dictionary is not part of a list's time
            start = time.perf_counter()
            try:
                return super().suggest(*args, **kwargs)
            finally:
                self.times += ((time.perf_counter() - start) * 1000.0,)

    class Panel(CorrectionPanel):
        opened = typed = escaped = 0
        _how = 'mouse'
        _picking = False
        _unused = False         # a list was opened, and nothing was picked, typed or let go of yet

        def _listing(self):
            return self.candidate_popup is not None and self.candidate_popup.count() > 0

        def _candidates_ready(self, answer):
            before = self._listing()
            result = super()._candidates_ready(answer)
            if self._listing():
                self.opened += not before
                self._unused = True
            return result

        def _candidate_key(self, event):
            listing = self._listing()
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self._how = 'enter'
            else:
                self._how = 'alt_digit' if event.modifiers() & Qt.AltModifier else 'digit'
            try:
                return super()._candidate_key(event)
            finally:
                self._how = 'mouse'
                if listing and event.key() == Qt.Key_Escape:
                    self.escaped += 1
                    self._unused = False

        def choose_candidate(self, index):
            if 0 <= index < len(self._suggestions):
                self.how[self._how] += 1
                self.places[index + 1] += 1
            self._picking = True
            try:
                return super().choose_candidate(index)
            finally:
                self._picking = False

        def _candidate_mouse(self, event):
            if event.type() == QEvent.MouseButtonPress:
                self._unused = False
            return super()._candidate_mouse(event)      # True: Qt must not see the event

        def _text_typed(self):
            # the list is closed by now: replacing the selection changes the selection first
            if self._unused and not self._picking and not self._loading:
                self.typed += 1
            self._unused = False
            return super()._text_typed()

        def counts(self):
            times = self.candidates.times
            return {
                'lists_opened': self.opened, 'picked_by': dict(self.how),
                'picked_at_place': {str(k): v for k, v in sorted(self.places.items())},
                'typed_instead': self.typed, 'closed_with_esc': self.escaped,
                'list_ms_median': round(statistics.median(times), 1) if times else None,
                'list_ms_max': round(max(times), 1) if times else None,
            }

    engine = Engine(
        lambda: hc.load_cedict(cedict or hc.ensure_cedict()),
        (lambda: hc.load_ranker(lm)) if lm else hc.PriorRanker,
        learned_corrections.LearnedFile(lambda: folder).get)
    state = State()
    Panel.how = collections.Counter(digit=0, alt_digit=0, enter=0, mouse=0)
    Panel.places = collections.Counter()
    panel = Panel(state=state, pastes=False, candidates=engine)
    state.reload()
    panel.show_history()
    return panel


def check(panel):
    """Pick the first candidate of the first wrong word found, as a user would; raises
    RuntimeError when no list opens."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    panel.activateWindow()
    panel.edit.setFocus()
    end = time.monotonic() + 120
    panel.ask_candidates(1)
    while not panel._suggestions:
        if time.monotonic() > end:
            raise RuntimeError('no list opened')
        QTest.qWait(20)
    before = panel.edit.toPlainText()
    QTest.keyClick(panel.edit, Qt.Key_1)
    if panel.edit.toPlainText() == before:
        raise RuntimeError('the pick changed nothing')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--recordings', help='the recordings folder to copy from, or "installed"; '
                                             'none: synthetic')
    parser.add_argument('--cedict', help='a CC-CEDICT file; none: the one of the app')
    parser.add_argument('--lm', help='a model of tools/build_char_ngram.py or KenLM; none: by sound')
    parser.add_argument('--language', default='zh_TW', choices=sorted(HELP))
    parser.add_argument('--results', help='append the counts to this file')
    parser.add_argument('--check', action='store_true', help='make one pick by itself and end')
    a = parser.parse_args(argv)
    kept_out.check(a)
    if a.lm:
        from whisperwriter import char_ngram
        if not char_ngram.is_char_ngram(a.lm):
            import kenlm    # noqa: F401  (say it now, not in the first list)
    source = installed_recordings() if a.recordings == 'installed' else a.recordings
    if source and not os.path.exists(os.path.join(source, 'index.tsv')):
        parser.error('no dictations found in the recordings folder')
    from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
    app = QApplication(sys.argv[:1])
    from whisperwriter import i18n
    from whisperwriter.ui.theme import apply_theme
    apply_theme(app)
    i18n.install(a.language, app, [os.path.join(REPO, 'translations')])
    with tempfile.TemporaryDirectory(prefix='try-candidates-') as folder:      # mode 700
        if source:
            copy_recordings(source, folder)
        else:
            write_synthetic(folder)
        os.environ['WHISPER_RECORDINGS_DIR'] = folder
        skip = label_count(folder)
        panel = build(folder, a.cedict, a.lm, source)
        window = QWidget()
        window.setWindowTitle('WhisperNib #242')
        layout = QVBoxLayout(window)
        layout.addWidget(QLabel(HELP[a.language]))
        layout.addWidget(panel, 1)
        window.show()
        panel.edit.setFocus()
        try:
            if a.check:
                check(panel)
            else:
                app.exec()
            counts = {'corrections_submitted': submitted(folder, skip), **panel.counts()}
        finally:
            panel.player.clearSource()
            window.close()
            window.deleteLater()
            app.processEvents()
    print(json.dumps(counts))
    if a.results:
        with open(a.results, 'a', encoding='utf-8') as f:
            stamp = datetime.datetime.now().isoformat(timespec='seconds')
            f.write(f'{stamp} {json.dumps(counts)}\n')


if __name__ == '__main__':
    main()
