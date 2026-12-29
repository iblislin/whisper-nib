# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254 step 3, T7: the editing view (ui/label_editor.py) joined to the settings window, and every way
out of it: nothing is left on the screen, the settings window comes back where it was, nothing is
written to the file, and the text of a dictation that starts in the view goes to the clipboard.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_place_editor_ways_out
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent, QObject, QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whispernib import config_models, engine_gate, input_simulation, main  # noqa: E402
from whispernib.continuous_session import SessionBuffer  # noqa: E402
from whispernib.input_simulation import InputSimulator  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import motion  # noqa: E402
from whispernib.ui.capture_label import CaptureLabel  # noqa: E402
from whispernib.ui.label_sample import Sample  # noqa: E402
from whispernib.ui.widgets.widget_lists import top_level_widgets  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from test_capture_label import Recording  # noqa: E402
from test_correction_popup import make_recordings  # noqa: E402
from test_settings_conformance import env_window  # noqa: E402
from wait_support import assert_within  # noqa: E402
from widget_support import close_and_delete  # noqa: E402

POSITION, PLACE, WIDTH = 'misc.status_position', 'misc.status_place', 'misc.transcript_box_width'
LINUX = config_models.Environment('linux', frozenset({'ctranslate2', 'placed_windows'}))
START = {'x': 0.31, 'y': 0.77}


def samples_left():
    """The sample windows on the screen, once Qt has deleted what it was told to."""
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    return [w for w in top_level_widgets(APP) if isinstance(w, Sample) and w.isVisible()]


class Case(unittest.TestCase):
    def setUp(self):
        self.window = env_window(self, LINUX, **{POSITION: 'custom', PLACE: START, WIDTH: 60})
        self.window.show()
        self.window.setGeometry(QRect(40, 50, 640, 480))
        APP.processEvents()
        self.geometry = self.window.geometry()
        self.saves = mock.patch.object(ConfigManager, 'save_config').start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(self.abandon)

    def abandon(self):
        if not shiboken6.isValid(self.window):
            return
        editor = self.window.place_editor
        if editor is not None:
            editor.blockSignals(True)
            editor.end(False)

    @property
    def editor(self):
        return self.window.place_editor

    def press(self):
        self.window.settings[PLACE].widget.click()

    def open(self):
        self.press()
        self.assertTrue(self.editor.is_open())
        self.label, self.box, self.toolbar = self.editor.windows()

    def drag(self):
        """Move the sample and narrow the box, as a user would with the keys."""
        QTest.keyClick(self.label, Qt.Key_Left, Qt.ShiftModifier)
        QTest.keyClick(self.label, Qt.Key_Left, Qt.ControlModifier)

    def form(self):
        return self.window.settings[PLACE].value(), self.window.settings[WIDTH].value()

    def assert_taken(self):
        place, width = self.form()
        self.assertLess(place['x'], START['x'])
        self.assertEqual(width, 59)
        self.assertIsNotNone(self.window.settings[POSITION].field.bar_colour())
        self.assertIsNotNone(self.window.settings[WIDTH].field.bar_colour())

    def assert_unchanged(self):
        self.assertEqual(self.form(), (START, 60))
        self.assertIsNone(self.window.settings[POSITION].field.bar_colour())
        self.assertIsNone(self.window.settings[WIDTH].field.bar_colour())

    def assert_gone(self):
        self.assertFalse(self.editor.is_open())
        self.assertEqual(samples_left(), [])

    def assert_back(self):
        self.assert_gone()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.window.geometry(), self.geometry)


class Opening(Case):
    def test_the_button_hides_the_window_and_shows_the_samples_with_the_forms_values(self):
        self.window.settings[WIDTH].set_value(40)           # not applied
        self.open()
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.window.isMinimized())
        self.assertEqual(self.editor.place(), (0.31, 0.77))
        self.assertEqual(self.editor.percent(), 40)
        self.assertEqual(len(samples_left()), 3)            # the label, the box, the toolbar

    def test_a_second_press_opens_nothing_more(self):
        self.open()
        windows = self.editor.windows()
        self.press()
        self.assertEqual(self.editor.windows(), windows)


