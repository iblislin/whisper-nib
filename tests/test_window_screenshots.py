# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/window_screenshots.py (#16, Task A0): one PNG per scene and page of the semantic-gap
walk, at a chosen device pixel ratio, rendered from synthetic data only.

Every later fomantic-qt family task attaches before/after sets made by this tool, so what is
pinned here is that the set is COMPLETE (the names the walk's scenes report, nothing missing,
nothing extra), that each image is a real picture, and that 1.5x is the same window drawn at
1.5 times the pixels.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_window_screenshots
(each scale renders in a child process, as the tool does from the command line: the pixel ratio
is fixed when the QApplication is created).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import struct
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
TOOL = os.path.join(REPO, 'tools', 'window_screenshots.py')


def png_size(path):
    """(width, height) from the IHDR chunk."""
    with open(path, 'rb') as f:
        head = f.read(24)
    assert head[:8] == PNG_SIGNATURE, f'{path} is not a PNG'
    return struct.unpack('>II', head[16:24])


def run_tool(scale, out, *extra):
    environment = dict(os.environ, QT_QPA_PLATFORM='offscreen')
    environment.pop('QT_SCALE_FACTOR', None)
    return subprocess.run(
        [sys.executable, TOOL, '--scale', str(scale), '--out', out, *extra],
        env=environment, capture_output=True, text=True, timeout=300)


def expected_stems():
    """The scene / page names the semantic-gap walk's scenes report, built here independently
    of the tool (a scene with pages is one picture per page, every other scene one picture)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    from whisperwriter import i18n
    from whisperwriter.ui import theme
    from whisperwriter.ui.widgets.widget_lists import set_style_sheet   # GC-safe (#119)
    import semantic_gap as gap
    import window_screenshots as shots
    # apply_theme sets the application's font, palette and stylesheet for good: put them back,
    # or a later module of the same test shard sees the themed font (measured: the settings
    # widget rules and the heatmap column widths then differ by a pixel)
    saved = app.font(), app.palette(), app.styleSheet()
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    theme.apply_theme(app)
    scenes = gap.Scenes()
    patches = scenes.patches()
    for patch in patches:
        patch.start()
    try:
        names = []
        for name, _window, _extra, pages in scenes.build():
            if pages:
                names += shots.page_stems(name, [title for title, _page in pages])
            else:
                names.append(shots.stem(name))
        return names
    finally:
        for patch in patches:
            patch.stop()
        scenes.close()
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
        set_style_sheet(app, saved[2])
        app.setPalette(saved[1])
        app.setFont(saved[0])


class Stems(unittest.TestCase):
    def test_a_stem_is_a_file_name_that_keeps_chinese_page_titles(self):
        import window_screenshots as shots
        self.assertEqual(shots.stem('modal / confirm'), 'modal-confirm')
        self.assertEqual(shots.stem('main window', '狀態'), 'main-window--狀態')

    def test_two_tabs_with_one_title_get_two_files(self):
        import window_screenshots as shots
        self.assertEqual(shots.page_stems('main window', ['修正', '更新', '修正']),
                         ['main-window--修正', 'main-window--更新', 'main-window--修正-2'])

    def test_distinct_scenes_never_share_a_stem(self):
        import window_screenshots as shots
        self.assertNotEqual(shots.stem('updates page / download'),
                            shots.stem('updates page / download failed'))


class Render(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dirs = {}
        for scale in ('1.0', '1.5'):
            out = os.path.join(cls.tmp.name, scale)
            done = run_tool(scale, out)
            assert done.returncode == 0, done.stderr[-3000:]
            cls.dirs[scale] = out

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def files(self, scale):
        return sorted(name for name in os.listdir(self.dirs[scale]) if name.endswith('.png'))

    def test_every_scene_renders_at_both_scales(self):
        expected = expected_stems()
        self.assertGreaterEqual(len(expected), 18)           # control: the walk saw the app
        self.assertIn('main-window--狀態', expected)          # a known page, by name
        self.assertEqual(len(set(expected)), len(expected), 'two scenes would share a file')
        for scale in ('1.0', '1.5'):
            self.assertEqual(self.files(scale), sorted(f'{stem}@{scale}.png' for stem in expected))
            for name in self.files(scale):
                path = os.path.join(self.dirs[scale], name)
                self.assertGreater(os.path.getsize(path), 200, name)
                width, height = png_size(path)
                self.assertTrue(width > 20 and height > 20, f'{name}: {width} x {height}')

    def test_1_5x_is_the_same_window_at_one_and_a_half_times_the_pixels(self):
        wide = 0
        for name in self.files('1.0'):
            stem = name.removesuffix('@1.0.png')
            w1, h1 = png_size(os.path.join(self.dirs['1.0'], name))
            w15, h15 = png_size(os.path.join(self.dirs['1.5'], f'{stem}@1.5.png'))
            self.assertLessEqual(abs(w15 - round(1.5 * w1)), 1, f'{stem}: {w1} -> {w15}')
            self.assertLessEqual(abs(h15 - round(1.5 * h1)), 1, f'{stem}: {h1} -> {h15}')
            wide += 1
        self.assertGreaterEqual(wide, 18)                    # control: the loop compared something

    def test_a_named_scene_renders_alone(self):
        with tempfile.TemporaryDirectory() as out:
            done = run_tool('1.0', out, '--scene', 'modal / confirm')
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            self.assertEqual(sorted(os.listdir(out)), ['modal-confirm@1.0.png'])
            self.assertIn(os.path.join(out, 'modal-confirm@1.0.png'), done.stdout)

    def test_lang_en_draws_the_same_scenes_with_english_texts(self):
        """--lang en: the same number of pictures, each real, and the pictures differ from the
        zh_TW ones (a run that ignored the option would write the same bytes)."""
        with tempfile.TemporaryDirectory() as out:
            done = run_tool('1.0', out, '--lang', 'en')
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            english = sorted(name for name in os.listdir(out) if name.endswith('.png'))
            chinese = self.files('1.0')
            self.assertGreaterEqual(len(english), 18)        # control: the walk saw the app
            self.assertEqual(len(english), len(chinese))
            self.assertIn('main-window--status@1.0.png', english)   # page names follow the language
            self.assertNotIn('main-window--狀態@1.0.png', english)
            # two scenes whose texts come from the catalogue (the modal / confirm and tray-menu
            # scenes have Chinese texts hard-coded in tools/semantic_gap.py, so they are the
            # same picture in both languages)
            for name in ('correction-popup@1.0.png', 'updates-page-download@1.0.png'):
                with open(os.path.join(out, name), 'rb') as a, \
                        open(os.path.join(self.dirs['1.0'], name), 'rb') as b:
                    self.assertFalse(a.read() == b.read(), f'{name}: same bytes in en and zh_TW')

    def test_an_unknown_language_is_refused(self):
        with tempfile.TemporaryDirectory() as out:
            done = run_tool('1.0', out, '--lang', 'fr')
            self.assertNotEqual(done.returncode, 0)
            self.assertEqual(os.listdir(out), [])

    def test_an_unknown_scene_is_an_error_not_an_empty_set(self):
        with tempfile.TemporaryDirectory() as out:
            done = run_tool('1.0', out, '--scene', 'no such scene')
            self.assertNotEqual(done.returncode, 0)
            self.assertIn('no such scene', done.stderr)


if __name__ == '__main__':
    unittest.main()
