# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#186: the right-click menu of a record in the correction view, in the 修正 page and in the
floating popup (one CorrectionPanel over one shared CorrectionState):

- 「這段沒有說話」 records a silence label (empty text) and is undone by the same entry;
- 「不要用於訓練」 / 「用於訓練」 takes the record out of training and back; an excluded record
  gets no label of any kind, while its paste still goes out;
- 「刪除這筆的聲音與文字」 asks, then removes the record from both views and from disk.

The deeper file checks (every copy of the text, every exporter) are in
tests/test_training_exclusion.py.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_record_menu
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtGui import QContextMenuEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import simulate, training_exclusion  # noqa: E402
from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.ui import correction_popup as cp  # noqa: E402
from whisperwriter.ui import label_stats  # noqa: E402
from test_correction_popup import WAV_NAMES, FakeStream, make_recordings, read_jsonl  # noqa: E402
from label_writes import workers_done  # noqa: E402
from wait_support import assert_within  # noqa: E402

NEWEST = WAV_NAMES[11]      # the top row (index.tsv is read newest first); has a wav on disk


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.tmp
        self._orig_appdata = os.environ.get('APPDATA')
        os.environ['APPDATA'] = os.path.join(self.tmp, 'appdata')
        make_recordings(self.tmp)
        self._orig_active = cp.active_window_id
        cp.active_window_id = lambda: '0xACTIVE'
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.state = cpn.CorrectionState()
        self.popup = cp.CorrectionPopup(player=AudioPlayer(stream_factory=factory), state=self.state)
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory))
        self.pasted = []
        self.popup.paste_requested.connect(lambda text, target: self.pasted.append(text))
        self.panel.show()
        self.state.reload()
        self.popup.open_popup()
        APP.processEvents()

    def tearDown(self):
        for view in (self.panel, self.popup.panel):
            if view.record_menu is not None:
                view.record_menu.hide()
        self.popup.close()
        self.panel.close()
        self.popup.deleteLater()
        self.panel.deleteLater()
        workers_done()
        cp.active_window_id = self._orig_active
        os.environ.pop(cpn.RECORDINGS_DIR_ENV, None)
        if self._orig_appdata is None:
            os.environ.pop('APPDATA', None)
        else:
            os.environ['APPDATA'] = self._orig_appdata
        self._tmp.cleanup()

    def file(self, name):
        return os.path.join(self.tmp, name)

    def right_click(self, view, row):
        """A right click on list row `row` of `view` (a CorrectionPanel); the menu it opened."""
        rect = view.list.visualItemRect(view.list.item(row))
        event = QContextMenuEvent(QContextMenuEvent.Mouse, rect.center(),
                                  view.list.viewport().mapToGlobal(rect.center()))
        QApplication.sendEvent(view.list.viewport(), event)
        APP.processEvents()
        return view.record_menu

    def entries(self, menu):
        return [a.text() for a in menu.actions() if a.isVisible() and not a.isSeparator()]

    def status(self, view, wav):
        for row in range(view.list.count()):
            if view._entries_wav(row) == wav:
                return view.list.item(row).data(cpn.Qt.UserRole)
        raise AssertionError(f'{wav} is not listed')

    def labels(self):
        return read_jsonl(self.file('corrections.jsonl')) + read_jsonl(
            self.file('corrections-weak.jsonl'))


class TheMenu(Case):
    def test_a_right_click_opens_the_three_entries_on_that_row(self):
        for view in (self.panel, self.popup.panel):
            with self.subTest(view=view):
                menu = self.right_click(view, 2)
                self.assertTrue(menu.isVisible())
                self.assertEqual(self.entries(menu),
                                 ['這段沒有說話', '不要用於訓練', '刪除這筆的聲音與文字'])
                self.assertEqual(view._menu_key, WAV_NAMES[9])
                self.assertEqual(view.list.currentRow(), 2)     # the row clicked is selected
                menu.hide()

    def test_every_entry_has_an_icon(self):
        menu = self.right_click(self.panel, 0)
        for action in menu.actions():
            if action.isVisible() and not action.isSeparator():
                self.assertFalse(action.icon().isNull(), action.text())

    def test_a_source_without_records_to_manage_has_no_menu(self):
        class Plain(cpn.CorrectionSource):
            def reload(self):
                self.historyChanged.emit()
        view = cpn.CorrectionPanel(state=Plain(), pastes=False, shortcuts=False,
                                   player=AudioPlayer(stream_factory=lambda *a: FakeStream(*a)))
        self.addCleanup(view.deleteLater)
        self.assertIsNone(view.record_menu)
        self.assertNotEqual(view.list.contextMenuPolicy(), cpn.Qt.CustomContextMenu)


