# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The application-wide look: Semantic UI 2.5.0 (tokens in `ui/tokens.py`, one stylesheet in
`ui/stylesheet.py`), plus WhisperWriter's own choices on top of it (one base font size, the
field label size, the tray menu font, the bundled tick image).

Every colour, radius, padding and font weight comes from semantic-ui-css 2.5.0 (MIT) via
`ui.tokens`; docs/ui-theme.md says which rule each value comes from. This module
re-exports those tokens, so `theme.PRIMARY` and friends keep working for every window.

apply_theme(app) is called once, right after the QApplication is created (main.py). It also
hands the app's em size and font family to fomantic-qt (`configure_fomantic`, #16).
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontInfo, QFontMetrics, QPalette
from PySide6.QtWidgets import QApplication

from whisperwriter import app_paths
from whisperwriter.ui import stylesheet as _sheet
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.theme_helpers import (  # noqa: F401  (re-exported)
    install_theme_helpers, remove_theme_helpers, theme_helpers,
)
from whisperwriter.ui.widgets.widget_lists import set_style, set_style_sheet  # GC-safe (#119)
from whisperwriter.ui.stylesheet import (  # noqa: F401  (re-exported)
    ERROR, GROUP_FOCUS, GROUP_POSITION, ICON_VARIANT, PRIMARY_VARIANT, ROLE, SECONDARY_VARIANT,
    VARIANT,
)
from whisperwriter.ui.tokens import *  # noqa: F401,F403  (re-exported Semantic UI tokens)
from whisperwriter.ui.tokens import INPUT_PADDING_EM, px

# One font size for the whole application. 13 pt is what the correction popup has used
# since 2026-10-23 (the size the user asked for there); the settings window and the other
# windows now share it. Qt 6 reports logical DPI 96 where Qt 5 reported ~107 on the user's
# X display, so the same point size renders ~10 % smaller than it did under Qt 5; this is
# a point size, so Windows display scaling (Qt 6 high-DPI, automatic) still applies on top.
BASE_FONT_PT = 13
# Form field labels: a little larger than the base font, bold (user, 2026-12-05). Semantic's
# own field label is 0.92857143em; this is a deliberate WhisperWriter deviation.
LABEL_FONT_PT = BASE_FONT_PT + 1
# The tray menu's font is the base font (13 pt): Windows would otherwise draw menus in its
# own 9 pt menu font, which the user found too small (2026-12-05).
MENU_FONT_PT = BASE_FONT_PT

# The application font's family stack (#50, maintainer 2026-12-10): Latin text and digits are
# "FQT Latin", the face Fomantic and the account pages use (Lato, as fomantic-qt 0.3.1 bundles it:
# converted from WOFF2 to TrueType, which Qt on Windows can load, and renamed as the OFL asks of a
# modified version; registered by `fomantic_qt.load_fonts`, never a second copy of it here), and
# Chinese falls back through
# these, in this order: Noto Sans CJK TC (Linux), Noto Sans TC, Microsoft JhengHei (Windows),
# PingFang TC (macOS). The same order as the font stack of the account pages (#39,
# server/accounts/static/app/app.css). The ONE place the names are written; a widget takes the
# application font (or `ui.widgets.fonts.base_font()`), never a family name of its own.
CJK_FALLBACK_FAMILIES = ('Noto Sans CJK TC', 'Noto Sans TC', 'Microsoft JhengHei', 'PingFang TC')


# A font that fails to load must never keep the program from starting (0.3.0-rc.5: the program
# msiexec started again after an in-app update died on "Qt could not load font ...woff2" at its
# first line of UI). The font is tried ONCE (a retry was measured to change nothing: the cause
# was the format, which Qt on Windows cannot decode, not a file that was still being written);
# if it does not load, the platform's own UI font takes its place for this run, the cause goes to
# the log with what the files look like, and error_log (#69) gets one entry, stage 'font'.
_NOT_ASKED = object()
_latin = _NOT_ASKED         # the answer of the first `latin_family` call: the family, or None


def reset_font_state():
    """Forget the remembered answer of `latin_family` (tests; the program never needs it)."""
    global _latin
    _latin = _NOT_ASKED


