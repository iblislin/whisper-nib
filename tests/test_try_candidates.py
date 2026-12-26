# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/try_candidates.py (#242): the try-out window works on a copy, so nothing submitted there
reaches the recordings folder it was given.

Synthetic recordings only.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_try_candidates
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in ('src', 'tests', 'tools'):
    sys.path.insert(0, os.path.join(REPO, folder))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent, QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from label_writes import workers_done  # noqa: E402
from wait_support import assert_within  # noqa: E402
from test_homophone_candidates import CEDICT_LINES  # noqa: E402
import try_candidates  # noqa: E402


def files_of(folder):
    out = {}
    for root, _dirs, names in os.walk(folder):
        for name in names:
            with open(os.path.join(root, name), 'rb') as f:
                out[os.path.relpath(os.path.join(root, name), folder)] = f.read()
    return out


class TheCopy(unittest.TestCase):
    def setUp(self):
        for name in ('source', 'copy'):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            setattr(self, name, tmp.name)
        self.addCleanup(os.environ.pop, cpn.RECORDINGS_DIR_ENV, None)
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.copy
        self.cedict = os.path.join(self.copy, 'dictionary.txt')
        with open(self.cedict, 'w', encoding='utf-8') as f:
            f.write('\n'.join(CEDICT_LINES))

    def test_a_submission_stays_in_the_copy_and_is_counted(self):
        try_candidates.write_synthetic(self.source)
        with open(os.path.join(self.source, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': 'x.wav', 'draft': 'a', 'corrected': 'b', 'action': 'edit'})
                    + '\n')
        before = files_of(self.source)
        try_candidates.copy_recordings(self.source, self.copy)
        panel = self.show(self.source)
        self.assertEqual(panel.list.count(), len(try_candidates.SENTENCES))
        workers_done()
        self.assertTrue(panel.player.source().startswith(self.source), 'the clip stays there')
        panel.edit.setPlainText('改好的句子')
        panel.label_only()
        workers_done()
        self.assertEqual(try_candidates.submitted(self.copy, 1), 1)
        self.assertEqual(files_of(self.source), before)

    def show(self, clips=None):
        panel = try_candidates.build(self.copy, self.cedict, clips=clips)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.close)
        self.addCleanup(lambda: cpn._candidate_pool().submit(lambda: None).result(10))
        self.addCleanup(workers_done)
        panel.show()
        panel.activateWindow()
        panel.edit.setFocus()
        assert_within(self, panel.edit.hasFocus, 'the box has the keyboard')
        return panel

    def test_what_the_user_does_is_counted(self):
        try_candidates.write_synthetic(self.copy)
        panel = self.show()

        def open_list():
            panel.edit.setPlainText('我問提好')
            cursor = panel.edit.textCursor()
            cursor.setPosition(1)       # both characters: without a model a click takes only its word
            cursor.setPosition(3, QTextCursor.KeepAnchor)
            panel.edit.setTextCursor(cursor)
            panel.ask_candidates()
            assert_within(self, lambda: panel._suggestions, 'the list opens')
        for keys in ((Qt.Key_1, Qt.NoModifier), (Qt.Key_2, Qt.AltModifier),
                     (Qt.Key_Return, Qt.NoModifier), (Qt.Key_A, Qt.NoModifier),
                     (Qt.Key_Escape, Qt.NoModifier)):
            open_list()
            QTest.keyClick(panel.edit, *keys)
        open_list()
        panel.candidate_popup.chosen.emit(1)
        counts = panel.counts()
        self.assertEqual(counts['lists_opened'], 6)
        self.assertEqual(counts['picked_by'],
                         {'digit': 1, 'alt_digit': 1, 'enter': 1, 'mouse': 1})
        self.assertEqual(counts['picked_at_place'], {'1': 2, '2': 2})
        self.assertEqual((counts['typed_instead'], counts['closed_with_esc']), (1, 1))
        self.assertGreater(counts['list_ms_max'], 0)

    def test_a_double_click_in_this_window_selects_the_word_on_the_press(self):
        # The window's own panel dropped the "taken" of the app's (the maintainer, 2026-12-23), so Qt
        # selected the whole sentence as well.
        try_candidates.write_synthetic(self.copy)
        panel = self.show()
        panel.edit.setPlainText('我好時間好')
        assert_within(self, lambda: panel.candidates.lexicon is not None, 'the dictionary is read')
        seen = []
        panel.edit.selectionChanged.connect(
            lambda: seen.append(panel.edit.textCursor().selectedText()))
        cursor = panel.edit.textCursor()
        cursor.setPosition(3)
        view, place = panel.edit.viewport(), panel.edit.cursorRect(cursor).center() + QPoint(4, 0)
        QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, place)
        QTest.mouseDClick(view, Qt.LeftButton, Qt.NoModifier, place)
        self.assertEqual(panel.edit.textCursor().selectedText(), '時間')
        QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, place)
        self.assertEqual(panel.edit.textCursor().selectedText(), '時間')
        self.assertLessEqual(set(seen), {'', '時間'})

    def test_every_override_hands_on_the_answer_of_the_apps_own(self):
        try_candidates.write_synthetic(self.copy)
        panel = self.show()
        answer = object()
        event = QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier)
        overrides = [name for name in vars(type(panel)) if name in vars(cpn.CorrectionPanel)
                     and callable(getattr(panel, name))]
        self.assertIn('_candidate_mouse', overrides)
        for name in overrides:
            arguments = {'_candidate_mouse': (event,), '_candidate_key': (event,),
                         'choose_candidate': (0,), '_candidates_ready': ((0, [], '', ''),),
                         '_text_typed': ()}
            with mock.patch.object(cpn.CorrectionPanel, name, lambda *_: answer):
                self.assertIs(getattr(panel, name)(*arguments[name]), answer, name)

    def test_nothing_submitted(self):
        self.assertEqual(try_candidates.submitted(self.copy, 0), 0)

    def test_the_folder_of_the_installed_app(self):
        data = os.path.join(self.source, 'WhisperWriter')
        os.makedirs(os.path.join(data, 'recordings'))
        with mock.patch.dict(os.environ, APPDATA=self.source):
            self.assertEqual(try_candidates.installed_recordings(),
                             os.path.join(data, 'recordings'))
            with open(os.path.join(data, 'config.yaml'), 'w', encoding='utf-8') as f:
                f.write('misc:\n  recordings_dir: /elsewhere/clips\n')
            self.assertEqual(try_candidates.installed_recordings(), '/elsewhere/clips')


if __name__ == '__main__':
    unittest.main()
