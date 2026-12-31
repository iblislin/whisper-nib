---
paths:
  - "src/whispernib/ui/**"
  - "src/whispernib/main.py"
  - "src/whispernib/update_ui.py"
  - "src/whispernib/evalset/ui.py"
  - "tests/test_theme.py"
  - "tests/test_settings*.py"
  - "tests/test_window_lifecycle.py"
  - "server/accounts/templates/**"
  - "server/accounts/static/**"
---

# UI design rules (WhisperNib, PySide6 / Qt 6)

Every window follows **Semantic UI 2.5.0** through one theme: `src/whispernib/ui/theme.py` (tokens + QSS,
values and their sources in `docs/ui-theme.md`). Agreed with the user on 2026-12-05; extend this
file when a new rule is agreed rather than deciding case by case.

## Web pages (the server's account service; the user's decision, 2026-12-10)

Every web page the server serves (`server/accounts/templates/`: landing and sign-in, my keys, new
key, admin, messages and errors) follows **Fomantic-UI 2.9.4**, the same pinned version
fomantic-qt ports, exactly as the desktop windows do. This is the user's decision of 2026-12-10;
extend this section rather than styling a page by hand.

- **Markup is Fomantic `ui` components**: `ui table compact celled striped` for any list of
  records, `ui form` with `field`s for input, `ui button` (the one main action `primary`, a
  destructive one `negative`), `ui message positive` / `negative` for results and errors,
  `ui dividing header` for the page and section titles, and `ui segment` for a boxed block.
  A new page takes its look from these classes, never from a hand-written rule, a `<style>` block
  or a `style=` attribute.
