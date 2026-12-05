# UI theme: Semantic UI on Qt stylesheets

Since 0.2.0 every window uses one application-wide theme, `src/ui/theme.py`, applied by
`apply_theme(app)` right after the `QApplication` is created in `src/main.py`. It translates
Semantic UI's button, tabular menu, input, dropdown and checkbox components into one Qt
stylesheet, and sets one base font size for the whole application.

Since 0.2.0-rc.3 the tokens, the stylesheet and the generic components (toggle, button group,
list editor, textarea, number inputs, dropdowns, form field, error prompt, focus fade, tooltip
text) live in the self-contained package **`src/semantic_qt/`** (Apache-2.0, PySide6 + stdlib
only, see its `README.md`), meant to be extracted later as a Semantic UI component library for
PySide6. `ui/theme.py` re-exports its tokens and adds WhisperWriter's own choices: the base font,
the larger field label, the tray menu font, and the bundled images.

All values come from **semantic-ui-css 2.5.0** (MIT, see `LICENSING.md`):
`https://cdn.jsdelivr.net/npm/semantic-ui-css@2.5.0/components/{site,button,menu,tab,segment,input,form,dropdown,checkbox,table,popup,label}.css`.
Nothing here is an invented palette; where Qt cannot express the CSS, the deviation is
listed below.

## Font

| Token | Value | Why |
|---|---|---|
| `BASE_FONT_PT` | 13 pt | The size the correction popup has used since 2026-10-23, at the user's request. The settings window used Qt's default (~9-10 pt) and now matches the popup. |

- Qt 6 reports logical DPI 96 where Qt 5 reported ~107 on the user's X display, so the same
  point size renders ~10 % smaller than under Qt 5. The size is a point size, so Windows
  display scaling (Qt 6 high-DPI, automatic) still applies on top.
- The correction popup keeps setting its own fonts, but its `FONT_POINT_SIZE` is now
  `theme.BASE_FONT_PT`: the same absolute size, so nothing is scaled twice.
- Semantic uses Lato; we keep the system font (Lato has no CJK glyphs).
- Semantic sizes everything against `html { font-size: 14px }`. Its `em` and `rem`
  lengths (paddings, the 17 px checkbox) are converted against our base font's pixel size
  (`QFontInfo(font).pixelSize()`, 17 px at 13 pt / 96 DPI), so the proportions stay
  Semantic's. Border widths and radii stay in fixed pixels, as in Semantic.

## Values

