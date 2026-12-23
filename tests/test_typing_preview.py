# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live preview beside misc.transcript_typing_ms (the settings window's `typing_sample` companion,
maintainer request 2026-12-14): a sample sentence types at the value in the number input, one
user-perceived character at a time; a complete sentence stays for TYPING_PREVIEW_PAUSE_MS, then the
next sample starts from empty. It runs only while it is shown.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_typing_preview
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from i18n_support import back_to_source, use_language  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.number_input import NumberInput  # noqa: E402
from whisperwriter.ui.widgets.form import Field  # noqa: E402

from whisperwriter.ui import typing_preview  # noqa: E402
from whisperwriter.ui.transcript_box import grapheme_ends  # noqa: E402
from whisperwriter.ui.typing_preview import TypingPreview  # noqa: E402


def preview_at(ms):
    """A preview at `ms` per character, not shown: the timer only runs while it is shown."""
    preview = TypingPreview(QFont())
    preview.set_typing_ms(ms)
    return preview


def activate(widget):
    """Make `widget`'s window the active one, as a shown window is on a desktop. Offscreen, a
    window that was hidden and shown again is only told after another one had the focus."""
    other = QWidget()
    other.show()
    other.activateWindow()
    APP.processEvents()
    widget.window().activateWindow()
    APP.processEvents()
    other.close()
    other.deleteLater()
    APP.processEvents()


def page_minimum_width(page, preview):
    """The page's minimum width, measured fresh. Qt caches item sizes per widget, and a hidden child
    does not refresh the layouts above it: without this, a hidden preview would still count and the
    test would pass whatever the preview asked for. Each widget from the preview up to the page is
    told its geometry changed, the events are processed and the layouts are invalidated, then the
    page is asked (checked: 1404 px shown and 488 px hidden under a deliberate break)."""
    body = page.widget()
    chain = []
    widget = preview.parentWidget()
    while widget is not None and widget is not body:
        chain.append(widget)
        widget = widget.parentWidget()
    for widget in chain:
        widget.updateGeometry()
    APP.processEvents()
    for widget in chain:
        if widget.layout() is not None:
            widget.layout().invalidate()
    body.layout().invalidate()
    body.layout().activate()
    APP.processEvents()
    return body.minimumSizeHint().width()


class ThemedCase(unittest.TestCase):
    """The theme is applied before a test makes its first widget. fomantic_qt takes its size once,
    before the first widget exists, so a module that builds one without the theme makes the themed()
    of a later module in the same process fail (the settings tests do the same)."""

    def setUp(self):
        themed(self)


