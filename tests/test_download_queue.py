# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#246: one queue of model downloads for the model list and the preview files.
The queue itself, and the controller and list over it (the preview's button in
tests/test_preview_needs.py): order, cancel
of a waiting and of the running one, a failure or a full disk that does not stop the next, the same
file asked twice, quitting.

The release is test_models.FakeModelsRelease on 127.0.0.1; temporary folders only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_download_queue
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import shutil
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import models  # noqa: E402
from whispernib.download_queue import DownloadQueue  # noqa: E402
from whispernib.ui import model_list  # noqa: E402
from test_model_list import ControllerCase, pump  # noqa: E402
from test_models import F16, Q8  # noqa: E402


class Queue(unittest.TestCase):
    def setUp(self):
        self.queue, self.started = DownloadQueue(), []

    def add(self, key, owner='a'):
        return self.queue.add(owner, key, lambda: self.started.append((owner, key)))

    def test_one_runs_and_the_others_follow_in_the_order_asked_whoever_asked(self):
        for owner, key in (('a', '1'), ('b', '2'), ('a', '3')):
            self.assertTrue(self.add(key, owner))
        self.assertEqual(self.started, [('a', '1')])
        self.queue.done('a', '1')
        self.queue.done('b', '2')
        self.assertEqual(self.started, [('a', '1'), ('b', '2'), ('a', '3')])

    def test_asked_twice_it_runs_once(self):
        for key in ('1', '2', '1', '2'):
            self.assertTrue(self.add(key))
        self.queue.done('a', '1')
        self.queue.done('a', '2')
        self.assertEqual(self.started, [('a', '1'), ('a', '2')])

    def test_only_the_running_one_can_end_and_only_a_waiting_one_leaves(self):
        self.add('1')
        self.add('2')
        self.queue.done('a', '2')
        self.assertEqual(self.started, [('a', '1')])
        self.assertFalse(self.queue.remove('a', '1'))
        self.assertTrue(self.queue.remove('a', '2'))
        self.queue.done('a', '1')
        self.assertEqual(self.started, [('a', '1')])

    def test_one_that_cannot_start_does_not_block_the_next(self):
        def broken():
            raise OSError('no')
        self.add('1')
        self.queue.add('a', 'broken', broken)
        self.add('2')
        with mock.patch('builtins.print'):
            self.queue.done('a', '1')
        self.assertEqual(self.started, [('a', '1'), ('a', '2')])

    def test_after_quitting_began_nothing_starts(self):
        self.add('1')
        self.add('2')
        self.queue.close()
        self.queue.done('a', '1')
        self.assertFalse(self.add('3'))
        self.assertEqual(self.started, [('a', '1')])


SECOND = b'F' * 3000      # the f16 file the release serves here


class TwoFiles(ControllerCase):
    """A release that serves both files; the first (q8_0) is held until the test lets it go."""

    def setUp(self):
        super().setUp()
        self.slow_model()
        real = self.gh.route
        self.gh.route = lambda h: (self.gh._send(h, SECOND) if h.path == '/blob/2' else real(h))
        first = self.gh.sums.split(b'\n')[0]
        self.gh.sums = first + f'\n{hashlib.sha256(SECOND).hexdigest()}  {F16}\n'.encode()
        self.gh.release['assets'][1]['size'] = len(SECOND)
        self.gh.release['assets'][3]['size'] = len(self.gh.sums)


class Controller(TwoFiles):
    def setUp(self):
        super().setUp()
        self.listed()

    def start_two(self):
        self.assertTrue(self.ctl.download('q8_0'))
        self.assertTrue(self.ctl.download('f16'))
        self.assertEqual((self.ctl.download_key, self.ctl.queued('f16')), ('q8_0', True))

    def finished(self, *names):
        self.assertTrue(pump(lambda: self.files() == sorted(names)
                             and self.ctl.download_key is None))

    def test_the_next_one_starts_when_the_first_is_done(self):
        self.start_two()
        self.let_it_finish()
        self.finished(Q8, F16)
        self.assertEqual([os.path.basename(p) for p in self.installed], [Q8, F16])

    def test_cancelling_the_running_one_starts_the_next(self):
        self.start_two()
        self.ctl.cancel()
        self.let_it_finish()
        self.finished(F16)

    def test_a_failure_keeps_its_error_and_the_next_one_runs(self):
        self.gh.sums = self.gh.sums.replace(self.gh.sums.split()[0], b'0' * 64)
        self.start_two()
        self.let_it_finish()
        self.finished(F16)
        self.assertTrue(self.ctl.error('q8_0'))
        self.assertIsNone(self.ctl.error('f16'))

    def test_no_space_is_seen_when_its_turn_comes(self):
        asked = []
        real = shutil.disk_usage

        def usage(folder):
            asked.append(self.ctl.download_key)
            found = real(folder)
            if self.ctl.download_key == 'f16':
                return found._replace(free=0)
            return found
        defaults = [usage if value is real else value
                    for value in models.download_model.__defaults__]
        self.assertIn(usage, defaults)
        with mock.patch.object(models.download_model, '__defaults__', tuple(defaults)):
            self.start_two()
            self.assertNotIn('f16', asked)          # not looked at when it was queued
            self.let_it_finish()
            self.finished(Q8)
        self.assertIn('磁碟空間', self.ctl.error('f16'))

    def test_quitting_with_one_waiting_starts_nothing_more(self):
        self.start_two()
        self.ctl.shutdown()
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.ctl.download_key is None))
        self.assertFalse(self.ctl.queued('f16'))
        self.assertNotIn(F16, self.files())