| Component | Token(s) | Value | Semantic UI rule |
|---|---|---|---|
| text | `TEXT` / `TEXT_STRONG` | `rgba(0,0,0,.87)` / `rgba(0,0,0,.95)` | `site.css body`; `:focus`/`.active` states |
| page / segment background | `PAGE_BACKGROUND` | `#FFFFFF` | `site.css body`, `.ui.segment` |
| selection | `SELECTION_BACKGROUND` | `#CCE2FF` | `site.css ::selection` |
| link | `LINK` | `#4183C4` | `site.css a` (palette `Link`, e.g. the updater dialog) |
| button | `BUTTON_BACKGROUND` / `BUTTON_TEXT` | `#E0E1E2` / `rgba(0,0,0,.6)` | `.ui.button` |
| button hover, focus | `BUTTON_HOVER` / `BUTTON_TEXT_HOVER` | `#CACBCD` / `rgba(0,0,0,.8)` | `.ui.button:hover`, `:focus` |
| button pressed | `BUTTON_ACTIVE` / `BUTTON_TEXT_ACTIVE` | `#BABBBC` / `rgba(0,0,0,.9)` | `.ui.button:active` |
| primary | `PRIMARY` / hover / focus / active | `#2185D0` / `#1678c2` / `#0d71bb` / `#1a69a4`, text `#FFFFFF` | `.ui.primary.button` |
| secondary | `SECONDARY` / hover / focus / active | `#1B1C1D` / `#27292a` / `#2e3032` / `#343637`, text `#FFFFFF` | `.ui.secondary.button` |
| button bottom edge | `BUTTON_EDGE`, `BUTTON_EDGE_PX` | `rgba(34,36,38,.15)`, 2 px | colour of `.ui.button`'s second inset `box-shadow` (see below) |
| button padding | `BUTTON_PADDING_EM` | `.78571429em 1.5em` | `.ui.button` |
| icon button padding | `ICON_BUTTON_PADDING_EM` | `.78571429em` | `.ui.icon.button` (the popup's ▶) |
| button weight, radius | | bold, 4 px | `.ui.button` (`0.28571429rem`) |
| input border | `BORDER` | `1px solid rgba(34,36,38,.15)` | `.ui.input > input`, `.ui.form input`, `.ui.selection.dropdown` |
| input focus | `FOCUS_INPUT` | `#85B7D9` | `.ui.input > input:focus` |
| input padding | `INPUT_PADDING_EM` | `.67857143em 1em` | `.ui.input > input` |
| placeholder | `PLACEHOLDER_RGBA` | `rgba(191,191,191,.87)` | `.ui.form ::placeholder` (set on the palette: a stylesheet cannot colour placeholder text) |
| dropdown padding, min width | `DROPDOWN_PADDING_EM`, `DROPDOWN_MIN_WIDTH_EM` | `.78571429em 2.1em .78571429em 1em`, 14em | `.ui.selection.dropdown` |
| dropdown hover / open | `BORDER_HOVER` / `FOCUS_DROPDOWN` | `rgba(34,36,38,.35)` / `#96C8DA` | `.ui.selection.dropdown:hover`, `.active` |
| dropdown items | `DROPDOWN_ITEM_PADDING_REM`, `DROPDOWN_ITEM_DIVIDER`, `ITEM_HOVER` | `.78571429rem 1.14285714rem`, `#FAFAFA` top border, `rgba(0,0,0,.05)` | `.ui.selection.dropdown .menu > .item`, `.ui.dropdown .menu > .item:hover` |
| dropdown arrow | `CARET_IMAGE` | caret-down, `rgba(0,0,0,.87)` at opacity .8 | `.ui.dropdown > .dropdown.icon:before { content: '\f0d7' }` |
| checkbox box | `CHECKBOX_BOX_PX`, `CHECKBOX_RADIUS_PX` | 17 px at 14 px, `1px solid #D4D4D5`, 3 px, white | `.ui.checkbox label:before` (`0.21428571rem`) |
| checkbox hover / checked / focus | | `rgba(34,36,38,.35)` / `rgba(34,36,38,.35)` / `#96C8DA` | `label:hover::before`, `input:checked ~ label:before`, `input:focus ~ label:before` |
| checkmark | `CHECKMARK_IMAGE` | tick, `rgba(0,0,0,.95)` | `input:checked ~ label:after { content: '\e800' }` |
| checkbox label gap | `CHECKBOX_LABEL_GAP_EM` | `1.85714em` minus the box | `.ui.checkbox label { padding-left: 1.85714em }` |
| tab item | `TAB_PADDING_EM` | `.92857143em 1.42857143em`, transparent, `1px solid transparent` | `.ui.tabular.menu .item` |
| active tab | | white, `1px solid #D4D4D5`, no bottom border, bold, radius `4px 4px 0 0` | `.ui.tabular.menu .active.item` |
| tab pane | `BORDER_SEGMENT` | white, `1px solid #D4D4D5`, radius `0 0 4px 4px` | `.ui.attached.segment`, `.ui.bottom.attached.segment` |
| disabled text | `DISABLED_TEXT` | `rgba(0,0,0,.27)` | `.ui.button:disabled { opacity: .45 }` applied to `.6` text |
| field label | `LABEL_FONT_PT` (theme) | base + 1 pt, bold | `.ui.form .field > label` is bold at `.92857143em`; the larger size is the user's choice (2026-12-05) |
| field spacing | `FIELD_LABEL_GAP_REM`, `FIELD_MARGIN_EM` | `.28571429rem`, `1em` | `.ui.form .field > label { margin-bottom }`, `.ui.form .field { margin-bottom }` |
| minimum row height | `row_min_height()` (theme) | line spacing + 2 × `.67857143em` + 2 px | the height of a single-line `.ui.input` at `BASE_FONT_PT`; every field's control area is at least this tall |
| row hover | `ROW_HOVER` / `ROW_HOVER_TEXT` | `rgba(0,0,0,.05)` / `rgba(0,0,0,.95)` | `table.css .ui.selectable.table tbody tr:hover` (settings fields, list editor rows, popup history) |
| toggle track | `TOGGLE_TRACK_REM`, `TOGGLE_TRACK_OFF` / `_HOVER` / `_ON` / `_ON_FOCUS` | `3.5rem × 1.5rem`, `rgba(0,0,0,.05)` / `rgba(0,0,0,.15)` / `#2185D0` / `#0d71bb` | `checkbox.css .ui.toggle.checkbox label:before`, `:hover`, `:focus`, `:checked`, `:focus:checked` |
| toggle knob | `TOGGLE_KNOB_REM`, `TOGGLE_KNOB_ON_LEFT_REM`, `TOGGLE_SLIDE_MS` | `1.5rem`, white, left `-0.05rem` → `2.15rem`, `.3s ease` | `.ui.toggle.checkbox label:after` |
| toggle label | `TOGGLE_LABEL_PADDING_REM` | `4.5rem` from the left edge | `.ui.toggle.checkbox label { padding-left: 4.5rem }` |
| button group | `GROUP_POSITION` property | inner corners square, no gap | `button.css .ui.buttons .button:first-child / :last-child` |
| textarea | `TEXTAREA_PADDING_EM`, `TEXTAREA_LINE_HEIGHT` | `.78571429em 1em`, `1.2857` | `form.css .ui.form textarea` (only widgets with `semanticRole="textarea"`) |
| focus fade | `FOCUS_FADE_MS` | `100 ms` ease | `transition: color .1s ease, border-color .1s ease` (`FocusFade`) |
| error field | `ERROR_BACKGROUND` / `ERROR_BORDER` / `ERROR_TEXT` | `#FFF6F6` / `#E0B4B4` / `#9F3A38` | `form.css .ui.form .field.error input / textarea / .ui.dropdown` |
| error prompt | `PROMPT_*` | white, `1px #E0B4B4`, `#9F3A38`, padding `.5833em .833em`, `.85714286rem` bold, arrow `.6666em` | `form.css .ui.form .field .prompt.label` + `label.css .ui.pointing.label` |
| tooltip | `POPUP_BACKGROUND` / `POPUP_BORDER` / `POPUP_PADDING_EM` / `POPUP_MAX_WIDTH_PX` | white, `1px #D4D4D5`, `.833em 1em`, `250px` at 14 px (scaled) | `popup.css .ui.popup` |
| number step arrows | `CARET_UP_IMAGE` + `CARET_IMAGE` | caret up / down in the dropdown's arrow box | the native arrows of `<input type="number">` inside `.ui.input` |

## Where Qt differs from the CSS

- **Button bottom edge.** Qt stylesheets have no `box-shadow`. Semantic 2.5.0 declares the
  edge as a second inset shadow `0 <offset> 0 0 rgba(34,36,38,.15) inset`, but its default
  theme sets the offset to `0em` (so the stock 2.x button is flat; 1.12.3 has the same 0em).
  As requested, this theme draws that shadow 2 px tall as `border-bottom: 2px solid
  rgba(34,36,38,.15)`. The colour is translucent and a Qt border is painted over the
  background, so on every button colour it reads as a darker shade of that colour, which is
  what the inset shadow would do. Pressed and disabled buttons drop it, as Semantic's
  `:active` / `:disabled` drop the shadow.
- **No opacity.** `.ui.button:disabled { opacity: .45 }` becomes a lighter text colour.
- **Tabs.** `QTabWidget` is drawn as Semantic's `ui top attached tabular menu` followed by a
  `ui bottom attached segment`: of Semantic's tab looks, this is the one that *is* a
  notebook (a row of tabs over a framed page). The pointing and secondary menus have no
  page frame, so a scrolling settings page would float on the window background.
- **Images are PNG.** A stylesheet `url("data:...")` loads nothing in Qt 6.12 (measured),
  and an SVG needs QtSvg, which the Windows build excludes. `tools/make_theme_icons.py`
  draws the tick and the caret at 64 px into `assets/theme-*.png` (already bundled by the
  spec's `assets/*.png`); Qt scales them down, so they stay sharp at 125-200 %.
- **Dropdown list.** Fusion draws a combo box's list with a private delegate that ignores
  item padding; `theme.style_combo_items()` gives the settings window's combo boxes a
  `QStyledItemDelegate`. `combobox-popup: 0` makes the list open below the box and scroll
  past 10 items, as Semantic's menu scrolls past its max-height.
- **Text boxes.** `QPlainTextEdit`, `QTextEdit` and `QListWidget` get the input border,
  radius and focus colour but not Semantic's textarea padding: the correction popup sizes
  its boxes from the font's line height and the padding would clip them.
- **No transitions.** The focus fade (`FocusFade`) and the toggle knob's slide are
  `QVariantAnimation`s; the fade sets a one-property widget stylesheet while animating and
  clears it at rest, so the application stylesheet applies unchanged.
- **Toggle and error prompt are painted.** QSS cannot draw a pill track with a sliding knob or
  a label with a pointing arrow, so `Toggle` (a `QCheckBox`) and `PromptLabel` paint
  themselves from the tokens; a disabled toggle paints at Semantic's `.5` opacity.
- **Tooltips wrap only as rich text.** `popup_text()` puts long help in a fixed-width table cell
  (the popup's max-width), since Qt picks its own width for a rich-text tooltip.
- **Style and colour scheme.** `apply_theme` selects the Fusion style on every platform (the
  native Windows 11 style ignores parts of a stylesheet for tabs and combo boxes) and pins
  the light colour scheme, since Semantic UI is a light theme and a dark Windows setting
  would otherwise put light palette text on white inputs.

## Using it

- A button opts into a variant with `theme.mark(button, theme.PRIMARY_VARIANT)` (or
  `SECONDARY_VARIANT`, `ICON_VARIANT`); an unmarked button is Semantic's grey default.
  Currently primary: settings **Save**, main window **Start**, the updater's **Yes**;
  secondary: main window **Settings**.
- Widgets that set their own stylesheet (the frameless windows' × button, the REC badge,
  the correction popup's frame) still win where their rules conflict with the theme.
- Settings window size: it starts at 700x820 or wider, up to the screen, until every tab
  title fits without scroll arrows (968 px wide on the offscreen test font), and is capped
  by `QScreen.availableGeometry()` as before. `tests/test_theme.py` checks that it fits a
  1280x720 screen with the buttons inside the window.
