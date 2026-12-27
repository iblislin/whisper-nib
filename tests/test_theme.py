# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Semantic UI theme (src/whispernib/ui/theme.py): it applies app-wide, the settings window and the
correction popup share one base font size, and the bigger font still fits a small screen.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_theme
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
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from theme_support import apply_theme_fresh, library_state, put_library_back  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QRect  # noqa: E402
from PySide6.QtGui import QPixmap  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLabel, QPushButton, QSystemTrayIcon, QWidget)

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from whispernib.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whispernib.ui import theme  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402


def themed(testcase):
    """Apply the theme to the shared QApplication and undo it after the test, so the other
    test modules in the same run keep Qt's defaults."""
    font, palette, sheet, library = APP.font(), APP.palette(), APP.styleSheet(), library_state()

    def restore():
        # The helpers' application event filter would otherwise stay on for every later
        # test module (and slow each restyle of the widgets the suite has accumulated).
        theme.remove_theme_helpers(APP)
        put_library_back(library)       # before the sheet: a widget that is left lays itself out for that
        set_style_sheet(APP, sheet)
        APP.setPalette(palette)
        APP.setFont(font)

    testcase.addCleanup(restore)
    # The settings window holds fomantic-qt widgets since #144 and #198, and the first one freezes
    # that library's configuration: apply_theme_fresh deletes what an earlier test left to
    # `deleteLater` and resets the configuration first (tests/theme_support.py).
    return apply_theme_fresh(APP)


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so the window would stay alive and every later test's theme restyle
    would walk it again."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Stylesheet(unittest.TestCase):
    def test_built_from_semantic_tokens(self):
        sheet = theme.build_stylesheet(17)
        for token in ('#E0E1E2', '#85B7D9', '#96C8DA', '#D4D4D5',
                      'rgba(34, 36, 38, 0.15)'):
            self.assertIn(token, sheet)
        for selector in ('QPushButton', 'QTabBar::tab:selected', 'QTabWidget::pane',
                         'QLineEdit:focus', 'QCheckBox::indicator:checked'):
            self.assertIn(selector, sheet)

    def test_paddings_scale_with_the_base_font(self):
        # Semantic's button padding is 0.78571429em 1.5em.
        self.assertIn('padding: 11px 21px;', theme.build_stylesheet(14))
        self.assertIn('padding: 13px 26px;', theme.build_stylesheet(17))

    def test_images_exist_and_load(self):
        # A missing image would leave every checked box blank, silently.
        for name in (theme.CHECKMARK_IMAGE,):
            path = theme.asset_url(name)
            self.assertTrue(os.path.isfile(path), path)
            self.assertFalse(QPixmap(path).isNull(), path)
            self.assertIn(f'url("{path}")', theme.build_stylesheet(17))

    def test_mark_sets_the_variant(self):
        button = QPushButton('x')
        self.addCleanup(button.deleteLater)
        theme.mark(button, theme.PRIMARY_VARIANT)
        self.assertEqual(button.property(theme.VARIANT), 'primary')

    def test_mark_restyles_a_fomantic_button(self):
        button = Button('x')
        self.addCleanup(button.deleteLater)
        theme.mark(button, theme.PRIMARY_VARIANT)
        self.assertEqual(button.kind, 'primary')
        theme.mark(button, None)
        self.assertEqual(button.kind, 'default')


class Undone(unittest.TestCase):
    def test_everything_is_as_it_was_before(self):
        """Not at a fixed size: at what it was."""
        self.addCleanup(put_library_back, library_state())
        self.addCleanup(set_style_sheet, APP, APP.styleSheet())
        set_style_sheet(APP, '')        # (a module before this one can have left the theme's)
        for em_px in (14.0, 15.0):
            with self.subTest(em_px):
                put_library_back((em_px, ('Some Font',), {'progress.labelFontWeight': 'normal'}, 'linear', {}, False))
                before = library_state(), APP.font(), APP.palette(), APP.styleSheet()
                case = unittest.TestCase()
                themed(case)
                self.assertGreater(library_state()[0], 16, 'control: the theme has its own size')
                self.assertNotEqual(APP.styleSheet(), before[-1])
                case.doCleanups()
                self.assertEqual((library_state(), APP.font(), APP.palette(), APP.styleSheet()), before)


