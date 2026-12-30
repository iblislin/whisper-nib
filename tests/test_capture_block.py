# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「錄製視窗的聲音」 on the 「逐字稿」 page (#376): ui/capture_block.py, its place on the page, and the way
there (ui/block_glide.py). The recording is real (transcripts.program_recording) over a fake capture:
no sound device, no program is recorded. Every name is invented.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_capture_block -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import time
import unittest
from unittest import mock

from i18n_support import use_language, zh_tw_module
zh_tw_module(globals())

import shiboken6  # noqa: E402
from fomantic_qt.segment import Segment  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

import test_program_recording as tpr  # noqa: E402
import transcript_job_support as support  # noqa: E402
from test_theme import themed  # noqa: E402
from button_form import is_labeled, wrong_forms  # noqa: E402
from frame_time import on_screen  # noqa: E402
from wait_support import picture_at_rest  # noqa: E402
from work_counter import FrameClock, WorkCounter  # noqa: E402
from whispernib import app_paths  # noqa: E402
from whispernib.transcripts import live_session as ls  # noqa: E402
from whispernib.transcripts.program_recording import LiveText, Room  # noqa: E402
from whispernib.transcripts.store import TranscriptCue  # noqa: E402
from whispernib.ui import block_glide, capture_block, motion, rec_indicator, transcripts_view  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402
from whispernib.ui.stylesheet import NOTE_LEVEL  # noqa: E402

E = ls.CaptureEvents
MEETING = ls.AudioSource('m', 'Islet Meeting', True)
PLAYER = ls.AudioSource('p', 'Fairday Player', True)
BROWSER = ls.AudioSource('b', 'Finch Browser (all tabs)', False)
ALL = [MEETING, PLAYER, BROWSER]


class RememberedChoices:
    """ui-state.json: a file of this test's own."""

    def own_ui_state(self):
        self.state_path = os.path.join(self.store.root + '-state', 'ui-state.json')
        patch = mock.patch.object(app_paths, 'ui_state_path', return_value=self.state_path)
        patch.start()
        self.addCleanup(patch.stop)


class BlockCase(tpr.RecordingCase, RememberedChoices):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        themed(cls)

    def setUp(self):
        super().setUp()
        self.own_ui_state()

    def block(self, seen=True):
        if seen:
            capture_block.remember_notice()
        block = capture_block.CaptureBlock()
        self.addCleanup(block.deleteLater)
        block.resize(600, 200)
        block.show()
        return block

    @staticmethod
    def note(label):
        return label.text() if label.isVisible() else None


class ItsFrame(BlockCase):
    """#460: `ui segment`, and `ui red segment` while it records (a red line on top)."""

    def test_a_segment_that_is_red_while_it_records(self):
        block = self.block()
        self.assertIsInstance(block.segment, Segment)
        self.assertTrue(block.segment.isAncestorOf(block.start_button))
        self.assertTrue(block.segment.isAncestorOf(block.stop_button))
        said = [block.segment.colour()]
        for source in (MEETING, PLAYER, None):
            block.set_live(source)
            said.append(block.segment.colour())
        self.assertEqual(said, [None, 'red', 'red', None])

    def test_the_red_line_is_on_top_of_the_whole_width(self):
        block = self.block()
        block.set_live(MEETING)
        QApplication.processEvents()
        box = block.segment.box_rect().toRect()
        picture = block.segment.grab().toImage()
        red = [x for x in range(box.left(), box.right() + 1)
               if picture.pixelColor(x, box.top()).name() == '#db2828']
        self.assertGreaterEqual(len(red), box.width() - 12, 'all but the round corners')
        self.assertNotEqual(picture.pixelColor(box.left(), box.center().y()).name(), '#db2828')
        self.assertLessEqual(block.width() - box.width(), 4, 'the shadow has 2 px at each side')


