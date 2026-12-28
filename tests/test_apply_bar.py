# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 items 3 + 4: the settings window's bottom action bar and what Apply does.

  [還原]                                        [套用 | 確定]

Apply (grey) saves and stays open; OK (primary, Enter) applies and closes; there is no Cancel.
What a change needs afterwards follows its `apply` metadata (config_models.strongest_apply):
live -> nothing, reload_backend -> the backend is rebuilt in place (main.py), restart -> a
notice in the bottom row with 「立即重新啟動」 (#486).Only edits made after the last Apply are unapplied: closing with
them asks 套用並關閉 / 放棄修改 / 繼續編輯.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_apply_bar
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from whispernib import config_models  # noqa: E402
from whispernib import restart_state  # noqa: E402
from whispernib.ui.stylesheet import PRIMARY_VARIANT  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

LIVE_KEY = 'misc.print_to_terminal'            # apply: live
RELOAD_KEY = 'model_options.use_api'           # apply: reload_backend
RESTART_KEY = 'misc.ui_language'               # apply: restart
RECORDINGS = 'misc.recordings_dir'             # apply: restart, a folder


class Base(unittest.TestCase):
    def setUp(self):
        cm = patched_config(self)

        def saved_file():
            # the tests start with the LIVE toggle on (#310: the default is off), and a reload
            # gives the same
            cm.config = cm.load_default_config()
            cm.config['misc']['print_to_terminal'] = True
        saved_file()
        for patch in (mock.patch.object(sw, 'credentials'),
                      mock.patch.object(ConfigManager, 'reload_config', saved_file),
                      mock.patch.object(ConfigManager, 'save_config'),
                      mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        self.w = sw.SettingsWindow()
        self.addCleanup(self.dispose, self.w)
        self.applied = []
        self.w.settings_applied.connect(lambda level, paths: self.applied.append((level, paths)))
        self.restarts = []
        self.w.restart_requested.connect(lambda: self.restarts.append(1))
        self.w.show()

    @staticmethod
    def dispose(window):
        """Hide and really delete a window now: a shown 50-field window left for the event loop
        to paint and delete would eat the milliseconds a later timing test (test_audio_player)
        waits in."""
        window.hide()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def button(self, name):
        found = self.w.findChild(Button, f'settings_{name}_button')
        self.assertIsNotNone(found, name)
        return found

    def toggle(self, path):
        setting = self.w.settings[path]
        # a bool is a toggle, or a two-button group when it switches a mode (0.2.1 #59)
        setting.set_value(not setting.value())

    def choose_language(self, value='en'):
        self.w.settings[RESTART_KEY].widget.set_value(value)

    def ask(self, answer):
        """The unapplied-changes question answered with `answer` ('apply'/'discard'/'keep')."""
        patch = mock.patch.object(sw, 'ask_unapplied', return_value=answer)
        question = patch.start()
        self.addCleanup(patch.stop)
        return question


class TheBar(Base):
    def test_buttons_and_no_cancel(self):
        names = [b.objectName() for b in self.w.findChildren(Button)
                 if b.objectName().startswith('settings_')]
        self.assertEqual(names, ['settings_reset_button', 'settings_apply_button',
                                 'settings_ok_button'])
        self.assertEqual(self.button('reset').text(), '還原')
        self.assertEqual(self.button('reset').toolTip(), '還原成已儲存的設定')
        self.assertEqual(self.button('apply').text(), '套用')
        self.assertEqual(self.button('ok').text(), '確定')

    def test_apply_and_reset_are_grey_ok_is_primary(self):
        self.assertEqual(self.button('apply').kind, 'default')
        self.assertEqual(self.button('ok').kind, PRIMARY_VARIANT)
        # Revert is a plain grey ui button like Apply: no variant, so no basic (bordered) look
        self.assertEqual(self.button('reset').kind, 'default')
        self.assertEqual(self.button('reset').kind,
                         self.button('apply').kind)

    def test_apply_and_ok_are_one_ui_buttons_group(self):
        self.assertEqual(self.button('apply').corners, (True, False, False, True))
        self.assertEqual(self.button('ok').corners, (False, True, True, False))
        self.assertIs(self.button('apply').parentWidget(), self.button('ok').parentWidget())

    def test_reset_is_on_the_left_the_group_on_the_right(self):
        self.w.resize(700, 600)
        APP.processEvents()
        reset, apply_button, ok = (self.button(n) for n in ('reset', 'apply', 'ok'))
        left = reset.mapTo(self.w, reset.rect().topLeft()).x()
        apply_x = apply_button.mapTo(self.w, apply_button.rect().topLeft()).x()
        ok_right = ok.mapTo(self.w, ok.rect().topRight()).x()
        self.assertLess(left, self.w.width() // 4)
        self.assertGreater(apply_x, self.w.width() // 2)
        self.assertGreater(ok_right, self.w.width() - self.w.width() // 8)    # flush right

    def test_ok_is_the_default_button(self):
        self.assertTrue(self.button('ok').isDefault())
        self.assertFalse(self.button('apply').isDefault())


class Applying(Base):
    def test_apply_saves_and_stays_open(self):
        self.toggle(LIVE_KEY)
        self.button('apply').click()
        ConfigManager.save_config.assert_called_once()
        self.assertTrue(self.w.isVisible())
        self.assertFalse(self.w.has_unsaved_changes())
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), False)

    def test_apply_says_what_changed_and_how_strongly(self):
        self.toggle(LIVE_KEY)
        self.button('apply').click()
        self.toggle(RELOAD_KEY)
        self.toggle(LIVE_KEY)
        self.button('apply').click()
        self.assertEqual(self.applied, [('live', [LIVE_KEY]),
                                        ('reload_backend', [RELOAD_KEY, LIVE_KEY])])

    def test_the_strongest_changed_setting_decides(self):
        self.toggle(LIVE_KEY)
        self.toggle(RELOAD_KEY)
        self.choose_language()
        self.button('apply').click()
        level, paths = self.applied[0]
        self.assertEqual(level, config_models.strongest_apply(paths))
        self.assertEqual((level, set(paths)), ('restart', {LIVE_KEY, RELOAD_KEY, RESTART_KEY}))

    def test_no_saved_modal_any_more(self):
        self.toggle(LIVE_KEY)
        with mock.patch.object(sw.Modal, 'message') as message:
            self.button('apply').click()
        message.assert_not_called()

    def test_apply_is_off_until_something_changed(self):
        self.assertFalse(self.button('apply').isEnabled())
        self.toggle(LIVE_KEY)
        self.assertTrue(self.button('apply').isEnabled())
        self.button('apply').click()
        self.assertFalse(self.button('apply').isEnabled())     # applied: nothing unapplied

    def test_an_invalid_field_blocks_apply_and_ok_and_names_the_field(self):
        self.toggle(RELOAD_KEY)                                  # API mode: base url shown
        edit = self.w.settings['model_options.api.base_url'].widget
        edit.setText('ftp://nope')
        for name in ('apply', 'ok'):
            self.assertFalse(self.button(name).isEnabled(), name)
            self.assertIn(self.w.settings['model_options.api.base_url'].label,
                          self.button(name).toolTip())
        edit.setText('https://example.org/v1')
        for name in ('apply', 'ok'):
            self.assertTrue(self.button(name).isEnabled(), name)
            self.assertEqual(self.button(name).toolTip(), '')

    def test_the_api_key_still_goes_to_the_credential_store_not_the_config(self):
        self.toggle(RELOAD_KEY)
        self.w.settings['model_options.api.api_key'].widget.setText('sk-test-fake')
        self.button('apply').click()
        sw.credentials.store.assert_called_once_with(
            ConfigManager.get_config_value('model_options', 'api', 'base_url'), 'sk-test-fake')
        self.assertIsNone(ConfigManager.get_config_value('model_options', 'api', 'api_key'))


class TheOkButton(Base):
    def test_ok_applies_and_closes(self):
        self.toggle(LIVE_KEY)
        self.button('ok').click()
        ConfigManager.save_config.assert_called_once()
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.applied, [('live', [LIVE_KEY])])

    def test_ok_with_nothing_changed_just_closes(self):
        self.button('ok').click()
        ConfigManager.save_config.assert_not_called()
        self.assertEqual(self.applied, [])
        self.assertFalse(self.w.isVisible())

    def test_ok_after_a_restart_change_stays_open_to_show_the_message(self):
        self.choose_language()
        self.button('ok').click()
        self.assertTrue(self.w.isVisible())
        self.assertFalse(self.w.restart_pair.isHidden())

    def test_ok_closes_when_the_change_put_the_start_value_back(self):
        start = self.w.settings[RESTART_KEY].value()
        self.choose_language()
        self.button('apply').click()
        self.choose_language(start)
        self.button('ok').click()
        self.assertFalse(self.w.isVisible())

    def test_enter_presses_ok_from_a_switch(self):
        self.toggle(LIVE_KEY)
        self.w.settings[LIVE_KEY].widget.setFocus()
        QTest.keyClick(self.w.settings[LIVE_KEY].widget, Qt.Key_Return)
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.applied, [('live', [LIVE_KEY])])

    def test_enter_in_a_text_field_does_not(self):
        self.toggle(RELOAD_KEY)
        edit = self.w.settings['model_options.api.base_url'].widget
        edit.setFocus()
        QTest.keyClick(edit, Qt.Key_Return)
        self.assertTrue(self.w.isVisible())
        self.assertEqual(self.applied, [])

    def test_enter_on_a_focused_button_presses_that_button(self):
        self.toggle(LIVE_KEY)
        reset = self.button('reset')
        reset.setFocus()
        QTest.keyClick(reset, Qt.Key_Return)
        self.assertTrue(self.w.isVisible())                      # not OK
        self.assertFalse(self.w.has_unsaved_changes())           # the reset ran
        self.assertEqual(self.applied, [])


class TheRestartNotice(Base):
    """#486: one notice in the bottom row for the whole window, for what differs from the start of
    the program. It belongs to the program, not to a window."""

    def apply_language(self, value='en'):
        self.choose_language(value)
        self.button('apply').click()

    def shown(self, window=None):
        return not (window or self.w).restart_pair.isHidden()

    def text(self):
        return self.w.restart_now_button.text()

    def test_it_comes_with_the_change_and_not_only_with_apply(self):
        """#505"""
        start = self.w.settings[RESTART_KEY].value()
        self.assertFalse(self.shown())
        self.toggle(LIVE_KEY)
        self.assertFalse(self.shown(), 'this one needs no restart')
        for _ in range(2):
            self.choose_language()
            self.assertTrue(self.shown())
            self.assertEqual(self.w.pending_restart, [RESTART_KEY])
            self.assertEqual(self.w.restart_notice.text(), '1 項設定需重新啟動')
            self.choose_language(start)
            self.assertFalse(self.shown())
        ConfigManager.save_config.assert_not_called()

    def test_what_stands_in_the_form_counts_not_what_was_applied_before(self):
        start = self.w.settings[RESTART_KEY].value()
        self.apply_language()
        self.choose_language(start)
        self.assertFalse(self.shown())
        self.button('reset').click()            # (the reload of this test gives the start's file)
        self.assertFalse(self.w.has_unsaved_changes())
        self.apply_language()
        self.w.settings[RECORDINGS].set_value('/tmp/elsewhere')
        self.assertEqual(self.w.restart_notice.text(), '2 項設定需重新啟動')

    def test_a_path_that_is_emptied_again_is_back_at_the_start(self):
        self.assertIsNone(self.w.settings[RECORDINGS].value(), 'control: nothing is set')
        self.w.settings[RECORDINGS].set_value('/tmp/elsewhere')
        self.button('apply').click()
        self.w.settings[RECORDINGS].set_value('')
        self.assertFalse(self.shown())

    def test_the_button_says_whether_it_applies_first(self):
        self.choose_language()
        self.assertEqual(self.text(), '套用並重新啟動')
        self.button('apply').click()
        self.assertEqual(self.text(), '立即重新啟動')
        self.toggle(LIVE_KEY)                   # needs no restart, and would be lost with one
        self.assertEqual(self.text(), '套用並重新啟動')
        self.toggle(LIVE_KEY)
        self.assertEqual(self.text(), '立即重新啟動')

    def settled_by_the_program(self):
        """What the window answers to main.restart_app, one entry for each request."""
        settled = []
        self.w.restart_requested.connect(lambda: settled.append(self.w.settle_unapplied(program_ends=True)))
        return settled

    def test_it_applies_everything_and_restarts_without_a_question(self):
        """The program settles the form last of its questions; nobody is told, for nothing may start any more
        (tests/test_restart_and_the_engine.py)."""
        question = self.ask('keep')
        settled = self.settled_by_the_program()
        self.toggle(LIVE_KEY)
        self.choose_language()
        self.w.restart_now_button.click()
        self.assertEqual(settled, [True])
        self.assertFalse(self.w.has_unsaved_changes())
        self.assertEqual(self.applied, [])
        ConfigManager.save_config.assert_called_once()
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), False)
        question.assert_not_called()

    def test_from_another_tab_and_with_the_keyboard(self):
        self.choose_language()
        self.w.tabs.setCurrentIndex(0)
        now = self.w.restart_now_button
        self.assertTrue(now.isVisible())
        now.setFocus()
        QTest.keyClick(now, Qt.Key_Return)
        self.assertEqual(self.restarts, [1])
        self.assertTrue(self.w.isVisible(), 'and not OK, which would close it')

    def test_a_value_that_is_not_valid_is_not_applied_and_nothing_restarts(self):
        self.choose_language()
        self.toggle(RELOAD_KEY)                 # API mode: the address is shown
        address = self.w.settings['model_options.api.base_url']
        address.widget.setText('ftp://nope')
        now = self.w.restart_now_button
        self.assertTrue(self.shown())
        self.assertFalse(now.isEnabled())
        self.assertIn(address.label, now.toolTip())
        self.assertEqual(now.toolTip(), self.button('apply').toolTip())
        now.click()
        self.w.restart_clicked()                # however it is called
        self.assertEqual((self.restarts, self.applied), ([], []))
        ConfigManager.save_config.assert_not_called()
        address.widget.setText('https://example.org/v1')
        self.assertTrue(now.isEnabled())
        self.assertEqual(now.toolTip(), '')
        now.click()
        self.assertEqual(self.restarts, [1])

    def test_a_save_that_fails_restarts_nothing_and_is_said(self):
        self.choose_language()
        ConfigManager.save_config.side_effect = OSError(28, 'No space left on device')
        settled = self.settled_by_the_program()
        with mock.patch.object(sw.Modal, 'message') as said:
            self.w.restart_now_button.click()
        said.assert_called_once()
        self.assertEqual(settled, [False])
        self.assertTrue(self.w.has_unsaved_changes(), 'the edit stays in the form')
        self.assertTrue(self.shown())

    def test_a_file_of_a_newer_version_can_only_restart(self):
        self.w._admin_layer_known(False)
        self.w._admin_layer_known(True)
        with mock.patch.object(self.w, 'is_read_only', return_value=True):
            self.w.refresh_validation()
            self.assertTrue(self.w.restart_now_button.isEnabled(), 'nothing to save')
            self.toggle(LIVE_KEY)
            self.assertFalse(self.w.restart_now_button.isEnabled())

    def test_a_click_on_the_label_restarts_nothing(self):
        """It says what waits; only the button acts."""
        self.apply_language()
        QTest.mouseClick(self.w.restart_notice, Qt.LeftButton)
        self.assertEqual(self.restarts, [])
        QTest.mouseClick(self.w.restart_now_button, Qt.LeftButton)
        self.assertEqual(self.restarts, [1], 'control')

    def test_the_label_and_the_button_are_one_and_of_one_height(self):
        self.choose_language()
        APP.processEvents()
        notice, now = self.w.restart_notice, self.w.restart_now_button
        self.assertIs(notice.parentWidget(), now.parentWidget())
        self.assertEqual((notice.y(), notice.height()), (now.y(), now.height()))
        self.assertEqual(now.height(), self.button('reset').height())
        self.assertLessEqual(notice.x(), now.geometry().right() + 1, 'no gap')
        self.assertEqual(notice.variant['colour'], 'orange')

    def test_typing_elsewhere_does_not_touch_it(self):
        """No flicker: while nothing about it changes, nothing of it is painted or placed again."""
        self.toggle(RELOAD_KEY)
        self.choose_language()
        APP.processEvents()
        seen = []

        class Watch(QObject):
            def eventFilter(self, watched, event):
                if event.type() in (QEvent.Type.Paint, QEvent.Type.Hide, QEvent.Type.Show, QEvent.Type.Resize,
                                    QEvent.Type.Move):
                    seen.append((watched, event.type()))
                return False
        watch, pair = Watch(), self.w.restart_pair
        for widget in (pair, self.w.restart_notice, self.w.restart_now_button):
            widget.installEventFilter(watch)
            self.addCleanup(widget.removeEventFilter, watch)
        address = self.w.settings['model_options.api.base_url'].widget
        for text in ('https://example.org/v1', 'https://example.org/v2'):
            address.setText(text)
            APP.processEvents()
        self.assertEqual(seen, [])
        pair.update()
        self.w.restart_notice.update()
        APP.processEvents()
        self.assertNotEqual(seen, [], 'control')

    def test_how_many_wait_and_which_ones(self):
        self.apply_language()
        self.assertTrue(self.shown())
        label = self.w.settings[RESTART_KEY].label
        self.assertEqual(self.w.restart_notice.text(), '1 項設定需重新啟動')
        self.assertEqual(self.w.restart_notice.toolTip(), f'• {label}')
        self.assertEqual(self.w.restart_notice.accessibleDescription(), label)
        self.assertEqual(self.w.restart_now_button.accessibleDescription(), label)
        now = self.w.restart_now_button
        self.assertEqual(now.text(), '立即重新啟動')
        self.assertEqual(now.variant, 'default')         # one main action in a row: OK
        self.assertEqual(self.button('ok').kind, PRIMARY_VARIANT)

    def test_revert_does_not_move_when_the_notice_comes(self):
        APP = QApplication.instance()
        APP.processEvents()
        before = self.button('reset').geometry()
        self.apply_language()
        APP.processEvents()
        self.assertTrue(self.shown())
        self.assertEqual(self.button('reset').geometry(), before)
        self.assertLess(before.right(), self.w.restart_pair.geometry().left())

    def test_two_settings_are_counted_and_both_named(self):
        start = self.w.settings[RECORDINGS].value()
        self.w.settings[RECORDINGS].set_value('/tmp/elsewhere')
        self.apply_language()
        self.assertEqual(self.w.restart_notice.text(), '2 項設定需重新啟動')
        labels = [self.w.settings[path].label for path in self.w.pending_restart]
        self.assertEqual(self.w.restart_notice.toolTip(), '\n'.join(f'• {name}' for name in labels))
        self.w.settings[RECORDINGS].set_value(start)

    def test_it_goes_and_comes_as_the_setting_goes_and_comes(self):
        start = self.w.settings[RESTART_KEY].value()
        for _ in range(2):
            self.apply_language()
            self.assertTrue(self.shown())
            self.apply_language(start)
            self.assertFalse(self.shown())

    def test_the_recordings_folder_put_back(self):
        start = self.w.settings[RECORDINGS].value()
        self.w.settings[RECORDINGS].set_value('/tmp/elsewhere')
        self.button('apply').click()
        self.assertEqual(self.w.pending_restart, [RECORDINGS])
        self.w.settings[RECORDINGS].set_value(start)
        self.button('apply').click()
        self.assertFalse(self.shown())

    def test_it_stays_through_other_changes_and_when_nothing_is_left_to_apply(self):
        self.apply_language()
        self.toggle(LIVE_KEY)
        self.button('apply').click()
        self.assertFalse(self.button('apply').isEnabled())
        self.assertTrue(self.shown())

    def test_it_stands_on_every_tab(self):
        self.apply_language()
        self.assertGreater(self.w.tabs.count(), 3)
        for index in range(self.w.tabs.count()):
            if not self.w.tabs.isTabVisible(index):
                continue
            self.w.tabs.setCurrentIndex(index)
            self.assertTrue(self.w.restart_notice.isVisible(), self.w.tabs.tabText(index))
            self.assertTrue(self.w.restart_now_button.isVisible(), self.w.tabs.tabText(index))

    def test_a_window_made_anew_and_one_shown_again_still_know(self):
        start = self.w.settings[RESTART_KEY].value()
        self.apply_language()
        self.w.hide()
        self.w.show()
        self.assertTrue(self.shown())
        other = sw.SettingsWindow()             # the form shows the stored value; the start is older
        self.addCleanup(self.dispose, other)
        self.assertTrue(self.shown(other))
        other.settings[RESTART_KEY].widget.set_value(start)
        other.apply_settings()
        self.assertFalse(self.shown(other))

    def test_the_administrator_switch_is_one_more_entry(self):
        self.w._admin_layer_known(False)        # as at the start
        self.assertFalse(self.shown())
        self.w._admin_layer_known(True)
        self.assertEqual(self.w.pending_restart, [restart_state.ADMIN])
        self.assertEqual(self.w.restart_notice.toolTip(), '• 以系統管理員身分執行')
        self.apply_language()
        self.assertEqual(self.w.restart_notice.text(), '2 項設定需重新啟動')
        self.w._admin_layer_known(False)
        self.assertEqual(self.w.pending_restart, [RESTART_KEY])

    def test_restart_now_writes_nothing_when_all_is_applied(self):
        self.apply_language()
        ConfigManager.save_config.reset_mock()
        self.w.restart_now_button.click()
        self.assertEqual(self.restarts, [1])
        ConfigManager.save_config.assert_not_called()

    def test_every_restart_setting_is_marked_in_the_form(self):
        marked, unmarked = [], []
        for path, setting in self.w.settings.items():
            if config_models.apply_level(path.split('.')) == 'restart':
                marked.append((path, setting.field.badge_text()))
            else:
                unmarked.append((path, setting.field.badge_text()))
        self.assertGreater(len(marked), 3, 'control: restart settings were found')
        self.assertEqual([m for m in marked if m[1] != '需要重新啟動'], [])
        self.assertEqual([u for u in unmarked if u[1] is not None], [])

    def test_the_badge_is_translated(self):
        # (the English source text is what the .ts translates)
        self.assertEqual(sw.translate('settings_window', sw.RESTART_BADGE), '需要重新啟動')


