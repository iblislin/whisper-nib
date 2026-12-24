# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Routing of the application's log records to the log file (#88): app_logging.configure, the
list of the application's loggers, a page-switch line end to end, and its wiring in main.py.

Fakes only: the stream is a StringIO and the page-switch clock is a list of readings, so no
test touches a real log file or a real clock. Every test removes the handler it added to the
root logger and resets the levels it set.

Run:  QT_QPA_PLATFORM=offscreen python tests/test_app_logging.py -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import logging
import os
import re
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from whisperwriter import app_logging  # noqa: E402
from whisperwriter.ui.app_window import PageSwitchTimer  # noqa: E402

AUDIO = 'whisperwriter.audio'
# Calls of the form getLogger('name'), getLogger("name") or getLogger(__name__).
GETLOGGER = re.compile(r"""getLogger\(\s*(?:(['"])(?P<name>[^'"]+)\1|(?P<module>__name__))\s*\)""")


def logger_names_in_source():
    """Every logger name the sources of the package ask for. __name__ stands for the dotted
    name of the module it is in (whisperwriter/ui/x.py -> whisperwriter.ui.x)."""
    found = set()
    package = os.path.join(SRC, 'whisperwriter')
    for dirpath, _dirs, files in os.walk(package):
        for file_name in files:
            if not file_name.endswith('.py'):
                continue
            path = os.path.join(dirpath, file_name)
            dotted = os.path.relpath(path, SRC)[:-len('.py')].replace(os.sep, '.')
            if dotted.endswith('.__init__'):
                dotted = dotted[:-len('.__init__')]
            with open(path, encoding='utf-8') as source:
                for match in GETLOGGER.finditer(source.read()):
                    found.add(match.group('name') or dotted)
    return found


class FakeClock:
    """Returns the given readings in order, one per call."""

    def __init__(self, *readings):
        self.readings = list(readings)

    def __call__(self):
        return self.readings.pop(0)


class FakeTabs(QObject):
    """The two members of the tab column that PageSwitchTimer uses."""
    switching = Signal(int)

    def __init__(self):
        super().__init__()
        self.pages = [QWidget(), QWidget()]
        self.titles = ['Status', 'Transcripts']

    def widget(self, index):
        return self.pages[index]

    def tabText(self, index):
        return self.titles[index]


