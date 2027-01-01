# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「逐字稿」 page's content (`TranscriptsView`, #14 and #80) and its correction-panel source.

A real TranscriptStore over a temp folder, a fake queue (its signals and the few methods the
view calls), the real CorrectionPanel and, for audio, tests/transcript_job_support.py's fake
FFmpeg launcher. The view is shown offscreen, with the application theme and the zh_TW
translation, so what is asserted is what a user reads. (The tests call the view `window`: it
is shown as a top-level widget here, the main window's page hosts it in the application.)

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcripts_view -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import warnings
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QMimeData, QObject, QPoint, QPointF, Qt, QUrl, Signal  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QAccessible, QDesktopServices, QDragEnterEvent, QDropEvent, QImage, QRegion)
from PySide6.QtTest import QTest  # noqa: E402
from wait_support import wait_out_timers  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication, QFileDialog, QLabel, QWidget  # noqa: E402
from shiboken6 import isValid  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.checkbox import Checkbox  # noqa: E402
from fomantic_qt.header import IconHeader  # noqa: E402
from whispernib.ui.widgets.buttons import Button  # noqa: E402

import transcript_job_support as support  # noqa: E402
from whispernib.ui.widgets.widget_lists import all_widgets  # noqa: E402
from test_correction_popup import FakeStream  # noqa: E402
from test_theme import themed  # noqa: E402
from whispernib import gui_thread, simulate  # noqa: E402
from whispernib.audio_player import AudioPlayer  # noqa: E402
from whispernib.transcripts import queue as tqueue  # noqa: E402
from whispernib.transcripts import recording_files, session_audio  # noqa: E402
from whispernib.transcripts import store as tstore  # noqa: E402
from whispernib.transcripts.store import TranscriptCue, TranscriptStore  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui import transcript_source as tsource  # noqa: E402
from whispernib.ui import drop_zone as dz  # noqa: E402
from whispernib.ui import export_toolbox  # noqa: E402
from whispernib.ui import transcripts_view as tw  # noqa: E402
from whispernib.ui.transcript_source import TranscriptSource  # noqa: E402
from whispernib.ui.window_base import em  # noqa: E402

gui_thread.strict = True
SOURCE_NAME = '會議 錄影 第 3 次.mp4'       # Chinese and spaces (plan Review Focus 2)


def wait_until(condition, timeout=20.0, what='the condition'):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f'timed out waiting for {what}')
        APP.processEvents()
        time.sleep(0.005)


def cues(n, first=0, base=3725.0):
    """Cues of absolute times: 5 s apart, 2 s long, from 01:02:05."""
    return [TranscriptCue(base + 5 * i, base + 5 * i + 2, f'第{i}句 text{i}')
            for i in range(first, first + n)]


class FakeQueue(QObject):
    """What the window uses of a TranscriptQueue."""
    queueChanged = Signal()
    jobProgress = Signal(str, float, float)
    jobFinished = Signal(str, str)
    engineNotice = Signal(str)

    def __init__(self):
        super().__init__()
        self.added, self.cancelled, self.resumed = [], [], []
        self.cancel_all_calls = 0
        self.current = None
        self.queued = []
        self.phase_name = ''
        self.remaining = None

    def add(self, paths):
        self.added.append(list(paths))
        return [f'new{len(self.added)}']

    def cancel(self, tid):
        self.cancelled.append(tid)
        return True

    def resume(self, tid):
        self.resumed.append(tid)
        return True

    def cancel_all(self):
        self.cancel_all_calls += 1

    def active(self):
        return self.current is not None or bool(self.queued)

    def queued_ids(self):
        return list(self.queued)

    def current_id(self):
        return self.current

    def phase(self):
        return self.phase_name

    def remaining_s(self):
        return self.remaining


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        themed(cls)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.recordings = os.path.join(self.tmp, 'recordings')
        os.makedirs(self.recordings)
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.recordings
        self.store = self.new_store(os.path.join(self.tmp, 'transcripts'))
        # the export style is remembered in ui-state.json: a file of this test's own
        state = mock.patch.object(export_toolbox.ui_state.app_paths, 'ui_state_path',
                                  return_value=os.path.join(self.tmp, 'ui-state.json'))
        state.start()
        self.addCleanup(state.stop)
        self.queue = FakeQueue()
        self.engine = {'status': None}
        self.ffmpeg_dir = support.FakeFfmpegDir(self.tmp)
        self.ffmpeg = self.ffmpeg_dir.make(pcm=support.tone_pcm(), duration_s=10.0)
        self.switched, self.downloaded = [], []
        self.windows = []

    def new_store(self, root):
        """In the program it has a parent. Here nobody deleted it, and one with a timer that runs was freed by
        Python's collector on the thread that decodes a clip: that ended the process later (#513)."""
        store = TranscriptStore(root=root)
        self.addCleanup(lambda: APP.sendPostedEvents(store, QEvent.Type.DeferredDelete))
        self.addCleanup(store.deleteLater)
        return store

    def tearDown(self):
        for window in self.windows:
            window.close()
            if window.source is not None:
                window.source.wait_for_clips()
            APP.processEvents()
            window.deleteLater()
        APP.sendPostedEvents(None, 0)
        os.environ.pop(cpn.RECORDINGS_DIR_ENV, None)
        self._tmp.cleanup()

    def media_file(self, name=SOURCE_NAME, size=1000):
        path = os.path.join(self.tmp, name)
        with open(path, 'wb') as f:
            f.write(b'x' * size)
        return path

    def transcript(self, name=SOURCE_NAME, n=3, status=tstore.DONE, duration=10.0, first=0):
        """A transcript in the store with `n` cues; its source file exists."""
        path = self.media_file(name)
        transcript = self.store.create(path, duration, 'model.bin', 'whisper.cpp')
        self.store.append_cues(transcript.id, cues(n, first), 3725.0)
        self.store.set_status(transcript.id, status)
        return transcript

    def window(self, status=None, show=True):
        self.engine['status'] = status
        window = tw.TranscriptsView(
            self.queue, self.store, lambda: self.engine['status'],
            lambda: self.switched.append(1), lambda: self.downloaded.append(1),
            ffmpeg=lambda: self.ffmpeg,
            player_factory=lambda: AudioPlayer(
                stream_factory=lambda rate, channels, callback: FakeStream(rate, channels,
                                                                           callback)))
        self.windows.append(window)
        if show:
            window.show()
            APP.processEvents()
        return window

    def edit_row(self, window, index, text):
        panel = window.panel
        panel.list.setCurrentRow(index)
        panel.edit.setPlainText(text)
        panel._last_submit = 0.0
        panel.submit()

    def click_row(self, window, index, modifier=Qt.NoModifier):
        view = window.panel.list
        QTest.mouseClick(view.viewport(), Qt.LeftButton, modifier,
                         view.visualItemRect(view.item(index)).center())

    @staticmethod
    def buttons(widget):
        """The icon buttons of a table cell by their word (the tooltip)."""
        return {b.toolTip(): b for b in widget.findChildren(Button)}


class EngineRequirement(Case):
    def test_api_mode_disables_start_with_reason(self):
        window = self.window('api')
        self.assertFalse(window.add_button.isEnabled())
        self.assertFalse(window.can_start())
        self.assertTrue(window.requirement.isVisible())
        self.assertEqual(window.requirement_text(), '轉檔需要本機模型')
        self.assertTrue(window.switch_button.isVisible())
        self.assertFalse(window.download_button.isVisible())
        self.assertIn('本機', window.add_button.toolTip())
        self.assertEqual(window.add_files([self.media_file()]), [])
        self.assertEqual(self.queue.added, [])
        window.switch_button.click()
        self.assertEqual(self.switched, [1])

    def test_no_model_offers_download(self):
        window = self.window('no_model')
        self.assertFalse(window.add_button.isEnabled())
        self.assertTrue(window.download_button.isVisible())
        self.assertFalse(window.switch_button.isVisible())
        self.assertEqual(window.download_button.text(), '下載模型')
        window.download_button.click()
        self.assertEqual(self.downloaded, [1])

    def test_a_ready_engine_enables_start(self):
        window = self.window(None)
        self.assertTrue(window.add_button.isEnabled())
        self.assertFalse(window.requirement.isVisible())
        self.engine['status'] = 'api'
        window.refresh_engine()
        self.assertFalse(window.add_button.isEnabled(), 'refresh_engine follows a switch')
        self.engine['status'] = None
        window.refresh_engine()
        self.assertTrue(window.add_button.isEnabled())

    def test_missing_ffmpeg_names_what_to_install(self):
        self.ffmpeg = None
        with mock.patch.object(sys, 'platform', 'linux'):
            window = self.window(None)
        self.assertFalse(window.add_button.isEnabled())
        self.assertEqual(window.requirement_text(), '找不到 FFmpeg')
        self.assertIn('ffmpeg 套件', window.requirement.text())
        self.assertFalse(window.switch_button.isVisible())
        with mock.patch.object(sys, 'platform', 'win32'):
            window.refresh_engine()
        self.assertIn('重新安裝', window.requirement.text())

    def test_cpu_mode_shows_the_hint_with_the_estimate(self):
        record = self.transcript(status=tstore.RUNNING)
        self.queue.current, self.queue.remaining = record.id, 125.0
        window = self.window('cpu')
        self.assertTrue(window.add_button.isEnabled(), 'slow is not blocked')
        self.assertIn('CPU', window.status_text())
        self.assertIn('0:02:05', window.status_text())

    def test_add_button_uses_the_native_dialog_and_queues(self):
        window = self.window(None)
        first, second = self.media_file('a.mp4'), self.media_file('b.mkv')
        with mock.patch.object(QFileDialog, 'getOpenFileNames',
                               return_value=([first, second], '')) as picker:
            window.add_button.click()
        picker.assert_called_once()
        self.assertEqual(self.queue.added, [[first, second]])
        self.assertIn('*.mkv', picker.call_args.args[3])
        self.assertIn('*.opus', picker.call_args.args[3])


class Dropping(Case):
    def drop(self, window, urls):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(u) for u in urls])
        with warnings.catch_warnings():     # Qt marks the QPoint constructor as deprecated
            warnings.simplefilter('ignore', DeprecationWarning)
            enter = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton,
                                    Qt.NoModifier)
        window.dragEnterEvent(enter)
        event = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        window.dropEvent(event)
        return enter.isAccepted(), event.isAccepted()

    def test_drop_files_adds_to_queue(self):
        window = self.window(None)
        first, second = self.media_file('a.mp4'), self.media_file('b.m4a')
        folder = os.path.join(self.tmp, 'a folder')
        os.makedirs(folder)
        self.assertEqual(self.drop(window, [first, folder, second]), (True, True))
        self.assertEqual(self.queue.added, [[first, second]], 'files only, in order')

    def test_drop_is_refused_while_start_is_blocked(self):
        window = self.window('api')
        self.assertEqual(self.drop(window, [self.media_file('a.mp4')]), (False, False))
        self.assertEqual(self.queue.added, [])


