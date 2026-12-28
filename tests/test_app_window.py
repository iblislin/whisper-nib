# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.app_window: the one window (rc.4 wave E) -- the settings window with a status header and
the 「關於」 and 「診斷」 sections.

SECRETS: see tests/test_diagnostics.py; never assert on os.environ with assertIn/NotIn/Equal.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_app_window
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
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from test_settings_widgets import patched_config  # noqa: E402
from whispernib.ui import app_window as aw  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import transcripts_view as tv  # noqa: E402

SENTINEL = 'sk-SENTINEL-4d1e-app-window'


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so every AppWindow would stay alive and each later theme restyle
    would walk all of them."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def build(testcase, **overrides):
    patched_config(testcase, **overrides)
    w = aw.AppWindow()
    testcase.addCleanup(dispose, w)
    return w


def tab_titles(w):
    return [w.tabs.tabText(i) for i in range(w.tabs.count())]


def texts(widget):
    """The text of every label, heading and table cell under `widget` (#205, #460: a table and a
    heading paint theirs, so they are no QLabels)."""
    from whispernib.ui.widgets.header import DividingHeader
    from whispernib.ui.widgets.table import Table
    cells = [str(t.cell(r, c)) for t in widget.findChildren(Table)
             for r in range(t.row_count()) for c in range(t.column_count())
             if isinstance(t.cell(r, c), str)]
    painted = [header.text() for header in widget.findChildren(DividingHeader)] + cells
    return '\n'.join([label.text() for label in widget.findChildren(QLabel)] + painted)


class StatusGroup(unittest.TestCase):
    """rc.5 items 20 and 21: no header, no pause; the status group comes first in the column,
    then a dividing header 「設定」 over the settings tabs."""

    def setUp(self):
        self.w = build(self, **{'recording_options.activation_key': 'f13, ctrl+shift+space'})

    def test_the_status_page_is_the_first_tab_and_the_one_shown(self):
        self.assertEqual(tab_titles(self.w)[0], '狀態')
        self.assertEqual(self.w.tabs.currentIndex(), 0)
        self.assertIs(self.w.tabs.widget(0).widget(), self.w.status_page)

    def test_the_listening_key_is_on_the_status_page_as_keycaps(self):
        caps = [c.text() for c in self.w.status_page.keys.findChildren(QLabel)
                if c.property('semanticRole') == 'key']
        self.assertEqual(caps, ['F13', 'Ctrl', 'Shift', 'Space'])

    def test_the_window_has_no_header_any_more(self):
        self.assertFalse(hasattr(self.w, 'header'))
        self.assertIsNone(self.w.findChild(QWidget, 'status_header'))

    def test_a_settings_header_sits_between_the_status_group_and_the_settings_tabs(self):
        headers = self.w.tabs.headers()
        self.assertEqual([h.text() for h in headers], ['設定'])
        self.w.show()
        APP.processEvents()
        self.addCleanup(self.w.hide)
        header = headers[0]
        status = self.w.tabs.tab_button(0)
        model = self.w.tabs.tab_button(self.w.tabs.indexOf(self.w.tab_pages['model_options']))
        self.assertLess(status.geometry().bottom(), header.geometry().top())
        self.assertLess(header.geometry().bottom(), model.geometry().top())

    def test_about_and_diagnostics_close_the_first_group_before_the_settings_tabs(self):
        # rc.8 item 9, #14 and #224: 狀態, 修正, 詞庫, 逐字稿, 診斷, 關於, then 「設定」 and its tabs
        self.assertEqual(tab_titles(self.w)[:6],
                         ['狀態', '修正', '詞庫', '逐字稿', '診斷', '關於'])
        self.assertEqual((self.w.status_index, self.w.correction_index, self.w.dictionary_index,
                          self.w.transcripts_index, self.w.diagnostics_index, self.w.about_index),
                         (0, 1, 2, 3, 4, 5))
        self.assertEqual(self.w.tabs.indexOf(self.w.tab_pages['model_options']), 6)
        self.assertEqual(tab_titles(self.w)[6:], [
            sw.tab_title(category) for category in self.w.tab_categories])
        self.assertEqual(tab_titles(self.w)[-1], '更新')      # nothing after the settings tabs

    def test_the_settings_header_is_after_about_and_the_first_group_has_none(self):
        self.w.show()
        APP.processEvents()
        self.addCleanup(self.w.hide)
        (header,) = self.w.tabs.headers()
        about = self.w.tabs.tab_button(self.w.about_index)
        model = self.w.tabs.tab_button(self.w.tabs.indexOf(self.w.tab_pages['model_options']))
        self.assertLess(about.geometry().bottom(), header.geometry().top())
        self.assertLess(header.geometry().bottom(), model.geometry().top())
        first = self.w.tabs.tab_button(0)
        self.assertLess(first.geometry().top(), header.geometry().top())     # nothing above it

    def test_show_activation_keys_follows_the_key_into_the_status_page(self):
        from whispernib.utils import ConfigManager
        ConfigManager.set_config_value('f14', 'recording_options', 'activation_key')
        self.w.show_activation_keys()
        caps = [c.text() for c in self.w.status_page.keys.findChildren(QLabel)
                if c.property('semanticRole') == 'key']
        self.assertEqual(caps, ['F14'])

    def test_no_start_and_no_pause_button_anywhere(self):
        labels = [b.text().lower() for b in self.w.findChildren(Button)]
        self.assertFalse(any('start' in t or '開始' in t or 'pause' in t or '暫停' in t
                             for t in labels), labels)

    def test_the_status_page_gets_what_main_hands_in(self):
        provider = mock.Mock(return_value={'activation_key': 'f13', 'mode': 'API', 'model': 'whisper-1',
                                           'device': 'API', 'last_transcription_s': 2.0,
                                           'reloading': True})
        self.w.set_status_provider(provider)
        self.w.status_page.refresh_facts()
        self.assertTrue(self.w.status_page.reloading_message.isVisibleTo(self.w.status_page))
        self.w.set_reloading(False)
        self.assertFalse(self.w.status_page.reloading_message.isVisibleTo(self.w.status_page))


