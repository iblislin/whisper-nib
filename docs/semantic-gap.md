# Semantic gap inventory (rc.5 item 2)

Every element of every WhisperNib window and state, found two independent ways, mapped to the Fomantic UI component and variation it stands for, with its status and its hover / active / focus / disabled / loading states. **Generated** by `tools/semantic_gap.py --doc docs/semantic-gap.md` from the live widget-tree walk, the source scan and the hand-kept registry `tools/semantic_gap_elements.py`; `tests/test_semantic_gap.py` fails when this file is stale, a walked widget has no registry entry, or a declared state disagrees with the stylesheet. Do not edit by hand.

## Summary

Counted per element KIND (containers are not counted); the platform elements deliberately left native are in the count.

| | harness | styled | plain | total |
|---|---|---|---|---|
| start of rc.5 | 11 | 39 | 7 | 57 |
| after rc.5 | 11 | 42 | 4 | 57 |

Both rows are computed from the registry as it is now. Since #16 (Task A3) `harness` means the widget IS a `fomantic_qt` class, so the 13 elements that were `harness` (verified against a fomantic-qt harness, still drawn by an app-owned widget) at the end of rc.5 count as `styled` in both rows until their family task of the adoption plan lands; the rc.5 figures were 13 harness / 35 styled / 4 plain.

The walk covered **29** scenes. Widgets of a `plain` element in them: none. (Widget counts are not in this document: they follow the machine, e.g. how many rows the diagnostics table has; `tools/semantic_gap.py --walk` prints them.)

States still **missing** where Fomantic defines them and the application can reach them: 0.

## Legend

