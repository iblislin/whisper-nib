# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#128: the 「安裝到 Claude Code」 button of Settings > API knows which version of the skill is
installed, offers an update, and can remove it (ui/skill_buttons.py, the flows in
ui/setting_actions.py; the folder logic is tests/test_skill_install.py).

What is pinned: one button group, the left button the state's main action with its version in the
text (install / 「已安裝 0.3.1（最新）」 disabled / 「更新 skill（0.3.0 → 0.3.1）」 / downgrade /
restore of an edited copy), the right one an icon-only red trash button that is there only while a
skill is installed, with its tooltip and accessible name, in English and zh-TW; the state is read
off the GUI thread when the API settings come into view and again after each write, never at
start-up, and until it is known the plain install text shows; the group is built once and a
revisit or a state change creates no widget; the page never asks for more than its viewport at the
minimum width in either language for the longest texts; the themed questions (update, downgrade,
restore, an edited copy that names the files and where the backup goes, remove with its
sentence about the running server, its settings and its keys), the result messages that say where
a backup is and that a running server is not updated; both click handlers look at the folder when
they act, not at what the page showed; a failure leaves the folder, goes through error_log and
says why under the setting; nothing here touches the real ~/.claude.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_settings_skill_manage
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.buttons import Button  # noqa: E402

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from whisperwriter import error_log, simulate, skill_export, skill_install  # noqa: E402
from whisperwriter.ui.widgets.modal import Modal  # noqa: E402
from whisperwriter.ui import setting_actions, skill_buttons  # noqa: E402

WIN = ENVIRONMENTS['win32']
BASE_URL = 'model_options.api.base_url'
MAIN = 'install_server_skill_button'
TRASH = 'remove_server_skill_button'
MANIFEST = skill_install.MANIFEST_NAME


def tree(root):
    found = {}
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, 'rb') as f:
                found[os.path.relpath(path, root).replace(os.sep, '/')] = f.read()
    return found


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class Case(unittest.TestCase):
    language = None

    def setUp(self):
        themed(self)
        if self.language:
            use_language(self.language)
            self.addCleanup(back_to_source)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = os.path.join(self.tmp.name, 'claude-config')
        env = mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.config})
        env.start()
        self.addCleanup(env.stop)
        self.target = os.path.join(self.config, 'skills', 'whisper-server-setup')
        self.backups = os.path.join(self.config, skill_install.BACKUP_DIR)
        version = mock.patch.object(skill_export, 'app_version', return_value='0.3.1')
        self.app_version = version.start()
        self.addCleanup(version.stop)
        self.log = error_log.ErrorLog(os.path.join(self.tmp.name, 'errors.json'))
        log = mock.patch.object(error_log, 'default', return_value=self.log)
        log.start()
        self.addCleanup(log.stop)
        self.addCleanup(simulate.disarm)
        self.window = None

    # the page ------------------------------------------------------------------------------
    def open_page(self, minimum=False, settle=True):
        """A settings window on the API page; the group has read the folder when it returns."""
        self.window = env_window(self, WIN, **{'model_options.use_api': True})
        if minimum:
            self.window.resize(self.window.minimumSize())
        self.window.show()
        self.addCleanup(self.window.hide)
        self.window.tabs.setCurrentIndex(self.window.tab_categories.index('model_options'))
        APP.processEvents()
        self.field = self.window.settings[BASE_URL].field
        self.group = self.field.skill_buttons
        if settle:
            self.settle()
        return self.window

    def settle(self, group=None):
        group = group or self.group
        deadline = time.time() + 10
        while group.busy() and time.time() < deadline:
            APP.processEvents()
            time.sleep(0.005)
        APP.processEvents()
        self.assertFalse(group.busy(), 'the group never finished reading')

    def main(self):
        return self.field.findChild(Button, MAIN)

    def trash(self):
        return self.field.findChild(Button, TRASH)

    def trash_shown(self):
        return not self.trash().isHidden()

    # the folder ----------------------------------------------------------------------------
    def install(self, version='0.3.1'):
        return skill_install.install(version, self.target)

    def edit(self, name='scripts/wn-compose.sh', text='# my own change\n'):
        write(os.path.join(self.target, *name.split('/')), text)

    def backup_names(self):
        return sorted(os.listdir(self.backups)) if os.path.isdir(self.backups) else []

    # the clicks ----------------------------------------------------------------------------
    def click(self, button, confirm=True):
        """Click `button` with the question answered `confirm`; (asked, told, stdout)."""
        out = io.StringIO()
        with mock.patch.object(Modal, 'confirm', return_value=bool(confirm)) as asked, \
                mock.patch.object(Modal, 'message') as told, contextlib.redirect_stdout(out):
            button.click()
            APP.processEvents()
        self.settle()
        return asked, told, out.getvalue()