class ExcludeFromTraining(Case):
    def exclude(self, view, row=0):
        self.right_click(view, row)
        view.exclude_action.trigger()
        workers_done()

    def test_it_is_written_and_shown_in_both_views(self):
        self.exclude(self.panel)
        self.assertEqual(training_exclusion.excluded_wavs(self.tmp), {NEWEST})
        self.assertEqual(self.status(self.panel, NEWEST), 'exclude')
        self.assertEqual(self.status(self.popup.panel, NEWEST), 'exclude')

    def test_an_excluded_record_gets_no_label_but_still_pastes(self):
        self.exclude(self.popup.panel)
        self.popup.list.setCurrentRow(0)
        self.popup.panel._last_submit = 0.0
        self.popup.submit()                                  # Enter: would be weak
        self.popup.panel._last_submit = 0.0
        self.popup.panel.edit.setPlainText('changed text')
        self.popup.submit()                                  # would be an edit
        self.popup.panel._last_submit = 0.0
        self.popup.label_only()                              # 標註: would be accept
        self.assertEqual(self.labels(), [])
        assert_within(self, lambda: len(self.pasted) == 2, 'both pastes')

    def test_the_double_click_re_paste_is_no_weak_label(self):
        # the user's case: a double-click on a row pastes it again, which records a weak label
        self.popup.panel._last_submit = 0.0
        self.popup.list.itemActivated.emit(self.popup.list.item(0))
        self.assertEqual([r['action'] for r in self.labels()], ['weak'])    # control
        os.remove(self.file('corrections-weak.jsonl'))
        self.exclude(self.popup.panel)
        self.popup.panel._last_submit = 0.0
        self.popup.list.itemActivated.emit(self.popup.list.item(0))
        self.assertEqual(self.labels(), [])

    def test_using_it_again_brings_back_its_label(self):
        self.panel.list.setCurrentRow(0)
        self.panel.edit.setPlainText('a correction')
        self.panel.label_only()
        workers_done()
        self.assertEqual(self.status(self.panel, NEWEST), 'edit')
        self.exclude(self.panel)
        self.assertEqual(self.status(self.panel, NEWEST), 'exclude')
        menu = self.right_click(self.panel, 0)
        self.assertEqual(self.entries(menu)[1], '用於訓練')
        self.panel.exclude_action.trigger()
        workers_done()
        self.assertEqual(self.status(self.panel, NEWEST), 'edit')
        self.assertEqual(training_exclusion.excluded_wavs(self.tmp), set())

    def test_it_survives_a_restart(self):
        self.exclude(self.panel)
        fresh = cpn.CorrectionState()
        fresh.reload()
        self.assertTrue(fresh.is_excluded(NEWEST))
        self.assertEqual(fresh.statuses[NEWEST], 'exclude')

    def test_the_label_statistics_do_not_count_it(self):
        self.panel.list.setCurrentRow(0)
        self.panel.edit.setPlainText('a correction')
        self.panel.label_only()
        workers_done()
        self.assertEqual(label_stats.tally(cpn.label_statuses(), lambda w: 1.0).labelled, 1)
        self.exclude(self.panel)
        self.assertEqual(label_stats.tally(cpn.label_statuses(), lambda w: 1.0).labelled, 0)


