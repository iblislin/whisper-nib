# Behavioural specification: `src/whispernib/ui/settings_window.py`

Module names in this document are relative to the `whispernib` package since #18 (the
module `x` is `whispernib.x`, and tests patch `whispernib.x.<name>`).

Status: written 2026-12-06 for the clean-room rewrite (GitHub issue #2). This document describes
what the module must do, in our own words, so that a new implementation can be written without
reading the current one. The executable form of this document is
`tests/rewrite_specs/test_settings_window_spec.py`; where the two disagree, the tests win and this
text must be fixed.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test so that changing it
is a visible, deliberate decision.

Everything this document says about *other* modules (the ui/widgets widgets, `settings_widgets`,
`config_models`, `utils.ConfigManager`, `ui.window_base`, `ui.theme`, `i18n`) is only the part of
their interface the window relies on. Those modules stay as they are; read them for details.

## 1. Purpose

`SettingsWindow` is the form that edits the program's configuration. It is generated from the
configuration schema (`ConfigManager.get_schema()`, which `config_models.ui_schema()` produces):
one scrolling tab per top-level category, one field per setting, the widget of each field chosen by
rule from the setting's type and metadata — never by the setting's name. It decides which settings
are shown, greyed out or hidden for the current values and the current platform, validates what the
widgets show, and writes the result to the configuration file (and the API key to the credential store, #48) when the
user presses 「套用」 / 「確定」. Closing with edits that were not applied asks what to do with them.

`ui.app_window.AppWindow` subclasses it and adds the status, correction, about and diagnostics
pages around the settings tabs; `main.py` talks to that subclass. The base class is also built
directly by tests.

The module also holds the helper functions that turn schema metadata into widget kinds, labels,
translated texts and display order, and the themed question 「有尚未套用的修改」.

## 2. Dependencies, environment and test seams

Imported and used (their interfaces are fixed; do not copy their code):

- `config_models`: `applicability`, `option_availability`, `conditions_of`, `has_rules`,
  `findings`, `option_error`, `no_hotkey_error`, `FORMAT_CHECKS`, `strongest_apply`,
  `apply_level`, `list_separator`, `current_environment`, `Environment`.
- `i18n`: `translate`, `QT_TRANSLATE_NOOP`, `translate_in(language, context, text)`, `LANGUAGES`
  (`('zh_TW', 'en')`).
- `icons.icon(name, size_px, colour)` for tab icons; `ui.theme` (`row_min_height()`, `px`,
  `mark`, `PRIMARY_VARIANT`, `FIELD_MARGIN_EM`); `ui.widgets` (`ButtonGroup`, `Buttons`,
  `DecimalInput`, `DividingHeader`, `Dropdown`, `Field`, `FocusFade`, `Message`, `Modal`,
  `NumberInput`, `TextArea`, `Toggle`, `VerticalTabs`, `number_with_unit`, `modal.REJECT`,
  `stylesheet.BASIC_VARIANT`, `form.qcolor`, `tokens`); `ui.window_base.Window` (the base class:
  `main_layout`, `center_on_screen()`, the class attribute `FRAMELESS`);
  `ui.settings_widgets` (`HotkeyListEditor`, `SettingPathField`, `SoundDeviceInput`,
  `WinHotkeyInput`, `WinHotkeyPanel`, `make_list_editor`).
- `utils.ConfigManager` (the facade over the configuration); `credentials` (the OS credential
  store, #48: `store`, `peek`, `CredentialError`); `app_sign_in` (#48: `forget`);
  `app_paths` (lazily, for default folders); `whisper_languages.language_options` (lazily).
- PySide6: `Qt`, `Signal`, `QGuiApplication`, and the usual widgets.

At import the module does **not** call `load_dotenv()` any more (#48): `os.environ` holds only what
the user really set, so that the environment override stays distinguishable from a key that was
read from a file; a `.env` key of an earlier version is moved into the credential store at start-up
(`credentials.migrate_dotenv`, called by `main.py`). It appends the `src` directory to `sys.path`.

Test seams a rewrite must keep, because tests patch or read them on the module object:
`credentials`, `app_sign_in`, `ask_unapplied`, `Modal`, `ConfigManager`, `translate`, `ButtonGroup` and
`QGuiApplication` are names in the module namespace; `ask_unapplied` and `credentials` are looked up as
globals at call time. The screen is read through `QGuiApplication.primaryScreen()`.
The constructor must keep working when `ConfigManager` is replaced by a fake instance
(`ConfigManager._instance`), and `ConfigManager.get_config_value` must be the way stored values
are read (a test replaces it).

`tests/test_i18n_coverage.py` parses this file and expects at least three `QPushButton(...)` calls
in it; `tests/test_settings_layout.py` fails if the file contains the names of particular settings
(the window is driven by metadata only); `tests/test_licensing.py` lists the file. These are for the
parent to keep in step with the rewrite, not behaviours of the window.

## 3. Module-level interface

### 3.1 Constants

| name | value | meaning |
|---|---|---|
| `BUTTON_GROUP_MAX_OPTIONS` | `3` | a fixed-option string setting with up to this many offered options is a button group; with exactly one more it is a button group only if its labels fit one row (§4.1) |
| `PREFERRED_SIZE` | `(700, 820)` | the form's preferred width and height (the column of tabs comes on top of the width) |
| `MINIMUM_SIZE` | `(560, 420)` | the form's minimum size (same convention) |
| `FRAME_ALLOWANCE` | `(40, 90)` | room taken out of the screen's available area for the native frame and taskbar margin |
| `TAB_ICONS` | `model_options → cpu`, `recording_options → microphone`, `post_processing → magic-wand`, `correction_popup → pencil-simple`, `misc → dots-three-circle`, `updates → arrows-clockwise` | Phosphor icon of each settings tab |
| `RESTART_BADGE` | `'Restart required'` | marked for translation (context `settings_window`) |
| `UNAPPLIED_TITLE`, `UNAPPLIED_QUESTION` | `'Unapplied changes'`, `'Some changes have not been applied yet. What should happen to them?'` | same |

The five text constants are `QT_TRANSLATE_NOOP('settings_window', …)` marks: the text is translated
where it is shown. Any rewrite must keep every user-visible string findable by `pyside6-lupdate`
(a literal inside `translate('settings_window', '…')` or a `QT_TRANSLATE_NOOP`), or the zh-TW
catalogue loses it (`tools/update_translations.py` runs lupdate with `-no-obsolete`).

### 3.2 Pure helpers

`widget_kind(meta, offered=None, fits_one_row=None) -> str | None`. The kind of input widget a
schema entry gets. `meta` is the entry (type and the optional metadata keys of
`config_models.ui()`). Rules, first match wins:

1. `in_window` is explicitly `False` → `None` (the entry is kept only so older files load); a
   truthy `hidden` → `None` too (0.2.1 #59: a real setting the window does not show).
2. type `bool` with a truthy `mode_switch` → `'button_group'` (0.2.1 #59, options `[False, True]`);
   other `bool` → `'toggle'`; `int` → `'number'`; `float` → `'decimal'`; `'place'` → `'place'`
   (#254: a place on the screen, `{x, y}`, set by a button); any other type that is not `str` (or
   missing) → `None`.
3. For `str`:
   - `list == 'hotkeys'` → `'hotkey_list'`; any other truthy `list` → `'list'`; (rc.8: a `list`
     setting has type `'list'`, a list of strings; that type, or `str`, with a truthy `list` gives
     these two kinds, tested before the `str` rules);
   - truthy `hotkey` → `'hotkey'`;
   - `options_from == 'sound_devices'` → `'sound_device'`; any other truthy `options_from` →
     `'dropdown'` (even when `options` is also present);
   - `'options'` present (even empty) → count = `len(offered)` when `offered` is given, else
     `len(options)`. Count ≤ 3 → `'button_group'`; count == 4 and `fits_one_row` is given and
     returns a truthy value → `'button_group'`; otherwise → `'dropdown'`. `fits_one_row` is only
     called when the count is exactly 4;
   - truthy `suggestions` → `'editable_dropdown'`; truthy `rows` → `'textarea'`; truthy `path` →
     `'path'`; else `'line_edit'`.

`options_from(name) -> [(value, label)]`: for `'whisper_languages'` the list of
`whisper_languages.language_options()`; any other name raises `ValueError`.

`path_default(meta)`: a zero-argument callable giving the folder a null path setting resolves to,
chosen by `meta['default_from']` (`'recordings_dir'` → `app_paths.default_recordings_dir`,
`'log_dir'` → `app_paths.default_log_dir`); `None` when there is no `default_from` or it is not one
of these.

`setting_label(key)`: underscores become spaces and the string is capitalised the way Python's
`str.capitalize` does it (first letter upper case, **the rest lower-cased**): `use_api` → `Use api`.

`setting_text(path, text)`: a schema title or description in the interface language, translated in
the context `'config:<dotted path>'`; a falsy `text` (empty, `None`) is returned as it came.

`tab_title(category)`: `translate('config:tabs', setting_label(category))`.

`reason_text(reason)` / `section_title(title)`: translate in the context `'config_models'`; a falsy
input is returned as it came.

`option_label(path, meta, option, language=None)`: what an option of a fixed-option setting reads
as. If `meta['option_labels']` has an entry for the option: that text translated in the context
`'config:<path>'` — in the installed language, or, when `language` (`'zh_TW'` or `'en'`) is given,
in that language whichever one is installed (`i18n.translate_in`; a text the catalogue lacks comes
back as its English source). Otherwise `str(option)` (so `True` reads `'True'`).

`option_help(path, meta, option)`: the translated (context `'config:<path>'`) one-line description
`meta['option_help'][option]`, or `''` when the setting has none or none for that option.

`ordered_settings(settings) -> [(sub_category, key, meta)]`: the display order of one schema
category. A category maps names either to a setting directly (a dict holding `'value'`;
`sub_category` is then `None`) or to a group of settings. Start from schema order, then:

1. **Sections**: an entry whose `meta['section']` equals that of an earlier entry is inserted right
   after the last entry already placed with the same section (so the members of a section are
   gathered at the place of the section's first member, keeping their relative order; this also
   works across groups).
2. **`display_after`**: each entry with `display_after` (`'<sub>.<key>'`, or just `'<key>'` for a
   setting held directly by the category) is taken out and put right after that target. A target
   that is not in the category leaves the entry where it was. Entries are processed in their
   current order, recomputing positions each time.

`model_option_visible(sub_category, key, use_api, backend)`: whether
`model_options.<sub_category>.<key>` (or `model_options.<key>` when `sub_category` is falsy) belongs
to the mode `(use_api, backend)` — the mode part of `config_models.applicability()`: it is
`not applicability(...).hidden`, evaluated for `use_api` on/off and
`model_options.local.backend == backend`. (Kept because a test pins it.)

`tab_icon(name, base_px) -> QIcon`: the column icon of a settings tab or window page: the Phosphor
icon named `TAB_ICONS[name]` (or `name` itself when it is not in the table), drawn at the vertical
tabs' icon size for `base_px` in the item text colour. Also imported by `ui.app_window`.

### 3.3 `ask_unapplied(parent) -> 'apply' | 'discard' | 'keep'`

Shows the themed question as a `Modal` (title `Unapplied changes`, text `Some changes have not been
applied yet. What should happen to them?`, parent `parent`) with three actions in this order:
`Discard changes` (role `'discard'`), `Keep editing` (the dialog's reject role) and `Apply and
close` (role `'apply'`, the **primary** action, which Enter takes). It runs the modal, reads the
role of the clicked action, deletes the modal (also when running it raised) and returns `'apply'`
or `'discard'` for those roles and `'keep'` for anything else, including closing the dialog with
Esc.

## 4. The setting objects

`window.settings` is a dict `{dotted path: Setting}` in display order (the tabs' order, and in
each tab `ordered_settings` order). A `Setting` pairs one schema entry with its widget and
`Field`, and gives every kind of widget the same read / write / validate interface. The class is
named `Setting` and built as `Setting(window, category, sub_category, key, meta)`; callers only
use the objects found in `window.settings`.

Attributes: `window`, `category`, `sub_category` (or `None`), `key`, `meta` (the schema entry),
`path` (dotted, without empty parts), `prefix` (the same with underscores), `kind` (§4.1),
`label`, `widget`, `field`, `extra_option` (§4.3).

### 4.1 Widget kind

`kind` is `widget_kind(meta, offered, fits_one_row)` where, for a setting that has fixed `options`
and no `options_from`, `offered` is the list of options this platform offers (§4.4, computed from
the stored value) and `fits_one_row` measures whether those options' labels fit one row in
**every** language: it is true only if `window.row_fits(labels)` (in a mode segment, §6.2:
`window.row_fits(labels, depth)`, depth = `window.mode_depth(keys)`) is true for each language in
`i18n.LANGUAGES`, with the labels as `option_label(path, meta, option, language)` gives them. So the
choice never depends on the interface language; one failing language makes it a dropdown. The fit
check runs only for exactly four offered options.

A setting whose `widget_kind` is `None` has no widget and is not in `window.settings` at all.

### 4.2 Widget, label and field by kind

All stored values come from `window.get_config_value(...)` (§7.1): the configuration's value, or the
entry's schema default when the configuration has none (`None`).

| kind | widget built | notes |
|---|---|---|
| `toggle` | `Toggle(label, bool(value))` | the label is the toggle's own text; the field has **no** separate label |
| `number` | `NumberInput(min, max, step, value)`; with a unit, `number_with_unit(min, max, step, value, unit)` (a `LabeledInput`) | range from `min` / `max` / `step`, defaults `0`, `2**31 - 1`, `1`; the unit is `meta['suffix']` stripped, used when non-empty |
| `decimal` | `DecimalInput(min, max, step, decimals, value)`; with a unit, `number_with_unit(..., unit, decimals=decimals)` | defaults `0.0`, `1.0`, `0.1`, `2` decimals |
| `button_group` | `ButtonGroup([(option, label)...], value)` over the offered options, plus the stored value if not among them (§4.3) | labels from `option_label`; greyed options per §4.4 |
| `dropdown` | `Dropdown(items, value)`, not editable | items are `(value, label)`: the `options_from` provider's list, or the offered options with their labels; extra stored value per §4.3; greyed items per §4.4 |
| `editable_dropdown` | `Dropdown(suggestions, value, editable=True)` | any typed text is a value |
| `textarea` | `TextArea(value or '', rows)` | `rows` from the metadata, default 4 |
| `list` | `settings_widgets.make_list_editor(meta['list'])`, then `set_value(value)` | `ordered` / `set` → chip grid; `replacements` → pair-list editor |
| `hotkey_list` | `HotkeyListEditor(window.capture_source_for_widgets)`, then `set_value(value)` | the editor inside it is `.editor`, the record button `.capture` |
| `hotkey` | `WinHotkeyInput(window.capture_source_for_widgets)`, then `set_text(value)` | `.capture`, `.display` |
| `sound_device` | `SoundDeviceInput()`, then `set_value(value)` | |
| `path` | `SettingPathField(meta['path'], default_text=path_default(meta), unset_text=meta['unset_text'] (or `None`), env=meta['env'] (or `None`))`, then `set_value(value)` | a read-only path display plus pickers; the user cannot type a path |
| `line_edit` | `QLineEdit(text)` where a stored `None` is `''` and other values are `str(value)`; a `FocusFade` is installed on it | with `secret` true: password echo, the text is always `''` and a placeholder says what is in use (§8.5) |

The widget's object name is `<prefix>_input` where the prefix is the dotted path with underscores
(`model_options_use_api_input`, `misc_log_dir_input`). Tests and `AppWindow` find widgets by these
names, so they are fixed.

The **`Field`** around it (`ui.widgets.form.Field(label, widget, description,
min_control_height=theme.row_min_height(), stretch_control=...)`):

- `label`: `setting_text(path, meta['title'] or setting_label(key))` — the schema title in the
  interface language, or a title made from the key when the schema has none. A toggle passes no
  label to the field (its own text is the label); the `Setting.label` attribute is still that
  text.
- `description`: `setting_text(path, meta['description'] or '')`; the field shows it as the tooltip
  of the label and the input (the Field does that itself).
- `stretch_control` is false for `toggle` and `button_group` (they keep their natural width, left
  aligned) and true for all other kinds (they fill the row). (A button group's own size policy
  already caps its width, so for it the flag is not visible; a toggle's and every other kind's is.)
- object names: the field `<prefix>_field`, and (when it has a label) `<prefix>_label` for the
  widget that draws the label, which since #16 F4 is fomantic-qt's `FormField` inside the field
  (`field.form`; `field.label_text()` is the text, `None` for a toggle).
- **Restart badge**: when `meta['apply'] == 'restart'` the field shows the badge `Restart required`
  (`field.set_badge(translate('settings_window', 'Restart required'))`). No other setting carries a
  badge. (This looks at the metadata only, so it also works for entries the models do not know.)
- **Error targets** (the widget that turns red when the field is in error): by default the control
  itself; for `line_edit` the line edit; for `hotkey` the read-only `display` box; for `path` the
  `PathField`, whose display is red for the form's error or for the path's own problem (#286); for
  `list` and `hotkey_list` the editor's own list view or chip area (a pair table's `view`, else
  the chip editor's `area`), found inside the widget.
- **Option help**: when the entry has `option_help`, every change signal of the setting (§4.5)
  re-runs `show_option_help()`, which gives the field the help sentence of the currently selected
  option as its hint (`Field.set_hint`; the hint line is hidden when empty), and it is run once at
  the start. A selected option without a sentence clears the hint. For a mode switch the hint line is
  the first line of the attached segment (§6.2).

**A setting beside another** (#254, `meta['beside']`, the other setting's dotted path): it has no
field of its own. Its widget (object name `<prefix>_input`) is added to the named setting's field
with `Field.add_beside`, and `Setting.field` IS that field, so the orange bar, the error message
and the tooltip are shared: the field is marked while either setting is unapplied, and shows the
first error of the two. `Setting.control` is the setting's own widget (else the field's control).
Its `applies_when` / `requires` enable or grey its own widget only; while greyed, that widget's
tooltip is the reason, else the field's text. Settings with `beside` are made
after the others of their tab, add no section header and nothing to the page's layout. The kind
`place` builds `PlaceButton(value)` (`ui/place_button.py`: `value()`, `set_value()`, `changed`,
`clicked`), and its `follow(option, applied)` is told what the setting beside it shows and its value
in force: the first time `custom` is chosen while the place is still the default, the form takes the
place of the fixed position in force (none, the top, when that is `custom` or unknown).

### 4.3 A stored value that is not an option

For `button_group` and `dropdown` (fixed `options`, or an `options_from` provider): if the stored
value (after the on/off coercion of §4.4) is not among the offered options and is not `None`, it is
appended as one more choice and **selected**, and `extra_option` is set to it. Dropdown text of that
choice: `'{value} (not an available option)'` (context `settings_window`); a button group shows the
value itself. A `None` stored value is never an extra option (the languages dropdown stores `None`
for auto-detect). In all other cases `extra_option` is `None`.

While the setting's current value equals `extra_option`, `validate()` returns
`config_models.option_error(extra_option)`. Choosing a real option clears the error; the extra
choice stays in the widget.

### 4.4 Offered options, greying, the on/off quirk

For a fixed-option setting (not `options_from`), `config_models.option_availability(keys,
window.environment)` says per option whether it applies and whether it is hidden:

- an option of another platform (verdict hidden) is **not offered** — it neither appears nor counts
  — **unless it is the stored value**, in which case it stays and is greyed;
- an option whose requirement is missing (verdict not applying, not hidden) is offered and **greyed
  with the reason**, and counts;
- a greyed button-group option is disabled with `set_option_enabled(option, False, reason)`; a
  greyed dropdown item has its model item disabled and the reason as its tooltip; the reason is
  `reason_text(verdict.reason)`. The selection is never moved by greying: a stored value that is
  greyed stays selected.

So `post_processing.input_method` is a two-option button group on Windows although the schema lists
four, and a four-option choice (button group or dropdown by the fit rule) on Linux with ydotool and
dotool greyed when they are missing.

**[QUIRK] YAML 1.1 on/off.** If the stored value is the boolean `True` / `False` and the setting's
options include both the strings `'on'` and `'off'`, the value is read as `'on'` / `'off'`
(`whispercpp.flash_attn: off` is parsed by YAML as `False`). The same coercion is applied in
`set_value` for button groups and dropdowns.

### 4.5 Reading and writing values

Every kind supports these (the table gives what each returns):

- `changed_signals() -> [Signal]`: the signals that mean "the user changed this": toggle →
  `toggled`; number / decimal → `valueChanged` **and** the line edit's `textChanged` (so half-typed
  text counts); button group → `valueChanged`; dropdown → `currentIndexChanged`; editable
  dropdown → `currentIndexChanged` and `editTextChanged`; textarea → `textChanged`; list → the
  editor's `changed`; hotkey list → the inner editor's `changed`; hotkey, sound device and path →
  their `changed`; line edit → `textChanged`.
- `raw()`: what the widget shows, untyped, **never raising on half-typed input**: toggle → bool;
  number / decimal → the line edit's **text** (a string); button group, dropdown, editable
  dropdown, sound device → the widget's `value()`; textarea → the plain text; list, hotkey list,
  hotkey, path, line edit → the widget's `text()`; list and hotkey list → `list_items(widget.value())`, the
  list of items (rc.8).
- `peek()`: the typed value now, without committing pending list input: for `list` and
  `hotkey_list`, `raw()` (the list, `[]` when empty); for everything else `value()`. Run on every edit,
  for validation.
- `value()`: the typed value to store: toggle → bool; number → int; decimal → float; button group,
  dropdown, sound device → the widget's value; editable dropdown → the value, **`None` when empty**;
  textarea → the text, `None` when empty; list → first **commits pending input** (`flush()` of
  the list editor; the hotkey list flushes its inner editor), then `raw()` (a list, `[]` when empty);
  hotkey, path, line edit → `raw()` or `None` when empty (so a cleared line edit stores `None`).
- `set_value(value)`: first, for every kind except dropdown, button group, sound device, list,
  hotkey list and hotkey: a `None` value is replaced by the entry's schema default
  (`meta['value']`). Then: toggle → checked iff the value is truthy; number → the value as an int
  (`0` when falsy); decimal → the value as a float (`0.0` when falsy); button group → select the
  option (the on/off coercion applies; a value that is not among the options **leaves the
  selection where it is**, so `None` changes nothing); dropdown / editable dropdown → select it
  (coercion over the item values; a value not in a non-editable dropdown selects the first item,
  so `None` selects the first item; an editable dropdown shows it as text); textarea → the text
  (`None` → empty); list and hotkey list → hand the value (a list of items; a legacy string is read as its items) to the
  widget's `set_value`, hotkey → `set_text` (`None` clears); sound device and path → the widget's `set_value`; secret line edit → the environment
  variable when non-empty, else the value (`None` → empty); other line edits → empty for `None`,
  else the value as text.
- `validate() -> message | None`: a message in the interface language saying what is wrong and what
  is allowed, or `None`. In this order:
  1. an `extra_option` that is the current value → `config_models.option_error(extra_option)`;
  2. number / decimal whose line edit does not hold acceptable input (empty, out of range, not a
     number): `'Enter a whole number from {low} to {high}'` (int) or `'Enter a number from {low} to
     {high}'` (decimal) with the widget's own minimum and maximum; the decimal's bounds are formatted
     with the widget's number of decimals (`0.0` to `1.0` for one decimal, `0.000` to `1.000` for
     three);
  3. list → the editor's `error()` or `None`;
  4. hotkey list → `config_models.no_hotkey_error()` when it has no rows, else the inner editor's
     `error()` or `None`;
  5. hotkey → the widget's `error()`;
  6. any entry whose `format` has a function in `config_models.FORMAT_CHECKS` (today `url`) →
     that function applied to the widget's text (the loader's own check);
  7. otherwise `None`.
- `show_option_help()`: see §4.2.

## 5. The window

### 5.1 Class and construction

`class SettingsWindow(ui.window_base.Window)`; `FRAMELESS = False` (a real window with the
platform's title bar, resizable, minimisable; the frameless 700×700 shell of the other windows hid
the bottom buttons on a 1080p screen at 125–150 % scaling).

Signals:

| signal | payload | meaning |
|---|---|---|
| `settings_closed` | none | emitted when the window is actually closing (§9.2) |
| `settings_applied` | `str`, `list` | (strongest `apply` level of the settings Apply just changed, their dotted paths) — see §8.2 |
| `restart_requested` | none | the bottom row's restart button was pressed; what is not applied is applied while it is handled (§8.4) |

`SettingsWindow(environment=None)`:

1. calls the base class with the title `translate('settings_window', 'Settings')` and the size
   `PREFERRED_SIZE`;
2. `self.environment` = `environment` or `config_models.current_environment()`: the platform and
   capabilities the applicability rules see; tests pass fake ones;
3. `self.schema = ConfigManager.get_schema()` (raises `RuntimeError` when the ConfigManager is not
   initialised);
4. `self.capture_source = None`; `self.settings = {}`;
5. builds the UI (§5.2), wires applicability and validation (§6, §7.2);
6. `fit_to_screen()` (§10), then `mark_clean()` (§8.1).

Subclass hooks and attributes `AppWindow` relies on: `self.main_layout`, `self.tabs` (a
`VerticalTabs`), `self.tab_categories` (list of category names in schema order), `self.tab_pages`
(`{category: QScrollArea}`), `self.settings`, `self.sections`, `self.environment`,
`refresh_tabs()` (called by the subclass after it adds something to a tab), the overridable
`tab_has_extra(category)` (default `False`: "this tab holds more than its settings' fields, so keep
it visible"), `fit_to_screen()` (called again after the subclass adds tabs) and
`set_capture_source`. The subclass finds a tab's content as `tab_pages[category].widget()` and
inserts widgets into its vertical layout at index 0, so that layout must be a `QVBoxLayout` whose
items are the section headers and fields in display order, followed by one stretching spacer.
(0.2.1 #35: consecutive fields whose `ui(row=...)` names the same row are not separate items but
the `fields` of ONE `ui.widgets.field_row.FieldRow` item, in order; a field without a `row` is an item of
its own, as before.)
`refresh_tabs()` must find a tab by the identity of its scroll area (via `tabs.indexOf`), not by a
position: the subclass inserts other tabs in front.

### 5.2 Layout

`main_layout` (a vertical layout) holds, top to bottom: the `VerticalTabs`; the action bar (§5.4,
with the restart notice of §8.4). Nothing else.

**Tabs.** For each category of the schema, in schema order, one tab: a `QScrollArea` (widget
resizable, no frame, horizontal scroll bar always off) around a plain widget with a vertical layout
whose spacing is `theme.FIELD_MARGIN_EM * 0.4` em, so a long tab or a small screen never pushes the
action bar out of the window. The tab's title is `tab_title(category)`, its icon
`tab_icon(category, base)` (`base` = `max(1, fontInfo().pixelSize())`). `tab_categories` and
`tab_pages[category]` record them. After the fields comes one spacer (zero width, `FIELD_MARGIN_EM *
2` em high, minimum width policy, expanding height) so the fields stay at the top.

**Fields.** For each category, for each entry of `ordered_settings(settings)` whose `widget_kind` is
not `None` (judged without the offered-options refinement): create the `Setting`, store it under its
dotted path, add its `field` to the tab layout. The kind of the entry is thus decided in two
places: the cheap one here (does it get a widget at all) and the real one in the `Setting`.

**Section headers.** When an entry has `meta['section']` and that title differs from the title of
the section currently being built (and the entry gets a widget), a `DividingHeader` with
`section_title(title)` is added before it; its object name is
`<category>_<English title>_header` (the title with its spaces, e.g. `post_processing_Text
adjustments_header`). `self.sections` is a list of `(header, [Setting, ...])`; a setting in a
section is appended to the last entry. **[QUIRK]** "the section being built" is only updated by
entries that carry a section, so a setting without a section that `display_after` placed in the
middle of a section does not end it: the next member of that section joins the same header.
An entry without a widget never makes a header.

**Hotkey panel.** After the field of a `hotkey` setting, the window adds a
`settings_widgets.WinHotkeyPanel` and records `self.win_hotkey_panel` and
`self.win_hotkey_setting` (the `Setting`). Without a hotkey setting neither attribute exists.

### 5.3 Wiring

After the tabs and the bar exist: `wire_conditions()` (connect every controlling setting's change
signals to `refresh_conditions`, then run it once) and `wire_validation()` (connect **every**
setting's change signals to its `edited`, which calls `setting_edited(setting)`, §7.2; then run
`refresh_validation` once). All reactions are live: no
Apply is needed for a setting to hide, grey out or turn red.

### 5.4 The bottom action bar

A horizontal row below the tabs, the same on every tab:

- left: `Revert` (object name `settings_reset_button`, a plain grey button like Apply: no
  variant, no `theme.mark`; its tooltip is `Reset to saved settings`), which runs `reset_settings`;
- after it, only while something waits for a restart: the restart button joined to its notice (§8.4).
  `Revert` stays in the corner: a button does not move because a notice comes;
- a stretch;
- right: one `ui.widgets.buttons.Buttons` group (a Semantic `ui buttons`: the buttons look like one
  segmented control) with `Apply` (`settings_apply_button`, grey / no variant; runs
  `apply_settings`) then `OK` (`settings_ok_button`, **primary**; runs `ok_clicked`).

All three buttons accept Enter when focused (auto-default); `OK` is the dialog's default button.
The attributes `reset_button`, `apply_button`, `ok_button` give them. **There is no Cancel button:**
the title bar's X closes, and §9.2 asks about unapplied edits.

Texts and object names above are fixed (tests find the buttons by name).

## 6. Applicability: hide, grey out, tabs, headers

`wire_conditions()`: the controlling settings are the set of `c['setting']` over the conditions
(`config_models.conditions_of(keys)`) of every setting in the window; for each of them that is in
`window.settings`, every one of its change signals is connected to `refresh_conditions`; then
`refresh_conditions()` runs.

`refresh_conditions(*_)`: for every setting that has rules (`config_models.has_rules(keys)` —
conditions, a `platforms` list or a `requires` list):

- `verdict = config_models.applicability(keys, shown_value, window.environment)`, where `shown_value`
  is a callable giving a setting's value **as the widgets show it** (§6.1), so the rules follow
  unapplied edits;
- the field is **visible** unless `verdict.hidden`;
- the field is **enabled** when `verdict.applies or verdict.hidden`, with the tooltip reason
  `reason_text(verdict.reason)` (`field.set_enabled_with_reason(enabled, reason)`). A hidden field
  therefore stays enabled and shows no reason; a greyed field shows the reason and keeps its value
  (re-enabling restores it, nothing is cleared).

A setting without rules is **left exactly as it was created**: the field's visibility and enabled
state are not touched at all (touching them re-polishes the label and changes its font, which a test
measures). Then `refresh_tabs()` and `refresh_validation()` run.

Reasons and what hides what come from the models: another mode's settings (API vs local, the local
backend) are hidden in their mode switch's segment (§6.2), another platform's settings are hidden, a setting with a missing capability
(`requires`) or whose condition names a setting in the same mode is greyed with the reason.
Language auto-detect (`None`) keeps language-dependent settings enabled (the models list `None`
among the accepted values).

`refresh_tabs()`:
- a section header is visible iff at least one of its settings' fields is not hidden (judged by
  `isHidden()` so it works before the window is shown);
- the hotkey panel (if any) is visible iff the hotkey setting's field is not hidden **and** a hotkey
  controller has been set (§11);
- a settings tab is visible iff any of its settings' fields is not hidden (or the category holds no
  settings), **or** `tab_has_extra(category)` is true; it is hidden otherwise, found by
  `tabs.indexOf(tab_pages[category])` and `tabs.setTabVisible`.

### 6.1 `shown_value(path)`

The value of a setting as the window shows it: for a path in `window.settings`, that setting's
`peek()`; for any other path (a setting the window omits, such as `recording_options.sample_rate`),
`ConfigManager.get_config_value(*path.split('.'))`.

### 6.2 Mode switches and their attached segments (0.2.1 #59)

A setting with `mode_switch` in its metadata is built as a `ButtonGroup(..., attached='top')`
(stretched to the field's width; a bool's two options are `False` then `True`, labelled by
`option_labels`), and laid out by `build_mode_block`: a block holding the field (its bottom margin
0) and, right under the buttons, a `ui.widgets.attached_segment.AttachedSegment`, kept in `window.mode_blocks` and
`window.mode_segments` by the switch's dotted path. `fill_tab` puts every setting into a container:
`mode_container(keys, switches)` names the switch whose segment holds it (its `hide` conditions on a
mode switch of the tab; of two, the one with more such conditions of its own, i.e. the inner one),
None for the page. The containers' contents are collected in display order and laid out at the end,
because a mode's settings may be declared before their switch. Sections and rows work inside a
segment as on the page. `refresh_tabs` shows a block iff its switch's field is not hidden.
A switch with `option_help` has its hint line as
the segment's first widget, because under the buttons it would part them from the segment.

## 7. Validation

### 7.1 Reading the configuration: `get_config_value(category, sub_category, key, meta)`

A method that **does not use `self`** (tests call it unbound with `None`): asks
`ConfigManager.get_config_value(category, sub_category, key)` — or `(category, key)` when
`sub_category` is falsy — and returns `meta['value']` **only when the stored value is `None`**.
Falsy values (`False`, `0`, `''`) are kept: using `or` here once displayed an unchecked box as
checked and saved it back as `True`.

### 7.2 Validation state

`widget_config()`: a deep copy of `ConfigManager.get_config_section()` (all of the configuration,
unknown keys included) in which the leaf of every window setting is replaced by that setting's
`peek()`, creating missing parent dicts. ConfigManager's own configuration is not touched.

`model_errors() -> {dotted path: message}`: `config_models.findings(widget_config(), environment)`
reduced to a dict, **except** that a finding which does not apply (a conflict with a setting that
does not apply here) is dropped for a path that itself does apply — so the Windows-only popup hotkey
clashing with an activation key is a warning on Linux, shown only on the (hidden) popup setting and
never blocking.

`invalid_settings() -> [(Setting, message)]`: for each setting, in window order, the message is
`setting.validate()` or else `model_errors().get(path)` (the widget's own check comes first because
it understands half-typed input; the models then report what the loader would). **Every** setting's
field has its error set or cleared with that message (so hidden and greyed settings carry their
error too), but only settings whose field is **not hidden and whose control is enabled** are
returned: a hidden or greyed invalid setting never blocks.

`refresh_validation(*_)`: does nothing while the action bar does not exist yet. Otherwise it runs
`invalid_settings()` and sets: `OK` enabled iff nothing is invalid; `Apply` enabled iff nothing is
invalid **and** something is unapplied (`has_unsaved_changes()`, taken as false until the first
`mark_clean`). Both buttons get the same tooltip: empty when valid, otherwise
`Cannot apply: "{setting}" {message}` for the **first** invalid setting in window order, with the
setting's `label`.

`setting_edited(setting)` (#337): what an edit of one control does. It shows what
`refresh_validation()` would show, and checks and marks that setting only, because the message and
the mark of every other one depend on their own values. The whole form is checked instead when the
setting is one of `config_models.CAN_CLASH` (what `conflicts()` reads: the two hotkeys, the two
durations), or when a saved value has changed since the last whole check (`_mark_setting_clean`). A
setting that decides about others runs `refresh_conditions()` as well, which ends in the whole check.

## 8. What is unapplied, Apply, OK, Reset, the API key

### 8.1 Dirty tracking

`widget_values() -> {(category, sub_category, key): setting.raw()}`.

`mark_clean()`: flushes the list editors (`list`: the editor; `hotkey_list`: the inner editor),
stores `widget_values()` as the saved snapshot, and runs `refresh_validation()`. It is a snapshot of
the *widgets*, not a comparison with ConfigManager: the API key field is filled from the
environment while the configuration holds none, so comparing values with the configuration would
call a window nobody touched "changed".

`has_unsaved_changes()`: `widget_values()` differs from the snapshot — edits made since the last
Apply (or since loading / reset), and editing a value and back is clean. Numbers compare as text.

`changed_paths()`: flushes the list editors, then the dotted paths whose raw value differs from the
snapshot, in window order.

### 8.2 `apply_settings()`

Returns the strongest `apply` level of the changed settings (`'live'`, `'reload_backend'`,
`'restart'`), `''` when nothing was changed, `None` when nothing was applied: the form is invalid, or
the key or the file could not be written. The window stays open. **After `None` the settings in force
are the old ones (#400)**: the key is stored before the form's values are in force, and steps 4 and 5
are one `ConfigManager.saved_change()`, which puts everything back when one of them fails.

1. If `invalid_settings()` is not empty: return `None`; nothing is written, whatever enabled the
   call.
2. `changed = changed_paths()`; if empty: return `''` (nothing written, no signal, nothing stored).
3. **The API key (credential store, #48).** Take the form's own value of
   `model_options.api.api_key` (what was typed in the key field; the configuration's when the form
   has no such field). When it is not empty, call `credentials.store(base_url, key)` with the form's
   `model_options.api.base_url`; the store reads the value back and compares it before it returns.
   When that raises a `credentials.CredentialError`, show a `Modal.message` titled
   「Cannot save the API key」 with the error's text and return `None`: nothing is saved or in force, the
   typed key stays in the field and the form stays unapplied. When step 4 or 5 fails, the key that was there before
   is put back (`put_key_back`; none: the new one is removed). Once all is saved, call
   `app_sign_in.forget(base_url)` (#48 A6): what the app remembered of the signed-in account of
   that server (its key id, expiry, an "invalid" marker) described the OLD key. An empty field means "unchanged": nothing
   is stored, deleted or written, and `os.environ` is never touched (it holds only what the user
   set; the old step wrote the key into it, which would have shadowed the store for ever). After
   step 5 the key field is emptied (`clear_secret_fields`): the key is in the store, not on the
   screen.
4. Write **every** setting's `value()` to the configuration in **one** call,
   `ConfigManager.set_config_values([(keys, value), ...])` with `keys` a tuple of the non-empty
   parts of (category, sub_category, key) — not only the changed ones, and all at once, because the
   facade validates the result as a whole (so a hidden setting's invalid value is stored as a
   warning whatever order the settings come in). `model_options.api.api_key` is given as `None`, so
   the secret is **not written to the config file**. An edit that something else made to the
   configuration behind the window's back is therefore overwritten by what the form shows.
5. `ConfigManager.save_config()`. When step 4 or 5 raises (`utils.SAVE_ERRORS`), show 「Cannot save」
   with the error's text and return `None`. A key stored in step 3 stays stored; the same form can be
   applied again.
6. `mark_clean()` — what is on screen is now what is applied; only later edits are unapplied.
7. `level = config_models.strongest_apply(changed)`. The restart notice follows from `mark_clean()` (§8.4).
8. Emit `settings_applied(level, changed)`; return `level`.

**[QUIRK, FIXED in rc.5 item 14]** `config_models.strongest_apply` returns `None` when none of the
changed settings has an `apply` level (only possible for a setting the models do not know; every
real setting declares one, a test enforces it). The old window then emitted the empty string and
returned `None`, which `ok_clicked` and the close handler read as "invalid", so the window stayed
open although everything was saved. Now a changed setting with no apply level counts as
`restart` (it is counted by the restart notice), so the result is `'restart'` and never `None`
for a valid form.

No dialog is shown (rc.4's "saved" box is gone). A `ValueError` from the facade is not caught
(it cannot happen after step 1 unless something else changed the configuration).

### 8.3 `ok_clicked()`

Applies; then closes — **unless** the result is `None` (invalid), or it is `'restart'` and something
waits for a restart (the notice has to be seen). A result of `''`, `'live'` or `'reload_backend'` closes the window. `OK` is
enabled while the form is valid even with nothing to apply, and then just closes.

### 8.4 The restart notice (#486, #505)

`restart_pair` (fomantic-qt's `LabeledButton`, a Fomantic `ui labeled button`: one height, no gap) follows
`Revert` in the action bar, hidden while nothing waits. Its parts are `restart_now_button` (object
name `settings_restart_now_button`, a plain grey button, because a row has one main action and that
is `OK`) and `restart_notice` (the orange basic label). A click on the label does nothing: only the button acts.

- With unapplied changes, whatever they need, the button reads `Apply and restart`; else `Restart now`.
- `restart_clicked()`: flush the lists; with unapplied changes that cannot be applied (invalid, read-only)
  nothing else; then emit `restart_requested`. While that signal is handled, `settle_unapplied(program_ends=True)`
  applies the changes without a question. So whoever stays at an earlier question has applied nothing, and a
  save that fails (which it says) keeps the program.
- `apply_settings(program_ends=True)`, also for 「套用」 in the question at an exit, saves and does not emit
  `settings_applied`: an engine that starts then would be in the way of the next run of the program.
- With unapplied changes the button is disabled where `Apply` is (an invalid value, a read-only file), with
  its tooltip, and while the engine reloads. With nothing to apply it is always enabled.

The program never restarts by itself; `main.py` acts on `restart_requested`. Its other questions (a transcript that runs, a recording) come as at every restart.

What waits is one state of the program, not of a window: `ConfigManager.restart_state()`
(`restart_state.py`) keeps the configuration as the program was started with it, and the
administrator switch of Windows as one more entry. `pending_restart` is computed: the dotted paths,
in the order of the form, whose `apply_level` is `'restart'` and whose value differs from the
start, then `restart_state.ADMIN` when the switch differs. The value is the stored one, and for a setting
that is not applied yet what stands in the form. A value put back does not wait any more.

`refresh_restart_notice()` (from `show_form_state()`, so at every edit, `showEvent` and a change of the switch) sets the text
to `%n setting(s) need a restart`, the tooltip to one `• ` line per name, and the accessible
description of both widgets to the names joined with `config_models.list_separator()`.

### 8.5 The API key field

A `secret` string setting is a line edit in password echo mode that only takes input (#48): at
creation and at every `set_value` its text is `''`, whatever the configuration or the environment
holds, so a stored key is never put back on the screen and a window with a key only in the
environment or in the store is clean. A placeholder (`key_placeholder()`, which reads
`credentials.peek` — the cache, never the store itself) says what is in use: the environment
variable `OPENAI_API_KEY` when that is non-empty AND the server of the field is the OpenAI API
(`credentials.env_key_applies(base_url)`, #132: the variable is never sent to another server, so for
any other address the field does not mention it; 「a key saved here does not take effect」), else
「Saved. Type a new key to replace it.」 when a key of this server is cached, else nothing.
`reset_settings()` and "discard" therefore empty the field.

### 8.6 `reset_settings()` and `update_widgets_from_config()`

`reset_settings()`: `ConfigManager.reload_config()`, `update_widgets_from_config()`, `mark_clean()`.
It goes back to what was last applied (or loaded), not to the start. It changes nothing that is
stored, so the restart notice tells of the stored values again.

`update_widgets_from_config()`: for every setting, `set_value` with the value
`ConfigManager.get_config_value(category, [sub_category,] key)` as stored (**not** passed through
the schema-default fallback of §7.1, but `set_value` applies its own: §4.5), then
`refresh_conditions()`. It does not touch the snapshot. **[QUIRK]** a stored `None` for a button
group leaves the selection where the user put it.

`iterate_settings(func)` calls `func(widget, category, sub_category, key, meta)` for every setting;
`update_widget_value(widget, category, sub_category, key, meta)` is what it was used with; neither
has a caller outside the file. `refresh_model_option_visibility(*_)` and
`toggle_api_local_options(use_api)` are old names that just call `refresh_conditions`; they have no
caller either (§13).

## 9. Keys and closing

### 9.1 `keyPressEvent(event)`

- **Esc** closes the window like the title bar's X (through §9.2: with unapplied edits it asks).
- **Enter / Return / keypad Enter** presses `OK` — when the focus is **not** on a widget that uses
  Enter itself (line edit, spin box, text edit, plain text edit, item view, combo box, push
  button) and `OK` is enabled (pressing a disabled button does nothing anyway, so this check is
  only a guard and cannot be observed). With nothing focused it presses `OK`. A focused button handles its
  own Enter (so Enter on `Reset` resets, it does not apply).
- A repeat of Esc or Enter from a key held down does nothing (#400).
- Anything else: the default handling.

### 9.2 `closeEvent(event)`

1. Every setting whose widget has a `capture` attribute (`hotkey`, `hotkey_list`) that is recording
   a key is stopped with `stop(cancel=True)`, so closing never leaves the keyboard grabbed or the
   live hotkeys suspended.
2. If there are no unapplied edits (`has_unsaved_changes()` false): close.
3. Otherwise ask `ask_unapplied(window)` (a module-level lookup):
   - `'apply'`: `apply_settings()`; if it returns `None` (invalid: nothing written) or `'restart'`
     with something waiting (its notice has to be seen), **ignore** the close event — the window stays; otherwise close;
   - `'discard'`: `ConfigManager.reload_config()` (back to the last applied configuration),
     `update_widgets_from_config()`, `mark_clean()`, then close;
   - anything else (`'keep'`): ignore the close event; nothing changes.

   Steps 2 and 3 are `settle_unapplied(program_ends=False)`: true when nothing is unapplied any more.
   `main.py` calls it with `program_ends=True` before an exit or restart (#389); `'restart'` counts as
   settled then, because the settings are saved and the program ends. The close that `quit()` brings
   afterwards finds no edit and asks nothing.
4. Closing: emit `settings_closed`, then the base class's close handling. The window is not
   destroyed: it can be shown again, and the application keeps running (the tray's Exit quits;
   `main.py` sets that policy).

## 10. Size and position

`fit_to_screen()`: start at the preferred size but never taller or wider than the screen allows,
and keep the minimum size under it. With `available` = `QGuiApplication.primaryScreen()
.availableGeometry()` and `column` = `tabs.column_reserve()` (the width of the left column of
tabs): width = `max(1, min(PREFERRED_SIZE[0] + column, available.width() - FRAME_ALLOWANCE[0]))`,
height = `max(1, min(max(opening_height(width), minimum_height(w)), available.height() - FRAME_ALLOWANCE[1]))`;
minimum size = `(w, min(minimum_height(w), height))` with `w` = `min(MINIMUM_SIZE[0] + column +
minimum_room(), width)`; resize; then `center_on_screen()`. `AppWindow` calls it again after adding tabs.

`minimum_room()` is 0, `minimum_height(width)` is `MINIMUM_SIZE[1]` and `opening_height(width)` is
`PREFERRED_SIZE[1]` here. `AppWindow` overrides them: room for file names (#374), and the heights at which
「修正」 needs no scroll bar for the whole page (#518): with 4 rows in its list for the minimum, with all 10
for the opening. They are asked of the page's layout and of the parts around it, so they follow font and
language.

The minimum belongs to the screen that the window is on (#518). `follow_screen()` runs at each show: it
sets the minimum for that screen, cuts a window that is higher than the free area (its width stays: it may
be stretched over two screens), and listens to the screen. A change of the free area (resolution, scaling, taskbar) does the same again. When the window
is moved to another screen, only the minimum changes; a window that is smaller grows to it.

`control_width_at_minimum()`: `MINIMUM_SIZE[0] - form_overhead()`: the width a control gets in a
field on the page when the window is at its minimum width. #58 replaced the old constant
`CONTROL_WIDTH_OVERHEAD_EM` (4 em, which was 15 px too much) with `form_overhead()`, each part
measured on the real widgets (cached per window): the window layout's left + right margins, minus
the scroll-bar room the column of tabs reserves but does not show (`column_reserve() -
column_width()`), plus the tab pane's frame (`VerticalTabs.pane_frame_width()`), the vertical scroll
bar of a page (`new_page()`, the one function that makes a page, so the probe and the real pages
agree), the page body layout's left + right margins and a field's own left + right margins. It
equals the width the layout gives a field's control on the page (a test measures a real window).

`row_fits(labels, depth=0) -> bool`: builds a throw-away `ButtonGroup(labels)`, polishes it and its
buttons, and says whether its `sizeHint().width()` is at most `control_width_at_minimum()` less
`depth * segment_overhead()` (0.2.1 #59: each enclosing mode segment's padding, border and block
margins); the group is `deleteLater()`'d even if measuring raised.

`bring_to_front()`: if the window is minimised `showNormal()`, else `show()`; then `raise_()` and
`activateWindow()` (a bare `show()` leaves a minimised window down).

## 11. Key capture and the popup-hotkey controller

`capture_source` (initially `None`) is the key listener's capture source, set by `main.py` once the
listener exists: `set_capture_source(source)`. `capture_source_for_widgets()` returns the current
one; the key-capture widgets are built with this **callable** (not the value) and ask it when a
recording starts, so a source set after the window was built is used; until then the 「錄製」
buttons fall back to Qt key events.

`set_hotkey_controller(controller)` (Windows; `win_hotkey.HotkeyController`): remembers it as
`self.hotkey_controller`; if the window has no hotkey panel (no popup-hotkey setting in this schema)
that is all. Otherwise it passes the controller to the panel, connects the hotkey widget's `changed`
signal to a handler, and runs `refresh_tabs()` (the panel is shown only now, and only if the hotkey
setting is shown on this platform).

The handler: when a controller is set, the hotkey widget's `error()` is `None` and its record button is
not recording, it calls `controller.apply(widget.text())` — a valid edit registers the new hotkey
at once, without Apply. **[QUIRK, FIXED in rc.5 item 14]** each call of `set_hotkey_controller` used to connect the
handler once more, so calling it twice registered every edit twice; now the handler is connected
once and reads the latest controller. An edit made before
a controller exists is not registered later.

The controller interface the window and panel use: `apply(spec)`, `explain() -> (header,
variant)`, `win_letter()`, `in_use_as_configured()`, `letter_freed()`, `free_letter()`,
`restore_letter()` and the `changed` signal.

## 12. Strings and translation contexts

English is the source language; zh-TW lives in `translations/whispernib_zh_TW.ts`.

Context `settings_window` (all are looked up with `translate('settings_window', …)` or are
`QT_TRANSLATE_NOOP` marks; the `{…}` fields are filled with `str.format` after translating):

| English source | zh-TW |
|---|---|
| `Settings` | 設定 |
| `Restart now` | 立即重新啟動 |
| `Apply and restart` | 套用並重新啟動 |
| `Revert` | 還原 |
| `Reset to saved settings` (tooltip) | 還原成已儲存的設定 |
| `Apply` | 套用 |
| `OK` | 確定 |
| `Restart required` (badge) | 需要重新啟動 |
| `%n setting(s) need a restart` | %n 項設定需重新啟動 |
| `Cannot apply: "{setting}" {message}` | 無法套用：「{setting}」{message} |
| `Enter a number from {low} to {high}` | 請輸入 {low}～{high} 之間的數字 |
| `Enter a whole number from {low} to {high}` | 請輸入 {low}～{high} 之間的整數 |
| `{value} (not an available option)` | {value}（不是可用的選項） |
| `Unapplied changes` | 有尚未套用的修改 |
| `Some changes have not been applied yet. What should happen to them?` | 有些修改還沒有套用，要怎麼處理？ |
| `Discard changes` | 放棄修改 |
| `Keep editing` | 繼續編輯 |
| `Apply and close` | 套用並關閉 |

Other contexts the window reads (their texts are defined elsewhere):

- `config:<dotted path>`: one context per setting for its title, description, `option_labels` and
  `option_help` (the same English title can read differently per setting). The marks live in the
  generated `src/whispernib/i18n_config_strings.py` (`tools/update_translations.py`); that tool derives a tab's
  English title as `setting_label(category)`.
- `config:tabs`: the tab titles (`Model options` → 模型, `Recording options` → 錄音, `Post
  processing` → 後處理, ...).
- `config_models`: applicability reasons, section titles, option / hotkey / URL error messages,
  the capability reasons, the list separator.
- `settings_widgets`, `ui.widgets`: texts of the widgets the window creates.

Texts are translated **when the widget is built** and are not re-translated afterwards; the
language is installed before the window is created (`main.py`), and a language change is a restart
setting.

## 13. Dead surface and open questions for the rewrite

- `refresh_model_option_visibility`, `toggle_api_local_options`, `iterate_settings` and
  `update_widget_value` have no caller outside `settings_window.py` (checked 2026-12-06 over
  `src/`, `tests/`, `tools/`). The rewrite may drop them; they are not pinned by tests. (Their
  behaviour is in §8.6.)
- `Setting.prefix` and `Setting.window` have no external reader; `prefix` is pinned only through
  object names.
- The `ENTER_IS_THEIRS` tuple is a class attribute of the window; nothing else reads it.
- `refresh_validation`'s "no action bar yet" guard and the `hasattr` test of the snapshot exist
  because the first validation runs during construction, before the bar and before the first
  snapshot; a rewrite that builds in a different order does not need the guards.
- **[FIXED in rc.5 item 14]** an entry that carries a `section` but has no widget (`in_window:
  false`) used to count as "the section being built", so the next entry of the same section got no
  header and then wrote into a header list that might be empty (an `IndexError`). Now such an entry
  is skipped before the section bookkeeping; a test pins it.
- The two-place decision of "does this entry get a widget" (§5.2, a cheap `widget_kind(meta)` call
  and then the real one inside `Setting`) is how it is today; any implementation that never lets a
  `None`-kind entry reach `window.settings` and never makes a header for it is equivalent.

## 14. Dependents (call sites, 2026-12-06)

- `src/whispernib/ui/app_window.py`: `AppWindow(SettingsWindow)`; imports `SettingsWindow` and `tab_icon`;
  uses `tabs`, `tab_categories`, `tab_pages`, `main_layout`, `refresh_tabs`, `fit_to_screen`,
  overrides `tab_has_extra`; its pages use the `settings` dict for the activation key.
- `src/whispernib/main.py`: builds `AppWindow()` as `self.settings_window`; connects `settings_closed`,
  `settings_applied(level, paths)` (acts on `'reload_backend'` and on the activation key / status
  indicator paths) and `restart_requested`; calls `set_capture_source`, `set_hotkey_controller` and
  `bring_to_front`.
- `src/whispernib/i18n_config_strings.py`, `tools/update_translations.py`: refer to `setting_text`,
  `tab_title`, `setting_label` in comments; the tool re-implements `setting_label`'s rule.
- `packaging/windows/whisperwriter.spec`: lists `ui.settings_window` as a hidden import.
- Tests that use the module today: `test_apply_bar`, `test_window_lifecycle`, `test_settings_widgets`,
  `test_settings_models`, `test_settings_conformance`, `test_settings_layout`,
  `test_settings_rc4d`, `test_settings_visibility`, `test_winq_settings`, `test_theme`,
  `test_theme_coverage`, `test_updater`, `test_app_window`, `test_i18n_coverage`, `test_licensing`.
  They read `sw.widget_kind`, `sw.option_label`, `sw.option_help`, `sw.setting_text`,
  `sw.ordered_settings`, `sw.model_option_visible`, `sw.TAB_ICONS`, `sw.tab_icon`, `sw.MINIMUM_SIZE`,
  `sw.FRAME_ALLOWANCE`, `sw.BUTTON_GROUP_MAX_OPTIONS`, `sw.RESTART_BADGE`, `sw.ask_unapplied`, and
  patch `sw.credentials`, `sw.Modal`, `sw.QGuiApplication`, `sw.ConfigManager`.

## 15. Test coverage

Every rule above has at least one test in `tests/rewrite_specs/test_settings_window_spec.py`
(`T:` are test classes there; the test names say what they pin).

| spec § | behaviour | tests |
|---|---|---|
| 2 | module names kept as seams, no setting named in the code | `Contexts` (`test_no_setting_is_named_in_the_window_code`), the patching in every class |
| 3.1 | constants | `TextHelpers` (`test_the_constants`, `test_the_tab_icon_names`), `WidgetKind` (`test_the_limit_is_three`) |
| 3.2 | `widget_kind` | `WidgetKind` (all rules, precedence, the 4-option fit rule, `offered`) |
| 3.2 | `setting_label`, `setting_text`, `tab_title`, `reason_text`, `section_title` | `TextHelpers`, `Contexts` |
| 3.2 | `option_label`, `option_help` | `TextHelpers` (`test_option_label_*`, `test_option_help_*`) |
| 3.2 | `options_from`, `path_default`, `tab_icon`, `model_option_visible` | `TextHelpers` |
| 3.2 | `ordered_settings` (sections, `display_after`, direct settings, real use_api position) | `OrderedSettings` |
| 3.3 | `ask_unapplied` | `AskUnapplied` |
| 4.1 | kind, two-language fit check, offered count | `SettingKinds` (`test_each_kind_gets_its_widget`), `SettingOptions` (`test_four_options_*`, `test_the_fit_check_*`), `Structure` |
| 4.2 | widgets by kind, ranges, units, labels, names, tooltip, stretch, badge, error targets, option help | `SettingKinds`, `SettingOptions` (`test_option_labels_*`, `test_an_option_without_help_*`) |
| 4.3 | extra option | `SettingOptions` (`test_a_stored_value_that_is_not_an_option_*`, language), `Validation` |
| 4.4 | offered options, greying, on/off quirk | `SettingOptions` |
| 4.5 | `changed_signals`, `raw`, `peek`, `value`, `set_value`, flush | `SettingValues` |
| 4.5 | `validate` | `Validation`, `SettingOptions` |
| 5.1 | construction, signals, environment, hooks | `Structure`, `Applicability` (`test_a_subclass_can_keep_a_tab_alive_*`), `CaptureSource` |
| 5.2 | tabs, spacer, section headers, hotkey panel, main layout | `Structure`, `HotkeyController` (`test_the_popup_hotkey_gets_a_panel_*`) |
| 5.4 | action bar | `Structure` |
| 6 | hide / grey / reasons / tabs / headers / platform / capability | `Applicability` |
| 6.1 | `shown_value` | `Applicability` |
| 7.1 | `get_config_value` | `SettingValues` |
| 7.2 | `widget_config`, `model_errors`, `invalid_settings`, `refresh_validation` | `Validation`, `Applicability` (conflicts) |
| 8.1 | dirty tracking | `Unapplied` |
| 8.2 | apply (all steps, credential store, key removal, levels, signal, no modal) | `Applying` |
| 8.3 | OK | `OkButton` |
| 8.4 | restart notice | `Applying`, `Structure` |
| 8.5 | API key field | `SecretField`, `Applying`, `Reset` |
| 8.6 | reset, update from config | `Reset` |
| 9.1 | keys | `Keys` |
| 9.2 | closing | `Closing` |
| 10 | size and position, `row_fits`, `bring_to_front` | `Sizing` |
| 11 | capture source, hotkey controller | `CaptureSource`, `HotkeyController` |
| 12 | strings and contexts, zh-TW | `Contexts`, `Structure` (`test_the_translated_texts`), `Validation`, `AskUnapplied`, `Applying` |
| 13 | dead surface | not pinned (by design) |
