# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/window_screenshots.py (#16, Task A0): one PNG per scene and page of the semantic-gap
walk, at a chosen device pixel ratio, rendered from synthetic data only.

Every later fomantic-qt family task attaches before/after sets made by this tool, so what is
pinned here is that the set is COMPLETE (the names the walk's scenes report, nothing missing,
nothing extra), that each image is a real picture, and that 1.5x and 2.0x (a 4K monitor at 200 %,
#45) are the same window drawn at 1.5 and 2 times the pixels. `--baseline` writes all of
BASELINE_SCALES.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_window_screenshots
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
import unittest.mock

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
    """Run the tool; `scale` None leaves out --scale (for --baseline in `extra`)."""
    environment = dict(os.environ, QT_QPA_PLATFORM='offscreen')
    environment.pop('QT_SCALE_FACTOR', None)
    scale_args = [] if scale is None else ['--scale', str(scale)]
    return subprocess.run(
        [sys.executable, TOOL, *scale_args, '--out', out, *extra],
        env=environment, capture_output=True, text=True, timeout=300)


def expected_stems():
    """The scene / page names the semantic-gap walk's scenes report, built here independently
    of the tool (a scene with pages is one picture per page, every other scene one picture)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    from whisperwriter import i18n
    from theme_support import apply_theme_fresh
    from whisperwriter.ui import theme
    from whisperwriter.ui.widgets.widget_lists import set_style_sheet   # GC-safe (#119)
    import semantic_gap as gap
    import window_screenshots as shots
    # apply_theme sets the application's font, palette and stylesheet for good: put them back,
    # or a later module of the same test shard sees the themed font (measured: the settings
    # widget rules and the heatmap column widths then differ by a pixel)
    saved = app.font(), app.palette(), app.styleSheet()
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    apply_theme_fresh(app)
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
        for scale in ('1.0', '1.5', '2.0'):
            out = os.path.join(cls.tmp.name, scale)
            done = run_tool(scale, out)
            assert done.returncode == 0, done.stderr[-3000:]
            cls.dirs[scale] = out

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def files(self, scale):
        return sorted(name for name in os.listdir(self.dirs[scale]) if name.endswith('.png'))

    def test_every_scene_renders_at_every_scale(self):
        expected = expected_stems()
        self.assertGreaterEqual(len(expected), 18)           # control: the walk saw the app
        self.assertIn('main-window--狀態', expected)          # a known page, by name
        self.assertEqual(len(set(expected)), len(expected), 'two scenes would share a file')
        for scale in ('1.0', '1.5', '2.0'):
            self.assertEqual(self.files(scale), sorted(f'{stem}@{scale}.png' for stem in expected))
            for name in self.files(scale):
                path = os.path.join(self.dirs[scale], name)
                self.assertGreater(os.path.getsize(path), 200, name)
                width, height = png_size(path)
                self.assertTrue(width > 20 and height > 20, f'{name}: {width} x {height}')

    def test_a_scaled_picture_is_the_same_window_at_that_many_times_the_pixels(self):
        # the per-scene comparison: 1.5 (a laptop) and 2.0 (a 4K monitor at 200 %, #45) against 1.0
        for scale in (1.5, 2.0):
            compared = 0
            for name in self.files('1.0'):
                stem = name.removesuffix('@1.0.png')
                w1, h1 = png_size(os.path.join(self.dirs['1.0'], name))
                ws, hs = png_size(os.path.join(self.dirs[str(scale)], f'{stem}@{scale}.png'))
                self.assertLessEqual(abs(ws - round(scale * w1)), 1, f'{stem}@{scale}: {w1} -> {ws}')
                self.assertLessEqual(abs(hs - round(scale * h1)), 1, f'{stem}@{scale}: {h1} -> {hs}')
                compared += 1
            self.assertGreaterEqual(compared, 18)            # control: the loop compared something

    def test_baseline_renders_the_whole_set_of_scales_into_one_folder(self):
        import window_screenshots as shots
        self.assertEqual(shots.BASELINE_SCALES, (1.0, 1.5, 2.0))
        with tempfile.TemporaryDirectory() as out:
            done = run_tool(None, out, '--baseline', '--scene', 'modal / confirm')
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            self.assertEqual(sorted(os.listdir(out)),
                             ['modal-confirm@1.0.png', 'modal-confirm@1.5.png',
                              'modal-confirm@2.0.png'])

    def test_one_scale_or_the_baseline_but_not_neither_nor_both(self):
        with tempfile.TemporaryDirectory() as out:
            for extra in (('--baseline', '--scale', '1.0'), ()):
                done = run_tool(None, out, *extra)
                self.assertNotEqual(done.returncode, 0, extra)
                self.assertIn('either --scale or --baseline', done.stderr)
            self.assertEqual(os.listdir(out), [])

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


class SettleEndsTheTransitions(unittest.TestCase):
    def test_a_component_in_the_middle_of_a_transition_is_pictured_at_its_end(self):
        """fomantic-qt 0.17.0 keeps an animation below the application, not below its widget."""
        from PySide6.QtWidgets import QApplication, QWidget
        from fomantic_qt.input import Input
        import window_screenshots as shots
        app = QApplication.instance() or QApplication(sys.argv)
        window = QWidget()
        self.addCleanup(window.deleteLater)
        field = Input(parent=window)
        window.show()
        self.addCleanup(window.close)
        app.processEvents()
        field.set_error(True)
        running = [a for a in shots.all_animations(app, [window]) if a.state() == a.State.Running]
        self.assertTrue(running)            # control: there is a transition to end
        shots._settle(app, [window])
        self.assertEqual([a for a in running if a.state() == a.State.Running], [])


class SettleWaitsForALoadingWindow(unittest.TestCase):
    """A window that reads its data on a thread must be loaded before it is pictured (#239).

    The listen window of the eval tool shows 「載入中」 until its queue has been read and is then
    365 logical px high instead of 419; on a CI runner the 1.5 picture caught the first state and
    was 548 px high instead of 628, so `test_a_scaled_picture_is_the_same_window...` failed once
    in about twelve full runs. The window says it is ready with `is_ready`."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def heights(self, delay_s):
        """(height at the first look, height once settled) of the real listen window, with its
        queue read after `delay_s`."""
        import time
        import window_screenshots as shots
        from whisperwriter.evalset import store, ui
        real = store.listen_queue

        def slow(*args, **kwargs):
            time.sleep(delay_s)
            return real(*args, **kwargs)

        with tempfile.TemporaryDirectory() as rec, \
                unittest.mock.patch.object(store, 'listen_queue', slow):
            window = ui.ListenWindow(rec)
            try:
                window.show()
                self.app.processEvents()
                first = window.height()
                shots._settle(self.app, [window])
                self.assertTrue(window.is_ready)
                return first, window.height()
            finally:
                window.close()
                window.deleteLater()

    def test_a_slow_load_gives_the_same_window_as_a_fast_one(self):
        _, fast = self.heights(0)
        first, slow = self.heights(0.6)
        self.assertEqual(slow, fast)
        self.assertGreater(fast, 100)          # control: a real window, not an empty one
        # control: a look at the first moment of the slow load is of another size, so the
        # equality above is not one of two windows that never differ
        self.assertNotEqual(first, slow)

    def test_a_window_that_never_gets_ready_is_an_error_not_a_picture(self):
        import window_screenshots as shots
        from PySide6.QtWidgets import QWidget
        stuck = QWidget()
        stuck.is_ready = False
        try:
            with self.assertRaises(RuntimeError) as caught:
                shots._settle(self.app, [stuck], ready_limit_s=0.2)
            self.assertIn('not ready', str(caught.exception))
        finally:
            stuck.deleteLater()


if __name__ == '__main__':
    unittest.main()
