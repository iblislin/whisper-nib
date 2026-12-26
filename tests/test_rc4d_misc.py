# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 wave D, the smaller items (docs/rc4-waveD-ledger.md): the paste notices' icons and
colours, the recording indicator without a compositor, the correction popup's status icons,
the theme tokens moved out of the modules, and the themed eval tool.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_rc4d_misc.py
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import tokens  # noqa: E402


class N1PasteNotices(unittest.TestCase):
    def announce(self, kind):
        from whisperwriter import main
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        host.tray_icon = mock.Mock()
        host.rec_indicator = mock.Mock()
        with mock.patch.object(main.ConfigManager, 'console_print'):
            host.announce_paste(kind, '已取代')
        return host.rec_indicator.show_notice.call_args

    def test_replaced_is_green_with_arrows_clockwise(self):
        call = self.announce('replaced')
        self.assertEqual(call.args[0], '已取代')            # no ↻ glyph in the text
        self.assertEqual(call.args[1], tokens.GREEN)
        self.assertEqual(call.kwargs['icon'], 'arrows-clockwise')

    def test_pasted_is_orange_with_copy(self):
        call = self.announce('pasted')
        self.assertEqual(call.args[0], '已取代')
        self.assertEqual(call.args[1], tokens.ORANGE)
        self.assertEqual(call.kwargs['icon'], 'copy')

    def test_the_fomantic_colours(self):
        self.assertEqual(tokens.GREEN, '#21BA45')
        self.assertEqual(tokens.ORANGE, '#F2711C')


class I1I2IndicatorWithoutCompositor(unittest.TestCase):
    def test_the_selection_logic(self):
        from whisperwriter.ui import rec_indicator as ri
        self.assertTrue(ri.needs_mask('xcb', compositor=False))
        self.assertFalse(ri.needs_mask('xcb', compositor=True))
        self.assertFalse(ri.needs_mask('wayland', compositor=False))
        self.assertFalse(ri.needs_mask('windows', compositor=False))
        self.assertFalse(ri.needs_mask('offscreen', compositor=False))

    def badge(self, compositor):
        from whisperwriter.ui import rec_indicator as ri
        b = ri.RecIndicator(platform_name='xcb', compositor_probe=lambda: compositor)
        self.addCleanup(b.deleteLater)
        b.updateStatus('recording')
        APP.processEvents()
        self.addCleanup(b.hide)
        return b

    def test_no_compositor_masks_the_rounded_label(self):
        from PySide6.QtCore import Qt
        b = self.badge(compositor=False)
        self.assertFalse(b.testAttribute(Qt.WA_TranslucentBackground))
        mask = b.mask()
        self.assertFalse(mask.isEmpty())
        self.assertFalse(mask.contains(b.rect().topLeft()))              # a corner is cut off
        self.assertFalse(mask.contains(b.rect().bottomRight()))
        self.assertTrue(mask.contains(b.rect().center()))
        r = round(b.corner_radius())
        self.assertTrue(mask.contains(b.rect().topLeft() + type(b.rect().topLeft())(r, 0)))

    def test_with_a_compositor_it_stays_translucent_and_unmasked(self):
        from PySide6.QtCore import Qt
        b = self.badge(compositor=True)
        self.assertTrue(b.testAttribute(Qt.WA_TranslucentBackground))
        self.assertTrue(b.mask().isEmpty())

    def test_the_mask_follows_a_resize(self):
        b = self.badge(compositor=False)
        b.updateStatus('error')      # the recording label is wide since the waveform (rc.5 item 24)
        APP.processEvents()
        before = b.mask().boundingRect()
        b.updateStatus('idle')
        b.show_notice('一段比較長的通知文字', tokens.GREEN, icon='copy')
        APP.processEvents()
        self.assertGreater(b.mask().boundingRect().width(), before.width())