def T(language, english, chinese):
    return chinese if language == 'zh_TW' else english


class StateTexts:
    """The button group in each state; the two languages subclass it."""

    def expect(self, english, chinese):
        return T(self.language, english, chinese)

    def test_nothing_installed_shows_the_plain_install_text_and_no_trash_button(self):
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.NOT_INSTALLED)
        self.assertEqual(self.main().text(), self.expect('Install for Claude Code', '安裝到 Claude Code'))
        self.assertTrue(self.main().isEnabled())
        self.assertFalse(self.trash_shown())

    def test_an_older_skill_offers_the_update_with_both_versions(self):
        self.install('0.3.0')
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.OLDER)
        self.assertEqual(self.main().text(),
                         self.expect('Update skill (0.3.0 → 0.3.1)', '更新 skill（0.3.0 → 0.3.1）'))
        self.assertTrue(self.main().isEnabled())
        self.assertTrue(self.trash_shown())

    def test_the_same_version_says_so_and_the_main_button_is_disabled(self):
        self.install('0.3.1')
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.CURRENT)
        self.assertEqual(self.main().text(),
                         self.expect('Installed 0.3.1 (up to date)', '已安裝 0.3.1（最新）'))
        self.assertFalse(self.main().isEnabled())
        self.assertTrue(self.trash_shown())
        self.assertIn(self.expect('nothing to update', '不需要更新'), self.main().toolTip())

    def test_a_newer_skill_is_a_downgrade(self):
        self.install('0.3.2')
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.NEWER)
        self.assertEqual(self.main().text(),
                         self.expect('Downgrade skill (0.3.2 → 0.3.1)', '降級 skill（0.3.2 → 0.3.1）'))
        self.assertTrue(self.main().isEnabled())

    def test_release_candidates_are_ordered_by_number_not_text(self):
        self.install('0.3.1-rc.2')
        self.app_version.return_value = '0.3.1-rc.10'
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.OLDER)       # rc.2 < rc.10 (text order says not)
        self.assertEqual(self.main().text(), self.expect('Update skill (0.3.1-rc.2 → 0.3.1-rc.10)',
                                                         '更新 skill（0.3.1-rc.2 → 0.3.1-rc.10）'))

    def test_an_edited_copy_of_this_version_is_offered_a_restore(self):
        self.install('0.3.1')
        self.edit()
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.CURRENT)
        self.assertEqual(self.main().text(), self.expect('Restore skill (0.3.1)', '還原 skill（0.3.1）'))
        self.assertTrue(self.main().isEnabled())
        self.assertIn('1', self.main().toolTip())                       # says how many files

    def test_a_copy_nothing_records_is_an_update_whose_version_is_read_from_skill_md(self):
        self.install('0.3.0')
        os.remove(os.path.join(self.target, MANIFEST))                  # installed by 0.3.1-rc.1 / rc.2
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.UNKNOWN)
        self.assertEqual(self.main().text(),
                         self.expect('Update skill (0.3.0 → 0.3.1)', '更新 skill（0.3.0 → 0.3.1）'))
        self.assertTrue(self.trash_shown())

    def test_a_hand_made_folder_has_an_unknown_version(self):
        write(os.path.join(self.target, 'SKILL.md'), 'mine')
        self.open_page()
        self.assertEqual(self.main().text(),
                         self.expect('Update skill (unknown → 0.3.1)', '更新 skill（未知 → 0.3.1）'))

    def test_a_build_without_a_version_says_dev_build(self):
        self.install(None)
        self.app_version.return_value = None
        self.open_page()
        self.assertEqual(self.group.state(), skill_install.CURRENT)
        self.assertEqual(self.main().text(),
                         self.expect('Installed dev build (up to date)', '已安裝 開發版（最新）'))

    def test_the_trash_button_is_icon_only_red_and_named(self):
        self.install('0.3.1')
        self.open_page()
        trash = self.trash()
        self.assertEqual(trash.text(), '')
        self.assertEqual(trash.icon_name, 'trash')
        self.assertIsNotNone(trash.icon_rect())
        self.assertEqual(trash.kind, 'red')
        word = self.expect('Remove from Claude Code', '從 Claude Code 移除')
        self.assertEqual(trash.toolTip(), word)
        self.assertEqual(trash.accessibleName(), word)

    def test_the_two_buttons_are_one_group_the_trash_on_the_right(self):
        self.install('0.3.1')
        self.open_page()
        self.assertIsInstance(self.group, skill_buttons.SkillButtons)
        self.assertEqual(self.group.buttons, [self.main(), self.trash()])
        self.assertLess(self.main().geometry().left(), self.trash().geometry().left())
        self.assertEqual(self.main().geometry().height(), self.trash().geometry().height())   # one box size

    def test_the_page_never_asks_for_more_than_its_viewport_at_the_minimum_width(self):
        # the longest texts: two release candidates in the button, in every state that shows one
        cases = [('0.3.1-rc.10', '0.3.1-rc.2'), ('0.3.1-rc.2', '0.3.1-rc.10'), ('0.3.1', '0.3.1')]
        for installed, app in cases:
            with self.subTest(installed=installed, app=app):
                self.install(installed)
                self.app_version.return_value = app
                self.open_page(minimum=True)
                page = self.window.tab_pages['model_options']
                self.assertTrue(self.main().isVisible())                # control: laid out
                self.assertTrue(self.trash().isVisible())
                self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                                     page.viewport().width(), self.main().text())
                self.assertLessEqual(self.group.geometry().right(), self.field.width())
                self.window.hide()


