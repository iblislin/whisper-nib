<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->
# semantic_qt — Semantic UI 2.5.0 components for PySide6

> **#16 (Task A2).** `tokens.py`, `stylesheet.py`, `motion.py`, `LICENSES/` and the app-owned
> widgets (`list_editor`, `chip_editor`, `flow_layout`, `path_field`, `waveform`, `scrollbar`,
> `fonts`, `icons`, the theme helpers `app`) moved to `src/whisperwriter/ui/` (`ui/tokens.py`,
> `ui/stylesheet.py`, `ui/motion.py`, `ui/LICENSES/`, `ui/widgets/`). The old module names here
> are aliases of the moved modules, and this package is deleted when fomantic-qt has replaced
> the rest of it (see `docs/superpowers/plans/2026-12-09-adopt-fomantic-qt.md`). The text
> below describes the package as it was before the move.

A small, self-contained component set that reproduces [Semantic UI](https://semantic-ui.com/)
2.5.0's look and behaviour one to one in Qt 6 widgets. It imports nothing but PySide6 and the
Python standard library, so it can be lifted out of WhisperWriter as its own library.

Every colour, padding, radius and timing is copied from `semantic-ui-css` 2.5.0 (MIT) and kept in
`tokens.py`, each group commented with the CSS file it comes from (a few values come from
Fomantic-UI 2.9.4, also MIT). Both MIT texts are in `LICENSES/`; keep that folder when lifting
the package out. Lengths Semantic gives in
`em`/`rem` stay in those units and are converted against the application's base font
(`tokens.px(em, base_px)`), so the proportions stay Semantic's at any font size.

## Using it

```python
# inside WhisperWriter the package is whisperwriter.semantic_qt; lifted out, it is semantic_qt
from whisperwriter.semantic_qt import build_stylesheet, Toggle, Field
from PySide6.QtGui import QFontInfo

app.setStyle('Fusion')                       # native styles ignore parts of a stylesheet
base_px = QFontInfo(app.font()).pixelSize()
app.setStyleSheet(build_stylesheet(base_px, checkmark_url=..., caret_url=..., caret_up_url=...))

field = Field(None, Toggle('Use api'), 'What the toggle does')    # tooltip on label + input
```

Images: a Qt stylesheet `url("data:...")` loads nothing (Qt 6.12), so the checkbox tick and the
dropdown / number-input carets are passed in as PNG paths.

## Components

| Component | Semantic UI counterpart | Notes |
|---|---|---|
| `build_stylesheet` | `button` (default, `primary`, `secondary`, `basic` via `stylesheet.BASIC_VARIANT`), `buttons`, `input`, `form`, `dropdown`, `menu`, `checkbox`, `tabular menu` + `segment`, `popup`, selectable `table` row | One QSS for the app; variants and states via dynamic properties (`stylesheet.VARIANT`, `ERROR`, `ROLE`, `GROUP_POSITION`) |
| `VerticalTabs` | `ui vertical tabular menu` + `ui attached segment` | A column of icon + text items at the left (compact, about 40 px; scrolls with the Qt scroll bar when they do not fit; Up / Down move the selection) and the selected page in a pane at its right. QTabWidget-like API (`addTab`, `insertTab`, `tabText`, `currentIndex`, `currentChanged`, `setTabVisible` ...) plus `add_header(text)` for a dividing header between groups |
| `VerticalTabs.set_tab_mark` | `ui empty circular label` | A dot of a given colour at the item's right end, in its right padding (the column keeps its width), with a tooltip on the item while it shows (#94); `None` removes both |
| `Table` | `ui compact celled striped selectable table` | Header row, 1 px cell borders, every second row tinted, hover highlight on the WHOLE row; a cell is a word-wrapping label (a long path gets invisible break points; the raw value is the tooltip) or a widget you hand in; `set_rows(rows, indents=None)` (one level per row indents its first cell: a process under its total; a `Span(text, bold=False)` row is one left-aligned cell across all the columns, a group's title, outside the column widths), `set_text` (in place, keeps the hover) |
| `Toggle` | `ui toggle checkbox` | A `QCheckBox` drawn as a sliding switch: PRIMARY track when on, knob slides over 0.3 s, label text to its right; Space toggles; visible focus ring |
| `Buttons` | `ui buttons` of actions | Buttons that touch, inner corners square (first / middle / last), each its own tab stop: a form's 「套用」 (grey) + 「確定」 (primary). Not `ButtonGroup`, which chooses a state |
| `ButtonGroup` | `ui buttons` (segmented); with `attached='top'`, `ui top attached buttons` | Selected option is `primary`; one Tab stop, Left/Right/Home/End move the selection; no `or` divider. Attached: as wide as it is given, equal buttons, only the outer top corners round |
| `AttachedSegment` | `ui bottom attached segment` | A container (`content_layout`) that joins the top attached element above it: `#D4D4D5` border with none on top, bottom corners round, `1em` padding (segment.css); no bottom shadow (QSS draws none) |
| `Dropdown` | `ui selection dropdown`; with `editable=True`, `ui search selection dropdown` | (value, label) items; `value()` returns the value; wheel only when focused |
| `NumberInput` / `DecimalInput` | `ui input` with `<input type="number">` | Explicit range, step, decimals; wheel only when focused |
| `Slider` / `LabeledSlider` | Fomantic `ui slider` | One thumb, horizontal. Arrow keys step, PageUp / PageDown two steps, no Home / End; a press does not move or focus it, the value follows the pointer while held and is set on release (a click jumps); Tab focuses; disabled paints at .5 as one group. `LabeledSlider` adds the live value read-out (「80%」) with the unit as `suffix`; the wheel scrolls the page |
| `TextArea` | `ui form textarea` | Semantic padding and line height, `rows` lines tall; Tab moves focus on |
| `ListEditor` | selectable `ui table` rows + `ui action input` | A list stored as one string: add (Enter), delete (×, Delete key), drag or Alt+Up/Down to reorder, item count; `parse`/`serialise`/`validate_row` supplied by the caller; returns the original string byte for byte while unchanged. Columns can be text or toggle (pair lists) |
| `Field` | `ui form .field` (stacked) | Bold label above, full-width control, error prompt below; the whole field is one hover target (`table.css` selectable row background); minimum control height strut; disable with a reason in the tooltip |
| `Field.set_badge` | `ui small basic orange label` | A small mark beside the field's title (after the switch for a toggle): 「需要重新啟動」 on a setting that applies only after a restart |
| `Field.set_hint` | `site.variables` @mutedTextColor | One muted, wrapped line under the control, e.g. what the selected option does; hidden when empty |
| `Field.set_bar` | (none; `FIELD_BAR_EM`, `ORANGE`) | A thin strip of a colour at the field's left edge, in its margin: a change not yet applied (#94); `None` removes it |
| `DividingHeader` | `ui dividing header` | A section title: bold, `1.2857rem`, a 1 px rule under it, Semantic's header margins |
| `pin_base_font` / `base_font` | | Gives a widget the application font explicitly, for item views whose class a platform theme gives a font of its own |
| `PromptLabel` | `.field .prompt.label` (pointing red basic label) | Painted: white, `#E0B4B4` border, `#9F3A38` text, arrow pointing up at the field |
| `set_error_state` / `has_error_state` | `ui form .field.error` | `#FFF6F6` background, `#E0B4B4` border, `#9F3A38` text |
| `FocusFade` | `transition: color .1s ease, border-color .1s ease` | QSS has no transitions; one helper animates any input's border colour on focus in/out |
| `popup_text` | `ui popup` | Tooltip text wrapped at the popup's max width (250 px at 14 px rem, scaled) |
| `paint_toggle` | `ui toggle checkbox` | The toggle's track and knob, for item delegates (the list editor's toggle column) |
| `ChipEditor` / `Chip` | `ui labels` (removable `.ui.label`), keycap variant `.ui.basic.label` | Single-value lists as chips in 3 equal columns: delete x, drag (or Alt+arrows) to reorder, Delete key, `plus` icon button / Enter to add, item count; `keycap=True` with a caller-supplied add action (a key-capture button), and with `parts=` (value -> key labels) one `small basic label` keycap per key of a chord; a key never clips: the keys wrap (`FlowLayout`) and the chip grid uses fewer columns when a chord does not fit one line. Same API as `ListEditor` |
| `FlowLayout` | CSS `flex-wrap: wrap` | Items at their size hints, left to right, wrapping to a new line; minimum width = the widest item, height depends on width (`heightForWidth`). No look of its own |
| `Message` | `ui message` (info / warning / positive) | Header, text, an actions row of buttons; the variant is a dynamic property the stylesheet colours |
| `LabeledInput` / `number_with_unit` | `ui right labeled input` | A number input with its unit in a filled label; the error state tints the label (`#ECD1D1`) |
| `LabeledButtonGroup` | `ui labeled button` x N as one choice | `ButtonGroup` whose options are `(value, text, unit)`: each is a `ui button` showing the text joined to a `ui basic label` with the unit (button's right corners and label's left corners square, label 1 px over the button, as tall as it); the chosen button is `primary`; the pairs share the row in equal columns; one Tab stop, Left/Right/Home/End move the selection, a click on a button or its label chooses it, Enter / Space choose the current one; pointing-hand cursor; `set_text` / `set_unit` / `setToolTip` (all parts) |
| `FieldRow` / `RowLayout` | `ui equal width fields` + `stackable` | Fields side by side in one row, an equal column each, the label above its control as in a stacked form; where a column would be narrower than the widest field's size hint they stack (Fomantic's media query, here the row's own width). No look of its own |
| `IconPrefixedInput` / `IconLabel` | `ui labeled input` (label first) | A dropdown or line edit after a filled label that holds only an icon (`label:first-child + input`: the input's left corners square, its left border transparent until focus); the error state tints the label |
| `PathField` | `ui action file input` | Read-only path display (「預設（目前：…）」 when null), 「瀏覽…」 native picker, 「清除」; never takes a typed path; `validate` shows a problem without dropping the value |
| `Progress` | `ui primary progress` (`active`, `success`, `error`); `tiny=True`: `ui tiny progress` | Rounded track, PRIMARY bar, percentage in the bar, 「已下載 X / Y MB」, the 2 s sheen while running. Tiny: a 0.5em bar with no text and no minimum width, a fixed 9 em wide, for a share column in a `Table` |
| `Modal` | `ui tiny modal` | Header, content, actions; primary action = primary button and default; Esc closes; `Modal.confirm` / `Modal.message` replace `QMessageBox` |
| `ChoiceModal` | `ui tiny modal` with a `ui form` of choices | A `Modal` that asks several multiple-choice questions at once: `add_choice(key, title, explanation, options, value)` adds a row (bold title, muted explanation, a `ButtonGroup` with `value` preselected); `choices()` reads `{key: value}` |
| `Dimmer` | `ui page dimmer`, `ui inverted dimmer` | Shown by `Modal` over its visible parent window: rgba(0,0,0,.85), faded in over 0.5 s linear, removed when the modal closes, follows the window's size. `Dimmer(area, inverted=True)` is rgba(255,255,255,.85) over any widget; `set_content(widget)` centres a `Loader` in it |
| `Loader` / `LoaderRing` | `ui text loader` | `Loader('Reloading…', inverted=True)`: a 2.29 em ring with a quarter arc turning once per 0.6 s (only while shown) and its text centred under it; put in a `Dimmer(area, inverted=True)` with `set_content(loader)`. No percentage |
| `set_loading` / `LoadingSpinner` | `ui loading button` | `set_loading(button, True)`: the button's text goes transparent and a ring with a rotating arc (0.6 s linear) is painted over it; the button keeps its size and stays enabled |
| `ScrollbarFade` | `site.variables` custom scrollbars | The thumb's 0.2 s fade and window-inactive colour (the stylesheet draws the rest) |
| `install_theme_helpers` | | Once per app: tooltip font = app font, a `ScrollbarFade` on every scroll bar, plain tooltips wrapped like rich ones |
| `icons.line_icon` / `icons.phosphor_weight` | Phosphor icons | `x` / `plus` painted at the requested size and device pixel ratio (no QtSvg); Thin at >= 24 physical px, Regular below |

Values for the rc.4 components (scrollbar, tooltip, label, progress, modal) come from
**Fomantic-UI 2.9.4** (MIT), the maintained fork of Semantic UI; where both define a value, they
agree. `tokens.py` marks where the Fomantic groups start.

## Where Qt cannot express the CSS

- No `box-shadow`: the basic button's inset ring is a 1 px border whose pixel comes out of the
  padding, so every button variant and state keeps one box size (a button has no bottom edge:
  Fomantic's inset shadow has a 0 offset).
- No `opacity` in QSS: disabled text uses the colour the opacity would leave; painted widgets
  (`Toggle`, toggle cells) paint at Semantic's 0.5 opacity.
- No transitions in QSS: `FocusFade` and the toggle's knob animate with `QVariantAnimation`.
- Tooltips are Fomantic popups since #25 (`ui/widgets/tooltip_popup.py`); what is left on QToolTip
  (rich text, pop-up windows) follows. Qt only wraps rich-text tooltips, so `popup_text` emits a fixed-width table cell
  when the text is longer than the popup's max width. Qt's tooltip label adds a margin of
  `1 + PM_ToolTipLabelFrameWidth`, which under a stylesheet repeats the padding; the stylesheet
  sets `qproperty-margin: 0`.
- Scroll bars: `QScrollBar::handle:!active` describes the handle, not the window, so the
  window-inactive thumb is set by `ScrollbarFade`.
