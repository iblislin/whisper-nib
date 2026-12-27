# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.export_toolbox (#103, which replaced the pop-up ExportDialog of #14): format and range
choices, the file name of a range, the bytes written, the subtitle style (text colour, background
colour and opacity, font size) with what each format can express of it, the live preview, the
remembered style, and the #102 behaviour (one log line per outcome, the main window raised before
the save dialog, which it owns).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_export_toolbox -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import json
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

from fomantic_qt.segment import Segment  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QDesktopServices  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language  # noqa: E402
from test_theme import dispose, themed  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib.transcripts import subtitles  # noqa: E402
from whispernib.transcripts.subtitles import Style  # noqa: E402
from whispernib.ui import export_toolbox  # noqa: E402
from whispernib.ui.export_toolbox import ExportToolbox  # noqa: E402

CUES = [subtitles.Cue(3725.0, 3727.5, '第一句'),
        subtitles.Cue(3728.0, 3731.25, 'Second sentence.'),
        subtitles.Cue(3740.0, 3742.0, '第三句'),
        subtitles.Cue(3750.0, 3752.0, '第四句')]


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addCleanup = cls.addClassCleanup
        themed(cls)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.state_file = os.path.join(self.tmp, 'ui-state.json')
        patch = mock.patch.object(export_toolbox.ui_state.app_paths, 'ui_state_path',
                                  return_value=self.state_file)
        patch.start()
        self.addCleanup(patch.stop)
        self.toolboxes = []

    def tearDown(self):
        for box in self.toolboxes:
            box.flush()         # a box never shown has no hideEvent: its pending save timer would
            dispose(box)        # fire during a LATER test, into that test's state file; and a
                                # deleteLater() nothing runs piles up until one test's qWait has
                                # to delete dozens of boxes before its 300 ms timer can fire
        self._tmp.cleanup()

    def toolbox(self, selected=(), cues=CUES, start_dir='', parent=None, show=False):
        box = ExportToolbox(parent)
        self.toolboxes.append(box)
        box.set_source('meeting.mp4', lambda: list(cues), lambda: list(selected), start_dir)
        if show:
            box.show()
            APP.processEvents()
        return box

    def swatch(self, group, colour):
        return group.buttons[group.options().index(colour)]


class Choices(Case):
    def test_it_is_a_segment(self):
        """#460: fomantic-qt's `ui segment`, no frame of our own."""
        box = self.toolbox(show=True)
        self.assertIsInstance(box.segment, Segment)
        self.assertTrue(box.segment.isAncestorOf(box.export_button))
        self.assertEqual(box.styleSheet(), '')

    def test_whole_export_each_format_bytes(self):
        for fmt, _label in export_toolbox.FORMAT_LABELS:
            with self.subTest(fmt=fmt):
                box = self.toolbox()
                box.set_format(fmt)
                target = os.path.join(self.tmp, f'out.{fmt}')
                self.assertEqual(box.write(target), target)
                with open(target, 'rb') as f:
                    data = f.read()
                self.assertEqual(data, subtitles.encode(fmt, CUES))
                self.assertGreater(len(data), 10, 'control: something was written')
                self.assertEqual(box.suggested_name(), f'meeting.{fmt}')

    def test_shift_range_export_uses_absolute_times_and_range_name(self):
        box = self.toolbox(selected=CUES[1:3])
        self.assertFalse(box.whole(), 'two selected rows default to the range')
        target = os.path.join(self.tmp, 'range.srt')
        box.write(target)
        with open(target, 'rb') as f:
            data = f.read().decode('utf-8-sig')
        self.assertIn('01:02:08,000 --> 01:02:11,250', data)       # absolute, not from 0
        self.assertIn('01:02:20,000 --> 01:02:22,000', data)
        self.assertIn('Second sentence.', data)
        self.assertNotIn('第一句', data)
        self.assertNotIn('第四句', data)
        self.assertEqual(box.suggested_name(), 'meeting_010208-010222.srt')
        box.set_whole(True)
        self.assertEqual(box.suggested_name(), 'meeting.srt')
        self.assertEqual(len(box.chosen_cues()), len(CUES))

    def test_txt_range_has_no_times(self):
        box = self.toolbox(selected=CUES[2:])
        box.set_format('txt')
        text = box.encoded().decode('utf-8')
        self.assertIn('第三句', text)
        self.assertNotIn('-->', text)
        self.assertNotIn('01:02', text)

    def test_range_option_is_disabled_without_a_selection(self):
        box = self.toolbox()
        group = box.range_group
        index = group.options().index(export_toolbox.SELECTION)
        self.assertFalse(group.buttons[index].isEnabled())
        self.assertTrue(box.whole())
        with_selection = self.toolbox(selected=CUES[:1])
        index = with_selection.range_group.options().index(export_toolbox.SELECTION)
        self.assertTrue(with_selection.range_group.buttons[index].isEnabled())
        self.assertTrue(with_selection.whole(), 'one row is only the list cursor: default is all')
        self.assertIn('(1)', with_selection.range_group.buttons[index].text())

    def test_the_range_follows_the_selection_as_it_changes(self):
        selected = []
        box = ExportToolbox()
        self.toolboxes.append(box)
        box.set_source('meeting.mp4', lambda: list(CUES), lambda: list(selected))
        index = box.range_group.options().index(export_toolbox.SELECTION)
        button = box.range_group.buttons[index]
        self.assertTrue(box.whole())
        selected[:] = CUES[:3]
        box.refresh()
        self.assertFalse(box.whole(), 'a Shift range switches the range to the selection')
        self.assertIn('(3)', button.text())
        box.set_whole(True)
        selected[:] = CUES[:4]
        box.refresh()
        self.assertTrue(box.whole(), 'a user who chose All is not switched again by a larger range')
        selected[:] = []
        box.set_whole(False)
        box.refresh()
        self.assertTrue(box.whole(), 'no selection is left: the range goes back to All')
        self.assertFalse(button.isEnabled())

    def test_nothing_to_export_disables_the_export_button(self):
        box = self.toolbox(cues=[])
        self.assertFalse(box.export_button.isEnabled())
        full = self.toolbox()
        self.assertTrue(full.export_button.isEnabled())

    def test_the_four_formats_are_offered_in_the_order_of_the_issue(self):
        self.assertEqual(self.toolbox().format_group.options(), ['srt', 'vtt', 'ass', 'txt'])