def _describe_fonts():
    """What this process looks like (`font_diag.collect`: Qt platform, environment, session,
    whether Qt takes the bundled font files from path and from memory), said in the log when a
    load failed."""
    from whisperwriter import font_diag
    return font_diag.collect()


def latin_family(load=None, log=print, report=None, diagnose=None):
    """fomantic-qt's Latin family name ("FQT Latin"), or None when it cannot be loaded.
    The answer is remembered: the failure is logged and reported to error_log once, however
    often `apply_theme` runs. `load`, `log`, `report` and `diagnose` are the seams the tests
    use; the program passes none."""
    global _latin
    if _latin is not _NOT_ASKED:
        return _latin
    if load is None:
        from fomantic_qt import load_fonts
        from whisperwriter import simulate
        simulated = simulate.take('font')       # `--simulate-error font`: the load fails

        def load():
            if simulated:
                raise simulate.exception_for('font')
            return load_fonts()
        diagnose = diagnose or _describe_fonts
    try:
        _latin = load()
    except Exception as e:      # fomantic-qt raises RuntimeError; anything else is as fatal
        error = e
    else:
        try:        # the line CI looks for in a normal start's and a relaunch's log
            log(f'fonts: loaded {_latin!r}')
        except Exception:
            pass
        return _latin
    _latin = None
    try:
        log(f'fonts: the bundled Latin font did not load ({error}); this run uses the '
            'platform UI font')
        if diagnose is not None:
            for line in diagnose():
                log(f'fonts: {line}')
        if report is None:
            from whisperwriter import error_log
            report = error_log.report
        report(error, stage='font')
    except Exception as e:      # the diagnosis must not turn one failure into a crash
        try:
            log(f'fonts: could not report the failure: {e!r}')
        except Exception:
            pass
    return _latin


def app_font_families(**seams):
    """The application font's families, first to last: fomantic-qt's Latin font, then the CJK
    fallbacks. Registers the Latin font with Qt on the first call (needs a QGuiApplication). When
    it cannot be loaded the platform's UI font comes first instead (`latin_family`); `seams` go
    to it."""
    latin = latin_family(**seams)
    if latin is None:
        from PySide6.QtGui import QFontDatabase
        latin = QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()
    return [latin, *CJK_FALLBACK_FAMILIES]

# rc.5 item 26, the correction list's continuous sessions (docs/ui-theme.md): the line on the
# left of a session's rows is Semantic's coloured edge (`.ui.blue.segment` 2px solid #2185D0, at
# the 14 px rem: scale it with `scaled()`), here in PRIMARY; the small header above the session
# is `.ui.sub.header` (0.85714286em, bold) in the muted help colour, not upper-cased.
SESSION_LINE_PX = 2
SESSION_HEADER_FONT_EM = 0.85714286
SESSION_HEADER_TEXT = HINT_TEXT
SESSION_HEADER_GAP_EM = 0.5      # between the line's edge and the header text (ours)

# #16, the activity heatmap on the 「狀態」 page (docs/ui-theme.md). Fomantic has no calendar
# heatmap, so these are WhisperWriter's own, derived from Fomantic tokens where possible:
# levels 1-4 are PRIMARY mixed with white (HEATMAP_LEVEL_SHARES of PRIMARY), "nothing" is a
# neutral grey close to rgba(0,0,0,.075) on white (the approved mock's #EBEDF0).
HEATMAP_EMPTY = '#EBEDF0'
HEATMAP_LEVEL_SHARES = (0.25, 0.5, 0.75, 1.0)
HEATMAP_STEP_MIN_EM = 0.5        # a week column (cell + gap) is as wide as the page allows,
HEATMAP_STEP_MAX_EM = 0.9        # between these (about 15 px at 13 pt: the mock's 12 + 3)
HEATMAP_CELL_SHARE = 0.8         # of a step is the cell; the rest is the gap (the mock's 12 : 3)
HEATMAP_RADIUS_EM = 0.12         # a cell's corner (the mock's 2 px at 15 px)
HEATMAP_RING_SHARE = 0.1         # the hovered cell's PRIMARY ring, of a step
HEATMAP_LABEL_FONT_EM = SESSION_HEADER_FONT_EM       # the month and weekday names, `.ui.sub.header`
HEATMAP_LABEL_GAP_EM = 0.5       # between the names and the grid

