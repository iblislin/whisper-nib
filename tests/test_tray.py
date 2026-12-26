# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 15: the tray icon and its menu live in src/whisperwriter/tray.py (written clean-room from the
behaviour spec), every menu item carries a Phosphor icon, and main.py only delegates.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tray
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QStyle, QSystemTrayIcon  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import i18n  # noqa: E402
from whisperwriter import tray  # noqa: E402
from whisperwriter import tray_icon  # noqa: E402

ASSETS = os.path.join(REPO, 'assets')
# #124: what v0.3.0 shows for the idle tray icon, measured from a `git archive v0.3.0` tree
V030_ICO_SHA256 = '913141f5c9cb2c0a5a7df877dde7a46a73ac417e2aa6d3144db2844088cf85df'
V030_ICO_SIZES_HASHED = (16, 20, 24, 32, 48, 64)    # sizes the .ico carries itself (no rescaling)
V030_IDLE_PIXELS_SHA256 = '70822013b920dce89f2a1f9d1930eaff580a7d9371582bb3bf4b9cea6cb92cec'
SETTINGS, CORRECT, LOGS, EXIT = '設定', '修正最近的口述', '開啟記錄資料夾', '結束'
CHECK, DOWNLOAD = '檢查更新', ''     # the download item has no text until an update is found


def same_picture(a, b, side=32):
    return a.pixmap(side, side).toImage() == b.pixmap(side, side).toImage()


class TrayCase(unittest.TestCase):
    def setUp(self):
        i18n.install('zh_TW', APP)
        self.addCleanup(i18n.uninstall, APP)
        self.calls = []
        self.updates = mock.Mock()

        def add_update_actions(menu):
            from whisperwriter.update_ui import UpdateController
            controller = UpdateController.__new__(UpdateController)
            controller.updater, controller.reason = None, 'test'
            UpdateController.add_actions(controller, menu, APP)
            self.updates(controller)

        self.shown = mock.patch.object(QSystemTrayIcon, 'show').start()
        self.addCleanup(mock.patch.stopall)
        self.tray = tray.Tray(
            APP, on_open_window=lambda: self.calls.append('window'),
            on_correct=lambda: self.calls.append('correct'),
            on_open_logs=lambda: self.calls.append('logs'),
            on_exit=lambda: self.calls.append('exit'),
            add_update_actions=add_update_actions, log_dir_text='/tmp/ww-logs')

    def items(self, built):
        """The items that can be chosen: all but the line with the version, the last one (#362)."""
        found = [a for a in built.icon.contextMenu().actions() if not a.isSeparator()]
        self.assertIs(found.pop(), built.version_line)
        return found

    def actions(self):
        return self.items(self.tray)