class Styling(Case):
    def test_the_default_style_is_what_a_new_toolbox_has_and_writes_the_old_bytes(self):
        box = self.toolbox()
        self.assertEqual(box.style(), subtitles.DEFAULT_STYLE)
        for fmt in ('srt', 'vtt', 'ass', 'txt'):
            box.set_format(fmt)
            self.assertEqual(box.encoded(), subtitles.encode(fmt, CUES))

    def test_the_four_controls_set_the_style(self):
        box = self.toolbox()
        box.set_format('ass')       # a greyed control (SRT has no background) does not click
        self.swatch(box.text_swatches, '#FFFF00').click()
        self.swatch(box.background_swatches, '#000080').click()
        box.opacity.setValue(40)
        box.size_group.set_value('large')
        self.assertEqual(box.style(), Style('#FFFF00', '#000080', 40, 'large'))

    def test_set_style_moves_the_controls(self):
        box = self.toolbox()
        box.set_style(Style('#00FFFF', '#404040', 75, 'small'))
        self.assertEqual(box.text_swatches.value(), '#00FFFF')
        self.assertEqual(box.background_swatches.value(), '#404040')
        self.assertEqual(box.opacity.value(), 75)
        self.assertEqual(box.size_group.value(), 'small')

    def test_ass_carries_all_four(self):
        box = self.toolbox()
        box.set_format('ass')
        box.set_style(Style('#FFCC00', '#102030', 50, 'large'))
        # the palette has no #FFCC00; the toolbox takes a style it was given and writes it
        text = box.encoded().decode('utf-8-sig')
        self.assertIn('&H0000CCFF', text)
        self.assertIn('&H80302010', text)
        self.assertIn(',70,&H0000CCFF', text)
        self.assertIn(',3,6,0,2,', text, 'BorderStyle 3 with its padding')

    def test_vtt_writes_a_style_block(self):
        box = self.toolbox()
        box.set_format('vtt')
        self.swatch(box.text_swatches, '#FFFF00').click()
        box.opacity.setValue(50)
        text = box.encoded().decode('utf-8')
        self.assertIn('STYLE\n::cue {', text)
        self.assertIn('color: #FFFF00;', text)
        self.assertIn('background: rgba(0, 0, 0, 0.5);', text)

    def test_srt_writes_the_font_tag_and_nothing_else_of_the_style(self):
        box = self.toolbox()
        box.set_format('srt')
        self.swatch(box.text_swatches, '#FFFF00').click()
        box.opacity.setValue(50)
        box.size_group.set_value('large')
        text = box.encoded().decode('utf-8-sig')
        self.assertIn('<font color="#FFFF00">第一句</font>', text)
        self.assertNotIn('rgba', text)

    def test_txt_ignores_the_style(self):
        box = self.toolbox()
        box.set_format('txt')
        self.swatch(box.text_swatches, '#FFFF00').click()
        self.assertEqual(box.encoded(), subtitles.encode('txt', CUES))

    def test_an_option_a_format_cannot_express_is_disabled_with_the_reason(self):
        box = self.toolbox(show=True)
        controls = lambda: {  # noqa: E731
            'colour': box.text_swatches, 'background': box.background_swatches,
            'opacity': box.opacity, 'size': box.size_group}
        expected = {'ass': (True, True, True, True), 'vtt': (True, True, True, True),
                    'srt': (True, False, False, False), 'txt': (False, False, False, False)}
        for fmt, enabled in expected.items():
            box.set_format(fmt)
            APP.processEvents()
            for (name, widget), want in zip(controls().items(), enabled):
                with self.subTest(fmt=fmt, control=name):
                    self.assertEqual(widget.isEnabled(), want)
                    if not want:
                        self.assertGreater(len(widget.toolTip()), 15,
                                           'a disabled control says why')
        box.set_format('ass')
        for widget in controls().values():
            self.assertTrue(widget.isEnabled(), 'back on a format that carries it')

    def test_a_disabled_control_keeps_its_value(self):
        box = self.toolbox()
        box.set_style(Style('#FFFF00', '#000080', 40, 'large'))
        box.set_format('txt')
        self.assertEqual(box.style(), Style('#FFFF00', '#000080', 40, 'large'))
        box.set_format('vtt')
        self.assertEqual(box.style(), Style('#FFFF00', '#000080', 40, 'large'))

    def test_each_format_says_what_players_do_with_it(self):
        box = self.toolbox()
        hints = {}
        for fmt in ('srt', 'vtt', 'ass', 'txt'):
            box.set_format(fmt)
            hints[fmt] = box.style_hint.text()
        self.assertEqual(len(set(hints.values())), 4, hints)
        self.assertTrue(all(hints.values()), hints)


class Swatches(Case):
    def test_a_click_selects_one_and_the_arrows_move_the_selection(self):
        box = self.toolbox(show=True)
        group = box.text_swatches
        self.assertEqual(group.value(), '#FFFFFF')
        seen = []
        group.valueChanged.connect(seen.append)
        self.swatch(group, '#00FF00').click()
        self.assertEqual((group.value(), seen), ('#00FF00', ['#00FF00']))
        group.setFocus()
        QTest.keyClick(group, Qt.Key_Left)
        self.assertEqual(group.value(), '#00FFFF')
        QTest.keyClick(group, Qt.Key_Home)
        self.assertEqual(group.value(), group.options()[0])
        QTest.keyClick(group, Qt.Key_End)
        self.assertEqual(group.value(), group.options()[-1])

    def test_exactly_one_swatch_is_checked(self):
        box = self.toolbox()
        self.swatch(box.background_swatches, '#FFFFFF').click()
        self.assertEqual([b.isChecked() for b in box.background_swatches.buttons].count(True), 1)

    def test_a_swatch_is_named_for_the_eye_that_cannot_see_it(self):
        box = self.toolbox()
        box.set_format('ass')
        for button in box.text_swatches.buttons + box.background_swatches.buttons:
            self.assertTrue(button.toolTip())
            self.assertEqual(button.accessibleName(), button.toolTip())