class DoneAndCancel(Case):
    def test_done_takes_the_place_and_the_width_and_the_window_comes_back(self):
        for way in ('button', 'enter'):
            with self.subTest(way=way):
                self.window.settings[PLACE].widget.set_value(START)
                self.window.settings[WIDTH].set_value(60)
                self.open()
                self.drag()
                if way == 'button':
                    self.toolbar.done.click()
                else:
                    QTest.keyClick(self.label, Qt.Key_Return)
                self.assert_back()
                self.assert_taken()

    def test_cancel_escape_and_a_close_by_the_system_leave_the_form(self):
        ways = {'button': lambda: self.toolbar.cancel.click(),
                'escape': lambda: QTest.keyClick(self.label, Qt.Key_Escape),
                'the label closed': lambda: self.label.close(),
                'the box closed': lambda: self.box.close(),
                'the toolbar closed': lambda: self.toolbar.close()}
        for name, way in ways.items():
            with self.subTest(way=name):
                self.open()
                self.drag()
                way()
                self.assert_back()
                self.assert_unchanged()

    def test_each_slider_goes_into_the_form_with_done_and_not_with_cancel(self):
        # #506: the card sets the size, the opacity and the width of the preview
        paths = ('misc.status_size', 'misc.status_opacity', WIDTH)
        settings = [self.window.settings[path] for path in paths]
        before = [setting.value() for setting in settings]
        for keep in (False, True):
            self.open()
            self.assertEqual([slider.value() for slider in self.toolbar.sliders()], before)
            for slider, value in zip(self.toolbar.sliders(), (130, 35, 44)):
                slider.setValue(value)
            (self.toolbar.done if keep else self.toolbar.cancel).click()
            self.assert_back()
            self.assertEqual([setting.value() for setting in settings], [130, 35, 44] if keep else before)
            self.assertEqual([setting.field.bar_colour() is not None for setting in settings], [keep] * 3)

    def test_done_without_a_change_marks_nothing(self):
        self.open()
        self.toolbar.done.click()
        self.assert_back()
        self.assert_unchanged()

    def test_the_file_is_not_written_by_the_view(self):
        with mock.patch.object(ConfigManager, 'set_config_values') as write, \
                mock.patch.object(ConfigManager, 'set_config_value') as write_one:
            self.open()
            self.drag()
            self.toolbar.done.click()
        for call in (write, write_one, self.saves):
            call.assert_not_called()


class Shown(QObject):
    """How a window was shown: its WA_ShowWithoutActivating at each show event."""

    def __init__(self, window):
        super().__init__()
        self.quiet = []
        self.places = []        # ... and where it was then
        window.installEventFilter(self)

    def eventFilter(self, watched, event):      # noqa: N802
        if event.type() == QEvent.Show:
            self.quiet.append(watched.testAttribute(Qt.WA_ShowWithoutActivating))
            self.places.append(watched.geometry())
        return False


