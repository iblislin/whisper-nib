# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt.Message: Fomantic `ui message` (info / warning / positive), and the disabled
primary button at Fomantic's opacity .45 (rc.4 wave D).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -p test_semantic_message.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import stylesheet, tokens  # noqa: E402


class MessageComponent(unittest.TestCase):
    def test_header_text_and_variant(self):
        from whisperwriter.semantic_qt import Message
        m = Message('目前使用 Ctrl+Alt+Q', 'Win+Q 被檔案總管佔用', variant='warning')
        self.assertEqual(m.header_text(), '目前使用 Ctrl+Alt+Q')
        self.assertEqual(m.text(), 'Win+Q 被檔案總管佔用')
        self.assertEqual(m.property(stylesheet.ROLE), 'message')
        self.assertEqual(m.property('semanticMessage'), 'warning')
        m.set_variant('positive')
        self.assertEqual(m.property('semanticMessage'), 'positive')

    def test_no_header_hides_the_header_label(self):
        from whisperwriter.semantic_qt import Message
        m = Message(None, 'note')
        self.assertTrue(m.header.isHidden())
        m.set_header('h')
        self.assertFalse(m.header.isHidden())

    def test_actions_row(self):
        from whisperwriter.semantic_qt import Message
        m = Message('h', 't')
        button = QPushButton('go')
        m.add_action(button)
        self.assertIs(button.parentWidget().parentWidget(), m)

    def test_stylesheet_has_the_fomantic_colours(self):
        qss = stylesheet.build_stylesheet(17)
        for variant, (bg, text, border) in tokens.MESSAGE_VARIANTS.items():
            self.assertIn(f'QFrame[semanticRole="message"][semanticMessage="{variant}"]', qss)
            self.assertIn(bg, qss)
        self.assertEqual(tokens.MESSAGE_VARIANTS['info'], ('#F8FFFF', '#276F86', '#A9D5DE'))
        self.assertEqual(tokens.MESSAGE_VARIANTS['warning'], ('#FFFAF3', '#573A08', '#C9BA9B'))


class DisabledPrimaryButton(unittest.TestCase):
    def test_disabled_primary_is_primary_at_opacity_045_over_white(self):
        # Fomantic: .ui.button:disabled { opacity: .45 } -- not the full blue
        self.assertEqual(tokens.PRIMARY_DISABLED, '#9BC8EA')
        qss = stylesheet.build_stylesheet(17)
        block = qss.split('QPushButton[semantic="primary"]:disabled {', 1)[1].split('}', 1)[0]
        self.assertIn(tokens.PRIMARY_DISABLED, block)
        self.assertNotIn(f'background-color: {tokens.PRIMARY};', block)


if __name__ == '__main__':
    unittest.main()
