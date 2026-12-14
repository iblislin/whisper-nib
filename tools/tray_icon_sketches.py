#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Sketch sheet for choosing the tray icon's shape (#77, step 1). It changes nothing in the app.

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python tools/tray_icon_sketches.py \
        --out build/tray-sketches

writes `<out>/tray-sketches.png` (the whole sheet) and `<out>/tray-sketches-16px.png` (the 16 px
column at 2x, nearest-neighbour, for a close look) and prints the contrast ratios.

What #77 decided: a SOLID background shape, white line art, NO outer border; idle is the logo's
blue, recording is red, transcribing is the logo's blue plus the transcribing animation. What is
left to choose, and what the sheet shows, is the shape: a rounded square or a circle.

Rows are shape x state x background; columns are the tray sizes 16, 20, 24 and 32 logical px at
display scales 1.0, 1.25 and 1.5. Every cell is drawn at the PHYSICAL size (logical x scale,
rounded: Qt hands a Windows tray icon 16 px at 100 %, 20 px at 125 %, 24 px at 150 %), one sheet
pixel per device pixel, so view the PNG at 100 % (a viewer that scales it shows something else).

Where the pictures come from (nothing here is a copy of the app's own values):
- blue: `icons.LOGO_FLOOR` (the logo's groove-floor blue, the only blue the logo defines in code);
- red: `tokens.RED` (Fomantic's red, the one the REC label and the red buttons use);
- white line art: `icons.LOGO_HIGHLIGHT`;
- the radius: Fomantic's 4 px at a 16 px icon (`tokens.RADIUS_PX`), i.e. a quarter of the side,
  scaled with the icon;
- idle and transcribing: the logo's own glyph (microphone with a pen nib), in the weight the .ico
  uses (the heavier flat artwork of `logo-small.svg` below 24 physical px, the Thin one of
  `logo.svg` from 24), the nib turned by `icons._paint_nib_turn` while transcribing;
- recording: the Phosphor microphone, the weight chosen by `icons.weight_for` (today's recording
  tray picture is a microphone too).

The taskbar and panel colours are APPROXIMATE (Windows themes the taskbar with Mica / acrylic
and the user's accent, Linux panels follow the desktop theme); they stand for "a dark bar" and
"a light bar", not for an exact value. The flat colours of Windows 11's own taskbar are not
documented by Microsoft; #1C1C1C and #F3F3F3 are the usual measured values of its dark and light
themes. The Linux ones are KDE Breeze's dark and light panel colours.
"""
import argparse
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SHAPES = ('rounded square', 'circle')
STATES = ('idle', 'recording', 'transcribing')
# (label, colour): approximate, see the module docstring.
BACKGROUNDS = (
    ('Win11 dark', '#1C1C1C'),
    ('Win11 light', '#F3F3F3'),
    ('Linux dark', '#232629'),
    ('Linux light', '#EFF0F1'),
)
LOGICAL_SIZES = (16, 20, 24, 32)
SCALES = (1.0, 1.25, 1.5)

# Fractions of the icon's side. Chosen by eye for the sketch; the real icon would pin them.
GLYPH_HEIGHT = 0.72             # the logo glyph's height (idle, recording's microphone box 0.84)
MIC_BOX = 0.84                  # the Phosphor microphone's square, its artwork fills 7/8 of it
TRANSCRIBING_NIB_ANGLE = 55.0   # degrees, mid-turn
PROGRESS = 0.40                 # the sheet shows transcribing at 40 %
PROGRESS_TRACK_ALPHA = 0.35     # of the white, for the part not done yet

CELL = 56                       # a cell's side in sheet pixels (a 48 px icon fits)
LABEL_W = 270
HEADER_H = 44
ROW_GAP_STATE = 8               # extra space between two states
ROW_GAP_SHAPE = 22              # extra space between the two shapes

_source_cache = {}


def _white_glyph_parts(small):
    """(microphone renderer, nib renderer, nib centre, glyph bounds) of the logo glyph, white, on
    the 256 grid: the heavy flat artwork of logo-small.svg when `small`, else logo.svg's Thin."""
    if small not in _source_cache:
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer
        from whisperwriter import app_paths, icons
        ink = '#4A8CC8'
        if small:
            path = os.path.join(app_paths.bundle_dir(), 'assets', 'logo', 'logo-small.svg')
            with open(path, encoding='utf-8') as f:
                text = f.read()
            text, n = re.subn(r'<path\s+id="background".*?/>', '', text, flags=re.S)
            assert n == 1, 'logo-small.svg: expected one background path'
            head = '<g fill="none" stroke="#4A8CC8" stroke-width="24"'
            nib = '<path fill="#4A8CC8" stroke-width="16" d="M106,196H150L128,236Z"/>'
            assert text.count(head) == 1 and text.count(nib) == 1, 'logo-small.svg changed'
            text = text.replace(head, head.replace('<g ', '<g id="glyph" '))
            text = text.replace(nib, f'<g id="{icons.LOGO_NIB_ID}">{nib}</g>')
            glyph = text
        else:
            glyph = icons._logo_layers(icons._logo_source())[1].decode('utf-8')
        glyph = glyph.replace(ink, icons.LOGO_HIGHLIGHT).encode('utf-8')
        mic, nib_svg = icons._split_nib(glyph)
        nib_renderer = QSvgRenderer(QByteArray(nib_svg))
        nib_bounds = nib_renderer.boundsOnElement(icons.LOGO_NIB_ID)
        bounds = QSvgRenderer(QByteArray(glyph)).boundsOnElement('glyph')
        _source_cache[small] = (QSvgRenderer(QByteArray(mic)), nib_renderer,
                                (nib_bounds.center().x(), nib_bounds.center().y()), bounds)
    return _source_cache[small]


def _paint_logo_glyph(painter, physical, region, nib_angle):
    """The logo glyph fitted into `region` (QRectF, device px) of a physical-px icon."""
    from PySide6.QtCore import QRectF
    from whisperwriter import icons
    mic_renderer, nib_renderer, (cx, cy), bounds = _white_glyph_parts(
        icons.weight_for(physical, 1.0) == 'regular')
    scale = min(region.height() / bounds.height(), region.width() / bounds.width())
    left = region.center().x() - bounds.center().x() * scale
    top = region.center().y() - bounds.center().y() * scale
    extent = 256 * scale
    mic_renderer.render(painter, QRectF(left, top, extent, extent))
    painter.save()
    icons._paint_nib_turn(painter, nib_renderer, cx, cy, scale, nib_angle, (left, top), extent)
    painter.restore()


def _shape_path(shape, physical):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPainterPath
    from whisperwriter.ui import tokens
    path = QPainterPath()
    box = QRectF(0, 0, physical, physical)
    if shape == 'circle':
        path.addEllipse(box)
    else:
        # Fomantic's 4 px at a 16 px icon, as a fraction of the side
        radius = physical * tokens.RADIUS_PX / 16
        path.addRoundedRect(box, radius, radius)
    return path


def state_colour(state):
    """The shape's colour: the logo's blue, or red while recording (see the module docstring)."""
    from PySide6.QtGui import QColor
    from whisperwriter import icons
    from whisperwriter.ui import tokens
    return QColor(tokens.RED if state == 'recording' else icons.LOGO_FLOOR)


def render_icon(shape, state, physical):
    """The tray icon for a shape and a state as a physical x physical QImage (transparent
    outside the shape)."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from whisperwriter import icons
    image = QImage(physical, physical, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.fillPath(_shape_path(shape, physical), state_colour(state))
    white = QColor(icons.LOGO_HIGHLIGHT)
    if state == 'recording':
        box = max(1, round(physical * MIC_BOX))
        pm = icons.pixmap('microphone', box, white, dpr=1.0)
        painter.drawPixmap(round((physical - box) / 2), round((physical - box) / 2), pm)
    elif state == 'idle':
        h = physical * GLYPH_HEIGHT
        region = QRectF(0, (physical - h) / 2, physical, h)
        _paint_logo_glyph(painter, physical, region, 0.0)
    else:
        # the glyph above, the progress groove under it
        margin = max(1, round(physical * 0.10))
        bar_h = max(2, round(physical * 0.10))
        gap = max(1, round(physical * 0.06))
        bar_top = physical - margin - bar_h
        region = QRectF(0, margin, physical, bar_top - gap - margin)
        _paint_logo_glyph(painter, physical, region, TRANSCRIBING_NIB_ANGLE)
        side = round(physical * 0.18)
        track = QRectF(side, bar_top, physical - 2 * side, bar_h)
        for rect, alpha in ((track, PROGRESS_TRACK_ALPHA),
                            (QRectF(track.left(), track.top(), track.width() * PROGRESS,
                                    track.height()), 1.0)):
            colour = QColor(white)
            colour.setAlphaF(alpha)
            painter.setPen(Qt.NoPen)
            painter.setBrush(colour)
            if rect is track:
                painter.drawRoundedRect(rect, bar_h / 2, bar_h / 2)
            else:
                painter.setClipRect(rect)
                painter.drawRoundedRect(track, bar_h / 2, bar_h / 2)
                painter.setClipping(False)
    painter.end()
    return image


def physical_px(logical, scale):
    return max(1, round(logical * scale))


def _luminance(colour):
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(colour.red()) + 0.7152 * lin(colour.green()) + 0.0722 * lin(colour.blue())


def contrast(a, b):
    """WCAG contrast ratio of two QColors."""
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def render_sheet(logical_sizes, zoom=1):
    """The comparison sheet as a QImage. `zoom` enlarges the cells (nearest-neighbour: every
    device pixel becomes a zoom x zoom block); the labels stay their size."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
    cell = CELL * zoom
    columns = [(s, sc) for s in logical_sizes for sc in SCALES]
    rows = [(shape, state, bg) for shape in SHAPES for state in STATES for bg in BACKGROUNDS]
    width = LABEL_W + len(columns) * cell
    height = (HEADER_H + len(rows) * cell + (len(STATES) - 1) * len(SHAPES) * ROW_GAP_STATE
              + (len(SHAPES) - 1) * ROW_GAP_SHAPE)
    sheet = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    sheet.fill(QColor('#FFFFFF'))
    painter = QPainter(sheet)
    font = QFont()
    font.setPixelSize(11)
    painter.setFont(font)
    ink = QColor('#222222')

    for i, (size, scale) in enumerate(columns):
        x = LABEL_W + i * cell
        painter.setPen(ink)
        painter.drawText(QRect(x, 4, cell, 18), Qt.AlignCenter, f'{size} px')
        painter.drawText(QRect(x, 22, cell, 18), Qt.AlignCenter,
                         f'x{scale:g} = {physical_px(size, scale)}')

    y = HEADER_H
    for shape in SHAPES:
        if shape != SHAPES[0]:
            y += ROW_GAP_SHAPE
        for state in STATES:
            if state != STATES[0]:
                y += ROW_GAP_STATE
            for label, bg in BACKGROUNDS:
                painter.fillRect(LABEL_W, y, len(columns) * cell, cell, QColor(bg))
                painter.setPen(ink)
                painter.drawText(QRect(6, y, LABEL_W - 8, cell), Qt.AlignVCenter | Qt.AlignLeft,
                                 f'{shape} / {state} / {label}')
                for i, (size, scale) in enumerate(columns):
                    px = physical_px(size, scale)
                    image = render_icon(shape, state, px)
                    if zoom > 1:
                        image = image.scaled(px * zoom, px * zoom, Qt.IgnoreAspectRatio,
                                             Qt.FastTransformation)
                    x = LABEL_W + i * cell + (cell - image.width()) // 2
                    painter.drawImage(x, y + (cell - image.height()) // 2, image)
                y += cell
    painter.setPen(QPen(QColor('#CCCCCC')))
    for i in range(len(logical_sizes) + 1):
        x = LABEL_W + i * len(SCALES) * cell
        painter.drawLine(x, HEADER_H, x, height)
    painter.end()
    return sheet


def print_contrast():
    """White line art on each shape colour, and each shape colour on each background (WCAG: 3:1
    is the bar for a graphical object, 4.5:1 for small text)."""
    from PySide6.QtGui import QColor
    from whisperwriter import icons
    white = QColor(icons.LOGO_HIGHLIGHT)
    print('contrast ratios (WCAG; 3:1 is the bar for a graphical object)')
    for state in ('idle', 'recording'):
        colour = state_colour(state)
        line = f'  {state:10s} {colour.name().upper()}  white line art on it {contrast(white, colour):.2f}'
        for label, bg in BACKGROUNDS:
            line += f' | on {label} {contrast(colour, QColor(bg)):.2f}'
        print(line)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--out', default=os.path.join(REPO, 'build', 'tray-sketches'),
                        help='directory for the PNGs (made if missing)')
    args = parser.parse_args(argv)
    sys.path.insert(0, os.path.join(REPO, 'src'))
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # noqa: F841  (QPixmap needs one)
    os.makedirs(args.out, exist_ok=True)
    whole = os.path.join(args.out, 'tray-sketches.png')
    close = os.path.join(args.out, 'tray-sketches-16px.png')
    if not render_sheet(LOGICAL_SIZES).save(whole):
        raise SystemExit(f'could not write {whole}')
    if not render_sheet((16,), zoom=2).save(close):
        raise SystemExit(f'could not write {close}')
    print(whole)
    print(close)
    print_contrast()


if __name__ == '__main__':
    main()
