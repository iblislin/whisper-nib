# Dictation on Wayland desktops: what really works (#49)

Measured 2026-12-16 on installed desktops in virtual machines (QEMU/KVM). Every key press came from
QEMU's virtual USB keyboard (QMP `input-send-event`), so to the guest it was a person's key. A
paste counts only when the text was read back from the target window; before each one a typed key
proved that the window had the focus and that nothing else was in it. The probes are in
[`tools/wayland-probe/`](../../tools/wayland-probe/); nothing here is wired into the program.

The earlier measurements in containers are in [`linux-appimage.md`](../linux-appimage.md#wayland-什麼能用什麼不能用).
One of their answers changes below: a paste into a native Wayland window **does** work on GNOME and
on KDE once the user has allowed it. The containers had nobody who could answer the question.

## Short answer

- **Every desktop tried can dictate into every window.** What it takes differs:

  | | Paste | Hotkey | What the user does once |
  |---|---|---|---|
  | GNOME 51.2, 50.1 (Ubuntu 26.04) | RemoteDesktop portal | GlobalShortcuts portal, right Ctrl alone | answers two dialogs |
  | KDE Plasma 6.8.4 | RemoteDesktop portal | the X11 listener of today (modifier keys), the portal for other keys | answers one dialog |
  | Hyprland 0.57.2 | data-control + virtual keyboard | GlobalShortcuts portal, right Ctrl alone, hold to talk works | writes one line into its configuration |
  | sway 1.12 | data-control + virtual keyboard | a command bound in its configuration | writes one line into its configuration |

  No group, no udev rule, no daemon, no root. No portal asked a second time after a restart of the
  program, nor after a reboot and a login.
- **Today's AppImage** (`xdotool`, X11 listener) does this: KDE works everywhere after one 「Allow」,
  but loses the clipboard the user had; GNOME and the others only with X11 programs, and GNOME asks
  again after ten minutes without a paste, after a login **and after the screen was locked**.
- **Text must go through the clipboard.** Typing key symbols through the portal silently loses every
  Chinese character on GNOME and garbles the rest on KDE; `ydotool type` loses Chinese; `wtype` types
  it right into Wayland windows and wrong into X11 ones.
- **Paste with Shift+Insert, the text on both selections (clipboard and primary).** On Wayland we
  cannot know which program is in front, and Ctrl+V does nothing useful in a terminal. Shift+Insert
  worked in all 13 programs tried.
- **Text on its way out must never meet a lock screen.** On KDE the keys reach the password field.
- **ibus can put text in with no permission at all**, intact and in about 10 ms, but with two faults
  that rule it out as the default (below).
- The portals refuse a hotkey to a program without an application id, so **the AppImage needs a
  `.desktop` file installed**. Today it deliberately writes none.

## GNOME 51.2 (Fedora 45 Workstation)

gnome-shell 51.2, mutter 51.2, xdg-desktop-portal 1.22.1, xdg-desktop-portal-gnome 51.0, Xwayland
24.1.15, ibus 1.5.35. Portal versions: RemoteDesktop 2, GlobalShortcuts 2, Clipboard 1.

### The AppImage as it is (0.3.3-rc.0)

Started from the overview like a user would; the recording was played by ALSA's file plugin.

| Step | What happened |
|---|---|
| Right Ctrl in front of an X11 window, 11 s of speech, right Ctrl | recorded and recognised; status label in place, focus kept |
| First paste | the desktop opened a dialog **"Remote Desktop — Allow Remote Interaction"**, with the switch off and 「Share」 greyed out. It names no program and has no "remember" box. Nothing was pasted while it was open |
| Switch on, 「Share」 | the window got the focus back and the waiting Ctrl+V arrived: the whole text was in the window |
| Second dictation | pasted at once, no question. An orange "screen is shared" indicator stays in the top bar |
| `xdotool key ctrl+v` in front of a **Wayland** window, after that permission | pasted: two lines of Chinese, intact, 24 ms after the call |
| Right Ctrl in front of a Wayland window | not seen by the program |
| 11 minutes after the last paste | the indicator was gone and the next paste **asked again** |
| After a login | asked again |
| After the screen was locked and unlocked (Ubuntu) | asked again, less than a minute after the last key; without the lock it did not |

Why it asks again: Xwayland holds one permission per client command line and drops it ten minutes
after that client last disconnected (`hw/xwayland/xwayland-xtest.c`, `disconnect_timer`,
`10 * 60 * 1000`), and it never asks the portal for a permission that persists. We cannot change
that from outside; the portal has to be used directly.

### Candidates for the text

Targets: a GTK 4 text view on Wayland and the same on XWayland (text read back from the program's
buffer), Ptyxis (text read back from a `cat >` in it), xterm (same), Firefox and GNOME Text Editor
(screenshots). "Intact" means two lines with Chinese, compared character by character.

| Candidate | Works | What the user does once | Asks again | Clipboard | Delay | Notes |
|---|---|---|---|---|---|---|
| **RemoteDesktop portal keys + X11 clipboard** (`xpaste`) | **yes**, all six targets, intact | switch on, 「Share」; 「Remember This Selection」 is already ticked | **no**: not for a new process, not after a reboot and a password login (restore token) | read and put back through the X11 tools the program has today, also when a Wayland program owned it | session ready in 35–125 ms, then 2–20 ms from key to text; our own 150 ms settle pause is the largest part | `NotifyKeyboardKeycode` is enough, no libei needed |
| RemoteDesktop portal keys + portal clipboard (`paste`) | yes, intact | the same dialog with a second switch, 「Allow Clipboard Access」, already on | no | **lost**: the offer ends with the session, and the portal did not tell us what was there before (no `SelectionOwnerChanged` after `Start`) | 13 ms | no advantage over the row above while XWayland is there |
| RemoteDesktop portal, typed key symbols (`keys`) | **no**: ASCII arrives, every Chinese character is dropped without an error | same | no | untouched | 66 ms for 23 characters | mutter looks the symbol up in the current layout only |
| `xdotool` through Xwayland (today) | yes, also into Wayland windows | switch on, 「Share」 | **after 10 idle minutes and after each login** | as today | 24 ms | no "remember" box exists for it |
| **ibus engine** (`ibus_commit.py`) | yes in five targets, intact, also characters outside the BMP; **nothing arrived in xterm**, and the probe could not tell | **nothing** | never asks | **untouched** | 5–10 ms | see the two faults below |
| `wl-copy` for the clipboard | yes, but the target loses the focus for a moment (mutter has no data-control protocol, so it opens a window) | nothing | | | | not needed: `xsel` through XWayland sets it without that |
| `ydotool` | keys yes; **`type` drops Chinese** | root: `/dev/uinput` is `crw------- root` and the daemon is off | | as with any paste | | AGPL-3.0; a daemon that lets every program of the user press keys. Not a default |
| virtual-keyboard, layer-shell, data-control protocols | not offered: none of them is in `wayland-info` here | | | | | |
| fcitx5 | not possible from outside: its D-Bus interfaces have a `CommitString` signal *to* programs and no method that takes text | | | | | source of 2026-12; would need an add-on installed into fcitx5 |

The two faults of **ibus**, both measured:

1. **When our process ends, ibus is left without an engine** ("No engine is set"), also after a clean
   exit that had put the old engine back. The user's Chewing then typed Latin letters until they
   switched the input source, or until another process ran `ibus engine chewing`. While the process
   lives there is no problem: an open Chewing pre-edit was committed first, our text came after it,
   and Chewing went on working.
2. **In a terminal a line break is Enter.** Text committed by an input method is not a bracketed
   paste: of two dictated lines in a shell the first one was *executed*. Shift+Insert left both on
   the prompt.

It also stands or falls with ibus: somebody who replaced it with fcitx5 gets nothing.

### Which paste key

Through XWayland the program asks for the window class and picks the key. On Wayland there is no such
question, so one key has to fit everything.

| | Ctrl+V | Shift+Insert, text on clipboard **and** primary |
|---|---|---|
| GTK 4 (Wayland, X11), GNOME Text Editor, Firefox | yes | **yes** |
| Ptyxis (GNOME's terminal) | **no** (the next key came out as `^M`) | **yes** |
| xterm, Konsole, foot, Alacritty, kitty | not tried | **yes** (kitty takes the primary) |
| Kate, Chromium, LibreOffice Writer, VS Code | not tried | **yes** |

Two lines of Chinese each time. Read back from the program except for Firefox, GNOME Text Editor,
Chromium and Writer (screenshots). VS Code was tried on Ubuntu, kitty at a shell prompt, the others
of the last two rows on sway or KDE.

The price: the primary selection (what was last marked with the mouse) is overwritten; it can be read
and put back like the clipboard. Programs that bind Shift+Insert to something else were not searched
for.

### Candidates for the hotkey (Wayland window in front)

| Candidate | Works | Right Ctrl alone | Hold to talk | What the user does once | Asks again |
|---|---|---|---|---|---|
| **GlobalShortcuts portal** | **yes** | **yes** (`preferred_trigger` `Control_R`) | not with the right Ctrl: only `Activated` arrives, never `Deactivated`. With F9 or Ctrl+Alt+D both arrive | a dialog 「Add Keyboard Shortcuts」 with our key filled in, 「Add」; the key can be changed there and later in Settings, on the program's page | no: not after a restart, not after a reboot and login |
| Command bound in the desktop's settings | yes, 150–230 ms from the key to the running program's socket | yes when set with `gsettings`; whether the Settings page accepts a modifier alone was not tried | no (no release) | types the command and the key into Settings | no |
| evdev (`input` group) | yes | yes | yes | joins the `input` group, logs in again | no |
| pynput / X11 (today) | **no** | | | | |

- **evdev means every program of the user can read every key, passwords included.** It cannot be a
  default. Without the group the program sees no device at all.
- The portal repeats `Activated` every 30 ms while the key is held (after 500 ms), and when Ctrl is
  let go before the letter, `Deactivated` never comes. So: ignore an `Activated` that follows another
  within about 700 ms, and treat `Deactivated` as welcome but never as certain.
- The right Ctrl still works as a modifier (Ctrl+A arrived), but every use of it also starts a
  recording, as it does on X11 in toggle mode. The focused window sees the key's release without its
  press; nothing bad came of it.
- The portal needs an **application id**: started from the menu the desktop knows it, otherwise
  `org.freedesktop.host.portal.Registry.Register("whispernib")` sets it, and both need an installed
  `whispernib.desktop`. Without it: `NotAllowed: An app id is required`. After an installed file the
  id was known a second later, without a new login.
- A command needs something fast to run. Starting the frozen program a second time takes 0.6–1.0 s
  (measured with today's "bring the window to the front"); `AppRun --version`, which never starts
  Python, takes 0.01–0.03 s. So the command has to be a small program in `AppRun`'s reach that writes
  one word to the existing socket. `toggle` on that socket is already taken by the correction window.

### The status label

It stays on XWayland; nothing above needs that changed. It sat in the right place and took no focus.

## Ubuntu 26.04.1 LTS (GNOME 50.1)

gnome-shell 50.1, xdg-desktop-portal 1.21.1, xdg-desktop-portal-gnome 50.0, Xwayland 24.1.10, ibus
1.5.34. The same dialogs, the same results as on GNOME 51.2: the AppImage (0.3.3-rc.0 with the #140
fix) into an X11 window, its hotkey unseen in front of a Wayland one, asking again after ten minutes;
both portals asking once, the right Ctrl alone giving `Activated` and no `Deactivated`.
GlobalShortcuts is version 1 here, so the method that opens the desktop's own page for the key
(`ConfigureShortcuts`) is missing.

**An input method with unfinished text** (ibus and Chewing here, fcitx5 and Chewing on Hyprland): our
text goes in *before* the unfinished word, the word stays open, can be finished, and the input method
goes on working. Nothing is lost, with Shift+Insert (both) and Ctrl+V (ibus).

## KDE Plasma 6.8.4 (Fedora 45 KDE)

kwin 6.8.4, xdg-desktop-portal 1.22.1, xdg-desktop-portal-kde 6.8.4, Xwayland 24.1.15. Portal
versions as on GNOME. No input method was configured.

**The AppImage as it is already dictates into a Wayland window here.** Right Ctrl, 11 s of speech,
right Ctrl, with the Wayland window in front: the text was in it. The steps:

- The first paste opens **"xdotool is asking to control input devices"** with 「Always allow apps
  claiming to be xdotool」 (not ticked), 「Allow」, 「Deny」. After 「Allow」 the waiting paste arrives.
- Not ticked: it asks again after a login. Ticked: it did not ask after a reboot (`kwinrc`,
  `[Xwayland] XwaylandEisNoPromptApps=xdotool`). That lets **every** program that calls itself
  xdotool press keys; KDE's wording says so.
- **The bundled xdotool crashes** (SIGSEGV in `xdotool getwindowclassname`, twice for each
  dictation) because the X11 window that stands for "a Wayland window has the focus" has no class,
  and KDE shows an "Application Crash" notice each time. The paste still works. The same call would
  crash on any X11 window without a class. (Fixed in #140.)
- **The correction window pastes into itself.** The program remembers that stand-in window, cannot
  give the focus back to the Wayland window behind it, and sends the paste while its own correction
  window has the focus. (Fixed in #141.)

| Candidate | Works | What the user does once | Asks again | Notes |
|---|---|---|---|---|
| **RemoteDesktop portal keys + X11 clipboard** | **yes**: GTK 4 on Wayland and X11, Konsole, Kate; two lines of Chinese intact, read back | 「Allow WhisperNib to gain remote control privileges?」, "without asking next time" is already ticked | no: not for a new process, not after a reboot | ready in 80–210 ms. Each session start shows a notice "Remote Control Started" for some seconds: keep one session open, not one per paste |
| `xdotool` through Xwayland (today) | yes, also into Wayland windows | 「Allow」, better with the box ticked | after a login, unless ticked | |
| portal, typed key symbols | **no**: "Hi" came out as "hI", "l2" as "L@", Chinese dropped | | | |
| **Old clipboard read through XWayland** | **no**: empty while a Wayland program owns the clipboard and no X11 window has the focus, so today's program cannot put it back | | | |
| Clipboard read and set through data-control (`wayland_client.py`, also `wl-paste` / `wl-copy`) | **yes**, without the focus (KWin offers `ext_data_control_manager_v1`) | nothing | never | about 250 lines of standard-library Python; wl-clipboard is GPL-3.0 |
| GlobalShortcuts portal, `Control_R` | partly: KDE shows and binds it as **"Control"**, so the **left** Ctrl triggers it too, and both signals come only when the key is let go; Ctrl+A does not trigger it | 「OK」 | no | no hold to talk |
| GlobalShortcuts portal, F9 | yes, press and release (1.6 s for a 1.5 s hold), no repeats | 「OK」 | no | |
| **X11 listener (today)**, right Ctrl | **yes**, with a Wayland window in front, the right one only | nothing | never | KWin hands modifier keys to XWayland by default |
| uinput | not tried here | | | `/dev/uinput` is open to the logged-in user on this system through a rule of KDE Connect; that is Fedora's default install, not something to rely on |

KWin offers layer-shell, data-control and `org_kde_kwin_fake_input` to an ordinary client and no
virtual-keyboard protocol (`wayland-info`).

## sway 1.12 and Hyprland 0.57.2 (Arch Linux)

Packages of 2026-12-16: Xwayland 24.1.15, xdg-desktop-portal-hyprland 1.5.0. Neither has a RemoteDesktop portal. Neither asks the user
for anything.

| Candidate | sway | Hyprland |
|---|---|---|
| **Paste: data-control for the clipboard, virtual keyboard for Shift+Insert** (`wayland_client.py`) | **yes**, Wayland and X11 windows, intact, 35–60 ms from the start of the process | **yes**, the same |
| The user's clipboard afterwards | put back | put back |
| The clipboard set through XWayland (`xsel`) | **no**: Wayland programs see nothing while no X11 window has the focus | not tried |
| `wtype` (MIT), typed text | right in Wayland windows, **wrong in X11 ones** ("戊 Hi" came out as "123"), and its Shift+Insert did nothing there: it installs a keymap of its own, which X11 programs miss | not tried |
| Hotkey: GlobalShortcuts portal | **no**, and a trap: with Hyprland's portal installed the interface is announced and `CreateSession` answers 2 | **yes**: `Activated` and `Deactivated`, also for the right Ctrl alone, so hold to talk works. No dialog; the key comes from the user's configuration: `hl.bind("Control_R", hl.dsp.global("whispernib:dictate"))` |
| Hotkey: a bound command | **yes**, also `bindsym Control_R` | yes |
| Today's AppImage, X11 windows | yes, clipboard put back | yes |
| Today's AppImage, Wayland window in front | hotkey not seen | hotkey not seen |

Two lessons for a client of the virtual-keyboard protocol:

- **Send the seat's own keymap**, then a key code means the same in X11 and Wayland windows.
- **Keep the connection open.** On sway, after a virtual keyboard went away, the seat has no keyboard
  and gives out no keymap until somebody presses a real key: a second short-lived process then had
  nothing to send. Over one open connection six pastes five seconds apart all went out (two of them
  while the screen was locked; the other four were in the window).

## A locked screen

| | Keys sent while locked | The session or connection afterwards | Hotkey while locked |
|---|---|---|---|
| GNOME (Ubuntu) | refused: the lock **ends** the RemoteDesktop session (`Invalid session`) | a new session with the kept token works without a question; `xdotool` is asked again | not delivered |
| **KDE** | **arrive in the password field**: one pasted character from the portal, plain letters from `xdotool`. Not submitted, but the user's password is then wrong | goes on working | not delivered |
| Hyprland, sway | nothing arrived in the window behind; the lock screen's field was not looked at | goes on working | Hyprland: not delivered |

Who knows that the screen is locked:

| | GNOME | KDE | sway and Hyprland (swaylock) |
|---|---|---|---|
| logind `LockedHint` of the user's display session | **right** | **right** | stays `no` |
| `org.freedesktop.ScreenSaver.GetActive` | an error | right | no such service |
| `org.gnome.ScreenSaver.GetActive` | right | not tried | no such service |

So `LockedHint` is the one question to ask, and it has no answer on the last two. On KDE it was set
within 60 ms of the request to lock (three times).

A dictation that ended after the lock, with the program itself: 0.3.3-rc.0 filled KDE's password field
with the text, and the password typed after it did not unlock. With the check (#142) the field stayed
empty on KDE and GNOME, the password alone unlocked, and the text was on the clipboard
(`safe_paste.py kde|gnome APPIMAGE SHOTS`). On GNOME with wl-clipboard installed the copy waits for the
unlock: pyperclip then prefers `wl-copy`, which needs a window with the focus there, so the text is on
the clipboard and the failure is reported only after the unlock.

## Recommendation

The design that follows from this is [`docs/wayland-design.md`](../wayland-design.md). In short, for
Wayland sessions only:

1. **Paste**: RemoteDesktop portal (`NotifyKeyboardKeycode`, `persist_mode` 2, restore token kept in
   the program's own folder); where that is missing, the virtual keyboard; where that is missing too,
   `xdotool` as today. Always Shift+Insert with the text on clipboard and primary. If no key can be
   sent: leave the text on the clipboard and say so.
2. **Clipboard**: data-control where the compositor has it (KDE, sway, Hyprland), because the XWayland
   way loses what the user had there; through XWayland as today on GNOME, where it works.
3. **Hotkey**: the GlobalShortcuts portal on GNOME and Hyprland. On KDE the X11 listener for a modifier
   key, the portal for every other key. Hold-to-talk on GNOME needs a key that is not a bare modifier;
   say that beside the setting.
4. **Everywhere else** (sway): a fast command that starts and stops the dictation, to bind in the
   desktop's own settings. It is also the fallback when a portal is missing.
5. **The AppImage writes its `.desktop` file** (after asking), because without it GNOME and KDE know
   no application id. This reverses a decision in `linux-appimage.md`.
6. **Never by default**: the `input` group, ydotool, ibus.

What the user sees the first time: on GNOME two dialogs (add the shortcut; allow remote
interaction), on KDE one. They should come from a button on a page that explains them, not in the
middle of the first dictation: while the dialog is open the target window has lost the focus, and
GNOME's dialog names no program.

Session length is a choice: on GNOME an open session shows an orange indicator in the top bar, so
open it when the recording starts and close it after the paste (35–125 ms, hidden by the speech); on
KDE each start shows a notice, so keep one open.

No new dependency: jeepney 0.9.0 (MIT) is in the AppImage already, through keyring. libei is not
needed.

**What stays impossible**: hold-to-talk with the right Ctrl alone on GNOME; knowing which program is
in front when it is a Wayland one, so no choice of paste key per program and no check that the focus
is still where the recording began; replacing the last paste safely for the same reason.

## Not proved

- Older GNOME: Ubuntu 24.04 (46) and Debian 12 (43) have no hotkey portal (xdg-desktop-portal-gnome
  has it since 48). Their RemoteDesktop portal was not tried. Nor were COSMIC, Xfce, Budgie.
- fcitx5 in use on GNOME or KDE while we paste; it was tried on Hyprland.
- Whether the Settings pages accept the right Ctrl alone for a command.
- Keyboard layouts other than US. The keys are sent by position and Shift and Insert are in the same
  place on every layout, but no second layout was tried.
- What the portals do after a suspend or an update of the desktop; more than one seat or monitor.
- The correction window's "replace the last paste" on KDE: in every run another rule refused the
  BackSpaces first, so whether they would have been sent is open.
- A headless CI test. Not tried. The design says what could be pinned without a desktop.
- Real hardware: the machines had no GPU and one virtual keyboard.

## Do it again

```bash
export WN49_DIR=/path/with/40GB              # disks, images, ssh key; nothing goes elsewhere
tools/wayland-probe/vm.py create gnome       # or kde, ubuntu, wlr; needs the cloud image in $WN49_DIR/dl
tools/wayland-probe/check.py gnome           # starts it, checks, stops it; exit status 1 on a FAIL
```

`wlr` is one machine with sway and Hyprland; its check runs both.

A new machine has no permissions yet: copy the probes, run `remote_desktop.py xpaste x` and
`global_shortcut.py --trigger Control_R` once in the guest (`vm.py session gnome …`), and answer the
dialogs with `vm.py click`. On GNOME the program's hotkey also needs a
`io.github.iblislin.whispernib.desktop`, which
`guest/setup-app.sh` writes. With the restore token taken away `check.py` fails on the portal paste,
as it should.
