# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Design tokens of Semantic UI 2.5.0, for Qt.

Every value is copied from semantic-ui-css 2.5.0 (MIT); the comment above each group names
the component CSS file it comes from, and README.md maps components to their Semantic
counterparts. Lengths Semantic gives in em/rem are kept in those units here and converted
against the application's base font pixel size by `px()`, so the proportions stay
Semantic's at any font size.

One group is not Semantic's: the floating label's progress bar takes the LOGO's colours
(PROGRESS_GROOVE_*), imported from `whisperwriter.icons`, the module that draws the logo.
"""
from whisperwriter import icons as _icons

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
# .ui.basic.button (button.css): transparent, a 1px inset ring (a QSS border here) and the grey
# text; :hover / :focus a white fill and a darker ring, :active #F8F8F8 and a ring of rgba(0,0,0,.15).
BASIC_BUTTON_BORDER = 'rgba(34, 36, 38, 0.15)'
BASIC_BUTTON_BORDER_HOVER = 'rgba(34, 36, 38, 0.35)'
BASIC_BUTTON_HOVER_BACKGROUND = '#FFFFFF'
BASIC_BUTTON_ACTIVE_BACKGROUND = '#F8F8F8'
BASIC_BUTTON_ACTIVE_BORDER = 'rgba(0, 0, 0, 0.15)'
# A button has NO bottom edge (rc.6 item 10): Fomantic 2.9.4's `.ui.button` inset shadow has a 0
# offset (nothing is visible) and a disabled button only fades. The thicker bottom of a keycap
# (a `.ui.basic.label` drawn as a key) is WhisperWriter's own look, not a button's.
KEYCAP_EDGE_PX = 2
# `.ui.button:disabled { opacity: 0.45 }` as a text alpha (0.6 * 0.45).
DISABLED_TEXT = 'rgba(0, 0, 0, 0.27)'
# `.ui.disabled.checkbox`, `.ui.form .disabled.field`: opacity .5 (painted widgets).
DISABLED_OPACITY = 0.5

# -- input.css / form.css / dropdown.css / segment.css / menu.css / checkbox.css -------------
BORDER = 'rgba(34, 36, 38, 0.15)'
BORDER_HOVER = 'rgba(34, 36, 38, 0.35)'
BORDER_SEGMENT = '#D4D4D5'
SEGMENT_PADDING_EM = 1.0                 # .ui.segment { padding: 1em 1em }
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
# Fomantic-UI 2.9.4 dropdown.css:112 `.ui.dropdown .menu > .item { padding: 0.78571429rem
# 1.14285714rem }` (the line above), and dropdown.css:263-272 `.ui.dropdown .menu > .item >
# i.icon { margin-left: 0; float: none; margin-right: 0.78571429rem }`: an item's icon starts
# at its left padding and the text follows 0.78571429rem after it (#11).
MENU_ICON_GAP_REM = 0.78571429
# Not a Fomantic value: the part of that icon-to-text gap Qt's Fusion menu already leaves
# between an item's icon column and its text (measured 2026-12-07: with the QMenu::item left
# padding at P and a 16 px icon the text starts at 1 + P + 16 + 5 px, the 1 being the menu
# border), so the item's own left padding supplies the gap minus this.
QT_MENU_ICON_RESERVE_PX = 6
TAB_PADDING_EM = (0.92857143, 1.42857143)
# `ui vertical tabular menu` item (rc.5 item 16). Horizontal padding is menu.css's
# `.ui.vertical.menu .item { padding: .92857143em 1.14285714em }`; the vertical padding is
# narrower than Fomantic's, decided 2026-12-06: compact items of about 40 px so that eight fit
# at the 420 px minimum window height (the column scrolls when they still do not).
VTAB_PADDING_EM = (0.4, 1.14285714)
VTAB_ICON_EM = 1.15                      # the item's icon: Phosphor Regular at about 20 px
VTAB_ICON_GAP_EM = 0.75                  # between the icon and the text
VTAB_RADIUS_PX = 4                       # `.ui.vertical.tabular.menu .active.item` left corners
# A group header in the column: `.ui.dividing.header` with margins sized for a narrow column.
VTAB_HEADER_MARGIN_EM = (0.6, 0.15)      # (top, bottom) in em of the base font
CHECKBOX_LABEL_GAP_EM = 1.85714 - 17 / 14   # padding-left minus the box itself
# `.ui.input > input { line-height: 1.21428571em }`: the text line of a single-line input.
INPUT_LINE_HEIGHT_EM = 1.21428571

# -- slider (#16 F9): the look and the input rules are fomantic-qt's `slider` module ----------
# Not Fomantic (a `.ui.slider` is as wide as its container): the width a slider asks for where
# a form hands a widget only its size hint, and the least it can be squeezed to.
SLIDER_WIDTH_EM = 18
SLIDER_MIN_WIDTH_EM = 8

# -- form.css: .ui.form .field ------------------------------------------------------------------
FIELD_MARGIN_EM = 1.0                    # .ui.form .field { margin: 0 0 1em }
FIELD_LABEL_GAP_REM = 0.28571429         # .field > label { margin: 0 0 .28571429rem }
FOCUS_FADE_MS = 100                      # transition: color .1s ease, border-color .1s ease
FOLD_CHEVRON_MS = 100                    # accordion.css, .title .dropdown.icon: transition: transform .1s
# .ui.form .field.error input / textarea / .ui.dropdown
ERROR_BACKGROUND = '#FFF6F6'
ERROR_BORDER = '#E0B4B4'
ERROR_TEXT = '#9F3A38'
# .ui.form .field.error .ui.dropdown .menu .item:hover: the menu entry that deletes (#327)
ERROR_ITEM_HOVER_BACKGROUND = '#FBE7E7'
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

# -- header.css: .ui.dividing.header (#16 F7: drawn by fomantic-qt's Header) ----------------------
# `.ui.header` { margin: calc(2rem - .14285714em) 0 1rem } at the header's font size 1.28571429rem:
# the margin belongs to the container, fomantic-qt's Header is the border box only, so
# ui/widgets/header.py lays it out. (top, bottom) in rem.
DIVIDING_HEADER_MARGIN_REM = (2 - 0.14285714 * 1.28571429, 1.0)

# -- site.variables: @mutedTextColor (the help line under a field) -------------------------------
HINT_TEXT = 'rgba(0, 0, 0, 0.6)'

# -- table.css: .ui.selectable.table tbody tr:hover ---------------------------------------------
ROW_HOVER = 'rgba(0, 0, 0, 0.05)'
ROW_HOVER_TEXT = TEXT_STRONG
# table.css: .ui.table tr.active (and `.ui.selectable.table tr.active:hover`, the same values): the
# row that is open, apart from the hover highlight (#122: the open transcript of the 逐字稿 list)
ROW_ACTIVE = '#E0E0E0'
ROW_ACTIVE_TEXT = 'rgba(0, 0, 0, 0.87)'
# .ui.table thead th { background: #F9FAFB }
TABLE_HEADER_BACKGROUND = '#F9FAFB'

# -- popup.css: .ui.popup (tooltips) ------------------------------------------------------------
POPUP_BACKGROUND = '#FFFFFF'
POPUP_BORDER = '#D4D4D5'
POPUP_TEXT = TEXT
POPUP_PADDING_EM = (0.833, 1.0)
POPUP_MAX_WIDTH_PX = 250                 # at 1rem = 14 px; scaled like every other length

# ===============================================================================================
# The groups below come from Fomantic-UI 2.9.4 (MIT), the maintained fork of Semantic UI; their
# values are read from fomantic-ui/src/themes/default/*.variables and dist/components/*.css.
# Where a value also exists in Semantic UI 2.5.0 above, the two agree.
# ===============================================================================================

# -- globals/site.variables: "Scroll Bars" (@useCustomScrollbars) --------------------------------
# CSS px, i.e. Qt logical px: like border widths and radii these are not em-relative.
SCROLLBAR_WIDTH_PX = 10                  # @customScrollbarWidth / @customScrollbarHeight
SCROLLBAR_TRACK = 'rgba(0, 0, 0, 0.1)'   # @trackBackground
SCROLLBAR_TRACK_RADIUS_PX = 0            # @trackBorderRadius
SCROLLBAR_THUMB = 'rgba(0, 0, 0, 0.25)'  # @thumbBackground
SCROLLBAR_THUMB_RADIUS_PX = 5            # @thumbBorderRadius
SCROLLBAR_THUMB_INACTIVE = 'rgba(0, 0, 0, 0.15)'      # @thumbInactiveBackground (window-inactive)
SCROLLBAR_THUMB_HOVER = 'rgba(128, 135, 139, 0.8)'    # @thumbHoverBackground
SCROLLBAR_FADE_MS = 200                  # @thumbTransition: color 0.2s ease
# Not a Fomantic value: browsers keep a thumb grabbable at any page length, Qt needs a minimum.
SCROLLBAR_THUMB_MIN_EM = 2.5

# -- popup.css: [data-tooltip]::after (the tooltip) ---------------------------------------------
# padding: @tooltipPadding = @verticalPadding @horizontalPadding = 0.833em 1em (same as
# POPUP_PADDING_EM); font-size: 1rem, i.e. the base font.
TOOLTIP_PADDING_EM = POPUP_PADDING_EM

# -- label.css .ui.label; input.css .ui.labeled.input > .label; form.css .field.error .ui.label --
LABEL_BACKGROUND = '#E8E8E8'
LABEL_TEXT = 'rgba(0, 0, 0, 0.6)'
LABEL_PADDING_EM = (0.5833, 0.833)
# .ui.labeled.input > .label:not(.corner) { padding-top/bottom: .78571429em; font-size: 1em }
LABELED_INPUT_LABEL_PADDING_EM = (0.78571429, 0.833)
LABEL_ERROR_BACKGROUND = '#ECD1D1'       # .ui.form .field.error .ui.label
LABEL_ERROR_TEXT = ERROR_TEXT            # .ui.ui.form .field.error .ui.label:not(.corner)
LABEL_ERROR_BORDER = ERROR_BORDER        # .ui.right.labeled.input.error > input + .ui.label
# .ui.basic.label (the keycap chip): white, 1px rgba(34,36,38,.15), text rgba(0,0,0,.87)
BASIC_LABEL_BACKGROUND = '#FFFFFF'
BASIC_LABEL_BORDER = 'rgba(34, 36, 38, 0.15)'
BASIC_LABEL_TEXT = TEXT
LABEL_GAP_EM = 0.14285714                # .ui.label { margin: 0 .14285714em }
LABELS_GAP_EM = 0.5                      # .ui.labels > .label { margin: 0 .5em .5em 0 }
ACTION_GAP_EM = LABELS_GAP_EM * 2        # the gap between a control and the action button beside it
LABEL_DELETE_FONT_EM = 0.92857143       # .ui.label > .delete.icon { font-size }
LABEL_DELETE_OPACITY = 0.5               # ... opacity .5; :hover opacity 1
LABEL_DELETE_GAP_EM = 0.5                # .ui.label:not(.icon) > .delete.icon { margin-left }
# A key of a chord: `.ui.small.basic.label` (white, 1px border, padding .5833em .833em,
# bold, line-height 1; small = .78571429rem) with the button's darker bottom edge; the "+"
# between keys is @lightTextColor (site.variables). Shared by the settings window's
# activation keys and the correction popup's shortcut table.
KEYCAP_FONT_EM = 0.78571429
KEYCAP_PADDING_EM = (0.5833, 0.833)
KEYCAP_GAP_EM = 0.25                     # between a key and the "+" (WhisperWriter's choice)
LIGHT_TEXT = 'rgba(0, 0, 0, 0.4)'

# -- progress.css: what the program's own painted bars still take (the bars of the windows are
# fomantic-qt's: the tiny one is `ui/widgets/tiny_progress.py`, the labelled one `labelled_progress.py`)
PROGRESS_TRACK = 'rgba(0, 0, 0, 0.1)'
PROGRESS_RADIUS_PX = 4                   # 0.28571429rem
# The weight of every progress text: the label and the percentage in the bar. Fomantic's is `bold`
# (`@labelFontWeight`, `@progressFontWeight`); the maintainer chose regular (2026-12-20).
# `theme.configure_fomantic` passes it to fomantic-qt's variables of the same names.
PROGRESS_FONT_WEIGHT = 'normal'
# `.ui.tiny.progress`: font-size @tiny (12/14 rem), `.bar { height: @tinyBarHeight }` (progress.variables
# 0.5em); its bar holds no text, so `.bar:not(:empty)`'s 2.5em minimum does not apply
PROGRESS_TINY_FONT_EM = 0.85714286
PROGRESS_TINY_BAR_HEIGHT_EM = 0.5
# `.ui.small.progress`: font-size @small (13/14 rem), `.bar { height: 1em }` (progress.css:609-614);
# the ratio bar of the correction page (#105) is this size, its segments hold no text
PROGRESS_SMALL_FONT_EM = 0.92857143
PROGRESS_SMALL_BAR_HEIGHT_EM = 1.0
# Fomantic's progress is as wide as its container; a table cell hands a widget only its size
# hint, so a tiny one asks for this width (em of its own font): WhisperWriter's own choice
PROGRESS_TINY_WIDTH_EM = 9
PROGRESS_FILL_MS = 100                   # transition: width .1s ease

# -- modal.css, what a message's actions still take from it (the modal itself is fomantic-qt's)
MODAL_ACTION_GAP_EM = 0.75               # .ui.modal .actions > .button { margin-left: .75em }

# -- loader.css: the words of a .ui.text.loader inside a dimmer (rc.5 item 23, Fomantic 2.9.4);
# the ring is fomantic-qt's (`ui/widgets/loader.py`)
LOADER_TEXT_GAP_EM = 0.78571429          # .ui.text.loader padding-top 3.07142857rem minus the 2.28571429rem ring
LOADER_TEXT = 'rgba(0, 0, 0, 0.87)'                         # .ui.inverted.dimmer > .ui.loader
LOADER_TEXT_ON_DARK = 'rgba(255, 255, 255, 0.9)'            # .ui.dimmer > .ui.loader


# -- site.variables: the named colours (@red, @orange, @green, @grey, @blue), as used by
# .ui.<colour>.label / .button in label.css and button.css ------------------------------------
RED = '#DB2828'
ORANGE = '#F2711C'
GREEN = '#21BA45'
GREY = '#767676'
BLUE = '#2185D0'

# -- rc.4 wave D: tokens tracks B and C defined in their modules, moved here ---------------------
# table.css `.ui.table thead th` background: the light grey behind white content
# (correction popup body; replaced the old #fafafa)
BODY_BACKGROUND = '#F9FAFB'
# segment.css `.ui.secondary.segment`: the read-only "last submitted" box
READONLY_BACKGROUND = '#F3F4F5'
READONLY_TEXT = 'rgba(0, 0, 0, 0.6)'
# The correction panel's diff blocks (#106): WhisperNib's own, Fomantic has no diff style. GitHub's
# word-level diff colours in its light theme, as the maintainer named them in #106 (red `#FFCECB`,
# green `#ABF2BC`): the top box marks what the correction removed, the bottom box what it added.
DIFF_DELETED_BACKGROUND = '#FFCECB'
DIFF_INSERTED_BACKGROUND = '#ABF2BC'
# table.css `.ui.table tr td { border-top: 1px solid rgba(34,36,38,.1) }`: a table row divider
TABLE_ROW_BORDER = 'rgba(34, 36, 38, 0.1)'
# table.css `.ui.compact.table td` padding .5em .7em
CELL_PADDING_EM = (0.5, 0.7)
# table.css `.ui.table thead th` padding .92857143em .78571429em, its sides narrowed by
# `.ui.compact.table th { padding-left/right: .7em }`
TABLE_HEADER_PADDING_EM = (0.92857143, 0.7)
# A child row's indent in the first column (a process under its total): Fomantic's table has no
# tree, so this is WhisperWriter's own choice, one level
TABLE_INDENT_EM = 1.5
# table.css `.ui.striped.table > tr:nth-child(2n)` background
TABLE_STRIPE = 'rgba(0, 0, 50, 0.02)'
# The waveform's unplayed bars: Fomantic's custom scrollbar thumb (@thumbBackground,
# site.variables), the neutral "filled but inactive" grey; = SCROLLBAR_THUMB.
WAVE_UNPLAYED = SCROLLBAR_THUMB
# Waveform bars, gaps and playhead in px at the 14 px rem (scaled): WhisperWriter's own choice,
# not Semantic values.
WAVE_BAR_PX = 2
WAVE_GAP_PX = 1
WAVE_PLAYHEAD_PX = 1
# Recording indicator (a painted `ui label`):
EMPTY_CIRCLE_EM = 0.5                    # label.css `.ui.empty.circular.label` (@emptyCircleSize)
FIELD_BAR_EM = 0.25                      # the unapplied-change bar at a field's left edge (our own)
LABEL_ICON_GAP_EM = 0.75                # label.css `.ui.label > .icon { margin: 0 .75em 0 0 }`
ABSOLUTE_RADIUS_PX = 4                   # site.variables @absoluteBorderRadius, at the 14 px rem
BADGE_MARGIN_EM = 12 / 14                # below the screen's top edge; ours (the old 12 px)
# The floating label follows the height of its screen (#253, ui/label_scale.py): its sizes above
# were chosen on a 2560x1440 screen at 100 %, so that height is a factor of 1. The factor never
# goes below LABEL_SCALE_MIN: the label's text is twice the base font (rec_indicator.FONT_SCALE),
# so a half is the base font itself, the size of every other text of the program.
LABEL_SCALE_REFERENCE_PX = 1440          # logical px
LABEL_SCALE_MIN = 0.5
# The cards that choose the label's style (#255, ui/style_cards.py), ours, from the maintainer's
# draft: a picture of the label on a plain ground, segment.css `.ui.secondary.segment` (his choice of
# 2026-12-23; the grey blue before it was no colour of the theme).
STYLE_PICTURE_BACKGROUND = READONLY_BACKGROUND
STYLE_PICTURE_HEIGHT_EM = 9
STYLE_CARD_PADDING_EM = 0.7
STYLE_CARD_GAP_EM = 0.8
STYLE_CARD_MIN_WIDTH_EM = 11
# Placing the label by hand (#254, ui/label_sample.py, ui/label_editor.py), WhisperNib's own:
EDGE_GRAB_EM = 0.6                       # of the box's font: this near to its side, the side is dragged
SNAP_PX = 8                              # logical px: this near to a side or the middle, it goes there
KEY_STEP_PX = 1                          # an arrow key ...
KEY_LONG_STEP_PX = 10                    # ... and with Shift
EDITOR_GAP_EM = 1.0                      # kept free between the toolbar and the samples
# Inside the toolbar, and to the edge of the screen. Less than a segment's 1em: on a screen 540 px high
# the samples leave hardly more than the toolbar's height.
EDITOR_PADDING_EM = 0.6
# Transcribing: the logo glyph engraved in Semantic's @lightTextColor (= LIGHT_TEXT)
ENGRAVE_INK = LIGHT_TEXT
# The floating label's progress bar is carved into the label like the logo (0.3.0 #60, user
# 2026-12-10): a groove lit from above, its colours the LOGO's, not Fomantic's. They are the
# logo's own constants (icons.LOGO_FLOOR / LOGO_SHADOW / LOGO_HIGHLIGHT, which
# tests/test_logo_banner.py holds to assets/logo/make_logo.py), imported rather than copied, so a
# new logo colour reaches the bar by itself. Windows keep Fomantic's `ui progress`
# (fomantic-qt's bars, PROGRESS_TRACK above); only the floating label takes this.
PROGRESS_GROOVE_FLOOR = _icons.LOGO_FLOOR            # the filled part's floor (colours "2c")
PROGRESS_GROOVE_WALL = _icons.LOGO_SHADOW            # the groove's upper inner wall
PROGRESS_GROOVE_RIM = _icons.LOGO_HIGHLIGHT          # the lit rim below it (white)
PROGRESS_GROOVE_TRACK_INK = ENGRAVE_INK              # the unfilled track: the label's engraved grey
# The big logo at the top of the 狀態 and 診斷 pages (rc.6 item 4): 96 logical px at the base font
# of the reference screen, 13 pt = 17 px at 96 dpi, kept as em so it follows the font like every
# length. WhisperWriter's own choice (Fomantic has no such thing).
LOGO_REFERENCE_BASE_PX = 17
LOGO_SIZE_EM = 96 / LOGO_REFERENCE_BASE_PX
# Duration scale: WhisperWriter's own, for animations Fomantic does not define (rc.5 item 18).
# A duration that a Fomantic CSS rule defines (FOCUS_FADE_MS, SCROLLBAR_FADE_MS, ...; the toggle's slide is fomantic-qt's) is copied
# one-to-one from that rule and is not on this scale.
DURATION_FAST_MS = 300
DURATION_BASE_MS = 600
DURATION_SLOW_MS = 1200
DURATION_EXTRA_SLOW_MS = 2400
# How long the floating label's progress, the bar and the ring, glides to a new value (#297). Not
# Fomantic's PROGRESS_FILL_MS: the engine reports a quarter of the bar at a time, seconds apart.
PROGRESS_GLIDE_MS = DURATION_BASE_MS
# How long the correction panel waits after the last keystroke before it compares the two boxes
# again (#106). WhisperNib's own, not an animation: the scale's smallest step.
DIFF_DEBOUNCE_MS = DURATION_FAST_MS
# CSS easing keywords as the cubic-bezier(x1, y1, x2, y2) control points they stand for (the
# curve runs from (0, 0) to (1, 1)); motion.cubic_bezier_curve() turns one into a QEasingCurve.
# Qt's built-in polynomial in-out types are NOT these curves (they differ by up to ~0.1 of the
# range), and a source scan (tests/test_easing.py) forbids them as literals.
#   EASE_IN_OUT  the CSS `ease-in-out` keyword. The curve of every animation, WhisperNib's own (the
#                label morph, the logo spin) and since 2026-12-24 Fomantic's too (toggle, popup,
#                modal, scrollbar, form focus: `theme.configure_fomantic`), unless one is specified
#                otherwise.
#   EASE         the CSS `ease` keyword, Fomantic's own. Only for a bar that follows real progress
#                (`progress.width`, `rec_indicator.PROGRESS_EASING`).
#   EASE_OUT     `cubic-bezier(0, 0, 0.58, 1)`, the CSS `ease-out` shape: the live waveform's fall.
EASE_IN_OUT = (0.42, 0.0, 0.58, 1.0)
EASE = (0.25, 0.1, 0.25, 1.0)
EASE_OUT = (0.0, 0.0, 0.58, 1.0)
# The menu's highlight gliding to the chosen page (#147) and a page scrolled by the program after a
# click, to the transcript it opened (#146). WhisperNib's own, Fomantic has neither: steps of the
# duration scale with EASE_IN_OUT. The highlight crosses a few entries beside the pointer, so it
# takes the fast step; the page travels most of its height, which the fast step would turn back
# into a jump.
VTAB_GLIDE_MS = DURATION_FAST_MS
SCROLL_GLIDE_MS = DURATION_BASE_MS
# A deleted row of the correction list slides out and the gap closes (#346), with EASE_IN_OUT.
# WhisperNib's own, and shorter than the scale's fast step (the maintainer: about 200 ms): it comes
# after each deletion and must not hold anybody up. The other is the longest wait for the question
# box to fade out before it (Fomantic's modal takes 500 ms).
ROW_LEAVE_MS = 200
ROW_LEAVE_WAIT_MS = 1000
# How long a failure's toast stays up (#69, 0.3.0): WhisperNib's own. Fomantic's default
# `displayTime` is 3000 ms, enough for a word and not for a reason and a link to read; hovering
# the toast still pauses it (the module's `pauseOnHover`). 8 s, the time a sentence takes.
TOAST_DISPLAY_MS = 8000
# The status page logo's easter egg (#75): a click spins the pen nib one turn about the
# vertical axis through its own centre. WhisperWriter's own, Fomantic has no such thing; one step of the duration scale.
LOGO_SPIN_MS = DURATION_SLOW_MS
# The logo's light turning to the lamp's new side while the window moves (#273), with EASE_IN_OUT.
# WhisperNib's own: the fast step, because it answers a hand that is still moving the window.
LOGO_LIGHT_MS = DURATION_FAST_MS
# WhisperWriter values (Fomantic has no label pulse / see-through label):
PULSE_MS = DURATION_EXTRA_SLOW_MS        # one breath; was 1600, the user found it too fast
PULSE_MIN_OPACITY = 0.35
# The label's BACKGROUND opacity is the setting `misc.status_opacity` (#10, user 2026-12-09), in
# percent, 1 to 100; text, icon and waveform stay opaque. This is its default, the look the
# label always had (was BADGE_BACKGROUND_OPACITY = 0.8); config_models declares the same 80.
BADGE_BACKGROUND_OPACITY_DEFAULT_PCT = 80
# While the pointer is over the floating label, the WHOLE label (fill, text, icon, waveform) fades
# to this opacity so what lies under it can be read (#11, user 2026-12-09); it fades over
# DURATION_FAST_MS with EASE_IN_OUT and back when the pointer leaves. WhisperNib's own: Fomantic
# has no such thing. A label whose background opacity is already below this does not fade.
LABEL_HOVER_OPACITY = 0.25
# The live waveform after REC (rc.5 item 24), in em of the badge's own font: WhisperWriter's
# own choice, Fomantic has no such thing. Bar and gap are one peak's width (one 30 ms frame);
# the inset is the clear space above and below the bars, so they use more height than the text.
REC_WAVE_BAR_EM = 0.05
REC_WAVE_GAP_EM = 0.03
REC_WAVE_INSET_EM = 0.25
# The streaming partial text after the waveform (#66 option B, M0): the label's own text colour
# at this opacity, so it reads as tentative ("grey") on any label colour. WhisperNib's own, like
# PULSE_MIN_OPACITY; Fomantic has no such thing. At most PARTIAL_MAX_CHARS of the newest text show.
PARTIAL_TEXT_OPACITY = 0.6
PARTIAL_MAX_CHARS = 16
# What a continuous session has said so far (#75) is drawn in a transcript box of its own beside
# the REC label (#89), wrapped to the screen's width; only the newest SESSION_TEXT_MAX_LINES lines
# show (WhisperNib's own choice). The box is the default `ui label` (LABEL_BACKGROUND at the
# opacity setting, LABEL_PADDING_EM, the label's grey text) and touches the REC label with no gap
# (#93). While it is shown, REC's shared edge fades from the box colour into REC's red along a
# drifting, water-like edge (#192, below; #93 made it a straight fade over 25 % of REC's height,
# which the maintainer asked for after trying 12 %, 2026-12-13).
SESSION_TEXT_MAX_LINES = 5
TRANSCRIPT_BOX_TEXT = LABEL_TEXT
# The water-like edge between the transcript box and REC (#192, maintainer 2026-12-20, variant E of
# the prototypes; WhisperNib's own, Fomantic has no such thing). Per column x of REC's shared edge,
# d is the distance from that edge; the box colour covers d = 0 completely (no seam against the
# box), is half mixed with REC's red at the boundary b(x, t), and has gone into REC's red RUNON
# past it:  alpha(d) = 1 - smoothstep((d / (b + s)) ** p),  p = ln 2 / ln((b + s) / b)
# (alpha(0) = 1, alpha(b) = 1/2, alpha(b + s) = 0: one-sided, so the box colour never thins at the
# shared edge). Every length is a fraction of REC's height, so the edge scales with the font like
# the rest of the label.
# - BAND: the strip the boundary lives in, its mean at the band's centre. 25 %, the height of the
#   straight fade of #93 (22 px on the 87 px label measured offscreen).
# - SWING: the boundary's peak-to-peak travel as a fraction of the BAND: 50 %, i.e. +-25 % of the
#   band around its centre, so the boundary never leaves the band and b stays above 0.
# - RUNON: how far the fade runs on past the boundary before it is REC's red. The maintainer wanted
#   the late, wide ending of prototype C, whose transition was 26.4 px across; E takes 1.5 times
#   its half, 19.8 px on the 87 px label, that is 19.8 / 87 of REC's height.
WATER_BAND_FRACTION = 0.25
WATER_SWING_FRACTION = 0.5
WATER_RUNON_FRACTION = 19.8 / 87
# The boundary is the mean of three sines of x and t, sin(2 pi (x / (w L) - t / T) + phi), L being
# the label's width. The wavelengths w are fractions of that width and incommensurate (1 : 0.6 :
# 0.37); the periods T are the maintainer's 6 / 8.5 / 11 s (the second is negative: that wave
# travels the other way, so the pattern does not just slide); 6 to 11 s is the slow, water-like pace
# he asked for. The phases are fixed (the first three draws of the prototype's seed 1921, rounded),
# so the edge looks the same on every start.
WATER_WAVELENGTHS = (1.0, 0.6, 0.37)
WATER_PERIODS_S = (6.0, -8.5, 11.0)
WATER_PHASES = (3.909, 0.065, 1.040)
# How many frames of the edge a second are drawn: 10, every third tick of the label's 30 Hz repaint
# timer. At the periods of 6 to 11 s the boundary travels at most about 4 px a second (a swing of a
# few pixels on the 87 px label), so about 0.4 px between two frames, below what the eye separates
# in a slow drift, and a frame costs a repaint of the band; WhisperNib's own choice (the lowest rate
# that still looks smooth).
WATER_FPS = 10
# The typing effect of the transcript box (#89 follow-up): new text appears one user-perceived
# character at a time. TYPING_CHAR_MS is WhisperNib's own choice: the maintainer asked for 50 or 100 ms
# (2026-12-13, 50 was the first choice), tried 50 and then 30, and chose 20 ms on 2026-12-14 after using
# it. 20 ms types a 40-character segment in 0.8 s, before the next segment usually arrives.
# When more characters are waiting than can be typed at that speed within TYPING_CATCH_UP_MS, the
# step shortens so the backlog is typed in TYPING_CATCH_UP_MS (the box never lags far behind speech).
# The default of the setting misc.transcript_typing_ms (0 = no typing effect); RecIndicator hands the
# setting's value to the box.
TYPING_CHAR_MS = 20
TYPING_CATCH_UP_MS = DURATION_BASE_MS
# The live preview beside misc.transcript_typing_ms (settings window, maintainer request 2026-12-14):
# a complete sample stays this long before the next one starts from empty. WhisperNib's own choice;
# the maintainer asked for 3 to 5 seconds.
TYPING_PREVIEW_PAUSE_MS = 3000
# The spinner after the transcript box's last character while a segment is being recognised (#108,
# maintainer 2026-12-14): the logo's engraved glyph whose pen nib makes the status page logo's turn
# (LOGO_SPIN_MS, EASE_IN_OUT) and then rests LOGO_SPIN_PAUSE_MS before the next turn, for as long as
# a segment is in flight. WhisperNib's own, like the rest of the logo's spin: LOGO_SPIN_PAUSE_MS is
# the duration scale's smallest step; TRANSCRIPT_SPINNER_GAP_EM is the gap between the last
# character and the spinner; SPINNER_FRAME_MS is how often the turn repaints (about 60 a second,
# only while the spinner is shown).
LOGO_SPIN_PAUSE_MS = DURATION_FAST_MS
TRANSCRIPT_SPINNER_GAP_EM = 0.25
SPINNER_FRAME_MS = 16

# -- button.css: .ui.button:disabled { opacity: .45 } on a primary button ------------------------
# Qt has no widget opacity in a stylesheet, so the look is precomputed: PRIMARY (#2185D0) at
# .45 over the white page = #9BC8EA; the white text stays white.
PRIMARY_DISABLED = '#9BC8EA'
PRIMARY_DISABLED_TEXT = '#FFFFFF'
DISABLED_BUTTON_OPACITY = 0.45

# -- button.css: .ui.red.button (#103, the 刪除 button of the transcripts page) ------------------
# `.ui.red.button` is RED (#DB2828) with white text; :hover #d01919, :focus #ca1010, :active
# #b21e1e. Disabled is `opacity: .45`, precomputed like PRIMARY_DISABLED: RED at .45 over white.
RED_HOVER = '#d01919'
RED_FOCUS = '#ca1010'
RED_ACTIVE = '#b21e1e'
RED_DISABLED = '#EF9E9E'

# -- the colour swatches of the export toolbox (#103): Fomantic has no swatch, WhisperNib's own --
SWATCH_EM = 1.7                          # one swatch's side, about a button's height
SWATCH_GAP_EM = 0.4                      # between two swatches
SWATCH_RING_EM = 0.18                    # the selected swatch's ring (PRIMARY)

# -- the subtitle preview of the export toolbox (#103): a picture standing for the video --------
# The frame is Fomantic's @grey (a mid tone, so that a black background box and white text both
# show); the sample line is 1.3em at the medium size and follows the three sizes' ratio.
PREVIEW_FRAME = GREY
PREVIEW_HEIGHT_EM = 6.5
PREVIEW_TEXT_EM = 1.3

# -- the drop zone of the transcripts page (#98) -------------------------------------------------
# A `ui placeholder segment` (BODY_BACKGROUND, the segment border) in a dashed border; its icon is
# the `ui icon header`'s 3em icon over a .5em gap (header.css `.ui.icon.header .icon`), the slim
# strip one line with a 1.5em icon.
DROP_ZONE_ICON_EM = 3.0
DROP_ZONE_ICON_GAP_EM = 0.5
DROP_ZONE_STRIP_ICON_EM = 1.5
DROP_ZONE_BORDER_EM = 0.12               # the dashed / solid border's width

# -- the main window (#374) ----------------------------------------------------------------------
# Its smallest width is the form's plus the column of tabs plus this room, about 60 px at the base
# font, which the list of the transcripts page gives to the file names (the maintainer's choice by
# eye, 2026-12-25). WhisperNib's own; a screen too narrow for it goes without.
MAIN_WINDOW_ROOM_EM = 3.5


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
