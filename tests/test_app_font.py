# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#50: the application font is Lato (fomantic-qt's bundled LatoLatin) for Latin text and digits,
with Chinese falling back through Noto Sans CJK TC, Noto Sans TC, Microsoft JhengHei and
PingFang TC (the order of the account pages' font stack, #39). The names live in one place,
`ui/theme.py`, and the frozen app carries the font files.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_app_font
"""
import contextlib
import io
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


class AFontThatDoesNotLoadIsNeverFatal(unittest.TestCase):
    """0.3.0-rc.5, the update test of the Windows MSI job: the program msiexec started again after
    an in-app update died in `theme.app_font_families` with "RuntimeError: Qt could not load font
    ...LatoLatin-Regular.woff2". A typeface is not worth the program: a failed load is retried
    a few times (a file just written, or still being scanned), then the platform's UI font takes
    Lato's place, the failure is written to the log, and it is reported through error_log (#69)
    once."""

    def setUp(self):
        theme.reset_font_state()
        self.addCleanup(theme.reset_font_state)
        self.sleeps = []
        self.lines = []
        self.reports = []

    def run_it(self, load):
        return theme.lato_family(load=load, sleep=self.sleeps.append, log=self.lines.append,
                                 report=lambda exc, **kw: self.reports.append((exc, kw)))

    @staticmethod
    def never():
        def load():
            raise RuntimeError('Qt could not load font C:/x/LatoLatin-Regular.woff2')
        return load

    def test_a_load_that_works_is_the_family_and_reports_nothing(self):
        self.assertEqual(self.run_it(lambda: 'LatoLatin'), 'LatoLatin')
        self.assertEqual((self.sleeps, self.reports), ([], []))

    def test_a_failure_that_clears_up_is_retried_and_not_reported(self):
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError('locked')
            return 'LatoLatin'
        self.assertEqual(self.run_it(flaky), 'LatoLatin')
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(self.sleeps), 2)
        self.assertEqual(self.reports, [])

    def test_a_failure_that_stays_gives_no_family_and_is_reported_once(self):
        self.assertIsNone(self.run_it(self.never()))
        self.assertEqual(len(self.sleeps), theme.FONT_LOAD_TRIES - 1)
        self.assertGreater(sum(self.sleeps), 0)
        self.assertEqual(len(self.reports), 1)
        exc, kw = self.reports[0]
        self.assertIsInstance(exc, RuntimeError)
        self.assertEqual(kw, {'stage': 'font'})
        self.assertTrue(any('LatoLatin-Regular.woff2' in line for line in self.lines), self.lines)

    def test_the_answer_is_remembered_so_apply_theme_twice_reports_once(self):
        load = self.never()
        self.run_it(load)
        self.run_it(load)
        self.run_it(lambda: 'LatoLatin')        # not asked again
        self.assertEqual(len(self.reports), 1)

    def test_the_simulate_switch_makes_the_real_loader_fail_on_every_try(self):
        from whisperwriter import simulate
        simulate.disarm()
        self.addCleanup(simulate.disarm)
        simulate.arm('font')
        family = theme.lato_family(sleep=self.sleeps.append, log=self.lines.append,
                                   report=lambda exc, **kw: self.reports.append((exc, kw)))
        self.assertIsNone(family)
        self.assertEqual(len(self.sleeps), theme.FONT_LOAD_TRIES - 1)     # failed on every try
        self.assertEqual(len(self.reports), 1)
        exc, kw = self.reports[0]
        self.assertTrue(getattr(exc, 'simulated', False))
        self.assertEqual(kw, {'stage': 'font'})
        self.assertEqual(simulate.armed(), [])                            # spent: one start only

    def test_without_the_switch_the_real_loader_gives_lato(self):
        from whisperwriter import simulate
        simulate.disarm()
        self.assertEqual(theme.lato_family(sleep=self.sleeps.append, log=self.lines.append,
                                           report=lambda *a, **k: self.reports.append(a)),
                         'LatoLatin')
        self.assertEqual(self.reports, [])

    def test_a_reporter_that_raises_does_not_take_the_program_down(self):
        def broken(exc, **kw):
            raise OSError('disk full')
        self.assertIsNone(theme.lato_family(load=self.never(), sleep=lambda s: None,
                                            log=self.lines.append, report=broken))

    def test_the_families_then_start_with_the_platform_font_and_keep_the_cjk_fallbacks(self):
        families = theme.app_font_families(load=self.never(), sleep=lambda s: None,
                                           log=lambda line: None, report=lambda *a, **k: None)
        self.assertEqual(families[1:], list(theme.CJK_FALLBACK_FAMILIES))
        self.assertNotEqual(families[0], 'LatoLatin')
        self.assertTrue(families[0])

    def test_apply_theme_survives_a_font_that_cannot_load(self):
        import fomantic_qt
        font, palette, sheet = APP.font(), APP.palette(), APP.styleSheet()

        def restore():
            theme.remove_theme_helpers(APP)
            APP.setStyleSheet(sheet)
            APP.setPalette(palette)
            APP.setFont(font)
        self.addCleanup(restore)
        real = fomantic_qt.load_fonts
        fomantic_qt.load_fonts = self.never()
        self.addCleanup(setattr, fomantic_qt, 'load_fonts', real)
        old_sleep = theme.FONT_LOAD_DELAY_S
        theme.FONT_LOAD_DELAY_S = 0
        self.addCleanup(setattr, theme, 'FONT_LOAD_DELAY_S', old_sleep)
        from whisperwriter import error_log
        seen = []
        real_report = error_log.report
        error_log.report = lambda exc, stage=None, fallback=None: seen.append((exc, stage))
        self.addCleanup(setattr, error_log, 'report', real_report)
        with contextlib.redirect_stdout(io.StringIO()):
            base_px = theme.apply_theme(APP)
        self.assertGreater(base_px, 0)
        self.assertEqual(APP.font().families()[1:], list(theme.CJK_FALLBACK_FAMILIES))
        self.assertNotEqual(APP.font().family(), 'LatoLatin')
        self.assertEqual([stage for _, stage in seen], ['font'])


class FontFailureInTheErrorLog(unittest.TestCase):
    def test_a_font_failure_is_its_own_category_and_code(self):
        from whisperwriter import error_log
        self.assertEqual(error_log.classify(RuntimeError('Qt could not load font x.woff2'),
                                            stage='font'), ('font', 'font'))
        self.assertIn('font', error_log.CATEGORIES)
        self.assertIn('font', error_log.CODES)
        for text in (error_log.code_title('font'), error_log.code_summary('font'),
                     error_log.code_advice('font'), error_log.code_hint('font'),
                     error_log.category_label('font'), error_log.category_name('font')):
            self.assertTrue(text)


if __name__ == '__main__':
    unittest.main()
