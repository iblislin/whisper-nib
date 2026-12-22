# Native Wayland windows, and the status label on XWayland (#236, #49)

Measured 2026-12-22 in containers: sway 1.12, KWin 6.8.4, gnome-shell 51.2 and weston 15.0.2, each
headless with Xwayland 24.1.15 on one 1280x800 screen at scale 1; PySide6 6.12.1. Keys and clicks came
from the compositor's own virtual devices. The windows are stand-ins with our window flags
([`windows.py`](../../tools/wayland-probe/windows.py)), not the program. To do it again:
[`nested/session.sh`](../../tools/wayland-probe/nested/session.sh). What was not measured is listed at
the end.

## Short answer

- **The trade-off is real on all three desktops.** An X11 client of the session saw the key typed
  into our window while it ran on XWayland, and saw nothing while it was a native window.
- **One Qt process cannot use two platform plugins, but it does not need to.** Qt can run natively
  and paint the label into an image, and the same process can show that image in an X11 window of its
  own through python-xlib, which the program already ships. That worked on sway, KWin and GNOME: in
  place, over a full-screen window, clicks and focus left alone. No second process is needed.
- **The label is not the only thing in the way.** Native windows cannot be placed, cannot stay on
  top, and the correction window cannot take the focus back on a second press of its hotkey.
- So nothing is switched now. XWayland stays the default; the tasks and questions are below.

## Who can read a typed key

`xinput test-xi2 --root` in the same session, one K typed into our edit box (which did receive it in
all six runs). The number of K presses the X11 client saw:

| Our window on | sway | KWin | GNOME |
|---|---|---|---|
| XWayland (today) | 1 | 1 | 1 |
| native Wayland | 0 | 0 | 0 |

An X11 session has never had this isolation. What is typed into other native Wayland programs is not
affected by our choice.

## What our windows need

| Window | Always on top | Placed by the program | Never focused | Click-through | Over full-screen | Takes the keyboard |
|---|---|---|---|---|---|---|
| Status label (`RecIndicator`) | yes | yes, a chosen edge | yes | yes | yes | no |
| Transcript box (`TranscriptBox`) | yes | yes, joined to the label | yes | yes | yes | no |
| Error toast (`ErrorToaster`) | yes | yes, top right | yes | **no**, it has a link | yes | no |
| Correction window (`CorrectionPopup`) | no | at the pointer, or where it was | no | no | no | **yes, at once** |
| A modal without a window (`StandaloneHost`) | yes | centred | no | no | no | yes |
| Main window | no | centred the first time | no | no | no | yes (API key) |

## What a native window gets

| | sway | KWin | GNOME |
|---|---|---|---|
| A place asked for by the program | ignored: centred | ignored: KWin chose one | ignored: centred |
| Label takes the focus | yes; no over a full-screen window | yes | yes |
| Label over a full-screen window | **hidden** | not seen (no screenshot) | **hidden** |
| A new window opened over another program gets the keyboard | yes | yes | yes |
| `activateWindow()` on an open window behind another program | **refused** | **refused** | **refused** |
| The same on XWayland | works | works | works |
| layer-shell offered | yes | yes | **no** (nor on weston) |

Qt itself always believes it is at 0,0, so it cannot remember a window's position either. sway tiles or
centres windows on both platforms (its own choice), so the position is no loss there.

## Ways to show the label beside native windows

All with Qt's other windows native. "Works" is: at the top centre, over a full-screen window (seen
in screenshots on sway and GNOME; on KWin from its window list only), a click on it reaches the window
below, and a key typed afterwards still arrives there.

| | sway | KWin | GNOME | GUI thread for each frame | Extra memory (PSS) |
|---|---|---|---|---|---|
| X11 window of the same process (python-xlib) | works | works | works | 0.4–0.7 ms | 2–8 MB |
| layer-shell surface of the same process (`wayland/wire.py`) | works | works | not offered | 0.7–1.0 ms | 0–2 MB |
| a second process with Qt on XWayland | works | works | works | 0.1 ms | 33–42 MB |

- **Same process, X11.** An override-redirect ARGB window with an empty input shape. Two things to
  know: without `_NET_WM_WINDOW_TYPE` **sway gives it the keyboard** when it is mapped, and typed keys
  are lost (seen twice; gone with type UTILITY, which Qt sets too). And sending pixels costs time by
  area: 0.04 ms for 240x40, 0.09 ms for 480x80, 14 ms (worst 27 ms) for 1600x600, the transcript box
  at scale 2. A large box has to send only the rows that changed, or use shared memory.
- **layer-shell** needs no XWayland at all, but GNOME has none, so it could only be a second way, never
  the only one.
- **A second process.** The stand-in was ready 160–260 ms after the start. The real `RecIndicator` in a
  process of its own: 0.35–0.6 s until it is shown, 57 MB PSS (41 MB private), so it would have to be
  started with the program. A message there and back takes 0.3 ms (worst 0.8 ms). It would also have to
  carry status, levels at 30 a second, previews, settings and the toast's click, and be watched and
  ended with the program. It buys nothing the X11 window does not.

## Tasks, if native windows are wanted

Sizes: S up to a day, M two to three days, L a week.

1. **S — a surface class** `ui/x11_overlay.py`: position, size, show, hide, an image, input shape on or
   off; reconnects when XWayland restarts. Tests on Xvfb.
2. **M — label and transcript box on it.** Both stay QWidgets that are never shown by Qt and are painted
   into an image; `show`, `hide`, `isVisible`, the timers and the pointer check go through one seam.
   Changed rows only for the box. The X11 and Windows path must not change.
3. **S — the error toast on it**, with its click.
4. **M — the correction window.** A second press of the hotkey has to hide and show it again (a new
   window does get the keyboard), or use an xdg-activation token, which the desktop
   gives for a key press or click it delivered to us (from the protocol, not tried). Placing it at the pointer and remembering its place are lost.
5. **S — modals without a window**: open the main window first, or accept that they can be covered.
6. **S — the rule "no paste into our own window"**, which also asks the X server for the focus, and the
   other uses of X11 window ids, checked for native windows.
7. **M — scale**: fractional scales and two screens of different scale. The label's X11 coordinates are
   not Qt's then.
8. **S — a setting, off by default**, "Native Wayland windows", restart needed; then the real desktops
   in the virtual machines, and only then a discussion of the default.

About two to three weeks. Until 1 to 3 exist, `QT_QPA_PLATFORM=wayland` is an escape for one session,
not a setting to offer: with it the label takes the focus and a dictation may not be pasted.

## Questions for the maintainer

1. Is the isolation worth tasks 1 to 8? It protects what is typed into *our* windows (API key,
   corrections) from another X11 program the user already runs. **Recommendation: not before the hotkey
   portal (step 8 of [`wayland-design.md`](../wayland-design.md)), which helps every GNOME user.**
2. A cheaper step for the API key alone: a small native window in a helper process for that one field.
   Not tried. **Recommendation: no; pasting the key avoids typing it, but an X11 program may be able to
   read the clipboard too, so it is no real protection.**
3. If it is built: may the correction window open wherever the desktop puts it?

## Not measured

- The program itself with native windows, and any real desktop, GPU, scale other than 1, or second
  screen. Hyprland and COSMIC.
- A click on an XWayland window on KWin: the injected click did not arrive even without a label, so
  click-through there is known only for the native main window.
- KWin's drawing: no screenshot was taken, only its list of windows and the focus.
- Hiding and showing the correction window again (task 4), and whether X11 programs can read the
  *picture* of our windows on XWayland.
