# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#82: from 20 to 30 December (the user's local date, both days included) the REC indicator's
blinking `record` icon is a snowflake or a Santa hat, 50 % each, drawn once when a take starts.
Blinking, colours and the rest are the normal REC label's. `--simulate-date` previews it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_seasonal_icon
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import icons, seasonal, simulate  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

DAY = datetime.date


class Window(unittest.TestCase):
    def test_the_boundaries_are_20_and_30_december_inclusive(self):
        cases = ((DAY(2026, 12, 19), False), (DAY(2026, 12, 20), True), (DAY(2026, 12, 25), True),
                 (DAY(2026, 12, 30), True), (DAY(2026, 12, 31), False))
        for day, expected in cases:
            self.assertEqual(seasonal.in_window(day), expected, day)

    def test_the_window_comes_every_year_and_only_in_december(self):
        self.assertTrue(seasonal.in_window(DAY(2027, 12, 24)))
        self.assertTrue(seasonal.in_window(DAY(2028, 12, 20)))      # a leap year
        for day in (DAY(2026, 1, 20), DAY(2026, 11, 30), DAY(2026, 6, 24)):
            self.assertFalse(seasonal.in_window(day), day)

    def test_a_datetime_counts_by_its_own_calendar_day(self):
        self.assertTrue(seasonal.in_window(datetime.datetime(2026, 12, 30, 23, 59)))
        self.assertFalse(seasonal.in_window(datetime.datetime(2026, 12, 31, 0, 0)))


class Choice(unittest.TestCase):
    def test_outside_the_window_it_is_always_the_normal_icon_and_the_dice_are_not_rolled(self):
        dice = mock.Mock(return_value=0.0)
        self.assertEqual(seasonal.take_icon(DAY(2026, 12, 19), dice), 'record')
        self.assertEqual(seasonal.take_icon(DAY(2026, 12, 31), dice), 'record')
        dice.assert_not_called()

    def test_inside_the_window_it_is_half_snowflake_and_half_santa_hat(self):
        today = DAY(2026, 12, 24)
        self.assertEqual(seasonal.take_icon(today, lambda: 0.0), 'snowflake')
        self.assertEqual(seasonal.take_icon(today, lambda: 0.4999), 'snowflake')
        self.assertEqual(seasonal.take_icon(today, lambda: 0.5), 'santa-hat')
        self.assertEqual(seasonal.take_icon(today, lambda: 0.9999), 'santa-hat')

    def test_the_real_dice_give_both_icons_and_nothing_else(self):
        seen = {seasonal.take_icon(DAY(2026, 12, 24)) for _ in range(200)}
        self.assertEqual(seen, {'snowflake', 'santa-hat'})


