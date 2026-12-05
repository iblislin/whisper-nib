# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The application-wide look: Semantic UI 2.5.0's button, tabular menu, input, dropdown and
checkbox styles, translated into one Qt stylesheet, plus one base font size.

Every colour, radius, padding and font weight below is copied from semantic-ui-css 2.5.0
(MIT); the table in docs/ui-theme.md says which rule each value comes from. Nothing here
is an invented palette. Where Qt stylesheets cannot express the CSS, the deviation is
stated next to the value and in that document.

apply_theme(app) is called once, right after the QApplication is created (main.py).
"""
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontInfo, QPalette
from PySide6.QtWidgets import QStyledItemDelegate

import app_paths

# One font size for the whole application. 13 pt is what the correction popup has used
# since 2026-10-23 (the size the user asked for there); the settings window and the other
# windows now share it. Qt 6 reports logical DPI 96 where Qt 5 reported ~107 on the user's
# X display, so the same point size renders ~10 % smaller than it did under Qt 5; this is
# a point size, so Windows display scaling (Qt 6 high-DPI, automatic) still applies on top.
BASE_FONT_PT = 13

# Semantic UI sizes everything against html { font-size: 14px }; 1rem is 14 px there.
SEMANTIC_REM_PX = 14

# -- tokens: semantic-ui-css 2.5.0 ---------------------------------------------------------
# site.css
TEXT = 'rgba(0, 0, 0, 0.87)'
TEXT_STRONG = 'rgba(0, 0, 0, 0.95)'
PAGE_BACKGROUND = '#FFFFFF'
SELECTION_BACKGROUND = '#CCE2FF'
LINK = '#4183C4'
# button.css (.ui.button, :hover, :focus, :active; .ui.primary / .ui.secondary)
BUTTON_BACKGROUND = '#E0E1E2'
BUTTON_HOVER = '#CACBCD'          # also :focus
BUTTON_ACTIVE = '#BABBBC'
BUTTON_TEXT = 'rgba(0, 0, 0, 0.6)'
BUTTON_TEXT_HOVER = 'rgba(0, 0, 0, 0.8)'
BUTTON_TEXT_ACTIVE = 'rgba(0, 0, 0, 0.9)'
PRIMARY = '#2185D0'
PRIMARY_HOVER = '#1678c2'
PRIMARY_FOCUS = '#0d71bb'
PRIMARY_ACTIVE = '#1a69a4'
SECONDARY = '#1B1C1D'
SECONDARY_HOVER = '#27292a'
SECONDARY_FOCUS = '#2e3032'
SECONDARY_ACTIVE = '#343637'
BUTTON_TEXT_INVERTED = '#FFFFFF'
# The colour of Semantic's bottom inset shadow, `0 <offset> 0 0 rgba(34, 36, 38, 0.15)
# inset`. Its offset variable is 0em in the default 2.5.0 theme (the edge is declared but
# flat); this theme gives it BUTTON_EDGE_PX, drawn as a border-bottom because a Qt
# stylesheet has no box-shadow. The colour is translucent, so over each button colour it
# reads as a darker shade of that same colour, as the inset shadow would.
BUTTON_EDGE = 'rgba(34, 36, 38, 0.15)'
BUTTON_EDGE_PX = 2
# `.ui.button:disabled { opacity: 0.45 }`: Qt stylesheets have no opacity, so a disabled
# button gets the base colours with its text at the alpha the opacity would leave.
DISABLED_TEXT = 'rgba(0, 0, 0, 0.27)'           # 0.6 * 0.45
# input.css / form.css / dropdown.css / segment.css / menu.css / checkbox.css
BORDER = 'rgba(34, 36, 38, 0.15)'
BORDER_HOVER = 'rgba(34, 36, 38, 0.35)'
BORDER_SEGMENT = '#D4D4D5'
FOCUS_INPUT = '#85B7D9'
FOCUS_DROPDOWN = '#96C8DA'
PLACEHOLDER_RGBA = (191, 191, 191, round(0.87 * 255))   # rgba(191, 191, 191, 0.87)
ITEM_HOVER = 'rgba(0, 0, 0, 0.05)'
DROPDOWN_ITEM_DIVIDER = '#FAFAFA'   # .ui.selection.dropdown .menu > .item border-top
MENU_DIVIDER = 'rgba(34, 36, 38, 0.15)'   # .ui.dropdown .menu > .divider
RADIUS_PX = 4                    # 0.28571429rem
CHECKBOX_RADIUS_PX = 3           # 0.21428571rem
CHECKBOX_BOX_PX = 17             # at 1rem = 14 px; scaled with the base font below
# paddings, in em of the widget's own font (Semantic's own unit for these)
BUTTON_PADDING_EM = (0.78571429, 1.5)
ICON_BUTTON_PADDING_EM = (0.78571429, 0.78571429)
INPUT_PADDING_EM = (0.67857143, 1.0)
DROPDOWN_PADDING_EM = (0.78571429, 2.1, 0.78571429, 1.0)
DROPDOWN_MIN_WIDTH_EM = 14
DROPDOWN_ITEM_PADDING_REM = (0.78571429, 1.14285714)
TAB_PADDING_EM = (0.92857143, 1.42857143)
CHECKBOX_LABEL_GAP_EM = 1.85714 - 17 / 14   # padding-left minus the box itself
# The tray menu's font is the base font (13 pt): Windows would otherwise draw menus in its
# own 9 pt menu font, which the user found too small (2026-12-05). The item padding is the
# dropdown menu item's (DROPDOWN_ITEM_PADDING_REM), the hover colour ITEM_HOVER.
MENU_FONT_PT = BASE_FONT_PT

CHECKMARK_IMAGE = 'theme-checkmark.png'     # drawn by tools/make_theme_icons.py
CARET_IMAGE = 'theme-caret-down.png'

# Buttons opt into a colour variant with this dynamic property, e.g.
# button.setProperty(VARIANT, PRIMARY_VARIANT); unset is Semantic's default grey button.
VARIANT = 'semantic'
PRIMARY_VARIANT = 'primary'
SECONDARY_VARIANT = 'secondary'
# A narrow button holding one symbol (▶) gets `.ui.icon.button` padding instead.
ICON_VARIANT = 'icon'


def asset_url(name):
    """An absolute, forward-slash path for a stylesheet url() (works on Windows too)."""
    return os.path.join(app_paths.bundle_dir(), 'assets', name).replace('\\', '/')


def mark(button, variant):
    """Give a button one of Semantic's variants and make an already-polished one restyle."""
    button.setProperty(VARIANT, variant)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def style_combo_items(combo):
    """Let the stylesheet's dropdown item rules reach combo's list.

    Fusion's combo box draws its list with a private delegate that ignores
    `QAbstractItemView::item` padding and colours (seen in an offscreen grab, 2026-12-05);
    a QStyledItemDelegate honours them.
    """
    combo.setItemDelegate(QStyledItemDelegate(combo))
    return combo


