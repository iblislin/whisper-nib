# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 10: buttons lose the 2 px bottom edge, as Fomantic 2.9.4's `.ui.button` has none (its
inset shadow has a 0 offset, and a disabled button only fades): every variant and state keeps
one box size, so 瀏覽 and a disabled 清除 stand at the same height.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_button_edge.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton, QWidget, QVBoxLayout  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.semantic_qt import stylesheet, tokens  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import (  # noqa: E402
    BASIC_VARIANT, ICON_VARIANT, PRIMARY_VARIANT, RED_VARIANT, SECONDARY_VARIANT, VARIANT,
)
from whisperwriter.ui import theme  # noqa: E402
from theme_support import apply_theme_fresh  # noqa: E402

VARIANTS = (None, PRIMARY_VARIANT, SECONDARY_VARIANT, RED_VARIANT, BASIC_VARIANT, ICON_VARIANT)


def themed(testcase):
    font, palette, sheet = APP.font(), APP.palette(), APP.styleSheet()

    def restore():
        theme.remove_theme_helpers(APP)
        set_style_sheet(APP, sheet)
        APP.setPalette(palette)
        APP.setFont(font)

    testcase.addCleanup(restore)
    return apply_theme_fresh(APP)


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class NoEdgeInTheStylesheet(unittest.TestCase):
    def test_no_button_rule_has_a_bottom_border_of_its_own(self):
        sheet = stylesheet.build_stylesheet(17)
        blocks = re.findall(r'(QPushButton[^{]*)\{([^}]*)\}', sheet)
        self.assertGreater(len(blocks), 10)      # control: the button rules were found
        for selector, body in blocks:
            if 'vtab' in selector or 'semanticRole' in selector:
                continue                 # the vertical tabs are their own component
            self.assertIsNone(re.search(r'border-bottom(-color|-width|-style)?\s*:', body),
                              selector.strip())

    def test_the_edge_tokens_are_gone(self):
        self.assertFalse(hasattr(tokens, 'BUTTON_EDGE'))
        self.assertFalse(hasattr(tokens, 'BUTTON_EDGE_PX'))
        self.assertFalse(hasattr(stylesheet, 'BUTTON_EDGE'))

    def test_a_keycap_is_not_a_button_and_keeps_its_own_thicker_bottom(self):
        self.assertEqual(tokens.KEYCAP_EDGE_PX, 2)
        sheet = stylesheet.build_stylesheet(17)
        self.assertRegex(sheet, r'QLabel\[semanticRole="key"\] \{[^}]*border-bottom: 2px')

    def test_the_basic_button_gives_up_the_ring_pixels_so_its_box_matches(self):
        sheet = stylesheet.build_stylesheet(17)
        block = re.search(r'QPushButton\[semantic="basic"\] \{([^}]*)\}', sheet).group(1)
        grey = re.search(r'QPushButton \{([^}]*)\}', sheet).group(1)
        vertical = int(re.search(r'padding: (\d+)px', grey).group(1))
        self.assertEqual(int(re.search(r'padding: (\d+)px', block).group(1)), vertical - 1)