# #27, the output token rate chart on the 「狀態」 page (docs/ui-theme.md): a line chart with
# area fill in PRIMARY, grid lines in the table's row border, axis names like the heatmap's.
CHART_HEIGHT_EM = 12             # the painted plot area, with its axis names
CHART_AREA_ALPHA = 0.2           # of PRIMARY under the line
CHART_LINE_EM = 0.06             # the line's width: a hairline, about 1 logical px at 13 pt, as thin as
#                                  the app's other strokes (#193; `px()` never gives less than 1)
CHART_POINT_EM = 0.3             # the hovered point's radius (a lone point's too)
CHART_GRID = TABLE_ROW_BORDER    # the horizontal grid lines
CHART_AXIS = BORDER_SEGMENT      # the two axis lines
CHART_LABEL_FONT_EM = SESSION_HEADER_FONT_EM         # tick names, `.ui.sub.header`
CHART_LABEL_GAP_EM = 0.5         # between the tick names and the plot
# #95: the median line and the legend that names it (#193 took the rolling-median curve away)
CHART_MEDIAN = GREY              # the dashed horizontal median line (`.grey` of Fomantic, #767676)
CHART_MEDIAN_LINE_EM = 0.12      # its width: about 2 px at 13 pt, so the dashes read next to the hairline data
CHART_MEDIAN_DASH = (4, 3)       # dash and gap, in line widths (Qt's custom dash pattern unit)
CHART_LEGEND_SWATCH_EM = 1.6     # the line sample before a legend entry
CHART_LEGEND_GAP_EM = 1.0        # between two legend entries

CHECKMARK_IMAGE = 'theme-checkmark.png'     # drawn by tools/make_theme_icons.py


def _px(em, base_px):
    return px(em, base_px)


def asset_url(name):
    """An absolute, forward-slash path for a stylesheet url() (works on Windows too)."""
    return os.path.join(app_paths.bundle_dir(), 'assets', name).replace('\\', '/')


def mark(button, variant):
    """Give a button one of Semantic's variants and make an already-polished one restyle."""
    if hasattr(button, 'set_variant'):          # a fomantic-qt button (ui/widgets/buttons.py)
        button.set_variant(variant or 'default')
        return button
    button.setProperty(VARIANT, variant)
    button.style().unpolish(button)
    button.style().polish(button)
    return button
    return combo


def row_min_height(font=None):
    """ROW_MIN_HEIGHT: the height of a single-line Semantic input at the given font (default:
    the application font, i.e. BASE_FONT_PT): its line height + INPUT_PADDING_EM top and
    bottom + the 1 px borders. Every label + value row in a form is at least this tall in its
    control area, so a toggle or button-group row is never thinner than an input row."""
    font = font or QApplication.font()
    base_px = QFontInfo(font).pixelSize()
    return QFontMetrics(font).lineSpacing() + 2 * px(INPUT_PADDING_EM[0], base_px) + 2


def build_stylesheet(base_px):
    """The stylesheet for a base font of base_px logical pixels."""
    menu_font_px = max(base_px, round(base_px * MENU_FONT_PT / BASE_FONT_PT))
    label_font_px = max(base_px, round(base_px * LABEL_FONT_PT / BASE_FONT_PT))
    return _sheet.build_stylesheet(
        base_px, checkmark_url=asset_url(CHECKMARK_IMAGE),
        menu_font_px=menu_font_px, label_font_px=label_font_px)