class Indicator(unittest.TestCase):
    def badge(self, today, dice):
        badge = RecIndicator(today_source=lambda: today, random_source=dice)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        return badge

    def test_a_take_inside_the_window_shows_the_drawn_icon(self):
        for roll, name in ((0.1, 'snowflake'), (0.9, 'santa-hat')):
            badge = self.badge(DAY(2026, 12, 24), lambda roll=roll: roll)
            badge.updateStatus('recording')
            self.assertEqual(badge.icon_name(), name)
            self.assertEqual(badge.text(), 'REC')

    def test_outside_the_window_it_is_the_normal_record_icon(self):
        dice = mock.Mock(return_value=0.1)
        badge = self.badge(DAY(2026, 12, 31), dice)
        badge.updateStatus('recording')
        self.assertEqual(badge.icon_name(), 'record')
        dice.assert_not_called()

    def test_the_icon_is_drawn_once_per_take_and_stays_while_the_label_repaints(self):
        rolls = iter([0.1, 0.9, 0.1])
        badge = self.badge(DAY(2026, 12, 24), lambda: next(rolls))
        badge.updateStatus('recording')
        self.assertEqual(badge.icon_name(), 'snowflake')
        for _ in range(5):                   # levels, partial text, hover, repaints
            badge.push_level(0.5)
            badge.set_partial(1, 'hello')
            badge.repaint()
        self.assertEqual(badge.icon_name(), 'snowflake')
        badge.updateStatus('recording')      # the same take says 'recording' again
        self.assertEqual(badge.icon_name(), 'snowflake')

    def test_a_session_keeps_its_icon_through_a_segment_error(self):
        rolls = iter([0.1, 0.9])
        badge = self.badge(DAY(2026, 12, 24), lambda: next(rolls))
        badge.updateStatus('recording')
        badge.updateStatus('error')
        badge.updateStatus('recording')      # result_thread._back_to_recording_later
        self.assertEqual(badge.icon_name(), 'snowflake')

    def test_the_next_take_draws_again(self):
        rolls = iter([0.1, 0.9, 0.1])
        badge = self.badge(DAY(2026, 12, 24), lambda: next(rolls))
        for status_after, name in (('transcribing', 'snowflake'), ('idle', 'santa-hat')):
            badge.updateStatus('recording')
            self.assertEqual(badge.icon_name(), name)
            badge.updateStatus(status_after)
        badge.updateStatus('recording')
        self.assertEqual(badge.icon_name(), 'snowflake')

    def test_blinking_and_colours_are_the_recording_label_s(self):
        badge = self.badge(DAY(2026, 12, 24), lambda: 0.1)
        badge.updateStatus('recording')
        self.assertEqual(badge.pulse.state(), rec_indicator.QAbstractAnimation.Running)
        self.assertEqual(badge.pulse.keyValueAt(0.5), rec_indicator.PULSE_MIN_OPACITY)
        self.assertEqual(badge.background_color().name(), rec_indicator.QColor(rec_indicator.RED).name())
        self.assertEqual(badge.text_color().name(), '#ffffff')

    def test_the_drawn_icon_is_painted_white_at_the_text_size_with_the_weight_rule(self):
        for dpr in (1.0, 2.0):
            badge = self.badge(DAY(2026, 12, 24), lambda: 0.9)
            badge.updateStatus('recording')
            real = icons.pixmap
            with mock.patch.object(rec_indicator.icons, 'pixmap', side_effect=real) as svg:
                with mock.patch.object(badge, 'devicePixelRatioF', return_value=dpr):
                    badge.pulse.stop()
                    badge.grab()
            name, logical_px, color, ratio = svg.call_args.args
            self.assertEqual((name, color.name(), ratio), ('santa-hat', '#ffffff', dpr))
            self.assertEqual(logical_px, badge._em())

    def test_only_recording_changes_the_error_and_transcribing_icons_stay(self):
        badge = self.badge(DAY(2026, 12, 24), lambda: 0.1)
        badge.updateStatus('error')
        self.assertEqual(badge.icon_name(), 'warning-circle')
        badge.updateStatus('transcribing')
        self.assertEqual(badge.icon_name(), 'logo')