class StatesInEnglish(StateTexts, Case):
    language = None


class StatesInChinese(StateTexts, Case):
    language = 'zh_TW'


class TheLongestTextsFit(Case):
    """The wide states in both languages and the page with nothing installed, at the minimum width."""

    def check(self, installed, app):
        if installed is not None:
            self.install(installed)
        self.app_version.return_value = app
        self.open_page(minimum=True)
        page = self.window.tab_pages['model_options']
        self.assertTrue(self.main().isVisible())
        self.assertLessEqual(max(page.widget().width(), page.widget().minimumSizeHint().width()),
                             page.viewport().width(), self.main().text())

    def test_not_installed(self):
        self.check(None, '0.3.1')

    def test_a_downgrade_between_release_candidates(self):
        self.check('0.3.1-rc.10', '0.3.1-rc.2')


class TheLongestTextsFitInChinese(TheLongestTextsFit):
    language = 'zh_TW'


class WhenTheStateIsRead(Case):
    def spy(self):
        """Record the thread of every read of the folder (the control below proves it records)."""
        self.reads = []
        names = ('_load_manifest', '_scan', '_read_installed_version', '_app_hashes')
        for name in names:
            real = getattr(skill_install, name)

            def wrapped(*args, _real=real, _name=name, **kwargs):
                self.reads.append((_name, threading.current_thread() is threading.main_thread()))
                return _real(*args, **kwargs)
            patch = mock.patch.object(skill_install, name, wrapped)
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_spy_does_record_a_read_on_the_gui_thread(self):
        self.install('0.3.0')
        self.spy()
        skill_install.inspect('0.3.1', self.target)
        self.assertTrue(self.reads)
        self.assertTrue(all(on_gui for _name, on_gui in self.reads), self.reads)

    def test_nothing_is_read_while_the_window_is_built(self):
        self.install('0.3.0')
        self.spy()
        window = env_window(self, WIN, **{'model_options.use_api': True})       # built, never shown
        self.assertEqual(self.reads, [])
        self.assertTrue(window.settings[BASE_URL].field.skill_buttons.main_button.isEnabled())
        self.assertEqual(window.settings[BASE_URL].field.skill_buttons.state(), skill_buttons.STATE_UNKNOWN)

    def test_it_is_read_when_the_api_settings_are_shown_and_never_on_the_gui_thread(self):
        self.install('0.3.0')
        self.spy()
        self.open_page()
        self.assertTrue(self.reads, 'the folder was never read')
        self.assertEqual([r for r in self.reads if r[1]], [], 'a read happened on the GUI thread')
        self.assertEqual(self.group.state(), skill_install.OLDER)

    def test_a_revisit_reads_again_and_still_off_the_gui_thread(self):
        self.install('0.3.0')
        self.open_page()
        self.install('0.3.1')                           # changed behind the page's back
        self.spy()
        other = self.window.tab_categories.index('recording_options')
        self.window.tabs.setCurrentIndex(other)
        APP.processEvents()
        self.window.tabs.setCurrentIndex(self.window.tab_categories.index('model_options'))
        APP.processEvents()
        self.settle()
        self.assertTrue(self.reads)
        self.assertEqual([r for r in self.reads if r[1]], [])
        self.assertEqual(self.group.state(), skill_install.CURRENT)         # the page caught up

    def test_until_it_is_known_the_plain_install_text_shows(self):
        self.install('0.3.0')
        release = threading.Event()
        real = skill_install.inspect

        def slow(*args, **kwargs):
            release.wait(10)
            return real(*args, **kwargs)
        with mock.patch.object(skill_install, 'inspect', slow):
            self.open_page(settle=False)
            APP.processEvents()
            self.assertTrue(self.group.busy())
            self.assertEqual(self.group.state(), skill_buttons.STATE_UNKNOWN)
            self.assertEqual(self.main().text(), 'Install for Claude Code')
            self.assertTrue(self.main().isEnabled())
            self.assertFalse(self.trash_shown())
            release.set()
            self.settle()
        self.assertEqual(self.main().text(), 'Update skill (0.3.0 → 0.3.1)')

    def test_a_read_that_fails_leaves_the_plain_text_and_says_so_on_stdout(self):
        self.install('0.3.0')
        out = io.StringIO()
        with mock.patch.object(skill_install, 'inspect', side_effect=ValueError('the skill is damaged')), \
                contextlib.redirect_stdout(out):
            self.open_page()
        self.assertEqual(self.main().text(), 'Install for Claude Code')
        self.assertIn('could not read the installed skill: the skill is damaged', out.getvalue())

    def test_showing_the_page_never_asks_a_question_nor_changes_the_folder(self):
        self.install('0.3.0')
        before = tree(self.target)
        with mock.patch.object(Modal, 'exec') as exec_, mock.patch.object(Modal, 'confirm') as confirm, \
                mock.patch.object(Modal, 'message') as message:
            self.open_page()
        self.assertEqual(self.group.state(), skill_install.OLDER)           # control: an update is on offer
        for fake in (exec_, confirm, message):
            fake.assert_not_called()
        self.assertEqual(tree(self.target), before)
        self.assertEqual(self.backup_names(), [])

    def test_the_worker_emits_on_its_relay_never_on_a_signal_of_the_widget(self):
        emitted_by = []
        self.open_page()
        self.group._relay.ready.connect(lambda _r: emitted_by.append(threading.current_thread()),
                                        Qt.DirectConnection)
        self.group.refresh()
        self.settle()
        self.assertEqual(len(emitted_by), 1)
        self.assertNotEqual(emitted_by[0], threading.main_thread())
        self.assertIsNone(self.group._relay.parent())
        self.assertEqual([n for n in dir(skill_buttons.SkillButtons) if n in ('ready', 'loaded', 'stateRead')], [])

    def test_a_read_that_ends_after_the_group_is_gone_is_dropped(self):
        release, started = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(10)
            return None
        group = skill_buttons.SkillButtons(lambda: None, lambda: None, slow)
        group.refresh()
        deadline = time.time() + 5
        while not started.is_set() and time.time() < deadline:
            APP.processEvents()
        self.assertTrue(started.is_set())
        group.hide()
        group.deleteLater()
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        release.set()
        for thread in threading.enumerate():
            if thread.name == 'skill-inspect':
                thread.join(5)
        for _ in range(5):
            APP.processEvents()                 # no delivery to the deleted widget, no crash


