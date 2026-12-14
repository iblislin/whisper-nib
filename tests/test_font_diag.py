# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
font_diag (0.3.0-rc.5 follow-up): what a process looks like when Qt cannot load the bundled font,
measured the same way in a normal start and in the program that msiexec starts again after an
in-app update, so the two can be compared in the CI log.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_font_diag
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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import font_diag  # noqa: E402


class Collect(unittest.TestCase):
    def setUp(self):
        self.lines = font_diag.collect()

    def text(self):
        return '\n'.join(self.lines)

    def test_it_says_which_qt_platform_and_font_database_it_runs_on(self):
        self.assertIn('platform: offscreen', self.text())
        self.assertRegex(self.text(), r'font families: \d+')

    def test_it_names_the_environment_variables_that_matter_with_values(self):
        os.environ['QT_FONTDIAG_PROBE'] = 'probe-value'
        self.addCleanup(os.environ.pop, 'QT_FONTDIAG_PROBE', None)
        text = '\n'.join(font_diag.collect())
        self.assertIn('QT_FONTDIAG_PROBE=probe-value', text)
        self.assertRegex(text, r'PATH length: \d+')

    def test_it_never_prints_a_value_outside_the_allow_list(self):
        os.environ['FONTDIAG_SECRET_TOKEN'] = 'do-not-print-this'
        self.addCleanup(os.environ.pop, 'FONTDIAG_SECRET_TOKEN', None)
        text = '\n'.join(font_diag.collect())
        self.assertIn('FONTDIAG_SECRET_TOKEN', text)       # its name is listed
        self.assertNotIn('do-not-print-this', text)         # its value is not

    def test_it_tries_the_bundled_faces_by_path(self):
        self.assertRegex(self.text(), r'FQTLatin-Regular\.ttf: .*addApplicationFont id -?\d+')

    def test_it_reports_a_system_font_as_a_control_when_there_is_one(self):
        self.assertIn('control', self.text())

    def test_the_ci_flag_writes_the_lines_and_the_application_font_outcome(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'diag.txt')
            self.assertEqual(font_diag.cli_main(['--font-diag', out]), 0)
            with open(out, encoding='utf-8') as f:
                text = f.read()
        self.assertIn('platform: offscreen', text)
        self.assertIn("latin_family: 'FQT Latin'", text)

    def test_it_never_raises(self):
        self.assertTrue(all(isinstance(line, str) for line in self.lines))


if __name__ == '__main__':
    unittest.main()
