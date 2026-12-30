# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#374: at the main window's smallest width no page is wider than its viewport, in English and in
Traditional Chinese. The pages have no horizontal scroll bar, so what is wider is cut off at the
right. The smallest width is the form's, the column's and a room for file names
(`MAIN_WINDOW_ROOM_EM`), and no wider than the screen allows: the pages are looked at with the
room and on a screen that has none for it. `tests/test_settings_layout.py` measures the settings pages of the form; this one builds
the whole `AppWindow` and looks at every tab of its column, with the pages that list data full
and with long words in that data.

Nothing is cut off at the bottom either, with small figures and with very large ones: what does not fit
one row at this width goes on several, and until 0.4.1 the status page kept the height of one.

The 逐字稿 page is also looked at in its states (empty, a message, a list, a queue, an open
transcript), with the drop zone inside the viewport in each.

At the smallest height 「修正」 has no scroll bar for the whole page (#518), in the states that a user
meets; on a screen too low for that it scrolls, and no part stands on another.

Every name and text here is invented.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_window_min_width
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import shutil
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tab_switch_probe as probe  # noqa: E402  (the window with every page full)
from button_form import has_square, wrong_forms  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402
from wait_support import assert_within  # noqa: E402

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Signal  # noqa: E402
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QLabel, QWidget  # noqa: E402
from whispernib.ui.widgets.buttons import Button  # noqa: E402

LONG_NAME = 'recording_2026-01-01_' + 'x' * 70 + '.mp4'     # one word, no place to break
LONG_CJK = '這是一段很長而且沒有空白的錄音檔名' * 4 + '.m4a'
QWIDGETSIZE_MAX = 16777215      # Qt's "no limit"
SMALL_SCREEN = (853, 480)      # 1280 x 720 at 150 %, in logical pixels
LARGE_SCREEN = (1600, 1100)    # room for every smallest size


class Screen(QObject):
    """A screen with this much free, for what listens to it."""
    availableGeometryChanged = Signal(QRect)

    def __init__(self, width, height):
        super().__init__()
        self.free = QRect(0, 0, width, height)

    def availableGeometry(self):  # noqa: N802
        return self.free

    def change(self, width, height):
        self.free = QRect(0, 0, width, height)
        self.availableGeometryChanged.emit(self.free)


class EveryPageEnglish(unittest.TestCase):

    language = 'en'

    @classmethod
    def setUpClass(cls):
        cls.saved_env = dict(os.environ)
        cls.root = tempfile.mkdtemp(prefix='min-width-')
        probe.shared.isolate_environment(cls.root)
        os.environ['QT_SCALE_FACTOR'] = '1.0'
        os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(1.0, cls.root)

        import semantic_gap as gap
        from whispernib import error_log, i18n
        from whispernib.ui import app_window, settings_window
        cls.app = QApplication.instance() or QApplication(sys.argv)
        i18n.install(cls.language, cls.app, [os.path.join(REPO, 'translations')])
        apply_theme_fresh(cls.app, cls.addClassCleanup)
        cls.scenes = gap.Scenes()
        errors_path = os.path.join(cls.root, 'errors.json')
        probe.place_errors('synthetic', errors_path)
        # The smallest size depends on the screen, and a module that ran before this one may have made the
        # QApplication with another (Qt's offscreen default is 800 px wide): so the window gets a stand-in
        screen = Screen(*LARGE_SCREEN)
        cls.patches = [*cls.scenes.patches(), mock.patch.object(
            error_log, '_default', error_log.ErrorLog(errors_path)),
            mock.patch.object(settings_window, 'QGuiApplication', mock.Mock(
                wraps=settings_window.QGuiApplication, primaryScreen=lambda: screen)),
            mock.patch.object(app_window.AppWindow, 'screen', lambda _self: screen)]
        for patch in cls.patches:
            patch.start()
        cls.window = probe.build_window(cls.app, cls.scenes)
        cls.keep = probe.apply_full_data(cls.app, cls.window, cls.scenes, cls.root)

    @classmethod
    def tearDownClass(cls):
        from whispernib import i18n
        cls.window.hide()
        for patch in cls.patches:
            patch.stop()
        cls.scenes.close()
        cls.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        i18n.uninstall(cls.app)
        os.environ.clear()
        os.environ.update(cls.saved_env)
        shutil.rmtree(cls.root, ignore_errors=True)

    def settle(self):
        for _ in range(20):
            self.app.processEvents()
        time.sleep(0.02)        # the heatmap's data comes from a worker thread
        for _ in range(20):
            self.app.processEvents()

    def show_page(self, index):
        self.window.tabs.setCurrentIndex(index)
        self.settle()
        self.window.resize(self.window.minimumSize())
        self.settle()
        return self.window.tabs.widget(index)

    def assert_fits(self, area, where):
        viewport = area.viewport().width()
        body = area.widget()
        self.assertGreater(viewport, 0, where)          # control: the page is laid out
        self.assertEqual(self.window.width(), self.window.minimumWidth(), where)
        ask = max(body.width(), body.minimumSizeHint().width())
        self.assertLessEqual(ask, viewport,
                             f'{where}: the page asks for {ask} px of a {viewport} px viewport')

    def use_screen(self, width, height):
        """Size the window as on a screen of this many logical pixels, until the test ends."""
        from whispernib.ui import settings_window as sw
        screen = mock.MagicMock()
        screen.availableGeometry.return_value = QRect(0, 0, width, height)
        with mock.patch.object(sw.QGuiApplication, 'primaryScreen', return_value=screen):
            self.window.fit_to_screen()
        self.addCleanup(self.window.fit_to_screen)

    def base_width(self):
        """The smallest width without the room: the form's and the column's."""
        from whispernib.ui import settings_window as sw
        return sw.MINIMUM_SIZE[0] + self.window.tabs.column_reserve()

    def room(self):
        from whispernib.ui import theme
        return theme.px(theme.MAIN_WINDOW_ROOM_EM, self.window.fontInfo().pixelSize())

    def test_the_smallest_width_has_room_for_the_names(self):
        self.use_screen(1920, 1080)
        self.assertGreater(self.room(), 0)
        self.assertEqual(self.window.minimumWidth(), self.base_width() + self.room())
        # a window that was narrower (saved so, or set so) is brought to it
        self.window.resize(self.base_width(), 600)
        self.assertEqual(self.window.width(), self.base_width() + self.room())

    def test_a_small_screen_is_never_exceeded_and_the_pages_fit_there(self):
        from whispernib.ui import settings_window as sw
        width, height = SMALL_SCREEN
        self.use_screen(width, height)
        allowed = width - sw.FRAME_ALLOWANCE[0]
        self.assertEqual(self.window.minimumWidth(),
                         min(self.base_width() + self.room(), allowed))
        self.assertLessEqual(self.window.width(), width)
        self.check_every_page()

    def test_every_page_fits_without_the_room(self):
        """A screen with no room for it at all: the form's width and the column's."""
        from whispernib.ui import settings_window as sw
        self.use_screen(self.base_width() + sw.FRAME_ALLOWANCE[0], 1080)
        self.assertEqual(self.window.minimumWidth(), self.base_width())     # control
        self.check_every_page()
        self.check_every_state()

    def test_every_page_of_the_column_fits(self):
        self.check_every_page()

    def test_what_an_input_method_has_is_not_shortened(self):
        """#439: beside the title of its row on 「詞庫」; the row for Bopomofo is there on Windows only, so both stand
        for themselves here, as wide as on the page."""
        from whispernib import bopomofo_taught, input_method_words
        from whispernib.ui import bopomofo_block, dictionary_page
        from whispernib.ui import settings_window as sw
        from whispernib.ui.widgets import switch_row
        self.use_screen(self.base_width() + sw.FRAME_ALLOWANCE[0], 1080)        # no room for it at all
        self.show_page(self.window.dictionary_index)
        page = self.window.dictionary_page
        width = page.word_box.width()
        source = mock.Mock(held=lambda: bopomofo_taught.State('none'), busy=lambda: False)
        direct = bopomofo_block.BopomofoDirectBlock(source)
        self.addCleanup(direct.deleteLater)
        many = 100_000
        says = [(page.taught_block.switch.text(), dictionary_page.chewing_says(
                    input_method_words.State(kind, many if kind == 'read' else 0), True))
                for kind in ('read', 'found', *dictionary_page.CHEWING)]
        says += [(direct.switch.text(), bopomofo_block.direct_says(
                    bopomofo_taught.State(kind, many if kind == 'read' else 0), True))
                 for kind in ('read', 'none', *bopomofo_block.SHORT)]
        self.assertEqual(len({title for title, _said in says}), 2, 'control')
        for title, (text, detail, level) in says:
            with self.subTest(title=title, text=text):
                row = switch_row.SwitchRow(title, '')
                self.addCleanup(row.deleteLater)
                margins = row.contentsMargins()         # (a window of its own has the ink margin inside)
                row.resize(width + margins.left() + margins.right(), 40)
                row.show()
                row.say(text, detail, level)
                self.settle()
                self.assertEqual((row.state.text(), row.state.toolTip()), (text, detail))
                row.hide()

    def test_the_bottom_row_holds_the_restart_notice_at_the_smallest_width(self):
        """#486: the notice and its button beside Revert, Apply and OK, none squeezed."""
        from whispernib import restart_state
        from whispernib.ui import settings_window as sw
        window = self.window
        self.use_screen(self.base_width() + sw.FRAME_ALLOWANCE[0], 1080)    # no room to spare
        state = restart_state.RestartState({})
        state.note(restart_state.ADMIN, False)
        state.note(restart_state.ADMIN, True)
        edited = window.settings['misc.print_to_terminal']
        before = edited.value()
        with mock.patch.object(sw.ConfigManager, 'restart_state', return_value=state), \
                mock.patch.object(type(window), 'pending_restart', [restart_state.ADMIN] * 28):    # two digits
            edited.set_value(not before)        # #505: 「套用並重新啟動」, the longer text
            self.addCleanup(edited.set_value, before)
            window.refresh_validation()
            self.show_page(window.tabs.indexOf(window.tab_pages[window.tab_categories[0]]))
            self.assertIn(window.restart_now_button.text(), ('Apply and restart', '套用並重新啟動'))
            row = [window.reset_button, window.restart_pair, window.apply_button, window.ok_button]
            boxes = [QRect(w.mapTo(window, QPoint(0, 0)), w.size()) for w in row]
            self.assertEqual(window.width(), self.base_width())
            for widget, box in zip(row, boxes):
                self.assertTrue(widget.isVisible(), widget.objectName())
                self.assertTrue(window.rect().contains(box), f'{widget.objectName()} {box}')
                self.assertGreaterEqual(widget.width(), widget.sizeHint().width(), widget.objectName())
            for left, right in zip(boxes, boxes[1:]):
                self.assertLessEqual(left.right(), right.left(), f'{left} {right}')
            print(f'\n{self.language}: the row ends at {boxes[-1].right()} of {window.width()} px, the gap '
                  f'before the group is {boxes[2].left() - boxes[1].right()} px', file=sys.stderr)
            edited.set_value(before)
        window.refresh_validation()
        self.assertTrue(window.restart_pair.isHidden(), 'control')

    def check_every_page(self):
        count = self.window.tabs.count()
        names = [self.window.tabs.tabText(i) for i in range(count)]
        # control: the pages that are no settings, and the settings
        self.assertGreaterEqual(count, 6 + len(self.window.tab_categories))
        for index in range(count):
            area = self.show_page(index)
            with self.subTest(page=names[index]):
                self.assert_fits(area, f'{self.language}/{names[index]}')
        # #450: an icon and a text make a labeled icon button, about 20 px wider than the plain
        # form was; none is squeezed for it, so no text loses its end
        self.assertEqual([why for _button, why in wrong_forms(self.window)], [])
        labeled = []
        for index in range(count):
            area = self.show_page(index)
            for button in area.widget().findChildren(Button):
                if button.isVisible() and has_square(button):
                    labeled.append(button)
                    self.assertGreaterEqual(button.width(), button.sizeHint().width(),
                                            f'{self.language}/{names[index]}: {button.text()!r}')
        self.assertGreaterEqual(len(labeled), 6, 'control: buttons with a square were looked at')
        report = probe.full_data_report(self.window)
        self.assertEqual([name for name, held in report.items() if not held], [], report)

    # -- the height ----------------------------------------------------------------------------

    def cut_off(self, area):
        """The visible widgets of a page that are not wholly inside of their parents, and the wrapped
        texts that have less height than they need. (What lies in a scroll area of its own may be
        larger than its view.)"""
        found = []
        for widget in area.widget().findChildren(QWidget):
            parent = widget.parentWidget()
            if (not widget.isVisible() or widget.isWindow() or isinstance(parent, QAbstractScrollArea)
                    or isinstance(parent.parentWidget(), QAbstractScrollArea)):
                continue
            box, name = widget.geometry(), widget.objectName() or type(widget).__name__
            if box.isEmpty() or (box.left() < 0 and box.top() < 0 and box.right() > parent.width()
                                 and box.bottom() > parent.height()):
                continue            # nothing to see; or larger on every side on purpose (the ring of a dropdown)
            if not parent.rect().contains(box):
                found.append(f'{name} {box.getRect()} in {parent.objectName() or type(parent).__name__} '
                             f'{parent.width()} x {parent.height()}')
            if isinstance(widget, QLabel) and widget.wordWrap() and widget.text():
                need = widget.heightForWidth(widget.width())
                if need > widget.height():
                    found.append(f'{name}: the text needs {need} px of height and has {widget.height()}')
        return found

    def show_figures(self, each):
        """Every figure that grows with use: a year in which each day has `each` of all."""
        from whispernib.ui import label_stats
        today = datetime.date.today()
        counters = {'utterances': each, 'han_chars': each, 'latin_words': each, 'total_chars': each,
                    'whisper_tokens': each}
        days = {(today - datetime.timedelta(days=n)).isoformat(): counters for n in range(365 if each > 1 else 1)}
        self.window.set_activity_source(lambda: days)
        self.window.status_page.heatmap.set_days(days)
        for stats in self.window.findChildren(label_stats.LabelStats):
            stats._apply(label_stats.Tally(each * 365, each * 365, each * 365, each * 365 * 60.0))

    def test_nothing_is_cut_off_with_small_and_with_very_large_figures(self):
        from whispernib.ui import label_stats
        count, heatmap = self.window.tabs.count(), self.window.status_page.heatmap
        days = heatmap._days
        self.addCleanup(self.window.set_activity_source, lambda: days)
        stacked = set()
        for each in (1, 30, 1_000_000):
            # (the pages read again when they are shown)
            patch = mock.patch.object(label_stats, 'tally', lambda *_a, each=each: label_stats.Tally(
                each * 365, each * 365, each * 365, each * 365 * 60.0))
            with patch:
                self.show_figures(each)
                for index in range(count):
                    area = self.show_page(index)
                    self.show_figures(each)
                    self.settle()
                    where = f'{self.language}/{self.window.tabs.tabText(index)}, {each} a day'
                    with self.subTest(where):
                        self.assertEqual(self.cut_off(area), [])
                    if index == self.window.status_index:
                        stacked.add(len({pair.y() for pair in heatmap.metric_group.pairs}))
        self.assertEqual(stacked, {1, 3}, 'control: the three figures in one row, and one under another')

    def with_every_message(self, area):
        """Show every message of a page, also one of another system, with a text of several lines; how many
        there are. A panel round one that is hidden is shown with it. Not those of a tab in the page that is
        not open, nor the WaitingNote's: it stands in the place of the text boxes, never with them."""
        from PySide6.QtWidgets import QStackedWidget
        from whispernib.ui.waiting_note import WaitingNote
        from whispernib.ui.widgets.message import Message

        def stands_elsewhere(widget):
            while widget is not area.widget():
                parent = widget.parentWidget()
                if (isinstance(widget, WaitingNote)
                        or isinstance(parent, QStackedWidget) and parent.currentWidget() is not widget):
                    return True
                widget = parent
            return False
        text = '這是一段比較長的說明，會分成好幾行。' * 12
        messages = [m for m in area.widget().findChildren(Message) if not stands_elsewhere(m)]
        for message in messages:
            before = message.text()
            self.addCleanup(message.setText, before)
            message.setText(text)
            widget = message
            while widget is not area.widget():
                if widget.isHidden():
                    widget.show()
                    self.addCleanup(widget.hide)
                widget = widget.parentWidget()
        return len(messages)

    def test_no_message_is_cut_off(self):
        """The message about Win+Q kept the height of a wider one, and its button lay outside (2026-12-28)."""
        shown = 0
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)     # views that another test has replaced
        for index in range(self.window.tabs.count()):
            area, name = self.show_page(index), self.window.tabs.tabText(index)
            shown += self.with_every_message(area)
            for width in (self.window.minimumWidth(), 1100, 1700):
                self.window.resize(width, 700)
                self.settle()
                with self.subTest(page=name, width=width):
                    self.assertEqual(self.cut_off(area), [])
            self.doCleanups()
        self.assertGreater(shown, 10, 'control')

    def test_figures_one_under_another_do_not_touch(self):
        self.show_figures(1_000_000)
        self.show_page(self.window.status_index)
        self.show_figures(1_000_000)
        self.settle()
        first, second, _third = (pair.geometry() for pair in self.window.status_page.heatmap.metric_group.pairs)
        self.assertGreater(second.top(), first.bottom() + 1)

    def test_the_measure_sees_a_row_that_is_cut_off(self):
        area = self.show_page(self.window.status_index)
        group = self.window.status_page.heatmap.metric_group
        self.assertEqual(self.cut_off(area), [])
        group.setMaximumHeight(group.pairs[0].height() - 5)
        try:
            self.settle()
            self.assertNotEqual(self.cut_off(area), [])
        finally:
            group.setMaximumHeight(QWIDGETSIZE_MAX)

    def test_the_status_page_fits_long_names(self):
        name = 'ggml_model_' + 'x' * 70          # one word, no place to break
        self.window.set_status_provider(lambda: {
            'activation_key': 'ctrl_right', 'mode': 'continuous', 'model': name, 'device': name,
            'last_transcription_s': 1.0, 'reloading': False})
        self.window.refresh_status()
        self.window.set_model_review(name, 3)
        try:
            self.assert_fits(self.show_page(self.window.status_index), f'{self.language}/status')
            table = self.window.status_page.table
            self.assertTrue(any(name in str(cell) for row in table.rows for cell in row.cells),
                            'control: the table holds the long name')
        finally:
            self.window.set_model_review('', 0)

    def test_the_measure_sees_a_page_that_is_too_wide(self):
        area = self.show_page(self.window.about_index)
        wide = QLabel('x' * 400)
        area.widget().layout().insertWidget(0, wide)
        try:
            self.settle()
            with self.assertRaises(AssertionError):
                self.assert_fits(area, 'control')
        finally:
            area.widget().layout().removeWidget(wide)
            wide.hide()
            wide.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    # -- 「修正」 needs no scroll bar at the smallest height (#518) -------------------------------

    def correction_at_the_minimum(self):
        area = self.show_page(self.window.correction_index)
        panel = self.window.correction_page.panel
        assert_within(self, lambda: panel.list.count() > 0 or panel.is_empty, 'the list is read')
        self.settle()
        self.assertEqual(self.window.size(), self.window.minimumSize())
        return area, panel

    def assert_no_part_on_another(self, panel):
        parts = [panel.list, panel.committed, panel.edit, panel.timeline]
        for upper, lower in zip(parts, parts[1:]):
            self.assertLess(upper.geometry().bottom(), lower.geometry().top(), lower)

    def assert_all_in_view(self, area, panel):
        self.assertEqual(area.verticalScrollBar().maximum(), 0)
        button = panel.verify_button
        bottom = button.mapTo(area.viewport(), QPoint(0, button.height())).y()
        self.assertLessEqual(bottom, area.viewport().height())

    def test_the_correction_page_needs_no_scroll_bar_at_the_smallest_height(self):
        self.use_screen(1920, 1300)
        area = self.show_page(self.window.correction_index)
        self.use_screen(1920, 1300)     # as it opens
        self.settle()
        panel = self.window.correction_page.panel
        self.assertEqual(panel.visible_rows(), 10)
        self.assert_all_in_view(area, panel)
        self.assertGreater(self.window.height(), self.window.minimumHeight())
        area, panel = self.correction_at_the_minimum()
        self.assertEqual(panel.visible_rows(), 4)
        self.assert_all_in_view(area, panel)
        self.assert_no_part_on_another(panel)
        self.assertGreater(panel.list.verticalScrollBar().maximum(), 0, 'the list has its own')
        self.addCleanup(self.window.fit_to_screen)
        lower = self.window.minimumHeight() - 1
        self.window.setMinimumHeight(1)
        self.window.resize(self.window.width(), lower)
        self.settle()
        self.assertGreater(area.verticalScrollBar().maximum(), 0, 'control: one pixel less is too low')

    def test_it_needs_none_in_the_states_that_a_user_meets(self):
        from whispernib import skill_install
        self.use_screen(1920, 1300)
        area, panel = self.correction_at_the_minimum()
        page, window = self.window.correction_page, self.window
        group = page.actions.group
        # the page's own read of the skill's folder: a late answer would take the state below away
        assert_within(self, lambda: not group.busy(), 'the skill is read')

        def skill(state):
            seen = mock.Mock(state=state, edited=False, installed=True, app_version='0.5.0-rc.6',
                             installed_version='0.5.0-rc.5', same_version=False)
            return lambda: group.apply(seen)
        states = {'none chosen': lambda: panel.list.clearSelection(),
                  'the skill is there': skill(skill_install.CURRENT),
                  'an older skill': skill(skill_install.UNKNOWN),
                  'a newer skill': skill(skill_install.NEWER),
                  'large figures': lambda: self.show_figures(30),
                  'the notice of a restart': window.restart_pair.show}
        self.addCleanup(group.apply, group.inspection)
        self.addCleanup(window.restart_pair.hide)
        for name, enter in states.items():
            enter()
            self.settle()
            with self.subTest(name):
                self.assert_all_in_view(area, panel)
                self.assert_no_part_on_another(panel)
        self.assertTrue(group.remove_button.isVisible(), 'control')
        for name, note in (('a recording without a text', panel.waiting_note), ('no list', panel.empty_label)):
            shown = [w for w in panel._content_widgets() if w.isVisible()]
            hidden = [panel.committed, panel.edit] if note is panel.waiting_note else shown
            for widget in hidden:
                widget.hide()
            note.show()
            self.settle()
            with self.subTest(name):
                self.assertEqual(area.verticalScrollBar().maximum(), 0)
            note.hide()
            for widget in hidden:
                widget.show()

    def test_on_a_screen_too_low_the_correction_page_scrolls(self):
        from whispernib.ui import settings_window as sw
        self.use_screen(1366, 728)
        self.assertEqual(self.window.minimumHeight(), 728 - sw.FRAME_ALLOWANCE[1])
        self.assertEqual(self.window.height(), 728 - sw.FRAME_ALLOWANCE[1])
        area, panel = self.correction_at_the_minimum()
        self.assertGreater(area.verticalScrollBar().maximum(), 0)
        self.assert_no_part_on_another(panel)       # until 0.5.0-rc.6 the boxes stood on the list

    def test_a_window_stretched_over_two_screens_keeps_its_width_when_it_is_shown(self):
        window = self.window
        self.use_screen(1920, 1300)
        self.addCleanup(window.follow_screen)
        window.resize(2600, 1400)
        with mock.patch.object(type(window), 'screen', lambda _self, screen=Screen(1920, 1080): screen):
            window.follow_screen()
        self.assertEqual(window.width(), 2600)
        self.assertLess(window.height(), 1080, 'control: the height was cut')

    def test_a_message_that_is_shown_now_does_not_change_the_smallest_height(self):
        self.use_screen(1920, 1300)
        before = self.window.minimumHeight()
        actions = self.window.correction_page.actions
        self.addCleanup(actions.set_hint, actions.hint())
        actions.set_hint('Written.')
        self.settle()
        self.use_screen(1920, 1300)
        self.assertEqual(self.window.minimumHeight(), before)

    def test_the_smallest_height_follows_the_screen(self):
        from whispernib.ui import settings_window as sw
        window = self.window
        self.use_screen(1920, 1300)
        whole = window.minimumHeight()
        large, low = Screen(1920, 1300), Screen(1280, 672)
        self.addCleanup(window.follow_screen)
        with mock.patch.object(type(window), 'screen', lambda _self: low):
            window.follow_screen()      # as when it is shown there
        self.assertEqual(window.minimumHeight(), 672 - sw.FRAME_ALLOWANCE[1])
        self.assertEqual(window.height(), 672 - sw.FRAME_ALLOWANCE[1])
        self.assertLess(window.height(), whole, 'control')
        window._other_screen(large)     # dragged to the other one: it grows to what is needed
        self.assertEqual(window.minimumHeight(), whole)
        self.assertEqual(window.height(), whole)
        low.change(1280, 500)           # nobody listens to that one any more
        self.assertEqual(window.height(), whole)
        large.change(1280, 672)         # another resolution or scaling
        self.assertEqual(window.minimumHeight(), 672 - sw.FRAME_ALLOWANCE[1])
        self.assertLessEqual(window.height(), 672)

    # -- the 逐字稿 page in its states ---------------------------------------------------------

    def transcripts_view(self, past, queued, engine, recording=None):
        """A fresh view in the window's 逐字稿 page: `past` rows, `queued` files, `engine` as
        `engine_status` says it, `recording` (#376); two of the past files have a long name."""
        from whispernib.transcripts import store as tstore
        from whispernib.ui.transcripts_view import TranscriptsView
        folder = tempfile.mkdtemp(dir=self.root)
        store = tstore.TranscriptStore(root=os.path.join(folder, 'store'))
        queue = probe.FakeQueue(None, [])
        if past or queued:
            store, queue = probe.synthetic_transcripts(folder, past=past, queued=queued)
            for name, status in ((LONG_NAME, tstore.INTERRUPTED), (LONG_CJK, tstore.DONE)):
                source = os.path.join(folder, name)
                with open(source, 'wb') as f:
                    f.write(b'x')
                made = store.create(source, 36000.0, 'model.bin', 'whisper.cpp')
                store.append_cues(made.id, [tstore.TranscriptCue(0.0, 2.0, '字' * 200),
                                            tstore.TranscriptCue(2.0, 4.0, 'y' * 200)], 4.0)
                store.set_status(made.id, status)
        view = TranscriptsView(queue, store, lambda: engine, lambda: None, lambda: None,
                               ffmpeg=lambda: None, recording=recording or probe.still_recording())
        page = self.window.transcripts_page
        if page.view is not None:
            page.view.hide()
            page.layout().removeWidget(page.view)
            page.view.deleteLater()
            page.view = None
        self.window.set_transcripts_view(view)
        return view, store

    def assert_transcripts_fit(self, view, state):
        area = self.show_page(self.window.transcripts_index)
        where = f'{self.language}/transcripts/{state}'
        self.assert_fits(area, where)
        zone = view.drop_zone
        self.assertTrue(zone.isVisible(), where)
        right = zone.mapTo(area.viewport(), QPoint(zone.width(), 0)).x()
        self.assertLessEqual(right, area.viewport().width(), f'{where}: the drop zone is cut off')
        self.assertLessEqual(zone.minimumSizeHint().width(), zone.width(), where)

    def test_the_transcripts_page_fits_in_every_state(self):
        self.check_every_state()

    def check_every_state(self):
        for state, past, queued, engine in (('empty', 0, 0, None),
                                            ('message api', 0, 0, 'api'),
                                            ('message no model', 0, 0, 'no_model'),
                                            ('message cpu', 0, 0, 'cpu'),
                                            ('list', 6, 0, None),
                                            ('queue', 6, 3, None)):
            with self.subTest(state=state):
                view, _store = self.transcripts_view(past, queued, engine)
                self.assert_transcripts_fit(view, state)
        self.check_kept_copies()
        view, store = self.transcripts_view(6, 3, None)
        opened = next(t for t in store.list() if t.source_name == LONG_CJK)
        view.open_transcript(opened.id)
        self.settle()
        self.assertIsNotNone(view.source, 'control: a transcript is open')
        self.assert_transcripts_fit(view, 'open')
        view.toolbox.advanced_toggle.setChecked(True)
        self.assert_transcripts_fit(view, 'open with the advanced export')

    def check_kept_copies(self):
        """#369: the message about kept copies, its box in width and height."""
        from whispernib.transcripts import unsaved_copies
        # two folders: the button has its longer words
        paths = [os.path.join(self.root, f'folder-{n % 2}', f'{n}.kept-{n}.json') for n in range(12)]
        with self.subTest(state='kept copies'), \
                mock.patch.object(unsaved_copies, 'kept', return_value=paths):
            view, _store = self.transcripts_view(3, 0, None)
            self.show_page(self.window.transcripts_index)
            message = view.kept_message
            assert_within(self, lambda: not message.busy(), 'the look at the folders')
            self.settle()
            self.assert_transcripts_fit(view, 'kept copies')
            self.assertTrue(message.isVisible(), 'control')
            self.assertEqual(message.folder_button.text(),
                             'Open the folders' if self.language == 'en' else '開啟資料夾')
            self.assertLessEqual(message.minimumSizeHint().width(), message.width())
            self.assertGreaterEqual(message.height(), message.heightForWidth(message.width()))
            for button in (message.folder_button, message.delete_button):
                box = QRect(button.mapTo(message, QPoint(0, 0)), button.size())
                self.assertTrue(message.rect().contains(box), f'{button.text()}: {box} in {message.rect()}')
                self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())

    def test_the_block_of_a_window_s_sound_fits_in_every_state(self):
        """#376: also with a program's long name, and no text of it is cut."""
        from whispernib.ui import capture_block
        usual, long = probe.PROGRAM_NAMES, (LONG_NAME, LONG_CJK, 'x')
        for state, names, live, silent_s in (
                ('choose', usual, False, None), ('first notice', usual, False, None),
                ('nothing plays', (), False, None), ('long names', long, False, None),
                ('recording', usual, True, None), ('recording without sound', usual, True, 45.0),
                ('recording a long name', long, True, None),
                ('recording a long name in one word', long[1:], True, 600.0)):
            seen = state != 'first notice'
            with self.subTest(state=state), \
                    mock.patch.object(capture_block, 'notice_seen', return_value=seen):
                recording = probe.still_recording(names, live=live, silent_s=silent_s)
                view, _store = self.transcripts_view(3, 0, None, recording)
                block = view.capture_block
                if names and not live:
                    block.dropdown.set_value('program-0')
                self.assert_transcripts_fit(view, state)
                self.assertTrue(block.isVisible(), 'control')
                self.assertEqual(block.is_live(), live, 'control')
                self.assertEqual(block.first_notice.isVisible(), not seen, 'control')
                self.assertLessEqual(block.minimumSizeHint().width(), block.width(), state)
                self.assertGreaterEqual(block.height(), block.layout().totalHeightForWidth(block.width()), state)
        # step 7: the disk, and each reason of an end that nobody asked for
        from whispernib.transcripts.program_recording import Room
        from whispernib.ui import failure_words
        for room in (Room(100.0, 14400.0, 280_000), Room(6700.0, 14400.0, 280_000)):
            for reason in failure_words.ENDED:
                for status in ('queued', 'interrupted', 'failed'):
                    with self.subTest(room=room.seconds, reason=reason, status=status), \
                            mock.patch.object(capture_block, 'notice_seen', return_value=True):
                        if (reason, status) == ('target_exited', 'queued'):
                            recording = probe.still_recording()
                            recording.on_disk = room
                            view, _store = self.transcripts_view(3, 0, None, recording)
                            block = view.capture_block
                            block.dropdown.set_value('program-0')
                        block.show_end(failure_words.ended_words(reason, status))
                        self.assert_transcripts_fit(view, reason)
                        self.assertTrue(block.room_note.isVisible() and block.end_notice.isVisible(), 'control')
                        self.assertLessEqual(block.minimumSizeHint().width(), block.width())
                        self.assertGreaterEqual(
                            block.height(), block.layout().totalHeightForWidth(block.width()))


class EveryPageTraditionalChinese(EveryPageEnglish):

    language = 'zh_TW'


if __name__ == '__main__':
    unittest.main()