class BuiltOnce(Case):
    def widgets(self):
        return len(self.field.findChildren(QWidget))

    def test_a_revisit_and_every_state_change_create_no_widget(self):
        self.install('0.3.0')
        self.open_page()
        before_count, main, trash = self.widgets(), self.main(), self.trash()
        group_children = len(self.group.findChildren(QWidget))
        steps = [lambda: self.install('0.3.1'),
                 lambda: self.edit(),
                 lambda: skill_install.remove(self.target),
                 lambda: self.install('0.3.2'),
                 lambda: skill_install.remove(self.target)]
        for step in steps:
            step()
            self.window.tabs.setCurrentIndex(self.window.tab_categories.index('recording_options'))
            APP.processEvents()
            self.window.tabs.setCurrentIndex(self.window.tab_categories.index('model_options'))
            APP.processEvents()
            self.settle()
            self.assertEqual(self.widgets(), before_count)
            # a fomantic-qt button has its icon from construction on: the main button is made
            # again, in its place, when the state needs another icon, and not otherwise
            if self.main().icon_name == main.icon_name:
                self.assertIs(self.main(), main)
            main = self.main()
            self.assertIs(self.main(), self.group.main_button)
            self.assertIs(self.trash(), trash)
        self.assertEqual(len(self.group.findChildren(QWidget)), group_children)
        self.assertEqual(self.group.state(), skill_install.NOT_INSTALLED)    # control: the states did change

    def test_the_trash_button_only_hides_and_shows(self):
        self.open_page()
        trash = self.trash()
        self.assertFalse(self.trash_shown())
        self.install('0.3.1')
        self.group.changed()
        self.settle()
        self.assertTrue(self.trash_shown())
        self.assertIs(self.trash(), trash)


