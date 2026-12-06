# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 #34: a 「預覽」 button after the status window position's button group. Pressing it shows the
floating label in its recording look at the position selected NOW (applied or not) for 3 s and
then hides it. Changing the selection never shows it, and the stored value is never touched.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_status_preview
"""
import os
import sys
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import config_models  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from ui import rec_indicator, setting_actions  # noqa: E402
from ui.rec_indicator import RecIndicator  # noqa: E402

PATH = 'misc.status_position'
LINUX = ENVIRONMENTS['linux (all tools)']


def wait_until(condition, seconds=2.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        APP.processEvents()
        time.sleep(0.005)
    return condition()


class Preview(unittest.TestCase):
    def setUp(self):
        setting_actions._status_preview = None
        self.addCleanup(self.dispose_preview)
        self.window = env_window(self, LINUX, **{PATH: 'top'})
        self.setting = self.window.settings[PATH]
        self.button = self.setting.field.action_buttons[0]

    @staticmethod
    def dispose_preview():
        preview = setting_actions._status_preview
        if preview is not None:
            preview.hide()
            preview.indicator.deleteLater()
        setting_actions._status_preview = None

    def preview(self):
        return setting_actions._status_preview

    # the button ----------------------------------------------------------------------------
    def test_the_model_declares_the_action_and_the_window_never_names_the_setting(self):
        meta = config_models.Misc.model_fields['status_position'].json_schema_extra
        self.assertEqual(meta['action'], 'preview_status_position')
        with open(os.path.join(REPO, 'src', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            self.assertNotIn('status_position', f.read())

    def test_one_preview_button_follows_the_button_group(self):
        self.assertEqual(self.setting.kind, 'button_group')
        self.assertEqual(len(self.setting.field.action_buttons), 1)
        self.assertEqual(self.button.text(), '預覽')                 # not 「試聽」
        self.assertFalse(self.button.icon().isNull())                # Phosphor `eye`
        body = self.setting.field.body.layout()
        order = [body.itemAt(i).widget() for i in range(body.count()) if body.itemAt(i).widget()]
        self.assertEqual(order[:2], [self.setting.widget, self.button])

    def test_the_sound_preview_keeps_its_own_word(self):
        sound = self.window.settings['misc.noise_on_completion'].field.action_buttons[0]
        self.assertEqual(sound.text(), '試聽')
        self.assertEqual(setting_actions.translate('setting_actions', 'Preview'), '試聽')

    def test_it_is_greyed_with_the_setting_while_the_status_window_is_off(self):
        w = env_window(self, LINUX, **{'misc.status_indicator': False})
        field = w.settings[PATH].field
        self.assertFalse(field.action_buttons[0].isEnabled())

    def test_the_group_and_the_button_still_fit_one_row_at_the_minimum_width(self):
        # ui-design.md: four labels are a button group only while they fit ONE row; the new
        # button takes room from that row, so measure the real layout in both languages
        from i18n_support import use_language
        from test_settings_conformance import minimum_control_width, themed
        themed(self)
        self.addCleanup(use_language, 'zh_TW')      # this module runs under zh_TW (zh_tw_module)
        for language in ('en', 'zh_TW'):
            use_language(language)
            w = env_window(self, LINUX)
            minimum_control_width(self, w)
            w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
            APP.processEvents()
            setting = w.settings[PATH]
            group, button = setting.widget, setting.field.action_buttons[0]
            body = setting.field.body
            self.assertGreaterEqual(group.width(), group.sizeHint().width(), language)
            self.assertLess(group.geometry().right(), button.geometry().left(), language)
            self.assertLessEqual(button.geometry().right(), body.width(), language)
            self.assertGreaterEqual(button.width(), button.sizeHint().width(), language)

    # nothing happens without a click -------------------------------------------------------
    def test_changing_the_selection_alone_shows_nothing(self):
        for position in ('bottom', 'left', 'right', 'top'):
            self.setting.widget.set_value(position)
            APP.processEvents()
        self.assertIsNone(self.preview(), 'no label was even made')

    # the click -----------------------------------------------------------------------------
    def test_the_click_shows_the_recording_label_at_the_selected_unapplied_position(self):
        self.setting.widget.set_value('left')           # saved is 'top', this is not applied
        self.button.click()
        indicator = self.preview().indicator
        self.assertTrue(indicator.isVisible())
        self.assertEqual(indicator.icon_name(), 'record')
        self.assertEqual(indicator.text(), 'REC')
        self.assertEqual(indicator.position(), 'left')
        screen = APP.primaryScreen().availableGeometry()
        self.assertEqual(indicator.geometry().left(), screen.left() + round(
            rec_indicator.BADGE_MARGIN_EM * rec_indicator.QFontInfo(APP.font()).pixelSize()))

    def test_the_stored_value_is_not_touched(self):
        from utils import ConfigManager
        self.setting.widget.set_value('bottom')
        self.button.click()
        self.assertEqual(ConfigManager.get_config_value('misc', 'status_position'), 'top')
        self.assertEqual(self.setting.value(), 'bottom')      # the selection stays as it was

    def test_it_hides_by_itself_and_the_duration_is_three_seconds(self):
        self.assertEqual(setting_actions.STATUS_PREVIEW_MS, 3000)
        self.button.click()
        preview = self.preview()
        self.assertEqual(preview.duration_ms, 3000)
        self.assertTrue(preview.timer.isActive())
        self.assertEqual(preview.timer.interval(), 3000)
        self.assertGreater(preview.timer.remainingTime(), 2500)
        preview.duration_ms = 40            # the real wait is not worth 3 s of a test run
        self.button.click()
        self.assertTrue(preview.indicator.isVisible())
        self.assertTrue(wait_until(lambda: not preview.indicator.isVisible()))

    def test_a_second_click_restarts_the_time_and_moves_the_one_label(self):
        self.setting.widget.set_value('top')
        self.button.click()
        preview = self.preview()
        indicator = preview.indicator
        first = indicator.geometry()
        preview.timer.start(300)                       # most of the time is gone
        self.setting.widget.set_value('bottom')
        self.button.click()
        self.assertIs(self.preview(), preview)
        self.assertIs(preview.indicator, indicator)    # no second indicator
        self.assertGreater(preview.timer.remainingTime(), 2500)       # restarted, not resumed
        self.assertNotEqual(indicator.geometry().y(), first.y())      # at the new position
        self.assertEqual([w for w in APP.topLevelWidgets() if isinstance(w, RecIndicator)
                          and w.isVisible()], [indicator])

    def test_it_never_reads_the_saved_position(self):
        with mock.patch.object(RecIndicator, '_configured_position', side_effect=AssertionError):
            self.setting.widget.set_value('right')
            self.button.click()
            self.assertEqual(self.preview().indicator.position(), 'right')

    def test_the_preview_label_is_inert_like_the_real_one(self):
        from PySide6.QtCore import Qt
        self.button.click()
        indicator = self.preview().indicator
        self.assertTrue(indicator.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(indicator.windowFlags() & Qt.WindowDoesNotAcceptFocus)


if __name__ == '__main__':
    unittest.main()