class NoSpeech(Case):
    def mark(self, view, row=0):
        self.right_click(view, row)
        view.no_speech_action.trigger()
        workers_done()

    def test_it_records_an_empty_label_of_its_own_kind(self):
        self.mark(self.panel)
        (row,) = read_jsonl(self.file('corrections.jsonl'))
        self.assertEqual((row['wav'], row['action'], row['corrected']), (NEWEST, 'silence', ''))
        self.assertTrue(os.path.exists(os.path.join(self.tmp, 'labeled', NEWEST)))  # protected
        self.assertEqual(self.status(self.panel, NEWEST), 'silence')
        self.assertEqual(self.status(self.popup.panel, NEWEST), 'silence')

    def test_the_entry_then_offers_the_undo(self):
        self.mark(self.panel)
        self.assertEqual(self.entries(self.right_click(self.panel, 0))[0], '取消「這段沒有說話」')

    def test_undo_brings_back_the_earlier_strong_label(self):
        self.panel.list.setCurrentRow(0)
        self.panel.edit.setPlainText('an earlier correction')
        self.panel.label_only()
        self.mark(self.panel)
        self.mark(self.panel)       # the same entry, now the undo
        self.assertEqual(self.status(self.panel, NEWEST), 'edit')
        self.assertEqual(cpn.committed_texts([NEWEST]), {NEWEST: 'an earlier correction'})

    def test_undo_without_an_earlier_label_leaves_the_weak_one(self):
        self.popup.panel._last_submit = 0.0
        self.popup.list.itemActivated.emit(self.popup.list.item(0))     # weak
        self.mark(self.panel)
        self.assertEqual(self.status(self.panel, NEWEST), 'silence')
        self.mark(self.panel)
        self.assertEqual(self.status(self.panel, NEWEST), 'weak')
        self.assertEqual(read_jsonl(self.file('corrections.jsonl'))[-1]['action'], 'clear')

    def test_an_excluded_record_cannot_be_marked(self):
        self.right_click(self.panel, 0)
        self.panel.exclude_action.trigger()
        self.right_click(self.panel, 0)
        self.assertFalse(self.panel.no_speech_action.isEnabled())
        self.state.set_no_speech(NEWEST, 'x', True)    # even when asked directly
        workers_done()
        self.assertEqual(read_jsonl(self.file('corrections.jsonl')), [])

    def submit(self, view, verified):
        view._last_submit = 0.0
        view.submit(verified)

    def test_enter_on_an_untouched_mark_keeps_it_and_pastes_nothing(self):
        """#350: as for a segment of a continuous recording. The popup closes, as for an empty box."""
        handed_on = []
        self.popup.panel.submitted.connect(lambda text, _submission: handed_on.append(text))
        self.mark(self.panel)
        for excluded in (False, True):
            if excluded:
                self.state.set_excluded(NEWEST, True)
            for verified in (False, True):
                with self.subTest(excluded=excluded, verified=verified):
                    self.popup.open_popup()
                    self.popup.list.setCurrentRow(0)
                    self.submit(self.popup.panel, verified)
                    self.assertFalse(self.popup.isVisible())
                    self.submit(self.panel, verified)       # the page, which never pastes
                    self.assertEqual([row['action'] for row in self.labels()], ['silence'])
                    self.assertEqual(handed_on, [])

    def test_text_typed_over_the_mark_is_sent(self):
        self.mark(self.panel)
        self.popup.list.setCurrentRow(0)
        self.popup.panel.edit.setPlainText('there was speech')
        self.submit(self.popup.panel, True)
        workers_done()
        self.assertEqual(self.status(self.panel, NEWEST), 'edit')
        assert_within(self, lambda: self.pasted == ['there was speech'], 'the paste')

    def test_an_emptied_box_is_still_not_a_label(self):
        self.panel.list.setCurrentRow(0)
        self.panel.edit.setPlainText('   ')
        self.panel.label_only()
        self.assertEqual(read_jsonl(self.file('corrections.jsonl')), [])


