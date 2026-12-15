# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The tray icon's two ACTIVE pictures (#77, narrowed by #124): white line art on a SOLID rounded
square, no outer border, for recording and transcribing.

The idle picture is not drawn here: since #124 it is the app logo exactly as 0.3.0 showed it
(`tray.logo_icon`, the .ico with artwork per size). The maintainer wants the everyday icon
unchanged and only the two states that mean "the program is busy" to stand out.

Why a background at all: the old recording and transcribing pictures were bare line art on
nothing, so on a dark taskbar they were thin dark strokes that nearly vanished. A solid square
carries its own contrast against either bar.

One function draws both pictures: `render_image(state, physical)`. The tray (`tray.Tray`) shows
it, and `tools/tray_icon_sketches.py` renders the same function, so the sketch sheet is exactly
what ships.

Where the values come from (nothing here is a copy of another module's value):
- the background of transcribing: `tokens.PRIMARY`, Fomantic's primary blue, a clearly DARKER
  blue than the logo's, so that the three states tell apart at a glance (maintainer 2026-12-15,
  #124: idle is the pale-blue logo, transcribing was nearly the same blue as it, #77 had used
  `icons.LOGO_FLOOR`); recording: `tokens.RED`, the red of the REC label and the red buttons;
- the white line art: `icons.LOGO_HIGHLIGHT`;
- the corner radius: Fomantic's 4 px at a 16 px icon (`tokens.RADIUS_PX`), i.e. a quarter of the
  side, scaled with the icon;
- transcribing draws the logo's own glyph (a microphone with a pen nib), the nib turned by
  `icons._paint_nib_turn` (the tray shows one still picture per state; it does not animate);
  recording draws the Phosphor microphone.

Artwork by PHYSICAL size (.claude/rules/ui-design.md § Look, icon weight): below
`TRAY_THIN_MIN_PX` the heavier flat artwork (the logo's `logo-small.svg`, Phosphor's Regular
microphone), from there the Thin one. The tray's threshold is higher than every other icon's: see
the stated exception in that rule.
"""
import os
import re

from whisperwriter import app_paths
from whisperwriter import icons

ACTIVE_STATES = ('recording', 'transcribing')   # idle is `tray.logo_icon`, not drawn here (#124)

# The first physical size drawn in the Thin artwork. The rest of the program uses
# `icons.THIN_MIN_PX` (24); on a solid square the Thin glyph is too faint from 24 to 32 px, so the
# tray keeps the heavier artwork up to and including 32 (the exception recorded in ui-design.md).
TRAY_THIN_MIN_PX = 33

# Fractions of the icon's side, chosen by eye on the sketch sheet.
GLYPH_HEIGHT = 0.72             # the logo glyph's height
MIC_BOX = 0.84                  # the Phosphor microphone's square (its artwork fills 7/8 of it)
TRANSCRIBING_NIB_ANGLE = 55.0   # degrees, mid-turn: tells transcribing from idle in a still picture

# The sizes the QIcon carries pictures for: a Windows tray asks for a physical size, 16 to 32
# logical px times the display scale (16 at 100 %, 20 at 125 %, 24 at 150 %, 32 at 200 %, and
# 40 / 48 / 64 for 20-32 px slots at 125 to 200 %), and Qt takes the nearest one.
ICON_SIZES = tuple(range(16, 65))

_source_cache = {}


def weight_for(physical):
    """'regular' (the heavier artwork) or 'thin' for a tray icon of `physical` device pixels."""
    return 'thin' if physical >= TRAY_THIN_MIN_PX else 'regular'


def _check_state(state):
    if state not in ACTIVE_STATES:
        raise ValueError(f'tray_icon draws only {ACTIVE_STATES}, not {state!r} '
                         '(the idle picture is tray.logo_icon, #124)')


def state_colour(state):
    """The square's colour: red while recording, Fomantic's primary blue while transcribing."""
    from PySide6.QtGui import QColor
    from whisperwriter.ui import tokens
    _check_state(state)
    return QColor(tokens.RED if state == 'recording' else tokens.PRIMARY)


def line_colour():
    from PySide6.QtGui import QColor
    return QColor(icons.LOGO_HIGHLIGHT)


def corner_radius(physical):
    """Fomantic's 4 px at a 16 px icon, as a quarter of the side."""
    from whisperwriter.ui import tokens
    return physical * tokens.RADIUS_PX / 16


