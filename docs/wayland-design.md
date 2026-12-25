# Dictation on Wayland: design for 0.3.4 (#49)

2026-12-16; section 11 says what is built. The facts behind it are measured in
[`research/wayland-input.md`](research/wayland-input.md) and, for the hotkey portal,
[`research/wayland-shortcuts.md`](research/wayland-shortcuts.md), the working sketches are in
[`tools/wayland-probe/`](../tools/wayland-probe/). What was **not** measured is marked (assumed).

## 1. Goal and borders

In a Wayland session on GNOME, KDE Plasma, Hyprland and sway, the recording hotkey works whatever is
in front, and the text arrives there, after a set-up the user does once. X11 sessions and Windows
keep their behaviour, with one exception: the lock check (section 4) applies to every paste on Linux.

Not in 0.3.4: native Wayland windows for our own interface (the status label stays on XWayland), the
`input` group, ydotool, ibus, and replacing the last paste in a Wayland window (section 4).

**What XWayland costs (#236).** Every other X11 client of the session can read the keys typed into our
windows, an API key in Settings included; a native Wayland window prevents that (measured on sway, KWin
and GNOME). `QT_QPA_PLATFORM=wayland` set by the user wins and gives native windows, and then the status
label takes the focus and a dictation may not be pasted. What it would take to have both, and why it
needs no second process: [`research/wayland-windows.md`](research/wayland-windows.md).

## 2. Four rules that come before any feature

1. **No key is sent while the screen is locked.** On KDE the keys reach the password field.
2. **No key is sent while one of our own windows has the focus**, unless the user clicked "paste" for
   that very window (nobody does). The correction window pasted into itself on KDE.
3. **The last paste is replaced only when the target was checked** just before. In a Wayland window it
   cannot be, so there is no BackSpace burst there, ever. A wrong BackSpace destroys text.
4. **A paste that cannot be sent leaves the text on the clipboard and says so.** It never vanishes and
   never goes to a place we could not name.

## 3. Modules

All new code is in one package that imports neither Qt nor pynput at module level, so it can be
tested without a display.

| Module | What it does | Must not |
|---|---|---|
| `wayland/session.py` | `describe()`: is this a Wayland session, which desktop, which portals with which version, which Wayland protocols. One probe at start-up on a worker thread, cached | decide anything |
| `wayland/portal.py` | the D-Bus side: connection (jeepney), `Registry.Register`, requests and their `Response`, `Closed`. Owns one thread that reads signals | know about dictation |
| `wayland/remote_keys.py` | the RemoteDesktop session: permission state, restore token, `press(chord)` | touch the clipboard |
| `wayland/virtual_keys.py` | the same `press(chord)` over the virtual-keyboard protocol | |
| `wayland/wire.py`, `wayland/data_control.py` | a small Wayland client of the standard library; read and set both selections | open windows |
| `wayland/shortcut.py` | the GlobalShortcuts session: bind, `Activated` / `Deactivated`, debounce | start recordings itself |
| `session_lock.py` (not only Wayland) | `is_locked()`: logind's `LockedHint`; in an X11 session also a known locker's window over every monitor | block longer than 300 ms |
| `desktop_entry.py` | writes and updates `~/.local/share/applications/io.github.iblislin.whispernib.desktop` | act without the user's yes |

Where they plug in:

- **`input_simulation.py`** gets a small seam instead of more branches. Today `_typewrite_clipboard`
  mixes four questions. They become one object chosen at start-up, `PasteRoute`:
  `target()` (what we know about the window in front, or "unknown"), `read_selections()`,
  `set_selections(text)`, `press_paste()`, `restore(...)`. `X11Route` is today's code moved, not
  changed; `WindowsRoute` likewise; `WaylandRoute` combines a clipboard (data-control, else XWayland)
  with keys (portal, else virtual keyboard, else `xdotool`). The spec
  `docs/rewrite-specs/input_simulation.md` and its tests stay valid for the first two.
- **`key_listener.py`** gets a third backend, `PortalBackend`, with the interface the two others have.
  It reports the chord as a whole, not keys: `on_input_event` cannot be fed, so `KeyListener` gains a
  way to fire activate / deactivate directly. `reports_activity` is **False**, which already makes
  `LastPaste` refuse every replace: the existing guard then says the truth.
  KDE needs the same truth for the X11 listener: it sees modifiers but no letters typed into Wayland
  windows, so in a Wayland session `PynputBackend.reports_activity` must be False as well.
- **`main.py`**: `remember_target_window()` stores the route's answer. On KDE the X11 window that
  stands for "some Wayland window" has no class and no title; the route returns "unknown" for it, so
  nobody tries to activate it or compare with it.
- **The correction window** hides itself before it pastes in a Wayland session, waits until it has
  lost the focus (Qt's `applicationState`, at most 500 ms), then pastes to whatever is in front. If
  it still has the focus: rule 2, text on the clipboard. **Hiding does give the focus back** to the
  window that had it before: measured on GNOME 51.2 and KDE Plasma 6.8.4, into a Wayland and an X11
  window each, with Enter and with Shift+Enter (`tools/wayland-probe/safe_paste.py`), and
  on sway 1.12 and Hyprland 0.57.2 into a Wayland window with Shift+Enter. It waits for Shift to be let go before it hides: afterwards nobody can ask.

Thread rules as in `.claude/rules/pyside-pitfalls.md`: the portal thread and the Wayland connection
hold no QObject; results go to the GUI through a `WorkerRelay`. Pastes run on the existing typing
worker.

Dependencies: none new. jeepney 0.9.0 (MIT) is in the lock file through keyring; it becomes a direct
dependency for Linux, so that keyring cannot take it away. No `wtype` or `wl-clipboard` (GPL) is
bundled.

## 4. One paste, step by step

1. Take the typing lock; wait for held modifiers (X11 only: a Wayland client cannot ask).
2. **Locked?** Yes: text to the clipboard, state "the screen was locked", stop. Unknown (no logind):
   go on. On sway and Hyprland `LockedHint` stays `no`, so the locker's process is looked for. The check is also made in X11 sessions.
3. **Our own window in front?** Yes: as in rule 2.
4. Read both selections. A selection that is our own (it carries the type `application/x-whispernib`)
   is never read back and never "restored".
5. Put the text on both selections; 150 ms settle time through XWayland, none with data-control (the
   offer is in place when the compositor has answered a `sync`).
6. Press Shift+Insert. In an X11 session: today's key per window class.
7. After 400 ms put both selections back.

The lock is asked twice, in step 2 and directly before step 6: the settle time is long enough for a
screen to lock. The remaining gap is a few milliseconds and stays. Our own window is looked for at
the same two moments, in Qt's state and in the X server's focus: a correction is pasted on the GUI
thread, whose own knowledge of the focus stands still meanwhile.

**X11 sessions without a desktop** lock with a program that tells logind nothing. Its window can be
seen: i3lock (and i3lock-color, which betterlockscreen starts), xscreensaver, xsecurelock and xlock
name themselves in `WM_CLASS`; slock and xtrlock do not, and for light-locker, mate-screensaver and
cinnamon-screensaver the source does not say. Tried with the real i3lock-color on an Xvfb: before, the
keys of a paste and of typing moved its indicator; with the check no key was sent and the text was on
the clipboard. On Wayland no window can be seen, and the lock protocol (ext-session-lock)
tells other clients nothing.

**sway and Hyprland**: the sign is the locker's process. swaylock and hyprlock run exactly as long as
the screen is locked (measured: none before, one while locked, none after); one of this user on our
compositor counts. sway's IPC shows no difference, and Hyprland's only one is `LOCK` in a monitor's
`solitaryBlockedBy`, a list about direct scan-out that may change. Not seen: any other locker, and a
locker that crashed, after which the compositor stays locked.

**Windows needs no lock check.** Only one desktop receives input, the Winlogon desktop while the
workstation is locked, and applications cannot access it
([Desktops](https://learn.microsoft.com/en-us/windows/win32/winstation/desktops)), so the keys of
[`SendInput`](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput)
cannot get into the password field. Read, not tried. Not safety, but worth knowing: the program does
not see that the keys went nowhere, so it puts the old clipboard back and says nothing; the text is
then only in the correction list.

**Shift+Insert everywhere on Wayland**, because the program in front is unknown. A setting "paste key
on Wayland" (Shift+Insert, Ctrl+V) covers programs that use it for something else.

**Session length of the portal.** GNOME shows an orange indicator while a session is open, KDE shows a
notice at each start. So: GNOME opens it when a recording starts and closes it after the paste; KDE
keeps one for the life of the program. Opening takes 35–210 ms and happens while the user speaks.
GNOME closes the session when the screen locks; a `Closed` signal or `Invalid session` means "open
again with the token", once, then fall back.

## 5. The hotkey

| Desktop | Route | Right Ctrl alone | Hold to record |
|---|---|---|---|
| X11, any | today's listener | yes | yes |
| KDE | today's listener for a chord of modifiers only; the portal for a chord with another key | yes | yes |
| GNOME 48 and later | portal | yes | **no** (no release is reported); yes with a key that is not a modifier |
| Hyprland | portal; the user binds the key in the configuration | yes | yes |
| sway, older GNOME, no portal | the command (below) | yes on sway | no |

- The KDE split exists because the portal there turns the right Ctrl into "any Ctrl" and fires on
  release. Never run both for one chord: every dictation would start twice.
- **Debounce**: an `Activated` less than 700 ms after the previous one is the key repeating (GNOME
  repeats every 30 ms after 500 ms). `Deactivated` ends a hold; if it never comes, the next
  `Activated` after a pause counts as a new press and ends it.
- **An interface that is announced may still refuse** (Hyprland's portal on sway). The route counts as
  present only after `CreateSession` has succeeded.
- The chord the user set in the program is sent as `preferred_trigger`. The desktop may let the user
  change it; the text that comes back (`trigger_description`) is what the settings page shows.
- **The command**: `WhisperNib.AppImage --record toggle` (and `start`, `stop`). `AppRun` answers it
  itself without starting Python, like `--version` (0.01–0.03 s instead of 0.6–1.0 s): a static
  helper of a few lines of C, built with the other native parts, writes `record-toggle` to the
  existing socket. `toggle` there belongs to the correction window. `bin/whispernib --record toggle`
  does the same through the venv's Python with no Qt import (send_word.py took 11–100 ms).
  While locked it starts nothing; it may always end a recording, whose text then waits on the
  clipboard.

## 6. The states of a permission

The same five for "paste" and for "hotkey", kept apart:

| State | Meaning | What the program does | What the user reads |
|---|---|---|---|
| `unsupported` | this desktop has no such route | next in the fall-back order | "This desktop does not offer it." and the command to bind |
| `not_asked` | nothing was ever asked | never asks on its own during a dictation; shows the button; on GNOME sends no paste key (section 8) | "Set up" |
| `asking` | the desktop's dialog is open | waits without a limit, no second request; a dictation meanwhile leaves its text on the clipboard | "Answer the window the desktop has opened." |
| `allowed` | works; a restore token is kept (paste) or the desktop knows the key (hotkey) | uses it | "Ready", the key as the desktop names it, "Test" |
| `refused` | the user said no, or the desktop took it back | does not ask again by itself; text goes to the clipboard | "Not allowed." and "Ask again" |

Moves: `allowed` → `asking` when a kept token no longer restores: the desktop opens its dialog by
itself then, so the program tells the user why in the status label. `allowed` → `refused` on response
1. Any → `unsupported` is decided at start-up only.

The restore token is for one use: each `Start` returns a new one, also after a refusal the old one is
gone. It is written to disk (0600, the data folder, beside `credentials.json`) before the first key is
sent. It is no secret that opens anything elsewhere, but whoever has it and our application id can
press keys; it never goes into an export or a log. Two token files, if the set of rights ever changes:
asking with other rights than before uses the old token up and asks again.

## 7. What the settings page shows

A block "Wayland" at the top of *Recording options*, only in a Wayland session on Linux:

- one line: the desktop and what works now, e.g. "GNOME 51 on Wayland: hotkey ready, paste not set up";
- **Paste into other programs**: state, the button "Set up" / "Ask again" / "Test". Before the desktop's
  dialog opens, our page says what it will look like and which switch to turn on, in the desktop's own
  words: GNOME's dialog names no program;
- **Recording hotkey**: state and the key as the desktop calls it; "Change in the system settings"
  (`ConfigureShortcuts`, version 2 of the interface; on version 1 the name of the page to open). On
  Hyprland the one line for `hyprland.lua`, with "Copy". On sway the `bindsym` line;
- beside *Recording mode*, when "Hold" is chosen and the route cannot report a release: "This desktop
  does not report when this key is let go. Choose a key that is not Ctrl, Alt, Shift or Win alone.";
- *Input backend* gains "portal"; `auto` chooses as in section 5. The Linux default of the AppImage
  changes from `pynput` to `auto`, and `auto` stops choosing evdev unless the devices can really be
  read. An explicit choice of the user wins.

"Test" opens a small text field of our own, says "in three seconds", and pastes into it on purpose:
the one place where rule 2 is lifted.

The notice at the first start (`wayland_notice.py`) becomes: "Two things need your permission here",
with one button to this block. The diagnostics page lists session type, desktop, portal versions, the
two states and the chosen routes, and never the token.

## 8. Order of fall-back

Paste keys: portal → virtual keyboard → `xdotool` through XWayland → none (clipboard and a message).
Clipboard: data-control → a selection of our own through XWayland (#267) → XWayland tools → none (then
nothing is put back).
Hotkey: section 5's route → the command.

A route falls through only when it is `unsupported`, or failed twice in a row, not when the user
refused it: going around a "no" would be wrong.

**On GNOME, before "Set up", no key is sent at all** (#180, the maintainer's choice of 2026-12-21;
until then `xdotool` was used while the portal was `not_asked`). GNOME's XWayland runs with
`-enable-ei-portal`, so the `xdotool` key becomes GNOME's own Remote Desktop dialog in the middle of
the dictation: `xdotool` reports success, the key is lost, and putting the old clipboard back lost the
text as well (found in `tools/gnome-test` on GNOME 51). Once allowed, that grant does paste, but GNOME
asks again after about 10 idle minutes and after each login, and the program cannot tell whether
XWayland's grant is live at the moment of a paste. So the paste leaves the text on the clipboard (the
old clipboard is not put back) and reports `paste-not-set-up`, whose message points to "Set up" in
Settings › Recording options › Wayland. KDE, sway and Hyprland keep the order above.

## 9. The source install

The same code, with three differences:

- it has no AppImage to point a `.desktop` file at: `Exec` is `bin/whispernib`, and the file's name is
  `io.github.iblislin.whispernib.desktop` in both cases because that name is the application id. If both are installed the
  last one to write it wins; the permission belongs to the id, so both programs share the desktop's
  answer but not the token (each data folder has its own). Only one of them runs at a time anyway;
- `systemd/whispernib.service` sets `DISPLAY` and `XAUTHORITY` by hand. On Wayland the unit must take
  both and `WAYLAND_DISPLAY` from the user manager's environment, which the desktops fill. (assumed
  for the unit; the probes ran that way.) The unit is called `whispernib.service`, which the portal
  does not read as an application, so `Register` is needed there too;
- `xdotool`, `xsel` or `xclip` are the system's.

The `.desktop` file reverses a decision of #33 ("the program writes no files there"). It is written
only when the user presses "Set up" for the hotkey, with a sentence that says so, and the updater
keeps its path right.

## 10. What can be tested without a desktop

| Where | What |
|---|---|
| Unit tests, no bus | the debounce; the permission states as a table of events; the choice of routes from a `describe()` result, one row for each desktop measured; step order of a paste with fake routes (locked, own window, refused, session closed in between); the Wayland wire format against recorded bytes |
| A mock portal on a private bus | a Python service under `dbus-daemon --session`, written for the tests with jeepney: answers `CreateSession`, `SelectDevices`, `Start`, `BindShortcuts`, with response 0, 1, 2, never, or a closed session. Pins tokens, "ask once", re-opening, the trap of section 5. xdg-desktop-portal tests itself against mock backends in the same way |
| A headless sway in a container | the virtual keyboard, data-control, the clipboard put back, the bound command: real protocol, no portal. (The containers of #33 ran sway like that; the new client has not been tried there.) |
| The virtual machines only (`check.py`; `safe_paste.py` for the lock and the correction window, with the AppImage itself) | the dialogs, keys arriving in windows, hold to talk, the lock screen, the correction window giving the focus back. Before each release that touches this code: gnome, ubuntu, kde, wlr. Each takes one to two minutes |
| Real hardware | microphone and GPU, as today |

`program_paste.py sway|Hyprland|kde|gnome APPIMAGE SHOTS` runs steps 3 to 5 with the program itself: a
dictation into a Wayland and an X11 window, the user's two selections back, the bound command. On
Hyprland 0.57.2 the primary selection is empty after a paste into an X11 window: the compositor loses
whatever is set while an X11 window has the focus, also by a second `wl-copy --primary`.

`check.py` then drives the program itself instead of the probes, through `--selftest`-like switches.

## 11. Steps, each can land alone

1. **Safety, all Linux sessions. Built (#141, #142).** `session_lock.py` and rules 1–3: no paste when
   locked, none into our own window, no replace when the target is unknown, `reports_activity` False
   under Wayland. Fixes both faults found on KDE without any new route. `wayland/session.py` holds
   only `is_wayland()` so far.
2. **The seam. Built.** `X11Route` and `WindowsRoute` in `input_simulation.py`: moved code, the spec
   tests unchanged. There is no class `PasteRoute`: `X11Route` is the base the others change.
3. **data-control. Built.** `wire.py`, `data_control.py`; KDE keeps the user's clipboard again, still
   with `xdotool`. Shift+Insert and both selections in Wayland sessions. `compositor.py` holds the one
   connection and its thread. Different from section 4: a selection of our own is not asked for over
   the wire but remembered, because after the first paste the user's text IS one of ours; a selection
   somebody changed since our paste is left alone.
4. **virtual keyboard. Built.** sway and Hyprland paste everywhere. No permission, so no page yet.
   Where a virtual keyboard is offered and none can be had, `xdotool` is used only with an X11 window
   in front: it would report success while a Wayland window got nothing.
5. **The command. Built.** `--record toggle` in `AppRun`, `bin/whispernib` and the socket. sway is
   complete; every other desktop has a way out. `AppRun` finds the socket in shell, and its helper
   (`packaging/linux/send-line.c`) only writes the line; it is linked to the host's C library, not
   static. The program drops a toggle within 700 ms of the one before: sway repeats a bound command
   while the key is held.
6. **portal.py, the mock, the permission states**, and the RemoteDesktop route. Built, the
   smallest form: `wayland/portal.py` (jeepney; `Registry.Register` is optional, xdg-desktop-portal
   before 1.19.4 has none) and `wayland/remote_keys.py` (only keys, `NotifyKeyboardKeycode`
   Shift+Insert; the clipboard stays as it is, XWayland on GNOME, no Clipboard portal). Offered
   only where RemoteDesktop has version 2 and a keyboard, never decided by the GNOME version.
   A sixth state, `allowed_once`: the user unticked "Remember This Selection", `Start` gave no
   token, so the session stays open until the program ends or the desktop closes it; after a
   restart it is `not_asked` again. The state and the token are one file, `wayland-remote-desktop.json`
   in the data folder. A request is waited for without a limit on a thread of its own; a `Start`
   with a token that has not answered after 1.5 s counts as the dialog (`allowed` → `asking`), and
   a paste waits at most 3 s for a session. What has to hold for the key (no lock screen, no window of
   ours in front, our text still on the clipboard) is looked at after that wait, right before the key
   (#353). The mock is a fake in the tests
   (`tests/test_remote_keys.py`, `tests/test_portal.py`), not a service on a private bus. Not built:
   "failed twice in a row, fall through" (section 8), and the "Test" button.
7. **The settings block** with the paste permission. Built: `ui/wayland_block.py` at the top of
   *Recording options*, shown only once the desktop has answered that it offers the portal; the
   state, "Set up" / "Ask again", and GNOME's words before its dialog. GNOME and KDE paste without
   `xdotool` once it is set up. Not measured on a real desktop yet.
8. **The hotkey portal**, the `.desktop` file. Built: `wayland/shortcut.py`, `desktop_entry.py`, and the
   hotkey half of `ui/wayland_block.py`. Checked with the program on GNOME 51.2 (`tools/gnome-test`)
   and, `shortcut.py` alone, on KWin 6.8.4; Hyprland with this code is not. Different from the sections
   above:
   - No third backend in `key_listener.py` and no new value of `input_backend`: the settings window
     still records keys through the X11 listener, so both run, and `KeyListener.leave_to_desktop()` takes
     the chords the portal holds out of the listener. Pressing "Set up" is the choice. `auto` is
     unchanged, so X11 sessions and Windows are.
   - Each chord has an id of its own (Hyprland: one, `dictate`), because the desktops ignore a new
     `preferred_trigger` for an id they know. Another key in our settings therefore needs "Set up" again.
   - Two more states: `listener` (KDE with modifiers, evdev: nothing to set up) and `no_key` (the
     desktop has the shortcut and no key for it; always so on Hyprland until the first press).
   - A state `taken`: the desktop uses the key itself (F13 on GNOME and KDE) and accepts it all the same.
   - The repeat window is 0.7 s for a modifier alone and 2 s for a key that reports its release.
   - A paste permission given before the `.desktop` file existed is asked for again right after it was
     written: the desktop keeps permissions by name (`RemoteKeys.ask_by_name`).
   - In "hold", a press during a recording ends it. That is what makes the right Ctrl usable on GNOME.
9. **Texts**: the notice, README and `linux-appimage.md`. Built. `check.py` does not drive the program
   yet, and there is no "Test" button.

Steps 1 to 5 help without asking the user anything. If time runs out, 0.3.4 can stop after any of
them.

## 12. Defaults chosen (2026-12-16; the maintainer may still change them)

1. The program writes `io.github.iblislin.whispernib.desktop` only when the user presses "Set up" for the hotkey, with a
   sentence that says so (the button's tooltip, by the rule of #237).
2. GNOME: the session, and so the indicator, is open only during a dictation.
3. KDE: nobody is moved by the program. Who already allowed `xdotool` keeps it until they press "Set
   up"; new users are led to the portal.
4. GNOME has no hold-to-record on the right Ctrl alone; the settings page says so (section 7).