class CorrectionPage(unittest.TestCase):
    """rc.5 item 5: the correction view as a page of the status group."""

    def setUp(self):
        self.w = build(self)

    def test_it_is_the_second_page_with_a_pencil_icon(self):
        self.assertEqual(tab_titles(self.w)[1], '修正')
        self.assertEqual(self.w.correction_index, 1)
        self.assertFalse(self.w.tabs.tab_button(1).icon().isNull())

    def test_it_holds_a_panel_over_the_windows_shared_state(self):
        from whispernib.ui.correction_panel import CorrectionPanel
        panel = self.w.correction_page.panel
        self.assertIsInstance(panel, CorrectionPanel)
        self.assertIs(panel.state, self.w.correction_state)
        self.assertFalse(panel.pastes)

    def test_the_button_asks_main_to_open_the_popup(self):
        seen = []
        self.w.correctionPopupRequested.connect(lambda: seen.append(1))
        self.w.findChild(Button, 'correction_open_popup_button').click()
        self.assertEqual(seen, [1])
        # #68 (maintainer 2026-12-19): the short text on the button, the sentence in its tooltip
        button = self.w.findChild(Button, 'correction_open_popup_button')
        self.assertEqual(button.text(), '浮動視窗')
        self.assertIn('以浮動視窗開啟這個畫面', button.toolTip())
        self.assertIn('這個頁面只記錄標註', button.toolTip())

    def test_the_page_says_a_correction_is_a_label_for_training_not_a_change_now(self):
        """#68: one line under the buttons, in the page's description style (role 'count')."""
        note = self.w.findChild(QLabel, 'correction_training_note')
        self.assertEqual(note.property('semanticRole'), 'count')
        self.assertIn('不會馬上改變目前的模型', note.text())
        self.assertIn('訓練 skill', note.text())

    def test_the_button_carries_the_arrow_square_out_icon_before_its_text(self):
        """rc.6 item 18(d): Phosphor arrow-square-out before the text, drawn by fomantic-qt's
        button (1 em, in the text colour; the weight follows the physical size, its own rule)."""
        button = self.w.findChild(Button, 'correction_open_popup_button')
        self.assertEqual(button.icon_name(), 'arrow-square-out')
        icon, text_x = button.icon_rect(), button.text_x()
        self.assertIsNotNone(icon)
        self.assertLess(icon.right(), text_x, 'the icon is before the text')

    def test_showing_the_page_reloads_the_history(self):
        with mock.patch.object(self.w.correction_state, 'refresh') as reload_:      # beside the page (#373)
            self.w.tabs.setCurrentIndex(1)
            self.w.show()
            APP.processEvents()
            self.addCleanup(self.w.hide)
        reload_.assert_called()


