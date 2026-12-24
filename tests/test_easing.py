# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#1: animations use the CSS timing functions, not Qt's look-alikes.

- the tokens: EASE_IN_OUT (every animation), EASE (a bar that follows real progress), EASE_OUT (the
  waveform's fall) as exact cubic-bezier control points;
- fomantic-qt's animations (toggle, input, popup, progress sheen) run the exact `ease-in-out` that
  `theme.configure_fomantic` gives them, and so do our own (scrollbar fade, form focus fade, ratio
  bar, the floating label's morph and breath); a progress bar's width keeps `ease`, and a loading
  ring stays linear;
- the live waveform: a louder level is drawn on the frame it arrives, a quieter one falls by an
  ease-out curve over DURATION_FAST_MS, and none of it adds a timer or an animation;
- a source scan keeps `QEasingCurve.InOutQuad` / `InOutCubic` literals out of src/, with a
  mutation proof that the scan really fires.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_easing
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEasingCurve, QTimer, QVariantAnimation  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QScrollBar, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from easing_support import curve_error, reference_bezier  # noqa: E402
from theme_support import configure_fomantic_fresh, reset_for_theme  # noqa: E402
from whisperwriter.ui import motion, tokens  # noqa: E402
from whisperwriter.ui.widgets.form_state import FocusFade  # noqa: E402
from whisperwriter.ui.widgets.labelled_progress import LabelledProgress  # noqa: E402
from whisperwriter.ui.widgets.live_animation import animations_of  # noqa: E402
from whisperwriter.ui.widgets.scrollbar import ScrollbarFade  # noqa: E402
from whisperwriter.ui.widgets.toggle import Toggle  # noqa: E402
from whisperwriter.ui.widgets.waveform import LevelEnvelope  # noqa: E402
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

TOLERANCE = 1e-3


class Tokens(unittest.TestCase):
    def test_the_three_curves_are_the_css_control_points(self):
        self.assertEqual(tokens.EASE_IN_OUT, (0.42, 0.0, 0.58, 1.0))
        self.assertEqual(tokens.EASE, (0.25, 0.1, 0.25, 1.0))
        self.assertEqual(tokens.EASE_OUT, (0.0, 0.0, 0.58, 1.0))

    def test_the_theme_re_exports_them(self):
        from whisperwriter.ui import theme
        self.assertEqual((theme.EASE_IN_OUT, theme.EASE, theme.EASE_OUT),
                         (tokens.EASE_IN_OUT, tokens.EASE, tokens.EASE_OUT))

    def test_the_helper_builds_an_exact_bezier_spline(self):
        for points in (tokens.EASE_IN_OUT, tokens.EASE, tokens.EASE_OUT):
            curve = motion.cubic_bezier_curve(*points)
            self.assertEqual(curve.type(), QEasingCurve.BezierSpline)
            self.assertLess(curve_error(curve, points), TOLERANCE, points)
            self.assertEqual((curve.valueForProgress(0.0), curve.valueForProgress(1.0)), (0.0, 1.0))

    def test_control_the_qt_look_alikes_are_measurably_different(self):
        # without this the checks below could not tell `ease` from InOutQuad
        for builtin in (QEasingCurve.InOutQuad, QEasingCurve.InOutCubic):
            self.assertGreater(curve_error(QEasingCurve(builtin), tokens.EASE), 0.02, builtin)
            self.assertGreater(curve_error(QEasingCurve(builtin), tokens.EASE_IN_OUT), 0.01, builtin)


class CurveCase(unittest.TestCase):
    def assert_curve(self, animation, points=tokens.EASE_IN_OUT):
        curve = animation.easingCurve()
        self.assertEqual(curve.type(), QEasingCurve.BezierSpline)
        self.assertLess(curve_error(curve, points), TOLERANCE)


class FomanticAnimationsUseEaseInOut(CurveCase):
    """What `theme.configure_fomantic` gives fomantic-qt, read back from the real widgets."""

    def setUp(self):
        configure_fomantic_fresh(APP)
        self.addCleanup(reset_for_theme)

    def test_toggle_slide(self):
        # #198: the toggle is fomantic-qt's; the knob's `left` is the slide, and its 300 ms are
        # Fomantic's
        from fomantic_qt.checkbox import declared_transitions
        toggle = Toggle('x')
        self.addCleanup(toggle.deleteLater)
        slide = [t for t in declared_transitions(toggle)
                 if (t['part'], t['property']) == ('mark', 'left')]
        self.assertEqual(len(slide), 1, 'control: the knob slide is declared once')
        self.assertEqual(slide[0]['duration_ms'], 300.0)
        self.assertEqual(slide[0]['easing_type'], 'BezierSpline')
        for got, want in zip(slide[0]['bezier'], tokens.EASE_IN_OUT):
            self.assertAlmostEqual(got, want, delta=TOLERANCE)
        # and the animation that moves the knob is the declared one
        track = next(t for t in toggle.tracks() if t.spec['property'] == 'left')
        self.assert_curve(track.anim)

    def test_the_border_of_a_form_field(self):
        from whisperwriter.ui.widgets.inputs import TextInput
        box = TextInput('x')
        self.addCleanup(box.deleteLater)
        track = next(t for t in box.tracks() if t.prop == 'border-color')
        self.assert_curve(track.anim)
        self.assertEqual(track.anim.duration(), 100)

    def test_a_popup(self):
        from fomantic_qt.popup import Popup
        host = QWidget()
        self.addCleanup(host.deleteLater)
        popup = Popup(host, 'Tip')
        self.assertTrue(popup.animations(), 'control: it has one')
        for animation in popup.animations():
            self.assert_curve(animation)

    def test_a_bar_follows_real_progress_with_ease(self):
        progress = LabelledProgress()
        self.addCleanup(progress.deleteLater)
        self.assert_curve(progress.track('width').anim, tokens.EASE)
        self.assert_curve(progress.track('background-color').anim)      # control: only the width

    def test_a_loading_ring_stays_linear(self):
        from whisperwriter.ui.widgets.loader import Loader
        host = QWidget()
        self.addCleanup(host.deleteLater)
        ring = Loader(host, 'x').animations()[0]
        for at in (0.1, 0.25, 0.5, 0.9):
            self.assertAlmostEqual(ring.easingCurve().valueForProgress(at), at, delta=TOLERANCE)

    def test_progress_sheen(self):
        progress = LabelledProgress()
        self.addCleanup(progress.deleteLater)
        progress.show()
        progress.set_percent(20)
        self.assertEqual(progress.sheen_animation().state(), QVariantAnimation.Running)
        self.assert_curve(progress.sheen_animation())


class OurOwnAnimationsUseEaseInOut(CurveCase):
    def test_scrollbar_fade(self):
        bar = QScrollBar()
        self.addCleanup(bar.deleteLater)
        self.assert_curve(ScrollbarFade.install(bar).animation)

    def test_form_focus_fade(self):
        edit = QLineEdit()
        self.addCleanup(edit.deleteLater)
        self.assert_curve(FocusFade.install(edit).animation)

    def test_ratio_bar(self):
        from whisperwriter.ui.ratio_bar import RatioBar
        bar = RatioBar((tokens.BLUE, tokens.GREEN))
        self.addCleanup(bar.deleteLater)
        (animation,) = animations_of(bar)
        self.assert_curve(animation)

    def test_the_label_morph_and_breath(self):
        badge = RecIndicator(playful_source=lambda: False)
        self.addCleanup(badge.deleteLater)
        self.assert_curve(badge.morph)
        self.assertEqual(badge.morph.duration(), tokens.DURATION_FAST_MS)
        self.assert_curve(badge.pulse)
        curve = badge.pulse.easingCurve()       # it rises as it fell
        for at in (0.1, 0.25, 0.4):
            self.assertAlmostEqual(curve.valueForProgress(at), 1 - curve.valueForProgress(1 - at), 9)

    def test_the_label_progress_follows_with_ease(self):
        self.assertLess(curve_error(rec_indicator.PROGRESS_EASING, tokens.EASE), TOLERANCE)


# -- the live waveform ----------------------------------------------------------------------

FALL_STEPS = tokens.DURATION_FAST_MS // rec_indicator.WAVE_PEAK_MS      # 10 pushes of 30 ms


class Envelope(unittest.TestCase):
    def test_a_louder_level_is_drawn_as_it_is_on_the_same_push(self):
        envelope = LevelEnvelope()
        self.assertEqual(envelope.push(0.0), 0.0)
        self.assertEqual(envelope.push(0.8), 0.8)           # not 0.8 of the way there
        self.assertEqual(envelope.push(1.0), 1.0)

    def test_a_quieter_level_falls_by_ease_out_over_the_fast_duration(self):
        envelope = LevelEnvelope()
        envelope.push(1.0)
        fallen = [envelope.push(0.0) for _ in range(FALL_STEPS)]
        for k, shown in enumerate(fallen, start=1):
            want = 1.0 - reference_bezier(*tokens.EASE_OUT, k / FALL_STEPS)
            self.assertAlmostEqual(shown, want, delta=TOLERANCE, msg=k)
        self.assertEqual(fallen[-1], 0.0, 'down to nothing after DURATION_FAST_MS')
        self.assertEqual(envelope.push(0.0), 0.0)

    def test_the_middle_of_the_fall_is_ease_out_not_linear(self):
        envelope = LevelEnvelope()
        envelope.push(1.0)
        for _ in range(FALL_STEPS // 2 - 1):
            envelope.push(0.0)
        middle = envelope.push(0.0)                          # 150 ms after the peak
        ease_out = 1.0 - reference_bezier(*tokens.EASE_OUT, 0.5)
        self.assertAlmostEqual(middle, ease_out, delta=TOLERANCE)
        self.assertGreater(abs(middle - 0.5), 0.1, 'control: a linear fall would read 0.5 here')

    def test_the_fall_never_goes_below_the_actual_level_and_a_new_peak_restarts_it(self):
        envelope = LevelEnvelope()
        envelope.push(1.0)
        self.assertLess(1.0 - reference_bezier(*tokens.EASE_OUT, 1 / FALL_STEPS), 0.9)
        self.assertEqual(envelope.push(0.9), 0.9)            # above the fall: shown as it is
        for _ in range(FALL_STEPS):
            self.assertGreaterEqual(envelope.push(0.3), 0.3)
        self.assertEqual(envelope.push(0.3), 0.3)            # settled on the real level
        self.assertEqual(envelope.push(0.6), 0.6)            # rise again at once

    def test_reset_starts_from_silence(self):
        envelope = LevelEnvelope()
        envelope.push(1.0)
        envelope.reset()
        self.assertEqual(envelope.push(0.0), 0.0)


class IndicatorWaveform(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator(playful_source=lambda: False)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.badge.updateStatus('recording')

    def test_a_rise_reaches_the_new_level_on_the_same_frame(self):
        self.badge.push_level(0.0)
        self.badge.push_level(0.25)
        self.assertEqual(self.badge.shown_levels()[-1], math.sqrt(0.25))
        self.badge.push_level(1.0)
        self.assertEqual(self.badge.shown_levels()[-1], 1.0)

    def test_a_fall_follows_ease_out_at_mid_time(self):
        self.badge.push_level(1.0)
        for _ in range(FALL_STEPS // 2):
            self.badge.push_level(0.0)
        want = 1.0 - reference_bezier(*tokens.EASE_OUT, 0.5)
        self.assertAlmostEqual(self.badge.shown_levels()[-1], want, delta=TOLERANCE)
        for _ in range(FALL_STEPS // 2):
            self.badge.push_level(0.0)
        self.assertEqual(self.badge.shown_levels()[-1], 0.0)

    def test_the_raw_buffer_still_holds_the_peaks(self):
        self.badge.push_level(1.0)
        self.badge.push_level(0.0)
        self.assertEqual(self.badge.levels()[-2:], [1.0, 0.0])
        self.assertGreater(self.badge.shown_levels()[-1], 0.0)

    def test_the_bars_painted_are_the_shown_heights(self):
        self.badge.push_level(0.64)
        self.badge.push_level(0.0)
        with mock.patch.object(rec_indicator, 'paint_peak_bars') as paint:
            self.badge.grab()
        self.assertTrue(paint.called)
        self.assertEqual(paint.call_args.args[2], self.badge.shown_levels())
        self.assertAlmostEqual(paint.call_args.args[2][-2], 0.8)

    def test_a_new_recording_starts_from_silence(self):
        self.badge.push_level(1.0)
        self.badge.updateStatus('recording')
        self.assertEqual(self.badge.shown_levels(), [0.0] * rec_indicator.WAVE_PEAKS)
        self.badge.push_level(0.0)
        self.assertEqual(self.badge.shown_levels()[-1], 0.0, 'no fall left over from before')

    def test_no_extra_timer_or_animation(self):
        timers = len(self.badge.findChildren(QTimer))
        animations = len(animations_of(self.badge))
        children = len(self.badge.children())
        # the hide timer, the one repaint timer and the held-preview check (#234; idle unless a
        # preview is held with nothing in flight, never started by a level)
        self.assertEqual(timers, 3, 'the hide timer, the one repaint timer and the held-preview check')
        self.assertEqual(animations, 2, 'the pulse and the morph')
        for i in range(500):
            self.badge.push_level((i % 7) / 7)
        self.assertEqual(len(self.badge.findChildren(QTimer)), timers)
        self.assertEqual(len(animations_of(self.badge)), animations)
        self.assertEqual(len(self.badge.children()), children)
        self.assertEqual(self.badge._level_timer.interval(), round(1000 / rec_indicator.WAVE_FPS))

    def test_the_envelope_owns_no_timer(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'widgets', 'waveform.py'),
                  encoding='utf-8') as source:
            text = source.read()
        body = text[text.index('class LevelEnvelope'):text.index('class Waveform')]
        self.assertNotRegex(body, r'QTimer|QVariantAnimation|startTimer')


# -- the source scan --------------------------------------------------------------------------

FORBIDDEN = re.compile(r'\bInOut(?:Quad|Cubic)\b')


def scan(root, pattern=FORBIDDEN):
    """[(path, line number, line)] of every .py line under root matching pattern."""
    found = []
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if name.endswith('.py'):
                path = os.path.join(folder, name)
                with open(path, encoding='utf-8') as source:
                    for number, line in enumerate(source, start=1):
                        if pattern.search(line):
                            found.append((os.path.relpath(path, root), number, line.strip()))
    return found


class NoPolynomialInOutLiterals(unittest.TestCase):
    SRC = os.path.join(REPO, 'src')

    def test_src_has_none(self):
        self.assertEqual(scan(self.SRC), [])

    def test_control_the_scan_reads_the_real_tree(self):
        # a zero above only counts if the same walk finds something known to be there
        self.assertTrue(scan(self.SRC, re.compile(r'QEasingCurve')))
        self.assertTrue(scan(self.SRC, re.compile(r'BezierSpline')))

    def test_mutation_the_scan_fires_on_each_form_of_the_literal(self):
        spellings = ('anim.setEasingCurve(QEasingCurve.InOutQuad)',
                     'anim.setEasingCurve(QEasingCurve.InOutCubic)',
                     'QEasingCurve(QEasingCurve.Type.InOutQuad)',
                     'MORPH_EASING = QEasingCurve.InOutCubic  # trailing comment')
        for spelling in spellings:
            with tempfile.TemporaryDirectory() as root:
                with open(os.path.join(root, 'mutant.py'), 'w', encoding='utf-8') as out:
                    out.write(f'x = 1\n{spelling}\n')
                self.assertEqual([hit[:2] for hit in scan(root)], [('mutant.py', 2)], spelling)

    def test_mutation_it_stays_quiet_on_the_allowed_curves(self):
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, 'fine.py'), 'w', encoding='utf-8') as out:
                out.write('a.setEasingCurve(QEasingCurve.Linear)\n'
                          'b.setEasingCurve(QEasingCurve.InOutSine)\n'
                          'c = motion.cubic_bezier_curve(*tokens.EASE)\n')
            self.assertEqual(scan(root), [])


if __name__ == '__main__':
    unittest.main()