def _px(em, base_px):
    return max(1, round(em * base_px))


def build_stylesheet(base_px):
    """The stylesheet for a base font of base_px logical pixels."""
    # Semantic's em and rem lengths both become multiples of the base font here: its 14 px
    # rem grows with the font like everything else, so proportions stay Semantic's.
    def pad(values):
        return ' '.join(f'{_px(v, base_px)}px' for v in values)

    box = _px(CHECKBOX_BOX_PX / SEMANTIC_REM_PX, base_px)
    gap = _px(CHECKBOX_LABEL_GAP_EM, base_px)
    arrow = _px(0.85, base_px)
    dropdown_arrow_box = _px(DROPDOWN_PADDING_EM[1], base_px)
    check = asset_url(CHECKMARK_IMAGE)
    caret = asset_url(CARET_IMAGE)
    edge = BUTTON_EDGE_PX
    menu_font_px = max(base_px, round(base_px * MENU_FONT_PT / BASE_FONT_PT))
    return f"""
/* --- button.css: .ui.button ------------------------------------------------------- */
QPushButton {{
    background-color: {BUTTON_BACKGROUND};
    color: {BUTTON_TEXT};
    border: none;
    border-bottom: {edge}px solid {BUTTON_EDGE};
    border-radius: {RADIUS_PX}px;
    padding: {pad(BUTTON_PADDING_EM)};
    font-weight: bold;
}}
QPushButton:hover, QPushButton:focus {{
    background-color: {BUTTON_HOVER};
    color: {BUTTON_TEXT_HOVER};
}}
QPushButton:pressed {{
    background-color: {BUTTON_ACTIVE};
    color: {BUTTON_TEXT_ACTIVE};
    border-bottom-color: transparent;
}}
QPushButton:disabled {{
    background-color: {BUTTON_BACKGROUND};
    color: {DISABLED_TEXT};
    border-bottom-color: transparent;
}}
QPushButton[{VARIANT}="{ICON_VARIANT}"] {{
    padding: {pad(ICON_BUTTON_PADDING_EM)};
}}
QPushButton[{VARIANT}="{PRIMARY_VARIANT}"] {{
    background-color: {PRIMARY};
    color: {BUTTON_TEXT_INVERTED};
}}
QPushButton[{VARIANT}="{PRIMARY_VARIANT}"]:hover {{ background-color: {PRIMARY_HOVER}; }}
QPushButton[{VARIANT}="{PRIMARY_VARIANT}"]:focus {{ background-color: {PRIMARY_FOCUS}; }}
QPushButton[{VARIANT}="{PRIMARY_VARIANT}"]:pressed {{ background-color: {PRIMARY_ACTIVE}; }}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"] {{
    background-color: {SECONDARY};
    color: {BUTTON_TEXT_INVERTED};
}}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"]:hover {{ background-color: {SECONDARY_HOVER}; }}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"]:focus {{ background-color: {SECONDARY_FOCUS}; }}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"]:pressed {{ background-color: {SECONDARY_ACTIVE}; }}

/* --- input.css / form.css: .ui.input > input --------------------------------------- */
QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: {RADIUS_PX}px;
    padding: {pad(INPUT_PADDING_EM)};
    selection-background-color: {SELECTION_BACKGROUND};
    selection-color: {TEXT};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {FOCUS_INPUT};
    color: {TEXT_STRONG};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {DISABLED_TEXT};
}}
/* form.css: .ui.form textarea. Border, radius and focus only: the correction popup sizes
   its text boxes from the font's line height, and Semantic's textarea padding would clip
   the second line of its read-only box. */
QPlainTextEdit, QTextEdit, QListWidget {{
    border: 1px solid {BORDER};
    border-radius: {RADIUS_PX}px;
    selection-background-color: {SELECTION_BACKGROUND};
    selection-color: {TEXT};
}}
QPlainTextEdit:focus, QTextEdit:focus, QListWidget:focus {{
    border-color: {FOCUS_INPUT};
}}

/* --- dropdown.css: .ui.selection.dropdown ------------------------------------------- */
QComboBox {{
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: {RADIUS_PX}px;
    padding: {pad(DROPDOWN_PADDING_EM)};
    min-width: {_px(DROPDOWN_MIN_WIDTH_EM, base_px) - _px(DROPDOWN_PADDING_EM[1] + DROPDOWN_PADDING_EM[3], base_px)}px;
    /* a list below the box that scrolls past maxVisibleItems, as Semantic's menu does
       past its max-height, instead of Fusion's list laid over the box at full length */
    combobox-popup: 0;
}}
QComboBox:hover {{ border-color: {BORDER_HOVER}; }}
QComboBox:focus, QComboBox:on {{ border-color: {FOCUS_DROPDOWN}; }}
QComboBox:disabled {{ color: {DISABLED_TEXT}; }}
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: center right;
    width: {dropdown_arrow_box}px;
    border: none;
}}
QComboBox::down-arrow {{
    image: url("{caret}");
    width: {arrow}px;
    height: {arrow}px;
}}
QComboBox QAbstractItemView {{
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    border: 1px solid {FOCUS_DROPDOWN};
    outline: 0;
    selection-background-color: {ITEM_HOVER};
    selection-color: {TEXT_STRONG};
}}
QComboBox QAbstractItemView::item {{
    padding: {pad(DROPDOWN_ITEM_PADDING_REM)};
    border-top: 1px solid {DROPDOWN_ITEM_DIVIDER};
    color: {TEXT};
}}
QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected {{
    background: {ITEM_HOVER};
    color: {TEXT_STRONG};
}}

/* --- dropdown.css: .ui.dropdown .menu, for QMenu (the tray icon's context menu) -------- */
QMenu {{
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    border: 1px solid {BORDER_HOVER};
    font-size: {menu_font_px}px;
    padding: 2px 0px;
}}
QMenu::item {{
    background: transparent;
    padding: {pad(DROPDOWN_ITEM_PADDING_REM)};
}}
QMenu::item:selected {{
    background: {ITEM_HOVER};
    color: {TEXT_STRONG};
}}
QMenu::item:disabled {{ color: {DISABLED_TEXT}; }}
QMenu::separator {{
    height: 1px;
    background: {MENU_DIVIDER};
    margin: 2px 0px;
}}

/* --- checkbox.css: .ui.checkbox ------------------------------------------------------ */
QCheckBox {{
    color: {TEXT};
    spacing: {gap}px;
}}
QCheckBox::indicator {{
    width: {box}px;
    height: {box}px;
    background: {PAGE_BACKGROUND};
    border: 1px solid {BORDER_SEGMENT};
    border-radius: {CHECKBOX_RADIUS_PX}px;
}}
QCheckBox::indicator:hover {{ border-color: {BORDER_HOVER}; }}
QCheckBox::indicator:checked {{
    border-color: {BORDER_HOVER};
    image: url("{check}");
}}
QCheckBox:focus {{ color: {TEXT_STRONG}; }}
QCheckBox::indicator:focus {{ border-color: {FOCUS_DROPDOWN}; }}
QCheckBox::indicator:disabled {{ background: {PAGE_BACKGROUND}; border-color: {BORDER}; }}

/* --- menu.css + segment.css: ui top attached tabular menu + bottom attached segment --- */
QTabWidget::pane {{
    background: {PAGE_BACKGROUND};
    border: 1px solid {BORDER_SEGMENT};
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
    border-bottom-left-radius: {RADIUS_PX}px;
    border-bottom-right-radius: {RADIUS_PX}px;
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {TEXT};
    border: 1px solid transparent;
    border-bottom: none;
    padding: {pad(TAB_PADDING_EM)};
    margin-bottom: 1px;
}}
QTabBar::tab:hover {{ color: {BUTTON_TEXT_HOVER}; }}
QTabBar::tab:selected {{
    background: {PAGE_BACKGROUND};
    color: {TEXT_STRONG};
    border-color: {BORDER_SEGMENT};
    border-top-left-radius: {RADIUS_PX}px;
    border-top-right-radius: {RADIUS_PX}px;
    margin-bottom: 0px;
    font-weight: bold;
}}
/* The settings tabs are scroll areas; their viewport is the segment's white too. */
QTabWidget QScrollArea,
QTabWidget QScrollArea > #qt_scrollarea_viewport,
QTabWidget QScrollArea > #qt_scrollarea_viewport > QWidget {{
    background: {PAGE_BACKGROUND};
}}
"""


def apply_theme(app):
    """Set the base font size, the light colour scheme and the stylesheet on app.

    Fusion is used on every platform: the native Windows 11 and macOS styles draw some
    controls themselves and ignore parts of a stylesheet (tabs, combo boxes), so the same
    stylesheet would look different per platform. Semantic UI is a light theme, so the
    colour scheme is pinned to light; otherwise a dark Windows setting would give the
    palette's light text on the stylesheet's white inputs.
    """
    app.setStyle('Fusion')
    hints = app.styleHints()
    if hasattr(hints, 'setColorScheme'):
        hints.setColorScheme(Qt.ColorScheme.Light)
    palette = app.palette()
    palette.setColor(QPalette.Link, QColor(LINK))   # rich-text links, e.g. the updater dialog
    # A stylesheet cannot colour placeholder text; the palette can.
    palette.setColor(QPalette.PlaceholderText, QColor(*PLACEHOLDER_RGBA))
    app.setPalette(palette)
    font = app.font()
    font.setPointSize(BASE_FONT_PT)
    app.setFont(font)
    base_px = QFontInfo(font).pixelSize()
    app.setStyleSheet(build_stylesheet(base_px))
    return base_px
