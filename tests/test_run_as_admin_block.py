# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「相容性」 at the end of the 「其他」 page (#159, ui/run_as_admin_block.py), and the click on
the elevated-window notice that turns 「以系統管理員身分執行」 on (main.offer_run_as_admin).

What is pinned: the block exists on Windows only, at the end of the Misc page, headed 「相容性」; both toggles are
disabled until the state is read on a worker thread, then follow the registry and the task; the
first toggle writes the RUNASADMIN layer at once and offers 「立即重新啟動」, which reaches the
window's restart signal; the logon toggle is greyed with the reason for a standard account, runs
schtasks on a worker and reports a declined UAC prompt; from source both are greyed with the
reason; a revisit creates no widget; the notice's click asks, writes the layer and offers the
restart. Windows is a fake (tests/test_run_as_admin.py has the registry and the calls).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_as_admin_block -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

from test_run_as_admin import EXE, FakeSystem, FakeWinreg, winerror  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from wait_support import assert_within  # noqa: E402
from fomantic_qt.label import Label  # noqa: E402
from whispernib import restart_state  # noqa: E402
from whispernib import run_as_admin as ra  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader  # noqa: E402
from whispernib.ui import run_as_admin_block as rab  # noqa: E402
from whispernib.ui.stylesheet import ROLE  # noqa: E402
from whispernib.ui.widgets.widget_lists import all_widgets  # noqa: E402


class FakeRun:
    """subprocess.run for `schtasks /Query`: the task exists while `exists` is True."""

    def __init__(self, exists=False):
        self.exists = exists
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, 0 if self.exists else 1)


class TaskSystem(FakeSystem):
    """run_elevated creates or deletes the task in `run` (what schtasks would do), optionally
    waiting for `gate` so a test can look at the block while the UAC prompt is up."""

    def __init__(self, run, gate=None, **kwargs):
        super().__init__(**kwargs)
        self.run, self.gate = run, gate

    def run_elevated(self, exe, params=''):
        if self.gate is not None:
            self.gate.wait(10)
        code = super().run_elevated(exe, params)
        if code == 0:
            self.run.exists = '/Create' in params
        return code


class BlockCase(unittest.TestCase):
    def setUp(self):
        themed(self)

    def block(self, exe=EXE, layer=False, task=False, admin=True, **system_kwargs):
        self.reg = FakeWinreg({EXE: ('~ RUNASADMIN', 1)} if layer else {})
        self.run = FakeRun(task)
        self.system = TaskSystem(self.run, admin=admin, **system_kwargs)
        block = rab.RunAsAdminBlock(exe, self.system, winreg=self.reg, run=self.run,
                                    environ={'USERNAME': 'someone', 'USERDOMAIN': 'PC'})
        self.addCleanup(block.deleteLater)
        return block

    def shown(self, block):
        block.show()
        assert_within(self, lambda: block.state is not None and not block.busy(),
                      'the state read on the worker thread')
        return block


class ReadingTheState(BlockCase):
    def test_disabled_until_the_state_is_known(self):
        block = self.block()
        self.assertFalse(block.layer_toggle.isEnabled())
        self.assertFalse(block.task_toggle.isEnabled())
        self.shown(block)
        self.assertTrue(block.layer_toggle.isEnabled())
        self.assertTrue(block.task_toggle.isEnabled())

    def test_the_toggles_follow_the_registry_and_the_task(self):
        block = self.shown(self.block(layer=True, task=True))
        self.assertTrue(block.layer_toggle.isChecked())
        self.assertTrue(block.task_toggle.isChecked())
        block2 = self.shown(self.block())
        self.assertFalse(block2.layer_toggle.isChecked())
        self.assertFalse(block2.task_toggle.isChecked())

    def test_read_off_the_gui_thread(self):
        threads = []
        block = self.block()
        orig = block.system.is_admin_account
        block.system.is_admin_account = lambda: threads.append(threading.current_thread()) or orig()
        self.shown(block)
        self.assertTrue(threads)
        self.assertIsNot(threads[0], threading.main_thread())

    def test_texts(self):
        block = self.block()
        self.assertEqual(block.layer_toggle.text(), '以系統管理員身分執行')
        self.assertEqual(block.task_toggle.text(), '登入時以最高權限自動啟動（不再詢問）')
        for text in ('UAC', '系統管理員的密碼', '拖進'):
            self.assertIn(text, block.layer_toggle.toolTip())
        self.assertIn('只對系統管理員帳號有用', block.task_toggle.toolTip())


