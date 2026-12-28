# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A change of the settings that cannot be saved is not in force either (#400).

Each step below changes the settings and saves them. When the saving (or, for an Apply, the storing of
the API key before it) fails, the program must go on with the settings of the file: it said that
nothing was applied, and "keep 1 recording" in memory alone would delete recordings.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import copy
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QDialog  # noqa: E402

import test_config_schema_version as schema_version  # noqa: E402
import test_model_overrides as overrides  # noqa: E402
import test_review_dialog as reviews  # noqa: E402
from rewrite_specs import test_settings_window_spec as spec  # noqa: E402
from whispernib import credentials, word_lists  # noqa: E402
from whispernib.ui import dictionary_page, settings_window  # noqa: E402
from whispernib.ui.review_dialog import ReviewDialog  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

KEEP = 'misc.save_recordings'
FULL = OSError(28, 'No space left on device')
MESSAGE = 'whispernib.ui.widgets.modal.Modal.message'


def kept():
    return ConfigManager.get_config_value('misc', 'save_recordings')


def no_save():
    return mock.patch.object(ConfigManager, 'save_config', side_effect=FULL)


class Apply(spec.Case):
    def window(self):
        w = self.make(overrides={KEEP: 50})
        w.settings[KEEP].set_value(1)
        self.before = copy.deepcopy(self.cm.config)
        return w

    def assert_nothing_applied(self, w):
        self.assertEqual(kept(), 50)
        self.assertEqual(self.cm.config, self.before)
        self.assertEqual((self.saves(), self.applied), (0, []))
        self.assertTrue(w.has_unsaved_changes())        # what was typed is still there to apply
        self.assertEqual(w.settings[KEEP].value(), 1)

    def test_a_refused_key_leaves_the_settings_in_force_as_they_were(self):
        w = self.window()
        w.settings[spec.API_KEY].widget.setText('sk-dummy with a space')
        seen = []       # nor may another thread see the new ones while the store is asked

        def refuse(_base_url, _key):
            seen.append(kept())
            raise credentials.CredentialWriteError('refused')
        self.credentials.store.side_effect = refuse
        self.assertIsNone(w.apply_settings())
        self.assertEqual(self.unexpected_modals, ['Cannot save the API key'])
        self.unexpected_modals.clear()
        self.assertEqual(seen, [50])
        self.assert_nothing_applied(w)
        # the same form is applied once the key is taken
        self.credentials.store.side_effect = None
        self.assertIsNotNone(w.apply_settings())
        self.assertEqual((kept(), self.disk['config']['misc']['save_recordings']), (1, 1))

    def test_the_typed_key_is_never_among_the_settings(self):
        w = self.window()
        w.settings[spec.API_KEY].widget.setText('sk-dummy')
        given, real = [], ConfigManager.set_config_values

        def note(items, **kwargs):
            given.extend(items)
            real(items, **kwargs)
        with mock.patch.object(ConfigManager, 'set_config_values', note):
            w.apply_settings()
        self.assertIn(1, [value for _keys, value in given])
        self.assertNotIn('sk-dummy', [value for _keys, value in given])

    def test_a_file_that_cannot_be_written_leaves_the_settings_in_force_and_says_so(self):
        w = self.window()
        with no_save():
            self.assertIsNone(w.apply_settings())
        self.assertEqual(self.unexpected_modals, ['Cannot save'])
        self.unexpected_modals.clear()
        self.assert_nothing_applied(w)

    def test_nor_is_a_key_in_use_whose_file_cannot_be_written(self):
        """The key goes into its own store first; the next dictation read it from there."""
        for before in ('sk-old', None):
            with self.subTest(before=before), mock.patch.object(settings_window.app_sign_in, 'forget') as forget:
                stored = {'key': before}
                self.credentials.get.side_effect = lambda _url: stored['key']
                self.credentials.store.side_effect = lambda _url, key: stored.update(key=key)
                self.credentials.delete.side_effect = lambda _url: stored.update(key=None)
                w = self.window()
                w.settings[spec.API_KEY].widget.setText('sk-new')
                with no_save():
                    self.assertIsNone(w.apply_settings())
                self.assertEqual(self.unexpected_modals, ['Cannot save'])
                self.unexpected_modals.clear()
                self.assertEqual(stored['key'], before)
                forget.assert_not_called()          # what is known of the old key still holds
                self.assert_nothing_applied(w)
                self.assertIsNotNone(w.apply_settings())        # the control: the same form, and a disk with room
                self.assertEqual(stored['key'], 'sk-new')
                forget.assert_called_once()
                self.applied.clear()

    def test_a_key_that_cannot_be_put_back_does_not_hide_why(self):
        self.credentials.get.side_effect = None
        self.credentials.get.return_value = 'sk-old'
        self.credentials.store.side_effect = [None, credentials.CredentialWriteError('refused')]
        w = self.window()
        w.settings[spec.API_KEY].widget.setText('sk-new')
        with no_save():
            self.assertIsNone(w.apply_settings())
        self.assertEqual(self.unexpected_modals, ['Cannot save'])
        self.unexpected_modals.clear()


