# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#16 (Task A2, Z): the app-owned infrastructure no longer lives in semantic_qt, and the theme
configures fomantic-qt at the app's font before any fomantic widget exists.

fomantic-qt's em size and font family are process-wide and frozen by the first widget, so the
test that builds a fomantic widget runs in its own interpreter: it cannot freeze the
configuration of the shard that happens to run it, and it observes the real order (theme first,
widget second) from a clean state.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_fomantic_theme
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
PACKAGE = os.path.join(SRC, 'whisperwriter')
sys.path.insert(0, SRC)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

def run_probe(code):
    """Run `code` in a fresh interpreter (QApplication + the real theme); return its stdout."""
    script = textwrap.dedent(f'''
        import sys
        sys.path.insert(0, {SRC!r})
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QFontInfo
        app = QApplication([])
    ''') + textwrap.dedent(code)
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', HOME=tmp, XDG_CONFIG_HOME=tmp)
        done = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True,
                              env=env, timeout=120)
    if done.returncode:
        raise AssertionError(f'probe failed:\n{done.stdout}\n{done.stderr}')
    # the program's own `fonts: loaded 'FQT Latin'` log line is not the probe's output
    return [line for line in done.stdout.strip().splitlines() if not line.startswith('fonts: ')]


class FomanticIsConfiguredFromTheTheme(unittest.TestCase):
    def test_apply_theme_configures_fomantic_at_the_app_font(self):
        out = run_probe('''
            from whisperwriter.ui import theme
            theme.apply_theme(app)
            from fomantic_qt.button import Button
            button = Button('確定')
            print(button.font().pixelSize(), QFontInfo(app.font()).pixelSize())
            print(button.font().family() + '|' + app.font().family())
        ''')
        made, app_px = (int(x) for x in out[0].split())
        self.assertEqual(made, app_px)
        self.assertGreater(app_px, 14, 'control: the app font is larger than fomantic-qt default')
        family_made, family_app = out[1].split('|')
        self.assertTrue(family_app, 'control: the app has a font family')
        self.assertEqual(family_made, family_app)

    def test_configure_runs_before_any_fomantic_widget_exists(self):
        """After apply_theme nothing froze the configuration yet: a different later call would
        still be accepted until the first widget is built, so apply_theme must have set it
        already (root_px is the app's pixel size) without building a widget itself."""
        out = run_probe('''
            from whisperwriter.ui import theme
            import fomantic_qt.config as cfg
            theme.apply_theme(app)
            print(cfg._frozen)
            print(cfg._em_px, QFontInfo(app.font()).pixelSize())
            print(','.join(cfg._families) + '|' + ','.join(app.font().families()))
        ''')
        self.assertEqual(out[0], 'False', 'apply_theme must not build a fomantic widget')
        em, app_px = out[1].split()
        self.assertEqual(float(em), float(app_px))
        configured, app_families = out[2].split('|')
        self.assertIn(',', app_families, 'control: the app has a CJK fallback')
        self.assertEqual(configured, app_families)

    def test_fomantic_is_configured_before_the_application_changes(self):
        """A style, palette or font change of the application re-lays out every window that is
        already alive; when one holds a fomantic-qt widget (the settings window's slider and
        download rows) it reads the em and freezes the configuration, so a later `configure`
        raised (test_settings_rc4d after #16 F9). apply_theme therefore configures first: at
        each of those events the root em is already the app's and the configuration is open."""
        out = run_probe('''
            from PySide6.QtCore import QEvent, QObject
            from whisperwriter.ui import theme
            import fomantic_qt.config as cfg
            seen = []
            watched = (QEvent.Type.ApplicationFontChange, QEvent.Type.ApplicationPaletteChange,
                       QEvent.Type.StyleChange)

            class Watch(QObject):
                def eventFilter(self, obj, event):
                    if event.type() in watched:
                        seen.append((event.type().name, cfg._em_px > 14, cfg._frozen))
                    return False

            watch = Watch()
            app.installEventFilter(watch)
            theme.apply_theme(app)
            kinds = {kind for kind, _big, _frozen in seen}
            print(sorted(kinds))
            print(all(big and not frozen for _kind, big, frozen in seen))
        ''')
        self.assertIn('ApplicationFontChange', out[0], 'control: the font change was seen')
        self.assertIn('ApplicationPaletteChange', out[0], 'control: the palette change was seen')
        self.assertEqual(out[1], 'True')
    def test_the_theme_configures_fomantic_before_it_changes_the_style_or_the_font(self):
        """A fomantic widget that already exists (a window kept from before) lays itself out when
        the style or the font changes and reads the root em doing so: configuring has to come
        first, or the theme fails with "must be called before the first widget" (#16 F7, seen in
        tests/test_settings_rc4d.py after a settings window with dividing headers)."""
        out = run_probe('''
            from whisperwriter.ui import theme
            order = []
            for name in ('configure_fomantic', 'set_style'):
                real = getattr(theme, name)
                setattr(theme, name, lambda *a, _n=name, _r=real, **k: (order.append(_n), _r(*a, **k))[1])
            font_set = app.setFont
            app.setFont = lambda f: (order.append('setFont'), font_set(f))[1]
            theme.apply_theme(app)
            print(','.join(order))
        ''')
        order = out[0].split(',')
        self.assertEqual(order[0], 'configure_fomantic')
        self.assertLess(order.index('configure_fomantic'), order.index('set_style'))
        self.assertLess(order.index('configure_fomantic'), order.index('setFont'))

    def test_configure_fomantic_is_a_function_of_the_application(self):
        out = run_probe('''
            from whisperwriter.ui import theme
            import fomantic_qt.config as cfg
            app_font = app.font()
            app_font.setPixelSize(21)
            app.setFont(app_font)
            theme.configure_fomantic(app)
            print(cfg._em_px, list(cfg._families) == app.font().families())
        ''')
        self.assertEqual(out[0], '21.0 True')


