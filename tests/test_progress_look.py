# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One look for every progress display (maintainer, 2026-12-20): the progress text (the label under a
bar and the percentage in it) is regular weight, the transcripts queue and the audio export show
the percentage in the bar like the Updates page, the tiny bar is as thick as fomantic-qt's, and
the Cancel button beside a bar is the default grey button.

fomantic-qt's configuration is process-wide and frozen by the first widget, so what depends on
the theme's configuration (a weight, the tiny bar at the app's em) runs in a fresh interpreter,
as test_fomantic_theme does.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_progress_look
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_fomantic_theme import run_probe  # noqa: E402


class RegularWeight(unittest.TestCase):
    def facts(self):
        out = run_probe('''
            import json
            from whisperwriter.ui import theme
            theme.apply_theme(app)
            from fomantic_qt import progress
            from fomantic_qt.contrib.download import DownloadRow
            from whisperwriter.semantic_qt import Progress
            from whisperwriter.ui.widgets.labelled_progress import LabelledProgress
            style = progress.resolve()
            row = DownloadRow(percent_position='center')
            compact = DownloadRow(compact=True)
            labelled = LabelledProgress()
            labelled.set_percent(40, '解碼中')
            print(json.dumps({
                'token': theme.PROGRESS_FONT_WEIGHT,
                'label': style.label.font_weight, 'percent': style.percent_weight,
                'updates_line': row._line.style_now().font_weight,
                'updates_percent': row._progress.style_now().percent_weight,
                'compact_line': compact._line.style_now().font_weight,
                'labelled_line': labelled.style_now().label.font_weight,
                'labelled_percent': labelled.style_now().percent_weight,
                'semantic_bold': Progress()._label_font().bold(),
            }))
        ''')
        return json.loads(out[-1])

    def test_every_progress_text_is_regular(self):
        facts = self.facts()
        self.assertEqual(facts['token'], 'normal')
        for key in ('label', 'percent', 'updates_line', 'updates_percent', 'compact_line',
                    'labelled_line', 'labelled_percent'):
            with self.subTest(key):
                self.assertEqual(facts[key], 400)
        self.assertFalse(facts['semantic_bold'])

    def test_the_control_fomantics_own_default_is_bold(self):
        """Without the theme the same widgets are bold, so the 400 above comes from the theme
        and not from a default."""
        out = run_probe('''
            import json
            from fomantic_qt import progress
            print(json.dumps(progress.resolve().label.font_weight))
        ''')
        self.assertEqual(json.loads(out[-1]), 700)


class TinyBar(unittest.TestCase):
    def test_the_tiny_bar_is_the_css_height_and_fomantic_qts(self):
        """0.5em of the 0.857rem tiny font at the app's em (17 px): 7.29 -> 7 px. Rounding the
        font to 15 px first gave 7.5 -> 8."""
        out = run_probe('''
            import json
            from whisperwriter.ui import theme
            theme.apply_theme(app)
            from fomantic_qt import progress
            from fomantic_qt.config import root_px
            from whisperwriter.semantic_qt import Progress
            ours = Progress(animated=False, tiny=True)
            print(json.dumps({'em': root_px(), 'ours': ours.bar_rect().height(),
                              'fqt': progress.resolve(size='tiny').bar_height,
                              'font': ours.fontInfo().pixelSize()}))
        ''')
        facts = json.loads(out[-1])
        css = 0.5 * 0.85714286 * facts['em']
        self.assertEqual(facts['font'], facts['em'], 'control: one em for both')
        self.assertEqual(facts['ours'], round(css))
        self.assertEqual(facts['ours'], round(facts['fqt']))


