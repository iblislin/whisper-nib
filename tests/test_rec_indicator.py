# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The recording indicator: a Fomantic label (Phosphor icon + text) that can never take focus.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rec_indicator
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from i18n_support import zh_tw_module  # noqa: E402
from wait_support import assert_within  # noqa: E402

_PLAIN = []


def setUpModule():  # noqa: N802
    """These tests pin the plain look (system font, bold, fixed text). A bare RecIndicator reads
    `misc.playful_status_text` from the loaded configuration, which another module of the same
    process may have loaded (default: on); pin it off here. The playful look is tested in
    test_status_phrases.py and test_label_font.py. They also pin the normal `record` icon, so
    the date is pinned to a day outside the Dec 20-30 Christmas icons (#82, test_seasonal_icon.py).
    The sizes are the reference ones (#253; test_label_scale.py has the others)."""
    from label_scale_support import reference_label_size
    reference_label_size()
    from whisperwriter import seasonal
    from whisperwriter.ui.rec_indicator import RecIndicator
    patcher = mock.patch.object(RecIndicator, '_configured_playful', staticmethod(lambda: False))
    patcher.start()
    _PLAIN.append(patcher)
    today = mock.patch.object(seasonal, 'today', lambda: datetime.date(2026, 6, 15))
    today.start()
    _PLAIN.append(today)


def tearDownModule():  # noqa: N802
    while _PLAIN:
        _PLAIN.pop().stop()


zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation

from PySide6.QtCore import QEasingCurve, Qt  # noqa: E402
from easing_support import curve_error, reference_bezier  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402


