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
import os

import app_paths

log = logging.getLogger('icons')

# The smallest physical size (px) that is drawn in the Thin weight.
THIN_MIN_PX = 24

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
    """The bundled SVG of a Phosphor icon, named as in @phosphor-icons/core."""
    file_name = f'{name}.svg' if weight == 'regular' else f'{name}-{weight}.svg'
    return os.path.join(app_paths.bundle_dir(), 'assets', 'phosphor', file_name)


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
    from semantic_qt import tokens
    from semantic_qt.form import qcolor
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


def engraved_logo_pixmap(height_px, dpr, fg, highlight):
    """The logo glyph 'letterpressed' into a surface, height_px logical px tall at dpr.

    The glyph is drawn twice from the large artwork (logo.svg, Thin strokes, the user's choice
    2026-12-06): once in `highlight`, max(1, round(dpr)) device px lower, then in `fg` on top,
    so a light edge shows under every stroke as if pressed into the label. The background is
    transparent (no blue square). QtSvg has no filters, hence the two passes. A colour is a
    QColor or anything QColor() parses; pass opaque colours, or the highlight shows through.

    The view is cropped to the glyph's own bounds (QSvgRenderer.boundsOnElement('glyph'),
    which includes the stroke half-width), so the glyph fills height_px and the width follows
    its aspect; strokes scale with it in SVG units (never thickened). The pixmap is the
    highlight offset taller than height_px so the highlight under the nib's tip is kept.
    """
    from PySide6.QtCore import QByteArray, QPoint, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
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

    def tinted(color):
        image = QImage(glyph_w, glyph_h, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            renderer.render(painter, QRectF(0, 0, glyph_w, glyph_h))
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            painter.fillRect(image.rect(), QColor(color))
        finally:
            painter.end()
        return image

    out = QImage(glyph_w, glyph_h + offset, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    painter = QPainter(out)
    try:
        painter.drawImage(QPoint(0, offset), tinted(highlight))
        painter.drawImage(QPoint(0, 0), tinted(fg))
    finally:
        painter.end()
    pm = QPixmap.fromImage(out)
    pm.setDevicePixelRatio(dpr)
    return pm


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