class TranscriptsPage(unittest.TestCase):
    """#14 (plan Task 11): the 「逐字稿」 page in the first group, after 「修正」."""

    def setUp(self):
        self.w = build(self)

    def test_it_is_the_fourth_page_with_a_subtitles_icon_in_the_first_group(self):
        self.assertEqual(tab_titles(self.w)[3], '逐字稿')
        self.assertEqual(self.w.transcripts_index, 3)
        self.assertLess(self.w.transcripts_index, self.w.tabs.indexOf(self.w.tab_pages['model_options']))
        self.assertFalse(self.w.tabs.tab_button(3).icon().isNull())

    def test_there_is_no_button_that_opens_another_window(self):
        self.assertIsNone(self.w.findChild(Button, 'transcripts_open_window_button'))
        self.assertFalse(hasattr(self.w.transcripts_page, 'summary'))

    def test_the_first_visit_asks_for_the_content_and_the_page_then_hosts_it(self):
        seen = []
        self.w.transcriptsRequested.connect(lambda: seen.append(1))
        self.w.tabs.setCurrentIndex(self.w.transcripts_index)
        self.assertEqual(seen, [1])
        view = self.view()
        self.w.set_transcripts_view(view)
        self.assertIs(self.w.transcripts_page.view, view)
        self.assertTrue(self.w.transcripts_page.isAncestorOf(view))
        self.w.tabs.setCurrentIndex(0)
        self.w.tabs.setCurrentIndex(self.w.transcripts_index)
        self.assertEqual(seen, [1], 'a page that has its content asks for nothing')

    def test_a_recording_shows_on_the_tab_from_every_page(self):
        """#376: the red dot of a window's sound that is being recorded; a page that comes while one
        runs has it at once, and handing the same page over again connects nothing twice."""
        from whispernib.ui.tokens import RED
        tab = self.w.tabs.tab_button(self.w.transcripts_index)
        view = self.view()
        for _ in range(2):
            self.w.set_transcripts_view(view)
        self.assertIsNone(tab._mark)
        with mock.patch.object(self.w.tabs, 'set_tab_mark', wraps=self.w.tabs.set_tab_mark) as marks:
            view.recordingShown.emit(True)
            marks.assert_called_once()
        self.assertEqual((tab._mark, tab.toolTip()), (RED, '正在錄製視窗的聲音'))
        view.recordingShown.emit(False)
        self.assertIsNone(tab._mark)

    def test_a_recording_that_runs_already_shows_at_once(self):
        from whispernib.ui.tokens import RED
        view = self.view()
        with mock.patch.object(view, 'records', return_value=True):
            self.w.set_transcripts_view(view)
        self.assertEqual(self.w.tabs.tab_button(self.w.transcripts_index)._mark, RED)

    def test_the_page_follows_the_window_width_by_the_settings_rule(self):
        view = self.view()
        self.w.set_transcripts_view(view)
        self.w.tabs.setCurrentIndex(self.w.transcripts_index)
        self.w.show()
        self.addCleanup(self.w.hide)
        for width, two in ((self.w.minimumWidth(), False), (2400, True),
                           (self.w.minimumWidth(), False)):
            with self.subTest(width=width):
                self.w.resize(width, 1000)
                APP.processEvents()
                self.assertEqual(view.two_columns(), two)

    def narrow_page(self, reduced):
        """The page in one column with two files in the queue, the detail under the fold:
        (view, the page's scroll area, the two ids)."""
        from unittest import mock
        from whispernib.ui import motion
        patcher = mock.patch.object(motion, 'motion_reduced', return_value=reduced)
        patcher.start()
        self.addCleanup(patcher.stop)
        view = self.view()
        ids = []
        for name in ('a', 'b'):
            path = os.path.join(os.path.dirname(view.store.root), f'{name}.mp4')
            with open(path, 'wb') as f:
                f.write(b'x' * 100)
            record = view.store.create(path, 60.0, 'm.bin', 'whisper.cpp')
            view.store.append_cues(record.id, [
                tv.transcript_store.TranscriptCue(0.0, 2.0, f'line {name} {i}') for i in range(20)], 0.0)
            ids.append(record.id)
        view.queue.current, view.queue.queued = ids[0], ids[1:]
        view.refresh_lists()
        self.w.set_transcripts_view(view)
        self.w.tabs.setCurrentIndex(self.w.transcripts_index)
        self.w.show()
        self.addCleanup(self.w.hide)
        self.w.resize(self.w.minimumWidth(), 500)
        APP.processEvents()
        self.assertFalse(view.two_columns())
        area = self.w.tabs.widget(self.w.transcripts_index)
        self.assertEqual(area.verticalScrollBar().value(), 0)
        return view, area, ids

    def assert_at_the_first_line(self, view, area):
        """The detail is higher than this low window: it is shown from its top, the first line
        whole, with the page's usual gap over it."""
        from PySide6.QtCore import QPoint
        self.assertGreater(view.detail_column.height(), area.viewport().height(), 'control')
        gap = view.main_layout.spacing()
        self.assertGreater(gap, 0)
        self.assertEqual(view.detail_column.mapTo(area.viewport(), QPoint(0, 0)).y(), gap)
        # the list whole at its top (inside it, a transcript still being made is at its newest line)
        self.assertGreaterEqual(view.panel.list.mapTo(area.viewport(), QPoint(0, 0)).y(), gap)

    def click(self, view, tid):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.mouseClick(view.queue_item(tid).name_label, Qt.LeftButton)

    def test_in_one_column_opening_an_item_glides_the_page_to_its_detail(self):
        from whispernib.ui import motion
        from wait_support import assert_within
        view, area, ids = self.narrow_page(reduced=False)
        bar, seen = area.verticalScrollBar(), []
        bar.valueChanged.connect(seen.append)
        self.click(view, ids[0])
        # the keyboard and a screen reader have the detail now, not after the animation
        self.assertEqual(bar.value(), 0)
        self.assertTrue(view.panel.isVisible() and view.panel.isEnabled())
        self.assertEqual(view.panel.list.count(), 20)
        self.assertIn('a.mp4', view.review_box.accessibleDescription())
        assert_within(self, lambda: area.findChild(motion.ScrollGlide) is not None,
                      'the glide to start')
        scroll = area.findChild(motion.ScrollGlide)
        assert_within(self, lambda: not scroll.is_running(), 'the page to arrive')
        arrived = bar.value()
        self.assertGreater(arrived, 0, 'the detail is under the fold until the page scrolls')
        self.assertTrue(any(0 < value < arrived for value in seen), f'not in one jump: {seen}')
        self.assert_at_the_first_line(view, area)

    def test_opening_another_transcript_on_the_way_goes_to_its_lines(self):
        from whispernib.ui import motion
        from wait_support import assert_within
        view, area, ids = self.narrow_page(reduced=False)
        self.click(view, ids[0])
        assert_within(self, lambda: area.verticalScrollBar().value() > 0, 'the page to be on its way')
        self.click(view, ids[1])
        self.assertEqual(view.source.tid, ids[1])
        APP.processEvents()
        scroll = area.findChild(motion.ScrollGlide)
        assert_within(self, lambda: not scroll.is_running(), 'the page to arrive')
        self.assert_at_the_first_line(view, area)

    def test_with_less_motion_the_page_jumps_to_the_detail(self):
        from whispernib.ui import motion
        view, area, ids = self.narrow_page(reduced=True)
        self.click(view, ids[0])
        for _ in range(5):
            APP.processEvents()
        self.assertGreater(area.verticalScrollBar().value(), 0)
        self.assertIsNone(area.findChild(motion.ScrollGlide))
        self.assert_at_the_first_line(view, area)

    def test_the_view_deleted_on_the_way(self):
        from whispernib.ui import motion
        from wait_support import assert_within
        view, area, ids = self.narrow_page(reduced=False)
        self.click(view, ids[0])
        assert_within(self, lambda: area.verticalScrollBar().value() > 0, 'the page to be on its way')
        scroll = area.findChild(motion.ScrollGlide)
        dispose(view)
        assert_within(self, lambda: not scroll.is_running(), 'the glide to end')

    def view(self):
        from test_correction_popup import FakeStream
        from test_transcripts_view import FakeQueue
        from whispernib.audio_player import AudioPlayer
        from whispernib.transcripts.store import TranscriptStore
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        view = tv.TranscriptsView(FakeQueue(), TranscriptStore(root=os.path.join(folder.name, 't')),
                                  lambda: None, lambda: None, lambda: None,
                                  ffmpeg=lambda: None,
                                  player_factory=lambda: AudioPlayer(
                                      stream_factory=lambda rate, channels, callback: FakeStream(
                                          rate, channels, callback)))
        self.addCleanup(lambda: shiboken6.isValid(view) and dispose(view))
        return view


