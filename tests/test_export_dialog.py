# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.export_dialog (#14, plan Task 10): format and range choices, the file name of a range, the
bytes written, and the 4-option rule (four format buttons must fit one row in both languages).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_export_dialog -v
"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QDesktopServices  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language  # noqa: E402
from test_theme import themed  # noqa: E402
from whisperwriter.transcripts import subtitles  # noqa: E402
from whisperwriter.ui import export_dialog  # noqa: E402
from whisperwriter.ui.export_dialog import ExportDialog  # noqa: E402

CUES = [subtitles.Cue(3725.0, 3727.5, '第一句'),
        subtitles.Cue(3728.0, 3731.25, 'Second sentence.'),
        subtitles.Cue(3740.0, 3742.0, '第三句'),
        subtitles.Cue(3750.0, 3752.0, '第四句')]


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.dialogs = []

    def tearDown(self):
        for dialog in self.dialogs:
            dialog.deleteLater()
        self._tmp.cleanup()

    def dialog(self, selected=(), **kwargs):
        dialog = ExportDialog('meeting.mp4', CUES, selected, **kwargs)
        self.dialogs.append(dialog)
        return dialog


class Choices(Case):
    def test_whole_export_each_format_bytes(self):
        for fmt, _label in export_dialog.FORMAT_LABELS:
            with self.subTest(fmt=fmt):
                dialog = self.dialog()
                dialog.set_format(fmt)
                target = os.path.join(self.tmp, f'out.{fmt}')
                self.assertEqual(dialog.write(target), target)
                with open(target, 'rb') as f:
                    data = f.read()
                self.assertEqual(data, subtitles.encode(fmt, CUES))
                self.assertGreater(len(data), 10, 'control: something was written')
                self.assertEqual(dialog.suggested_name(), f'meeting.{fmt}')

    def test_shift_range_export_uses_absolute_times_and_range_name(self):
        dialog = self.dialog(selected=CUES[1:3])
        self.assertFalse(dialog.whole(), 'two selected rows default to the range')
        target = os.path.join(self.tmp, 'range.srt')
        dialog.write(target)
        with open(target, 'rb') as f:
            data = f.read().decode('utf-8-sig')
        self.assertIn('01:02:08,000 --> 01:02:11,250', data)       # absolute, not from 0
        self.assertIn('01:02:20,000 --> 01:02:22,000', data)
        self.assertIn('Second sentence.', data)
        self.assertNotIn('第一句', data)
        self.assertNotIn('第四句', data)
        self.assertEqual(dialog.suggested_name(), 'meeting_010208-010222.srt')
        dialog.set_whole(True)
        self.assertEqual(dialog.suggested_name(), 'meeting.srt')
        self.assertEqual(len(dialog.chosen_cues()), len(CUES))

    def test_txt_range_has_no_times(self):
        dialog = self.dialog(selected=CUES[2:])
        dialog.set_format('txt')
        text = dialog.encoded().decode('utf-8')
        self.assertIn('第三句', text)
        self.assertNotIn('-->', text)
        self.assertNotIn('01:02', text)

    def test_range_option_is_disabled_without_a_selection(self):
        dialog = self.dialog()
        group = dialog.group('range')
        index = group.options().index(export_dialog.SELECTION)
        self.assertFalse(group.buttons[index].isEnabled())
        self.assertTrue(dialog.whole())
        with_selection = self.dialog(selected=CUES[:1])
        index = with_selection.group('range').options().index(export_dialog.SELECTION)
        self.assertTrue(with_selection.group('range').buttons[index].isEnabled())
        self.assertTrue(with_selection.whole(), 'one row is only the list cursor: default is all')
        self.assertIn('(1)', with_selection.group('range').buttons[index].text())

    def test_nothing_to_export_disables_the_export_button(self):
        dialog = ExportDialog('empty.mp4', [], [])
        self.dialogs.append(dialog)
        self.assertFalse(dialog.export_button.isEnabled())