class WhatIsUnapplied(Base):
    def test_closing_after_apply_is_silent(self):
        question = self.ask('keep')
        self.toggle(LIVE_KEY)
        self.button('apply').click()
        self.w.close()
        question.assert_not_called()
        self.assertFalse(self.w.isVisible())

    def test_only_edits_after_the_last_apply_count(self):
        question = self.ask('keep')
        self.toggle(LIVE_KEY)
        self.button('apply').click()
        self.toggle(RELOAD_KEY)                                  # a new edit
        self.w.close()
        question.assert_called_once_with(self.w)
        self.assertTrue(self.w.isVisible())                      # 繼續編輯

    def test_the_title_bar_x_with_unapplied_edits_asks(self):
        question = self.ask('keep')
        self.toggle(LIVE_KEY)
        self.w.close()
        question.assert_called_once_with(self.w)

    def test_apply_and_close_applies_then_closes(self):
        self.ask('apply')
        self.toggle(LIVE_KEY)
        self.w.close()
        ConfigManager.save_config.assert_called_once()
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.applied, [('live', [LIVE_KEY])])

    def test_apply_and_close_with_a_restart_setting_stays_to_show_the_message(self):
        self.ask('apply')
        self.choose_language()
        self.w.close()
        self.assertTrue(self.w.isVisible())
        self.assertFalse(self.w.restart_pair.isHidden())

    def test_apply_and_close_with_an_invalid_field_stays(self):
        self.ask('apply')
        self.toggle(RELOAD_KEY)
        self.w.settings['model_options.api.base_url'].widget.setText('ftp://nope')
        self.w.close()
        ConfigManager.save_config.assert_not_called()
        self.assertTrue(self.w.isVisible())

    def test_discard_reverts_the_edits_and_closes(self):
        self.ask('discard')
        before = self.w.settings[LIVE_KEY].widget.isChecked()
        self.toggle(LIVE_KEY)
        self.w.close()
        ConfigManager.save_config.assert_not_called()
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.w.settings[LIVE_KEY].widget.isChecked(), before)

    def test_discard_after_an_apply_goes_back_to_the_applied_values_not_the_old_ones(self):
        # the file holds what was applied; ConfigManager.reload_config reads it
        saved = {}
        ConfigManager.save_config.side_effect = lambda: saved.update(
            value=ConfigManager.get_config_value('misc', 'print_to_terminal'))
        self.toggle(LIVE_KEY)                                    # True -> False
        self.button('apply').click()

        def reload_applied():
            self._instance_config()['misc']['print_to_terminal'] = saved['value']
        with mock.patch.object(ConfigManager, 'reload_config', reload_applied):
            self.ask('discard')
            self.toggle(LIVE_KEY)                                # edit after the apply
            self.w.close()
        self.assertIs(self.w.settings[LIVE_KEY].widget.isChecked(), False)

    def _instance_config(self):
        return ConfigManager._instance.config

    def test_the_question_is_a_themed_modal_with_three_actions(self):
        shown = []

        def fake_exec(modal):
            shown.append(modal)
            return 0

        with mock.patch.object(sw.Modal, 'exec', fake_exec):
            answer = sw.ask_unapplied(self.w)
        self.assertEqual(answer, 'keep')                         # Esc is the safe answer
        modal = shown[0]
        self.assertEqual(modal.title(), '有尚未套用的修改')
        self.assertEqual([b.text() for b in modal.actions()], ['放棄修改', '繼續編輯', '套用並關閉'])
        self.assertEqual(modal.primary_button().text(), '套用並關閉')

    def test_each_modal_button_gives_its_answer(self):
        for index, expected in ((0, 'discard'), (1, 'keep'), (2, 'apply')):
            def click(modal, index=index):
                modal.actions()[index].click()
            with mock.patch.object(sw.Modal, 'exec', click):
                self.assertEqual(sw.ask_unapplied(self.w), expected)