class Icon(TrayCase):
    def test_one_tray_icon_is_shown_by_show_with_the_idle_tooltip(self):
        self.shown.assert_not_called()
        self.tray.show()
        self.shown.assert_called_once_with()
        self.assertIsInstance(self.tray.icon, QSystemTrayIcon)
        self.assertEqual(self.tray.icon.toolTip(), tray.tray_tooltip('idle'))
        self.assertEqual(self.tray.icon.toolTip(), 'WhisperNib — 待命')

    def test_a_single_click_opens_the_window_and_the_menu_click_does_not(self):
        # rc.5 (user, 2026-12-06): a single left click opens the window; a double click
        # (which the platform reports after a Trigger) opens it too, harmlessly again.
        for reason in (QSystemTrayIcon.MiddleClick, QSystemTrayIcon.Context,
                       QSystemTrayIcon.Unknown):
            self.tray.icon.activated.emit(reason)
        self.assertEqual(self.calls, [])
        self.tray.icon.activated.emit(QSystemTrayIcon.Trigger)
        self.assertEqual(self.calls, ['window'])
        self.tray.icon.activated.emit(QSystemTrayIcon.DoubleClick)
        self.assertEqual(self.calls, ['window', 'window'])

    def test_set_status_maps_every_status_to_its_icon_and_tooltip(self):
        # #124: idle is the 0.3.0 logo icon; #77: recording and transcribing are tray_icon's
        # solid rounded squares; loading and error show idle's
        idle = tray.logo_icon()
        recording, transcribing = (tray_icon.make_icon(s) for s in tray_icon.ACTIVE_STATES)
        self.assertTrue(same_picture(self.tray.icon.icon(), idle), 'idle is the logo')
        expected = (('recording', recording, 'recording'), ('transcribing', transcribing, 'transcribing'),
                    ('error', idle, 'error'), ('loading', idle, 'loading'), ('idle', idle, 'idle'),
                    ('something-else', idle, 'idle'))
        for status, picture, word in expected:
            self.tray.set_status(status)
            self.assertTrue(same_picture(self.tray.icon.icon(), picture), status)
            self.assertEqual(self.tray.icon.toolTip(), tray.tray_tooltip(word), status)
        self.assertFalse(same_picture(recording, transcribing), 'control: the pictures differ')
        self.assertFalse(same_picture(recording, idle), 'control: the pictures differ')
        self.assertFalse(same_picture(transcribing, idle), 'control: the pictures differ')

    def test_the_idle_icon_is_the_0_3_0_logo_icon_and_the_logo_png_is_the_fallback(self):
        # #124: the restored 0.3.0 pictures, not tray_icon's. Pinned three ways: the .ico file is
        # the one 0.3.0 shipped (its sha256 below was taken from the v0.3.0 tree), the QIcon is
        # QIcon(that file), and the pixels at the sizes the .ico carries hash to what 0.3.0 drew.
        import hashlib
        from PySide6.QtGui import QIcon, QImage
        ico_path = os.path.join(ASSETS, 'whispernib-logo.ico')
        with open(ico_path, 'rb') as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest(), V030_ICO_SHA256)
        idle = self.tray.icons['idle']
        self.assertEqual(sorted((s.width(), s.height()) for s in idle.availableSizes()),
                         [(n, n) for n in (16, 20, 24, 32, 48, 64, 128, 256)])
        digest = hashlib.sha256()
        for n in V030_ICO_SIZES_HASHED:
            image = idle.pixmap(n, n).toImage()
            self.assertEqual(image, QIcon(ico_path).pixmap(n, n).toImage(), n)
            converted = image.convertToFormat(QImage.Format_ARGB32)     # keep it alive: constBits()
            digest.update(bytes(converted.constBits()))                 # does not own the memory
        self.assertEqual(digest.hexdigest(), V030_IDLE_PIXELS_SHA256)
        with tempfile.TemporaryDirectory() as bundle:
            os.makedirs(os.path.join(bundle, 'assets'))
            with open(os.path.join(ASSETS, 'whispernib-logo.png'), 'rb') as f:
                data = f.read()
            with open(os.path.join(bundle, 'assets', 'whispernib-logo.png'), 'wb') as f:
                f.write(data)
            with mock.patch.object(tray.app_paths, 'bundle_dir', return_value=bundle):
                icon = tray.logo_icon()
                self.assertTrue(same_picture(icon, QIcon(os.path.join(ASSETS, 'whispernib-logo.png'))))

    def test_idle_is_not_the_solid_square_of_the_active_states(self):
        # #124: at every tray size the idle picture's edge is the logo's pale surface, not the
        # white-line-art-on-blue-or-red square tray_icon draws for recording and transcribing, and
        # it is a different picture from both. Corners are transparent (rounded) from 24 px up;
        # below that the logo's own antialiasing leaves a faint corner, as in 0.3.0.
        from PySide6.QtGui import QColor
        from whisperwriter import icons
        from whisperwriter.ui import tokens
        squares = [QColor(c).rgb() for c in (icons.LOGO_FLOOR, tokens.RED, tokens.PRIMARY)]
        idle = self.tray.icons['idle']
        for size in (16, 20, 24, 32):
            for scale in (1.0, 1.25, 1.5, 2.0):
                n = round(size * scale)
                image = idle.pixmap(n, n).toImage()
                mid = n // 2
                for x, y in ((0, mid), (n - 1, mid), (mid, 0), (mid, n - 1)):
                    edge = image.pixelColor(x, y)
                    self.assertEqual(edge.alpha(), 255, (n, x, y))
                    self.assertNotIn(edge.rgb(), squares, (n, x, y))
                    self.assertGreater(edge.red() + edge.green() + edge.blue(), 3 * 200, (n, x, y))
                if n >= 24:
                    for x, y in ((0, 0), (n - 1, 0), (0, n - 1), (n - 1, n - 1)):
                        self.assertEqual(image.pixelColor(x, y).alpha(), 0, (n, x, y))
                for state in tray_icon.ACTIVE_STATES:
                    self.assertNotEqual(image, tray_icon.render_image(state, n), (state, n))
        self.assertEqual(tray_icon.make_icon('transcribing').pixmap(32, 32).toImage().pixelColor(
            16, 0).rgb(), QColor(tokens.PRIMARY).rgb(), 'control: an active square is coloured')

    def test_the_status_icons_are_exposed_by_state_name(self):
        self.assertEqual(set(self.tray.icons), {'idle', 'recording', 'transcribing'})

    def test_the_loading_state_reads_loading_the_model(self):
        # #50: the tray is up before the engine; its tooltip says the model is loading.
        self.tray.set_status('loading')
        self.assertEqual(self.tray.icon.toolTip(), 'WhisperNib — 載入模型中…')
        i18n.uninstall(APP)
        self.tray.set_status('loading')
        self.assertEqual(self.tray.icon.toolTip(), 'WhisperNib — loading the model…')

    def test_set_tooltip(self):
        self.tray.set_tooltip('WhisperNib — 已取代')
        self.assertEqual(self.tray.icon.toolTip(), 'WhisperNib — 已取代')

    def test_show_message_is_information_for_ten_seconds_when_supported(self):
        with mock.patch.object(QSystemTrayIcon, 'supportsMessages', return_value=True), \
                mock.patch.object(QSystemTrayIcon, 'showMessage') as show:
            self.assertIs(self.tray.show_message('WhisperNib', '你好'), True)
        show.assert_called_once_with('WhisperNib', '你好', QSystemTrayIcon.Information, 10000)

    def test_show_message_is_silent_when_the_platform_has_no_messages(self):
        with mock.patch.object(QSystemTrayIcon, 'supportsMessages', return_value=False), \
                mock.patch.object(QSystemTrayIcon, 'showMessage') as show:
            self.assertIs(self.tray.show_message('WhisperNib', '你好'), False)
        show.assert_not_called()