class VerticalColumn(unittest.TestCase):
    """rc.5 item 16: the tabs are a vertical tabular menu with an icon on every item."""

    def setUp(self):
        self.w = build(self)

    def test_the_tabs_are_a_vertical_tabs_column(self):
        from whispernib.ui.widgets.vertical_tabs import VerticalTabs
        self.assertIsInstance(self.w.tabs, VerticalTabs)

    def test_every_item_has_a_phosphor_icon_that_exists_in_both_weights(self):
        from PySide6.QtWidgets import QPushButton
        from whispernib import app_paths
        names = []
        for i in range(self.w.tabs.count()):
            button = self.w.tabs.tab_button(i)
            self.assertIsInstance(button, QPushButton)
            self.assertFalse(button.icon().isNull(), self.w.tabs.tabText(i))
        for category in self.w.tab_categories:
            names.append(sw.TAB_ICONS[category])
        names += ['info', 'stethoscope']
        for name in names:
            for file_name in (f'{name}.svg', f'{name}-thin.svg'):
                path = os.path.join(app_paths.bundle_dir(), 'assets', 'phosphor', file_name)
                self.assertTrue(os.path.isfile(path), path)

    def test_the_planned_icons(self):
        self.assertEqual(
            sw.TAB_ICONS,
            {'model_options': 'cpu', 'recording_options': 'microphone',
             'post_processing': 'magic-wand', 'correction_popup': 'pencil-simple',
             'misc': 'dots-three-circle', 'updates': 'arrows-clockwise'})


