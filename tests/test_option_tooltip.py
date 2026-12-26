# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#55 (maintainer, 2026-12-10): a setting that declares `option_help` gets its option list in the
tooltip, automatically.

One bullet per offered option, '<option label>: <option help>' in the interface language, after
the first paragraph of the description. It is built from metadata (`option_labels`,
`option_help`, the options in view), never by the name of a setting, and it follows the options
that follow another setting (the waveform follows the style of the status window). The description no longer repeats the
options by their stored values.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_option_tooltip
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.ui.widgets.tip_body import BULLET, parse_tip  # noqa: E402

MODE = 'recording_options.recording_mode'
QUALITY = 'misc.recording_quality'      # #247
MODES = ['continuous', 'voice_activity_detection', 'press_to_toggle', 'hold_to_record']


def bullets(text):
    """The items of the list in a tooltip (one list, or fail)."""
    lists = [content for kind, content in parse_tip(text) if kind == 'ul']
    assert len(lists) == 1, text
    return lists[0]


class Builder(unittest.TestCase):
    """`option_list` and `setting_tooltip` on synthetic metadata: nothing names a setting."""

    META = {'option_labels': {'a': 'Alpha', 'b': 'Beta'},
            'option_help': {'a': 'Does A.', 'b': 'Does B.'}}

    def test_one_bullet_per_offered_option_in_order(self):
        self.assertEqual(sw.option_list('misc.mode', self.META, ['b', 'a']),
                         f'{BULLET}Beta: Does B.\n{BULLET}Alpha: Does A.')

    def test_an_option_that_is_not_offered_has_no_bullet(self):
        self.assertEqual(sw.option_list('misc.mode', self.META, ['a']), f'{BULLET}Alpha: Does A.')

    def test_an_option_without_a_label_reads_as_its_stored_value(self):
        meta = {'option_help': {'x': 'Does X.'}}
        self.assertEqual(sw.option_list('misc.mode', meta, ['x']), f'{BULLET}x: Does X.')

    def test_an_option_without_help_has_no_bullet(self):
        # a stored value that is no offered option has no help
        meta = {'option_labels': {'a': 'Alpha'}, 'option_help': {'b': 'Does B.'}}
        self.assertEqual(sw.option_list('misc.mode', meta, ['a', 'b']), f'{BULLET}b: Does B.')

    def test_no_option_help_no_list(self):
        self.assertEqual(sw.option_list('misc.mode', {'option_labels': {'a': 'A'}}, ['a']), '')
        self.assertEqual(sw.option_list('misc.mode', self.META, []), '')

    def test_the_list_comes_after_the_first_paragraph(self):
        meta = dict(self.META, description='Intro.\n\nMore.')
        text = sw.setting_tooltip('misc.mode', meta, ['a', 'b'])
        self.assertEqual(parse_tip(text), [('p', 'Intro.'), ('ul', ['Alpha: Does A.',
                                                                  'Beta: Does B.']),
                                           ('p', 'More.')])

    def test_a_description_of_one_paragraph_is_followed_by_the_list(self):
        meta = dict(self.META, description='Intro.')
        self.assertEqual(sw.setting_tooltip('misc.mode', meta, ['a']),
                         f'Intro.\n\n{BULLET}Alpha: Does A.')

    def test_a_setting_without_option_help_keeps_its_description_as_it_is(self):
        meta = {'description': 'Intro.\n\nMore.', 'option_labels': {'a': 'A'}}
        self.assertEqual(sw.setting_tooltip('misc.mode', meta, ['a']), 'Intro.\n\nMore.')

    def test_no_description_leaves_the_list_alone(self):
        self.assertEqual(sw.setting_tooltip('misc.mode', self.META, ['a']),
                         f'{BULLET}Alpha: Does A.')