class Preview(Case):
    def test_the_preview_shows_the_style_the_format_will_carry(self):
        box = self.toolbox()
        box.set_style(Style('#FFFF00', '#000080', 40, 'large'))
        box.set_format('ass')
        self.assertEqual(box.preview.style(), Style('#FFFF00', '#000080', 40, 'large'))
        box.set_format('srt')
        self.assertEqual(box.preview.style(), Style('#FFFF00', '#000000', 0, 'medium'),
                         'SRT cannot carry the box or the size, so the preview does not draw them')
        box.set_format('txt')
        self.assertEqual(box.preview.style(), subtitles.DEFAULT_STYLE)

    def test_the_preview_follows_each_control_at_once(self):
        box = self.toolbox()
        box.set_format('ass')
        self.swatch(box.text_swatches, '#00FF00').click()
        self.assertEqual(box.preview.style().text_colour, '#00FF00')
        self.swatch(box.background_swatches, '#FFFFFF').click()
        self.assertEqual(box.preview.style().background_colour, '#FFFFFF')
        box.opacity.setValue(65)
        self.assertEqual(box.preview.style().opacity, 65)
        box.size_group.set_value('small')
        self.assertEqual(box.preview.style().size, 'small')

    def test_the_preview_paints_the_text_colour_over_the_background_box(self):
        box = self.toolbox(show=True)
        box.set_format('ass')
        box.set_style(Style('#00FF00', '#FF0000', 100, 'medium'))
        box.set_advanced(True)          # the preview is shown, so it has its place
        box.resize(box.sizeHint())
        APP.processEvents()
        image = box.preview.grab().toImage()
        colours = {image.pixelColor(x, y).name().upper()
                   for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)}
        self.assertIn('#FF0000', colours, 'the opaque background box is drawn')
        self.assertIn('#00FF00', colours, 'the text is drawn in its colour')

    def test_a_translucent_box_blends_with_the_picture_behind_it(self):
        box = self.toolbox(show=True)
        box.set_format('ass')
        box.set_style(Style('#FFFFFF', '#FF0000', 50, 'medium'))
        APP.processEvents()
        image = box.preview.grab().toImage()
        colours = {image.pixelColor(x, y).name().upper()
                   for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)}
        self.assertNotIn('#FF0000', colours, 'half an opacity is not the pure colour')
        self.assertTrue(any(c.startswith('#') and int(c[1:3], 16) > int(c[3:5], 16) + 30
                            for c in colours), 'but a red cast is there')


class Remembering(Case):
    def read(self):
        with open(self.state_file, encoding='utf-8') as f:
            return json.load(f)

    def test_a_changed_style_is_remembered_and_comes_back(self):
        box = self.toolbox()
        box.set_style(Style('#FFFF00', '#000080', 40, 'large'))
        box.flush()
        self.assertEqual(self.read()[export_toolbox.STATE_KEY],
                         {'text_colour': '#FFFF00', 'background_colour': '#000080',
                          'opacity': 40, 'size': 'large'})
        again = self.toolbox()
        self.assertEqual(again.style(), Style('#FFFF00', '#000080', 40, 'large'))
        self.assertEqual(again.opacity.value(), 40)
        self.assertEqual(again.text_swatches.value(), '#FFFF00')

    def test_a_click_is_saved_after_a_short_pause_by_itself(self):
        box = self.toolbox()
        self.swatch(box.text_swatches, '#00FF00').click()
        self.assertFalse(os.path.exists(self.state_file), 'not at once: a slider would write on every tick')
        def saved():
            try:
                return self.read()[export_toolbox.STATE_KEY]['text_colour'] == '#00FF00'
            except (OSError, ValueError, KeyError):    # not written yet, or being written
                return False

        assert_within(self, saved,
                      f'the click to be saved by itself ({export_toolbox.SAVE_DELAY_MS} ms pause)')
        self.assertEqual(self.read()[export_toolbox.STATE_KEY]['text_colour'], '#00FF00')

    def test_hiding_the_toolbox_saves_at_once(self):
        box = self.toolbox(show=True)
        box.opacity.setValue(35)
        box.hide()
        self.assertEqual(self.read()[export_toolbox.STATE_KEY]['opacity'], 35)

    def test_the_other_keys_of_the_file_are_kept(self):
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({'heatmap_metric': 'words'}, f)
        box = self.toolbox()
        box.opacity.setValue(10)
        box.flush()
        saved = self.read()
        self.assertEqual(saved['heatmap_metric'], 'words')
        self.assertEqual(saved[export_toolbox.STATE_KEY]['opacity'], 10)

    def test_a_missing_or_broken_file_or_value_is_the_default(self):
        self.assertEqual(self.toolbox().style(), subtitles.DEFAULT_STYLE)
        for content in ('not json', '[1, 2]', '{"export_style": 5}',
                        '{"export_style": {"opacity": 500, "size": "huge", '
                        '"text_colour": "yellow", "background_colour": "#123456"}}'):
            with self.subTest(content=content):
                with open(self.state_file, 'w', encoding='utf-8') as f:
                    f.write(content)
                style = self.toolbox().style()
                self.assertEqual((style.opacity, style.size, style.text_colour),
                                 (0, 'medium', '#FFFFFF'))

    def test_a_colour_outside_the_palette_is_not_taken_from_the_file(self):
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({export_toolbox.STATE_KEY: {'text_colour': '#123456'}}, f)
        self.assertEqual(self.toolbox().style().text_colour, '#FFFFFF')

    def test_an_unwritable_state_file_never_breaks_the_page(self):
        box = self.toolbox()
        with mock.patch.object(export_toolbox.ui_state.app_paths, 'ui_state_path',
                               return_value=os.path.join(self.tmp, 'no', 'such', '\0')):
            with redirect_stdout(io.StringIO()):
                box.opacity.setValue(20)
                box.flush()
        self.assertEqual(box.style().opacity, 20)


class Writing(Case):
    def test_export_asks_for_a_name_writes_and_never_opens(self):
        box = self.toolbox(selected=CUES[1:3], start_dir=self.tmp)
        target = os.path.join(self.tmp, 'chosen.vtt')
        box.set_format('vtt')
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')) as picker, \
                mock.patch.object(QDesktopServices, 'openUrl',
                                  side_effect=AssertionError('the file must not be opened')):
            self.assertEqual(box.export(), target)
        start = picker.call_args.args[2]
        self.assertEqual(start, os.path.join(self.tmp, 'meeting_010208-010222.vtt'))
        with open(target, 'rb') as f:
            self.assertEqual(f.read(), subtitles.encode('vtt', CUES[1:3]))

    def test_the_style_is_in_the_file_that_is_written(self):
        box = self.toolbox(start_dir=self.tmp)
        box.set_format('ass')
        box.set_style(Style('#00FF00', '#000000', 50, 'medium'))
        target = os.path.join(self.tmp, 'styled.ass')
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')):
            box.export()
        with open(target, 'rb') as f:
            self.assertEqual(f.read(), subtitles.encode('ass', CUES, box.style()))

    def test_the_export_button_asks_the_page_to_export(self):
        box = self.toolbox()
        asked = []
        box.exportRequested.connect(lambda: asked.append(1))
        box.export_button.click()
        self.assertEqual(asked, [1])

    def test_cancelling_the_save_dialog_writes_nothing(self):
        box = self.toolbox()
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.assertIsNone(box.export())
        self.assertEqual(os.listdir(self.tmp), [], 'nothing was written anywhere')

    def test_a_failed_write_tells_the_user(self):
        box = self.toolbox()
        target = os.path.join(self.tmp, 'no-such-folder', 'x.srt')
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')), \
                mock.patch.object(export_toolbox.Modal, 'message') as message:
            self.assertIsNone(box.export())
        message.assert_called_once()


