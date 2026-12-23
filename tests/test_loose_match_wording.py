# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 8: the replacements table says 「寬鬆比對」 ("Loose match"), never the stored DSL's `~`.
The stored format is unchanged (the DSL keeps `~`); only the one message that is about a cell
typed starting with `~` names the character.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_loose_match_wording.py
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
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_widgets as widgets  # noqa: E402


def editor(test):
    """The table of the replacements, as the 「詞庫」 page builds it (#224)."""
    made = widgets.make_list_editor('replacements', fill=True)
    test.addCleanup(made.deleteLater)
    return made


def header(editor, column):
    return editor.view.headerItem().text(column)


class Zh(unittest.TestCase):
    def test_the_column_header_reads_loose_match(self):
        self.assertEqual(header(editor(self), 2), '寬鬆比對')

    def test_the_validation_messages(self):
        v = widgets.validate_replacement
        self.assertEqual(v(('收按', '提案', True)), '寬鬆比對只能用於英數字的詞；中文請關掉「寬鬆比對」')
        self.assertEqual(v(('~a', 'b', False)), '「錯的」欄不能以 ~ 開頭；要寬鬆比對請打開「寬鬆比對」')

    def test_only_the_tilde_message_names_the_character(self):
        v = widgets.validate_replacement
        for row in (('收按', '提案', True), ('a=>b', 'c', False), ('foo', None, False),
                    ('  ', 'x', False)):
            self.assertNotIn('~', v(row), row)
        self.assertIn('~', v(('~a', 'b', False)))

    def test_the_loaded_config_message_has_no_tilde_either(self):
        message = config_models.replacements_error('~收按=>提案')
        self.assertIn('寬鬆比對', message)
        self.assertNotIn('~', message.replace('~收按', ''))

    def test_the_description_explains_it_in_words(self):
        text = config_models.PostProcessing.model_fields['replacements'].description
        self.assertNotIn('~', text)
        self.assertNotIn('Loose ~', text)
        for part in ('case is ignored', 'space may be missing or doubled', 'Latin letters and digits'):
            self.assertIn(part, text)
        # on the page the column's tooltip says it (#224)
        shown = editor(self).view.headerItem().toolTip(2)
        self.assertNotIn('~', shown)
        self.assertIn('大小寫', shown)

    def test_the_stored_format_keeps_the_tilde(self):
        self.assertEqual(widgets.replacement_item(('cloud code', 'Claude Code', True)),
                         '~cloud code=>Claude Code')
        self.assertEqual(widgets.parse_replacements('~cloud code=>Claude Code'),
                         [('cloud code', 'Claude Code', True)])


class English(unittest.TestCase):
    def setUp(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')

    def test_the_column_header(self):
        self.assertEqual(header(editor(self), 2), 'Loose match')

    def test_the_messages(self):
        v = widgets.validate_replacement
        self.assertEqual(v(('收按', '提案', True)),
                         'Loose match only works for Latin letters and digits; turn "Loose match" '
                         'off for Chinese')
        self.assertIn('~', v(('~a', 'b', False)))
        self.assertIn('"Loose match"', v(('~a', 'b', False)))


if __name__ == '__main__':
    unittest.main()
