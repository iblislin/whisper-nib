# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The main window's pages are built once (#88): a page that was visited before creates no widget
when it is shown again. Every tab of the real AppWindow is visited once, then each tab is
revisited from another tab, and the widgets that appear during the revisit are checked. A
revisit that creates any widget fails, naming the tab and the classes it created.

The window is built as tools/tab_switch_probe.py builds it (synthetic data, a throwaway HOME,
offscreen), reusing the probe's helpers, so nothing of the machine's configuration is read.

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
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tab_switch_probe as probe  # noqa: E402  (build_window; probe.shared is readme_screenshot)

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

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
        theme.apply_theme(cls.app)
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
        cls.window = probe.build_window(cls.app, cls.scenes)
        cls.window.transcriptsRequested.connect(cls.build_transcripts_view)

    @classmethod
    def build_transcripts_view(cls):
        """What main.py does on the first visit of the 「逐字稿」 tab (#80): hand the page a real
        view over a real store, with one running and one waiting file, a failed one and a done
        one with cues, so the page the revisit checks is not empty."""
        from PySide6.QtCore import QObject, Signal
        from whisperwriter.transcripts import store as tstore
        from whisperwriter.ui.transcripts_view import TranscriptsView

        class Queue(QObject):
            queueChanged = Signal()
            jobProgress = Signal(str, float, float)
            jobFinished = Signal(str, str)
            engineNotice = Signal(str)

            def __init__(self, current, queued):
                super().__init__()
                self.current, self.queued = current, queued

            def current_id(self):
                return self.current

            def queued_ids(self):
                return list(self.queued)

            def phase(self):
                return 'transcribing'

            def remaining_s(self):
                return 90.0

            def cancel(self, tid):
                return True

            def resume(self, tid):
                return True

            def add(self, paths):
                return []

            def cancel_all(self):
                pass

        root = os.path.join(cls.root, 'transcripts')
        store = tstore.TranscriptStore(root=root)
        made = []
        for name in ('running.mp4', 'waiting.mp4', 'failed.mp4', 'done.mp4'):
            path = os.path.join(cls.root, name)
            with open(path, 'wb') as f:
                f.write(b'x' * 100)
            made.append(store.create(path, 60.0, 'model.bin', 'whisper.cpp'))
        store.append_cues(made[3].id, [tstore.TranscriptCue(1.0, 3.0, '第一句')], 3.0)
        store.set_status(made[2].id, tstore.FAILED)
        store.set_status(made[3].id, tstore.DONE)
        queue = Queue(made[0].id, [made[1].id])
        view = TranscriptsView(queue, store, lambda: None, lambda: None, lambda: None,
                               ffmpeg=lambda: None)
        cls.keep = (store, queue, view)
        cls.window.set_transcripts_view(view)

    @classmethod
    def tearDownClass(cls):
        from whisperwriter import i18n
        from whisperwriter.ui import theme
        for patch in cls.patches:
            patch.stop()
        cls.scenes.close()
        cls.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # unittest runs no event loop
        theme.remove_theme_helpers(cls.app)
        font, palette, sheet, style = cls.saved_app    # what apply_theme changed on the application
        cls.app.setStyleSheet(sheet)
        cls.app.setPalette(palette)
        cls.app.setFont(font)
        cls.app.setStyle(style)
        i18n.uninstall(cls.app)
        os.environ.clear()
        os.environ.update(cls.saved_env)
        shutil.rmtree(cls.root, ignore_errors=True)

    def settle(self):
        for _ in range(SETTLE_ROUNDS):
            self.app.processEvents()

    def switch(self, index):
        self.window.tabs.setCurrentIndex(index)
        self.settle()

    def created_by(self, action):
        """The widgets that exist after `action()` and did not exist before it."""
        before = set(QApplication.allWidgets())    # the wrappers are held, so ids cannot be reused
        action()
        return [w for w in QApplication.allWidgets() if w not in before]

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

    def test_every_page_revisit_creates_no_widget(self):
        tabs = self.window.tabs
        count = tabs.count()
        names = [tabs.tabText(i) for i in range(count)]
        self.assertGreater(count, 1)

        for index in range(count):      # the first visit of every tab, in order
            self.switch(index)
        view = self.window.transcripts_page.view
        self.assertIsNotNone(view, 'the 逐字稿 tab was visited but its page has no view')
        self.assertEqual(len(view._items), 2, 'the running and the waiting file should be rows')
        # the control: the 診斷 page has its 50 rows, so a revisit that rebuilt them would be seen
        table = self.window.diagnostics_page.errors.table
        self.assertEqual(self.error_count, 50)
        self.assertEqual(table.row_count(), 50, 'the 診斷 page should list the 50 synthetic errors')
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
