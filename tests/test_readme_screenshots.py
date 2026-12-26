# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/readme_screenshots.py (#81): the pictures of README.md and README.en.md are rendered from
synthetic data only, and the READMEs and the tool agree on which pictures exist. The READMEs
are short (#312): most of the pictures are in docs/guide-*.md and docs/en/guide-*.md, which count as a part
of the README of their language here.

What is pinned: the pictures are stored in Git LFS (`.gitattributes`), and a clone that has only
the 130-byte pointer files fails with a message that says so; every picture a README shows is a
PNG in docs/images and every picture the tool writes is shown by the README of its language (a
new picture needs a place in both); the
synthetic recordings folder holds the labels the Correction picture's statistics count; and a real
render (a child process, as the tool runs: the pixel ratio is fixed when the QApplication is
created) writes sane PNGs without touching a decoy home folder.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_readme_screenshots
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import json
import re
import struct
import subprocess
import tempfile
import unittest

from PySide6.QtGui import QImage

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import readme_screenshots as shots  # noqa: E402

NEEDS_LFS_PICTURES = True       # read by tools/run_tests_parallel.py: the job that has the pictures

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
IMAGES = os.path.join(REPO, 'docs', 'images')
README = {'zh_TW': 'README.md', 'en': 'README.en.md'}
LFS_POINTER_HEADER = b'version https://git-lfs.github.com/spec/v1'


def png_size(path):
    with open(path, 'rb') as f:
        head = f.read(max(24, len(LFS_POINTER_HEADER)))
    assert not head.startswith(LFS_POINTER_HEADER), (
        f'{os.path.relpath(path, REPO)} is a Git LFS pointer: run `git lfs install` once, '
        'then `git lfs pull` (docs/dev-setup.md). On GitHub only the job `timing` of tests.yml has the '
        'pictures; this module runs there')
    assert head[:8] == PNG_SIGNATURE, f'{path} is not a PNG'
    return struct.unpack('>II', head[16:24])


def referenced_images(readme):
    """The docs/images files a README shows (markdown image or <img>), together with those of its
    pages docs/guide-*.md or docs/en/guide-*.md."""
    pages = [(os.path.join(REPO, readme), 'docs/images/')]
    guides, images = (('en', 'guide-*.md'), '../images/') if readme == README['en'] else (('guide-*.md',), 'images/')
    pages += [(page, images) for page in glob.glob(os.path.join(REPO, 'docs', *guides))]
    found = set()
    for page, folder in pages:
        with open(page, encoding='utf-8') as f:
            found.update(re.findall(r'(?:\]\(|src=")' + folder + r'([^)"\s]+)', f.read()))
    return found


class GitLfs(unittest.TestCase):
    def test_gitattributes_routes_the_readme_pictures_to_lfs_and_leaves_assets_alone(self):
        def filter_of(path):
            done = subprocess.run(['git', 'check-attr', 'filter', '--', path], cwd=REPO,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip().rsplit(': ', 1)[-1]
        for name in sorted(os.listdir(IMAGES)):
            if name.endswith('.png'):
                self.assertEqual(filter_of(f'docs/images/{name}'), 'lfs', name)
        self.assertEqual(filter_of('docs/images/zh-TW-status.png'), 'lfs')        # control
        self.assertEqual(filter_of('docs/images/colab/step-1.png'), 'lfs')
        # the app ships these and the tests and PyInstaller read them from the checkout
        self.assertEqual(filter_of('assets/microphone.png'), 'unspecified')

    def test_a_pointer_file_fails_with_a_message_that_names_the_fix(self):
        with tempfile.TemporaryDirectory() as folder:
            pointer = os.path.join(folder, 'zh-TW-status.png')
            with open(pointer, 'w') as f:
                f.write(f'{LFS_POINTER_HEADER.decode()}\noid sha256:{"0" * 64}\nsize 12345\n')
            with self.assertRaises(AssertionError) as caught:
                png_size(pointer)
            self.assertIn('is a Git LFS pointer', str(caught.exception))
            self.assertIn('git lfs pull', str(caught.exception))

    def test_the_pictures_in_the_working_tree_are_real_pngs_not_pointers(self):
        names = [n for n in os.listdir(IMAGES) if n.endswith('.png')]
        self.assertGreaterEqual(len(names), 14)
        for name in names:
            png_size(os.path.join(IMAGES, name))


class Naming(unittest.TestCase):
    def test_a_picture_is_named_by_its_language_and_the_hero_by_its_own_pattern(self):
        self.assertEqual(shots.file_name('zh_TW', 'api'), 'zh-TW-api.png')
        self.assertEqual(shots.file_name('en', 'transcripts'), 'en-transcripts.png')
        self.assertEqual(shots.file_name('zh_TW', shots.HERO), 'main-window.zh-TW.png')
        self.assertEqual(shots.file_name('en', shots.HERO), 'main-window.en.png')


class ReadmesAndTool(unittest.TestCase):
    def test_the_pictures_name_the_newest_model_round(self):
        from whisperwriter import models
        self.assertEqual(shots.shared.MODEL_NAME, models.NEWEST.name)

    def test_every_picture_the_tool_writes_is_shown_by_the_readme_of_its_language(self):
        for language, readme in README.items():
            shown = referenced_images(readme)
            self.assertGreater(len(shown), 6, readme)        # control: the scan found them
            for shot in (shots.HERO,) + shots.PAGE_SHOTS:
                self.assertIn(shots.file_name(language, shot), shown, (readme, shot))

    def test_every_picture_a_readme_shows_is_a_png_in_the_repository(self):
        for readme in README.values():
            for name in referenced_images(readme):
                path = os.path.join(IMAGES, name)
                self.assertTrue(os.path.isfile(path), f'{readme} shows {name}')
                if not name.endswith('-preview-demo.webp'):     # (tests/test_readme_demo.py, #408)
                    png_size(path)

    def test_the_two_readmes_show_the_same_pictures_in_their_languages(self):
        def stems(readme, tag):
            return {name.replace(tag, '{}') for name in referenced_images(readme)}
        self.assertEqual(stems('README.md', 'zh-TW'), stems('README.en.md', 'en'))


class Recordings(unittest.TestCase):
    def test_the_labels_of_the_correction_picture_are_counted_by_the_statistics(self):
        from whisperwriter.ui import label_stats
        for language in ('zh_TW', 'en'):
            with tempfile.TemporaryDirectory() as folder:
                names = shots.write_recordings(folder, language)
                self.assertEqual(len(names), len(shots.TEXTS[language]['history']))
                with open(os.path.join(folder, 'corrections.jsonl'), encoding='utf-8') as f:
                    rows = [json.loads(line) for line in f]
                statuses = {row['wav']: row['action'] for row in rows}
                tally = label_stats.tally(statuses, seconds_of=lambda wav: 1.0)
                self.assertGreater(tally.corrected, 3)
                self.assertGreater(tally.exact, 3)
                self.assertEqual(tally.labelled, tally.corrected + tally.exact)
                # the dictation the picture selects has the corrected text on file
                shown = names[-1 - shots.TEXTS[language]['shown']]
                self.assertEqual(
                    [row['corrected'] for row in rows if row['wav'] == shown],
                    [shots.TEXTS[language]['corrected']])
                for name in names:
                    self.assertGreater(os.path.getsize(os.path.join(folder, name)), 44)

    def test_the_corrected_text_differs_from_what_was_recognised(self):
        for texts in shots.TEXTS.values():
            self.assertNotEqual(texts['history'][texts['shown']], texts['corrected'])


# Renders two pictures as the tool does on a holiday (the REC label's seasonal icons, #82) and
# reports what the label showed and the day of every transcript of the list.
ON_A_HOLIDAY = """
import datetime, json, os, sys, time
repo, out = sys.argv[1:]
sys.path[:0] = [os.path.join(repo, 'tools'), os.path.join(repo, 'src')]
import readme_screenshots as shots
shots.shared.isolate_environment(out)
from whisperwriter import seasonal
from whisperwriter.transcripts import store
from whisperwriter.ui import rec_indicator
seasonal.today = lambda: datetime.date(2026, 12, 25)
seen = {'icons': [], 'days': [], 'created': []}
update, create = rec_indicator.RecIndicator.updateStatus, store.TranscriptStore.create

def spy_update(self, status, *args):
    update(self, status, *args)
    if status == 'recording':
        seen['icons'].append(self.icon_name())

def spy_create(self, *args):
    record = create(self, *args)
    seen['created'].append(record.created)
    seen['days'].append(time.strftime('%Y-%m-%d', time.localtime(record.created)))
    return record

rec_indicator.RecIndicator.updateStatus = spy_update
store.TranscriptStore.create = spy_create
shots.render('en', 1.0, ('continuous', 'transcripts'), os.path.join(out, 'pictures'))
print('SEEN ' + json.dumps(seen))
"""


class SameOnAnyDay(unittest.TestCase):
    def test_a_retake_on_a_holiday_shows_the_normal_icon_and_the_fixed_day(self):
        from whisperwriter import seasonal
        self.assertTrue(seasonal.in_window(shots.datetime.date(2026, 12, 25)))     # control
        self.assertFalse(seasonal.in_window(shots.DAY))
        with tempfile.TemporaryDirectory() as out:
            done = subprocess.run(
                [sys.executable, '-c', ON_A_HOLIDAY, REPO, out],
                env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        lines = [line for line in done.stdout.splitlines() if line.startswith('SEEN ')]
        self.assertEqual(len(lines), 1, done.stdout[-2000:])
        seen = json.loads(lines[0][len('SEEN '):])
        self.assertEqual(seen['icons'], [seasonal.NORMAL])
        self.assertEqual(seen['days'], [shots.DAY.isoformat()] * 3)
        self.assertEqual(seen['created'], sorted(set(seen['created'])))     # the list's order


class Render(unittest.TestCase):
    def test_renders_pictures_and_leaves_a_decoy_home_alone(self):
        with tempfile.TemporaryDirectory() as decoy, tempfile.TemporaryDirectory() as out:
            appdata = os.path.join(decoy, 'AppData')
            os.makedirs(os.path.join(appdata, 'WhisperWriter'))
            canary = os.path.join(appdata, 'WhisperWriter', 'config.yaml')
            with open(canary, 'w') as f:
                f.write('canary: not-this-machines-config\n')
            before = os.stat(canary).st_mtime_ns
            environment = dict(os.environ, HOME=decoy, APPDATA=appdata, XDG_CONFIG_HOME=decoy,
                               QT_QPA_PLATFORM='offscreen')
            environment.pop('QT_SCALE_FACTOR', None)
            done = subprocess.run(
                [sys.executable, os.path.join(REPO, 'tools', 'readme_screenshots.py'),
                 '--lang', 'en', '--scale', '1.0', '--out', out,
                 '--shot', 'continuous', '--shot', 'correction', '--shot', 'round-label'],
                env=environment, capture_output=True, text=True, timeout=300)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            self.assertEqual(sorted(os.listdir(out)),
                             ['en-continuous.png', 'en-correction.png', 'en-round-label.png'])
            # #311: pixel ratio 2 although this process has 1, three states side by side, and
            # nothing behind them (the README is read on a white page and on a dark one)
            picture = os.path.join(out, 'en-round-label.png')
            width, height = png_size(picture)
            self.assertTrue(1100 < width < 2000 and 400 < height < 800, (width, height))
            image = QImage(picture)
            for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
                self.assertEqual(image.pixelColor(x, y).alpha(), 0, (x, y))
            below_the_logo = int(height * 0.565)    # on each disc, clear of logo, waveform and ring
            discs = [image.pixelColor(width * (2 * i + 1) // 6, below_the_logo) for i in range(3)]
            self.assertTrue(all(c.alpha() > 150 for c in discs), [c.name() for c in discs])
            self.assertGreater(discs[0].red() - discs[0].blue(), 100, 'recording is red')
            for disc in discs[1:]:
                self.assertLess(abs(disc.red() - disc.blue()), 20, 'the others are grey')
            width, height = png_size(os.path.join(out, 'en-correction.png'))
            self.assertEqual(height, shots.CORRECTION_HEIGHT)   # the page's own height at ratio 1
            self.assertGreater(width, 800)
            width, height = png_size(os.path.join(out, 'en-continuous.png'))
            self.assertTrue(500 < width < 1400 and 100 < height < 400, (width, height))
            self.assertEqual(os.stat(canary).st_mtime_ns, before)
            self.assertEqual(os.listdir(os.path.join(appdata, 'WhisperWriter')), ['config.yaml'])
            self.assertIn('en-correction.png', done.stdout)


if __name__ == '__main__':
    unittest.main()
