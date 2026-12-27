# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#473: what a click in the model list does when things are not as usual: a release that could not be read, a
double click, a file that was put into the folder by hand, 「重新檢查」 without a network.

The GitHub side is test_models.FakeModelsRelease (it serves one release; every other tag is a 404).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_list_clicks
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import threading
import unittest
from unittest import mock

import test_model_list as base  # noqa: E402  (the module: its test classes must not run here again)
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from i18n_support import zh_tw_module  # noqa: E402
from test_models import Q8  # noqa: E402
from wait_support import assert_within  # noqa: E402

from whispernib import models  # noqa: E402
from whispernib.ui import block_glide  # noqa: E402

zh_tw_module(globals())
R6 = 'r6-q8_0'
R6_FILE = models.asset_by_key(R6).file
R6_TAG = next(r.tag for r in models.ROUNDS if r.key == 'r6')


def double_click(widget):
    """What the system sends for a double click: a click, then the second press as an event of its own."""
    centre = QPointF(widget.rect().center())
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                 QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseButtonRelease):
        held = Qt.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.LeftButton
        base.APP.sendEvent(widget, QMouseEvent(kind, centre, widget.mapToGlobal(centre), Qt.LeftButton, held,
                                               Qt.NoModifier))


class AReleaseThatCouldNotBeRead(base.ListCase):
    """The first listing has r3.2 only. The row of another round keeps its button, which does something."""

    def requests(self):
        return [path for path, _a in self.gh.seen if path.endswith(f'tags/{R6_TAG}')]

    def publish_r6(self):
        self.gh.release['tag_name'] = R6_TAG
        self.gh.release['assets'][0]['name'] = R6_FILE
        self.gh.sums = f'{hashlib.sha256(self.gh.model).hexdigest()}  {R6_FILE}\n'.encode()
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)

    def test_the_click_asks_once_more_and_the_row_says_why_it_failed(self):
        self.show_list()
        self.assertEqual(len(self.requests()), 1)
        self.list.button(R6).click()
        self.assertEqual(self.state(R6), 'downloading')
        assert_within(self, lambda: self.state(R6) == 'failed', 'the row to say that it failed')
        self.assertEqual(len(self.requests()), 2, 'once for the click, no loop')
        self.assertIn('404', self.list.status_label(R6).toolTip())
        self.assertIn('404', self.notes[-1])
        self.assertIsNone(self.ctl.list_error, 'the listing of the others is as good as before')
        self.assertIsNotNone(self.ctl.remote('q8_0'))
        self.assertIsNone(self.ctl.download_key)

    def test_the_preview_files_row_too(self):
        self.show_list()
        self.list.button('r6-preview').click()
        assert_within(self, lambda: self.state('r6-preview') == 'failed', 'the row to say that it failed')

    def test_a_release_that_can_be_read_by_now_is_downloaded(self):
        self.show_list()
        self.publish_r6()
        self.list.button(R6).click()
        assert_within(self, lambda: self.installed, 'the download')
        self.assertEqual(self.files(), [R6_FILE])
        self.assertIsNotNone(self.ctl.remote('q8_0'), 'what was listed before stays')
        self.assertIsNotNone(self.ctl.remote(R6))

    def test_a_release_that_lacks_the_file_says_so(self):
        self.show_list()
        self.publish_r6()
        self.ctl.download('r6-f16')
        assert_within(self, lambda: self.ctl.error('r6-f16'), 'the reason')
        self.assertIn('沒有', self.ctl.error('r6-f16'))
        self.assertEqual(self.files(), [])

    def test_cancel_while_the_release_is_asked_for(self):
        self.show_list()
        answers = []
        self.ctl._releaseFinished.connect(lambda key, *_rest: answers.append(key))
        self.list.button(R6).click()
        self.ctl.cancel()
        self.assertEqual(self.state(R6), 'absent')
        assert_within(self, lambda: answers == [R6], 'the answer that was on its way')
        self.assertEqual(self.state(R6), 'absent', 'an answer that nobody waits for is no failure')

    def test_cancelled_and_asked_for_again_two_answers_start_one_download(self):
        self.show_list()
        self.publish_r6()
        gate, answers, started = threading.Event(), [], []
        self.addCleanup(gate.set)
        self.ctl._releaseFinished.connect(lambda key, *_rest: answers.append(key))
        fetch, fetch_file = models.fetch_release_of, models.download_model

        def held(*args):
            gate.wait(20)
            return fetch(*args)

        def counted(*args, **kw):
            started.append(args[2].key)
            return fetch_file(*args, **kw)
        with mock.patch.object(models, 'fetch_release_of', held), \
                mock.patch.object(models, 'download_model', counted):
            self.list.button(R6).click()
            self.ctl.cancel()
            self.list.button(R6).click()
            self.assertEqual((self.state(R6), answers), ('downloading', []))
            gate.set()
            assert_within(self, lambda: answers == [R6, R6] and self.installed, 'both answers and the file')
        self.assertEqual(started, [R6])
        self.assertEqual(self.files(), [R6_FILE])
        self.assertIsNone(self.ctl.download_key)
        self.assertEqual([r.key for r in self.ctl.listing.models].count(R6), 1)

    def two_questions(self, first_answer, second_answer):
        """Cancel while the release is asked for, and ask again (#477): both questions are under way. Each
        function is called in place of the one question's fetch_release_of; then the two answers come in turn."""
        self.show_list()
        self.publish_r6()
        gates, answers, asked = [threading.Event(), threading.Event()], [], []
        for gate in gates:
            self.addCleanup(gate.set)
        self.ctl._releaseFinished.connect(lambda key, *_rest: answers.append(key))
        fetch = models.fetch_release_of

        def held(*args):
            number = len(asked)
            asked.append(number)
            gates[number].wait(20)
            return (first_answer, second_answer)[number](fetch, *args)
        patch = mock.patch.object(models, 'fetch_release_of', held)
        patch.start()
        self.addCleanup(patch.stop)
        self.list.button(R6).click()
        assert_within(self, lambda: asked == [0], 'the first question')
        self.ctl.cancel()
        self.list.button(R6).click()
        assert_within(self, lambda: asked == [0, 1], 'the second question')
        gates[0].set()
        assert_within(self, lambda: answers == [R6], 'the first answer')
        return gates[1], answers

    def test_the_error_of_a_cancelled_question_does_not_end_the_next_download(self):
        def fails(_fetch, *_args):
            raise OSError('the first question failed')
        gate, _answers = self.two_questions(fails, lambda fetch, *args: fetch(*args))
        self.assertEqual(self.state(R6), 'downloading')
        self.assertIsNone(self.ctl.error(R6))
        gate.set()
        assert_within(self, lambda: self.installed, 'the download of the second click')
        self.assertEqual(self.files(), [R6_FILE])

    def test_the_release_of_a_cancelled_question_serves_when_the_next_one_fails(self):
        def fails(_fetch, *_args):
            raise OSError('the second question failed')
        gate, answers = self.two_questions(lambda fetch, *args: fetch(*args), fails)
        gate.set()
        assert_within(self, lambda: answers == [R6, R6] and self.installed, 'the file')
        self.assertIsNone(self.ctl.error(R6))

    def test_the_next_one_in_the_queue_starts_all_the_same(self):
        self.show_list()
        self.list.button(R6).click()
        self.list.button('q8_0').click()
        assert_within(self, lambda: self.installed, 'the second download')
        self.assertEqual(self.files(), [Q8])