class Menu(TrayCase):
    def test_items_in_order(self):
        self.assertEqual([a.text() for a in self.actions()], [SETTINGS, CORRECT, LOGS, CHECK, DOWNLOAD, EXIT])

    def test_every_item_has_an_icon_with_pixels(self):
        for action in self.actions():
            self.assertFalse(action.icon().isNull(), repr(action.text()))
            image = action.icon().pixmap(16, 16).toImage()
            inked = sum(image.pixelColor(x, y).alpha() > 0
                        for x in range(image.width()) for y in range(image.height()))
            self.assertGreater(inked, 10, repr(action.text()))

    def test_the_icons_are_the_agreed_phosphor_ones(self):
        from whisperwriter import icons
        names = dict(zip([SETTINGS, CORRECT, LOGS, CHECK, DOWNLOAD, EXIT],
                         ['gear-six', 'pencil-simple', 'folder-open', 'arrows-clockwise',
                          'download-simple', 'power']))
        menu = self.tray.icon.contextMenu()
        for action in self.actions():
            expected = icons.menu_icon(names[action.text()], menu)
            self.assertTrue(same_picture(action.icon(), expected, 16), action.text() or 'download')

    def test_the_icons_differ_from_each_other(self):
        pictures = [a.icon().pixmap(16, 16).toImage() for a in self.actions()]
        for i, first in enumerate(pictures):
            for second in pictures[i + 1:]:
                self.assertNotEqual(first, second)

    def test_each_item_triggers_its_callback(self):
        by_text = {a.text(): a for a in self.actions() if a.text()}
        by_text[SETTINGS].trigger()
        by_text[CORRECT].trigger()
        by_text[LOGS].trigger()
        by_text[EXIT].trigger()
        self.assertEqual(self.calls, ['window', 'correct', 'logs', 'exit'])

    def test_the_log_item_shows_the_folder_as_its_tooltip(self):
        action = next(a for a in self.actions() if a.text() == LOGS)
        self.assertEqual(action.toolTip(), '/tmp/ww-logs')

    def test_the_update_actions_come_between_the_logs_item_and_exit(self):
        self.updates.assert_called_once()
        texts = [a.text() for a in self.actions()]
        self.assertLess(texts.index(LOGS), texts.index(CHECK))
        self.assertLess(texts.index(CHECK), texts.index(EXIT))

    def test_the_hidden_download_item_has_its_icon_before_it_is_shown(self):
        controller = self.updates.call_args.args[0]
        self.assertFalse(controller.update_action.isVisible())
        self.assertFalse(controller.update_action.icon().isNull())
        self.assertFalse(controller.check_action.icon().isNull())

    def test_no_update_controller_no_update_items(self):
        with mock.patch.object(QSystemTrayIcon, 'show'):
            bare = tray.Tray(APP, on_open_window=lambda: None, on_correct=lambda: None,
                             on_open_logs=lambda: None, on_exit=lambda: None)
        texts = [a.text() for a in self.items(bare)]
        self.assertEqual(texts, [SETTINGS, CORRECT, LOGS, EXIT])

    def test_english_source_texts_are_unchanged(self):
        i18n.uninstall(APP)
        with mock.patch.object(QSystemTrayIcon, 'show'):
            english = tray.Tray(APP, on_open_window=lambda: None, on_correct=lambda: None,
                                on_open_logs=lambda: None, on_exit=lambda: None)
        texts = [a.text() for a in self.items(english)]
        self.assertEqual(texts, ['Settings', 'Correct recent dictation', 'Open log folder', 'Exit'])

    def click(self, action):
        """A click on the item in the open menu, from the edge that is at the pointer when it opens.
        Returns whether the menu is still there."""
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        menu = self.tray.menu
        menu.popup(QPoint(20, 20))
        self.addCleanup(menu.close)
        place = menu.actionGeometry(action).center()
        # Qt counts no release that comes near the place where the menu opened
        for step in range(10):
            QTest.mouseMove(menu, place - QPoint(step, 0))
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=place)
        return menu.isVisible()

    def test_a_line_that_cannot_be_chosen_is_under_exit(self):
        # #362: the last item is next to the pointer when the menu opens, and it was Exit
        menu, line = self.tray.menu, self.tray.version_line
        self.assertFalse(line.isEnabled())
        self.assertEqual([a.text() for a in menu.actions()][-2:], [EXIT, tray.version_text()])
        self.assertGreaterEqual(menu.actionGeometry(line).top(),
                                menu.actionGeometry(self.actions()[-1]).bottom())
        self.click(line)
        self.assertEqual(self.calls, [])

    def test_a_click_on_exit_still_ends_the_program(self):
        self.assertFalse(self.click(self.actions()[-1]))
        self.assertEqual(self.calls, ['exit'])

    def test_the_line_says_the_version_that_the_program_has(self):
        from whisperwriter import app_info
        for version, text in (('0.4.1', 'WhisperNib 0.4.1'), ('v0.4.0-rc.11-1-gabc', 'WhisperNib 0.4.0-rc.11-1-gabc'),
                              ('dev (abc)', 'WhisperNib dev (abc)'), (None, 'WhisperNib')):
            with self.subTest(version), \
                    mock.patch.object(app_info, 'current_build', return_value={'version': version}):
                self.assertEqual(tray.version_text(), text)
        with mock.patch.object(app_info, 'current_build', side_effect=OSError):
            self.assertEqual(tray.version_text(), 'WhisperNib')


