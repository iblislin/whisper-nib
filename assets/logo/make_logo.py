# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Render the logo's generated files from its SVG sources (the source of truth):

    assets/whispernib-logo.png   256 px, engraved, from logo.svg (window icon)
    assets/whispernib-logo.ico   16, 20, 24, 32, 48, 64, 128, 256 px (the executable and
                                 MSI icon, and the tray icon while idle): 16 and 20 px flat
                                 from logo-small.svg, 24 px and up engraved from logo.svg
    assets/logo/whispernib-logo-large.png   512 px, the soft engraving below (the README's
                                 picture; not shipped with the app)

    python assets/logo/make_logo.py [--sheet DIR]
    python assets/logo/make_logo.py --large FILE [--light DEGREES]     # only that picture

The look is rc.5's "C2-high", chosen 2026-12-06 (issue #3): a pale blue (#DFF0FF) rounded
square with the glyph carved into it and lit from above. With M the glyph's alpha mask and S
the same mask shifted DOWN by d = half the stroke width:

  1. surface     the rounded square, #DFF0FF
  2. highlight   S in white, drawn first, so a rim shows below every stroke
  3. floor       M in #5C9AD1, the groove floor
  4. shadow      M AND NOT S in #10304F, the upper wall of the groove

Colours "2c" (the user's choice, 2026-12-06, for 0.2.1): floor between rc.5's C2-mid #6FA8DA
and C2-high #4A8CC8, and a much darker upper wall (was #24598C), so the groove reads as carved
at the status page's 96 px; the recipe and the depth are unchanged.

Everything is composited at 4x the icon size and downscaled with a smooth transform, so the
sub-pixel offset survives. The engraving needs strokes wide enough to show it, so the 16 and
20 px entries (which use the heavier logo-small.svg) are flat floor colour on the surface.
The vertical offset runs along vertical stems, so those get no upper-wall shadow except at
their caps.

The large picture has soft edges (#273, version "F", the maintainer's choice of 2026-12-23): the
wall and the rim keep their full strength for half of d and then fade in a straight line over one
whole d. That is the mean of the hard engraving over shifts from 0.5 d to 1.5 d, which is how
`soft_image` draws it. The light can come from another side there: `--light`, in degrees from
straight above, positive from the left.

--sheet also writes DIR/logo-ico-sheet.png: every ICO entry at 100 %, and below it what a
150 % display shows for each logical size (Windows picks the smallest entry at least as large
as the physical size and scales it down), on a light and a dark background.

Needs PySide6 (QtSvg) and magick (ImageMagick 7, for the .ico container and the sheet) on
PATH; the app itself never runs this script, only the files it writes.
"""
import argparse
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.dirname(HERE)
LARGE = os.path.join(HERE, 'logo.svg')
SMALL = os.path.join(HERE, 'logo-small.svg')
ICO_SIZES = (16, 20, 24, 32, 48, 64, 128, 256)
ENGRAVED_MIN_PX = 24    # entries of this size and up are engraved from logo.svg
PNG_PX = 256
LARGE_PNG = os.path.join(HERE, 'whispernib-logo-large.png')
LARGE_PX = 512          # shown at 160 CSS px: one source pixel per device pixel up to a ratio of 3.2
SOFT_START = 0.5        # the soft engraving, in units of d: full strength down to here ...
SOFT_LENGTH = 1.0       # ... then a linear fade over this
SOFT_STEPS = 48
SUPERSAMPLE = 4         # composite at 4x, then downscale with a smooth transform
CONTROL_TOLERANCE = 0.05    # px, the shift control measured on the 1x icon

SURFACE = '#DFF0FF'
FLOOR = '#5C9AD1'       # 2c (0.2.1); C2-high was #4A8CC8
SHADOW = '#10304F'      # 2c (0.2.1); C2-high was #24598C
HIGHLIGHT = '#FFFFFF'
THIN_STROKE = 8.0       # on the 256 grid, logo.svg's glyph
ENLARGE = 1.10          # logo.svg's glyph is scaled by this about the square's centre ...
CENTRE_Y = 135.0        # ... taking the glyph's vertical centre (x centre is 128) to the middle


def _qt():
    """The Qt classes the renderer needs, with an offscreen application alive."""
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    if QGuiApplication.instance() is None:
        _qt.app = QGuiApplication(sys.argv[:1])
    return QByteArray, QRectF, Qt, QColor, QImage, QPainter, QSvgRenderer


def source_for(px):
    """The SVG an entry of px pixels is drawn from."""
    return LARGE if px >= ENGRAVED_MIN_PX else SMALL


def _read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def source_text(px):
    """The SVG text an entry of px pixels is drawn from. logo.svg's glyph is enlarged by
    ENLARGE about the centre of the square; its stroke is divided by ENLARGE so the stroke
    that shows stays THIN_STROKE. logo-small.svg is drawn as it is (it is already enlarged)."""
    text = _read(source_for(px))
    if source_for(px) != LARGE:
        return text
    group = '<g id="glyph" fill="none" stroke="#4A8CC8" stroke-width="8"'
    if text.count(group) != 1:
        raise ValueError('logo.svg: glyph group not in the expected form')
    return text.replace(
        group, f'<g id="glyph" transform="translate(128 128) scale({ENLARGE}) '
               f'translate(-128 -{CENTRE_Y:g})" fill="none" stroke="#4A8CC8" '
               f'stroke-width="{THIN_STROKE / ENLARGE:.4f}"')


def group_end(svg_text, start):
    """The index just past the `</g>` that closes the `<g` opening at `start`: groups nest
    (the glyph holds the `nib` group), so the first `</g>` is not necessarily its own."""
    depth = 0
    for match in re.finditer(r'<g[\s>]|</g>', svg_text[start:]):
        depth += 1 if match.group().startswith('<g') and not match.group().startswith('</') else -1
        if depth == 0:
            return start + match.end()
    raise ValueError('logo.svg: unbalanced <g> groups')


def background_only(svg_text):
    """logo.svg without its glyph: the rounded square alone, in the surface colour."""
    start = svg_text.index('<g id="glyph"')
    end = group_end(svg_text, start)
    return (svg_text[:start] + svg_text[end:]).encode('utf-8')


def glyph_only(svg_text):
    """logo.svg without its `background` path: the glyph alone (its colour is irrelevant,
    only its alpha is used)."""
    bare, count = re.subn(r'<path\s+id="background".*?/>', '', svg_text, flags=re.S)
    if count != 1:
        raise ValueError(f'expected one background path, found {count}')
    return bare.encode('utf-8')


def render(svg, size, dy=0.0, height=None, dx=0.0):
    """An SVG (bytes) drawn into a size x (height or size) ARGB image, shifted down by dy and right
    by dx pixels. Both may be fractional: QSvgRenderer places the viewBox at a sub-pixel origin."""
    QByteArray, QRectF, Qt, QColor, QImage, QPainter, QSvgRenderer = _qt()
    image = QImage(size, height or size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    QSvgRenderer(QByteArray(svg)).render(painter, QRectF(dx, dy, size, size))
    painter.end()
    return image


def downscale(image, size, height=None):
    """Smooth downscale to size x (height or size): the supersampling resolve step."""
    _, _, Qt, _, _, _, _ = _qt()
    return image.scaled(size, height or size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def tint(mask, colour):
    """The alpha of `mask`, filled with `colour`."""
    _, _, Qt, QColor, QImage, QPainter, _ = _qt()
    out = QImage(mask.size(), QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.drawImage(0, 0, mask)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(out.rect(), QColor(colour))
    painter.end()
    return out


def upper_wall(mask, shifted, colour):
    """M AND NOT S in `colour`: the part of the glyph whose upper neighbour (the shifted copy)
    is empty, which is the upper wall of the groove."""
    _, _, _, _, _, QPainter, _ = _qt()
    shade = tint(mask, colour)
    painter = QPainter(shade)
    painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    painter.drawImage(0, 0, shifted)
    painter.end()
    return shade


def depth_hi(px):
    """The shift d in pixels at the render resolution: half the stroke, at least 1 px."""
    stroke_hi = THIN_STROKE * px * SUPERSAMPLE / 256.0
    return max(1.0, stroke_hi / 2.0)


def depth_1x(px):
    """The shift d in pixels of the final icon (px / 64 for the Thin stroke)."""
    return depth_hi(px) / SUPERSAMPLE


def entry_image(px, flat=None):
    """The icon of px pixels as a QImage. `flat` (default: below ENGRAVED_MIN_PX) draws the
    source artwork as it is, in the floor colour, with no engraving."""
    if flat is None:
        flat = px < ENGRAVED_MIN_PX
    hi = px * SUPERSAMPLE
    text = source_text(px)
    if flat:
        return downscale(render(text.encode('utf-8'), hi), px)
    mask = render(glyph_only(text), hi)
    shifted = render(glyph_only(text), hi, depth_hi(px))
    out = render(background_only(text), hi)
    _, _, _, _, _, QPainter, _ = _qt()
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.drawImage(0, 0, tint(shifted, HIGHLIGHT))             # the rim, under the stroke
    painter.drawImage(0, 0, tint(mask, FLOOR))                    # the groove floor
    painter.drawImage(0, 0, upper_wall(mask, shifted, SHADOW))    # the shadowed upper wall
    painter.end()
    return downscale(out, px)


def _filled(mask, colour, share=1.0):
    """`mask` with its colour replaced by `colour` at `share` of its opacity, in 16 bits a channel."""
    _, _, _, QColor, QImage, QPainter, _ = _qt()
    colour = QColor(colour)
    colour.setAlphaF(share)
    out = mask.convertToFormat(QImage.Format_RGBA64_Premultiplied)
    painter = QPainter(out)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(out.rect(), colour)
    painter.end()
    return out


def soft_image(px, light=0.0):
    """The logo of px pixels with the soft engraving, lit from `light` degrees from straight above,
    positive from the left.

    The mean is taken in 16 bits a channel: QPainter rounds an opacity to 1/256, so 48 layers drawn
    at an opacity of 1/48 add up to 5/6 of what they should."""
    _, _, Qt, _, QImage, QPainter, _ = _qt()
    hi = px * SUPERSAMPLE
    text = source_text(px)
    glyph, depth = glyph_only(text), depth_hi(px)
    right, down = math.sin(math.radians(light)), math.cos(math.radians(light))

    def compose(base, *layers):
        painter = QPainter(base)
        for mode, layer in layers:
            painter.setCompositionMode(mode)
            painter.drawImage(0, 0, layer)
        painter.end()
        return base

    over, within = QPainter.CompositionMode_SourceOver, QPainter.CompositionMode_DestinationIn
    rim = QImage(hi, hi, QImage.Format_RGBA64_Premultiplied)
    rim.fill(Qt.transparent)
    for i in range(SOFT_STEPS):
        way = depth * (SOFT_START + SOFT_LENGTH * (i + 0.5) / SOFT_STEPS)
        layer = _filled(render(glyph, hi, way * down, dx=way * right), HIGHLIGHT, 1 / SOFT_STEPS)
        compose(rim, (QPainter.CompositionMode_Plus, layer))
    # inside the glyph: the wall's colour, and the floor's where the light reaches it
    full = QImage(hi, hi, QImage.Format_RGBA64_Premultiplied)
    full.fill(Qt.white)
    square = render(background_only(text), hi)
    groove = compose(_filled(full, SHADOW), (over, _filled(rim, FLOOR)), (within, render(glyph, hi)))
    out = compose(_filled(full, SURFACE), (over, rim), (over, groove), (within, square))
    return downscale(out.convertToFormat(QImage.Format_ARGB32_Premultiplied), px)


def _profile(image):
    """Total alpha and alpha-weighted mean row of an image."""
    total = weighted = 0.0
    for y in range(image.height()):
        for x in range(image.width()):
            alpha = image.pixelColor(x, y).alpha()
            total += alpha
            weighted += alpha * y
    assert total > 0, 'profile of an empty mask'
    return total, weighted / total


def check_shift(px):
    """Control, measured on the 1x icon after the smooth downscale: the shifted mask sits
    depth_1x(px) lower, within CONTROL_TOLERANCE, and keeps the mask's area. Rendered on
    canvases 16 px taller than the icon so nothing is clipped while measuring.
    Returns (measured shift, expected shift, share of the shifted ink past the icon bottom)."""
    text = glyph_only(source_text(ENGRAVED_MIN_PX))
    hi, canvas = px * SUPERSAMPLE, px + 16
    mask = downscale(render(text, hi, 0.0, canvas * SUPERSAMPLE), px, canvas)
    shifted = downscale(render(text, hi, depth_hi(px), canvas * SUPERSAMPLE), px, canvas)
    mask_area, mask_row = _profile(mask)
    shift_area, shift_row = _profile(shifted)
    measured, expected = shift_row - mask_row, depth_1x(px)
    assert abs(measured - expected) < CONTROL_TOLERANCE, (px, measured, expected)
    assert abs(shift_area / mask_area - 1.0) < 0.02, (px, shift_area, mask_area)
    past = sum(shifted.pixelColor(x, y).alpha() for y in range(px, canvas) for x in range(px))
    return measured, expected, past / shift_area


def render_entries(workdir):
    """One PNG per ICO size, in ICO_SIZES order."""
    entries = []
    for px in ICO_SIZES:
        out = os.path.join(workdir, f'entry-{px}.png')
        if not entry_image(px).save(out, 'PNG'):
            raise OSError(f'cannot write {out}')
        entries.append(out)
    return entries


def _ico_directory(data):
    """[(width, height, entry_header_bytes, image_bytes)] of an .ico file's entries."""
    reserved, kind, count = struct.unpack_from('<HHH', data, 0)
    if (reserved, kind) != (0, 1):
        raise ValueError('not an .ico file')
    out = []
    for i in range(count):
        header = data[6 + 16 * i:6 + 16 * (i + 1)]
        w, h = header[0] or 256, header[1] or 256
        size, offset = struct.unpack_from('<II', header, 8)
        out.append((w, h, header, data[offset:offset + size]))
    return out


def _pack_ico(images):
    """An .ico from [(width, height, header_template, image_bytes)], offsets recomputed."""
    head = struct.pack('<HHH', 0, 1, len(images))
    offset = 6 + 16 * len(images)
    directory, blobs = b'', b''
    for _, _, template, blob in images:
        directory += template[:8] + struct.pack('<II', len(blob), offset)
        blobs += blob
        offset += len(blob)
    return head + directory + blobs


def write_ico(entries, out, workdir):
    """ImageMagick's BMP+alpha entries, except the largest, which is stored as its PNG.

    ImageMagick writes every entry as an uncompressed bitmap, 256 KB for the 256 px one
    alone; Windows (Vista and later) and Qt both read a PNG-compressed entry, which is how
    256 px icon entries are normally stored.
    """
    tmp = os.path.join(workdir, 'magick.ico')
    subprocess.run(['magick', *entries, tmp], check=True)
    with open(tmp, 'rb') as f:
        images = _ico_directory(f.read())
    with open(entries[-1], 'rb') as f:
        png = f.read()
    w, h, template, _ = images[-1]
    if (w, h) != (ICO_SIZES[-1], ICO_SIZES[-1]):
        raise ValueError(f'unexpected last ICO entry {w}x{h}')
    # bit depth 32, one plane, as for the bitmap entry it replaces
    images[-1] = (w, h, template, png)
    with open(out, 'wb') as f:
        f.write(_pack_ico(images))


def write_sheet(entries, sheet_dir, workdir):
    """Contact sheet: ICO entries at 100 % (top) and as a 150 % display shows them (bottom)."""
    by_px = dict(zip(ICO_SIZES, entries))
    tiles_100, tiles_150 = [], []
    for px in ICO_SIZES[:-1]:      # 256 logical px would be 384 at 150 %: not an icon size
        tiles_100.append(by_px[px])
        physical = math.ceil(px * 1.5)
        pick = min(s for s in ICO_SIZES if s >= physical)
        scaled = os.path.join(workdir, f'at150-{px}.png')
        subprocess.run(['magick', by_px[pick], '-filter', 'Lanczos', '-resize',
                        f'{physical}x{physical}', scaled], check=True)
        tiles_150.append(scaled)
    rows = []
    for name, tiles in (('100', tiles_100), ('150', tiles_150)):
        cell = math.ceil(ICO_SIZES[-2] * (1.5 if name == '150' else 1)) + 16
        for bg in ('#FFFFFF', '#202020'):
            cells = []
            for i, tile in enumerate(tiles):
                boxed = os.path.join(workdir, f'cell-{name}-{bg[1:]}-{i}.png')
                subprocess.run(['magick', tile, '-background', bg, '-gravity', 'center',
                                '-extent', f'{cell}x{cell}', boxed], check=True)
                cells.append(boxed)
            row = os.path.join(workdir, f'row-{name}-{bg[1:]}.png')
            subprocess.run(['magick', *cells, '+append', row], check=True)
            rows.append(row)
    os.makedirs(sheet_dir, exist_ok=True)
    out = os.path.join(sheet_dir, 'logo-ico-sheet.png')
    subprocess.run(['magick', '-background', '#FFFFFF', *rows, '-gravity', 'west', '-append', out],
                   check=True)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--sheet', metavar='DIR', help='also write a contact sheet into DIR')
    parser.add_argument('--large', metavar='FILE', help='write only the large picture, to FILE')
    parser.add_argument('--light', metavar='DEGREES', type=float, default=0.0,
                        help='with --large: where the light comes from, in degrees from straight '
                             'above, positive from the left')
    args = parser.parse_args(argv)
    if args.light and not args.large:
        parser.error('--light needs --large: the files of the repository are lit from straight above')
    if args.large:
        if not soft_image(LARGE_PX, args.light).save(args.large, 'PNG'):
            sys.exit(f'make_logo.py: cannot write {args.large}')
        print('wrote', args.large)
        return
    if shutil.which('magick') is None:
        sys.exit('make_logo.py: magick not found on PATH')
    for px in (px for px in ICO_SIZES if px >= ENGRAVED_MIN_PX):
        measured, expected, _ = check_shift(px)
        print(f'shift control {px} px: measured {measured:.3f}, expected {expected:.3f}')
    with tempfile.TemporaryDirectory() as workdir:
        entries = render_entries(workdir)
        write_ico(entries, os.path.join(ASSETS, 'whispernib-logo.ico'), workdir)
        if not entry_image(PNG_PX).save(os.path.join(ASSETS, 'whispernib-logo.png'), 'PNG'):
            sys.exit('make_logo.py: cannot write whispernib-logo.png')
        print('wrote', os.path.join(ASSETS, 'whispernib-logo.ico'), 'and',
              os.path.join(ASSETS, 'whispernib-logo.png'))
        if not soft_image(LARGE_PX).save(LARGE_PNG, 'PNG'):
            sys.exit(f'make_logo.py: cannot write {LARGE_PNG}')
        print('wrote', LARGE_PNG)
        if args.sheet:
            print('wrote', write_sheet(entries, args.sheet, workdir))


if __name__ == '__main__':
    main()