class Delete(Case):
    def test_saying_no_deletes_nothing(self):
        self.panel.ask_delete = lambda: False
        self.right_click(self.panel, 0)
        self.panel.delete_action.trigger()
        self.assertTrue(os.path.exists(self.file(NEWEST)))
        self.assertEqual(self.panel.list.count(), 12)

    def test_saying_yes_removes_it_from_both_views_and_from_disk(self):
        self.popup.panel.ask_delete = lambda: True
        self.right_click(self.popup.panel, 0)
        self.popup.panel.delete_action.trigger()
        APP.processEvents()
        self.assertFalse(os.path.exists(self.file(NEWEST)))
        with open(self.file('index.tsv'), encoding='utf-8') as f:
            self.assertNotIn(NEWEST, f.read())
        for view in (self.panel, self.popup.panel):
            self.assertEqual(view.list.count(), 11)
            self.assertNotIn(NEWEST, [view._entries_wav(r) for r in range(view.list.count())])

    def test_the_confirmation_says_it_cannot_be_undone(self):
        self.assertIn('無法復原', cpn.tr(cpn.DELETE_TEXT))
        self.assertEqual(cpn.tr(cpn.DELETE_TITLE), '刪除這筆紀錄')

    def test_a_sound_that_is_held_open_is_said_and_the_row_stays(self):          # #354
        real, rows = os.remove, self.panel.list.count()

        def held(path, *args, **kwargs):
            if os.path.basename(path) == NEWEST:
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        self.panel.ask_delete = lambda: True
        with mock.patch.object(cpn.error_log, 'report') as report:
            with mock.patch.object(os, 'remove', held):
                self.assertFalse(self.panel.delete_record(NEWEST))
            report.assert_called_once()
            self.assertEqual((type(report.call_args.args[0]), report.call_args.kwargs),
                             (PermissionError, {'stage': 'record-delete'}))
            self.assertEqual(self.panel.list.count(), rows)
            self.assertEqual(self.panel._entries_wav(0), NEWEST)
            self.assertTrue(self.panel.delete_record(NEWEST), 'deleted again by hand')
            report.assert_called_once()
        self.assertFalse(os.path.exists(self.file(NEWEST)))
        self.assertEqual(self.panel.list.count(), rows - 1)

    def test_the_row_of_a_deletion_that_failed_is_edited_as_before(self):       # #354
        views = (self.panel, self.popup.panel)
        for view in views:
            view.list.setCurrentRow(0)
            workers_done()
            self.assertEqual(view.player.source(), self.file(NEWEST), 'control')
        self.panel.edit.setPlainText('typed before')
        self.panel.ask_delete = lambda: True
        with mock.patch.object(cpn.error_log, 'report'), \
                mock.patch.object(cpn.record_delete, 'delete_record', side_effect=PermissionError):
            self.assertFalse(self.panel.delete_record(NEWEST))
        workers_done()
        for view in views:
            self.assertEqual((view.list.currentRow(), view.edit.toPlainText()), (0, 'typed before'))
            self.assertEqual(view.player.source(), self.file(NEWEST))
            self.assertTrue(view.play_button.isEnabled())
        self.panel.edit.setPlainText('typed after')
        self.assertEqual(self.popup.panel.edit.toPlainText(), 'typed after')
        self.panel.list.setCurrentRow(1)
        self.panel.list.setCurrentRow(0)
        self.assertEqual(self.panel.edit.toPlainText(), 'typed after')

    def test_the_words_of_a_deletion_that_failed(self):
        simulate.arm('record-delete')
        self.addCleanup(simulate.disarm)
        self.panel.ask_delete = lambda: True
        with mock.patch.object(cpn.error_log, 'report') as report:
            self.assertFalse(self.panel.delete_record(NEWEST))
        self.assertTrue(os.path.exists(self.file(NEWEST)))
        category, code = cpn.error_log.classify(report.call_args.args[0], report.call_args.kwargs['stage'])
        self.assertEqual((category, cpn.error_log.code_title(code)), ('export', '口述沒有完全刪除'))

    def test_a_draft_of_it_is_forgotten(self):
        self.panel.list.setCurrentRow(0)
        self.panel.edit.setPlainText('an unsent draft')
        self.panel.list.setCurrentRow(1)        # kept as row 0's draft
        self.assertIn(NEWEST, self.state.drafts)
        self.panel.ask_delete = lambda: True
        self.panel.delete_record(NEWEST)
        self.assertNotIn(NEWEST, self.state.drafts)


if __name__ == '__main__':
    unittest.main()