class Sections(unittest.TestCase):
    def setUp(self):
        self.w = build(self)

    def test_about_and_diagnostics_are_not_settings_tabs(self):     # rc.8 item 9
        self.assertEqual(tab_titles(self.w)[4:6], ['診斷', '關於'])
        self.assertNotIn('關於', tab_titles(self.w)[6:])
        self.assertNotIn('診斷', tab_titles(self.w)[6:])
        self.assertEqual(self.w.windowTitle(), 'WhisperNib')

    def test_settings_still_work(self):
        self.assertGreater(len(self.w.settings), 20)
        self.assertIsNotNone(self.w.findChild(Button, 'settings_ok_button'))

    def test_about_shows_the_facts_and_copies_them(self):
        about = self.w.about_page
        shown = texts(about)
        for label in ('版本', '更新管道', 'Commit', '建置日期', '模型', '辨識方式', 'Qt / PySide6'):
            self.assertIn(label, shown)
        self.assertIn('Sav Bell', shown)
        about.findChild(Button, 'about_copy_button').click()
        copied = QApplication.clipboard().text()
        self.assertTrue(copied.startswith('WhisperNib\n版本：'), copied[:40])

    def test_the_about_facts_are_a_ui_table(self):
        # #9 (ui-design.md: tabular data is a `ui table`, never label lines): the same
        # app table (fomantic-qt's, #205) as the diagnostics and status pages, one row per fact
        from whispernib.ui.widgets.table import Table
        about = self.w.about_page
        tables = about.findChildren(Table)
        self.assertEqual(len(tables), 1)
        table = tables[0]
        self.assertEqual(table.column_count(), 2)
        self.assertEqual(table.row_count(), len(about.facts))
        self.assertGreater(table.row_count(), 5)        # control: the facts really are there
        for row, (name, value) in enumerate(about.facts):
            self.assertEqual(table.tooltip(row, 0), str(name))
            self.assertEqual(table.tooltip(row, 1), str(value))
        # none of the facts is left as a bare label outside the table
        outside = [label for label in about.findChildren(QLabel)
                   if label.text() in {str(v) for _n, v in about.facts if len(str(v)) > 3}
                   and not table.isAncestorOf(label)]
        self.assertEqual([label.text() for label in outside], [])

    def test_the_updates_tab_version_block_is_a_ui_table(self):
        from whispernib.ui.widgets.table import Table
        block = self.w.updates_block
        self.assertIsInstance(block.table, Table)
        self.assertEqual(block.table.column_count(), 2)
        self.assertGreater(block.table.row_count(), 0)
        self.assertEqual(len(block.findChildren(Table)), 1)

    def test_the_check_button_jumps_to_the_updates_tab(self):
        # rc.5 item 11, #244: it jumps to the Updates tab and starts the check there, with a
        # controller (tests/test_updates_tab.py TheTab); without one, only the jump is left
        button = self.w.about_page.findChild(Button, 'about_check_updates_button')
        self.assertTrue(button.isEnabled())
        self.assertTrue(button.toolTip())
        self.w.tabs.setCurrentIndex(0)
        button.click()
        self.assertEqual(self.w.tabs.tabText(self.w.tabs.currentIndex()), '更新')

    def test_licence_buttons_open_files_or_are_disabled(self):
        about = self.w.about_page
        licence = about.findChild(Button, 'about_licence_apache_button')
        notices = about.findChild(Button, 'about_licence_notices_button')
        self.assertIsNone(about.findChild(Button, 'about_licence_gpl_button'))   # rc.8: no GPL button
        self.assertTrue(licence.isEnabled())             # repo LICENSE (Apache-2.0)
        self.assertFalse(notices.isEnabled())            # only the MSI has it
        with mock.patch.object(aw.QDesktopServices, 'openUrl', return_value=True) as open_url:
            licence.click()
        self.assertEqual(open_url.call_args.args[0].toLocalFile(), os.path.join(REPO, 'LICENSE'))


