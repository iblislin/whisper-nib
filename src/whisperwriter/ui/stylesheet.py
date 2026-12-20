# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Semantic UI 2.5.0 components as one Qt stylesheet.

`build_stylesheet(base_px, ...)` returns QSS for a base font of `base_px` logical pixels.
Widgets opt into variants and states with dynamic properties (the names below), which the
helpers in this package set for you.
"""
from .tokens import (
    BASIC_LABEL_BACKGROUND, BASIC_LABEL_BORDER, BASIC_LABEL_TEXT, LABEL_PADDING_EM, BORDER, BORDER_HOVER, BORDER_SEGMENT, BUTTON_ACTIVE, BUTTON_BACKGROUND,
    KEYCAP_EDGE_PX, BUTTON_HOVER, BUTTON_PADDING_EM, BUTTON_TEXT, BUTTON_TEXT_ACTIVE,
    BUTTON_TEXT_HOVER, BUTTON_TEXT_INVERTED, CHECKBOX_BOX_PX, CHECKBOX_LABEL_GAP_EM,
    CHECKBOX_RADIUS_PX, DISABLED_TEXT, DROPDOWN_ITEM_DIVIDER, DROPDOWN_ITEM_PADDING_REM,
    DROPDOWN_MIN_WIDTH_EM, DROPDOWN_PADDING_EM, ERROR_BACKGROUND, ERROR_BORDER, ERROR_TEXT,
    FOCUS_DROPDOWN, FOCUS_INPUT, ICON_BUTTON_PADDING_EM, INPUT_PADDING_EM, ITEM_HOVER,
    LABEL_BACKGROUND, LABEL_ERROR_BACKGROUND, LABEL_ERROR_BORDER, LABEL_ERROR_TEXT, LABEL_TEXT,
    LABELED_INPUT_LABEL_PADDING_EM,
    MENU_DIVIDER, MENU_ICON_GAP_REM, QT_MENU_ICON_RESERVE_PX, MODAL_ACTIONS_BACKGROUND, MODAL_BACKGROUND, MODAL_DIVIDER, MODAL_HEADER_FONT_EM,
    MODAL_HEADER_PADDING_REM, MODAL_HEADER_TEXT, PAGE_BACKGROUND, POPUP_BACKGROUND, POPUP_BORDER, POPUP_TEXT, PRIMARY, PRIMARY_ACTIVE, PRIMARY_FOCUS, PRIMARY_HOVER, RADIUS_PX, ROW_HOVER,
    ROW_HOVER_TEXT, SCROLLBAR_THUMB, SCROLLBAR_THUMB_HOVER, SCROLLBAR_THUMB_MIN_EM,
    SCROLLBAR_THUMB_RADIUS_PX, SCROLLBAR_TRACK, SCROLLBAR_TRACK_RADIUS_PX, SCROLLBAR_WIDTH_PX,
    SECONDARY, SECONDARY_ACTIVE, SECONDARY_FOCUS, SECONDARY_HOVER,
    SELECTION_BACKGROUND, SEMANTIC_REM_PX, TAB_PADDING_EM, TEXT, TEXT_STRONG, VTAB_PADDING_EM,
    VTAB_RADIUS_PX,
    TEXTAREA_PADDING_EM, TOOLTIP_PADDING_EM, px,
)
from .tokens import (
    DIVIDING_HEADER_BORDER, DIVIDING_HEADER_FONT_REM, DIVIDING_HEADER_PADDING_BOTTOM_REM,
    HINT_TEXT, TABLE_HEADER_BACKGROUND,
)
from .tokens import (
    BASIC_BUTTON_ACTIVE_BACKGROUND, BASIC_BUTTON_ACTIVE_BORDER, BASIC_BUTTON_BORDER,
    BASIC_BUTTON_BORDER_HOVER, BASIC_BUTTON_HOVER_BACKGROUND, ORANGE, RED,
)
from .tokens import ROW_ACTIVE, ROW_ACTIVE_TEXT
from .tokens import (CELL_PADDING_EM, TABLE_HEADER_PADDING_EM, TABLE_INDENT_EM, TABLE_ROW_BORDER,
                     TABLE_STRIPE)
from .tokens import (
    KEYCAP_FONT_EM, KEYCAP_PADDING_EM, LIGHT_TEXT,
    MESSAGE_BACKGROUND, MESSAGE_BORDER, MESSAGE_HEADER_FONT_EM, MESSAGE_HEADER_TEXT,
    MESSAGE_PADDING_EM, MESSAGE_RADIUS_PX, MESSAGE_TEXT, MESSAGE_VARIANTS, PRIMARY_DISABLED,
    PRIMARY_DISABLED_TEXT, RED_ACTIVE, RED_DISABLED, RED_FOCUS, RED_HOVER,
)

# Buttons opt into a colour variant with this property, e.g.
# button.setProperty(VARIANT, PRIMARY_VARIANT); unset is Semantic's default grey button.
VARIANT = 'semantic'
PRIMARY_VARIANT = 'primary'
SECONDARY_VARIANT = 'secondary'
# `ui red button` (#103): the destructive action of the transcripts page, 「刪除」.
RED_VARIANT = 'red'
# `ui basic button`: transparent with a thin ring (a secondary action next to the main ones).
BASIC_VARIANT = 'basic'
# A narrow button holding one symbol gets `.ui.icon.button` padding instead.
ICON_VARIANT = 'icon'
# A coloured button with no text (#103, the 逐字稿 page's add and delete buttons) keeps its colour
# variant and takes the icon button's padding, so its box is the same as an ICON_VARIANT button's.
ICON_ONLY = 'semanticIconOnly'
# A button inside a `ui buttons` group: 'first', 'middle', 'last' or 'only'.
GROUP_POSITION = 'semanticGroup'
# Set on the selected button of a group while the group has keyboard focus.
GROUP_FOCUS = 'semanticGroupFocus'
# Fomantic's `attached` variation: 'top' on the buttons of a `top attached buttons` group,
# 'bottom' on a `bottom attached segment` (semantic_qt.AttachedSegment), 0.2.1 #59.
ATTACHED = 'semanticAttached'
# Widgets in Semantic's form error state.
ERROR = 'semanticError'
# Structural roles: 'field' (a hoverable form field), 'field-label', 'field-hint' (the help line
# under a field's control), 'dividing-header', 'textarea', 'list-editor', 'count' (a list
# editor's item count).
ROLE = 'semanticRole'
# A field's note line (role 'field-note', Field.add_note): its level, as a dynamic property.
NOTE_LEVEL = 'semanticLevel'
NOTE_LEVELS = ('normal', 'warning', 'error')


def build_stylesheet(base_px, checkmark_url=None, caret_url=None, menu_font_px=None,
                     label_font_px=None, caret_up_url=None):
    """The stylesheet for a base font of base_px logical pixels.

    checkmark_url / caret_url / caret_up_url: forward-slash paths of the checkbox tick, the
    dropdown caret and the number input's step-up caret (a stylesheet url("data:...") loads
    nothing in Qt 6.12). menu_font_px: the QMenu font size (default base_px).
    label_font_px: form field labels (default base_px).
    """
    def pad(values):
        return ' '.join(f'{px(v, base_px)}px' for v in values)

    # a child row's first cell starts TABLE_INDENT_EM further in per level (Table.set_rows indents)
    table_indents = '\n'.join(
        f'QLabel[{ROLE}="table-cell"][semanticIndent="{level}"], '
        f'QFrame[{ROLE}="table-cell"][semanticIndent="{level}"] {{ '
        f'padding-left: {px(CELL_PADDING_EM[1] + level * TABLE_INDENT_EM, base_px)}px; }}'
        for level in (1, 2, 3))

    box = px(CHECKBOX_BOX_PX / SEMANTIC_REM_PX, base_px)
    gap = px(CHECKBOX_LABEL_GAP_EM, base_px)
    arrow = px(0.85, base_px)
    dropdown_arrow_box = px(DROPDOWN_PADDING_EM[1], base_px)
    edge = KEYCAP_EDGE_PX
    menu_font_px = menu_font_px or base_px
    # #11: Qt pads a menu item's text but draws its icon flush left; the icon is moved to the
    # item's left padding and the text keeps Fomantic's gap after it (tokens.MENU_ICON_GAP_REM)
    menu_icon_left = px(DROPDOWN_ITEM_PADDING_REM[1], base_px)
    menu_text_left = (menu_icon_left + px(MENU_ICON_GAP_REM, base_px) - QT_MENU_ICON_RESERVE_PX)
    label_font_px = label_font_px or base_px
    check = f'image: url("{checkmark_url}");' if checkmark_url else ''
    caret = f'image: url("{caret_url}");' if caret_url else ''
    caret_up = f'image: url("{caret_up_url}");' if caret_up_url else ''
    tooltip_pad = pad(TOOLTIP_PADDING_EM)
    thumb_min = px(SCROLLBAR_THUMB_MIN_EM, base_px)
    return _base_sheet(**locals()) + _message_sheet(base_px, pad)


def _message_sheet(base_px, pad):
    """message.css: .ui.message and its info / warning / positive variants (Message)."""
    out = f"""
