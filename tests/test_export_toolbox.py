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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QDesktopServices  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from i18n_support import back_to_source, use_language  # noqa: E402
from test_theme import themed  # noqa: E402
from whisperwriter.transcripts import subtitles  # noqa: E402
from whisperwriter.transcripts.subtitles import Style  # noqa: E402
from whisperwriter.ui import export_toolbox  # noqa: E402
from whisperwriter.ui.export_toolbox import ExportToolbox  # noqa: E402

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
        patch = mock.patch.object(export_toolbox.app_paths, 'ui_state_path',
                                  return_value=self.state_file)
        patch.start()
        self.addCleanup(patch.stop)
        self.toolboxes = []

    def tearDown(self):
        for box in self.toolboxes:
            box.hide()
            box.deleteLater()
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
        QTest.qWait(export_toolbox.SAVE_DELAY_MS + 200)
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
        with mock.patch.object(export_toolbox.app_paths, 'ui_state_path',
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


class FourOptionRule(unittest.TestCase):
    """ui-design.md: four fixed options are a button group only when the labels fit ONE row in
    every interface language, measured with the real buttons at the width they get. The toolbox is
    a column of `COLUMN_EM` at its narrowest."""

    def setUp(self):
        themed(self)

    def test_the_four_format_buttons_fit_one_row_in_both_languages_at_the_narrowest_column(self):
        from whisperwriter.ui.window_base import em
        from whisperwriter.ui import transcripts_view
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
        from whisperwriter.ui.window_base import em
        from whisperwriter.ui import transcripts_view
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
