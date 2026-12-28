# Behavioural specification: `src/whispernib/key_listener.py`

Module names in this document are relative to the `whispernib` package since #18 (the
module `x` is `whispernib.x`, and tests patch `whispernib.x.<name>`).

Status: written 2026-12-06 for the clean-room rewrite (GitHub issue #2). It describes what the
module must do, in our own words, so a new implementation can be written without reading the
current one. The executable form is `tests/rewrite_specs/test_key_listener_spec.py`; where the two
disagree, the tests win and this text must be fixed.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test so that a change is
a visible, deliberate decision.

## 1. Purpose

The module watches the keyboard and mouse globally (outside the app's own windows), decides when the
configured *activation key* (the dictation hotkey, possibly several alternative chords) becomes held
and when it stops being held, and tells the app through callbacks. It also forwards every raw key
and mouse-button event to an "activity" callback (used by `last_paste.py` to notice that the user
moved the caret), and lets the settings window temporarily take over the event stream to record a
new hotkey. Two input backends exist: **evdev** (Linux kernel input devices) and **pynput** (X11 on
Linux, native hooks on Windows/macOS).

The module knows nothing about recording modes; it only reports chord transitions. How each
recording mode uses those transitions lives in `main.py` (summarised in §9 for completeness).

## 2. Dependencies

- Module import needs only the standard library and `utils.ConfigManager`. `evdev` and `pynput`
  are imported lazily (when a backend checks availability or starts), so importing this module
  never touches the input system. Other modules rely on that (`config_models.py` and
  `key_capture.py` import `parse_key_names` / `KeyCode` from here).

## 3. Data model

### 3.1 `InputEvent` (enum)

Members: `KEY_PRESS`, `KEY_RELEASE`, `MOUSE_PRESS`, `MOUSE_RELEASE` (values are auto-numbered; only
identity matters). **[QUIRK]** No backend ever emits `MOUSE_PRESS`/`MOUSE_RELEASE`: mouse buttons
arrive as `KEY_PRESS`/`KEY_RELEASE` with a `MOUSE_*` key code, and chords ignore the `MOUSE_*`
event types entirely.

### 3.2 `KeyCode` (enum)

The app's own, backend-independent key identity. Members are compared by identity; their **names**
are a persisted format (the activation-key config string uses them, lower-cased) and their
**declaration order** is used by `key_capture.py` to order names in a recorded chord, so both the
set of names and their order must be preserved exactly. The values are `auto()` integers 1..165.

Order and membership (165 members), by group:

1. Modifiers: `CTRL_LEFT CTRL_RIGHT SHIFT_LEFT SHIFT_RIGHT ALT_LEFT ALT_RIGHT META_LEFT META_RIGHT`
2. Function keys `F1` … `F24`
3. Digits: `ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT NINE ZERO`
4. Letters `A` … `Z`
5. `SPACE ENTER TAB BACKSPACE ESC INSERT DELETE HOME END PAGE_UP PAGE_DOWN CAPS_LOCK NUM_LOCK
   SCROLL_LOCK PAUSE PRINT_SCREEN`
6. Arrows: `UP DOWN LEFT RIGHT`
7. Numpad: `NUMPAD_0` … `NUMPAD_9`, `NUMPAD_ADD NUMPAD_SUBTRACT NUMPAD_MULTIPLY NUMPAD_DIVIDE
   NUMPAD_DECIMAL NUMPAD_ENTER`
8. Punctuation: `MINUS EQUALS LEFT_BRACKET RIGHT_BRACKET SEMICOLON QUOTE BACKQUOTE BACKSLASH COMMA
   PERIOD SLASH`
9. Media (first set): `MUTE VOLUME_DOWN VOLUME_UP PLAY_PAUSE NEXT_TRACK PREV_TRACK`
10. Media and special (second set): `MEDIA_PLAY MEDIA_PAUSE MEDIA_PLAY_PAUSE MEDIA_STOP
    MEDIA_PREVIOUS MEDIA_NEXT MEDIA_REWIND MEDIA_FAST_FORWARD AUDIO_MUTE AUDIO_VOLUME_UP
    AUDIO_VOLUME_DOWN MEDIA_SELECT WWW MAIL CALCULATOR COMPUTER APP_SEARCH APP_HOME APP_BACK
    APP_FORWARD APP_STOP APP_REFRESH APP_BOOKMARKS BRIGHTNESS_DOWN BRIGHTNESS_UP DISPLAY_SWITCH
    KEYBOARD_ILLUMINATION_TOGGLE KEYBOARD_ILLUMINATION_DOWN KEYBOARD_ILLUMINATION_UP EJECT SLEEP WAKE
    EMOJI MENU CLEAR LOCK`
11. Mouse: `MOUSE_LEFT MOUSE_RIGHT MOUSE_MIDDLE MOUSE_BACK MOUSE_FORWARD MOUSE_SIDE1 MOUSE_SIDE2
    MOUSE_SIDE3`

The test file holds the exact ordered list.

### 3.3 `GENERIC_MODIFIERS` (dict)

Maps the four side-less modifier names to the pair of sided codes they stand for:
`'CTRL'`, `'SHIFT'`, `'ALT'`, `'META'` → `frozenset({<X>_LEFT, <X>_RIGHT})`.

### 3.4 `KeyChord`

A set of keys that must all be held at once.

- `KeyChord(keys)`: `keys` is a set whose elements are either a `KeyCode` (that exact key must be
  held) or a `frozenset` of `KeyCode`s (at least one of them must be held — used for side-less
  modifiers). Kept as the public attribute `keys`. Also exposes `pressed_keys`, the set of key codes
  currently believed held, initially empty. `key_capture.ListenerCaptureSource.end()` clears
  `pressed_keys` directly, so the attribute and its set semantics are part of the contract.
- `update(key, event_type) -> bool`: on `KEY_PRESS` add `key` to `pressed_keys`; on `KEY_RELEASE`
  remove it if present (releasing a key never pressed is harmless); any other event type changes
  nothing. Returns `is_active()` afterwards. A repeated press (autorepeat) is idempotent. Every
  event is tracked, including keys that are not part of the chord.
- `is_active() -> bool`: true when every element of `keys` is satisfied by `pressed_keys`. Extra
  held keys do not prevent activation (holding Alt as well as Ctrl+Shift+Space still counts).
- `holds(key) -> bool`: `is_active()`, and `key` is an element of `keys` or in one of its `frozenset`s (#353).
- **[QUIRK]** A chord with an empty `keys` set is always active.
- **[QUIRK]** `update(None, KEY_PRESS)` stores `None` in `pressed_keys` (the pynput backend does
  this for an unmapped mouse button); harmless because `None` is never a chord element.

### 3.5 `AnyKeyChord`

Several alternative chords; active while any one of them is active.

- `AnyKeyChord(chords)`: public attribute `chords` (the list given). `key_capture` iterates it.
- `update(key, event_type) -> bool`: forwards the event to **every** chord (so each keeps an
  accurate pressed set on its own), then returns `is_active()`.
- `is_active()`: any chord active. With no chords: never active.
- `holds(key)`: any chord holds it (#353).

### 3.6 `parse_key_names(combination_string) -> (keys, unknown)`

The one parser of the activation-key chord format, shared with `key_capture.py` and
`config_models.py`.

- Upper-case the whole string, split on `+`, strip whitespace around each name.
- A name in `GENERIC_MODIFIERS` contributes its frozenset; any other name is looked up as a
  `KeyCode` member name (so matching is case-insensitive: `f13`, `ctrl_right`, `Scroll_Lock`).
- Names that match nothing are collected, in order and upper-cased/stripped, in the `unknown` list.
  An empty name (from `''`, `'ctrl+'`, `'a++b'`) is reported as unknown `''`.
- Returns `(set, list)`. Duplicates collapse (it is a set). It never raises. Commas are **not**
  handled here (a chord string containing a comma yields an unknown name).
- **Recording writes sided names (#7, user 2026-12-09).** `key_capture.chord_name` keeps each
  modifier's side in every chord (`ctrl_right+slash`, `ctrl_left+shift_left+space`), alone or with
  other keys, in the order Ctrl, Shift, Alt, Meta, then the other keys in `KeyCode` order. A
  chord with `ctrl_right` fires only on the right Ctrl; whoever wants either side records a second
  chord. The side-less names above are still parsed (either side), so a stored `ctrl+slash` keeps
  working and nothing is migrated.

## 4. `InputBackend` (abstract base)

The contract every backend fulfils:

| member | kind | meaning |
|---|---|---|
| `is_available()` | classmethod, abstract | `True` when the backend's library can be imported. Must not start anything. |
| `start()` | abstract | begin delivering events. |
| `stop()` | abstract | stop delivering events and release resources. |
| `on_input_event(event)` | abstract method, replaced per instance | receives `(KeyCode, InputEvent)` for every **mapped** key / button. `KeyListener` assigns its own handler to the backend instance's attribute. |
| `on_activity` | attribute, default `None` | when set, receives `(kind, key_code, is_press)` for every key or mouse-button event, mapped or not; `kind` is `'key'` or `'mouse'`, `key_code` is a `KeyCode` or `None`. A mouse button also comes with `point=(x, y)`, where it was on the screen (#343). |
| `reports_activity` | class attribute, default `False` | whether the backend calls `on_activity` for **every** key and mouse-button event. `main.py` uses it (via `last_paste.monitor_ok`) to decide whether replacing a previous paste is safe. |

The base class cannot be instantiated.

## 5. `class KeyListener`

### 5.1 Construction — `KeyListener(on_gui=None)`

In this order:

1. `callbacks` = `{'on_activate': [], 'on_deactivate': [], 'on_activity': []}`.
2. Load activation keys (§5.3).
3. Create one instance of each available backend class, in the order **evdev, then pynput**, keeping
   them in `backends`. A class is skipped when its `is_available()` is false. Backend classes are
   looked up as the module globals `EvdevBackend` / `PynputBackend` at call time. When the setting is
   `'pynput'` and pynput is available, evdev is not asked at all (#426).
4. Select the active backend from `recording_options.input_backend` (§5.2).

**With `on_gui`** (a function that runs a job on the main thread; `main.py` gives it, #426), on Linux and
when evdev has to be asked, steps 3 and 4 wait for `import_evdev()`, which `main.py` calls once the tray is
there: a thread imports evdev, then they run through `on_gui`, followed by `start()` if it was called meanwhile. Until then `backends` is empty, `active_backend` is
`None` and `start()` only notes the wish. `stop()` ends the wait for good. `wait_until_settled()` blocks
until the choice is made or the wait has ended. Pinned by `tests/test_tray_before_evdev.py`.

Attributes after construction: `backends`, `active_backend`, `key_chord`, `callbacks`, and
`capture_hook` (class attribute, default `None`).

### 5.2 Backend selection

`select_backend_from_config()` reads `recording_options.input_backend`:

- `'auto'` → `select_active_backend()`: the first entry of `backends` becomes active (so evdev is
  preferred whenever it is importable). If `backends` is empty, raises `RuntimeError('No supported
  input backend found')`. **The backend is not started.**
- `'evdev'` / `'pynput'` → `set_active_backend(<class>)`: find the first instance of that class
  in `backends`. If found: if another backend was already active, `stop()` it; make the new one
  active; **start it**. If not found: print `Preferred backend '<name>' is not available. Falling
  back to auto selection.` and do the `'auto'` path.
- anything else → print `Unknown backend '<value>'. Falling back to auto selection.` and do the
  `'auto'` path.

Making a backend active always sets the instance's `on_input_event` to the listener's
`on_input_event` and its `on_activity` to the listener's `on_activity`.

- `set_active_backend(cls)` with an unavailable class raises
  `ValueError('Backend <ClassName> is not available')`.
- `update_backend()` re-runs steps 3 and 4 of §5.1, keeping the instances there are. (No caller in the app today.)
- **[QUIRK]** With `'auto'` the constructor leaves the backend stopped (`main.py` starts it when
  the main window emits `startListening`); with an explicit backend the constructor starts it, and
  `startListening` then starts it a second time. For pynput a second start is designed to replace
  its listeners; for evdev a second start opens the devices again and runs a second reader thread
  without stopping the first.
- **[QUIRK]** Re-selecting `'auto'` while a backend is active replaces it without stopping the old
  one or starting the new one.

### 5.3 Activation keys

`load_activation_keys()` reads `recording_options.activation_key`, a list of alternative chords
(e.g. `['f13', 'ctrl+shift+space']`; rc.8, schema version 4 -- a legacy comma-separated string
is split on its commas the same way, `config_models.list_items`).

- Each item that is not blank becomes a `KeyChord` of
  `parse_key_combination(part)`.
- Exactly one chord → `key_chord` is that `KeyChord`. Zero or several → an `AnyKeyChord` of them
  (zero: never activates).
- `parse_key_combination(s)` returns the key set from `parse_key_names(s)` and prints
  `Unknown key: <NAME>` once per unknown name.
- **[QUIRK]** Unknown names are dropped, not rejected: `'ctrl+bogus'` becomes a chord of Ctrl
  alone, and a part that is entirely unknown (`'bogus'`) becomes an empty, always-active chord
  (§3.4). The settings window validates names before saving, so this matters for hand-edited
  configs.
- `update_activation_keys()` reloads from config; the new chord objects start with nothing held.
- `leave_to_desktop(chords)` (#49 step 8; only `wayland/shortcut.py` calls it, in a Wayland
  session): items of the setting that are in `chords` are skipped, now and at every later load,
  until it is called again. Nothing is skipped by default.
- `set_activation_keys(keys)` replaces `key_chord` with `KeyChord(keys)`. (No caller today.)

### 5.4 Event handling — `on_input_event(event)`

`event` is a `(KeyCode, InputEvent)` pair, called on the backend's thread.

1. If `capture_hook` is set (instance or class attribute), call `capture_hook(key, event_type)` and
   stop: the activation chord is neither updated nor consulted, and no activate/deactivate fires.
   This happens even when no backend is active.
2. If there is no `key_chord` or no `active_backend`, ignore the event.
3. Note whether the chord was active, update it with the event, and compare:
   inactive → active fires every `on_activate` callback; active → inactive fires every
   `on_deactivate` callback; no transition fires nothing.

Callbacks are called with no arguments, in registration order, synchronously on the backend's
thread. **[QUIRK]** An exception from a callback propagates out of `on_input_event` (and into the
backend; for pynput that ends the listener thread).

### 5.5 Activity — `on_activity(kind, key_code, is_press, point=None)`

Called by a backend for every key / mouse-button event, **after** the same event went to
`on_input_event`. Computes `activation_active` = the chord's `holds(key_code)` (false when there
is no chord): the chord is complete, and this is one of its own keys (#353; before, any key while it was
held, so Right Ctrl + A kept the last paste replaceable). Then it calls each `on_activity` callback with `(kind, key_code, is_press,
activation_active)`, and with `point=point` when there is one (#343). So the release of the last hotkey key arrives with `activation_active=False`,
and a repeat of a hotkey key with `True`. Not affected by `capture_hook`. An always-active empty chord
(§5.3) has no key, so nothing is reported as part of it.

### 5.6 Callbacks and lifecycle

- `add_callback(event, fn)`: append `fn` to `callbacks[event]` if `event` is one of the three known
  names; otherwise silently ignored.
- `start()`: start the active backend; with none, raise `RuntimeError('No active backend
  selected')`.
- `stop()`: stop the active backend, if any; never raises for a missing backend.

### 5.7 Key capture (settings window)

`key_capture.ListenerCaptureSource` drives recording through two parts of this contract only:

- it assigns a callable to the listener **instance's** `capture_hook` while recording and sets it
  back to `None` afterwards; the callable receives `(KeyCode, InputEvent)` for every mapped event
  (§5.4 step 1);
- afterwards it clears `pressed_keys` on `key_chord` (a `KeyChord`) or on each element of
  `key_chord.chords` (an `AnyKeyChord`), so keys whose release was swallowed during capture cannot
  complete the chord later.

## 6. `EvdevBackend` (Linux)

- `reports_activity` is `False`; it never calls `on_activity`.
- `is_available()`: whether `import evdev` succeeds; an error other than `ImportError` is printed and
  counts as no.
- Construction does nothing observable (no import, no devices).
- `start()`:
  1. imports evdev and builds its key map (§6.1);
  2. opens **every** device that `evdev.list_devices()` reports, as `evdev.InputDevice(path)`;
  3. installs process-wide handlers for `SIGTERM` and `SIGINT` that print `Received termination
     signal. Stopping evdev backend...` and call `stop()` (replacing any handler the app had;
     **[QUIRK]** a process-wide side effect, and only possible from the main thread); then
     (#180) put back the handler `start()` replaced (`SIG_DFL` when there was none from Python) and
     send the same signal again (`signal.raise_signal`), so the signal does what it did without
     the backend: before #180 the handler ended at `stop()`, and a SIGTERM never ended the program.
     In the program the handler it finds for SIGTERM is `sigterm.py`'s (#282);
  4. starts a (non-daemon) reader thread.
- Reader thread: repeatedly waits up to 0.1 s for any open device to become readable, reads all
  pending events from each readable device, and handles only `EV_KEY` events:
  - the event's scan code is looked up in the key map; unmapped codes are dropped;
  - key state *down* (1) and *hold/autorepeat* (2) → `KEY_PRESS`; *up* (0) → `KEY_RELEASE`;
  - the result is delivered as `on_input_event((KeyCode, InputEvent))`.
  Mouse buttons are `EV_KEY` events too and arrive as `KEY_PRESS`/`KEY_RELEASE` with `MOUSE_*`
  codes.
  Read errors: `BlockingIOError` with `EAGAIN` is ignored; an `OSError` with `EBADF` or `ENODEV`
  prints `Device <path> is no longer available. Removing it.` and drops that device; any other
  error prints `Unexpected error reading device: <error>` and keeps the device. An error in the
  wait itself prints `Unexpected error in _listen_loop: <error>` and continues, unless stopping.
  The loop ends once stopping was requested.
- `stop()`: request stop, join the reader thread for up to 1 s (print `Thread did not terminate in
  time. Forcing exit.` if it is still alive), close every device ignoring errors, forget the
  devices. Safe to call before `start()` and twice.
- Hot-plugged devices are not picked up until the next `start()`.

### 6.1 evdev key map (scan code name → `KeyCode`)

Modifiers, letters, digits, F1–F24, navigation, numpad, punctuation and mouse buttons map in the
obvious way (the test file holds the full table). Points that are not obvious:

| evdev code | KeyCode |
|---|---|
| `KEY_SYSRQ` | `PRINT_SCREEN` |
| `KEY_APOSTROPHE` / `KEY_GRAVE` / `KEY_DOT` | `QUOTE` / `BACKQUOTE` / `PERIOD` |
| `KEY_LEFTBRACE` / `KEY_RIGHTBRACE` | `LEFT_BRACKET` / `RIGHT_BRACKET` |
| `KEY_MUTE` / `KEY_VOLUMEDOWN` / `KEY_VOLUMEUP` | `AUDIO_MUTE` / `AUDIO_VOLUME_DOWN` / `AUDIO_VOLUME_UP` |
| `KEY_PLAYPAUSE` / `KEY_NEXTSONG` / `KEY_PREVIOUSSONG` | `MEDIA_PLAY_PAUSE` / `MEDIA_NEXT` / `MEDIA_PREVIOUS` |
| `KEY_STOP` | `APP_STOP` |
| `KEY_MEDIA` | `MEDIA_SELECT` |
| `KEY_DISPLAYTOGGLE` | `DISPLAY_SWITCH` |
| `KEY_COMPOSE` | `EMOJI` |
| `KEY_SCREENLOCK` | `LOCK` |
| `KEY_EJECTCD` | `EJECT` |
| `BTN_SIDE` / `BTN_EXTRA` | `MOUSE_BACK` / `MOUSE_FORWARD` |
| `BTN_FORWARD` / `BTN_BACK` / `BTN_TASK` | `MOUSE_SIDE1` / `MOUSE_SIDE2` / `MOUSE_SIDE3` |

**[QUIRK]** Nine `KeyCode`s can never come from evdev: `MUTE VOLUME_DOWN VOLUME_UP PLAY_PAUSE
NEXT_TRACK PREV_TRACK MEDIA_PLAY MEDIA_PAUSE MEDIA_STOP`. (The same scan codes map to the
`AUDIO_*`/`MEDIA_*`/`APP_STOP` names above instead.) A config naming one of these nine never
activates under evdev.

## 7. `PynputBackend`

- `reports_activity` is `True`; in a Wayland session (`wayland.session.is_wayland()`, read when the
  backend is built) `False`, because the X11 listener sees nothing that happens in a Wayland window
  (#141).
- `listening` (property, #84): `True` only while both the keyboard and the mouse listener exist,
  have `running` true and their thread is alive; `False` before `start()`, after `stop()`, and
  once a listener has ended (a raising callback ends the pynput thread, §7.2 quirk). `main.py`
  folds it into `last_paste.monitor_ok`.
- `is_available()`: whether `import pynput` succeeds.
- Construction does nothing observable.
- `start()`:
  - on the first start, imports `pynput.keyboard` / `pynput.mouse` and builds the key map (§7.1);
  - creates a new keyboard listener (press and release callbacks) and a new mouse listener (click
    callback) and starts both;
  - waits for each new listener to report it is ready, but at most 2 s per listener (a listener that
    never becomes ready must not hang the GUI thread);
  - only **then** stops the listeners of the previous start, if any. `main.py` calls `start()` after
    every dictation without `stop()`; replacing (not accumulating) listeners avoids leaking X11
    connections, and stopping the old ones last leaves no moment in which a keystroke is unseen.
    While both generations run an event can reach `on_input_event` twice; chord tracking and
    transition-only callbacks make that harmless.
- `stop()`: stop both listeners and forget them; safe when not started.
- Key press / release from the keyboard listener:
  1. translate the pynput key through the key map; if mapped, deliver
     `on_input_event((KeyCode, KEY_PRESS or KEY_RELEASE))`; unmapped keys are **not** delivered
     (they must never be confused with a mapped key such as Space);
  2. then, if `on_activity` is set, call `on_activity('key', KeyCode-or-None, is_press)`. An
     exception from it is caught and printed as `activity callback failed: <repr>`, so it can never
     stop the listener.
- Mouse click from the mouse listener (`x`, `y`, `button`, `pressed`):
  1. **[QUIRK]** deliver `on_input_event((KeyCode-or-None, KEY_PRESS or KEY_RELEASE))` even for
     an unmapped button (with `None`) — unlike keys;
  2. then `on_activity('mouse', KeyCode-or-None, pressed, point=(x, y))`, guarded as above. On
     Windows this runs inside the low-level hook, before the click is delivered (#343).
- **[QUIRK]** An exception raised by `on_input_event` (i.e. by an activate/deactivate callback) is
  not caught and ends the pynput listener.

### 7.1 pynput key map

| pynput | KeyCode |
|---|---|
| `Key.ctrl_l`, `Key.ctrl_r` | `CTRL_LEFT`, `CTRL_RIGHT` (likewise `shift_l/_r`, `alt_l/_r`) |
| `Key.alt_gr` | `ALT_RIGHT` (Windows reports the right Alt as AltGr) |
| `Key.cmd_l`, `Key.cmd_r` | `META_LEFT`, `META_RIGHT` |
| `Key.f1` … `Key.f20` | `F1` … `F20` |
| virtual key `0x1008FF81` (X keysym XF86Tools) | `F13` — the default X keymap sends a real F13 (e.g. a foot pedal) as this keysym |
| characters `0`–`9`, `a`–`z` (lower case only) | digits / letters |
| characters `- = [ ] ; ' \` \ , . /` | the punctuation codes |
| `Key.space enter tab backspace esc insert delete home end page_up page_down caps_lock num_lock scroll_lock pause print_screen up down left right` | the same-named codes |
| virtual keys 96–105 | `NUMPAD_0` … `NUMPAD_9` |
| virtual keys 107 / 109 / 106 / 111 / 110 | `NUMPAD_ADD / SUBTRACT / MULTIPLY / DIVIDE / DECIMAL` |
| `Key.media_volume_mute / _down / _up` | `AUDIO_MUTE / AUDIO_VOLUME_DOWN / AUDIO_VOLUME_UP` |
| `Key.media_play_pause / media_next / media_previous` | `MEDIA_PLAY_PAUSE / MEDIA_NEXT / MEDIA_PREVIOUS` |
| `Button.left / right / middle` | `MOUSE_LEFT / MOUSE_RIGHT / MOUSE_MIDDLE` |

Platform notes and quirks:

- **[QUIRK]** The numpad entries use Windows virtual-key numbers; on X11 numpad keys arrive
  differently and are unmapped. `NUMPAD_ENTER` is never produced by pynput.
- **[QUIRK]** Upper-case characters are not mapped: a letter typed with Shift held may arrive as
  `'A'` and is then unmapped (so `shift+a` cannot activate under pynput on platforms that report
  the shifted character). **Changed on Windows (#78):** when the character lookup misses and the
  platform is `win32`, the key is looked up by its virtual-key number instead: `0x30`–`0x39`
  (digits), `0x41`–`0x5A` (letters) and the OEM keys `0xBA ;`, `0xBB =`, `0xBC ,`, `0xBD -`,
  `0xBE .`, `0xBF /`, `0xC0 \``, `0xDB [`, `0xDC \`, `0xDD ]`, `0xDE '` (the same codes as the
  characters above). Windows pynput reports a control character while Ctrl is held (Ctrl+/ is
  `'\x1f'`, Ctrl+A `'\x01'`), so `ctrl+slash` could be neither recorded nor activated; Shift+letter
  now maps to the letter too. The numpad numbers above are unchanged; other platforms keep the
  quirk. The same lookup serves the settings window's recording, which listens through this backend.
- `F21`–`F24`, the extra mouse buttons and the second media set beyond those listed are never
  produced by pynput.

## 8. Threading

All event delivery (`on_input_event`, `on_activity`, `capture_hook`, and therefore the app's
`on_activate` / `on_deactivate` / activity callbacks) happens on the backend's own thread (the
pynput listener threads or the evdev reader thread), never on the Qt GUI thread. Callers that touch
Qt must marshal to the GUI thread themselves.

## 9. Consumers and how they use the transitions (for orientation; not part of this module)

- `src/whispernib/main.py` constructs `KeyListener()`, registers `on_activation` / `on_deactivation` /
  `last_paste.on_activity`, reads `active_backend.reports_activity`, starts it from the main
  window's `startListening` signal and after each non-continuous dictation, and stops it on exit.
  Recording-mode semantics live there: a chord activation starts a recording when none is running;
  while one runs, activation stops it in `press_to_toggle` and `continuous`, and is ignored in
  `voice_activity_detection` and `hold_to_record`; a chord deactivation stops the recording only in
  `hold_to_record`. `main.py` also ignores an activation within a short grace window of the
  previous one (pedal bounce).
- `src/whispernib/key_capture.py`: `parse_key_names`, `KeyCode` (names and order), `InputEvent`,
  `capture_hook`, `key_chord.pressed_keys` / `.chords` (§5.7).
- `src/whispernib/config_models.py`: `parse_key_names` (validation of `activation_key`), `KeyCode` names.
- `src/whispernib/last_paste.py`: `KeyCode` members (e.g. `MOUSE_LEFT`) in activity events.
- `src/whispernib/ui/settings_widgets.py`: `KeyCode[...]` by name for the Qt-key fallback capture.
- Tests that reach in today: `tests/test_replace_paste.py` (drives `PynputBackend` private
  `_on_keyboard_press` etc. and sets `key_map` directly), `tests/test_settings_widgets.py`,
  `tests/test_config_models.py`, `tests/test_licensing.py` (lists this file as upstream-derived;
  update it when the rewrite lands).