class OtherWaysBack(Case):
    def watch(self):
        """(how the window is shown, the calls that activate it)."""
        shown = Shown(self.window)
        activate = mock.patch.object(self.window, 'activateWindow', wraps=self.window.activateWindow)
        return shown, activate.start()

    def test_a_dictation_takes_what_was_dragged_and_the_window_comes_back_without_activation(self):
        self.open()
        self.drag()
        shown, activate = self.watch()
        self.window.end_place_editor()
        self.assert_back()
        self.assert_taken()
        self.assertEqual(shown.quiet, [True])
        activate.assert_not_called()
        self.assertFalse(self.window.testAttribute(Qt.WA_ShowWithoutActivating))   # for this show only

    def test_it_is_where_it_was_before_it_is_shown_again(self):
        # a window manager may give a window that comes back another place (GNOME: the title bar's
        # height lower): the old one is set first, then it is shown
        ways = {'cancel': lambda: self.toolbar.cancel.click(),
                'a dictation': lambda: self.window.end_place_editor(),
                'asked for': lambda: self.window.bring_to_front()}
        for name, way in ways.items():
            with self.subTest(way=name):
                self.open()
                self.window.setGeometry(self.geometry.translated(0, 37))    # (still hidden)
                shown = Shown(self.window)
                way()
                self.window.removeEventFilter(shown)
                self.assertEqual(shown.places, [self.geometry])
                self.assert_back()

    def test_cancel_and_done_bring_it_back_activated(self):
        self.open()
        shown, activate = self.watch()
        self.toolbar.cancel.click()
        self.assertEqual(shown.quiet, [False])
        activate.assert_called_once_with()

    def test_ending_the_view_when_there_is_none_does_nothing(self):
        self.window.end_place_editor()              # never opened
        self.assertIsNone(self.window.place_editor)
        self.open()
        self.toolbar.cancel.click()
        self.window.hide()
        self.window.end_place_editor()
        self.assertFalse(self.window.isVisible())

    def test_bring_to_front_takes_what_was_dragged_and_is_the_window_asked_for(self):
        self.open()
        self.drag()
        _shown, activate = self.watch()
        self.window.bring_to_front()
        self.assert_back()
        self.assert_taken()
        activate.assert_called()

    def test_any_other_opening_of_the_window_ends_the_view_too(self):
        self.open()
        self.drag()
        self.window.show()                          # not through bring_to_front
        APP.processEvents()
        self.assert_back()
        self.assert_taken()

    def test_a_maximised_window_comes_back_maximised(self):
        self.window.showMaximized()
        APP.processEvents()
        self.assertTrue(self.window.isMaximized())
        maximised = self.window.geometry()
        self.open()
        self.toolbar.cancel.click()
        APP.processEvents()
        self.assertTrue(self.window.isMaximized())
        self.assertEqual(self.window.geometry(), maximised)
        self.window.showNormal()
        APP.processEvents()
        self.assertEqual(self.window.geometry().size(), self.geometry.size())

    def test_a_maximised_window_tells_the_desktop_its_ordinary_size_first(self):
        # GNOME and KDE forget it with a window that is hidden: shown maximised at once, it came back
        # from that with a size of theirs (2026-12-24, the real program)
        for way in ('cancel', 'a dictation'):
            with self.subTest(way=way):
                self.window.showMaximized()
                APP.processEvents()
                self.open()
                told, real = [], self.window.setGeometry

                def tell(rect):
                    told.append((rect, self.window.isVisible(), self.window.isMaximized()))
                    real(rect)
                with mock.patch.object(self.window, 'setGeometry', tell):
                    if way == 'cancel':
                        self.toolbar.cancel.click()
                    else:
                        self.window.end_place_editor()
                self.assertEqual(told, [(self.geometry, False, False)])
                self.assertTrue(self.window.isVisible() and self.window.isMaximized())
                self.window.showNormal()
                APP.processEvents()
                self.assertEqual(self.window.geometry(), self.geometry)

    def test_the_whole_way_on_the_second_of_two_real_screens(self):
        # Qt's own QScreens, which only a process of its own can have (the platform's start)
        done = subprocess.run([sys.executable, os.path.join(REPO, 'tests', 'fixtures',
                                                            'place_two_screens_probe.py')],
                              capture_output=True, text=True, timeout=240)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        seen = json.loads(done.stdout.splitlines()[-1])
        self.assertEqual(seen['screens'], ['one', 'two'])
        self.assertEqual(len(seen['ways']), 4)
        for name, way in seen['ways'].items():
            with self.subTest(way=name):
                self.assertEqual(way['screen'], 'two')
                self.assertEqual(way['opened on'], ['two'] * 3)
                self.assertEqual(way['dragged to'], ['one'] * 3)
                self.assertTrue(way['smaller there'])       # the size that screen asks for
                self.assertEqual((way['after'], way['screen_after']), (way['before'], 'two'))
                self.assertEqual(way['maximised'], name.startswith('maximised'))
                self.assertTrue(way['visible'] and way['taken'])
                self.assertTrue(way['normal'], 'the size before it was maximised')

    def test_a_window_whose_screen_is_gone_comes_back_on_one_that_exists(self):
        self.window.setGeometry(QRect(9000, 7000, 640, 480))        # a screen that is no more
        APP.processEvents()
        self.open()
        self.toolbar.cancel.click()
        self.assert_gone()
        screen = APP.primaryScreen().availableGeometry()
        self.assertTrue(screen.contains(self.window.geometry().center()), self.window.geometry())

    def test_a_view_that_fails_to_open_leaves_the_window_there(self):
        self.window.build_place_editor()
        with mock.patch.object(self.editor, 'open', side_effect=RuntimeError('no')):
            with self.assertRaises(RuntimeError):
                self.window.adjust_place(self.window.settings[PLACE])
        self.assert_back()
        self.assert_unchanged()


