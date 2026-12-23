# The status label at any place, and the width of the preview box. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax. One failing test at a time: see it fail for the expected reason, make it pass, then the next. Do not batch.

**Goal:** The status label can stand at any place of the screen, set by dragging a sample on the real screen, and the preview box beside it has a width of its own (#254, for 0.5.0).

**Architecture:** One module without widgets, `ui/label_place.py`, holds the whole calculation: a place is a share of the free room, and the four fixed positions are four such places. The label, the round labels, the preview box, the 3 s preview and the editing view all call it. The editing view shows the real `RecIndicator` and `TranscriptBox` with other window flags, so what it shows is what a recording shows.

**Tech stack:** Python 3.10+, PySide6, `unittest`. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-23-label-free-place-design.md` (approved; nothing in it is changed here).

## Global constraints (every task)

- Nothing of this lands before 0.4.0 is released. Step 1 lands alone; steps 2 and 3 land together (see "Order and merging").
- Whoever does not use the feature sees no change: the fixed positions stay on the same pixel. The recording label keeps its window flags and never takes the mouse or the focus.
- One formula. No task computes a place, a side or a limit of its own; `tests/test_label_place.py` scans for it (T2).
- New keys have defaults and need no schema step. `SCHEMA_VERSION` is not raised for this work.
- UI texts are English sources, translated to zh-TW with `tools/update_translations.py`. No "…" in a button. Lengths and times are tokens.
- `.claude/rules/pyside-pitfalls.md`, `repaint-cost.md`, `tests-waiting.md` and `ui-design.md` bind. An override that Qt calls never raises.
- A spec test in `tests/rewrite_specs/` changes only together with `docs/rewrite-specs/`, and the commit says why. The three that change are named in T4 and T7.
- Commits: `#254 ...`, imperative, only the files of the task.
- Run a module, from the checkout, with the fomantic-qt that `pyproject.toml` pins:
  `env -u DISPLAY -u WAYLAND_DISPLAY QT_QPA_PLATFORM=offscreen <venv python> -m unittest tests.<module> -v`

## What was measured first (2026-12-23)

Containers with gnome-shell 51.2, KWin 6.8.4 (software rendering, Xwayland 24.1.15), and Xvfb with openbox, awesome and i3; PySide6 6.12.1; a small label that the program moves itself and a box that follows it.

| Question | Result |
|---|---|
| Does it follow the pointer? | Yes. 700 px/s: GNOME 0 px behind (median), KDE 1 px (95 %: 6), X11 0 to 6 px. 2300 px/s: KDE at most 18 px. Across two screens the median stays at 0 to 14 px; single frames were later, the worst one 77 px or 36 ms (GNOME, once, on the way to the other screen). It never went backwards. `move()` of both windows takes 0.05 to 0.08 ms. Control: a program made 50 ms late measured 50 ms on GNOME and 48 ms on KDE |
| Exact places | Exact on GNOME and KDE inside the work area, on two screens, also with 1.67 and 1.0 (GNOME) and 1.5 and 1.0 (KDE). A managed window is pushed out of GNOME's top bar and back onto the screen; ours never goes there |
| On top | Above another window that is clicked. Over a full-screen window: a managed label stayed above on GNOME and KDE while the label had the keyboard; under openbox, awesome and i3 a full-screen window that has the focus covers it, and KWin's layers say the same will happen there (not tried; nor on GNOME). The recording label has the bypass flag and stays above in all of them |
| Keys | A **managed** window (no `X11BypassWindowManagerHint`) had arrows, Enter and Esc at once and after a click on every desktop. With the bypass flag the label lost the keyboard on GNOME: in both runs with the settings window hidden, and in one of four with it minimised |
| Putting the settings window away | `hide()` works everywhere. `showMinimized()` with managed samples makes KDE minimise the sample box too, and i3 ignores it |
| Bringing it back | On GNOME a hidden window comes back 37 px higher (the title bar). `geometry()` taken before `hide()` and set before `show()` restores it exactly |
| First place | awesome and i3 choose the place when a managed window appears; a second `move()` is obeyed. awesome adds its 1 px border |
| Screen coordinates | With scaled screens under XWayland, Qt's screens have a hole between them (screen 2 starts at 1536 although screen 1 is 768 wide). A place outside every `QScreen` means nothing |

**Not measured:** Windows; a real GPU, mouse and monitors; a real GNOME or Plasma session (its font DPI was replaced by `QT_SCALE_FACTOR`); two screens on plain X11 (Xvfb gave Qt one); a screen that disappears while the view is open; X11 without a compositor. The last task checks what the design asks for on real machines.

Old versions: 0.3.6 and 0.4.0-rc.1 read `status_position: custom` as `top` with one line in the log; the file is not refused. The next Apply there writes `top` and keeps the two new keys, so after going forward again the user picks 「自訂」 once and finds the old place. (0.3.6 cannot write a file of schema 6 at all; that is so already.)

## The formula

Design §5 says left = first + x × (room − width). Written with plain rounding it is not today's pixel: with an even room and an even width, `floor` is 1 px to the right of today's label (and 1 px to the left on a screen with negative coordinates, because Qt's `QRect.center()` rounds towards zero). In 91 660 cases (12 screens, every width) `floor` gave today's pixel in 65 %, `round` in 44 %.

The rule that gives today's pixel in all of them says the same thing in whole pixels: *the pixel at share s of the range meets the pixel at share s of the label*.

```python
left = int(first + s * (length - 1)) - math.ceil(s * (size - 1))      # int(): towards zero, as Qt
```

- `first`, `length`: the range, i.e. the available area less today's margin on both sides (bar), or the whole available area (round).
- For s = 0, 0.5 and 1 this is today's edge, centre and edge: 91 660 of 91 660, 96 of 96 for a label as wide as the range, 192 of 192 for the round ones.
- For any other s it can be 1 px outside the range when the label nearly fills it (356 of 419 642 cases), so there it is clamped into the range. At 0, 0.5 and 1 it is **not** clamped: that would move today's label by 1 px in the same rare case.
- A **round** label is a square of `2 * inset` around its centre, in the whole available area without a margin, where `inset` is today's (`max(margin + ceil(radius), canvas half)`). The same function then gives today's centre, and the ripples count as part of the label.
- The box stands **above** when y > 0.5, else below. This equals "the label's centre is in the lower half" and depends on no rounding.
- The way back, from a pixel to a share, is a search around `(at - first) / (length - size)`: that value alone gives another pixel in 4037 of 5419 cases. With 5 decimals 99.98 % of places are exact and the rest 1 px off.

## Review focus

1. A user who never opens the setting: same pixel, same flags, same focus, on every screen (T2, T3).
2. The recording hotkey during editing: the recording starts as fast as always, the samples are gone, the dragged place is in the form and not saved, the text is not lost (T7).
3. Every way out of the view leaves no window behind and brings the settings window back where it was (T6, T7).
4. What the view shows and what the next recording shows is the same rectangle, for four styles (T8).
5. The label grows while it stands at x = 0.31 at the edge of a small screen: inside in every frame (T3).

## Tasks and files

| Task | Step | Owns | Needs |
|---|---|---|---|
| T1 Width of the box | 1 | `config_models.py` (one key), `ui/transcript_box.py`, `ui/rec_indicator.py` (its source), `ui/setting_actions.py`, new `tests/test_box_width.py` | none |
| T2 The formula | 2 | new `ui/label_place.py`, new `tests/test_label_place.py` | none |
| T3 Label and round label use it | 2 | `ui/rec_indicator.py`, `ui/round_label.py`, `tests/test_status_position.py`, `tests/test_round_label.py`, `tests/test_rec_indicator_progress.py` | T1, T2 |
| T4 The settings | 2 | `config_models.py`, `ui/settings_window.py`, new `ui/place_button.py`, `wayland/session.py`, their tests, one spec | T2 |
| T5 The samples | 3 | new `ui/label_sample.py`, new `tests/test_label_sample.py` | T3 |
| T6 The editing view | 3 | new `ui/label_editor.py`, new `tests/test_label_editor.py` | T5 |
| T7 Joining it, and every way out | 3 | `ui/settings_window.py`, `main.py`, `input_simulation.py`, tests, two specs | T4, T6 |
| T8 Same picture, documents, real machines | 3 | tests, `README.md`, `README.en.md`, `ui-design.md`, `docs/ui-theme.md`, `CHANGELOG.md`, screenshots | all |

T2 can be written beside T1. T4 and T5 can run at the same time after T3.

---

## Step 1: the width of the preview box

### T1: `misc.transcript_box_width`

**Setting** (`config_models.Misc`, after `transcript_typing_ms`):

```python
transcript_box_width: int = Field(
    100, ge=20, le=100, title='Preview box width',
    json_schema_extra=ui(apply='live', portability=PORTABLE, tab='recording_options', section=FEEDBACK,
                         display_after='misc.status_opacity', applies_when=[STATUS_WINDOW_ON],
                         slider=True, step=1, suffix='%', action='preview_box_width'), ...)
```

zh-TW title 「預覽框寬度」 (see open question 9). It must end up between 「不透明度」 and 「逐字稿框字型」: `display_after` entries with the same target stack in reverse, so check the order with `tab_order` as `test_status_position.py` does, and choose the target that gives it.

**Behaviour**

- `label_place.box_limit(width, percent, margin) = max(1, round(width * percent / 100) - 2 * margin)`; `width` is that of the available area, as today, so 100 is today's limit to the pixel. T1 creates `ui/label_place.py` with this one function.
- `TranscriptBox.place(..., width_percent=100, least=0)`; `_max_width(screen)` is `max(box_limit(...), min(least, box_limit(at 100)))`. Everything else in `_relayout` stays: a short text is as wide as the text, the box is centred on the label and pushed inside, at most 5 lines.
- `least` is the width REC has on this screen (`RecIndicator` keeps `sizeHint().width()` of its last recording presentation; 0 for a round label). Reason: at 20 % the limit is narrower than REC on some screens (209 px against 238 at 1093x614; 200 against 356 on an upright 1080x1920). The design says a bar's box is never narrower than its label. The text must then wrap at that width too, and the limit must not follow the label while REC shrinks into Transcribing, or the lines break anew in every frame.
- `RecIndicator(box_width_source=None)`, default `misc.transcript_box_width`, read in `_sync_box`, as `transcript_font_source` is. A value that is no number in 20..100 is 100.
- 「預覽」 beside the slider: `StatusPreview.show(..., box_width=None)`; with a width it also shows the box with an invented text of more than one line at 100 % (`SAMPLE_TEXT`, translated; used again in T5) and closes it with the label. Typing speed 0 in the preview.

**Tests first** (`tests/test_box_width.py`; fakes for the screen as in `test_label_scale.Case`)

- [x] `test_a_hundred_percent_is_todays_box`: geometry and lines equal to a box placed without the argument, on the screens of `test_label_scale.SCREENS`, for one, two and many lines
- [x] `test_a_long_text_takes_the_share_of_the_screen_less_the_margins` (20, 40, 73 %)
- [x] `test_a_short_text_is_as_wide_as_the_text_at_any_setting`
- [x] `test_the_box_of_a_bar_is_never_narrower_than_rec_and_wraps_at_that_width`
- [x] `test_the_lines_do_not_break_anew_while_rec_shrinks`: `lines()` is the same at morph progress 0, 0.5 and 1
- [x] `test_a_round_label_has_no_least_width`
- [x] `test_it_holds_at_all_four_positions_and_stays_on_the_screen`
- [x] `test_a_bad_value_is_the_default`; `test_the_default_reads_the_setting`; `test_the_next_text_uses_a_changed_setting`
- [x] `test_the_preview_shows_the_box_with_the_sliders_value_before_apply`, and both windows are gone after its timer

**Other tests that list every key** (add the key, change nothing else): `test_config_models` (the defaults list and the `applies_when` map), `test_config_schema_version.ADDED_AFTER_THE_GOLDEN_FILE`, `test_settings_models`, `test_apply_metadata` (its level and the test that proves it), `test_chime` only if it lists the actions.

**Templates:** `transcript_box_width: 100` in `config.zh-TW.yaml` and `config.zh-TW.windows.yaml`, after `status_indicator`.

**Then:** `tools/update_translations.py`, the zh-TW texts, `tools/semantic_gap_doc.py` if `test_semantic_gap` asks for it; `ui-design.md`, the slider row of "Choosing the input widget" names this setting too; a CHANGELOG bullet; one sentence in both READMEs.

**Check:** `... -m unittest tests.test_box_width tests.test_transcript_box tests.test_transcript_spinner tests.test_label_scale tests.test_round_label tests.test_style_settings tests.test_config_models tests.test_config_schema_version tests.test_settings_models tests.test_apply_metadata tests.test_settings_conformance tests.test_settings_layout tests.test_i18n_coverage tests.test_description_format tests.test_semantic_gap tests.test_config_win_v014`

No spec test changes in step 1. It can be released alone.

---

## Step 2: the place

### T2: `ui/label_place.py`

No widget, no configuration, no Qt but `QPoint` / `QRect`.

```python
CUSTOM = 'custom'
SHARE_DECIMALS = 5
class Place(NamedTuple): x: float; y: float
PLACES = {'top': Place(.5, 0.), 'bottom': Place(.5, 1.), 'left': Place(0., .5), 'right': Place(1., .5)}
DEFAULT_PLACE = PLACES['top']

def along(first, length, share, size) -> int            # the rule above, with its clamp
def spot(area, margin, place, size) -> QPoint           # both axes; area: QRect, size: QSize
def share_at(first, length, at, size) -> float          # 0, 1 and .5 exactly when they give `at`
def place_at(area, margin, top_left, size) -> Place     # the way back, limited to the range
def box_above(place) -> bool                            # place.y > .5
def text_on_left(place) -> bool                         # place.x > .5: a round label's notice
def box_limit(width, percent, margin) -> int            # from T1
def percent_for_edge(...) -> int                        # T5
def read_place(value) -> Place                          # {x, y} of the settings, else DEFAULT_PLACE
def place_for(position, custom) -> Place                # PLACES[position], `custom` for CUSTOM, else the top
```

A label larger than the range is not clamped (there is no place where it fits); it hangs over by the same shares as today.

**Tests first**

- [x] `test_the_four_positions_are_todays_pixels`. Today's code is gone after T3, so the expected numbers must not come from a second copy of the rule: a table of literal results, taken from the code before T3 with the probe of the preparation, for 12 screens (odd and even sizes, a panel on the left, negative x, negative y, upright) and 4 widths, odd and even
- [x] `test_every_share_every_width_stays_in_the_range` (steps of 1/97, all widths, 6 ranges, one of them negative)
- [x] `test_a_wider_label_grows_by_the_shares`: one px wider moves the left edge by 0 or 1 px, never back
- [x] `test_a_dropped_label_comes_back_to_its_pixel`: at most 1 px off anywhere, 0 px at both ends and in the middle
- [x] `test_a_label_as_wide_as_the_range_is_where_it_was`; `test_a_label_wider_than_the_range`
- [x] `test_the_box_is_above_only_below_the_middle` (0.5 is below)
- [x] `test_read_place`: missing, not a mapping, one axis missing, a string, `true`, `nan`, `inf`, −0.1, 1.1 give the default; whole numbers 0 and 1 are fine
- [x] `test_nobody_else_computes_a_place`: no `screen.center()`, `// 2` of a label's width or `== 'bottom'` left in `rec_indicator.py` and `round_label.py`; with a control that the scan finds such a line in a sample text. (Red until T3; T2 commits it with `expectedFailure`, T3 removes that.)

**Check:** `... -m unittest tests.test_label_place`

### T3: the label, the round label and the box

`rec_indicator.py`

- `POSITIONS` stays the four names (tests and `setting_actions` use it). New argument `place_source`, default `misc.status_place`. `position()` also answers `custom`.
- `_present` stores `self._place_now = place_for(self.position(), read_place(self._place_source()))` where it called `_anchor_for`. `_anchor` and `_anchor_for` go; `test_rec_indicator_progress.py:301` compares `_place_now` instead.
- `_place(width)`: `self.setGeometry(QRect(spot(self._screen_rect, self._edge_margin(), self._place_now, size), size))` with `size = QSize(width, sizeHint().height())`. The width morph calls it in every frame, so every frame is inside.
- `_sync_box` and `shared_edge` ask `box_above(self._place_now)`. The place is read at each presentation, as the position is today, so a take keeps its side unless a new place is applied in the middle of it.

`round_label.py`

- `centre_of(place, screen, margin, radius, reach)`: the square of `2 * inset` through `spot(screen, 0, ...)`, plus `inset`. `text_room` and `lay_out` take the place; `side_of_text` becomes `text_on_left`.

**Tests first** (existing test classes, extended)

- [x] `test_status_position.TheLabel`: every existing test passes unchanged
- [x] `test_custom_uses_the_stored_place` at (0, 0), (1, 1), (.31, .77)
- [x] `test_custom_at_the_four_shares_is_the_fixed_position`, bar and three round styles, REC and Transcribing
- [x] `test_the_morph_stays_inside_at_any_share`: 11 frames, x in 0, .1, .31, .9, 1, the smallest screen
- [x] `test_the_box_is_above_in_the_lower_half_and_the_corners_join_there`: `shared_edge()` is `top`
- [x] round: `test_the_disc_does_not_move_between_the_states_at_any_place`, `test_the_ripples_are_inside_the_screen_in_every_corner`, `test_a_notice_opens_to_the_side_with_more_room` (.5 to the right, as today)
- [x] `test_a_changed_resolution_gives_the_same_share`; `test_the_label_never_takes_the_mouse_or_the_focus`: flags and attributes the same for `custom`
- [x] `test_the_default_reads_the_setting` for `status_place` (`test_apply_metadata` names it)

**Check:** `... -m unittest tests.test_label_place tests.test_status_position tests.test_round_label tests.test_label_scale tests.test_rec_indicator tests.test_rec_indicator_progress tests.test_rec_indicator_session tests.test_transcript_box tests.test_transcript_spinner tests.test_water_edge tests.test_style_cards tests.test_style_settings tests.test_box_width tests.test_status_indicator`

### T4: the two settings, 「自訂」 and the button's place

- `status_position` gets `'custom'` (label `Custom` / 「自訂」), with `option_requires={'custom': ['placed_windows']}`.
- New capability `placed_windows`, reason: "This desktop session gives the program no way to place its windows (Wayland without XWayland)." It is present unless `wayland.session.can_place_windows()` is false: a Wayland session whose `QT_QPA_PLATFORM` is not `xcb`. `main` calls `prefer_xwayland()` before anything reads it; `current_environment` is cached, so a test pins that order.
- **Five options are a dropdown** by the rule of `ui-design.md`, no longer a row of buttons. This follows from the design; the first two tests of `test_status_position.TheWidget` change to `Dropdown`, and four of the labels keep their words.
- `status_place: dict` with default `{'x': 0.5, 'y': 0.0}` and `ui(place=True, beside='misc.status_position', portability=PORTABLE, apply='live', ...)`; one key with one value, so that import shows one row and Apply writes one thing. `value_check` for `place` refuses what `read_place` refuses, so the loader reports it and takes the default, like any other bad value. `_ui_type` gives `'place'`.
- `ui/place_button.py`: `PlaceButton`, 「調整位置」, holds the value: `value()`, `set_value()`, `changed`, `clicked`. Greyed unless 「自訂」 is chosen and offered.
- `ui(beside=<path>)` is a general rule of the settings window: this setting has no field of its own; its control stands in the row of the named field (`Field.add_beside`), and its orange bar, error and tooltip are that field's. `refresh_unapplied` must collect the changed settings per field before it sets bars, or the second setting of a field wipes the bar of the first.
- **First choice of 「自訂」:** when the control changes from a fixed position to `custom` and the place is still the default, the form takes `PLACES[the applied position]`, so nothing jumps. (Corrected: this said the position shown before. The Down key passes 右方 on its way to 「自訂」.)
- 「預覽」 passes the form's place too (`StatusPreview.place`), so it works for `custom` before Apply.
- Both templates: `status_place: {x: 0.5, y: 0.0}` and `status_position: top`.

**Spec tests that change here, with their spec text**

| Test | Why |
|---|---|
| `test_settings_window_spec.WidgetKind.test_the_string_metadata_in_their_order_of_precedence`, `docs/rewrite-specs/settings_window.md` §4.1 and §4.2 | a new kind, `place` |
| `test_settings_window_spec.Structure.test_each_tab_lays_out_its_fields_top_to_bottom_and_ends_with_a_spacer`, the same document (the layout of a tab) | a setting with `beside` is in `window.settings` but has no field in the page |

`test_the_real_schema_gets_a_widget_for_every_setting_but_the_ones_left_out` must pass unchanged.

**Tests first** (`tests/test_place_setting.py`)

- [x] `test_custom_is_the_fifth_option`; `test_a_file_without_the_keys_has_the_defaults_and_needs_no_schema_step`
- [x] `test_bad_places_are_reported_and_become_the_default` through a whole file, whose other values stay
- [x] `test_export_and_import_carry_the_three_values`; the review shows the place as one row that a person can read
- [x] `test_the_button_stands_in_the_row_of_the_position`; it wraps only where the three do not fit, and the page is not wider than its view. (Corrected: this said that it wraps at the smallest width in both languages. In zh-TW all three fit there; English wraps.)
- [x] `test_the_button_is_greyed_for_a_fixed_position`; `test_choosing_custom_starts_from_the_position_shown`; `test_back_to_top_and_to_custom_keeps_the_place`
- [x] `test_an_edited_place_marks_the_field_and_the_tab_and_apply_writes_it`; `test_reset_puts_it_back`
- [x] `test_custom_is_greyed_with_the_reason_without_xwayland`; a stored `custom` stays stored there

**Check:** `... -m unittest tests.test_place_setting tests.test_status_position tests.test_settings_conformance tests.test_settings_layout tests.test_settings_widgets tests.test_config_models tests.test_config_schema_version tests.test_settings_models tests.test_apply_metadata tests.test_i18n_coverage tests.test_description_format tests.test_config_win_v014 tests.test_theme_coverage tests.test_page_switch_widgets tests.rewrite_specs.test_settings_window_spec tests.rewrite_specs.test_utils_spec`

---

## Step 3: the editing view

### T5: the samples (`ui/label_sample.py`)

- `SampleLabel(RecIndicator)`: the program's own label with four differences. (1) Flags `FramelessWindowHint | WindowStaysOnTopHint | Tool`: **no** `X11BypassWindowManagerHint`, `WindowTransparentForInput` or `WindowDoesNotAcceptFocus`, and without the attributes that let the mouse through. (2) It never fades under the pointer. (3) Its screen is the one the editor gives it. (4) Position, place, width, style and opacity come from the editor. It records invented speech (`preview_wave`), as `StatusPreview` does; that feeding moves into one helper that both use.
- `SampleBox(TranscriptBox)`: the same flags, and its left and right edges can be dragged (`SizeHorCursor` within `EDGE_GRAB_EM`). `RecIndicator` gets `_make_box()` so that the subclass can give its own.
- The box shows `SAMPLE_TEXT`, long enough for two lines at 100 % of a 3440 px wide screen; otherwise the box would show the text's width and not the limit.
- `label_place.percent_for_edge(area, margin, label_rect, side, pointer_x, least)`: the whole percent in 20..100 whose box, laid out by the formula, has that edge nearest to the pointer. Trying all 81 is exact also where the screen pushes the box to one side, and there is no second formula.
- The window's place is always computed, never read back from the window manager. awesome and i3 choose the first place themselves: when a move event reports a place nobody asked for, the sample asks again, at most twice for each showing.

**Tests first** (`tests/test_label_sample.py`)

- [x] `test_the_flags_of_the_sample`, and `test_the_recording_label_still_has_its_own` beside it
- [x] `test_the_same_rectangles_as_the_recording_label`: four styles, five places, widths 20, 60, 100, two screens
- [x] `test_the_dragged_edge_is_under_the_pointer`: within one percent's width; box in the middle, box pushed to the left edge, box pushed to the right edge; both sides
- [x] `test_a_window_manager_that_moves_it_is_asked_again_twice_and_no_more`
- [x] `test_less_motion_shows_a_still_sample`; `test_hidden_samples_have_no_running_timer`

**Check:** `... -m unittest tests.test_label_sample tests.test_style_settings tests.test_transcript_box tests.test_live_animation tests.test_widget_lists_scan`

### T6: the editing view (`ui/label_editor.py`)

```python
class LabelEditor(QObject):
    done = Signal(object, int)          # Place, percent: 「完成」, Enter
    ended = Signal()                    # always, exactly once, when the windows are gone
    def open(self, start: Start) -> None        # place, percent, style, opacity, screen
    def end(self, keep: bool) -> None           # keep: emit `done` first; idempotent
    def place(self) -> Place; def percent(self) -> int; def is_open(self) -> bool
```

- **Windows:** label, box, toolbar. All three hand their keys to one function, so it does not matter which has the focus. `open()` shows them, puts them in place, and activates the label.
- **Dragging the label:** target = pointer − grab point; screen = `QGuiApplication.screenAt(pointer)`, or the present one where that is none (the hole between scaled screens); limited to that screen's range; snapped; turned into a `Place`. Then the label is placed from the `Place`, as a recording would be. On another screen the label gets that screen's scale, and the grab point is scaled with it.
- **Snapping:** each axis alone, to shares 0, 0.5 and 1, within 8 px (`SNAP_PX`), off while Alt is held.
- **Keys:** arrows 1 px, with Shift 10 px (through the pixel and `share_at`; no snapping, or 1 px could never leave the middle); Ctrl with left and right ±1 %; Enter is 「完成」, Esc 「取消」. Enter on a toolbar button that has the focus presses that button.
- **Toolbar:** the sentence of the design and `Buttons`: 「恢復預設」, 「取消」, 「完成」 (primary). In the middle of the upper or lower half; it changes its half only when its rectangle, with a gap of 1 em, would touch the label or the box, so it does not swing to and fro. 「恢復預設」: `Place(.5, 0)` and 100 %, and the view stays open.
- **The end:** `end()` hides the three windows, stops their timers, `deleteLater()` from Python (`_delete_later`), emits `done` if kept, then `ended`. The editor has no parent widget and is held by the settings window.
- **The screen goes away:** `QGuiApplication.screenRemoved` of the sample's screen, or an invalid `QScreen`: the samples go to the primary screen with the same `Place`. `geometryChanged` / `availableGeometryChanged`: placed again.

**Tests first** (`tests/test_label_editor.py`; synthetic mouse and key events, fake screens)

- [x] drag to each corner, into the middle, past the edge; the box changes sides at the middle and touches the label
- [x] `test_it_snaps_within_eight_pixels_and_not_with_alt`; `test_a_key_leaves_the_middle_by_one_pixel`
- [x] `test_dragging_to_a_screen_of_another_scale_keeps_the_grab_point`; `test_the_pointer_in_the_hole_between_two_screens`
- [x] each key, from each of the three windows; Enter on 「取消」 cancels
- [x] `test_the_toolbar_never_covers_the_samples` over a grid of places, on the smallest screen, both languages; and it changes sides at most once for a slow drag from top to bottom
- [x] `test_the_screen_is_removed_while_open`, also in the middle of a drag
- [x] `test_every_end_leaves_no_window_and_no_timer`: done, cancel, `end(keep=True)` twice, deletion while a mouse button is down; counted with `widget_lists.top_level_widgets`, with a control that counts the three while open
- [x] `test_a_drag_does_not_rebuild_anything`: 100 mouse moves create no widget and load no icon

**Check:** `... -m unittest tests.test_label_editor tests.test_label_sample tests.test_theme_coverage tests.test_no_ellipsis_in_buttons tests.test_i18n_coverage`

### T7: joining it, and every way out

The settings window owns the editor (`SettingsWindow.adjust_place()`, from `PlaceButton.clicked`).

- **Opening:** note `geometry()` and whether the window is maximised; `hide()`, not minimise; open the editor on the window's screen with the form's values (applied or not).
- **Coming back:** `setGeometry()` first, then `show()` (maximised if it was), raise, activate. A kept place goes to the two settings with `set_value`: unapplied, orange, 「套用」 saves it. A maximised window is shown with its ordinary size first, or GNOME and KDE forget that size; on GNOME it still comes back from maximised 37 px lower and shorter, the height of its title bar, which is left so.

| What happens | The view | The form | The settings window |
|---|---|---|---|
| 「完成」, Enter | ends | takes the place and the width | comes back |
| 「取消」, Esc, one of its windows closed by the system | ends | unchanged | comes back |
| **A dictation starts** (`note_status('recording')`) | ends | takes what was dragged so far | comes back without being activated |
| The settings window is opened from the tray or by a second start of the program (`bring_to_front`) | ends | takes what was dragged so far | is the one that was asked for |
| The settings window is closed, deleted, or the program ends (`closeEvent`, `aboutToQuit`) | ends | unchanged | goes on closing |
| The screen goes away | stays, on the primary screen | | on return `fit` to a screen that exists |
| A recording is running when the button is pressed | does not open; the field's hint says why | | stays |

- `main.note_status(status)` runs on the GUI thread, before `RecIndicator.updateStatus` (that is the order of the connections, and a spec test pins it). For `recording` it calls `end_place_editor()` of a window that exists; it never builds one, and it accepts a host without that attribute (`test_engine_gate_wiring` calls it on an empty one). **Nothing in `on_activation` or `start_result_thread` changes**, so a recording starts exactly as fast. The sample is gone before REC appears.
- **The text of that dictation:** the paste target is noted when the hotkey goes down, and then our sample has the keyboard. That window is gone when the text arrives. Without care the one-take paste would go to whatever is in front, on X11 and Windows perhaps a field of the settings window. So the editor names its window ids to the simulator while it is open (`InputSimulator.own_targets`), and a take whose target is one of them does what a Wayland session does today when one of our windows has the focus: the text stays on the clipboard, with the existing message (`PasteNotSent(OWN_WINDOW)`). See open question 1. (Corrected: to ask at the paste whether the target is one of them is too late, the view has ended and the names are gone. The target is marked when it is noted, `OWN_TARGET`: at the hotkey, and when a correction window is opened over the view.)

**Spec tests that change here**

| Test | Why |
|---|---|
| `test_main_spec`, the tests of `note_status`, `docs/rewrite-specs/main.md` §12.3 | it also ends the editing view; only for `recording`, and never builds a window |
| `test_input_simulation_spec`, `docs/rewrite-specs/input_simulation.md` | the refusal for a target of `own_targets`; new rows, no old row changes |

**Tests first** (`tests/test_place_editor_ways_out.py`; the real settings window, a host as in `test_main_spec`)

- [x] one test for each row of the table: the form, the unapplied marks, the settings window's visibility and geometry, no sample left
- [x] `test_the_file_is_not_written_by_the_view`
- [x] `test_note_status_does_nothing_without_a_window_and_for_other_states`
- [x] `test_the_label_of_the_recording_never_sees_the_sample`: at the moment `updateStatus('recording')` runs, no sample is visible
- [x] `test_the_text_of_a_dictation_started_in_the_view_is_on_the_clipboard`, one-take and continuous; nothing is typed; the next dictation pastes as usual

**Check:** `... -m unittest tests.test_place_editor_ways_out tests.test_place_setting tests.test_label_editor tests.test_gui_thread_routing tests.test_key_listener_scan tests.test_page_switch_widgets tests.rewrite_specs.test_main_spec tests.rewrite_specs.test_input_simulation_spec tests.rewrite_specs.test_settings_window_spec`

### T8: the same picture, the documents, the real machines

- [x] `tests/test_label_what_you_see.py`: for four styles, three places, two widths and two screens, open the editor, take the rectangles, press 「完成」 and 「套用」, start a recording of the same text on the same screen: the same rectangles for label and box.
- [x] `tools/wm-test/`: one more check that opens the view under awesome, i3 and openbox, drags with `xdotool`, uses keys, ends with Esc: place, stacking, focus, nothing left. (`run.sh --view`; the image also lacked `soundfile`, so the old checks could not start.)
- [x] `tools/gnome-test/` and `tools/wayland-probe/nested/` (KDE): the same with the real program, once, result in the commit message.
- [x] Documents: both READMEs (how to put the label elsewhere, the keys), new screenshots through `tools/readme_screenshots.py` (none: the one of the 錄音 page ends above these settings), `docs/ui-theme.md` (new tokens), `ui-design.md` (the `place` kind and `beside`; the editing view: managed windows, `hide()` and not minimise, places computed and never read back), CHANGELOG.
- [ ] By hand, by the maintainer: Windows with two screens of different scale; X11; GNOME; KDE. Drag, keys, box edges, a dictation in the middle, a monitor unplugged while the view is open, a full-screen program behind it.
- [ ] The full suite, once, before landing.

---

## Order and merging

1. 0.4.0 is released. Merge main into this branch.
2. T1 on a branch of its own from main; lands alone.
3. T2, T3, T4, T5, T6, T7, T8 on one branch, `label-place`, each task merged into it. **It lands as one:** with step 2 alone on main, 「自訂」 would be offered and nobody could set a place.
4. Merge main into `label-place` before T4 and before T7 (both touch `settings_window.py`, where most other work goes too), and at the end. Never rebase.
5. Generated files are never merged by hand: take main's side of `translations/*.ts`, `i18n_config_strings.py` and `docs/semantic-gap.md`, run their tools again, then translate what is new. CHANGELOG: take main's file and add the bullets again.
6. Whatever changes `rec_indicator.py` on main between T3 and the landing (styles, sizes) goes through `label_place`; the scan of T2 fails on a new copy of the formula.

## Open questions, with a recommendation

**Decided by the maintainer on 2026-12-23, all as recommended: 1, 3, 7 and 9** (design §2.3). For 9 the two old zh-TW texts and the sentence in README.md change with T4; the English sources say "preview box" then, too. The others are details of the implementation: do what is recommended, and say so in the commit.

1. **Where does the text of a dictation go that starts during editing?** The design says the dictation goes on as usual; but our own window had the keyboard. *Recommended:* clipboard and the existing message, on all systems (T7). The other way, back to the window that was in front before the settings window, would paste into a program the user did not choose just now.
2. **A box at 20 % narrower than REC.** *Recommended:* the limit is never below REC's width for the bar (T1). So on small and upright screens the lowest few percent look the same.
3. **「自訂」 makes five options, and the row of four buttons becomes a dropdown** by our own UI rule. *Recommended:* follow the rule. Keeping the buttons would need an exception; in both languages five labels might still fit.
4. **Does 「預覽」 stay beside 「調整位置」?** *Recommended:* yes; it is the quick look for the four positions, and shows the box for the width (T1).
5. **「第一次選自訂」 after the top centre was itself chosen by hand** cannot be told from "never chosen", since the default is that place. Going to 下方 and back to 「自訂」 then starts at the bottom. *Recommended:* accept it; the alternative is a key that may be empty.
6. **The button while a recording runs.** *Recommended:* it does not open and says so in the field's hint.
7. **"Shrinks to the side" for the settings window.** Minimising takes the sample box with it on KDE and does nothing on i3. *Recommended:* hide it; the toolbar is what the user sees meanwhile. For that time the program has no entry in the taskbar.
8. **Snapping "to an edge"** is taken as the edge of the label's range (the margin that the fixed positions keep), not the edge of the screen: the label cannot go nearer than that. *Recommended:* as written.
9. **Two names for one box.** The settings beside it say 「逐字稿框」 (「逐字稿框字型」), the design says 「預覽框」. *Recommended:* one name in all of them; 「預覽框」 says better what it is, and changing the other two is a change of translations only.