class Updating(Case):
    def test_an_unedited_older_copy_is_updated_after_one_question_that_names_both_versions(self):
        self.install('0.3.0')
        self.open_page()
        asked, told, out = self.click(self.main())
        asked.assert_called_once()
        (parent, title, text), kwargs = asked.call_args
        self.assertIs(parent, self.window)
        self.assertEqual((title, kwargs), ('Update the skill', {'yes': 'Update', 'no': 'Cancel'}))
        self.assertIn('0.3.0 → 0.3.1', text)
        self.assertIn(self.target, text)
        self.assertIn('already running is not updated', text)       # the server is not updated by this
        self.assertNotIn('backup', text.lower())                    # nothing is kept: nothing was edited
        self.assertEqual(skill_install.inspect('0.3.1', self.target).state, skill_install.CURRENT)
        self.assertEqual(self.backup_names(), [])
        told.assert_called_once()
        (_parent, title, text), _ = told.call_args
        self.assertEqual(title, 'Skill updated')
        self.assertIn('already running is not updated', text)
        self.assertNotIn('kept in', text)
        self.assertEqual(self.main().text(), 'Installed 0.3.1 (up to date)')   # the page followed
        self.assertFalse(self.main().isEnabled())

    def test_cancelling_changes_nothing(self):
        self.install('0.3.0')
        self.open_page()
        before = tree(self.target)
        asked, told, out = self.click(self.main(), confirm=False)
        asked.assert_called_once()
        told.assert_not_called()
        self.assertEqual(tree(self.target), before)
        self.assertEqual(self.main().text(), 'Update skill (0.3.0 → 0.3.1)')
        self.assertIn('cancelled', out)

    def test_a_downgrade_warns_and_has_its_own_button(self):
        self.install('0.3.2')
        self.open_page()
        asked, told, _ = self.click(self.main())
        (_parent, title, text), kwargs = asked.call_args
        self.assertEqual((title, kwargs), ('Install an older skill?', {'yes': 'Downgrade', 'no': 'Cancel'}))
        self.assertIn('0.3.2', text)
        self.assertIn('downgrade', text)
        self.assertEqual(skill_install.inspect('0.3.1', self.target).state, skill_install.CURRENT)

    def test_an_edited_copy_names_the_files_and_says_where_the_backup_goes(self):
        self.install('0.3.0')
        self.edit()
        write(os.path.join(self.target, 'my-notes.txt'), 'mine')
        os.remove(os.path.join(self.target, 'assets', 'front.nginx.conf'))
        self.open_page()
        asked, told, _ = self.click(self.main())
        (_parent, _title, text), _kwargs = asked.call_args
        self.assertIn('was changed after it was installed', text)
        self.assertIn('• scripts/wn-compose.sh (changed)', text)
        self.assertIn('• assets/front.nginx.conf (deleted)', text)
        self.assertIn('• my-notes.txt (added)', text)
        self.assertIn(self.backups, text)                           # where the old folder goes
        self.assertIn('outside the skills folder', text)
        (_parent, title, result), _ = told.call_args
        self.assertEqual(title, 'Skill updated')
        (name,) = self.backup_names()
        self.assertIn(os.path.join(self.backups, name), result)     # the exact place, once it is known
        self.assertEqual(tree(os.path.join(self.backups, name))['scripts/wn-compose.sh'], b'# my own change\n')
        self.assertNotIn('my-notes.txt', tree(self.target))
        self.assertEqual(os.listdir(os.path.join(self.config, 'skills')), ['whisper-server-setup'])

    def test_a_long_list_of_files_is_cut(self):
        self.install('0.3.0')
        for number in range(12):
            write(os.path.join(self.target, f'extra-{number:02d}.txt'), 'x')
        self.open_page()
        asked, _told, _ = self.click(self.main())
        text = asked.call_args.args[2]
        self.assertEqual(text.count('• '), setting_actions.FILES_SHOWN)
        self.assertIn('… and 4 more', text)

    def test_a_copy_nothing_records_says_so_and_is_kept(self):
        write(os.path.join(self.target, 'SKILL.md'), 'by hand')
        self.open_page()
        asked, told, _ = self.click(self.main())
        text = asked.call_args.args[2]
        self.assertIn('Nothing records which version this copy is', text)
        self.assertIn(self.backups, text)
        (name,) = self.backup_names()
        self.assertEqual(tree(os.path.join(self.backups, name)), {'SKILL.md': b'by hand'})

    def test_an_edited_copy_of_this_version_is_restored_after_its_own_question(self):
        self.install('0.3.1')
        self.edit()
        self.open_page()
        asked, told, _ = self.click(self.main())
        (_parent, title, text), kwargs = asked.call_args
        self.assertEqual((title, kwargs), ('Restore the skill', {'yes': 'Restore', 'no': 'Cancel'}))
        self.assertIn('• scripts/wn-compose.sh (changed)', text)
        self.assertEqual(self.main().text(), 'Installed 0.3.1 (up to date)')
        self.assertEqual(len(self.backup_names()), 1)

    def test_a_link_is_replaced_and_its_target_is_not_touched(self):
        if os.name != 'posix':
            self.skipTest('symlinks need POSIX here')
        checkout = os.path.join(self.tmp.name, 'checkout')
        write(os.path.join(checkout, 'SKILL.md'), 'my checkout')
        before = tree(checkout)
        os.makedirs(os.path.dirname(self.target))
        os.symlink(checkout, self.target)
        self.open_page()
        asked, told, _ = self.click(self.main())
        text = asked.call_args.args[2]
        self.assertIn('link to ' + os.path.realpath(checkout), text)
        self.assertIn('are not touched', text)
        self.assertFalse(os.path.islink(self.target))
        self.assertEqual(tree(checkout), before)
        self.assertEqual(self.backup_names(), [])

    def test_the_click_looks_at_the_folder_now_not_at_what_the_page_showed(self):
        self.install('0.3.0')
        self.open_page()
        self.assertEqual(self.main().text(), 'Update skill (0.3.0 → 0.3.1)')
        self.install('0.3.1')                                       # somebody updated it meanwhile
        asked, told, out = self.click(self.main())
        asked.assert_not_called()
        told.assert_not_called()
        self.assertIn('already up to date', out)
        self.assertEqual(self.main().text(), 'Installed 0.3.1 (up to date)')

    def test_a_copy_edited_after_the_page_looked_is_still_kept(self):
        self.install('0.3.0')
        self.open_page()
        self.edit()                                                 # the page does not know
        asked, told, _ = self.click(self.main())
        self.assertIn('was changed after it was installed', asked.call_args.args[2])
        self.assertEqual(len(self.backup_names()), 1)

    def test_a_fresh_install_asks_nothing_and_says_where(self):
        self.open_page()
        asked, told, _ = self.click(self.main())
        asked.assert_not_called()
        (_parent, title, text), _ = told.call_args
        self.assertEqual(title, 'Skill installed')
        self.assertIn(self.target, text)
        self.assertEqual(self.main().text(), 'Installed 0.3.1 (up to date)')
        self.assertTrue(self.trash_shown())

    def test_a_failed_update_leaves_the_folder_goes_through_the_log_and_says_why(self):
        self.install('0.3.0')
        self.edit()
        self.open_page()
        before = tree(self.target)
        simulate.arm('export')
        asked, told, out = self.click(self.main())
        told.assert_not_called()
        self.assertEqual(tree(self.target), before)
        self.assertEqual(self.backup_names(), [])
        self.assertIn('Not installed: No space left on device', self.field.hint())
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['stage']), ('export', 'export'))
        self.assertEqual(self.main().text(), 'Update skill (0.3.0 → 0.3.1)')   # still what it was

    def test_it_never_writes_into_the_real_dot_claude(self):
        self.install('0.3.0')
        self.open_page()
        self.click(self.main())
        self.click(self.trash())
        real = os.path.join(os.path.expanduser('~'), '.claude')
        self.assertFalse(os.path.exists(real))
        self.assertTrue(os.path.realpath(self.target).startswith(os.path.realpath(self.tmp.name)))