class Reset(Base):
    def test_reset_goes_back_to_the_saved_values_and_is_clean(self):
        before = self.w.settings[LIVE_KEY].widget.isChecked()
        self.toggle(LIVE_KEY)
        self.button('reset').click()
        self.assertEqual(self.w.settings[LIVE_KEY].widget.isChecked(), before)
        self.assertFalse(self.w.has_unsaved_changes())
        self.assertFalse(self.button('apply').isEnabled())


class TheAppWindow(Base):
    def test_the_status_page_shows_the_new_activation_keys_after_an_apply(self):
        from whispernib.ui.app_window import AppWindow
        window = AppWindow()
        self.addCleanup(self.dispose, window)
        caps = lambda: [label.text() for label in window.status_page.keys.findChildren(QLabel)]  # noqa: E731
        before = caps()
        window.settings['recording_options.activation_key'].widget.set_text('f13')
        ConfigManager.set_config_value('f13', 'recording_options', 'activation_key')
        window.show_activation_keys()
        self.assertNotEqual(caps(), before)
        self.assertEqual(caps(), ['F13'])

    def test_it_has_the_same_action_bar(self):
        from whispernib.ui.app_window import AppWindow
        window = AppWindow()
        self.addCleanup(self.dispose, window)
        self.assertEqual(window.findChild(Button, 'settings_ok_button').text(), '確定')


