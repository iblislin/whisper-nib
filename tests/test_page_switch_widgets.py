# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The main window's pages are built once (#88): a page that was visited before creates no widget
when it is shown again. Every tab of the real AppWindow is visited once, then each tab is
revisited from another tab, and the widgets that appear during the revisit are checked. A
revisit that creates any widget fails, naming the tab and the classes it created.

The window is built as tools/tab_switch_probe.py builds it (synthetic data, a throwaway HOME,
offscreen), reusing the probe's helpers, so nothing of the machine's configuration is read.

Every page that lists data holds it at its cap (#110): the probe's `apply_full_data` gives 狀態 a
365-day heatmap and 500 token rates, 修正 a history of 100, 逐字稿 a queue of 10 and 100 past
transcripts, and 診斷 its 50 recent errors. An empty page hid a 0.5 s rebuild on every visit of
the 診斷 page (#88), so a page is never checked empty; the test first proves, page by page, that
each really holds the data it is meant to.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tests/test_page_switch_widgets.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import collections
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tab_switch_probe as probe  # noqa: E402  (build_window; probe.shared is readme_screenshot)
from shown_windows_support import ShownWindows  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import set_style, set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.ui.widgets.widget_lists import all_widgets  # noqa: E402

SETTLE_ROUNDS = 20   # processEvents passes after a switch, the same count the probe uses


class PagesAreBuiltOnce(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.saved_env = dict(os.environ)
        cls.root = tempfile.mkdtemp(prefix='page-switch-')
        probe.shared.isolate_environment(cls.root)
        os.environ['QT_SCALE_FACTOR'] = '1.0'
        os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(1.0, cls.root)

        import semantic_gap as gap
        from whisperwriter import error_log, i18n
        from whisperwriter.ui import theme
        cls.app = QApplication.instance() or QApplication(sys.argv)
        cls.saved_app = (cls.app.font(), cls.app.palette(), cls.app.styleSheet(),
                         cls.app.style().objectName())
        i18n.install('zh_TW', cls.app, [os.path.join(REPO, 'translations')])
        apply_theme_fresh(cls.app)
        cls.scenes = gap.Scenes()
        # the 診斷 page lists the process-wide error log; an earlier module's reports would make
        # it a different page from the one the test describes. It is a FULL list (50 entries, the
        # maintainer's shape, tracebacks of ~2,300 characters): the revisit of that page rebuilt
        # all its rows once, 0.5 s a visit, which an empty list never shows (#88)
        errors_path = os.path.join(cls.root, 'errors.json')
        cls.error_count = probe.place_errors('synthetic', errors_path)
        cls.patches = [*cls.scenes.patches(), mock.patch.object(
            error_log, '_default', error_log.ErrorLog(errors_path))]
        for patch in cls.patches:
            patch.start()
        # records every top-level window shown from the build on (#14): the main window itself is
        # the one that may be
        from whisperwriter.ui.app_window import AppWindow
        cls.shown = ShownWindows(allowed_types=(AppWindow,)).install()
        cls.window = probe.build_window(cls.app, cls.scenes)
        # the other pages' data, and the 逐字稿 view that main.py builds on the first visit (#80)
        cls.keep = probe.apply_full_data(cls.app, cls.window, cls.scenes, cls.root)

    @classmethod
    def tearDownClass(cls):
        from whisperwriter import i18n
        from whisperwriter.ui import theme
        cls.shown.remove()
        for patch in cls.patches:
            patch.stop()
        cls.scenes.close()
        cls.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # unittest runs no event loop
        theme.remove_theme_helpers(cls.app)
        font, palette, sheet, style = cls.saved_app    # what apply_theme changed on the application
        set_style_sheet(cls.app, sheet)
        cls.app.setPalette(palette)
        cls.app.setFont(font)
        set_style(cls.app, style)
        i18n.uninstall(cls.app)
        os.environ.clear()
        os.environ.update(cls.saved_env)
        shutil.rmtree(cls.root, ignore_errors=True)

    def settle(self):
        for _ in range(SETTLE_ROUNDS):
            self.app.processEvents()
        time.sleep(0.02)        # the heatmap's data comes from a worker thread
        for _ in range(SETTLE_ROUNDS):
            self.app.processEvents()

    def switch(self, index):
        self.window.tabs.setCurrentIndex(index)
        self.settle()

    def created_by(self, action):
        """The widgets that exist after `action()` and did not exist before it."""
        before = set(all_widgets())    # the wrappers are held, so ids cannot be reused
        action()
        return [w for w in all_widgets() if w not in before]

    def test_the_check_sees_a_widget_made_during_the_action(self):
        """The instrument's control: a widget created inside the action must be reported, or a
        clean revisit below proves nothing."""
        from PySide6.QtWidgets import QLabel
        made = []
        created = self.created_by(lambda: made.append(QLabel(self.window)))
        self.assertTrue(any(type(w).__name__ == 'QLabel' for w in created),
                        'a QLabel made inside the action was not reported: the check cannot see')
        made[0].deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def visit_all(self):
        tabs = self.window.tabs
        for index in range(tabs.count()):      # the first visit of every tab, in order
            self.switch(index)

    def test_every_page_that_lists_data_holds_it_at_its_cap(self):
        """The control of the revisit check below: a page that held nothing would pass it for
        free, as the 診斷 page did while it was empty (#88). One assertion per page."""
        self.visit_all()
        self.assertEqual(self.error_count, 50)
        self.assertEqual(probe.full_data_report(self.window), {
            '狀態 heatmap days': probe.HEATMAP_DAYS,
            '狀態 chart points': probe.TOKEN_RATES,
            '修正 history rows': probe.HISTORY_ENTRIES,
            '逐字稿 queue items': probe.QUEUED_TRANSCRIPTS,
            '逐字稿 past rows': probe.PAST_TRANSCRIPTS,
            '逐字稿 programs': len(probe.PROGRAM_NAMES),
            '詞庫 rows': probe.DICTIONARY_ROWS,
            '診斷 errors': 50})

    def test_the_diagnostics_page_holds_the_cursor_trace_switch(self):
        """#120: the 診斷 page carries the 「記錄滑鼠游標」 switch (built once, off), so the revisit
        check below covers it: a revisit that rebuilt the block would be reported there."""
        self.visit_all()
        block = self.window.diagnostics_page.cursor_trace
        self.assertFalse(block.toggle.isChecked())
        self.assertTrue(block.toggle.isVisibleTo(self.window.diagnostics_page))
        self.assertTrue(block.open_button.isVisibleTo(self.window.diagnostics_page))

    def test_the_check_is_not_fooled_by_an_empty_page(self):
        """The control of the control: a page with no data reports zero, so the test above fails
        for it (a fresh window that nobody filled)."""
        from whisperwriter.ui.app_window import AppWindow
        empty = AppWindow()
        self.scenes.keep.append(empty)
        report = probe.full_data_report(empty)
        self.assertEqual(report['診斷 errors'], 0)
        self.assertEqual(report['逐字稿 past rows'], 0)
        self.assertEqual(report['狀態 chart points'], 0)

    def test_no_page_shows_a_stray_window_when_built_or_revisited(self):
        """A widget without a parent that is shown, even for one frame, is a window with a native
        title bar on Windows (#14: the 逐字稿 table showed one per cell on every rebuild). The
        recorder has been on since the window was built and filled, so the builds are checked
        too; every page is visited, then revisited from another one."""
        tabs = self.window.tabs
        self.visit_all()
        for index in range(tabs.count()):
            self.switch(0 if index else 1)
            self.switch(index)
        self.assertEqual(self.shown.seen, [], self.shown.report())

    def test_every_page_revisit_creates_no_widget(self):
        tabs = self.window.tabs
        count = tabs.count()
        names = [tabs.tabText(i) for i in range(count)]
        self.assertGreater(count, 1)
        self.visit_all()
        self.assertIsNotNone(self.window.transcripts_page.view,
                             'the 逐字稿 tab was visited but its page has no view')
        report = probe.full_data_report(self.window)
        self.assertEqual(report['診斷 errors'], 50, f'a page is not full: {report}')
        self.assertEqual(report['逐字稿 past rows'], probe.PAST_TRANSCRIPTS, f'{report}')
        self.assertEqual(report['修正 history rows'], probe.HISTORY_ENTRIES, f'{report}')
        self.assertEqual(report['狀態 heatmap days'], probe.HEATMAP_DAYS, f'{report}')
        for index in range(count):
            self.switch(0 if index else 1)      # another tab, so that the page is revisited
            created = self.created_by(lambda i=index: self.switch(i))
            classes = collections.Counter(type(w).__name__ for w in created)
            with self.subTest(tab=names[index]):
                self.assertEqual(
                    len(created), 0,
                    f'revisiting tab {index} {names[index]!r} built widgets: '
                    + ', '.join(f'{name} x{n}' for name, n in sorted(classes.items())))


if __name__ == '__main__':
    unittest.main()