class Logging(Case):
    """Each export ends with one log line on stdout (the windowed build writes it to
    whisperwriter.log); none of the outcomes carries the transcript's text."""

    def logged(self, box, save=''):
        out = io.StringIO()
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(save, '')), \
                redirect_stdout(out):
            result = box.export()
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, f'one line per outcome, got {lines}')
        for cue in CUES:
            self.assertNotIn(cue.text, lines[0], 'no transcript text in the log')
        return result, lines[0]

    def test_save_cancelled_is_logged(self):
        result, line = self.logged(self.toolbox())
        self.assertIsNone(result)
        self.assertIn('save cancelled', line)

    def test_written_is_logged_with_format_path_and_bytes(self):
        box = self.toolbox()
        box.set_format('vtt')
        target = os.path.join(self.tmp, 'out.vtt')
        result, line = self.logged(box, save=target)
        self.assertEqual(result, target)
        self.assertIn('vtt', line)
        self.assertIn(target, line)
        self.assertIn(f'{len(subtitles.encode("vtt", CUES))} bytes', line)

    def test_failed_write_is_logged_with_the_error(self):
        target = os.path.join(self.tmp, 'no-such-folder', 'x.srt')
        with self.assertRaises(OSError) as caught:
            open(target, 'wb')
        with mock.patch.object(export_toolbox.Modal, 'message'):
            result, line = self.logged(self.toolbox(), save=target)
        self.assertIsNone(result)
        self.assertIn('failed', line)
        self.assertIn(str(caught.exception), line)

    def test_the_log_never_carries_the_style_colours_of_a_picture(self):
        box = self.toolbox()
        box.set_format('ass')
        target = os.path.join(self.tmp, 'out.ass')
        _result, line = self.logged(box, save=target)
        self.assertNotIn('&H', line)


class Hosting(Case):
    def test_the_main_window_is_raised_first_and_owns_the_save_dialog(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        order = []
        host.bring_to_front = mock.Mock(side_effect=lambda: order.append('front'))
        box = self.toolbox(parent=host)

        def picker(*_args):
            order.append('save')
            return '', ''
        with mock.patch.object(QFileDialog, 'getSaveFileName', side_effect=picker) as save:
            box.export()
        self.assertEqual(order, ['front', 'save'])
        self.assertIs(save.call_args.args[0], host)


class OpenFolderButton(Case):
    """#122: no notice of an export; an icon-only button joins the export buttons in one
    `ui buttons` group (#123: 「匯出字幕」 and 「匯出音訊」, then the folder button)."""

    def test_the_button_is_in_the_same_group_as_export_and_hidden_until_something_is_exported(self):
        box = self.toolbox(show=True)
        group = box.export_buttons
        self.assertEqual(group.buttons, [box.export_button, box.export_audio_button,
                                         box.open_folder_button])
        for button in group.buttons:
            self.assertIs(button.parentWidget(), group)
        self.assertFalse(box.open_folder_button.isVisible())
        self.assertEqual(box.export_button.corners, (True, False, False, True))
        self.assertEqual(box.export_audio_button.corners, (False, True, True, False),
                         'without the folder button the audio button ends the group')
        box.set_exported(['/x/talk.srt'])
        self.assertTrue(box.open_folder_button.isVisible())
        self.assertEqual(box.export_button.corners, (True, False, False, True))
        self.assertEqual(box.export_audio_button.corners, (False, False, False, False))
        self.assertEqual(box.open_folder_button.corners, (False, True, True, False))
        box.set_exported([])
        self.assertFalse(box.open_folder_button.isVisible())
        self.assertEqual(box.export_audio_button.corners, (False, True, True, False))

    def test_it_is_icon_only_with_a_translated_accessible_name(self):
        box = self.toolbox(show=True)
        button = box.open_folder_button
        self.assertEqual(button.text(), '')
        self.assertEqual(button.icon_name(), 'folder-open')
        self.assertEqual(button.kind, 'primary', 'the colour of 「匯出字幕」')
        self.assertIsNotNone(button.icon_rect())
        use_language('zh_TW')
        try:
            other = self.toolbox()
            self.assertEqual(other.open_folder_button.accessibleName(), '開啟匯出資料夾')
            other.set_exported(['/x/talk.srt'])
            self.assertIn('開啟匯出資料夾', other.open_folder_button.toolTip())
        finally:
            back_to_source()

    def test_the_tooltip_lists_the_folder_and_the_file_names_one_per_line_as_bullets(self):
        box = self.toolbox()
        box.set_exported(['/elsewhere/old.txt', '/x/y/talk.srt', '/x/y/talk.vtt', '/x/y/talk.srt'])
        lines = box.open_folder_button.toolTip().split('\n')
        self.assertEqual(lines[0], 'Open the export folder')
        self.assertEqual(lines[1:], ['/x/y', '• talk.srt', '• talk.vtt'],
                         'the folder of the last file, then the files in it, a name once')

    def test_clicking_it_opens_the_folder_through_the_opener(self):
        opened = []
        box = ExportToolbox(opener=opened.append)
        self.toolboxes.append(box)
        box.set_exported(['/x/y/talk.srt'])
        box.show()
        APP.processEvents()
        box.open_folder_button.click()
        self.assertEqual(opened, ['/x/y/talk.srt'])

    def test_the_default_opener_opens_the_folder_with_the_desktop_services(self):
        target = os.path.join(self.tmp, 'out', 'talk.srt')
        box = self.toolbox()
        box.set_exported([target])
        with mock.patch.object(QDesktopServices, 'openUrl', return_value=True) as open_url:
            box.open_folder_button.click()
        open_url.assert_called_once()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), os.path.dirname(target))

    def test_on_windows_the_file_is_selected_when_it_exists(self):
        path = os.path.join(self.tmp, 'talk.srt')
        self.assertIsNone(export_toolbox.reveal_command(path), 'not Windows here, or no file')
        with open(path, 'wb') as f:
            f.write(b'x')
        with mock.patch.object(export_toolbox.sys, 'platform', 'win32'):
            program, args = export_toolbox.reveal_command(path)
            self.assertEqual(program, 'explorer.exe')
            self.assertEqual(args, ['/select,', os.path.normpath(path)])
            self.assertIsNone(export_toolbox.reveal_command(path + '.gone'))
            with mock.patch.object(export_toolbox.QProcess, 'startDetached',
                                   return_value=True) as start, \
                    mock.patch.object(QDesktopServices, 'openUrl') as open_url:
                self.assertTrue(export_toolbox.open_in_file_manager(path))
            start.assert_called_once_with('explorer.exe', args)
            open_url.assert_not_called()
            with mock.patch.object(export_toolbox.QProcess, 'startDetached',
                                   return_value=False), \
                    mock.patch.object(QDesktopServices, 'openUrl', return_value=True) as open_url:
                self.assertTrue(export_toolbox.open_in_file_manager(path))
            open_url.assert_called_once()

    def test_clearing_the_source_hides_it_again(self):
        box = self.toolbox(show=True)
        box.set_exported(['/x/talk.srt'])
        box.clear_source()
        self.assertFalse(box.open_folder_button.isVisible())
        self.assertEqual(box.exported(), [])

    def test_the_two_buttons_have_one_box_size_in_both_languages(self):
        for language in ('zh_TW', 'en'):
            use_language(language)
            try:
                box = self.toolbox(show=True)
                box.set_exported(['/x/talk.srt'])
                APP.processEvents()
                with self.subTest(language=language):
                    self.assertEqual(box.export_button.height(), box.open_folder_button.height())
            finally:
                back_to_source()