class Diagnostics(unittest.TestCase):
    def test_sentinel_never_on_the_page_or_the_clipboard(self):
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': SENTINEL}):
            w = build(self)
            w.set_runtime_provider(lambda: {'key_listener_backend': 'PynputBackend'})
            page = w.diagnostics_page
            page.refresh()
            shown = texts(page)
            page.findChild(Button, 'diagnostics_copy_button').click()
            copied = QApplication.clipboard().text()
        self.assertFalse(SENTINEL in shown, 'the sentinel secret is on the diagnostics page')
        self.assertFalse(SENTINEL in copied, 'the sentinel secret was copied')
        self.assertTrue('PynputBackend' in shown, 'control: the page shows the runtime facts')
        self.assertTrue(f'已設定（長度 {len(SENTINEL)}）' in copied, 'control: the key row is copied')

    def test_settings_api_key_field_value_is_not_on_the_diagnostics_page(self):
        # the API key input holds the key in clear (echo mode Password); the diagnostics page
        # must not repeat it from there either
        with mock.patch.dict(os.environ, {'OPENAI_API_KEY': SENTINEL}):
            w = build(self)
            w.diagnostics_page.refresh()
            self.assertFalse(SENTINEL in texts(w.diagnostics_page), 'secret on the page')

    def table_rows(self, w):
        """[(title, [(name, value, source)])] of the tables on the page."""
        from whispernib.ui.widgets.table import Table
        out = []
        for table in w.diagnostics_page.findChildren(Table):
            if table is w.diagnostics_page.errors.table:
                continue        # 0.3.0 #69: 「最近的錯誤」 is the page's own, not a section
            rows = []
            for r in range(table.row_count()):
                rows.append(tuple(table.tooltip(r, c) for c in range(table.column_count())))
            out.append((table, rows))
        return out

    def test_rc5_item_6_every_section_is_a_table_with_name_value_source(self):
        w = build(self)
        w.set_runtime_provider(lambda: {'key_listener_backend': 'PynputBackend'})
        w.diagnostics_page.refresh()
        tables = self.table_rows(w)
        self.assertEqual(len(tables), len(w.diagnostics_page.sections))
        headers = [[table.headers[c] for c in range(table.column_count())] for table, _ in tables]
        self.assertIn(['名稱', '值', '來源'], headers)
        flat = [row for _, rows in tables for row in rows]
        self.assertTrue(any('PynputBackend' in row for row in flat), 'control: the runtime row is there')

    def test_rc5_item_6_values_wrap_and_the_page_never_scrolls_sideways(self):
        from PySide6.QtCore import Qt
        w = build(self)
        w.diagnostics_page.refresh()
        scroll = w.tabs.widget(w.diagnostics_index)
        self.assertEqual(scroll.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
        for table, rows in self.table_rows(w):
            # (#205: a painted table wraps every text; a long path may break in its cell)
            self.assertEqual(table.overflow_wrap, 'anywhere')

    def test_rc5_item_6_the_copied_text_is_the_raw_values_not_the_wrapped_ones(self):
        w = build(self)
        w.diagnostics_page.refresh()
        w.diagnostics_page.findChild(Button, 'diagnostics_copy_button').click()
        self.assertNotIn('\u200b', QApplication.clipboard().text())

    # #88: the body is built once; a later visit only touches what changed
    def sections(self, value='1', extra_row=False, title='Alpha'):
        rows = [('name a', value, 'src'), ('name b', 'fixed', 'src')]
        if extra_row:
            rows.append(('name c', 'more', 'src'))
        return [(title, rows), ('Beta', [('only', 'runtime')])]

    def refresh_with(self, w, sections):
        with mock.patch.object(aw.diagnostics, 'collect_current', return_value=sections):
            w.diagnostics_page.refresh()

    def test_88_an_unchanged_refresh_keeps_every_widget_and_rewrites_nothing(self):
        from whispernib.ui.widgets.table import Table
        w = build(self)
        page = w.diagnostics_page
        self.refresh_with(w, self.sections())
        before = [t for _, t in self.sections_tables(page)]
        cells = [t.tooltip(0, 1) for t in before]
        with mock.patch.object(Table, 'set_rows', autospec=True) as set_rows, \
                mock.patch.object(Table, 'set_text', autospec=True) as set_text:
            self.refresh_with(w, self.sections())
        # 「最近的錯誤」 is the page's own table and reads its log on every refresh
        self.assertEqual([c for c in set_rows.call_args_list
                          if c.args[0] is not page.errors.table], [])
        set_text.assert_not_called()
        self.assertEqual([t for _, t in self.sections_tables(page)], before)
        self.assertEqual([t.tooltip(0, 1) for t in before], cells)

    def sections_tables(self, page):
        from whispernib.ui.widgets.table import Table
        return [(None, t) for t in page.findChildren(Table) if t is not page.errors.table]

    def test_88_a_changed_value_updates_the_cell_in_place(self):
        w = build(self)
        page = w.diagnostics_page
        self.refresh_with(w, self.sections('1'))
        table = self.sections_tables(page)[0][1]
        rows = table.rows
        self.refresh_with(w, self.sections('2'))
        self.assertIs(self.sections_tables(page)[0][1], table)
        self.assertEqual(len(table.rows), len(rows))           # in place: the same rows
        self.assertEqual(table.tooltip(0, 1), '2')
        self.assertEqual(table.tooltip(1, 1), 'fixed')
        self.assertEqual(page.sections, self.sections('2'))

    def test_88_a_changed_row_count_or_title_rebuilds_to_the_new_shape(self):
        w = build(self)
        page = w.diagnostics_page
        self.refresh_with(w, self.sections())
        self.refresh_with(w, self.sections(extra_row=True))
        table = self.sections_tables(page)[0][1]
        self.assertEqual(table.row_count(), 3)
        self.assertEqual(table.tooltip(2, 0), 'name c')
        self.refresh_with(w, self.sections(title='Gamma'))
        self.assertEqual(len(self.sections_tables(page)), 2)
        self.assertEqual(self.sections_tables(page)[0][1].row_count(), 2)
        self.assertIn(aw.diagnostics.section_title('Gamma'), texts(page))
        self.assertNotIn(aw.diagnostics.section_title('Alpha'), texts(page))

    def test_open_log_folder(self):
        w = build(self)
        opener = mock.MagicMock()
        w.set_log_folder_opener(opener)
        w.diagnostics_page.findChild(Button, 'diagnostics_open_logs_button').click()
        opener.assert_called_once_with()

    def test_refreshed_when_its_tab_is_selected(self):
        w = build(self)
        calls = []
        w.set_runtime_provider(lambda: calls.append(1) or {})
        w.tabs.setCurrentIndex(tab_titles(w).index('診斷'))
        self.assertEqual(calls, [1])


class FakeClock:
    """A clock that answers the given readings in turn (seconds), then the last one."""

    def __init__(self, *readings):
        self.readings = list(readings)

    def __call__(self):
        return self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]