/* --- message.css: .ui.message (Message) ----------------------------------------------- */
QFrame[{ROLE}="message"] {{
    background: {MESSAGE_BACKGROUND};
    color: {MESSAGE_TEXT};
    border: 1px solid {MESSAGE_BORDER};
    border-radius: {MESSAGE_RADIUS_PX}px;
    padding: {pad(MESSAGE_PADDING_EM)};
}}
QFrame[{ROLE}="message"] QLabel {{ background: transparent; color: {MESSAGE_TEXT}; }}
QFrame[{ROLE}="message"] QLabel[{ROLE}="message-header"] {{
    font-weight: bold;
    font-size: {px(MESSAGE_HEADER_FONT_EM, base_px)}px;
}}
"""
    for variant, (background, text, border) in MESSAGE_VARIANTS.items():
        out += f"""QFrame[{ROLE}="message"][semanticMessage="{variant}"] {{
    background: {background};
    border-color: {border};
}}
QFrame[{ROLE}="message"][semanticMessage="{variant}"] QLabel {{ color: {text}; }}
QFrame[{ROLE}="message"][semanticMessage="{variant}"] QLabel[{ROLE}="message-header"] {{
    color: {MESSAGE_HEADER_TEXT[variant]};
}}
"""
    return out


def _base_sheet(base_px, checkmark_url, caret_url, menu_font_px, label_font_px, caret_up_url,
                pad, box, gap, arrow, dropdown_arrow_box, edge, check, caret, caret_up,
                tooltip_pad, thumb_min, menu_icon_left, menu_text_left, table_indents, **_unused):
    return f"""