class NotInTheList(TwoFiles):
    """A download asked for before the list came, which turns out not to have it (review 10)."""

    def test_its_turn_says_so_and_the_next_one_runs(self):
        missing = models.ADAPTER_ASSETS[0].key
        rows = []
        self.ctl.rowChanged.connect(rows.append)
        for key in ('q8_0', missing, 'f16'):
            self.assertTrue(self.ctl.download(key))
        self.assertTrue(pump(lambda: self.ctl.listing is not None))
        self.assertIsNone(self.ctl.remote(missing), 'the release of this test has no preview file')
        del rows[:]
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.files() == sorted((Q8, F16))
                             and self.ctl.download_key is None))
        # #473: its release was asked for once more, so what is said is why it could not be read
        self.assertEqual(len([note for note in self.notes if '404' in note]), 1, self.notes)
        self.assertIn('404', self.ctl.error(missing))
        self.assertFalse(self.ctl.queued(missing))
        self.assertIn(missing, rows)


class CancelledBeforeTheListCame(TwoFiles):
    def test_it_is_not_downloaded_and_the_next_one_is(self):
        """#378: 「取消」 while the list of the release is still on its way."""
        with mock.patch.object(self.ctl, 'ensure_listing'):         # it is on its way
            self.assertTrue(self.ctl.download('q8_0'))
            self.assertTrue(self.ctl.download('f16'))
            self.assertEqual(self.ctl.download_key, 'q8_0')
            self.ctl.cancel('q8_0')
            self.assertEqual(self.ctl.download_key, 'f16', 'the next one has its turn')
        self.let_it_finish()
        self.ctl.ensure_listing()
        self.assertTrue(pump(lambda: self.files() == [F16] and self.ctl.download_key is None))
        asked = [path for path, _auth in self.gh.seen]
        self.assertIn('/blob/2', asked, 'control: this is where a file is fetched')
        self.assertNotIn('/blob/1', asked)


class List(TwoFiles):
    def setUp(self):
        super().setUp()
        self.panel = model_list.ModelList(path_value=lambda: None)
        self.addCleanup(self.panel.deleteLater)
        self.panel.set_controller(self.ctl)
        self.listed()

    def test_a_queued_row_says_so_has_cancel_and_no_delete(self):
        path = self.put(F16, b'damaged')
        self.panel.button('q8_0').click()
        self.ctl._set_check('f16', models.LocalCheck('mismatch', path))
        self.panel.refresh()
        self.panel.button('f16').click()                    # download it again: it waits
        self.assertEqual(self.panel.row_state('f16'), 'waiting')
        self.assertEqual(self.panel.status_text('f16'), '排隊中')
        self.assertEqual(self.panel.button('f16').icon_name(), 'x')
        self.assertTrue(self.panel.button('f16').isEnabled())
        self.assertTrue(self.panel.delete_button('f16').isHidden())
        self.panel.button('f16').click()
        self.assertEqual(self.panel.row_state('f16'), 'mismatch')
        self.assertEqual(self.ctl.download_key, 'q8_0')     # the running one was not touched
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.installed))

    def test_the_second_list_shares_the_queue(self):
        other = self.controller()
        other.queue = self.ctl.queue
        other.listing = self.ctl.listing
        other.client = self.ctl.client
        self.assertTrue(self.ctl.download('q8_0'))
        self.assertTrue(other.download('f16'))
        self.assertIsNone(other.download_key)
        self.assertTrue(other.queued('f16'))
        self.let_it_finish()
        self.assertTrue(pump(lambda: self.files() == [F16, Q8] and other.download_key is None
                             and self.ctl.download_key is None))


class Wiring(unittest.TestCase):
    def test_main_gives_the_queue_and_closes_it_on_the_way_out(self):
        import inspect
        from whispernib import main
        setup = inspect.getsource(main.WhisperWriterApp.setup_model_download)
        self.assertEqual(setup.count('queue=self.download_queue'), 1)
        self.assertIn('queue.close()', inspect.getsource(main.WhisperWriterApp.begin_cleanup))


if __name__ == '__main__':
    unittest.main()