class LogRouting(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger()
        # An earlier module in the same process may have run configure(): start from a module
        # with no handler of its own, and put that one back afterwards.
        self.saved_handler = app_logging._handler
        self.saved_was_attached = self.saved_handler in self.root.handlers
        if self.saved_was_attached:
            self.root.removeHandler(self.saved_handler)
        app_logging._handler = None
        self.handlers_before = list(self.root.handlers)
        self.root_level = self.root.level

    def tearDown(self):
        for handler in list(self.root.handlers):
            if handler not in self.handlers_before:
                self.root.removeHandler(handler)
        app_logging._handler = self.saved_handler
        if self.saved_was_attached:
            self.root.addHandler(self.saved_handler)
        self.root.setLevel(self.root_level)
        for name in app_logging.APP_LOGGERS:
            logging.getLogger(name).setLevel(logging.NOTSET)


class Scan(unittest.TestCase):
    """A new logger cannot be silently left out of APP_LOGGERS."""

    def test_the_scan_reads_the_sources(self):
        found = logger_names_in_source()
        self.assertGreaterEqual(len(found), 5, sorted(found))
        self.assertIn('app_window', found)
        self.assertIn(AUDIO, found)

    def test_every_app_logger_is_listed_except_the_audio_one(self):
        found = logger_names_in_source()
        unlisted = sorted(name for name in found
                          if name != AUDIO and name not in app_logging.APP_LOGGERS)
        self.assertEqual(unlisted, [], 'add these to APP_LOGGERS in app_logging.py')

    def test_the_audio_logger_keeps_its_own_handler_and_is_not_listed(self):
        self.assertNotIn(AUDIO, app_logging.APP_LOGGERS)


class Configure(LogRouting):
    def test_an_info_record_from_the_app_reaches_the_stream_with_exactly_its_message(self):
        stream = io.StringIO()
        app_logging.configure(stream)
        logging.getLogger('app_window').info("ui: page '%s' shown in %d ms", 'Status', 5)
        self.assertEqual(stream.getvalue(), "ui: page 'Status' shown in 5 ms\n")

    def test_an_info_record_from_a_library_is_dropped(self):
        stream = io.StringIO()
        app_logging.configure(stream)
        logging.getLogger('httpx').info('GET https://example.invalid/health')
        self.assertEqual(stream.getvalue(), '')

    def test_a_warning_from_a_library_is_written(self):
        stream = io.StringIO()
        app_logging.configure(stream)
        logging.getLogger('httpx').warning('connection refused')
        self.assertEqual(stream.getvalue(), 'connection refused\n')

    def test_the_root_logger_stays_at_warning(self):
        app_logging.configure(io.StringIO())
        self.assertEqual(logging.getLogger().level, logging.WARNING)

    def test_configuring_twice_adds_one_handler(self):
        before = len(self.root.handlers)
        first = app_logging.configure(io.StringIO())
        second = app_logging.configure(io.StringIO())
        self.assertIs(first, second)
        self.assertEqual(len(self.root.handlers), before + 1)

    def test_configuring_twice_writes_each_line_once(self):
        first, second = io.StringIO(), io.StringIO()
        app_logging.configure(first)
        app_logging.configure(second)
        logging.getLogger('app_window').info('once')
        self.assertEqual(second.getvalue(), 'once\n')
        self.assertEqual(first.getvalue(), '')

    def test_the_default_stream_is_the_stdout_at_the_time_of_the_call(self):
        stream = io.StringIO()
        with mock.patch.object(sys, 'stdout', stream):
            handler = app_logging.configure()
        self.assertIs(handler.stream, stream)

    def test_with_no_stdout_there_is_nothing_to_write_to(self):
        before = len(self.root.handlers)
        with mock.patch.object(sys, 'stdout', None):
            self.assertIsNone(app_logging.configure())
        self.assertEqual(len(self.root.handlers), before)


class PageSwitchLine(LogRouting):
    """The #88 line, end to end: PageSwitchTimer -> app_window logger -> the configured stream."""

    def test_a_slow_page_switch_is_written_as_the_app_line(self):
        app = QApplication.instance() or QApplication([])
        tabs = FakeTabs()
        stream = io.StringIO()
        app_logging.configure(stream)
        # begin at 10.00 s, first paint done at 10.25 s: 250 ms, over THRESHOLD_MS. The timer
        # is kept alive by its parent, the tab column.
        PageSwitchTimer(tabs, clock=FakeClock(10.0, 10.25))
        # an app that another test of this process built may still watch for pauses (#332)
        with mock.patch.object(logging.getLogger('pause_watch'), 'disabled', True):
            tabs.switching.emit(1)
            QApplication.sendEvent(tabs.widget(1), QEvent(QEvent.Type.Paint))
            for _ in range(3):
                app.processEvents()     # finish() runs from the event loop, after the paint
        self.assertEqual(stream.getvalue(),
                         "ui: page 'Transcripts' shown in 250 ms (first visit)\n")


class MainWiring(unittest.TestCase):
    """main.py sets logging up after the log is open and before the window is built, and the
    import stays below the single-instance claim (the fast path of #57)."""

    def test_main_py_configures_logging_after_the_log_is_open_and_before_the_window(self):
        with open(os.path.join(SRC, 'whisperwriter', 'main.py'), encoding='utf-8') as source:
            text = source.read()
        claim = text.index('_CLAIM = single_instance.claim_at_entry')
        imported = text.index('from whisperwriter import app_logging')
        opened = text.index('frozen_paths = app_paths.prepare_frozen_environment()')
        stamps = text.index('debug_trace.install_log_stamps()')
        configured = text.index('app_logging.configure()')
        window = text.index('application = WhisperWriterApp(')
        self.assertLess(claim, imported)
        self.assertLess(opened, stamps)
        self.assertLess(stamps, configured)
        self.assertLess(configured, window)
        self.assertEqual(text.count('app_logging.configure()'), 1)


if __name__ == '__main__':
    unittest.main()