class BottomAlignment(Case):
    """#122: the export buttons (with their group) are level with the BOTTOM of the format and range groups.

    The cause was the flow layout hanging each cell from the top of its line: a cell is a label
    over a control, and the cells differ in height (the empty label of the button's cell, the
    Chinese label of the range's, a Chinese button against a Latin one), so the button sat a few
    pixels above the groups' bottom edge once the three shared a line."""

    def bottoms(self, box):
        controls = {'format': box.format_group, 'range': box.range_group,
                    'export': box.export_buttons}
        cells = {'format': box.format_cell, 'range': box.range_cell, 'export': box.export_cell}
        return ({name: ctl.mapTo(box, QPoint(0, 0)).y() + ctl.height()
                 for name, ctl in controls.items()},
                {name: (cell.y(), cell.y() + cell.height()) for name, cell in cells.items()})

    def check_language(self, language, widths):
        for exported in (False, True):
            box = self.toolbox()
            box.set_exported(['/x/talk.srt'] if exported else [])
            box.show()
            for label, width in widths.items():
                box.resize(width, 600)
                APP.processEvents()
                bottoms, extents = self.bottoms(box)
                names = sorted(bottoms)
                shared = 0
                for i, one in enumerate(names):
                    for other in names[i + 1:]:
                        if (extents[one][0] < extents[other][1]
                                and extents[other][0] < extents[one][1]):   # one line
                            shared += 1
                            with self.subTest(language=language, width=label,
                                              exported=exported, pair=(one, other)):
                                self.assertLessEqual(abs(bottoms[one] - bottoms[other]), 1,
                                                     f'{bottoms}')
                if label == 'wide':
                    with self.subTest(language=language, exported=exported, check='control'):
                        self.assertEqual(shared, 3, 'control: all three cells share a line')
            box.hide()

    def test_the_bottoms_are_equal_within_a_pixel_on_every_line_in_both_languages(self):
        from whispernib.ui import transcripts_view
        from whispernib.ui.window_base import em
        widths = {'narrow': em(transcripts_view.COLUMN_EM), 'medium': em(45), 'wide': em(90)}
        for language in ('zh_TW', 'en'):
            use_language(language)
            try:
                self.check_language(language, widths)
            finally:
                back_to_source()