class ToChoose(BlockCase):
    def test_nothing_is_chosen_at_first(self):
        block = self.block()
        for sources in (None, ALL):
            block.set_sources(sources)
            self.assertEqual(block.dropdown.currentText(), '選擇程式')
            self.assertTrue(block.dropdown.isEnabled())
            self.assertFalse(block.start_button.isEnabled())
            self.assertIsNone(self.note(block.choice_note))
        self.assertEqual(block.dropdown.visible_values(), ['m', 'p', 'b'])
        self.assertEqual([block.dropdown.itemText(i) for i in (1, 3)],
                         ['Islet Meeting：正在播放', 'Finch Browser (all tabs)：目前沒有聲音'])

    def test_a_program_is_chosen_and_started(self):
        block, asked = self.block(), []
        block.startRequested.connect(asked.append)
        block.set_sources(ALL)
        block.dropdown.set_value('p')
        self.assertTrue(block.start_button.isEnabled())
        self.assertIn('請先告訴對方', self.note(block.choice_note))
        self.assertIn('麥克風', self.note(block.choice_note))
        self.assertFalse(block.first_notice.isVisible())
        QTest.mouseClick(block.start_button, Qt.MouseButton.LeftButton)
        self.assertEqual(asked, [PLAYER])

    def test_before_the_first_recording_it_asks_once(self):
        block = self.block(seen=False)
        block.set_sources(ALL)
        self.assertFalse(block.first_notice.isVisible(), 'not before a program is chosen')
        block.dropdown.set_value('m')
        self.assertTrue(block.first_notice.isVisible())
        self.assertFalse(block.start_button.isEnabled())
        self.assertIsNone(self.note(block.choice_note), 'the same sentence is not there twice')
        QTest.mouseClick(block.understood_button, Qt.MouseButton.LeftButton)
        self.assertFalse(block.first_notice.isVisible())
        self.assertTrue(block.start_button.isEnabled())
        self.assertIsNotNone(self.note(block.choice_note))
        again = self.block(seen=False)
        again.set_sources(ALL)
        again.dropdown.set_value('m')
        self.assertFalse(again.first_notice.isVisible(), 'remembered')
        self.assertTrue(again.start_button.isEnabled())

    def test_the_other_choices_of_the_window_are_kept(self):
        os.makedirs(os.path.dirname(self.state_path))
        with open(self.state_path, 'w', encoding='utf-8') as f:
            json.dump({'export_advanced': True}, f)
        self.assertFalse(capture_block.notice_seen())
        capture_block.remember_notice()
        with open(self.state_path, encoding='utf-8') as f:
            self.assertEqual(json.load(f), {'export_advanced': True, 'capture_notice_seen': True})

    def test_a_write_that_fails_costs_no_other_choice(self):
        folder = os.path.dirname(self.state_path)
        os.makedirs(folder)
        with open(self.state_path, 'w', encoding='utf-8') as f:
            json.dump({'export_advanced': True}, f)
        for broken in ('json.dump', 'os.replace'):
            with self.subTest(broken), mock.patch(broken, side_effect=OSError(28, 'full')):
                capture_block.remember_notice()
            with open(self.state_path, encoding='utf-8') as f:
                self.assertEqual(json.load(f), {'export_advanced': True})
            self.assertEqual(os.listdir(folder), ['ui-state.json'], 'nothing is left beside it')

    def test_the_chosen_one_stays_while_it_is_in_the_list(self):
        block = self.block()
        block.set_sources(ALL)
        block.dropdown.set_value('m')
        block.set_sources([PLAYER, MEETING._replace(playing=False)])
        self.assertEqual(block.dropdown.currentText(), 'Islet Meeting：目前沒有聲音')
        self.assertTrue(block.start_button.isEnabled())
        block.set_sources([PLAYER])
        self.assertIsNone(block.chosen(), 'it does not jump to another program')
        self.assertFalse(block.start_button.isEnabled())
        self.assertIsNone(self.note(block.choice_note))

    def test_nothing_plays(self):
        block = self.block()
        block.set_sources([])
        self.assertEqual(block.dropdown.currentText(), '沒有程式在播放聲音')
        self.assertFalse(block.dropdown.isEnabled())
        self.assertFalse(block.start_button.isEnabled())
        self.assertIn('它就會出現在這裡', self.note(block.choice_note))
        block.set_sources(ALL)
        self.assertTrue(block.dropdown.isEnabled())
        self.assertEqual(block.dropdown.currentText(), '選擇程式')

    def test_why_the_programs_cannot_be_known_is_said_and_nothing_can_be_started(self):
        block = self.block()
        block.set_sources(ALL)
        block.dropdown.set_value('m')
        for why, said in ((ls.STOP_UNSUPPORTED, '這個版本的 Windows'), (ls.STOP_SERVICE, 'Windows Audio'),
                          (ls.STOP_BLOCKED, 'app-audio-helper.exe'), (ls.STOP_CAPTURE, '自動再試')):
            with self.subTest(why):
                block.set_sources(None, why)
                self.assertEqual(block.dropdown.currentText(), '目前無法錄製')
                self.assertFalse(block.dropdown.isEnabled() or block.start_button.isEnabled())
                self.assertIn(said, self.note(block.choice_note))
                self.assertEqual(block.choice_note.property(NOTE_LEVEL), 'warning')
        block.set_sources(ALL)
        self.assertTrue(block.dropdown.isEnabled())
        self.assertEqual((block.dropdown.currentText(), self.note(block.choice_note)), ('選擇程式', None))
        block.dropdown.set_value('m')
        self.assertNotEqual(block.choice_note.property(NOTE_LEVEL), 'warning')

    def test_a_browser_says_that_all_its_tabs_come_in(self):
        block = self.block()
        block.set_sources([ls.AudioSource('b', 'Finch Browser', True, all_tabs=True)])
        self.assertEqual(block.dropdown.itemText(1), 'Finch Browser（所有分頁）：正在播放')

    def test_the_same_list_again_changes_nothing(self):
        block = self.block()
        block.set_sources(ALL)
        with mock.patch.object(block.dropdown, 'set_items') as set_items:
            block.set_sources(list(ALL))
            set_items.assert_not_called()
            block.set_sources(ALL[:2])                  # control
            set_items.assert_called_once()


class WhileItRecords(BlockCase):
    def state(self, elapsed, silent_since=None, phase=ls.RECORDING, level=-20.0):
        return ls.SessionState(phase=phase, elapsed_s=elapsed, level_dbfs=level, silent_since_s=silent_since)

    def live(self, source=MEETING):
        block = self.block()
        block.set_live(source)
        return block

    @staticmethod
    def levels(block):
        return [level for _moment, level in block.level_bars.glide.points]

    def test_what_it_says(self):
        block = self.live()
        self.assertTrue(block.recorder.isVisible())
        self.assertFalse(block.chooser.isVisible())
        self.assertEqual(block.name_label.text(), '正在錄製「Islet Meeting」')
        block.show_state(self.state(0.2, phase=ls.STARTING))
        self.assertEqual((block.state_note.text(), self.levels(block)), ('正在開始…', []))
        block.show_state(self.state(751.9))
        self.assertEqual(block.time_label.text(), '0:12:31')
        self.assertIn('收得到聲音', block.state_note.text())
        self.assertGreater(self.levels(block)[-1], 0.5)
        block.set_live(None)
        self.assertTrue(block.chooser.isVisible())
        self.assertFalse(block.recorder.isVisible())

    def test_a_while_without_sound(self):
        block = self.live()
        for elapsed, words, level in ((129.0, '收得到聲音', 'normal'), (130.0, '已經 30 秒沒有聲音', 'warning'),
                                      (145.0, '已經 45 秒沒有聲音', 'warning'),
                                      (100.0 + 185, '已經 3 分鐘沒有聲音', 'warning')):
            block.show_state(self.state(elapsed, silent_since=100.0, level=-120.0))
            self.assertIn(words, block.state_note.text())
            self.assertEqual(block.state_note.property(NOTE_LEVEL), level)
        block.show_state(self.state(300.0))
        self.assertEqual(block.state_note.property(NOTE_LEVEL), 'normal')

    def test_how_far_the_text_is_behind(self):                                  # #218
        block = self.live()

        def says(notice='', words='', **state):
            block.show_state(self.state(300.0, silent_since=state.pop('silent_since', None))._replace(
                engine_notice=notice, **state), True, words)
            return block.state_note.text()
        self.assertEqual(says(), '收得到聲音。會邊錄邊轉成逐字稿。')
        self.assertEqual(says(lag_s=4.9), '收得到聲音。會邊錄邊轉成逐字稿。')
        self.assertEqual(says(lag_s=5.0), '收得到聲音。逐字稿落後 5 秒。')
        self.assertEqual(says(lag_s=119.9), '收得到聲音。逐字稿落後 119 秒。')
        self.assertEqual(says(lag_s=185.0), '收得到聲音。逐字稿落後 3 分鐘。')
        self.assertEqual(says('api', 'why it waits', lag_s=60.0), 'why it waits')
        self.assertEqual(says('changed', 'other settings', lag_s=60.0), '收得到聲音。逐字稿落後 60 秒。')
        self.assertEqual(says('changed', 'other settings'), 'other settings')
        self.assertIn('沒有聲音', says('api', 'why it waits', lag_s=60.0, silent_since=200.0),
                      'what is not recorded is lost, the text is not')

    def test_the_bars_follow_the_level_and_do_not_pile_up(self):
        block = self.live()
        for level in (-120.0, -55.0, -30.0, -6.0, 0.0):
            block.show_state(self.state(1.0, level=level))
        low, floor, middle, high, over = self.levels(block)[-5:]
        self.assertEqual((low, floor, high, over), (0.0, 0.0, 1.0, 1.0))
        self.assertTrue(0.4 < middle < 0.6)
        for _ in range(capture_block.LEVELS + 50):
            block.level_bars.push(-20.0)
        self.assertEqual(len(self.levels(block)), capture_block.LEVELS)
        block.set_live(PLAYER)
        self.assertEqual(self.levels(block), [], 'the next recording starts from nothing')
        self.assertEqual(max(block.level_bars.heights()), 0.0)

    def test_the_name_of_a_program_is_only_text(self):
        block = self.live(ls.AudioSource('x', '<b>bold</b>', True))
        self.assertEqual(block.name_label.textFormat(), Qt.TextFormat.PlainText)
        self.assertIn('<b>bold</b>', block.name_label.text())