def _white_glyph_parts(heavy):
    """(microphone renderer, nib renderer, nib centre, glyph bounds) of the logo glyph, white, on
    the 256 grid: the heavy flat artwork of logo-small.svg when `heavy`, else logo.svg's Thin."""
    if heavy not in _source_cache:
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer
        ink = '#4A8CC8'
        if heavy:
            path = os.path.join(app_paths.bundle_dir(), 'assets', 'logo', 'logo-small.svg')
            with open(path, encoding='utf-8') as f:
                text = f.read()
            text, n = re.subn(r'<path\s+id="background".*?/>', '', text, flags=re.S)
            if n != 1:
                raise ValueError(f'{path}: expected one background path, found {n}')
            head = '<g fill="none" stroke="#4A8CC8" stroke-width="24"'
            nib = '<path fill="#4A8CC8" stroke-width="16" d="M106,196H150L128,236Z"/>'
            if text.count(head) != 1 or text.count(nib) != 1:
                raise ValueError(f'{path} is not in the expected form')
            text = text.replace(head, head.replace('<g ', '<g id="glyph" '))
            glyph = text.replace(nib, f'<g id="{icons.LOGO_NIB_ID}">{nib}</g>')
        else:
            glyph = icons._logo_layers(icons._logo_source())[1].decode('utf-8')
        glyph = glyph.replace(ink, icons.LOGO_HIGHLIGHT).encode('utf-8')
        mic, nib_svg = icons._split_nib(glyph)
        nib_renderer = QSvgRenderer(QByteArray(nib_svg))
        nib_bounds = nib_renderer.boundsOnElement(icons.LOGO_NIB_ID)
        bounds = QSvgRenderer(QByteArray(glyph)).boundsOnElement('glyph')
        _source_cache[heavy] = (QSvgRenderer(QByteArray(mic)), nib_renderer,
                                (nib_bounds.center().x(), nib_bounds.center().y()), bounds)
    return _source_cache[heavy]


def _paint_logo_glyph(painter, physical, region, nib_angle):
    """The logo glyph fitted into `region` (QRectF, device px) of a physical-px icon."""
    from PySide6.QtCore import QRectF
    mic_renderer, nib_renderer, (cx, cy), bounds = _white_glyph_parts(
        weight_for(physical) == 'regular')
    scale = min(region.height() / bounds.height(), region.width() / bounds.width())
    left = region.center().x() - bounds.center().x() * scale
    top = region.center().y() - bounds.center().y() * scale
    extent = 256 * scale
    mic_renderer.render(painter, QRectF(left, top, extent, extent))
    painter.save()
    icons._paint_nib_turn(painter, nib_renderer, cx, cy, scale, nib_angle, (left, top), extent)
    painter.restore()


def _paint_microphone(painter, physical):
    """The Phosphor microphone, white, centred, in the weight `weight_for` picks."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    box = max(1, round(physical * MIC_BOX))
    pm = QPixmap(box, box)
    pm.fill(Qt.transparent)
    inner = QPainter(pm)
    try:
        QSvgRenderer(icons.svg_path('microphone', weight_for(physical))).render(inner)
        inner.setCompositionMode(QPainter.CompositionMode_SourceIn)
        inner.fillRect(pm.rect(), QColor(icons.LOGO_HIGHLIGHT))
    finally:
        inner.end()
    offset = (physical - box) / 2
    painter.drawPixmap(QRectF(offset, offset, box, box), pm, QRectF(0, 0, box, box))


def render_image(state, physical):
    """The tray picture of an active `state` as a physical x physical QImage: the solid rounded
    square (transparent outside it) with the white line art. Any other state (idle included) is a
    ValueError: idle is not drawn here."""
    _check_state(state)
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter, QPainterPath
    image = QImage(physical, physical, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        radius = corner_radius(physical)
        square = QPainterPath()
        square.addRoundedRect(QRectF(0, 0, physical, physical), radius, radius)
        painter.fillPath(square, state_colour(state))
        try:
            if state == 'recording':
                _paint_microphone(painter, physical)
            else:
                height = physical * GLYPH_HEIGHT
                region = QRectF(0, (physical - height) / 2, physical, height)
                _paint_logo_glyph(painter, physical, region,
                                  TRANSCRIBING_NIB_ANGLE if state == 'transcribing' else 0.0)
        except ImportError:
            icons._warn_no_qtsvg()      # no QtSvg: the square alone, like the blank Phosphor icons
    finally:
        painter.end()
    return image


def make_icon(state):
    """A QIcon of `state` with a picture for every size in ICON_SIZES."""
    from PySide6.QtGui import QIcon, QPixmap
    icon = QIcon()
    for physical in ICON_SIZES:
        icon.addPixmap(QPixmap.fromImage(render_image(state, physical)))
    return icon
