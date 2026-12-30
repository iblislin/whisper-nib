# Behavioural specification: `src/whispernib/input_simulation.py`

Module names in this document are relative to the `whispernib` package since #18 (the
module `x` is `whispernib.x`, and tests patch `whispernib.x.<name>`).

Status: written 2026-12-06 for the clean-room rewrite (GitHub issue #2). This document describes
what the module must do, in our own words, so that a new implementation can be written without
reading the current one. The executable form of this document is
`tests/rewrite_specs/test_input_simulation_spec.py`; where the two disagree, the tests win and this
text must be fixed.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test so that changing it
is a visible, deliberate decision.

## 1. Purpose

The module inserts a finished transcription into whichever application the user was working in. It
offers four insertion methods (selected by configuration), remembers which window was focused when
recording began, pastes through the clipboard while preserving what the user had on it, and can
optionally *replace* the previous paste in place by sending BackSpaces first. It also exposes a few
small window/clipboard helpers that other modules use directly.

## 2. Dependencies and environment

- Imports at module load: `pyperclip`, the pynput keyboard `Controller` and `Key`, `LastPaste`
  from `last_paste`, and `ConfigManager` from `utils`. Importing pynput on Linux connects to the X
  server, so importing this module needs a reachable `DISPLAY` (tests run with one).
- On Windows only, the module loads `user32` through `ctypes` at import time. On other platforms no
  Windows API is touched.
- External programs used on Linux/X11: `xdotool`, `xclip` (read side; the write side is
  `x11_loan.py`'s since #263, and pyperclip's where that fails), `ydotool`, `dotool`. None is required
  to import the module.
- Optional: `Xlib` (python-xlib) for reading held modifiers and a window's class, and for owning the
  clipboard (§6b); absent → treated as "nothing held", "class unknown" and "cannot be owned".
- Optional: PySide6 `QApplication` for reading a clipboard the app itself owns.

## 3. Public constants

| Name | Value | Meaning |
|---|---|---|
| `CLIPBOARD_READ_TIMEOUT_S` | `1.0` | Upper bound (seconds) on the external clipboard read before a paste. |
| `MODIFIER_RELEASE_TIMEOUT_S` | `1.5` | Default wait for the user to let go of modifier keys. |
| `MODIFIER_POLL_S` | `0.02` | Poll interval while waiting for modifiers. |
| `BACKSPACE_DELAY_MS` | `8` | Delay between BackSpaces of a replace burst (milliseconds). |
| `CLIPBOARD_SETTLE_DELAY` | `0.15` | Sleep after putting text on the clipboard, before the paste keystroke. |
| `CLIPBOARD_RESTORE_DELAY` | `0.4` | Sleep after the paste keystroke, before restoring the old clipboard. On Windows only the least time before the next text, when nobody knows who has read (#387, §7). |
| `X11_READ_TIMEOUT_S` | `3.4` | X11 (#263): how long after the paste key a program may take to read the text. |
| `WINDOWS_SETTLE_DELAY` | `0.05` | Windows (#256): sleep after putting text on the clipboard, in place of `CLIPBOARD_SETTLE_DELAY`. |
| `WINDOWS_FREE_TIMEOUT_S` | `2.0` | Windows (#256): how long another program may keep the clipboard open before the paste fails. |
| `WINDOWS_FREE_AT_KEY_S` | `0.3` | Windows (#256): the same with Ctrl already down, right before V. |
| `WINDOWS_READ_TIMEOUT_S` | `3.4` | Windows (#256): how long after the paste key a program may take to read the text. |
| `WINDOWS_VIEWER_SETTLE_S` | `0.25` | Windows, remote viewers (#256): how long the text is on the clipboard before Ctrl goes down. |
| `WINDOWS_VIEWER_DELAY_S` | `5.0` | Windows, remote viewers (#256): how long after V the old content goes back. |
| `WINDOWS_OWN_COPY_WAITS_S` | `0.5` | Windows (#278): how long after V a copy in our own window waits for the program in front to read the text first (`let_the_paste_arrive()`). |
| `COPIES_IN_A_ROW` | `3` | X11 (#353): how often the clipboard is read again because somebody copied meanwhile. |
| `X11_GUI_WAITS_S` | `0.5` | X11 (#353): how long a correction waits for the program that has not read the text before. |
| `X11_LOOK_S` | `0.5` | X11 (#353): an answer to "which window is in front?" that took so long, right before the key, is none. |
| `WINDOWS_LEAVE_S` | `4.0` | Windows: how long the end of the program waits for a paste that is not over (§7). |
| `DEFAULT_PASTE_KEY` | `'ctrl+v'` | xdotool key name of the usual paste shortcut. |
| `PASTE_KEY_BY_WINDOW_CLASS` | `{'urxvt': 'ctrl+Meta_L+v'}` | Per-window-class override of the paste shortcut, keyed by lower-case class name. The `Meta_L` (not `alt`) is deliberate: on the user's keyd setup `alt` maps to a keycode outside the Mod1 modifier, so urxvt never sees the chord. |

Two record types (named tuples):

- `PasteResult(pasted, replaced, note, exact=None)` — what an insertion did (`exact`: §7.5). `pasted`: bool, whether the
  insertion keystroke(s) went out. `replaced`: int, how many characters were BackSpaced away (0 for
  a plain insert). `note`: `None` or a short English reason why a requested replace was downgraded.
- `ReplaceRequest(chars, guard, old=None)` — a request to BackSpace `chars` characters before pasting.
  `old`: the text itself, when it may be replaced where it is (§7.5).
  `guard` is a zero-argument callable returning `None` (go ahead) or a reason string (refuse); it is
  evaluated atomically when the BackSpace burst is about to start (see §7.4).

## 4. Module-level helper functions

### 4.1 `held_modifier_keycodes() -> set[int]`

Returns the X keycodes of modifier keys currently pressed, according to the X server.

- Opens an Xlib display, reads the 256-bit key map (32 bytes, bit *k mod 8* of byte *k div 8* set
  means keycode *k* is down) and the modifier mapping (groups of keycodes; a keycode of 0 is a
  padding slot and is ignored). The result is the set of modifier keycodes whose bit is set.
- The display is closed whether or not reading succeeded.
- Any exception (no Xlib, no X server, Wayland, read failure) yields an empty set. It never raises.
- Non-modifier keys that happen to be held are not reported.

### 4.2 `wait_for_modifiers_released(timeout=MODIFIER_RELEASE_TIMEOUT_S) -> bool`

Blocks until `held_modifier_keycodes()` is empty, polling every `MODIFIER_POLL_S` seconds with a
monotonic clock. Returns `True` when nothing is held (immediately if nothing was held at the first
check, without sleeping), `False` once the deadline passes with something still held.

- On Windows (`sys.platform == 'win32'`) it returns `True` immediately without polling.
- Why it exists: xdotool's `--clearmodifiers` lifts held modifiers before its keystroke and presses
  them again afterwards; if the user released a modifier in between, xdotool leaves it logically
  stuck. Starting the paste with nothing held avoids that.
- `wait_for_keys_before_deletion()` waits in the same way, before the BackSpaces of a replacement on X11 into a window
  whose class is in `SHIFT_BACKSPACE_DELETES` (urxvt; xterm and WezTerm can send another sequence with Shift), until
  `x11_keys.keys_in_the_way()` is empty: the modifiers that make another command of BackSpace (step 8 of section 6),
  and Return and the keypad's Enter, which the X server would repeat into the target. Not Shift: it is still down
  after Shift+Enter (2026-12-29: held for 1.2 s, it kept the old text on the screen for 1.5 s).

### 4.3 `read_clipboard_for_restore() -> str | dict | LOST | None`

Returns what is on the clipboard so it can be put back after a paste, or `None` when there is nothing
to restore. Must never block indefinitely.

Since #257, between step 1 and step 2, `x11_clipboard.read()`: a plain text as it is (#263), or every type
that matters (`clipboard_types.worth_keeping`: one picture type, no live links) when the owner offers more.
Not all read within `CLIPBOARD_READ_TIMEOUT_S`, or more than 200 MB: `LOST` (an object, no string: a copy of
the word `lost` is a text), nothing is put back, and `ClipboardNotKept` is reported. Step 2 is for an owner
that does not list its types, and for a session where the X server cannot be asked. Wayland (`data_control.py`)
follows the same rules.

A refusal (SelectionNotify without a property) may mean "not yet": a remote desktop client refuses
other requests while it fetches the content for one. So when every type is refused, `read()` asks
again after each pause of `ASK_AGAIN_AFTER_S` (0.05, 0.1, 0.15, 0.2 s), as long as
`CLIPBOARD_READ_TIMEOUT_S` leaves twice the pause; what comes then is kept, and what was still refused
in that asking is asked for once more. Each asking takes the types the owner lists at that moment, so
another owner is read as itself; one that does not list any more is handled as such an owner below.
The paste logs `Clipboard read: its content came at asking N, after T s.` or `Clipboard read: its
owner refused for T s in N askings, taken for empty.` `read_text()` asks once: it runs while a paste
watches for an echo, and must not hold that up. Only the first paste after an owner took the selection
waits: the paste takes the selection from it. In a Wayland session through XWayland each of the two
selections can cost the pauses once.

**A known loss that no notice reports:** an owner that is still fetching from a slow far computer for
another asker, for longer than the pauses, is taken for empty, and its content does not come back.
The log line above is how to find such a case.

An owner that lists types that matter and **has refused every one of them all along** gives nothing
anybody could paste, so nothing is lost (a paste is 0.5 s later for it): `x11_clipboard.read()` returns `{}`, step 2 is not run, and
the paste goes as with an empty clipboard (afterwards empty, unless somebody has taken it
meanwhile), with no `ClipboardNotKept`; the log line says that the owner before gave nothing. If some
types come and others are refused, what came is kept. `LOST` stays for no answer in time, too
large, bytes that are no text, and a failed reading. An owner that refuses `TARGETS` or lists no
type is not known to give nothing: step 2 runs as before. `read_text()` (the echo check) returns
`None` for an owner that refuses, so it is never taken for our own text. In a Wayland session with
data-control a source cannot refuse: it closes the pipe with no bytes, which is an empty content.

1. If a Qt application instance exists **and Qt owns the clipboard**, return Qt's clipboard text and
   do not run any external program (asking an external tool would deadlock: the external tool waits
   for the owner, i.e. this very thread). Any error in this step is ignored and the next step runs.
2. Otherwise: run `xclip -selection clipboard -o` capturing output (bytes) with a
   timeout of `CLIPBOARD_READ_TIMEOUT_S`.
   - timeout or `OSError` (e.g. xclip missing) → `None`;
   - non-zero exit status (empty clipboard, no text target) → `None`;
   - output decoded as UTF-8 → that string; undecodable output (an image, e.g. PNG) → `None`.
   - In the frozen Linux build (the AppImage, #33) on a host without `xclip`: the bundled
     `xsel --clipboard --output` instead, where an empty output → `None` as well.

Not used on Windows since #256 (§7).

### 4.4 `active_window_id() -> str | None`

The identifier of the currently focused window.

- X11: runs `xdotool getactivewindow` (stdout captured as text, timeout 3 s, non-zero exit treated
  as failure) and returns its output stripped of surrounding whitespace; failure of any kind
  (non-zero exit, timeout, missing binary) or empty output → `None`.
- Windows: the foreground window handle (`GetForegroundWindow`) rendered as a decimal string; a
  null handle → `None`.

Callers: `InputSimulator.remember_target_window`, the clipboard paste path, and
`ui/correction_popup.py` (imports this function directly to remember the window to return to).

### 4.5 `window_class(window_id) -> str`

The window's class name in lower case, or `''`.

- A falsy `window_id` returns `''` without consulting the system.
- X11: the class part of the window's `WM_CLASS`, read through `Xlib`, stripped and lower-cased; no
  class, no such window, or any exception (no Xlib, no X server) → `''`. It never raises, and the
  display is closed in every case. Until #140 (0.3.3) this ran `xdotool getwindowclassname`, which
  crashes on a window without a class in xdotool 3.20211022.1 (the AppImage's) and does not exist in
  3.20160805 (Debian's and Ubuntu's, where the class was therefore never known).
- Windows: `GetClassNameW` into a 256-character buffer, lower-cased.

### 4.5a `window_exists(window_id) -> bool` (0.3.0, #75)

Whether `window_id` is still a window; the one platform seam of the continuous session's paste.

- A falsy `window_id` returns `False` without consulting the system.
- Windows: `bool(IsWindow(int(window_id)))`.
- X11: `xdotool getwindowname <id>` through `_xdotool`; a failure (`None`) → `False`, any answer,
  an empty name included → `True`.

### 4.6 `activate_window(window_id) -> None`

Gives the window keyboard focus and waits until it has it.

- X11: runs `xdotool windowactivate --sync <id>` (same invocation rules as §4.4). Failures are
  silently ignored.
- Windows: if the window is minimised (`IsIconic`), restore it (`ShowWindow` with `SW_RESTORE` = 9);
  then `SetForegroundWindow`; then poll `GetForegroundWindow` up to 20 times, 10 ms apart, stopping
  as soon as it equals the handle. Never raises for a window that does not take focus.

### 4.7 `paste_key_for_window(window_id) -> str`

`PASTE_KEY_BY_WINDOW_CLASS[window_class(window_id)]` if present, otherwise `DEFAULT_PASTE_KEY`.
Because `window_class` lower-cases, a class reported as `URxvt` maps to the urxvt override. An
unknown or missing window falls back to `ctrl+v`.

### 4.7a `blocked_reason() -> str | None`, `PasteNotSent` (0.3.4, #141, #142)

Why no key may be sent now; pinned by `tests/test_safe_paste.py`, which also covers the rest of this
section. First match wins:

- `session_lock.is_locked()` is true → `'screen-locked'`. `None` (nobody knows; always so on Windows)
  does not block.
- a Wayland session (`wayland.session.is_wayland()`) and `own_window_has_focus()` → `'own-window'`.
  In an X11 session and on Windows the focus is not asked for.
- otherwise `None`.

The dev switch's kinds of the same two names (`simulate.take`) count as true once.

`own_window_has_focus()`: Qt's application state is active, or the X server's focus window or one of
its parents carries this process's `_NET_WM_PID`. It never raises.

Where it is asked: in `typewrite` (§5.3 step 1b), and on X11 directly before the BackSpace burst and
directly before the paste chord (§6 steps 8 and 9); the `pynput` method asks again every 0.25 s while
it types. `ydotool` and `dotool` get the whole text at once, so they are asked for once. When there is
a reason the whole text is put on the clipboard (`pyperclip.copy`), no further key is sent, the old
clipboard is not put back, and `PasteNotSent` is raised with the reason in `paste_blocked`.
`error_log.classify` gives `('paste', <reason>)`.

### 4.8 `run_command(command) -> bool`

Runs `command` (an argv list) with `subprocess.run(command, check=True)`. On a non-zero exit it
prints `Error running command: <program> exited with status <n>` to stdout (never the
arguments: they can be the dictated text, #310) and returns `False`; so it does, with another line, when
the program cannot be started. Otherwise `True`.

Until #300 a failure called `sys.exit(1)`. Dictations are typed on a worker thread, which that ended
without a word: this text and every later one were lost until the next start of the program.

## 5. `class InputSimulator`

### 5.1 Construction — `InputSimulator()`

Reads `post_processing.input_method` once via `ConfigManager.get_config_value('post_processing',
'input_method')` and keeps it as `input_method`. The schema (`config_models.py`) allows `'pynput'`,
`'ydotool'`, `'dotool'`, `'clipboard'`.

After construction:

| attribute | value |
|---|---|
| `input_method` | the configured string |
| `target_window_id` | `None` |
| `last_paste` | a fresh `last_paste.LastPaste()` (default arguments); `main.py` later sets its `monitor_ok` and `popup_active` and wires it to the key listener |
| `dotool_process` | `None`, or the dotool child process when the method is `dotool` |
| `keyboard` | a pynput keyboard `Controller`, created only when the method is `pynput`, or when it is `clipboard` **and** the platform is Windows. Otherwise the attribute does not exist. |

When the method is `dotool`, a long-lived child is started with `Popen("dotool", stdin=PIPE,
text=True)` (program name as a single string, not a list). No other method starts a process at
construction.

### 5.2 `remember_target_window() -> None`

Sets `target_window_id` to `active_window_id()`. Called by `main.py` when the activation hotkey
starts a recording, *before* the status window can take focus, so that the paste later goes to the
window the user was in rather than to whatever holds focus when the text is ready. The value
persists until the next call (it is not cleared after a paste). Nothing else sets it: it is the window of the
newest recording, which may have begun while the text before is still on its way. So `main.py` sends the
window along with each text. Then the route hears that a recording began; on Windows only when the method is
`clipboard`, because that starts to read the user's clipboard (§7).

`own_targets` (#254, a `frozenset` of window ids, empty by default, replaced as a whole by
`main.name_own_targets`) are windows of this program that a paste must never go to: those of the
view that places the status label. When the window seen here is one of them, `target_window_id`
is `OWN_TARGET` (`'own-target'`) instead: the view is gone by the time the text arrives.
`target_for(window)` is that rule (`OWN_TARGET` for one of `own_targets`, else `window` itself); the
correction window notes the window it is opened over through it as well.

### 5.2a The windows of the entries (#289, #296)

- `window_of_this_take()`: `EntryWindow(target_window_id, <the identity noted with it>)`.
- `target_window_id` is a `TargetWindow` (#448): the number, a `str`, with the `window_identity()` that the
  window had when the recording began. It goes on with the text (`TakeText.target`, `SessionBuffer.target`).
  `number_was_given_away(window)`: the identity is another one now. `False` when either cannot be read.
  Then `window_exists()` is `False`. `typewrite` asks after step 1b, and again right before the paste key, or
  the first typed one: the text goes to the clipboard and `TargetWindowGone` is raised.
- `window_identity(window)`: `(process, class)`, or `None` when there is no such window or nobody can tell;
  never raises. X11: the process the server knows for the client (XRes), and `WM_CLASS`; Windows:
  `GetWindowThreadProcessId` and the class name. Left open: the same process makes a new window of the same
  class with the old number.
- `entry_windows` (`entry_windows.py`, in memory only, never logged): file name -> `EntryWindow`, and which
  one the newest text is of. A recording whose recognition failed is known too, but is not the newest.

### 5.3 `typewrite(text, replace=None, target=REMEMBERED, only_there=None) -> PasteResult`

`target` is the window this text is for (the clipboard method, §6 step 3): that of its own recording, or the
correction's; `None` is the window in front. Without it, `target_window_id`. `NO_WINDOW` (#296): nobody knows
the window, so before anything below but step 1 the text goes to the clipboard and `PasteNotSent('window-unknown')`
is raised.

`only_there` (#289, a correction): the `EntryWindow` that `target` is of. After step 1b, when
`window_identity(target)` is not the one it had then, the text goes to the clipboard and `TargetWindowGone` is
raised. The look whether `target` is in front (step 2a, and for `clipboard` right before the paste key) is made
in a Wayland session too.

The single entry point for inserting text. Callers: `main.py` (`on_transcription_complete`, return
value ignored) and `correction_paste.py` (uses the result and passes `ReplaceRequest`).

1. **Blank text.** If `text` is empty or whitespace only: print `Nothing to insert; skipping.` via
   `ConfigManager.console_print`, do nothing else (no clipboard change, no keystroke, no change to
   `last_paste`), and return `PasteResult(False, 0, None)`.
1a. (0.3.0, #69) `simulate.fire('paste')`: the dev switch's failed paste (`--simulate-error paste`)
   raises here, once, for a non-blank text; with nothing armed it does nothing.
1aa. (#254) The window this text is for (`target`; without it `target_window_id`) is `OWN_TARGET` or is
   in `own_targets`: for every method, put the
   whole text on the clipboard, send no key and raise `PasteNotSent('own-window')`, in every kind of
   session.
1b. (0.3.4) `blocked_reason()` (§4.7a), for every method: a reason raises `PasteNotSent`.
2. Read `post_processing.writing_key_press_delay` (seconds, float) — this read happens for every
   method, including `clipboard`, which ignores it.
2a. (#353) Every method but `clipboard` types into the window in front. So with a known target, and not in a
   Wayland session: activate the target, and when it is not in front then, type nothing: the text is on
   the clipboard and `PasteNotSent('another-window')` is raised, or `TargetWindowGone` when it is closed.
3. Dispatch on `input_method`:
   - `clipboard` → §6; its `PasteResult` is returned as is.
   - `pynput` → for each character: press it, release it, then sleep the delay (also after the last
     character). Every 0.25 s it asks `blocked_reason()` (§4.7a) again and, where step 2a did, which window
     is in front. A reason, or another window: nothing more is typed, the whole text goes to the clipboard,
     and `PasteNotSent('typing-stopped')` is raised, because a part is there; before the first character the
     reason itself (`'another-window'` for the window). `TargetWindowGone` when the target is closed. No
     answer about the window changes nothing.
   - `ydotool` → `run_command(['ydotool', 'type', '--key-delay', D, '--', text])` where `D` is `str(delay * 1000)` — the millisecond value formatted from a float, so a
     delay of `0.005` gives `'5.0'`. `False` (#300): the text goes to the clipboard and
     `PasteNotSent('not-typed')` is raised; part of it may have been typed.
   - `dotool` → write two lines to the dotool child's stdin, `typedelay D` and `type <text>` (same
     `D` formatting), then flush.
   - any other value → nothing is typed (see the quirk below).
4. For every non-clipboard method: call `last_paste.mark_unsupported('input_method <m> cannot be
   replaced')` (#84; it used to be `disarm(...)`, which left `LastPaste.text` unset so a later
   Shift+Enter reported `nothing-pasted`, a wrong reason: the tracker now says `not-supported`
   and the popup tells the user replace is not supported here), then return
   `PasteResult(True, 0, note)` where `note` is `'input_method is <m>, not clipboard'`
   if a replace was requested, else `None`. A requested replace is therefore never honoured by
   these methods; no BackSpaces are sent.

- **[QUIRK]** An unrecognised `input_method` types nothing but still reports `pasted=True`.
- The `dotool` method writes the text on one line after `type ` (`postprocess.one_line`: a line end becomes a space, or
  nothing between two Chinese characters; other control characters go). Until 0.5.0-rc.9 it wrote it verbatim, and
  what stood behind a line end was a dotool command of its own.

### 5.3a `paste_into(target, text) -> PasteResult` (0.3.0, #75)

Inserts a whole continuous session's text into `target`, the window `remember_target_window()` saw
when the session started (`main.py` keeps it in the session's `SessionBuffer`, so a later
`remember_target_window()` cannot change it).
Holds the same lock as `typewrite`. In order:

1. `text` not blank (#424; a blank one is left to §5.3 step 1), `target` truthy, not `OWN_TARGET`
   (#254: §5.3 step 1aa refuses that one) and
   (`simulate.take('target-gone')` or not `window_exists(target)`): put `text` on
   the clipboard (`pyperclip.copy`), send no keystroke, raise `TargetWindowGone(target)` (its
   `target_gone` attribute is true; `error_log.classify` calls it `('paste', 'target-gone')`). The
   dev switch `--simulate-error target-gone` spends its kind here.
2. Otherwise `_typewrite(text, None, target)`: everything of §5.3 and §6
   applies, with the target being `target`; `target_window_id` stays as it is. A `target` of `None` (the platform would not name the
   window) is not checked: the paste goes to whatever has the focus, as `typewrite` does.

The paste arms `last_paste` with the WHOLE session text. `main.py` calls
`last_paste.note_session_paste(segments, session_id)` after a successful `paste_into` (#84, #321): a session
of one segment is an ordinary dictation. After more than one, a correction of a single dictation gets
`session-paste (the last paste was a whole session of N dictations, not one)` from `replace_blocker`; only
a correction of the whole session with the same `session_id` may replace it, and every other guard holds for
it too: the segments' recognised texts, joined, must equal the pasted text. Another session, or one
nobody named, gets `session-mismatch`.

### 5.4 `cleanup() -> None`

When the method is `dotool` and a child is running: send it `SIGINT` (via `os.kill` on its pid) and
forget it (`dotool_process = None`). For every other method it does nothing. Calling it twice is
safe. First of all no key stays down (#404): a character that is being typed goes up and no other one goes down (waited for up to 0.5 s), and on X11 `x11_keys.leave()` does the same for the BackSpaces; when the server does not answer in that time, an `xdotool keyup BackSpace` that stays does it later. On X11 it then hands over the clipboard (§6b), on Windows it waits for a paste that is not over and hands over the text of one that broke off (§7). **[QUIRK]** the child is not waited for. Caller: `main.py` `cleanup()` on exit and restart.

## 6. The clipboard method (Linux/X11)

Goal: insert text by placing it on the clipboard and sending the paste shortcut to the target
window, because per-character synthetic typing is unreliable for CJK text and is intercepted by
input methods. Afterwards the previous clipboard content is restored.

Who does what (0.3.4, #49): the simulator decides the order of the steps and asks one route object,
chosen when it is built (`route_for_session()`), for the window in front, the clipboard, the pause
and the keys. `X11Route` is this section, `WindowsRoute` section 7; `tests/test_paste_routes.py` pins
the order of the questions.

The observable sequence, in order:

1. `wait_for_modifiers_released()`. If it returns `False`, print `A modifier key is still held after
   1.5 s; pasting anyway.` via `console_print` and continue. With a `replace` on X11
   into a class of `SHIFT_BACKSPACE_DELETES`: `wait_for_keys_before_deletion()` instead, without a message; this one
   follows in step 7 or 8.
2. `previous = read_clipboard_for_restore()`.
3. `target` = the argument `target` when one was given, else `target_window_id`; or, if that is falsy,
   `active_window_id()`.
4. If `target` is truthy: `activate_window(target)` then sleep 0.05 s.
5. Decide the replace (only if `replace` was given), first match wins:
   - no target → note `'no target window is known'`;
   - a Wayland session → note `'a Wayland session does not tell which window is in front'` (0.3.4,
     #141; the simulator's `last_paste` is also marked unsupported there when it is built);
   - `active_window_id()` (read again, after activation) differs from `target` → note
     `'the target window did not take focus'`;
   - otherwise the replace goes ahead with `replace.chars` characters.
6. `paste_key = paste_key_for_window(target)`; print `Pasting into window <target> (class
   <class or "unknown">) with <paste_key>.` via `console_print`.
7. `pyperclip.copy(text)`, then sleep `CLIPBOARD_SETTLE_DELAY`. With a `replace` on X11: when it goes ahead, no
   sleep here; when it was refused, the wait of step 1 for every modifier comes before the sleep.
8. If the replace goes ahead (and `chars` is non-zero): `blocked_reason()` (§4.7a), then enter
   `last_paste.synthetic(guard)`, where `guard` is `replace.guard()` and, if that allows, a re-read of
   `active_window_id()` that must still be `target` (#343; else `'the target window lost the focus'`).
   - If it yields a reason, send nothing; note becomes `'the guard changed before the first
     BackSpace: <reason>'`.
   - Otherwise `x11_keys.backspaces()` presses them one at a time over a connection of its own (XTEST), with
     `BACKSPACE_DELAY_MS` between (#353), and less when the program ends and the old text would not be gone in time
     (`pause_before_the_next()`, #528). Not xdotool, which nobody can stop: Ctrl + A at a random moment lost the
     whole text in 30 of 30 runs, now in 1 of 500. Before each it asks the X server, and the presses of the
     user are here with the answer (raw events of XInput2). It ends when the window in front is not `target`
     (`'another-window'`); when the user pressed a key or a button of the mouse (not the wheel), a
     modifier is down (Ctrl, Alt, AltGr, Super; Shift changes nothing, unless this keyboard has another
     key there), or `last_paste.moves` has changed (`'interrupted'`; this bracket is
     `synthetic(guard, only=KeyCode.BACKSPACE)`: another key is not ours). Then the replacement ends there, also
     when the window is back at once: the text goes to the clipboard, no key is sent, `PasteNotSent` of that
     reason, with `replaced`. When not one had gone out yet, it is a refusal instead (a note, and the plain
     paste). An X server that goes away, or takes longer than `X11_LOOK_S` for an answer: no further one, and
     the burst is marked failed. The connection stays open until the server has read everything (#404: closed
     before, it lost the release of the last key, and BackSpace was repeated without an end). When some had gone out, the replacement ends as above, with `'no-paste-key'`:
     a part of the old text with the new one behind it helps nobody. When none had: note
     `'the BackSpaces could not be sent'`, and the plain paste.
   - Unless the replacement ended there: the wait of step 1 for every modifier, and what is left of
     `CLIPBOARD_SETTLE_DELAY` since the beginning of this step.
9. `blocked_reason()` again (§4.7a; after a burst a reason also disarms `last_paste`). With a known target,
   `active_window_id()` must be it now (#353; before, only for a replacement, #343). When it is not, a plain
   paste activates it once more and looks again. Still not: the text goes to the clipboard, no key is
   sent, `PasteNotSent('another-window')`, or `TargetWindowGone` when it is closed. An answer that took
   `X11_LOOK_S` may be old: `'another-window'` at once, and nothing else is asked. After BackSpaces a click
   ends it here too. Then inside
   `last_paste.synthetic()` (no guard): run `xdotool key --clearmodifiers <paste_key>`. It was sent
   when it exited 0; not when it exited otherwise, could not be started, or did not end within 10 s. That one
   is ended, or its key would come later into whatever window is in front then; and
   `xdotool keyup v keyup Control_L keyup Control_R` (the keys of the chord, last one first) is started, which
   is never ended (#405: the X server could have read the press of Ctrl and not its release, and Ctrl stayed
   down). What had been sent can still come late: the reason is `'paste-key-late'` then, the text stays on the
   clipboard for it, and the next paste first waits until the keyup has ended and the text was read (10 s, on the GUI thread
   0.5 s; after that `'paste-key-late'` again, with the new text on the clipboard). If it was sent and no BackSpace burst failed,
   `last_paste.arm(text, target)`; otherwise `last_paste.disarm('the paste did not go out
   cleanly')`. Arming happens *inside* the bracket so that only a later real keystroke can disarm.
   A chord that was not sent (#300) ends the paste here: the text stays on the clipboard and
   `PasteNotSent('no-paste-key')` is raised, its `replaced` the number of characters already deleted.
10. If `previous` is not `None`: sleep `CLIPBOARD_RESTORE_DELAY`, then `pyperclip.copy(previous)`.
    A `None` previous (unreadable or non-text clipboard) is not restored.
11. Return `PasteResult(pasted, replaced, note)`.

Notes:

- The paste is still sent when a replace was refused or its burst failed — a refused replace
  degrades to a plain paste, into the target or nowhere (#353). Only a failed burst prevents arming.
- With no known target there is no activation and the default `ctrl+v` is used.
- All subprocess calls for keystrokes pass the argv as a list; text never goes through a shell.
- Steps 2, 7 and 10 are this way only where the clipboard cannot be owned (§6b).

## 6b. The clipboard is lent (X11, #263)

`x11_loan.py`; pinned by `tests/test_x11_loan.py` on an X server of its own. Before, the old text went back
0.4 s after the key, and a program that was busy for longer pasted it. (Chromium and Electron with a page
held up for 1 s: `tools/clipboard-probe/chromium_x11.py`.) Now:

- **A dictation is never the user's content.** With a picture on the clipboard, the first dictation used
  to stay there, the second one kept it as the old content, and a slow third one was pasted as the first.
  Now what was there comes back whatever it was: a text, every type of a richer copy (#257), or an empty
  clipboard. Our text stays only when nobody read it, when no key was sent, or when the old content could
  not be kept (`LOST`); the user is told each time.
- Step 2: when nobody has copied since our last paste, the old content is what that paste kept. After
  `ClipboardNotKept` that is nothing: the user has been told, and the next paste leaves the clipboard
  empty. A clipboard that has an owner and cannot be read is `LOST`, not empty.
- An echo is not a copy: a remote desktop client may take the clipboard to offer our own text. Within 10 s of the
  paste, the same text (line ends aside) from a program that is neither the target nor this one is still
  ours: the old content goes back over it, the next paste does not keep it, and an echo that comes up to
  3 s after the old content went back is put right once.
  Such a program has 2 s to hand the text over after a paste (`ECHO_READ_S`). Before the next one it has 1 s, on the
  GUI thread (a correction) 0.5 s, and then what step 2 reads is compared with our last text as well. Later than that, it is taken for a copy of the
  user's. It has that time only while it owns the clipboard (looked at every 30 ms): when nobody does any more,
  the waiting ends and our text is put there again; when another program does, or the same one has taken it
  anew, the owner is asked again. A user who copies the very same text in a third program within those 10 s
  gets the older content back instead: nobody can tell the two apart. In the target or in our own window it counts as a copy.
- **A reading that gives up does not harm the owner (#386).** The window that asked stays open on a thread
  `clipboard-late` until the late answer has come, all pieces of a large one too, at most 10 s (`LATE_S`). An answer to a
  window that is gone is an X error, and `xclip` ends by that, with what the user had copied. A content that is too large
  (`MAX_BYTES`) is given up in the same way.
  - When 16 such windows are open (`MOST_LATE`), nobody is asked any more, and the content is `LOST`.
  - When our program ends first, the window stays in the X server (`RetainTemporary`), until the session ends.
  - Each window gets a number by chance: the server gives the numbers of a closed connection to the next one, and an
    answer that comes after the 10 s must not pass for the answer to a new question.
  - Not covered: `xclip -o`, the second way to read, which is ended after `CLIPBOARD_READ_TIMEOUT_S`. It is used only for an
    owner that does not list its types.
- When the owner ENDS while step 2 reads, within 10 s of the last paste, what that paste kept is still what the user had
  (#386): it may have offered our text. When it had a new copy of the user's, that is gone with it, and the older content
  goes back. When somebody EMPTIES the clipboard meanwhile, there is nothing to put back, as directly before the key.
  Both hold too when the owner has given its text first and that is our own last one: nobody is there to be looked at
  then, and the dictation must not pass for the user's content.
- Before step 2, on any thread but the GUI's: when the program the last
  key went to has not read its text yet, wait until it has, or until its time is over; it would paste
  this text twice. The GUI's thread (a correction) waits for `X11_GUI_WAITS_S` only, and then no key is sent,
  also no BackSpace: the text goes to the clipboard, `PasteNotSent('program-busy')` (#353).
- What somebody copies between step 2 and step 7 is not lost (#353): the server's time is asked for before step 2,
  and the selection is taken as of that time, so the server refuses when it has a newer owner. Then step 2
  is done again, `COPIES_IN_A_ROW` times at most.
- Step 7: a thread of our own takes the selection and answers every request until somebody else copies.
  When that fails, `pyperclip` as in §6, and the log says so. A text that is only put there for the user
  (§4.7a, §5.3a) goes the same way.
- Before the first key (#299): when the target has read the text already, it is a program that reads each new
  clipboard, to send it on. Remmina's VNC leaves out one that comes within 1 s after the last one it sent. So when the
  clipboard changed less than 1.2 s (`SENT_ON_S`) before step 7, or nobody knows when, the text is offered once more
  when that time is over, with `CLIPBOARD_SETTLE_DELAY` once more behind it. A correction, on the GUI thread, does not wait: there the old
  clipboard can still be pasted.
- Directly before the key: when somebody has copied since step 7, that is read and kept, and the text
  lent again.
- Step 10 is done on a thread `clipboard-later`; the paste returns at once. It waits up to
  `X11_READ_TIMEOUT_S` after the key for the target to read the text, then until nobody has asked for
  0.4 s (at most 1.5 s), then offers the old content.
  - The target is the X client of its window, or another process of the same Wine; the server names the
    process of each reader. Asking only for the list of types is not reading.
  - A Chromium browser (not Electron) reads once when the key comes and again when its page pastes. After
    one read alone it gets the whole time, and nothing is reported.
  - Another program after the key, or the target before it, is no proof: the old content goes back when
    the time is over, and nothing is reported. Who asked before the key too, and known clipboard managers
    and remote desktop clients (`MANAGERS`), count as nobody. So does a program that has taken our text over, once
    the clipboard was emptied (#302). The age of a reader's process says nothing: Wine, a Vim in tmux and a program
    behind an ssh master paste through a process that is older than the key and no child of the target.
  - Nobody read it: the text stays, and `_report_paste` gets a `PasteNotRead`. No second key is sent.
  - Somebody has copied something else: it stays. The X server itself refuses to give the selection back to
    us then. When nobody had read the text before that (#301), it is lost to the program in front, and
    `_report_paste` gets a `PasteOvertaken` (`'paste-overtaken'`); else nothing is reported.
  - The clipboard has no owner any more (#301; a password manager empties it when its time is over): that is
    no newer copy. The text is put there again at once, at most 3 times (`EMPTIED_TIMES`), so a program
    that is only slow still gets it; and once more at the end, before a `PasteNotRead`. The old content does
    not go back after that, because it may be what was to be removed: the clipboard is empty again.
  - There was nothing to put back (step 10 of §6 is skipped): whether it was read counts all the same.
  - A key that was not sent (§6 step 9): the text stays, and the old content comes back after the next paste.
    Something copied meanwhile stays, and `PasteOvertaken` is raised instead.
- One log line a paste says who read the text and after how many ms, and when the old content went back
  or why not. No text is ever in it.
- A text of more than 200,000 bytes goes in pieces (INCR); there is no limit to its length.
- "Empty again" on X11: we stay the owner and offer no type (#298). Seven clipboard managers fill a clipboard that
  nobody owns with the last text they have read, the dictation. It reads and pastes as an empty one, the next
  paste finds nothing of the user's in it, and nothing is handed over at the end of the program; five of
  the seven fill it then (Clipman both as a program and as a panel plugin). Through XWayland nobody owns it, as before: a compositor hands an owner on.
- An old content that is plain text goes on to xclip, else xsel, as soon as it is back: the tool
  outlives this program, so a crash costs nothing. The next paste waits until the tool has the clipboard. We
  stay the owner of several types at once, which no tool holds, of a dictation that has to stay, and of a
  text that no tool takes.
  The tool runs in the foreground, as a process of its own: one that has not taken the clipboard within 2 s,
  or that somebody else was faster than, is ended. It would take it later, from the next dictation.
- `cleanup()` hands the text we still hold to such a tool: the old content when the target has read the
  text, else the text. Several types at once end with the program.
  - When it is the text, `clipboard-later` puts nothing back any more and reports nothing (#380): the end may take
    longer than its wait, and it would take our own tool for an echo.
  - When another program has the clipboard at that moment, there is nothing to hand over, and the thread goes on
    for as long as the process lives.

## 6a. The clipboard method in a Wayland session (0.3.4, #49)

`WaylandRoute`; pinned by `tests/test_paste_routes.py`, its client by `tests/test_wayland_client.py`.
The steps of §6, with these answers:

- `target()`: `active_window_id()`, but `None` for a window with neither a class nor a name (on KDE it
  stands for "some Wayland window"). A window that is in front already is not activated.
- The paste key is always Shift+Insert, the text on the clipboard and on the primary selection.
- Both selections are read, set and put back through the compositor's data-control protocol; where that
  is missing or failed twice, through XWayland (§6b's owner, one for each selection), and where that
  cannot be had either, with `xclip` or `xsel`, else `pyperclip`. The 0.15 s pause only without
  data-control. What our own Qt holds is taken from Qt on the GUI thread.
- A selection somebody else has set since our paste is not overwritten by the old one.
- **The text is lent (#267).** Before, the old content went back 0.4 s after the key, read or not. Now, on a
  thread `clipboard-later`: wait up to `X11_READ_TIMEOUT_S` after the key until somebody has asked for the
  text, then until nobody has asked for 0.4 s (at most 1.5 s), then put the old content back. Pinned by
  `tests/test_wayland_client.py` (`TheLoan`), `tests/test_x11_loan.py` (`ThroughXWayland`) and
  `tests/test_paste_routes.py`; measured with `tools/wayland-probe/slow_paste.py`.
  - Nobody can tell WHO asks: data-control does not say it, and through XWayland a Wayland program asks as
    the compositor. So whoever asks after the key has pasted, and when nobody does, the old content goes
    back all the same and nothing is reported.
  - A clipboard manager asks for every new text. With data-control, as many requests as came within 0.4 s
    after an old text went back, twice in a row, are taken for its own and do not count. So the first two
    pastes after the start are as before #267 when a manager runs.
  - The next paste (not on the GUI thread) waits while nobody has read the last text, at most until its time
    is over, and then keeps what that paste kept: a dictation is never the user's content, as in §6b. An empty selection is
    empty again. `LOST` is told once.
  - One log line a paste, without any text: when it was read, and what is on the clipboard now.
  - Not covered: a browser that looks at the text when the key comes and pastes later (§6b, `BROWSERS`)
    cannot be known here.
- No BackSpace is ever sent. Directly before the key `blocked_reason()` is asked again.
- The key goes out through the compositor's virtual keyboard, made ready before the clipboard is read;
  where that protocol is missing, through `xdotool`; where it is offered but failed twice, through
  `xdotool` only when an X11 window is in front. A chord that failed half-way is not sent again.
- A key that cannot be sent raises `PasteNotSent('no-paste-key')`; the text stays on both selections.

## 7. The clipboard method on Windows

Platform: `sys.platform == 'win32'`. Same steps 1–7 as §6 (modifier wait returns immediately, the
clipboard goes through `win_clipboard.py`, activation uses the Windows API), with these
differences (changed in 0.3.0, #84: a Windows paste used to disarm at once with `'replace is not
supported on Windows'` and never arm, so Shift+Enter in the correction popup always fell back to a
plain paste and named the wrong reason (`nothing-pasted`); it now replaces like X11 does):

- Step 5 (the replace decision) has no Windows exception: no target → `'no target window is
  known'`; `active_window_id()` (the foreground window handle, read after activation) differs from
  `target` → `'the target window did not take focus'`; otherwise the replace goes ahead.
- The keys are sent with the pynput controller, in the same two brackets as §6 steps 8–9:
  - if the replace goes ahead (and `chars` is non-zero): enter `last_paste.synthetic(guard)`, where
    `guard` is `replace.guard()` and, if that allows, a re-read of `active_window_id()` that must
    still be `target` (else the reason `'the target window lost the focus'`). A refusal sends
    nothing and becomes the note `'the guard changed before the first BackSpace: <reason>'`;
    otherwise press and release `Key.backspace` `chars` times, sleeping `BACKSPACE_DELAY_MS` ms
    after each; `replaced = chars`. Before the second and each later one, and when Ctrl is down and `v` is
    next (also after a refusal), `active_window_id()` must still be `target` (#343); else no further key
    is sent, the text is on the clipboard, and `PasteNotSent('another-window')` is raised;
  - Ctrl, Alt or the Windows key makes another command of BackSpace (#353; `windows_modifiers_down()`). Before the
    first BackSpace that key is waited for, `MODIFIER_RELEASE_TIMEOUT_S` at most, and then it is a refusal as
    above. Later nobody waits, because the user may select everything meanwhile: `PasteNotSent('interrupted')`
    at once. So it is when the user has clicked, or pressed another key than BackSpace (`last_paste.moves`),
    since the first BackSpace, up to `v`. While Ctrl is down for `v`, the user's keys are not told from ours;
  - inside `last_paste.synthetic()` (no guard): the chord Ctrl down, wait *h*, `v` down, wait *h*,
    `v` up, wait *h*, Ctrl up (#184), with *h* = `post_processing.paste_key_hold_ms` read for each
    paste (default 50 ms, 0 to 200; the pynput keys are the same as before: the virtual key plus
    the layout's scan code). *h* = 0, or a value that is missing or not a number, is the former
    instant chord: hold Ctrl (as a context), press and release `v`, no sleep. The waits are
    inside the bracket, and the echo margin starts when Ctrl is up. A key or a wait that raises
    still releases `v` and Ctrl. Then `last_paste.arm(text, target)`. `pasted` is always `True`.
  - if any key raises, `last_paste.disarm('the paste did not go out cleanly')` and the exception
    goes on; nothing stays armed. Whatever `_typewrite_clipboard` raises, on X11 too, carries the number of
    characters that were deleted, as `replaced` (#352). `correction_paste` tells the user.
  - if the replace goes ahead, all this only begins when the clipboard is free (the wait of the chord), holds
    the text, and could really be opened and closed again (a program may keep it open without naming a
    window) (#352). When it is not: `ClipboardBusy`, no key was sent, and the last paste stays armed.
  - a `PasteResult` of a replacement has an `ending` (#352, X11 too): an `Ending` that is settled when it is
    known whether somebody read the text, perhaps later and on another thread. "Replaced" is told only then;
    an error is told with the number deleted, and `text_gone` on it says that the text is not on the clipboard.
    It is an error too when somebody copied something else before anybody read the text; nothing else is
    reported then (#353). Every paste has one: after an error `last_paste` is disarmed, because the text is not
    in the document.
- The activity monitor is the pynput keyboard and mouse listener of the key listener's
  `PynputBackend` (key_listener.md §7): every real key outside the correction popup disarms (so
  Enter in Windows Terminal after the paste refuses the replace), keys inside the popup do not
  (`LastPaste.popup_active`), our own keys do not (the `synthetic` brackets and the echo window).
  `LastPaste.monitor_ok` is true only while both listeners really run (key_listener.md §7).
- **[QUIRK]** `PASTE_KEY_BY_WINDOW_CLASS` is consulted and logged but the keystroke sent is always
  Ctrl+V.
- **[QUIRK]** `LastPaste.SUPPRESS_MARGIN` (100 ms) was measured on X11 only; the Windows echo of our
  own SendInput keys is assumed to fit in it (to be confirmed on a real Windows machine).
- **The clipboard is lent (#256, `win_clipboard.py`).** Before, the old text went back 0.4 s after the
  key, and a program that read the clipboard later pasted the user's old text (15 of 15 with one that
  reads after 0.7 s; seen with Word). Now one thread with a hidden window owns the clipboard for the
  time of a paste, and offers the text by delayed rendering, so that Windows asks for it when
  somebody reads:
  - Step 2 and step 7 are one call, `lend(text)`: it keeps what is there and offers the text. Then
    sleep `WINDOWS_SETTLE_DELAY`.
  - What is kept (#257, `win_clipboard_formats.py`): every format, in its order, but for what Windows
    makes itself, pictures for the owner's window, and OLE's links and notes. Reading begins with the
    recording (`read_ahead`), one format at a time with the clipboard closed in between, and what was
    read counts only while the clipboard's sequence number is the same. `lend` reads the rest for at
    most 0.5 s. It is forgotten when the take ends.
  - Private formats, the content of files that are on no disk, more than 200 MB, not read in time, or
    not taken back by Windows: nothing is put back, the text stays, and `ClipboardNotKept` (code
    `clipboard-not-kept`) is reported, not raised: the paste itself was good. The toast is a warning and
    the label says nothing.
  - Out of Windows' clipboard history (Win+V) and its cloud clipboard (#420): beside everything that this route
    puts there (the offer, a text that stays, the old content that goes back) stand
    `CanIncludeInClipboardHistory` and `CanUploadToCloudClipboard`, each a DWORD of 0, as real data in the same
    opening of the clipboard. The old content is in the history already, since the user copied it, so its own
    two marks are not kept but written again as 0. An empty clipboard stays empty. When Windows does not take
    the marks, the paste goes on. What the user copies with a button of ours has no marks. Other clipboard
    managers get the text as before.
  - An owner that does not hand over a format: 0.5 s after the paste asked for the clipboard, the reading
    is given up from inside the call that waits (`interrupt`, a sent message), the content counts as not
    kept, and the paste goes on. Only an owner whose thread answers nothing at all still costs the paste
    (#197): `EmptyClipboard` waits for it.
  - While an owner makes a format that is read ahead, no other program can paste. When the take is over
    (cancelled, too short) the clipboard is closed at once. While the take goes on there is no limit, because
    who gives up the wait gives up the content: a format that is handed over after the asker has closed the
    clipboard is refused (1418, `ERROR_CLIPBOARD_NOT_OPEN`) and stays only promised (measured on Windows,
    2026-12-24, with an owner that needs 1200 ms). So after a cancelled take the next one who pastes waits
    the owner's time again, and gets it. Only the input method `clipboard` reads ahead (§5.2).
  - Before Ctrl goes down: V must not fall into 170 to 250 ms after any change of the clipboard, our
    own or another program's, because Windows' clipboard service opens it 200 ms after each (wait
    until that is over; the thread listens to `WM_CLIPBOARDUPDATE` from the first recording on); nobody
    may have the clipboard open (wait up to `WINDOWS_FREE_TIMEOUT_S`, then `ClipboardBusy` and no
    key). When another program changes the clipboard again and again, there is never a gap: after 0.5 s
    (`win_clipboard.PAUSE_S`, twice the 250 ms) the key goes out all the same, for it may be lost then, and
    without it the paste certainly is. Only when nobody has read the text and it is not on the clipboard any
    more is that a failed paste: `last_paste` is disarmed and `ClipboardBusy` is raised or reported.
  - Ctrl is down and *h* is over, V is next: nobody may have opened the clipboard meanwhile (wait up
    to `WINDOWS_FREE_AT_KEY_S`, then Ctrl up, no V, `ClipboardBusy`); and it must still be ours: what
    the user copied in that moment is kept, and the text lent again.
  - **Every paste looks at the window right before its keys** (#353; before, only one that had waited long for
    the clipboard). Windows may refuse the target the front in step 4, and the user may go elsewhere while
    we wait. When `active_window_id()` is not
    the target: activate the target as in step 4, and look once more. Before the BackSpaces; and
    with Ctrl down, V does not go out, Ctrl comes up first, and then the same, once (a replacement ends
    there). Still
    another window (or none): no key, the text is `put` on the clipboard for good, `last_paste` is disarmed,
    `PasteNotSent` with the reason `'another-window'`; a target that is closed: `TargetWindowGone`. No known
    target: nothing is looked at. A window of our own is not activated
    from the worker (that needs the GUI thread, which may wait for this paste), so there no key goes out either;
    a paste on the GUI thread activates it.
  - Whoever asks before the key gets nothing (but see the remote viewers below). After the key everybody gets the text who is not
    `rdpclip.exe` or `svchost.exe` (the remote desktop's clipboard and Windows' clipboard history read
    every change and paste nothing). The proof that it was read is a request of the target only: a
    process of its window or of a window inside it, one of the same program file, or one it started
    (not for Explorer, which starts every program). An asker without a window counts as another program:
    browsers built on Chromium 147 or later never name one, and read at the key and again when the page
    pastes, seconds later if it is held up. Once such an asker was served, no name that shows itself later
    is the proof (#387): Chromium opens the clipboard once more with its name, only to ask where the text
    came from.
  - Step 10 (#387; no fixed wait comes first): wait up to `WINDOWS_READ_TIMEOUT_S`
    for that proof, then put the old content back so long after the last moment at which somebody was seen
    with the clipboard open (at most 1.5 s more), unless somebody has copied something else meanwhile:

    | The key went to | Old content back |
    |---|---|
    | a program that gives its name | 0.4 s after its last reading (`QUIET_S`) |
    | Word, Outlook, or a Chromium window (class `Chrome_WidgetWin_*`), giving its name: they read twice | 0.8 s after it (`QUIET_LONG_S`), counted from when V and Ctrl are up if that is later: never sooner than in 0.4.0 |
    | an Electron app (`resources\app.asar` beside its program file), when the reader gave no name | 1.0 s after its last known reading (`ELECTRON_S`) |
    | anybody else, when the reader gave no name or was another program | after `WINDOWS_READ_TIMEOUT_S` and 0.4 s of quiet, as in 0.4.0 |

    If another clipboard manager was refused before the key, it gets the text for 0.3 s first.
  - Electron has no reading at the key: that is Chrome's own search for passwords that are used twice. The file
    is looked for once for each program file, on the thread `clipboard-later`, never on the GUI thread; not
    there, not readable, or not beside every program of the window: the last row. So is an asker without a name
    that asked before the key already, because it asks for every new text. Limits: an app that asks
    once more by itself, later than 1.0 s, gets the old content. And a clipboard manager that gives no name and
    asks only after our key looks like the app: a page held up for more than 1.0 s can then paste the old
    content, where 0.4.0 waited 3.8 s.
  - A program that gives its name, is not in the second row, and reads again between 0.4 and 0.8 s after its first
    reading gets the old content then; in 0.4.0 it did not. None is known.
  - One log line for each paste (#387): the program files that the key went to, who read the text and how long after
    the key, who asked before it, and after how long the old content was back or what is there instead. A
    reader without a name is `a program without a name`. No text, no window title.
  - The typing worker sends the next text as soon as the paste returns (#387). So when nobody can tell whether the
    program in front has read (a reader without a name, another program, a remote viewer, an old content that is
    lost), the paste returns not before `CLIPBOARD_RESTORE_DELAY` after its keys, as in 0.4.0. That is enough for a page
    of Chrome or Edge that is free (its second reading came 10 to 16 ms after V) or held up for 0.3 s (at most
    284 ms; 25 December 2026), and not for one held up for longer than about 0.45 s: no better than 0.4.0 there.
  - Another program read it: Windows then tells of no other reader. The paste returns after that time, and the
    thread `clipboard-later` waits until the target is seen with the clipboard open, or up to
    `WINDOWS_READ_TIMEOUT_S`, and puts the old content back. Nothing is reported. Two limits, accepted
    because the next dictation is never held up: a Chromium page held up for more than about 3.8 s
    after the key pastes the old content; and a second paste that goes out meanwhile is what such a page
    pastes twice, while the first text is missing there (one log line says that a paste went out while
    the one before may still be read, to see how often that is).
  - Nobody read it: the text stays on the clipboard, `last_paste` is disarmed and `PasteNotRead` (a
    `PasteNotSent` with the reason `'paste-not-read'`) is raised. No second Ctrl+V is ever sent.
  - A paste that breaks off (`ClipboardBusy`, a key that fails) leaves its text on the clipboard. When that
    cannot be put there because another program keeps the clipboard open, the offer stays, and from then on
    everybody who asks gets it, `rdpclip.exe` and `svchost.exe` too. An offer ends with the program, so
    `cleanup()` tries once more to put the text there (at most 2 s). The next paste brings the old content back.
  - The program ends while a paste is not over: `cleanup()` waits for it, for at most `WINDOWS_LEAVE_S`, and the
    old content goes back by the rules above, never earlier: the program in front would paste it. It costs
    nothing when no paste is under way. When the time is over first (a remote viewer), or nobody has read the
    text, the text stays, really there. A `lend` that still waits for the owner counts as a paste that is not
    over; when the time is up it is given up at once: no key, and when the owner answers, the old content (or
    the text, when that could not be kept) is really put there. After it no window of ours owns the clipboard (#278).
  - A dictation that waited for its paste when the program ended (#496) runs under `until(deadline, work, ...)`:
    after the deadline it takes no clipboard and sends no key (`TimeIsOver`, on every route). What had
    been taken before is left as after any paste that broke off. The time that the end has waited for such ones is
    taken off `WINDOWS_LEAVE_S`.
  - A correction is pasted by the typing worker, in its turn behind the dictations
    (`waits_for_the_clipboard()`, main.md `paste_correction`). A paste on the GUI thread would still do all of
    step 10 on a thread `clipboard-later`, which reports a `PasteNotRead` itself;
    the program makes none here.
- **A remote viewer or the console of a virtual machine gets the real text before the key (#256,
  `win_clipboard.VIEWERS`).** Such a program (VNC, AnyDesk, ...) reads the local clipboard when it changes and
  sends the text to the other computer; the paste key then pastes what is there. With an offer that is
  refused before the key, each dictation pasted the one before it. So, as 0.3.6 did for every program:
  - The program of the window in front decides (the target's, when Windows names none), not the window of the
    recording's start. It is asked after the BackSpaces, before Ctrl goes down, and once more right before V.
    The name counts in any capitals; a program that cannot be found is no viewer. `mstsc.exe` is not in the
    list: RDP asks for the data at the paste.
  - The text takes the place of the offer, and `WINDOWS_VIEWER_SETTLE_S` passes (also on the GUI thread, and
    with Ctrl down when the viewer came to the front only then). The other rules for the key stay.
  - The old content goes back `WINDOWS_VIEWER_DELAY_S` after V, on the thread `clipboard-later`; the paste has
    returned long before. A next paste in that time keeps the same old content. Nobody can tell whether the
    text was read, so there is no `PasteNotRead`; `ClipboardNotKept` is reported as ever.
  - The other computer may send the text back, and then the viewer owns the clipboard. The same text (but for
    line ends and white space at the end) still counts as ours; anything else is somebody's copy and stays.
    Limit: a text that comes back changed, or after the old content has gone back, counts as a copy.
  Pinned by `tests/test_remote_viewer_paste.py`.
- **No clipboard call waits without a limit (#197).** Every call runs on the clipboard's own thread
  and the caller waits at most 2 s (`win_clipboard.ANSWER_S`; `lend` on the typing worker 6 s, `LEND_S`, for an
  owner whose thread is busy, such as Excel with a large copy), then `ClipboardBusy` (a
  `PyperclipException`); a call that answers later changes nothing any more. A set with no answer
  fails the paste, a restore with no answer leaves the pasted text. A caller on the GUI thread goes on
  answering sent messages while it waits: the clipboard may belong to our own Qt.
  Pinned by `tests/test_windows_clipboard_bounded.py` and `tests/test_win_clipboard.py`.
- **Nobody owns the clipboard after a paste (#278).** Every write has a window of its own, destroyed right
  after it; only the window of an offer lives on, until the offer is over. It is destroyed while we have the
  clipboard open once more, with the window that never owns it (#372): destroyed while another thread of the
  process reads, it damages the memory (0xc0000374, 9 of 9 processes). When somebody reads just then, no paste
  waits: it is tried again for `OPEN_S`, and then at the next change. `cleanup()` waits for it, `OPEN_S` at most. Before, the next copy in our own
  windows waited for our Python window while it kept the GIL, for 3 to 5 s. Our own windows use the clipboard
  with the GIL free (`ui/widgets/clipboard_calls.py`); a copy there within 0.5 s after the paste key first
  waits until the program in front has read the text (`let_the_paste_arrive()`).
  Pinned by `tests/test_win_clipboard.py` and `tests/test_clipboard_calls.py`.

### 7.5 The exact replacement (#85, Windows, `post_processing.exact_replace`, off by default)

Only with the setting on and `input_method: clipboard`; otherwise `accessibility/` is never imported, and
switching the setting off ends its thread. The setting is read for each paste.

- After every paste that went out, `Replacer.pasted(text, window)`; it returns at once.
- `paste_correction` sets `ReplaceRequest.old` when `LastPaste.exact_blocker` allows it: the newest entry,
  the text of the last paste, the same window, no session paste, and a working key monitor. The paste
  need not be armed. It runs on the typing worker, as every correction on Windows, never on the GUI thread.
- After the target took focus, `Replacer.select(old, window)`. Its answer decides (`rules.ACTIONS`):
  - `selected`: the text without its outer spaces goes on the clipboard (lent, as in §7), then Ctrl+V.
    Right before V, with Ctrl down: the target is in front, `LastPaste.moves` has not changed since
    before the selection, and the text is still selected. Otherwise no V, `cancel()`, a plain paste.
    Then `arrived()`: seen, the old clipboard goes back and the result is `exact='done'`; the paste is
    remembered but not armed, because the caret need not be behind it. When the caret's old place could
    not be measured, or the program did not move it back, the result is `exact='caret-behind'`: replaced
    all the same, and the notice says that the cursor is behind the corrected text. A caret that stood
    inside the old text belongs there, so that is `'done'`. A caret that has not moved is asked for
    again 0.2 s and 0.4 s after the first time, within the same 0.7 s (#280), only while the new text
    stands in front of the caret and `LastPaste.moves` has not changed. Not seen: `exact='unknown'`,
    nothing more is sent (no Ctrl+Z), the text stays on the clipboard, the user is told.
  - `backspace` (nothing is known): §7.4 with all its guards.
  - `plain` (the text changed, or is there twice): a plain paste, never a BackSpace, also when armed.
  - `notify` (the state is unknown): no key; `exact='unknown'` as above.
- A text of several lines is not tried. Reasons are fixed words; no text of the field is logged or shown.

Pinned by `tests/test_exact_replace.py` and `tests/test_accessibility.py`.

## 8. Timing summary

- Modifier wait: up to 1.5 s, polling every 20 ms.
- Clipboard read: at most ~1 s (xclip timeout).
- After activation: 50 ms. After `copy`: 150 ms (Windows: 50 ms). After the paste key: 400 ms before
  restore (X11: and until the text has been read, at most 3 s more, for which nobody waits but the next
  paste). Windows: until 0.4, 0.8 or 1.0 s after the reading, or 3.8 s when nobody can tell (§7). A remote viewer on Windows: 250 ms more before Ctrl, and 5 s after V, for which
  nobody waits.
- xdotool helper calls (§4.4, §4.5a, §4.6): 3 s timeout each.
- BackSpace burst: 8 ms between keys.
- `session_lock.is_locked()`: 5.3 ms median, 7.3 ms worst of 50 (X11 with 101 windows, 2026-12-16), asked
  twice per paste; 300 ms at most when logind or the X server hangs.
- `typewrite` is synchronous and runs on the caller's (GUI) thread.

## 9. Dependents (call sites, 2026-12-06)

- `src/whispernib/main.py`: constructs `InputSimulator()` in `initialize_components`; uses `.last_paste`
  (sets `monitor_ok`, `popup_active`, passes `on_activity` to the key listener); calls
  `remember_target_window()` on activation, `typewrite(result)` on transcription complete,
  `cleanup()` on exit.
- `src/whispernib/correction_paste.py`: imports `ReplaceRequest`; calls `simulator.typewrite(text)` and
  `simulator.typewrite(text, replace=ReplaceRequest(len(expected), guard))`, reading
  `PasteResult.pasted/replaced/note`.
- `src/whispernib/ui/correction_popup.py`: imports `active_window_id`.
- Tests that reach into this module today: `tests/test_clipboard_read.py`,
  `tests/test_replace_paste.py` (patch `_xdotool`, `active_window_id`, `read_clipboard_for_restore`,
  `wait_for_modifiers_released`, `pyperclip`, `subprocess.run`, `time.sleep` on the module, and
  construct `InputSimulator` via `__new__`), `tests/test_correction_popup.py`. A rewrite should keep
  those module-level names patchable (they are looked up as module globals at call time) or those
  tests must be updated together with it.
