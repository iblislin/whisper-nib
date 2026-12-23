# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#255: the settings of the status window's style: `misc.status_style` (the cards) and the advanced
part that combines a round style's parts (ui/label_style.py, ui/style_parts.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_style_settings
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from test_settings_conformance import ENVIRONMENTS, env_window  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import setting_actions, settings_window  # noqa: E402
from whisperwriter.ui.label_style import (  # noqa: E402
    BAR, CUSTOM, FOLLOW, PARTS, RIPPLES, STYLE, STYLES, WAVEFORM, WAVES, LabelStyle, parts_of,
    style_from,
)
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']
# a combination that is none of the four styles
OWN = {STYLE: 'ring', CUSTOM: True, WAVEFORM: 'none', RIPPLES: True, WAVES: 40, FOLLOW: False}


class TheValues(unittest.TestCase):
    def test_the_settings_offer_the_styles_the_label_knows(self):
        field = config_models.Misc.model_fields['status_style']
        self.assertEqual(list(field.annotation.__args__), list(STYLES))
        self.assertEqual(field.default, 'bar')
        extra = field.json_schema_extra
        self.assertEqual((list(extra['option_labels']), list(extra['option_help'])),
                         (list(STYLES), list(STYLES)))

    def test_a_file_without_the_new_keys_keeps_the_bar(self):
        misc = config_models.Config(misc={}).misc
        self.assertIs(style_from(lambda path: getattr(misc, path.split('.')[1])), BAR)

    def test_the_parts_of_a_style_make_that_style(self):
        for name in ('ring', 'round', 'wavy'):
            values = {STYLE: name, CUSTOM: True, **parts_of(STYLES[name])}
            self.assertEqual(style_from(values.get), STYLES[name], name)
            config_models.Config(misc={path.split('.')[1]: v for path, v in values.items()})

    def test_the_parts_count_only_with_the_advanced_part_on(self):
        self.assertEqual(style_from({**OWN, CUSTOM: False}.get), STYLES['ring'])
        self.assertEqual(style_from(OWN.get), LabelStyle(round=True, wave=False, ripples=True,
                                                         irregularity=0.4))

    def test_the_bar_takes_nothing_from_the_ripples_and_always_has_a_waveform(self):
        for waveform in ('none', 'time'):
            self.assertEqual(style_from({**OWN, STYLE: 'bar', WAVEFORM: waveform}.get), BAR)

    def test_the_spectrum_is_a_choice_for_every_style(self):
        for name in STYLES:
            style = style_from({**OWN, STYLE: name, WAVEFORM: 'spectrum'}.get)
            self.assertEqual((style.wave, style.spectrum, style.round), (True, True, name != 'bar'))
            self.assertEqual(parts_of(style)[WAVEFORM], 'spectrum')

    def test_ripples_off_leave_no_trace_of_their_shape(self):
        style = style_from({**OWN, RIPPLES: False, FOLLOW: True}.get)
        self.assertEqual((style.ripples, style.irregularity, style.follows_voice), (False, 0.0, False))


class TheLabel(unittest.TestCase):
    def test_the_default_reads_the_settings(self):
        patched_config(self, **{**OWN, STYLE: 'bar', CUSTOM: False})
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        self.assertIs(badge.style(), BAR)
        for path, value in OWN.items():
            ConfigManager.set_config_value(value, *path.split('.'))
        self.assertIs(badge.style(), BAR)                   # the label shown keeps its look
        badge.updateStatus('recording')
        self.assertEqual(badge.style(), style_from(OWN.get))    # the next one has the new one

    def test_the_bar_shows_playful_texts_and_the_round_styles_do_not(self):
        patched_config(self, **{'misc.playful_status_text': True, STYLE: 'wavy'})
        badge = RecIndicator(phrase_chooser=lambda items: items[0])
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('transcribing')
        self.assertEqual(badge.text(), '轉寫中')
        ConfigManager.set_config_value('bar', 'misc', 'status_style')
        badge.updateStatus('idle')
        badge.updateStatus('transcribing')
        self.assertNotEqual(badge.text(), '轉寫中')


