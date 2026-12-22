#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Sheet of the tray icons as they ship (#77, #124). It changes nothing in the app.

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/tray_icon_sketches.py \
        --out build/tray-sketches

writes `<out>/tray-sketches.png` (the whole sheet) and `<out>/tray-sketches-16px.png` (the 16 px
column at 2x, nearest-neighbour, for a close look) and prints the contrast ratios.

The idle rows show the plain 0.3.0 icon, `tray.logo_icon()`, the very QIcon the tray shows at
rest (#124); they are kept (not dropped) so the sheet shows the three states side by side and one
can judge that they tell apart. The recording and transcribing rows are drawn by
`whisperwriter.tray_icon.render_image`, the function the tray itself uses, so the sheet shows
exactly what ships (white line art on a solid rounded square, no outer border; see that module
for where each colour, the radius and the artwork come from). It began as the sketch sheet that
the shape was chosen from (rounded square or circle; the rounded square won).

Rows are state x background; columns are the tray sizes 16, 20, 24 and 32 logical px at display
scales 1.0, 1.25, 1.5 and 2.0. Every cell is drawn at the PHYSICAL size (logical x scale,
rounded: Qt hands a Windows tray icon 16 px at 100 %, 20 px at 125 %, 24 px at 150 %), one sheet
pixel per device pixel, so view the PNG at 100 % (a viewer that scales it shows something else).

The taskbar and panel colours are APPROXIMATE (Windows themes the taskbar with Mica / acrylic
and the user's accent, Linux panels follow the desktop theme); they stand for "a dark bar" and
"a light bar", not for an exact value. The flat colours of Windows 11's own taskbar are not
documented by Microsoft; #1C1C1C and #F3F3F3 are the usual measured values of its dark and light
themes. The Linux ones are KDE Breeze's dark and light panel colours.
"""
import argparse
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (label, colour): approximate, see the module docstring.
BACKGROUNDS = (
    ('Win11 dark', '#1C1C1C'),
    ('Win11 light', '#F3F3F3'),
    ('Linux dark', '#232629'),
    ('Linux light', '#EFF0F1'),
)
LOGICAL_SIZES = (16, 20, 24, 32)
SCALES = (1.0, 1.25, 1.5, 2.0)

CELL = 68                       # a cell's side in sheet pixels (a 64 px icon fits)
LABEL_W = 230
HEADER_H = 44
ROW_GAP_STATE = 8               # extra space between two states


STATES = ('idle', 'recording', 'transcribing')


def state_image(state, px):
    """The picture the tray shows for `state` at `px` device pixels: idle is the logo's .ico (what
    0.3.0 showed), the others are drawn by tray_icon."""
    from whisperwriter import tray, tray_icon
    if state == 'idle':
        return tray.logo_icon().pixmap(px, px).toImage()
    return tray_icon.render_image(state, px)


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
    from whisperwriter import tray_icon
    cell = CELL * zoom
    columns = [(s, sc) for s in logical_sizes for sc in SCALES]
    states = STATES
    rows = [(state, bg) for state in states for bg in BACKGROUNDS]
    width = LABEL_W + len(columns) * cell
    height = HEADER_H + len(rows) * cell + (len(states) - 1) * ROW_GAP_STATE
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
    for state in states:
        if state != states[0]:
            y += ROW_GAP_STATE
        for label, bg in BACKGROUNDS:
            painter.fillRect(LABEL_W, y, len(columns) * cell, cell, QColor(bg))
            painter.setPen(ink)
            painter.drawText(QRect(6, y, LABEL_W - 8, cell), Qt.AlignVCenter | Qt.AlignLeft,
                             f'{state} / {label}')
            for i, (size, scale) in enumerate(columns):
                px = physical_px(size, scale)
                image = state_image(state, px)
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
    """White line art on each square colour, and each square colour on each background (WCAG:
    3:1 is the bar for a graphical object, 4.5:1 for small text). `transcribing-was` is #77's
    LOGO_FLOOR square, for comparison with the PRIMARY one that replaced it (#124)."""
    from PySide6.QtGui import QColor
    from whisperwriter import icons, tray_icon
    white = tray_icon.line_colour()
    print('contrast ratios (WCAG; 3:1 is the bar for a graphical object)')
    squares = [(state, tray_icon.state_colour(state)) for state in tray_icon.ACTIVE_STATES]
    squares.append(('transcribing-was', QColor(icons.LOGO_FLOOR)))
    for state, colour in squares:
        line = f'  {state:16s} {colour.name().upper()}  white line art on it {contrast(white, colour):.2f}'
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