class CompanionOfTheFlaggedFieldOnly(ThemedCase):
    """`ui(typing_sample=True)` on misc.transcript_typing_ms gives that field the preview beside its
    number input; no other setting gets one."""

    def test_only_the_flagged_field_has_a_typing_preview(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        previews = {path for path, setting in w.settings.items()
                    if any(type(c).__name__ == 'TypingPreview' for c in setting.field.companions)}
        self.assertEqual(previews, {'misc.transcript_typing_ms'})


class Stepping(ThemedCase):
    """Each step adds one user-perceived character of the current sample."""

    def test_each_step_types_one_more_character_of_the_sample(self):
        sample = typing_preview.TYPING_PREVIEW_SAMPLES[0]
        preview = preview_at(120)
        self.assertEqual(preview.text(), '')
        for shown in range(1, 4):
            preview.advance()
            self.assertEqual(preview.text(), sample[:shown])


class ChangingTheValue(ThemedCase):
    """The edited value applies at once: the current sentence starts again from empty."""

    def test_a_new_value_restarts_the_current_sentence_from_empty(self):
        sample = typing_preview.TYPING_PREVIEW_SAMPLES[0]
        preview = preview_at(120)
        for _ in range(3):
            preview.advance()
        self.assertEqual(preview.text(), sample[:3])
        preview.set_typing_ms(200)
        self.assertEqual(preview.text(), '')
        preview.advance()
        self.assertEqual(preview.text(), sample[:1])


class BehindAnotherWindow(ThemedCase):
    """Typing goes on only in the active window (it cost time behind other programs)."""

    def test_the_line_stands_while_another_window_is_in_front_and_goes_on_after(self):
        other = QWidget()
        self.addCleanup(other.close)
        other.show()
        preview = preview_at(120)
        self.addCleanup(preview.close)
        preview.show()
        preview.activateWindow()
        APP.processEvents()
        preview.advance()
        preview.advance()
        shown = preview.text()
        self.assertEqual(preview.pending_ms(), 120)
        other.activateWindow()
        APP.processEvents()
        self.assertIsNone(preview.pending_ms())
        self.assertEqual(preview.text(), shown)
        preview.activateWindow()
        APP.processEvents()
        self.assertEqual(preview.pending_ms(), 120)
        self.assertEqual(preview.text(), shown)
        preview.hide()
        preview.activateWindow()
        APP.processEvents()
        self.assertIsNone(preview.pending_ms())


class CompletionAndThePause(ThemedCase):
    """A complete sentence stays for TYPING_PREVIEW_PAUSE_MS, then the next sample starts empty."""

    def test_a_complete_sentence_waits_the_pause_then_the_next_starts_empty(self):
        samples = typing_preview.TYPING_PREVIEW_SAMPLES
        first = samples[0]
        preview = preview_at(120)
        preview.show()
        activate(preview)
        for _ in range(len(grapheme_ends(first))):
            preview.advance()
        self.assertEqual(preview.text(), first)
        self.assertEqual(preview.pending_ms(), typing_preview.TYPING_PREVIEW_PAUSE_MS)
        preview.advance()                       # the pause is over
        self.assertEqual(preview.text(), '')
        self.assertEqual(preview.pending_ms(), 120)
        preview.advance()
        self.assertEqual(preview.text(), samples[1][:1])


class RunsOnlyWhileShown(ThemedCase):
    """The preview does no work while it is not visible: its timer runs on show and stops on hide,
    also when a parent (the settings window, another tab) is hidden."""

    def test_shown_runs_at_the_value_and_hidden_stops(self):
        preview = preview_at(120)
        self.assertIsNone(preview.pending_ms())
        preview.show()
        activate(preview)
        self.assertEqual(preview.pending_ms(), 120)
        preview.hide()
        self.assertIsNone(preview.pending_ms())

    def test_a_change_while_hidden_does_not_start_the_timer(self):
        preview = preview_at(120)
        preview.set_typing_ms(200)
        self.assertIsNone(preview.pending_ms())

    def test_hiding_the_parent_stops_it_and_showing_it_again_restarts_it(self):
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        preview = TypingPreview(QFont(), parent)
        preview.set_typing_ms(120)
        parent.show()
        activate(parent)
        self.assertEqual(preview.pending_ms(), 120)
        parent.hide()
        self.assertIsNone(preview.pending_ms())
        parent.show()
        activate(parent)
        self.assertEqual(preview.pending_ms(), 120)

    def test_another_page_and_a_minimised_window_stop_it(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        w.show()
        self.addCleanup(w.hide)
        recording = w.tab_categories.index('recording_options')
        preview = w.settings['misc.transcript_typing_ms'].typing_preview
        for leave, back in ((lambda: w.tabs.setCurrentIndex(recording - 1),
                             lambda: w.tabs.setCurrentIndex(recording)),
                            (w.showMinimized, w.showNormal)):
            w.tabs.setCurrentIndex(recording)
            activate(w)
            self.assertIsNotNone(preview.pending_ms())      # control: it types on its own page
            leave()
            APP.processEvents()
            self.assertIsNone(preview.pending_ms())
            back()
            activate(w)
            self.assertIsNotNone(preview.pending_ms())


class NeverSplitsACharacter(ThemedCase):
    """A character is typed whole: a surrogate pair (one code point, two UTF-16 units) and a base
    letter with a combining mark are never shown half."""

    def test_a_surrogate_pair_and_a_combining_mark_are_each_typed_in_one_step(self):
        sample = 'x😀éy'
        with mock.patch.object(typing_preview, 'TYPING_PREVIEW_SAMPLES', (sample,)):
            preview = preview_at(120)
            shown = []
            for _ in range(len(grapheme_ends(sample))):
                preview.advance()
                shown.append(preview.text())
        self.assertEqual(shown, ['x', 'x😀', 'x😀é', 'x😀éy'])


class FollowsTheNumberInput(ThemedCase):
    """The preview types at the value in the settings window's number input, before Apply."""

    def test_the_number_input_sets_the_speed_before_apply(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        w.show()
        self.addCleanup(w.hide)
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        activate(w)
        setting = w.settings['misc.transcript_typing_ms']
        preview = setting.typing_preview
        self.assertTrue(preview.isVisible())        # control: the preview is on the tab shown
        setting.spin.setValue(120)
        self.assertEqual(preview.pending_ms(), 120)
        setting.spin.setValue(300)
        self.assertEqual(preview.pending_ms(), 300)
        setting.spin.setValue(0)
        self.assertIn(preview.text(), typing_preview.TYPING_PREVIEW_SAMPLES)
        self.assertEqual(preview.pending_ms(), typing_preview.TYPING_PREVIEW_PAUSE_MS)


class KeepsItsSizeWhileItTypes(ThemedCase):
    """The row beside the number input must not change while the line types: the line asks for the
    width of its longest sample from the start, so the row never flips between one line and two as
    the text grows."""

    def test_the_size_is_the_same_whatever_is_typed(self):
        preview = preview_at(120)
        empty = preview.sizeHint().width()
        for _ in range(len(grapheme_ends(typing_preview.TYPING_PREVIEW_SAMPLES[0]))):
            preview.advance()
            self.assertEqual(preview.sizeHint().width(), empty, preview.text())
            self.assertEqual(preview.minimumSizeHint().width(), empty, preview.text())


class LayoutRequests(QObject):
    """Counts the layout requests of the widgets it is installed on."""

    def __init__(self):
        super().__init__()
        self.count = 0

    def eventFilter(self, _obj, event):
        self.count += event.type() == QEvent.LayoutRequest
        return False


class TypingLaysNothingOut(ThemedCase):
    """A typed character repaints the line and nothing else. `QLabel.setText` asks for a new layout
    each time, and with a character every 20 ms the whole recording page was laid out again without a
    pause for as long as it was shown (0.3.6-rc.1, about 40 ms each on a fast computer)."""

    def test_a_typed_character_asks_for_no_layout(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        w.show()
        self.addCleanup(w.hide)
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        for _ in range(10):
            APP.processEvents()
        activate(w)
        preview = w.settings['misc.transcript_typing_ms'].typing_preview
        self.assertTrue(preview.isVisible())
        requests = LayoutRequests()
        widget = preview.parentWidget()
        while widget is not None:
            widget.installEventFilter(requests)
            self.addCleanup(widget.removeEventFilter, requests)
            widget = widget.parentWidget()
        before = preview.text()
        for _ in range(5):
            preview.advance()
            APP.processEvents()
        self.assertNotEqual(preview.text(), before)
        self.assertEqual(requests.count, 0)
        preview.setFixedSize(preview.width() + 10, preview.height())    # control: it is counted
        APP.processEvents()
        self.assertGreater(requests.count, 0)

    def test_another_font_reserves_another_size(self):
        preview = preview_at(120)
        before = preview.maximumSize()
        font = QFont(preview.font())
        font.setPixelSize(40)
        preview.setFont(font)
        self.assertGreater(preview.minimumSize().width(), before.width())
        self.assertEqual(preview.minimumSize(), preview.maximumSize())
        self.assertEqual(preview.minimumSize(), preview.sizeHint())


class WrapsUnderTheNumberWhenTooNarrow(ThemedCase):
    """Beside the number input while the row is wide enough; on a line of its own under it,
    left-aligned, when it is not (the field's add_beside mechanism, as for the font sample)."""

    def test_the_line_moves_under_the_number_only_when_the_row_is_too_narrow(self):
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        control = NumberInput(0, 1000, 10, 50)
        field = Field(None, control, '', parent=holder)
        preview = field.add_beside(TypingPreview(QFont()))
        holder.show()
        self.addCleanup(holder.hide)

        def tops(width):
            field.setGeometry(0, 0, width, 200)
            APP.processEvents()
            line = preview.mapTo(field, preview.rect().topLeft())
            number = control.mapTo(field, control.rect().topLeft())
            number_bottom = control.mapTo(field, control.rect().bottomLeft()).y()
            return line.y(), number.y(), number_bottom, line.x(), number.x()

        line_y, _number_y, number_bottom, line_x, number_x = tops(800)
        self.assertLess(line_y, number_bottom)          # beside the number, in its row
        self.assertGreater(line_x, number_x)
        line_y, _number_y, number_bottom, line_x, number_x = tops(120)
        self.assertGreaterEqual(line_y, number_bottom)  # on a line of its own under it
        self.assertEqual(line_x, number_x)              # left-aligned with the number


class Inert(ThemedCase):
    """Like the transcript box's label: never focusable, and named for assistive technology."""

    def test_it_is_never_focusable(self):
        self.assertEqual(preview_at(50).focusPolicy(), Qt.NoFocus)

    def test_it_is_named_in_the_interface_language(self):
        self.assertEqual(preview_at(50).accessibleName(), 'Typing speed preview')
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        self.assertEqual(TypingPreview(QFont()).accessibleName(), '預覽打字速度')


class ThePageWidthIsUnchanged(ThemedCase):
    """The line beside the number input never widens the page that holds it: the page asks for the
    same minimum width with the preview shown as with it hidden, in zh-TW and in English."""

    def test_the_recording_page_asks_for_the_same_width_with_and_without_the_preview(self):
        for language in ('en', 'zh_TW'):
            if language == 'zh_TW':
                use_language('zh_TW')
                self.addCleanup(back_to_source)
            w = env_window(self, ENVIRONMENTS['linux (all tools)'])
            w.resize(w.minimumSize())
            w.show()
            self.addCleanup(w.hide)
            w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
            APP.processEvents()
            page = w.tab_pages['recording_options']
            preview = w.settings['misc.transcript_typing_ms'].typing_preview
            shown = page_minimum_width(page, preview)
            preview.hide()
            APP.processEvents()
            hidden = page_minimum_width(page, preview)
            preview.show()
            APP.processEvents()
            self.assertEqual(shown, hidden, language)


class ZeroShowsTheWholeSentence(ThemedCase):
    """misc.transcript_typing_ms = 0 turns the typing off: the sample shows all at once."""

    def test_zero_shows_the_whole_sentence_at_once(self):
        sample = typing_preview.TYPING_PREVIEW_SAMPLES[0]
        self.assertEqual(preview_at(0).text(), sample)


if __name__ == '__main__':
    unittest.main()
