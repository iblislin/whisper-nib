# UI theme: Semantic UI on Qt stylesheets

Since 0.2.0 every window uses one application-wide theme, `src/whispernib/ui/theme.py`, applied by
`apply_theme(app)` right after the `QApplication` is created in `src/whispernib/main.py`. It translates
Semantic UI's button, tabular menu, input, dropdown and checkbox components into one Qt
stylesheet, and sets one base font size for the whole application.

Since 0.2.0-rc.3 the generic components (toggle, button group, textarea, number inputs,
dropdowns, form field, error prompt, focus fade) lived in an in-repo package, which #16 replaced
with fomantic-qt one family at a time and #207 deleted. The number inputs
(`ui/widgets/number_input.py`), the statistics of the 修正 page (`ui/widgets/stat_input.py`, an input
with a label on each side) and the mode segment (`ui/widgets/attached_segment.py`) are fomantic-qt's
too, from 0.14.0; the other components are fomantic-qt's, behind
the adapters of `ui/widgets/` (see its `README.md`). The tokens (`ui/tokens.py`), the stylesheet
(`ui/stylesheet.py`), the motion helpers (`ui/motion.py`) and the widgets that no Fomantic
component replaces (list and chip editors, path field, waveform, scroll bar fade, theme helpers,
`ui/widgets/`) moved to `src/whispernib/ui/` in #16 (Task A2), the textarea (`ui/widgets/text_area.py`)
and `detach` (`ui/widgets/detach.py`) in #207. `ui/theme.py` re-exports the tokens
and adds WhisperNib's own choices: the base font, the larger field label, the tray menu font,
and the bundled images; it also configures fomantic-qt with the app's em size and font family
(`configure_fomantic`).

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
- **Lato for Latin text and digits, a CJK fallback stack for Chinese** (#50, maintainer
  2026-12-10; this replaces "we keep the system font"). The application font's families are
  `app_font_families()`: fomantic-qt's bundled `FQT Latin` (registered by
  `fomantic_qt.load_fonts()`; fomantic-qt 0.3.1 ships Lato as TrueType renamed "FQT Latin", the
  OFL's modified-version rename, because Qt on Windows cannot decode the WOFF2 of 0.3.0, whose
  family was `LatoLatin`; same design as the account pages' Lato), then
  `CJK_FALLBACK_FAMILIES` = Noto Sans CJK TC, Noto Sans TC, Microsoft JhengHei, PingFang TC (the
  order of the web pages' stack, #39), set with `QFont.setFamilies`. A font that does not load is
  never fatal: `theme.latin_family` tries once, then the platform's UI font takes its place for
  the run (log lines + one `error_log` entry, stage `font`, no toast). The font has no CJK glyphs, so
  Qt draws each Han glyph in the first installed family of the stack. The names are written only
  in `ui/theme.py`. `fomantic_qt.configure` gets the same list (`families=`, fomantic-qt 0.4.0), so
  its own widgets (tooltips, toasts, the download row) draw Chinese in the same face. The floating label's playful font (WhisperNib Label, the whole Iansui Light since #89)
  is unchanged; the continuous-mode transcript box uses it or the application font by choice.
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
| basic button | `BASIC_BUTTON_BORDER` / `_BORDER_HOVER` / `_HOVER_BACKGROUND` / `_ACTIVE_BACKGROUND` / `_ACTIVE_BORDER` | `rgba(34,36,38,.15)` / `rgba(34,36,38,.35)` / `#FFFFFF` / `#F8F8F8` / `rgba(0,0,0,.15)` | `button.css .ui.basic.button` and its `:hover`, `:focus`, `:active`; the inset ring is a 1 px QSS border, the padding gives up that pixel on every side (same size as a grey button); variant `BASIC_VARIANT`; used for the per-model scope button 「改回共用值」 (the settings window's 「還原」 is a plain grey button) |
| primary | `PRIMARY` / hover / focus / active | `#2185D0` / `#1678c2` / `#0d71bb` / `#1a69a4`, text `#FFFFFF` | `.ui.primary.button` |
| red (#103) | `RED` / `RED_HOVER` / `RED_FOCUS` / `RED_ACTIVE`, `RED_DISABLED` | `#DB2828` / `#d01919` / `#ca1010` / `#b21e1e`, text `#FFFFFF`; disabled `#EF9E9E` (RED at .45 over white, precomputed like `PRIMARY_DISABLED`) | `button.css .ui.red.button` and its `:hover`, `:focus`, `:active`; variant `RED_VARIANT`; the 「刪除選取」 button of the 逐字稿 page (`tests/test_button_edge.py::RedButton` reads the values from the vendored fomantic.css) |
| colour swatch (#103) | `SWATCH_EM`, `SWATCH_GAP_EM`, `SWATCH_RING_EM` | 1.7em square, .4em apart, a `PRIMARY` ring of .18em on the selected one (`PRIMARY_FOCUS` while the group has focus), border `BORDER_SEGMENT`, `RADIUS_PX` | WhisperNib's own: Fomantic has no swatch (`ui/widgets/colour_swatches.py`, built like `ButtonGroup`); the export toolbox's text and background colours |
| subtitle preview (#103) | `PREVIEW_FRAME`, `PREVIEW_HEIGHT_EM`, `PREVIEW_TEXT_EM` | `GREY` `#767676` (site.variables `@grey`), 6.5em tall, the sample line 1.3em at the medium size and .8 / 1 / 1.3 times that for small / medium / large (`subtitles.VTT_FONT_PERCENT`) | WhisperNib's own picture standing for the video; the box is the chosen colour at the chosen opacity |
| drop zone (#98) | `DROP_ZONE_ICON_EM`, `DROP_ZONE_ICON_GAP_EM`, `DROP_ZONE_STRIP_ICON_EM`, `DROP_ZONE_BORDER_EM` | 3em icon over a .5em gap, 1.5em icon in the slim strip, a .12em border; idle `BODY_BACKGROUND` with a dashed `BORDER_HOVER` border, a drag over it `SELECTION_BACKGROUND` with a solid `PRIMARY` border, a refused drag `ERROR_BACKGROUND` / `ERROR_BORDER` / `ERROR_TEXT` | `segment.css .ui.placeholder.segment` (the box), `header.css .ui.icon.header .icon` (3em icon, .5rem gap); the dashed border is the maintainer's (#98) |
| main window, smallest width (#374) | `MAIN_WINDOW_ROOM_EM` | 3.5em (about 60 px) on top of the form's width and the column of tabs; given up on a screen too narrow for it | the maintainer's choice (#374) |
| secondary | `SECONDARY` / hover / focus / active | `#1B1C1D` / `#27292a` / `#2e3032` / `#343637`, text `#FFFFFF` | `.ui.secondary.button` |
| button bottom edge | none (rc.6 item 10 removed the edge colour and height tokens) | — | `.ui.button`'s inset `box-shadow` has a 0 offset in Fomantic 2.9.4: no edge, and a disabled button keeps its size (see below) |
| keycap bottom edge | `KEYCAP_EDGE_PX` | 2 px | WhisperNib's own thicker bottom of a key (a `.ui.basic.label` drawn as a keycap), formerly borrowed from the button edge |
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
| tray menu icon (#11) | `MENU_ICON_GAP_REM`, `QT_MENU_ICON_RESERVE_PX` | the icon starts at the item's left padding (`1.14285714rem`, `QMenu::icon { left }`) and the text follows `.78571429rem` after it (`QMenu::item` `padding-left` = padding + gap - 6 px, the 6 px being what Qt's Fusion menu already leaves, measured) | Fomantic-UI 2.9.4 `dropdown.css:112` `.ui.dropdown .menu > .item { padding: .78571429rem 1.14285714rem }` and `:263-272` `.ui.dropdown .menu > .item > i.icon { margin-right: .78571429rem }` |
| checkbox box of a plain QCheckBox (no window has one since #460: `ui/widgets/checkbox.py`, 17 px at every font size) | `CHECKBOX_BOX_PX`, `CHECKBOX_RADIUS_PX` | 17 px at 14 px, `1px solid #D4D4D5`, 3 px, white | `.ui.checkbox label:before` (`0.21428571rem`) |
| checkbox hover / checked / focus | | `rgba(34,36,38,.35)` / `rgba(34,36,38,.35)` / `#96C8DA` | `label:hover::before`, `input:checked ~ label:before`, `input:focus ~ label:before` |
| checkmark | `CHECKMARK_IMAGE` | tick, `rgba(0,0,0,.95)` | `input:checked ~ label:after { content: '\e800' }` |
| checkbox label gap | `CHECKBOX_LABEL_GAP_EM` | `1.85714em` minus the box | `.ui.checkbox label { padding-left: 1.85714em }` |
| tab item | `TAB_PADDING_EM` | `.92857143em 1.42857143em`, transparent, `1px solid transparent` | `.ui.tabular.menu .item` |
| active tab | | white, `1px solid #D4D4D5`, no bottom border, bold, radius `4px 4px 0 0` | `.ui.tabular.menu .active.item` |
| tab pane | `BORDER_SEGMENT` | white, `1px solid #D4D4D5`, radius `0 0 4px 4px` | `.ui.attached.segment`, `.ui.bottom.attached.segment` |
| table cell / header padding (rc.5 items 6, 21) | `CELL_PADDING_EM`, `TABLE_HEADER_PADDING_EM` | cells `.5em .7em`; header `.92857143em .7em` | `.ui.compact.table td`, `.ui.table thead th` + `.ui.compact.table th` |
| table stripe | `TABLE_STRIPE` | `rgba(0, 0, 50, .02)` on every second row | `.ui.striped.table > tr:nth-child(2n)` |
| table row divider, cell border | `TABLE_ROW_BORDER` | `1px solid rgba(34,36,38,.1)` top and left (celled) | `.ui.table tr td`, `.ui.celled.table tr td` |
| table row hover | `ROW_HOVER` / `ROW_HOVER_TEXT` | whole row `rgba(0,0,0,.05)` / `rgba(0,0,0,.95)` | `.ui.selectable.table > tbody > tr:hover` |
| table row active (#122) | `ROW_ACTIVE` / `ROW_ACTIVE_TEXT` | whole row `#E0E0E0` / `rgba(0,0,0,.87)`, and the same under the pointer (distinct from the hover `rgba(0,0,0,.05)`); the open transcript of the 逐字稿 list | `.ui.table tr.active`, `.ui.selectable.table tr.active:hover` (table.css; `tests/test_form_widgets.py` reads both from the vendored fomantic.css) |
| vertical tab item (rc.5 item 16) | `VTAB_PADDING_EM`, `VTAB_ICON_EM`, `VTAB_ICON_GAP_EM` | horizontal `1.14285714em`; vertical `.4em` (decided 2026-12-06, about 40 px per item with a 1.15em icon; Fomantic's is `.92857143em`) | `.ui.vertical.menu .item` |
| vertical tab, selected | `VTAB_RADIUS_PX` | white, `1px solid #D4D4D5` without the right border (it joins the pane), bold, radius `4px 0 0 4px`; unselected items carry the divider as their right border | `.ui.vertical.tabular.menu .active.item` |
| vertical tab header | `VTAB_HEADER_MARGIN_EM` | a `ui dividing header` with `.6em` / `.15em` margins for the narrow column | `.ui.dividing.header` |
| disabled text | `DISABLED_TEXT` | `rgba(0,0,0,.27)` | `.ui.button:disabled { opacity: .45 }` applied to `.6` text |
| field label | `LABEL_FONT_PT` (theme) | base + 1 pt, bold | `.ui.form .field > label` is bold at `.92857143em`; the larger size is the user's choice (2026-12-05) |
| field spacing | `FIELD_LABEL_GAP_REM`, `FIELD_MARGIN_EM` | `.28571429rem`, `1em` | `.ui.form .field > label { margin-bottom }`, `.ui.form .field { margin-bottom }` |
| minimum row height | `row_min_height()` (theme) | line spacing + 2 × `.67857143em` + 2 px | the height of a single-line `.ui.input` at `BASE_FONT_PT`; every field's control area is at least this tall |
| row hover | `ROW_HOVER` / `ROW_HOVER_TEXT` | `rgba(0,0,0,.05)` / `rgba(0,0,0,.95)` | `table.css .ui.selectable.table tbody tr:hover` (settings fields, list editor rows, popup history) |
| button group | `GROUP_POSITION` property | inner corners square, no gap | `button.css .ui.buttons .button:first-child / :last-child` |
| textarea | `TEXTAREA_PADDING_EM`, `TEXTAREA_LINE_HEIGHT` | `.78571429em 1em`, `1.2857` | `form.css .ui.form textarea` (only widgets with `semanticRole="textarea"`) |
| focus fade | `FOCUS_FADE_MS`, `EASE_IN_OUT` | `100 ms`, `ease-in-out` | the duration of `transition: color .1s ease, border-color .1s ease` (`FocusFade`), the program's own curve |
| error field | `ERROR_BACKGROUND` / `ERROR_BORDER` / `ERROR_TEXT` | `#FFF6F6` / `#E0B4B4` / `#9F3A38` | `form.css .ui.form .field.error input / textarea / .ui.dropdown` |
| menu entry that deletes (#327, `ui/widgets/danger_menu.py`) | `ERROR_BACKGROUND` / `ERROR_TEXT`, hover and keyboard `ERROR_ITEM_HOVER_BACKGROUND` | `#FFF6F6` / `#9F3A38`, `#FBE7E7` | `message.css .ui.negative.message`; `form.css .field.error .ui.dropdown .menu .item:hover` |
| error prompt | `PROMPT_*` | white, `1px #E0B4B4`, `#9F3A38`, padding `.5833em .833em`, `.85714286rem` bold, arrow `.6666em` | `form.css .ui.form .field .prompt.label` + `label.css .ui.pointing.label` |
| tooltip | `POPUP_BACKGROUND` / `POPUP_BORDER` / `POPUP_PADDING_EM` / `POPUP_MAX_WIDTH_PX` | white, `1px #D4D4D5`, `.833em 1em`, `250px` at 14 px (scaled) | `popup.css .ui.popup` |

### rc.4 additions (Fomantic-UI 2.9.4)

Values read from the pinned Fomantic-UI 2.9.4 (MIT) sources,
`fomantic-ui/src/themes/default/**/*.variables` and `dist/components/*.css`. Where Semantic UI
2.5.0 defines the same value (popup padding, primary colour, radii), the two agree.

| Component | Token(s) | Value | Fomantic rule |
|---|---|---|---|
| scroll bar | `SCROLLBAR_WIDTH_PX`, `SCROLLBAR_TRACK`, `SCROLLBAR_TRACK_RADIUS_PX` | 10 px, `rgba(0,0,0,.1)`, 0 | `site.variables` `@customScrollbarWidth`, `@trackBackground`, `@trackBorderRadius` |
| scroll bar thumb | `SCROLLBAR_THUMB` / `_INACTIVE` / `_HOVER`, `SCROLLBAR_THUMB_RADIUS_PX`, `SCROLLBAR_FADE_MS` | `rgba(0,0,0,.25)` / `rgba(0,0,0,.15)` / `rgba(128,135,139,.8)`, 5 px, 200 ms | `@thumbBackground`, `@thumbInactiveBackground`, `@thumbHoverBackground`, `@thumbBorderRadius`, `@thumbTransition` |
| scroll bar thumb minimum | `SCROLLBAR_THUMB_MIN_EM` | 2.5em | not Fomantic: a browser keeps any thumb grabbable, Qt needs a minimum length |
| tooltip | `TOOLTIP_PADDING_EM` | `.833em 1em`, base font, `qproperty-margin: 0` | `popup.css [data-tooltip]::after` (`@tooltipPadding`, `font-size: 1rem`) |
| filled label | `LABEL_BACKGROUND`, `LABEL_TEXT`, `LABEL_PADDING_EM` | `#E8E8E8`, `rgba(0,0,0,.6)` bold, `.5833em .833em` | `label.css .ui.label` |
| right labeled input | fomantic-qt's `Input(label=..., label_side='right')`: a number input's unit (`ui/widgets/number_input.py`, #207) | `.78571429em .833em`; input right corners square, right edge transparent (focus colour when focused) | `input.css .ui.labeled.input > .label`, `.ui[class*="right labeled"].input > input` |
| labeled input (label first, icon only) | fomantic-qt's `Input(label_icon=...)`: a dropdown's is `Dropdown(label_icon=...)` (#16 F3; 0.2.1 #33), an icon of the application's own is a `QIcon` (0.14.0) | the same padding; input LEFT corners square, left edge transparent (focus colour when focused); icon 1em | `input.css .ui.labeled.input > .label:first-child`, `label.css .ui.label > .icon` |
| labeled input (label on both sides, #105) | fomantic-qt's `Input(label_icon=..., right_label=...)` (0.14.0): `ui/widgets/stat_input.py` `StatInput(unit, icon)` | both labels `.78571429em .833em`; the input's four corners square and BOTH side borders transparent (the focus colour on both while focused), the outer corners of the two labels round | `input.css .ui.labeled.input` with a leading `.label` and `.ui[class*="right labeled"].input > .label`, both sides at once; the correction page's four statistics |
| labeled input error | `LABEL_ERROR_BACKGROUND`, `LABEL_ERROR_TEXT`, `LABEL_ERROR_BORDER` | `#ECD1D1`, `#9F3A38`, `#E0B4B4` | `form.css .field.error .ui.label`; `input.css .right.labeled.input.error > input + .ui.label` |
| chips | `LABELS_GAP_EM`, `LABEL_DELETE_FONT_EM`, `LABEL_DELETE_OPACITY`, `LABEL_DELETE_GAP_EM` | `.5em`, `.92857143em`, `.5` (1 on hover), `.5em` | `.ui.labels > .label`, `.ui.label > .delete.icon` |
| keycap chip | `BASIC_LABEL_BACKGROUND` / `_BORDER` / `_TEXT` | white, `1px rgba(34,36,38,.15)`, `rgba(0,0,0,.87)`; bottom edge `KEYCAP_EDGE_PX` | `.ui.basic.label`; the thicker bottom edge (a key) is WhisperNib's own |
| progress (what the program paints itself) | `PROGRESS_TRACK`, `PROGRESS_RADIUS_PX` | `rgba(0,0,0,.1)`, 4 px | `progress.css .ui.progress`. The bars of the windows are fomantic-qt's (`ui/widgets/tiny_progress.py`, `labelled_progress.py`, `DownloadRow`): their track, bar, sheen, success and error colours are its own, verified against Fomantic 2.9.4 by its harness; only the ratio bar (#105) and the floating label's groove take these two |
| progress text | `PROGRESS_FONT_WEIGHT` | `rgba(0,0,0,.87)` regular 1em (`PROGRESS_FONT_WEIGHT` = `normal`: the maintainer's choice of 2026-12-20, Fomantic's is bold; `theme.configure_fomantic` passes it to fomantic-qt's variables `progress.labelFontWeight` and `progress.progressFontWeight`, so the percentage in a `CenteredProgress` is regular too), `.2em` under the track, centred on the whole track. the queue and audio export (`LabelledProgress`) draw the percentage in the middle of the bar and only the caller's words under it (2026-12-20). | `progress.css:95-108 .ui.progress > .label` (`@labelColor`, `@labelFontWeight`, `@labelOffset`, `@labelTextAlign`) |
| progress tiny (`ui/widgets/tiny_progress.py`, fomantic-qt's `Progress(size='tiny')`, #202) | `PROGRESS_TINY_FONT_EM`, `PROGRESS_TINY_BAR_HEIGHT_EM`, `PROGRESS_TINY_WIDTH_EM` | `.857em` (12/14 rem), `.5em` of that font: the bar is `0.5 * 0.857 * em` px (7.29, drawn 7 px at 17 px) with the font NOT rounded first (2026-12-20; it was 8), 9 em (WhisperNib's own: a table cell hands a widget only its size hint) | `.ui.tiny.progress`, `progress.variables @tinyBarHeight` |
| progress small, two segments (#105, `ui/ratio_bar.py`) | `PROGRESS_SMALL_FONT_EM`, `PROGRESS_SMALL_BAR_HEIGHT_EM`, `PROGRESS_TRACK`, `PROGRESS_RADIUS_PX`, `PROGRESS_FILL_MS`, `EASE_IN_OUT`; segment colours `BLUE`, `GREEN` | `.929em` (13/14 rem), `1em` of it, `rgba(0,0,0,.1)`, 4 px, `.1s`, `ease-in-out`; no text, no sheen | `progress.css:609-614 .ui.small.progress .bar`, `.ui.progress`, `.ui.blue.progress .bar`, `.ui.green.progress .bar`. fomantic-qt's `Progress` draws one bar (with a `2.5em` minimum width that would distort a small share) and 2.9.4's CSS has no multiple form, so the track and the two segments are composed from these tokens: the segments are clipped to the track's rounded shape (round outer ends, straight joint), the first is `round(width * share)` px and the second takes the rest, and the width eases for `.1s` when the data changes |
| table indent | `TABLE_INDENT_EM` | 1.5 em per level (WhisperNib's own: Fomantic's table has no tree) | none |
| progress in the floating label (0.3.0, #60) | geometry: `PROGRESS_TINY_FONT_EM`, `PROGRESS_TINY_BAR_HEIGHT_EM`, `PROGRESS_RADIUS_PX`; motion: `PROGRESS_GLIDE_MS`, `EASE`; colours: `PROGRESS_GROOVE_FLOOR`, `PROGRESS_GROOVE_WALL`, `PROGRESS_GROOVE_RIM`, `PROGRESS_GROOVE_TRACK_INK` | a groove carved into the label and lit from above, the way the logo is (`ui/widgets/groove.py`, painted by `RecIndicator` inside the label's bottom padding, as wide as the label's inside, the groove 0.5 em of the 12/14 font tall in em of the BASE font like the corner radius): the filled part reads wall, floor, and a white rim below, the wall fading into the floor and the rim into the label (#297, `ui/widgets/soft_shade.py`: whole for half of the depth d, then a straight fade over one; hard where d is one pixel); the unfilled track is the same groove in `PROGRESS_GROOVE_TRACK_INK` (the label's engraved grey, `ENGRAVE_INK`, laid over the label colour like the Transcribing logo glyph), its wall as much darker than it as `LOGO_SHADOW` is than `LOGO_FLOOR` (`icons.groove_tones`); d = a quarter of the groove's height, rounded up, a whole number of DEVICE pixels, and the whole picture is composited in device pixels (no resampling: crisp at 1.0, 1.5, 2.0); the groove and its rim together are centred in the bottom padding so the label's height does not change; the fill glides to each value for `PROGRESS_GLIDE_MS` (600 ms, `ease`) on the label's own repaint tick, at once with less motion; no sheen | the colours are THE LOGO's, not Fomantic's: `PROGRESS_GROOVE_FLOOR` / `_WALL` / `_RIM` are `icons.LOGO_FLOOR` / `LOGO_SHADOW` / `LOGO_HIGHLIGHT` (colours "2c", `assets/logo/make_logo.py`, held to it by `tests/test_logo_banner.py`), imported, never copied; the engraving is `assets/logo/README.md` "The engraving" (surface, highlight S, floor M, wall M and not S, S = M shifted down by half the stroke). The geometry is Fomantic's `.ui.tiny.progress`; its fill takes `.1s`, ours longer (#297), because whisper.cpp reports once a window, a quarter of the bar at a time. Windows keep Fomantic's `ui progress` (fomantic-qt's bars): this is the one deliberate exception, for the floating label only (`.claude/rules/ui-design.md`) |
| tool button | (button tokens) | the `.ui.icon.button` look | for `QToolButton` (e.g. a tab bar's scroll arrows) |

### rc.4 wave D additions

Tokens tracks B and C first defined in their own modules, moved into `ui/tokens.py`
(re-exported by `ui/theme.py`), plus the new ones of wave D. Fomantic values are from
fomantic-ui-css 2.9.4 `dist/components/*.css` (message.css fetched for this wave).

| Component | Token(s) | Value | Source |
|---|---|---|---|
| named colours | `RED`, `ORANGE`, `GREEN`, `GREY`, `BLUE` | `#DB2828`, `#F2711C`, `#21BA45`, `#767676`, `#2185D0` | `site.variables` `@red` … `@blue` (`.ui.<colour>.label`); indicator, paste notices, popup list icons |
| popup body | `BODY_BACKGROUND` | `#F9FAFB` | `table.css .ui.table thead th` background (was `#fafafa`) |
| read-only box | `READONLY_BACKGROUND`, `READONLY_TEXT` | `#F3F4F5`, `rgba(0,0,0,.6)` | `segment.css .ui.secondary.segment` |
| diff blocks (#106) | `DIFF_DELETED_BACKGROUND`, `DIFF_INSERTED_BACKGROUND` | `#FFCECB`, `#ABF2BC` | WhisperNib's own (Fomantic has no diff style): GitHub's light-theme word-level diff colours, as the maintainer named them. The 修正 panel's top box (`committed`, always the recognised text) marks what the correction removed in red, the bottom box (`edit`) what it added in green, as rounded blocks painted under the text (`ui/widgets/diff_highlight.py`; radius `ABSOLUTE_RADIUS_PX` scaled to the box's font, the label's corner) |
| diff comparison delay (#106) | `DIFF_DEBOUNCE_MS` | `= DURATION_FAST_MS` (300 ms) | WhisperNib's own: how long the panel waits after the last keystroke before it compares the boxes again; the smallest step of the duration scale, not an animation. A row or a result put in is compared at once |
| table | `TABLE_ROW_BORDER`, `CELL_PADDING_EM` | `rgba(34,36,38,.1)`, `.5em .7em` | `table.css .ui.table tr td` border-top; `.ui.compact.table td` |
| light text | `LIGHT_TEXT` | `rgba(0,0,0,.4)` | `site.variables` `@lightTextColor`; the "+" between keycaps |
| keycap (one key) | `KEYCAP_FONT_EM`, `KEYCAP_PADDING_EM`, `KEYCAP_GAP_EM` | `.78571429em`, `.5833em .833em`, `.25em` | `.ui.small.basic.label` (`small` = `.78571429rem`); the gap is ours; QSS roles `key` / `key-plus` (settings activation keys, correction popup shortcut table) |
| waveform | `WAVE_UNPLAYED`, `WAVE_BAR_PX`, `WAVE_GAP_PX`, `WAVE_PLAYHEAD_PX` | `= SCROLLBAR_THUMB` `rgba(0,0,0,.25)`; 2, 1, 1 px at 14 px (scaled) | `@thumbBackground`; the widths are WhisperNib's |
| indicator label | `LABEL_BACKGROUND`, `LABEL_TEXT`, `LABEL_PADDING_EM`, `LABEL_ICON_GAP_EM` | `#E8E8E8`, `rgba(0,0,0,.6)`, `.5833em .833em`, `.75em` | `label.css .ui.label`, `.ui.label > .icon { margin: 0 .75em 0 0 }` |
| indicator shape | `ABSOLUTE_RADIUS_PX`, `BADGE_MARGIN_EM` | 4 px at 14 px (scaled with the base font), `12/14em` below the top edge | `site.variables @absoluteBorderRadius`; the margin is ours (the old 12 px) |
| indicator size (#253, `ui/label_scale.py`) | `LABEL_SCALE_REFERENCE_PX`, `LABEL_SCALE_MIN` | 1440 logical px, `.5` | WhisperNib's (maintainer, 2026-12-23): one factor, the full height of the label's screen over 1440, multiplies the label's font and with it everything in em; the lengths taken from the base font (corner radius, margin, progress groove) and the transcript box follow the same factor. At `.5` the text is the program's base font, so it never gets smaller than the rest of the program. An upright screen counts by its width; there is no other upper limit. Below 2.5 device px per wave bar and gap (`rec_indicator.WAVE_MIN_PITCH_PX`; 2.8 at the reference size) each is one whole device px, and the newest peaks that fit are drawn |
| indicator styles (#255, `ui/label_style.py`, `ui/round_label.py`, `ui/voice_ripples.py`); settings `misc.status_style` and its parts | the lengths, opacities and times are the constants at the top of `round_label.py` and `voice_ripples.py`, shares of the disc's radius or diameter (10 em of the base font: 170 px at the reference size) | bar (default), ring waveform, round ripples, wavy ripples | WhisperNib's (maintainer, 2026-12-23): a disc in the label's colour and opacity with the logo in it. A write position runs around the logo once in 3 s, its bars grow outward and fade with their age; a ripple leaves the disc at a stressed syllable, measured against how this voice usually sounds here, and lives 1.1 s. Transcribing: grey, with a ring carved into the disc like the bar label's progress (`ui/widgets/groove.py` `ring_groove_image`, `PROGRESS_GROOVE_*`, the track in the logo's engraved grey); a take with no progress to show has a quarter arc turning in the empty track. The logo stands out of the disc while recording and is engraved while transcribing; between the two (#297) the pictures are mixed on the same progress as the disc's colour (`DURATION_FAST_MS`, `MORPH_EASING`), both at the size in between where the logo is larger while recording; the bars and the ripples fade out and the ring fades in with them; with less motion all of it is there at once. The ring glides to each value in `PROGRESS_GLIDE_MS` and to its full circle at the end in `DURATION_FAST_MS`. What moves here (the arc, a fill, the change of colour) is stepped at the refresh rate of the label's screen divided by the smallest whole number that gives at most 90 frames a second (#297: 60 on 60 and 120 Hz, 72 on 144 Hz); the voice stays at 30. Error and notice: ring and logo engraved in the notice's colour (`icons.groove_tones`: a shadow as much darker as the bar's; every shade here fades, `ui/widgets/soft_shade.py`) and its text in a box beside the disc, away from the screen's edge. The disc stands far enough in that no ripple is cut off. With less motion or without an X11 compositor there are no ripples; where no waveform is left either, a white ring shows the loudness by its thickness (still, in 4 steps, with less motion). No playful text and no seasonal icon: both belong to the bar. The waveform of every style, the bar's too, can show the spectrum of this moment instead (`voice_spectrum.py`: 26 mel bands from 80 Hz to 8 kHz, 4 dB per octave added above 500 Hz, 36 dB of range below the loudest band of the last while; up by .7 of the way and down to .8 per 30 ms). Layout (maintainer, 2026-12-23, `ui/label_style.py`): the bar is mirrored about its middle, 13 pairs of neighbouring bands (their mean), the lowest pair in the two middle bars, no lift. The round label keeps all 26, low at the top, and lifts each by a fixed curve from its usual height in speech (`USUAL_BANDS`, public clips), so that ordinary speech fills the ring evenly and a silent band stays silent; nothing is learned from the user's voice |
| indicator style cards (#255, `ui/style_cards.py`) | `STYLE_PICTURE_BACKGROUND`, `STYLE_PICTURE_HEIGHT_EM`, `STYLE_CARD_PADDING_EM`, `STYLE_CARD_GAP_EM`, `STYLE_CARD_MIN_WIDTH_EM` | `#F3F4F5` (`.ui.secondary.segment`), 9, .7, .8, 11 em | WhisperNib's, from the maintainer's draft: a plain desktop colour red and white both stand out from; four cards in a row, two by two, or one under the other |
| indicator placed by hand (#254, `ui/label_sample.py`, `ui/label_editor.py`) | `EDGE_GRAB_EM`, `SNAP_PX`, `KEY_STEP_PX`, `KEY_LONG_STEP_PX`, `EDITOR_GAP_EM`, `EDITOR_PADDING_EM` | `.6em` of the box's font, 8 px, 1 px, 10 px, `1em`, `.6em` | WhisperNib's: how near to its side the preview box is taken by it; how near to an edge or the middle the label goes there; an arrow key, and with Shift; the room kept between the toolbar and the samples; the toolbar's padding and its gap to the screen's edge (less than a segment's `1em`: on a screen 540 px high the samples leave hardly more than its height). The toolbar is `PAGE_BACKGROUND` with a `BORDER_SEGMENT` line and the label's corner radius; the samples are the label itself |
| indicator logo | `ENGRAVE_INK` | `= LIGHT_TEXT` | the engraved logo glyph's ink (`#8B8B8B` over `#E8E8E8`) |
| page logo | `LOGO_SIZE_EM` (`96 / LOGO_REFERENCE_BASE_PX`, 17 = 13 pt at 96 dpi) | 5.647 em = 96 logical px at the base font | WhisperNib's: the C2-high engraved logo centred at the top of the 狀態, 診斷 (rc.6 item 4) and 關於 pages; `icons.logo_pixmap` renders `assets/logo/logo.svg` at the widget's physical size (never a scaled bitmap) with the .ico's engraving, but its wall and rim fade (`ui/widgets/soft_shade.py`): on 狀態 lit from a lamp over the screen (#273), on the other two from straight above |
| indicator motion / fill | `PULSE_MS` (= `DURATION_EXTRA_SLOW_MS`), `PULSE_MIN_OPACITY`, `BADGE_BACKGROUND_OPACITY_DEFAULT_PCT`, `LABEL_HOVER_OPACITY` | 2400 ms (rc.5; was 1600), `.35`, 80 %, `.25` | WhisperNib's: Fomantic has no label pulse or see-through label. The fill's opacity is the setting `misc.status_opacity` (#10, 1 to 100 %, default 80 %, read at every paint; text, icon and waveform stay opaque); the token is only its default. Under the pointer (#11) the WHOLE label fades as one group to `LABEL_HOVER_OPACITY` (`.25`) over `DURATION_FAST_MS` with `EASE_IN_OUT`, and back when the pointer leaves; the label stays input-transparent, so the existing repaint timer reads `QCursor.pos()` against the label's rectangle on its own screen (no timer added), and a background opacity below 25 % does not fade. Without an X11 compositor the fill is opaque and the window is masked to the rounded label instead. REC → Transcribing (rc.6 item 3) animates width and background colour in parallel over `DURATION_FAST_MS` with `MORPH_EASING` (= `EASE_IN_OUT`); the mask is re-cut on every frame. The live waveform bars rise at once and fall by `EASE_OUT` over `DURATION_FAST_MS` (`ui.widgets.waveform.LevelEnvelope`, #1) |
| indicator partial text | `PARTIAL_TEXT_OPACITY`, `PARTIAL_MAX_CHARS` | `.6`, 16 characters | WhisperNib's (#66 option B, M0): with `misc.streaming_partials` on, what the streaming model has heard so far is drawn after the REC waveform in the label's own text colour at `.6` opacity, so it reads as tentative on any label colour; only the newest 16 characters show. The label widens, never grows taller |
| indicator session text (#75, #89) | `SESSION_TEXT_MAX_LINES`, `TRANSCRIPT_BOX_TEXT`, `WATER_*` (the join edge, #192); setting `misc.transcript_font` | 5 lines, `= LABEL_TEXT` (`rgba(0,0,0,.6)`, the label's grey), the join edge's `WATER_*` lengths, fractions of REC's height (WhisperNib's own, #93 and #192; section below) | WhisperNib's (#75, moved out of the label by #89): in continuous mode the text the session has said so far is shown in a transcript box of its own beside the REC label (`ui/transcript_box.py`): a default `ui label` look (`LABEL_BACKGROUND` at the opacity setting, `LABEL_PADDING_EM`, `ABSOLUTE_RADIUS_PX`), the label's grey text, below the REC label, or above it when REC is at the bottom of the screen, touching it with no gap (#93: the box's edge is REC's edge). It is never narrower than REC and is centred on REC (its middle is REC's middle, so a box of REC's width starts exactly on REC's left edge), growing to both sides until the screen's edge moves it; a single line is centred inside the box, wrapped text is left-aligned; it is as wide as its text up to the whole width of the one screen REC is on (less `BADGE_MARGIN_EM` at each side), then wraps (a Han text anywhere, a Latin one at word boundaries; Qt's line-breaking rules keep 」，。 off a line's start); only the newest 5 lines show. Where the two join (`ui/joined_shape.py`) the corners of the shared edge are square: on both windows when the box is as wide as REC, on the box only the corner beyond REC's width keeps its radius, and REC keeps both (no box: four rounded corners). While the box is shown REC's shared edge fades from the box colour into REC's red along a slowly drifting, water-like edge (#192), or from the Transcribing grey while Transcribing (#93). Same size as the label's text (`BASE_FONT_PT` × 2), normal weight; the font is the label font or the interface font by the setting. It never takes focus and is input-transparent like the label; it stays through Transcribing and closes after the one paste. The settings' sample line beside `misc.transcript_font` (`ui(font_sample=True)`, #93) is drawn in the same font at `BASE_FONT_PT`, the settings text's size, and is not translated (a specimen) |
| indicator typing (#89 follow-up) | `TYPING_CHAR_MS` (20 ms, the default of the setting `misc.transcript_typing_ms`: 0 to 1000 ms in steps of 10, 0 = off), `TYPING_CATCH_UP_MS` (= `DURATION_BASE_MS`, 600 ms) | 20 ms per character; 600 ms | WhisperNib's own choice (the maintainer asked 50 or 100 ms, 2026-12-13, tried 50 and then 30, and chose 20 ms on 2026-12-14 after using it; 20 lets a 40-character segment type in 0.8 s, before the next segment usually arrives). New session text in the transcript box appears one user-perceived character at a time (`grapheme_ends`: a surrogate pair or a combining sequence is never split), and the box grows as it types. When the waiting characters would take longer than `TYPING_CATCH_UP_MS` at 20 ms, the step shortens so they are typed in 600 ms (the box never lags far behind speech). A corrected text that no longer starts with the shown part shows at once, with no retyping. The step is the setting `misc.transcript_typing_ms` (2026-12-14, the maintainer's request): RecIndicator hands it to the box with each placement, as it hands the font, so a change applies to the next text without a restart; `0` shows the text at once. The former development override `WHISPERNIB_TYPING_MS` is gone |
| indicator spinner (#108, `ui/widgets/spinner.py`) | `LOGO_SPIN_MS` (= `DURATION_SLOW_MS`, 1200 ms), `EASE_IN_OUT`, `LOGO_SPIN_PAUSE_MS` (= `DURATION_FAST_MS`, 300 ms), `TRANSCRIPT_SPINNER_GAP_EM`; colours `ENGRAVE_INK` over `LABEL_BACKGROUND` (ink), `BUTTON_TEXT_INVERTED` (highlight below the ink, one device px at scale 1.0 and 1.25; two from 1.5 on, and then it fades, `ui/widgets/soft_shade.py`) | 1200 ms turn, `ease-in-out`, then 300 ms at rest; 0.25em gap; the pace of the screen | WhisperNib's own (maintainer, 2026-12-14; Fomantic's loader was the first idea and is not used): while a segment of a continuous session is being recognised (counted by `ContinuousRecorder.recognisingSignal`, one spinner however many are in flight, gone when the last result or failure is in, not when the typing has finished) the transcript box draws the logo's glyph (microphone and pen nib, `assets/logo/logo.svg`'s Thin artwork, a line high, a square) right after the last shown character, on the last line; in an empty box nothing is drawn, not even the spinner: the box stays closed until text arrives; with a one-line text the line and the spinner are centred together. It is LETTERPRESSED into the box exactly as the REC label's Transcribing logo is (`icons.letterpress_image`, shared with `icons.engraved_logo_pixmap`, #108 follow-up 2026-12-14): the glyph in `ENGRAVE_INK` over the label colour, opaque, with that white highlight below the strokes; not the progress groove (no navy wall, no groove rim). Composited in device pixels by `icons.engraved_glyph_image`. The nib makes the status page logo's turn, drawn by the one function `icons._paint_nib_turn` that the status page logo also calls (same perspective, `LOGO_SPIN_PERSPECTIVE`, so the status page is pixel-identical to before): about the vertical axis through the nib's centre, `LOGO_SPIN_MS` long with `EASE_IN_OUT`, the microphone still, then `LOGO_SPIN_PAUSE_MS` at rest, and again while any segment is in flight (one `ScreenBeat` repaints it, running only while the spinner is on and the box shown; the phase is read from a monotonic clock). The artwork is the Thin one, because the box's font makes the spinner far above 24 physical px (`icons` has no per-size glyph variant, `logo-small.svg` only exists for the 16 and 20 px icon). The box always keeps the spinner's width (gap + a square one line high) free after its last character, so it wraps and sizes the same with the spinner on or off and never jumps when it comes and goes; the text alone shifts by half that width in a one-line box |
| settings typing preview (#93 follow-up, `ui/typing_preview.py`) | `TYPING_PREVIEW_PAUSE_MS` (3000 ms) | 3 s | WhisperNib's own choice (the maintainer asked for 3 to 5 s, 2026-12-14): how long a complete sample stays before the next one starts from empty. The label beside `misc.transcript_typing_ms` types its samples (`TYPING_PREVIEW_SAMPLES`, a specimen, not translated) at the value in the number input, before Apply; it is drawn in the label font at `BASE_FONT_PT`, and runs only while it is shown |
| duration scale | `DURATION_FAST_MS`, `DURATION_BASE_MS`, `DURATION_SLOW_MS`, `DURATION_EXTRA_SLOW_MS` | 300, 600, 1200, 2400 ms | WhisperNib's own scale (rc.5 item 18) for animations Fomantic does not define. A duration a Fomantic CSS rule defines (the toggle's 300 ms slide is fomantic-qt's; `FOCUS_FADE_MS` 100, `SCROLLBAR_FADE_MS` 200, `PROGRESS_FILL_MS` 100, `PROGRESS_ACTIVE_MS` 2000) is copied from that rule and is not on the scale. Timer delays that are not animations (`ERROR_HIDE_MS`, `NOTICE_HIDE_MS`, debounces) are not on it either |
| easing | `EASE_IN_OUT`, `EASE`, `EASE_OUT` (`ui/tokens.py`; `motion.cubic_bezier_curve(*TOKEN)` makes the `QEasingCurve`) | `cubic-bezier(0.42, 0, 0.58, 1)`, `cubic-bezier(0.25, 0.1, 0.25, 1)`, `cubic-bezier(0, 0, 0.58, 1)` | The CSS Easing spec's `ease-in-out`, `ease` and `ease-out` keywords, each a Qt `BezierSpline` with exactly those control points (#1). `EASE_IN_OUT` is the curve of every animation: WhisperNib's own (label morph and breath, logo spin) and, since 2026-12-24 (maintainer), Fomantic's (toggle, popup, modal, scrollbar fade, form focus fade, progress sheen: `theme.configure_fomantic` gives it to fomantic-qt). `EASE`, Fomantic's own, is left for a bar that follows real progress (`progress.width`, the floating label's groove), which would fall behind with a curve that starts slowly; loading rings stay linear; `EASE_OUT` is the live waveform's fall. Qt's `InOutQuad` / `InOutCubic` are different curves and are kept out of `src/` by a scan test |
| failure toast (0.3.0, #69, `ui/error_toast.py`) | `TOAST_DISPLAY_MS`; everything else is fomantic-qt's `Toast` (colours `error` `#db2828` / `warning` `#f2c037`, 350 px box, 12 px container distance, scale-in 0.8 → 1 over 500 ms `ease`, `pauseOnHover`, `closeOnClick`) | 8000 ms | WhisperNib's own display time: Fomantic's default `displayTime` is 3000 ms, long enough for a word but not for a reason, a hint and the 「［詳細］」 link. The toast has one line of message (fomantic-qt's `Toast` has no wrapping, no actions and no stacking): the hint is cut with an ellipsis in front of the link when it is wider than the line, a click on the toast is its link, and the same category within 60 s is one toast with `×N` after the title. A window of its own in the top right corner of the screen under the pointer, frameless, always on top, `X11BypassWindowManagerHint` + `WindowDoesNotAcceptFocus` + `WA_ShowWithoutActivating` (the label's three: a window manager that follows the pointer must not be given focus by it); without an X11 compositor it is masked to the toast's box and loses its shadow |
| menu highlight and page glide (#147, #146, maintainer 2026-12-17) | `VTAB_GLIDE_MS` (= `DURATION_FAST_MS`), `SCROLL_GLIDE_MS` (= `DURATION_BASE_MS`), `EASE_IN_OUT` | 300 ms, 600 ms, `ease-in-out` | WhisperNib's own (Fomantic's tabular menu has no such transition and no smooth scrolling). Both are `motion.Glide`: what is drawn is the resting place plus a distance that runs out, so at rest nothing differs from the stylesheet; a new target on the way keeps the speed. Neither runs when `motion.motion_reduced()` (the `animations_reduced()` answer, asked on a worker thread on Linux so that a click never waits for `gsettings`) |
| tab dot fade-out (#156, maintainer 2026-12-20) | `DURATION_FAST_MS`, `EASE_IN_OUT` | 300 ms, `ease-in-out` | WhisperNib's own. A removed tab dot (the orange unapplied one and the blue news one) keeps its colour while its opacity goes 1 to 0; showing one does not fade in. Not run when `motion.motion_reduced()`; the tooltip goes at once |
| logo light (#273) | `LOGO_LIGHT_MS` (= `DURATION_FAST_MS`), `EASE_IN_OUT` | 300 ms, `ease-in-out` | WhisperNib's own. The light of the 狀態 page's logo turns to the side of a lamp over the middle of the screen (`ui/logo_light.py`, `motion.Glide`); between two steps of 3 degrees the picture is a blend of the two kept ones. The 41 pictures are drawn ahead, one at a time, while the logo is seen in the active window and nothing moves: from 2 s after the page was shown or 0.5 s after a move, with 50 ms between two (`AHEAD_*_MS`, no motion and so no tokens). Straight above when `motion.motion_reduced()` and on Wayland |
| logo spin (easter egg, #75, user 2026-12-08) | `LOGO_SPIN_MS` (= `DURATION_SLOW_MS`), `EASE_IN_OUT` | 1200 ms, `ease-in-out` | WhisperNib's own: a left click on the logo of the 狀態, 診斷 or 關於 page turns the pen nib (the `nib` group of `assets/logo/logo.svg`) one full turn about the VERTICAL axis through the centre of its bounding box (user 2026-12-08: the microphone stands upright, its Z axis is the screen's up-down line, so the nib narrows to edge-on and widens again, a turntable; not an in-plane clock-hand turn) in perspective, `icons.LOGO_SPIN_PERSPECTIVE` = 1024 grid units of eye distance on the logo's 256 grid, so the look is the same at every size and screen ratio, while the microphone stays; no cursor or tooltip, a click during the turn is ignored, no turn when `motion.animations_reduced()` (Windows `SPI_GETCLIENTAREAANIMATION`, GNOME `enable-animations`; Qt 6.12 has no hint of its own). |
| disabled primary | `PRIMARY_DISABLED`, `PRIMARY_DISABLED_TEXT`, `DISABLED_BUTTON_OPACITY` | `#9BC8EA`, `#FFFFFF`, `.45` | `button.css .ui.button:disabled { opacity: .45 }`: PRIMARY at .45 over white, precomputed (QSS has no opacity) |
| message (`ui/widgets/message.py`, #202) | none of the program's own: fomantic-qt's `Message` (0.10.0) draws the box, the header, the type colours and the paragraph opacity from Fomantic 2.9.4's message variables; `MODAL_ACTION_GAP_EM` for the row of buttons inside it | the box, `1em 1.5em` padding, `4px` radius, the inset ring, bold `1.14285714em` header, text at `.85` opacity; the row of actions is its content widget, `.75em` between buttons and the gap of a following paragraph above it | `message.css .ui.message`, `.ui.info.message`, `.ui.warning.message`, `.ui.positive.message` |

### rc.4 wave E additions

| Component | Token(s) | Value | Source |
|---|---|---|---|
| frameless window (status window) | `SEGMENT_PADDING_EM` (+ `PAGE_BACKGROUND`, `BORDER_SEGMENT`, `RADIUS_PX`) | `1em`; white, `1px #D4D4D5`, 4 px at 14 px (scaled) | `segment.css .ui.segment`; replaces the upstream base window's own radius / alpha / padding (`src/whispernib/ui/window_base.py`, written anew) |
| status header dot | `EMPTY_CIRCLE_EM` (+ `GREEN` / `GREY`) | `.5em` | `label.css .ui.empty.circular.label` (`@emptyCircleSize`); green while listening, grey while paused; painted, not a ● glyph |
| eval tool | `BODY_BACKGROUND`, `TEXT`, `PAGE_BACKGROUND`, `ERROR_TEXT`, `LABEL_TEXT` | — | `src/whispernib/evalset/ui.py` (were `#fafafa`, `#212121`, `#ffffff`, `#c62828`, `#37474f`) |

The correction popup's keycaps now carry the `key` / `key-plus` QSS roles instead of an inline
stylesheet each (same total height, so the popup still fits a 150 % 1080p screen).

### rc.5 item 2 additions (Fomantic-UI 2.9.4; the inventory is `docs/semantic-gap.md`)

| Component | Token(s) / where | Value | Source |
|---|---|---|---|
| input hover | `BORDER_HOVER` on `QLineEdit`, `QPlainTextEdit`, `QTextEdit` `:hover`, defined before `:focus` | `rgba(34,36,38,.35)` | `input.css:106 .ui.input > input:hover:not(:focus)`, `.ui.form .field > textarea:hover:not(:focus)`; focus and the error look still win |
| continuous-session line (correction list) | `SESSION_LINE_PX` | 2 px at the 14 px rem (scaled), `PRIMARY`, on the left of every row of a session | `segment.css .ui.blue.segment:not(.inverted)` `border-top: 2px solid #2185D0`, the coloured edge, here on the left; drawn by `_RowDelegate` |
| continuous-session header | `SESSION_HEADER_FONT_EM`, `SESSION_HEADER_TEXT`, `SESSION_HEADER_GAP_EM` | `.85714286em` bold, `HINT_TEXT` (`rgba(0,0,0,.6)`), gap `.5em` from the line | `header.css .ui.sub.header` (size and weight; not upper-cased, the colour is the muted help colour, the gap is ours); 「連續錄音 HH:MM · N 段」, a row of the list's height that cannot be selected |
| list rows | `QListWidget::item:hover` / `:selected` (`ROW_HOVER`, `SELECTION_BACKGROUND`) | as the selectable table | `table.css .ui.selectable.table > tbody > tr:hover` |
| slider (#10, #16 F9) | `SLIDER_WIDTH_EM`, `SLIDER_MIN_WIDTH_EM` (`ui/widgets/slider.py`) | 18 / 8 em | ours: a `.ui.slider` fills its container. The look (track, fill, thumb, its 0.3 s fade, disabled at 0.5 as one group) and the input rules (arrows step, PageUp / PageDown two steps) are fomantic-qt's `slider` module, so the `SLIDER_THUMB_*` / `SLIDER_TRACK_*` / `SLIDER_FILL*` tokens are gone |
| waveform disabled | `Waveform.paintEvent`, `DISABLED_OPACITY` | 0.5 | `slider.css .ui.disabled.slider:not(.checkbox)` |
| palette text | `apply_theme`: WindowText, Text, ButtonText, HighlightedText = `TEXT`; Highlight = `SELECTION_BACKGROUND`; Active and Inactive groups only (Fusion's Disabled grey #BEBEBE is within 4 levels of `DISABLED_TEXT` over white) | `rgba(0,0,0,.87)`, `#CCE2FF` | `site.css body`, `::selection` |
| reload overlay: inverted dimmer, text loader (rc.5 item 23, #202) | none of the program's own (`ui/widgets/loader.py`, `ui/widgets/dimmer.py`) | the dimmer is fomantic-qt's `Dimmer(inverted=True)` (`rgba(255,255,255,.85)`, the module's 500 ms `ease` fade; the adapter makes it take the clicks and follow the window and the region); the loader is fomantic-qt's `Loader` (0.10.0: `2.28571429rem` ring, arc turning once per 600 ms linear, its own text of up to three lines in the colour of its `inverted-dimmer` context, `set_text` twice a second) | `dimmer.css .ui.inverted.dimmer`, `loader.css .ui.loader` / `.ui.text.loader` / `.ui.inverted.dimmer > .ui.loader` |
| loading button (#199, #16 F2) | fomantic-qt's `Button.set_loading` (`ui/widgets/buttons.py`); the app has no token of its own | `1.28571429em` ring, `.2em` line, 600 ms linear, ring `rgba(0,0,0,.15)` (`.1` basic), arc `#FFF` (`#767676` basic): the module's values | `button.css .ui.loading.button`, `loader.css` (the arc is the top border only: `border-left/right/bottom-color: transparent`) |

### rc.6 additions (Fomantic-UI 2.9.4)

| Component | Token(s) / where | Value | Source |
|---|---|---|---|
| field note line (rc.6 item 5: the token counters) | `QLabel[semanticRole="field-note"]`, level in `semanticLevel` = `normal` / `warning` / `error` (`Field.add_note`, `set_note`) | `HINT_TEXT`; bold `ORANGE` (`#F2711C`) from the warning level; bold `RED` (`#DB2828`) at the error level | `header.css .ui.orange.header` / `.ui.red.header` text colours (site.variables `@orange`, `@red`); the text always says the reason, the colour never carries it alone |

### 0.2.1 additions: the activity heatmap (#16, `src/whispernib/ui/activity_heatmap.py`)

Fomantic has no calendar heatmap, so these are WhisperNib's own choices (user 2026-12-07:
PRIMARY blue, on the 「狀態」 page below the table, the last 365 days). All lengths are em of the
base font, converted by `px()`; the grid takes the page's width: a week column (cell + gap) is
`width / 53` between `HEATMAP_STEP_MIN_EM` and `HEATMAP_STEP_MAX_EM`.

| Part | Token(s) | Value | Source |
|---|---|---|---|
| "nothing dictated" cell | `HEATMAP_EMPTY` | `#EBEDF0` | the approved mock (`docs/mockups/heatmap-16-blue.png`); close to `rgba(0,0,0,.075)` on white |
| levels 1-4 | `HEATMAP_LEVEL_SHARES`, `PRIMARY` | `PRIMARY` (`#2185D0`) mixed with white at 25 / 50 / 75 / 100 % | the mock's four blues, rounded to quarter steps |
| thresholds | (code: `thresholds`, `level_of`) | quartiles of the ACTIVE days of the shown metric | the mock; a little dictation still shows a difference |
| cell, gap, corner | `HEATMAP_CELL_SHARE`, `HEATMAP_RADIUS_EM` | 0.8 of a step; corner 0.12 em | the mock's 12 px cell + 3 px gap, 2 px corner at about 15 px |
| hover ring | `HEATMAP_RING_SHARE`, `PRIMARY` | 0.1 of a step | the mock |
| month / weekday names | `HEATMAP_LABEL_FONT_EM`, `HEATMAP_LABEL_GAP_EM`, `HINT_TEXT` | `.85714286em`, 0.5 em | `.ui.sub.header` size, as the correction list's session header |
| metric choice + totals (#73, user 2026-12-08) | `ui/widgets/buttons.py` `LabeledButtonGroup` (fomantic-qt's `LabeledButton`s), three pairs in equal columns, `FIELD_MARGIN_EM` apart | the 365-day totals with thousands separators on the buttons, units 字 / 段 / token (words / dictations / tokens) in the labels; no title, no summary sentence, no old button group; the chosen button the active primary (fomantic-qt's `.ui.primary.active.button`, `#1279c6`, the same with or without the focus), the others the default grey | `button.css` `.ui.labeled.button` (see the table below) |
| tooltip | a fomantic-qt `Popup` at the cell (`ui/widgets/tooltip_popup.show_tip`, #25) | date, weekday and all three numbers | `popup.css` |

### 0.3.0 additions: the output token rate chart (#27, `src/whispernib/ui/token_rate_chart.py`)

A line chart with area fill of tokens per second for each dictation, painted with `QPainter`
(no QtCharts), on the 「狀態」 page between the facts table and the memory section, under its own
`DividingHeader` (fomantic-qt's `Header`, #16 F7). Fomantic has no chart, so these are WhisperNib's own, taken from tokens above
where possible. Lengths are em of the base font. The Y axis starts at exactly 0, the X axis
counts dictations from 1 (maintainer, #27). The length (50 / 100 / 200 / 500, a `ButtonGroup`:
four short labels fit one row in both languages) is remembered in `ui-state.json`.

| Part | Token(s) | Value | Source |
|---|---|---|---|
| line, area | `PRIMARY`, `CHART_LINE_EM`, `CHART_AREA_ALPHA` | `PRIMARY` line 0.06 em wide (a hairline, about 1 logical px at 13 pt; `px()` never gives less than 1; was 0.16 em, about 2 px, until #193); the area under it `PRIMARY` at 20 % | the heatmap's blue; the width and the alpha are ours (maintainer 2026-12-20, #193: thin, like the app's other strokes) |
| grid lines | `CHART_GRID` (= `TABLE_ROW_BORDER`) | `rgba(34,36,38,.1)` | `table.css` row border |
| axis lines | `CHART_AXIS` (= `BORDER_SEGMENT`) | `#D4D4D5` | `segment.css` border |
| tick names | `CHART_LABEL_FONT_EM`, `CHART_LABEL_GAP_EM`, `HINT_TEXT` | `.85714286em`, 0.5 em | `.ui.sub.header` size, as the heatmap's names |
| plot height | `CHART_HEIGHT_EM` | 12 em | ours |
| hovered point | `CHART_POINT_EM`, `PRIMARY` | radius 0.3 em; the tooltip is a fomantic-qt `Popup` at the point (`show_tip`, #25) | `popup.css` |

The data line is a smooth curve (#193, maintainer 2026-12-20): a **monotone cubic Hermite spline**
(Fritsch and Carlson) through the plotted points, drawn with `QPainterPath.cubicTo`, and the area
fill follows the same curve. Monotone, so that it has tension without inventing anything: between
two dictations the curve stays between their two rates (no fake peak, never below 0 or above the
largest rate), a flat run stays flat and a turning point is level. With one point nothing is
drawn but the dot; with two it is the straight line. The hover dot and the tooltip use the points
themselves.

One line reads the data (#95, maintainer 2026-12-13): a dashed horizontal **median** line across
the plot. A rolling-median curve (the median of the last 10 dictations) was drawn beside it until
#193 removed it (maintainer 2026-12-20: a quieter chart). No regression line: the X axis counts
dictations, not time, and the data mixes GPU, CPU retries and models, so a real change is a step.
The mean is only in the tooltip text (one line each for the point, the median and the mean; plain
lines, no blank line or bullet, so the popup stays a plain label that is transparent for the
mouse). A legend of two entries (a line sample and its name) sits above the plot, from the plot's
left edge, and wraps onto more rows when the chart is narrow (`heightForWidth`; the plot keeps its
height). The median is Fomantic's grey, not orange (#193: the dashed orange looked red; a softer
colour); the two lines differ in shape as well as colour (dashed against solid), so colour is
not the only cue.

| Part | Token(s) | Value | Source |
|---|---|---|---|
| median line | `CHART_MEDIAN` (= `GREY`), `CHART_MEDIAN_LINE_EM`, `CHART_MEDIAN_DASH` | `#767676`, 0.12 em wide (about 2 px at 13 pt, so the dashes read beside the hairline data; unchanged by #193), dashes 4 : 3 line widths | `GREY` is `colors.css` `.grey` (`@grey`, the basic loader's arc); width and dash are ours |
| legend | `CHART_LEGEND_SWATCH_EM`, `CHART_LEGEND_GAP_EM`, `CHART_LABEL_GAP_EM`, `CHART_LABEL_FONT_EM`, `HINT_TEXT` | sample 1.6 em, 1 em between entries, 0.5 em between a sample and its name | ours; the type is the tick names' |

### 0.2.2 additions: the labeled button (#73, `ui/widgets/buttons.py`)

A `ui labeled button` (a button joined to a `ui basic label`) used as one choice of a group. Every
value is a token already recorded above; nothing new is added.

| Part | Token(s) | Value | Source |
|---|---|---|---|
| button | the button theme (`BUTTON_BACKGROUND`, `PRIMARY` when chosen, `BUTTON_PADDING_EM`, `RADIUS_PX`) | right corners square, left corners round | `button.css:371` `.ui.labeled.button:not([class*="left labeled"]) > .button` |
| label | `BASIC_LABEL_BACKGROUND`, `BASIC_LABEL_BORDER`, `BASIC_LABEL_TEXT`, `LABEL_PADDING_EM` minus the 1 px border | white, 1 px `rgba(34,36,38,.15)` border, bold, the button's font size; left corners square, right corners round | `label.css:593` `.ui.basic.label`; `button.css:355,375` `.ui.labeled.button > .label` |
| joint | `LABEL_OVERLAP_PX` (1 px) | the label sits 1 px over the button's last column, and is as tall as the button | `button.css:358` `margin: 0 0 0 -1px !important`, `display: flex` |
| pointer | (code) | pointing-hand cursor on button and label | the user, 2026-12-08 |

### 0.3.0 additions: the unapplied marks (#94, `src/whispernib/ui/settings_window.py`)

Fomantic-qt has no `empty circular` label variant, so both marks are painted with existing tokens.

| Part | Token(s) | Value | Source |
|---|---|---|---|
| tab dot | `EMPTY_CIRCLE_EM` (+ `ORANGE`) | `.5em`, `#F2711C`, centred in the item's right padding (`VTAB_PADDING_EM`), so the column never changes width | `label.css .ui.empty.circular.label` (@emptyCircleSize); `site.variables` @orange |
| field bar | `FIELD_BAR_EM` (+ `ORANGE`) | `.25em` strip at the field's left edge, inside its margin | WhisperWriter's own choice; no Fomantic rule |

### 0.3.6 additions: the water-like join edge (#192, `src/whispernib/ui/water_edge.py`)

WhisperNib's own; Fomantic has no such thing. While the transcript box is shown, REC's shared edge
fades from the box's colour into REC's own colour along a boundary that drifts like a water surface
(maintainer, 2026-12-20, variant E of three rounds of prototypes). It replaces #93's straight fade
(`JOIN_GRADIENT_FRACTION`, 25 % of REC's height, which the maintainer had asked for after trying 12 %).
REC stays `RED` (`#DB2828`): pink `#E03997` and `#DE3160` were tried and rejected.

Per column x, with d the distance from the shared edge and b(x, t) the boundary:

    alpha(d) = 1 - smoothstep((d / (b + s)) ** p),     p = ln 2 / ln((b + s) / b)

so alpha(0) = 1 (the box colour is whole on the edge: no seam against the box), alpha(b) = 1/2 and
alpha(b + s) = 0 (REC's colour from `s` past the boundary): one-sided, because a symmetric fade around
a boundary near the edge would thin the box colour there. The pixel is `alpha` box colour plus
`1 - alpha` REC colour (alpha channels mixed the same way, so it is right at the opacity setting and
without a compositor). b(x, t) is the band's centre plus half the swing times the mean of three sines.

| Token (`ui/tokens.py`) | Value | Reason |
|---|---|---|
| `WATER_BAND_FRACTION` | 0.25 of REC's height | the band the boundary lives in; 25 % was the straight fade's height (22 px on the 87 px label measured offscreen) |
| `WATER_SWING_FRACTION` | 0.5 of the band | peak to peak travel of the boundary: +-25 % of the band around its centre, so it never leaves the band and b stays above 0 |
| `WATER_RUNON_FRACTION` | 19.8 / 87 of REC's height | the late, wide ending the maintainer wanted from prototype C (26.4 px transition); E takes 1.5 times its half, 19.8 px on the 87 px label |
| `WATER_WAVELENGTHS` | 1.0, 0.6, 0.37 of the label's width | incommensurate, so the pattern does not repeat across the label |
| `WATER_PERIODS_S` | 6, -8.5, 11 s | the maintainer's slow water-like pace; the negative one travels the other way, so the pattern does not just slide |
| `WATER_PHASES` | 3.909, 0.065, 1.040 rad | fixed (the prototype's seed 1921), the same edge on every start |

Behaviour: the edge is repainted only while the box is shown and the label visible, from the label's own
repaint timer (the tick of the waveform, hover and progress: no timer of its own, `RecIndicator.
water_animating`); t counts from the moment the box opened. With less motion asked for
(`motion.motion_reduced()`, the system setting `glide_to` reads) it is a still edge at t = 0. One frame
is built from cached per-boundary column profiles and handed to Qt as one image (0.25 ms at 1x and
0.35 ms at 1.5x for the 489 x 82 px label on the development machine, offscreen). There are `WATER_FPS`
(10) frames a second, every third tick of the repaint timer; the boundary moves about 0.4 px between two
frames. The brush is rebuilt once per frame, and the icon's pulse, which repaints the label 60 times a second,
reuses it. A frame repaints only the strip the fade lives in (`water_band_rect()`, `update(QRect)`; the box
draws nothing of the edge and is not repainted), and while the icon pulses the tick adds no repaint at all.
Measured offscreen over 10 s as a share of one core, label and box shown: recording 16.3 % (13.4 % without the
water edge) at 1x and 18.0 % (18.3 %) at 1.5x, which is the pulse's 62 repaints a second and within the noise of
the measurement; Transcribing, where nothing else repaints, 2.0 % at 1x and 1.8 % at 1.5x (0.7 % without the
edge: the label's own 30 Hz tick), about 1 ms for each of the 10 repaints a second, most of it Qt's cost of a
repaint of the translucent window. Text contrast measured in the
prototypes, white on the lightest fill the wave can put at the top row of the glyphs: 4.05 to 4.11:1
at the worst crest (plain REC red 4.23:1).

## HiDPI (rc.4)

- Every widget length is em/rem of the base font (`ui.tokens.px`, `ui.base_window.em`);
  `tests/test_hidpi.py` fails on `setFixedSize/Height/Width(<number>)` and `resize(<number>)`
  anywhere under `src/` (the correction popup is allowed until rc.4 wave 1 track B lands).
- Icons are rendered at the physical size: the status window asks `QIcon.pixmap(size, dpr)`
  (a `@2x` PNG or an SVG next to the asset is picked up), and `ui.widgets.icons.line_icon`
  paints Phosphor's line geometry at the requested size and device pixel ratio, Thin at
  >= 24 physical px and Regular below (`phosphor_weight`).
- Measured 2026-12-05, offscreen: a 1 px border is pixel-exact at 1.0 and 2.0. At 1.25 and 1.5
  it covers 1.25 / 1.5 physical rows, so it is drawn over two rows with partial alpha (softer,
  not crisp). `QGuiApplication.setHighDpiScaleFactorRoundingPolicy` would snap it, but it only
  acts on the screen's scale factor (not on `QT_SCALE_FACTOR`), must be set before the
  `QApplication` exists (`main.py`), and `Round` renders a 125 % screen at 100 % -- 20 % smaller
  than Windows asks. Left at Qt 6's `PassThrough` pending that decision.

## Where Qt differs from the CSS

- **No button bottom edge (rc.6 item 10).** Semantic declares an edge as a second inset shadow
  `0 <offset> 0 0 rgba(34,36,38,.15) inset`, but its offset is `0em` (Fomantic 2.9.4 as well as
  2.5.0 and 1.12.3): the stock button is flat, and a disabled button only fades (`opacity: .45`)
  at the same size. Rc.5 drew that shadow as a 2 px `border-bottom` that turned transparent
  when disabled, which made 瀏覽 and a disabled 清除 stand at different visible heights; the
  edge is gone from every variant and state, and `tests/test_button_edge.py` compares the
  painted heights of an enabled and a disabled button. The basic button's inset ring is a
  1 px border, so its padding gives up that pixel on every side to keep the grey button's box.
- **No opacity.** `.ui.button:disabled { opacity: .45 }` becomes a lighter text colour.
- **Vertical tabs (rc.5 item 16).** The main window's tabs are `ui.widgets.vertical_tabs.VerticalTabs`
  (moved in #16 F7; fomantic-qt 0.8.0's `Menu` cannot carry it, see
  `docs/semantic-gap.md`): a `ui vertical tabular menu` column (icon + text items drawn by the stylesheet's
  `QPushButton[semanticRole="vtab"]` rules) beside a `ui attached segment` pane without its
  left border. The column scrolls with the Qt default scroll bar when the items do not fit.
  The selected item's box is the column's one highlight, drawn with the same `:checked` rule
  under the items, and glides to the chosen item (#147).
  `QTabWidget` below stays in the stylesheet for any window that wants a notebook.
- **Tabs.** `QTabWidget` is drawn as Semantic's `ui top attached tabular menu` followed by a
  `ui bottom attached segment`: of Semantic's tab looks, this is the one that *is* a
  notebook (a row of tabs over a framed page). The pointing and secondary menus have no
  page frame, so a scrolling settings page would float on the window background.
- **Images are PNG.** A stylesheet `url("data:...")` loads nothing in Qt 6.12 (measured),
  and an SVG needs QtSvg, which the Windows build excludes. `tools/make_theme_icons.py`
  draws the tick at 64 px into `assets/theme-*.png` (already bundled by the
  spec's `assets/*.png`); Qt scales them down, so they stay sharp at 125-200 %.
- **Dropdown list.** Every dropdown is fomantic-qt's `Dropdown` (#16 F3, 0.12.0) and draws its own
  menu; the stylesheet's `QComboBox` rules went with the last combo box. A list of more than 8 items
  (the languages) scrolls in a menu of 8 rows, as `.ui.scrolling.dropdown` does, and a menu that does
  not fit below the box opens above it.
- **Text boxes.** `QPlainTextEdit`, `QTextEdit` and `QListWidget` get the input border,
  radius and focus colour but not Semantic's textarea padding: the correction popup sizes
  its boxes from the font's line height and the padding would clip them.
- **No transitions in QSS.** The focus fade (`FocusFade`) is a
  `QVariantAnimation`; the fade sets a one-property widget stylesheet while animating and
  clears it at rest, so the application stylesheet applies unchanged.
- **The form field is fomantic-qt's** (#16 F4, `ui/widgets/form.py`): its label (bold, a little
  larger than the base font through the theme variable `form.labelFontSize` that
  `theme.configure_fomantic` sets from `LABEL_FONT_PT`), the red label and the pointing prompt of
  the error state, the 「需要重新啟動」 badge (`Label`, small basic orange) and the 「不限」 toggle in
  the label row are `FormField`'s own values. The prompt of a list editor, the chip editor and the
  path field is still `PromptLabel`, which paints itself from the tokens because QSS cannot draw a
  label with a pointing arrow. The toggle is fomantic-qt's
  `Checkbox(variant="toggle")` since #198 (`ui/widgets/toggle.py`): its track, knob, slide, hover and
  focus colours, pressed label text and `.5` disabled opacity are that module's own values, and the
  list editor's toggle cells use its `paint_toggle`. The toggle is no longer a token here.
- **Tooltips are Fomantic popups** (#25, user 2026-12-09). The one application event filter of
  `install_theme_helpers` (from `apply_theme`) turns `QEvent.ToolTip` of any widget, and of an
  item-view row, into a fomantic-qt `Popup` (`ui/widgets/tooltip_popup.py`): above the widget,
  centred; Fomantic's position search flips it below or to a side, cut to the window and the
  screen; fade and scale in 200 ms; hidden 70 ms after the pointer leaves and at once on Esc, a
  key, a click, the wheel or a deactivation; a child widget of the window, so it never takes
  focus. Setting descriptions are therefore plain text (no `popup_text`). The text is laid out by
  the module itself (fomantic-qt's wrap breaks at spaces only and folds newlines): a break
  between CJK characters, none before a closing mark, a newline is a line break; the max width
  is the popup's 250 px at 14 px rem, scaled.
  **Structure (#55, maintainer 2026-12-10)**: a blank line is a paragraph break and a line
  that starts with `• ` is an item of a `ui bulleted list`. Such a tooltip is a `Popup` holding a
  `TipBody` (`ui/widgets/tip_body.py`): paragraphs in the popup's own text metrics and
  fomantic-qt `List`s (list.css's bullet, 17.5 px indent, item padding and 16 px item line
  height, not ours), `1em` apart (site.css `p { margin: 0 0 1em }`, list.css `.ui.list { margin:
  1rem 0 }`, first and last child without), in Fomantic's `wide` popup (350 px at 14 px,
  scaled; popup.css makes it 250 px in a viewport of 767.98 px or less). A tooltip that is one
  paragraph stays the plain text popup above.
- **What keeps `QToolTip`**: a rich-text tooltip, a target in a pop-up window (combo list, menu),
  a tooltip no position fits, a QTabBar / QMenu action tooltip. For those `popup_text()` still
  puts long help in a fixed-width table cell (the popup's max-width), since Qt picks its own
  width for a rich-text tooltip; the wrap decision is measured in `QToolTip.font()`, and short
  text is a `<span>`, not a `<p>` (block margins). The tooltip font is the application font.
- **Tooltip padding counted once.** Qt's tooltip label sets its margin to
  `1 + PM_ToolTipLabelFrameWidth`, and under a stylesheet that metric is the border + padding
  again: a one-line tooltip was 92 px tall instead of 54 (measured). The stylesheet sets
  `qproperty-margin: 0`.
- **Scroll bar states.** QSS draws the track and thumb, but `QScrollBar::handle:!active`
  describes the handle sub-control, not the window (measured: always on), and QSS has no
  transition; `ScrollbarFade` sets the window-inactive colour and the 0.2 s fade with a
  one-rule widget stylesheet, cleared at rest. Fomantic declares the transition on `color`,
  which a browser does not apply to the thumb background; the fade here is what the rc.4 plan
  asks for.
- **Progress and chips are painted / composed.** The progress bar's sheen and the percentage
  inside the bar are painted (`Progress`); chips are `QFrame`s styled by role.
- **Style and colour scheme.** `apply_theme` selects the Fusion style on every platform (the
  native Windows 11 style ignores parts of a stylesheet for tabs and combo boxes) and pins
  the light colour scheme, since Semantic UI is a light theme and a dark Windows setting
  would otherwise put light palette text on white inputs.

## Using it

- A button opts into a variant with `theme.mark(button, theme.PRIMARY_VARIANT)` (or
  `SECONDARY_VARIANT`, `ICON_VARIANT`); an unmarked button is Semantic's grey default.
  A coloured button with no text (the 逐字稿 page's 「加入檔案」 and 「刪除選取」, #103) also sets the
  property `stylesheet.ICON_ONLY` to `'true'`: it keeps its colour and takes the icon button's
  padding, so it is the same box as an `ICON_VARIANT` button.
  Currently primary: the settings window's **確定** (Enter; **套用** next to it is grey, as one
  `Buttons` group), the updater's **更新**, the primary action of every `Modal` (「套用並關閉」 in
  the unapplied-changes question). The main window
  and its **Start** are gone since rc.4 wave E (one window; the listener runs from launch).
- Widgets that set their own stylesheet (the REC badge, the correction popup's frame) still
  win where their rules conflict with the theme.
- `tests/test_theme_coverage.py` checks every QWidget class named in `src/` and every widget
  in each window's live tree against the stylesheet; `QFileDialog` is native on purpose.
  Since wave E no QMessageBox / QProgressDialog is left (`Modal`, `Progress` in a `Modal`).
- Settings window size: it starts at 700x820 or wider, up to the screen, until every tab
  title fits without scroll arrows (968 px wide on the offscreen test font), and is capped
  by `QScreen.availableGeometry()` as before. `tests/test_theme.py` checks that it fits a
  1280x720 screen with the buttons inside the window.