class PageSwitchTimerSpec(unittest.TestCase):
    """A page that is slow to show is logged once, with how long and whether it was the first
    visit (the maintainer measures this on Windows, where the probe cannot run)."""

    def setUp(self):
        from whispernib.ui.widgets.vertical_tabs import VerticalTabs
        self.tabs = VerticalTabs()
        self.addCleanup(dispose, self.tabs)
        for name in ('One', 'Two', 'Three'):
            self.tabs.addTab(QLabel(name), name)
        self.tabs.show()
        APP.processEvents()
        self.logger = mock.MagicMock()

    def timer(self, *readings):
        return aw.PageSwitchTimer(self.tabs, clock=FakeClock(*readings), logger=self.logger)

    def switch(self, index):
        self.tabs.setCurrentIndex(index)
        for _ in range(5):
            APP.processEvents()

    def test_a_slow_first_visit_is_logged_with_page_and_milliseconds(self):
        self.timer(10.0, 10.25)
        self.switch(1)
        self.logger.info.assert_called_once_with(
            "ui: page '%s' shown in %d ms (%s)", 'Two', 250, 'first visit')

    def test_a_slow_second_visit_says_revisit(self):
        self.timer(10.0, 10.25, 20.0, 20.5, 30.0, 30.4)
        self.switch(1)
        self.switch(0)
        self.switch(1)
        self.assertEqual(self.logger.info.call_args.args[1:],
                         ('Two', 400, 'revisit'))

    def test_a_fast_switch_logs_nothing(self):
        self.timer(10.0, 10.05)
        self.switch(2)
        self.logger.info.assert_not_called()

    def test_the_threshold_is_100_ms_exclusive(self):
        self.timer(0.0, 0.1)        # exactly 100.0 ms (from 0, so no rounding in the difference)
        self.switch(2)
        self.logger.info.assert_not_called()

    def test_selecting_the_current_page_again_logs_nothing(self):
        self.timer(10.0, 11.0)
        self.switch(0)
        self.logger.info.assert_not_called()

    def test_one_switch_is_one_line_however_many_paints_follow(self):
        self.timer(10.0, 10.5)
        self.switch(1)
        self.tabs.widget(1).update()
        APP.processEvents()
        self.assertEqual(self.logger.info.call_count, 1)

    def test_a_switch_nobody_sees_is_dropped_at_the_next_one(self):
        self.tabs.hide()
        APP.processEvents()
        timer = self.timer(10.0, 11.0, 12.0, 12.5)
        self.tabs.setCurrentIndex(1)        # hidden: no paint
        APP.processEvents()
        self.logger.info.assert_not_called()
        self.assertIsNotNone(timer.pending)
        self.tabs.show()
        self.switch(2)
        self.assertEqual(self.logger.info.call_count, 1)
        self.assertEqual(self.logger.info.call_args.args[1], 'Three')

    def test_the_main_window_carries_one(self):
        w = build(self)
        self.assertIsInstance(w.page_timer, aw.PageSwitchTimer)
        self.assertEqual(w.page_timer.THRESHOLD_MS, 100)


if __name__ == '__main__':
    unittest.main()
