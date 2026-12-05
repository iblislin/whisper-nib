# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Design tokens of Semantic UI 2.5.0, for Qt.

Every value is copied from semantic-ui-css 2.5.0 (MIT); the comment above each group names
the component CSS file it comes from, and README.md maps components to their Semantic
counterparts. Lengths Semantic gives in em/rem are kept in those units here and converted
against the application's base font pixel size by `px()`, so the proportions stay
Semantic's at any font size.
"""

# Semantic UI sizes everything against html { font-size: 14px }; 1rem is 14 px there.
SEMANTIC_REM_PX = 14

# -- site.css --------------------------------------------------------------------------------
TEXT = 'rgba(0, 0, 0, 0.87)'
TEXT_STRONG = 'rgba(0, 0, 0, 0.95)'
PAGE_BACKGROUND = '#FFFFFF'
SELECTION_BACKGROUND = '#CCE2FF'
LINK = '#4183C4'

# -- button.css (.ui.button, :hover, :focus, :active; .ui.primary / .ui.secondary) -----------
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
# inset`. Its offset is 0em in the default theme; this library draws it BUTTON_EDGE_PX tall
# as a border-bottom because a Qt stylesheet has no box-shadow.
BUTTON_EDGE = 'rgba(34, 36, 38, 0.15)'
BUTTON_EDGE_PX = 2
# `.ui.button:disabled { opacity: 0.45 }` as a text alpha (0.6 * 0.45).
DISABLED_TEXT = 'rgba(0, 0, 0, 0.27)'
# `.ui.disabled.checkbox`, `.ui.form .disabled.field`: opacity .5 (painted widgets).
DISABLED_OPACITY = 0.5

# -- input.css / form.css / dropdown.css / segment.css / menu.css / checkbox.css -------------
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
CHECKBOX_BOX_PX = 17             # at 1rem = 14 px

# paddings, in em of the widget's own font (Semantic's own unit for these)
BUTTON_PADDING_EM = (0.78571429, 1.5)
ICON_BUTTON_PADDING_EM = (0.78571429, 0.78571429)
INPUT_PADDING_EM = (0.67857143, 1.0)
TEXTAREA_PADDING_EM = (0.78571429, 1.0)       # .ui.form textarea
TEXTAREA_LINE_HEIGHT = 1.2857                 # .ui.form textarea line-height
DROPDOWN_PADDING_EM = (0.78571429, 2.1, 0.78571429, 1.0)
DROPDOWN_MIN_WIDTH_EM = 14
DROPDOWN_ITEM_PADDING_REM = (0.78571429, 1.14285714)
TAB_PADDING_EM = (0.92857143, 1.42857143)
CHECKBOX_LABEL_GAP_EM = 1.85714 - 17 / 14   # padding-left minus the box itself
# `.ui.input > input { line-height: 1.21428571em }`: the text line of a single-line input.
INPUT_LINE_HEIGHT_EM = 1.21428571

# -- checkbox.css: .ui.toggle.checkbox --------------------------------------------------------
TOGGLE_TRACK_REM = (3.5, 1.5)            # label:before width, height
TOGGLE_KNOB_REM = 1.5                    # label:after width = height
TOGGLE_KNOB_ON_LEFT_REM = 2.15           # input:checked ~ label:after { left: 2.15rem }
TOGGLE_LABEL_PADDING_REM = 4.5           # label { padding-left: 4.5rem }
TOGGLE_TRACK_OFF = 'rgba(0, 0, 0, 0.05)'
TOGGLE_TRACK_HOVER = 'rgba(0, 0, 0, 0.15)'   # :hover and :focus
TOGGLE_TRACK_ON = PRIMARY
TOGGLE_TRACK_ON_FOCUS = PRIMARY_FOCUS
TOGGLE_KNOB = '#FFFFFF'
TOGGLE_KNOB_EDGE = 'rgba(34, 36, 38, 0.15)'  # its 1px inset shadow and 1px drop shadow
TOGGLE_SLIDE_MS = 300                    # transition: left 0.3s ease

# -- form.css: .ui.form .field ------------------------------------------------------------------
FIELD_MARGIN_EM = 1.0                    # .ui.form .field { margin: 0 0 1em }
FIELD_LABEL_GAP_REM = 0.28571429         # .field > label { margin: 0 0 .28571429rem }
FOCUS_FADE_MS = 100                      # transition: color .1s ease, border-color .1s ease
# .ui.form .field.error input / textarea / .ui.dropdown
ERROR_BACKGROUND = '#FFF6F6'
ERROR_BORDER = '#E0B4B4'
ERROR_TEXT = '#9F3A38'
# .ui.form .field .prompt.label (a "pointing red basic label" inside a form):
# background #FFFFFF, border 1px solid #E0B4B4, colour #9F3A38; padding and size from
# label.css (.ui.label: padding .5833em .833em, font-size .85714286rem; pointing arrow
# .6666em square rotated 45deg).
PROMPT_BACKGROUND = '#FFFFFF'
PROMPT_BORDER = ERROR_BORDER
PROMPT_TEXT = ERROR_TEXT
PROMPT_PADDING_EM = (0.5833, 0.833)
PROMPT_FONT_REM = 0.85714286
PROMPT_ARROW_EM = 0.6666

# -- table.css: .ui.selectable.table tbody tr:hover ---------------------------------------------
ROW_HOVER = 'rgba(0, 0, 0, 0.05)'
ROW_HOVER_TEXT = TEXT_STRONG

# -- popup.css: .ui.popup (tooltips) ------------------------------------------------------------
POPUP_BACKGROUND = '#FFFFFF'
POPUP_BORDER = '#D4D4D5'
POPUP_TEXT = TEXT
POPUP_PADDING_EM = (0.833, 1.0)
POPUP_MAX_WIDTH_PX = 250                 # at 1rem = 14 px; scaled like every other length


def px(em, base_px):
    """An em/rem length in logical pixels for a base font of base_px (never below 1)."""
    return max(1, round(em * base_px))


def scaled(px_at_14, base_px):
    """A length Semantic states in px at its 14 px rem, scaled to base_px."""
    return max(1, round(px_at_14 * base_px / SEMANTIC_REM_PX))


def input_height(base_px, line_px=None):
    """Height of a single-line Semantic input: line height + vertical padding + 1px borders.

    `line_px` is the font's real line spacing when known (QFontMetrics.lineSpacing());
    otherwise Semantic's 1.21428571em line height is used.
    """
    line = line_px if line_px is not None else px(INPUT_LINE_HEIGHT_EM, base_px)
    return line + 2 * px(INPUT_PADDING_EM[0], base_px) + 2