class TheWindow(unittest.TestCase):
    def window(self, **values):
        w = env_window(self, LINUX, **values)
        self.cards = w.settings[STYLE].widget
        self.panel = w.settings[CUSTOM].panel
        return w

    def shown(self, w):
        return {path for path in PARTS if not w.settings[path].field.isHidden()}

    def usable(self, w):
        return {path for path in PARTS if w.settings[path].field.control.isEnabled()}

    def picture(self):
        return self.cards.pictures[self.cards.options().index(self.cards.value())].label.picture_style

    def test_the_parts_show_only_with_the_advanced_part_on(self):
        w = self.window(**{STYLE: 'ring'})
        self.assertEqual(self.shown(w), set())
        self.assertTrue(self.panel.isHidden())
        w.settings[CUSTOM].widget.setChecked(True)
        self.assertEqual((self.shown(w), self.usable(w)), (set(PARTS), set(PARTS)))
        self.assertFalse(self.panel.isHidden())

    def test_the_advanced_part_starts_from_the_chosen_style(self):
        w = self.window(**{STYLE: 'wavy'})
        w.settings[CUSTOM].widget.setChecked(True)
        values = {path: w.settings[path].value() for path in PARTS}
        self.assertEqual(values, parts_of(STYLES['wavy']))
        self.assertIn('波浪漣漪', self.panel.note.text())
        self.assertFalse(self.panel.back.isEnabled())
        self.cards.set_value('round')
        self.assertEqual({path: w.settings[path].value() for path in PARTS}, parts_of(STYLES['round']))

    def test_the_picture_of_the_chosen_card_shows_the_combination_and_the_button_goes_back(self):
        w = self.window(**{STYLE: 'ring'})
        w.settings[CUSTOM].widget.setChecked(True)
        w.settings[WAVES].widget.setValue(55)
        w.settings[WAVEFORM].widget.set_value('none')
        own = LabelStyle(round=True, wave=False, ripples=True, irregularity=0.55)
        self.assertEqual(self.picture(), own)
        self.assertEqual(self.cards.pictures[2].label.picture_style, STYLES['round'])   # not the others
        self.assertIn('自己的搭配', self.panel.note.text())
        self.panel.back.click()
        self.assertEqual(self.picture(), STYLES['ring'])
        self.assertEqual({path: w.settings[path].value() for path in PARTS}, parts_of(STYLES['ring']))
        self.assertFalse(self.panel.back.isEnabled())

    def test_with_the_bar_the_ripples_are_greyed_and_a_line_says_why(self):
        w = self.window(**{STYLE: 'bar', CUSTOM: True})
        self.assertEqual(self.usable(w), {WAVEFORM})
        self.assertIn('長條', self.panel.note.text())
        self.assertIn('長條沒有漣漪', w.settings[RIPPLES].field.disabled_reason())

    def test_the_bar_offers_time_or_spectrum_and_its_card_shows_the_choice(self):
        w = self.window(**{STYLE: 'bar', CUSTOM: True, WAVES: 40})
        waveform = w.settings[WAVEFORM]
        self.assertEqual(waveform.shown_options(), ['time', 'spectrum'])
        waveform.widget.set_value('spectrum')
        self.assertEqual(self.picture(), LabelStyle(spectrum=True))
        self.assertTrue(self.panel.back.isEnabled())
        self.panel.back.click()
        self.assertEqual((waveform.value(), self.picture()), ('time', BAR))
        self.assertEqual(w.settings[WAVES].value(), 40)     # the ripples' settings are left alone
        self.cards.set_value('ring')
        self.assertEqual(waveform.shown_options(), ['none', 'time', 'spectrum'])

    def test_a_stored_none_reads_as_time_with_the_bar(self):
        w = self.window(**{**OWN, STYLE: 'bar'})
        self.assertEqual(w.settings[WAVEFORM].widget.value(), 'time')
        self.assertEqual((w.settings[WAVEFORM].value(), w.unapplied_settings()), ('none', []))

    def test_ripples_off_grey_what_shapes_them(self):
        w = self.window(**{STYLE: 'ring', CUSTOM: True})
        w.settings[RIPPLES].widget.setChecked(False)
        self.assertEqual(self.usable(w), {WAVEFORM, RIPPLES})

    def test_a_stored_combination_opens_as_it_was_saved_with_nothing_to_apply(self):
        w = self.window(**OWN)
        self.assertEqual({path: w.settings[path].value() for path in PARTS},
                         {path: OWN[path] for path in PARTS})
        self.assertEqual(self.picture(), style_from(OWN.get))
        self.assertEqual(w.unapplied_settings(), [])

    def test_reset_brings_a_stored_combination_back(self):
        w = self.window(**OWN)
        self.cards.set_value('wavy')
        self.assertTrue(w.unapplied_settings())
        w.update_widgets_from_config()
        self.assertEqual({path: w.settings[path].value() for path in OWN}, OWN)
        self.assertEqual(self.picture(), style_from(OWN.get))

    def test_the_playful_text_is_there_only_with_the_bar(self):
        w = self.window(**{STYLE: 'bar', 'misc.playful_status_text': True})
        playful = w.settings['misc.playful_status_text']
        self.assertFalse(playful.field.isHidden())
        self.assertTrue(playful.field.control.isEnabled())
        for style in ('ring', 'round', 'wavy'):
            self.cards.set_value(style)
            self.assertTrue(playful.field.isHidden(), style)
            self.assertIs(playful.value(), True, 'the choice is kept')
        self.cards.set_value('bar')
        self.assertFalse(playful.field.isHidden())

    def test_without_a_compositor_the_window_says_so(self):
        for there in (True, False):
            with mock.patch.object(settings_window, 'composited', lambda: there):
                w = self.window(**{STYLE: 'ring'})
            self.assertEqual('合成器' in w.settings[STYLE].field.hint(), not there)
            self.assertEqual(self.cards.pictures[1].label.masked, not there)

    def test_the_preview_on_the_screen_shows_the_style_of_the_form(self):
        w = self.window(**{STYLE: 'bar'})
        self.cards.set_value('round')
        with mock.patch.object(setting_actions, 'status_preview') as preview:
            setting_actions.run_preview_status_position(w.settings['misc.status_position'].field)
        self.assertEqual(preview.return_value.show.call_args.args[2], STYLES['round'])


if __name__ == '__main__':
    unittest.main()