- **harness**: the widget IS a `fomantic_qt` class (the walk reports it as `fomantic_qt.<module>.<Class>`, #16) and fomantic-qt (`coverage.yaml`) has a component with a harness for this component AND variation; the row names it. An element still drawn by an app-owned widget is `styled`, with `harness after #16 F<n>` in its notes.
- **styled**: approximated by our theme (values from the Fomantic CSS, `docs/ui-theme.md`), no harness verifies this variation, or the element is app-specific.
- **plain**: the plain Qt look, or absent where Fomantic has the element.
- states: `yes` present; **no** missing (Fomantic defines it and the application can reach it); `n/a` Fomantic has none for this component or the application never shows it. `active` is the pressed look, or the selected / on look Fomantic calls `.active`.
- **how the states are known**: `qss` = read from the stylesheet rules that reach the live widgets (the tool checks them on every run; a widget-local stylesheet that sets the same property beats the application sheet, so such a case is listed under *masked*); `painted` = a custom `paintEvent`, read from the code named in the notes.

## Elements

| Element | Fomantic component: variation | Status | Harness row | hover | active | focus | disabled | loading | In the walk | Fixed in rc.5 |
|---|---|---|---|---|---|---|---|---|---|---|
| Button (grey, primary, basic, red) | elements/button: ui button, ui primary button, ui basic button, ui icon button, ui loading button | harness | button | yes | yes | yes | yes | yes | seen in 25 scenes | loading: `Button.set_loading` (button.css `.ui.loading.button`); icon button: fomantic-qt's own padding |
| Button group (choose a state) | elements/button: ui buttons (the selected member primary) | styled |  | yes | yes | yes | yes | n/a | seen in 9 scenes |  |
| Labeled button group (choose a state) | elements/button: ui labeled button (a basic label joined to a button), as a choice | styled |  | yes | yes | yes | yes | n/a | seen in 6 scenes |  |
| Button group (actions) | elements/button: ui buttons (grey + primary) | styled |  | yes | yes | yes | yes | n/a | seen in 4 scenes |  |
| Vertical tab item | collections/menu: ui vertical tabular menu .item | styled |  | yes | yes | yes | yes | n/a | seen in 1 scene |  |
| Tabs of a page | collections/menu: ui tabular menu | styled |  | yes | yes | yes | n/a | n/a | seen in 1 scene |  |
| Chip delete icon | elements/label: .delete.icon | styled |  | yes | n/a | n/a | n/a | n/a | seen in 2 scenes |  |
| Toggle | modules/checkbox: ui toggle checkbox | harness | checkbox | yes | yes | yes | yes | n/a | seen in 8 scenes | active: the pressed label text (checkbox.css `input:active ~ label`) |
| Text input | elements/input: ui input | harness | input | n/a | n/a | yes | yes | n/a | seen in 6 scenes |  |
| Plain line edit (list editor) | elements/input: ui input | styled |  | yes | n/a | yes | yes | n/a | seen in 1 scene | hover: border rgba(34,36,38,.35) (input.css `input:hover:not(:focus)`) |
| Number input | elements/input: ui input (type=number) | harness | number-input | n/a | n/a | yes | yes | n/a | seen in 6 scenes |  |
| Textarea | collections/form: ui form textarea | styled |  | yes | n/a | yes | yes | n/a | seen in 1 scene | hover (as the text input) |
| Text with a path | collections/message: the text of a ui message | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Plain text box | collections/form: ui form textarea | styled |  | yes | n/a | yes | yes | n/a | seen in 4 scenes | hover (as the text input) |
| Dropdown | modules/dropdown: ui selection dropdown | harness | dropdown | yes | yes | yes | yes | n/a | seen in 3 scenes |  |
| Field (label above its control) | collections/form: ui form .field | harness | form-field | n/a | n/a | n/a | yes | n/a | seen in 7 scenes |  |
| Field wrapper (whole-row hover, bar, hint) | collections/table: ui selectable table row (the hover); the app's own bar and hint | styled |  | yes | n/a | n/a | yes | n/a | seen in 9 scenes |  |
| Field help line | globals/site: muted text colour | styled |  | n/a | n/a | n/a | yes | n/a | seen in 9 scenes |  |
| Table group title with a note | modules/accordion: the summary of fomantic-qt's title (0.875em, muted) | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Field note line | elements/header: ui orange / ui red header text colours | styled |  | n/a | n/a | n/a | yes | n/a | seen in 2 scenes |  |
| Error prompt (editors) | collections/form: .field .pointing.prompt.label | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 7 scenes |  |
| Keycap | elements/label: ui small basic label | styled |  | n/a | n/a | n/a | yes | n/a | seen in 3 scenes |  |
| Chip | elements/label: ui label with a delete icon (a keycap chip: ui basic label) | styled |  | n/a | n/a | yes | n/a | n/a | seen in 2 scenes |  |
| Table | collections/table: ui compact celled striped selectable table, with collapsible group rows | harness | table | yes | yes | yes | n/a | n/a | seen in 12 scenes |  |
| Table as an item view | collections/table: ui compact celled striped selectable table | styled |  | yes | n/a | yes | n/a | n/a | seen in 1 scene |  |
| List editor rows | collections/table: ui selectable table rows | styled |  | yes | yes | yes | yes | n/a | seen in 1 scene |  |
| History list | collections/table: ui selectable table rows | styled |  | yes | yes | yes | yes | n/a | seen in 2 scenes | the generic `QListWidget::item` rules exist, so a list needs no local sheet |
| Message | collections/message: ui info / warning / positive message | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 14 scenes |  |
| Modal | modules/modal: ui tiny modal | harness | modal | n/a | n/a | n/a | n/a | n/a | seen in 6 scenes |  |
| Modal adapter (window and plumbing) | modules/modal: ui tiny modal | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 5 scenes |  |
| Modal dimmer | modules/dimmer: ui page dimmer | styled |  | n/a | n/a | n/a | n/a | n/a | not a widget in the tree | was plain; the element did not exist: a modal was a bare window over the app |
| Page picture under a fading modal | modules/dimmer: the page under ui page dimmer | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Leaving rows (correction list) | modules/transition: fly out, for one row of a list | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 3 scenes |  |
| Text loader | elements/loader: ui text loader (in a ui active inverted dimmer) | styled |  | n/a | n/a | n/a | n/a | n/a | not a widget in the tree | was plain; the element did not exist: a reload showed only a message on the 狀態 page |
| Download row | no Fomantic element: ui primary progress, ui text and a ui button | styled |  | yes | yes | yes | n/a | n/a | seen in 9 scenes |  |
| Accordion | modules/accordion: ui accordion (one title, a table as its content) | styled |  | n/a | yes | yes | n/a | n/a | not a widget in the tree |  |
| Ratio bar (two segments) | modules/progress: ui multiple small progress | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Tooltip | modules/popup: ui popup | styled |  | n/a | n/a | n/a | n/a | n/a | not a widget in the tree |  |
| Dividing header | elements/header: ui dividing header | harness | header | n/a | n/a | n/a | n/a | n/a | seen in 9 scenes |  |
| Vertical tabs pane | elements/segment: ui attached segment | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Mode segment | elements/segment: ui bottom attached segment (under top attached buttons) | harness | segment | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Scroll bar | globals/site: custom scrollbar | styled |  | yes | n/a | n/a | n/a | n/a | seen in 21 scenes |  |
| Plain text | globals/site: body text | styled |  | n/a | n/a | n/a | yes | n/a | seen in 25 scenes | was plain; the palette text colour is Semantic's rgba(0,0,0,.87), not pure black |
| Waveform seek bar | modules/slider: ui slider | styled |  | n/a | n/a | yes | yes | n/a | seen in 2 scenes | disabled: painted at 0.5 opacity (slider.css `.ui.disabled.slider`) |
| Slider | modules/slider: ui slider | harness | slider | yes | n/a | yes | yes | n/a | seen in 1 scene |  |
| Status dot | elements/label: ui empty circular green label | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Recording badge | elements/label: ui red label with an icon | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Label style cards | views/card: ui cards, one selectable | styled |  | n/a | n/a | yes | yes | n/a | seen in 1 scene |  |
| Page logo | elements/image: ui centered image | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 3 scenes |  |
| Activity heatmap grid | none (Fomantic has no calendar heatmap) | styled |  | yes | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Token rate chart | none (Fomantic has no chart) | styled |  | yes | n/a | n/a | n/a | n/a | seen in 1 scene |  |
| Tray menu | modules/dropdown: ui dropdown .menu | styled |  | yes | n/a | n/a | yes | n/a | seen in 3 scenes |  |
| Shortcut key table | collections/table: ui table | styled |  | n/a | n/a | n/a | n/a | n/a | seen in 2 scenes |  |

Notes per element:

- **Button (grey, primary, basic, red)**: #199 (#16 F2, fomantic-qt row `button`): `ui/widgets/buttons.py` `Button` is a subclass of fomantic-qt's `Button` (grey, primary, basic, red; the icon button, the icon before the text and `set_icon`, `circular`, `set_menu`, `set_loading`), every action button of the app. The red destructive button (#103, #128), the circular play button of the recording timeline, the dev menu button of the recent errors, KeyCaptureButton (it shows the pressed look while it records) and the members of a button group are these buttons too. The few raw QPushButtons left (the colour swatches, the vertical tab items, the chip delete icon) keep the stylesheet
- **Button group (choose a state)**: #199: `ui/widgets/buttons.py` `ButtonGroup`, a row of the app's fomantic-qt buttons; fomantic-qt's own `ButtonGroup` marks the chosen member `.active` (grey) and wraps at the ends, the app's chosen one is primary, the arrows stop at the ends, Home / End jump, an option can be greyed or hidden
- **Labeled button group (choose a state)**: 0.2.2 #73, #199: `LabeledButtonGroup`, a ButtonGroup whose options are fomantic-qt's `LabeledButton`s (a button with a basic label, the unit, joined to its right); the chosen one is primary; the buttons are the Button states, the label has none
- **Button group (actions)**: #199: `Buttons` sets the corners (`Button.set_corners`) so only the group's outer ones are round. SkillButtons (ui/skill_buttons.py, #128) is this group for 「安裝到 Claude Code」: a grey button and an icon-only red trash button
- **Vertical tab item**: stays app-side after #16 F7: fomantic-qt 0.8.0's `Menu` has no icon items in a vertical menu (ValueError), a fixed 15rem width, no group headers, hidden items, dot marks, keyboard focus or moving highlight; the active item's box is one widget that glides from item to item (#147), drawn by the same qss
- **Tabs of a page**: ui/widgets/tab_menu.py (#224, the 「詞庫」 page): fomantic-qt's `Menu` as one tab stop with Left / Right / Home / End and a focus frame (an extension: an `a.item` without an href takes no focus)
- **Chip delete icon**: opacity .5, 1 under the pointer (ChipEditor._DeleteButton.paintEvent); the chip is the keyboard stop
- **Toggle**: #198 (fomantic-qt row `checkbox`, 0.8.1): `ui/widgets/toggle.py` is a `Toggle(Checkbox)` adapter that keeps `Toggle(text, checked)`; the list editor's toggle cells are `checkbox.paint_toggle`. The label text .95 black while pressed or on (checkbox.css `input:active ~ label`) is the module's own. One deviation in the adapter: Enter is not taken (the window's default button gets it; the module toggles on it)
- **Text input**: #16 F3 (fomantic-qt row `input`): `ui/widgets/inputs.py` `TextInput` is `Input(fluid=True)` with the names of a `QLineEdit`; `ui/widgets/stat_input.py` `StatInput` is the same input with a label on each side (#207, the statistics of the 修正 page, fomantic-qt 0.14.0). Fomantic's input has no hover rule (the stylesheet input darkened its border under the pointer); `:active` is overridden by `:focus` (later in input.css) and a pressed input is always focused, so it is never visible. The path field, 詞庫's field for a new word (#276) and the chip editor's (#460) are `ui action input`: the same `Input` with `Button`s attached (`set_action`)
- **Plain line edit (list editor)**: the add row of a list editor stays on the stylesheet (fomantic-qt's `Input` has no icon-and-button row to put in a table cell)
- **Number input**: #207 (fomantic-qt row `number-input`): `ui/widgets/number_input.py` `NumberInput` and `DecimalInput` keep the names of a `QSpinBox`; the unit is the module's right label (`ui right labeled input`). Fomantic's input has no hover rule, so the border no longer darkens under the pointer
- **Text with a path**: #510: an app widget, a read-only text control for a text that names a path, because the library's label breaks between words only. It has no box and looks like that label; `Message` and `Modal` take it with `anywhere=True`
- **Plain text box**: border, radius and focus colour only (no padding rule, so a window may size the box from the font)
- **Dropdown**: #16 F3 (fomantic-qt row `dropdown`, 0.12.0): `ui/widgets/inputs.py` `Dropdown` and `EditableDropdown` hold fomantic-qt's box and add the items with any value, the wheel that edits only while focused and the cut-off of a long label. Everything else is the box's: the scrolling menu of the languages, the menu opening upward inside the window, disabled and hidden items with their tooltip, the error state, type-ahead, `search` with `allow_additions` (the API model name, `clearable`) and the icon label of the sound-device dropdown (`label_icon`); `active` is the open look
- **Field (label above its control)**: #16 F4 (fomantic-qt row `form-field`, 0.13.0): `ui/widgets/form.py` `Field` holds a `FormField` (the label, its error colour, the pointing prompt that scales in, the label row's widgets, the field with no label, the control that wraps) and adds what Fomantic has no counterpart for, below
- **Field wrapper (whole-row hover, bar, hint)**: the app's composition around the `FormField` (#16 F4). hover is the whole-row selectable-table highlight; the 「需要重新啟動」 badge is a `Label`; `QLabel[field-label]` is the bold title of the rows that are not a `Field` (the model list, the choice modal)
- **Table group title with a note**: 「另一種選擇」 in the model list: fomantic-qt paints a summary only for a row that folds, and cuts it; this one wraps
- **Field note line**: a live line under a control (the token counters): hint grey, bold orange from the warning level, bold red at the error level; the text always says why
- **Error prompt (editors)**: the prompt under a list editor, the chip editor and the path field; a `Field` shows its own (fomantic-qt's `FormField`, #16 F4). harness after those editors move
- **Keycap**: harness after #16 (fomantic-qt row `label`; no family task yet in the plan)
- **Chip**: the harness has no delete icon yet; a chip has no hover look in Fomantic (only a link label has)
- **Table**: #205 (#16 F8): ui/widgets/table.py over fomantic-qt's `Table`, every cell painted by it; every table of the app but the recent errors (an item view, below). The `active` row is the open transcript (`tr.active`). A group title row may be collapsible (the whisper.cpp list's 「舊版」, #188): the accordion's chevron, summary, slide and focusable row (Tab, Enter / Space), an extension (deviation `table-collapsible-rows`); `_GroupClip` holds the widgets of a group's rows. `harness` since #198: the walk reports the app's subclass as the fomantic_qt class it is
- **Table as an item view**: ui/error_list.py (#110): the recent errors as a QListView with a delegate that paints the rows from the same tokens as `Table` (stripe, hover over the whole row, dividers, `.ui.compact.table td` padding), under a painted header; only the rows on screen are painted and no widget is made per row. Hover is the delegate's row under the pointer, focus a 1 px outline on the current row, and the 「詳細」「複製」 cells are painted `ui button`s (hover and pressed looks)
- **History list**: row hover and selection are now also in the application stylesheet (`QListWidget::item:hover` / `:selected`), the same values as the panel's own
- **Message**: #16 F5 (#202): every message of the program (`ui/widgets/message.py`) is fomantic-qt's `Message` (0.10.0, public API only): the box, the header and the type colours painted by it, the text in a selectable label, the row of buttons (`add_action`) its content widget, inside the box; collections/message is pending in the harness
- **Modal**: #16 F6 (#203): every modal of the program (ui/widgets/modal.py) is fomantic-qt's `Modal` (0.9.0, public API only): the dimmer and the box scaling in over the parent's window, the title painted by the box, the text and the content widget in its content area (a `QLabel`, so it is selectable and may have links), the actions fomantic-qt `Button`s (their own row)
- **Modal adapter (window and plumbing)**: ui/widgets/modal.py: the program's `Modal` is a subclass of fomantic-qt's that adds `exec()`, the roles, `confirm` / `message` and the choice of options (not dimmer-closable, selectable text, width at the configured em). With no window to be in it sits in a frameless translucent top-level (`StandaloneHost`) as wide as modal.css's computer tier needs and cut to the box with `setMask`; no styling of its own. ChoiceModal (ui/widgets/choice_modal.py) is its rows of button groups
- **Modal dimmer**: fomantic-qt's `Dimmer` (0.9.0, #16 F5, #202): the reload overlay's inverted dimmer (`ui/widgets/dimmer.py` adds the clicks it takes and the following of the window and the region), faded in over the module's 500 ms with `ease`; modals use the dimmer of fomantic-qt's `Modal`. It exists only while the reload runs, so the walk does not see it (`dimmer` is pending in the harness)
- **Page picture under a fading modal**: ui/widgets/page_picture.py (#345): a picture of the page right under the dimmer of a modal while it fades, so that Qt does not paint the page again for each frame. It looks like the page itself, has no styling of its own, and is taken away when the fade ends
- **Leaving rows (correction list)**: ui/widgets/leaving_rows.py (#346): a cover over the list that paints pictures of the rows that were deleted, for 200 ms with ease-in-out; hidden otherwise. `_PaintedRows` is never shown: it only paints those pictures. fomantic-qt's `Transition` moves a widget, and a row of a list is none. The same kind of cover for a group of the model list, `FoldSlide` (#328), exists only while it slides, so the walk does not see it
- **Text loader**: `ui/widgets/loader.py` (#16 F5, #202): fomantic-qt's `Loader` (0.10.0: the 0.6 s linear ring, its own text of up to three lines, `set_text`), centred in an inverted dimmer over the main window's content area while the engine reloads (rc.5 item 23); it exists only while the reload runs, so the walk does not see it
- **Download row**: fomantic-qt's contrib layer (#143, #144): the Updates page's download, with 「取消」 / 「重試」, and its compact form in the model lists (a tiny bar and the percentage, no button); the states are the button's. The same `Progress` is the status page's tiny share bar (`ui/widgets/tiny_progress.py`, #202) and the queue's and the export row's bar (`labelled_progress.py`)
- **Accordion**: fomantic-qt 0.7.0 (#188): the whisper.cpp model list's 「舊版」 group, closed at first; the title is focusable (Tab, Enter / Space: an extension, a `div.title` takes no focus in the browser) and carries a summary (also an extension). The harness covers the default and styled accordion, not these two options
- **Ratio bar (two segments)**: ui/ratio_bar.py (#105): fomantic-qt has one bar with a 2.5em minimum width and 2.9.4 has no multiple form, so the track and the two segments are painted from the small-progress tokens; a tooltip popup per segment, no states
- **Tooltip**: a fomantic-qt `Popup` since #25 (F10), created on demand by ui/widgets/tooltip_popup.py (no widget in the tree); rich text keeps QToolTip
- **Dividing header**: fomantic-qt's `Header(dividing=True, width=None)` inside the margins header.css gives a header (ui/widgets/header.py, #16 F7); the settings sections, the status page, the vertical tabs' group titles
- **Vertical tabs pane**: the harness has default, basic, raised, stacked and padded segments
- **Mode segment**: #207 (fomantic-qt 0.14.0 `flush=True`): `ui/widgets/attached_segment.py` `AttachedSegment` is `Segment(attached='bottom', follows_attached=True, flush=True)` under a `top attached` group; the settings of the mode it selects
- **Scroll bar**: the thumb fades 0.2 s on hover (ScrollbarFade)
- **Plain text**: text colour is the palette's WindowText
- **Waveform seek bar**: ui/widgets/waveform.py: focus ring; 0.5 opacity when disabled (slider.css); the pointing cursor is the hover cue (Fomantic's hover is the thumb's background, and there is no thumb)
- **Slider**: #16 F9: `ui/widgets/slider.py` `Slider(FomanticSlider)`, width=None so it follows its layout; the thumb lights (#F2F2F2, 0.3 s) under the pointer and while the slider has focus; disabled paints the whole slider at 0.5 opacity as one group (slider.css `.ui.disabled.slider`). The read-out beside it is a plain label inside `ui/widgets/slider.py` `LabeledSlider`
- **Recording badge**: drawn by ui/rec_indicator.py, pulses while recording (no Fomantic pulse)
- **Label style cards**: ui/style_cards.py (#255): one choice, a card per style with a moving picture painted by the real label; the chosen card has a PRIMARY border, darker with the keyboard focus
- **Page logo**: ui/app_window.py (rc.6 item 4): the engraved logo at the top of the 狀態 and 診斷 pages, rendered by icons.logo_pixmap; a picture has no states
- **Activity heatmap grid**: ui/activity_heatmap.py (#16): 53 x 7 cells in 5 levels of PRIMARY, hover ring and a popup tooltip; the metric is chosen by three widgets.LabeledButtonGroup totals under it
- **Token rate chart**: ui/token_rate_chart.py (#27): a QPainter line chart with PRIMARY area fill, Y from 0, X from dictation 1; the hovered point is ringed and named in a popup tooltip; the length is chosen by a widgets.ButtonGroup above it
- **Tray menu**: item hover is `QMenu::item:selected`; widgets.DangerMenu (#327, the menu of a record) draws the entry that deletes on the ground of a negative message

### Not widgets in the tree

| Element | Fomantic | Status | Why |
|---|---|---|---|
| Window frame and title bar | none (Fomantic has no window chrome) | plain | deliberate: regular windows use the native frame (ui-design.md, Windows and layout) |
| File picker (QFileDialog) | elements/input: ui action file input opens it | plain | deliberate: the OS picker, native on purpose (ui-design.md, allowed native exceptions) |
| Tray icon | none | plain | deliberate: not stylable; its menu is the themed Tray menu |
| Drag-and-drop drop indicator (list editor reorder) | none (Fomantic has no drag and drop) | plain | Qt's own insertion line; Fomantic defines nothing to copy |

### Containers (no look of their own, not counted)

- `AboutPage`, `ActivityHeatmap`, `ApiAccountPanel`, `AppWindow`, `CorrectionPage`, `CorrectionPanel`, `CorrectionPopup`, `Ct2ModelList`, `CursorTraceBlock`, `DiagnosticsPage`, `DictionaryPage`, `HotkeyListEditor`, `KeyCaps`, `LabelStats`, `ListenWindow`, `ModelList`, `PreviewNeeds`, `_Shown`, `ReadWindow`, `RecentErrorsBlock`, `SettingPathField`, `SoundDeviceInput`, `StateCell`, `StatusPage`, `Strip[strip]`, `StyleParts`, `TokenRateChart`, `TrainingSkillRow`, `TranscriptsPage`, `UpdateSteps`, `UpdatesBlock`, `WinHotkeyInput`, `WinHotkeyPanel`, `WaitingNote`, `widgets.AudioTimeline`, `widgets.ChipEditor`, `widgets.FieldRow`, `widgets.LabeledSlider`, `widgets.Dropdown`, `widgets.EditableDropdown`, `widgets.ListEditor`, `widgets.InkRoom`, `widgets.SwitchWithLine`, `widgets.DividingHeader`, `widgets._Header`, `widgets.VerticalTabs`, `widgets._ChipArea`, `widgets._Column[vtabs-column]`, `QScrollArea`, `QScrollArea[vtabs-scroll]`, `QStackedWidget`, `QWidget`

## Live walk, by scene

Each window, page, modal and popup is built offscreen at its minimum size in zh-TW with synthetic data (`tools/semantic_gap.py`). The main window's pages are all in its widget tree at once, so each widget is attributed to the page that holds it. Each line lists the element kinds found in that scene.

- **main window / 狀態**: Activity heatmap grid, Button (grey, primary, basic, red), Button group (choose a state), Dividing header, Field help line, Labeled button group (choose a state), Message, Page logo, Plain text, Scroll bar, Status dot, Table, Token rate chart
- **main window / 修正**: Button (grey, primary, basic, red), Button group (actions), Button group (choose a state), Dividing header, Error prompt (editors), Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), History list, Keycap, Labeled button group (choose a state), Leaving rows (correction list), Message, Number input, Plain text, Plain text box, Ratio bar (two segments), Scroll bar, Shortcut key table, Text input, Text with a path, Toggle, Waveform seek bar
- **main window / 詞庫**: Button (grey, primary, basic, red), Button group (choose a state), Download row, Error prompt (editors), Field note line, Field wrapper (whole-row hover, bar, hint), List editor rows, Message, Plain line edit (list editor), Plain text, Scroll bar, Table, Tabs of a page, Text input, Toggle
- **main window / 逐字稿**: Scroll bar
- **main window / 診斷**: Button (grey, primary, basic, red), Dividing header, Page logo, Plain text, Scroll bar, Table, Table as an item view, Toggle
- **main window / 關於**: Button (grey, primary, basic, red), Dividing header, Message, Page logo, Plain text, Scroll bar, Table
- **main window / 模型**: Button (grey, primary, basic, red), Button group (actions), Button group (choose a state), Dividing header, Download row, Dropdown, Error prompt (editors), Field (label above its control), Field help line, Field note line, Field wrapper (whole-row hover, bar, hint), Message, Mode segment, Number input, Plain text, Scroll bar, Table, Table group title with a note, Text input, Textarea, Toggle
- **main window / 錄音**: Button (grey, primary, basic, red), Button group (choose a state), Chip, Chip delete icon, Dividing header, Download row, Dropdown, Error prompt (editors), Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), Keycap, Label style cards, Labeled button group (choose a state), Message, Number input, Plain text, Scroll bar, Slider, Toggle
- **main window / 後處理**: Button (grey, primary, basic, red), Button group (choose a state), Dividing header, Dropdown, Error prompt (editors), Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), Labeled button group (choose a state), Number input, Plain text, Scroll bar, Text input, Toggle
- **main window / 其他**: Button (grey, primary, basic, red), Button group (actions), Button group (choose a state), Dividing header, Error prompt (editors), Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), Labeled button group (choose a state), Message, Number input, Plain text, Scroll bar, Text input, Toggle
- **main window / 修正**: Button (grey, primary, basic, red), Button group (actions), Button group (choose a state), Dividing header, Error prompt (editors), Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), History list, Keycap, Labeled button group (choose a state), Leaving rows (correction list), Message, Number input, Plain text, Plain text box, Ratio bar (two segments), Scroll bar, Shortcut key table, Text input, Text with a path, Toggle, Waveform seek bar
- **main window / 更新**: Button (grey, primary, basic, red), Button group (choose a state), Download row, Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), Message, Plain text, Scroll bar, Table, Toggle
- **main window / frame**: Button (grey, primary, basic, red), Button group (actions), Dividing header, Labeled button group (choose a state), Leaving rows (correction list), Message, Plain text, Scroll bar, Tray menu, Vertical tab item, Vertical tabs pane
- **correction popup**: Button (grey, primary, basic, red), History list, Keycap, Leaving rows (correction list), Message, Plain text, Plain text box, Scroll bar, Shortcut key table, Tray menu, Waveform seek bar
- **modal / confirm**: Button (grey, primary, basic, red), Modal, Modal adapter (window and plumbing), Plain text, Scroll bar
- **modal / unapplied changes**: Button (grey, primary, basic, red), Modal, Modal adapter (window and plumbing), Plain text, Scroll bar
- **modal / message**: Button (grey, primary, basic, red), Modal, Modal adapter (window and plumbing), Plain text, Scroll bar
- **modal / settings upgrade (choices)**: Button (grey, primary, basic, red), Button group (choose a state), Field help line, Field wrapper (whole-row hover, bar, hint), Modal, Modal adapter (window and plumbing), Plain text, Scroll bar
- **modal / update prompt (new model)**: Button (grey, primary, basic, red), Modal, Modal adapter (window and plumbing), Plain text, Scroll bar
- **updates page / question**: Button (grey, primary, basic, red), Download row, Message, Plain text, Table
- **updates page / download**: Button (grey, primary, basic, red), Download row, Message, Plain text, Table
- **updates page / installing**: Button (grey, primary, basic, red), Download row, Message, Plain text, Table
- **updates page / download failed**: Button (grey, primary, basic, red), Download row, Message, Plain text, Table
- **modal over a window (dimmer)**: Button (grey, primary, basic, red), Modal, Page picture under a fading modal, Plain text, Scroll bar
- **form field and progress states**: Button (grey, primary, basic, red), Chip, Chip delete icon, Download row, Error prompt (editors), Field (label above its control), Field help line, Field wrapper (whole-row hover, bar, hint), Number input, Plain text, Text input
- **eval tool / listen**: Button (grey, primary, basic, red), Plain text, Plain text box, Scroll bar, Table
- **eval tool / read**: Button (grey, primary, basic, red), Plain text, Plain text box, Scroll bar, Table
- **recording badge**: Recording badge
- **tray menu**: Tray menu

## Source scan: raw Qt widgets created outside `src/whispernib/ui/widgets/`

Every call of a `QtWidgets` widget class in `src/` (AST, not text), grouped by class. A raw widget is fine when the stylesheet styles its class; the column says which element it becomes. Each place is the file and the class or function the call is in, not a line number, so an edit elsewhere in a file leaves this section as it is; each place is listed once, sorted, and the Calls column counts every call.

| Qt class | Calls | Becomes (element) | Where |
|---|---|---|---|
| `QLabel` | 40 | Plain text (a label takes its look from its role: field label, keycap, ...) | evalset/ui.py _EvalWindow._plain_label, ui/api_account.py ApiAccountPanel.__init__, ui/api_account.py ApiAccountPanel._line, ui/app_window.py _label and 30 more |
| `QListWidget` | 1 | History list | ui/correction_panel.py CorrectionPanel.__init__ |
| `QMenu` | 3 | Tray menu | tray.py Tray.__init__, ui/dictionary_page.py DictionaryPage._build_menu, ui/recent_errors.py RecentErrorsBlock._make_trigger |
| `QScrollArea` | 4 | (a layout widget, no look of its own) | evalset/ui.py _EvalWindow._build_done_list, ui/app_window.py _scrolling, ui/dictionary_page.py DictionaryPage.__init__, ui/settings_window.py new_page |
| `QStackedWidget` | 1 | (a layout widget, no look of its own) | ui/dictionary_page.py DictionaryPage.__init__ |
| `QToolButton` | 1 | Icon button (the stylesheet's QToolButton rule; the only call is the frameless Window's close button, which no window uses in rc.5) | ui/window_base.py Window._add_close_button |
| `QWidget` | 30 | (a layout widget, no look of its own) | ui/api_account.py ApiAccountPanel.__init__, ui/app_window.py DiagnosticsPage.__init__, ui/app_window.py DiagnosticsPage._rebuild, ui/capture_block.py CaptureBlock.__init__ and 20 more |

## Deferred: needs a change outside the rc.5 item 2 fence

| Element | What it needs |
|---|---|
| Button (grey, primary, basic, red) | nothing calls `set_loading` yet: 「檢查更新」 (ui/app_window.py UpdatesBlock) could show it while a check runs |
| Table as an item view | the two buttons are painted, not `QPushButton`s: they answer the mouse and, through the row, the keyboard (Enter, Space, Ctrl+C), but are not separate stops in the tab order |
| History list | ui/correction_panel.py still gives the list and its text boxes a widget-level stylesheet (the same values); it can be deleted |
| Modal adapter (window and plumbing) | fomantic-qt has no mode for a modal in a window of its own, so the host is the program's |
| Plain text | ui/correction_panel.py and evalset/ui.py give their labels and text boxes local stylesheets with their own `color` rules (theme tokens, but set per window instead of coming from the application sheet) |
| Shortcut key table | ui/correction_panel.py builds this table by hand; the app table (ui/widgets/table.py) would give it the header, stripes and hover |

