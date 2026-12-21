# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The mouse-cursor trace (#120, src/whisperwriter/cursor_trace.py, docs/debug-cursor-trace.md).

Offscreen Qt with a REAL pointer position (QCursor.setPos works on the offscreen platform) and
real widgets, so what the trace writes is what a person's run would write; the Windows layer is a
fake of `CtypesApi`, which is how its logic is tested on Linux. Every file is in a temporary
folder.

- lines are written only when something CHANGED (state, then rounded position, then nothing);
- the Qt events of the watched kinds are written, others are not;
- the Windows part: cursor names by comparing handles, the window under the pointer, redaction
  of other processes' windows, capture, child windows of the main window, and `CtypesApi`
  itself run against a fake DLL;
- rotation and the size cap;
- no personal content: other-process titles and classes, widget texts and tooltips;
- the 10-minute auto-off and the removal of the event filter;
- the 診斷 page's switch, and `--trace-cursor` in main.py;
- the zh-TW wording.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_cursor_trace
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes
import glob
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLabel, QPushButton, QVBoxLayout, QWidget)

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import cursor_trace  # noqa: E402
from whisperwriter.ui import app_window  # noqa: E402
from whisperwriter.ui.cursor_trace_block import CursorTraceBlock  # noqa: E402
from test_theme import themed  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402
from wait_support import assert_within  # noqa: E402

SECRET_TEXT = 'SECRET TRANSCRIPT TEXT'
SECRET_TIP = 'SECRET TOOLTIP'
SECRET_TITLE = 'Secret Quarterly Report.docx'
SECRET_CLASS = 'SecretEditorClass'


class FakeClock:
    """Steps a hundredth of a second per reading, so every line has its own time."""

    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        self.now += 0.01
        return self.now