class Applied(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.base_px = themed(self)

    def test_stylesheet_and_base_font_set_on_the_app(self):
        self.assertTrue(APP.styleSheet().strip())
        self.assertIn('QPushButton', APP.styleSheet())
        self.assertEqual(APP.font().pointSize(), theme.BASE_FONT_PT)
        self.assertGreater(self.base_px, 0)

    def test_settings_window_and_popup_share_the_base_size(self):
        self.assertEqual(cp.FONT_POINT_SIZE, theme.BASE_FONT_PT)
        w = sw.SettingsWindow()
        self.addCleanup(dispose, w)
        # the widget that draws the field's label (fomantic-qt's FormField, #16 F4)
        label = w.findChild(QWidget, 'model_options_common_language_label')
        self.assertIsNotNone(label, 'control: the label widget is found')
        self.assertEqual(label.font().pointSize(), theme.BASE_FONT_PT)
        popup = cp.CorrectionPopup()
        self.addCleanup(dispose, popup)
        self.assertEqual(popup.list.font().pointSize(), theme.BASE_FONT_PT)
        self.assertEqual(popup.edit.font().pointSize(), theme.BASE_FONT_PT)

    def test_tray_menu_uses_the_base_font_or_larger(self):
        # Windows draws a QMenu in its own 9 pt menu font unless the stylesheet says
        # otherwise; the tray icon's menu is the app's own QMenu, built by main.py.
        from whispernib import main
        from PySide6.QtGui import QFont
        # What Windows does: a class font for QMenu, set by the platform theme, 9 pt.
        APP.setFont(QFont(APP.font().family(), 9), 'QMenu')
        self.addCleanup(lambda: APP.setFont(APP.font(), 'QMenu'))
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.app = APP
        host.settings_window = mock.MagicMock()
        with mock.patch.object(QSystemTrayIcon, 'show'):
            host.create_tray_icon()
        self.addCleanup(host.tray_icon.hide)
        menu = host.tray_icon.contextMenu()
        self.assertGreater(len(menu.actions()), 3)
        menu.ensurePolished()
        self.assertGreaterEqual(menu.font().pixelSize(), self.base_px)
        self.assertGreaterEqual(menu.fontInfo().pixelSize(), self.base_px)
        # the stylesheet states it for QMenu itself, so a platform menu font cannot win
        self.assertRegex(theme.build_stylesheet(self.base_px),
                         rf'QMenu \{{[^}}]*font-size: {self.base_px}px')
        self.assertEqual(theme.MENU_FONT_PT, theme.BASE_FONT_PT)

    def test_menu_items_use_the_semantic_dropdown_item_look(self):
        sheet = theme.build_stylesheet(self.base_px)
        self.assertIn(f'QMenu::item:selected {{\n    background: {theme.ITEM_HOVER};', sheet)
        pad = ' '.join(f'{theme._px(v, self.base_px)}px' for v in theme.DROPDOWN_ITEM_PADDING_REM)
        self.assertIn(f'QMenu::item {{\n    background: transparent;\n    padding: {pad};', sheet)

    def test_menu_icon_has_the_dropdown_item_s_left_padding(self):
        # #11: dropdown.css (Fomantic 2.9.4) `.ui.dropdown .menu > .item { padding: .78571429rem
        # 1.14285714rem }` puts the icon 1.14285714rem from the item's left edge, and
        # `.ui.dropdown .menu > .item > i.icon { margin-right: .78571429rem }` keeps the text
        # that far from it. Qt pads the item's text but draws QMenu::icon flush left.
        sheet = theme.build_stylesheet(self.base_px)
        left = theme._px(theme.DROPDOWN_ITEM_PADDING_REM[1], self.base_px)
        gap = theme._px(theme.MENU_ICON_GAP_REM, self.base_px)
        self.assertEqual(theme.MENU_ICON_GAP_REM, 0.78571429)
        self.assertIn(f'QMenu::icon {{\n    left: {left}px;\n}}', sheet)
        # the text starts after the icon plus the gap; Qt reserves QT_MENU_ICON_RESERVE_PX of
        # that gap itself, so the item's own left padding supplies the rest
        self.assertIn(f'    padding-left: {left + gap - theme.QT_MENU_ICON_RESERVE_PX}px;\n', sheet)

    def icon_and_text_edges(self, scale_dpr=1.0):
        """(icon left, icon right, text left) of the first tray menu item, in logical pixels,
        found in the rendered menu: the first dark column, the gap after it, the next dark one."""
        from whispernib import tray
        from PySide6.QtGui import QColor
        with mock.patch.object(QSystemTrayIcon, 'show'):
            t = tray.Tray(APP, on_open_window=lambda: None, on_correct=lambda: None,
                          on_open_logs=lambda: None, on_exit=lambda: None)
        self.addCleanup(t.menu.deleteLater)
        menu = t.menu
        menu.show()
        self.addCleanup(menu.hide)
        menu.ensurePolished()
        APP.processEvents()
        image = menu.grab().toImage()
        dpr = image.devicePixelRatio()
        rows = range(int(8 * dpr), int(self.base_px * 2 * dpr))

        def dark(x):
            return any(QColor(image.pixel(x, y)).value() < 150 for y in rows)

        x = 2
        while not dark(x):
            x += 1
        icon_left = x
        while dark(x):
            x += 1
        icon_right = x
        while not dark(x):
            x += 1
        return icon_left / dpr, icon_right / dpr, x / dpr

    def test_the_rendered_tray_icon_starts_where_the_item_padding_ends(self):
        left = theme._px(theme.DROPDOWN_ITEM_PADDING_REM[1], self.base_px)
        gap = theme._px(theme.MENU_ICON_GAP_REM, self.base_px)
        icon_left, icon_right, text_left = self.icon_and_text_edges()
        # one pixel of menu border and about one of glyph side bearing before the drawn strokes
        self.assertAlmostEqual(icon_left, left + 2, delta=2, msg=(icon_left, icon_right, text_left))
        self.assertAlmostEqual(text_left - icon_right, gap, delta=2, msg=(icon_left, icon_right, text_left))

    def test_ok_is_primary(self):
        w = sw.SettingsWindow()
        self.addCleanup(dispose, w)
        save = w.findChild(Button, 'settings_ok_button')
        self.assertEqual(save.kind, theme.PRIMARY_VARIANT)

    def screen(self, width, height):
        screen = mock.MagicMock()
        screen.availableGeometry.return_value = QRect(0, 0, width, height)
        return mock.patch.object(sw.QGuiApplication, 'primaryScreen', return_value=screen)

    def test_fits_1280x720_with_the_bigger_font(self):
        with self.screen(1280, 720):
            w = sw.SettingsWindow()
        self.addCleanup(dispose, w)
        self.assertLessEqual(w.width(), 1280 - sw.FRAME_ALLOWANCE[0])
        self.assertLessEqual(w.height(), 720 - sw.FRAME_ALLOWANCE[1])
        self.assertLessEqual(w.minimumWidth(), w.width())
        self.assertLessEqual(w.minimumHeight(), w.height())
        # The layout itself must be able to shrink to the window: the tabs scroll, the
        # buttons below them do not, and they must stay inside the window.
        self.assertLessEqual(w.minimumSizeHint().height(), w.height())
        w.show()
        APP.processEvents()
        self.addCleanup(w.hide)
        for name in ('settings_reset_button', 'settings_apply_button', 'settings_ok_button'):
            button = w.findChild(Button, name)
            bottom_right = button.mapTo(w, QPoint(button.width() - 1, button.height() - 1))
            self.assertTrue(w.rect().contains(bottom_right), (name, bottom_right, w.rect()))
        # 1280 is wide enough for the column of tab titles plus the form.
        self.assertLessEqual(w.tabs.column_width(), w.tabs.width())

    def test_small_screen_still_caps_the_size(self):
        # 1366x768 at 125 % is 1093x614 logical pixels, minus a taskbar.
        with self.screen(1093, 574):
            w = sw.SettingsWindow()
        self.addCleanup(dispose, w)
        self.assertLessEqual(w.width(), 1093)
        self.assertLessEqual(w.height(), 574)
        self.assertLessEqual(w.minimumSizeHint().height(), w.height())


if __name__ == '__main__':
    unittest.main()