class TheWindowGoes(Case):
    def test_closing_it_ends_the_view_and_it_stays_closed(self):
        self.open()
        self.drag()
        shown = Shown(self.window)
        self.assertTrue(self.window.close())
        self.assert_gone()
        self.assert_unchanged()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(shown.quiet, [])           # not even for a moment

    def test_closing_with_unapplied_changes_asks_with_the_window_there(self):
        for answer, visible in (('keep', True), ('discard', False)):
            with self.subTest(answer=answer):
                self.window.show()
                self.window.settings[WIDTH].set_value(40)
                self.open()
                seen = []

                def ask(window):
                    seen.append(window.isVisible())
                    return answer

                with mock.patch.object(sw, 'ask_unapplied', ask):
                    self.window.close()
                self.assertEqual(seen, [True])
                self.assert_gone()
                self.assertEqual(self.window.isVisible(), visible)

    def test_deleting_it_leaves_no_sample(self):
        window = sw.SettingsWindow(environment=LINUX)   # a window of its own: it is deleted here
        window.settings[PLACE].widget.click()
        editor = window.place_editor
        self.assertTrue(editor.is_open())
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(shiboken6.isValid(window))
        self.assertFalse(editor.is_open())
        self.assertEqual(samples_left(), [])

    def test_the_program_ending_leaves_no_sample_and_shows_nothing(self):
        self.open()
        self.drag()
        APP.aboutToQuit.emit()
        self.assert_gone()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.form(), (START, 60))


class ARecordingRuns(Case):
    def test_the_view_does_not_open_and_the_hint_says_why(self):
        running = [True]
        self.window.set_recording_provider(lambda: running[0])
        field = self.window.settings[POSITION].field
        self.press()
        self.assertIsNone(self.window.place_editor)
        self.assertTrue(self.window.isVisible())
        self.assertIn('正在錄音', field.hint())
        self.assertEqual(samples_left(), [])
        running[0] = False
        self.open()
        self.assertEqual(field.hint(), '')

    def test_the_hint_is_gone_when_the_window_is_shown_again(self):
        self.window.set_recording_provider(lambda: True)
        self.press()
        self.window.hide()
        self.window.show()
        self.assertEqual(self.window.settings[POSITION].field.hint(), '')


def application(**attrs):
    """An application object built without its constructor, as test_main_spec does."""
    host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
    QObject.__init__(host)
    for name, value in attrs.items():
        setattr(host, name, value)
    return host


# Another program's window. Qt's offscreen platform numbers our windows 1, 2, 3 ..., so after many tests in
# one process a small number is one of ours, and the paste into it is refused.
ELSEWHERE = '2000000111'


class Route(input_simulation.X11Route):
    """The paste route, but for what touches the desktop: which window is in front, and the clipboard."""

    def __init__(self):
        self.front = ELSEWHERE
        self.clipboard = None
        self.into = []              # the windows that something was typed into

    def target(self):
        return self.front

    def activate(self, window):
        self.front = window

    def only_into(self, window, _text, again=True):
        self.into.append(window)

    def recording_started(self):
        pass

    def set_selections(self, text):
        self.clipboard = text

    def paste_over(self):
        pass


def simulator():
    sim = InputSimulator.__new__(InputSimulator)
    sim._route = Route()
    sim.input_method = 'pynput'
    sim.keyboard = mock.Mock()
    sim.last_paste = mock.Mock()
    sim.target_window_id = None
    return sim


