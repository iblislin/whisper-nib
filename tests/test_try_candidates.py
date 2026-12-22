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

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for folder in ('src', 'tests', 'tools'):
    sys.path.insert(0, os.path.join(REPO, folder))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import correction_panel as cpn  # noqa: E402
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
        panel = try_candidates.build(self.copy, self.cedict)
        self.addCleanup(panel.deleteLater)
        panel.show()
        self.addCleanup(panel.close)
        self.assertEqual(panel.list.count(), len(try_candidates.SENTENCES))
        panel.state.pick(panel._shown_wav, 'before', {'rank': 2})
        panel.edit.setPlainText('改好的句子')
        panel.label_only()
        self.assertEqual(try_candidates.summary(self.copy, 1),
                         {'corrections': 1, 'picked': 1, 'at_place': {2: 1}})
        self.assertEqual(files_of(self.source), before)
        cpn._candidate_pool().submit(lambda: None).result(10)

    def test_nothing_submitted(self):
        self.assertEqual(try_candidates.summary(self.copy, 0),
                         {'corrections': 0, 'picked': 0, 'at_place': {}})


if __name__ == '__main__':
    unittest.main()