class TheNotesAreTheTooltips(BlockCase):
    """#210: each toggle's note is its tooltip; the block shows no note label of its own."""

    def test_no_note_label_in_the_block(self):
        block = self.block()
        labels = block.findChildren(QLabel)
        self.assertEqual([label for label in labels if label.property(ROLE) == 'field-hint'], [])
        texts = [label.text() for label in labels]
        for note in (rab.RUN_AS_NOTE, rab.LOGON_NOTE):
            folded = rab.tr(note).replace('\n\n', '\n')
            self.assertFalse(any(folded in text for text in texts))

    def test_each_toggle_tooltip_is_its_note(self):
        block = self.shown(self.block(layer=True, task=True))
        self.assertEqual(block.layer_toggle.toolTip(), rab.tr(rab.RUN_AS_NOTE))
        self.assertEqual(block.task_toggle.toolTip(), rab.tr(rab.LOGON_NOTE))

    def test_not_installed_reason_comes_first(self):
        block = self.block(exe=None)
        reason = rab.tr(rab.NOT_INSTALLED)
        self.assertEqual(block.layer_toggle.toolTip(), f'{reason}\n\n{rab.tr(rab.RUN_AS_NOTE)}')
        self.assertEqual(block.task_toggle.toolTip(), f'{reason}\n\n{rab.tr(rab.LOGON_NOTE)}')

    def test_not_admin_reason_comes_first(self):
        block = self.shown(self.block(admin=False))
        self.assertEqual(block.task_toggle.toolTip(),
                         f'{rab.tr(rab.NOT_ADMIN)}\n\n{rab.tr(rab.LOGON_NOTE)}')


class TheLayerToggle(BlockCase):
    def layers(self, block):
        said = []
        block.layerKnown.connect(said.append)
        return said

    def test_on_writes_the_layer_and_says_what_it_is_now(self):
        block = self.shown(self.block())
        said = self.layers(block)
        block.layer_toggle.click()
        self.assertEqual(self.reg.values[EXE], ('~ RUNASADMIN', 1))
        self.assertEqual(said[0], True)
        self.assertTrue(block.message.isHidden())      # #486: no box of its own

    def test_off_removes_it(self):
        block = self.shown(self.block(layer=True))
        said = self.layers(block)
        block.layer_toggle.click()
        self.assertNotIn(EXE, self.reg.values)
        self.assertEqual(said[0], False)

    def test_it_carries_the_label_of_a_setting_that_needs_a_restart(self):
        block = self.block()
        badge = block.findChild(Label, 'run_as_admin_toggle_restart_badge')
        self.assertIsNotNone(badge)
        self.assertEqual(badge.text(), '需要重新啟動')
        self.assertIsNone(block.findChild(Label, 'run_as_admin_logon_toggle_restart_badge'))

    def test_a_failure_to_change_it_is_said_beside_the_switch(self):
        block = self.shown(self.block())
        said = self.layers(block)
        with mock.patch.object(ra, 'set_layer', side_effect=OSError('access is denied')):
            block.layer_toggle.click()
            self.assertFalse(block.message.isHidden())
            self.assertIn('access is denied', block.message.text())
        self.assertNotIn(True, said)
        assert_within(self, lambda: not block.busy() and not block.layer_toggle.isChecked(),
                      'the switch back to what the registry says')

    def test_showing_the_state_writes_nothing(self):
        self.shown(self.block(layer=True))
        self.assertEqual(self.reg.writes, [])