class ADictationInTheView(Case):
    """The whole way: the view names its windows, a recording starts while one has the keyboard."""

    def setUp(self):
        super().setUp()
        self.simulator = simulator()
        self.running = False
        self.host = application(settings_window=self.window, input_simulator=self.simulator,
                                result_thread=None)
        self.host.watch_place_windows(self.window)
        engine_gate.GATE.set_paused('dictation', False)
        self.addCleanup(engine_gate.GATE.set_paused, 'dictation', False)
        for patch in (mock.patch.object(input_simulation, 'blocked_reason', return_value=None),
                      mock.patch.object(input_simulation, 'window_exists',     # (no window's id)
                                        lambda window: window != input_simulation.OWN_TARGET)):
            patch.start()

    def typed(self):
        return ''.join(call.args[0] for call in self.simulator.keyboard.press.call_args_list)

    def start_dictation_in_the_view(self):
        """The hotkey goes down while the sample has the keyboard, then the recorder says it runs."""
        self.open()
        ids = {str(int(window.winId())) for window in self.editor.windows()}
        self.assertEqual(self.simulator.own_targets, ids)
        self.simulator.route.front = str(int(self.label.winId()))
        self.simulator.remember_target_window()
        self.drag()
        self.host.note_status('recording')

    def test_the_view_ends_before_the_label_of_the_recording_shows(self):
        self.open()
        seen = []
        label = mock.Mock()
        label.updateStatus.side_effect = lambda status: seen.append(samples_left())
        # the order of the connections start_result_thread makes (pinned by test_main_spec)
        for slot in (self.host.note_status, label.updateStatus):
            slot('recording')
        self.assertEqual(seen, [[]])
        self.assert_gone()

    def test_the_text_of_a_one_take_dictation_is_on_the_clipboard(self):
        self.start_dictation_in_the_view()
        self.assert_back()
        self.assert_taken()
        self.assertEqual(self.simulator.own_targets, frozenset())
        with self.assertRaises(input_simulation.PasteNotSent) as refused:
            self.simulator.typewrite('hello there')
        self.assertEqual(refused.exception.paste_blocked, input_simulation.OWN_WINDOW)
        self.assertEqual(self.simulator.route.clipboard, 'hello there')
        self.assertEqual(self.typed(), '')

    def test_the_text_of_a_continuous_session_is_on_the_clipboard(self):
        self.start_dictation_in_the_view()
        session = SessionBuffer(self.simulator.target_window_id)     # as start_result_thread does
        with self.assertRaises(input_simulation.PasteNotSent):
            self.simulator.paste_into(session.target, 'a whole session')
        self.assertEqual(self.simulator.route.clipboard, 'a whole session')
        self.assertEqual(self.typed(), '')

    def test_the_next_dictation_pastes_as_usual(self):
        self.start_dictation_in_the_view()
        self.simulator.route.front = ELSEWHERE
        self.simulator.remember_target_window()
        self.simulator.typewrite('ok')
        self.assertEqual(self.typed(), 'ok')
        self.assertIsNone(self.simulator.route.clipboard)

    def test_a_paste_aimed_at_a_sample_while_the_view_is_open_sends_no_key(self):
        # not a dictation's: a correction window opened over the view notes the sample as well
        self.open()
        self.simulator.target_window_id = str(int(self.label.winId()))
        with self.assertRaises(input_simulation.PasteNotSent):
            self.simulator.typewrite('a correction')
        self.assertEqual(self.simulator.route.clipboard, 'a correction')
        self.assertEqual(self.typed(), '')

    def correction_window(self):
        """The program's own one, as Win+Q builds it, over synthetic sentences."""
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        make_recordings(folder)
        patcher = mock.patch.dict(os.environ, {cp.RECORDINGS_DIR_ENV: folder, 'APPDATA': folder})
        patcher.start()
        self.addCleanup(patcher.stop)
        popup = self.host._ensure_correction_popup()
        self.addCleanup(close_and_delete, popup)
        return popup

    def test_a_correction_window_opened_over_the_view_loses_no_text_after_it(self):
        self.host.correction_popup = None
        for way in ('open_popup', 'toggle'):
            with self.subTest(way=way):
                popup = self.correction_window()
                self.open()
                if way == 'toggle':         # it was open before, for another window
                    popup.open_popup(ELSEWHERE)
                front = str(int(self.label.winId()))
                with mock.patch.object(cp, 'active_window_id', lambda: front), \
                        mock.patch.object(popup, 'isActiveWindow', return_value=False):
                    getattr(popup, way)()
                self.toolbar.done.click()           # the view, and with it that window, goes
                self.assertEqual(self.simulator.own_targets, frozenset())
                self.simulator.route.clipboard = None
                with mock.patch.object(main.error_log, 'report') as told:
                    popup._submitted('the corrected text', None)
                    assert_within(self, lambda: told.called, 'the paste to be refused')
                self.assertEqual(told.call_args.args[0].paste_blocked, input_simulation.OWN_WINDOW)
                self.assertIn('the corrected text', self.simulator.route.clipboard)
                self.assertEqual(self.typed(), '')
                self.host.correction_popup = None

    def test_a_correction_window_opened_over_another_program_pastes_there(self):
        self.host.correction_popup = None
        popup = self.correction_window()
        self.open()
        with mock.patch.object(cp, 'active_window_id', lambda: ELSEWHERE):
            popup.open_popup()
        self.toolbar.done.click()
        popup._submitted('ok', None)
        assert_within(self, lambda: self.typed(), 'the correction to be typed')
        self.assertEqual(self.simulator.route.into, [ELSEWHERE])

    def test_the_names_go_with_a_window_that_is_deleted(self):
        # X11 and Windows give the id of a window that is gone to a new one: a program of the user
        # with that id would get no text any more
        window = sw.SettingsWindow(environment=LINUX)       # a window of its own: it is deleted here
        host = application(settings_window=window, input_simulator=self.simulator, result_thread=None)
        host.watch_place_windows(window)
        window.settings[PLACE].widget.click()
        self.assertEqual(len(self.simulator.own_targets), 3)
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(self.simulator.own_targets, frozenset())

    def test_a_window_of_ours_that_is_no_sample_is_a_target_as_before(self):
        self.open()
        self.simulator.route.front = str(int(self.window.winId()))
        self.simulator.remember_target_window()
        self.assertEqual(self.simulator.target_window_id, str(int(self.window.winId())))

    def test_the_small_label_of_a_window_s_recording_goes_along_with_the_sample(self):
        """#376: it lies over neither the sample nor its box, and goes back when the view ends."""
        still = mock.patch.object(motion, 'motion_reduced', return_value=True)
        still.start()
        recording = Recording()
        small = self.host.capture_label = CaptureLabel(
            recording, None, position_source=lambda: 'custom', place_source=lambda: START)
        self.addCleanup(close_and_delete, small)
        recording.begin()
        alone = small.geometry()
        self.open()
        for keys in ((), (Qt.Key_Up,) * 30, (Qt.Key_Right,) * 40):
            for key in keys:
                QTest.keyClick(self.label, key, Qt.ShiftModifier)
            for window in (self.label, self.box):
                self.assertTrue(window.isVisible(), 'control')
                self.assertFalse(small.geometry().intersects(window.asked()),
                                 (keys[:1], small.geometry(), window.asked()))
            self.assertLessEqual(abs(small.geometry().center().y() - self.label.asked().center().y()), 1)
        QTest.keyClick(self.label, Qt.Key_Escape)
        self.assert_gone()
        small._return.stop()
        small._go_back()
        self.assertEqual((small.isVisible(), small.geometry()), (True, alone))