/* --- button.css: .ui.button (no border, no bottom edge: Fomantic's inset shadow has a 0 offset) --- */
QPushButton {{
    background-color: {BUTTON_BACKGROUND};
    color: {BUTTON_TEXT};
    border: none;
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
}}
QPushButton:disabled {{
    background-color: {BUTTON_BACKGROUND};
    color: {DISABLED_TEXT};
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
QPushButton[{VARIANT}="{PRIMARY_VARIANT}"]:disabled {{
    background-color: {PRIMARY_DISABLED};
    color: {PRIMARY_DISABLED_TEXT};
}}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"] {{
    background-color: {SECONDARY};
    color: {BUTTON_TEXT_INVERTED};
}}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"]:hover {{ background-color: {SECONDARY_HOVER}; }}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"]:focus {{ background-color: {SECONDARY_FOCUS}; }}
QPushButton[{VARIANT}="{SECONDARY_VARIANT}"]:pressed {{ background-color: {SECONDARY_ACTIVE}; }}
QPushButton[{VARIANT}="{RED_VARIANT}"] {{
    background-color: {RED};
    color: {BUTTON_TEXT_INVERTED};
}}
QPushButton[{VARIANT}="{RED_VARIANT}"]:hover {{ background-color: {RED_HOVER}; }}
QPushButton[{VARIANT}="{RED_VARIANT}"]:focus {{ background-color: {RED_FOCUS}; }}
QPushButton[{VARIANT}="{RED_VARIANT}"]:pressed {{ background-color: {RED_ACTIVE}; }}
QPushButton[{VARIANT}="{RED_VARIANT}"]:disabled {{
    background-color: {RED_DISABLED};
    color: {BUTTON_TEXT_INVERTED};
}}
QPushButton[{ICON_ONLY}="true"] {{
    padding: {pad(ICON_BUTTON_PADDING_EM)};
}}
/* .ui.basic.button: the ring is an INSET shadow in Fomantic, so it takes no room; here it is a
   1px border all round, and the padding gives up that pixel on every side so the box is the
   grey button's */
QPushButton[{VARIANT}="{BASIC_VARIANT}"] {{
    background-color: transparent;
    color: {BUTTON_TEXT};
    font-weight: normal;
    border: 1px solid {BASIC_BUTTON_BORDER};
    padding: {px(BUTTON_PADDING_EM[0], base_px) - 1}px {px(BUTTON_PADDING_EM[1], base_px) - 1}px;
}}
QPushButton[{VARIANT}="{BASIC_VARIANT}"]:hover, QPushButton[{VARIANT}="{BASIC_VARIANT}"]:focus {{
    background-color: {BASIC_BUTTON_HOVER_BACKGROUND};
    color: {BUTTON_TEXT_HOVER};
    border-color: {BASIC_BUTTON_BORDER_HOVER};
}}
QPushButton[{VARIANT}="{BASIC_VARIANT}"]:pressed {{
    background-color: {BASIC_BUTTON_ACTIVE_BACKGROUND};
    color: {BUTTON_TEXT_ACTIVE};
    border: 1px solid {BASIC_BUTTON_ACTIVE_BORDER};
}}
QPushButton[{VARIANT}="{BASIC_VARIANT}"]:disabled {{
    background-color: transparent;
    color: {DISABLED_TEXT};
    border: 1px solid {BASIC_BUTTON_BORDER};
}}

/* button.css `.ui.loading.button`: the text is transparent and a spinner (semantic_qt.loading)
   is drawn over it; every state keeps it transparent, so the selectors name them. */
QPushButton[semanticLoading="true"], QPushButton[semanticLoading="true"]:hover,
QPushButton[semanticLoading="true"]:focus, QPushButton[semanticLoading="true"]:pressed,
QPushButton[semanticLoading="true"]:disabled {{
    color: transparent;
}}

/* .ui.icon.button for QToolButton (e.g. a tab bar's scroll arrows) */
QToolButton {{
    background-color: {BUTTON_BACKGROUND};
    color: {BUTTON_TEXT};
    border: none;
    border-radius: {RADIUS_PX}px;
    padding: {pad(ICON_BUTTON_PADDING_EM)};
}}
QToolButton:hover, QToolButton:focus {{ background-color: {BUTTON_HOVER}; color: {BUTTON_TEXT_HOVER}; }}
QToolButton:pressed {{ background-color: {BUTTON_ACTIVE}; color: {BUTTON_TEXT_ACTIVE}; }}
QToolButton:disabled {{ color: {DISABLED_TEXT}; }}
QTabBar QToolButton {{ padding: 0px; }}