class Writing(Case):
    def test_run_asks_for_a_name_writes_and_never_opens(self):
        dialog = self.dialog(selected=CUES[1:3], start_dir=self.tmp)
        target = os.path.join(self.tmp, 'chosen.vtt')
        dialog.set_format('vtt')
        with mock.patch.object(ExportDialog, 'exec', return_value=QDialog.Accepted), \
                mock.patch.object(QFileDialog, 'getSaveFileName',
                                  return_value=(target, '')) as picker, \
                mock.patch.object(QDesktopServices, 'openUrl',
                                  side_effect=AssertionError('the file must not be opened')):
            self.assertEqual(dialog.run(), target)
        start = picker.call_args.args[2]
        self.assertEqual(start, os.path.join(self.tmp, 'meeting_010208-010222.vtt'))
        with open(target, 'rb') as f:
            self.assertEqual(f.read(), subtitles.encode('vtt', CUES[1:3]))

    def test_cancelling_either_dialog_writes_nothing(self):
        dialog = self.dialog()
        with mock.patch.object(ExportDialog, 'exec', return_value=QDialog.Rejected), \
                mock.patch.object(QFileDialog, 'getSaveFileName') as picker:
            self.assertIsNone(dialog.run())
        picker.assert_not_called()
        target = os.path.join(self.tmp, 'never.srt')
        with mock.patch.object(ExportDialog, 'exec', return_value=QDialog.Accepted), \
                mock.patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.assertIsNone(dialog.run())
        self.assertFalse(os.path.exists(target))
        self.assertEqual(os.listdir(self.tmp), [], 'nothing was written anywhere')

    def test_a_failed_write_tells_the_user(self):
        dialog = self.dialog()
        target = os.path.join(self.tmp, 'no-such-folder', 'x.srt')
        with mock.patch.object(ExportDialog, 'exec', return_value=QDialog.Accepted), \
                mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')), \
                mock.patch.object(export_dialog.Modal, 'message') as message:
            self.assertIsNone(dialog.run())
        message.assert_called_once()


class Logging(Case):
    """Each export ends with one log line on stdout (the windowed build writes it to
    whisperwriter.log); none of the four outcomes carries the transcript's text."""

    def logged(self, dialog, exec_result, save=''):
        out = io.StringIO()
        with mock.patch.object(ExportDialog, 'exec', return_value=exec_result), \
                mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(save, '')), \
                redirect_stdout(out):
            result = dialog.run()
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, f'one line per outcome, got {lines}')
        for cue in CUES:
            self.assertNotIn(cue.text, lines[0], 'no transcript text in the log')
        return result, lines[0]

    def test_options_cancelled_is_logged(self):
        result, line = self.logged(self.dialog(), QDialog.Rejected)
        self.assertIsNone(result)
        self.assertIn('options cancelled', line)

    def test_save_cancelled_is_logged(self):
        result, line = self.logged(self.dialog(), QDialog.Accepted)
        self.assertIsNone(result)
        self.assertIn('save cancelled', line)

    def test_written_is_logged_with_format_path_and_bytes(self):
        dialog = self.dialog()
        dialog.set_format('vtt')
        target = os.path.join(self.tmp, 'out.vtt')
        result, line = self.logged(dialog, QDialog.Accepted, save=target)
        self.assertEqual(result, target)
        self.assertIn('vtt', line)
        self.assertIn(target, line)
        self.assertIn(f'{len(subtitles.encode("vtt", CUES))} bytes', line)

    def test_failed_write_is_logged_with_the_error(self):
        target = os.path.join(self.tmp, 'no-such-folder', 'x.srt')
        with self.assertRaises(OSError) as caught:
            open(target, 'wb')
        with mock.patch.object(export_dialog.Modal, 'message'):
            result, line = self.logged(self.dialog(), QDialog.Accepted, save=target)
        self.assertIsNone(result)
        self.assertIn('failed', line)
        self.assertIn(str(caught.exception), line)


class Hosting(Case):
    def test_the_main_window_is_raised_first_and_owns_the_save_dialog(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        order = []
        host.bring_to_front = mock.Mock(side_effect=lambda: order.append('front'))
        dialog = ExportDialog('meeting.mp4', CUES, parent=host)
        self.dialogs.append(dialog)

        def picker(*_args):
            order.append('save')
            return '', ''
        with mock.patch.object(ExportDialog, 'exec', return_value=QDialog.Accepted), \
                mock.patch.object(QFileDialog, 'getSaveFileName', side_effect=picker) as save:
            dialog.run()
        self.assertEqual(order, ['front', 'save'])
        self.assertIs(save.call_args.args[0], host)


class FourOptionRule(unittest.TestCase):
    """ui-design.md: four fixed options are a button group only when the labels fit ONE row in
    every interface language, measured with the real buttons at the width they get."""

    def setUp(self):
        themed(self)

    def test_the_four_format_buttons_fit_one_row_in_both_languages(self):
        for language in ('zh_TW', 'en'):
            use_language(language)
            self.addCleanup(back_to_source)
            dialog = ExportDialog('meeting.mp4', CUES, CUES[:2])
            self.addCleanup(dialog.deleteLater)
            dialog.show()
            APP.processEvents()
            group = dialog.group('format')
            row = sum(button.sizeHint().width() for button in group.buttons)
            room = dialog.content.width() - 2 * dialog.content_layout.contentsMargins().left()
            with self.subTest(language=language):
                self.assertEqual(len(group.buttons), 4)
                self.assertLessEqual(row, room, f'{row}px of buttons in {room}px')
                self.assertLessEqual(group.sizeHint().width(), room)
                range_group = dialog.group('range')
                self.assertLessEqual(range_group.sizeHint().width(), room)
            dialog.hide()
            back_to_source()


if __name__ == '__main__':
    unittest.main()