class ItsButtons(BlockCase):
    """#544: `ui labeled icon button` both (#450), and the one that stops says it in one word."""

    def test_their_form_and_what_they_say(self):
        for language, start, stop, whole in (('en', 'Start recording', 'Stop', 'Stop recording'),
                                             ('zh_TW', '開始錄製', '停止', '停止錄製')):
            with self.subTest(language=language):
                self.addCleanup(use_language, 'zh_TW')
                use_language(language)
                block = self.block()
                for button, text, icon in ((block.start_button, start, 'record'), (block.stop_button, stop, 'stop')):
                    self.assertEqual((button.text(), button.icon_name(), button.kind), (text, icon, 'primary'))
                    self.assertTrue(is_labeled(button), 'the darker square is painted')
                self.assertEqual((block.stop_button.toolTip(), block.stop_button.accessibleName()), (whole, whole))
                self.assertEqual(wrong_forms(block), [])

    def test_the_wave_takes_the_room_that_the_button_leaves_and_keeps_its_speed(self):
        block = self.block()
        block.set_live(MEETING)
        QApplication.processEvents()
        width, speed = block.level_bars.width(), block.level_bars.speed()
        block.stop_button.setText('停止錄製')       # a wider one
        QApplication.sendPostedEvents()
        self.assertGreater(width, block.level_bars.width())
        self.assertEqual(speed, block.level_bars.speed())


class BeatTime:
    """A time that only the test moves, with the beats of `beat` in it for as long as it is active."""
    GAP = round(1000 / rec_indicator.WAVE_FPS) / 1000

    def __init__(self, beat):
        self.now, self._beat = 100.0, beat

    def run(self, seconds):
        end = self.now + seconds
        while self.now + self.GAP <= end + 1e-9:
            self.now += self.GAP
            if self._beat.isActive():
                self._beat.timeout.emit()
        self.now = end


class TheWave(BlockCase):
    """#544: the wave runs like the one of the status label, with reports that come 4 times a second."""
    EVERY = ls.TICK_MS / 1000

    def setUp(self):
        super().setUp()
        self.shown_block = block = self.block()
        self.wave = block.level_bars
        self.time = BeatTime(self.wave.beat)
        self.wave._clock = lambda: self.time.now
        on_screen(self.wave, 60).geometry = QApplication.primaryScreen().geometry
        block.set_live(MEETING)
        QApplication.processEvents()        # the size of its place

    def hear(self, *dbfs):
        for level in dbfs:
            self.time.run(self.EVERY)
            self.wave.push(level)

    def frames(self, seconds):
        """When the wave asked for a repaint in the next `seconds`."""
        at = []
        with mock.patch.object(self.wave, 'update', lambda *_: at.append(self.time.now)):
            self.time.run(seconds)
        return at

    def top(self):
        """Where the highest bars are painted, in px from the right edge."""
        image = self.wave.grab().toImage()
        ground = image.pixelColor(0, 0)
        ink = [sum(image.pixelColor(x, y) != ground for y in range(image.height())) for x in range(image.width())]
        highest = [x for x, count in enumerate(ink) if count == max(ink)]
        return (image.width() - 1 - sum(highest) / len(highest)) / image.devicePixelRatio()

    def label_speed(self, percent):
        """px a second of the bars of a status label that records on the same screen."""
        label = rec_indicator.RecIndicator(
            platform_name='xcb', compositor_probe=lambda: True, position_source=lambda: 'top',
            playful_source=lambda: False, opacity_source=lambda: 80, size_source=lambda: percent,
            cursor_source=lambda: QPoint(-5000, -5000), style_source=lambda: STYLES['bar'])
        self.addCleanup(label.deleteLater)
        label.updateStatus('recording')
        bar, gap, _width = label._wave_metrics()
        label.push_level(1.0)
        before = label.shown_levels().index(1.0)
        for _ in range(50):
            label.push_level(0.0)
        moved = (before - label.shown_levels().index(1.0)) * (bar + gap)
        label.hide()
        return moved / (50 * rec_indicator.WAVE_PEAK_MS / 1000)

    def test_it_is_as_fast_as_the_label_at_each_size(self):
        speeds = []
        for percent in (70, 100, 200):
            with self.subTest(percent=percent), mock.patch.object(
                    rec_indicator.RecIndicator, '_configured_size', return_value=percent):
                self.wave.clear()
                self.hear(-120.0, 0.0, -120.0, -120.0)
                before = self.top()
                self.hear(*[-120.0] * 6)
                speeds.append(self.label_speed(percent))
                self.assertAlmostEqual((self.top() - before) / 1.5, speeds[-1], delta=0.05 * speeds[-1])
                self.assertAlmostEqual(self.wave.speed(), speeds[-1])
        self.assertGreater(speeds[-1], speeds[0], 'control: a larger label is faster')

    def test_each_report_is_shown_one_report_later_and_nothing_is_higher(self):
        self.assertEqual((capture_block.QUIET_DBFS, capture_block.LOUD_DBFS), (-55.0, -6.0), 'control')
        levels = [-50.0, -20.0, -35.0, -6.0, -40.0]
        heights = [(dbfs + 55) / 49 for dbfs in levels]
        self.hear(levels[0])
        for before, now, dbfs in zip(heights, heights[1:], levels[1:]):
            self.hear(dbfs)
            self.assertAlmostEqual(self.wave.heights()[-1], before, places=6)
            for share in (0.25, 0.5, 0.75):     # a straight way to the next
                self.time.run(self.EVERY / 4)
                self.assertAlmostEqual(self.wave.heights()[-1], before + share * (now - before), places=6)
                self.assertLessEqual(max(self.wave.heights()), 1.0)
            self.time.now -= 0.75 * self.EVERY

    def test_a_late_report_makes_no_jump_and_changes_nothing_that_was_shown(self):
        for late in (0.26, 0.6, 1.5):
            with self.subTest(late=late):
                self.wave.clear()
                self.hear(-20.0, -10.0)
                self.time.run(late)
                before = self.wave.heights()
                self.assertGreater(max(before), 0.5, 'control')
                self.wave.push(-6.0)
                for a, b in zip(before, self.wave.heights()):
                    self.assertAlmostEqual(a, b, places=2)

    def test_without_reports_it_goes_down_and_stops(self):
        self.hear(-10.0, -10.0, -10.0)
        self.assertTrue(self.wave.beat.isActive())
        newest = []
        for _ in range(30):
            self.time.run(self.time.GAP)
            newest.append(self.wave.heights()[-1])
        self.assertEqual(newest, sorted(newest, reverse=True), 'only down')
        self.assertLess(max(a - b for a, b in zip(newest, newest[1:])), 0.25, 'no jump')
        self.assertEqual(newest[-1], 0.0)
        self.assertGreater(max(self.wave.heights()), 0.5, 'the hill is on its way to the left')
        self.time.run(self.wave.width() / self.wave.speed() + 0.1)
        self.assertEqual(max(self.wave.heights()), 0.0)
        self.assertFalse(self.wave.beat.isActive())
        self.hear(*[-120.0] * 4)
        self.assertEqual(self.frames(2.0), [], 'silence does not move')
        self.hear(-10.0)
        self.assertEqual(len(self.frames(1.0)), 30, 'control')

    def test_nothing_runs_while_nobody_sees_it(self):
        self.hear(-10.0, -10.0)
        self.assertEqual(len(self.frames(0.2)), 6, 'control')
        block = self.shown_block
        for away, back in ((block.hide, block.show), (block.showMinimized, block.showNormal),
                           (lambda: block.set_live(None), lambda: block.set_live(MEETING))):
            away()
            self.assertEqual(self.frames(0.5), [])
            self.assertFalse(self.wave.beat.isActive())
            self.hear(-10.0, -10.0)
            self.assertFalse(self.wave.beat.isActive(), 'a report does not start it')
            back()
            self.hear(-10.0, -10.0)
            self.assertEqual(len(self.frames(0.2)), 6, 'it goes on')

    def test_a_frame_paints_the_wave_and_nothing_else(self):
        self.hear(-10.0, -10.0)
        # The button that stops took the focus with the recording, and its colour changes once, for 0.1 s
        picture_at_rest(self, self.shown_block.stop_button)
        ticks = []
        self.wave.beat.timeout.connect(lambda: ticks.append(1))
        with WorkCounter(QApplication.instance()) as work:
            for _ in range(5):
                self.time.run(self.time.GAP)
                QApplication.processEvents()
        painted = {widget: count for (kind, widget), count in work.counts.items() if kind == 'paints'}
        self.assertEqual([widget for widget in painted if 'LevelBars' not in widget], [])
        self.assertGreaterEqual(sum(painted.values()), 2, 'control')
        self.assertLessEqual(sum(painted.values()), len(ticks))     # (Qt joins two that nothing came between)

    def test_it_stands_on_the_colour_of_its_segment(self):
        """It paints its ground itself, so that a frame paints nothing behind it."""
        picture = self.shown_block.grab().toImage()
        corner = self.wave.mapTo(self.shown_block, QPoint(0, 0))
        ratio = picture.devicePixelRatio()
        inside, outside = (picture.pixelColor(round((corner.x() + x) * ratio), round((corner.y() + 2) * ratio))
                           for x in (2, -2))
        self.assertEqual(inside, outside)

    def test_with_less_motion_it_does_what_the_label_does(self):
        """The wave of the bar label follows the voice all the same."""
        with mock.patch.object(motion, 'motion_reduced', return_value=True):
            self.hear(-10.0, -10.0)
            self.assertEqual(len(self.frames(0.2)), 6)