class UnappliedMarks(Base):
    """#94: a tab with changes Apply would write shows an orange dot, and each such field a
    colour bar; both follow Apply's own rule (has_unsaved_changes) and clear with it."""
    POST_TAB = 'post_processing'
    LIVE_A = 'post_processing.remove_trailing_period'     # apply: live, on the 後處理 tab
    LIVE_B = 'post_processing.add_trailing_space'

    def mark(self, category):
        return self.w.tabs.tab_mark(self.w.tabs.indexOf(self.w.tab_pages[category]))

    def tip(self, category):
        return self.w.tabs.tab_button(self.w.tabs.indexOf(self.w.tab_pages[category])).toolTip()

    def page_of(self, path):
        field = self.w.settings[path].field
        pages = [page for page in self.w.tab_pages.values() if page.isAncestorOf(field)]
        self.assertEqual(len(pages), 1, path)
        return pages[0]

    def test_a_live_change_marks_its_tab_and_field(self):
        self.toggle(self.LIVE_A)
        self.assertEqual(self.mark(self.POST_TAB), theme.ORANGE)
        self.assertEqual(self.w.settings[self.LIVE_A].field.bar_colour(), theme.ORANGE)
        for category in self.w.tab_categories:
            if category != self.POST_TAB:
                self.assertIsNone(self.mark(category), category)
        self.assertIsNone(self.w.settings[self.LIVE_B].field.bar_colour())

    def test_the_dot_sits_on_the_tab_that_shows_the_field(self):
        self.toggle('model_options.use_api')            # apply: reload_backend
        page = self.page_of('model_options.use_api')
        for category, shown in self.w.tab_pages.items():
            self.assertEqual(self.mark(category) == theme.ORANGE, shown is page, category)

    def test_the_tooltip_counts_the_changes_on_the_tab(self):
        self.toggle(self.LIVE_A)
        self.toggle(self.LIVE_B)
        self.assertEqual(self.tip(self.POST_TAB), '有 2 項修改尚未套用')
        self.toggle(self.LIVE_B)
        self.assertEqual(self.tip(self.POST_TAB), '有 1 項修改尚未套用')

    def test_changing_a_value_back_clears_the_dot_and_the_bar(self):
        self.toggle(self.LIVE_A)
        self.toggle(self.LIVE_A)
        self.assertIsNone(self.mark(self.POST_TAB))
        self.assertIsNone(self.w.settings[self.LIVE_A].field.bar_colour())
        self.assertEqual(self.tip(self.POST_TAB), '')

    def test_apply_clears_the_dot_and_the_bars(self):
        self.toggle(self.LIVE_A)
        self.toggle(self.LIVE_B)
        self.button('apply').click()
        self.assertIsNone(self.mark(self.POST_TAB))
        self.assertIsNone(self.w.settings[self.LIVE_A].field.bar_colour())
        self.assertIsNone(self.w.settings[self.LIVE_B].field.bar_colour())

    def test_the_marks_agree_with_the_apply_button(self):
        self.toggle(self.LIVE_A)
        marked = [c for c in self.w.tab_categories if self.mark(c) is not None]
        self.assertEqual(marked, [self.POST_TAB])
        self.assertTrue(self.button('apply').isEnabled())
        self.button('apply').click()
        self.assertEqual([c for c in self.w.tab_categories if self.mark(c) is not None], [])
        self.assertFalse(self.button('apply').isEnabled())


class TheBarDoesNotCrowdTheWindow(Base):
    def test_the_bar_is_inside_the_minimum_window(self):
        self.w.resize(*sw.MINIMUM_SIZE)
        APP.processEvents()
        for name in ('reset', 'apply', 'ok'):
            button = self.button(name)
            corner = button.mapTo(self.w, button.rect().bottomRight())
            self.assertLessEqual(corner.x(), self.w.width(), name)
            self.assertLessEqual(corner.y(), self.w.height(), name)


if __name__ == '__main__':
    unittest.main()
