# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.7 item 1 in the settings window: the questions of a configuration upgrade are shown in ONE
themed modal (a button group per choice, the recommended option preselected) the first time the
window is shown; a window never asks twice; answering saves through ConfigManager.answer_upgrade;
a configuration file NEWER than the program is shown with a notice and cannot be saved.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_settings_upgrade
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.config_upgrade import Option, Question  # noqa: E402
from whisperwriter.semantic_qt import ButtonGroup  # noqa: E402
from whisperwriter.ui.widgets.choice_modal import ChoiceModal  # noqa: E402
from whisperwriter.ui.widgets.content_modal import ContentModal as Modal  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import ROLE  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

SPEED = Question(id='v5.speed', title='Speed', explanation='Where does the old speed go?',
                 options=(Option('fast', 'Fast'), Option('slow', 'Slow')), default='slow')
UNITS = Question(id='v5.units', title='Units', explanation='Which unit do you read?',
                 options=(Option('s', 'Seconds'), Option('ms', 'Milliseconds'),
                          Option('min', 'Minutes')), default='ms')


class Case(unittest.TestCase):
    def setUp(self):
        self.cm = patched_config(self)
        self.shown = []        # (modal title, rows) of every ChoiceModal that was run
        self.answer = None     # what the fake user does: None = dismiss, dict = choose and apply

        def run(modal):
            self.shown.append((modal.windowTitle(), dict(modal.choices()), modal))
            if self.answer is None:
                return 0
            for key, value in self.answer.items():
                modal.group(key).set_value(value)
            modal.primary_button().click()
            return 1

        for patcher in (mock.patch.object(Modal, 'exec', run),
                        mock.patch.object(ConfigManager, 'answer_upgrade'),
                        mock.patch.object(ConfigManager, 'save_config')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def upgrade_state(self, pending=(), read_only=False, file_version=1):
        self.cm.pending_questions = list(pending)
        self.cm.read_only = read_only
        self.cm.file_version = file_version

    def window(self):
        w = sw.SettingsWindow()
        self.addCleanup(w.deleteLater)
        return w


class NothingToAsk(Case):
    def test_no_modal_when_nothing_is_pending(self):
        self.upgrade_state()
        w = self.window()
        w.ask_upgrade_questions()
        self.assertEqual(self.shown, [])

    def test_no_notice_either(self):
        self.upgrade_state()
        w = self.window()
        self.assertTrue(w.schema_notice.isHidden())


class OneModalForAllQuestions(Case):
    def test_two_questions_make_one_modal_with_a_row_each(self):
        self.upgrade_state(pending=[SPEED, UNITS])
        w = self.window()
        w.ask_upgrade_questions()
        self.assertEqual(len(self.shown), 1)
        title, choices, modal = self.shown[0]
        self.assertIsInstance(modal, ChoiceModal)
        self.assertEqual(choices, {'v5.speed': 'slow', 'v5.units': 'ms'})   # the recommended ones

    def test_titles_explanations_and_options_are_shown(self):
        self.upgrade_state(pending=[SPEED])
        w = self.window()
        w.ask_upgrade_questions()
        modal = self.shown[0][2]
        texts = {l.property(ROLE): l.text() for l in modal.content.findChildren(QLabel)
                 if l.property(ROLE) in ('field-label', 'field-hint')}
        self.assertEqual(texts, {'field-label': 'Speed', 'field-hint': 'Where does the old speed go?'})
        group = modal.group('v5.speed')
        self.assertIsInstance(group, ButtonGroup)
        # the recommended option says so; the other does not
        self.assertEqual([b.text() for b in group.buttons], ['Fast', 'Slow (recommended)'])

    def test_the_actions_are_decide_later_and_a_primary_apply(self):
        self.upgrade_state(pending=[SPEED])
        w = self.window()
        w.ask_upgrade_questions()
        modal = self.shown[0][2]
        self.assertEqual([b.text() for b in modal.buttons()], ['Decide later', 'Apply'])
        self.assertEqual(modal.primary_button().text(), 'Apply')

    def test_it_is_asked_when_the_window_is_first_shown(self):
        self.upgrade_state(pending=[SPEED])
        w = self.window()
        self.assertEqual(self.shown, [])         # building the window asks nothing
        w.show()
        APP.processEvents()
        self.assertEqual(len(self.shown), 1)
        w.hide()
        w.show()
        APP.processEvents()
        self.assertEqual(len(self.shown), 1)     # and never twice

    def test_a_second_call_does_not_ask_again(self):
        self.upgrade_state(pending=[SPEED])
        w = self.window()
        w.ask_upgrade_questions()
        w.ask_upgrade_questions()
        self.assertEqual(len(self.shown), 1)


class Answering(Case):
    def test_apply_hands_the_choices_to_the_config_manager(self):
        self.upgrade_state(pending=[SPEED, UNITS])
        self.answer = {'v5.speed': 'fast', 'v5.units': 'min'}
        w = self.window()
        w.ask_upgrade_questions()
        ConfigManager.answer_upgrade.assert_called_once_with(
            {'v5.speed': 'fast', 'v5.units': 'min'})

    def test_apply_with_the_preselected_answers_sends_the_recommended_ones(self):
        self.upgrade_state(pending=[SPEED])
        self.answer = {}
        w = self.window()
        w.ask_upgrade_questions()
        ConfigManager.answer_upgrade.assert_called_once_with({'v5.speed': 'slow'})

    def test_deciding_later_changes_and_saves_nothing(self):
        self.upgrade_state(pending=[SPEED])
        self.answer = None
        w = self.window()
        w.ask_upgrade_questions()
        ConfigManager.answer_upgrade.assert_not_called()
        ConfigManager.save_config.assert_not_called()

    def test_deciding_later_leaves_a_notice_in_the_window(self):
        self.upgrade_state(pending=[SPEED])
        w = self.window()
        w.ask_upgrade_questions()
        self.assertFalse(w.schema_notice.isHidden())
        self.assertIn('Settings', w.schema_notice.content.text())

    def test_the_notice_goes_once_the_questions_are_answered(self):
        self.upgrade_state(pending=[SPEED])
        self.answer = {}
        # what the real answer_upgrade does: the upgrade is saved, nothing is pending any more
        ConfigManager.answer_upgrade.side_effect = \
            lambda answers: setattr(self.cm, 'pending_questions', [])
        w = self.window()
        self.assertFalse(w.schema_notice.isHidden())    # pending, not yet asked
        w.ask_upgrade_questions()
        self.assertTrue(w.schema_notice.isHidden())

    def test_the_form_is_clean_after_answering(self):
        self.upgrade_state(pending=[SPEED])
        self.answer = {}
        w = self.window()
        w.ask_upgrade_questions()
        self.assertFalse(w.has_unsaved_changes())


class ANewerFileIsReadOnly(Case):
    def newer(self):
        self.upgrade_state(read_only=True, file_version=config_models.SCHEMA_VERSION + 4)
        w = self.window()
        return w

    def test_the_notice_names_both_versions(self):
        w = self.newer()
        self.assertFalse(w.schema_notice.isHidden())
        text = w.schema_notice.content.text()
        self.assertIn(str(config_models.SCHEMA_VERSION + 4), text)
        self.assertIn(str(config_models.SCHEMA_VERSION), text)

    def test_apply_and_ok_are_disabled_and_say_why(self):
        w = self.newer()
        w.refresh_validation()
        self.assertFalse(w.apply_button.isEnabled())
        self.assertFalse(w.ok_button.isEnabled())
        self.assertIn('newer', w.ok_button.toolTip())

    def test_applying_writes_nothing(self):
        w = self.newer()
        first = next(iter(w.settings.values()))
        with mock.patch.object(w, 'changed_paths', return_value=[first.path]):
            self.assertIsNone(w.apply_settings())
        ConfigManager.save_config.assert_not_called()

    def test_no_question_is_asked_of_a_read_only_file(self):
        self.upgrade_state(read_only=True, pending=[SPEED])
        w = self.window()
        w.ask_upgrade_questions()
        self.assertEqual(self.shown, [])

    def test_closing_does_not_offer_to_save_what_cannot_be_saved(self):
        w = self.newer()
        setting = w.settings['misc.print_to_terminal']
        setting.set_value(not setting.value())
        self.assertTrue(w.has_unsaved_changes())     # control: there is an edit
        with mock.patch.object(sw, 'ask_unapplied') as ask:
            w.close()
        ask.assert_not_called()

    def test_a_current_file_keeps_apply_and_ok_as_they_were(self):
        self.upgrade_state()
        w = self.window()
        w.refresh_validation()
        self.assertTrue(w.ok_button.isEnabled())


if __name__ == '__main__':
    unittest.main()