class AHandThatIsStillClicking(base.ListCase):
    """The button of a row stands still and changes what it does."""

    def show_list(self):
        super().show_list()
        self.list.table.open_group(self.list.fold_row, animate=False)       # r3.2 is one of the older ones
        assert_within(self, self.list.button('f16').isVisible, 'the row')

    def test_a_double_click_starts_the_download_and_leaves_it_alone(self):
        self.slow_model()
        self.show_list()
        double_click(self.list.button('q8_0'))
        self.assertEqual(self.state('q8_0'), 'downloading')
        self.assertFalse(self.ctl.cancel_event.is_set())

    def test_a_double_click_does_not_leave_the_queue_again(self):
        self.slow_model()
        self.show_list()
        self.list.button('q8_0').click()
        double_click(self.list.button('f16'))
        self.assertEqual(self.state('f16'), 'waiting')
        self.ctl.cancel('f16')

    def test_a_press_on_cancel_does_not_become_use_when_the_download_ends(self):
        other = self.put('ggml-mine.bin', b'm', folder=os.path.join(self.root, 'mine'))
        self.setting.set_value(other)
        self.slow_model()
        self.show_list()
        asked = []
        self.list.useRequested.connect(asked.append)
        button = self.list.button('q8_0')
        button.click()
        assert_within(self, lambda: not button.findChildren(block_glide.ClickGuard), 'the guard to end')
        QTest.mousePress(button, Qt.LeftButton)
        self.let_it_finish()
        assert_within(self, lambda: self.state('q8_0') == 'downloaded', 'the end of the download')
        QTest.mouseRelease(button, Qt.LeftButton)
        self.assertEqual(asked, [])
        self.assertFalse(button.isDown())

    def test_a_moment_later_the_button_works(self):
        self.slow_model()
        self.show_list()
        button = self.list.button('q8_0')
        QTest.mouseClick(button, Qt.LeftButton)
        assert_within(self, lambda: not button.findChildren(block_glide.ClickGuard), 'the guard to end')
        QTest.mouseClick(button, Qt.LeftButton)
        self.assertTrue(self.ctl.cancel_event.is_set())


class CheckAgainWithoutANetwork(base.ListCase):
    def test_the_rows_do_not_stay_on_checking(self):
        other = self.put('ggml-mine.bin', b'm', folder=os.path.join(self.root, 'mine'))
        self.setting.set_value(other)
        self.put(Q8, self.gh.model)
        self.gh.tag_status = 500
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window.show_model_settings()
        assert_within(self, lambda: self.ctl.list_error and self.state('q8_0') == 'downloaded', 'the first look')
        self.list.recheck()
        assert_within(self, lambda: not self.ctl.checking(), 'the check to end')
        self.assertEqual(self.state('q8_0'), 'downloaded')
        self.assertTrue(self.list.button('q8_0').isEnabled())


class AFileThatWasPutThereByHand(base.ListCase):
    def a_failed_download(self, key):
        self.show_list()
        with mock.patch.object(models, 'download_model', side_effect=OSError('no way through')):
            self.list.button(key).click()
            assert_within(self, lambda: self.state(key) == 'failed', 'the failure')

    def test_the_failure_goes_when_the_file_is_there(self):
        self.a_failed_download('q8_0')
        self.put(Q8, self.gh.model)
        self.list.recheck()
        assert_within(self, lambda: self.state('q8_0') in ('downloaded', 'in_use'), 'the file to be seen')

    def test_the_failure_stays_as_long_as_nothing_changed(self):
        self.put(Q8, b'not the release')
        self.show_list()
        assert_within(self, lambda: self.state('q8_0') == 'mismatch', 'the first verdict')
        self.a_failed_download('q8_0')
        self.list.recheck()
        assert_within(self, lambda: not self.ctl.checking(), 'the check to end')
        self.assertEqual(self.state('q8_0'), 'failed')


if __name__ == '__main__':
    unittest.main()
