# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#460: a heading over a section of a page is Fomantic's `ui dividing header`, never the label of a form
field. The pages 「診斷」 and 「關於」, with the block that only the developer mode has; the one of
「詞庫」 is in tests/test_dictionary_page.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_section_headings
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_theme import themed  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402
from whispernib import app_info, diagnostics, error_log  # noqa: E402
from whispernib.ui import app_window, event_counter_block, recent_errors  # noqa: E402
from whispernib.ui.stylesheet import ROLE  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader  # noqa: E402


class Headings(unittest.TestCase):
    def setUp(self):
        themed(self)

    def headings(self, page):
        """The texts of the dividing headers of `page`, in its order, as a screen reader gets them."""
        self.addCleanup(page.deleteLater)
        labels = [label.text() for label in page.findChildren(QLabel)
                  if label.property(ROLE) == 'field-label']
        self.assertEqual(labels, [], 'a heading that is the label of a form field')
        found = page.findChildren(DividingHeader)
        for header in found:
            named = QAccessible.queryAccessibleInterface(header.header).text(QAccessible.Text.Name)
            self.assertEqual(named, header.text())
        return [header.text() for header in found]

    def test_about(self):
        self.assertEqual(self.headings(app_window.AboutPage([('Version', '1')])), [app_info.TITLE])

    def test_diagnostics(self):
        patched_config(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        log = error_log.ErrorLog(os.path.join(folder.name, 'errors.json'))
        page = app_window.DiagnosticsPage(error_log_source=lambda: log, dev_mode=True)
        page.refresh()
        sections = [diagnostics.section_title(title) for title, _rows in page.sections]
        self.assertGreater(len(sections), 1, 'control: the page has sections')
        self.assertEqual(self.headings(page), [recent_errors.tr(recent_errors.TITLE),
                                               event_counter_block.tr(event_counter_block.TITLE), *sections])


if __name__ == '__main__':
    unittest.main()
