# The GlobalShortcuts portal: what the desktops do (#49 step 8)

Read on 2026-12-23 in the sources named below, and measured the same day in containers: GNOME 51.2
(`tools/gnome-test`, the program itself) and KWin 6.8.4 with xdg-desktop-portal-kde 6.8.4
(`whisperwriter/wayland/shortcut.py` alone, without the rest of the program). The older measurements on
installed desktops are in [`wayland-input.md`](wayland-input.md).

## The interface

[`org.freedesktop.portal.GlobalShortcuts`](https://github.com/flatpak/xdg-desktop-portal/blob/main/data/org.freedesktop.portal.GlobalShortcuts.xml),
version 2 (file last changed 2026-11-17; newest release 1.22.2 of 2026-12-16).

- `BindShortcuts` can be tried once in a session. Another set of keys needs another session.
- `ConfigureShortcuts`, new in version 2 (1.21.0, 2026-01-21), opens the desktop's own page for the keys.
- **A valid application id is required** ([release notes](https://github.com/flatpak/xdg-desktop-portal/blob/main/NEWS.md),
  the same release): without one `CreateSession` answers `NotAllowed`. A program outside a sandbox gets
  one through [`Registry.Register`](https://github.com/flatpak/xdg-desktop-portal/blob/main/data/org.freedesktop.host.portal.Registry.xml),
  which needs an installed `.desktop` file of that name, can be called once in a connection and must be
  its first portal call. When the portal's service is started anew, the program has to register again.

## What each desktop does with it

| | GNOME 51.2 | KDE Plasma 6.8 | Hyprland |
|---|---|---|---|
| Asks | once for an id it has not seen: 「Add Keyboard Shortcuts」 with our key filled in | the same: 「Global Shortcuts Requested」 | never |
| Our key (`preferred_trigger`) | used for a new id only; later the stored one counts | the same | ignored: the user writes the key into the configuration |
| The user cancels | response 2, and the id stays unknown, so it can ask again | response 1, and the id is stored **without a key**: the next bind succeeds, asks nothing and has no key | |
| `trigger_description` | `Press Control_R` | `F9` | always empty |
| Release of an ordinary key | reported | reported | reported |
| Release of a modifier alone | **never reported** | not used there (see below) | reported |
| A held key | `Activated` again after 0.5 s and then every 30 ms | one press reached the program; the raw signals were not looked at | not measured |
| Ctrl let go before the letter | no `Deactivated` | not measured | not measured |

Sources: GNOME [`globalshortcuts.c`](https://gitlab.gnome.org/GNOME/xdg-desktop-portal-gnome/-/blob/main/src/globalshortcuts.c)
(2026-08-05) and [`cc-global-shortcut-dialog.c`](https://gitlab.gnome.org/GNOME/gnome-control-center/-/blob/main/global-shortcuts-provider/cc-global-shortcut-dialog.c)
of the Settings program, which holds the dialog (folder last changed 2026-10-31); KDE
[`globalshortcuts.cpp`](https://invent.kde.org/plasma/xdg-desktop-portal-kde/-/blob/master/src/globalshortcuts.cpp)
(2026-12-19); Hyprland [`GlobalShortcuts.cpp`](https://github.com/hyprwm/xdg-desktop-portal-hyprland/blob/master/src/portals/GlobalShortcuts.cpp)
(2025-01-09, release 1.5.0 of 2026-10-28) and its
[page on global binds](https://github.com/hyprwm/hyprland-wiki/blob/main/content/configuring/core/binds/globals.md)
(2026-11-15). Everything in the GNOME column was measured, and in the KDE column all but the rows
that say otherwise. The Hyprland column was read; its two releases were measured on 2026-12-16.

## What follows for the program

1. **Each chord has a shortcut id of its own.** With one fixed id a new key in our settings would
   change nothing on GNOME and KDE, silently. Hyprland is the exception: its id is written into the
   user's configuration, so it is always `whispernib:dictate`.
2. **The dialog opens only from "Set up"**; a bind at start-up is done only for ids the desktop is known
   to have, and asks nothing.
3. **An empty key is not a hotkey.** The listener keeps the chord until the desktop names a key, or, on
   Hyprland, until the first press arrives.
4. **"Hold" with a modifier alone cannot work on GNOME.** The first press starts and the next one ends,
   and the settings page says so.
5. **A permission belongs to the name.** The RemoteDesktop token a program got before it had a
   `.desktop` file no longer restores once there is one (measured on GNOME: the dialog opened again).
   So when "Set up" writes the file, the paste is asked for again at once and not in the middle of the
   next dictation.
6. **KDE keeps the X11 listener for modifiers.** The portal turns the right Ctrl into any Ctrl there
   (measured on 2026-12-16), while KWin hands modifiers to XWayland anyway.

## Measured with the program on GNOME 51.2

"Set up" for the paste, then for the hotkey: the dialog, 「Add」, the paste asked for again by name;
right Ctrl in front of a Wayland window recorded and pasted. After a restart: no question, the same.
In front of an X11 window: one recording, not two. The left Ctrl: nothing. The portal's service killed:
the hotkey was back within 5 s. Another key in the settings: said on the page, 「Cancel」 kept as a no,
"Ask again" opened the dialog again. F9 held for 1.8 s: one recording.

## Not proved

- An installed desktop, a login, a real keyboard: only containers this time. Hyprland and sway with
  this code; COSMIC and others.
- "Hold" while a recording runs: the container's microphone plays a file faster than real time, so a
  recording there is over at once. The rule is pinned by unit tests.
- F13 to F18 are sent as the key symbols of `xkeyboard-config` (`XF86Tools`, `XF86Launch5` …). Whether
  each desktop takes those names was not tried.
- A keyboard delay longer than 2 s before a key repeats would count as a second press.
