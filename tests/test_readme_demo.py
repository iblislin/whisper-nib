# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/readme_demo.py (#408): the moving picture of the live preview in README.md and README.en.md.

What is pinned: the times in the committed files, read from the files, lie on a grid of 1/60 s (an
even pace); they loop for ever, are not too large, and are stored in Git LFS; each README shows the picture of its language
with an alternative text and gives a still picture to a reader who asked for less motion; and the
scene, drawn from the recorded timeline, shows black and grey words in its first frame, ends with the
recorded text in the window, and closes its loop. The files are not drawn again here: that needs
Pillow, which the program does not have.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_readme_demo
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import re
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import preview_replay  # noqa: E402
import readme_demo as demo  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

NEEDS_LFS_PICTURES = True       # read by tools/run_tests_parallel.py: the job that has the pictures

README = {'zh_TW': 'README.md', 'en': 'README.en.md'}
MAX_BYTES = 3_200_000


def committed(language):
    return [os.path.join(REPO, 'docs', 'images', name) for name in demo.file_names(language)]


class Pace(unittest.TestCase):
    def test_the_rounding_of_the_times_never_adds_up(self):
        ends = demo.frame_ends(601)
        self.assertEqual(ends[59], 1000)
        self.assertEqual(ends[599], 10000)
        self.assertEqual({b - a for a, b in itertools.pairwise(ends)}, {16, 17})


class CommittedFiles(unittest.TestCase):
    def test_every_change_of_the_picture_is_on_the_grid_of_60_a_second(self):
        for language in demo.LANGUAGES:
            with self.subTest(language):
                found = demo.read_webp(committed(language)[0])
                self.assertEqual(found['loop'], 0, 'endless')
                self.assertEqual(found['size'], tuple(side * demo.SCALE for side in demo.SIZE))
                times = list(itertools.accumulate(found['durations']))
                self.assertGreater(len(times), 300)
                grid = set(demo.frame_ends(round(times[-1] * demo.FPS / 1000)))
                # (a frame that would equal the one before it is not in the file: that one stands longer)
                self.assertEqual([t for t in times if t not in grid], [])
                spoken = preview_replay.load(demo.TIMELINE)['seconds'] * 1000 / demo.SPEED
                self.assertTrue(spoken + 2000 < times[-1] < spoken + 4000, times[-1])

    def test_the_still_picture_has_the_same_size_and_does_not_move(self):
        for language in demo.LANGUAGES:
            moving, still = (demo.read_webp(path) for path in committed(language))
            self.assertEqual(still['size'], moving['size'])
            self.assertEqual((still['durations'], still['loop']), ([], None))

    def test_the_files_are_small_enough_and_in_lfs(self):
        for language in demo.LANGUAGES:
            for path in committed(language):
                self.assertLess(os.path.getsize(path), MAX_BYTES, path)
                done = subprocess.run(['git', 'check-attr', 'filter', '--', os.path.relpath(path, REPO)],
                                      cwd=REPO, capture_output=True, text=True, timeout=60)
                self.assertTrue(done.stdout.strip().endswith(': lfs'),done.stdout + done.stderr)


class Readmes(unittest.TestCase):
    def test_each_readme_shows_its_picture_and_a_still_one_for_less_motion(self):
        for language, readme in README.items():
            with self.subTest(readme):
                with open(os.path.join(REPO, readme), encoding='utf-8') as f:
                    text = f.read()
                moving, still = ('docs/images/' + name for name in demo.file_names(language))
                self.assertRegex(text, r'<picture><source media="\(prefers-reduced-motion: reduce\)" '
                                       + f'srcset="{re.escape(still)}">'
                                       + f'<img src="{re.escape(moving)}" alt="[^"]{{20,}}"')

    def test_each_readme_says_that_the_picture_is_faster_than_the_program(self):
        """Without it the picture would be taken for the real delay."""
        notes = {1: None, 2: {'zh_TW': '2 倍速播放', 'en': 'Played at twice the speed'}}
        self.assertIn(demo.SPEED, notes, 'another speed needs its words here and in both READMEs')
        for language, readme in README.items():
            with self.subTest(readme), open(os.path.join(REPO, readme), encoding='utf-8') as f:
                below = f.read().split(demo.file_names(language)[0], 1)[1].split('\n- ', 1)[0]
                for speed, words in notes.items():
                    if words is not None:
                        self.assertEqual(f'<sub>{words[language]}</sub>' in below, speed == demo.SPEED)


class TheScene(unittest.TestCase):
    """Drawn from the recorded timeline, frame by frame; the pictures themselves are not kept."""

    def scene(self, language):
        seen = []

        class Watched(demo.Scene):
            def draw(self, now, closed_ms):
                box = self.replay.frame()
                seen.append((now, box.text, list(box.settled), self.replay.badge.isVisible(),
                             tuple(self.replay.badge.shown_levels())))
                return super().draw(now, closed_ms) if len(seen) % 100 == 1 else None

        scene = Watched(language, preview_replay.load(demo.TIMELINE))
        pictures = list(scene.frames())
        scene.close()
        return scene, seen, pictures

    def test_the_scene(self):
        for language in demo.LANGUAGES:
            with self.subTest(language):
                scene, seen, pictures = self.scene(language)
                _now, text, settled, _label, _levels = seen[scene.first_picture]
                self.assertTrue(text)
                self.assertEqual(set(settled), {True, False}, 'black and grey words in the still picture')
                texts = [text for _n, text, _s, _l, _v in seen if text]
                self.assertEqual(texts[-1], ' '.join(scene.said['text'].split()))
                # the loop: label and box are away at both ends, with nothing but the window
                for now, text, _settled, label, _v in (seen[0], seen[-1]):
                    self.assertEqual((text, label), ('', False), now)
                # the take goes on by the same step from frame to frame, SPEED times as fast; the empty
                # window and the finished text do not, and the text stands long enough to be read
                times = [now for now, *_ in seen]
                shown = [i for i, (_n, text, _s, label, _v) in enumerate(seen) if text or label]
                take = times[shown[0]:shown[-1] + 1]
                for gap in (b - a for a, b in itertools.pairwise(take)):
                    self.assertAlmostEqual(gap, demo.SPEED * 1000 / demo.FPS, places=3)
                rest = times[shown[-1] + 1:]
                for gap in (b - a for a, b in itertools.pairwise(rest)):
                    self.assertAlmostEqual(gap, 1000 / demo.FPS, places=3)
                readable = len(rest) * 1000 / demo.FPS - demo.FADE_MS
                self.assertTrue(1500 <= readable <= 2100, readable)
                # the waveform: the bars go on evenly while somebody speaks
                spoken = [levels for now, _t, _s, _l, levels in seen
                          if 0 <= now < scene.timeline['seconds'] * 1000 - 50]
                each = demo.FPS // (demo.LEVELS_PER_SECOND * demo.SPEED)
                self.assertGreaterEqual(each, 1)
                self.assertGreater(len(set(spoken)), 0.9 * len(spoken) / each)
                self.assertEqual(pictures[0].width(), demo.SIZE[0] * demo.SCALE)

    def test_the_timeline_has_a_level_for_every_bar(self):
        for language in demo.LANGUAGES:
            timeline = preview_replay.load(demo.TIMELINE)
            self.assertAlmostEqual(len(timeline['levels']), timeline['seconds'] * demo.LEVELS_PER_SECOND,
                                   delta=1)
            self.assertTrue(all(0 <= level <= 1 for level in timeline['levels']))
            self.assertGreater(max(timeline['levels']), 0.2)


if __name__ == '__main__':
    unittest.main()