/* --- button.css: .ui.buttons (segmented group; inner corners square) ----------------- */
QPushButton[{GROUP_POSITION}="first"] {{
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QPushButton[{GROUP_POSITION}="middle"] {{
    border-radius: 0px;
}}
QPushButton[{GROUP_POSITION}="last"] {{
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
}}
QPushButton[{GROUP_FOCUS}="true"][{VARIANT}="{PRIMARY_VARIANT}"] {{
    background-color: {PRIMARY_FOCUS};
}}
/* .ui[class*="top attached"].buttons (0.2.1 #59): only the group's outer top corners are
   round, `.button:first-child {{ border-radius: .28571429rem 0 0 0 }}` and the mirror */
QPushButton[{ATTACHED}="top"][{GROUP_POSITION}="first"] {{
    border-top-left-radius: {RADIUS_PX}px;
    border-top-right-radius: 0px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QPushButton[{ATTACHED}="top"][{GROUP_POSITION}="middle"] {{
    border-radius: 0px;
}}
QPushButton[{ATTACHED}="top"][{GROUP_POSITION}="last"] {{
    border-top-left-radius: 0px;
    border-top-right-radius: {RADIUS_PX}px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QPushButton[{ATTACHED}="top"][{GROUP_POSITION}="only"] {{
    border-top-left-radius: {RADIUS_PX}px;
    border-top-right-radius: {RADIUS_PX}px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}}
/* segment.css `.ui.attached.segment:not(.basic) {{ border: 1px solid }}` BORDER_SEGMENT, with
   `.ui.attached + .ui.attached.segment:not(.top) {{ border-top: none }}` (the buttons above it)
   and `.ui.segment[class*="bottom attached"] {{ border-radius: 0 0 .28571429rem .28571429rem }}`;
   the bottom shadow `0 2px 1px -1px` has no QSS equivalent (not drawn) */
QFrame[{ROLE}="attached-segment"][{ATTACHED}="bottom"] {{
    background: {PAGE_BACKGROUND};
    border: 1px solid {BORDER_SEGMENT};
    border-top: none;
    border-top-left-radius: 0px;
    border-top-right-radius: 0px;
    border-bottom-left-radius: {RADIUS_PX}px;
    border-bottom-right-radius: {RADIUS_PX}px;
}}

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
/* input.css:106 `.ui.input > input:hover:not(:focus)`: the border darkens under the pointer.
   Defined BEFORE :focus, so a focused input keeps its focus colour (as `:not(:focus)` does);
   the error rule further down comes later still and wins over both. */
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {BORDER_HOVER}; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {FOCUS_INPUT};
    color: {TEXT_STRONG};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {DISABLED_TEXT};
}}
/* A number input's step buttons: borderless carets in the dropdown's arrow box, like the
   native arrows of Semantic's <input type="number">. */
QSpinBox, QDoubleSpinBox {{ padding-right: {dropdown_arrow_box}px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: {dropdown_arrow_box}px;
    border: none;
    background: transparent;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {ITEM_HOVER}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    {caret_up}
    width: {arrow}px;
    height: {arrow}px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    {caret}
    width: {arrow}px;
    height: {arrow}px;
}}
/* form.css: .ui.form textarea. Border, radius and focus only by default: an app may size
   text boxes from the font's line height, and the textarea padding would clip them. A
   widget with semanticRole="textarea" (TextArea) gets the full textarea look. */
QPlainTextEdit, QTextEdit, QListWidget, QTreeWidget {{
    border: 1px solid {BORDER};
    border-radius: {RADIUS_PX}px;
    selection-background-color: {SELECTION_BACKGROUND};
    selection-color: {TEXT};
}}
/* input.css:106 `.ui.form .field > textarea:hover:not(:focus)` */
QPlainTextEdit:hover, QTextEdit:hover {{ border-color: {BORDER_HOVER}; }}
QPlainTextEdit:focus, QTextEdit:focus, QListWidget:focus, QTreeWidget:focus {{
    border-color: {FOCUS_INPUT};
}}
/* A list of rows: the row under the pointer and the selected row, as the selectable table's
   (table.css `.ui.selectable.table > tbody > tr:hover`; the list editor's own rules below
   take the same values). */
QListWidget::item:hover {{
    background: {ROW_HOVER};
    color: {ROW_HOVER_TEXT};
}}
QListWidget::item:selected {{
    background: {SELECTION_BACKGROUND};
    color: {TEXT_STRONG};
}}
QPlainTextEdit[{ROLE}="textarea"] {{
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    padding: {pad(TEXTAREA_PADDING_EM)};
}}
QPlainTextEdit[{ROLE}="textarea"]:disabled {{ color: {DISABLED_TEXT}; }}

/* --- table.css: .ui.selectable.table rows (list editor) ------------------------------ */
QTreeWidget[{ROLE}="list-editor"] {{
    font-size: {base_px}px;     /* the base font, whatever the platform says about tree views */
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    outline: 0;
}}
QTreeWidget[{ROLE}="list-editor"] QHeaderView {{ font-size: {base_px}px; }}
QTreeWidget[{ROLE}="list-editor"]::item {{
    border-bottom: 1px solid {DROPDOWN_ITEM_DIVIDER};
    padding: 0px {px(0.5, base_px)}px;
}}
QTreeWidget[{ROLE}="list-editor"]::item:hover {{
    background: {ROW_HOVER};
    color: {ROW_HOVER_TEXT};
}}
QTreeWidget[{ROLE}="list-editor"]::item:selected {{
    background: {SELECTION_BACKGROUND};
    color: {TEXT_STRONG};
}}
QTreeWidget[{ROLE}="list-editor"] QHeaderView::section {{
    background: {TABLE_HEADER_BACKGROUND};
    color: {TEXT};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: {px(0.3, base_px)}px {px(0.5, base_px)}px;
    font-weight: bold;
    font-size: {base_px}px;
}}
QTreeWidget[{ROLE}="list-editor"]:disabled {{ color: {DISABLED_TEXT}; }}
QLabel[{ROLE}="count"] {{ color: {BUTTON_TEXT}; }}
QLabel:disabled {{ color: {DISABLED_TEXT}; }}

/* --- form.css: .ui.form .field.error ------------------------------------------------- */
QLineEdit[{ERROR}="true"], QSpinBox[{ERROR}="true"], QDoubleSpinBox[{ERROR}="true"],
QComboBox[{ERROR}="true"], QPlainTextEdit[{ERROR}="true"], QTreeWidget[{ERROR}="true"] {{
    background: {ERROR_BACKGROUND};
    border-color: {ERROR_BORDER};
    color: {ERROR_TEXT};
}}

/* --- input.css: .ui.right.labeled.input; label.css .ui.label (Fomantic) ------------- */
QLineEdit[{ROLE}="labeled-input-control"], QSpinBox[{ROLE}="labeled-input-control"],
QDoubleSpinBox[{ROLE}="labeled-input-control"] {{
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    border-right-color: transparent;
}}
QLineEdit[{ROLE}="labeled-input-control"]:focus, QSpinBox[{ROLE}="labeled-input-control"]:focus,
QDoubleSpinBox[{ROLE}="labeled-input-control"]:focus {{
    border-right-color: {FOCUS_INPUT};
}}
/* .ui.action.input > input: square right corners against the attached buttons */
QLineEdit[{ROLE}="action-input-control"] {{
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QLabel[{ROLE}="input-label"] {{
    background: {LABEL_BACKGROUND};
    color: {LABEL_TEXT};
    font-weight: bold;
    border: 1px solid transparent;
    border-left: none;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: {RADIUS_PX}px;
    border-bottom-right-radius: {RADIUS_PX}px;
    padding: {pad(LABELED_INPUT_LABEL_PADDING_EM)};
}}
QLabel[{ROLE}="input-label"][{ERROR}="true"] {{
    background: {LABEL_ERROR_BACKGROUND};
    color: {LABEL_ERROR_TEXT};
    border-color: {LABEL_ERROR_BORDER};
}}
QLabel[{ROLE}="input-label"]:disabled {{ color: {DISABLED_TEXT}; }}

/* --- input.css: .ui.labeled.input > .label:first-child (the label BEFORE the input) -- */
QComboBox[{ROLE}="left-labeled-input-control"], QLineEdit[{ROLE}="left-labeled-input-control"] {{
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-left-color: transparent;
}}
QComboBox[{ROLE}="left-labeled-input-control"]:focus, QComboBox[{ROLE}="left-labeled-input-control"]:on {{
    border-left-color: {FOCUS_DROPDOWN};
}}
QLineEdit[{ROLE}="left-labeled-input-control"]:focus {{
    border-left-color: {FOCUS_INPUT};
}}
QLabel[{ROLE}="left-input-label"] {{
    background: {LABEL_BACKGROUND};
    color: {LABEL_TEXT};
    border: 1px solid transparent;
    border-right: none;
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
    border-top-left-radius: {RADIUS_PX}px;
    border-bottom-left-radius: {RADIUS_PX}px;
    padding: {pad(LABELED_INPUT_LABEL_PADDING_EM)};
}}
QLabel[{ROLE}="left-input-label"][{ERROR}="true"] {{
    background: {LABEL_ERROR_BACKGROUND};
    border-color: {LABEL_ERROR_BORDER};
}}

/* --- input.css: a label on BOTH sides (`ui labeled right labeled input`, the correction page's
   statistics): the input's corners are square and both seams borderless; the focus colour comes
   back on the seams while focused. The labels are the two rules above. */
QLineEdit[{ROLE}="both-labeled-input-control"] {{
    border-radius: 0px;
    border-left-color: transparent;
    border-right-color: transparent;
}}
QLineEdit[{ROLE}="both-labeled-input-control"]:focus {{
    border-left-color: {FOCUS_INPUT};
    border-right-color: {FOCUS_INPUT};
}}

/* --- button.css: .ui.labeled.button (LabeledButtonGroup) -------------------------------
   `.ui.labeled.button:not([class*="left labeled"]) > .button` has square right corners; its
   `> .label` square left corners; the label is a `.ui.basic.label` (label.css: BASIC_LABEL_*
   colours, 1 px border, padding calc(.5833em - 1px) calc(.833em - 1px), bold) at the
   button's font size (`font-size: 1em`) and as tall as the button (`display: flex`). */
QPushButton[{GROUP_POSITION}="labeled"] {{
    border-top-right-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QLabel[{ROLE}="labeled-button-label"] {{
    background: {BASIC_LABEL_BACKGROUND};
    color: {BASIC_LABEL_TEXT};
    font-weight: bold;
    border: 1px solid {BASIC_LABEL_BORDER};
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: {RADIUS_PX}px;
    border-bottom-right-radius: {RADIUS_PX}px;
    padding: {px(LABEL_PADDING_EM[0], base_px) - 1}px {px(LABEL_PADDING_EM[1], base_px) - 1}px;
}}

/* --- label.css: .ui.label chips and .ui.basic.label keycaps (ChipEditor) ------------- */
QFrame[{ROLE}="chip"] {{
    background: {LABEL_BACKGROUND};
    border: 1px solid transparent;
    border-radius: {RADIUS_PX}px;
    padding: {pad(LABEL_PADDING_EM)};
}}
QFrame[{ROLE}="keycap"] {{
    background: {BASIC_LABEL_BACKGROUND};
    border: 1px solid {BASIC_LABEL_BORDER};
    border-bottom: {edge}px solid {BASIC_LABEL_BORDER};
    border-radius: {RADIUS_PX}px;
    padding: {pad(LABEL_PADDING_EM)};
}}
QFrame[{ROLE}="chip"]:focus, QFrame[{ROLE}="keycap"]:focus {{ border-color: {FOCUS_DROPDOWN}; }}
QFrame[{ROLE}="chip"][{ERROR}="true"], QFrame[{ROLE}="keycap"][{ERROR}="true"] {{
    background: {LABEL_ERROR_BACKGROUND};
    border-color: {LABEL_ERROR_BORDER};
}}
QLabel[{ROLE}="chip-text"] {{
    background: transparent;
    color: {LABEL_TEXT};
    font-weight: bold;
}}
QFrame[{ROLE}="keycap"] QLabel[{ROLE}="chip-text"] {{ color: {BASIC_LABEL_TEXT}; }}
QLabel[{ROLE}="key"] {{
    background: {BASIC_LABEL_BACKGROUND};
    color: {BASIC_LABEL_TEXT};
    border: 1px solid {BASIC_LABEL_BORDER};
    border-bottom: {edge}px solid {BASIC_LABEL_BORDER};
    border-radius: {RADIUS_PX}px;
    font-weight: bold;
    font-size: {px(KEYCAP_FONT_EM, base_px)}px;
    padding: {px(KEYCAP_PADDING_EM[0], px(KEYCAP_FONT_EM, base_px))}px {px(KEYCAP_PADDING_EM[1], px(KEYCAP_FONT_EM, base_px))}px;
}}
QLabel[{ROLE}="key-plus"] {{ background: transparent; color: {LIGHT_TEXT}; }}
/* .ui.small.basic.orange.label: the 'restart required' mark next to a field's title (Field.set_badge) */
QLabel[{ROLE}="field-badge"] {{
    background: {BASIC_LABEL_BACKGROUND};
    color: {ORANGE};
    border: 1px solid {ORANGE};
    border-radius: {RADIUS_PX}px;
    font-weight: bold;
    font-size: {px(KEYCAP_FONT_EM, base_px)}px;
    padding: {px(KEYCAP_PADDING_EM[0], px(KEYCAP_FONT_EM, base_px))}px {px(KEYCAP_PADDING_EM[1], px(KEYCAP_FONT_EM, base_px))}px;
}}
QLabel[{ROLE}="field-badge"]:disabled {{ color: {DISABLED_TEXT}; border-color: {BASIC_LABEL_BORDER}; }}
QFrame[{ERROR}="true"] QLabel[{ROLE}="key"] {{ color: {LABEL_ERROR_TEXT}; border-color: {LABEL_ERROR_BORDER}; }}
QLabel[{ROLE}="key"]:disabled {{ color: {DISABLED_TEXT}; }}
QFrame[{ERROR}="true"] QLabel[{ROLE}="chip-text"] {{ color: {LABEL_ERROR_TEXT}; }}
QLabel[{ROLE}="chip-text"]:disabled {{ color: {DISABLED_TEXT}; }}
QPushButton[{ROLE}="chip-delete"] {{
    background: transparent;
    border: none;
    padding: 0px;
}}

/* --- modal.css: .ui.tiny.modal (Modal) ---------------------------------------------- */
QDialog[{ROLE}="modal"] {{ background: {MODAL_BACKGROUND}; }}
QLabel[{ROLE}="modal-header"] {{
    background: {MODAL_BACKGROUND};
    color: {MODAL_HEADER_TEXT};
    font-size: {px(MODAL_HEADER_FONT_EM, base_px)}px;
    font-weight: bold;
    padding: {pad(MODAL_HEADER_PADDING_REM)};
    border: none;
    border-bottom: 1px solid {MODAL_DIVIDER};
}}
QWidget[{ROLE}="modal-content"] {{ background: {MODAL_BACKGROUND}; }}
QLabel[{ROLE}="modal-text"] {{ background: transparent; color: {TEXT}; }}
QWidget[{ROLE}="modal-actions"] {{
    background: {MODAL_ACTIONS_BACKGROUND};
    border: none;
    border-top: 1px solid {MODAL_DIVIDER};
}}

/* --- form.css: .ui.form .field > label; table.css selectable row hover --------------- */
QWidget[{ROLE}="field"]:hover {{
    background: {ROW_HOVER};
}}
QLabel[{ROLE}="field-label"] {{
    color: {TEXT};
    font-weight: bold;
    font-size: {label_font_px}px;
    background: transparent;
}}
QLabel[{ROLE}="field-label"]:disabled {{ color: {DISABLED_TEXT}; }}
QLabel[{ROLE}="field-hint"] {{
    color: {HINT_TEXT};
    background: transparent;
}}
QLabel[{ROLE}="field-hint"]:disabled {{ color: {DISABLED_TEXT}; }}
/* a note line under a control: hint grey, or the text of .ui.orange.header / .ui.red.header */
QLabel[{ROLE}="field-note"] {{
    color: {HINT_TEXT};
    background: transparent;
}}
QLabel[{ROLE}="field-note"][{NOTE_LEVEL}="warning"] {{ color: {ORANGE}; font-weight: bold; }}
QLabel[{ROLE}="field-note"][{NOTE_LEVEL}="error"] {{ color: {RED}; font-weight: bold; }}
QLabel[{ROLE}="field-note"][{NOTE_LEVEL}]:disabled {{ color: {DISABLED_TEXT}; }}

/* --- header.css: .ui.dividing.header (DividingHeader) -------------------------------- */
QLabel[{ROLE}="dividing-header"] {{
    color: {TEXT};
    background: transparent;
    font-weight: bold;
    font-size: {px(DIVIDING_HEADER_FONT_REM, base_px)}px;
    border: none;
    border-bottom: 1px solid {DIVIDING_HEADER_BORDER};
    padding-bottom: {px(DIVIDING_HEADER_PADDING_BOTTOM_REM, base_px)}px;
}}

/* --- popup.css: .ui.popup / [data-tooltip]::after, for QToolTip ----------------------
   qproperty-margin: QTipLabel sets margin = 1 + PM_ToolTipLabelFrameWidth, and under a
   stylesheet that metric is the border + padding again, so the padding would count twice. */
QToolTip {{
    background: {POPUP_BACKGROUND};
    color: {POPUP_TEXT};
    border: 1px solid {POPUP_BORDER};
    border-radius: {RADIUS_PX}px;
    padding: {tooltip_pad};
    font-size: {base_px}px;
    qproperty-margin: 0;
}}

/* --- dropdown.css: .ui.selection.dropdown ------------------------------------------- */
QComboBox {{
    background: {PAGE_BACKGROUND};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: {RADIUS_PX}px;
    padding: {pad(DROPDOWN_PADDING_EM)};
    min-width: {px(DROPDOWN_MIN_WIDTH_EM, base_px) - px(DROPDOWN_PADDING_EM[1] + DROPDOWN_PADDING_EM[3], base_px)}px;
    /* a list below the box that scrolls past maxVisibleItems, as Semantic's menu does
       past its max-height, instead of Fusion's list laid over the box at full length */
    combobox-popup: 0;
}}
QComboBox:hover {{ border-color: {BORDER_HOVER}; }}
QComboBox:focus, QComboBox:on {{ border-color: {FOCUS_DROPDOWN}; }}
QComboBox:disabled {{ color: {DISABLED_TEXT}; }}
QComboBox QLineEdit {{
    border: none;
    padding: 0px;
    background: transparent;
}}
QComboBox::drop-down {{
    subcontrol-origin: border;
    subcontrol-position: center right;
    width: {dropdown_arrow_box}px;
    border: none;
}}
QComboBox::down-arrow {{
    {caret}
    width: {arrow}px;
    height: {arrow}px;
}}
QComboBox QAbstractItemView {{
    font-size: {base_px}px;     /* a platform may give list views a font of their own */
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

/* --- dropdown.css: .ui.dropdown .menu, for QMenu ------------------------------------- */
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
    padding-left: {menu_text_left}px;
}}
QMenu::icon {{
    left: {menu_icon_left}px;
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
    {check}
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
/* --- menu.css: ui vertical tabular menu (VerticalTabs) -------------------------------- */
QPushButton[{ROLE}="vtab"] {{
    background-color: transparent;
    color: {TEXT};
    font-weight: normal;
    text-align: left;
    border: 1px solid transparent;
    border-right: 1px solid {BORDER_SEGMENT};
    border-radius: 0px;
    padding: {pad(VTAB_PADDING_EM)};
}}
QPushButton[{ROLE}="vtab"]:hover {{
    background-color: transparent;
    color: {BUTTON_TEXT_HOVER};
}}
QPushButton[{ROLE}="vtab"]:focus {{
    background-color: transparent;
    color: {TEXT_STRONG};
    border-top-color: {FOCUS_INPUT};
    border-bottom-color: {FOCUS_INPUT};
    border-left-color: {FOCUS_INPUT};
}}
QPushButton[{ROLE}="vtab"]:pressed {{
    background-color: transparent;
    color: {TEXT_STRONG};
    border-bottom-color: transparent;
}}
QPushButton[{ROLE}="vtab"]:checked {{
    background-color: {PAGE_BACKGROUND};
    color: {TEXT_STRONG};
    font-weight: bold;
    border: 1px solid {BORDER_SEGMENT};
    border-right: 1px solid {PAGE_BACKGROUND};
    border-top-left-radius: {VTAB_RADIUS_PX}px;
    border-bottom-left-radius: {VTAB_RADIUS_PX}px;
}}
QPushButton[{ROLE}="vtab"]:checked:focus {{
    border-top-color: {FOCUS_INPUT};
    border-bottom-color: {FOCUS_INPUT};
    border-left-color: {FOCUS_INPUT};
}}
QPushButton[{ROLE}="vtab"]:disabled {{
    background-color: transparent;
    color: {DISABLED_TEXT};
}}
QWidget[{ROLE}="vtabs-column"] {{ background: transparent; }}
QScrollArea[{ROLE}="vtabs-scroll"], QScrollArea[{ROLE}="vtabs-scroll"] > #qt_scrollarea_viewport {{
    background: transparent;
    border: none;
}}
/* the content pane: a bottom-attached segment without its left border (the column's
   active item continues into it) */
QFrame[{ROLE}="vtabs-pane"] {{
    background: {PAGE_BACKGROUND};
    border: 1px solid {BORDER_SEGMENT};
    border-left: none;
    border-top-left-radius: 0px;
    border-bottom-left-radius: 0px;
    border-top-right-radius: {RADIUS_PX}px;
    border-bottom-right-radius: {RADIUS_PX}px;
}}
QFrame[{ROLE}="vtabs-pane"] QScrollArea,
QFrame[{ROLE}="vtabs-pane"] QScrollArea > #qt_scrollarea_viewport,
QFrame[{ROLE}="vtabs-pane"] QScrollArea > #qt_scrollarea_viewport > QWidget {{
    background: {PAGE_BACKGROUND};
}}

/* --- table.css: ui compact celled striped selectable table (Table) ------------------- */
QFrame[{ROLE}="table"] {{
    background: {PAGE_BACKGROUND};
    border: 1px solid {BORDER};
    border-radius: {RADIUS_PX}px;
}}
/* a table that is part of another one (Table(framed=False), the model list's folded rows, #188):
   the outer table's frame is its frame */
QFrame[{ROLE}="table"][semanticFramed="false"] {{
    border: none;
    border-radius: 0px;
}}
QLabel[{ROLE}="table-cell"], QLabel[{ROLE}="table-header"] {{
    background: transparent;
    color: {TEXT};
    border: none;
    border-top: 1px solid {TABLE_ROW_BORDER};
    border-left: 1px solid {TABLE_ROW_BORDER};
    padding: {pad(CELL_PADDING_EM)};
}}
QLabel[{ROLE}="table-header"] {{
    background: {TABLE_HEADER_BACKGROUND};
    font-weight: bold;
    border-top: none;
    padding: {pad(TABLE_HEADER_PADDING_EM)};
}}
QFrame[{ROLE}="table-cell"] {{
    background: transparent;
    border: none;
    border-top: 1px solid {TABLE_ROW_BORDER};
    border-left: 1px solid {TABLE_ROW_BORDER};
    padding: {pad(CELL_PADDING_EM)};
}}
QFrame[{ROLE}="table-cell"] QLabel {{ background: transparent; }}
*[{ROLE}="table-cell"][semanticFirst="true"], *[{ROLE}="table-header"][semanticFirst="true"] {{
    border-left: none;
}}
/* The recent-errors table is an item view (ui/error_list.py): its delegate paints the rows
   with the same tokens (stripe, hover, dividers, padding), so only the list's own box is here. */
QListView[{ROLE}="error-list"] {{
    background: {PAGE_BACKGROUND};
    border: none;
    outline: 0;
}}
{table_indents}
*[{ROLE}="table-cell"][semanticStripe="true"] {{ background: {TABLE_STRIPE}; }}
*[{ROLE}="table-cell"][semanticHover="true"] {{
    background: {ROW_HOVER};
    color: {ROW_HOVER_TEXT};
}}
/* table.css `.ui.table tr.active`: the open row, after the hover so it keeps its colour under the
   pointer (`.ui.selectable.table tr.active:hover` has the same values) */
*[{ROLE}="table-cell"][semanticActive="true"] {{
    background: {ROW_ACTIVE};
    color: {ROW_ACTIVE_TEXT};
}}

/* --- site.variables (Fomantic): custom scrollbars ---------------------------------- */
QScrollBar:vertical {{
    background: {SCROLLBAR_TRACK};
    width: {SCROLLBAR_WIDTH_PX}px;
    margin: 0px;
    border: none;
    border-radius: {SCROLLBAR_TRACK_RADIUS_PX}px;
}}
QScrollBar:horizontal {{
    background: {SCROLLBAR_TRACK};
    height: {SCROLLBAR_WIDTH_PX}px;
    margin: 0px;
    border: none;
    border-radius: {SCROLLBAR_TRACK_RADIUS_PX}px;
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {SCROLLBAR_THUMB};
    border-radius: {SCROLLBAR_THUMB_RADIUS_PX}px;
}}
QScrollBar::handle:vertical {{ min-height: {thumb_min}px; }}
QScrollBar::handle:horizontal {{ min-width: {thumb_min}px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: {SCROLLBAR_THUMB_HOVER};
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0px;
    height: 0px;
    border: none;
    background: none;
}}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

/* Tabs that are scroll areas: their viewport is the segment's white too. */
QTabWidget QScrollArea,
QTabWidget QScrollArea > #qt_scrollarea_viewport,
QTabWidget QScrollArea > #qt_scrollarea_viewport > QWidget {{
    background: {PAGE_BACKGROUND};
}}
"""