class Transcripts(TrayCase):
    """#14 (plan Task 11): the 「逐字稿」 item and the progress line under the status tooltip."""

    def build(self, **kwargs):
        with mock.patch.object(QSystemTrayIcon, 'show'):
            return tray.Tray(APP, on_open_window=lambda: None, on_correct=lambda: None,
                             on_open_logs=lambda: None, on_exit=lambda: None, **kwargs)

    def test_tray_has_transcripts_item(self):
        from whisperwriter import icons
        built = self.build(on_transcripts=lambda: self.calls.append('transcripts'))
        actions = self.items(built)
        self.assertEqual([a.text() for a in actions], [SETTINGS, CORRECT, '逐字稿', LOGS, EXIT])
        item = actions[2]
        self.assertTrue(same_picture(item.icon(), icons.menu_icon('subtitles', built.menu), 16))
        item.trigger()
        self.assertEqual(self.calls, ['transcripts'])

    def test_the_item_is_absent_without_a_callback(self):
        built = self.build()
        texts = [a.text() for a in built.icon.contextMenu().actions()]
        self.assertNotIn('逐字稿', texts)

    def test_english_source_text(self):
        i18n.uninstall(APP)
        built = self.build(on_transcripts=lambda: None)
        texts = [a.text() for a in built.icon.contextMenu().actions()]
        self.assertEqual(texts[2], 'Transcripts')
        self.assertEqual(tray.TRANSCRIPTS_LABEL, 'Transcripts')

    def test_a_window_s_sound_is_recorded(self):          # #376
        stopped = []
        built = self.build(on_transcripts=lambda: None, on_stop_recording=lambda: stopped.append(1))
        item = built.stop_recording
        self.assertEqual((item.text(), item.isVisible()), ('停止錄製視窗的聲音', False))
        built.set_extra_line('x 42%')
        built.set_recording('Islet Meeting')
        self.assertTrue(item.isVisible())
        self.assertEqual(built.icon.toolTip(),
                         tray.tray_tooltip('idle') + '\n正在錄製「Islet Meeting」的聲音\nx 42%')
        with mock.patch.object(built.icon, 'setToolTip') as handed:
            built.set_recording('Islet Meeting')
            handed.assert_not_called()          # some times a second
        built.set_recording('n' * 300)
        self.assertLess(len(built.icon.toolTip()), 127)
        item.trigger()
        self.assertEqual(stopped, [1])
        built.set_recording(None)
        self.assertFalse(item.isVisible())
        self.assertEqual(built.icon.toolTip(), tray.tray_tooltip('idle') + '\nx 42%')
        self.assertIsNone(self.tray.stop_recording, 'without a callback there is no item')

    def test_extra_line_survives_status_change(self):
        base = tray.tray_tooltip('idle')
        self.tray.set_extra_line('逐字稿：會議.mp4 42%')
        self.assertEqual(self.tray.icon.toolTip(), base + '\n逐字稿：會議.mp4 42%')
        self.tray.set_status('recording')
        self.assertEqual(self.tray.icon.toolTip(),
                         tray.tray_tooltip('recording') + '\n逐字稿：會議.mp4 42%')
        self.tray.set_loading_stage('載入中')
        self.assertEqual(self.tray.icon.toolTip(), tray.loading_tooltip('載入中') + '\n逐字稿：會議.mp4 42%')
        self.tray.set_tooltip('WhisperNib — 已取代')
        self.assertEqual(self.tray.icon.toolTip(), 'WhisperNib — 已取代\n逐字稿：會議.mp4 42%')

    def test_clearing_the_extra_line_restores_the_plain_tooltip(self):
        self.tray.set_extra_line('x')
        self.tray.set_extra_line(None)
        self.assertEqual(self.tray.icon.toolTip(), tray.tray_tooltip('idle'))
        self.tray.set_extra_line('')
        self.assertEqual(self.tray.icon.toolTip(), tray.tray_tooltip('idle'))


