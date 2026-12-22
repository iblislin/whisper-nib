#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Try the correction box's list of candidates (#242) without the app: one window with the correction
view, over a throw-away copy of the recordings folder.

Nothing the installed app uses is touched: no hotkey, microphone, engine, setting or running copy.
Without --recordings the rows are a few synthetic sentences with one or two wrong words each. With
it, index.tsv and the correction files are copied into a temporary folder and the recordings are
linked there, so the list learns from the real corrections and the clips play, but what is
submitted in this window is forgotten when it closes.

At the end it prints how many corrections were submitted, how many words were picked from the list
and at which place; no text.

    python tools/try_candidates.py [--recordings DIR] [--cedict FILE] [--lm MODEL.klm]
        [--language zh_TW]

--lm needs the `kenlm` module (PYTHONPATH may name a folder that has it). Without --cedict the
dictionary is the app's own, downloaded the first time.
"""
import argparse
import collections
import json
import os
import shutil
import sys
import tempfile
import wave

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
    """The text files copied, the recordings linked by name; `source` is only read."""
    for name in COPIED:
        if os.path.exists(os.path.join(source, name)):
            shutil.copyfile(os.path.join(source, name), os.path.join(folder, name))
    # In labeled/ too: a submission hard-links a clip there unless it is there already, and a hard
    # link to the real recording may not be possible from another file system.
    os.mkdir(os.path.join(folder, 'labeled'))
    for place in (os.path.join(source, 'labeled'), source):
        for entry in os.scandir(place) if os.path.isdir(place) else ():
            for target in (folder, os.path.join(folder, 'labeled')):
                link = os.path.join(target, entry.name)
                if entry.name.endswith('.wav') and not os.path.lexists(link):
                    os.symlink(os.path.abspath(entry.path), link)


def summary(folder, skip):
    """Counts over the labels written after the first `skip` lines."""
    path = os.path.join(folder, 'corrections.jsonl')
    if not os.path.exists(path):
        return {'corrections': 0, 'picked': 0, 'at_place': {}}
    with open(path, encoding='utf-8') as f:
        rows = [json.loads(line) for line in list(f)[skip:]]
    picks = [c for row in rows for c in row.get('choices', ())]
    return {'corrections': sum(row.get('action') == 'edit' for row in rows), 'picked': len(picks),
            'at_place': dict(sorted(collections.Counter(c['rank'] for c in picks).items()))}


def build(folder, cedict=None, lm=None):
    """The correction view over `folder`, with its own engine."""
    from whisperwriter import homophone_candidates as hc, learned_corrections
    from whisperwriter.ui.correction_panel import CorrectionPanel, CorrectionState
    engine = hc.CandidateEngine(
        lambda: hc.load_cedict(cedict or hc.ensure_cedict()),
        (lambda: hc.KenLMRanker(lm)) if lm else hc.PriorRanker,
        learned_corrections.LearnedFile(lambda: folder).get)
    state = CorrectionState()
    panel = CorrectionPanel(state=state, pastes=False, candidates=engine)
    state.reload()
    panel.show_history()
    return panel


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--recordings', help='the recordings folder to copy from; none: synthetic')
    parser.add_argument('--cedict', help='a CC-CEDICT file; none: the one of the app')
    parser.add_argument('--lm', help='a KenLM model (tools/build_candidate_lm.py); none: by sound')
    parser.add_argument('--language', default='zh_TW', help='of the interface: zh_TW or en')
    a = parser.parse_args(argv)
    if a.lm:
        import kenlm    # noqa: F401  (say it now, not in the first list)
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv[:1])
    from whisperwriter import i18n
    from whisperwriter.ui.theme import apply_theme
    apply_theme(app)
    i18n.install(a.language, app, [os.path.join(REPO, 'translations')])
    with tempfile.TemporaryDirectory(prefix='try-candidates-') as folder:      # mode 700
        copy_recordings(a.recordings, folder) if a.recordings else write_synthetic(folder)
        os.environ['WHISPER_RECORDINGS_DIR'] = folder
        labels = os.path.join(folder, 'corrections.jsonl')
        skip = 0
        if os.path.exists(labels):
            with open(labels, encoding='utf-8') as f:
                skip = sum(1 for _ in f)
        panel = build(folder, a.cedict, a.lm)
        panel.setWindowTitle('WhisperNib: candidates (#242)')
        panel.layout().setContentsMargins(*[panel.row_px() // 2] * 4)
        panel.resize(panel.sizeHint().expandedTo(panel.minimumSizeHint()))
        panel.show()
        panel.edit.setFocus()
        app.exec()
        print(json.dumps(summary(folder, skip)))
        panel.deleteLater()
        app.processEvents()


if __name__ == '__main__':
    main()
