# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 10: buttons lose the 2 px bottom edge, as Fomantic 2.9.4's `.ui.button` has none (its
inset shadow has a 0 offset, and a disabled button only fades): every variant and state keeps
one box size. Since #199 the buttons are fomantic-qt's (tests/test_widgets_buttons.py pins the
one box size); what is left here is the stylesheet of the raw QPushButtons that remain and the
red button's values.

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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import stylesheet, tokens  # noqa: E402


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class NoEdgeInTheStylesheet(unittest.TestCase):
    def test_no_button_rule_has_a_bottom_border_of_its_own(self):
        sheet = stylesheet.build_stylesheet(17)
        blocks = re.findall(r'(QPushButton[^{]*)\{([^}]*)\}', sheet)
        self.assertGreater(len(blocks), 4)       # control: the button rules were found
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