- **Navigation is a light `ui vertical menu` on the left, like the desktop app's main window**
  (user, 2026-12-10; not an inverted top bar): the logo and name, then one item per page with a
  Phosphor icon (Keys, Admin for admins only), the selected one `active`, then the language
  switch (#39: a link to each other language, named in that language) and Sign out last (a
  POST form button styled as an item, CSRF kept). Below 768 px the menu becomes a horizontal bar
  above the page, the switch beside the logo. The page that shows a new key has no switch. A
  signed-out page has only the sign-in providers and the switch in the menu. The only
  hand-written CSS is `server/accounts/static/app/app.css`, which lays this shell out with the
  app's own measured values (colours, paddings, 4 px corners; see its header); a page adds no
  rule of its own. Icons are the unmodified Phosphor Regular SVGs in
  `server/accounts/static/icons/` (MIT, licence beside them), drawn as CSS masks so they take
  the text colour; a table sits in an `app-scroll` box, which shows a shadow at a cut edge, and
  is `unstackable` (Fomantic's own stacking off). Below 768 px the pages' stacked form
  (`app-stack`, #39) applies instead: one block per row, each value beside its column's name
  (`data-label` on every cell). A status label never wraps.
- **Sizes: the root is the app's, everything else is rem** (user, 2026-12-10). The page's root
  font size equals the desktop app's base font (`BASE_FONT_PT` 13 pt = 17.33 px, the size
  `fomantic_qt.configure(em_px=...)` gets), so the same text is the same size in the app and on
  the page. **Every length in our own CSS (`app.css`) is rem or em**; the vendored Fomantic is em/rem
  too, so setting the root rescales its tables, buttons, inputs, labels and menu with it. Our
  `app.css` also sets `body { font-size: 1rem }` (Fomantic's own is 14px). The only `px` allowed
  in `app.css` are the root `font-size` declarations in the table below, the `@media` conditions
  and 1px hairline borders (`border*` only; a border never gets thinner than a device pixel).
  `tests/test_accounts.py` fails on any other `px` length. The root follows media queries, on
  Fomantic's own breakpoints (mobile max 767, tablet 768-991, computer 992-1199, large 1200-1919,
  widescreen from 1920):

  | Viewport (CSS px) | Root | Why |
  |---|---|---|
  | up to 767 (phone) | 16 px | smallest comfortable phone size; iOS zooms into a focused field below 16 px |
  | 768 to 1919 | **17.33 px** | the app's own size: tablet, laptop, 1080p monitor |
  | 1920 to 2559 | 18.67 px (14 pt) | widescreen read from a little further |
  | 2560 to 3199 | 22.67 px (17 pt) | 2K monitor at 100 % scaling (~1.15x the reference pixel density) |
  | 3200 and up | 28 px (21 pt) | 4K monitor at 100 % scaling (~1.5x to 1.7x the density) |

  The wide tiers exist because a CSS pixel is physically smaller on such a monitor when the OS
  does not scale; OS scaling and browser zoom already change the viewport width in CSS px, so
  they land in the right tier by themselves. **The page is at most 78 rem wide** (`.app-shell`),
  centred, so a table never stretches across an ultra-wide screen, and the limit grows with
  the root. **HiDPI**: no raster is sized in device pixels. The logo is one 256 px PNG
  (`assets/whispernib-logo.png`) displayed at 2.86 rem or less (80 px at the 28 px root), so it
  is at least one source pixel per device pixel up to devicePixelRatio 3 at every root (a test
  checks the arithmetic); a larger logo or an `img` bigger than 256 / 3 CSS px needs a bigger
  source or a `srcset`. Icons are SVG masks. An `img` carries no `width`/`height` attribute (they
  would be px); its size is a rem rule in `app.css`.
- **Nothing is loaded from outside.** The Fomantic CSS and the Lato fonts it names are vendored in
  `server/accounts/static/fomantic/` and served by the service itself at `/static/fomantic/`: no
  CDN, no Google Fonts, no `@import`. Update them with `tools/vendor_fomantic_css.py` (it refuses
  a result that fetches from outside); the licences (MIT, SIL OFL) sit next to them and in
  `LICENSING.md` and `NOTICE`.
- **No JavaScript**, Fomantic's included: every page works without it and the Content Security
  Policy stays strict (`default-src 'none'`; only `style-src 'self'`, `font-src 'self'` and
  `img-src 'self'` (the logo and the menu icons) are opened; no `'unsafe-inline'`). A component that needs script (dropdown, modal, accordion) is
  not used; use its no-script form (a plain `select`, a separate page; for a date the browser's own
  `<input type="date">`, #342).
- **Wording follows the app's**: the same words for the same things as in the desktop app's
  windows, in Traditional Chinese (Taiwan) and English (#39: `server/accounts/i18n.py`; after
  changing a string run `tools/update_accounts_translations.py`).
- `tests/test_accounts.py` pins this: the CSP, a self-hosted stylesheet only, no script or inline
  style, the Fomantic classes on each page, and a vendored CSS with no `@import` or outside URL.

## Look

- **No hard-coded colours, radii, paddings or font sizes in widgets.** Use the tokens in
  `src/whispernib/ui/theme.py` (e.g. `PRIMARY`, `BUTTON_BACKGROUND`, `SELECTION_BACKGROUND`) and the single
  base font `BASE_FONT_PT` (13 pt). A value Semantic UI defines is taken from its CSS, not invented;
  record any new token and its source in `docs/ui-theme.md`.
- Buttons: Fomantic button: no border, no bottom edge (rc.6 item 10: Fomantic 2.9.4's `.ui.button`
  shadow has a 0 offset, and a disabled button only fades at the same size). Every variant and
  state has one box size. The main action of a dialog is **primary**; neutral actions use the
  default grey. Every button is fomantic-qt's `Button` through `ui/widgets/buttons.py` (#199:
  `Button(text, variant, icon=...)` with the variants default, primary, basic and red for the
  destructive action; `circular=True`, `set_icon`, `set_menu` and `set_loading` are fomantic-qt's;
  `Buttons` for a row of actions, `ButtonGroup` / `LabeledButtonGroup` for a choice, the chosen
  member primary and `active`). An icon is an icon of `assets/phosphor/` by its name
  (`icon='trash'`), and a button that shows only an icon gets its tooltip as its accessible
  name. Raw `QPushButton`s are left only where fomantic-qt has no counterpart: the colour
  swatches, the vertical tab items and the chip delete icon.
  **A button that deletes is red** (maintainer, 2026-12-25, #309): whoever reads 「刪除」 / "Delete"
  sees a red button, always and everywhere: in a page, a row, a message or a dialog, with text or
  only an icon, also when the thing can be downloaded or made again. `Button(text, 'red')`, in a
  dialog `add_action(..., variant='red')`, on the server's pages `negative`, in a context menu
  `DangerMenu.set_danger` (#327). Red says nothing about the size of the loss, the text does: what
  and how much is deleted (「刪除 3 個模型（2.4 GB）」), and whether it can come back. The way out
  beside it (「取消」, 「保留」) is grey. A small mark that stands there many times (the x of each rule in
  「固定替換」, the x on a chip) is grey at rest and red under the mouse and where the keyboard is. A
  button that clears (「清除紀錄」) destroys too and is red from the start. There is no exception
  (maintainer, 2026-12-25).
  **A button with an icon AND a text is a labeled icon button** (maintainer, 2026-12-26, #450): the
  icon stands in a square of its own at the edge, a little darker than the button, as in Fomantic's
  `ui labeled icon button` (https://fomantic-ui.com/elements/button.html#labeled-icon). In the program
  `Button(text, icon=..., labeled=True)`, which fomantic-qt draws; on the server's pages the class
  `ui labeled icon button`. Never the icon and the text together in the middle on one colour. It is an
  ACCEPTANCE CRITERION of every change that adds or touches such a button: its picture shows the
  darker square, in Chinese and in English, and the row still fits the smallest window width (such a
  button is about 20 px wider). A button with only an icon stays `ui icon button`. An exception needs
  its reason in writing, here or beside the button. The buttons from before this rule are changed
  together in #450, which also brings the test.
  **Look for Fomantic's own form first.** The library had this one for months and no place of the
  program asked for it. Before a control is put together by hand, or the plain form is taken, look
  whether Fomantic-UI has a form for exactly this and whether fomantic-qt has it already.
  **No ellipsis in a button's text** (maintainer, 2026-12-21, #237) unless a stated reason: the
  button is 「匯出」 / "Export", never 「匯出…」 / "Export…", in both languages, even when it opens a
  dialog. It says what it does; trailing dots are for a status or progress line (「正在載入模型…」)
  and a menu item, which this rule does not touch. An exception is a reason written in `ALLOWED`
  of `tests/test_no_ellipsis_in_buttons.py`, which walks every button text of `src/` and its
  zh-TW and English translations, and fails on an entry no button needs any more. The same rule
  applies to a text a button shows in another state (「按下按鍵（再按一下取消）」).
  **A field whose control is a row of actions is the field's title over a `Buttons` group**
  (#237: Settings > 其他 > 「設定檔」, 「匯出」 and 「匯入」 with Phosphor `tray-arrow-up` /
  `tray-arrow-down`), the same `Field` as every other setting, never a dividing header over loose
  buttons: a header would make the settings under it look like part of that field. The hint is
  the tooltip of the title and of every button, not a line of text.
- **Sizes are relative, like CSS rem** (decided 2026-12-05): every length is an em/rem token
  converted by `ui.tokens.px(em, base_px)` / `scaled()` from the one base font — never a
  literal like `setFixedSize(120, 60)` or `setFixedHeight(96)`. Qt 6 already treats these as
  logical (device-independent) pixels and multiplies by the screen's devicePixelRatio, per monitor,
  so Windows 125 %/150 % scaling and Linux `QT_SCALE_FACTOR` need no media queries. Raster images
  must be resolution-independent (SVG via QIcon, or 1×/2× PNGs); icon weight is chosen by
  PHYSICAL size (logical × devicePixelRatio). Screenshots are verified at scale 1.0, 1.25, 1.5
  and 2.0.
- **Icons: Phosphor (MIT) only** — no emoji, no Unicode glyphs (●, ✕, ▶) standing in for icons.
  Weight by rendered size (decided 2026-12-05): **Thin at ≥ 24 px, Regular at ≤ 20 px** (Thin
  strokes fall to ≈0.5 px at 16 px and render as faint grey). No Fill weight. Keep the source SVGs
  in `assets/phosphor/` with its licence; the app logo's `.ico` carries per-size artwork (flat, simpler,
  heavier strokes at 16/20 px; engraved C2-high from 24 px).
  **The one exception to "Phosphor only"** (#82, maintainer 2026-12-12): the Santa hat of the REC label's
  20-30 December icons is drawn by this project to Phosphor's specification (256 grid, stroke 16 / 8, round
  caps and joins) and lives in `assets/icons/`, never in `assets/phosphor/`, which holds Phosphor's files
  unmodified; it follows the same weight rule.
  **The one exception to the weight threshold** (#77, maintainer 2026-12-14; narrowed by #124,
  2026-12-15): the two ACTIVE tray pictures, recording and transcribing, keep the heavier artwork
  (the logo's flat `logo-small.svg`, Phosphor's Regular microphone) **up to and including 32
  physical px** and are Thin only from 33 (`tray_icon.TRAY_THIN_MIN_PX`; every other icon stays
  Thin from 24). Reason: those pictures are white line art on a solid blue or red square, and a Thin
  stroke (8/256 of the glyph, under 1 device px at 24 to 32 px) turns into a faint light-blue smudge
  on blue (white on the old `LOGO_FLOOR` square was only 3.0:1); at 24 to 32 px the logo glyph's nib
  and microphone body (transcribing) were not readable in the before / after crops, while the
  heavier artwork is. The red recording microphone is still readable in Thin there; it takes the
  same threshold so that the two states never change weight at different sizes. It is those two
  pictures' alone: no other icon sits on a coloured square. Known limit: from 36 physical px (150 %
  and more on a 24 px slot, 225 % on a 16 px one) they are Thin again and faint on blue; revisit if
  a user reports it.
  **The idle tray picture is not part of this** (#124, maintainer 2026-12-15 after trying
  0.3.1-rc.1): it is the app logo exactly as 0.3.0 showed it (`tray.logo_icon`, the .ico with
  artwork per size; `tests/test_tray.py` pins it to the 0.3.0 pixels), so the everyday icon never
  changed and only the two states that mean "busy" stand out. **The transcribing square is
  `tokens.PRIMARY`, not `icons.LOGO_FLOOR`** (#124, same day): it must tell apart from the pale-blue
  idle logo at a glance, and `LOGO_FLOOR` is a light blue close to it. Measured (WCAG contrast,
  `tools/tray_icon_sketches.py`): white line art on `PRIMARY` 3.94:1 against 3.00:1 on
  `LOGO_FLOOR`; the square against the Win11 dark / light taskbar 4.33 / 3.55 (was 5.68 / 2.70),
  against the Linux dark / light panel 3.86 / 3.45 (was 5.07 / 2.63): a little less against dark,
  clearly more against light, all above 3:1.

- **Animation durations**: one that a Fomantic CSS rule defines is copied from that rule
  (toggle 300 ms, popup 200 ms …); the program's modal takes `DURATION_FAST_MS` instead of Fomantic's 500 ms. An animation Fomantic does not define takes a
  step of WhisperNib's own scale in `ui/tokens.py`: `DURATION_FAST_MS` 300,
  `DURATION_BASE_MS` 600, `DURATION_SLOW_MS` 1200, `DURATION_EXTRA_SLOW_MS` 2400 (rc.5 item 18;
  the recording pulse is one 2400 ms breath). Never a bare millisecond literal in a widget.
- **Animation easing** (#1, user 2026-12-08; Fomantic's animations too since 2026-12-24): the timing
  functions are tokens in `ui/tokens.py`, built with `motion.cubic_bezier_curve(*TOKEN)` (an exact
  `BezierSpline`). **Every animation is `EASE_IN_OUT`** (CSS `ease-in-out`,
  `cubic-bezier(0.42, 0, 0.58, 1)`), WhisperNib's own (the floating label's morph and breath, the
  logo spin, the scrollbar fade, the form focus fade) and fomantic-qt's
  (`fomantic_qt.configure(easing=...)` in `theme.configure_fomantic`: toggle, popup, modal, toast,
  progress sheen), unless one is specified otherwise. The exceptions:
  - **a bar that follows real progress keeps `EASE`** (`cubic-bezier(0.25, 0.1, 0.25, 1)`:
    `progress.width` there, `rec_indicator.PROGRESS_EASING`): each new value starts the curve again,
    and one that starts slowly falls behind;
  - **what turns or flows without an end stays linear** (the loading rings); fomantic-qt keeps
    these apart by itself;
  - the live waveform rises at once and falls by `EASE_OUT` over `DURATION_FAST_MS`
    (`LevelEnvelope`, stepped by the feed, no timer of its own).
  A Fomantic animation still copies the CSS **duration**. Never
  `QEasingCurve.InOutQuad` / `InOutCubic`: they are not CSS curves, and `tests/test_easing.py` scans
  `src/` for them.
- **Animation frames: the screen decides** (maintainer, 2026-12-26; an acceptance criterion for everything
  that moves). The one definition is `fomantic_qt.frames.frame_rate()` (#297, #407): the refresh rate of the screen that the thing stands on, divided by a whole
  number so that every picture stays for the same time, at most 90 a second; 60 when the screen says
  nothing. 60 Hz gives 60, 144 Hz gives 72, 165 Hz gives 82.5. Never a frame rate or an interval of its own
  in a widget: `live_animation(owner)` has this pace, and `ui/widgets/screen_beat.py` `ScreenBeat` is the
  timer of what a widget draws from its own clock. `tests/test_pace.py` checks it, with the lists of the
  other timers and of the exceptions; `pace_watch.follow` writes a line in the log when a movement was not
  smooth. A new or changed animation is accepted when:
  1. its pace comes from that function, for the screen of its own window, and follows the window to
     another screen;
  2. the gaps between its frames are even (a test with a clock that the test controls; an average hides
     gaps of 31 and 47 ms by turns);
  3. a frame paints only what changed, and nothing runs when nobody can see it (`repaint-cost.md`): more
     frames must not make a slow computer slower. When it cannot keep the pace, frames are left out and
     the movement still ends in time;
  4. with less motion asked for by the system it does not move at all.

  Point 4 holds for OUR animations. What comes from fomantic-qt does what Fomantic does, with no code of
  ours against it: the update page's indeterminate `Progress` moves whatever the setting says
  (fomantic-qt #90).

  **Fewer frames on purpose** are allowed only for a soft change without a moving edge (the sheen on a bar),
  as a whole divisor of the same pace, with the reason beside the number, and for that effect alone: the
  update bar slid with 27 frames a second because it shared the clock of the sheen (#407). What follows
  data and not time (the live waveform) keeps the pace of its data. The wave of 「錄製視窗的聲音」 repaints at the
  same rate as the label's (`rec_indicator.WAVE_FPS`, #544).
- **Shadows fade** (maintainer, 2026-12-24): a shadow or a lit rim that WE draw (an engraving, a
  groove, something raised, a cast shadow) goes over into its ground in steps, never as one hard band.
  An engraving uses the one recipe of #273, `ui/widgets/soft_shade.py`: full strength for half the
  depth, then a straight fade over one depth; light from straight above unless the logo's light is
  meant. The shape's own edge stays crisp: only the shade fades. Where fewer than about 3 device
  pixels are left for the shade (a depth below `soft_shade.SOFT_FROM`), a hard band is allowed, with the
  reason beside it. Not meant: Fomantic's own box-shadows (copied as they are) and flat separators or
  borders. `tests/test_groove.py` (`OneRecipe`) pins who uses the recipe; a new engraving is added there.

## Choosing the input widget (by the setting's type and options)

| Setting | Widget |
|---|---|
| `bool` | **toggle switch** (Semantic `ui toggle checkbox`: track turns `PRIMARY` when on, knob slides right), label text to its right. Do not use plain checkboxes or toggle buttons for settings. Keyboard: Space toggles, focus ring visible. |
| `str` with **fewer than 4** fixed options | **button group** (Semantic `ui buttons`, segmented; the selected option is `PRIMARY`; no `or` divider — that is for choosing between actions, not states). Must be keyboard-operable: Tab focuses the group, Left/Right move the selection. Do not use radio buttons. |
| `str` with **exactly 4** fixed options | **button group only if the labels fit ONE row** at the settings window's minimum width, in EVERY interface language (zh-TW and English; measured with the real buttons against the width a control gets at that minimum, never guessed); otherwise a dropdown. The kind must not depend on the current language, so both languages are measured. Where the stored values are too long, the setting gives short `option_labels` (the stored value is unchanged) and, if the choice needs explaining, an `option_help` line. **The decision measures the group alone** (maintainer, 2026-12-10): an `action` button beside it (「Preview」) does not count. When the control and its action buttons do not fit one row, the buttons wrap to a line of their own, left-aligned under the control (`ui/widgets/action_row.py`, `Field.add_action_button`; the decision is made from the width the row is given, by no field name and no language), so a group never turns into a dropdown because of a button and a page is never wider than its viewport (#56: Top / Bottom / Left / Right fit alone; in English 「Preview」 wraps under them). `tests/test_settings_layout.py` measures every page of the form in both languages at the minimum width: a page may never ask for more than its viewport (the pages have no horizontal scroll bar). |
| `str` with **exactly 5** fixed options | **button group only if the labels fit ONE row** at the settings window's minimum width, in EVERY interface language, as for 4 options, AND the setting says so with `ui(five_buttons=True)`; the maintainer decides it for each setting (2026-12-27, #485: trying a position in a list means opening it each time); otherwise a dropdown. |
| `str` with **6 or more** fixed options | dropdown (`ui/widgets/inputs.py` `Dropdown`, fomantic-qt's `Dropdown` since #16 F3; not editable; a list of more than 8 items scrolls) |

**To tick entries (not a setting) is a `ui checkbox`** (maintainer, 2026-12-27, #460): fomantic-qt's 17 px box
(`ui/widgets/checkbox.py`), never a QCheckBox. A box that stands for several others has three states, ticked for
all, the dash (`ui indeterminate checkbox`) for some, empty for none; a click on the dash ticks all. Enter and Esc
belong to the window, Space ticks. The library's box tells a screen reader that the dash is not checked, so its
accessible description says how many are ticked (「檢視變更」: `2 / 3`). A list with a box in each row uses
`RowCheck` of the same module (it paints with the library's `paint_checkbox()`: 2,000 of the library's own
widgets take 0.3 s to build), with the name of the row as its accessible name.

**The option count is the EFFECTIVE count**: the options this platform offers. An option of another
platform (`option_platforms`) is not offered and does not count; an option whose requirement is
missing (`option_requires`) is greyed with the reason and still counts (prefer disabling over
hiding). So `input_method` is a two-button group on Windows (pynput, clipboard) although the schema
lists four. `tests/test_settings_conformance.py` walks every setting under fake win32 and linux
environments and asserts the widget class from this table.
| `str` with suggested values but free input allowed | **editable** dropdown (`ui/widgets/inputs.py` `EditableDropdown`: fomantic-qt's `Dropdown` with `search` and `allow_additions`) |
| `str` that may hold long or multi-line text (prompts, notes) | **textarea** (`QPlainTextEdit`, Semantic form textarea) |
| an **ordered list** of strings (e.g. replacements; a YAML list since schema version 4, rc.8) | **list editor**: one item per row, add (Enter), delete (×), **drag to reorder**; show the item count; the stored list is returned unchanged until a row changes |
| `int` / `float` | **number input** (`ui/widgets/number_input.py` `NumberInput` / `DecimalInput`, fomantic-qt's `number_input.NumberInput` since #207; a unit is its right label) with an explicit range and step that fit the real use — never a plain line edit |
| an `int` **percentage judged by eye, with hard bounds** (the one exception to the row above; today the status window's opacity, 1–100 %, #10, user 2026-12-09, the irregularity of its ripples, 0–100 %, #255, and the preview box width, 20–100 %, #254) | **Fomantic slider** (fomantic-qt's `slider.Slider` in `ui/widgets/slider.py` `LabeledSlider`, declared with `ui(slider=True)` and a `suffix`) with a live value read-out beside it (「80%」); the range is the field's `ge` / `le`, so the bound that cannot be meant (0 % = invisible) is not reachable. A number whose exact value matters stays a number input |
| a **look** that words cannot say (today only the status window's style, `misc.status_style`, #255, maintainer 2026-12-23) | **cards with a picture each** (`ui/style_cards.py` `StyleCards`, `ui(style_cards=True)`): the picture is painted by the real thing's own code, moves only while it can be seen, from invented data, and is still with less motion asked for; one keyboard stop, the arrow keys choose |
| a **place on the screen** (today only the status label's, `misc.status_place`, #254) | **a button that opens the editing view** (`ui/place_button.py` `PlaceButton`, 「調整位置」, `ui(place=True)`): it holds the value, {x, y} as shares of the free room, and shows none of it; greyed unless the choice beside it asks for a place. Never two number inputs |
| file / directory path | **read-only** path display + 「瀏覽」 (native picker) + 「預設」 (back to the default; 「自動」 for the model path; never 「清除」, which reads as if it deleted something, maintainer 2026-12-30) — Fomantic `ui action file input`; the user can NOT type a path (decided 2026-12-05) |
| a **hotkey** (activation key, correction-popup hotkey) | **key capture**: a 「錄製」 button that records the next key/chord — never ask the user to type key names |

**Key capture** uses the app's own key-listener backend (so names match the config format exactly:
`ctrl_right`, `alt_gr`, `f13`, `scroll_lock`, `ctrl_left+shift_left+space`), not Qt's key-sequence
widget (which cannot tell left from right modifiers or name F13). Show the live chord while keys are
held, as readable keycap names (「右 Ctrl ＋ /」, `key_capture.chord_text`), not config names;
**finish when all keys are released and keep the largest set held at once** (so a lone right Ctrl,
a pedal's F13 and Ctrl+Shift+Space are all capturable). **Every modifier keeps the side that was
pressed, alone or in a chord** (#7, user 2026-12-09): right Ctrl+/ records `ctrl_right+slash` and
fires only on the right Ctrl; someone who wants either side records a second chord. A stored
side-less `ctrl+slash` still parses (either side) and is never migrated. Suspend the live hotkeys
while capturing. Settings that accept several alternatives (comma-separated) use the shared list
editor, one captured chord per row.

**The per-model scope pair** (「只用於目前的模型」 toggle + its revert button, #8, user 2026-12-09)
sits at the form's one standard gap (`FIELD_MARGIN_EM`) in every row that has it; the button reads
the short 「改回共用值」 ("Use shared value") and the full sentence is its tooltip.

**List editors are ONE shared, reusable component** (`src/whispernib/ui/widgets/list_editor.py`, moved there from
the in-repo Semantic UI package in #16 and #207 — app-specific composition such as key capture or the DSL lives in `src/whispernib/ui/`), configured per
setting rather than copied: a plain set-like list (opencc_keep),
and a **pair list** for `replacements` (columns: wrong → right, plus a toggle for the DSL's loose
`~` prefix). The component takes a parse/serialise pair (`set_value`/`value()`: the stored list of items, never a delimited string; a legacy comma string is still read) so an untouched value is returned as it was:
for `replacements` it must use the existing DSL parser (`docs/replacements-dsl.md`) and reject what
the DSL rejects (e.g. an item without `=>`; a comma inside an item is allowed since rc.8), never re-implement the grammar in the UI. Order is
preserved everywhere (replacements: rules apply in order).

**A list that a page of its own edits** (#224, maintainer 2026-12-23: the hotwords and the replacements,
on 「詞庫」) declares `ui(edited_in='words' | 'rules')`; the form then shows its title over ONE button with
the count that opens the tab (`settings_window.PageLink`), and never writes it. That page writes each
change at once, one item, never the whole form, and offers 「復原」 (`docs/personal-dictionary-design.md`);
every other page keeps 「套用」. What the user can do to the chosen row, and every message, is in a strip
under the scrolling part, so it is always in view; a right click gives the same actions. A long
explanation is a tooltip, also of a column's title (`Table.set_header_tooltip`, `Column(tip=)`). A
share of a limit is `ui/widgets/usage_bar.UsageBar`: primary up to 75 %, orange above, red from 90 %,
always with the number and words. The tabs of a page are `ui/widgets/tab_menu.TabMenu`.

**Optional settings that fall back to a default** (value `null` / empty) must say what the default
resolves to — e.g. the recording device dropdown's first entry reads 「系統預設（目前：<device name>）」.
Never leave a blank box whose meaning is "something unspecified happens". For devices, list what is
actually present (with a refresh button) and store the stable name rather than an index that
shifts when USB devices come and go; keep accepting old stored values.

Apply these as **rules in code** (driven by the schema type and option count), not by naming
individual fields, so new settings pick them up automatically. Option labels show the raw stored
value — translating them is i18n, deferred by the user — except where a setting declares
`option_labels` (short labels for the same stored values, translated like titles; rc.5 item 8's
recording mode, whose stored values are too long for one row).

**The heading over a section of any page is a `ui dividing header`** too (`ui/widgets/header.DividingHeader`,
#460: 診斷, 關於), never the label of a form field. The exception is a heading over a small part whose line
would seem to take in what comes after it: the suggested words of 詞庫 stand over the page's table, so they
have a label.

**Settings that belong together are grouped under a Fomantic `ui dividing header`** (bold title,
thin rule under it): a model field gives `ui(section='<English title>')`, the settings of one
section are shown together under one header, and a header none of whose settings is shown is hidden.
Order is declaration order in the model (plus `display_after`); the window never names a setting.
A setting whose options need explaining gives `option_help`: one line under the control saying
what the selected option does, updated as the choice changes.

**The local model's segment has one structure** (#53, maintainer 2026-12-10; one engine since #272):
the sections Model, Run, Decoding, Advanced, in that order (`config_models.LOCAL_SECTIONS`, declared
on the fields, never in the window). Device comes first in Run; previous-text context and VAD filter
come first in Decoding; a section left empty shows no header.
A new local-model setting declares one of the four sections and is declared after the setting it
should follow; `display_after` is not used to place it.
`tests/test_settings_local_sections.py` pins the order in both languages.
The Model section is a model path plus the list 「可用的模型」 under it (a table with
a download per row, `ui(panel='model_list')`, docs/models.md), which
is `compact` so that it fits the narrowest window in both languages (#54).

**Where a setting is shown is not where it is stored** (rc.6 items 12, 13): a model field may give
`ui(tab='<category>')` to appear on another tab, after that tab's own settings (or after its
`display_after`, a full dotted path when the target is in another category) and under its own
`section` header. It is display placement only: the configuration keys, migrations, apply level and
the conformance test are the setting's own. Counters, notes and companion widgets of a field
(`Field.add_note`, `Field.add_companion`; a token counter)
are likewise generic, driven by metadata, never by the setting's name.
**A setting that only completes another one has no field of its own** (#254): `ui(beside='<dotted path>')`
puts its control in the row of that field (`Field.add_beside`), and the field's orange bar, error and
tooltip speak for both.

**The status label is placed by one formula and edited on the real screen** (#254, maintainer 2026-12-23):
- `ui/label_place.py` is the only place that computes where the label, a round label's notice and the
  preview box stand; the four fixed positions are four shares in it. `tests/test_label_place.py` scans for
  a second formula.
- The editing view (`ui/label_editor.py`) shows the program's own label and preview box
  (`ui/label_sample.py`), so what it shows is what a recording shows (`tests/test_label_what_you_see.py`).
  Its windows are MANAGED ones: with the recording label's bypass flag GNOME takes the keyboard away.
  The recording label keeps its flags and never takes input.
- Its card has the size, the opacity and the width of the preview as three sliders one under the other
  (#506, maintainer 2026-12-28), each with the name, range and default of its setting. The card covers no
  sample where there is room, stays while a slider is held, and gives up its sentence and a part of its
  width on a small screen. An arrow moves the label only from a sample. `tests/test_label_card.py` tries
  every place, style, size and width.
- Where a sample is, is computed and never read back from the window manager; a place that nobody asked
  for is answered at most twice.
- The settings window is hidden meanwhile, not minimised (KDE would minimise the samples with it), and gets
  its old geometry before it is shown again (GNOME would move it by the height of its title bar).
- A dictation has priority: it ends the view, what was dragged stays in the form, and its text goes to the
  clipboard. After a change here run `tools/wm-test/run.sh --view`.

**"No limit" has one form** (0.2.1 #67, user 2026-12-08): a number setting that can be unlimited
declares it only with `ui(unlimited=<the stored value>)` (-1 for Save recordings, 0 for Max
duration; the stored value is whatever the file already used, so no format change) plus
`unlimited_text`, and the window shows it only as an 「不限」 toggle at the right end of the
field's TITLE row (`Field.add_title_companion`): on, the number is disabled, keeps its width and
reads `unlimited_text`, and the declared value is stored. Never "the minimum value means no
limit" (the removed `min_text`), a special word typed in the number, or a toggle beside the
number: every unlimited field reads the same, and side-by-side fields stay aligned.

## Form layout (decided 2026-12-05)

- **Stacked, as Semantic UI forms do by default**: the field label (bold) sits ABOVE its input;
  inputs, dropdowns, number inputs, textareas and list editors take the full width.
- Toggle switches carry their label text right after the switch (「⬤━ Use api」), left-aligned; button groups
  sit under their label, left-aligned (not stretched to full width).
- Field labels are a little larger than the base font: a `LABEL_FONT_PT` token (base + 1 pt), bold.
- Mouse wheel: number inputs and dropdowns change value with the wheel **only when they have
  focus** (`Qt.StrongFocus` + ignore wheel events while unfocused); otherwise the wheel scrolls the
  page — so scrolling through a long form never edits a value by accident.
- **Scrolling keeps Qt's default wheel behaviour**: no smooth-scroll animation (Fomantic 2.9.4
  defines none; decided 2026-12-06). **Where the PROGRAM scrolls a page the user is looking at,
  after their own click, it glides** (#146, maintainer 2026-12-17: the 逐字稿 page going to the
  transcript just opened): `motion.glide_to(area, widget, SCROLL_GLIDE_MS, EASE_IN_OUT)`, which
  shows all of a widget that fits the view and a higher one from its top (`above`: the page's
  usual gap over it, so its first line is whole), gives way to a wheel turn, a key or the scroll
  bar, and jumps to the same place with less motion asked for. A page that is only just being switched to, a key held down,
  and a list that follows its newest line are still placed at once.
- Exceptions where a group reads better on one row (Semantic `fields` / `inline fields`) are decided
  case by case with the user — do not invent them. The one mechanism for it is the schema key
  `row` (0.2.1 #35, user 2026-12-07): **`row` is only for short numeric fields that belong
  together, at most two per row** (today: Min duration and Max duration, 0.2.1 #60; Silence
  duration has a row of its own). Consecutive
  settings of one tab with the same name share a row; they stack again when the columns would
  be narrower than the widest field's size hint.

## Rows of label + value (forms, tables, lists)

- **An icon, a unit or a short caption that belongs to an input is a Fomantic labeled input,
  never a loose widget beside it** (maintainer, 2026-12-14). Icon or caption before the value:
  a left label joined to the input (a dropdown: `Dropdown(label_icon=...)` of
  `ui/widgets/inputs.py`; `.ui.labeled.input > .label:first-child`); a unit after it: a right label (a number input's `unit=`, fomantic-qt's `Input(label_side='right')`; the statistics of the 修正 page, `ui/widgets/stat_input.py` `StatInput`, `.ui.right
  labeled.input`); both sides when both apply. A free-standing `QLabel` icon next to an input is
  a design smell and is rejected in review — whoever proposes the design (the maintainer, an
  agent, a subagent). Found 2026-12-14 on the 修正 page's statistics, where a first version put
  each Phosphor icon in front of its number as a separate label.
- **A button that belongs to one input is joined to it: `ui action input`** (#276, #460), one bar
  without a gap: `TextInput.set_action(button)`. So stand the word field with its add button (詞庫, the
  chip editor of 「OpenCC 保留詞」), the path fields, and the shortcut's box with 「錄製」.
- **Tabular data is a Fomantic `ui table`** (decided 2026-12-06): `compact celled striped
  selectable` — a header row, zebra striping, and the `selectable` hover highlight
  (rgba(0,0,0,.05), table.css) on the WHOLE row so the eye can follow it across columns. Never
  key/value lines of plain text (the rc.4 diagnostics page did that). Long values wrap inside
  their cell (or elide with the full value in a tooltip) — no sideways scrolling of the page.
  Applies to diagnostics, the about/third-party list, the replacements table and any future list.
  **A table whose first column names the row is a `definition` table as well** (#460,
  `Table(..., definition=True)`): the names are bold on a darker ground, and the first title is grey without a
  frame, as in the original. So are 狀態, 關於, 更新, 診斷 and 「檢視變更」.
- When several rows sit together and the label is far from its value (e.g. the settings tabs:
  label on the left, input on the right), **highlight the whole row on hover** so the eye can
  follow it across — Semantic UI's *selectable* table row: background `rgba(0,0,0,.05)` on hover
  (take the exact value from `table.css`, add it as a token). The whole row (label + input + help
  area) is one hover target; hovering never changes layout or focus.
- Lists and tables of records (e.g. the correction popup's history) follow the same rule.
- **Consistent minimum row height.** Every label + value row is at least as tall as a row holding
  a single-line input (Semantic input height: line height + its vertical padding + border), so a
  toggle or button-group row is not visibly thinner than its neighbours. Define it once as a theme token
  derived from `BASE_FONT_PT` and the input padding, not as a magic pixel number. Rows whose widget
  is naturally taller (textarea, list editor) grow beyond the minimum; the minimum never caps them.

## Focus and validation (Semantic form states)

- **Focus**: the focused input gets Semantic's focus look (border `#85B7D9`, text darker). Semantic
  animates it with `transition: color .1s ease, border-color .1s ease`; QSS has no transitions, so
  reproduce the ~0.1 s ease fade with a small shared helper (e.g. a `QVariantAnimation` on the border
  colour) — one helper for every input type, not per widget.
- **Validation errors**: an invalid value puts the field in Semantic's *error* state — background
  `#FFF6F6`, border `#E0B4B4`, text `#9F3A38` (take exact values from `form.css`, as tokens) — and
  shows a short zh-TW message directly under the field (Semantic `pointing red basic label` look)
  saying what is wrong and what is allowed (e.g. 「請輸入 0.0～1.0 之間的數字」).
- Validate as the user edits (on change / on focus-out), using the same parsers that load the config
  (number ranges, the replacements DSL parser, URL shape) — never a second grammar in the UI.
- While any field is in error, **Save is disabled** and its tooltip names the first invalid field;
  fixing the value clears the error state immediately.

## Settings that only apply under a condition

- When a setting has no effect in the current configuration (e.g. OpenCC needs Language `zh`/`yue`;
  CJK spacing needs a Han-writing language `zh`/`yue`/`ja`; local-model options while Use api is on),
  **disable it (greyed) and say why in its tooltip** — do not silently leave it active.
- **A feature that should be discovered is not greyed** (#235, maintainer 2026-12-21; today only the
  live preview, `misc.whisper_stream_preview`): it is always shown and can always be switched on, and
  while it is on and cannot run, a warning `Message` (`ui/widgets/message.Message`) right under it says
  in plain words what it needs, with the one button that helps when a click can help. The message
  goes, and takes no place, as soon as nothing is missing or the setting is off. The setting declares
  `ui(panel=...)` and no `applies_when` / `requires`. One function gives the reason and the fix for the
  values the window shows; it runs on a worker thread, and showing the page asks the network nothing.
  A button that changes another setting edits the form like any edit (套用 stores it); a download is
  the model list's own (`DownloadRow`, 「取消」, 「重試」) and starts only with a click. The message never
  says that something works which does not. Guarded by `tests/test_preview_needs.py` and
  `tests/test_whisper_stream.py::SettingVisibility`.
- Prefer disabling over hiding for options of the same feature, so users see they exist.
- **Modes are an attached block, not hidden sections** (0.2.1 #59, user 2026-12-07): a setting
  that chooses a mode declares `ui(mode_switch=True)` and is shown as a Fomantic `top attached`
  button group (a bool as two buttons, e.g. 「本機模型｜API」, named by `option_labels`) with a
  `bottom attached segment` (`ui/widgets/attached_segment.py` `AttachedSegment`) right under it. Both options are
  always in view; the segment holds only the selected mode's settings. Which settings belong
  in a switch's segment is data, their mode conditions (`when(..., hide=True)`) on that switch
  (the inner switch when there are two). A setting of the local model that an API server may use too
  declares `ui(request_field=...)` and is shown in API mode as well while the server names it (#383: VAD
  filter, previous text). Switching changes the segment
  only; the switch itself never moves. Where a switch sits is metadata too: `use_api` is
  declared first, so 「本機模型｜API」 opens the Model tab (user 2026-12-08). The 4-option
  button-group rule measures the width a control gets where it is: each enclosing segment
  takes its padding off (`SettingsWindow.row_fits(labels, depth)`), so a group never widens
  the window's minimum.
- **Hidden** stays for two cases only: a setting of another platform (`platforms`, unchanged),
  and a setting the user should not have to see at all (`ui(hidden=True)`:
  `whispercpp.server_path` and `whispercpp.vad_model_path`, the bundled files, user
  2026-12-08; `misc.input_method_words` and `misc.bopomofo_direct`,
  which stand on 「詞庫」, #439), which is still
  loaded, saved, exported and imported by its portability; the
  Diagnostics page lists such files (path, exists, source) and the Status page shows one hint
  line only when one is missing. Never by naming the setting in the window.
- Never clear the stored value when disabling; re-enabling restores it.
- Update live when the controlling setting changes in the same window (no save/restart needed).
- When the condition is unknowable in advance (Language = auto-detect), keep the setting enabled.

## Help text

- **No "?" / info buttons and no modal help dialogs.** Show the schema `description` as a tooltip
  on **both the label and the input**; labels that have help get the WhatsThis cursor.
- **Every tooltip is a Fomantic `ui popup`** (#25, user 2026-12-09): `setToolTip(plain text)` is
  all a widget does; the application event filter (`ui/widgets/tooltip_popup.py`) shows it as a
  fomantic-qt `Popup` (shadow, arrow, fade/scale in), above the widget and flipped when there is
  no room. Tooltip text is plain text (rich text falls back to the old `QToolTip`); a widget that
  answers `QEvent.ToolTip` itself (a chart point) calls `show_tip(widget, text, anchor_rect)`
  rather than `QToolTip.showText`.
- **A hand-built block never writes a description as a loose `field-hint` label** (#237,
  maintainer 2026-12-21): it uses the field widget and a tooltip, and a line of text stays only for
  a status or for what the current choice means. `tests/test_no_loose_field_hints.py` fails on a
  `field-hint` role outside the schema-driven field code; an allowed use is named in its `ALLOWED`
  list with the reason, and a reason that starts "to move to a tooltip" is still to do.
- Help must be true for every mode the field is visible in (e.g. a CPU-thread setting explains
  what it still affects when the GPU is on).
- **Formatting of tooltip text** (#55, maintainer 2026-12-10). The text is still plain; the popup
  reads two bits of structure (`ui/widgets/tip_body.py`): **a blank line is a paragraph break**
  and **a line that starts with `• ` is a bullet item** (consecutive ones are one Fomantic `ui
  bulleted list`, drawn by fomantic-qt's `List`). Write a description accordingly, in English
  source and zh-TW alike (`tests/test_description_format.py` checks the structure of both):
  - **a paragraph is short** (English at most 260 characters, zh-TW 140), a longer text is split
    at a blank line into paragraphs that each say one thing;
  - **parallel items are bullets**, one per line ("x: …, y: …, z: …" run into a sentence is the
    thing to avoid): the modes of a setting, the backends a statement differs for, the cases of
    a limit;
  - **an option is named by its label** (`option_labels`) where the setting has one, never by the
    stored value (`continuous`); an option with no label reads as its stored value;
  - **a setting with `option_help` gets its option list in the tooltip automatically**: one
    bullet per option in view, `<option label>: <option help>` in the interface language, after
    the description's first paragraph and following the options that follow another setting. It is built from the metadata (`settings_window.
    setting_tooltip`), never by a setting's name; the description therefore is one intro
    sentence and does not repeat the options.
  A statement that depends on the backend says so per backend (the local engine, a server).

## Windows and layout

- Closing a window never quits the app; only the tray **Exit** does
  (`app.setQuitOnLastWindowClosed(False)`).
- Regular windows (settings, dialogs) use the **native frame**: movable, resizable, minimisable.
  A frameless window (status) must offer a **drag strip** that calls
  `windowHandle().startSystemMove()`, and should remember its position, clamped to the current
  screen.
- **The correction window (Win+Q) has the system's frame with an X, without minimise and maximise**
  (#258, maintainer 2026-12-23; it was frameless, and users found no X). The X does what Esc does.
  **On Windows** it can be resized at every edge, and position and size are remembered when the USER
  changed them; Ctrl+0 or the button beside 「標註」, there only while the size is not the default,
  goes back. **Elsewhere** its size hints stay fixed (with the dialog type they make a tiling window
  manager float it), it opens at the pointer at the default size every time, and nothing is
  remembered (`correction_popup.FREE_SIZE`). On every system the content follows the size it gets:
  the key table and the timeline keep their height; a higher window gives half to the history list,
  in whole rows, and half to the two equal text boxes. After a change to its flags, size or
  placement run `tools/wm-test/run.sh` (awesome, i3, openbox in a container): offscreen tests have
  no window manager. Guarded by `tests/test_correction_window.py`.
  **Win+Q brings it to the user** (#564): from another virtual desktop or another monitor it comes with the
  work in it, and it is closed only where the user can see it and it has the keyboard. "Is it here?" has one
  place, `window_here.py`; Qt's `isVisible()` and `isActiveWindow()` do not answer it. After a change to it run
  `tools/wm-test/run.sh --summon`. Guarded by `tests/test_correction_summon.py`.
- Size windows against `QScreen.availableGeometry()` so they fit at 125–150 % Windows scaling; put
  long content in a `QScrollArea` so the bottom buttons stay visible.
- Keyboard: Esc closes dialogs; a dialog with unsaved changes asks before discarding, a clean one
  closes silently.

## Every window is themed (theme coverage, decided 2026-12-05)

- **Every** window and dialog the app shows uses the theme — settings, the warning before a
  restart of Windows (#133), message boxes, the correction popup, tray menu, eval tool. No
  platform-native widget look may remain inside our windows. An update opens no window: its
  question, download and failure are on the Updates page (`ui/updates_block.py`, #144).
- Progress uses the Fomantic `ui progress` look: rounded track, `PRIMARY` bar, the `active` sheen
  while running, `success` green when done, `error` red. **A download is fomantic-qt's
  `DownloadRow`** (#143): "已下載 X / Y MB" under the bar and the percentage in the middle of it,
  its `compact` form in the model lists; every size through its `format_size` /
  `format_progress` (1 MB = 1,000,000 bytes). **The transcripts queue and the audio export row are
  `ui/widgets/labelled_progress.py`'s `LabelledProgress`** (fomantic-qt's `CenteredProgress`: the
  percentage in the middle of the bar, the other words, such as 「解碼中」 or 「匯出 3 / 12」, as the
  centred line under it; maintainer 2026-12-20, which replaces the #10 rule "no text in the bar" for
  these two). A tiny bar (a table cell's share: `ui/widgets/tiny_progress.py`'s `TinyProgress`,
  fomantic-qt's `Progress(size='tiny')`, #202) has no text. **There is no program-owned `Progress`
  any more**: a new bar is one of these three, never a painted copy.
- **Progress text is regular weight** (maintainer 2026-12-20): the line under a bar and the
  percentage in it, in every display, although Fomantic's `.label` and `.bar > .progress` are bold.
  It is the one token `PROGRESS_FONT_WEIGHT` (`'normal'`); `theme.configure_fomantic` hands it to
  fomantic-qt's theme variables `progress.labelFontWeight` and `progress.progressFontWeight`
  (`fomantic_qt.configure(variables=...)`). Do not set a progress text bold in a widget; change the
  token.
- **The engine-reload overlay is fomantic-qt's dimmer and loader** (#16 F5, #202):
  `ui/widgets/dimmer.Dimmer` (fomantic-qt's `Dimmer`, inverted, that also takes the clicks and
  follows the window / the region) with `ui/widgets/loader.Loader` in it (fomantic-qt's `Loader`
  with its own text of several lines and `set_text`). Both read fomantic-qt's public API only
  (`tests/test_widgets_feedback.py`).
- **Every message is `ui/widgets/message.Message`** (#16 F5, #202): fomantic-qt's `Message`
  (`ui message`: info, warning, positive or the grey default) with a row of buttons inside the box
  (`add_action`), selectable text, and links when `rich=True`. A new message uses it; never a framed
  `QLabel`. It reads fomantic-qt's public API only (`tests/test_widgets_feedback.py`).
  - **The message on 「狀態」 that the engine was changed has the close icon, not an "OK" button** (#460, number
    10): `close_name=` the translated 「關閉」, Tab reaches it. That it was read is stored on `closeClicked`, not
    after the fade. A message that asks for something keeps its button; the two of the recording block keep
    「我知道了」 (below).
- **A Cancel button beside a bar is the default grey button** (the app's plain `QPushButton`, and
  fomantic-qt's `DownloadRow` default; maintainer 2026-12-20), not `basic` and not primary. Retry is
  primary.
- **The tiny bar is the CSS height**: `0.5em` of the `0.857rem` tiny font, the font not rounded to a
  whole pixel first (0.5 * 0.857 * 17 px = 7.29, drawn 7 px, the same as fomantic-qt's).
- **The one exception to "progress uses the `ui progress` look" is the floating label's progress
  bar** (#60, user 2026-12-10): it is carved into the label like the logo (`ui/widgets/groove.py`),
  in the LOGO's colours (`PROGRESS_GROOVE_*`, imported from `icons.LOGO_*`, never copied) with the
  label's engraved grey for the unfilled track, composited in device pixels. The round label's ring, and
  the ring of its errors and notices in their colour, are the same groove (#297, maintainer 2026-12-24). Windows keep Fomantic's
  `ui progress`; do not give a window a groove or the label a blue bar.
- **Every modal is `ui/widgets/modal.Modal`** (#16 F6, #203), a subclass of fomantic-qt's `Modal`
  (`ui modal`: header, content, actions with the primary action as the primary button) instead of a
  raw `QMessageBox` or a `QDialog`: `Modal.confirm` / `Modal.message` / `Modal(title, text, parent)`
  with `exec()`, `content=` for a widget, `rich=True` for links, `blocking=False` and `show_modal()`
  for a notice that stops nothing. It reads fomantic-qt's public API only (`tests/test_widgets_modal.py`
  scans for a private name). The program chose: a click beside the box does not close it, every text
  is selectable, the box takes 300 ms in and out (`DURATION_FAST_MS`, the maintainer's wish of 2026-12-27; Fomantic's is 500 ms; 0 when the system's animations are off), `exec()`
  returns as the box starts to go, the width follows the program's text size, a parent that is not on
  screen (or no parent) gives a frameless window of its own without a dimmer.
- On Linux the native file picker comes from the XDG desktop portal: `bin/whispernib` sets
  `QT_QPA_PLATFORMTHEME=xdgdesktopportal` unless one is set (user 2026-12-09), because without a
  desktop environment Qt otherwise falls back to its own unthemed dialog.
- Allowed native exceptions, listed explicitly: the OS file picker (`QFileDialog` native — users
  expect it) and the tray icon itself (not stylable; its menu is themed).
- **Enforced by a test** (`tests/test_theme_coverage.py`): it scans `src/` for every Qt widget
  class used and fails if a class is neither styled by the stylesheet / replaced by a
  `ui/widgets` component nor in the explicit exceptions list. Audit 2026-12-05 found unstyled:
  `QProgressDialog` (updater download), `QMessageBox` (22 call sites), `QFileDialog` (→ exception).

## Applying settings: the 「需要重新啟動」 badge and the bottom action bar (rc.5 items 3, 4)

- Every setting declares what applying it needs (`apply: live | reload_backend | restart`, in the
  model; a test fails for a field without it). A `restart` setting carries a small orange
  Fomantic basic label 「需要重新啟動」 (fomantic-qt's `Label`, in the label row of the field's
  `FormField`, #16 F4) next to its title — after the switch
  for a toggle — and no other setting carries one. The program never restarts by itself.
- **What waits for a restart is said in the bottom row, on every tab, as soon as it is changed** (#486, #505,
  maintainer 2026-12-28), not only after 「套用」: a `ui labeled button` (`ui/widgets/buttons.py` `LabeledButton`), the grey
  button and the orange label 「2 項設定需重新啟動」 joined and of one height, the names in the label's tooltip. Changed
  back, it goes. The button is 「套用並重新啟動」 while anything is not applied, and does both without another
  question; else 「立即重新啟動」. An invalid value or a failed save restarts nothing. Only the button acts, not the
  label. Never a label beside a button of another height for two things that belong together.
- The window's bottom action bar is fixed: a plain `ui button` 「還原」 on the left (grey, no
  border, the same look as 「套用」; its tooltip is the full sentence 「還原成已儲存的設定」);
  on the right one `ui buttons` group, 「套用」 (grey, stays open) then 「確定」 (PRIMARY, Enter, closes).
  **No Cancel**: the title-bar X closes, and when something edited since the last Apply is unapplied
  it asks 「有尚未套用的修改」 (套用並關閉 primary / 放棄修改 / 繼續編輯). Edits already applied stay.
- **Unapplied marks** (#94): a tab with changes Apply would write (live settings included, since
  they are written only by Apply) shows an orange empty circular dot at its item's right end
  (tooltip 「有 N 項修改尚未套用」), and each such field a thin orange bar at its left edge. Both
  follow Apply's own rule (`unapplied_settings()`), update in place with the Apply button's state,
  and clear on Apply or when the value is changed back. The close prompt is unchanged.
- **News marks** (#156, maintainer 2026-12-17): the same dot in `BLUE` on 「更新」 while a newer
  version is known and on 「模型」 while a newer model round is not on this computer
  (`SettingsWindow.set_news`). The tooltip and accessible description say what is new. Opening
  the page removes it; the same news stays seen, newer news shows it again; seen is kept in memory
  only. Orange wins over blue. A page in front of an active, unminimised window gets no dot.
- **A removed mark fades out** (either colour): the dot keeps its colour and its opacity goes
  1 to 0 over `DURATION_FAST_MS` with `EASE_IN_OUT` (at once with less motion); the tooltip and
  description go at once, and a new colour during the fade shows at once in full. Showing a dot
  does not fade in.

## The main window's column and its pages (rc.5 items 16, 20, 21)

- The tabs are a Fomantic `ui vertical tabular menu` (`ui/widgets/vertical_tabs.py` `VerticalTabs`; app-side because fomantic-qt 0.8.0's `Menu` has no icon items in a vertical menu, group headers, dot marks or keyboard focus, #16 F7): a left column,
  each item a Phosphor icon + text, compact (about 40 px), scrolling with the Qt default scroll
  bar when the items do not fit. Groups are separated by a `ui dividing header` (fomantic-qt's `Header`, `ui/widgets/header.py`): the first group
  holds the pages that are not settings — 狀態, 修正, 詞庫 (#224), 逐字稿 (#14), 診斷, 關於 (rc.8, user 2026-12-06: About
  and Diagnostics are not settings, so they leave the bottom of the settings group; About
  last, as most programs do) — then
  「設定」 over the settings tabs, and nothing after them. A new page takes an
  icon from `assets/phosphor/` (both weights, unmodified) and a place in a group; the window's
  minimum width is the form's plus the column's plus `MAIN_WINDOW_ROOM_EM` (#374), and no page asks for
  more than its viewport there (`tests/test_window_min_width.py`). **Its minimum height is what 「修正」 needs
  without a scroll bar for the whole page** (#518, maintainer 2026-12-28), counted with 4 rows in its list (the lead session's
  choice of that day, not yet seen by the maintainer; it opens with the height for 10 where the screen has
  it), asked of the layout
  (`AppWindow.minimum_height`), never a number; a screen too low for it gives it up and the page scrolls. So a
  row added to 「修正」 makes the whole window higher: look at the height first.
  **The selected item's white box glides to the chosen item** (#147, maintainer 2026-12-17, who
  chose today's tab over a glass-like capsule): one highlight owned by the column, over the
  headers and under the items, `VTAB_GLIDE_MS`; the page itself changes at once, a click on the
  way turns it round from where it is, and at rest it is pixel for pixel the stylesheet's
  `:checked` item. Guarded by `tests/test_vertical_tabs.py` (`LooksAsBefore`, `Glide`).
- A page that shows facts rather than settings (狀態, 診斷) is a table (`ui/widgets/table.py`, over fomantic-qt's `Table` since #205), never plain
  key/value lines; its figures that take time to measure (memory, GPU) are measured on a worker
  thread and refreshed only while the page is visible — never on the GUI thread, never in the
  background.
- **The 逐字稿 page holds the whole transcripts feature; it never opens a window of its own**
  (#80, maintainer 2026-12-12). Its content (`ui/transcripts_view.py`) is made by main.py in quiet
  moments after the start, without the rows of the list (#409, maintainer 2026-12-26), or on the first
  visit when that comes first; start-up itself loads none of it. The list is read, and what the last run
  left is repaired, only when somebody opens the page (`begin()`): a preparation changes no file. A queue item is two rows (the file name alone, its
  full path the tooltip; then progress, time left and the one button 「取消」); a click shows the
  detail under the queue. The queue and the detail are the two fields of a `ui/widgets/field_row.FieldRow`,
  the settings rows' rule: side by side when each column can have `COLUMN_EM`, else one column.
  **The order in each state** (#122, maintainer 2026-12-15). One column, top to bottom: the drop
  zone, the queue and the list, the sentences, the export toolbox LAST. Two columns (a wide window,
  up to full screen): the LEFT column is the drop zone (limited to that column's width, with the
  requirement message and the status line under it), then the queue and the list; the RIGHT column
  is the sentences at the top, as tall as the page, with the export toolbox under them. The drop
  zone, the sentences and the toolbox are in the same columns in both states, so the switch by
  width re-places the widgets that exist and builds none (`FieldRow(fill_height=True)`: side by
  side the columns are as tall as the page; stacked each keeps the height it needs). **In the
  sentences the LIST takes all the extra height** (`CorrectionPanel(stretch_list=True)`: never
  fewer rows than `visible_rows()`), and the result box and the correction box under it keep ONE
  fixed height; this is the 逐字稿 page's own arrangement, the 修正 page and the Win+Q popup keep
  the #96 rule below. A list that grows while it is read follows its newest row unless the user
  has scrolled up. Guarded by `tests/test_transcripts_view.py::DetailArrangement`.
  **The list opens a transcript by its row, not by a button** (#122): there is no eye button; a
  click on any cell of a row but the first (the tick box's cell, which keeps its own job:
  selection for 「刪除選取」; the box is 17 px, so the whole cell ticks it, #460) opens it in the sentences area (`ui/widgets/table.Table.
  enable_row_activation`; an interrupted row keeps its 「繼續」 button, which resumes and does not
  open). The open transcript's row is highlighted as Fomantic's `.ui.table tr.active` (`ROW_ACTIVE`
  `#E0E0E0`, text `rgba(0,0,0,.87)`; docs/ui-theme.md), apart from the hover highlight, and it
  follows the open transcript: another row opened moves it, deleting the open one (or closing the
  review) clears it, and a rebuild of the list keeps it. **There is no title over the sentences**:
  the highlighted row says which file is open, and the name is the accessible description of the
  area (`review_box` and the panel). Keyboard: the list is one tab stop; Up and Down move the
  highlight and open that transcript (Up with nothing open takes the last row, Down the first),
  Enter or Space opens the highlighted one; each tick box is its own tab stop and Space toggles it
  while it has the focus. Guarded by `tests/test_transcripts_view.py::OpeningFromTheList`.
- **「錄製視窗的聲音」 on the 逐字稿 page** (#376, maintainer 2026-12-25; `ui/capture_block.py`). One block
  with two faces. To choose: a dropdown of the programs and 「開始錄製」, right UNDER the drop zone.
  While it records: the program, the time, the level, 「停止」 and one line that says whether sound
  arrives, at the very TOP of the page, as a `ui red segment` (a red line on top; without a recording it is a
  plain `ui segment`, as the export toolbox is: fomantic-qt's `Segment`, #460); the drop zone is its slim strip then, the
  tab has a red dot, and the recording is not in the list. A computer that cannot record has no block.
  - **The first recording asks once** (a `Message` with 「我知道了」 under the chosen program), kept in
    `ui-state.json` (`capture_notice_seen`). A program that leaves the list empties the choice; the
    block never takes another one by itself.
  - **A block that changes its place after the user's click glides** (`ui/block_glide.py`,
    `BlockGlide`): the page is at its end at once, and pictures of before and after cover it for
    `GLIDE_MS`. None with less motion, none for an end that nobody clicked, and that one leaves the
    scroll bar alone.
  - **What comes to lie under the pointer gets no rest of a double click** (`ClickGuard`): for the
    system's double click time the page takes no press and no Enter or Space, with or without a glide.
  - **An end that nobody asked for is said** (`failure_words.ended_words`: what happened, what is kept,
    what to do) as a `Message` in the block until 「我知道了」 or the next recording, and as a notice that
    opens the page. Orange where something went wrong; blue when the program was closed or the longest
    time is over. The disk is looked at when a program is chosen and at each press of 「開始錄製」; with
    too little room the press says how much to free, and the button is not greyed.
  - **The small label outside the page** (`ui/capture_label.py`): one look for every style of the status
    label, the grey, the font and the ink of its transcribing, at 0.75 of its size; orange when no sound
    arrives. No microphone, for it does not listen to the user. Alone it stands at the status label's
    place, also with that one switched off. During a dictation it glides aside: to its right at the top
    and the bottom, below it at the left and the right, where the transcript box then opens above. The
    status label never waits for it, and nothing changes its side during a dictation. A dictation that
    begins on another screen brings it there: it appears beside it, without a glide, and stays there. A
    click opens the page and stops nothing. Guarded by `tests/test_capture_label.py`.
  - **A message during a dictation stands beside the status label** (#434, maintainer 2026-12-26;
    `ui/message_label.py`), as large as that small label and beyond it. In the row at the top and the
    bottom; at the left and the right on the side where the transcript box is not. It covers and moves
    nothing, goes by itself, and a newer one takes its place. Beside a bar it has the colour of the
    message, beside a round label only its icon has. A message wider than one side of the bar (755 px
    at 1920) has a short sentence of its own that still says what to do (`correction_paste.MESSAGES`).
    The rule of the place is `label_place.beside()`, for both labels. Guarded by
    `tests/test_message_label.py`; `tools/message_label_pictures.py` draws every state.
  - `tools/appaudio_sketches.py` and `tools/capture_label_sketches.py` draw every state. Guarded by
    `tests/test_capture_block.py`.
- **The 逐字稿 page's drop zone, button group and export toolbox** (#98, #103, maintainer 2026-12-13).
  The page carries no title of its own (the tab says it). On top is the **drop zone**
  (`ui/drop_zone.py`, fomantic-qt's `ui placeholder segment` with its `ui icon header`, Phosphor
  `file-arrow-up`; #459, maintainer 2026-12-27: the library's solid border and inner shadow, no
  background of our own): full while the queue is empty, a slim strip over the queue when it has
  items (a plain `Segment`, Fomantic has no form for it), both built once. **It has no button**: its words
  name the 「＋」 below. The WHOLE page is the drop target; the zone shows the drag (a blue segment, a blue
  header and 「放開以加入佇列」; red and 「不支援這種檔案」 for files it does not take; a disabled header while
  the page cannot start). 「加入檔案」 and a drop both end in `TranscriptsView.add_files`, which is the
  one place that filters by `MEDIA_EXTENSIONS`. Over the file list sits one `ui buttons` group of two
  **icon-only** buttons (maintainer, 2026-12-14: no text, the words are the tooltip and the accessible
  name): 「加入檔案」 (Phosphor `plus`, primary) and the red 「刪除選取」 (`trash`, `RED_VARIANT`), the
  latter greyed until a transcript is ticked. An icon-only coloured button takes the icon padding
  (`stylesheet.ICON_ONLY`), so both have one box size. Export is **not a dialog**: the toolbox
  (`ui/export_toolbox.py`) is the last thing of the detail, under the sentences (#122), row one the
  format, the range, the export buttons 「匯出字幕」 and 「匯出音訊」 (#123, below) and the 「進階」
  toggle (the house `ui.widgets.toggle.Toggle`, fomantic-qt's `Checkbox`, after the button group, wrapping to the next line by the
  flow layout's width rule); behind 「進階」 are row two, the style (text colour, background colour,
  background opacity, font size), the format's hint, a live preview and the audio format (#123).
  **「進階」 is off by default** (the style is set once and left alone): the
  style row, the hint, the preview and the audio format are hidden, never rebuilt, and an export uses
  the saved style and audio format whether they are shown or not; the state is UI state in
  `ui-state.json` (key `export_advanced`, next to `export_style` and `export_audio_format`), not a
  setting, and survives a restart. **A format that cannot express an option greys it with the
  reason** (`subtitles.support`: ASS and WebVTT all four, SRT the text colour only, TXT none), and the
  value stays. The style is UI state in `ui-state.json` (key `export_style`), not a setting. Colours
  are a palette of swatches (`ui/widgets/colour_swatches.py`), because the platform's colour dialog
  is not a themed window.
  **There is no notice that a file was exported** (#122): a notice is for a failure only (§ A failure
  is shown). Once something was exported for the transcript shown, an icon-only Phosphor
  `folder-open` button joins the export buttons in one `ui buttons` group (primary, one box size with
  them, the weight by physical size like every icon); a click opens the folder of the last file
  (`QDesktopServices`; on Windows Explorer with the file selected, falling back to the folder), its
  tooltip is plain text, therefore a Fomantic popup, listing the folder and one `• ` bullet per file
  name (the first 12, then 「…還有 N 個」: an audio export is hundreds of files), and its accessible
  name is 「開啟匯出資料夾」. It is built once with the toolbox and only
  shown or hidden: hidden with nothing exported for the transcript shown, hidden again when another
  one is opened (each transcript keeps its own files for the session). **The export buttons and their
  group are level with the BOTTOM of the format and range groups** (`FlowLayout(align_bottom=True)`):
  hung from the top, the group sat a few pixels high at wide widths because the cells differ in
  height (a Chinese label or button is taller than a Latin one). Guarded by
  `tests/test_export_toolbox.py::BottomAlignment` in both languages.
  **Exporting the audio of each line** (#123, maintainer 2026-12-15): 「匯出音訊」 sits in the same
  `ui buttons` group as 「匯出字幕」 (the former 「匯出」) and the folder button: one group and not a
  dropdown, so both actions stay in view, the row keeps its one bottom line and the folder button stays
  attached to what it opens. The audio is WAV (16-bit PCM, the default: it plays everywhere) or FLAC
  (lossless), both at the recording's own sample rate and channel count; the choice is a two-button
  group behind 「進階」, UI state like the style (`export_audio_format`), used while the section is
  hidden. It is not a dialog either: **one line** (the range 「選取的 1 條」, a single selected row, or a
  transcript of one line) asks the native save dialog for one file, named
  `<media stem>_<NNNN>_<HH-MM-SS.mmm>.<ext>` after the line's place in the transcript and its start;
  **several lines** ask the native folder picker and make a NEW folder `<media stem> 音訊片段`
  (English: `<media stem> audio segments`; ` (2)`, ` (3)` when the name exists, never overwritten)
  holding `0001_<HH-MM-SS.mmm>.<ext>`… and `segments.csv` (file, start, end, text; UTF-8 with a BOM so
  Excel reads it). FFmpeg cuts from the SOURCE file (`-ss` before `-i`, decoded, never a stream copy)
  on a thread of its own at low priority; the progress bar and 「取消」 are a row of the toolbox, built
  once and shown while it runs, never a window. **A cancel or a failure leaves nothing behind** (the
  folder is removed, a single file is cut to `<name>.part` and renamed when whole); a failure goes
  through `error_log.report` (stage `export`), a cancel is not one. A source that is gone gives the
  playback's own message (「找不到原始檔」) and the way to choose the file again. The folder button
  then opens the new folder. Guarded by `tests/test_audio_export.py`, `tests/test_export_toolbox.py::
  AudioExport` and `tests/test_transcripts_view.py::AudioExport`; the notes are
  `docs/transcript-audio-export.md`.
- **The 修正 page's top is three rows** (#105, maintainer 2026-12-14; row 1 changed by #68, 2026-12-19):
  row 1 is the 「浮動視窗」 button (the short text; the full sentence is its tooltip) followed by the
  personal model training skill's buttons, the same as Settings > API's server skill (「下載訓練 skill」,
  then the `ui buttons` group 「安裝到 Claude Code」 with its red trash button), left-aligned at their
  natural sizes in one `FlowLayout` that wraps (`ui/training_skill_row.py`), with a download's
  confirmation and 「開啟資料夾」 under it; then one line in the page's description style (role `count`)
  saying that a saved correction is a label for training, not a change of the model now; the four label
  statistics in equal columns across the whole width
  (`ui/widgets/equal_columns_layout.py`: four columns, else 2 x 2, else one, never wider than the page),
  each ONE `ui labeled right labeled input` (`ui/widgets/stat_input.py` `StatInput(unit, icon)`, fomantic-qt's `Input(label_icon=..., right_label=...)`: icon label,
  read-only number, unit label); and one `ui small progress` ratio bar (`ui/ratio_bar.py`) across the full
  width, a `BLUE` segment (corrected) and a `GREEN` one (exactly right) as wide as their shares of the
  labelled clips, no text, a tooltip with the count and percentage on each segment, an empty track when
  nothing is labelled. Guarded by `tests/test_correction_label_stats.py` and `tests/test_ratio_bar.py`.
- **The row that a press changed lights up once, with Fomantic's `glow`** (#482, maintainer 2026-12-27 and
  2026-12-28): the word that was added on 詞庫 (`Table.glow_row`), the entry whose label was given on 修正 and in
  the correction window (`ui/widgets/row_glow.py`, for a list view). When the change is really shown, once for a
  press, that whole row and no other; never at a refresh, not with less motion. A light ends with its row.
  Guarded by `tests/test_label_glow.py`.
- **The 修正 page's two boxes share the rest** (#96, maintainer 2026-12-13): the history list keeps its
  10 rows as long as the page has the height for them with both boxes at their minimum; on a lower window it
  gives way, whole row by whole row, down to 4, before the page scrolls (#518, 2026-12-28: `CorrectionPage`
  decides, the chosen row stays in view). The result box (`committed`, top: always the recognised text, #106) and the correction box (`edit`, bottom) of
  `CorrectionPanel` have one minimum, the same height and equal stretch, so they split the space the
  page leaves over equally, and shrink together to that minimum. The same panel in the Win+Q popup
  splits its fixed height the same way and never grows the popup. Guarded by
  `tests/test_correction_panel.py::TextAreasShareTheHeight`.
- **The list of candidates in the correction box never takes the keyboard** (#242; for
  everybody since 0.5.0, #275). It is a Fomantic popup (`ui/widgets/candidate_popup.py`), not a `QMenu`, in a small window that
  no platform activates. **Row 1 is always next to the word**, or next to the row apart (maintainer, 2026-12-23): the list is below
  the word, past the edge of our window if need be; where the screen ends above it with the rows turned
  round; one column, wholly on the screen, and on the same side as long as it is open. **The places are fixed** (#537,
  maintainer 2026-12-29; `dictionary_federation.py`): row 0 is the best of the person's own words with the sound of the text, row 1
  always everybody's best word, also when it is an own word (row 0 is then the best other one), from row 2 further own words
  (three on the first page, rows 0 and 1 counted), then the rest of everybody's. "Everybody's best" is judged without what
  the person's words and corrections add. An own word may replace more than the others do; its note is 「我的詞」, or 「改過」 when it was corrected from
  this text before. Without an own word row 0 is there only for one word of a close sound, when the selected text is no word
  (卡住 for 卡出, #406). **Up to three words of a close sound stand last among everybody's first nine** when the selected text
  is no word (#543, maintainer 2026-12-29), each in the place of a row of two syllables run together, which goes to the end
  of a list with pages; no other row gives way. This is done before own words come in. **Row 0 stands apart, next to the
  word, above and below: from the word on 0, a thin line, 1 to 9** (maintainer, 2026-12-29). The highlight begins on row 1 all the
  same; only when exactly this text was corrected to the word on row 0 before, it begins there, so that Enter repeats that
  correction (maintainer, 2026-12-29); when that text was corrected more often to the word on row 1, it begins on row 1. From row 1, one step of the arrow keys towards the word is 0. **More than nine words are pages** (#537, maintainer 2026-12-29; at
  most 27 beside row 0): PageDown and PageUp, Right and Left (never with Shift, and only with two pages or more; after Esc
  they move the caret), the wheel over the list and the arrows of 「‹ 1/3 ›」, which stands on a line of its own farthest from
  the word (`ui/widgets/page_control.py`: fomantic-qt's `ui mini labeled button` with an icon button on each side of the label). "Next" is always the less likely words, and at the ends
  nothing happens. Row 0 is the same on each page, the digits begin at 1, the highlight goes to row 1, and the box keeps its
  place and size. A turn never picks or highlights what the pointer happens to stand on. With little room the pages get
  shorter; a row 0 that only sounds close goes first, a word of the person stays. A digit without a
  row (0 without that one, 7 with five rows) closes the list and types nothing; the next digit is text. The box keeps the focus, takes 0-9, Enter, Up, Down and Esc from its own key events
  while the list is up, and every other key, an input method's composition included, edits the text. It
  opens for a double click or a mouse selection, never for a single click. **A double click selects the
  word, as in a browser** (maintainer, 2026-12-23): the dictionary word under the pointer, on the press
  of the button and with nothing else shown before it (Qt's own double click would paint the whole run
  of characters); a drag goes on by whole words, a third press takes the line; the character alone only
  where no word holds it, or while the dictionary is still being read. The selection never moves with
  the answer: a list that replaces more than the word, because an error cut a word in two, selects that
  only at the pick. **Nothing to offer is one quiet line at the word** (maintainer, 2026-12-23), never no
  reaction: it takes no key but Esc and goes at the first key, press or turn of the wheel; none for a
  selection of marks only or of a whole sentence. Everybody's words replace one span, which holds the
  selection. Guarded by `tests/test_candidate_popup.py` and `tests/test_dictionary_federation.py`.
- There is no pause: once started the program always listens for the activation key; to stop it,
  exit from the tray.

## Pages are built once (#88)

- **Build, then update in place.** A page builds its widgets when it is constructed (or on its first
  refresh, for content known only then). Showing it or switching tabs only updates content (cell text,
  labels, values); rebuild only when the structure changes (a table's row count, a section appearing).
- **No I/O on show.** No full-settings validation, file read or network call in `showEvent` or on a tab
  switch: do it on a worker thread and show a placeholder until it returns.
- **A visit without a change does nothing that grows with the data, and one new record costs one record** (#516,
  2026-12-28). 「修正」 read and described 5,000 records again at each visit, on a worker, and the window stopped for
  a quarter of a second all the same: it waited for the worker, and then compared the rows. `ui/history_files.py`
  reads the files on; `CorrectionPanel._moved_on` moves the list on. Counted as `records_read` in
  `tests/test_work_budget.py`, with thousands of records: a list of 100 hides it.
- **A list of the user's own data is loaded beside the page, and says so** (maintainer, 2026-12-25, #373). It
  can be long, and its disk can be slow.
  1. The page appears at once. The data is read on a worker, never on the thread that paints; a worker that
     computes in Python rests (`pyside-pitfalls.md`, rule 12). The page may wait for the worker once, for at most
     0.1 s (`correction_panel.READ_WAIT_S`): then the normal case has its rows with the first picture.
  2. Not there after about 300 ms: a loader (`ui/widgets/loader.py`) in the place of the list, with one short
     line, 「載入中」. Before that nothing: a loader that flashes is worse than none.
  3. The rest of the page can be used meanwhile. What needs the list is greyed until it is there.
  4. When the list is only refreshed, the old rows stay until the new ones are there, without a loader.
  5. A long list comes in pieces, the first rows first. The loader does not hide a slow program: the time itself
     is measured with much data, and lowered. (「修正」 still puts all its rows in at once: 0.3 s for 10,000.)
  6. If the reading fails, the place says so (a `Message`, the reason only in the log) with 「重試」. Rows that
     are known stay. "Nothing there yet" is no failure, and a failure is never shown as an empty list.

  An answer that is older than what the user did meanwhile is not shown: it is read again. The list of 「修正」
  is the first to follow this (`CorrectionState.refresh`, `CorrectionPanel._show_reading`), and
  `tests/test_correction_reading.py` is the pattern of the test: a reader that is held by an event.
- **A button whose state lives outside the form is a group read on a worker thread** (#128,
  maintainer 2026-12-16: Settings > API 「安裝到 Claude Code」). Its state (which version of the skill
  is installed, whether it was edited) is read from disk by a worker (`ui/skill_buttons.py`,
  `SkillButtons`, reporting on a `WorkerRelay`) when the group is shown and again after each write,
  never at start-up and never on the GUI thread; until the answer is in, the plain install text
  shows, and the click handlers look at the folder again when they act. It is **one `ui buttons`
  group, not one button that changes meaning**: left the state's main action with its version in the
  text (install / 「更新 skill（0.3.0 → 0.3.1）」 / a disabled 「已安裝 0.3.1（最新）」), right an
  **icon-only red trash button** (Phosphor `trash`, `RED_VARIANT`, `ICON_ONLY`, tooltip and
  accessible name 「從 Claude Code 移除」) that exists only while the skill is installed, because a
  button that turns into 「移除」 right after an install invites an accidental second click and with
  an update on offer both actions are needed. Built once; a state change updates text, icon,
  enabled and the trash button's visibility in place. Every action that replaces or removes files
  asks ONE themed question that names the folder and says what is kept (an edited or unrecorded
  copy goes to a backup folder outside `skills/`, never deleted), and the result message says
  where the backup is. Guarded by `tests/test_settings_skill_manage.py`.
- **Measure.** A new or heavily changed page is timed with `tools/tab_switch_probe.py`, with the page
  FULL: `--full` fills every page that lists user data to its cap (the 診斷 page's 50 recent errors,
  the 狀態 page's 365-day heatmap and 500 token rates, 100 history entries, 100 past transcripts and
  a queue of 10), because an empty list hid a 0.5 s rebuild on every visit. It also times opening one
  recent error.
- **Guard.** `tests/test_page_switch_widgets.py` fails when a revisit of any page creates a widget,
  with every page FULL as above (its builders are the probe's: `apply_full_data`); a control test
  checks that each page really holds its data. A new page that lists data adds its builder there.
- **A long list is an item view, not a widget per row** (#110): more than a few dozen rows of
  widgets cost ~0.2 s to build and again on every change. The recent errors are a `QListView` with a
  delegate painting the Fomantic table look from the tokens (`ui/error_list.py`).
  Where the rows hold real controls (tick boxes, buttons, the keyboard), a `LongTable` does it too
  (`ui/widgets/long_table.py`, #438): real rows in parts of 20, and a part is made when it is seen.

## A failure is shown, said in plain words, and kept (0.3.0 #69, user 2026-12-11)

- Never the bare word "error": the floating label says the short reason (`error_log.category_label`:
  「GPU 錯誤」, 「模型載入失敗」 ...; **a failed paste is ONE red message that says what to do**,
  「貼上失敗，請按 Ctrl+V」, maintainer 2026-12-27, `error_log.entry_label`; of a correction that had
  deleted the old text, `correction_paste` says it and marks the error `told`), a Fomantic `toast` (fomantic-qt's `Toast`, `ui/error_toast.py`)
  says the reason in plain words, what to do and a 「［詳細］」 link, and the 診斷 page lists the last 50
  with the traceback (`ui/recent_errors.py`: a model over the log and an item view whose delegate
  paints the table, `ui/error_list.py` (#110); a row expands in place, 「詳細」 and 「複製」 are painted
  buttons, and the keyboard works: Enter or Space opens, Ctrl+C copies).
  The same category within 60 s is ONE toast with `×N`. The wording lives in `error_log.py`
  (English sources, translated like every text), never in the widget that shows it.
- A new kind of failure goes through `error_log.report(exc, stage=...)`; it never builds its own
  toast, notice or message box. The toast is a window of its own that never takes focus.
- Every failure path can be triggered without breaking anything real: `--simulate-error KIND`
  (`simulate.py`), and in dev mode the 診斷 page's 「觸發測試錯誤」 menu. A new failure path adds its
  kind there and a test that goes through the same switch.

## Verify

Offscreen screenshots (`QT_QPA_PLATFORM=offscreen`, `QWidget.grab()`, synthetic data — never the real
`recordings/`) before and after any visual change, plus a test that pins the rule being added (e.g.
widget type chosen for a schema type, base font used, window fits 1280×720).