class IconFiles(unittest.TestCase):
    SANTA_HAT = {
        'regular': ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="none" '
                    'stroke="currentColor" stroke-width="16" stroke-linecap="round" '
                    'stroke-linejoin="round"><rect x="32" y="168" width="192" height="48" rx="24"/>'
                    '<path d="M56,168C64,104 100,48 156,48C196,48 216,80 212,124"/>'
                    '<path d="M200,168C192,140 176,116 156,100"/><circle cx="212" cy="148" r="20"/>'
                    '</svg>'),
    }
    SANTA_HAT['thin'] = SANTA_HAT['regular'].replace('stroke-width="16"', 'stroke-width="8"')

    def read(self, path):
        with open(path, encoding='utf-8') as f:
            return f.read().strip()

    def test_the_santa_hat_is_the_approved_drawing_in_the_projects_own_folder(self):
        for weight, source in self.SANTA_HAT.items():
            path = icons.svg_path('santa-hat', weight)
            self.assertEqual(os.path.dirname(path), os.path.join(REPO, 'assets', 'icons'))
            self.assertEqual(self.read(path), source, weight)

    def test_the_snowflake_is_phosphor_s_and_sits_with_the_phosphor_icons(self):
        for weight, file_name in (('regular', 'snowflake.svg'), ('thin', 'snowflake-thin.svg')):
            path = icons.svg_path('snowflake', weight)
            self.assertEqual(path, os.path.join(REPO, 'assets', 'phosphor', file_name))
            self.assertTrue(os.path.isfile(path), path)

    def test_the_weight_follows_the_physical_size_for_the_seasonal_icons_too(self):
        for name in ('snowflake', 'santa-hat'):
            self.assertTrue(icons.svg_path(name, icons.weight_for(23, 1.0)).endswith(
                f'{name}.svg'), name)
            self.assertTrue(icons.svg_path(name, icons.weight_for(24, 1.0)).endswith(
                f'{name}-thin.svg'), name)
            self.assertTrue(icons.svg_path(name, icons.weight_for(16, 1.5)).endswith(
                f'{name}-thin.svg'), name)

    def test_each_seasonal_icon_renders_something(self):
        for name in ('snowflake', 'santa-hat'):
            for px, dpr in ((16, 1.0), (32, 1.0)):
                image = icons.pixmap(name, px, 'white', dpr).toImage()
                self.assertTrue(any(image.pixelColor(x, y).alpha() for x in range(image.width())
                                    for y in range(image.height())), (name, px))


class PreviewSwitch(unittest.TestCase):
    def setUp(self):
        self.addCleanup(simulate.disarm)
        simulate.disarm()

    def test_without_the_switch_there_is_no_simulated_date(self):
        self.assertIsNone(simulate.parse_date([], {}))
        self.assertIsNone(simulate.install_date_from_command_line([], {}))
        self.assertEqual(seasonal.today(), datetime.date.today())

    def test_the_flag_in_both_forms_and_the_environment_give_the_date(self):
        want = DAY(2026, 12, 24)
        self.assertEqual(simulate.parse_date(['--simulate-date', '2026-12-24'], {}), want)
        self.assertEqual(simulate.parse_date(['--simulate-date=2026-12-24'], {}), want)
        self.assertEqual(simulate.parse_date([], {'WHISPERNIB_SIMULATE_DATE': '2026-12-24'}), want)

    def test_a_bad_date_is_refused_with_a_message_not_ignored(self):
        for bad in ('2026-13-01', 'xmas', '24-12-2026', ''):
            with self.assertRaises(ValueError, msg=bad):
                simulate.parse_date(['--simulate-date', bad], {})
        with self.assertRaises(ValueError):
            simulate.parse_date(['--simulate-date'], {})

    def test_the_installed_date_is_what_the_indicator_sees(self):
        self.addCleanup(simulate.install_date_from_command_line, [], {})
        simulate.install_date_from_command_line(['--simulate-date', '2026-12-24'], {})
        self.assertEqual(seasonal.today(), DAY(2026, 12, 24))
        badge = RecIndicator(random_source=lambda: 0.1)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        self.assertEqual(badge.icon_name(), 'snowflake')
        simulate.install_date_from_command_line([], {})
        self.assertEqual(seasonal.today(), datetime.date.today())

    def test_the_switch_does_not_arm_an_error_or_turn_on_dev_mode_by_itself(self):
        self.assertEqual(simulate.parse(['--simulate-date', '2026-12-24'], {}), [])
        self.assertEqual(simulate.armed(), [])

    def test_the_app_refuses_a_bad_date_at_start_like_a_bad_error_kind(self):
        from whisperwriter import main
        with self.assertRaises(SystemExit) as stop:
            main._arm_simulated_errors(['--simulate-date', 'xmas'], {})
        self.assertEqual(stop.exception.code, 2)
        self.addCleanup(simulate.install_date_from_command_line, [], {})
        main._arm_simulated_errors(['--simulate-date', '2026-12-24'], {})
        self.assertEqual(seasonal.today(), DAY(2026, 12, 24))


if __name__ == '__main__':
    unittest.main()
