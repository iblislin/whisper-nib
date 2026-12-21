<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->
# ui/widgets: the app's widgets over fomantic-qt, and the ones it owns

The adapter layer of #16 (`docs/superpowers/plans/2026-12-09-adopt-fomantic-qt.md`): a module here
keeps the app's call shapes over a fomantic-qt component, or is an app-specific widget with no
fomantic-qt counterpart (list and chip editors, path field, waveform, flow layout, field row,
text area, `detach`). The in-repo Semantic UI package that these came from was emptied by #207;
what is left in it (`semantic_qt.labeled_input`, `semantic_qt.segment`) waits for fomantic-qt's
`Input` to take a label on both sides and for `segment.Segment(attached='bottom')` to sit flush in a layout.

The component table below is the older description of the package these widgets came from; where
a row says a component moved, that module is the one to read.

The in-repo look reproduces [Semantic UI](https://semantic-ui.com/) 2.5.0 (and Fomantic-UI 2.9.4)
in Qt 6 widgets. Every colour, padding, radius and timing is copied from the CSS (MIT) and kept in
`ui/tokens.py`, each group commented with the CSS file it comes from; both MIT texts are in
`ui/LICENSES/`. Lengths Semantic gives in `em`/`rem` stay in those units and are converted against
the application's base font (`tokens.px(em, base_px)`), so the proportions stay Semantic's at any
font size.

## Using it

```python
from whisperwriter.ui.stylesheet import build_stylesheet
from whisperwriter.ui.widgets.form import Field
from whisperwriter.ui.widgets.toggle import Toggle   # #198: fomantic-qt's toggle (Checkbox)
from PySide6.QtGui import QFontInfo

app.setStyle('Fusion')                       # native styles ignore parts of a stylesheet
base_px = QFontInfo(app.font()).pixelSize()
app.setStyleSheet(build_stylesheet(base_px, checkmark_url=...))

field = Field(None, Toggle('Use api'), 'What the toggle does')    # tooltip on label + input
```

Images: a Qt stylesheet `url("data:...")` loads nothing (Qt 6.12), so the checkbox tick is passed in
as a PNG path.

## Components

| Component | Semantic UI counterpart | Notes |
|---|---|---|
| `build_stylesheet` | `button` (the plain rule of the few raw `QPushButton`s left: the colour swatches), `input`, `form`, `dropdown`, `menu`, `checkbox`, `tabular menu` + `segment`, `popup`, selectable `table` row | One QSS for the app; variants and states via dynamic properties (`stylesheet.VARIANT`, `ERROR`, `ROLE`, `GROUP_POSITION`) |
| ~~`Table`~~ | moved to `whisperwriter.ui.widgets.table` (#205) | the app's table over fomantic-qt's `fomantic_qt.table.Table`, every cell painted by it; group rows, collapsible ones (#188), cell tooltips, row activation |
| ~~`Buttons` / `ButtonGroup` / `LabeledButtonGroup` / `set_loading`~~ | moved to `whisperwriter.ui.widgets.buttons` (#199) | fomantic-qt's `Button` (every variant, the icon forms, the loading ring) and `LabeledButton` behind the app's call shapes; the chosen member of a group is primary, the group is one tab stop |
| `AttachedSegment` | `ui bottom attached segment` | A container (`content_layout`) that joins the top attached element above it: `#D4D4D5` border with none on top, bottom corners round, `1em` padding (segment.css); no bottom shadow (QSS draws none) |
| ~~`Dropdown`~~ | moved to `whisperwriter.ui.widgets.inputs` (#200): `Dropdown` over fomantic-qt's `Dropdown`; the editable one is `EditableDropdown` there, and the icon label of a dropdown is `Dropdown(label_icon=...)` | (value, label) items; `value()` returns the value; wheel only when focused |
| ~~`NumberInput` / `DecimalInput`~~ | moved to `whisperwriter.ui.widgets.number_input` (#207) | fomantic-qt's `number_input.NumberInput` behind the names of a `QSpinBox`; the unit is its right label (`number_with_unit`); the wheel edits only while focused |
| `TextArea` | `ui form textarea` | Semantic padding and line height, `rows` lines tall; Tab moves focus on |
| `ListEditor` | selectable `ui table` rows + `ui action input` | A list stored as one string: add (Enter), delete (×, Delete key), drag or Alt+Up/Down to reorder, item count; `parse`/`serialise`/`validate_row` supplied by the caller; returns the original string byte for byte while unchanged. Columns can be text or toggle (pair lists) |
| `Field` | `ui form .field` (stacked) | Bold label above, full-width control, error prompt below; the whole field is one hover target (`table.css` selectable row background); minimum control height strut; disable with a reason in the tooltip |
| `Field.set_badge` | `ui small basic orange label` | A small mark beside the field's title (after the switch for a toggle): 「需要重新啟動」 on a setting that applies only after a restart |
| `Field.set_hint` | `site.variables` @mutedTextColor | One muted, wrapped line under the control, e.g. what the selected option does; hidden when empty |
| `Field.set_bar` | (none; `FIELD_BAR_EM`, `ORANGE`) | A thin strip of a colour at the field's left edge, in its margin: a change not yet applied (#94); `None` removes it |
| `pin_base_font` / `base_font` | | Gives a widget the application font explicitly, for item views whose class a platform theme gives a font of its own |
| `PromptLabel` | `.field .prompt.label` (pointing red basic label) | Painted: white, `#E0B4B4` border, `#9F3A38` text, arrow pointing up at the field |
| `set_error_state` / `has_error_state` | `ui form .field.error` | `#FFF6F6` background, `#E0B4B4` border, `#9F3A38` text |
| `FocusFade` | `transition: color .1s ease, border-color .1s ease` | QSS has no transitions; one helper animates any input's border colour on focus in/out |
| `popup_text` | `ui popup` | Tooltip text wrapped at the popup's max width (250 px at 14 px rem, scaled) |
| `ChipEditor` / `Chip` | `ui labels` (removable `.ui.label`), keycap variant `.ui.basic.label` | Single-value lists as chips in 3 equal columns: delete x, drag (or Alt+arrows) to reorder, Delete key, `plus` icon button / Enter to add, item count; `keycap=True` with a caller-supplied add action (a key-capture button), and with `parts=` (value -> key labels) one `small basic label` keycap per key of a chord; a key never clips: the keys wrap (`FlowLayout`) and the chip grid uses fewer columns when a chord does not fit one line. Same API as `ListEditor` |
| `FlowLayout` | CSS `flex-wrap: wrap` | Items at their size hints, left to right, wrapping to a new line; minimum width = the widest item, height depends on width (`heightForWidth`). No look of its own |
| `LabeledInput` | `ui labeled right labeled input` | Stays in `semantic_qt.labeled_input` for the 修正 page's statistics (an icon label first, the unit label last); a number input's unit is `NumberInput(unit=...)` since #207 |
| `FieldRow` / `RowLayout` | `ui equal width fields` + `stackable` | Fields side by side in one row, an equal column each, the label above its control as in a stacked form; where a column would be narrower than the widest field's size hint they stack (Fomantic's media query, here the row's own width). No look of its own |
| `IconLabel` | `ui labeled input` (label first) | A filled label that holds only an icon, the first part of a `LabeledInput` with an `icon` (the correction page's statistics). The dropdown behind an icon label is fomantic-qt's `Dropdown(label_icon=...)` since #200 |
| `PathField` | `ui action file input` | Read-only path display (「預設（目前：…）」 when null), 「瀏覽…」 native picker, 「清除」; never takes a typed path; `validate` shows a problem without dropping the value |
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
  (toggle cells) paint at Semantic's 0.5 opacity.
- No transitions in QSS: `FocusFade` animates with `QVariantAnimation`.
- Tooltips are Fomantic popups since #25 (`ui/widgets/tooltip_popup.py`); what is left on QToolTip
  (rich text, pop-up windows) follows. Qt only wraps rich-text tooltips, so `popup_text` emits a fixed-width table cell
  when the text is longer than the popup's max width. Qt's tooltip label adds a margin of
  `1 + PM_ToolTipLabelFrameWidth`, which under a stylesheet repeats the padding; the stylesheet
  sets `qproperty-margin: 0`.
- Scroll bars: `QScrollBar::handle:!active` describes the handle, not the window, so the
  window-inactive thumb is set by `ScrollbarFade`.
