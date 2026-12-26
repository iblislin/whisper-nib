# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
While a take is recorded or recognised, the label belongs to it (#433): a message neither replaces nor
hides it. One that still matters afterwards waits in the label until the take is over.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_keeps_the_take
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import types
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
from i18n_support import zh_tw_module  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402

zh_tw_module(globals())

import numpy as np  # noqa: E402
from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from whisperwriter import main, result_thread, streaming_partials  # noqa: E402
from whisperwriter.ui import rec_indicator, theme  # noqa: E402
from whisperwriter.ui.label_style import STYLES  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

App = main.WhisperWriterApp
# every caller of show_notice, with whether its message waits for the end of the take
CALLERS = {
    'replaced': (lambda host: App.announce_paste(host, 'replaced', 'MESSAGE'), False),
    'only pasted': (lambda host: App.announce_paste(host, 'plain', 'MESSAGE'), True),
    'older server': (lambda host: App.announce_server_notice(host, 'TITLE', 'MESSAGE'), True),
    'model loading': (App.announce_engine_loading, True),
}
DURING = {
    'recording': ('recording',),
    'recognition': ('recording', 'transcribing'),
    'a failed piece of a session': ('recording', 'error'),
}
STATUS_TEXTS = {'recording': 'REC', 'transcribing': '轉寫中', 'error': '錯誤'}


class Case(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patcher = mock.patch.object(main, 'tr', lambda text: 'MESSAGE')
        patcher.start()
        self.addCleanup(patcher.stop)

    def badge(self, style='bar', position='top', typing_ms=0):
        badge = RecIndicator(style_source=lambda: STYLES[style], playful_source=lambda: False,
                             clock=lambda: self.now, transcript_typing_source=lambda: typing_ms,
                             position_source=lambda: position)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        return badge

    @staticmethod
    def host(badge):
        return types.SimpleNamespace(rec_indicator=badge, tray_icon=mock.Mock(), notify=mock.Mock())

    def every(self, check):
        """check(its call, whether it waits, a new label) for each style and caller."""
        for style in STYLES:
            for name, (call, waits) in CALLERS.items():
                with self.subTest(style=style, caller=name):
                    badge = self.badge(style)
                    check(lambda: call(self.host(badge)), waits, badge)
                    badge.hide()

    def after_the_timers(self, badge):
        """Whatever the message started has had its time."""
        wait_out_timers(self, 80, 'the message')

    def shown_later(self, badge):
        assert_within(self, lambda: badge.isVisible() and badge.text() == 'MESSAGE', 'the message')


def state(badge):
    """All that a message could leave behind, the pixels too."""
    badge.pulse.setCurrentTime(0)
    return {
        'status': badge._status, 'text': badge.text(), 'icon': badge.icon_name(),
        'visible': badge.isVisible(), 'wave': badge.waveform_visible(), 'levels': badge.levels(),
        'shown': badge.shown_levels(), 'bands': badge.bands(), 'progress': badge.progress(),
        'preview': badge.preview(), 'held': badge.held_previews(), 'session': badge.session_text(),
        'recognising': badge.recognising(), 'box': badge.transcript_box().text(),
        'box visible': badge.transcript_box().isVisible(), 'geometry': badge.geometry(),
        'hiding': badge._hide_timer.isActive(), 'opacity': badge.hover_opacity(),
        'pulse': badge.pulse.state(), 'morph': badge.morph.state(), 'ticking': badge._level_timer.isActive(),
        'accent': badge._accent, 'name': badge.accessibleName(), 'picture': badge.grab().toImage(),
    }


class AMessageDuringATake(Case):
    def begin(self, badge, statuses):
        for status in statuses:
            badge.updateStatus(status)
            badge.morph.stop()
            if status == 'recording':
                for level in (0.1, 0.6, 0.3):
                    badge.push_level(level)

    def test_changes_nothing_on_the_label(self):
        for when, statuses in DURING.items():
            def check(message, waits, badge):
                with self.subTest(when=when):
                    self.begin(badge, statuses)
                    before = state(badge)
                    message()
                    after = state(badge)
                    self.assertEqual([key for key in before if before[key] != after[key]], [])
                    self.assertEqual((badge.text(), badge.isVisible()), (STATUS_TEXTS[statuses[-1]], True))
            self.every(check)

    def test_the_label_is_still_there_when_the_messages_time_is_over(self):
        for style in ('bar', 'round'):
            badge = self.badge(style)
            badge.updateStatus('recording')
            badge.show_notice('MESSAGE', theme.ORANGE, hide_ms=50)
            self.after_the_timers(badge)
            self.assertTrue(badge.isVisible(), style)
            self.assertTrue(badge.waveform_visible(), style)
            badge.push_level(0.5)
            self.assertEqual(badge.levels()[-1], 0.5, style)

    def test_between_two_pieces_of_a_session(self):
        def check(message, waits, badge):
            self.begin(badge, ['recording'])
            badge.set_recognising(True)
            badge.set_session_text('第一段。')
            badge.set_recognising(False)
            badge.set_preview(streaming_partials.current_take(), '第二', '段')
            self.assertTrue(badge.transcript_box().isVisible(), 'control')
            before = state(badge)
            message()
            after = state(badge)
            self.assertEqual([key for key in before if before[key] != after[key]], [])
        self.every(check)

    def test_the_progress_of_the_recognition_stays(self):
        def check(message, waits, badge):
            self.begin(badge, ['recording', 'transcribing'])
            badge.set_progress(0.4)
            message()
            self.assertEqual(badge.progress(), 0.4)
        self.every(check)

    def test_an_error_of_the_take_is_shown_at_once(self):      # (guard: it was so before)
        for style in STYLES:
            badge = self.badge(style)
            badge.updateStatus('recording')
            badge.show_notice('MESSAGE', theme.ORANGE)
            badge.set_error_reason('沒有聲音')
            badge.updateStatus('error')
            self.assertEqual((badge.text(), badge._hide_timer.isActive()), ('沒有聲音', True), style)

    def test_a_session_goes_on_after_a_failed_piece_and_a_message(self):
        badge = self.badge()
        self.begin(badge, ['recording', 'error'])
        badge.show_notice('MESSAGE', theme.ORANGE)
        self.assertEqual(badge.text(), '錯誤')
        badge.updateStatus('recording')
        self.assertTrue(badge.waveform_visible())
        self.assertFalse(badge._hide_timer.isActive())


class Watch(QObject):
    """What happens to a window from now on, in `log`: (its name, 'show', 'hide', 'move' or 'resize'), and
    ('box', 'paint', the text it shows)."""

    KINDS = {QEvent.Show: 'show', QEvent.Hide: 'hide', QEvent.Move: 'move', QEvent.Resize: 'resize'}

    def __init__(self, badge):
        super().__init__(badge)
        app.processEvents()
        self.box, self.names, self.log = badge.transcript_box(), {}, []
        for name, window in (('label', badge), ('box', self.box)):
            self.names[window] = name
            window.installEventFilter(self)

    def eventFilter(self, window, event):       # noqa: N802
        name = self.names.get(window)
        if name and event.type() in self.KINDS:
            self.log.append((name, self.KINDS[event.type()]))
        elif name == 'box' and event.type() == QEvent.Paint:
            self.log.append((name, 'paint', self.box.shown_text()))
        return False

    def changes(self):
        return [entry for entry in self.log if entry[1] != 'paint']


class TheBoxWithTheLiveText(Case):
    """The transcript box stays too: the finished sentences, the held preview and the running one."""

    def one_take(badge):
        badge.updateStatus('recording')
        badge.set_preview(streaming_partials.current_take(), '今天', '天氣')

    def session(badge):
        badge.updateStatus('recording')
        badge.set_session_text('第一句。')

    def session_with_previews(badge):
        TheBoxWithTheLiveText.session(badge)
        badge.set_preview(streaming_partials.current_take(), '第二句', '')
        badge.set_recognising(True)
        badge.set_preview(streaming_partials.current_take(), '', '')        # cut: held until its text is in
        badge.set_preview(streaming_partials.current_take(), '第三', '句')

    def recognition(badge):
        TheBoxWithTheLiveText.one_take(badge)
        badge.updateStatus('transcribing')
        badge.morph.stop()

    def recognition_of_a_session(badge):
        TheBoxWithTheLiveText.session_with_previews(badge)
        badge.updateStatus('transcribing')
        badge.morph.stop()

    MOMENTS = {'the preview of one take': (one_take, '今天天氣'),
               'the pause between two sentences': (session, '第一句。'),
               'a held preview and a running one': (session_with_previews, '第一句。第二句第三句'),
               'the recognition of one take': (recognition, '今天天氣'),
               'the recognition of a session': (recognition_of_a_session, '第一句。第二句第三句')}

    def each(self, check):
        """check(a label with its box, the text in it, whether the message waits) for each moment, both
        kinds of label, and the box below and above it."""
        for moment, (begin, text) in self.MOMENTS.items():
            for style in ('bar', 'ring'):
                for position in ('top', 'bottom'):
                    for waits in (True, False):
                        with self.subTest(moment=moment, style=style, position=position, waits=waits):
                            badge = self.badge(style, position)
                            begin(badge)
                            box = badge.transcript_box()
                            self.assertEqual((box.isVisible(), box.shown_text()), (True, text), 'control')
                            self.assertEqual(box.geometry().center().y() < badge.geometry().center().y(),
                                             position == 'bottom', 'control: above or below')
                            check(badge, text, waits)
                            badge.hide()
                            box.hide()

    def message(self, badge, waits):
        badge.show_notice('MESSAGE', theme.ORANGE, hide_ms=50, waits=waits)

    def test_the_label_beside_it_stays(self):
        def check(badge, text, waits):
            before = state(badge)
            self.message(badge, waits)
            after = state(badge)
            self.assertEqual([key for key in before if before[key] != after[key]], [])
        self.each(check)

    def test_it_is_not_hidden_or_moved_for_a_moment(self):
        def check(badge, text, waits):
            box = badge.transcript_box()
            watch, place = Watch(badge), box.geometry()
            self.message(badge, waits)
            self.after_the_timers(badge)        # and at the end of the message
            self.assertEqual(watch.changes(), [])
            self.assertEqual((box.isVisible(), box.geometry()), (True, place))
        self.each(check)

    def test_its_text_stays(self):
        def content(badge):
            box = badge.transcript_box()
            return (box.shown_text(), box.lines(), box.settled_mask(), badge.session_text(),
                    badge.held_previews(), badge.preview(), badge.recognising(), box.spinner_timer_active())

        def check(badge, text, waits):
            before, watch = content(badge), Watch(badge)
            self.message(badge, waits)
            self.assertEqual(content(badge), before)
            self.after_the_timers(badge)
            self.assertEqual(content(badge), before)
            self.assertEqual({entry[2] for entry in watch.log if entry[1] == 'paint'} - {text}, set())
        self.each(check)

    def test_new_text_goes_on_appearing(self):
        for when in ('at once', 'after the message'):
            for style in ('bar', 'ring'):
                for position in ('top', 'bottom'):
                    with self.subTest(when=when, style=style, position=position):
                        badge = self.badge(style, position)
                        TheBoxWithTheLiveText.session_with_previews(badge)
                        box, watch = badge.transcript_box(), Watch(badge)
                        self.message(badge, True)
                        if when != 'at once':
                            self.after_the_timers(badge)
                        badge.set_preview(streaming_partials.current_take(), '第三句', '說完')
                        self.assertEqual(box.shown_text(), '第一句。第二句第三句說完')
                        badge.set_session_text('第一句。第二句！')
                        self.assertEqual(box.shown_text(), '第一句。第二句！第三句說完')
                        self.assertEqual((box.isVisible(), badge.isVisible(), badge.text()), (True, True, 'REC'))
                        self.assertNotIn(('box', 'hide'), watch.log)
                        badge.hide()
                        badge.end_session_text()

    def test_it_ends_as_always_and_the_message_comes_after_it(self):
        final = '第一句。第二句。第三句說完了。'
        for kind in ('one take', 'session'):
            for style in ('bar', 'ring'):
                for position in ('top', 'bottom'):
                    ends = {}
                    for message in (False, True):
                        badge = self.badge(style, position, typing_ms=5)
                        box = badge.transcript_box()
                        (TheBoxWithTheLiveText.one_take if kind == 'one take'
                         else TheBoxWithTheLiveText.session_with_previews)(badge)
                        assert_within(self, lambda: not box.typing_pending(), 'the text before')
                        watch = Watch(badge)
                        if message:
                            self.message(badge, True)
                        badge.updateStatus('transcribing')
                        badge.morph.stop()
                        if kind == 'session':
                            badge.set_session_text(final)
                            badge.set_recognising(False)
                        badge.updateStatus('idle')
                        if kind == 'session':
                            badge.end_session_text()
                        else:
                            badge.take_result(final)
                        assert_within(self, lambda: not box.isVisible(), 'the end of the box')
                        texts = [entry[2] for entry in watch.log if entry[1] == 'paint' and entry[2]]
                        ends[message] = (texts[-1] if texts else None,watch.log.count(('box', 'hide')))
                        if message:
                            self.shown_later(badge)
                            shown = len(watch.log) - 1 - watch.log[::-1].index(('label', 'show'))
                            self.assertLess(watch.log.index(('box', 'hide')), shown, (kind, style, position))
                            self.assertFalse(box.isVisible())
                        badge.hide()
                    self.assertEqual(ends, {False: (final, 1), True: (final, 1)}, (kind, style, position))


class AfterTheTake(Case):
    def test_what_still_matters_is_shown_then_and_what_does_not_is_gone(self):
        def check(message, waits, badge):
            badge.updateStatus('recording')
            message()
            badge.updateStatus('transcribing')
            self.now += 5
            badge.updateStatus('idle')
            if waits:
                self.shown_later(badge)
                self.assertTrue(badge._hide_timer.isActive())
                self.assertFalse(badge.waveform_visible())
            else:
                self.after_the_timers(badge)
                self.assertFalse(badge.isVisible())
        self.every(check)

    def test_of_two_only_the_newest(self):
        for style in STYLES:
            badge = self.badge(style)
            badge.updateStatus('recording')
            badge.show_notice('FIRST', theme.ORANGE)
            badge.show_notice('MESSAGE', theme.ORANGE)
            badge.updateStatus('idle')
            self.shown_later(badge)
            badge.hide()
            self.after_the_timers(badge)
            self.assertFalse(badge.isVisible(), 'the first one is not shown after it')

    def test_replaced_does_not_push_a_waiting_one_out(self):
        badge = self.badge()
        badge.updateStatus('recording')
        badge.show_notice('MESSAGE', theme.ORANGE)
        App.announce_paste(self.host(badge), 'replaced', 'REPLACED')
        badge.updateStatus('idle')
        self.shown_later(badge)

    def test_not_when_it_is_too_old(self):
        for age, shown in ((rec_indicator.NOTICE_WAITS_S - 1, True), (rec_indicator.NOTICE_WAITS_S + 1, False)):
            badge = self.badge()
            badge.updateStatus('recording')
            badge.show_notice('MESSAGE', theme.ORANGE)
            self.now += age
            badge.updateStatus('idle')
            self.after_the_timers(badge)
            self.assertEqual(badge.isVisible(), shown, age)

    def test_after_the_error_of_the_take(self):
        with mock.patch.object(rec_indicator, 'ERROR_HIDE_MS', 60):
            badge = self.badge()
            badge.updateStatus('recording')
            badge.show_notice('MESSAGE', theme.ORANGE)
            badge.updateStatus('error')
            self.assertEqual(badge.text(), '錯誤')
            self.shown_later(badge)

    def test_the_next_take_goes_first(self):
        for style in STYLES:
            badge = self.badge(style)
            badge.updateStatus('recording')
            badge.show_notice('MESSAGE', theme.ORANGE)
            badge.updateStatus('idle')
            badge.updateStatus('recording')
            self.after_the_timers(badge)
            self.assertEqual((badge.text(), badge.waveform_visible()), ('REC', True), style)
            badge.updateStatus('idle')
            self.shown_later(badge)

    def test_a_second_take_does_not_make_it_younger(self):
        badge = self.badge()
        badge.updateStatus('recording')
        badge.show_notice('MESSAGE', theme.ORANGE)
        for _take in range(2):
            self.now += 0.6 * rec_indicator.NOTICE_WAITS_S
            badge.updateStatus('idle')
            badge.updateStatus('recording')
            self.after_the_timers(badge)
        badge.updateStatus('idle')
        self.after_the_timers(badge)
        self.assertFalse(badge.isVisible())

    def test_the_final_text_of_the_take_settles_first(self):
        badge = self.badge()
        badge._transcript_typing_source = lambda: 20
        badge.updateStatus('recording')
        badge.set_preview(streaming_partials.current_take(), '', '今天天氣')
        badge.show_notice('MESSAGE', theme.ORANGE)
        badge.updateStatus('transcribing')
        badge.updateStatus('idle')
        self.after_the_timers(badge)
        self.assertFalse(badge.isVisible(), 'the text is still to come')
        badge.take_result('今天天氣很好')
        self.assertTrue(badge.finishing(), 'control: it takes some steps')
        self.after_the_timers(badge)
        if badge.finishing():
            self.assertFalse(badge.isVisible())
        self.shown_later(badge)
        self.assertFalse(badge.transcript_box().isVisible())

    def test_the_text_of_a_session_is_pasted_first(self):
        badge = self.badge()
        badge.updateStatus('recording')
        badge.set_session_text('第一段。')
        badge.show_notice('MESSAGE', theme.ORANGE)
        badge.updateStatus('idle')
        self.after_the_timers(badge)
        self.assertFalse(badge.isVisible())
        self.assertTrue(badge.transcript_box().isVisible())
        badge.end_session_text()
        self.shown_later(badge)

    def test_it_does_not_come_back_with_a_label_that_was_hidden_meanwhile(self):
        badge = self.badge()
        badge.updateStatus('recording')
        badge.show_notice('FIRST', theme.ORANGE)
        badge.updateStatus('error')
        badge.hide()                                    # the end of the error; the first one may come now
        badge.show_notice('MESSAGE', theme.ORANGE)      # but this one is newer
        self.assertEqual(badge.text(), 'MESSAGE')
        badge.hide()
        self.after_the_timers(badge)
        self.assertFalse(badge.isVisible())

    def test_a_message_without_a_take_is_shown_at_once(self):       # (guard)
        def check(message, waits, badge):
            message()
            self.assertEqual((badge.isVisible(), badge.text()), (True, 'MESSAGE'))
        self.every(check)

    def test_also_in_place_of_an_error_that_is_not_of_a_take(self):     # (guard)
        def check(message, waits, badge):
            badge.updateStatus('error')
            message()
            self.assertEqual(badge.text(), 'MESSAGE')
        self.every(check)


class ATakeThatBeginsDuringAMessage(Case):
    def test_takes_the_label_at_once_and_the_message_does_not_come_back(self):      # (guard)
        for style in STYLES:
            badge = self.badge(style)
            badge.show_notice('MESSAGE', theme.ORANGE, hide_ms=50)
            badge.updateStatus('recording')
            self.assertEqual((badge.text(), badge.waveform_visible()), ('REC', True), style)
            self.assertFalse(badge._hide_timer.isActive())
            self.after_the_timers(badge)
            self.assertTrue(badge.isVisible(), 'the end of the message is not the end of the label')
            badge.updateStatus('transcribing')
            badge.updateStatus('idle')
            self.after_the_timers(badge)
            self.assertFalse(badge.isVisible() and badge.text() == 'MESSAGE', style)


class TheTakeBefore(Case):
    """Its last reports, when the next one has begun before the GUI thread came to read them."""

    def record(self, badge, transcribe):
        """A take that is over, with all its reports still in the queue."""
        thread = result_thread.ResultThread()
        self.addCleanup(thread.wait)
        thread.statusSignal.connect(badge.updateStatus)
        thread._record_take = lambda: np.zeros(1600, np.int16)
        thread.audio_seconds = 0.1
        with mock.patch.object(result_thread, 'transcribe', transcribe), \
                mock.patch.object(result_thread.error_log, 'report'), \
                mock.patch.object(result_thread.traceback, 'print_exc'), \
                mock.patch.object(result_thread.transcription_timing, 'report_async'), \
                mock.patch.object(result_thread, 'ConfigManager'):
            thread.start()
            self.assertTrue(thread.wait(20000))
        return thread

    def test_its_late_idle_and_error_come_before_the_next_recording(self):      # (guard)
        for last, transcribe in (('idle', mock.Mock(return_value='文字')),
                                 ('error', mock.Mock(side_effect=RuntimeError('broken')))):
            badge, seen = self.badge(), []
            update = badge.updateStatus
            badge.updateStatus = lambda status: (seen.append(status), update(status))
            first = self.record(badge, transcribe)
            self.assertFalse(main._thread_running(first), 'only then may the next one start')
            self.assertEqual(seen, [], 'control: nothing has been delivered yet')
            go_on = threading.Event()
            second = result_thread.ResultThread()
            second.statusSignal.connect(badge.updateStatus)
            second._record_take = lambda: go_on.wait(20) and None
            with mock.patch.object(result_thread, 'ConfigManager'):
                second.start()
                assert_within(self, lambda: seen.count('recording') == 2, 'the second take')
                self.assertEqual(seen, ['recording', 'transcribing', last, 'recording'])
                self.assertEqual((badge.text(), badge.waveform_visible()), ('REC', True))
                self.assertFalse(badge._hide_timer.isActive())
                go_on.set()
                self.assertTrue(second.wait(20000))
            assert_within(self, lambda: seen[-1] == 'idle', 'its end')


if __name__ == '__main__':
    unittest.main()
