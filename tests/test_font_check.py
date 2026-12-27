# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#483: the self-test of the frozen program loads every font and paints ticks on the real platform of Windows.
Here: what CI makes of such a report, and the process itself on "offscreen", as it is and with a font that Qt
does not load. That Qt on Windows refuses a .woff can only be seen on Windows (windows-msi.yml).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'src'))

import ci  # noqa: E402
from fake_font_check import BAD_0_25_0, GOOD  # noqa: E402
from whispernib import font_check, selftest, single_instance  # noqa: E402

# the process with a box whose mark cannot be painted, as in fomantic-qt 0.25.0 on Windows
RAISES = """
import sys
sys.path.insert(0, {src!r})
from fomantic_qt.checkbox import Checkbox
paint = Checkbox.paintEvent
def raises(self, event):
    if self.checkState().value:
        raise RuntimeError('Qt could not load Checkbox.woff')
    paint(self, event)
Checkbox.paintEvent = raises
from whispernib import font_check
sys.exit(font_check.cli_main(sys.argv[1:]))
"""


class Verdict(unittest.TestCase):
    def check(self, found):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            try:
                ci.check_fonts({'fonts': found})
            except SystemExit:
                return False, said.getvalue()
        return True, said.getvalue()

    def test_a_good_report_passes(self):
        self.assertTrue(self.check(GOOD)[0], self.check(GOOD)[1])

    def test_the_report_of_rc_1_fails_and_says_why(self):
        passed, said = self.check(BAD_0_25_0)
        self.assertFalse(passed)
        for words in ('does not load the font Checkbox.woff', 'RuntimeError: Qt could not load', '0xc0000409',
                      "'box ticked'"):
            self.assertIn(words, said)

    def test_each_fault_alone_fails(self):
        for fault in ({'fonts': {**GOOD['fonts'], 'NotoEmoji-subset.ttf': -1}}, {'boxes': {**GOOD['boxes'], 'dashed': 0}},
                      {'boxes': {'ticked': 40}}, {'errors': ['RuntimeError: x']}, {'platform': 'offscreen'},
                      {'fonts': {'FQTLatin-Bold.ttf': 1}}, {'exit': -1073740791}, {'exit': 'TimeoutExpired: x'},
                      {'step': 'box disabled'}):
            with self.subTest(fault):
                self.assertFalse(self.check({**GOOD, **fault})[0])

    def test_a_process_that_died_without_a_report_fails_with_clear_words(self):
        passed, said = self.check({'exit': -1073740791})
        self.assertFalse(passed)
        self.assertIn("ended with 0xc0000409 at the step 'none, no report'", said)
        self.assertFalse(self.check(None)[0], 'a self-test that does not say')

    def test_both_kinds_of_report_are_checked(self):
        from test_ci_app_only import full_report, no_model_report
        for check, make in ((ci.check_selftest_report, full_report), (ci.check_no_model_report, no_model_report)):
            with self.subTest(make.__name__), contextlib.redirect_stdout(io.StringIO()):
                for found, refused in ((GOOD, False), (BAD_0_25_0, True)):
                    report = make(fonts=found)
                    if 'server_log' in report:
                        self.addCleanup(os.remove, report['server_log'])
                    with self.assertRaises(SystemExit) if refused else contextlib.nullcontext():
                        check(report)


class Process(unittest.TestCase):
    def test_it_loads_the_fonts_and_paints_the_marks(self):
        with mock.patch.dict(os.environ, {'PYTHONPATH': os.pathsep.join(
                [os.path.join(REPO, 'src'), *filter(None, [os.environ.get('PYTHONPATH')])])}):
            found = font_check.run(platform='offscreen')            # through main.py, as the self-test does it
        self.assertEqual((found.get('exit'), found.get('step'), found.get('errors')), (0, 'done', []), found)
        self.assertEqual(found['platform'], 'offscreen')
        self.assertLessEqual({'WhisperNibLabel-Light.ttf', 'FQTLatin-Regular.ttf'}, set(found['fonts']))
        self.assertTrue(all(font_id >= 0 for font_id in found['fonts'].values()), found)
        for box in ('ticked', 'dashed', 'disabled'):
            self.assertGreater(found['boxes'][box], 5, found)

    def test_an_exception_in_a_paint_event_is_seen(self):
        """It may end the process too: then the report says how far it came."""
        found = font_check.run([sys.executable, '-c', RAISES.format(src=os.path.join(REPO, 'src'))],
                               platform='offscreen')
        self.assertTrue(any('Qt could not load Checkbox.woff' in e for e in found.get('errors', ())), found)
        said = io.StringIO()
        with contextlib.redirect_stdout(said), self.assertRaises(SystemExit):
            ci.check_fonts({'fonts': {**found, 'platform': 'windows'}})
        self.assertIn('Qt could not load', said.getvalue())

    def test_a_process_that_dies_or_hangs_gives_a_report_all_the_same(self):
        self.assertEqual(font_check.run([sys.executable, '-c', 'import os; os._exit(9)']), {'exit': 9})
        self.assertIn('TimeoutExpired', font_check.run([sys.executable, '-c', 'import time; time.sleep(60)'],
                                                       timeout=0.5)['exit'])
        self.assertIn('FileNotFoundError', font_check.run([os.path.join(REPO, 'no-such-program')])['exit'])

    def test_the_self_test_asks_for_the_real_platform_and_only_on_windows(self):
        for platform, wanted in (('win32', GOOD), ('linux', None)):
            report = {}
            with mock.patch.object(font_check, 'run', return_value=GOOD) as run, \
                    contextlib.redirect_stdout(io.StringIO()):
                selftest.add_fonts(report, platform)
            self.assertEqual(report, {'fonts': wanted})
            self.assertEqual(run.call_args_list, [mock.call()] if wanted else [])
        self.assertEqual(font_check.run.__defaults__[1], 'windows')

    def test_the_program_knows_the_flag_and_takes_no_lock_for_it(self):
        self.assertIn(font_check.FLAG, single_instance.HEADLESS_FLAGS)
        with open(os.path.join(REPO, 'src', 'whispernib', 'main.py'), encoding='utf-8') as f:
            self.assertIn(f"elif '{font_check.FLAG}' in sys.argv:", f.read())


if __name__ == '__main__':
    unittest.main()
