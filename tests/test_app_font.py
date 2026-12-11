# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#50: the application font is Lato (fomantic-qt's bundled LatoLatin) for Latin text and digits,
with Chinese falling back through Noto Sans CJK TC, Noto Sans TC, Microsoft JhengHei and
PingFang TC (the order of the account pages' font stack, #39). The names live in one place,
`ui/theme.py`, and the frozen app carries the font files.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_app_font
"""
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QFontDatabase, QTextLayout  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import fomantic_qt  # noqa: E402
from fomantic_qt import fonts as fqt_fonts  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402

STACK = ['LatoLatin', 'Noto Sans CJK TC', 'Noto Sans TC', 'Microsoft JhengHei', 'PingFang TC']


def glyph_families(font, text):
    """The family each run of `text` is drawn in, in order (the font Qt really picked per glyph,
    after fallback, not the family that was asked for)."""
    layout = QTextLayout(text, font)
    layout.beginLayout()
    layout.createLine()
    layout.endLayout()
    return [run.rawFont().familyName() for run in layout.glyphRuns()]


class ApplicationFont(unittest.TestCase):
    def setUp(self):
        font, palette, sheet = APP.font(), APP.palette(), APP.styleSheet()

        def restore():
            theme.remove_theme_helpers(APP)
            APP.setStyleSheet(sheet)
            APP.setPalette(palette)
            APP.setFont(font)

        self.addCleanup(restore)
        theme.apply_theme(APP)

    def test_the_families_are_exactly_the_stack_in_order(self):
        self.assertEqual(APP.font().families(), STACK)
        self.assertEqual(APP.font().family(), 'LatoLatin')

    def test_the_base_size_is_unchanged(self):
        self.assertEqual(APP.font().pointSize(), 13)
        self.assertEqual(theme.BASE_FONT_PT, 13)

    def test_latin_text_and_digits_are_drawn_in_lato(self):
        for text in ('Hello World', '0123456789', 'Model 3.14 ms'):
            self.assertEqual(set(glyph_families(APP.font(), text)), {'LatoLatin'}, text)

    def test_chinese_text_falls_back_to_the_first_installed_cjk_family(self):
        installed = set(QFontDatabase.families())
        expected = next((f for f in STACK[1:] if f in installed), None)
        for text in ('語音辨識', '「設定」，確定。'):
            used = set(glyph_families(APP.font(), text))
            self.assertNotIn('LatoLatin', used, 'Lato has no Han glyphs, so a fallback must draw this')
            if expected is not None:
                self.assertEqual(used, {expected}, text)

    def test_a_mixed_string_uses_lato_for_the_latin_part_and_the_fallback_for_the_rest(self):
        used = glyph_families(APP.font(), 'Whisper 模型 v3')
        self.assertIn('LatoLatin', used)
        self.assertTrue(any(f != 'LatoLatin' for f in used), used)

    def test_lato_is_fomantic_qts_own_registration_not_a_second_copy(self):
        self.assertEqual(fomantic_qt.load_fonts(), 'LatoLatin')
        self.assertEqual(theme.app_font_families()[0], fomantic_qt.load_fonts())
        # The faces are fomantic-qt's files, so the repository ships no Lato of its own.
        ours = [os.path.join(root, name)
                for root, dirs, names in os.walk(os.path.join(REPO, 'assets'))
                for name in names if 'lato' in name.lower()]
        self.assertEqual(ours, [])

    def test_fomantic_gets_the_same_first_family(self):
        import fomantic_qt.config as cfg
        self.assertEqual(cfg._family, APP.font().family())

    def test_the_theme_names_the_stack_in_one_place(self):
        self.assertEqual(list(theme.CJK_FALLBACK_FAMILIES), STACK[1:])
        pattern = re.compile(r'LatoLatin|Noto Sans|JhengHei|PingFang')
        found = {}
        root = os.path.join(REPO, 'src', 'whisperwriter')
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            for name in names:
                if not name.endswith('.py'):
                    continue
                path = os.path.join(folder, name)
                with open(path, encoding='utf-8') as f:
                    for number, line in enumerate(f, 1):
                        if pattern.search(line):
                            found.setdefault(os.path.relpath(path, root), []).append(number)
        # The one other mention is not a widget's font: the .ass subtitle export names the
        # font a video player draws the subtitles in.
        found.pop(os.path.join('transcripts', 'subtitles.py'), None)
        self.assertEqual(sorted(found), [os.path.join('ui', 'theme.py')], found)


class FontFilesInTheFrozenApp(unittest.TestCase):
    def test_the_spec_collects_fomantic_qts_data_files_and_modules(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("collect_data_files('fomantic_qt')", spec)
        self.assertIn("collect_submodules('fomantic_qt')", spec)

    def test_the_lato_files_and_their_licence_are_in_the_package_data(self):
        folder = fqt_fonts.FONT_DIR
        for name in (*fqt_fonts.FONT_FILES, fqt_fonts.ITALIC_FILE, 'LICENSE_Lato.txt'):
            self.assertTrue(os.path.isfile(os.path.join(folder, name)), name)

    def test_the_windows_licence_notices_carry_the_lato_licence_text(self):
        # The OFL asks for its text and the copyright line to go with every copy of the font.
        # fomantic-qt's own dist-info has no Lato licence, so the generic package walk would
        # leave it out of THIRD_PARTY_NOTICES.txt: a hand entry has to supply it.
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        self.addCleanup(sys.path.remove, os.path.join(REPO, 'packaging', 'windows'))
        import notices
        entries = notices.hand_entries(None, '', None, REPO)
        lato = [e for e in entries if e.name.startswith('Lato')]
        self.assertEqual(len(lato), 1, [e.name for e in entries])
        self.assertIn('OFL-1.1', lato[0].licence)
        body = lato[0].texts[0][1]
        self.assertIn('SIL OPEN FONT LICENSE Version 1.1', body)
        self.assertIn('Łukasz Dziedzic', body)
        # the text is the one that ships with the font files, byte for byte
        with open(os.path.join(fqt_fonts.FONT_DIR, 'LICENSE_Lato.txt'), encoding='utf-8') as f:
            self.assertEqual(body, f.read())
        self.assertEqual(notices.hand_problems(lato), [])
        # control: an entry without its text is a build failure
        bare = notices.Entry(lato[0].name, '', lato[0].licence, [], '')
        self.assertTrue(notices.hand_problems([bare]))

    def test_the_notices_cover_the_desktop_apps_use_of_lato(self):
        for name in ('NOTICE', 'LICENSING.md'):
            with open(os.path.join(REPO, name), encoding='utf-8') as f:
                text = f.read()
            self.assertIn('fomantic-qt', text.lower().replace('fomantic_qt', 'fomantic-qt'), name)
            self.assertRegex(text, r'(?s)Lato.{0,600}(desktop|桌面)', name)


if __name__ == '__main__':
    unittest.main()