class AdvancedToggle(Case):
    """#122: the style controls and the preview sit behind a 「進階」 toggle, off by default."""

    def hidden_widgets(self, box):
        """What the toggle shows and hides: the four style cells, the format hint, the preview."""
        return [*box.cells.values(), box.style_hint, box.preview]

    def test_it_is_off_by_default_and_the_style_controls_are_hidden(self):
        box = self.toolbox(show=True)
        self.assertFalse(box.advanced())
        self.assertFalse(box.advanced_toggle.isChecked())
        self.assertEqual(box.advanced_toggle.text(), 'Advanced')
        for widget in self.hidden_widgets(box):
            with self.subTest(widget=type(widget).__name__):
                self.assertFalse(widget.isVisible())

    def test_it_is_the_house_toggle_labelled_in_both_languages_after_the_export_group(self):
        from whispernib.ui.widgets.toggle import Toggle
        box = self.toolbox(show=True)
        self.assertIsInstance(box.advanced_toggle, Toggle)
        self.assertIn('hidden', box.advanced_toggle.toolTip())
        box.resize(1500, 600)
        APP.processEvents()
        self.assertGreater(box.advanced_toggle.mapTo(box, QPoint(0, 0)).x(),
                           box.export_buttons.mapTo(box, QPoint(box.export_buttons.width(), 0)).x())
        use_language('zh_TW')
        try:
            self.assertEqual(self.toolbox().advanced_toggle.text(), '進階')
        finally:
            back_to_source()

    def test_toggling_shows_and_hides_exactly_those_controls(self):
        box = self.toolbox(show=True)
        always = [box.format_group, box.range_group, box.export_button, box.advanced_toggle]
        box.advanced_toggle.click()
        self.assertTrue(box.advanced())
        for widget in self.hidden_widgets(box):
            self.assertTrue(widget.isVisible(), type(widget).__name__)
        for widget in always:
            self.assertTrue(widget.isVisible())
        box.advanced_toggle.click()
        self.assertFalse(box.advanced())
        for widget in self.hidden_widgets(box):
            self.assertFalse(widget.isVisible(), type(widget).__name__)
        for widget in always:
            self.assertTrue(widget.isVisible())

    def test_an_export_uses_the_saved_style_while_the_controls_are_hidden(self):
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({'export_style': Style('#FFFF00', '#000080', 40, 'large').to_mapping()}, f)
        box = self.toolbox(show=True)
        self.assertFalse(box.advanced())
        box.set_format('ass')
        box.set_whole(True)
        self.assertFalse(box.preview.isVisible())
        target = os.path.join(self.tmp, 'hidden.ass')
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')):
            box.export()
        with open(target, 'rb') as f:
            self.assertEqual(f.read(),
                             subtitles.encode('ass', CUES, Style('#FFFF00', '#000080', 40, 'large')))

    def test_the_state_survives_a_restart_and_keeps_the_style(self):
        box = self.toolbox(show=True)
        box.set_style(Style('#00FF00', '#404040', 25, 'small'))
        box.advanced_toggle.click()
        box.flush()
        with open(self.state_file, encoding='utf-8') as f:
            state = json.load(f)
        self.assertIs(state['export_advanced'], True)
        self.assertEqual(state['export_style']['size'], 'small', 'the style key is kept')
        again = self.toolbox(show=True)
        self.assertTrue(again.advanced())
        self.assertTrue(again.preview.isVisible())
        again.advanced_toggle.click()
        third = self.toolbox(show=True)
        self.assertFalse(third.advanced())
        self.assertFalse(third.preview.isVisible())
        with open(self.state_file, encoding='utf-8') as f:
            self.assertIs(json.load(f)['export_advanced'], False)

    def test_a_value_that_is_not_a_boolean_is_off(self):
        for value in ('yes', 1, None, [True]):
            with self.subTest(value=value):
                with open(self.state_file, 'w', encoding='utf-8') as f:
                    json.dump({'export_advanced': value}, f)
                self.assertFalse(export_toolbox.load_advanced())

    def test_toggling_builds_no_widget_and_a_revisit_builds_none(self):
        from whispernib.ui.widgets.widget_lists import all_widgets
        box = self.toolbox(show=True)
        before = set(all_widgets())
        for _ in range(2):
            box.advanced_toggle.click()
            box.advanced_toggle.click()
        box.hide()
        APP.processEvents()
        box.show()
        APP.processEvents()
        self.assertEqual([type(w).__name__ for w in all_widgets() if w not in before], [])

    def test_the_setter_follows_the_toggle_both_ways_and_is_remembered(self):
        box = self.toolbox(show=True)
        box.set_advanced(True)
        self.assertTrue(box.advanced_toggle.isChecked())
        self.assertTrue(box.preview.isVisible())
        box.set_advanced(False)
        self.assertFalse(box.advanced_toggle.isChecked())
        self.assertFalse(export_toolbox.load_advanced())