class Removing(Case):
    def test_an_unedited_copy_is_deleted_after_one_question_that_names_the_folder(self):
        self.install('0.3.1')
        self.open_page()
        asked, told, out = self.click(self.trash())
        asked.assert_called_once()
        (parent, title, text), kwargs = asked.call_args
        self.assertIs(parent, self.window)
        self.assertEqual((title, kwargs), ('Remove the skill', {'yes': 'Remove', 'no': 'Cancel'}))
        self.assertIn(self.target, text)
        # a running server, its settings and its keys are not touched, and the text says so
        self.assertIn('A WhisperNib server that is running, its settings and its keys stay as they are', text)
        self.assertNotIn('moved to', text)
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual(self.backup_names(), [])
        self.assertFalse(os.path.exists(self.backups))
        (_parent, title, result), _ = told.call_args
        self.assertEqual(title, 'Skill removed')
        self.assertIn(self.target, result)
        # afterwards the group is back to the plain install, and the trash button has gone
        self.assertEqual(self.main().text(), 'Install for Claude Code')
        self.assertTrue(self.main().isEnabled())
        self.assertFalse(self.trash_shown())

    def test_cancelling_changes_nothing(self):
        self.install('0.3.1')
        self.open_page()
        before = tree(self.target)
        asked, told, out = self.click(self.trash(), confirm=False)
        told.assert_not_called()
        self.assertEqual(tree(self.target), before)
        self.assertTrue(self.trash_shown())
        self.assertIn('remove cancelled', out)

    def test_an_edited_copy_says_so_lists_the_files_and_is_moved_not_deleted(self):
        self.install('0.3.1')
        self.edit()
        write(os.path.join(self.target, 'mine.txt'), 'my notes')
        self.open_page()
        asked, told, _ = self.click(self.trash())
        text = asked.call_args.args[2]
        self.assertIn('• scripts/wn-compose.sh (changed)', text)
        self.assertIn('• mine.txt (added)', text)
        self.assertIn('it is not deleted: it is moved to ' + self.backups, text)
        self.assertIn('stay as they are', text)
        self.assertFalse(os.path.lexists(self.target))
        (name,) = self.backup_names()
        self.assertEqual(tree(os.path.join(self.backups, name))['mine.txt'], b'my notes')
        result = told.call_args.args[2]
        self.assertIn(os.path.join(self.backups, name), result)

    def test_a_copy_nothing_records_is_moved_too(self):
        write(os.path.join(self.target, 'SKILL.md'), 'by hand')
        self.open_page()
        asked, told, _ = self.click(self.trash())
        self.assertIn('Nothing records which version this copy is', asked.call_args.args[2])
        (name,) = self.backup_names()
        self.assertEqual(tree(os.path.join(self.backups, name)), {'SKILL.md': b'by hand'})

    def test_a_link_goes_alone_and_its_target_is_not_touched(self):
        if os.name != 'posix':
            self.skipTest('symlinks need POSIX here')
        checkout = os.path.join(self.tmp.name, 'checkout')
        write(os.path.join(checkout, 'SKILL.md'), 'my checkout')
        before = tree(checkout)
        os.makedirs(os.path.dirname(self.target))
        os.symlink(checkout, self.target)
        self.open_page()
        asked, told, _ = self.click(self.trash())
        text = asked.call_args.args[2]
        self.assertIn('Only the link is removed', text)
        self.assertIn(os.path.realpath(checkout), text)
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual(tree(checkout), before)
        self.assertEqual(self.backup_names(), [])
        self.assertIn('Removed the link', told.call_args.args[2])

    def test_the_click_looks_at_the_folder_now_an_edit_made_after_the_page_looked_keeps_it(self):
        self.install('0.3.1')
        self.open_page()
        self.assertTrue(self.trash_shown())
        self.edit()                                             # the page still shows an unedited copy
        asked, told, _ = self.click(self.trash())
        self.assertIn('it is not deleted: it is moved to', asked.call_args.args[2])
        (name,) = self.backup_names()
        self.assertEqual(tree(os.path.join(self.backups, name))['scripts/wn-compose.sh'], b'# my own change\n')

    def test_a_folder_that_is_already_gone_is_said_not_failed(self):
        self.install('0.3.1')
        self.open_page()
        skill_install.remove(self.target)                       # removed by hand meanwhile
        asked, told, _ = self.click(self.trash())
        asked.assert_not_called()
        self.assertIn('There was nothing to remove', told.call_args.args[2])
        self.assertEqual(self.main().text(), 'Install for Claude Code')
        self.assertEqual(self.log.entries(), [])

    def test_a_failure_leaves_the_folder_goes_through_the_log_and_says_why_in_plain_words(self):
        self.install('0.3.1')
        self.open_page()
        before = tree(self.target)
        simulate.arm('skill-remove')
        asked, told, out = self.click(self.trash())
        told.assert_not_called()                                # no success message
        self.assertEqual(tree(self.target), before)
        hint = self.field.hint()
        self.assertTrue(hint.startswith('Not removed: '), hint)
        self.assertIn('in use or protected', hint)              # a PermissionError gets the plain sentence
        self.assertNotIn('Traceback', hint)
        (entry,) = self.log.entries()
        self.assertEqual((entry['category'], entry['code'], entry['stage']),
                         ('export', 'skill-not-removed', 'skill-remove'))
        self.assertEqual(entry['error_type'], 'SimulatedError')
        self.assertIn('failed', out)
        self.assertEqual(self.main().text(), 'Installed 0.3.1 (up to date)')   # the folder is still there
        self.assertTrue(self.trash_shown())

    def test_a_real_permission_error_is_told_the_same_way(self):
        self.install('0.3.1')
        self.open_page()
        error = PermissionError(13, 'Access is denied', self.target)
        with mock.patch.object(skill_install, 'remove', side_effect=error):
            self.click(self.trash())
        self.assertIn('Not removed: Access is denied: ' + self.target, self.field.hint())
        self.assertIn('in use or protected', self.field.hint())
        (entry,) = self.log.entries()
        self.assertEqual((entry['error_type'], entry['code']), ('PermissionError', 'skill-not-removed'))

    def test_a_failure_of_the_move_keeps_an_edited_folder_whole(self):
        self.install('0.3.1')
        self.edit()
        self.open_page()
        before = tree(self.target)
        with mock.patch.object(skill_install.os, 'rename', side_effect=PermissionError(13, 'Access is denied')):
            self.click(self.trash())
        self.assertEqual(tree(self.target), before)
        self.assertFalse(os.path.exists(self.backups))
        self.assertIn('Not removed: Access is denied', self.field.hint())

    def test_a_success_after_a_failure_takes_the_reason_away(self):
        self.install('0.3.1')
        self.open_page()
        simulate.arm('skill-remove')
        self.click(self.trash())
        self.assertTrue(self.field.hint())                      # control: the reason is shown
        self.click(self.trash())
        self.assertEqual(self.field.hint(), '')
        self.assertFalse(os.path.lexists(self.target))

    def test_removing_works_when_the_apps_own_skill_cannot_be_read(self):
        self.install('0.3.1')
        self.open_page()
        with mock.patch.object(skill_export, 'skill_contents', side_effect=ValueError('damaged')):
            self.click(self.trash())
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual(self.log.entries(), [])