class RecordingMode(unittest.TestCase):
    def window(self, **overrides):
        themed(self)
        w = env_window(self, ENVIRONMENTS['win32'], **overrides)
        return w.settings[MODE]

    def test_the_tooltip_lists_the_four_modes_by_label(self):
        setting = self.window()
        text = setting.field.control.toolTip()
        self.assertEqual(bullets(text), [
            f"{label}: {sw.option_help(MODE, setting.meta, mode)}"
            for label, mode in zip(['Continuous', 'Auto stop', 'Toggle', 'Hold'], MODES)])

    def test_the_label_and_the_input_show_the_same_tooltip(self):
        setting = self.window()
        self.assertEqual(setting.field.form.toolTip(), setting.field.control.toolTip())

    def test_the_description_no_longer_repeats_the_stored_values(self):
        text = self.window().field.control.toolTip()
        for mode in MODES:
            self.assertNotIn(mode, text)

    def test_zh_tw_uses_the_labels_and_helps_of_zh_tw(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        setting = self.window()
        items = bullets(setting.field.control.toolTip())
        self.assertEqual(len(items), 4)
        self.assertTrue(items[0].startswith('連續：'), items[0])
        self.assertTrue(items[3].startswith('按住錄音：'), items[3])
        self.assertIn(sw.option_help(MODE, setting.meta, 'hold_to_record'), items[3])


class OptionsThatFollowAnother(unittest.TestCase):
    """#51: `option_when` and `option_same_as` in the real window. The one setting that has them is the
    waveform of the status window (#255): None is offered with a round style only, and a None that is
    stored counts as Time with the bar."""

    STYLE, WAVEFORM = 'misc.status_style', 'misc.status_waveform'

    def window(self, style, waveform='time'):
        themed(self)
        w = env_window(self, ENVIRONMENTS['linux (nothing installed)'],
                       **{self.STYLE: style, self.WAVEFORM: waveform, 'misc.status_style_custom': True})
        return w.settings[self.WAVEFORM], w.settings[self.STYLE]

    def seen(self, setting):
        """The options in view, by the widget and by the tooltip."""
        return (setting.shown_options(),
                [item.split(':')[0] for item in bullets(setting.field.control.toolTip())])

    def test_the_options_and_the_tooltip_change_live(self):
        bar = (['time', 'spectrum'], ['Time', 'Spectrum'])
        round_one = (['none', 'time', 'spectrum'], ['None', 'Time', 'Spectrum'])
        setting, style = self.window('bar')
        self.assertEqual(self.seen(setting), bar)
        style.set_value('ring')
        self.assertEqual(self.seen(setting), round_one)
        self.assertEqual(setting.field.form.toolTip(), setting.field.control.toolTip())
        style.set_value('bar')
        self.assertEqual(self.seen(setting), bar)

    def test_a_stored_value_is_shown_as_what_it_does_and_kept(self):
        for style, shown in (('bar', 'time'), ('ring', 'none')):
            with self.subTest(style=style):
                setting, _style = self.window(style, 'none')
                self.assertEqual((setting.widget.value(), setting.value()), (shown, 'none'))
                self.assertIsNone(setting.validate())

    def test_another_choice_ends_that(self):
        setting, _style = self.window('bar', 'none')
        setting.widget.set_value('spectrum')
        self.assertEqual(setting.value(), 'spectrum')


class EveryOptionHelp(unittest.TestCase):
    def test_every_setting_with_option_help_has_the_list_of_its_options(self):
        themed(self)
        w = env_window(self, ENVIRONMENTS['linux (nothing installed)'])
        with_help = [p for p, s in w.settings.items() if s.meta.get('option_help')]
        cards, waveform = 'misc.status_style', 'misc.status_waveform'       # #255
        self.assertEqual(sorted(with_help),                                                     # control
                         sorted([MODE, QUALITY, cards, waveform]))
        # the cards show every option's help all the time: a list in the tooltip would repeat it
        self.assertNotIn('• ', w.settings[cards].field.control.toolTip())
        with_help.remove(cards)
        for path in with_help:
            setting = w.settings[path]
            shown = [o for o in setting.shown_options() if o != setting.extra_option]
            expected = sw.option_list(path, setting.meta, shown)
            self.assertIn(expected, setting.field.control.toolTip(), path)
            self.assertTrue(expected, path)

    def test_every_option_help_has_a_label_in_both_languages(self):
        for path in (MODE, QUALITY,'misc.status_style', 'misc.status_waveform'):
            meta = config_models.field_meta(tuple(path.split('.')))
            for option in meta['option_help']:
                self.assertIn(option, meta['option_labels'], f'{path}.{option}')


if __name__ == '__main__':
    unittest.main()