class FakeApi:
    """A fake `CtypesApi`: what the Win32 calls would answer, set by the test."""
    PID = 4242
    OTHER_PID = 777

    def __init__(self):
        self.showing = True
        self.hcursor = self.handle('ARROW')
        self.point = (10, 10)
        self.at = 0                    # the HWND under the pointer
        self.captured = 0
        self.windows = {}              # hwnd -> (pid, class, text)
        self.children = {}             # hwnd -> [child hwnd]
        self.children_asked = []

    @staticmethod
    def handle(name):
        return 0x1000 + dict(cursor_trace.STANDARD_CURSORS)[name]

    def get_cursor_info(self):
        return (self.showing, self.hcursor, self.point)

    def load_standard_cursor(self, resource_id):
        return 0x1000 + resource_id

    def window_from_point(self, x, y):
        return self.at

    def class_name(self, hwnd):
        return self.windows[hwnd][1]

    def window_text(self, hwnd):
        return self.windows[hwnd][2]

    def window_pid(self, hwnd):
        return self.windows[hwnd][0]

    def current_pid(self):
        return self.PID

    def get_capture(self):
        return self.captured

    def child_windows(self, hwnd):
        self.children_asked.append(hwnd)
        return self.children.get(hwnd, [])


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.clock = FakeClock()
        self.window = QWidget()
        self.window.setObjectName('main')
        layout = QVBoxLayout(self.window)
        self.button = QPushButton('Add')
        self.button.setObjectName('add')
        self.button.setCursor(Qt.PointingHandCursor)
        self.label = QLabel(SECRET_TEXT)
        self.label.setObjectName('plain')
        self.label.setToolTip(SECRET_TIP)
        layout.addWidget(self.button)
        layout.addWidget(self.label)
        self.window.resize(400, 300)
        self.window.move(60, 60)
        self.window.show()
        self.addCleanup(lambda: APP.sendPostedEvents(None, QEvent.Type.DeferredDelete))
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        APP.processEvents()
        self.tracers = []

    def tracer(self, **options):
        options.setdefault('folder', self.dir.name)
        options.setdefault('win', None)
        options.setdefault('clock', self.clock)
        tracer = cursor_trace.CursorTracer(**options)
        self.tracers.append(tracer)
        self.addCleanup(tracer.stop, 'test over')
        return tracer

    def put_pointer(self, widget, x=6, y=6):
        """The pointer at (x, y) inside `widget`, on a global x and y that are multiples of the
        position step, so that a move of one pixel stays in the same rounded cell."""
        point = widget.mapToGlobal(QPoint(x, y))
        step = cursor_trace.POSITION_STEP
        point = QPoint(point.x() // step * step, point.y() // step * step)
        QCursor.setPos(point)
        APP.processEvents()
        self.assertEqual(QCursor.pos(), point, 'the offscreen pointer did not move')
        self.assertIs(QApplication.widgetAt(point), widget, 'the pointer is not over the widget')
        return point

    def lines(self, tracer):
        with open(tracer.path, encoding='utf-8') as source:
            return source.read().splitlines()

    def changes(self, tracer):
        """The state (S) and position (P) lines: what the trace says changed. A real pointer move
        also makes Qt send Enter / Leave, which are E lines of their own (WatchedEvents)."""
        return [line for line in self.lines(tracer) if ' S ' in line or ' P ' in line]

    def text(self, tracer):
        with open(tracer.path, encoding='utf-8') as source:
            return source.read()


class WritesOnlyChanges(Base):
    def test_a_line_is_written_only_when_something_changed(self):
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        lines = self.lines(tracer)
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(lines[0].startswith('# cursor trace '), lines[0])
        self.assertIn(' S pos=', lines[1])
        tracer.sample()
        tracer.sample()
        self.assertEqual(len(self.lines(tracer)), 2, 'an unchanged state wrote a line')

    def test_a_move_inside_the_rounding_step_writes_nothing_a_bigger_one_a_short_line(self):
        point = self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        QCursor.setPos(point + QPoint(1, 1))
        APP.processEvents()
        tracer.sample()
        self.assertEqual(len(self.changes(tracer)), 1, 'a one-pixel move wrote a line')
        QCursor.setPos(point + QPoint(9, 7))
        APP.processEvents()
        tracer.sample()
        changes = self.changes(tracer)
        self.assertEqual(len(changes), 2, changes)
        self.assertRegex(changes[1], r'^\d\d:\d\d:\d\d\.\d{3} P \d+,\d+$')

    def test_another_widget_under_the_pointer_is_a_full_line_with_its_chain_and_cursor(self):
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        self.put_pointer(self.label)
        tracer.sample()
        first, second = self.changes(tracer)[:2]
        self.assertIn('under=QPushButton#add < QWidget#main', first)
        self.assertIn('cur=PointingHandCursor set=1', first)
        self.assertIn('under=QLabel#plain < QWidget#main', second)
        self.assertIn('cur=ArrowCursor set=0', second)
        self.assertIn('override=-', second)
        self.assertIn('win=QWidget#main Window|', second)
        self.assertIn('vis=1', second)

    def test_the_pointer_over_no_widget_says_so(self):
        QCursor.setPos(QPoint(1500, 1500))
        APP.processEvents()
        tracer = self.tracer()
        tracer.start()
        self.assertIn('under=- | cur=- | override=- | win=-', self.lines(tracer)[1])

    def test_an_override_cursor_is_written(self):
        self.put_pointer(self.label)
        tracer = self.tracer()
        tracer.start()
        QApplication.setOverrideCursor(QCursor(Qt.SizeVerCursor))
        self.addCleanup(QApplication.restoreOverrideCursor)
        tracer.sample()
        self.assertIn('override=SizeVerCursor', self.lines(tracer)[-1])

    def test_a_visible_top_level_widget_is_listed_and_its_going_is_a_change(self):
        self.put_pointer(self.label)
        tracer = self.tracer()
        tracer.start()
        self.assertIn('QWidget#main 400x300 Window|', self.changes(tracer)[0].split('tops=')[1])
        stray = QWidget()
        stray.setObjectName('stray')
        stray.resize(30, 20)
        stray.move(900, 900)
        stray.show()
        self.addCleanup(stray.deleteLater)
        APP.processEvents()
        tracer.sample()
        listed = self.changes(tracer)[-1]
        self.assertIn('QWidget#stray 30x20', listed)
        stray.hide()
        APP.processEvents()
        tracer.sample()
        gone = self.changes(tracer)[-1]
        self.assertIn(' S pos=', gone)
        self.assertNotIn('stray', gone)

    def test_the_timer_samples_without_any_event(self):
        point = self.put_pointer(self.label)
        tracer = self.tracer(sample_ms=10)
        tracer.start()
        QCursor.setPos(point + QPoint(40, 0))
        assert_within(self, lambda: len(self.changes(tracer)) >= 2,
                      'the sample timer to write the pointer move without any event')
        self.assertGreaterEqual(len(self.changes(tracer)), 2, self.lines(tracer))


class WatchedEvents(Base):
    def test_a_watched_event_is_written_with_its_receiver_and_never_consumed(self):
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        for kind, name in ((QEvent.Enter, 'Enter'), (QEvent.Leave, 'Leave'),
                           (QEvent.CursorChange, 'CursorChange'),
                           (QEvent.HoverEnter, 'HoverEnter')):
            before = len(self.lines(tracer))
            self.assertFalse(tracer.eventFilter(self.button, QEvent(kind)))
            lines = self.lines(tracer)
            self.assertEqual(len(lines), before + 1, f'{name}: {lines[before:]}')
            self.assertRegex(lines[-1], rf'^\S+ E {name} QPushButton#add$')

    def test_an_enter_sent_to_the_application_is_written_while_the_trace_is_on(self):
        """The positive control of the auto-off test, whose last step is an Enter that is NOT
        written once the trace is off: it only shows something if the same Enter, sent the same
        way through the application, IS written while the filter is installed."""
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        before = len(self.lines(tracer))
        QApplication.sendEvent(self.button, QEvent(QEvent.Enter))
        self.assertEqual(len(self.lines(tracer)), before + 1, self.lines(tracer)[before:])

    def test_other_events_are_not_written(self):
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        for kind in (QEvent.MouseMove, QEvent.Paint, QEvent.Resize, QEvent.HoverMove):
            tracer.eventFilter(self.button, QEvent(kind))
        self.assertEqual(len(self.lines(tracer)), 2)

    def test_an_event_that_changes_the_state_also_samples_it_at_once(self):
        self.put_pointer(self.button)
        tracer = self.tracer(sample_ms=60_000)        # the timer cannot be what wrote the line
        tracer.start()
        self.button.setCursor(Qt.SizeHorCursor)       # Qt sends CursorChange to the button
        APP.processEvents()
        lines = self.lines(tracer)
        self.assertTrue(any(' E CursorChange QPushButton#add' in line for line in lines), lines)
        self.assertIn('cur=SizeHorCursor set=1', self.changes(tracer)[-1])
        self.assertIn('cur=PointingHandCursor set=1', self.changes(tracer)[0])

    def test_the_filter_is_on_the_application_while_the_trace_is_on(self):
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        before = len(self.lines(tracer))
        QApplication.sendEvent(self.button, QEvent(QEvent.Enter))
        self.assertGreater(len(self.lines(tracer)), before)


class WindowsPart(Base):
    def probe(self, api=None):
        return cursor_trace.Win32Probe(api or FakeApi())

    def test_the_cursor_is_named_by_comparing_with_the_standard_ones(self):
        api = FakeApi()
        probe = self.probe(api)
        for name, _resource in cursor_trace.STANDARD_CURSORS:
            self.assertEqual(probe.cursor_name(api.handle(name)), name)
        self.assertEqual(probe.cursor_name(0xABCDEF), 'other(0xabcdef)')
        self.assertEqual(probe.cursor_name(0), 'none')
        self.assertEqual(probe.cursor_name(api.handle('ARROW'), showing=False), 'hidden')
        for name in ('ARROW', 'SIZEWE', 'SIZENS', 'SIZENWSE', 'SIZENESW', 'SIZEALL', 'HAND',
                     'IBEAM', 'WAIT'):
            self.assertIn(name, dict(cursor_trace.STANDARD_CURSORS))

    def test_the_window_under_the_pointer_is_described_for_our_own_process(self):
        api = FakeApi()
        api.windows[0x10] = (api.PID, 'Qt673QWindowIcon', 'WhisperNib')
        api.at = 0x10
        api.hcursor = api.handle('SIZEWE')
        text = self.probe(api).read()
        self.assertIn('cursor=SIZEWE', text)
        self.assertIn("under=(hwnd 0x10 ours cls=Qt673QWindowIcon title='WhisperNib')", text)
        self.assertIn('capture=(none)', text)
        self.assertIn('children=n/a', text)

    def test_a_window_of_another_process_is_other_process_with_no_class_and_no_title(self):
        api = FakeApi()
        api.windows[0x20] = (api.OTHER_PID, SECRET_CLASS, SECRET_TITLE)
        api.at = 0x20
        text = self.probe(api).read()
        self.assertIn('under=(hwnd 0x20 other-process)', text)
        self.assertNotIn('Secret', text)

    def test_the_capture_and_the_children_of_the_main_window(self):
        api = FakeApi()
        api.windows.update({
            0x30: (api.PID, 'Qt673QWindowIcon', 'main'),
            0x31: (api.PID, 'Qt673QWindowIcon', ''),
            0x32: (api.PID, 'Edit', ''),
            0x33: (api.OTHER_PID, SECRET_CLASS, SECRET_TITLE)})
        api.captured = 0x31
        api.children[0x30] = [0x31, 0x32, 0x33]
        text = self.probe(api).read(main_hwnd=0x30)
        self.assertIn("capture=(hwnd 0x31 ours cls=Qt673QWindowIcon title='')", text)
        self.assertIn('children=3 [Edit*1 Qt673QWindowIcon*1 other-process*1]', text)
        self.assertNotIn('Secret', text)

    def test_an_unreadable_cursor_is_said_not_raised(self):
        api = FakeApi()
        api.get_cursor_info = lambda: None
        self.assertEqual(self.probe(api).read(), 'cursor=unreadable')

    def test_the_trace_shows_the_mismatch_between_qt_and_windows(self):
        """Qt still believes the same widget and the same arrow; Windows now shows a resize
        cursor: the trace gets a new full line, and it is the only thing that changed."""
        api = FakeApi()
        api.windows[0x40] = (api.PID, 'Qt673QWindowIcon', 'WhisperNib')
        api.at = 0x40
        self.put_pointer(self.label)
        tracer = self.tracer(win=self.probe(api))
        tracer.start()
        api.hcursor = api.handle('SIZEWE')
        tracer.sample()
        first, second = self.lines(tracer)[1:3]
        self.assertIn('cursor=ARROW', first)
        self.assertIn('cursor=SIZEWE', second)
        self.assertEqual(first.split('native=')[0].split(' S ')[1].split(' | ')[1:],
                         second.split('native=')[0].split(' S ')[1].split(' | ')[1:])
        self.assertIn('native=yes', self.lines(tracer)[0])

    def test_the_main_windows_children_are_counted_through_its_window_handle(self):
        class AppWindow(QWidget):
            pass
        main = AppWindow()
        main.resize(40, 30)
        main.move(600, 500)
        main.show()
        self.addCleanup(main.deleteLater)
        APP.processEvents()
        api = FakeApi()
        self.put_pointer(self.label)
        tracer = self.tracer(win=self.probe(api))
        tracer.start()
        self.assertEqual(api.children_asked, [int(main.windowHandle().winId())])

    def test_there_is_no_native_part_off_windows(self):
        self.put_pointer(self.label)
        tracer = self.tracer(win=cursor_trace._AUTO)
        with mock.patch.object(sys, 'platform', 'linux'):
            tracer.start()
        self.assertNotIn('native=', self.lines(tracer)[1])
        self.assertIn('native=no', self.lines(tracer)[0])

    def test_the_ctypes_layer_calls_the_win32_functions_it_names(self):
        """`CtypesApi` run on Linux against a fake DLL: its structures, buffers and callback
        are really built, so a typo in them fails here and not on somebody's Windows 11."""
        user32, kernel32 = mock.MagicMock(), mock.MagicMock()

        def get_cursor_info(reference):
            info = reference._obj
            info.flags, info.hCursor = 1, 0x55
            info.ptScreenPos.x, info.ptScreenPos.y = 120, 340
            return 1
        user32.GetCursorInfo.side_effect = get_cursor_info
        user32.LoadCursorW.side_effect = lambda _instance, resource: 0x1000 + resource.value
        user32.WindowFromPoint.return_value = 0x77

        def get_class_name(hwnd, buffer, size):
            buffer.value = f'cls{hwnd}'
            return len(buffer.value)
        user32.GetClassNameW.side_effect = get_class_name

        def get_text(hwnd, buffer, size):
            buffer.value = 'a title'
            return len(buffer.value)
        user32.GetWindowTextW.side_effect = get_text

        def get_pid(hwnd, reference):
            reference._obj.value = 99
            return 1
        user32.GetWindowThreadProcessId.side_effect = get_pid
        user32.GetCapture.return_value = 0x88
        kernel32.GetCurrentProcessId.return_value = 99

        def enum_children(hwnd, callback, lparam):
            for child in (5, 6):
                callback(child, 0)
            return 1
        user32.EnumChildWindows.side_effect = enum_children
        api = cursor_trace.CtypesApi(dll=types.SimpleNamespace(user32=user32, kernel32=kernel32))
        self.assertEqual(api.get_cursor_info(), (True, 0x55, (120, 340)))
        self.assertEqual(api.load_standard_cursor(32644), 0x1000 + 32644)
        self.assertEqual(api.window_from_point(120, 340), 0x77)
        self.assertEqual(api.class_name(0x77), f'cls{0x77}')
        self.assertEqual(api.window_text(0x77), 'a title')
        self.assertEqual(api.window_pid(0x77), 99)
        self.assertEqual(api.current_pid(), 99)
        self.assertEqual(api.get_capture(), 0x88)
        self.assertEqual(api.child_windows(0x77), [5, 6])
        text = cursor_trace.Win32Probe(api).read(main_hwnd=0x77)
        self.assertIn('cursor=other(0x55)', text)
        self.assertIn("under=(hwnd 0x77 ours cls=cls119 title='a title')", text)
        self.assertIn('children=2 [cls5*1 cls6*1]', text)


class RotationAndSize(Base):
    def test_the_file_rotates_and_never_holds_more_than_the_cap(self):
        log = cursor_trace.TraceLog(self.dir.name, max_bytes=2000, backups=1)
        for number in range(600):
            log.write(f'{number:04d} ' + 'x' * 70)
        log.close()
        files = sorted(glob.glob(os.path.join(self.dir.name, 'cursor-trace.log*')))
        self.assertEqual([os.path.basename(f) for f in files],
                         ['cursor-trace.log', 'cursor-trace.log.1'])
        for path in files:
            self.assertLessEqual(os.path.getsize(path), 2000, path)
        with open(files[0], encoding='utf-8') as source:
            self.assertIn('0599', source.read())

    def test_the_tracer_hands_its_limits_to_the_file(self):
        tracer = self.tracer(max_bytes=1500, backups=1)
        tracer.start()
        point = self.put_pointer(self.button)
        for step in range(300):
            QCursor.setPos(point + QPoint(step * 8 % 100, 0))
            tracer.sample()
        tracer.stop()
        sizes = [os.path.getsize(f) for f in glob.glob(os.path.join(self.dir.name, 'cursor-trace.log*'))]
        self.assertEqual(len(sizes), 2, sizes)
        self.assertTrue(all(size <= 1500 for size in sizes), sizes)

    def test_the_real_limits_are_about_two_megabytes_in_all(self):
        self.assertLessEqual(cursor_trace.LOG_MAX_BYTES * (cursor_trace.LOG_BACKUPS + 1),
                             2 * 1024 * 1024)
        self.assertEqual(cursor_trace.LOG_FILE, 'cursor-trace.log')

    def test_a_folder_that_cannot_be_made_disables_the_file_and_nothing_else(self):
        blocker = os.path.join(self.dir.name, 'file')
        with open(blocker, 'w'):
            pass
        tracer = self.tracer(folder=os.path.join(blocker, 'logs'))
        tracer.start()
        self.assertTrue(tracer.active)
        self.assertIsNotNone(tracer.error)
        tracer.sample()                        # writes nowhere, raises nothing
        tracer.stop()


class NoPersonalContent(Base):
    def test_no_text_no_tooltip_and_no_title_of_another_process_reaches_the_file(self):
        api = FakeApi()
        api.windows[0x50] = (api.OTHER_PID, SECRET_CLASS, SECRET_TITLE)
        api.windows[0x51] = (api.PID, 'Qt673QWindowIcon', 'WhisperNib')
        api.at = 0x50
        self.put_pointer(self.label)
        tracer = self.tracer(win=cursor_trace.Win32Probe(api))
        tracer.start()
        api.at = 0x51
        tracer.sample()
        api.at = 0x50
        api.captured = 0x50
        tracer.sample()
        tracer.eventFilter(self.label, QEvent(QEvent.Enter))
        tracer.stop()
        text = self.text(tracer)
        # the controls: the same file does hold the widget, the redaction and our own title
        self.assertIn('QLabel#plain', text)
        self.assertIn('other-process', text)
        self.assertIn("title='WhisperNib'", text)
        for secret in (SECRET_TEXT, SECRET_TIP, SECRET_TITLE, SECRET_CLASS, 'Secret', 'SECRET'):
            self.assertNotIn(secret, text)
        self.assertNotIn(self.dir.name, text)      # no path either

    def test_a_long_or_multi_line_title_of_our_own_window_is_cut_to_one_short_line(self):
        api = FakeApi()
        api.windows[0x60] = (api.PID, 'Qt', 'line one\nline two ' + 'z' * 500)
        api.at = 0x60
        text = cursor_trace.Win32Probe(api).read()
        self.assertNotIn('\n', text)
        self.assertLess(len(text), 400)


class SwitchesItselfOff(Base):
    def test_it_is_off_until_started_and_makes_nothing_before(self):
        tracer = self.tracer()
        self.assertFalse(tracer.active)
        self.assertEqual(os.listdir(self.dir.name), [])
        self.assertEqual(cursor_trace.AUTO_OFF_MS, 10 * 60 * 1000)
        self.assertEqual(tracer.timeout_ms, 600_000)
        self.assertEqual(cursor_trace.SAMPLE_MS, 100)

    def test_the_timers_follow_the_documented_limits(self):
        tracer = self.tracer()
        tracer.start()
        self.assertEqual(tracer._sample_timer.interval(), 100)
        self.assertEqual(tracer._off_timer.interval(), 600_000)
        self.assertTrue(tracer._off_timer.isSingleShot())
        self.assertTrue(tracer._off_timer.isActive())

    def test_after_the_timeout_it_is_off_and_the_filter_is_gone(self):
        self.put_pointer(self.button)
        seen = []
        tracer = self.tracer(timeout_ms=40, sample_ms=10)
        tracer.activeChanged.connect(seen.append)
        tracer.start()
        self.assertTrue(tracer.active)
        with mock.patch.object(APP, 'removeEventFilter', wraps=APP.removeEventFilter) as removed:
            assert_within(self, lambda: not tracer.active, 'the 40 ms auto-off to switch the trace off')
        removed.assert_called_once_with(tracer)      # the auto-off took the filter off the application
        self.assertFalse(tracer.active)
        self.assertEqual(seen, [True, False])
        lines = self.lines(tracer)
        self.assertEqual(lines[-1], '# stopped: auto-off')
        # the filter: an Enter that reaches the application now writes nothing
        before = len(lines)
        QApplication.sendEvent(self.button, QEvent(QEvent.Enter))
        # An absence: sendEvent is synchronous, so the wait only gives a leftover timer or a
        # still-installed filter the chance to write. The positive control is
        # WatchedEvents.test_an_enter_sent_to_the_application_is_written_while_the_trace_is_on.
        QTest.qWait(60)
        self.assertEqual(len(self.lines(tracer)), before)
        # and nothing is left running: no timer, no open file
        self.assertFalse(tracer._sample_timer.isActive())
        self.assertFalse(tracer._off_timer.isActive())

    def test_stopping_by_hand_removes_the_filter_and_a_second_start_begins_again(self):
        self.put_pointer(self.button)
        tracer = self.tracer()
        tracer.start()
        tracer.start()                                  # a second start while on does nothing
        self.assertEqual(sum(line.startswith('# cursor trace') for line in self.lines(tracer)), 1)
        with mock.patch.object(APP, 'removeEventFilter', wraps=APP.removeEventFilter) as removed:
            tracer.stop('switched off')
        removed.assert_called_once_with(tracer)
        tracer.stop()                                   # idempotent
        self.assertEqual(self.lines(tracer)[-1], '# stopped: switched off')
        tracer.start()
        self.assertEqual(sum(line.startswith('# cursor trace') for line in self.lines(tracer)), 2)

    def test_the_command_line_flag(self):
        self.assertTrue(cursor_trace.requested(['--trace-cursor']))
        self.assertTrue(cursor_trace.requested(['--debug-trace', '--trace-cursor']))
        self.assertFalse(cursor_trace.requested([]))
        self.assertFalse(cursor_trace.requested(['--trace-cursors', '--debug-trace']))

    def test_main_starts_the_trace_only_when_asked(self):
        from whisperwriter import main
        tracer = mock.MagicMock(path='/x/cursor-trace.log')
        quits = []
        signal = types.SimpleNamespace(connect=quits.append)
        host = types.SimpleNamespace(app=types.SimpleNamespace(aboutToQuit=signal))
        with mock.patch.object(cursor_trace, 'default', return_value=tracer):
            self.assertIsNone(main._start_cursor_trace_if_asked(host, ['--debug-trace']))
            tracer.start.assert_not_called()
            self.assertIs(main._start_cursor_trace_if_asked(host, ['--trace-cursor']), tracer)
        tracer.start.assert_called_once_with()
        self.assertEqual(len(quits), 1)
        quits[0]()
        tracer.stop.assert_called_once_with('exit')

    def test_a_failure_to_start_never_stops_the_program(self):
        from whisperwriter import main
        tracer = mock.MagicMock()
        tracer.start.side_effect = OSError('no')
        with mock.patch.object(cursor_trace, 'default', return_value=tracer):
            self.assertIsNone(main._start_cursor_trace_if_asked(types.SimpleNamespace(), ['--trace-cursor']))

    def test_main_is_wired_to_call_it_before_run(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as source:
            text = source.read()
        self.assertLess(text.index('_start_cursor_trace_if_asked(application)'),
                        text.index('application.run()'))


class PageSwitch(Base):
    def setUp(self):
        themed(self)        # before any widget: fomantic_qt.configure() refuses a later call
        patched_config(self)
        super().setUp()

    def page(self, tracer, opened=None):
        page = app_window.DiagnosticsPage(
            error_log_source=lambda: mock.MagicMock(entries=lambda: []), dev_mode=False,
            cursor_tracer=tracer)
        if opened is not None:
            page.set_log_folder_opener(lambda: opened.append(True))
        self.addCleanup(page.deleteLater)
        return page

    def test_the_switch_is_on_the_page_even_without_dev_mode_and_off(self):
        page = self.page(self.tracer())
        block = page.cursor_trace
        self.assertIsInstance(block, CursorTraceBlock)
        self.assertFalse(block.toggle.isChecked())
        self.assertEqual(block.toggle.text(), 'Record the mouse cursor (for debugging)')
        self.assertIsNone(page.errors.trigger_button)        # the dev menu really is off

    def test_turning_it_on_and_off_starts_and_stops_the_trace(self):
        tracer = self.tracer()
        block = self.page(tracer).cursor_trace
        block.toggle.setChecked(True)
        self.assertTrue(tracer.active)
        block.toggle.setChecked(False)
        self.assertFalse(tracer.active)
        self.assertEqual(self.lines(tracer)[-1], '# stopped: switched off')

    def test_the_switch_follows_a_trace_the_command_line_began_and_the_auto_off(self):
        tracer = self.tracer(timeout_ms=40)
        block = self.page(tracer).cursor_trace
        tracer.start()
        self.assertTrue(block.toggle.isChecked())
        self.assertEqual(sum(line.startswith('# cursor trace') for line in self.lines(tracer)), 1,
                         'following the tracer started it a second time')
        assert_within(self, lambda: not tracer.active and not block.toggle.isChecked(),
                      'the 40 ms auto-off to switch the trace off and the page switch with it')
        self.assertFalse(tracer.active)
        self.assertFalse(block.toggle.isChecked())

    def test_the_folder_button_opens_the_log_folder_of_the_page(self):
        opened = []
        page = self.page(self.tracer(), opened)
        page.cursor_trace.open_button.click()
        self.assertEqual(opened, [True])
        self.assertEqual(page.cursor_trace.open_button.text(), 'Open the log folder')

    def test_what_it_records_is_the_tooltip_of_the_switch_and_the_button(self):
        """#237: no paragraph between them; the words are a tooltip (a Fomantic popup)."""
        from PySide6.QtWidgets import QLabel
        from whisperwriter.ui import cursor_trace_block as module
        block = self.page(self.tracer()).cursor_trace
        for widget in (block.toggle, block.open_button):
            self.assertIn('cursor-trace.log', widget.toolTip())
            self.assertEqual(widget.toolTip(), module.tr(module.NOTE))
        self.assertEqual([w for w in block.findChildren(QLabel) if 'cursor-trace.log' in w.text()],
                         [], 'a paragraph of the note is still on the page')

    def test_a_refresh_creates_no_widget(self):
        from whisperwriter.ui.widgets.widget_lists import all_widgets
        page = self.page(self.tracer())
        page.refresh()
        before = set(all_widgets())
        page.refresh()
        page.refresh()
        self.assertEqual([w for w in all_widgets() if w not in before], [])


class Wording(unittest.TestCase):
    def test_zh_tw(self):
        from i18n_support import back_to_source, use_language
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        from whisperwriter.ui import cursor_trace_block as block
        self.assertEqual(block.tr(block.SWITCH), '記錄滑鼠游標（除錯用）')
        self.assertEqual(block.tr(block.OPEN_FOLDER), '打開記錄檔所在資料夾')
        note = block.tr(block.NOTE)
        self.assertIn('10 分鐘', note)
        self.assertIn('cursor-trace.log', note)
        self.assertNotEqual(note, block.NOTE)


if __name__ == '__main__':
    unittest.main()