class IconSize(unittest.TestCase):
    def test_menu_icons_are_the_style_s_small_icon_size_and_at_most_20_px(self):
        from whisperwriter import icons
        from PySide6.QtWidgets import QMenu
        menu = QMenu()
        icon = icons.menu_icon('power', menu)
        side = menu.style().pixelMetric(QStyle.PM_SmallIconSize, None, menu)
        self.assertLessEqual(side, 20)
        self.assertEqual(icon.pixmap(side, side).width(), round(side * icon.pixmap(side, side).devicePixelRatio()))

    def test_regular_weight_at_100_percent(self):
        from whisperwriter import icons
        from PySide6.QtWidgets import QMenu
        menu = QMenu()
        self.assertEqual(icons.weight_for(menu.style().pixelMetric(QStyle.PM_SmallIconSize, None, menu), 1.0),
                         'regular')


class Delegation(unittest.TestCase):
    """main.py keeps no tray code of its own: both methods hand over to src/whisperwriter/tray.py."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as f:
            cls.source = f.read()
        cls.tree = ast.parse(cls.source)

    def method(self, name):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
        self.fail(f'{name} is missing from main.py')

    def test_the_two_methods_are_short_delegations(self):
        for name in ('create_tray_icon', 'update_tray_status'):
            node = self.method(name)
            body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            self.assertLessEqual(len(body), 6, name)
            names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            self.assertFalse(names & {'QMenu', 'QAction', 'QSystemTrayIcon', 'QIcon'}, name)

    def test_names_other_code_reads_still_resolve_from_main(self):
        from whisperwriter import main
        for name in ('tray_tooltip', 'TRAY_STATES', 'SETTINGS_LABEL', 'EXIT_LABEL', 'CORRECT_LABEL',
                     'OPEN_LOGS_LABEL'):
            self.assertTrue(hasattr(main, name), name)
        self.assertEqual(main.tray_tooltip('recording'), tray.tray_tooltip('recording'))

    def test_a_host_built_without_init_gets_its_tray_attributes(self):
        from whisperwriter import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.app = APP
        host.settings_window = mock.MagicMock()
        with mock.patch.object(QSystemTrayIcon, 'show'):
            host.create_tray_icon()
        self.addCleanup(host.tray_icon.hide)
        self.assertIs(host.tray_icon, host.tray.icon)
        self.assertIs(host.tray_icons, host.tray.icons)
        host.update_tray_status('recording')
        self.assertEqual(host.tray_icon.toolTip(), tray.tray_tooltip('recording'))


if __name__ == '__main__':
    unittest.main()