class BoxSizeDoesNotChange(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.page = QWidget()
        self.addCleanup(self.page.deleteLater)
        self.layout = QVBoxLayout(self.page)

    def button(self, text, variant, enabled):
        b = QPushButton(text)
        if variant:
            b.setProperty(VARIANT, variant)
        b.setEnabled(enabled)
        self.layout.addWidget(b)
        return b

    def painted_rows(self, button):
        """The rows (top, bottom) where the button itself paints (a pixel that is not
        transparent), at a column clear of the rounded corners."""
        image = button.grab().toImage()
        x = min(image.width() - 1, 8)
        rows = [y for y in range(image.height()) if image.pixelColor(x, y).alpha() > 0]
        return (rows[0], rows[-1]) if rows else None

    def test_enabled_and_disabled_have_the_same_height_in_every_variant(self):
        for variant in VARIANTS:
            on = self.button('瀏覽', variant, True)
            off = self.button('清除', variant, False)
            self.page.show()
            APP.processEvents()
            for b in (on, off):
                b.ensurePolished()
            self.assertEqual(on.sizeHint().height(), off.sizeHint().height(), variant)
            self.assertEqual(on.height(), off.height(), variant)
            rows_on, rows_off = self.painted_rows(on), self.painted_rows(off)
            if variant != BASIC_VARIANT:       # a basic button is a ring: painted either way
                self.assertIsNotNone(rows_on, variant)
                self.assertIsNotNone(rows_off, variant)
            self.assertEqual(rows_on, rows_off, variant)

    def test_the_default_and_the_basic_button_are_as_tall_as_each_other(self):
        grey = self.button('瀏覽', None, True)
        basic = self.button('還原', BASIC_VARIANT, True)
        primary = self.button('確定', PRIMARY_VARIANT, True)
        for b in (grey, basic, primary):
            b.ensurePolished()
        self.assertEqual(grey.sizeHint().height(), basic.sizeHint().height())
        self.assertEqual(grey.sizeHint().height(), primary.sizeHint().height())

    def test_a_hovered_and_a_pressed_button_keep_the_box(self):
        b = self.button('瀏覽', None, True)
        self.page.show()
        APP.processEvents()
        height = b.height()
        b.setDown(True)
        APP.processEvents()
        self.assertEqual(b.height(), height)
        self.assertEqual(self.painted_rows(b)[0], 0)      # the fill reaches the top...
        self.assertEqual(self.painted_rows(b)[1], b.height() - 1)   # ...and the bottom row


class RedButton(unittest.TestCase):
    """#103: `.ui.red.button` (button.css): #db2828, hover #d01919, focus #ca1010, active #b21e1e,
    white text, and the disabled button is the red at opacity .45 over white."""

    def test_the_values_are_the_ones_of_the_vendored_fomantic_css(self):
        css = read('server', 'accounts', 'static', 'fomantic', 'fomantic.css')
        for token, rule in ((tokens.RED, '.ui.red.button,.ui.red.buttons .button{background-color:'),
                            (tokens.RED_HOVER, '.ui.red.button:hover,.ui.red.buttons .button:hover{background-color:'),
                            (tokens.RED_FOCUS, '.ui.red.button:focus,.ui.red.buttons .button:focus{background-color:'),
                            (tokens.RED_ACTIVE, '.ui.red.button:active,.ui.red.buttons .button:active{background-color:')):
            self.assertIn(rule + token.lower(), css, (token, rule))

    def test_the_disabled_colour_is_red_at_45_percent_over_white(self):
        red = tuple(int(tokens.RED[i:i + 2], 16) for i in (1, 3, 5))
        mixed = ''.join(f'{round(c * 0.45 + 255 * 0.55):02X}' for c in red)
        self.assertEqual(tokens.RED_DISABLED, '#' + mixed)

    def test_the_stylesheet_has_the_five_states(self):
        sheet = stylesheet.build_stylesheet(17)
        for suffix, colour in (('', tokens.RED), (':hover', tokens.RED_HOVER),
                               (':focus', tokens.RED_FOCUS), (':pressed', tokens.RED_ACTIVE),
                               (':disabled', tokens.RED_DISABLED)):
            self.assertRegex(sheet, r'QPushButton\[semantic="red"\]' + suffix + r' \{[^}]*background-color: '
                             + colour, suffix)


class DocsAndRules(unittest.TestCase):
    def test_the_rule_names_the_fomantic_button(self):
        text = read('.claude', 'rules', 'ui-design.md')
        self.assertIn('Fomantic button: no border, no bottom edge', text)
        self.assertNotIn('darker bottom edge', text)

    def test_the_theme_doc_has_no_edge_token_any_more(self):
        text = read('docs', 'ui-theme.md')
        self.assertNotIn('`BUTTON_EDGE`', text)
        self.assertNotIn('`BUTTON_EDGE_PX`', text)
        self.assertIn('KEYCAP_EDGE_PX', text)


if __name__ == '__main__':
    unittest.main()