class RoomOnTheDisk(BlockCase):
    """Said when a program is chosen, and looked at again with each press of the button."""
    HOUR = 3600.0

    def choose_with(self, seconds, limit_s=4 * HOUR):
        self.room = None if seconds is None else Room(seconds, limit_s, 280_000)
        self.asked, self.begun = [], []
        capture_block.remember_notice()
        block = capture_block.CaptureBlock(room=lambda: self.asked.append(1) or self.room)
        self.addCleanup(block.deleteLater)
        block.startRequested.connect(self.begun.append)
        block.resize(600, 300)
        block.show()
        block.set_sources(ALL)
        self.assertEqual(self.asked, [], 'the disk is not looked at before a choice')
        block.dropdown.set_value('m')
        return block

    def test_enough_says_nothing(self):
        for seconds, limit_s in ((4.1 * self.HOUR, 4 * self.HOUR), (4.1 * self.HOUR, None), (None, None)):
            with self.subTest(seconds=seconds, limit_s=limit_s):
                block = self.choose_with(seconds, limit_s)
                self.assertIsNone(self.note(block.room_note))
                block.start_button.click()
                self.assertEqual(self.begun, [MEETING])

    def test_less_than_the_longest_time(self):
        for seconds, limit_s, said in ((2.9 * self.HOUR, 4 * self.HOUR, '2 小時'),
                                       (3 * self.HOUR, None, '3 小時'),
                                       (1.9 * self.HOUR, 4 * self.HOUR, '110 分鐘'),
                                       (660.0, 4 * self.HOUR, '10 分鐘')):
            with self.subTest(seconds=seconds, limit_s=limit_s):
                block = self.choose_with(seconds, limit_s)
                self.assertIn(said, self.note(block.room_note))
                self.assertIn('自動停止', self.note(block.room_note))
                self.assertIn('請先告訴對方', self.note(block.choice_note), 'that one stays')
                block.start_button.click()
                self.assertEqual(self.begun, [MEETING], 'it may begin')

    def test_too_little_begins_nothing_until_there_is_room(self):
        block = self.choose_with(100.0)
        self.assertIn('清出至少 140.0 MB', self.note(block.room_note))
        self.assertEqual(block.room_note.property(NOTE_LEVEL), 'warning')
        block.start_button.click()
        self.assertEqual(self.begun, [])
        self.room = Room(9 * self.HOUR, 4 * self.HOUR, 280_000)     # the user has made room
        block.start_button.click()
        self.assertEqual(self.begun, [MEETING])
        self.assertIsNone(self.note(block.room_note))

    def test_the_list_that_changes_does_not_ask_the_disk(self):
        block = self.choose_with(100.0)
        asked = len(self.asked)
        block.set_sources([MEETING._replace(playing=False), PLAYER])
        block.set_sources(ALL)
        self.assertEqual(len(self.asked), asked)
        self.assertIsNotNone(self.note(block.room_note))
        block.set_sources([PLAYER])
        self.assertIsNone(self.note(block.room_note), 'nothing is chosen any more')