class SavedChange(overrides.Case):
    """ConfigManager.saved_change over a real file."""

    def test_a_change_is_saved_and_a_failed_one_leaves_memory_and_file(self):
        cm = self.load({'misc': {'save_recordings': 50}})
        with ConfigManager.saved_change():
            ConfigManager.set_config_value(40, 'misc', 'save_recordings')
        self.assertEqual((kept(), self.saved()['misc']['save_recordings']), (40, 40))
        with self.assertRaises(ValueError), ConfigManager.saved_change():
            ConfigManager.set_config_value(1, 'misc', 'save_recordings')
            cm.config['misc']['print_to_terminal'] = 'maybe'        # save_config refuses this one
        self.assertEqual((kept(), self.saved()['misc']['save_recordings']), (40, 40))

    def test_a_list_taken_from_the_file_by_a_failed_save_is_taken_again_by_the_next(self):
        """save_config takes a list that another program changed (#224) before it writes. Undone in
        the settings only, it would count as known, and the next save would put the old list back."""
        cm = self.load({})
        with ConfigManager.saved_change():
            pass
        data = self.saved()
        data['model_options']['common']['hotwords'] = ['Darker']
        self.write(data)
        with mock.patch.object(type(cm), 'file_data', side_effect=FULL), \
                self.assertRaises(OSError), ConfigManager.saved_change():
            pass
        with ConfigManager.saved_change():
            pass
        self.assertEqual(self.saved()['model_options']['common']['hotwords'], ['Darker'])


    def test_a_key_that_only_the_profile_has_stays_out_of_the_file_after_a_failed_save(self):
        """The mark "the file had nothing here" is compared by identity; a copy of it would be written."""
        self.write({'only_here': 1}, name=os.path.join('profiles', 'work.yaml'))
        cm = self.load({}, profile='work')
        self.assertEqual(cm.config['only_here'], 1, 'the control: the profile is in force')
        with no_save(), self.assertRaises(OSError), ConfigManager.saved_change():
            pass
        with ConfigManager.saved_change():
            pass
        self.assertNotIn('only_here', self.saved())


class UpgradeAnswers(schema_version.Case):
    def test_answers_that_cannot_be_saved_are_asked_for_again(self):
        self.with_asking_step()
        cm = self.load(self.write({'misc': {'save_recordings': 2}}))
        with no_save(), self.assertRaises(OSError):
            ConfigManager.answer_upgrade({'v5.speed': 'fast'})
        self.assertEqual(cm.get_config_value('speed_mode'), 'slow')
        self.assertEqual([q.id for q in cm.get_upgrade_state().pending], ['v5.speed'])
        ConfigManager.reload_config()
        self.assertEqual(cm.get_config_value('speed_mode'), 'slow')


class ReviewAndImport(unittest.TestCase):
    """Rows ticked in a review, but the file cannot be written."""
    FILE = reviews.TheSettingsWindow.FILE
    setUp = reviews.TheSettingsWindow.setUp
    setting = reviews.TheSettingsWindow.setting
    app = reviews.TheAppWiring.app

    def test_recommendations_are_not_in_force_and_still_offered(self):
        self.w.set_model_review = mock.Mock()
        before = self.cm.model_overrides
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Accepted), \
                no_save(), mock.patch(MESSAGE) as message:
            self.app(self.w).open_model_review()
        message.assert_called_once()
        self.assertEqual((self.cm.model_reviews, self.cm.model_overrides), ({}, before))
        self.w.set_model_review.assert_called_with(reviews.R32, 1)

    def test_an_imported_file_is_not_in_force(self):
        path = os.path.join(self.tmp, 'import.yaml')
        with open(path, 'w', encoding='utf-8') as handle:
            yaml.safe_dump({'schema_version': schema_version.config_models.SCHEMA_VERSION,
                            'misc': {'save_recordings': 1}}, handle)
        before, applied = copy.deepcopy(self.cm.config), []
        self.assertNotEqual(kept(), 1)
        self.w.settings_applied.connect(lambda *args: applied.append(args))
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Accepted), \
                mock.patch(MESSAGE) as message:
            with no_save():
                self.w.import_settings(path)
            message.assert_called_once()
            self.assertEqual((self.cm.config, applied), (before, []))
            self.w.import_settings(path)        # the control: the file is one that can be imported
        self.assertEqual((kept(), len(applied)), (1, 1))

    def test_a_model_scope_is_not_in_force(self):
        setting = self.setting(reviews.PROMPT)
        with no_save(), mock.patch(MESSAGE) as message, mock.patch('sys.stdout'):
            setting.scope_toggle.setChecked(True)
        message.assert_called_once()
        self.assertFalse(setting.scope_toggle.isChecked())
        self.assertNotEqual(ConfigManager.get_scope(reviews.PROMPT)[0], 'model')

    def test_a_dictionary_of_one_model_is_not_in_force(self):
        before = self.cm.model_overrides
        page = dictionary_page.DictionaryPage
        with no_save(), self.assertRaises(OSError):
            page._set_scope('model')
        self.assertEqual(self.cm.model_overrides, before)
        page._set_scope('model')                # the control: there is a model in use
        self.assertEqual(ConfigManager.get_scope(word_lists.HOTWORDS)[0], 'model')

    def test_nor_is_the_undoing_of_that(self):
        page = mock.Mock()
        page._store = lambda change: change()
        dictionary_page.DictionaryPage._set_scope('model')
        before = self.cm.model_overrides
        with no_save(), self.assertRaises(OSError):
            dictionary_page.DictionaryPage._undo_scope(page, True, reviews.R32, [])
        self.assertEqual(self.cm.model_overrides, before)


if __name__ == '__main__':
    unittest.main()