class CP1StatusIconsArePhosphor(unittest.TestCase):
    def test_each_status_has_a_phosphor_icon_and_a_fomantic_colour(self):
        from whisperwriter.ui import correction_popup as cp
        self.assertEqual(cp.STATUS_ICONS, {
            'edit': ('pencil-simple', tokens.BLUE), 'accept': ('check-circle', tokens.GREEN),
            'exclude': ('x-circle', tokens.RED), 'weak': ('question', tokens.GREY),
            'silence': ('microphone-slash', tokens.BLUE),       # #186: 「這段沒有說話」
            'waiting': ('clock', tokens.GREY),                  # #296: no text yet
            'unsaved': ('warning-circle', tokens.RED),          # #373: could not be written
            'saving': ('dots-three-circle', tokens.GREY)})      # and being written
        for name, _colour in cp.STATUS_ICONS.values():
            for file_name in (f'{name}.svg', f'{name}-thin.svg'):
                self.assertTrue(os.path.isfile(os.path.join(REPO, 'assets', 'phosphor', file_name)))

    def test_the_icon_is_drawn_in_its_colour(self):
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QColor
        from whisperwriter.ui import correction_popup as cp
        image = cp.status_icon('accept', 20).pixmap(QSize(20, 20)).toImage()
        # fully opaque pixels only: partly covered edge pixels carry premultiply rounding
        opaque = [QColor(image.pixel(x, y)) for x in range(20) for y in range(20)
                  if QColor.fromRgba(image.pixel(x, y)).alpha() == 255]
        self.assertGreater(len(opaque), 3, 'control: the icon has ink')
        self.assertTrue(all(c.name().upper() == tokens.GREEN for c in opaque))
        blank = cp.status_icon(None, 20).pixmap(QSize(20, 20)).toImage()
        self.assertEqual({QColor.fromRgba(blank.pixel(x, y)).alpha()
                          for x in range(20) for y in range(20)}, {0})

    def test_no_emoji_left(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'correction_popup.py'), encoding='utf-8') as f:
            source = f.read()
        self.assertTrue('STATUS_ICONS' in source, 'control')
        for emoji in ('✏', '✅', '❌', '❔', 'EMOJI_FONT'):
            self.assertFalse(emoji in source, emoji)     # (assertNotIn would print the file)


# (module, names) the wave-1 tracks defined locally; item 11 moved them into the tokens.
MOVED_TOKENS = {
    'whisperwriter.ui.correction_popup': ('BODY_BACKGROUND', 'READONLY_BACKGROUND', 'READONLY_TEXT',
                            'TABLE_ROW_BORDER', 'LIGHT_TEXT', 'KEYCAP_FONT_EM',
                            'KEYCAP_PADDING_EM', 'CELL_PADDING_EM'),
    'whisperwriter.ui.widgets.waveform': ('WAVE_UNPLAYED', 'WAVE_BAR_PX', 'WAVE_GAP_PX', 'WAVE_PLAYHEAD_PX'),
    'whisperwriter.ui.rec_indicator': ('RED', 'LABEL_BACKGROUND', 'LABEL_TEXT', 'ENGRAVE_INK',
                         'LABEL_PADDING_EM', 'LABEL_ICON_GAP_EM', 'ABSOLUTE_RADIUS_PX',
                         'BADGE_MARGIN_EM', 'PULSE_MS', 'PULSE_MIN_OPACITY',
                         'BADGE_BACKGROUND_OPACITY_DEFAULT_PCT'),
}


class TK1TokensLiveInTheTheme(unittest.TestCase):
    def test_each_moved_token_is_the_tokens_value_and_not_redefined(self):
        import importlib
        import re
        checked = 0
        for module_name, names in MOVED_TOKENS.items():
            module = importlib.import_module(module_name)
            path = module.__file__
            with open(path, encoding='utf-8') as f:
                source = f.read()
            for name in names:
                self.assertTrue(hasattr(tokens, name), f'tokens.{name}')
                self.assertEqual(getattr(module, name), getattr(tokens, name), (module_name, name))
                defined = re.search(rf'^{name}\s*=', source, re.M)
                self.assertIsNone(defined, f'{module_name} still defines {name}')
                checked += 1
        self.assertEqual(checked, 23)   # control

    def test_each_is_documented_with_its_source(self):
        with open(os.path.join(REPO, 'docs', 'ui-theme.md'), encoding='utf-8') as f:
            doc = f.read()
        for names in MOVED_TOKENS.values():
            for name in names:
                self.assertTrue(f'`{name}`' in doc, name)


class E1EvalToolIsThemed(unittest.TestCase):
    def test_the_launcher_applies_the_theme_before_the_window(self):
        import importlib.machinery
        import importlib.util
        import tempfile
        path = os.path.join(REPO, 'bin', 'whisper-evalset')
        loader = importlib.machinery.SourceFileLoader('whisper_evalset_launcher', path)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        launcher = importlib.util.module_from_spec(spec)
        loader.exec_module(launcher)
        order = []
        from whisperwriter.ui import theme
        tmp = tempfile.mkdtemp()
        with mock.patch.object(theme, 'apply_theme', side_effect=lambda app: order.append('theme')), \
                mock.patch('whisperwriter.evalset.ui.ListenWindow', side_effect=lambda d: order.append('window') or d):
            window = launcher.build(APP, 'listen', tmp, os.path.join(tmp, 'script.txt'))
        self.assertEqual(order, ['theme', 'window'])
        self.assertEqual(window, tmp)


if __name__ == '__main__':
    unittest.main()