class PageCase(BlockCase):
    WIDTH = 640

    def page(self, height=700, **over):
        """The real page in a scroll area, as the main window has it."""
        capture_block.remember_notice()
        self.capture.list_sources = lambda: ALL
        self.recording = self.make(look_every_s=0.01, **over)
        self.addCleanup(self.recording.close)
        view = self.view = transcripts_view.TranscriptsView(
            self.queue, self.store, lambda: None, lambda: None, lambda: None, ffmpeg=lambda: 'ffmpeg',
            recording=self.recording)
        area = self.area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(view)
        area.resize(self.WIDTH, height)
        area.show()
        self.addCleanup(self.away_with, area)
        return view

    def away_with(self, area):
        self.recording.interrupt()
        self.queue.cancel_all()             # its jobs tell the page, which goes now
        self.until(lambda: not self.queue.active(), 'the end of the queue')
        area.hide()
        QApplication.processEvents()
        area.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def choose(self, key='m'):
        block = self.view.capture_block
        self.until(lambda: block.dropdown.count() == 4, 'the programs')
        block.dropdown.set_value(key)
        self.until(lambda: block.start_button.isEnabled(), 'the choice')

    def order(self):
        """What stands in the column, from the top."""
        column = self.view.queue_column.layout()
        names = {self.view.capture_block: 'block', self.view.drop_zone: 'zone',
                 self.view.file_buttons: 'buttons'}
        return [names[w] for w in (column.itemAt(i).widget() for i in range(column.count())) if w in names]

    def press(self, button):
        """A click of the hand on `button`; returns where, in the window."""
        point = button.rect().center()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=point)
        return button.mapTo(self.area, point)

    def press_at(self, at):
        """The next click at the same place, on whatever is there now."""
        target = self.area.childAt(at)
        QTest.mouseClick(target, Qt.MouseButton.LeftButton, pos=target.mapFrom(self.area, at))
        return target

    def begin_recording(self):
        self.began = self.clock.now
        self.choose()
        at = self.press(self.view.capture_block.start_button)
        self.capture.event(E.STARTED, tpr.tls.FORMAT)
        self.until(lambda: self.recording.state().phase == ls.RECORDING, 'the start')
        return at

    def out_of_the_guard(self):
        self.until(lambda: not self.view.findChildren(block_glide.ClickGuard), 'the end of the guard')


class OnThePage(PageCase):
    def test_a_computer_that_cannot_record_has_no_block(self):
        self.assertIsNone(self.page(capture=None).capture_block)

    def test_it_goes_to_the_top_and_back(self):
        view = self.page()
        told = []
        view.recordingShown.connect(told.append)
        self.assertEqual(self.order(), ['zone', 'block', 'buttons'])
        self.assertFalse(view.drop_zone.compact())
        self.begin_recording()
        self.assertEqual(self.order(), ['block', 'zone', 'buttons'])
        self.assertTrue(view.drop_zone.compact())
        self.assertTrue(view.capture_block.is_live())
        self.assertEqual(self.capture.source, 'm')
        self.assertEqual(view._past_ids, [], 'what is recorded is not in the list')
        self.play_value(500)
        self.out_of_the_guard()
        with mock.patch.object(self.queue, '_pump'):
            self.press(view.capture_block.stop_button)
            self.assertEqual(self.order(), ['zone', 'block', 'buttons'])
            self.assertFalse(view.capture_block.is_live())
            self.assertEqual(len(view.queue_ids()), 1)
            self.assertTrue(view.drop_zone.compact(), 'its text is being made')
        self.assertEqual(told, [True, False])
        self.queue._pump()
        self.until(lambda: len(view._past_ids) == 1, 'the transcript in the list')

    def test_the_time_and_the_level_go_on(self):
        view = self.page()
        self.begin_recording()
        self.play_value(8000)
        self.until(lambda: view.capture_block.time_label.text() == '0:00:01', 'the time')
        self.assertGreater(max(level for _moment, level in view.capture_block.level_bars.glide.points), 0.5)

    def test_a_folder_that_cannot_be_made_is_told(self):
        view = self.page()
        self.choose()
        with mock.patch.object(self.store, 'create_recording', side_effect=OSError(28, 'full')), \
                mock.patch.object(transcripts_view.error_log, 'report') as report:
            self.press(view.capture_block.start_button)
        report.assert_called_once()
        self.assertEqual(self.order(), ['zone', 'block', 'buttons'])
        self.assertFalse(view.capture_block.is_live())

    def test_the_programs_are_asked_for_only_while_the_page_shows(self):
        view = self.page()
        self.assertTrue(self.recording._wanted)
        self.area.hide()
        self.assertFalse(self.recording._wanted)
        self.area.show()
        self.assertTrue(self.recording._wanted)
        self.assertIsNotNone(view)

    def test_showing_the_page_again_builds_nothing(self):
        from whispernib.ui.widgets.widget_lists import all_widgets
        self.page()
        self.choose()
        QApplication.processEvents()

        def widgets():
            return {shiboken6.getCppPointer(w)[0]: type(w).__name__ for w in all_widgets(QApplication.instance())}
        before = widgets()
        self.area.hide()
        self.area.show()
        QApplication.processEvents()
        self.assertEqual({at: name for at, name in widgets().items() if at not in before}, {})

    def test_the_focus_goes_with_the_block(self):
        view = self.page()
        self.area.activateWindow()
        self.choose()
        view.capture_block.start_button.setFocus()
        self.until(lambda: view.capture_block.start_button.hasFocus(), 'the focus')
        self.begin_recording()
        self.assertTrue(view.capture_block.stop_button.hasFocus())