class TheLogonToggle(BlockCase):
    def test_on_creates_the_task_on_a_worker_and_reads_again(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        block = self.shown(self.block(gate=gate))
        block.task_toggle.click()
        self.assertFalse(block.task_toggle.isEnabled())     # while the UAC prompt is up
        self.assertFalse(block.layer_toggle.isEnabled())
        gate.set()
        assert_within(self, lambda: self.run.exists and block.task_toggle.isEnabled()
                      and block.task_toggle.isChecked(), 'the task created and read back')
        self.assertEqual(self.system.calls[0][:2], ('runas', 'schtasks.exe'))

    def test_off_deletes_it(self):
        block = self.shown(self.block(task=True))
        block.task_toggle.click()
        assert_within(self, lambda: not self.run.exists and block.task_toggle.isEnabled(),
                      'the task deleted and read back')
        self.assertFalse(block.task_toggle.isChecked())

    def test_a_declined_prompt_changes_nothing_and_says_so(self):
        block = self.shown(self.block(run_error=winerror(ra.ERROR_CANCELLED)))
        block.task_toggle.click()
        assert_within(self, lambda: not block.message.isHidden() and block.task_toggle.isEnabled(),
                      'the message about the declined prompt')
        self.assertIn('UAC 詢問被拒絕', block.message.text())
        self.assertFalse(block.task_toggle.isChecked())

    def test_the_message_goes_when_the_next_try_works(self):
        """Seen on Windows: No, then Yes; the task was gone, the message of the No stayed (#475)."""
        block = self.shown(self.block(task=True, run_error=winerror(ra.ERROR_CANCELLED)))
        block.task_toggle.click()
        assert_within(self, lambda: not block.message.isHidden() and block.task_toggle.isEnabled(),
                      'the message about the declined prompt')
        self.assertTrue(self.run.exists)
        self.system.run_error = None
        block.task_toggle.click()
        assert_within(self, lambda: not self.run.exists and not block.busy(), 'the task deleted and read back')
        self.assertTrue(block.message.isHidden())

    def test_greyed_with_the_reason_for_a_standard_account(self):
        block = self.shown(self.block(admin=False))
        self.assertFalse(block.task_toggle.isEnabled())
        self.assertIn('一般使用者帳號', block.task_toggle.toolTip())
        self.assertTrue(block.layer_toggle.isEnabled())

    def test_a_task_left_behind_can_still_be_turned_off(self):
        block = self.shown(self.block(admin=False, task=True))
        self.assertTrue(block.task_toggle.isEnabled())


OLD_EXE = r'D:\tools\WhisperNib\WhisperNib.exe'


class SettingsOfAnotherFolder(BlockCase):
    """#475: whoever has a setting turned on can turn it off, wherever the program was then."""

    def moved(self, data='~ RUNASADMIN', present=False, **kwargs):
        block = self.block(**kwargs)
        self.reg.values[OLD_EXE] = (data, 1)
        block.exists = lambda path: present
        return self.shown(block)

    def test_it_is_said_with_the_path_and_can_be_removed(self):
        block = self.moved()
        self.assertFalse(block.leftover_message.isHidden())
        self.assertIn(OLD_EXE, block.leftover_message.text().replace('\u200b', ''))
        self.assertFalse(block.layer_toggle.isChecked(), 'the switch speaks for this program')
        self.assertEqual(self.reg.writes, [])
        self.assertEqual((block.leftover_button.text(), block.leftover_button.variant), ('移除', 'red'))
        block.leftover_button.click()
        self.assertNotIn(OLD_EXE, self.reg.values)
        assert_within(self, lambda: block.leftover_message.isHidden() and not block.busy(), 'read again')

    def test_the_other_layers_of_that_path_stay(self):
        block = self.moved(data='~ WIN8RTM RUNASADMIN')
        block.leftover_button.click()
        self.assertEqual(self.reg.values[OLD_EXE], ('~ WIN8RTM', 1))

    def test_nothing_is_said_without_one(self):
        self.assertTrue(self.shown(self.block(layer=True)).leftover_message.isHidden())
        self.assertTrue(self.moved(present=True).leftover_message.isHidden())

    def test_a_failure_to_remove_it_is_said(self):
        block = self.moved()
        with mock.patch.object(ra, 'set_layer', side_effect=OSError('access is denied')):
            block.leftover_button.click()
        self.assertIn('access is denied', block.message.text())
        assert_within(self, lambda: not block.busy(), 'read again')
        self.assertFalse(block.leftover_message.isHidden())

    def test_a_long_path_does_not_widen_the_page(self):
        short = self.shown(self.block()).minimumSizeHint().width()
        block = self.block()
        self.reg.values['D:\\' + 'a-rather-long-folder\\' * 20 + 'WhisperNib.exe'] = ('RUNASADMIN', 1)
        block.exists = lambda path: False
        self.shown(block)
        self.assertFalse(block.leftover_message.isHidden())
        self.assertLessEqual(block.minimumSizeHint().width(), max(short, 400))

    def test_the_task_of_another_folder_is_turned_off_by_its_name(self):
        block = self.shown(self.block(exe=r'E:\elsewhere\WhisperNib.exe', task=True, admin=False))
        block.task_toggle.click()
        assert_within(self, lambda: not self.run.exists and not block.busy(), 'the task deleted')
        self.assertIn('/Delete /TN "WhisperNib at logon (someone)"', self.system.calls[0][2])


PORTABLE_ZH = '免安裝版不能打開：資料夾移走或刪除後，登入時的工作會留著。'


class ThePortableVersion(BlockCase):
    """#475, way A for the logon task: it cannot be turned on there; off stays possible."""

    def portable(self, **kwargs):
        block = self.block(**kwargs)
        patch = mock.patch.object(ra, 'portable', return_value=True)
        patch.start()
        self.addCleanup(patch.stop)
        return self.shown(block)

    def test_it_cannot_be_turned_on_and_says_why_beside_it(self):
        block = self.portable()
        self.assertFalse(block.task_toggle.isEnabled())
        self.assertTrue(block.portable_message.isVisibleTo(block))
        self.assertEqual(block.portable_message.text(), PORTABLE_ZH)
        self.assertTrue(block.task_toggle.toolTip().startswith(PORTABLE_ZH))
        self.assertFalse(block.risk_message.isVisibleTo(block), 'nothing to turn on')
        self.assertTrue(block.layer_toggle.isEnabled(), 'the other switch is as it was')

    def test_a_task_that_exists_can_be_turned_off_and_then_not_on(self):
        block = self.portable(task=True)        # an administrator: only the portable version stops it
        self.assertTrue(block.task_toggle.isEnabled())
        self.assertTrue(block.risk_message.isVisibleTo(block))
        block.task_toggle.click()
        assert_within(self, lambda: not self.run.exists and not block.busy(), 'the task deleted')
        self.assertFalse(block.task_toggle.isEnabled())
        self.assertFalse(block.task_toggle.isChecked())

    def test_no_task_is_made_even_when_the_switch_is_reached(self):
        block = self.portable()
        block._task_toggled(True)
        self.assertFalse(block.busy())
        self.assertEqual(self.system.calls, [])

    def test_the_installed_program_says_nothing_of_it(self):
        block = self.shown(self.block())
        self.assertTrue(block.portable_message.isHidden())
        self.assertTrue(block.task_toggle.isEnabled())


RISK_ZH = '這個開關有風險：電腦裡如果有惡意程式，它可能藉此取得系統管理員權限。需要時才打開。'
RISK_EN = ('This switch has a risk: malware on this computer could use it to get administrator '
           'rights. Turn it on only when you need it.')


class TheRiskWarning(BlockCase):
    """#445: the logon switch's risk is on the page itself, before the switch is turned on."""

    def check(self, text):
        block = self.shown(self.block())
        self.assertFalse(block.task_toggle.isChecked())
        self.assertTrue(block.risk_message.isVisibleTo(block))
        self.assertEqual(block.risk_message.text(), text)
        self.assertEqual(block.risk_message.variant(), 'warning')
        APP.processEvents()
        # directly under the switch
        self.assertGreaterEqual(block.risk_message.y(), block.task_toggle.geometry().bottom())
        self.assertEqual(self.system.calls, [])
        self.assertEqual(self.reg.writes, [])

    def test_visible_while_the_switch_is_off_zh(self):
        self.check(RISK_ZH)

    def test_visible_while_the_switch_is_off_en(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        self.check(RISK_EN)


class TheRiskWarningFits(unittest.TestCase):
    """At the settings window's smallest width nothing of the warning is cut off or runs over its
    neighbour, in either language."""

    def check(self, text):
        themed(self)
        win = env_window(self, ENVIRONMENTS['win32'])
        win.resize(win.minimumSize())
        win.show()
        self.addCleanup(win.hide)
        win.tabs.setCurrentIndex(win.tabs.indexOf(win.tab_pages['misc']))
        APP.processEvents()
        block, page = win.run_as_admin_block, win.tab_pages['misc']
        risk = block.risk_message
        self.assertTrue(risk.isVisible())
        self.assertEqual(risk.text(), text)
        self.assertGreater(page.viewport().width(), 0)              # control: laid out
        self.assertLessEqual(page.widget().width(), page.viewport().width())
        self.assertGreater(risk.width(), 0)
        self.assertLessEqual(risk.geometry().right(), block.width() - 1)
        self.assertGreaterEqual(risk.height(), risk.heightForWidth(risk.width()))
        self.assertLessEqual(risk.geometry().bottom(), block.height() - 1)
        self.assertFalse(risk.geometry().intersects(block.task_toggle.geometry()))
        self.assertFalse(risk.geometry().intersects(block.layer_toggle.geometry()))
        self.assertGreaterEqual(block.height(), block.layout().minimumSize().height())

    def test_zh(self):
        self.check(RISK_ZH)

    def test_en(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        self.check(RISK_EN)


class FromSource(BlockCase):
    def test_both_greyed_with_the_reason_and_nothing_read(self):
        block = self.block(exe=None)
        block.show()
        self.assertFalse(block.busy())
        self.assertFalse(block.layer_toggle.isEnabled())
        self.assertFalse(block.task_toggle.isEnabled())
        self.assertIn('安裝版', block.layer_toggle.toolTip())
        self.assertEqual(self.run.calls, [])


class InTheSettingsWindow(unittest.TestCase):
    def setUp(self):
        themed(self)

    def test_windows_only_at_the_end_of_the_misc_page(self):
        win = env_window(self, ENVIRONMENTS['win32'])
        self.assertIsNotNone(win.run_as_admin_block)
        layout = win.tab_pages['misc'].widget().layout()
        # the last widget of the page, before its closing spacer; not on Recording options
        widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
        widgets = [w for w in widgets if w is not None]
        self.assertIs(widgets[-1], win.run_as_admin_block)
        recording = win.tab_pages['recording_options'].widget().layout()
        self.assertNotIn(win.run_as_admin_block,
                         [recording.itemAt(i).widget() for i in range(recording.count())])
        self.assertEqual(win.tabs.tabText(win.tabs.indexOf(win.tab_pages['misc'])), '其他')
        # one 「相容性」 header, the page's own section header above the paste key setting (#184);
        # the block under it has none of its own
        self.assertEqual(win.run_as_admin_block.findChildren(DividingHeader), [])
        headers = [w for w in widgets if isinstance(w, DividingHeader)
                   and w.objectName() == 'misc_Compatibility_header']
        self.assertEqual([h.text() for h in headers], ['相容性'])
        names = [w.objectName() for w in widgets]
        self.assertEqual(names[-3:], ['misc_Compatibility_header',
                                      'post_processing_paste_key_hold_ms_field',
                                      'run_as_admin_block'])
        linux = env_window(self, ENVIRONMENTS['linux (all tools)'])
        self.assertIsNone(linux.run_as_admin_block)
        # nothing of the section where it does not exist (#184)
        linux_page = linux.tab_pages['misc'].widget().layout()
        shown = [linux_page.itemAt(i).widget() for i in range(linux_page.count())]
        self.assertNotIn('post_processing_paste_key_hold_ms_field',
                         [w.objectName() for w in shown if w is not None and not w.isHidden()])
        self.assertTrue(all(h.isHidden() for h, _ in linux.sections
                            if h.objectName() == 'misc_Compatibility_header'))

    def fake_block(self, win):
        """The window's section again, with a registry and calls that are fakes."""
        self.reg, self.run = FakeWinreg({}), FakeRun()
        win.build_run_as_admin_block(exe=EXE, system=TaskSystem(self.run), winreg=self.reg, run=self.run)
        block = win.run_as_admin_block
        win.tabs.setCurrentIndex(win.tabs.indexOf(win.tab_pages['misc']))
        win.show()
        self.addCleanup(win.hide)
        assert_within(self, lambda: block.state is not None and not block.busy(), 'the state read')
        return block

    def test_on_off_on_off_the_notice_follows(self):
        win = env_window(self, ENVIRONMENTS['win32'])
        block = self.fake_block(win)
        self.assertEqual(win.pending_restart, [])
        for on in (True, False, True, False):
            assert_within(self, block.layer_toggle.isEnabled, 'the switch is free again')
            block.layer_toggle.click()
            self.assertEqual(block.layer_toggle.isChecked(), on)
            self.assertEqual(win.pending_restart, [restart_state.ADMIN] if on else [])
            self.assertEqual(win.restart_pair.isHidden(), not on)
        assert_within(self, lambda: not block.busy(), 'the last read')
        self.assertEqual(win.pending_restart, [])

    def test_the_layer_of_the_start_is_the_one_noted_there(self):
        from whispernib import main
        win = env_window(self, ENVIRONMENTS['win32'])
        with mock.patch.object(ra, 'installed_exe', return_value=EXE), \
                mock.patch.object(ra, 'layer_set', return_value=True), \
                mock.patch.object(main.sys, 'platform', 'win32'):
            main._note_admin_layer()
        win._admin_layer_known(False)           # turned off since the start
        self.assertEqual(win.pending_restart, [restart_state.ADMIN])
        self.assertFalse(win.restart_pair.isHidden())

    def test_a_revisit_creates_no_widget(self):
        win = env_window(self, ENVIRONMENTS['win32'])
        block = win.run_as_admin_block
        block.show()
        before = len([w for w in all_widgets(APP) if isinstance(w, QWidget)])
        block.hide()
        block.show()
        block.apply_state({'layer': True, 'task': False, 'admin': True})
        after = len([w for w in all_widgets(APP) if isinstance(w, QWidget)])
        self.assertEqual(before, after)


class TheNoticeClick(unittest.TestCase):
    """main.offer_run_as_admin: the elevated-window notice's click handler."""

    def offer(self, answers):
        from whispernib import main
        app = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        self.restarts = []
        app.restart_app = lambda: self.restarts.append(1)
        self.asked = []
        answers = list(answers)

        def ask(parent, title, text, yes=None, no=None, *, rich=False):
            self.assertEqual(rich, '<br>' in text)
            self.asked.append((title, yes))
            return answers.pop(0)
        self.reg = FakeWinreg()
        return app.offer_run_as_admin(exe=EXE, winreg=self.reg, ask=ask)

    def test_yes_writes_the_layer_and_restart_now_restarts(self):
        self.assertTrue(self.offer([True, True]))
        self.assertEqual(self.reg.values[EXE], ('~ RUNASADMIN', 1))
        self.assertEqual(self.asked[0][1], '改用系統管理員身分執行')
        self.assertEqual(self.asked[1][1], '立即重新啟動')
        self.assertEqual(self.restarts, [1])

    def test_later_keeps_running(self):
        self.assertTrue(self.offer([True, False]))
        self.assertEqual(self.restarts, [])
        self.assertIn(EXE, self.reg.values)

    def test_not_now_changes_nothing(self):
        self.assertFalse(self.offer([False]))
        self.assertEqual(self.reg.writes, [])
        self.assertEqual(len(self.asked), 1)


class TheRestart(unittest.TestCase):
    """main._relaunch_windows: the installed program's restart goes through run_as_admin.relaunch,
    with the logon task read from schtasks."""

    def relaunch(self, system, layer=False, task=False):
        from whispernib import main
        reg = FakeWinreg({EXE: ('~ RUNASADMIN', 1)} if layer else {})
        return main._relaunch_windows(['--x'], exe=EXE, system=system, winreg=reg,
                                      run=FakeRun(task))

    def test_elevated_by_the_task_stays_elevated(self):
        system = FakeSystem(elevated=True)
        self.assertTrue(self.relaunch(system, task=True))
        self.assertEqual(system.calls, [('shell', EXE, '--x', 'open')])

    def test_elevated_with_nothing_asking_for_it_drops_it(self):
        system = FakeSystem(elevated=True)
        self.assertTrue(self.relaunch(system))
        self.assertEqual(system.calls, [('unelevated', EXE, '--x')])

    def test_a_failed_start_falls_back(self):
        system = FakeSystem()
        system.shell_execute = lambda *a, **k: (_ for _ in ()).throw(winerror(2))
        self.assertFalse(self.relaunch(system, layer=True))

    def test_without_the_win32_calls_falls_back(self):
        from whispernib import main
        with mock.patch('whispernib.run_as_admin.default_system', return_value=None):
            self.assertFalse(main._relaunch_windows([], exe=EXE))


if __name__ == '__main__':
    unittest.main()
