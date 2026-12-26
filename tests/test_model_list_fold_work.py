# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#328: opening and closing the older rounds in the model list costs little on each frame. Counted
and not timed: until 0.4.0-rc.8 each of 20 frames blurred the shadow of the whole mode segment again
(147 million pixels for one opening) and measured every cell of the table again (22 layouts).
Until 0.4.0-rc.10 each frame laid the whole page out (256 layouts); now pictures of it slide
(ui/widgets/fold_slide.py). What is counted is in fixtures/model_list_fold_probe.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \\
          tests.test_model_list_fold_work
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(REPO, 'tests', 'fixtures', 'model_list_fold_probe.py')
FRAMES = 20     # at least so many: a slide takes 350 ms
SLIDES = ('first', 'open', 'close')


class OneOpening(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = {}
        for present in ('none', 'reported', 'all'):
            run = subprocess.run([sys.executable, PROBE, REPO, present], capture_output=True,
                                 text=True, timeout=240)
            lines = [line for line in run.stdout.splitlines() if line.startswith('{')]
            if run.returncode or not lines:
                raise AssertionError(f'the probe failed ({present}):\n{run.stdout[-2000:]}\n'
                                     f'{run.stderr[-4000:]}')
            cls.results[present] = json.loads(lines[-1])
        cls.slides = [(f'files: {present}, slide: {name}', result[name])
                      for present, result in cls.results.items() for name in SLIDES]

    def test_the_group_slid_and_the_counters_count(self):
        for which, slide in self.slides:
            self.assertGreaterEqual(slide['heights'], FRAMES, f'{which}: a new height on each frame')
            self.assertGreaterEqual(slide['segment_paints'], 1, which)
        for present, result in self.results.items():
            self.assertEqual([result[name]['phase'] for name in SLIDES],
                             ['open', 'open', 'closed'], present)
            for name in ('blurred_px', 'table_layouts', 'refreshes', 'file_calls'):
                self.assertGreater(result['control'].get(name, 0), 0, f'{present}: {name}')

    def test_a_count_that_comes_late_does_not_end_the_slide(self):
        for present, result in self.results.items():
            late = result['late']
            self.assertGreater(late['page_grew'], 0, f'{present}: control, the count is a line of its own')
            self.assertGreaterEqual(late['heights'], FRAMES, present)
            self.assertEqual(late['phase'], 'open', present)
            self.assertLessEqual(late['table_layouts'], 5, present)

    def test_no_frame_blurs_the_shadow_of_the_page(self):
        for which, slide in self.slides:
            self.assertLess(slide.get('blurred_px', 0), slide['segment_px'],
                            f'{which}: less in the whole slide than the segment once')

    def test_the_old_blur_of_the_page_is_found(self):
        for present, result in self.results.items():
            fault = result['fault']
            self.assertGreaterEqual(fault.get('blurred_px', 0), fault['segment_px'], present)

    def test_the_table_is_not_laid_out_on_each_frame(self):
        for which, slide in self.slides:
            self.assertLessEqual(slide['table_layouts'], 5, which)

    def test_the_page_is_painted_for_the_two_pictures_and_at_the_end_only(self):
        for which, slide in self.slides:
            self.assertLessEqual(slide['segment_paints'], 5, which)

    def test_the_page_is_laid_out_once(self):
        for which, slide in self.slides:
            if 'first' not in which:        # (then the cells of the group are shown for the first time)
                self.assertLessEqual(slide['layouts'], 30, which)

    def test_nothing_is_refreshed_or_read_from_the_disk(self):
        for which, slide in self.slides:
            self.assertEqual((slide.get('refreshes', 0), slide.get('file_calls', 0)), (0, 0), which)


if __name__ == '__main__':
    unittest.main()
