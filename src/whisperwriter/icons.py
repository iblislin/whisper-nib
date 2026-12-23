# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Phosphor icons (MIT, assets/phosphor/) rendered from SVG at the device pixel ratio.

The weight is chosen by PHYSICAL size, i.e. logical size x devicePixelRatio
(.claude/rules/ui-design.md, decided 2026-12-05): Thin at 24 physical px and above, Regular
below. Thin strokes are 8/256 of the icon, so at 16 px they fall to 0.5 px and render as faint
grey; Regular strokes are twice as thick. The same 16 px icon is therefore Regular at 100 %
display scaling and Thin at 150 %.
"""
import logging
import math
import os

from whisperwriter import app_paths

log = logging.getLogger('icons')

# The smallest physical size (px) that is drawn in the Thin weight.
THIN_MIN_PX = 24

# Icons drawn by this project (Apache-2.0, assets/icons/), in the same two weights and on
# Phosphor's grid; every other name is a Phosphor icon.
PROJECT_ICONS = ('santa-hat',)

_warned_no_qtsvg = False


def _warn_no_qtsvg():
    """Log once that icons are blank: a build without PySide6.QtSvg cannot draw them."""
    global _warned_no_qtsvg
    if not _warned_no_qtsvg:
        _warned_no_qtsvg = True
        log.warning('PySide6.QtSvg is not available: Phosphor icons are drawn blank')


def weight_for(logical_px, dpr):
    """'thin' or 'regular' for an icon of logical_px logical pixels at device ratio dpr."""
    return 'thin' if logical_px * dpr >= THIN_MIN_PX else 'regular'


def svg_path(name, weight):
    """The bundled SVG of an icon: a Phosphor icon (assets/phosphor/, named as in
    @phosphor-icons/core) or one of the project's own (PROJECT_ICONS, assets/icons/)."""
    file_name = f'{name}.svg' if weight == 'regular' else f'{name}-{weight}.svg'
    folder = 'icons' if name in PROJECT_ICONS else 'phosphor'
    return os.path.join(app_paths.bundle_dir(), 'assets', folder, file_name)


def _application_dpr():
    """The highest devicePixelRatio of the application's screens (1.0 without an app)."""
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance()
    return app.devicePixelRatio() if app is not None else 1.0


def pixmap(name, logical_px, color=None, dpr=None):
    """The icon drawn at round(logical_px * dpr) physical pixels, tagged with dpr.

    `color` is a QColor or anything QColor() parses ('#DB2828', 'white'); None keeps
    Phosphor's currentColor, which Qt draws black. The artwork is drawn first and then
    filled with the colour in SourceIn mode, so a translucent QColor keeps its alpha.
    """
    if dpr is None:
        dpr = _application_dpr()
    return _render(svg_path(name, weight_for(logical_px, dpr)), logical_px, color, dpr)


def menu_icon(name, menu):
    """The Phosphor icon `name` for an item of `menu`, in the menu text colour.

    Sized like the style's own menu icons (PM_SmallIconSize, 16 logical px, so 20 at most in
    practice), which is what a QMenu asks for; the weight then follows the physical size like
    every other icon (Regular at 100 % scaling).
    """
    from PySide6.QtWidgets import QStyle
    from whisperwriter.ui import tokens
    from whisperwriter.ui.widgets.colour import qcolor
    side = max(1, menu.style().pixelMetric(QStyle.PM_SmallIconSize, None, menu))
    return icon(name, side, qcolor(tokens.TEXT))


def _logo_glyph_svg():
    """assets/logo/logo.svg without its blue `background` path: the white Thin glyph alone."""
    import re
    path = os.path.join(app_paths.bundle_dir(), 'assets', 'logo', 'logo.svg')
    with open(path, encoding='utf-8') as f:
        source = f.read()
    glyph, count = re.subn(r'<path\s+id="background".*?/>', '', source, flags=re.S)
    if count != 1:
        raise ValueError(f'{path}: expected one background path, found {count}')
    return glyph.encode('utf-8')


_logo_glyph_aspect_cache = []


def _logo_glyph_aspect():
    """Width / height of the logo glyph's own bounds (stroke half-width included), cached."""
    if not _logo_glyph_aspect_cache:
        from PySide6.QtCore import QByteArray
        try:
            from PySide6.QtSvg import QSvgRenderer
        except ImportError:
            _warn_no_qtsvg()
            return 1.0
        bounds = QSvgRenderer(QByteArray(_logo_glyph_svg())).boundsOnElement('glyph')
        _logo_glyph_aspect_cache.append(bounds.width() / bounds.height())
    return _logo_glyph_aspect_cache[0]