class States(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_each_status_shows_its_text_and_phosphor_icon(self):
        expected = {
            'recording': ('REC', 'record'),
            'transcribing': ('轉寫中', 'logo'),
            'error': ('錯誤', 'warning-circle'),
        }
        for status, (text, icon_name) in expected.items():
            self.badge.updateStatus(status)
            self.assertEqual((self.badge.text(), self.badge.icon_name()), (text, icon_name), status)
            self.assertTrue(self.badge.isVisible(), status)


def colours(widget):
    """{'#rrggbb': count} of the painted pixels of a widget's rendering.

    The label fill is 80 % opaque (BADGE_BACKGROUND_OPACITY) and text/icons are opaque, so
    'painted' is alpha >= 200; pixelColor() gives the colour without the alpha premultiplied.
    """
    from collections import Counter
    image = widget.grab().toImage()
    return Counter(image.pixelColor(x, y).name() for x in range(image.width())
                   for y in range(image.height()) if image.pixelColor(x, y).alpha() >= 200)


def reddish(widget, x_from=0.0, x_to=1.0):
    """Pixels clearly red (red high, green and blue low) between two fractions of the width."""
    image = widget.grab().toImage()
    n = 0
    for x in range(round(x_from * image.width()), round(x_to * image.width())):
        for y in range(image.height()):
            c = image.pixelColor(x, y)
            if c.alpha() == 255 and c.red() - c.green() > 60 and c.red() - c.blue() > 60:
                n += 1
    return n


class KeptBehaviour(unittest.TestCase):
    """What the badge did before the Fomantic look, and must keep doing."""

    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_an_error_hides_itself(self):
        with mock.patch.object(rec_indicator, 'ERROR_HIDE_MS', 50):
            self.badge.updateStatus('error')
        self.assertTrue(self.badge.isVisible())
        # Wait for the hide rather than a fixed 200 ms: on a loaded machine the 50 ms timer can
        # fire late (a full suite on main once saw it still visible after 200 ms).
        assert_within(self, lambda: not self.badge.isVisible(), 'the 50 ms error timer to hide the badge')
        self.assertFalse(self.badge.isVisible())

    def test_an_unknown_status_hides_it(self):
        self.badge.updateStatus('recording')
        self.badge.updateStatus('idle')
        self.assertFalse(self.badge.isVisible())

    def test_it_can_never_take_focus_or_input(self):
        from PySide6.QtCore import Qt
        flags = self.badge.windowFlags()
        for flag in (Qt.X11BypassWindowManagerHint, Qt.WindowTransparentForInput,
                     Qt.WindowDoesNotAcceptFocus, Qt.WindowStaysOnTopHint):
            self.assertTrue(flags & flag, flag)
        self.assertTrue(self.badge.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertTrue(self.badge.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertEqual(self.badge.focusPolicy(), Qt.NoFocus)

    def test_centred_at_the_top_of_the_screen_a_rem_based_margin_down(self):
        from PySide6.QtGui import QFontInfo
        self.badge.updateStatus('recording')
        screen = QApplication.primaryScreen().availableGeometry()
        geometry = self.badge.geometry()
        self.assertLessEqual(abs(geometry.center().x() - screen.center().x()), 1)
        margin = round(12 / 14 * QFontInfo(QApplication.font()).pixelSize())
        self.assertEqual(geometry.top(), screen.top() + margin)


class Tokens(unittest.TestCase):
    # user 2026-12-05: colours only from the Fomantic palette (no Material #d32f2f & co.)
    FOMANTIC = {
        '#DB2828', '#767676', '#2185D0', '#21BA45', '#F2711C',   # red grey blue green orange
        '#E8E8E8', 'rgba(0, 0, 0, 0.6)',                         # the default label
        'rgba(0, 0, 0, 0.4)',                                    # site @lightTextColor
    }

    def test_every_colour_literal_is_from_the_fomantic_palette(self):
        import re
        with open(rec_indicator.__file__, encoding='utf-8') as f:
            source = f.read()
        pattern = r"""['"](#[0-9A-Fa-f]{3,8}|rgba?\(\s*\d[^)]*\))['"]"""
        literals = re.findall(pattern, source)
        # rc.4 wave D moved the colours into the theme tokens: none is left in the module, and
        # the ones it imports are the Fomantic palette (control: the sweep finds tokens.py's).
        self.assertEqual(literals, [])
        from whisperwriter.ui import tokens
        with open(tokens.__file__, encoding='utf-8') as f:
            self.assertIn('#DB2828', re.findall(pattern, f.read()), 'control')
        used = {rec_indicator.RED, rec_indicator.LABEL_BACKGROUND, rec_indicator.LABEL_TEXT,
                rec_indicator.ENGRAVE_INK, rec_indicator.WHITE.upper()}
        self.assertLessEqual({c.upper() if c.startswith('#') else c for c in used},
                             self.FOMANTIC | {'#FFFFFF'})


class Sizes(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_every_length_follows_the_font(self):
        # rem rule: no literal pixel sizes, so a font twice as large gives a badge ~twice as large
        self.badge.updateStatus('recording')
        small = self.badge.size()
        # (#71: the label picks its font itself every time it is shown; the plain one is the
        # label's `_plain_font`, so that is the font to scale)
        font = self.badge.font()
        font.setPointSize(font.pointSize() * 2)
        self.badge._plain_font = font
        self.badge.updateStatus('recording')
        big = self.badge.size()
        self.assertAlmostEqual(big.width() / small.width(), 2, delta=0.15)
        self.assertAlmostEqual(big.height() / small.height(), 2, delta=0.15)

    def test_corner_radius_is_fomantics_4px_absolute_radius_scaled_to_the_base_font(self):
        # site.variables: @absoluteBorderRadius 4px (at the 14 px rem); user 2026-12-05
        from PySide6.QtGui import QFont, QFontInfo
        from whisperwriter.ui.theme import BASE_FONT_PT
        base = QFont()
        base.setPointSize(BASE_FONT_PT)
        expected = 4 * QFontInfo(base).pixelSize() / 14
        self.assertAlmostEqual(self.badge.corner_radius(), expected)
        self.assertLess(self.badge.corner_radius(), 0.2 * QFontInfo(self.badge.font()).pixelSize(),
                        'rem of the base font, not em of the doubled badge font')

    def test_the_icon_is_one_em_at_the_screens_pixel_ratio(self):
        # label.css: an icon in a label is 1em; icons.pixmap picks the weight from that x dpr
        from PySide6.QtGui import QFontInfo
        real = rec_indicator.icons.pixmap
        # offscreen is always 1.0, which a hard-coded 1.0 would match: pretend a 150 % screen
        with mock.patch.object(rec_indicator.icons, 'pixmap', side_effect=real) as spy, \
                mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=1.5):
            self.badge.updateStatus('error')
            self.badge.grab()
        name, logical_px, _, dpr = spy.call_args.args
        self.assertEqual(name, 'warning-circle')
        self.assertEqual(logical_px, QFontInfo(self.badge.font()).pixelSize())
        self.assertEqual(dpr, 1.5)


class NoWindowBackground(unittest.TestCase):
    """User 2026-12-05: no white rectangle around the floating badge -- only the label shape."""

    def test_outside_the_rounded_label_every_pixel_is_transparent(self):
        from theme_support import apply_theme_fresh
        old_sheet, old_font = app.styleSheet(), app.font()
        apply_theme_fresh(app)                    # the real app runs with the theme's stylesheet
        self.addCleanup(app.setFont, old_font)
        self.addCleanup(set_style_sheet, app, old_sheet)
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        self.assertTrue(badge.testAttribute(Qt.WA_TranslucentBackground))
        for status in ('recording', 'transcribing', 'error'):
            badge.updateStatus(status)
            image = badge.grab().toImage()
            w, h = image.width(), image.height()
            corners = [image.pixelColor(x, y).alpha() for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
            self.assertEqual(corners, [0, 0, 0, 0], status)
            self.assertGreater(image.pixelColor(w // 2, 3).alpha(), 200, f'control: {status} label is painted')


class TranslucentLabel(unittest.TestCase):
    """User 2026-12-06: the label fill is 80 % opaque; text and icons stay fully opaque."""

    def test_background_is_80_percent_opaque_and_text_and_icon_are_opaque(self):
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        for status in ('recording', 'transcribing', 'error'):
            badge.updateStatus(status)
            badge.pulse.stop()
            image = badge.grab().toImage()
            fill = image.pixelColor(image.width() // 2, 3)                # inside, above the text
            self.assertAlmostEqual(fill.alpha(), 204, delta=2, msg=status)  # 0.8 x 255
            self.assertGreater(sum(1 for x in range(image.width()) for y in range(image.height())
                                   if image.pixelColor(x, y).alpha() == 255), 30,
                               f'{status}: text and icon pixels are fully opaque')
        badge.updateStatus('idle')
        badge.show_notice('已取代 5 個字', '#21BA45', hide_ms=5000)
        image = badge.grab().toImage()
        self.assertAlmostEqual(image.pixelColor(image.width() // 2, 3).alpha(), 204, delta=2)


class Notice(unittest.TestCase):
    def test_a_notice_is_a_solid_label_in_its_colour_with_white_text(self):
        # no white basic label on the floating badge (user 2026-12-05); Fomantic green here
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.show_notice('已取代 5 個字', '#21BA45', hide_ms=5000)
        found = colours(badge)
        self.assertEqual(found.most_common(1)[0][0], '#21ba45')
        self.assertGreater(found['#ffffff'], 30)


class LogoHiDpi(unittest.TestCase):
    def test_the_logo_is_rendered_at_one_em_and_the_widgets_pixel_ratio(self):
        from PySide6.QtGui import QFontInfo
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        from PySide6.QtGui import QColor
        real = rec_indicator.icons.engraved_logo_pixmap
        with mock.patch.object(rec_indicator.icons, 'engraved_logo_pixmap', side_effect=real) as spy, \
                mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=1.5):
            badge.updateStatus('transcribing')
            badge.grab()
        from PySide6.QtGui import QFontMetrics
        px, dpr, fg, highlight = spy.call_args.args
        # height = LOGO_HEIGHT_FACTOR x the text's ideograph height (user 2026-12-06; 1.2x since
        # 2026-12-07), at the widget's pixel ratio
        text_h = QFontMetrics(badge.font()).tightBoundingRect('轉寫中').height()
        self.assertAlmostEqual(px, rec_indicator.LOGO_HEIGHT_FACTOR * text_h, places=6)
        self.assertEqual(dpr, 1.5)
        self.assertNotEqual(px, 0, f'control: em is {QFontInfo(badge.font()).pixelSize()}')
        # ink: Semantic @lightTextColor rgba(0,0,0,.4) over #E8E8E8 = #8B8B8B -- tuned from the
        # user's #A9A9A9 starting point, which was too faint at scale 1.0; highlight white
        self.assertEqual((QColor(fg).name(), QColor(highlight).name()), ('#8b8b8b', '#ffffff'))


class LogoSize(unittest.TestCase):
    """User 2026-12-06: the engraved logo is as tall as the text's ideographs; 2026-12-07: 1.2x."""

    def glyph_height(self, dpr):
        from PySide6.QtGui import QFontInfo
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        with mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=dpr):
            badge.updateStatus('transcribing')
            image = badge.grab().toImage()
        em = QFontInfo(badge.font()).pixelSize()
        slot_end = round(rec_indicator.LABEL_PADDING_EM[1] * em + em)   # left of the text
        pts = [(x, y) for x in range(slot_end) for y in range(image.height())
               if image.pixelColor(x, y).alpha() == 255
               and image.pixelColor(x, y).red() < 0xC0]                # glyph ink, not #E8E8E8
        self.assertTrue(pts, 'control: the glyph was found')
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.last_width = max(xs) - min(xs) + 1
        return max(ys) - min(ys) + 1, badge

    def test_glyph_height_is_1_2_times_the_text_height_at_dpr_1_and_1_5(self):
        from PySide6.QtGui import QFontMetrics
        for dpr in (1.0, 1.5):
            height, badge = self.glyph_height(dpr)
            text = QFontMetrics(badge.font()).tightBoundingRect('轉寫中').height()
            self.assertAlmostEqual(height / text, 1.2, delta=0.1, msg=(dpr, height, text))

    def test_the_glyph_keeps_its_proportions(self):
        # logo.svg's glyph bounds incl. strokes are 120 x 206 SVG units: never stretched
        height, _ = self.glyph_height(1.0)
        self.assertAlmostEqual(self.last_width / height, 120 / 206, delta=0.08)


class LogoCentring(unittest.TestCase):
    """#32 (user 2026-12-07): the logo is 1.2x the ideograph height and centred on the text's ink
    box, using the pixmap's own height (the glyph plus the highlight row under it, which made
    the old placement, by the glyph's height, sit low)."""

    SCALES = (1.0, 1.25, 1.5, 2.0)

    def badge_at(self, dpr):
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        patch = mock.patch.object(RecIndicator, 'devicePixelRatioF', return_value=dpr)
        patch.start()
        self.addCleanup(patch.stop)
        badge.updateStatus('transcribing')
        return badge

    def test_the_factor_is_one_point_two(self):
        self.assertEqual(rec_indicator.LOGO_HEIGHT_FACTOR, 1.2)

    def test_the_logos_centre_is_the_text_ink_centre_within_half_a_pixel(self):
        for dpr in self.SCALES:
            badge = self.badge_at(dpr)
            rect = badge.logo_rect()
            self.assertIsNotNone(rect, dpr)
            self.assertLessEqual(abs(rect.center().y() - badge.text_ink_center_y()), 0.5, dpr)

    def test_the_glyph_is_1_2_times_the_ink_height_within_a_pixel(self):
        from PySide6.QtGui import QFontMetricsF
        for dpr in self.SCALES:
            badge = self.badge_at(dpr)
            ink = QFontMetricsF(badge.font()).tightBoundingRect(badge.text()).height()
            _w, glyph_h, offset = rec_indicator.icons.engraved_logo_size(1.2 * ink, dpr)
            self.assertAlmostEqual(badge.logo_rect().height() - offset, 1.2 * ink, delta=1.0, msg=dpr)
            self.assertAlmostEqual(glyph_h, 1.2 * ink, delta=1.0, msg=dpr)

    def test_the_size_hint_holds_the_wider_logo_and_the_text(self):
        from PySide6.QtGui import QFontInfo, QFontMetrics
        from whisperwriter.ui.theme import LABEL_ICON_GAP_EM, LABEL_PADDING_EM
        for dpr in self.SCALES:
            badge = self.badge_at(dpr)
            rect = badge.logo_rect()
            em = QFontInfo(badge.font()).pixelSize()
            pad_h = round(LABEL_PADDING_EM[1] * em)
            text_w = QFontMetrics(badge.font()).horizontalAdvance(badge.text())
            needed = pad_h + round(rect.width()) + round(LABEL_ICON_GAP_EM * em) + text_w + pad_h
            self.assertEqual(badge.sizeHint().width(), needed, dpr)
            self.assertGreaterEqual(badge.sizeHint().height(), rect.height(), dpr)

    def test_a_label_without_a_logo_has_no_logo_rect(self):
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        self.assertIsNone(badge.logo_rect())

    def test_the_drawn_logo_and_text_agree_in_a_real_render_at_every_scale(self):
        # Rendered at each scale in a child process (a screen's ratio is fixed per process):
        # the painted rows of the logo and of the text, read from the alpha they leave on the
        # translucent label. Row extents are whole device px, so the centres agree to within
        # one device px: the instrument's own resolution.
        import json
        import subprocess
        here = os.path.dirname(os.path.abspath(__file__))
        script = os.path.join(here, 'fixtures', 'logo_ink_probe.py')
        for scale in self.SCALES:
            env = dict(os.environ, QT_SCALE_FACTOR=str(scale), QT_QPA_PLATFORM='offscreen')
            done = subprocess.run([sys.executable, '-I', script, os.path.dirname(here)], env=env,
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            found = json.loads(done.stdout.strip().splitlines()[-1])
            self.assertEqual(found['dpr'], scale)
            self.assertGreater(found['text_h'], 0, 'control: the text was found')
            self.assertGreater(found['logo_h'], found['text_h'], 'control: the logo was found, taller')
            self.assertLessEqual(abs(found['logo_centre'] - found['text_centre']), 1.0, (scale, found))
            self.assertAlmostEqual(found['logo_h'] / found['text_h'], 1.2, delta=0.15, msg=(scale, found))


class Look(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_recording_is_a_solid_fomantic_red_label_with_white_text(self):
        # label.css 2.5.0: .ui.red.label { background-color: #DB2828; color: #FFF } -- at least
        # as noticeable as the old solid red badge (user, 2026-12-05)
        self.badge.updateStatus('recording')
        found = colours(self.badge)
        self.assertEqual(found.most_common(1)[0][0], '#db2828')
        image = self.badge.grab().toImage()
        self.assertEqual(image.pixelColor(image.width() // 2, 3).name(), '#db2828')  # background
        self.assertGreater(found['#ffffff'], 30)                                  # white text
        self.badge.updateStatus('transcribing')
        self.badge.morph.setCurrentTime(self.badge.morph.duration())    # the fade (item 3) is over
        self.assertEqual(reddish(self.badge), 0, 'control: only recording is red')

    def test_recording_shows_the_phosphor_record_icon_in_white(self):
        # user 2026-12-06: Phosphor `record` (Thin at this size by the weight rule), like the
        # Thin warning-circle and the engraved logo; not a painted filled dot
        from PySide6.QtGui import QFontInfo
        real = rec_indicator.icons.pixmap
        with mock.patch.object(rec_indicator.icons, 'pixmap', side_effect=real) as svg:
            self.badge.updateStatus('recording')
            self.badge.pulse.stop()                       # full opacity
            image = self.badge.grab().toImage()
        self.assertEqual(self.badge.icon_name(), 'record')
        name, logical_px, color, dpr = svg.call_args.args
        em = QFontInfo(self.badge.font()).pixelSize()
        self.assertEqual((name, logical_px, color.name()), ('record', em, '#ffffff'))
        # the Thin record icon is rings: its centre shows the red label through it, where the
        # old filled dot was white
        centre_x = round(rec_indicator.LABEL_PADDING_EM[1] * em + em / 2)
        self.assertEqual(image.pixelColor(centre_x, image.height() // 2).name(), '#db2828')

    def test_transcribing_is_a_default_label_with_the_logo(self):
        # user 2026-12-05: our new logo instead of the spinner, on Fomantic's default label:
        # label.css .ui.label { background-color: #E8E8E8; color: rgba(0, 0, 0, .6) }
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.icon_name(), 'logo')
        found = colours(self.badge)
        # the label (80 % opaque fill: premultiplied rounding may move a channel by 1)
        fill = QColor(found.most_common(1)[0][0])
        self.assertLessEqual(max(abs(fill.red() - 0xE8), abs(fill.green() - 0xE8), abs(fill.blue() - 0xE8)), 1)
        # text: 60 % black (label.css) over the label. The grey the glyphs are stored as follows
        # from that alpha and the fill's opacity: the widget is an ARGB image, the fill has alpha
        # `opacity` and the text alpha t, so the pixel is (1 - t) x opacity x 232 / (t + (1 - t) x
        # opacity) (80.7 = 0x50 for 0.6 and 0.8; over an opaque fill it would be 0.4 x 232 = 0x5d).
        # How many pixels are EXACTLY 0x5d was 23 on one machine and 6 on another (#239), hinting of
        # the font build, so the text is the pixels within 4 of the computed grey. At this size
        # there are over a thousand of them (1288 measured); text drawn with another alpha has
        # another grey and leaves only edge pixels in the band (0 to 71 for 0.5, 0.7, 0.75, 0.85).
        spec_alpha = 0.6
        opacity = rec_indicator.BADGE_BACKGROUND_OPACITY_DEFAULT_PCT / 100
        grey = (1 - spec_alpha) * opacity * fill.red() / (spec_alpha + (1 - spec_alpha) * opacity)
        text = sum(n for c, n in found.items() if c[1:3] == c[3:5] == c[5:7] and abs(int(c[1:3], 16) - grey) <= 4)
        self.assertGreater(text, 1000, f'{text} pixels within 4 of grey {grey:.1f}: {found.most_common(14)}')
        # user 2026-12-06: the glyph engraved into the label, no blue square
        self.assertEqual(sum(n for c, n in found.items() if c[5:7] > c[1:3]), 0, 'no blue')
        self.assertGreater(found['#8b8b8b'], 10)                  # the engraved glyph

    def test_error_is_a_solid_red_label_with_a_white_warning_circle(self):
        # user 2026-12-05: solid `ui red label` (not basic) on the floating badge
        with mock.patch.object(rec_indicator.icons, 'pixmap', side_effect=rec_indicator.icons.pixmap) as svg:
            self.badge.updateStatus('error')
            found = colours(self.badge)
        self.assertEqual(found.most_common(1)[0][0], '#db2828')
        self.assertGreater(found['#ffffff'], 30)
        name, _, color, _ = svg.call_args.args
        self.assertEqual((name, color.name()), ('warning-circle', '#ffffff'))


class Motion(unittest.TestCase):
    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def at(self, animation, fraction):
        animation.setCurrentTime(round(animation.duration() * fraction))
        return self.badge.grab().toImage()

    def test_recording_pulses_the_icon_gently(self):
        from PySide6.QtCore import QAbstractAnimation
        self.badge.updateStatus('recording')
        pulse = self.badge.pulse
        self.assertEqual(pulse.state(), QAbstractAnimation.Running)
        self.assertEqual(pulse.loopCount(), -1)
        self.assertGreaterEqual(pulse.duration(), 1000)     # gentle: at least a second a beat
        self.assertNotEqual(self.at(pulse, 0), self.at(pulse, 0.5))
        self.assertEqual(self.at(pulse, 0), self.at(pulse, 1.0 - 1e-9))   # a smooth loop

    def test_transcribing_holds_still(self):
        # user 2026-12-05: the logo replaces the spinner; no spinning
        from PySide6.QtCore import QAbstractAnimation
        from whisperwriter.ui.widgets.live_animation import animations_of
        self.badge.updateStatus('transcribing')
        running = [a for a in animations_of(self.badge) if a.state() == QAbstractAnimation.Running]
        self.assertEqual(running, [])
        self.assertIn(self.badge.pulse, animations_of(self.badge), 'control: they are looked at')

    def test_only_recording_pulses_and_hiding_stops_it(self):
        from PySide6.QtCore import QAbstractAnimation
        running = lambda: self.badge.pulse.state() == QAbstractAnimation.Running  # noqa: E731
        self.badge.updateStatus('recording')
        self.assertTrue(running())
        self.badge.updateStatus('error')
        self.assertFalse(running())
        self.badge.updateStatus('recording')
        self.badge.updateStatus('idle')
        self.assertFalse(self.badge.isVisible())
        self.assertFalse(running())
        self.badge.updateStatus('recording')
        self.badge.hide()                     # e.g. the error/notice hide timer
        self.assertFalse(running())


class Morph(unittest.TestCase):
    """rc.6 item 3: REC -> Transcribing. The label's width shrinks to the new width and its
    background fades from the REC red to the label grey, in parallel, over DURATION_FAST_MS with
    an in-out easing; the text switches at once; the window mask follows every frame."""

    def setUp(self):
        from whisperwriter.ui import tokens
        self.tokens = tokens
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        # the widths the two labels have when shown cold, i.e. without any transition
        cold = RecIndicator()
        self.addCleanup(cold.deleteLater)
        self.addCleanup(cold.hide)
        cold.updateStatus('recording')
        self.rec_width = cold.width()
        cold.updateStatus('idle')
        cold.updateStatus('transcribing')
        self.transcribing_width = cold.width()
        self.height = cold.height()

    def start(self, badge=None):
        badge = badge or self.badge
        badge.updateStatus('recording')
        badge.updateStatus('transcribing')
        badge.morph.pause()
        return badge

    def frame(self, badge, fraction):
        badge.morph.setCurrentTime(round(badge.morph.duration() * fraction))

    def test_the_widths_differ_so_there_is_something_to_animate(self):
        self.assertGreater(self.rec_width, self.transcribing_width)

    def test_it_runs_the_fast_duration_with_an_in_out_easing(self):
        self.start()
        self.assertEqual(self.badge.morph.duration(), self.tokens.DURATION_FAST_MS)
        self.assertEqual(self.badge.morph.duration(), 300)
        # #1: the default EASE_IN_OUT, CSS cubic-bezier(0.42, 0, 0.58, 1), exactly
        curve = self.badge.morph.easingCurve()
        self.assertEqual(curve.type(), QEasingCurve.BezierSpline)
        self.assertEqual(self.tokens.EASE_IN_OUT, (0.42, 0.0, 0.58, 1.0))
        self.assertLess(curve_error(curve, self.tokens.EASE_IN_OUT), 1e-3)

    def test_the_first_frame_is_the_recording_label_and_the_last_is_transcribing(self):
        from whisperwriter.ui.theme import LABEL_BACKGROUND, RED
        self.start()
        self.frame(self.badge, 0)
        self.assertEqual(self.badge.width(), self.rec_width)
        self.assertEqual(self.badge.background_color().name(), QColor(RED).name())
        self.frame(self.badge, 1)
        self.assertEqual(self.badge.width(), self.transcribing_width)
        self.assertEqual(self.badge.background_color().name(), QColor(LABEL_BACKGROUND).name())
        self.assertEqual(self.badge.height(), self.height)

    def test_width_and_colour_move_together_between_the_ends(self):
        from whisperwriter.ui.theme import LABEL_BACKGROUND, RED
        self.start()
        red, grey = QColor(RED), QColor(LABEL_BACKGROUND)
        widths, greens = [], []
        for step in range(0, 11):      # ascending: reaching the end stops the animation
            self.frame(self.badge, step / 10)
            widths.append(self.badge.width())
            greens.append(self.badge.background_color().green())
            # both are the same fraction of the way at every frame (one progress value)
            w_part = (self.rec_width - widths[-1]) / (self.rec_width - self.transcribing_width)
            c_part = (greens[-1] - red.green()) / (grey.green() - red.green())
            self.assertAlmostEqual(w_part, c_part, delta=0.03, msg=step)
        self.assertEqual(widths, sorted(widths, reverse=True))
        self.assertEqual(greens, sorted(greens))
        self.assertTrue(any(self.transcribing_width < w < self.rec_width for w in widths))

    def test_the_text_switches_at_once(self):
        self.start()
        self.frame(self.badge, 0)
        self.assertEqual(self.badge.text(), '轉寫中')
        self.assertEqual(self.badge.icon_name(), 'logo')
        self.assertFalse(self.badge.waveform_visible())

    def test_the_painted_label_changes_from_red_to_grey(self):
        self.start()
        self.frame(self.badge, 0)
        self.assertGreater(reddish(self.badge), 0)
        self.frame(self.badge, 1)
        self.assertEqual(reddish(self.badge), 0)

    def test_the_text_colour_is_the_ease_in_out_blend_of_the_two_labels_text_colours(self):
        from whisperwriter.ui.theme import LABEL_TEXT
        self.start()
        white, dark = QColor('#FFFFFF'), rec_indicator._rgba(LABEL_TEXT)
        for fraction in (0.0, 0.25, 0.5, 0.75):
            self.frame(self.badge, fraction)
            eased = reference_bezier(*self.tokens.EASE_IN_OUT, fraction)
            got = self.badge.text_color()
            for channel in ('red', 'green', 'blue', 'alpha'):
                want = getattr(white, channel)() + (getattr(dark, channel)() - getattr(white, channel)()) * eased
                self.assertAlmostEqual(getattr(got, channel)(), want, delta=1, msg=(fraction, channel))
        self.frame(self.badge, 0.5)       # the middle is a real blend, not either end
        self.assertNotEqual(self.badge.text_color().name(), white.name())
        self.assertNotEqual(self.badge.text_color().name(), dark.name())

    def test_the_text_colour_starts_white_and_ends_on_the_transcribing_colour(self):
        from whisperwriter.ui.theme import LABEL_TEXT
        self.start()
        self.frame(self.badge, 0)
        self.assertEqual(self.badge.text_color().name(), QColor('#FFFFFF').name())
        self.frame(self.badge, 1)        # reaching the end stops the animation
        self.assertEqual(self.badge.text_color().rgba(), rec_indicator._rgba(LABEL_TEXT).rgba())

    def test_text_and_background_share_one_progress(self):
        from whisperwriter.ui.theme import LABEL_BACKGROUND, LABEL_TEXT, RED
        self.start()
        red, grey = QColor(RED), QColor(LABEL_BACKGROUND)
        white, dark = QColor('#FFFFFF'), rec_indicator._rgba(LABEL_TEXT)
        for step in range(1, 10):
            self.frame(self.badge, step / 10)
            bg = (self.badge.background_color().green() - red.green()) / (grey.green() - red.green())
            fg = (self.badge.text_color().green() - white.green()) / (dark.green() - white.green())
            self.assertAlmostEqual(bg, fg, delta=0.03, msg=step)

    def test_outside_a_morph_the_text_colour_is_the_statuss_own(self):
        from PySide6.QtCore import QAbstractAnimation
        from whisperwriter.ui.theme import LABEL_TEXT
        for status, want in (('recording', '#FFFFFF'), ('error', '#FFFFFF'), ('transcribing', LABEL_TEXT)):
            self.badge.updateStatus('idle')
            self.badge.updateStatus(status)
            self.assertEqual(self.badge.morph.state(), QAbstractAnimation.Stopped)
            self.assertEqual(self.badge.text_color().rgba(), rec_indicator._rgba(want).rgba(), status)

    def test_the_logo_ink_follows_the_blended_background(self):
        from whisperwriter.ui.theme import ENGRAVE_INK
        self.start()
        calls = []
        real = rec_indicator.icons.engraved_logo_pixmap

        def spy(height, dpr, ink, highlight):
            calls.append(QColor(ink))
            return real(height, dpr, ink, highlight)
        with mock.patch.object(rec_indicator.icons, 'engraved_logo_pixmap', spy):
            for fraction in (0.0, 0.5, 0.9):
                self.frame(self.badge, fraction)
                self.badge.grab()
                want = rec_indicator._over(ENGRAVE_INK, self.badge.background_color())
                self.assertEqual(calls[-1].rgba(), want.rgba(), fraction)
        # the ink really differs between frames (it is not the final ink all along)
        self.assertGreater(len({c.rgba() for c in calls}), 1)

    def test_the_label_stays_centred_while_it_shrinks(self):
        self.start()
        centres = set()
        for step in range(0, 11):
            self.frame(self.badge, step / 10)
            centres.add(self.badge.geometry().center().x())
        self.assertLessEqual(max(centres) - min(centres), 1)

    def test_the_mask_follows_every_frame_without_a_compositor(self):
        badge = RecIndicator('xcb', lambda: False)
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        self.assertTrue(badge.masked)
        self.start(badge)
        seen = set()
        for step in range(0, 11):
            self.frame(badge, step / 10)
            seen.add(badge.width())
            self.assertEqual(badge.mask().boundingRect().width(), badge.width(), step)
            self.assertEqual(badge.mask().boundingRect().height(), badge.height(), step)
            self.assertEqual(badge.mask(), badge.label_region(), step)
        self.assertGreater(len(seen), 3)

    def test_it_really_runs_and_ends_on_the_transcribing_label(self):
        from PySide6.QtCore import QAbstractAnimation
        self.badge.updateStatus('recording')
        self.badge.updateStatus('transcribing')
        self.assertEqual(self.badge.morph.state(), QAbstractAnimation.Running)
        assert_within(self, lambda: self.badge.morph.state() == QAbstractAnimation.Stopped,
                      f'the {self.tokens.DURATION_FAST_MS} ms morph to the transcribing label to end')
        self.assertEqual(self.badge.morph.state(), QAbstractAnimation.Stopped)
        self.assertEqual(self.badge.width(), self.transcribing_width)

    def test_only_recording_to_transcribing_animates(self):
        from PySide6.QtCore import QAbstractAnimation
        from whisperwriter.ui.theme import LABEL_BACKGROUND, RED
        for before, after, colour in (('idle', 'transcribing', LABEL_BACKGROUND),
                                      ('recording', 'error', RED),
                                      ('error', 'transcribing', LABEL_BACKGROUND)):
            self.badge.updateStatus('idle')
            if before != 'idle':
                self.badge.updateStatus(before)
            self.badge.updateStatus(after)
            self.assertEqual(self.badge.morph.state(), QAbstractAnimation.Stopped, (before, after))
            self.assertEqual(self.badge.background_color().name(), QColor(colour).name())

    def test_hiding_during_the_morph_stops_it(self):
        from PySide6.QtCore import QAbstractAnimation
        self.badge.updateStatus('recording')
        self.badge.updateStatus('transcribing')
        self.badge.updateStatus('idle')
        self.assertEqual(self.badge.morph.state(), QAbstractAnimation.Stopped)


class PeakFeed(unittest.TestCase):
    """push_level is what the settings preview feeds (0.2.1 #45); these pin what it relies on."""

    def setUp(self):
        self.badge = RecIndicator()
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def test_peaks_are_dropped_unless_recording_and_clamped_to_zero_one(self):
        self.badge.push_level(0.5)                          # not recording yet: dropped
        self.assertEqual(self.badge.levels(), [0.0] * rec_indicator.WAVE_PEAKS)
        self.badge.updateStatus('recording')
        self.badge.push_level(0.5)
        self.badge.push_level(2.0)
        self.assertEqual(self.badge.levels()[-2:], [0.5, 1.0])
        self.badge.updateStatus('idle')                     # hides: dropped again
        self.badge.push_level(0.3)
        self.assertEqual(self.badge.levels()[-1], 1.0)

    def test_the_buffer_keeps_the_last_wave_peaks_values(self):
        self.badge.updateStatus('recording')
        for i in range(rec_indicator.WAVE_PEAKS + 50):
            self.badge.push_level(i / 1000)
        self.assertEqual(self.badge.levels(),
                         [i / 1000 for i in range(50, rec_indicator.WAVE_PEAKS + 50)])


if __name__ == '__main__':
    unittest.main()