class TextOnThePage(PageCase):
    """#218: the transcript that is made while it records. The engine is invented, the job is the real one."""

    def setUp(self):
        super().setUp()
        self.blockers = []

    def live_page(self, on=True, transcribe=None, **live):
        given = dict(engine=lambda: 'model-a', unavailable=lambda: None, keeper=self.keeper, gate=self.gate,
                     transcribe=transcribe or support.FakeTranscribe(), low_priority=lambda: False)
        given.update(live)
        view = self.page(live_text=lambda: on, live=LiveText(**given))
        make_session = self.recording._make_session

        def noted(*args, **kwargs):
            session = self.session_made = make_session(*args, **kwargs)
            self.addCleanup(self.end_text, session)
            return session
        self.recording._make_session = noted
        self.addCleanup(self.recording.interrupt)
        return view

    def end_text(self, session):
        for blocker in self.blockers:
            blocker.release.set()
        if shiboken6.isValid(session):
            session.interrupt()
            self.end_threads(session)

    def blocked(self, at):
        blocker = tpr.tq.Blocker(at=at)
        self.blockers.append(blocker)
        return blocker, support.FakeTranscribe(blocker)

    def record_speech(self, seconds=9.0):
        self.began = self.clock.now
        self.choose()
        self.press(self.view.capture_block.start_button)
        self.capture.event(E.STARTED, tpr.tls.MONO)
        self.until(lambda: self.recording.state().phase == ls.RECORDING, 'the start')
        self.play(tpr.tls.speech(tpr.tls.BURSTS, seconds), 16000)
        return self.recording.tid()

    def lines(self):
        return self.view.panel.list.count()

    def row(self, tid):
        view = self.view
        return [view.past_table.cell(view._past_ids.index(tid), column) for column in range(5)]

    def stop(self):
        self.out_of_the_guard()
        self.press(self.view.capture_block.stop_button)

    def test_it_is_in_the_list_and_opens_by_itself(self):
        view = self.live_page()
        tid = self.record_speech()
        self.assertEqual((view._past_ids, view.queue_ids()), ([tid], []))
        box, name, _day, length, count = self.row(tid)
        self.assertEqual((box, length, count), ('', '—', '—'), 'no box to tick')
        self.assertTrue(name.startswith('Islet Meeting ') and name.endswith(' (錄製中)'), name)
        self.assertEqual(view.source.tid, tid)
        self.assertEqual(view.past_table.active_row(), 0)
        self.until(lambda: self.lines() >= 2, 'the lines')
        self.assertTrue(self.recording.recording())
        self.assertFalse(view.review_status.isVisible(), 'the block says that it records')
        self.assertFalse(view.missing_message.isVisible())
        self.assertEqual(view.review_box.mapTo(view.detail_column, QPoint(0, 0)).y(), 0, 'the lines begin at the top')

    def test_nothing_but_reading_and_correcting_before_the_end(self):
        view = self.live_page()
        tid = self.record_speech()
        self.until(lambda: self.lines() >= 2, 'the lines')
        view.panel.list.selectAll()
        for button in (view.toolbox.export_button, view.toolbox.export_audio_button, view.delete_button):
            self.assertFalse(button.isEnabled())
        self.assertIsNone(view.export_audio())
        view._box_cell_clicked(0, 0)
        view.set_checked(tid)
        self.assertEqual(view._checked, set())
        self.assertFalse(view.delete_button.isEnabled())
        view._checked = {tid}
        with mock.patch.object(transcripts_view.Modal, 'confirm', return_value=True):
            self.assertFalse(view.delete_selected())
        self.stop()
        self.until(lambda: self.status(tid) == 'done' and view._past_ids == [tid], 'the end of the text')
        self.assertTrue(view.toolbox.export_button.isEnabled())
        self.assertIsNotNone(view.past_table.cell_widget(0, 0), 'the box')
        self.assertEqual(self.row(tid)[4], str(len(tpr.tls.BURSTS)))
        view.set_checked(tid)
        self.assertTrue(view.delete_button.isEnabled())

    def test_the_one_that_is_open_stays_open(self):
        view = self.live_page()
        other = self.store.create(__file__, 10.0, 'm', 'b')      # (any file)
        self.store.set_status(other.id, 'done')
        view.open_transcript(other.id)
        tid = self.record_speech()
        self.assertEqual(view.source.tid, other.id)
        view.past_table.rowActivated.emit(view._past_ids.index(tid))
        self.assertEqual(view.source.tid, tid)

    def test_a_step_of_the_recording_builds_no_list_and_asks_no_file(self):    # repaint-cost.md
        view = self.live_page()
        self.record_speech()
        self.until(lambda: self.lines() >= 2 and self.recording.state().lag_s == 0, 'the lines')
        had = self.lines()
        with mock.patch.object(view, 'refresh_lists', side_effect=AssertionError('the list')), \
                mock.patch.object(self.store, 'source_state', side_effect=AssertionError('a file')), \
                mock.patch.object(self.store, 'list', side_effect=AssertionError('all transcripts')):
            self.recording.changed.emit()
            self.store.append_cues(view.source.tid, [TranscriptCue(20.0, 21.0, 'more')], 21.0)
        self.assertEqual(self.lines(), had + 1)

    def test_the_block_says_how_far_it_is_behind(self):
        blocker, transcribe = self.blocked(at=0)
        view = self.live_page(transcribe=transcribe)
        tid = self.record_speech()
        self.until(blocker.reached.is_set, 'the request')
        note = view.capture_block.state_note
        self.session_made._on_lag(12.4)
        self.assertEqual(note.text(), '收得到聲音。逐字稿落後 12 秒。')
        self.session_made._on_waiting('api')
        self.assertEqual(note.text(), view.notice_text('api'))
        self.assertEqual(view.status_text(), '', 'said once')
        self.session_made._on_waiting('')
        self.session_made._on_lag(0.0)
        self.assertEqual(note.text(), '收得到聲音。會邊錄邊轉成逐字稿。')
        self.assertEqual(self.recording.live_tid(), tid)

    def test_after_the_stop_it_is_in_work(self):
        blocker, transcribe = self.blocked(at=1)
        view = self.live_page(transcribe=transcribe)
        tid = self.record_speech()
        self.until(lambda: blocker.reached.is_set() and self.lines() == 1, 'the first line, and the next request')
        self.stop()
        self.assertEqual((view.queue_ids(), view._past_ids), ([tid], []))
        self.assertTrue(view.queue_header.isVisible())
        self.assertTrue(view.review_status.isVisible(), 'as over a file of the queue')
        item = view.queue_item(tid)
        self.assertTrue(item.is_open() and item.cancel_button.isVisible())
        done = self.store.head(tid).processed_s
        self.assertGreater(done, 0)
        self.assertAlmostEqual(item.progress.percent(), 100 * done / 9.0, places=3)
        self.assertEqual(item.progress.line(), '', 'not 「排隊中」')
        self.assertFalse(view.delete_button.isEnabled())
        view._checked = {tid}           # (ticked before it was the queue's: the question can take long)
        with mock.patch.object(transcripts_view.Modal, 'confirm', return_value=True):
            self.assertFalse(view.delete_selected())
        view._checked = set()
        self.assertEqual(item.eta_label.text(), '')
        view._text_from[tid] = (time.monotonic() - 10.0, 4.0)       # 2 s of sound in 10 s, and 3 s are left
        with mock.patch.object(view, 'refresh_lists', side_effect=AssertionError('the list')):
            self.store.append_cues(tid, [], 6.0)
            self.recording.changed.emit()
        self.assertAlmostEqual(item.progress.percent(), 100 * 6.0 / 9.0, places=3)
        self.assertRegex(item.eta_label.text(), r'0:00:1[5-9]')
        self.session_made._on_waiting('reloading')
        self.assertEqual(item.eta_label.text(), '')
        blocker.release.set()
        self.until(lambda: view._past_ids == [tid], 'the text')
        self.assertEqual((view.queue_ids(), self.status(tid)), ([], 'done'))

    def test_cancel_after_the_stop(self):
        blocker, transcribe = self.blocked(at=1)
        view = self.live_page(transcribe=transcribe)
        tid = self.record_speech()
        self.until(blocker.reached.is_set, 'the request')
        self.stop()
        self.out_of_the_guard()
        self.press(view.queue_item(tid).cancel_button)
        blocker.release.set()
        self.until(lambda: view._past_ids == [tid], 'the end')
        self.assertTrue(self.row(tid)[1].endswith(' (已取消)'))
        self.assertGreater(self.lines(), 0)

    def test_an_engine_that_does_not_come_back(self):
        away = ['api']
        view = self.live_page(engine=lambda: None if away else 'model-a', unavailable=lambda: away[0] if away else None)
        view.engine_status = lambda: away[0] if away else None
        tid = self.record_speech()
        self.until(lambda: self.recording.state().engine_notice == 'api', 'the notice')
        self.stop()
        self.assertEqual(view.status_text(), view.notice_text('api'), 'as for a file of the queue')
        view.refresh_engine()
        self.assertTrue(view.requirement.isVisible() and view.switch_button.isVisible(), 'the way out')
        away.clear()
        view.refresh_engine()
        self.until(lambda: self.status(tid) == 'done', 'the text')
        self.assertEqual(view.status_text(), '')

    def test_an_engine_that_goes_while_another_page_is_shown(self):
        blocker, transcribe = self.blocked(at=1)
        view = self.live_page(transcribe=transcribe)
        self.record_speech()
        self.until(blocker.reached.is_set, 'the request')
        self.stop()
        view.hide()                     # 「API」 is switched on in the settings
        self.session_made._on_waiting('api')
        view.show()
        self.assertEqual(view.status_text(), view.notice_text('api'))

    def test_the_next_recording_while_the_text_of_the_last_is_made(self):
        blocker, transcribe = self.blocked(at=1)
        view = self.live_page(transcribe=transcribe)
        first = self.record_speech()
        self.until(blocker.reached.is_set, 'the request')
        self.stop()
        self.out_of_the_guard()
        second = self.record_speech(1.0)
        self.assertEqual((view.queue_ids(), view._past_ids), ([first], [second]))
        self.assertEqual(view.source.tid, first)
        blocker.release.set()
        self.until(lambda: sorted(view._past_ids) == sorted([first, second]), 'the text of the first')
        self.assertEqual(self.row(second)[0], '')

    def test_off_nothing_is_different(self):
        view = self.live_page(on=False)
        with mock.patch.object(view, '_show_review', side_effect=AssertionError('opened')):
            tid = self.record_speech()
            self.assertEqual((view._past_ids, view.queue_ids(), view.source), ([], [], None))
            self.assertFalse(view.past_table.isVisible())
            self.assertEqual(view.capture_block.state_note.text(), '收得到聲音。停止之後會轉成逐字稿。')
            with mock.patch.object(self.queue, '_pump'):
                self.stop()
                self.assertEqual((view.queue_ids(), view._past_ids), ([tid], []))
                self.assertEqual(view.queue_item(tid).progress.line(), '排隊中')
            self.queue._pump()
            self.until(lambda: view._past_ids == [tid], 'the text of the queue')
        self.assertEqual(view._texts, {})