class LabelledBar(unittest.TestCase):
    def probe(self):
        out = run_probe('''
            import json
            from PySide6.QtGui import QColor
            from whisperwriter.ui import theme
            theme.apply_theme(app)
            from whisperwriter.ui.widgets.labelled_progress import LabelledProgress

            def ink(widget, rows):
                """x centre of the dark pixels (text) of the rows, or None."""
                image = widget.grab().toImage()
                xs = [x for x in range(image.width()) for y in rows
                      if QColor(image.pixel(x, y)).lightness() < 110]
                return None if not xs else (min(xs) + max(xs) + 1) / 2.0

            bar = LabelledProgress()
            bar.resize(400, bar.sizeHint().height())
            bar.show()
            bar.set_percent(40)
            app.processEvents()
            empty_height = bar.sizeHint().height()
            track = bar.bar_rect()
            inside = ink(bar, range(int(track.top()) + 2, int(track.bottom()) - 2))
            below_rows = range(int(track.bottom()) + 2, bar.height())
            none_below = ink(bar, below_rows)
            bar.set_percent(63, '解碼中')
            app.processEvents()
            print(json.dumps({
                'width': bar.width(), 'track_h': track.height(),
                'inside_centre': inside, 'none_below': none_below,
                'below_centre': ink(bar, below_rows),
                'height_with_line': bar.sizeHint().height(), 'height_without': empty_height,
                'line': bar.line(), 'percent': bar.percent(), 'state': bar.state(),
                'color': bar.color(), 'sheen': bar.sheen_animation().state().name,
            }))
        ''')
        return json.loads(out[-1])

    def test_the_percentage_is_in_the_middle_of_the_track(self):
        facts = self.probe()
        self.assertIsNotNone(facts['inside_centre'], 'the percentage is painted in the bar')
        self.assertLessEqual(abs(facts['inside_centre'] - facts['width'] / 2), 2)

    def test_the_line_is_centred_under_the_bar_and_keeps_the_room(self):
        facts = self.probe()
        self.assertIsNone(facts['none_below'], 'no line, nothing below the track')
        self.assertIsNotNone(facts['below_centre'], 'control: the line is painted when set')
        self.assertLessEqual(abs(facts['below_centre'] - facts['width'] / 2), 2)
        self.assertEqual(facts['height_with_line'], facts['height_without'])
        self.assertGreater(facts['height_without'], facts['track_h'], 'the room is reserved')
        self.assertEqual(facts['line'], '解碼中')

    def test_it_is_the_primary_bar_of_the_updates_page(self):
        facts = self.probe()
        self.assertEqual((facts['color'], facts['percent'], facts['state']),
                         ('primary', 63, 'default'))
        self.assertEqual(facts['sheen'], 'Running')


class WhoUsesIt(unittest.TestCase):
    def test_the_queue_and_the_audio_export_use_the_labelled_bar(self):
        out = run_probe('''
            import json
            from whisperwriter.ui import theme
            theme.apply_theme(app)
            from whisperwriter.ui.transcripts_view import QueueItem
            from whisperwriter.ui.export_toolbox import ExportToolbox
            from whisperwriter.ui.widgets.labelled_progress import LabelledProgress
            item = QueueItem('t', 'a.mp4', '/x/a.mp4')
            box = ExportToolbox()
            print(json.dumps([isinstance(item.progress, LabelledProgress),
                              isinstance(box.audio_progress, LabelledProgress)]))
        ''')
        self.assertEqual(json.loads(out[-1]), [True, True])


class CancelButtons(unittest.TestCase):
    def test_every_cancel_beside_a_bar_is_the_default_grey_button(self):
        out = run_probe('''
            import json
            from whisperwriter.ui import theme
            theme.apply_theme(app)
            from fomantic_qt.contrib.download import DownloadRow
            from whisperwriter.ui.transcripts_view import QueueItem
            from whisperwriter.ui.export_toolbox import ExportToolbox
            from whisperwriter.ui.stylesheet import ROLE, VARIANT

            def side(button):
                button.show()
                app.processEvents()
                image = button.grab().toImage()
                return image.pixelColor(5, image.height() // 2).name()

            row = DownloadRow()
            item = QueueItem('t', 'a.mp4', '/x/a.mp4')
            box = ExportToolbox()
            box.set_source('m.mp4', lambda: [], lambda: [], '')
            box.set_audio_busy(True)
            box.show()
            app.processEvents()
            print(json.dumps({
                'updates': side(row.cancel_button), 'queue': side(item.cancel_button),
                'export': side(box.audio_cancel_button),
                'updates_variant': row.cancel_button.variant,
                'queue_variant': [item.cancel_button.property(VARIANT),
                                  item.cancel_button.property(ROLE)],
                'export_variant': [box.audio_cancel_button.property(VARIANT),
                                   box.audio_cancel_button.property(ROLE)],
            }))
        ''')
        facts = json.loads(out[-1])
        self.assertEqual(facts['updates_variant'], 'default')
        self.assertEqual(facts['queue_variant'], [None, None])
        self.assertEqual(facts['export_variant'], [None, None])
        self.assertEqual(facts['updates'], '#e0e1e2', 'control: the Updates cancel is grey')
        self.assertEqual(facts['queue'], facts['updates'])
        self.assertEqual(facts['export'], facts['updates'])


if __name__ == '__main__':
    unittest.main()
