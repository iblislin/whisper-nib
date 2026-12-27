# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#460: a heading over a section of a page is Fomantic's `ui dividing header`, never the label of a form
field. The pages 「診斷」 and 「關於」, with the block that only the developer mode has; the
suggested words of 「詞庫」 have a label instead (tests/test_dictionary_page.py). And a table of names and contents is its `ui definition table`.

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
from whispernib.config_review import Row  # noqa: E402
from whispernib.ui import app_window, event_counter_block, recent_errors  # noqa: E402
from whispernib.ui.review_dialog import IMPORT, ReviewDialog  # noqa: E402
from whispernib.ui.status_page import StatusPage  # noqa: E402
from whispernib.ui.stylesheet import ROLE  # noqa: E402
from whispernib.ui.updates_block import UpdatesBlock  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader  # noqa: E402
from whispernib.ui.widgets.table import Table  # noqa: E402


def diagnostics_page(case):
    """The page with its sections, in developer mode, over an error log of its own."""
    patched_config(case)
    folder = tempfile.TemporaryDirectory()
    case.addCleanup(folder.cleanup)
    log = error_log.ErrorLog(os.path.join(folder.name, 'errors.json'))
    page = app_window.DiagnosticsPage(error_log_source=lambda: log, dev_mode=True)
    page.refresh()
    return page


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
        page = diagnostics_page(self)
        sections = [diagnostics.section_title(title) for title, _rows in page.sections]
        self.assertGreater(len(sections), 1, 'control: the page has sections')
        self.assertEqual(self.headings(page), [recent_errors.tr(recent_errors.TITLE),
                                               event_counter_block.tr(event_counter_block.TITLE), *sections])


class TablesOfNames(unittest.TestCase):
    """A table whose first column names the row is Fomantic's `ui definition table`."""

    def setUp(self):
        themed(self)

    def tables(self, page):
        self.addCleanup(page.deleteLater)
        return page.findChildren(Table)

    def test_each_of_them(self):
        change = Row(('misc', 'save_recordings'), 20, 30, 99, expanded=True, checked=True)
        diagnosed = diagnostics_page(self)
        counted = diagnosed.event_counter.table         # its first column is a list of widgets, not of names
        for name, tables, count in (
                ('about', self.tables(app_window.AboutPage([('Version', '1')])), 1),
                ('updates', self.tables(UpdatesBlock([('Version', '1')])), 1),
                ('status', self.tables(StatusPage()), 2),
                ('view changes', self.tables(ReviewDialog([change], IMPORT, 'a.yaml')), 1),
                ('diagnostics', [t for t in self.tables(diagnosed) if t is not counted],
                 len(diagnosed.sections))):
            with self.subTest(name):
                self.assertEqual([t.definition for t in tables], [True] * count)
        self.assertFalse(counted.definition)


if __name__ == '__main__':
    unittest.main()