class WhyItEnded(PageCase):
    def end(self, kind, detail=None):
        self.capture.event(kind, detail)
        self.until(lambda: not self.view.capture_block.is_live(), 'the end')
        self.out_of_the_guard()                 # (of the click that began it)
        return self.view.capture_block

    def test_the_program_was_closed(self):
        self.page()
        self.begin_recording()
        self.play_value(500)
        block = self.end(E.TARGET_EXITED)
        self.assertTrue(block.end_notice.isVisible())
        self.assertEqual(block.end_notice.header_text(), '錄製的程式關閉了，錄製已經停止')
        self.assertIn('已經錄到的聲音會留著', block.end_notice.text())
        QTest.mouseClick(block.end_button, Qt.MouseButton.LeftButton)
        self.assertFalse(block.end_notice.isVisible())

    def test_it_goes_with_the_next_recording(self):
        self.page()
        self.begin_recording()
        self.play_value(500)
        block = self.end(E.TARGET_EXITED)
        self.press(block.start_button)
        self.assertTrue(block.is_live())
        self.recording.stop()
        self.assertFalse(block.end_notice.isVisible(), 'an end that was asked for says nothing')

    def test_one_that_never_had_sound(self):
        self.page()
        self.begin_recording()
        block = self.end(E.VIOLATION, 'other')
        self.assertEqual(block.end_notice.header_text(), '沒有錄到聲音')
        self.assertIn('不是來自你選擇的程式', block.end_notice.text())
        self.assertEqual(block.end_notice.variant(), 'warning')
        self.press(block.start_button)
        self.capture.event(E.STARTED, tpr.tls.FORMAT)
        self.play_value(500)
        self.assertEqual(self.end(E.TARGET_EXITED).end_notice.variant(), 'info', 'not orange for good')