class RemovingInChinese(Case):
    language = 'zh_TW'

    def test_the_question_says_that_the_server_its_settings_and_its_keys_stay(self):
        self.install('0.3.1')
        self.open_page()
        asked, told, _ = self.click(self.trash())
        (_parent, title, text), kwargs = asked.call_args
        self.assertEqual((title, kwargs), ('移除 skill', {'yes': '移除', 'no': '取消'}))
        self.assertIn(self.target, text)
        self.assertIn('執行中的 WhisperNib 伺服器、它的設定與金鑰都不受影響', text)
        self.assertEqual(told.call_args.args[1], '已移除 skill')

    def test_an_edited_copy_says_where_it_goes(self):
        self.install('0.3.1')
        self.edit()
        self.open_page()
        asked, _told, _ = self.click(self.trash())
        text = asked.call_args.args[2]
        self.assertIn('• scripts/wn-compose.sh (已修改)', text)
        self.assertIn('不會被刪除，而是移到 ' + self.backups, text)

    def test_the_failure_is_in_plain_chinese(self):
        self.install('0.3.1')
        self.open_page()
        simulate.arm('skill-remove')
        self.click(self.trash())
        self.assertTrue(self.field.hint().startswith('沒有移除：'), self.field.hint())
        self.assertIn('正在使用中，或受到保護', self.field.hint())