class DropZoneOfThePage(Case):
    """#98: a visible drop zone. The page is the drop target; the zone shows what a drag will do."""

    def enter(self, window, paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            event = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton,
                                    Qt.NoModifier)
        window.dragEnterEvent(event)
        return event.isAccepted()

    def leave(self, window):
        from PySide6.QtGui import QDragLeaveEvent
        window.dragLeaveEvent(QDragLeaveEvent())

    def drop(self, window, paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
        event = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        window.dropEvent(event)
        return event.isAccepted()

    def test_an_empty_queue_shows_the_full_zone_with_its_words(self):
        window = self.window(None)
        zone = window.drop_zone
        self.assertTrue(zone.isVisible())
        self.assertFalse(zone.compact())
        self.assertEqual(zone.header.text(), '拖曳影音檔到這裡')
        self.assertTrue(zone.header.isVisible())
        for extension in tw.MEDIA_EXTENSIONS:
            self.assertIn(extension, zone.header.sub_text())
        self.assertEqual(zone.state(), dz.IDLE)

    def test_the_zone_is_fomantics_placeholder_segment_and_has_no_button(self):
        """#459: nothing of it is drawn by the program."""
        zone = self.window(None).drop_zone
        self.assertTrue(zone.segment.placeholder)
        self.assertIsInstance(zone.header, IconHeader)
        self.assertEqual(zone.styleSheet(), '')
        self.assertEqual(zone.findChildren(QAbstractButton), [])

    def test_the_plus_that_the_words_name_is_below_and_a_keyboard_and_a_screen_reader_reach_it(self):
        window = self.window(None)
        add, zone = window.add_button, window.drop_zone
        self.assertGreaterEqual(add.mapTo(window, QPoint(0, 0)).y(),
                                zone.mapTo(window, QPoint(0, zone.height())).y())
        self.assertTrue(add.focusPolicy() & Qt.TabFocus)
        said = QAccessible.queryAccessibleInterface(add)
        self.assertEqual((said.role(), said.text(QAccessible.Text.Name)), (QAccessible.Role.Button, '加入檔案'))
        with mock.patch.object(QFileDialog, 'getOpenFileNames', return_value=([], '')) as asked:
            QTest.keyClick(add, Qt.Key_Space)
        asked.assert_called_once()
        named = QAccessible.queryAccessibleInterface(zone.header).text(QAccessible.Text.Name)
        self.assertEqual(named, zone.header_text())

    def colours(self, zone):
        """The colours of the four parts: the box, its header, the strip and the strip's header."""
        strip, = [h for h in zone.strip_headers.values() if not h.isHidden()]
        self.assertEqual(strip.text(), zone.header.text())
        return zone.segment.colour(), zone.header.colour(), zone.strip.colour(), strip.colour()

    def test_a_drag_over_the_page_changes_the_zone_and_leaving_puts_it_back(self):
        window = self.window(None)
        zone = window.drop_zone
        idle_header = zone.header_text()
        self.assertTrue(self.enter(window, [self.media_file('a.mp4')]))
        self.assertEqual(zone.state(), dz.OVER)
        self.assertEqual(self.colours(zone), ('blue',) * 4)
        self.assertEqual(zone.header_text(), '放開以加入佇列')
        self.leave(window)
        self.assertEqual(zone.state(), dz.IDLE)
        self.assertEqual(self.colours(zone), (None,) * 4)
        self.assertEqual(zone.header_text(), idle_header)

    def test_the_drag_state_is_painted_and_moves_nothing(self):
        window = self.window(None)
        zone = window.drop_zone
        window.resize(em(tw.COLUMN_EM * 3), 900)
        APP.processEvents()

        def top_line():
            APP.processEvents()
            return zone.grab().toImage().pixelColor(zone.width() // 2, 0).name()
        heights = [zone.height()]
        self.assertNotIn(top_line(), ('#2185d0', '#db2828'))
        for name, colour in (('a.mp4', '#2185d0'), ('a.txt', '#db2828')):
            self.enter(window, [self.media_file(name)])
            self.assertEqual(top_line(), colour)
            heights.append(zone.height())
            self.leave(window)
        self.assertEqual(len(set(heights)), 1, heights)

    def test_a_drag_of_files_it_does_not_take_says_so_and_is_refused(self):
        window = self.window(None)
        zone = window.drop_zone
        self.assertFalse(self.enter(window, [self.media_file('notes.txt')]))
        self.assertEqual(zone.state(), dz.REFUSED)
        self.assertEqual(zone.header_text(), '不支援這種檔案')
        self.leave(window)
        self.assertEqual(zone.state(), dz.IDLE)

    def test_a_drag_of_something_that_is_not_a_file_leaves_the_zone_alone(self):
        window = self.window(None)
        mime = QMimeData()
        mime.setText('just text')
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            event = QDragEnterEvent(QPoint(5, 5), Qt.CopyAction, mime, Qt.LeftButton,
                                    Qt.NoModifier)
        window.dragEnterEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertEqual(window.drop_zone.state(), dz.IDLE)

    def test_the_file_types_are_filtered_in_any_case(self):
        window = self.window(None)
        # m4v, 3gp and aac: the bundled FFmpeg's mov and aac demuxers open them (maintainer
        # 2026-12-14 asked to widen); avi and wma need demuxers it does not have.
        for name, taken in (('CLIP.MP4', True), ('a.Opus', True), ('b.flac', True),
                            ('e.m4v', True), ('f.3GP', True), ('g.aac', True),
                            ('h.avi', False), ('i.wma', False),
                            ('c.txt', False), ('d.pdf', False), ('noextension', False)):
            with self.subTest(name=name):
                self.assertEqual(window.is_supported(self.media_file(name)), taken)

    def test_a_drop_queues_the_supported_files_and_flags_the_others(self):
        window = self.window(None)
        good, bad = self.media_file('a.mp4'), self.media_file('b.txt')
        self.assertTrue(self.drop(window, [good, bad]))
        self.assertEqual(self.queue.added, [[good]])
        self.assertEqual(window.drop_zone.state(), dz.REFUSED, 'the .txt was left out, and said so')
        self.assertEqual(window.drop_zone.header_text(), '不支援這種檔案')

    def test_a_drop_of_supported_files_only_leaves_no_complaint(self):
        window = self.window(None)
        self.enter(window, [self.media_file('a.mp4')])
        self.drop(window, [self.media_file('a.mp4')])
        self.assertEqual(window.drop_zone.state(), dz.IDLE)

    def test_the_refusal_goes_by_itself(self):
        window = self.window(None)
        window.drop_zone._refused_timer.setInterval(20)
        window.add_files([self.media_file('b.txt')])
        self.assertEqual(window.drop_zone.state(), dz.REFUSED)
        wait_until(lambda: window.drop_zone.state() == dz.IDLE, timeout=5.0,
                   what='the refusal to go by itself')

    def test_the_refusal_stays_as_long_as_the_file_is_held_over_the_page(self):
        """Until 0.5.0-rc.5 the time of the drop ran here too, and the red went while the file was still there."""
        window = self.window(None)
        zone, bad = window.drop_zone, self.media_file('b.txt')
        zone._refused_timer.setInterval(20)
        self.enter(window, [bad])
        wait_out_timers(self, 20)
        self.assertEqual(zone.state(), dz.REFUSED)
        self.leave(window)
        self.assertEqual(zone.state(), dz.IDLE)
        # the time of a choice before does not end it either
        window.add_files([bad])
        self.enter(window, [bad])
        wait_out_timers(self, 20)
        self.assertEqual(zone.state(), dz.REFUSED)

    def test_choosing_files_and_dropping_go_through_the_same_add_to_the_queue(self):
        window = self.window(None)
        good, bad = self.media_file('a.mp4'), self.media_file('b.txt')
        with mock.patch.object(tw.TranscriptsView, 'add_files', autospec=True,
                               return_value=[]) as add:
            with mock.patch.object(QFileDialog, 'getOpenFileNames', return_value=([good], '')):
                window.add_button.click()
            self.drop(window, [good])
        self.assertEqual(add.call_count, 2, 'the button and a drop')
        for call in add.call_args_list:
            self.assertEqual(call.args[1], [good])
        # and the filter is that one path's: a file of another type is left out of a choice too
        with mock.patch.object(QFileDialog, 'getOpenFileNames', return_value=([good, bad], '')):
            window.add_button.click()
        self.assertEqual(self.queue.added, [[good]])

    def test_the_zone_shrinks_to_a_strip_while_the_queue_has_items(self):
        window = self.window(None)
        window.resize(em(tw.COLUMN_EM * 3), 900)
        APP.processEvents()
        zone = window.drop_zone
        full_height = zone.height()
        running = self.transcript(name='run.mp4', status=tstore.RUNNING)
        self.queue.current = running.id
        before = set(all_widgets())
        self.queue.queueChanged.emit()
        APP.processEvents()
        self.assertTrue(zone.compact())
        self.assertLess(zone.height(), full_height / 2, 'a slim strip')
        self.assertFalse(zone.header.isVisible())
        self.assertEqual([h.text() for h in zone.strip_headers.values() if h.isVisible()], [zone.header_text()])
        self.assertTrue(window.queue_item(running.id).isVisible())
        self.assertLess(zone.mapTo(window, QPoint(0, 0)).y(),
                        window.queue_item(running.id).mapTo(window, QPoint(0, 0)).y(),
                        'the strip is above the queue')
        made = [type(w).__name__ for w in all_widgets()
                if w not in before and type(w).__name__ not in ('QueueItem', 'Progress')
                and not w.parentWidget() is None and window.queue_box.isAncestorOf(w) is False]
        self.assertEqual([m for m in made if m not in ('QLabel', 'QPushButton', 'QWidget',
                                                       'QTableWidget')], [],
                         'the zone itself builds nothing when it shrinks')
        self.queue.current = None
        self.queue.queueChanged.emit()
        APP.processEvents()
        self.assertFalse(zone.compact())
        self.assertEqual(zone.height(), full_height)

    def test_a_waiting_file_also_makes_it_a_strip(self):
        waiting = self.transcript(name='wait.mp4', status=tstore.QUEUED, n=0)
        self.queue.queued = [waiting.id]
        window = self.window(None)
        self.assertTrue(window.drop_zone.compact())

    def test_the_whole_page_is_the_drop_target_in_both_forms(self):
        for queued in (False, True):
            with self.subTest(queued=queued):
                if queued:
                    self.queue.queued = [self.transcript(name='w.mp4', status=tstore.QUEUED, n=0).id]
                window = self.window(None)
                self.assertTrue(window.acceptDrops())
                self.assertTrue(self.enter(window, [self.media_file('a.mp4')]))
                self.leave(window)
                self.assertFalse(window.past_table.acceptDrops(), 'it passes the drag up to the page')

    def test_a_blocked_page_greys_the_zone_with_the_reason_and_takes_no_drag(self):
        window = self.window('api')
        zone = window.drop_zone
        self.assertFalse(zone.isEnabled())
        headers = [zone.header, *zone.strip_headers.values()]
        self.assertEqual([h.state() for h in headers], ['disabled'] * 4)
        self.assertIn('本機', zone.toolTip())
        self.assertFalse(self.enter(window, [self.media_file('a.mp4')]))
        self.assertEqual(zone.state(), dz.IDLE)
        self.engine['status'] = None
        window.refresh_engine()
        self.assertTrue(zone.isEnabled())
        self.assertEqual([h.state() for h in headers], ['default'] * 4)
        self.assertEqual(zone.toolTip(), '')

    def test_the_zone_is_built_once_and_a_revisit_creates_nothing(self):
        window = self.window(None)
        window.hide()
        APP.processEvents()
        before = set(all_widgets())
        window.show()
        APP.processEvents()
        self.assertEqual([type(w).__name__ for w in all_widgets() if w not in before], [])


class AddAndDeleteGroup(Case):
    """#103: one `ui buttons` group, 「加入檔案」 (plus) and the red 「刪除選取」 (trash), both icon-only;
    no header over the list, which the tab in the left column already names."""

    def test_the_two_buttons_are_one_group_with_the_icons_and_the_red(self):
        window = self.window(None)
        group = window.file_buttons
        self.assertEqual(group.buttons, [window.add_button, window.delete_button])
        self.assertEqual(window.add_button.corners, (True, False, False, True))
        self.assertEqual(window.delete_button.corners, (False, True, True, False))
        self.assertEqual(window.delete_button.kind, 'red')
        self.assertEqual(window.add_button.kind, 'primary')
        self.assertIsNotNone(window.add_button.icon_rect())
        self.assertIsNotNone(window.delete_button.icon_rect())
        self.assertTrue(group.isVisible())

    def test_both_buttons_are_icon_only_with_their_word_as_tooltip_and_name(self):
        window = self.window(None)
        add, delete = window.add_button, window.delete_button
        for button in (add, delete):
            self.assertEqual(button.text(), '', 'no visible text: the word is the tooltip')
            self.assertIsNotNone(button.icon_rect())
            self.assertNotEqual(button.accessibleName(), '')
            self.assertNotIn('…', button.toolTip())
        self.assertEqual(add.accessibleName(), '加入檔案')
        self.assertIn('刪除選取', delete.accessibleName())
        self.assertIn('刪除選取', delete.toolTip())
        # enabled: the words first, then what the button takes
        self.assertTrue(add.toolTip().startswith('加入檔案\n\n'), add.toolTip())

    def test_the_add_tooltip_is_the_reason_while_adding_is_blocked(self):
        window = self.window('api')
        self.assertFalse(window.add_button.isEnabled())
        self.assertIn('本機', window.add_button.toolTip())
        self.assertNotIn('加入檔案', window.add_button.toolTip())
        self.assertEqual(window.add_button.text(), '')

    def test_the_two_icon_buttons_have_one_box_size(self):
        window = self.window(None)
        window.show()
        APP.processEvents()
        add, delete = window.add_button, window.delete_button
        self.assertEqual(add.sizeHint(), delete.sizeHint())
        self.assertEqual(add.size(), delete.size())
        for enabled in (False, True):
            add.setEnabled(enabled)
            delete.setEnabled(enabled)
            APP.processEvents()
            self.assertEqual(add.size(), delete.size(), f'enabled={enabled} changes no size')

    def test_the_group_is_there_with_an_empty_list_and_delete_waits_for_a_tick(self):
        window = self.window(None)
        self.assertTrue(window.delete_button.isVisible())
        self.assertFalse(window.delete_button.isEnabled())
        record = self.transcript()
        self.store.listChanged.emit()
        APP.processEvents()
        self.assertFalse(window.delete_button.isEnabled(), 'a listed transcript is not a ticked one')
        window.set_checked(record.id)
        self.assertTrue(window.delete_button.isEnabled())
        window.set_checked(record.id, False)
        self.assertFalse(window.delete_button.isEnabled())

    def test_a_deleted_transcript_leaves_the_button_disabled_again(self):
        record = self.transcript()
        window = self.window(None)
        window.set_checked(record.id)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            window.delete_selected()
        self.assertFalse(window.delete_button.isEnabled())

    def test_the_page_has_no_title_of_its_own(self):
        from PySide6.QtWidgets import QLabel
        self.queue.queued = [self.transcript(name='w.mp4', status=tstore.QUEUED, n=0).id]
        self.transcript(name='old.mp4')
        window = self.window(None)
        from whispernib.ui.widgets.header import DividingHeader
        texts = [w.text() for w in window.findChildren(QLabel)]
        texts += [w.text() for w in window.findChildren(DividingHeader)]     # drawn, not a QLabel
        self.assertIn('佇列', texts, 'control: the labels of the page were read')
        self.assertNotIn('逐字稿', texts, 'the tab in the left column says it')
        self.assertFalse(hasattr(window, 'past_header'))


class Lists(Case):
    def test_past_transcripts_are_listed_with_name_date_length_and_count(self):
        record = self.transcript(n=4, duration=3725.0)
        window = self.window(None)
        table = window.past_table
        self.assertEqual(table.row_count(), 1)
        self.assertEqual(table.tooltip(0, 1), SOURCE_NAME)
        self.assertEqual(table.tooltip(0, 3), '1:02:05')
        self.assertEqual(table.tooltip(0, 4), '4')
        self.assertEqual(table.tooltip(0, 2)[:4], time.strftime('%Y', time.localtime(
            record.created)))
        self.assertFalse(window.empty_hint.isVisible())

    def test_empty_window_says_what_to_do(self):
        window = self.window(None)
        self.assertTrue(window.empty_hint.isVisible())
        self.assertFalse(window.past_table.isVisible())
        self.assertFalse(window.queue_box.isVisible())

    def test_queue_rows_show_progress_and_time_left_of_the_running_file(self):
        running = self.transcript(name='run.mp4', status=tstore.RUNNING, duration=60.0)
        waiting = self.transcript(name='wait.mp4', status=tstore.QUEUED, n=0)
        self.queue.current, self.queue.queued = running.id, [waiting.id]
        self.queue.phase_name = 'transcribing'
        window = self.window(None)
        self.assertEqual(window.queue_ids(), [running.id, waiting.id])
        self.assertEqual(window.past_table.row_count(), 0, 'queued files are not in the list')
        self.queue.remaining = 30.0
        self.queue.jobProgress.emit(running.id, 30.0, 60.0)
        item = window.queue_item(running.id)
        self.assertEqual(item.progress.percent(), 50)
        self.assertIn('0:00:30', item.eta_label.text())
        self.assertEqual(window.queue_item(waiting.id).progress.line(), '排隊中')
        self.assertEqual(window.queue_item(waiting.id).eta_label.text(), '')
        window.queue_item(waiting.id).cancel_button.click()
        self.assertEqual(self.queue.cancelled, [waiting.id])

    def test_interrupted_row_offers_resume_when_start_is_possible(self):
        record = self.transcript(status=tstore.INTERRUPTED)
        window = self.window(None)
        self.assertIn('已中斷', window.past_table.tooltip(0, 1))
        resume = self.buttons(window.past_table.cell_widget(0, 5))['繼續']
        self.assertTrue(resume.isEnabled())
        resume.click()
        self.assertEqual(self.queue.resumed, [record.id])
        self.engine['status'] = 'api'
        window.refresh_engine()
        resume = self.buttons(window.past_table.cell_widget(0, 5))['繼續']
        self.assertFalse(resume.isEnabled(), 'resuming needs the local engine too')

    def counted(self, window):
        """How often the list is built from now on."""
        built, real = [], window.past_table.set_rows
        window.past_table.set_rows = lambda *a: (built.append(1), real(*a))[1]
        return built

    def test_a_step_of_the_queue_that_changes_no_row_does_not_build_the_list(self):
        self.transcript(name='a.mp4')
        self.transcript(name='b.mp4', status=tstore.INTERRUPTED)
        window = self.window(None)
        built = self.counted(window)
        for _ in range(5):
            self.queue.queueChanged.emit()
            self.queue.jobFinished.emit('gone', tstore.DONE)
        self.assertEqual(built, [])
        self.transcript(name='c.mp4')               # the control
        self.queue.queueChanged.emit()
        self.assertEqual((bool(built), window.past_table.row_count()), (True, 3))

    def test_a_hidden_page_does_nothing_and_looks_when_it_is_shown(self):
        first = self.transcript(name='a.mp4')
        window = self.window(None)
        window.hide()
        built = self.counted(window)
        running = self.transcript(name='run.mp4', status=tstore.RUNNING, duration=60.0)
        self.queue.current = running.id
        with mock.patch.object(self.store, 'list', side_effect=AssertionError('the store was read')):
            for _ in range(5):
                self.queue.queueChanged.emit()
            self.queue.jobProgress.emit(running.id, 30.0, 60.0)
        self.assertEqual((built, window.queue_ids()), ([], []))
        window.show()
        self.assertEqual((window.queue_ids(), window._past_ids), ([running.id], [first.id]))
        self.assertEqual(window.queue_item(running.id).progress.percent(), 50)
        self.assertEqual(built, [], 'its rows say the same')
        window.hide()
        self.store.set_status(running.id, tstore.DONE)
        self.queue.current = None
        self.queue.jobFinished.emit(running.id, tstore.DONE)
        self.queue.queueChanged.emit()
        self.assertEqual(built, [])
        window.show()
        self.assertEqual((built, window.queue_ids(), len(window._past_ids)), ([1], [], 2))
        window.hide()
        window.show()                               # nothing went on: nothing is looked at
        self.assertEqual(built, [1])

    def test_each_thing_that_a_row_says_builds_the_list_when_it_changes(self):
        record = self.transcript(name='a.mp4', n=1, status=tstore.INTERRUPTED)
        window = self.window(None)
        built, table = self.counted(window), window.past_table

        def change(what, do, seen):
            before = len(built)
            do()
            self.queue.queueChanged.emit()
            self.assertGreater(len(built), before, what)
            self.assertTrue(seen(), what)
        resume = lambda: self.buttons(table.cell_widget(0, 5))['繼續']      # noqa: E731
        change('the number of lines', lambda: self.store.append_cues(record.id, cues(1, 1), 3730.0),
               lambda: table.cell(0, 4) == '2')
        change('whether we can start', lambda: self.engine.update(status='api'), lambda: not resume().isEnabled())
        change('and again', lambda: self.engine.update(status=None), lambda: resume().isEnabled())
        earlier = record.created - 40 * 86400       # as after a change of the time zone
        change('the day', lambda: setattr(self.store.load(record.id), 'created', earlier),
               lambda: table.cell(0, 2) == time.strftime('%Y-%m-%d', time.localtime(earlier)))
        change('the state', lambda: self.store.set_status(record.id, tstore.DONE),
               lambda: '已中斷' not in table.cell(0, 1) and table.cell_widget(0, 5) is None)
        self.store.set_status(record.id, tstore.INTERRUPTED)
        try:
            change('the language', lambda: use_language('en'), lambda: 'interrupted' in table.cell(0, 1)
                   and 'Resume' in self.buttons(table.cell_widget(0, 5)))
        finally:
            use_language('zh_TW')

    def test_the_offer_goes_when_the_file_is_gone(self):
        record = self.failed('engine_lost', name='a.mp4')
        window = self.window(None)
        self.assertIsNotNone(window.past_table.cell_widget(0, 5))
        os.remove(record.source_path)
        window.open_transcript(record.id)           # looks at the disk again
        self.assertIsNone(window.past_table.cell_widget(0, 5))

    def test_a_row_that_changes_leaves_the_widgets_and_the_focus_of_the_others(self):
        kept = self.transcript(name='kept.mp4', status=tstore.INTERRUPTED)
        other = self.transcript(name='other.mp4')
        gone = self.transcript(name='gone.mp4')
        window = self.window(None)

        def cells(record):
            row = window._past_ids.index(record.id)
            return [window.past_table.cell_widget(row, column) for column in (0, 5)]
        before, others, lost = cells(kept), cells(other), cells(gone)[0]
        window.activateWindow()
        before[0].setChecked(True)
        before[0].setFocus()
        self.assertTrue(before[0].hasFocus())
        self.store.set_status(other.id, tstore.INTERRUPTED)
        self.store.delete([gone.id])
        self.queue.queueChanged.emit()
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(cells(kept), before)
        self.assertTrue(before[0].isChecked() and before[0].hasFocus())
        self.assertIs(cells(other)[0], others[0])
        self.assertIsNone(others[1])
        self.buttons(cells(other)[1])['繼續'].click()
        self.assertEqual(self.queue.resumed, [other.id])
        self.assertFalse(isValid(lost))
        self.assertEqual(window._checked, {kept.id})

    OLD_LOST = ('WhisperCppError: whisper-server failed again after a restart: Remote end closed '
                'connection without response')

    def failed(self, error, name='cut.mp4'):
        record = self.transcript(name=name, status=tstore.RUNNING, duration=9999.0)
        self.store.set_status(record.id, tstore.FAILED, error)
        return record

    def test_a_failed_row_offers_resume_only_when_the_queue_takes_it(self):       # #271
        for error, offered in (('engine_lost', True), (self.OLD_LOST, True),
                               ('decode_failed: Invalid data', False), ('no_audio', False)):
            with self.subTest(error=error):
                record = self.failed(error)
                window = self.window(None)
                row = window._past_ids.index(record.id)
                cell = window.past_table.cell_widget(row, 5)
                self.assertEqual(cell is not None and '繼續' in self.buttons(cell), offered)
                if offered:
                    self.buttons(cell)['繼續'].click()
                    self.assertEqual(self.queue.resumed[-1], record.id)
                self.store.delete([record.id])

    def looks(self):
        """Count the looks at source files from now on."""
        patch = mock.patch.object(self.store, 'source_state', wraps=self.store.source_state)
        mocked = patch.start()
        self.addCleanup(patch.stop)
        return mocked

    def has_resume(self, window, tid):
        cell = window.past_table.cell_widget(window._past_ids.index(tid), 5)
        return cell is not None and '繼續' in self.buttons(cell)

    def test_the_list_does_not_look_for_every_source_again(self):               # #271
        ids = [self.failed('engine_lost', f'{n}.mp4').id for n in range(3)]
        looks = self.looks()
        window = self.window(None)
        self.assertEqual(looks.call_count, 3, 'once each, or this counts nothing')
        for _ in range(5):
            window.refresh_lists()
        self.assertEqual(looks.call_count, 3)
        self.assertTrue(all(self.has_resume(window, tid) for tid in ids), 'the answer is kept')
        # another state of one transcript is looked at again, that one alone
        self.store.set_status(ids[0], tstore.FAILED, 'no_audio')
        window.refresh_lists()
        self.assertFalse(self.has_resume(window, ids[0]))
        self.store.set_status(ids[0], tstore.FAILED, 'engine_lost')
        window.refresh_lists()
        self.assertEqual(looks.call_count, 4)
        self.assertTrue(self.has_resume(window, ids[0]))

    def test_a_source_that_went_away_is_seen_at_opening_and_at_resume(self):    # #271
        opened, clicked = self.failed('engine_lost', 'a.mp4'), self.failed('engine_lost', 'b.mp4')
        window = self.window(None)
        self.assertTrue(self.has_resume(window, opened.id) and self.has_resume(window, clicked.id))
        os.remove(opened.source_path)
        os.remove(clicked.source_path)
        window.open_transcript(opened.id)
        self.assertFalse(self.has_resume(window, opened.id))
        self.assertNotIn('按「繼續」', window.review_status.text())
        self.queue.resume = lambda tid: False       # what the queue says of such a one
        self.buttons(window.past_table.cell_widget(window._past_ids.index(clicked.id), 5))['繼續'].click()
        self.assertFalse(self.has_resume(window, clicked.id))

    def test_a_lost_engine_is_said_in_the_users_language(self):                  # #271
        for error in ('engine_lost', self.OLD_LOST):
            with self.subTest(error=error):
                record = self.failed(error)
                window = self.window(None)
                window.open_transcript(record.id)
                text = window.review_status.text()
                self.assertIn('語音引擎', text)
                self.assertIn('按「繼續」', text)
                for raw in ('engine_lost', 'WhisperCppError', 'whisper-server', 'Remote end'):
                    self.assertNotIn(raw, text)

    def test_other_errors_are_said_too_and_the_detail_is_a_tooltip(self):        # #271
        hint = '把滑鼠停在這裡，會顯示詳細內容'
        window = self.window(None)
        for error, said, has_detail in (
                ('decode_failed: Invalid data found', '無法讀取這個檔案的聲音', True),
                ('ValueError: boom', '發生預期外的錯誤', True),
                ('no_audio', '沒有聲音', False)):
            with self.subTest(error=error):
                record = self.failed(error)
                window.open_transcript(record.id)
                text = window.review_status.text()
                self.assertIn(said, text)
                self.assertNotIn(error, text)
                self.assertEqual(hint in text, has_detail)
                self.assertEqual('「診斷」頁的「最近的錯誤」複製' in text, has_detail)
                self.assertEqual(window.review_status.toolTip(), error if has_detail else '')
                if has_detail:      # an interrupted one is not listed there, and is not sent there
                    self.store.set_status(record.id, tstore.INTERRUPTED, error)
                    window.open_transcript(record.id)
                    text = window.review_status.text()
                    self.assertIn(hint, text)
                    self.assertNotIn('最近的錯誤', text)
        window.open_transcript(self.transcript(name='done.mp4').id)
        self.assertEqual(window.review_status.toolTip(), '', 'not of another transcript')

    def test_an_interrupted_recording_says_what_the_disk_did(self):              # #271
        tid = self.failed_recording()
        self.store.set_status(tid, tstore.INTERRUPTED, 'io')
        window = self.window(None, show=False)
        window.open_transcript(tid)
        self.assertIn('確認磁碟', window.review_status.text())
        self.assertIn('按「繼續」', window.review_status.text())
        self.store.set_status(tid, tstore.INTERRUPTED)
        self.assertEqual(window.review_status.text(), '已完成的字幕都還在，在清單按「繼續」即可接著轉寫。',
                         'an exit is no error')

    def offered(self, window, tid):
        """(the list has 「繼續」 for it, the text over its lines says so)"""
        cell = window.past_table.cell_widget(window._past_ids.index(tid), 5)
        return (cell is not None and '繼續' in self.buttons(cell),
                '按「繼續」' in window.review_status.text())

    def failed_recording(self):
        """A recording that lost its engine, and the real queue and keeper."""
        self.keeper = recording_files.FlacKeeper(self.store)
        self.addCleanup(self.keeper.stop)
        self.runs = []

        def runner(path, *, events, **_kwargs):
            self.runs.append((os.path.basename(path), os.path.isfile(path)))
            events.finished.emit('done', None)
        self.queue = tqueue.TranscriptQueue(
            self.store, ffmpeg='', engine=lambda: 'm', unavailable=lambda: None, runner=runner,
            keeper=self.keeper, low_priority=lambda: False)
        tid = self.store.create_recording('Program 1', 'm', 'b').id
        writer = session_audio.SessionWriter(
            os.path.join(self.store.folder(tid), 'audio.wav'), 16000, 1, max_s=60, min_free_bytes=0)
        writer.append(bytes(2 * 16000 * 5))
        writer.close()
        self.store.set_audio(tid, 'audio.wav', writer.seconds)
        self.store.append_cues(tid, cues(2, base=0.0), 1.0)
        self.store.set_status(tid, tstore.FAILED, 'engine_lost')
        return tid

    def convert_without_the_report(self, tid):
        """The WAV is gone and the FLAC there; no event loop runs, so the report still waits."""
        self.keeper.keep(tid)
        self.keeper._current.thread.join(20)
        self.assertEqual(sorted(os.listdir(self.store.folder(tid))), ['audio.flac', 'transcript.json'])
        self.assertEqual(self.store.load(tid).audio, 'audio.wav', 'the control: not reported yet')

    def test_resume_while_the_sound_becomes_a_flac(self):                        # #271
        tid = self.failed_recording()
        self.convert_without_the_report(tid)
        window = self.window(None, show=False)
        window.open_transcript(tid)
        self.assertEqual(self.offered(window, tid), (True, True), 'before the report')
        wait_until(lambda: self.store.load(tid).audio == 'audio.flac', what='the report')
        self.assertEqual(self.offered(window, tid), (True, True), 'after it')

    def test_resume_is_accepted_before_and_after_the_report(self):               # #271
        for reported in (False, True):
            with self.subTest(reported=reported):
                tid = self.failed_recording()
                self.convert_without_the_report(tid)
                if reported:
                    wait_until(lambda: self.store.load(tid).audio == 'audio.flac', what='the report')
                self.assertTrue(self.queue.resume(tid))
                self.assertEqual(self.store.load(tid).audio, 'audio.flac')
                wait_until(lambda: not self.queue.active(), what='the job')
                self.assertEqual(self.runs, [('audio.flac', True)])

    def test_resume_finds_the_sound_without_a_keeper_too(self):                  # #271
        tid = self.failed_recording()
        self.convert_without_the_report(tid)
        self.queue._keeper = None
        self.assertTrue(self.queue.resume(tid))
        wait_until(lambda: not self.queue.active(), what='the job')
        self.assertEqual(self.runs, [('audio.flac', True)])

    def test_a_sound_that_the_user_deletes_takes_resume_away(self):              # #271
        for shown_first in (True, False):
            with self.subTest(shown_first=shown_first):
                tid = self.failed_recording()
                if shown_first:
                    window = self.window(None)
                    window.open_transcript(tid)
                    self.assertEqual(self.offered(window, tid), (True, True), 'the control')
                self.assertTrue(self.store.delete_audio(tid))
                if not shown_first:
                    window = self.window(None)
                    window.open_transcript(tid)
                self.assertEqual(self.offered(window, tid), (False, False))
                self.assertFalse(self.queue.resume(tid))
                # a conversion that ended during the deletion leaves its FLAC for a moment
                with open(os.path.join(self.store.folder(tid), 'audio.flac'), 'wb') as f:
                    f.write(b'x')
                window.refresh_lists()
                self.assertEqual(self.offered(window, tid), (False, False))
                self.assertFalse(self.queue.resume(tid))

    def test_the_list_follows_the_sound_with_nothing_open(self):                 # #271
        tid = self.failed_recording()
        window = self.window(None)
        self.assertEqual(self.offered(window, tid), (True, False), 'the control')
        self.assertTrue(self.store.delete_audio(tid))
        self.assertEqual(self.offered(window, tid), (False, False))

    def test_the_list_follows_the_text_when_the_source_went_away(self):          # #271
        record = self.failed('engine_lost')
        window = self.window(None)
        os.remove(record.source_path)               # nothing tells the program
        self.assertTrue(self.offered(window, record.id)[0], 'the control')
        window.open_transcript(record.id)
        self.assertEqual(self.offered(window, record.id), (False, False))

    def test_an_interrupted_recording_without_sound_is_not_told_to_resume(self):
        tid = self.failed_recording()
        self.store.set_status(tid, tstore.INTERRUPTED)
        window = self.window(None)
        window.open_transcript(tid)
        self.assertEqual(self.offered(window, tid), (True, True), 'the control')
        self.assertTrue(self.store.delete_audio(tid))
        self.assertEqual(self.offered(window, tid), (False, False))

    def test_no_file_is_looked_at_for_a_transcript_that_grows(self):             # repaint-cost.md
        done = self.transcript(name='done.mp4')
        running = self.store.create_recording('Program 1', 'm', 'b')
        window = self.window(None, show=False)
        self.failed('engine_lost')
        with mock.patch.object(self.store, 'source_state', side_effect=AssertionError('a file')), \
                mock.patch.object(tstore.os.path, 'isfile', side_effect=AssertionError('a file')), \
                mock.patch.object(window, 'refresh_lists') as rebuilt:
            for tid in (running.id, done.id):
                self.store.append_cues(tid, cues(1), 1.0)
        rebuilt.assert_not_called()

    def test_delete_multiple_transcripts_asks_first(self):
        keep = self.transcript(name='keep.mp4')
        drop_a = self.transcript(name='a.mp4')
        drop_b = self.transcript(name='b.mp4')
        window = self.window(None)
        self.assertFalse(window.delete_button.isEnabled())
        window.set_checked(drop_a.id)
        window.set_checked(drop_b.id)
        self.assertTrue(window.delete_button.isEnabled())
        with mock.patch.object(tw.Modal, 'confirm', return_value=False) as ask:
            self.assertFalse(window.delete_selected())
        ask.assert_called_once()
        self.assertIn('2', ask.call_args.args[2])
        self.assertEqual((ask.call_args.kwargs['yes'], ask.call_args.kwargs['variant']), ('刪除', 'red'))
        self.assertEqual(len(self.store.list()), 3, 'declining deletes nothing')
        with mock.patch.object(tw.Modal, 'confirm', return_value=True) as ask:
            self.assertTrue(window.delete_selected())
        ask.assert_called_once()
        self.assertEqual([t.id for t in self.store.list()], [keep.id])
        self.assertEqual(window.past_table.row_count(), 1)
        self.assertFalse(os.path.exists(os.path.join(self.store.root, drop_a.id)))

    def test_one_that_cannot_be_deleted_is_reported_and_stays(self):            # #354
        first, second = self.transcript(name='a.mp4'), self.transcript(name='b.mp4')
        stays, goes = sorted((first.id, second.id))
        window = self.window(None)
        for tid in (stays, goes):
            window.set_checked(tid)
        simulate.arm('transcript-delete')
        self.addCleanup(simulate.disarm)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(tw.error_log, 'report') as report:
            self.assertFalse(window.delete_selected())
        report.assert_called_once_with(self.store.delete_error, stage='transcript-delete')
        self.assertIsInstance(self.store.delete_error, PermissionError)
        self.assertEqual(window._past_ids, [stays])
        self.assertEqual(window._checked, {stays})
        with mock.patch.object(tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(tw.error_log, 'report') as report:
            self.assertTrue(window.delete_selected(), 'the next try')
        report.assert_not_called()
        self.assertEqual(os.listdir(self.store.root), [])

    def recording(self, status=tstore.DONE):
        """A transcript of a recording, its sound in its folder."""
        made = self.store.create_recording('Finch Player', 'model.bin', 'whisper.cpp')
        with open(os.path.join(self.store.folder(made.id), 'audio.wav'), 'wb') as f:
            f.write(b'x' * 100)
        self.store.set_audio(made.id, 'audio.wav', 10.0)
        self.store.set_status(made.id, status)
        return made

    def test_the_sound_is_let_go_before_its_folder_is_deleted(self):       # #376
        # Windows removes no file that is open, and the keeper may be reading this one
        gone, stays = self.recording(), self.recording()
        order, window = [], self.window(None)
        window.keeper = mock.Mock(release=lambda tid: order.append(('release', tid)),
                                  keep=lambda tid: order.append(('keep', tid)))
        for tid in (gone.id, stays.id):
            window.set_checked(tid)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(tw.error_log, 'report'), \
                mock.patch.object(tw.Modal, 'message'), \
                mock.patch.object(self.store, 'delete', side_effect=lambda ids: (
                    order.append(('delete', *ids)), [stays.id])[1]):
            window.delete_selected()
        ids = sorted((gone.id, stays.id))
        self.assertEqual(order, [('release', ids[0]), ('release', ids[1]), ('delete', *ids),
                                 ('keep', stays.id)])

    def test_the_user_is_told_where_their_files_still_are(self):
        made = self.recording()
        export = os.path.join(self.store.folder(made.id), 'subtitles.srt')
        with open(export, 'wb') as f:
            f.write(b'theirs')
        window = self.window(None)
        window.set_checked(made.id)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(tw.Modal, 'message') as told:
            self.assertTrue(window.delete_selected())
        self.assertEqual(self.store.list(), [])
        self.assertTrue(os.path.exists(export))
        told.assert_called_once()
        self.assertIn(self.store.folder(made.id), told.call_args.args[2].replace('\u200b', ''))
        plain = self.recording()                       # the control: nothing is left, nothing is said
        window.set_checked(plain.id)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(tw.Modal, 'message') as told:
            self.assertTrue(window.delete_selected())
        told.assert_not_called()

    def test_what_is_being_recorded_is_not_deleted(self):                  # #376
        runs, plain = self.recording(tstore.RECORDING), self.transcript()
        window = self.window(None)
        window._checked = {runs.id, plain.id}
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            self.assertTrue(window.delete_selected())
        self.assertEqual([t.id for t in self.store.list()], [runs.id])

    def test_the_words_of_a_deletion_that_failed(self):
        self.assertEqual(tw.error_log.classify(PermissionError(13, 'x'), tw.error_log.TRANSCRIPT_DELETE),
                         ('export', 'transcript-not-deleted'))
        self.assertEqual(tw.error_log.code_title('transcript-not-deleted'), '逐字稿沒有刪除')

    def test_what_entered_the_queue_during_the_question_is_not_deleted(self):
        plain, runs, waits = (self.transcript(name=f'{n}.mp4') for n in 'abc')
        window = self.window(None)
        window.open_transcript(runs.id)

        def answer(*_args, **_kwargs):
            self.queue.current, self.queue.queued = runs.id, [waits.id]
            return True
        for tid in (plain.id, runs.id, waits.id):
            window.set_checked(tid)
        with mock.patch.object(tw.Modal, 'confirm', side_effect=answer):
            self.assertTrue(window.delete_selected())
        self.assertEqual({t.id for t in self.store.list()}, {runs.id, waits.id})
        self.assertIsNotNone(window.panel, 'the open one is still there')
        self.queue.current, self.queue.queued = None, []
        window.refresh_lists()
        window.set_checked(runs.id)
        with mock.patch.object(tw.Modal, 'confirm', side_effect=answer) as ask:
            self.assertFalse(window.delete_selected(), 'nothing was deleted')
        ask.assert_called_once()
        self.assertEqual({t.id for t in self.store.list()}, {runs.id, waits.id})

    def test_deleting_the_open_transcript_closes_the_review_without_rewriting_it(self):
        record = self.transcript()
        window = self.window(None)
        window.open_transcript(record.id)
        window.panel.edit.setPlainText('a draft that must not resurrect the folder')
        window.set_checked(record.id)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            window.delete_selected()
        self.assertIsNone(window.panel)
        self.assertFalse(os.path.exists(os.path.join(self.store.root, record.id)))
        window.close()
        self.assertFalse(os.path.exists(os.path.join(self.store.root, record.id)))


class OpeningFromTheList(Case):
    """#122: a click on a row of the list opens the transcript (the tick box's cell excepted), the
    open row stays highlighted, and the keys work; there is no eye button and no title."""

    def three(self):
        records = [self.transcript(name=f'{name}.mp4', n=2) for name in ('a', 'b', 'c')]
        window = self.window(None)
        order = [window._past_ids.index(r.id) for r in records]
        return window, dict(zip((r.id for r in records), order))

    def active_rows(self, window):
        # #205: the rows of fomantic-qt's table carry their state (`tr.active`)
        found = []
        for row in range(window.past_table.row_count()):
            table, at = window.past_table.place_of(row)
            if table.rows[at].state == 'active':
                found.append(row)
        return found

    def click_cell(self, window, row, column, at=None):
        table, number = window.past_table.place_of(row)
        rect = table.cell_rect(number, column)
        point = rect.center().toPoint() if at is None else (rect.topLeft() + at).toPoint()
        QTest.mouseClick(table, Qt.LeftButton, Qt.NoModifier, point)

    def test_there_is_no_eye_button_and_an_interrupted_row_keeps_only_resume(self):
        self.transcript(name='done.mp4')
        self.transcript(name='cut.mp4', status=tstore.INTERRUPTED)
        window = self.window(None)
        table = window.past_table
        words = []
        for row in range(table.row_count()):
            widget = table.cell_widget(row, 5)
            words.append(sorted(self.buttons(widget)) if widget is not None else [])
        self.assertEqual(sorted(words), [[], ['繼續']])
        everything = [b.toolTip() for b in window.findChildren(Button)]
        self.assertNotIn('開啟', everything)

    def test_a_click_on_every_cell_but_the_tick_box_opens_the_transcript(self):
        window, _rows = self.three()
        target = self.store.list()[1].id
        row = window._past_ids.index(target)
        for column in range(1, window.past_table.column_count()):
            window._show_review(None)
            self.assertIsNone(window.source)
            self.click_cell(window, row, column)
            with self.subTest(column=column):
                self.assertIsNotNone(window.source, f'column {column}')
                self.assertEqual(window.source.tid, target)
                self.assertTrue(window.panel.isVisible())

    def test_the_whole_cell_of_the_tick_box_takes_the_click_and_opens_nothing(self):
        """#460: the box is Fomantic's 17 px, so the cell around it is part of the aim."""
        window, _rows = self.three()
        table, box = window.past_table, window.past_table.cell_widget(0, 0)
        cell = table.cell_rect(0, 0)
        corners = [QPointF(2, 2), QPointF(cell.width() - 3, cell.height() - 3)]
        for at in corners:
            self.assertFalse(box.geometry().contains((cell.topLeft() + at).toPoint()), 'control: beside it')
        for n, at in enumerate(corners):
            self.click_cell(window, 0, 0, at)
            self.assertEqual(box.isChecked(), n == 0)
            self.assertEqual(window.delete_button.isEnabled(), n == 0)
        QTest.mouseClick(box, Qt.LeftButton)
        self.assertTrue(box.isChecked())
        self.assertEqual(window._checked, {window._past_ids[0]})
        self.assertIsNone(window.source)
        self.assertEqual(self.active_rows(window), [])

    def test_a_press_that_ends_in_another_cell_ticks_nothing(self):
        window, _rows = self.three()
        table, _row = window.past_table.place_of(0)
        first, second = ((table.cell_rect(row, 0).topLeft() + QPointF(2, 2)).toPoint() for row in (0, 1))
        QTest.mousePress(table, Qt.LeftButton, Qt.NoModifier, first)
        QTest.mouseRelease(table, Qt.LeftButton, Qt.NoModifier, second)
        QTest.mouseClick(table, Qt.RightButton, Qt.NoModifier, first)
        self.assertEqual(window._checked, set())
        QTest.mouseClick(table, Qt.LeftButton, Qt.NoModifier, first)
        self.assertEqual(window._checked, {window._past_ids[0]}, 'control')

    def test_the_tick_box_by_keyboard_and_screen_reader(self):
        window, _rows = self.three()
        for row, tid in enumerate(window._past_ids):
            box = window.past_table.cell_widget(row, 0)
            self.assertTrue(box.focusPolicy() & Qt.TabFocus)
            QTest.keyClick(box, Qt.Key_Space)
            self.assertIn(tid, window._checked)
            said = QAccessible.queryAccessibleInterface(box)
            self.assertEqual(said.role(), QAccessible.Role.CheckBox)
            self.assertEqual(said.text(QAccessible.Text.Name), window.past_table.cell(row, 1))
            self.assertTrue(said.state().checked)
        self.assertIsNone(window.source)

    def test_the_tick_box_is_painted_as_fomantics_and_costs_no_widget_of_it(self):
        """The library's `Checkbox` takes 13 times as long to build as a plain button (#460), and a list
        has one in each row."""
        window, _rows = self.three()
        window.set_checked(window._past_ids[1])
        self.assertEqual([w for w in window.past_table.findChildren(Checkbox)], [])
        for row, ticked in ((0, False), (1, True)):
            box, like = window.past_table.cell_widget(row, 0), Checkbox()
            self.addCleanup(like.deleteLater)
            like.setChecked(ticked)
            for track in like.tracks():
                track.jump(track.end)
            self.assertEqual(box.size(), like.sizeHint())
            pictures = []
            for widget in (box, like):
                widget.resize(like.sizeHint())
                picture = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
                picture.fill(Qt.white)
                widget.render(picture, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
                pictures.append(picture)
            self.assertEqual(pictures[0], pictures[1], f'ticked: {ticked}')

    def test_the_highlight_is_on_exactly_the_open_row_and_follows_it(self):
        window, rows = self.three()
        self.assertEqual(self.active_rows(window), [], 'nothing open: nothing highlighted')
        self.assertIsNone(window.past_table.active_row())
        for tid, row in rows.items():
            window.open_transcript(tid)
            with self.subTest(open=row):
                self.assertEqual(self.active_rows(window), [row])
                self.assertEqual(window.past_table.active_row(), row)

    def test_the_open_row_is_painted_in_the_active_colour_not_the_hover_one(self):
        from whispernib.ui import tokens
        window, rows = self.three()
        tid = next(iter(rows))
        window.open_transcript(tid)
        APP.processEvents()
        table = window.past_table
        rect = table.cell_rect(rows[tid], 1).toRect()
        colour = table.grab(rect).toImage().pixelColor(2, rect.height() // 2)
        self.assertEqual(colour.name().upper(), tokens.ROW_ACTIVE)
        self.assertNotEqual(tokens.ROW_ACTIVE, tokens.ROW_HOVER)

    def test_the_active_colour_is_fomantics_active_row(self):
        from whispernib.ui import tokens
        css_path = os.path.join(REPO, 'server', 'accounts', 'static', 'fomantic', 'fomantic.css')
        with open(css_path, encoding='utf-8') as f:
            css = f.read()
        self.assertIn('.ui.table tr.active{box-shadow:0 0 0 rgba(0,0,0,.87) inset;'
                      'background:#e0e0e0;color:rgba(0,0,0,.87)}', css)
        self.assertIn('.ui.selectable.table tr.active:hover{background:#e0e0e0;'
                      'color:rgba(0,0,0,.87)}', css)
        self.assertEqual(tokens.ROW_ACTIVE.lower(), '#e0e0e0')
        self.assertEqual(tokens.ROW_ACTIVE_TEXT, 'rgba(0, 0, 0, 0.87)')

    def test_deleting_the_open_transcript_clears_the_highlight(self):
        window, rows = self.three()
        tid = next(iter(rows))
        window.open_transcript(tid)
        self.assertEqual(len(self.active_rows(window)), 1)
        window.set_checked(tid)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            window.delete_selected()
        self.assertEqual(window.past_table.row_count(), 2)
        self.assertIsNone(window.past_table.active_row())
        self.assertEqual(self.active_rows(window), [])

    def test_deleting_another_transcript_keeps_the_highlight_on_the_open_one(self):
        window, rows = self.three()
        open_id, other = list(rows)[0], list(rows)[1]
        window.open_transcript(open_id)
        window.set_checked(other)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            window.delete_selected()
        row = window._past_ids.index(open_id)
        self.assertEqual(self.active_rows(window), [row])

    def test_the_highlight_survives_the_list_being_rebuilt(self):
        window, rows = self.three()
        tid = list(rows)[2]
        window.open_transcript(tid)
        window.refresh_lists()
        self.assertEqual(self.active_rows(window), [window._past_ids.index(tid)])

    def test_the_title_over_the_sentences_is_gone_and_its_name_is_the_description(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertFalse(hasattr(window, 'title_label'))
        self.assertFalse(hasattr(window, 'review_head'))
        texts = [label.text() for label in window.detail_column.findChildren(QLabel)]
        self.assertNotIn(SOURCE_NAME, texts)
        self.assertEqual(window.review_box.accessibleDescription(), SOURCE_NAME)
        self.assertEqual(window.panel.accessibleDescription(), SOURCE_NAME)

    def test_up_and_down_move_the_highlight_and_open_that_transcript(self):
        window, rows = self.three()
        table = window.past_table
        table.setFocus()
        QTest.keyClick(table, Qt.Key_Down)
        self.assertEqual(table.active_row(), 0, 'Down with nothing open: the first row')
        self.assertEqual(window.source.tid, window._past_ids[0])
        QTest.keyClick(table, Qt.Key_Down)
        self.assertEqual(table.active_row(), 1)
        self.assertEqual(window.source.tid, window._past_ids[1])
        QTest.keyClick(table, Qt.Key_Down)
        QTest.keyClick(table, Qt.Key_Down)
        self.assertEqual(table.active_row(), 2, 'it stops at the last row')
        QTest.keyClick(table, Qt.Key_Up)
        self.assertEqual(window.source.tid, window._past_ids[1])
        self.assertEqual(self.active_rows(window), [1])

    def test_up_with_nothing_open_takes_the_last_row(self):
        window, _rows = self.three()
        QTest.keyClick(window.past_table, Qt.Key_Up)
        self.assertEqual(window.source.tid, window._past_ids[-1])

    def test_enter_and_space_open_the_transcript(self):
        window, _rows = self.three()
        table = window.past_table
        for key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            window._show_review(None)
            table.set_active_row(2)
            QTest.keyClick(table, key)
            with self.subTest(key=key):
                self.assertEqual(window.source.tid, window._past_ids[2])

    def test_the_tick_box_is_still_reachable_with_tab_and_toggles_with_space(self):
        window, _rows = self.three()
        table = window.past_table
        self.assertTrue(table.focusPolicy() & Qt.TabFocus, 'the list is one tab stop')
        box = table.cell_widget(0, 0)
        self.assertTrue(box.focusPolicy() & Qt.TabFocus, 'and so is each tick box')
        box.setFocus()
        self.assertTrue(box.hasFocus())
        QTest.keyClick(box, Qt.Key_Space)
        self.assertTrue(box.isChecked())
        self.assertIsNone(window.source, 'Space on the box ticks it, it does not open')
        QTest.keyClick(box, Qt.Key_Space)
        self.assertFalse(box.isChecked())

    def test_a_revisit_with_a_transcript_open_creates_no_widget_and_keeps_the_highlight(self):
        window, rows = self.three()
        tid = list(rows)[1]
        window.open_transcript(tid)
        window.hide()
        APP.processEvents()
        before = set(all_widgets())
        window.show()
        APP.processEvents()
        made = [type(w).__name__ for w in all_widgets() if w not in before]
        self.assertEqual(made, [])
        self.assertEqual(self.active_rows(window), [window._past_ids.index(tid)])


class Review(Case):
    def test_rows_are_cues_with_their_time_range(self):
        record = self.transcript(n=3)
        window = self.window(None)
        self.assertTrue(window.open_transcript(record.id))
        labels = [window.panel.list.item(i).text() for i in range(window.panel.list.count())]
        self.assertEqual(labels[0], '0001  01:02:05–01:02:07  第0句 text0')
        self.assertEqual(len(labels), 3)
        self.assertFalse(hasattr(window, 'title_label'), 'no title over the sentences (#122)')
        self.assertTrue(window.export_button.isEnabled())
        self.assertFalse(window.panel.verify_button.isVisible(), 'a transcript has no 標註')

    def test_open_running_transcript_shows_live_cues(self):
        record = self.transcript(n=2, status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertEqual(window.panel.list.count(), 2)
        self.assertTrue(window.review_status.isVisible())
        self.store.append_cues(record.id, cues(2, first=2), 3745.0)
        self.assertEqual(window.panel.list.count(), 4)
        self.assertEqual(window.panel.entries[3][1], '第3句 text3')

    def growing(self, lines=300):
        record = self.transcript(n=lines, status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.resize(1200, 800)
        window.open_transcript(record.id)
        APP.processEvents()
        return record.id, window, window.panel

    def test_new_lines_do_not_build_the_old_ones_again(self):                   # #218
        tid, window, panel = self.growing()
        panel.list.setCurrentRow(3)
        self.click_row(window, 5, Qt.ShiftModifier)
        panel.edit.setPlainText('half a correction')
        first, box = panel.list.item(0), panel.edit.toPlainText()
        with mock.patch.object(panel, '_make_item', wraps=panel._make_item) as made, \
                mock.patch.object(panel, '_row_spec', wraps=panel._row_spec) as described, \
                mock.patch.object(panel, '_load_audio', side_effect=AssertionError('the sound again')):
            for at in (300, 302):
                self.store.append_cues(tid, cues(2, first=at), 9000.0 + at)
        self.assertEqual((made.call_count, described.call_count), (4, 4))
        self.assertEqual(panel.list.count(), 304)
        self.assertIs(panel.list.item(0), first)
        self.assertTrue(panel.list.item(303).text().startswith('0304  '))
        self.assertEqual(panel.selected_keys(), ['3', '4', '5'])
        self.assertEqual(panel.edit.toPlainText(), box)
        self.edit_row(window, 303, 'the last one')                              # they are rows like the others
        self.assertEqual(self.store.load(tid).cues[303].edited, 'the last one')
        self.store.append_cues(tid, cues(1, first=304), 9400.0)
        self.assertEqual(panel.list.item(303).data(cpn.Qt.UserRole), 'edit')

    def test_the_view_follows_the_end_only_from_the_end(self):                  # #218
        tid, window, panel = self.growing()
        bar = panel.list.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())
        self.store.append_cues(tid, cues(2, first=300), 9300.0)
        APP.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        self.assertTrue(panel.list.viewport().rect().contains(
            panel.list.visualItemRect(panel.list.item(301)).center()))
        bar.setValue(100)
        self.store.append_cues(tid, cues(2, first=302), 9302.0)
        APP.processEvents()
        self.assertEqual(bar.value(), 100)
        bar.setValue(bar.maximum())
        self.store.append_cues(tid, cues(1, first=304), 9304.0)
        APP.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

    def test_one_digit_more_in_the_numbers_is_in_all_rows(self):                # #226, #218
        with mock.patch.object(tw.audio_export, 'NUMBER_DIGITS', 1):
            tid, _window, panel = self.growing(9)
            self.assertTrue(panel.list.item(0).text().startswith('1  '))
            self.store.append_cues(tid, cues(1, first=9), 9000.0)
            self.assertEqual([panel.list.item(i).text()[:4] for i in (0, 9)], ['01  ', '10  '])

    def test_lines_that_come_while_the_page_is_hidden(self):
        tid, window, panel = self.growing(5)
        window.hide()
        self.store.append_cues(tid, cues(2, first=5), 9000.0)
        window.show()
        APP.processEvents()
        self.assertEqual(panel.list.count(), 7)

    def test_a_replaced_recognition_does_not_leave_the_old_one_as_a_draft(self):
        """#350: the second pass replaces the text of the line shown, which nobody touched."""
        record = self.transcript(n=2, status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.open_transcript(record.id)
        window.panel.list.setCurrentRow(0)
        self.store.review(record.id, {0: '重新辨識的字'}, 3726.0)
        self.assertEqual(window.panel.edit.toPlainText(), '重新辨識的字')
        self.assertEqual(window.panel.committed.toPlainText(), '重新辨識的字')
        window.panel.list.setCurrentRow(1)
        self.assertNotIn('0', window.source.drafts)

    def test_a_transcript_with_no_cues_yet_says_so(self):
        record = self.transcript(n=0, status=tstore.RUNNING)
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertTrue(window.panel.empty_label.isVisible())
        self.assertEqual(window.panel.empty_label.text(), '還沒有字幕')
        self.assertFalse(window.export_button.isEnabled())
        self.store.append_cues(record.id, cues(1), 3727.0)
        self.assertFalse(window.panel.empty_label.isVisible())
        self.assertEqual(window.panel.list.count(), 1)

    def test_a_failed_transcript_shows_why(self):
        record = self.transcript(n=1)
        self.store.set_status(record.id, tstore.FAILED, 'the decoder said no')
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertTrue(window.review_status.isVisible())
        self.assertEqual(window.review_status.header_text(), '轉寫失敗')
        self.assertIn('發生預期外的錯誤', window.review_status.text())
        self.assertIn('the decoder said no', window.review_status.toolTip())

    def test_edit_in_window_never_writes_corrections_files(self):
        record = self.transcript(n=3)
        window = self.window(None)
        window.open_transcript(record.id)
        with mock.patch.object(cpn, '_label_pool', side_effect=AssertionError('dictation label')), \
                mock.patch.object(cpn, 'append_rows', side_effect=AssertionError('dictation label')):
            self.edit_row(window, 1, '改過的第一句')
            self.edit_row(window, 2, window.panel.entries[2][1])     # unchanged text: no label
        self.assertEqual(self.store.load(record.id).cues[1].edited, '改過的第一句')
        self.assertIsNone(self.store.load(record.id).cues[2].edited)
        self.assertEqual(os.listdir(self.recordings), [], 'no corrections*.jsonl, no index.tsv')
        item = window.panel.list.item(1)
        self.assertEqual(item.data(cpn.Qt.UserRole), 'edit')
        self.assertIn('改過的第一句', item.text())
        self.assertFalse(window.source.refresh(), 'our own edit is not news: no list rebuild')

    def test_editing_back_to_the_recognised_text_removes_the_edit(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        self.edit_row(window, 0, 'changed')
        self.assertIsNotNone(self.store.load(record.id).cues[0].edited)
        self.edit_row(window, 0, '第0句 text0')
        self.assertIsNone(self.store.load(record.id).cues[0].edited)
        self.assertIsNone(window.panel.list.item(0).data(cpn.Qt.UserRole))
        self.assertNotIn(0, window.source.statuses)

    def test_edit_during_running_job_survives(self):
        record = self.transcript(n=3, status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.open_transcript(record.id)
        self.edit_row(window, 0, '使用者改的')
        self.store.append_cues(record.id, cues(2, first=3), 3745.0)       # the job goes on
        self.edit_row(window, 4, '新來的一條也改')
        self.store.flush()
        on_disk = TranscriptStore(root=self.store.root).load(record.id)
        self.assertEqual(len(on_disk.cues), 5)
        self.assertEqual(on_disk.cues[0].edited, '使用者改的')
        self.assertEqual(on_disk.cues[4].edited, '新來的一條也改')
        self.assertEqual(window.panel.entries[0][1], '使用者改的')
        self.assertEqual(window.panel.list.count(), 5)

    def test_only_the_open_transcript_has_its_lines_in_memory(self):
        """#324, and what was typed a moment ago is on disk before the lines go."""
        first, second = (self.transcript(name=name).id for name in ('a.mp4', 'b.mp4'))
        whole = self.store._cache
        window = self.window(None)
        wait_until(lambda: not list(whole), what='the list has the heads only')
        window.open_transcript(first)
        self.edit_row(window, 0, '改過的')
        window.panel.list.setCurrentRow(1)
        window.panel.edit.setPlainText('還沒送出的')
        self.assertEqual(self.store.load(first).drafts, {}, 'the control: not saved yet')
        window.open_transcript(second)
        wait_until(lambda: list(whole) == [second], what='the lines of the first are gone')
        kept = TranscriptStore(root=self.store.root).load(first)
        self.assertEqual((kept.cues[0].edited, kept.drafts), ('改過的', {1: '還沒送出的'}))
        window.open_transcript(first)
        self.assertEqual([c.text for c in window._all_cues()][0], '改過的')
        window.panel.list.setCurrentRow(1)
        self.assertEqual(window.panel.edit.toPlainText(), '還沒送出的')

    def test_a_transcript_whose_lines_are_damaged_says_so_and_can_be_deleted(self):
        good, bad = (self.transcript(name=name).id for name in ('good.mp4', 'bad.mp4'))
        path = os.path.join(self.store.folder(bad), 'transcript.json')
        with open(path, encoding='utf-8') as f:
            text = f.read()
        middle, end = text.index('第1句'), text.index('\n ]')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text[:middle] + text[end:])         # the lines stop in the middle of one
        with open(path, 'rb') as f:
            damaged = f.read()
        self.store = self.new_store(self.store.root)            # the next start
        window = self.window(None)
        window._open_folder = opened = mock.Mock()
        message, row = window.unreadable_message, window._past_ids.index(bad)
        self.assertFalse(message.isVisible())
        window.open_transcript(good)
        window._past_row_activated(row)
        self.assertTrue(message.isVisible())
        self.assertEqual(message.header_text(), '無法讀取這份逐字稿')
        self.assertIn('沒有更動', message.text())
        self.assertIn(path, message.text().replace('\u200b', ''))
        self.assertEqual(message.toolTip(), path)
        self.assertIsNone(window.source, 'the one shown before is not taken for it')
        self.assertFalse(window.toolbox.isVisible() or window.review_hint.isVisible())
        self.assertEqual(window.past_table.active_row(), row)
        window.unreadable_button.click()
        opened.assert_called_once_with(path)
        window.open_transcript(good)
        self.assertFalse(message.isVisible())
        window.open_transcript(bad)
        window.hide()                                   # drafts are saved here
        window.show()
        self.store.flush()
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), damaged, 'the file is not touched')
        window.set_checked(bad)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True):
            self.assertTrue(window.delete_selected())
        self.assertFalse(os.path.exists(self.store.folder(bad)))
        self.assertEqual(window._past_ids, [good])
        self.assertFalse(message.isVisible())
        self.assertTrue(window.review_hint.isVisible())

    def test_a_resume_that_cannot_be_says_why(self):                             # #359
        def damage(path):
            with open(path, encoding='utf-8') as f:
                text = f.read()
            with open(path, 'w', encoding='utf-8') as f:
                f.write(text.replace('"第1句', '第1句'))
        cases = {'damaged': (lambda t: damage(os.path.join(self.store.folder(t.id), 'transcript.json')),
                             'unreadable_message', '無法讀取這份逐字稿'),
                 'gone': (lambda t: shutil.rmtree(self.store.folder(t.id)),
                          'unreadable_message', '這份逐字稿已經不在了'),
                 'another source': (lambda t: os.utime(t.source_path, (1.0, 1.0)),
                                    'missing_message', '原始檔已經不是同一個檔案')}
        engine = dict(ffmpeg=lambda: self.ffmpeg, engine=lambda: None, unavailable=lambda: 'no_model')
        self.queue = tqueue.TranscriptQueue(self.store, **engine)
        for name, (change, message, header) in cases.items():
            with self.subTest(name):
                shown = self.transcript(name='shown.mp4').id
                tid = self.transcript(name=f'{name}.mp4', status=tstore.INTERRUPTED).id
                window = self.window(None)
                window.open_transcript(shown)
                cell = window.past_table.cell_widget(window._past_ids.index(tid), tw.RESUME_COLUMN)
                change(self.store.head(tid))
                self.buttons(cell)['繼續'].click()
                self.assertFalse(self.queue.active())
                said = getattr(window, message)
                self.assertTrue(said.isVisible())
                self.assertEqual(said.header_text(), header)

    def test_a_row_whose_file_somebody_else_deleted_does_not_show_the_one_before(self):       # #351
        for whole in (True, False):         # the folder too, or only the file
            with self.subTest(whole):
                gone, before = (self.transcript(name=name).id for name in ('gone.mp4', 'before.mp4'))
                window = self.window(None)
                window.open_transcript(before)
                folder = self.store.folder(gone)
                shutil.rmtree(folder)
                if not whole:
                    os.mkdir(folder)
                row = window._past_ids.index(gone)
                window.past_table.setFocus()
                window._past_row_activated(row)             # what Up / Down ends in
                self.assertIsNone(window.source)
                self.assertEqual(window.past_table.active_row(), row)
                message = window.unreadable_message
                self.assertTrue(message.isVisible())
                self.assertEqual(message.header_text(), '這份逐字稿已經不在了')
                self.assertIn(folder, message.text().replace('\u200b', ''))
                self.assertEqual(window.unreadable_button.isVisible(), not whole)
                window.open_transcript(before)
                self.assertFalse(message.isVisible())
                self.assertIsNotNone(window.source)

    def test_a_transcript_that_cannot_be_saved_is_said_once_and_until_it_is(self):       # #351
        first, second = (self.transcript(name=name).id for name in ('a.mp4', 'b.mp4'))
        window = self.window(None)
        window._open_folder = opened = mock.Mock()
        message = window.unsaved_message
        self.assertFalse(message.isVisible())
        with mock.patch.object(tw.error_log, 'report') as report:
            with mock.patch.object(tstore.os, 'replace', side_effect=OSError(28, 'No space left')):
                for text in ('x', 'y', 'z'):
                    self.store.set_edit(first, 0, text)
                self.assertEqual(report.call_count, 1)
                (error,), words = report.call_args
                self.assertEqual((error.transcript_name, words), ('a.mp4', {'stage': 'transcript-save'}))
                self.assertTrue(message.isVisible())
                self.assertEqual(message.header_text(), '還沒有存檔：a.mp4')
                for text in ('x', 'y', 'z'):
                    self.store.set_edit(second, 0, text)
                self.assertEqual(report.call_count, 2)
                self.assertEqual(message.header_text(), '還沒有存檔：a.mp4、b.mp4')
                window.retry_button.click()
                self.assertTrue(message.isVisible())
                window.unsaved_folder_button.click()
                self.assertEqual(os.path.dirname(opened.call_args.args[0]), self.store.folder(first))
            window.retry_button.click()
            self.assertFalse(message.isVisible())
            self.assertEqual(report.call_count, 2)

    def test_the_switch_for_a_save_that_fails(self):              # #351
        tid = self.transcript().id
        window = self.window(None)
        simulate.arm('transcript-save')
        self.addCleanup(simulate.disarm)
        with mock.patch.object(tw.error_log, 'report') as report:
            self.store.set_edit(tid, 0, 'x')
            self.store.retry()
        self.assertTrue(window.unsaved_message.isVisible())
        entry = tw.error_log.ErrorLog(os.path.join(self.tmp, 'errors.json')).report(
            *report.call_args.args, **report.call_args.kwargs)
        self.assertEqual((entry['category'], entry['code']), ('export', 'transcript-not-saved'))
        self.assertEqual(tw.error_log.entry_title(entry), '逐字稿還沒有存檔')
        self.assertIn(SOURCE_NAME, tw.error_log.entry_hint(entry))
        self.assertIn(SOURCE_NAME, tw.error_log.entry_summary(entry))
        self.store.retry()
        self.assertFalse(window.unsaved_message.isVisible())
        self.assertEqual(simulate.armed(), [])

    def test_range_selection_survives_a_live_append(self):
        record = self.transcript(n=6, status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.open_transcript(record.id)
        self.click_row(window, 1)
        self.click_row(window, 3, Qt.ShiftModifier)
        self.assertEqual(window.panel.selected_keys(), ['1', '2', '3'])
        self.store.append_cues(record.id, cues(1, first=6), 3760.0)
        self.assertEqual(window.panel.list.count(), 7)
        self.assertEqual(window.panel.selected_keys(), ['1', '2', '3'])

    def test_a_typed_draft_comes_back_and_is_saved_after_the_pause(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        window.panel.list.setCurrentRow(1)
        window.panel.edit.setPlainText('還沒送出的字')
        self.assertTrue(window.source._draft_timer.isActive())
        self.assertEqual(self.store.load(record.id).drafts, {})
        window.source.flush_drafts()
        self.assertEqual(self.store.load(record.id).drafts, {1: '還沒送出的字'})
        reopened = self.window(None)
        reopened.open_transcript(record.id)
        reopened.panel.list.setCurrentRow(0)
        reopened.panel.list.setCurrentRow(1)
        self.assertEqual(reopened.panel.edit.toPlainText(), '還沒送出的字')

    def test_the_row_audio_is_the_cues_clip(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        wait_until(lambda: window.panel.player.source() == '0', what='the first clip')
        self.assertGreater(len(window.panel.player.samples()), 0)
        window.panel.list.setCurrentRow(1)
        wait_until(lambda: window.panel.player.source() == '1', what='the second clip')
        self.assertEqual(window.panel.timeline.message(), '')

    def test_a_file_that_cannot_be_read_is_refused_in_the_users_language(self):      # #271
        record = self.transcript()
        window = self.window(None)
        window.open_transcript(record.id)
        found = os.path.join(self.tmp, 'found.mp4')
        for error, ffmpeg, said in (
                (tw.media.MediaError('decode_failed', f'{found}: Invalid data'), self.ffmpeg,
                 '無法讀取這個檔案的聲音'),
                (tw.media.MediaError('no_audio', 'the file has no audio stream'), self.ffmpeg, '沒有聲音'),
                (None, None, 'FFmpeg')):
            with self.subTest(said=said):
                self.ffmpeg = ffmpeg
                with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=(found, '')), \
                        mock.patch.object(tw.media, 'probe_duration', side_effect=error), \
                        mock.patch.object(tw.Modal, 'message') as message:
                    self.assertFalse(window.relocate())
                _parent, header, text = message.call_args.args
                self.assertEqual(header, '無法讀取這個檔案')
                self.assertIn(said, text)
                for raw in ('Invalid data', 'audio stream', 'no_ffmpeg', found):
                    self.assertNotIn(raw, text)

    def test_missing_source_shows_text_only_and_relocate(self):
        record = self.transcript(n=2)
        os.remove(record.source_path)
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertEqual(window.panel.list.count(), 2, 'the text is still there')
        self.assertTrue(window.missing_message.isVisible())
        self.assertEqual(window.missing_message.header_text(), '找不到原始檔')
        self.assertEqual(window.panel.timeline.message(), '找不到原始檔')
        self.assertIsNone(window.panel.player.source())
        # a different file of the same name is refused, the right file is accepted
        wrong = os.path.join(self.tmp, 'wrong.mp4')
        with open(wrong, 'wb') as f:
            f.write(b'x' * 7)
        with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=(wrong, '')), \
                mock.patch.object(tw.Modal, 'message') as refused:
            self.assertFalse(window.relocate())
        refused.assert_called_once()
        self.assertTrue(window.missing_message.isVisible())
        moved = os.path.join(self.tmp, 'moved 會議.mp4')
        with open(moved, 'wb') as f:
            f.write(b'x' * 1000)
        with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=(moved, '')):
            self.assertTrue(window.relocate())
        self.assertFalse(window.missing_message.isVisible())
        self.assertEqual(self.store.load(record.id).source_path, moved)
        wait_until(lambda: window.panel.player.source() == '0', what='audio after relocating')

    def test_the_sound_of_a_recording_is_gone(self):         # #376
        """Its file is in our own folder: there is no other one to choose."""
        made = self.store.create_recording('Finch Player', 'model.bin', 'whisper.cpp')
        self.store.set_audio(made.id, 'audio.wav', 10.0)
        self.store.append_cues(made.id, [tstore.TranscriptCue(0.0, 2.0, 'one')], 10.0)
        self.store.set_status(made.id, tstore.DONE)
        file = self.transcript(name='gone.mp4', n=2)
        os.remove(file.source_path)
        window = self.window(None)
        window.open_transcript(made.id)
        message = window.missing_message
        self.assertTrue(message.isVisible())
        self.assertEqual(message.header_text(), '找不到這段錄音的聲音')
        self.assertIn('文字還在', message.text())
        self.assertNotIn('選擇', message.text())
        self.assertFalse(window.relocate_button.isVisible())
        self.assertEqual(window.panel.timeline.message(), message.header_text(), 'one reason')
        window.toolbox.set_whole(True)
        with mock.patch.object(tw.Modal, 'message') as said, mock.patch.object(tw.Modal, 'confirm') as asked:
            self.assertIsNone(window.export_audio())
        self.assertEqual(said.call_args.args[1:], (message.header_text(), message.text()))
        asked.assert_not_called()
        window.open_transcript(file.id)         # control: a file can be chosen again
        self.assertTrue(window.relocate_button.isVisible())
        self.assertEqual(message.header_text(), '找不到原始檔')

    def test_a_changed_file_of_the_same_name_is_treated_as_missing(self):
        record = self.transcript(n=1)
        with open(record.source_path, 'wb') as f:
            f.write(b'y' * 3)
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertTrue(window.missing_message.isVisible())
        self.assertIsNone(window.panel.player.source())

    def test_another_file_in_the_place_of_the_source_is_called_that(self):       # #359
        other = self.transcript(name='other.mp4', n=2, status=tstore.INTERRUPTED)
        gone = self.transcript(name='gone.mp4', n=2, status=tstore.INTERRUPTED)
        window = self.window(None)
        window.open_transcript(other.id)
        self.assertIn('按「繼續」', window.review_status.text())
        os.utime(other.source_path, (1.0, 1.0))
        os.remove(gone.source_path)
        window.open_transcript(gone.id)
        self.assertEqual(window.missing_message.header_text(), '找不到原始檔')
        window.open_transcript(other.id)
        message = window.missing_message
        self.assertTrue(message.isVisible())
        self.assertEqual(message.header_text(), '原始檔已經不是同一個檔案')
        window.panel.list.setCurrentRow(1)
        self.assertEqual(window.panel.timeline.message(), message.header_text(), 'one reason')
        window.toolbox.set_whole(True)
        with mock.patch.object(tw.Modal, 'confirm', return_value=False) as confirm:
            self.assertIsNone(window.export_audio())
        self.assertEqual(confirm.call_args.args[1:3], (message.header_text(), message.text()))
        self.assertIn('不能繼續', message.text())
        self.assertNotIn('按「繼續」', window.review_status.text())
        cell = window.past_table.cell_widget(window._past_ids.index(other.id), tw.RESUME_COLUMN)
        self.assertIsNone(cell)
        # the same recording with another time: the user points at it, and it goes on
        with mock.patch.object(QFileDialog, 'getOpenFileName', return_value=(other.source_path, '')):
            self.assertTrue(window.relocate())
        self.assertFalse(message.isVisible())
        self.assertIn('按「繼續」', window.review_status.text())


class Exporting(Case):
    def test_shift_range_export_uses_absolute_times_and_range_name(self):
        record = self.transcript(n=6)
        window = self.window(None)
        window.open_transcript(record.id)
        self.click_row(window, 1)
        self.click_row(window, 3, Qt.ShiftModifier)
        dialog = window.toolbox
        self.assertFalse(dialog.whole(), 'a Shift range defaults to the range')
        self.assertEqual(dialog.suggested_name(), f'{os.path.splitext(SOURCE_NAME)[0]}'
                                                  '_010210-010222.srt')
        target = os.path.join(self.tmp, 'range.srt')
        dialog.write(target)
        with open(target, 'rb') as f:
            text = f.read().decode('utf-8-sig')
        self.assertIn('01:02:10,000 --> 01:02:12,000', text)
        self.assertIn('01:02:20,000 --> 01:02:22,000', text)
        self.assertIn('第1句', text)
        self.assertIn('第3句', text)
        for outside in ('第0句', '第4句', '第5句'):
            self.assertNotIn(outside, text)
        dialog.set_whole(True)
        self.assertEqual(len(dialog.chosen_cues()), 6)

    def test_no_dialog_proposes_the_folder_that_the_program_deletes(self):
        """The export of a recording started in the folder of the transcript, and deleting the
        transcript deleted what was exported."""
        made = Lists.recording(self)
        self.store.append_cues(made.id, cues(2), 3725.0)
        inside = self.store.create(self.store.load(made.id).source_path, 10.0, 'model.bin', 'whisper.cpp')
        self.store.set_status(inside.id, tstore.DONE)
        window = self.window(None)
        dialog = window.toolbox
        asked = []

        def save(_parent, _caption, start, *_rest):
            asked.append(os.path.dirname(start))
            return '', ''

        def folder(_parent, _caption, start, *_rest):
            asked.append(start)
            return ''
        clips = [mock.Mock(number=1, start=0.0, end=1.0, text='a', total=1, duration=1.0)]
        for what, tid in (('a recording', made.id), ('a file that lies in the store', inside.id)):
            with self.subTest(what), mock.patch.object(QFileDialog, 'getSaveFileName', save), \
                    mock.patch.object(QFileDialog, 'getExistingDirectory', folder), \
                    mock.patch.object(export_toolbox.ExportToolbox, 'suggested_audio_name',
                                      return_value='x.wav'):
                window.open_transcript(tid)
                asked.clear()
                dialog.ask_path()
                dialog.ask_audio_target(clips)
                dialog.ask_audio_target(clips * 2)
                self.assertEqual(len(asked), 3)
                root = os.path.realpath(self.store.root)
                self.assertEqual([path for path in asked if os.path.realpath(path).startswith(root)], [])
        own = self.transcript(name='theirs.mp4')       # the control: the user's own file
        window.open_transcript(own.id)
        with mock.patch.object(QFileDialog, 'getSaveFileName', save):
            asked.clear()
            dialog.ask_path()
        self.assertEqual(asked, [self.tmp])

    def test_export_carries_the_edited_text(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        self.edit_row(window, 0, '改好的字')
        dialog = window.toolbox
        dialog.set_whole(True)
        dialog.set_format('txt')
        self.assertIn('改好的字', dialog.encoded().decode('utf-8'))
        self.assertNotIn('第0句', dialog.encoded().decode('utf-8'))

    def test_export_button_runs_the_toolbox(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        with mock.patch.object(tw.ExportToolbox, 'export', return_value='/x/y.srt') as run:
            window.export_button.click()
        run.assert_called_once()

    def test_the_toolbox_follows_the_selected_rows_of_the_list(self):
        record = self.transcript(n=6)
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertTrue(window.toolbox.whole())
        self.click_row(window, 1)
        self.click_row(window, 3, Qt.ShiftModifier)
        self.assertFalse(window.toolbox.whole(), 'three rows selected: the range is the selection')
        self.assertEqual(len(window.toolbox.chosen_cues()), 3)
        index = window.toolbox.range_group.options().index('selection')
        self.assertIn('3', window.toolbox.range_group.buttons[index].text())

    def test_the_toolbox_is_under_the_sentences_and_only_with_one_open(self):
        record = self.transcript(n=2)
        window = self.window(None)
        self.assertFalse(window.toolbox.isVisible(), 'nothing is open: nothing to export')
        window.open_transcript(record.id)
        self.assertTrue(window.toolbox.isVisible())
        top = window.toolbox.mapTo(window, QPoint(0, 0)).y()
        panel_bottom = window.panel.mapTo(window, QPoint(0, window.panel.height())).y()
        self.assertGreaterEqual(top, panel_bottom, 'the toolbox is under the sentences')
        self.assertEqual(window.toolbox.parentWidget(), window.detail_column)

    def test_a_transcript_without_lines_has_nothing_to_export(self):
        record = self.transcript(n=0)
        window = self.window(None)
        window.open_transcript(record.id)
        self.assertFalse(window.export_button.isEnabled())

    def test_the_style_chosen_in_the_toolbox_is_in_the_file_the_page_writes(self):
        from whispernib.transcripts.subtitles import Style
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        window.toolbox.set_format('vtt')
        window.toolbox.set_whole(True)
        window.toolbox.set_style(Style('#FFFF00', '#000000', 50, 'medium'))
        target = os.path.join(self.tmp, 'styled.vtt')
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')):
            self.assertEqual(window.export(), target)
        with open(target, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('color: #FFFF00;', text)
        self.assertIn('第0句', text)

    def export_to(self, window, target):
        with mock.patch.object(tw.ExportToolbox, 'export', return_value=target):
            window.export_button.click()

    def test_a_written_export_shows_no_notice_but_the_folder_button_joins_export(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        button = window.toolbox.open_folder_button
        self.assertFalse(button.isVisible(), 'nothing exported yet')
        target = os.path.join(self.tmp, 'exported', 'talk.srt')
        self.export_to(window, target)
        self.assertFalse(hasattr(window, 'export_notice'), 'there is no separate notice any more')
        self.assertTrue(button.isVisible())
        self.assertIs(button.parentWidget(), window.toolbox.export_button.parentWidget(),
                      'one group with 「匯出字幕」')
        self.assertEqual(window.toolbox.export_button.corners, (True, False, False, True))
        self.assertEqual(button.corners, (False, True, True, False))

    def test_the_folder_button_tooltip_lists_the_folder_and_the_exported_files(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        folder = os.path.join(self.tmp, 'exported')
        self.export_to(window, os.path.join(folder, '會議.srt'))
        self.export_to(window, os.path.join(folder, '會議.vtt'))
        lines = window.toolbox.open_folder_button.toolTip().split('\n')
        self.assertEqual(lines[0], '開啟匯出資料夾')
        self.assertEqual(lines[1:], [folder, '• 會議.srt', '• 會議.vtt'])
        self.assertEqual(window.toolbox.open_folder_button.accessibleName(), '開啟匯出資料夾')

    def test_a_click_on_the_folder_button_calls_the_opener_with_the_last_file(self):
        record = self.transcript(n=2)
        opened = []
        window = self.window(None)
        window.toolbox._opener = opened.append
        window.open_transcript(record.id)
        target = os.path.join(self.tmp, 'exported', 'talk.srt')
        self.export_to(window, target)
        window.toolbox.open_folder_button.click()
        self.assertEqual(opened, [target])

    def test_the_view_takes_the_opener_as_a_keyword(self):
        record = self.transcript(n=2)
        opened = []
        window = tw.TranscriptsView(
            self.queue, self.store, lambda: None, lambda: None, lambda: None,
            ffmpeg=lambda: self.ffmpeg, open_folder=opened.append)
        self.windows.append(window)
        window.show()
        window.open_transcript(record.id)
        self.export_to(window, '/x/y.srt')
        window.toolbox.open_folder_button.click()
        self.assertEqual(opened, ['/x/y.srt'])

    def test_the_real_opener_opens_the_folder_of_the_file(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        target = os.path.join(self.tmp, 'exported', 'talk.srt')
        self.export_to(window, target)
        with mock.patch.object(QDesktopServices, 'openUrl', return_value=True) as open_url:
            window.toolbox.open_folder_button.click()
        open_url.assert_called_once()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), os.path.dirname(target))

    def test_a_cancelled_export_leaves_the_button_hidden(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        self.export_to(window, None)
        self.assertFalse(window.toolbox.open_folder_button.isVisible())

    def test_the_button_follows_the_transcript_shown(self):
        first = self.transcript(n=2)
        other = self.transcript(name='other.mp4', n=2)
        window = self.window(None)
        button = window.toolbox.open_folder_button
        window.open_transcript(first.id)
        self.export_to(window, '/x/y.srt')
        self.assertTrue(button.isVisible())
        window.open_transcript(other.id)
        self.assertFalse(button.isVisible(), 'another transcript: nothing exported for it')
        self.export_to(window, '/x/z.srt')
        self.assertTrue(button.isVisible())
        self.assertNotIn('y.srt', button.toolTip(), 'the files of the first are not this one\'s')
        window.open_transcript(first.id)
        self.assertTrue(button.isVisible(), 'the first one was exported')
        self.assertIn('y.srt', button.toolTip())
        self.assertNotIn('z.srt', button.toolTip())

    def test_closing_the_review_hides_the_button(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        self.export_to(window, '/x/y.srt')
        window._show_review(None)
        self.assertFalse(window.toolbox.open_folder_button.isVisible())

    def test_an_export_opens_no_window_and_posts_no_message(self):
        from shown_windows_support import ShownWindows
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        with ShownWindows(allowed=[window.window()]) as shown:
            self.export_to(window, os.path.join(self.tmp, 'exported', 'talk.srt'))
            for _ in range(10):
                APP.processEvents()
        self.assertFalse(shown.seen, shown.report())
        positive = [m for m in window.findChildren(tw.Message) if m.isVisible()
                    and m is not window.review_status]
        self.assertEqual(positive, [], 'no message says where the file went')


class AudioExport(Case):
    """#123: 「匯出音訊」 writes the audio of each line as a file of its own, cut from the SOURCE
    file by FFmpeg on a thread of its own. tests/fake_ffmpeg.py is the ffmpeg here (it records its
    command line and writes some bytes); tests/test_audio_export.py runs the real one."""

    def setUp(self):
        super().setUp()
        self.record = os.path.join(self.tmp, 'record.jsonl')
        self.pid_file = os.path.join(self.tmp, 'fake.pid')
        self.dest = os.path.join(self.tmp, 'dest')
        os.makedirs(self.dest)
        self.ffmpeg = self.ffmpeg_dir.make(pcm=b'AUDIO' * 20, record=self.record)
        self.reported = []
        patch = mock.patch.object(tw.error_log, 'report',
                                  side_effect=lambda exc, stage=None, fallback=None:
                                  self.reported.append((exc, stage)))
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        for window in self.windows:
            window.cancel_audio_export()
            window.wait_for_audio_export()
        super().tearDown()

    def argvs(self):
        """The command lines of the clips this export cut (the row's own playback decode, which
        also records, is not one: it has no `-sample_fmt`)."""
        import json
        if not os.path.exists(self.record):
            return []
        with open(self.record, encoding='utf-8') as f:
            lines = [json.loads(line)['argv'] for line in f]
        return [argv for argv in lines if '-sample_fmt' in argv]

    def opened(self, n=3, **kwargs):
        record = self.transcript(n=n, **kwargs)
        window = self.window(None)
        window.open_transcript(record.id)
        return window, record

    def run_export(self, window, save=None, folder=None):
        """Click the button with the dialogs answered, and wait for the export to end."""
        with mock.patch.object(QFileDialog, 'getSaveFileName',
                               return_value=(save or '', '')) as save_dialog, \
                mock.patch.object(QFileDialog, 'getExistingDirectory',
                                  return_value=folder or '') as folder_dialog:
            job = window.export_audio()
        if job is not None:
            wait_until(lambda: not window.audio_exporting(), what='the audio export')
            APP.processEvents()
        return job, save_dialog, folder_dialog

    def stem(self):
        return os.path.splitext(SOURCE_NAME)[0]

    # -- one line ---------------------------------------------------------------------------

    def test_one_selected_line_asks_for_a_file_and_writes_that_one_file(self):
        window, _record = self.opened()
        self.click_row(window, 2)
        window.toolbox.set_whole(False)
        target = os.path.join(self.dest, 'clip.wav')
        job, save, folder = self.run_export(window, save=target)
        self.assertIsNotNone(job)
        folder.assert_not_called()
        self.assertEqual(os.path.basename(save.call_args.args[2]),
                         f'{self.stem()}_0003_01-02-15.000.wav')
        self.assertEqual(os.listdir(self.dest), ['clip.wav'])
        argv = self.argvs()[0]
        self.assertEqual(argv[argv.index('-ss') + 1], '3735.000')
        self.assertEqual(argv[argv.index('-t') + 1], '2.000')
        self.assertEqual(argv[argv.index('-i') + 1], window.source.transcript().source_path,
                         'cut from the SOURCE file')
        self.assertEqual(window.toolbox.exported(), [target])

    def test_a_transcript_of_one_line_is_one_file_too(self):
        window, _record = self.opened(n=1)
        job, save, folder = self.run_export(window, save=os.path.join(self.dest, 'only.wav'))
        save.assert_called_once()
        folder.assert_not_called()
        self.assertEqual(os.listdir(self.dest), ['only.wav'])

    # -- several lines ----------------------------------------------------------------------

    def test_all_the_lines_make_a_new_folder_with_the_clips_and_segments_csv(self):
        import csv
        window, _record = self.opened()
        job, save, folder = self.run_export(window, folder=self.dest)
        save.assert_not_called()
        made = os.path.join(self.dest, f'{self.stem()} 音訊片段')
        self.assertEqual(sorted(os.listdir(made)),
                         ['0001_01-02-05.000.wav', '0002_01-02-10.000.wav',
                          '0003_01-02-15.000.wav', 'segments.csv'])
        self.assertEqual(os.listdir(self.dest), [os.path.basename(made)], 'one new folder')
        with open(os.path.join(made, 'segments.csv'), encoding='utf-8-sig', newline='') as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], ['file', 'start', 'end', 'text'])
        self.assertEqual(rows[2], ['0002_01-02-10.000.wav', '01:02:10.000', '01:02:12.000',
                                   '第1句 text1'])
        self.assertEqual(len(self.argvs()), 3)

    def test_the_csv_carries_the_edited_text(self):
        window, _record = self.opened()
        self.edit_row(window, 1, '改過的句子')
        self.run_export(window, folder=self.dest)
        made = os.path.join(self.dest, f'{self.stem()} 音訊片段')
        with open(os.path.join(made, 'segments.csv'), encoding='utf-8-sig') as f:
            self.assertIn('改過的句子', f.read())

    def test_the_english_folder_is_named_audio_segments(self):
        use_language('en')
        try:
            window, _record = self.opened()
            self.run_export(window, folder=self.dest)
        finally:
            use_language('zh_TW')           # this module runs under zh_TW (zh_tw_module)
        self.assertEqual(os.listdir(self.dest), [f'{self.stem()} audio segments'])

    def test_a_second_export_never_overwrites_the_first_it_makes_2_then_3(self):
        window, _record = self.opened()
        for _ in range(3):
            self.run_export(window, folder=self.dest)
        base = f'{self.stem()} 音訊片段'
        self.assertEqual(sorted(os.listdir(self.dest)), sorted([base, f'{base} (2)', f'{base} (3)']))
        for name in os.listdir(self.dest):
            self.assertEqual(len(os.listdir(os.path.join(self.dest, name))), 4, name)

    def test_a_shift_range_is_numbered_by_its_place_in_the_transcript(self):
        window, _record = self.opened(n=4)
        self.click_row(window, 1)
        self.click_row(window, 3, Qt.ShiftModifier)
        self.assertFalse(window.toolbox.whole(), 'two rows or more select the range')
        self.run_export(window, folder=self.dest)
        made = os.path.join(self.dest, f'{self.stem()} 音訊片段')
        self.assertEqual(sorted(n for n in os.listdir(made) if n.endswith('.wav')),
                         ['0002_01-02-10.000.wav', '0003_01-02-15.000.wav', '0004_01-02-20.000.wav'])

    # -- the numbers of the sentence list (#226) --------------------------------------------

    def numbers(self, window):
        """The number each row of the list starts with."""
        return [window.panel.list.item(i).text().split()[0]
                for i in range(window.panel.list.count())]

    def exported_numbers(self):
        made = os.path.join(self.dest, f'{self.stem()} 音訊片段')
        return sorted(name.split('_')[0] for name in os.listdir(made) if name.endswith('.wav'))

    def test_the_numbers_in_the_list_are_the_numbers_of_the_exported_files(self):
        window, record = self.opened(n=4)
        self.assertEqual(self.numbers(window), ['0001', '0002', '0003', '0004'])
        self.edit_row(window, 1, '改過的句子')     # an edit does not renumber
        self.store.append_cues(record.id, cues(2, first=4), 3760.0)
        self.assertEqual(self.numbers(window), ['0001', '0002', '0003', '0004', '0005', '0006'])
        self.assertTrue(window.toolbox.whole(), 'one selected row: all lines are the default')
        self.run_export(window, folder=self.dest)
        self.assertEqual(self.exported_numbers(), self.numbers(window))

    def test_a_selection_exports_the_numbers_its_rows_show(self):
        window, _record = self.opened(n=5)
        self.click_row(window, 2)
        self.click_row(window, 4, Qt.ShiftModifier)
        self.run_export(window, folder=self.dest)
        self.assertEqual(self.exported_numbers(), self.numbers(window)[2:5])

    def test_past_9999_lines_the_list_and_the_file_names_widen_together(self):
        window, _record = self.opened(n=10000)
        numbers = self.numbers(window)
        self.assertEqual((numbers[0], numbers[1], numbers[-1]), ('00001', '00002', '10000'))
        self.click_row(window, 1)
        window.toolbox.set_whole(False)
        _job, save, _folder = self.run_export(window, save=os.path.join(self.dest, 'one.wav'))
        self.assertIn('_00002_', save.call_args.args[2])
        self.click_row(window, 2, Qt.ShiftModifier)
        self.run_export(window, folder=self.dest)
        self.assertEqual(self.exported_numbers(), ['00002', '00003'],
                         'as wide as in the list, though no exported number needs it')

    # -- the format -------------------------------------------------------------------------

    def test_wav_is_16_bit_pcm_at_the_source_rate_and_channels(self):
        window, _record = self.opened()
        self.run_export(window, folder=self.dest)
        self.assertEqual(len(self.argvs()), 3)
        for argv in self.argvs():
            self.assertEqual(argv[argv.index('-c:a') + 1], 'pcm_s16le')
            self.assertEqual(argv[argv.index('-f') + 1], 'wav')
            for option in ('-ar', '-ac'):
                self.assertNotIn(option, argv)

    def test_flac_is_used_when_it_is_chosen_in_the_advanced_section_and_the_choice_stays(self):
        import json
        window, _record = self.opened()
        window.toolbox.advanced_toggle.setChecked(True)
        window.toolbox.audio_group.buttons[1].click()
        self.assertEqual(window.toolbox.audio_format(), 'flac')
        self.run_export(window, folder=self.dest)
        made = os.path.join(self.dest, f'{self.stem()} 音訊片段')
        self.assertEqual(sorted(os.listdir(made)),
                         ['0001_01-02-05.000.flac', '0002_01-02-10.000.flac',
                          '0003_01-02-15.000.flac', 'segments.csv'])
        for argv in self.argvs():
            self.assertEqual(argv[argv.index('-c:a') + 1], 'flac')
            self.assertEqual(argv[argv.index('-f') + 1], 'flac')
            for option in ('-ar', '-ac'):
                self.assertNotIn(option, argv)
        with open(os.path.join(self.tmp, 'ui-state.json'), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['export_audio_format'], 'flac')

    # -- the folder button ------------------------------------------------------------------

    def test_the_folder_button_opens_the_new_folder_and_lists_the_files(self):
        window, _record = self.opened()
        self.run_export(window, folder=self.dest)
        made = os.path.join(self.dest, f'{self.stem()} 音訊片段')
        button = window.toolbox.open_folder_button
        self.assertTrue(button.isVisible())
        tip = button.toolTip().split('\n')
        self.assertEqual(tip[1], made)
        self.assertIn('• 0001_01-02-05.000.wav', tip)
        self.assertIn('• segments.csv', tip)
        with mock.patch.object(QDesktopServices, 'openUrl', return_value=True) as open_url:
            button.click()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), made)

    def test_a_single_file_opens_its_folder(self):
        window, _record = self.opened(n=1)
        target = os.path.join(self.dest, 'one.wav')
        self.run_export(window, save=target)
        with mock.patch.object(QDesktopServices, 'openUrl', return_value=True) as open_url:
            window.toolbox.open_folder_button.click()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), self.dest)

    def test_the_files_stay_with_their_transcript(self):
        first, record = self.opened(n=2)
        self.run_export(first, folder=self.dest)
        other = self.transcript(name='other.mp4', n=2)
        first.open_transcript(other.id)
        self.assertFalse(first.toolbox.open_folder_button.isVisible())
        first.open_transcript(record.id)
        self.assertTrue(first.toolbox.open_folder_button.isVisible())

    # -- progress and cancel ----------------------------------------------------------------

    def test_progress_runs_to_the_last_line_and_the_row_is_gone_afterwards(self):
        window, _record = self.opened()
        seen = []
        real = window.toolbox.set_audio_progress
        window.toolbox.set_audio_progress = lambda done, total: (seen.append((done, total)),
                                                                 real(done, total))
        self.run_export(window, folder=self.dest)
        self.assertEqual(seen[-1], (3, 3))
        self.assertEqual([d for d, _t in seen], sorted(d for d, _t in seen))
        self.assertFalse(window.toolbox.audio_busy())
        self.assertFalse(window.toolbox.audio_progress_box.isVisible())
        self.assertTrue(window.export_audio_button.isEnabled())

    def hanging_export(self, window):
        """Start an export whose ffmpeg never ends; returns once ffmpeg is running."""
        self.ffmpeg = self.ffmpeg_dir.make(pcm=b'A' * 10, record=self.record, hang=True,
                                           pid_file=self.pid_file)
        with mock.patch.object(QFileDialog, 'getExistingDirectory', return_value=self.dest):
            job = window.export_audio()
        self.assertIsNotNone(job)
        wait_until(lambda: os.path.exists(self.pid_file) and os.path.getsize(self.pid_file) > 0,
                   what='ffmpeg to start')
        return job

    def test_while_it_runs_the_row_shows_and_a_second_export_does_not_start(self):
        window, _record = self.opened()
        self.hanging_export(window)
        self.assertTrue(window.audio_exporting())
        self.assertTrue(window.toolbox.audio_progress_box.isVisible())
        self.assertFalse(window.export_audio_button.isEnabled())
        with mock.patch.object(QFileDialog, 'getExistingDirectory') as folder:
            self.assertIsNone(window.export_audio())
        folder.assert_not_called()
        window.toolbox.audio_cancel_button.click()
        wait_until(lambda: not window.audio_exporting(), what='the cancel')

    def test_cancel_stops_ffmpeg_and_leaves_no_folder_or_file(self):
        window, _record = self.opened()
        self.hanging_export(window)
        with open(self.pid_file) as f:
            pid = int(f.read())
        window.toolbox.audio_cancel_button.click()
        wait_until(lambda: not window.audio_exporting(), what='the cancel')
        APP.processEvents()
        self.assertEqual(os.listdir(self.dest), [], 'no half-written folder is kept')
        self.assertEqual(self.reported, [], 'a cancel is not a failure')
        self.assertFalse(window.toolbox.open_folder_button.isVisible())
        self.assertFalse(window.toolbox.audio_progress_box.isVisible())
        self.assertTrue(window.export_audio_button.isEnabled())
        wait_until(lambda: self.pid_is_gone(pid), what='ffmpeg to be stopped')

    @staticmethod
    def pid_is_gone(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    def test_a_failing_ffmpeg_is_reported_like_any_failure_and_leaves_nothing(self):
        window, _record = self.opened()
        self.ffmpeg = self.ffmpeg_dir.make(pcm=b'A', record=self.record, exit=1,
                                           stderr='Invalid data found when processing input\n')
        self.run_export(window, folder=self.dest)
        self.assertEqual(os.listdir(self.dest), [])
        self.assertEqual(len(self.reported), 1)
        exc, stage = self.reported[0]
        self.assertEqual(stage, tw.error_log.EXPORT)
        self.assertIsInstance(exc, tw.media.MediaError)
        self.assertFalse(window.toolbox.audio_busy())
        self.assertFalse(window.toolbox.open_folder_button.isVisible())

    def test_each_outcome_is_one_log_line_without_the_transcripts_text(self):
        import io
        from contextlib import redirect_stdout
        window, _record = self.opened()
        out = io.StringIO()
        with redirect_stdout(out):
            self.run_export(window, folder=self.dest)
        text = out.getvalue()
        self.assertIn('wrote 3 audio file(s) (wav)', text)
        self.assertNotIn('text1', text)

    # -- what stops it ----------------------------------------------------------------------

    def test_cancelling_the_dialog_starts_nothing(self):
        window, _record = self.opened()
        job, _save, _folder = self.run_export(window, folder=None)
        self.assertIsNone(job)
        self.assertEqual(os.listdir(self.dest), [])
        self.assertEqual(self.argvs(), [])
        self.assertFalse(window.toolbox.audio_busy())

    def test_a_missing_source_gives_the_relocation_message_and_does_not_ask_where(self):
        window, record = self.opened()
        os.remove(record.source_path)
        with mock.patch.object(tw.Modal, 'confirm', return_value=False) as confirm, \
                mock.patch.object(QFileDialog, 'getExistingDirectory') as folder, \
                mock.patch.object(tw.TranscriptsView, 'relocate') as relocate:
            self.assertIsNone(window.export_audio())
        folder.assert_not_called()
        relocate.assert_not_called()
        confirm.assert_called_once()
        self.assertEqual(confirm.call_args.args[1], '找不到原始檔', 'the playback message')
        self.assertEqual(confirm.call_args.kwargs['yes'], window.relocate_button.text(),
                         'the word of the button above the sentences')
        self.assertEqual(self.argvs(), [])

    def test_the_relocation_message_offers_the_same_way_to_point_at_the_file_again(self):
        window, record = self.opened()
        os.remove(record.source_path)
        with mock.patch.object(tw.Modal, 'confirm', return_value=True), \
                mock.patch.object(tw.TranscriptsView, 'relocate') as relocate:
            self.assertIsNone(window.export_audio())
        relocate.assert_called_once()

    def test_a_source_that_is_not_the_file_transcribed_counts_as_missing(self):
        window, record = self.opened()
        with open(record.source_path, 'ab') as f:
            f.write(b'more')
        with mock.patch.object(tw.Modal, 'confirm', return_value=False) as confirm:
            self.assertIsNone(window.export_audio())
        confirm.assert_called_once()

    def test_no_ffmpeg_says_so_and_asks_nothing(self):
        window, _record = self.opened()
        self.ffmpeg = None
        with mock.patch.object(tw.Modal, 'message') as message, \
                mock.patch.object(QFileDialog, 'getExistingDirectory') as folder:
            self.assertIsNone(window.export_audio())
        message.assert_called_once()
        self.assertEqual(message.call_args.args[1], '找不到 FFmpeg')
        folder.assert_not_called()

    def test_nothing_open_or_no_lines_exports_nothing(self):
        window = self.window(None)
        self.assertIsNone(window.export_audio())
        record = self.transcript(n=0)
        window.open_transcript(record.id)
        self.assertFalse(window.export_audio_button.isEnabled())
        self.assertIsNone(window.export_audio())

    # -- the page ---------------------------------------------------------------------------

    def test_the_button_is_wired_to_the_page(self):
        window, _record = self.opened()
        with mock.patch.object(tw.TranscriptsView, 'export_audio') as run:
            window.export_audio_button.click()
        run.assert_called_once()

    def test_an_export_opens_no_window_and_posts_no_message(self):
        from shown_windows_support import ShownWindows
        window, _record = self.opened()
        with ShownWindows(allowed=[window.window()]) as shown:
            self.run_export(window, folder=self.dest)
            for _ in range(10):
                APP.processEvents()
        self.assertFalse(shown.seen, shown.report())
        positive = [m for m in window.findChildren(tw.Message) if m.isVisible()
                    and m is not window.review_status]
        self.assertEqual(positive, [], 'no message says where the files went')

    def test_exporting_and_revisiting_the_page_build_no_widget(self):
        window, _record = self.opened()
        self.run_export(window, folder=self.dest)            # the first run may build lazily
        before = set(all_widgets())
        self.run_export(window, folder=self.dest)
        window.hide()
        APP.processEvents()
        window.show()
        APP.processEvents()
        made = [type(w).__name__ for w in all_widgets() if w not in before]
        self.assertEqual(made, [])

    def test_the_toolbox_never_asks_for_a_new_window_in_one_column(self):
        window, _record = self.opened()
        window.resize(em(tw.COLUMN_EM) + 20, 900)
        APP.processEvents()
        self.assertFalse(window.two_columns())
        self.assertTrue(window.export_audio_button.isVisible())


class AudioExportOfARecording(Case):
    """#571: the page's own export goes on when the keeper takes the WAV away. The real FFmpeg."""

    failed_recording = Lists.failed_recording       # with the real keeper

    def setUp(self):
        super().setUp()
        self.ffmpeg = tw.media.ffmpeg_path()

    def test_the_keeper_ends_during_the_export(self):
        for lines in (2, 1):            # several lines, and one
            with self.subTest(lines=lines):
                tid = self.failed_recording()
                window = self.window(None)
                window.open_transcript(tid)
                if lines == 1:
                    self.click_row(window, 0)
                    window.toolbox.set_whole(False)
                folder = tempfile.mkdtemp(dir=self.tmp)
                go, taken, real_flac, real_cut = threading.Event(), [], session_audio.to_flac, tw.media.cut_clip

                def to_flac(path, **kwargs):
                    self.assertTrue(go.wait(20))
                    return real_flac(path, **kwargs)

                def cut_clip(path, *args):
                    taken.append(os.path.basename(path))
                    if len(taken) == lines:         # the last clip has its path, FFmpeg has not started
                        go.set()
                        thread.join(20)
                    return real_cut(path, *args)

                with mock.patch.object(session_audio, 'to_flac', to_flac), \
                        mock.patch.object(tw.media, 'cut_clip', cut_clip), \
                        mock.patch.object(tw.error_log, 'report') as report, \
                        mock.patch.object(QFileDialog, 'getSaveFileName',
                                          return_value=(os.path.join(folder, 'one.wav'), '')), \
                        mock.patch.object(QFileDialog, 'getExistingDirectory', return_value=folder):
                    self.keeper.keep(tid)
                    thread = self.keeper._current.thread
                    self.assertIsNotNone(window.export_audio())
                    wait_until(lambda: not window.audio_exporting(), what='the audio export')
                report.assert_not_called()
                self.assertEqual(taken, ['audio.wav'] * lines + ['audio.flac'])
                written = [name for _folder, _folders, names in os.walk(folder) for name in names]
                self.assertEqual(len([name for name in written if name.endswith('.wav')]), lines)

    def test_a_wav_that_the_export_holds_becomes_a_flac_when_it_ends(self):
        """#574: on Windows the keeper cannot remove a WAV that the export's FFmpeg has open."""
        tid = self.failed_recording()
        window = self.window(None)
        window.keeper = self.keeper             # as main.py makes the view
        window.open_transcript(tid)
        folder = tempfile.mkdtemp(dir=self.tmp)
        wav =os.path.join(self.store.folder(tid), 'audio.wav')
        held, taken = threading.Event(), []
        held.set()
        real_remove, real_cut = os.remove, tw.media.cut_clip

        def remove(path, *args, **kwargs):
            if path == wav and held.is_set():
                raise PermissionError(13, 'Permission denied', path)
            return real_remove(path, *args, **kwargs)

        def cut_clip(path, *args):
            thread.join(20)                     # the keeper's try ends while the export reads
            taken.append(os.path.basename(path))
            result = real_cut(path, *args)
            if len(taken) == 2:
                held.clear()                    # the export has read its last clip
            return result

        # no try of its own comes in time: only the end of the export can do it
        with mock.patch.object(recording_files, 'RETRY_S', (3600,), create=True), \
                mock.patch.object(os, 'remove', remove), \
                mock.patch.object(tw.media, 'cut_clip', cut_clip), \
                mock.patch.object(QFileDialog, 'getExistingDirectory', return_value=folder):
            self.keeper.keep(tid)
            thread = self.keeper._current.thread
            self.assertIsNotNone(window.export_audio())
            wait_until(lambda: not window.audio_exporting(), what='the audio export')
            wait_until(lambda: self.store.head(tid).audio == 'audio.flac', what='the FLAC')
        self.assertEqual(sorted(os.listdir(self.store.folder(tid))), ['audio.flac', 'transcript.json'])


class Themed(Case):
    def test_every_widget_of_the_window_with_its_drop_zone_and_toolbox_is_themed(self):
        from test_theme_coverage import parse_rules, unstyled
        record = self.transcript(n=3)
        self.queue.current = self.transcript(name='run.mp4', status=tstore.RUNNING).id
        self.queue.queued = [self.transcript(name='wait.mp4', status=tstore.QUEUED, n=0).id]
        window = self.window('api')
        window.open_transcript(record.id)
        window.set_checked(record.id)
        rules = parse_rules(APP.styleSheet())
        self.assertGreater(len(rules), 50, 'control: the application stylesheet is parsed')
        self.assertGreater(len(window.findChildren(Button)), 6, 'control: widgets exist')
        self.assertTrue(window.toolbox.isVisible(), 'control: the toolbox is in the walk')
        self.assertTrue(window.drop_zone.isVisible(), 'control: so is the drop zone')
        self.assertEqual(unstyled({'transcripts': window}, rules), {})


class Closing(Case):
    def test_close_does_not_cancel_queue(self):
        record = self.transcript(status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.close()
        self.assertTrue(window.isHidden())
        self.assertEqual(self.queue.cancel_all_calls, 0)
        self.assertEqual(self.queue.cancelled, [])
        window.show()
        self.assertTrue(window.isVisible(), 'it can be opened again')

    def test_closing_saves_a_pending_draft(self):
        record = self.transcript(n=2)
        window = self.window(None)
        window.open_transcript(record.id)
        window.panel.list.setCurrentRow(1)
        window.panel.edit.setPlainText('離開前還在打的字')
        window.close()
        self.assertEqual(self.store.load(record.id).drafts, {1: '離開前還在打的字'})


class Notices(Case):
    def test_engine_changed_notice_line(self):
        window = self.window(None)
        self.assertEqual(window.status_text(), '')
        self.queue.engineNotice.emit('changed')
        self.assertEqual(window.status_text(), '設定已變更，後續段落使用新設定')
        self.assertTrue(window.status_line.isVisible())
        self.queue.engineNotice.emit('')
        self.assertEqual(window.status_text(), '')

    def test_every_engine_notice_code_is_translated(self):
        window = self.window(None)
        for code in tw.NOTICES:
            with self.subTest(code=code):
                self.queue.engineNotice.emit(code)
                text = window.status_text()
                self.assertNotEqual(text, code)
                self.assertNotEqual(text, tw.NOTICES[code], 'the English source is not shown')
                self.assertRegex(text, r'[一-鿿]')
        self.queue.engineNotice.emit('some-new-code')
        self.assertNotIn('some-new-code', window.status_text())
        self.assertRegex(window.status_text(), r'[一-鿿]')


class TwoRowQueue(Case):
    """#80: a queue item is two rows; row 1 the file name alone, row 2 the progress bar, the time
    left and the one button, 取消."""

    def queued(self, name='run.mp4'):
        record = self.transcript(name=name, status=tstore.RUNNING, duration=60.0)
        self.queue.current = record.id
        self.queue.phase_name = 'transcribing'
        return record

    def test_row_one_is_the_file_name_alone_and_row_two_holds_the_rest(self):
        record = self.queued()
        item = self.window(None).queue_item(record.id)
        layout = item.layout()
        self.assertEqual(layout.count(), 2, 'two rows')
        self.assertIs(layout.itemAt(0).widget(), item.name_label)
        row_two = layout.itemAt(1).layout()
        self.assertEqual([row_two.itemAt(i).widget() for i in range(row_two.count())
                          if row_two.itemAt(i).widget() is not None],
                         [item.progress, item.eta_label, item.cancel_button])
        self.assertEqual(item.name_label.text(), 'run.mp4')
        top = item.name_label.mapTo(item, QPoint(0, 0)).y()
        below = item.progress.mapTo(item, QPoint(0, 0)).y()
        self.assertGreaterEqual(below, top + item.name_label.height(), 'row 2 is under row 1')
        self.assertGreaterEqual(item.name_label.width(), item.width() // 2,
                                'the name has the width of the item, not a cell of it')

    def test_the_full_path_is_the_tooltip_of_the_name(self):
        record = self.queued(name='會議 錄影 第 3 次.mp4')
        item = self.window(None).queue_item(record.id)
        self.assertEqual(item.name_label.toolTip(), record.source_path)
        self.assertTrue(os.path.isabs(item.name_label.toolTip()))
        self.assertEqual(item.name_label.text(), '會議 錄影 第 3 次.mp4', 'the path is not shown')

    def test_cancel_is_the_only_button_of_an_item(self):
        record = self.queued()
        waiting = self.transcript(name='wait.mp4', status=tstore.QUEUED, n=0)
        self.queue.queued = [waiting.id]
        window = self.window(None)
        for tid in (record.id, waiting.id):
            with self.subTest(tid=tid):
                item = window.queue_item(tid)
                self.assertEqual(item.findChildren(Button), [item.cancel_button])
                self.assertEqual(item.cancel_button.text(), '取消')
        window.queue_item(record.id).cancel_button.click()
        self.assertEqual(self.queue.cancelled, [record.id])


class DetailBelowTheQueue(Case):
    """#80: a click on a queue item shows its detail on the page, under the queue."""

    def test_clicking_an_item_shows_its_detail_below_the_queue(self):
        record = self.transcript(name='run.mp4', n=4, status=tstore.RUNNING, duration=60.0)
        self.queue.current = record.id
        window = self.window(None)
        window.resize(em(tw.COLUMN_EM * 1.5), 900)      # one column
        APP.processEvents()
        self.assertIsNone(window.panel)
        item = window.queue_item(record.id)
        QTest.mouseClick(item.name_label, Qt.LeftButton)
        self.assertEqual(window.source.tid, record.id)
        self.assertEqual(window.panel.list.count(), 4)
        self.assertTrue(window.panel.isVisible())
        self.assertFalse(window.panel.isWindow(), 'no window of its own')
        queue_bottom = item.mapTo(window, QPoint(0, item.height())).y()
        self.assertGreaterEqual(window.panel.mapTo(window, QPoint(0, 0)).y(), queue_bottom)

    def test_the_open_item_is_marked_and_the_mark_follows_the_click(self):
        first = self.transcript(name='a.mp4', status=tstore.RUNNING)
        second = self.transcript(name='b.mp4', status=tstore.QUEUED)
        self.queue.current, self.queue.queued = first.id, [second.id]
        window = self.window(None)
        self.assertFalse(window.queue_item(first.id).is_open())
        QTest.mouseClick(window.queue_item(first.id).name_label, Qt.LeftButton)
        self.assertTrue(window.queue_item(first.id).is_open())
        QTest.mouseClick(window.queue_item(second.id).progress, Qt.LeftButton)
        self.assertEqual(window.source.tid, second.id)
        self.assertFalse(window.queue_item(first.id).is_open())
        self.assertTrue(window.queue_item(second.id).is_open())

    def test_the_cancel_button_does_not_open_the_item(self):
        record = self.transcript(name='a.mp4', status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        QTest.mouseClick(window.queue_item(record.id).cancel_button, Qt.LeftButton)
        self.assertEqual(self.queue.cancelled, [record.id])
        self.assertIsNone(window.source)


class AutoScroll(Case):
    """#80: while transcribing, a notice above the lines, and the list follows the new lines
    unless the user has scrolled up."""

    def running(self, n=40):
        record = self.transcript(n=n, status=tstore.RUNNING)
        self.queue.current = record.id
        window = self.window(None)
        window.open_transcript(record.id)
        APP.processEvents()
        return record, window, window.panel.list.verticalScrollBar()

    def append(self, record, window, count=3):
        first = len(self.store.load(record.id).cues)
        self.store.append_cues(record.id, cues(count, first=first), 3725.0 + 5 * first)
        APP.processEvents()

    def test_the_notice_is_above_the_lines_while_transcribing_and_gone_after(self):
        record, window, _bar = self.running(n=2)
        self.assertTrue(window.review_status.isVisible())
        self.assertEqual(window.review_status.text(), '轉寫中，新的字幕會陸續出現')
        self.assertLessEqual(window.review_status.mapTo(window, QPoint(0, 0)).y()
                             + window.review_status.height(),
                             window.panel.list.mapTo(window, QPoint(0, 0)).y())
        self.queue.current = None
        self.store.set_status(record.id, tstore.DONE)
        APP.processEvents()
        self.assertFalse(window.review_status.isVisible())

    def test_new_lines_scroll_the_list_to_the_bottom(self):
        record, window, bar = self.running()
        self.assertGreater(bar.maximum(), 0, 'control: the lines do not fit the list')
        self.assertEqual(bar.value(), bar.maximum(), 'opened at the newest line')
        before = bar.maximum()
        self.append(record, window)
        self.assertGreater(bar.maximum(), before)
        self.assertEqual(bar.value(), bar.maximum())

    def test_a_user_who_scrolled_up_is_left_where_they_are(self):
        record, window, bar = self.running()
        bar.setValue(bar.maximum() // 2)
        stay = bar.value()
        self.append(record, window)
        self.assertEqual(bar.value(), stay)
        self.assertLess(bar.value(), bar.maximum())

    def test_scrolling_back_to_the_bottom_resumes_following(self):
        record, window, bar = self.running()
        bar.setValue(0)
        self.append(record, window)
        self.assertEqual(bar.value(), 0)
        bar.setValue(bar.maximum())
        self.append(record, window)
        self.assertEqual(bar.value(), bar.maximum())

    def test_a_finished_transcript_opens_at_the_top(self):
        record = self.transcript(n=40)
        window = self.window(None)
        window.open_transcript(record.id)
        APP.processEvents()
        bar = window.panel.list.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertEqual(bar.value(), 0)


class Responsive(Case):
    """#80: two columns when the page is wide enough, one column otherwise, by the rule the
    settings window's rows use (ui.widgets.field_row.RowLayout)."""

    def wide_view(self):
        record = self.transcript(n=3)
        self.queue.current = self.transcript(name='run.mp4', status=tstore.RUNNING).id
        window = self.window(None)
        window.open_transcript(record.id)
        return window

    def at(self, window, em_width):
        window.resize(em(em_width), 900)
        APP.processEvents()

    def test_a_narrow_page_is_one_column_from_top_to_bottom(self):
        window = self.wide_view()
        self.at(window, tw.COLUMN_EM * 1.5)
        self.assertFalse(window.two_columns())
        left, right = window.queue_column, window.detail_column
        self.assertGreaterEqual(right.mapTo(window, QPoint(0, 0)).y(),
                                left.mapTo(window, QPoint(0, left.height())).y())

    def test_a_wide_page_puts_the_queue_and_the_detail_side_by_side(self):
        window = self.wide_view()
        self.at(window, tw.COLUMN_EM * 3)
        self.assertTrue(window.two_columns())
        left, right = window.queue_column, window.detail_column
        self.assertEqual(left.mapTo(window, QPoint(0, 0)).y(), right.mapTo(window, QPoint(0, 0)).y())
        self.assertGreaterEqual(right.mapTo(window, QPoint(0, 0)).x(),
                                left.mapTo(window, QPoint(left.width(), 0)).x())

    def test_the_layout_follows_the_width_both_ways(self):
        window = self.wide_view()
        for width, two in ((3, True), (1.5, False), (3, True)):
            with self.subTest(width=width):
                self.at(window, tw.COLUMN_EM * width)
                self.assertEqual(window.two_columns(), two)

    def test_the_break_is_the_one_of_the_settings_rows(self):
        from whispernib.ui.widgets.field_row import RowLayout
        window = self.wide_view()
        self.assertIsInstance(window.columns.row_layout, RowLayout)
        column = window.columns.row_layout.column_width()
        self.assertEqual(column, em(tw.COLUMN_EM), 'a column needs COLUMN_EM, whatever it holds')
        gap = window.columns.row_layout.spacing()
        self.at(window, 0)
        window.resize(2 * column + gap - 1 + 2 * window.contentsMargins().left(), 900)
        APP.processEvents()
        self.assertFalse(window.two_columns())
        window.resize(2 * column + gap + 2 * window.contentsMargins().left(), 900)
        APP.processEvents()
        self.assertTrue(window.two_columns())


class DetailArrangement(Case):
    """#122: one column reads drop zone, queue and list, sentences, toolbox; two columns put the
    drop zone over the queue only, and the sentences over the toolbox with the sentence list taking
    the height (the text boxes keep theirs). The same widgets are placed again, none is built."""

    def open_view(self, n=40):
        record = self.transcript(n=n)
        self.queue.current = self.transcript(name='run.mp4', status=tstore.RUNNING).id
        window = self.window(None)
        window.open_transcript(record.id)
        return window

    def at(self, window, em_width, height=900):
        window.resize(em(em_width), height)
        for _ in range(3):
            APP.processEvents()

    @staticmethod
    def top(widget, window):
        return widget.mapTo(window, QPoint(0, 0)).y()

    @staticmethod
    def bottom(widget, window):
        return widget.mapTo(window, QPoint(0, widget.height())).y()

    def test_one_column_reads_drop_zone_queue_sentences_toolbox(self):
        window = self.open_view()
        self.at(window, tw.COLUMN_EM * 1.5, 3000)
        self.assertFalse(window.two_columns())
        order = [window.drop_zone, window.queue_box, window.past_table, window.panel,
                 window.toolbox]
        tops = [self.top(widget, window) for widget in order]
        self.assertEqual(tops, sorted(tops), 'top to bottom: ' + str(tops))
        self.assertGreaterEqual(self.top(window.queue_box, window),
                                self.bottom(window.drop_zone, window))
        self.assertGreaterEqual(self.top(window.toolbox, window),
                                self.bottom(window.panel, window))
        self.assertGreaterEqual(self.top(window.panel, window),
                                self.bottom(window.past_table, window))

    def test_two_columns_put_the_drop_zone_in_the_left_column_only(self):
        window = self.open_view()
        self.at(window, tw.COLUMN_EM * 3)
        self.assertTrue(window.two_columns())
        left = window.queue_column
        self.assertIs(window.drop_zone.parentWidget(), left)
        zone_right = window.drop_zone.mapTo(window, QPoint(window.drop_zone.width(), 0)).x()
        column_right = left.mapTo(window, QPoint(left.width(), 0)).x()
        self.assertLessEqual(zone_right, column_right, 'the zone stops at the left column')
        self.assertLess(zone_right, window.detail_column.mapTo(window, QPoint(0, 0)).x(),
                        'and does not reach the right column')
        self.assertEqual(self.top(window.drop_zone, window), self.top(left, window),
                         'it is the top of the left column')
        self.assertLess(self.bottom(window.drop_zone, window), self.top(window.queue_box, window))

    def test_two_columns_put_the_sentences_at_the_top_of_the_right_column_over_the_toolbox(self):
        window = self.open_view()
        self.at(window, tw.COLUMN_EM * 3)
        right = window.detail_column
        self.assertTrue(window.panel.isVisible())
        self.assertLess(self.top(window.panel, window), self.top(window.toolbox, window))
        self.assertLessEqual(self.bottom(window.panel, window), self.top(window.toolbox, window))
        self.assertLess(self.top(window.panel, window) - self.top(right, window),
                        window.panel.list.height() // 4,
                        'the sentences start at the top of the column')
        self.assertLessEqual(self.bottom(window.toolbox, window), self.bottom(right, window))

    def test_the_sentence_list_takes_the_extra_height_and_the_text_boxes_do_not(self):
        window = self.open_view(n=80)
        panel = window.panel
        rows, boxes = [], []
        for height in (1000, 1400, 1900):
            self.at(window, tw.COLUMN_EM * 3, height)
            rows.append(panel.list.viewport().height() // panel.row_px())
            boxes.append((panel.edit.height(), panel.committed.height()))
        self.assertLess(rows[0], rows[1])
        self.assertLess(rows[1], rows[2])
        self.assertGreaterEqual(rows[0], panel.visible_rows(), 'never fewer than the minimum')
        self.assertEqual(len(set(boxes)), 1, f'the text boxes keep their height: {boxes}')
        for height in (1000, 1900):
            self.at(window, tw.COLUMN_EM * 3, height)
            geometry = [w.geometry() for w in (panel.list, panel.committed, panel.edit,
                                               panel.timeline)]
            for above, below in zip(geometry, geometry[1:]):
                self.assertLessEqual(above.bottom(), below.top(),
                                     f'the panel\'s parts do not overlap at {height}: {geometry}')
            self.assertLessEqual(geometry[-1].bottom(), panel.height())
        self.assertLessEqual(self.bottom(window.toolbox, window), 1900)

    def test_the_list_is_never_shorter_than_its_minimum_rows_in_either_state(self):
        window = self.open_view(n=80)
        panel = window.panel
        minimum = panel.visible_rows() * panel.row_px() + 2 * panel.list.frameWidth()
        for width in (1.5, 3):
            self.at(window, tw.COLUMN_EM * width, 1000)
            with self.subTest(width=width):
                self.assertGreaterEqual(panel.list.height(), minimum)
                self.assertEqual(panel.edit.height(), panel.committed.height())

    def test_switching_between_one_and_two_columns_builds_nothing(self):
        window = self.open_view()
        self.at(window, tw.COLUMN_EM * 3)
        window.toolbox.set_exported(['/x/y.srt'])
        before = set(all_widgets())
        for width in (1.5, 3, 1.5, 3):
            self.at(window, tw.COLUMN_EM * width)
            self.assertEqual(window.two_columns(), width == 3)
        window.hide()
        APP.processEvents()
        window.show()
        APP.processEvents()
        made = [type(w).__name__ for w in all_widgets() if w not in before]
        self.assertEqual(made, [])
        self.assertTrue(window.toolbox.open_folder_button.isVisible(), 'control: it was shown')

    def test_with_no_transcript_open_the_hint_is_under_the_title_not_at_the_bottom(self):
        self.queue.current = self.transcript(name='run.mp4', status=tstore.RUNNING).id
        window = self.window(None)
        self.at(window, tw.COLUMN_EM * 3, 1500)
        self.assertTrue(window.review_hint.isVisible())
        self.assertLess(self.top(window.review_hint, window), 400)


class ReviewBoxes(Case):
    """#96: the review's result box and correction box (the per-line editor) are the same
    height, equal at every window height."""

    def test_a_review_gives_the_two_boxes_the_same_height(self):
        record = self.transcript(n=3)
        window = self.window(None)
        window.open_transcript(record.id)
        for height in (60, 90):
            window.resize(em(tw.COLUMN_EM * 3), em(height))
            for _ in range(5):
                APP.processEvents()
            panel = window.panel
            self.assertLessEqual(abs(panel.committed.height() - panel.edit.height()), 1)


class PageIsBuiltOnce(Case):
    """ui-design.md 'Pages are built once' (#88): showing the page again creates no widget."""

    def test_showing_the_view_again_creates_no_widget(self):
        record = self.transcript(n=5, status=tstore.RUNNING)
        waiting = self.transcript(name='wait.mp4', status=tstore.QUEUED, n=0)
        self.queue.current, self.queue.queued = record.id, [waiting.id]
        self.transcript(name='old.mp4')
        window = self.window(None)
        window.open_transcript(record.id)
        window.hide()
        APP.processEvents()
        before = set(all_widgets())
        window.show()
        APP.processEvents()
        made = [type(w).__name__ for w in all_widgets() if w not in before]
        self.assertEqual(made, [])
        self.assertTrue(window.queue_item(record.id).isVisible(), 'control: the page is shown')


class TheClipIsNotHereYet(Case):
    """#268: a line is chosen while the one before plays, and FFmpeg takes its time. The page, its source
    and the pool are the program's; only `media.decode_clip` is slowed, for the lines in `slow`."""

    def setUp(self):
        super().setUp()
        self.slow, self.gate, self.decoded, self.fails = set(), threading.Event(), [], set()

        def decode(_path, _ffmpeg, start_s, _duration_s):
            line = round((start_s - 3725.0) / 5)
            self.decoded.append(line)
            if line in self.slow:
                assert self.gate.wait(20), 'the decode was never released'
            if line in self.fails:
                raise tsource.media.MediaError('decode_failed', 'broken')
            return bytes([line + 1, 1]) * (1600 * (line + 1))       # 100 ms for line 0, 200 for line 1 ...
        patcher = mock.patch.object(tsource.media, 'decode_clip', decode)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.gate.set)

    def tearDown(self):
        self.gate.set()             # before the windows close: their pools wait for the decodes
        super().tearDown()

    def open(self, slow, n=12):
        """The first line plays; `slow` are the lines whose clips will not come before the gate opens."""
        window = self.window(None)
        window.open_transcript(self.transcript(n=n).id)
        self.panel, self.slow = window.panel, set(slow)
        self.wait_for_line(0)
        self.panel.play_button.click()
        self.assertTrue(self.playing(), 'control: the first line plays')
        return window

    def playing(self):
        return self.panel.player.playbackState() == AudioPlayer.PlayingState

    def wait_for_line(self, line):
        wait_until(lambda: self.panel.player.source() == str(line), what=f'the clip of line {line}')
        self.assertEqual(self.panel.player.duration(), 100 * (line + 1))

    def choose_and_press(self, line):
        """Choose `line` and press play before its clip is here."""
        self.panel.list.setCurrentRow(line)
        self.panel.play_button.click()
        self.assertFalse(self.playing(), 'there is nothing to play yet')
        self.assertTrue(self.panel.timeline.isPlaying(), 'the press is seen')

    def drawn(self):
        return self.panel.timeline.waveform._peaks

    def test_the_line_before_is_silent_at_once_and_gone_soon(self):
        self.open(slow=[1])
        self.panel.list.setCurrentRow(1)
        self.assertFalse(self.playing())
        self.assertIsNone(self.panel.player.source())
        self.assertFalse(self.panel.timeline.isPlaying())
        wait_until(lambda: self.drawn() == [], what='the waveform of the line before to go')
        self.assertEqual(self.panel.timeline.waveform.duration(), 0)
        self.gate.set()
        self.wait_for_line(1)
        self.assertNotEqual(self.drawn(), [])
        self.assertFalse(self.playing(), 'nobody pressed play for this line')

    def test_play_pressed_early_plays_the_new_line_when_it_comes(self):
        self.open(slow=[1])
        self.choose_and_press(1)
        self.gate.set()
        self.wait_for_line(1)
        self.assertTrue(self.playing())

    def test_an_error_ends_the_waiting_with_its_message(self):
        self.open(slow=[1])
        self.fails.add(1)
        self.choose_and_press(1)
        self.gate.set()
        wait_until(lambda: self.panel.timeline.message(), what='the message')
        self.assertEqual(self.panel.timeline.message(), '無法讀取原始檔的這一段')
        self.assertFalse(self.panel.timeline.isPlaying())
        self.assertFalse(self.panel._clip_awaited)
        self.panel.list.setCurrentRow(2)            # and the next line is as usual
        self.wait_for_line(2)
        self.assertEqual(self.panel.timeline.message(), '')

    def test_a_line_without_sound_ends_the_waiting_too(self):
        self.open(slow=[])
        with mock.patch.object(tsource.media, 'decode_clip', lambda *_a: b''):
            self.choose_and_press(1)
            wait_until(lambda: self.panel.player.source() == '1', what='the empty clip')
        self.assertFalse(self.playing())
        self.assertFalse(self.panel.timeline.isPlaying())
        self.assertEqual(self.panel.timeline.waveform.duration(), 0)

    def test_going_through_ten_lines_ends_at_the_last_without_a_flicker(self):
        self.open(slow=[])
        drawn, durations = [], []
        timeline = self.panel.timeline
        set_peaks, set_duration = timeline.waveform.setPeaks, timeline.waveform.setDuration
        with mock.patch.object(timeline.waveform, 'setPeaks', lambda p: (drawn.append(len(p)), set_peaks(p))), \
                mock.patch.object(timeline.waveform, 'setDuration', lambda ms: (durations.append(ms), set_duration(ms))), \
                mock.patch.object(self.panel._blank_timer, 'start'):    # as if every clip came in time
            for _ in range(10):
                QTest.keyClick(self.panel.list, Qt.Key_Down)
                self.assertFalse(self.playing())
            self.wait_for_line(10)
        self.assertTrue(drawn and durations, 'control: the last line was drawn')
        self.assertNotIn(0, drawn, 'no empty waveform on the way')
        self.assertNotIn(0, durations)

    def test_lines_passed_quickly_do_not_keep_the_old_waveform_for_ever(self):
        self.open(slow=range(1, 12))
        self.panel.list.setCurrentRow(1)
        timer = self.panel._blank_timer
        timer.setInterval(60_000)
        left = timer.remainingTime()
        self.panel.list.setCurrentRow(2)
        self.assertTrue(timer.isActive())
        self.assertLessEqual(timer.remainingTime(), left, 'the second line did not start it again')

    def test_closing_the_view_while_it_waits(self):
        window = self.open(slow=[1])
        self.choose_and_press(1)
        player, played = self.panel.player, []
        player.stateChanged.connect(played.append)
        threading.Timer(0.05, self.gate.set).start()        # the pool's destructor waits for the decode
        window._close_review()
        APP.sendPostedEvents(None, 0)
        for _ in range(5):
            APP.processEvents()
        self.assertEqual(played, [])

    def test_leaving_the_page_forgets_the_press(self):
        window = self.open(slow=[1])
        self.choose_and_press(1)
        window.hide()
        self.gate.set()
        self.wait_for_line(1)
        self.assertFalse(self.playing())


class Source(Case):
    def source(self, record, **kwargs):
        source = TranscriptSource(self.store, record.id, ffmpeg=self.ffmpeg, **kwargs)
        self.addCleanup(source.deleteLater)
        return source

    def test_it_is_a_multi_select_source_without_labelling_or_pasting(self):
        source = self.source(self.transcript())
        self.assertTrue(source.multi_select)
        self.assertFalse(source.can_verify)
        self.assertFalse(source.pastes)
        self.assertEqual(source.entries[0], ('0', '第0句 text0'))
        self.assertEqual([item[0] for item in source.layout()], ['entry'] * 3, 'flat, no headers')

    def test_row_label_is_the_number_the_time_range_and_the_whole_text(self):
        source = self.source(self.transcript(n=1))
        self.assertEqual(source.row_label('0', 'x' * 40),
                         '0001  01:02:05–01:02:07  ' + 'x' * 40)
        self.assertEqual(source.row_label('99', 'x'), '0100  --:--:--–--:--:--  x')

    def test_record_writes_the_store_only(self):
        record = self.transcript()
        source = self.source(record)
        with mock.patch.object(cpn, '_label_pool', side_effect=AssertionError('no')), \
                mock.patch.object(cpn, 'append_rows', side_effect=AssertionError('no')):
            self.assertEqual(source.record('1', source.entries[1][1], '新字', False, False), 'edit')
            self.assertIsNone(source.record('1', '新字', '第1句 text1', True, True))
        self.assertIsNone(self.store.load(record.id).cues[1].edited)
        self.assertEqual(os.listdir(self.recordings), [])

    def test_the_recognised_text_of_an_edited_line_is_what_the_engine_said(self):
        # #106: the panel's top box is the recognition, the row's text (and the bottom box) the edit
        source = self.source(self.transcript())
        self.assertEqual(source.recognised_text('1', source.entries[1][1]), '第1句 text1')
        source.record('1', source.entries[1][1], '新字', False, False)
        self.assertEqual(source.entries[1], ('1', '新字'))
        self.assertEqual(source.recognised_text('1', '新字'), '第1句 text1')
        self.assertEqual(source.recognised_text('0', source.entries[0][1]), '第0句 text0')

    def test_the_review_panel_shows_the_recognition_on_top_and_marks_the_edit(self):
        source = self.source(self.transcript())
        panel = cpn.CorrectionPanel(state=source, pastes=False, shortcuts=False)
        self.addCleanup(panel.close)
        panel.show()
        source.reload()
        APP.processEvents()
        panel.list.setCurrentRow(1)
        self.assertEqual(panel.committed.toPlainText(), '第1句 text1')
        self.assertEqual((panel.committed.diff_ranges(), panel.edit.diff_ranges()), ([], []))
        panel.edit.setPlainText('第1句 text2')
        panel.update_diff()
        self.assertEqual([panel.committed.toPlainText()[a:b] for a, b in panel.committed.diff_ranges()],
                         ['text1'])
        panel.submit()
        panel.list.setCurrentRow(0)
        panel.list.setCurrentRow(1)
        self.assertEqual(panel.committed.toPlainText(), '第1句 text1', 'still the recognition')
        self.assertEqual(panel.edit.toPlainText(), '第1句 text2', 'the saved edit')
        self.assertEqual([panel.edit.toPlainText()[a:b] for a, b in panel.edit.diff_ranges()],
                         ['text2'])

    def test_the_audio_of_a_missing_source_is_a_message_at_once(self):
        record = self.transcript()
        os.remove(record.source_path)
        source = self.source(record)
        answers = []
        source.load_audio('0', lambda key, data, message: answers.append((key, data, message)))
        self.assertEqual(answers, [('0', None, '找不到原始檔')])

    def test_the_audio_of_a_row_is_decoded_off_the_gui_thread(self):
        source = self.source(self.transcript(), clip_loader=None)
        answers = []
        source.load_audio('1', lambda key, data, message: answers.append((key, data, message)))
        self.assertEqual(answers, [], 'not answered on the calling thread')
        wait_until(lambda: answers, what='the clip')
        key, data, message = answers[0]
        self.assertEqual((key, message), ('1', ''))
        self.assertGreater(len(data), 0)

    def test_a_failed_decode_answers_with_the_reason(self):
        def broken(path, start_s, duration_s):
            raise tsource.media.MediaError('decode_failed', 'broken')

        source = self.source(self.transcript(), clip_loader=broken)
        answers = []
        source.load_audio('0', lambda key, data, message: answers.append((data, message)))
        wait_until(lambda: answers, what='the failure')
        self.assertIsNone(answers[0][0])
        self.assertEqual(answers[0][1], '無法讀取原始檔的這一段', 'no word of the program')

    def test_a_request_the_user_has_left_is_not_decoded(self):
        record = self.transcript()
        calls = []
        source = self.source(record, clip_loader=lambda *a: calls.append(a) or b'')
        source._latest[0] = 5
        job = tsource._ClipJob(source._latest, 4, '0', record.source_path, self.ffmpeg, 0.0, 1.0,
                               source._clip_loader, source._relay)
        job.run()
        self.assertEqual(calls, [])

    def test_two_clips_at_once_and_the_older_answers_last(self):
        """The pool decodes two at a time, so the clip of the line before can come after the one of the
        line shown: the panel keeps the newer (its request number, `CorrectionPanel._audio_token`)."""
        calls = []      # (begun, gate) of each decode, in the order they were asked for
        begun, gates = [threading.Event(), threading.Event()], [threading.Event(), threading.Event()]

        def loader(*_clip):
            number = len(calls)
            calls.append(number)
            begun[number].set()
            gates[number].wait(20)
            return bytes([number + 1, 0]) * 160 * (number + 1)      # 10 ms of 1, 20 ms of 2

        source = self.source(self.transcript(), clip_loader=loader)
        for gate in gates:
            self.addCleanup(gate.set)
        panel = cpn.CorrectionPanel(state=source, pastes=False, shortcuts=False, candidates=False,
                                    player=AudioPlayer(stream_factory=FakeStream))
        self.addCleanup(panel.close)
        panel.show()
        source.reload()
        self.assertTrue(begun[0].wait(20), 'the first line is being decoded')
        panel.list.setCurrentRow(1)
        self.assertTrue(begun[1].wait(20), 'and the second one at the same time')
        gates[1].set()
        wait_until(lambda: panel.player.source() == '1', what='the clip of the line shown')
        gates[0].set()
        self.assertTrue(source.wait_for_clips())
        wait_until(lambda: not source._answers, what='the older answer has been delivered')
        self.assertEqual((panel.player.source(), panel.player.duration()), ('1', 20))
        self.assertEqual(set(panel.player.samples()), {2})

    def test_a_closed_source_answers_nothing(self):
        source =self.source(self.transcript(), clip_loader=lambda *a: b'\0\0' * 10)
        answers = []
        source.load_audio('0', lambda *args: answers.append(args))
        source.close()
        source.wait_for_clips()
        APP.processEvents()
        self.assertEqual(answers, [])


if __name__ == '__main__':
    unittest.main()