def configure_fomantic(app, font=None):
    """Give fomantic-qt the application's em size and font families (#16, Task A2).

    fomantic-qt resolves every em/rem length against one process-wide root (14 px by default)
    and draws its text in its bundled "FQT Latin" by default; the app's text is 13 pt (17 px at
    96 dpi), so the root is the app font's pixel size and the families are the app font's, the CJK
    fallbacks of `app_font_families` included (since fomantic-qt 0.4.0 it takes the whole list; with
    the first one alone Chinese text got whatever face the system picked). The call has to
    come before the first fomantic_qt widget exists (the configuration is frozen by it);
    apply_theme calls it first, with the font it is about to set (`font`; the app's own when
    None), before the style, the palette or the font change: each of those makes every live
    widget lay itself out again, and a fomantic-qt table that does so freezes the configuration
    (#205: a test that themed the app after another had left a settings window alive). The
    progress text is regular weight, not Fomantic's bold (`PROGRESS_FONT_WEIGHT`, maintainer
    2026-12-20), through fomantic-qt's theme variables. A form field's label is a little larger
    than the base font (`LABEL_FONT_PT`, #16 F4; Fomantic's own is a little smaller), through
    `form.labelFontSize`.

    Every fomantic-qt animation takes the program's own curve, `tokens.EASE_IN_OUT` (maintainer
    2026-12-24), not Fomantic's `ease`; the durations stay Fomantic's, and what turns or flows
    without an end stays linear (fomantic-qt >= 0.20.0 keeps those apart). One keeps `ease`: the
    width of a progress bar. It follows real progress, each new value starts its curve again, and
    a curve that starts slowly falls behind (a new value every 25 ms: 214 ms late instead of 67).
    """
    import fomantic_qt
    font = app.font() if font is None else font
    base_px = QFontInfo(font).pixelSize()
    fomantic_qt.configure(
        em_px=base_px, families=font.families(),
        easing='ease-in-out', animations={'progress.width': 'ease'},
        variables={'progress.labelFontWeight': PROGRESS_FONT_WEIGHT,
                   'progress.progressFontWeight': PROGRESS_FONT_WEIGHT,
                   # a length of the 14 px design (fomantic-qt scales it with the root em)
                   'form.labelFontSize': f'{LABEL_FONT_PT / BASE_FONT_PT * 14:.4f}px'})


def apply_theme(app):
    """Set the base font size, the light colour scheme and the stylesheet on app.

    Fusion is used on every platform: the native Windows 11 and macOS styles draw some
    controls themselves and ignore parts of a stylesheet (tabs, combo boxes), so the same
    stylesheet would look different per platform. Semantic UI is a light theme, so the
    colour scheme is pinned to light; otherwise a dark Windows setting would give the
    palette's light text on the stylesheet's white inputs.

    fomantic-qt is configured FIRST: a fomantic widget that already exists (a window kept from
    before) lays itself out in answer to the style change below and would freeze the default
    root em (#16 F7).
    """
    font = app.font()
    font.setFamilies(app_font_families())
    font.setPointSize(BASE_FONT_PT)
    configure_fomantic(app, font)       # first: see configure_fomantic
    set_style(app, 'Fusion')
    hints = app.styleHints()
    if hasattr(hints, 'setColorScheme'):
        hints.setColorScheme(Qt.ColorScheme.Light)
    palette = app.palette()
    palette.setColor(QPalette.Link, QColor(LINK))   # rich-text links, e.g. the updater dialog
    # site.css `body { color: rgba(0,0,0,.87) }` and `::selection { background: #CCE2FF }` for the
    # text a stylesheet does not colour (a plain QLabel, selected label text). Only the Active
    # and Inactive groups: the Disabled group keeps Fusion's own grey (#BEBEBE, within 4 levels
    # of DISABLED_TEXT over white; tests/test_semantic_states.py measures it).
    text = qcolor(TEXT)
    for group in (QPalette.Active, QPalette.Inactive):
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.HighlightedText):
            palette.setColor(group, role, text)
        palette.setColor(group, QPalette.Highlight, QColor(SELECTION_BACKGROUND))
    # A stylesheet cannot colour placeholder text; the palette can.
    palette.setColor(QPalette.PlaceholderText, QColor(*PLACEHOLDER_RGBA))
    # Tooltips: Semantic's popup colours (the stylesheet sets border and padding).
    palette.setColor(QPalette.ToolTipBase, QColor(POPUP_BACKGROUND))
    palette.setColor(QPalette.ToolTipText, QColor(0, 0, 0, round(0.87 * 255)))
    app.setPalette(palette)
    app.setFont(font)
    base_px = QFontInfo(font).pixelSize()
    set_style_sheet(app, build_stylesheet(base_px))
    # Tooltip font, the scroll bars' fade, plain tooltips wrapped (ui/widgets/theme_helpers.py).
    install_theme_helpers(app)
    return base_px