class TheWayThere(PageCase):
    def glides(self):
        return [g for g in self.area.viewport().findChildren(block_glide.BlockGlide) if g.runs()]

    def test_it_glides_after_a_click_and_the_page_is_already_there(self):
        self.page()
        self.begin_recording()
        glide, = self.glides()
        self.assertEqual(self.order()[0], 'block')
        self.assertEqual(glide.geometry(), self.area.viewport().rect())
        before, after = glide._before, glide._after
        self.assertGreater(before.block.top, after.block.top, 'upwards')
        for part in (0.0, 0.5, 1.0):
            glide._step(part)
            self.assertFalse(self.area.grab().isNull())
        self.until(lambda: not self.glides(), 'the end of the glide')

    def test_the_first_and_the_last_picture_are_the_page(self):
        # Two things that change by themselves are kept still, or they are what differs: the button for
        # deleting, which has just been made and still fades to its disabled look (the clock runs that to its
        # end), and the block's line, which says something else than 「正在開始…」 as soon as sound arrives,
        # with the first bar of the level (none arrives here)
        clock = FrameClock(QApplication.instance())
        clock.__enter__()
        self.addCleanup(clock.__exit__)
        self.page()
        self.choose()
        self.area.setFocus()
        clock.run()
        old = self.area.grab().toImage()
        self.press(self.view.capture_block.start_button)
        glide, = self.glides()
        glide._step(0.0)
        first = self.area.grab().toImage()
        glide._step(1.0)
        last = self.area.grab().toImage()
        glide.finish()
        self.view.capture_block.stop_button.clearFocus()
        clock.run()
        new = self.area.grab().toImage()
        self.assertEqual(self.recording.state().phase, ls.STARTING, 'the block still says the same')
        self.assertLess(self.unlike(old, first), 0.01)
        self.assertLess(self.unlike(last, new), 0.01)
        self.assertGreater(self.unlike(old, new), 0.05, 'control: the two pages differ')

    @staticmethod
    def unlike(one, other):
        """The share of the points that clearly differ (every fourth in both directions)."""
        points = [(x, y) for x in range(0, one.width(), 4) for y in range(0, one.height(), 4)]
        far = sum(abs(one.pixelColor(*p).lightness() - other.pixelColor(*p).lightness()) > 25 for p in points)
        return far / len(points)

    def test_a_page_that_was_scrolled_goes_to_its_top(self):
        self.page(height=260)
        self.choose()
        self.area.ensureWidgetVisible(self.view.capture_block.start_button)
        self.assertGreater(self.area.verticalScrollBar().value(), 0)
        self.begin_recording()
        self.assertEqual(self.area.verticalScrollBar().value(), 0)

    def test_an_end_that_nobody_clicked_moves_nothing_under_the_reader(self):
        for number in range(8):             # a list to read
            self.store.set_status(self.store.create_recording(f'r{number}', 'm', 'b').id, 'done')
        self.page(height=260)
        self.begin_recording()
        self.play_value(500)
        self.until(lambda: not self.glides(), 'the end of the glide')
        bar = self.area.verticalScrollBar()
        self.until(lambda: bar.maximum() > 150, 'the layout')
        bar.setValue(150)
        self.capture.event(E.TARGET_EXITED)
        self.until(lambda: not self.view.capture_block.is_live(), 'the end')
        self.assertEqual(self.glides(), [])
        self.assertEqual(bar.value(), 150)

    def test_the_wheel_and_another_page_end_it(self):
        self.page()
        self.begin_recording()
        glide, = self.glides()
        self.area.hide()
        self.assertFalse(glide.runs())

    def test_less_motion(self):
        self.page()
        with mock.patch.object(motion, 'motion_reduced', return_value=True):
            self.begin_recording()
        self.assertEqual((self.glides(), self.order()[0]), ([], 'block'))


class TheSecondClick(PageCase):
    """What lies under the pointer after the block has gone does not get the rest of a double click."""

    def setUp(self):
        super().setUp()
        self.dialogs = []
        patch = mock.patch.object(transcripts_view.TranscriptsView, 'choose_files',
                                  lambda _view: self.dialogs.append(1))
        patch.start()
        self.addCleanup(patch.stop)

    def stop_and_press_again(self):
        view = self.page()
        self.begin_recording()
        self.play_value(500)
        self.out_of_the_guard()
        with mock.patch.object(self.queue, '_pump'):
            self.press(view.capture_block.stop_button)
            # how much of it lies under 「停止」 depends on the font and the language: press it itself
            self.press(view.add_button)

    def test_stop_does_not_open_the_file_dialog(self):
        self.stop_and_press_again()
        self.assertEqual(self.dialogs, [])
        self.out_of_the_guard()
        self.press(self.view.add_button)
        self.assertEqual(self.dialogs, [1], 'control: a new click does')

    def test_nor_does_a_click_on_stop_that_comes_when_it_has_just_ended_by_itself(self):
        # #448: the program was closed; the hand was on its way to the button
        view = self.page()
        self.begin_recording()
        self.play_value(500)
        self.out_of_the_guard()
        with mock.patch.object(self.queue, '_pump'):
            self.capture.event(E.TARGET_EXITED)
            self.until(lambda: not view.capture_block.is_live(), 'the end')
            self.press(view.add_button)        # (as in stop_and_press_again)
        self.assertEqual(self.dialogs, [])
        self.out_of_the_guard()
        self.press(view.add_button)
        self.assertEqual(self.dialogs, [1], 'control: a new click does')

    def test_nor_with_less_motion(self):
        with mock.patch.object(motion, 'motion_reduced', return_value=True):
            self.stop_and_press_again()
        self.assertEqual(self.dialogs, [])

    def test_start_does_not_stop_nor_open_a_transcript(self):
        view = self.page()
        opened = []
        view.past_table.rowActivated.connect(opened.append)
        self.choose()
        at = self.press(view.capture_block.start_button)
        self.press_at(at)
        self.assertEqual(opened, [])
        self.assertTrue(self.recording.recording())

    def test_a_start_that_takes_long_does_not_use_up_the_time(self):
        """The second press waits in the queue while the first one is still being answered."""
        view = self.page()
        with mock.patch.object(QApplication, 'doubleClickInterval', return_value=20), \
                mock.patch.object(block_glide, 'GLIDE_MS', 20):
            block_glide.ClickGuard(view)
            time.sleep(0.05)                    # the slot is still running: longer than the guard's time
            pressed = []
            second = QTimer()                   # (a timer comes after what is only queued)
            second.setSingleShot(True)
            second.timeout.connect(lambda: pressed.append(self.press(view.add_button)))
            second.start(1)
            self.until(lambda: pressed, 'the second press')
        self.assertEqual(self.dialogs, [])
        self.out_of_the_guard()
        self.press(view.add_button)
        self.assertEqual(self.dialogs, [1], 'control: later it does')

    def test_enter_twice_does_not_stop(self):
        view = self.page()
        self.area.activateWindow()
        self.choose()
        block = view.capture_block
        block.start_button.setFocus()
        self.until(lambda: block.start_button.hasFocus(), 'the focus')
        QTest.keyClick(block.start_button, Qt.Key.Key_Return)
        self.assertTrue(self.recording.recording())
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Space):
            QTest.keyClick(block.stop_button, key)
        self.assertTrue(self.recording.recording())
        self.out_of_the_guard()
        QTest.keyClick(block.stop_button, Qt.Key.Key_Return)
        self.assertFalse(self.recording.recording(), 'control: later it does')

    def test_the_rest_of_the_program_takes_clicks(self):
        self.page()
        other = capture_block.CaptureBlock()
        self.addCleanup(other.deleteLater)
        other.set_live(MEETING)
        other.show()
        asked = []
        other.stopRequested.connect(lambda: asked.append(1))
        self.begin_recording()
        QTest.mouseClick(other.stop_button, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
        self.assertEqual(asked, [1])


if __name__ == '__main__':
    unittest.main()