class SemanticQtIsGone(unittest.TestCase):
    """#16 Task Z (#207): the in-repo `semantic_qt` package is deleted."""

    # The modules still in the package: the number-input and attached-segment widgets wait for
    # fomantic-qt's `number_input.NumberInput` and `segment.Segment(attached='bottom')`.
    PENDING = {'inputs', 'labeled_input', 'segment'}
    SCANNED = ('src', 'tests', 'tools', 'packaging')

    @staticmethod
    def mentions(needle):
        """[(path, line number)] of every line of a text file under SCANNED that has `needle`;
        this file is left out, as it names the package to look for it."""
        found = []
        me = os.path.abspath(__file__)
        for top in SemanticQtIsGone.SCANNED:
            for root, dirs, files in os.walk(os.path.join(REPO, top)):
                dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git')]
                for name in files:
                    path = os.path.join(root, name)
                    if os.path.abspath(path) == me or name.endswith(('.pyc', '.png', '.ico', '.qm')):
                        continue
                    try:
                        with open(path, encoding='utf-8') as f:
                            for number, line in enumerate(f, 1):
                                if needle in line:
                                    found.append((os.path.relpath(path, REPO), number))
                    except (UnicodeDecodeError, OSError):
                        continue
        return found

    def test_the_scan_finds_a_name_that_is_there(self):
        """Control: the scan reads the tree, so an empty result for `semantic_qt` is not an empty scan."""
        self.assertGreater(len(self.mentions('fomantic_qt')), 20)

    def test_only_the_pending_modules_are_left_in_the_package(self):
        folder = os.path.join(PACKAGE, 'semantic_qt')
        left = {n[:-3] for n in os.listdir(folder) if n.endswith('.py') and n != '__init__.py'}
        self.assertEqual(left, self.PENDING)

    @unittest.expectedFailure
    def test_no_semantic_qt_left(self):
        """Fails until the number-input and attached-segment families are adopted; the
        expectedFailure goes with them (an unexpected success is what says so)."""
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('whisperwriter.semantic_qt'))
        self.assertEqual(self.mentions('semantic_qt'), [])

    def test_nothing_but_the_pending_modules_mentions_semantic_qt(self):
        """Every mention outside the pending modules is gone (the translation context, the
        registry names, the imports); what is left names a pending module (`semantic_qt.<module>`)."""
        stray = []
        for path, number in self.mentions('semantic_qt'):
            if path.startswith(os.path.join('src', 'whisperwriter', 'semantic_qt')):
                continue
            with open(os.path.join(REPO, path), encoding='utf-8') as f:
                line = f.read().split('\n')[number - 1]
            if not any(f'semantic_qt{sep}{name}' in line
                       for name in self.PENDING for sep in './'):
                stray.append((path, number, line.strip()[:80]))
        self.assertEqual(stray, [])

    def test_the_moved_code_lives_under_ui(self):
        import importlib
        for module in ('theme_helpers', 'fonts', 'colour', 'scrollbar', 'list_editor',
                       'chip_editor', 'flow_layout', 'path_field', 'waveform', 'icons',
                       'detach', 'text_area'):
            importlib.import_module(f'whisperwriter.ui.widgets.{module}')
        for module in ('motion', 'tokens', 'stylesheet'):
            importlib.import_module(f'whisperwriter.ui.{module}')
        from whisperwriter.ui.widgets import list_editor, waveform
        self.assertTrue(list_editor.ListEditor.__module__.startswith('whisperwriter.ui.widgets'))
        self.assertTrue(waveform.AudioTimeline.__module__.startswith('whisperwriter.ui.widgets'))


if __name__ == '__main__':
    unittest.main()