def engraved_logo_size(height_px, dpr):
    """(glyph width, glyph height, highlight offset) of `engraved_logo_pixmap(height_px, dpr, ...)`
    in LOGICAL px, without rendering it: the pixmap is the glyph plus the highlight row(s) below
    it, so its own height is glyph height + offset. Callers lay a label out from this."""
    glyph_h = max(1, round(height_px * dpr))
    glyph_w = max(1, round(glyph_h * _logo_glyph_aspect()))
    return glyph_w / dpr, glyph_h / dpr, max(1, round(dpr)) / dpr


def letterpress_image(width, height, offset, fg, highlight, draw_glyph):
    """The letterpress engraving, shared by the REC label's Transcribing logo (`engraved_logo_pixmap`)
    and the transcript box's spinner (`engraved_glyph_image`). `draw_glyph(painter)` paints the glyph
    into a `width` x `height` canvas; it is coloured twice: first in `highlight`, `offset` device px
    lower, then in `fg` on top, so a light edge shows under every stroke as if pressed into the
    surface. The result is `height + offset` tall with a transparent background. QtSvg has no
    filters, hence the two passes. A colour is a QColor or anything QColor() parses; pass opaque
    colours, or the highlight shows through."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    def tinted(color):
        image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            draw_glyph(painter)
            # the drawing may have left its transform behind (the nib's turn): the colour must cover
            # the whole canvas, so the fill is done untransformed
            painter.resetTransform()
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(image.rect(), QColor(color))
        finally:
            painter.end()
        return image

    out = QImage(width, height + offset, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    try:
        painter.drawImage(QPoint(0, offset), tinted(highlight))
        painter.drawImage(QPoint(0, 0), tinted(fg))
    finally:
        painter.end()
    return out


def engraved_logo_pixmap(height_px, dpr, fg, highlight):
    """The logo glyph 'letterpressed' into a surface, height_px logical px tall at dpr.

    The glyph is drawn from the large artwork (logo.svg, Thin strokes, the user's choice
    2026-12-06) by `letterpress_image`: in `highlight`, max(1, round(dpr)) device px lower, then in
    `fg` on top, so a light edge shows under every stroke as if pressed into the label. The
    background is transparent (no blue square). A colour is a QColor or anything QColor() parses;
    pass opaque colours, or the highlight shows through.

    The view is cropped to the glyph's own bounds (QSvgRenderer.boundsOnElement('glyph'),
    which includes the stroke half-width), so the glyph fills height_px and the width follows
    its aspect; strokes scale with it in SVG units (never thickened). The pixmap is the
    highlight offset taller than height_px so the highlight under the nib's tip is kept.
    """
    from PySide6.QtCore import QByteArray, QRectF
    from PySide6.QtGui import QPixmap
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        _warn_no_qtsvg()
        return QPixmap()
    renderer = QSvgRenderer(QByteArray(_logo_glyph_svg()))
    bounds = renderer.boundsOnElement('glyph')
    renderer.setViewBox(bounds)
    offset = max(1, round(dpr))
    glyph_h = max(1, round(height_px * dpr))
    glyph_w = max(1, round(glyph_h * bounds.width() / bounds.height()))
    out = letterpress_image(glyph_w, glyph_h, offset, fg, highlight,
                            lambda painter: renderer.render(painter, QRectF(0, 0, glyph_w, glyph_h)))
    pm = QPixmap.fromImage(out)
    pm.setDevicePixelRatio(dpr)
    return pm


FLAT_LOGO_STROKE = 11           # on logo.svg's 256 grid; the artwork's own Thin stroke is 8
# The round label's carved logos (#255, maintainer 2026-12-23): engraved while transcribing, raised
# while recording. One line for both:
ROUND_LOGO_STROKE = 6               # finer than the artwork's 8: the line the maintainer chose by eye
ROUND_ENGRAVED_SHADOW_SHARE = 0.4   # of the line's width, from its upper edge, inside the line
ROUND_ENGRAVED_SHADOW_ALPHA = 0.75  # black over the disc's colour: #3A3A3A on LABEL_BACKGROUND
ROUND_ENGRAVED_RIM = 2.6 / 170      # the white rim below the line, a share of the disc's diameter
ROUND_RAISED_FACE = '#FFE0DC'       # the raised line's face, a pale pink on the red disc ...
ROUND_RAISED_TOP = '#FFFFFF'        # ... its upper edge catching the light ...
ROUND_RAISED_UNDER = '#E8796E'      # ... and its lower edge turned away from it
ROUND_RAISED_EDGE_SHARE = 0.36      # of the line's width, each edge, inside the line
ROUND_RAISED_SHADOW = '#3B0001'     # the dark red of the shadow the line casts on the disc
ROUND_RAISED_DROP = 5.5 / 170       # how far below the line it reaches, a share of the diameter
ROUND_RAISED_BLUR = 0.8 / 170       # its blur, a share of the diameter
ROUND_RAISED_STRENGTH = 1.9         # how dark it is right under the line, before it is cut at 1


def flat_logo_pixmap(height_px, dpr, color):
    """The logo glyph in one flat colour, for the middle of the round status label (#255): white on
    red has no engraving to show its shape, so the strokes are a little heavier than the artwork's.
    height_px is the glyph's height with its own strokes; the heavier ones reach a little further."""
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        _warn_no_qtsvg()
        return QPixmap()
    source = _logo_glyph_svg()
    own = QSvgRenderer(QByteArray(source)).boundsOnElement('glyph')
    heavy = source.replace(b'stroke-width="8"', b'stroke-width="%d"' % FLAT_LOGO_STROKE)
    renderer = QSvgRenderer(QByteArray(heavy))
    bounds = renderer.boundsOnElement('glyph')
    renderer.setViewBox(bounds)
    per_unit = height_px * dpr / own.height()
    width, height = (max(1, round(side * per_unit)) for side in (bounds.width(), bounds.height()))
    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    try:
        renderer.render(painter, QRectF(0, 0, width, height))
        painter.resetTransform()
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(image.rect(), QColor(color))
    finally:
        painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def round_engraved_tones(disc):
    """(floor, shadow) of the round label's engraved line on a disc of the colour `disc`: the
    floor is ENGRAVE_INK over it, as in the bar label, the shadow black at
    ROUND_ENGRAVED_SHADOW_ALPHA over it. Both opaque."""
    from PySide6.QtGui import QColor
    from whisperwriter.ui import tokens
    from whisperwriter.ui.widgets.colour import qcolor
    under, ink = QColor(disc), qcolor(tokens.ENGRAVE_INK)

    def over(colour, alpha):
        return QColor(*(round(f * alpha + b * (1 - alpha)) for f, b in
                        ((colour.red(), under.red()), (colour.green(), under.green()),
                         (colour.blue(), under.blue()))))

    return over(ink, ink.alphaF()), over(QColor(0, 0, 0), ROUND_ENGRAVED_SHADOW_ALPHA)


# The carved logos are masks (only their alpha counts) drawn LOGO_SUPERSAMPLE times the device size,
# combined with QPainter's composition modes and reduced at the end.

def _blank(size):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    return image


def _moved(image, mask, dx=0, dy=0, mode=None):
    """`image` with `mask` drawn on it (dx, dy) px away, in composition `mode`."""
    from PySide6.QtGui import QPainter
    painter = QPainter(image)
    if mode is not None:
        painter.setCompositionMode(mode)
    painter.drawImage(dx, dy, mask)
    painter.end()
    return image


def _tinted(mask, colour):
    """A copy of `mask` in `colour` (a translucent one thins it)."""
    from PySide6.QtGui import QColor, QPainter
    image = mask.copy()
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(image.rect(), QColor(colour))
    painter.end()
    return image


def _outside(mask, dy, colour):
    """`colour` everywhere `mask` moved down by dy does not reach: laid ATOP the line, its upper
    edge of |dy| px (dy > 0) or its lower one (dy < 0), inside the line."""
    from PySide6.QtGui import QColor, QPainter
    image = _blank(mask.size())
    image.fill(QColor(colour))
    return _moved(image, mask, 0, dy, QPainter.CompositionMode_DestinationOut)


def _round_line(height_px, dpr, reach_x, reach_y):
    """(mask, px per grid unit) of the glyph with a line of ROUND_LOGO_STROKE, supersampled, with at
    least reach_x / reach_y (supersampled px) of room on either side, so that the glyph is in the
    middle; None without QtSvg. height_px is the glyph's height with its own strokes, as for
    flat_logo_pixmap."""
    from PySide6.QtCore import QByteArray, QRectF, QSize
    from PySide6.QtGui import QPainter
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        _warn_no_qtsvg()
        return None
    source = _logo_glyph_svg()
    own = QSvgRenderer(QByteArray(source)).boundsOnElement('glyph')
    renderer = QSvgRenderer(QByteArray(source.replace(
        b'stroke-width="8"', b'stroke-width="%g"' % ROUND_LOGO_STROKE)))
    bounds = renderer.boundsOnElement('glyph')
    renderer.setViewBox(bounds)
    over = LOGO_SUPERSAMPLE
    per_unit = height_px * dpr * over / own.height()
    width, height = bounds.width() * per_unit, bounds.height() * per_unit
    mask = _blank(QSize(*((math.ceil(side / over) + 2 * math.ceil(reach / over)) * over
                          for side, reach in ((width, reach_x), (height, reach_y)))))
    painter = QPainter(mask)
    renderer.render(painter, QRectF((mask.width() - width) / 2, (mask.height() - height) / 2,
                                    width, height))
    painter.end()
    return mask, per_unit


def _reduced(image, dpr):
    """A supersampled image as a pixmap at its device size."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    pixmap = QPixmap.fromImage(image.scaled(
        image.width() // LOGO_SUPERSAMPLE, image.height() // LOGO_SUPERSAMPLE,
        Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def round_engraved_logo_pixmap(height_px, dpr, disc, rim_px):
    """The logo glyph engraved into the round label's disc (#255), lit from straight above: a
    floor line of ROUND_LOGO_STROKE, its upper ROUND_ENGRAVED_SHADOW_SHARE in shadow (inside the
    line, which gets no wider) and a white rim `rim_px` (logical) below it. The pixmap has room for
    the rim above and below alike, so centring it centres the glyph."""
    from PySide6.QtGui import QPainter, QPixmap
    rim = round(rim_px * dpr * LOGO_SUPERSAMPLE)
    made = _round_line(height_px, dpr, 0, rim)
    if made is None:
        return QPixmap()
    line, unit = made
    floor, shadow = round_engraved_tones(disc)
    depth = max(1, round(ROUND_LOGO_STROKE * unit * ROUND_ENGRAVED_SHADOW_SHARE))
    atop = QPainter.CompositionMode_SourceAtop      # keeps the line's own alpha: it gets no wider
    carved = _moved(_tinted(line, floor), _outside(line, depth, shadow), mode=atop)
    swept = _blank(line.size())
    for dy in range(1, rim + 1):
        _moved(swept, line, 0, dy)
    return _reduced(_moved(_tinted(swept, LOGO_HIGHLIGHT), carved), dpr)


def round_raised_logo_pixmaps(height_px, dpr, disc_px):
    """(shadow, line) of the logo glyph standing out of the round label's disc (#255), lit from
    straight above; `disc_px` is the disc's diameter (logical). The line is pale pink with a white
    upper and a darker lower edge, each inside it. The shadow falls below it, fading out, and is a
    picture of its own, so that the caller can keep it inside the disc. Both are the same size, the
    glyph in the middle."""
    from PySide6.QtGui import QColor, QPainter, QPixmap
    over = LOGO_SUPERSAMPLE
    drop = max(1, round(ROUND_RAISED_DROP * disc_px * dpr * over))
    blur = int(ROUND_RAISED_BLUR * disc_px * dpr * over)
    made = _round_line(height_px, dpr, blur, drop + blur)
    if made is None:
        return QPixmap(), QPixmap()
    line, unit = made
    plus, atop = QPainter.CompositionMode_Plus, QPainter.CompositionMode_SourceAtop

    def average(mask, shifts):
        """The weighted sum of `mask` moved by each (dx, dy, weight)."""
        total = _blank(mask.size())
        for dx, dy, weight in shifts:
            _moved(total, _tinted(mask, QColor(0, 0, 0, round(255 * weight))), dx, dy, plus)
        return total

    # thickest just below the line: the nearer copy weighs more; then a box blur, one way each
    weights = [1 - i / drop for i in range(drop)]
    cast = average(line, [(0, i + 1, w / sum(weights)) for i, w in enumerate(weights)])
    if blur:
        box = range(-blur, blur + 1)
        cast = average(cast, [(j, 0, 1 / len(box)) for j in box])
        cast = average(cast, [(0, j, 1 / len(box)) for j in box])
    strength = ROUND_RAISED_STRENGTH - 1
    _moved(cast, _tinted(cast, QColor(0, 0, 0, round(255 * strength))), mode=plus)

    edge = max(1, round(ROUND_LOGO_STROKE * unit * ROUND_RAISED_EDGE_SHARE))
    carved = _tinted(line, ROUND_RAISED_FACE)
    _moved(carved, _outside(line, -edge, ROUND_RAISED_UNDER), mode=atop)
    _moved(carved, _outside(line, edge, ROUND_RAISED_TOP), mode=atop)
    return _reduced(_tinted(cast, ROUND_RAISED_SHADOW), dpr), _reduced(carved, dpr)


# -- the C2-high logo (rc.6 item 4) --------------------------------------------------------------
# The same engraving as the .ico's entries from 24 px up (assets/logo/make_logo.py, which is a
# build script and not shipped, so the few constants are repeated here and
# tests/test_logo_banner.py compares this renderer with make_logo.entry_image pixel by pixel).
# With M the glyph's alpha mask and S the same mask shifted down by half the stroke: a white
# rim (S), the groove floor (M), and the shadowed upper wall (M and not S) on a pale blue
# rounded square, composited at 4x and downscaled with a smooth transform.
LOGO_FLOOR = '#5C9AD1'     # colours "2c" (0.2.1): see assets/logo/make_logo.py
LOGO_SHADOW = '#10304F'
LOGO_HIGHLIGHT = '#FFFFFF'
LOGO_THIN_STROKE = 8.0          # on logo.svg's 256 grid
LOGO_ENLARGE = 1.10            # the glyph is scaled by this about the square's centre ...
LOGO_CENTRE_Y = 135.0           # ... taking its vertical centre (x centre is 128) to the middle
LOGO_SUPERSAMPLE = 4
# The nib's spin (#75) is a 3D turn about the vertical axis, seen in perspective: the eye is this
# far from the nib's plane, in logo.svg grid units (the logo is 256 wide), so the look is the same
# at every logo size and screen ratio. 1024 is Qt's own default distance for QTransform.rotate on
# a 256 px picture (4 logo widths): the near edge of the ~77 unit wide nib looks at most 4 %
# larger, a mild depth cue, and its width never grows beyond the resting nib's (0.1 % at most).
LOGO_SPIN_PERSPECTIVE = 1024.0


def _logo_source():
    path = os.path.join(app_paths.bundle_dir(), 'assets', 'logo', 'logo.svg')
    with open(path, encoding='utf-8') as f:
        return f.read()


def _logo_enlarged(text):
    """logo.svg with its glyph enlarged by LOGO_ENLARGE about the square's centre; the stroke
    is divided by it so the stroke that shows stays LOGO_THIN_STROKE."""
    group = '<g id="glyph" fill="none" stroke="#4A8CC8" stroke-width="8"'
    if text.count(group) != 1:
        raise ValueError('logo.svg: glyph group not in the expected form')
    return text.replace(
        group, f'<g id="glyph" transform="translate(128 128) scale({LOGO_ENLARGE}) '
               f'translate(-128 -{LOGO_CENTRE_Y:g})" fill="none" stroke="#4A8CC8" '
               f'stroke-width="{LOGO_THIN_STROKE / LOGO_ENLARGE:.4f}"')


def _group_end(text, start):
    """The index just past the `</g>` that closes the `<g` opening at `start`. Groups nest (the
    glyph holds the `nib` group), so the first `</g>` after `start` is not necessarily its own."""
    import re
    depth = 0
    for match in re.finditer(r'<g[\s>]|</g>', text[start:]):
        depth += -1 if match.group().startswith('</') else 1
        if depth == 0:
            return start + match.end()
    raise ValueError('logo.svg: unbalanced <g> groups')


def _logo_layers(text):
    """(background-only svg, glyph-only svg) as bytes."""
    import re
    start = text.index('<g id="glyph"')
    end = _group_end(text, start)
    background = (text[:start] + text[end:]).encode('utf-8')
    glyph, count = re.subn(r'<path\s+id="background".*?/>', '', text, flags=re.S)
    if count != 1:
        raise ValueError(f'logo.svg: expected one background path, found {count}')
    return background, glyph.encode('utf-8')


LOGO_NIB_ID = 'nib'     # the group of logo.svg that the status page logo spins (#75)
_logo_split_cache = []


def _split_nib(glyph):
    """(microphone svg, nib svg) from a glyph-only logo svg (bytes): the glyph without its nib
    group, and the glyph with ONLY its nib group."""
    text = glyph.decode('utf-8')
    glyph_start = text.index('<g id="glyph"')
    open_end = text.index('>', glyph_start) + 1
    nib_start = text.index(f'<g id="{LOGO_NIB_ID}">', glyph_start)
    nib_end = _group_end(text, nib_start)
    glyph_end = _group_end(text, glyph_start)
    mic = (text[:nib_start] + text[nib_end:]).encode('utf-8')
    nib = (text[:open_end] + text[nib_start:nib_end] + '</g>' + text[glyph_end:]).encode('utf-8')
    return mic, nib


def _logo_split():
    """(microphone svg, nib svg, (cx, cy)): the glyph without its nib group, the glyph with
    ONLY its nib group, and the centre of the nib group's bounding box, in logo.svg's 256 grid
    with the glyph's enlargement applied. The centre is measured by QtSvg on the nib alone
    (boundsOnElement), not typed in, so it follows the artwork."""
    if not _logo_split_cache:
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer
        _, glyph = _logo_layers(_logo_enlarged(_logo_source()))
        mic, nib = _split_nib(glyph)
        # boundsOnElement is in the element's own coordinates: the glyph group's enlargement
        # (its transform) is not applied to it, so apply that here
        bounds = QSvgRenderer(QByteArray(nib)).boundsOnElement(LOGO_NIB_ID)
        centre = (128.0 + LOGO_ENLARGE * (bounds.center().x() - 128.0),
                  128.0 + LOGO_ENLARGE * (bounds.center().y() - LOGO_CENTRE_Y))
        _logo_split_cache.append((mic, nib, centre))
    return _logo_split_cache[0]


def _paint_nib_turn(painter, nib_renderer, cx, cy, scale, nib_angle, shift, extent):
    """Paint the nib `nib_renderer` turned `nib_angle` degrees about the vertical axis through
    (cx, cy) (logo grid units; `scale` pixels per unit), in perspective, with the logo's grid
    drawn into the `extent` px square at `shift` (dx, dy). The ONE place the turn is drawn: the
    status page's logo (`_logo_image`) and the transcript box's spinner (`engraved_glyph_image`)
    both call it, so they turn alike. QTransform applies the last call first, so this reads (to a
    point) translate(-c), rotate, translate(c), then the screen-space shift."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QTransform
    turn = QTransform()
    turn.translate(*shift)
    turn.translate(cx * scale, cy * scale)
    turn.rotate(nib_angle, Qt.YAxis, LOGO_SPIN_PERSPECTIVE * scale)
    turn.translate(-cx * scale, -cy * scale)
    painter.setRenderHint(painter.RenderHint.Antialiasing, True)
    painter.setTransform(turn)
    nib_renderer.render(painter, QRectF(0, 0, extent, extent))


def logo_nib_centre():
    """The nib's rotation centre (x, y) on logo.svg's 256 grid, enlargement applied."""
    return _logo_split()[2]


LOGO_LIGHT_STEP = 3     # degrees between two kept pictures of the logo lit from a side (#273)
_logo_images = {}       # (physical px, light) -> the resting logo
_logo_layer_cache = []

# The soft engraving of a logo lit from a given side (#273), as make_logo.soft_image draws the large
# picture: the mean of the engraving over shifts from 0.5 to 1.5 of its depth. Five steps look like 48
# at these sizes (tests/test_logo_light.py), and a fifth of 255 is a whole number, so the layers add up
# to full strength in 8 bits. While the nib turns each picture is on the screen for one frame and is
# drawn in that frame: three steps (a third of 255 is whole too), at most 5 of 255 away from five.
LOGO_SOFT_START = 0.5
LOGO_SOFT_LENGTH = 1.0
LOGO_SOFT_STEPS = 5
LOGO_SOFT_STEPS_TURNING = 3


def _logo_image(physical, nib_angle=0.0, light=None):
    """The engraved logo as a physical x physical QImage, the nib turned `nib_angle` degrees
    about the vertical (screen up-down) axis through the centre of its bounding box, in
    perspective, while everything else stays. The microphone stands upright in the user's
    picture: its Z axis is that vertical line, so the nib narrows to edge-on at 90 and 270
    degrees and shows its back, mirrored, from 90 to 270.

    The resting logo (angle 0) is cached: it is drawn on every paint. A turned one is
    rendered each time from the SVG (the nib painted under a QTransform with a Y-axis
    rotation), never kept. The light stays above the screen: the highlight shift is applied
    after the turn.

    `light` (#273): None is the logo as it is, lit from straight above. A number draws the soft
    engraving lit from that many degrees from straight above, positive from the left; each resting
    picture is kept (at most 41 angles, ui/logo_light.py).
    """
    resting = nib_angle % 360.0 == 0.0
    image = _logo_images.get((physical, light)) if resting else None
    if image is not None:
        return image
    import math
    from PySide6.QtCore import QByteArray, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    hi = physical * LOGO_SUPERSAMPLE

    def blank():
        out = QImage(hi, hi, QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        return out

    def render(svg, dy=0.0, dx=0.0):
        out = blank()
        painter = QPainter(out)
        painter.setRenderHint(QPainter.Antialiasing, True)
        svg.render(painter, QRectF(dx, dy, hi, hi))
        painter.end()
        return out

    def tint(mask, colour):
        out = QImage(mask.size(), QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.drawImage(0, 0, mask)
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(out.rect(), QColor(colour))
        painter.end()
        return out

    if not _logo_layer_cache:       # once: a paintEvent gets here, and it must not read a file
        _logo_layer_cache.append(_logo_layers(_logo_enlarged(_logo_source())))
    background, glyph = (QSvgRenderer(QByteArray(svg)) for svg in _logo_layer_cache[0])
    if resting:
        def glyph_mask(dy=0.0, dx=0.0):
            return render(glyph, dy, dx)
    else:
        mic_svg, nib_svg, (cx, cy) = _logo_split()
        mic, nib_renderer = QSvgRenderer(QByteArray(mic_svg)), QSvgRenderer(QByteArray(nib_svg))
        scale = hi / 256.0

        def glyph_mask(dy=0.0, dx=0.0):
            out = render(mic, dy, dx)       # the nib is painted last, as in the one-piece SVG
            # A turn about the VERTICAL axis through the nib's centre, in perspective, then the
            # screen-space shift that the engraving needs (see _paint_nib_turn).
            painter = QPainter(out)
            _paint_nib_turn(painter, nib_renderer, cx, cy, scale, nib_angle, (dx, dy), hi)
            painter.end()
            return out

    def mean_shifted():
        """The mean of the shifted masks, away from the light."""
        out = blank()
        painter = QPainter(out)
        painter.setCompositionMode(QPainter.CompositionMode_Plus)
        right, down = math.sin(math.radians(light)), math.cos(math.radians(light))
        steps = LOGO_SOFT_STEPS if resting else LOGO_SOFT_STEPS_TURNING
        share = QColor(0, 0, 0, 255 // steps)       # not setOpacity: it rounds to 1/256
        for i in range(steps):
            way = depth * (LOGO_SOFT_START + LOGO_SOFT_LENGTH * (i + 0.5) / steps)
            layer = glyph_mask(way * down, way * right)
            fade = QPainter(layer)      # in place, a copy costs more; only the alpha counts below
            fade.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            fade.fillRect(layer.rect(), share)
            fade.end()
            painter.drawImage(0, 0, layer)
        painter.end()
        return out

    depth = max(1.0, LOGO_THIN_STROKE * hi / 256.0 / 2.0)    # half the stroke, at least 1 px
    mask, shifted = glyph_mask(), glyph_mask(depth) if light is None else mean_shifted()
    wall = tint(mask, LOGO_SHADOW)
    painter = QPainter(wall)
    painter.setCompositionMode(QPainter.CompositionMode_DestinationOut)
    painter.drawImage(0, 0, shifted)        # what is left of M is M and not S
    painter.end()
    out = render(background)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.drawImage(0, 0, tint(shifted, LOGO_HIGHLIGHT))
    painter.drawImage(0, 0, tint(mask, LOGO_FLOOR))
    painter.drawImage(0, 0, wall)
    painter.end()
    image = out.scaled(physical, physical, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    if resting:
        _logo_images[physical, light] = image
    return image


def _logo_image_between(physical, light):
    """The resting logo lit from `light` degrees. Between two steps of LOGO_LIGHT_STEP it is the
    linear blend of the two kept pictures beside it (at most 5 of 255 away from the picture drawn at
    that angle, tests/test_logo_light.py), so a light on its way needs no pictures of its own."""
    import math
    from PySide6.QtGui import QPainter
    below = math.floor(light / LOGO_LIGHT_STEP) * LOGO_LIGHT_STEP
    part = (light - below) / LOGO_LIGHT_STEP
    first = _logo_image(physical, 0.0, below)
    if part == 0.0:
        return first
    second = _logo_image(physical, 0.0, below + LOGO_LIGHT_STEP)
    out = first.copy()
    painter = QPainter(out)
    # Source with an opacity is new * part + old * (1 - part), alpha included. Not Plus: Qt limits its
    # sum to 255 BEFORE it applies the opacity, and the opaque middle would come out see-through.
    painter.setCompositionMode(QPainter.CompositionMode_Source)
    painter.setOpacity(part)
    painter.drawImage(0, 0, second)
    painter.end()
    return out


def logo_lights_missing(logical_px, dpr, lights):
    """Those of `lights` (steps of LOGO_LIGHT_STEP) whose resting picture is not kept yet at this size,
    in the order given; none before the first lit logo of this size was painted, so that drawing one
    ahead (`keep_logo_light`) never is what reads the artwork."""
    physical = max(1, round(logical_px * dpr))
    kept = {light for size, light in _logo_images if size == physical and light is not None}
    return [light for light in lights if light not in kept] if kept else []


def keep_logo_light(logical_px, dpr, light):
    """Draw the resting logo lit from `light` degrees now, so that a later paint finds it kept."""
    _logo_image(max(1, round(logical_px * dpr)), 0.0, light)


def logo_pixmap(logical_px, dpr=None, nib_angle=0.0, light=None):
    """The app logo, C2-high engraved, logical_px logical px square at device ratio dpr.

    Rendered from the SVG at round(logical_px * dpr) physical pixels for that ratio, never
    scaled from another one. Meant for 24 physical px and up, where the .ico is engraved too.
    `nib_angle` turns the pen nib that many degrees about the vertical axis through its own
    centre (the status page easter egg); 0 is the logo at rest. `light`: see `_logo_image`; between
    two steps the resting logo is a blend (`_logo_image_between`), a turned one is drawn at that angle.
    """
    from PySide6.QtGui import QPixmap
    if dpr is None:
        dpr = _application_dpr()
    try:
        from PySide6.QtSvg import QSvgRenderer  # noqa: F401
    except ImportError:
        _warn_no_qtsvg()
        return QPixmap()
    physical = max(1, round(logical_px * dpr))
    if light is None or nib_angle % 360.0 != 0.0:
        image = _logo_image(physical, nib_angle, light)
    else:
        image = _logo_image_between(physical, light)
    pm = QPixmap.fromImage(image)
    pm.setDevicePixelRatio(dpr)
    return pm


_glyph_parts_cache = []


def _glyph_parts():
    """(microphone renderer, nib renderer, (cx, cy), bounds) of logo.svg's glyph at its own size
    (not enlarged, Thin strokes), on the 256 grid: `bounds` is the whole glyph's, stroke
    half-width included, `(cx, cy)` the nib group's bounding-box centre. Measured by QtSvg like
    `_logo_split`'s centre, never typed in."""
    if not _glyph_parts_cache:
        from PySide6.QtCore import QByteArray
        from PySide6.QtSvg import QSvgRenderer
        _, glyph = _logo_layers(_logo_source())
        mic, nib = _split_nib(glyph)
        nib_renderer = QSvgRenderer(QByteArray(nib))
        nib_bounds = nib_renderer.boundsOnElement(LOGO_NIB_ID)
        bounds = QSvgRenderer(QByteArray(glyph)).boundsOnElement('glyph')
        _glyph_parts_cache.append((QSvgRenderer(QByteArray(mic)), nib_renderer,
                                   (nib_bounds.center().x(), nib_bounds.center().y()), bounds))
    return _glyph_parts_cache[0]


def engraved_glyph_image(physical, offset, nib_angle, fg, highlight):
    """The logo's glyph alone (no blue square) letterpressed into a surface, as a physical x physical
    QImage of device pixels, exactly as the REC label's Transcribing logo is (`letterpress_image`):
    the glyph, Thin strokes, fills the height less `offset` and is centred, and the white highlight
    sits `offset` device px below the ink. The pen nib is turned `nib_angle` degrees about the
    vertical axis by `_paint_nib_turn`, the same function the status page's logo uses; the
    microphone stays. Rendered at the pixels asked for, nothing resampled. The artwork is the Thin
    one (this is for 24 physical px and up, where the logo is engraved; below that the logo has its
    own heavier flat artwork, which a line-high spinner never reaches)."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPainter
    mic_renderer, nib_renderer, (cx, cy), bounds = _glyph_parts()
    glyph_h = max(1, physical - offset)
    scale = glyph_h / bounds.height()
    left, top = physical / 2 - bounds.center().x() * scale, -bounds.top() * scale
    extent = 256 * scale

    def draw_glyph(painter):
        painter.setRenderHint(QPainter.Antialiasing, True)
        mic_renderer.render(painter, QRectF(left, top, extent, extent))
        _paint_nib_turn(painter, nib_renderer, cx, cy, scale, nib_angle, (left, top), extent)

    return letterpress_image(physical, glyph_h, offset, fg, highlight, draw_glyph)


def _render(path, logical_px, color, dpr):
    """An SVG drawn at round(logical_px * dpr) physical pixels, optionally recoloured."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QPainter, QPixmap
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        _warn_no_qtsvg()
        return QPixmap()
    renderer = QSvgRenderer(path)
    fill = None if color is None else QColor(color)
    physical = max(1, round(logical_px * dpr))
    pm = QPixmap(physical, physical)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    try:
        renderer.render(painter)
        if fill is not None:
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(pm.rect(), fill)
    finally:
        painter.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name, logical_px, color=None, dpr=None):
    """A QIcon of the Phosphor icon `name` for logical_px logical pixels."""
    from PySide6.QtGui import QIcon
    ic = QIcon()
    pm = pixmap(name, logical_px, color, dpr)
    if not pm.isNull():
        ic.addPixmap(pm)
    return ic