class NoteStatus(unittest.TestCase):
    def setUp(self):
        self.addCleanup(engine_gate.GATE.set_paused, 'dictation', False)

    def test_note_status_does_nothing_without_a_window_and_for_other_states(self):
        for host in (application(), application(settings_window=None),
                     application(settings_window=object())):
            host.note_status('recording')                   # nothing to end, and no error
            self.assertEqual(engine_gate.GATE.state()['paused_reasons'], ['dictation'])
        window = mock.Mock()
        host = application(settings_window=window)
        for status in ('transcribing', 'idle', 'error', ''):
            host.note_status(status)
        window.end_place_editor.assert_not_called()
        host.note_status('recording')
        window.end_place_editor.assert_called_once_with()

    def test_the_window_is_told_how_to_ask_about_a_recording(self):
        window = mock.Mock()
        host = application(settings_window=window, result_thread=None, input_simulator=None)
        host.connect_window()
        provider = window.set_recording_provider.call_args.args[0]
        self.assertFalse(provider())
        host.result_thread = mock.Mock()
        host.result_thread.isRunning.return_value = True
        self.assertTrue(provider())
        window.place_windows_changed.connect.assert_called_once_with(host.name_own_targets)
        host.name_own_targets(['1'])        # no simulator yet: nothing to name them to


if __name__ == '__main__':
    unittest.main()