class AudioExport(Case):
    """#123: 「匯出音訊」 beside 「匯出字幕」; the audio format (WAV, or FLAC) behind 「進階」."""

    def numbered(self, selected_numbers, selected=(), **kwargs):
        box = ExportToolbox()
        self.toolboxes.append(box)
        box.set_source('meeting.mp4', lambda: list(CUES), lambda: list(selected),
                       kwargs.get('start_dir', ''), numbers=lambda: list(selected_numbers))
        return box

    def state(self):
        with open(self.state_file, encoding='utf-8') as f:
            return json.load(f)

    # -- the format ---------------------------------------------------------------------------

    def test_wav_is_the_default_and_flac_the_other_option(self):
        box = self.toolbox()
        self.assertEqual(box.audio_format(), 'wav')
        self.assertEqual(box.audio_group.options(), ['wav', 'flac'])
        self.assertEqual([b.text() for b in box.audio_group.buttons], ['WAV', 'FLAC'])
        self.assertEqual(export_toolbox.load_audio_format(), 'wav', 'no file: WAV')

    def test_flac_is_chosen_in_the_advanced_section_and_remembered(self):
        box = self.toolbox(show=True)
        self.assertFalse(box.audio_group.isVisible(), 'behind 「進階」, which is off')
        box.advanced_toggle.click()
        self.assertTrue(box.audio_group.isVisible())
        self.swatch(box.audio_group, 'flac').click()
        self.assertEqual(box.audio_format(), 'flac')
        self.assertEqual(self.state()[export_toolbox.AUDIO_FORMAT_KEY], 'flac')
        again = self.toolbox()
        self.assertEqual(again.audio_format(), 'flac', 'it comes back with the next toolbox')
        again.set_audio_format('wav')
        self.assertEqual(self.state()[export_toolbox.AUDIO_FORMAT_KEY], 'wav')

    def test_opening_the_toolbox_writes_nothing(self):
        self.toolbox()
        self.assertFalse(os.path.exists(self.state_file))

    def test_a_value_that_is_not_a_format_is_wav_and_the_other_keys_are_kept(self):
        for bad in ('mp3', 3, None, ['flac']):
            with self.subTest(value=bad):
                with open(self.state_file, 'w', encoding='utf-8') as f:
                    json.dump({'export_audio_format': bad, 'export_advanced': True}, f)
                self.assertEqual(self.toolbox().audio_format(), 'wav')
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({'export_advanced': True, 'export_style': {'opacity': 20}}, f)
        box = self.toolbox()
        box.set_audio_format('flac')
        self.assertEqual(self.state()['export_advanced'], True)
        self.assertEqual(self.state()['export_style'], {'opacity': 20})

    def test_the_audio_format_is_used_while_the_section_is_hidden(self):
        with open(self.state_file, 'w', encoding='utf-8') as f:
            json.dump({'export_audio_format': 'flac', 'export_advanced': False}, f)
        box = self.toolbox(show=True)
        self.assertFalse(box.advanced())
        self.assertEqual(box.audio_format(), 'flac')

    def test_each_format_says_what_it_is(self):
        box = self.toolbox()
        self.assertIn('every player', box.audio_hint.text())
        box.set_audio_format('flac')
        self.assertIn('lossless', box.audio_hint.text())

    def test_the_audio_format_sits_in_the_toolbox_that_never_widens_the_column(self):
        from whispernib.ui.window_base import em
        from whispernib.ui import transcripts_view
        for language in ('zh_TW', 'en'):
            use_language(language)
            try:
                box = self.toolbox()
                box.set_advanced(True)
                with self.subTest(language=language):
                    self.assertLessEqual(box.minimumSizeHint().width(),
                                         em(transcripts_view.COLUMN_EM))
                    self.assertLessEqual(box.audio_group.sizeHint().width(),
                                         em(transcripts_view.COLUMN_EM))
            finally:
                back_to_source()

    # -- the buttons --------------------------------------------------------------------------

    def test_the_button_asks_the_page_and_is_named_for_what_it_writes(self):
        box = self.toolbox()
        asked = []
        box.exportAudioRequested.connect(lambda: asked.append(1))
        box.export_audio_button.click()
        self.assertEqual(asked, [1])
        self.assertEqual(box.export_audio_button.text(), 'Export audio')
        self.assertEqual(box.export_button.text(), 'Export subtitles')
        use_language('zh_TW')
        try:
            other = self.toolbox()
            self.assertEqual(other.export_audio_button.text(), '匯出音訊')
            self.assertEqual(other.export_button.text(), '匯出字幕')
        finally:
            back_to_source()

    def test_nothing_to_export_disables_it_like_the_subtitles(self):
        box = self.toolbox(cues=[])
        self.assertFalse(box.export_audio_button.isEnabled())
        self.assertFalse(box.export_button.isEnabled())

    def test_while_an_export_runs_the_button_waits_and_the_progress_row_shows_with_cancel(self):
        box = self.toolbox(show=True)
        self.assertFalse(box.audio_progress_box.isVisible())
        box.set_audio_busy(True)
        APP.processEvents()
        self.assertTrue(box.audio_progress_box.isVisible())
        self.assertFalse(box.export_audio_button.isEnabled(), 'one at a time')
        self.assertTrue(box.export_button.isEnabled(), 'a subtitle export is not held up')
        box.set_audio_progress(3, 12)
        self.assertEqual(box.audio_progress.percent(), 25)
        self.assertIn('3 / 12', box.audio_progress.line())
        cancelled = []
        box.audioCancelRequested.connect(lambda: cancelled.append(1))
        box.audio_cancel_button.click()
        self.assertEqual(cancelled, [1])
        box.set_audio_busy(False)
        APP.processEvents()
        self.assertFalse(box.audio_progress_box.isVisible())
        self.assertTrue(box.export_audio_button.isEnabled())

    def test_a_refresh_while_busy_does_not_enable_the_button_again(self):
        box = self.toolbox()
        box.set_audio_busy(True)
        box.refresh()
        self.assertFalse(box.export_audio_button.isEnabled())

    def test_the_busy_row_is_built_once_and_shown_hidden_never_rebuilt(self):
        from whispernib.ui.widgets.widget_lists import all_widgets
        box = self.toolbox(show=True)
        before = set(all_widgets())
        for _ in range(3):
            box.set_audio_busy(True)
            box.set_audio_progress(1, 3)
            box.set_audio_busy(False)
        APP.processEvents()
        self.assertEqual([type(w).__name__ for w in all_widgets() if w not in before], [])

    # -- the range ----------------------------------------------------------------------------

    def test_all_numbers_the_lines_from_one(self):
        clips = self.toolbox().audio_clips()
        self.assertEqual([c.number for c in clips], [1, 2, 3, 4])
        self.assertEqual([c.start for c in clips], [c.start for c in CUES])
        self.assertEqual([c.end for c in clips], [c.end for c in CUES])
        self.assertEqual([c.text for c in clips], [c.text for c in CUES])

    def test_a_selection_keeps_the_places_of_its_rows_in_the_transcript(self):
        box = self.numbered([2, 3], selected=CUES[1:3])
        self.assertFalse(box.whole())
        clips = box.audio_clips()
        self.assertEqual([c.number for c in clips], [2, 3])
        self.assertEqual([c.text for c in clips], ['Second sentence.', '第三句'])

    def test_one_selected_row_is_one_clip_when_the_range_is_the_selection(self):
        box = self.numbered([3], selected=CUES[2:3])
        box.set_whole(False)
        self.assertEqual([c.number for c in box.audio_clips()], [3])

    def test_without_a_numbers_provider_a_selection_counts_from_one(self):
        box = self.toolbox(selected=CUES[1:3])
        self.assertEqual([c.number for c in box.audio_clips()], [1, 2])

    # -- where it is written ------------------------------------------------------------------

    def test_one_line_asks_for_a_file_named_for_the_media_the_number_and_the_start(self):
        box = self.numbered([3], selected=CUES[2:3], start_dir=self.tmp)
        box.set_whole(False)
        target = os.path.join(self.tmp, 'chosen.wav')
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=(target, '')) as save, \
                mock.patch.object(QFileDialog, 'getExistingDirectory') as folder:
            self.assertEqual(box.ask_audio_target(box.audio_clips()), target)
        folder.assert_not_called()
        self.assertEqual(save.call_args.args[2],
                         os.path.join(self.tmp, 'meeting_0003_01-02-20.000.wav'))
        self.assertIn('*.wav', save.call_args.args[3])

    def test_the_save_filter_follows_the_format_and_a_name_without_a_type_gets_one(self):
        box = self.numbered([3], selected=CUES[2:3])
        box.set_whole(False)
        box.set_audio_format('flac')
        with mock.patch.object(QFileDialog, 'getSaveFileName',
                               return_value=(os.path.join(self.tmp, 'bare'), '')) as save:
            path = box.ask_audio_target(box.audio_clips())
        self.assertEqual(path, os.path.join(self.tmp, 'bare.flac'))
        self.assertEqual(os.path.basename(save.call_args.args[2]), 'meeting_0003_01-02-20.000.flac')
        self.assertIn('*.flac', save.call_args.args[3])

    def test_the_type_we_add_does_not_lead_to_a_file_that_nobody_was_asked_about(self):       # #359
        box = self.numbered([3], selected=CUES[2:3])
        box.set_whole(False)
        theirs = os.path.join(self.tmp, 'bare.wav')
        open(theirs, 'wb').close()
        for chosen, target in (('bare', 'bare (2).wav'), ('bare.wav', 'bare.wav')):
            with self.subTest(chosen), mock.patch.object(
                    QFileDialog, 'getSaveFileName', return_value=(os.path.join(self.tmp, chosen), '')):
                self.assertEqual(box.ask_audio_target(box.audio_clips()), os.path.join(self.tmp, target))

    def test_several_lines_ask_for_a_folder_to_make_the_new_one_in(self):
        box = self.toolbox(start_dir=self.tmp)
        with mock.patch.object(QFileDialog, 'getExistingDirectory', return_value=self.tmp) as pick, \
                mock.patch.object(QFileDialog, 'getSaveFileName') as save:
            self.assertEqual(box.ask_audio_target(box.audio_clips()), self.tmp)
        save.assert_not_called()
        self.assertEqual(pick.call_args.args[2], self.tmp, 'it opens where the recording is')

    def test_cancelling_either_dialog_is_none(self):
        box = self.toolbox()
        with mock.patch.object(QFileDialog, 'getExistingDirectory', return_value=''):
            self.assertIsNone(box.ask_audio_target(box.audio_clips()))
        box = self.numbered([1], selected=CUES[:1])
        box.set_whole(False)
        with mock.patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.assertIsNone(box.ask_audio_target(box.audio_clips()))

    def test_the_main_window_is_raised_first_and_owns_the_dialog(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        order = []
        host.bring_to_front = mock.Mock(side_effect=lambda: order.append('front'))
        box = self.toolbox(parent=host)

        def picker(*_args):
            order.append('pick')
            return ''
        with mock.patch.object(QFileDialog, 'getExistingDirectory', side_effect=picker) as pick:
            box.ask_audio_target(box.audio_clips())
        self.assertEqual(order, ['front', 'pick'])
        self.assertIs(pick.call_args.args[0], host)

    def test_the_new_folder_is_named_for_the_media_in_each_language(self):
        self.assertEqual(self.toolbox().audio_folder_name(), 'meeting audio segments')
        use_language('zh_TW')
        try:
            self.assertEqual(self.toolbox().audio_folder_name(), 'meeting 音訊片段')
        finally:
            back_to_source()

    def test_every_name_it_proposes_is_one_that_windows_takes(self):
        """A recording is named after the program and the time: `14:05`."""
        box = self.toolbox()
        box.set_source('AC/DC "Player" 2026-12-28 14:05', lambda: CUES, lambda: CUES[:1])
        clip = box.audio_clips()[0]
        for name in (box.suggested_name(), box.suggested_audio_name(clip), box.audio_folder_name()):
            with self.subTest(name):
                self.assertIn('14-05', name)
                self.assertEqual([c for c in '<>:"/\\|?*' if c in name], [])
        self.assertTrue(box.audio_folder_name().startswith('AC-DC -Player-'), box.audio_folder_name())


class ManyFilesTip(Case):
    """#123: the folder button's tooltip names the first files of a long list and counts the rest."""

    def test_a_long_export_shows_the_first_files_and_how_many_more(self):
        box = self.toolbox()
        folder = '/x/meeting audio segments'
        box.set_exported([f'{folder}/{i:04d}_00-00-00.000.wav' for i in range(1, 101)]
                         + [f'{folder}/segments.csv'])
        lines = box.open_folder_button.toolTip().split('\n')
        shown = export_toolbox.TIP_FILES
        self.assertEqual(lines[:2], ['Open the export folder', folder])
        self.assertEqual(lines[2:2 + shown],
                         [f'• {i:04d}_00-00-00.000.wav' for i in range(1, shown + 1)])
        self.assertEqual(lines[-1], f'…and {101 - shown} more')
        self.assertEqual(len(lines), 2 + shown + 1)

    def test_a_short_list_is_all_there_with_no_more_line(self):
        box = self.toolbox()
        box.set_exported([f'/x/f/{i}.wav' for i in range(export_toolbox.TIP_FILES)])
        lines = box.open_folder_button.toolTip().split('\n')
        self.assertEqual(len(lines), 2 + export_toolbox.TIP_FILES)
        self.assertFalse(lines[-1].startswith('…'))

    def test_the_count_is_in_zh_tw_too(self):
        use_language('zh_TW')
        try:
            box = self.toolbox()
            box.set_exported([f'/x/f/{i}.wav' for i in range(export_toolbox.TIP_FILES + 3)])
            self.assertEqual(box.open_folder_button.toolTip().split('\n')[-1], '…還有 3 個')
        finally:
            back_to_source()

    def test_a_list_of_thousands_is_still_quick(self):
        import time
        box = self.toolbox()
        paths = [f'/x/f/{i:05d}.wav' for i in range(20000)]
        started = time.monotonic()
        box.set_exported(paths)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertTrue(box.open_folder_button.toolTip().endswith(f'…and {20000 - export_toolbox.TIP_FILES} more'))


class FourOptionRule(unittest.TestCase):
    """ui-design.md: four fixed options are a button group only when the labels fit ONE row in
    every interface language, measured with the real buttons at the width they get. The toolbox is
    a column of `COLUMN_EM` at its narrowest."""

    def setUp(self):
        themed(self)

    def test_the_four_format_buttons_fit_one_row_in_both_languages_at_the_narrowest_column(self):
        from whispernib.ui.window_base import em
        from whispernib.ui import transcripts_view
        for language in ('zh_TW', 'en'):
            use_language(language)
            self.addCleanup(back_to_source)
            box = ExportToolbox()
            self.addCleanup(box.deleteLater)
            box.set_source('meeting.mp4', lambda: list(CUES), lambda: CUES[:2])
            box.resize(em(transcripts_view.COLUMN_EM), 600)
            box.show()
            APP.processEvents()
            group = box.format_group
            row = sum(button.sizeHint().width() for button in group.buttons)
            room = box.width() - 2 * box.layout().contentsMargins().left()
            with self.subTest(language=language):
                self.assertEqual(len(group.buttons), 4)
                self.assertLessEqual(row, room, f'{row}px of buttons in {room}px')
                self.assertLessEqual(group.sizeHint().width(), room)
                self.assertLessEqual(box.range_group.sizeHint().width(), room)
                self.assertLessEqual(box.size_group.sizeHint().width(), room)
            box.hide()
            back_to_source()

    def test_the_toolbox_never_asks_for_more_than_a_column_in_either_language(self):
        """The page's rule is that a column needs COLUMN_EM whatever it holds (the break between
        one and two columns): the toolbox in the detail column must wrap, not widen it."""
        from whispernib.ui.window_base import em
        from whispernib.ui import transcripts_view
        for language in ('zh_TW', 'en'):
            use_language(language)
            self.addCleanup(back_to_source)
            box = ExportToolbox()
            self.addCleanup(box.deleteLater)
            box.set_source('meeting.mp4', lambda: list(CUES), lambda: CUES[:2])
            with self.subTest(language=language):
                self.assertLessEqual(box.minimumSizeHint().width(), em(transcripts_view.COLUMN_EM))
            back_to_source()


if __name__ == '__main__':
    unittest.main()
