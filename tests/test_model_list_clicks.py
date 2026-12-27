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
import unittest

import test_model_list as base  # noqa: E402  (the module: its test classes must not run here again)
from i18n_support import zh_tw_module  # noqa: E402
from test_models import Q8  # noqa: E402
from wait_support import assert_within  # noqa: E402

from whispernib import models  # noqa: E402

zh_tw_module(globals())
R6 = 'r6-q8_0'
R6_FILE = models.asset_by_key(R6).file
R6_TAG = next(r.tag for r in models.ROUNDS if r.key == 'r6')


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

    def test_the_next_one_in_the_queue_starts_all_the_same(self):
        self.show_list()
        self.list.button(R6).click()
        self.list.button('q8_0').click()
        assert_within(self, lambda: self.installed, 'the second download')
        self.assertEqual(self.files(), [Q8])


if __name__ == '__main__':
    unittest.main()
