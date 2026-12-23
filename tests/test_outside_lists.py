# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#224: a person or a tool changes the hotwords or the replacements in the configuration file while the
program runs. A save (Apply on any page, a scope change, an import) must not put the list the program
read earlier back, and what the user changed in the program still wins.

Run: QT_QPA_PLATFORM=offscreen python -m unittest tests.test_outside_lists
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_model_overrides import CT2_R32, HOTWORDS, R32, Case as ConfigCase, at, deep  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

REPLACEMENTS = ('post_processing', 'replacements')


def lists(hotwords, replacements=('a => b',)):
    return {'schema_version': config_models.SCHEMA_VERSION,
            'model_options': {'common': {'hotwords': list(hotwords)}},
            'post_processing': {'replacements': list(replacements)}}


def override(*words):
    return {'model_overrides': {R32: {'model_options': {'common': {'hotwords': list(words)}}}}}


class Case(ConfigCase):
    def start(self, *data, profile=''):
        self.data = deep(CT2_R32, lists(['Kafka']), *data)
        return self.load(self.data, profile)

    def outside(self, *data):
        """Someone else writes the file."""
        self.data = deep(self.data, *data)
        self.write(self.data)

    def file_lists(self):
        saved = self.saved()
        return at(saved, HOTWORDS), at(saved, REPLACEMENTS)


class Saving(Case):
    def test_a_save_takes_the_lists_that_changed_in_the_file(self):
        cm = self.start()
        self.outside(lists(['Kafka', 'Redis'], ['c => d']))
        cm.set_config_value(True, 'misc', 'print_to_terminal')
        self.assertEqual(sorted(cm.save_config()), sorted([HOTWORDS, REPLACEMENTS]))
        self.assertEqual(self.file_lists(), (['Kafka', 'Redis'], ['c => d']))
        self.assertEqual(at(cm.config, HOTWORDS), ['Kafka', 'Redis'])       # in force at once
        self.assertEqual(at(cm.config, REPLACEMENTS), ['c => d'])
        self.assertEqual(cm.save_config(), [])

    def test_a_list_emptied_in_the_file_stays_empty(self):
        cm = self.start()
        self.outside(lists([], []))
        cm.save_config()
        self.assertEqual(self.file_lists(), ([], []))

    def test_a_change_made_in_the_program_wins(self):
        cm = self.start()
        cm.set_config_value(['Nginx'], *HOTWORDS)
        cm.set_config_value(['x => y'], *REPLACEMENTS)
        self.outside(lists(['Redis'], ['c => d']))
        self.assertEqual(cm.save_config(), [])
        self.assertEqual(self.file_lists(), (['Nginx'], ['x => y']))

    def test_what_a_save_wrote_is_no_change_from_outside(self):
        cm = self.start()
        cm.set_config_value(['Nginx'], *HOTWORDS)
        cm.save_config()
        cm.set_config_value(['Vim'], *HOTWORDS)
        self.assertEqual(cm.save_config(), [])
        self.assertEqual(self.file_lists()[0], ['Vim'])

    def test_a_list_the_setting_refuses_is_not_taken(self):
        cm = self.start()
        self.outside(lists(['Kafka'], ['no arrow']))
        self.assertEqual(cm.save_config(), [])
        self.assertEqual(self.file_lists()[1], ['a => b'])

    def test_another_file_is_no_source(self):
        cm = self.start()
        self.write(lists(['Redis']), 'other.yaml')
        self.assertEqual(cm.save_config(self.path('other.yaml')), [])

    def test_a_models_own_list(self):
        cm = self.start(override('Vim'))
        self.assertEqual(at(cm.config, HOTWORDS), ['Vim'])
        self.outside(override('Vim', 'Emacs'))
        cm.save_config()
        self.assertEqual(at(cm.config, HOTWORDS), ['Vim', 'Emacs'])
        self.assertEqual(at(self.saved(), ('model_overrides',)), override('Vim', 'Emacs')['model_overrides'])
        self.assertEqual(self.file_lists()[0], ['Kafka'])

    def test_a_models_own_list_that_came_or_went(self):
        cm = self.start()
        self.outside(override('Vim'))
        cm.save_config()
        self.assertEqual(at(cm.config, HOTWORDS), ['Vim'])
        del self.data['model_overrides']
        self.write(self.data)
        cm.save_config()
        self.assertEqual(at(cm.config, HOTWORDS), ['Kafka'])
        self.assertNotIn('model_overrides', self.saved())

    def test_a_profile_stays_in_force_and_out_of_the_file(self):
        self.write({'model_options': {'common': {'hotwords': ['Work']}},
                    'post_processing': {'replacements': ['w => k']}}, 'profiles/work.yaml')
        cm = self.start(profile='work')
        self.assertEqual(cm.save_config(), [])
        self.outside(lists(['Redis'], ['c => d']))
        cm.save_config()
        self.assertEqual((at(cm.config, HOTWORDS), at(cm.config, REPLACEMENTS)),
                         (['Work'], ['w => k']))
        self.assertEqual(self.file_lists(), (['Redis'], ['c => d']))

    def test_an_unreadable_file_is_written_as_before(self):
        cm = self.start()
        self.write('schema_version: 6\na: [\n')
        cm.save_config()
        self.assertEqual(self.file_lists(), (['Kafka'], ['a => b']))


class Applying(Case):
    def window(self):
        self.start()
        w = sw.SettingsWindow()
        w.mark_clean()
        self.addCleanup(w.deleteLater)
        patch = mock.patch.object(sw, 'credentials')
        patch.start()
        self.addCleanup(patch.stop)
        return w

    def shown(self, w):
        return tuple(w.settings['.'.join(keys)].peek() for keys in (HOTWORDS, REPLACEMENTS))

    def test_apply_on_another_page_keeps_an_outside_change(self):
        w = self.window()
        for hotwords, rules in ((['Kafka', 'Redis'], ['c => d']), (['Redis'], ['e => f'])):
            self.outside(lists(hotwords, rules))
            toggle = w.settings['misc.print_to_terminal'].widget
            toggle.setChecked(not toggle.isChecked())
            w.apply_settings()
            self.assertEqual(self.file_lists(), (hotwords, rules))
            self.assertEqual(self.shown(w), (hotwords, rules))      # or the next Apply undoes it
            self.assertFalse(w.has_unsaved_changes())

    def test_a_list_another_save_took_is_not_put_back_by_the_form(self):
        w = self.window()
        self.outside(lists(['Redis'], ['c => d']))
        ConfigManager.save_config()         # a scope change, an accepted review: the form is not told
        toggle = w.settings['misc.print_to_terminal'].widget
        toggle.setChecked(not toggle.isChecked())
        w.apply_settings()
        self.assertEqual(self.file_lists(), (['Redis'], ['c => d']))
        self.assertEqual(self.shown(w), (['Redis'], ['c => d']))

    def test_a_list_edited_in_the_form_wins(self):
        w = self.window()
        w.settings['.'.join(HOTWORDS)].widget.add_row(('Nginx',))
        self.outside(lists(['Redis'], ['c => d']))
        w.apply_settings()
        self.assertEqual(self.file_lists(), (['Kafka', 'Nginx'], ['c => d']))
        self.assertEqual(self.shown(w), (['Kafka', 'Nginx'], ['c => d']))


if __name__ == '__main__':
    unittest.main()