class UpdatingInChinese(Case):
    language = 'zh_TW'

    def test_the_questions_and_results_are_in_chinese(self):
        self.install('0.3.0')
        self.edit()
        self.open_page()
        asked, told, _ = self.click(self.main())
        (_parent, title, text), kwargs = asked.call_args
        self.assertEqual((title, kwargs), ('更新 skill', {'yes': '更新', 'no': '取消'}))
        self.assertIn('0.3.0 → 0.3.1', text)
        self.assertIn('這份 skill 在安裝之後被改過', text)
        self.assertIn('• scripts/wn-compose.sh (已修改)', text)
        self.assertIn('已經在執行的 WhisperNib 伺服器不會因此更新', text)
        (_parent, title, result), _ = told.call_args
        self.assertEqual(title, '已更新 skill')
        self.assertIn('已經在執行的 WhisperNib 伺服器不會因此更新', result)
        self.assertIn('舊的那份留在 ', result)

    def test_a_downgrade_is_in_chinese(self):
        self.install('0.3.2')
        self.open_page()
        asked, _told, _ = self.click(self.main())
        (_parent, title, text), kwargs = asked.call_args
        self.assertEqual((title, kwargs), ('要安裝較舊的 skill 嗎？', {'yes': '降級', 'no': '取消'}))
        self.assertIn('這是降級', text)


class TheModalsAreThemed(Case):
    def test_the_question_and_the_result_are_the_themed_modal_not_a_native_box(self):
        self.install('0.3.0')
        self.open_page()
        with mock.patch.object(Modal, 'exec', return_value=QDialog.Accepted) as shown:
            self.main().click()
            APP.processEvents()
        self.assertEqual(shown.call_count, 2)                   # the question, then the result
        self.settle()
        with mock.patch.object(Modal, 'exec', return_value=QDialog.Accepted) as shown:
            self.trash().click()
            APP.processEvents()
        self.assertEqual(shown.call_count, 2)


if __name__ == '__main__':
    unittest.main()
