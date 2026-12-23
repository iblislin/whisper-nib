<!-- Copyright 2026 Iblis Lin <iblis@apache.org> -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# windows_owner.py: who owns the clipboard after a dictation (#278)

**Not run yet.** It was written on Linux on 2026-12-23. The expected results below were written before any
run, so that a run can prove them wrong.

Under Wine the deadlock and its end were seen, without Qt and without a hook: `wine_owner.py` has the numbers.

## What it needs

- Windows 10 or 11, started INSIDE a logged-on session whose state is Active and not locked (`query session`).
  The key presses, the hook and the target window in front need the input desktop. Started over plain ssh it
  has none; in a disconnected session we expect the same, and that is not tried. The row "the GIL is kept"
  tells: if no key waited and "hook calls" is 0, only the column "it stands" counts, which needs no key.
  With "not tried" pastes the paste test says nothing.
- The Python and PySide of the program: Python 3.14, PySide6 6.12.1. Another PySide may treat the GIL
  differently, so the first line of the output says which it was.
- The Python packages the program's source imports for the clipboard and the widgets: `PySide6`, `fomantic-qt`.
- Two source trees: tag `v0.4.0-rc.1` (before the repair) and the branch with it.
- No WhisperNib running, and no other program with a keyboard hook: they would be measured too.

```
python windows_owner.py --src before\src --the-clipboard-will-be-lost --rounds 2 > before.txt 2>&1
python windows_owner.py --src after\src  --the-clipboard-will-be-lost            > after.txt  2>&1
```

Do not touch the keyboard and the mouse while it runs. After the repair it takes about 3 minutes. Before the
repair each bad row may stand for 5 s or more in each round, hence `--rounds 2`; the keyboard and the mouse
are slow in that time. A row that stands for 90 s ends the probe and prints the stack of every thread.

## What it touches, and how it cleans up

- **The clipboard.** What is there is lost, and it is empty afterwards. All texts are the probe's own. If the
  clipboard history of Windows is on, they stay in it ("probe: ..."): use a test account, or turn it off.
- **The keyboard.** A second process presses key 0xE8, which has no meaning in Windows, 50 times a second.
  The paste test presses Ctrl+V, and only while the probe's own target window is in front; otherwise the
  paste counts as "not tried".
- Two or three small windows, and a low-level keyboard hook that only counts. All end with the probe. It writes
  no file, no registry key and nothing to the network. After a crash, end the remaining `python.exe`.

## What it measures

- **it stands**: from the key event to the end of Qt's call, in our GUI thread.
- **a key waits**: the longest time that Windows took for one key press of the OTHER process meanwhile. It is
  what every program's input feels, because Windows asks our hook first. Windows gives up on a hook after a
  time of its own (`LowLevelHooksTimeout`), so this column can be shorter than the first.
- **hook calls**: how often the hook ran, the least of all rounds. 0 means that Windows has removed the hook,
  and then "a key waits" proves nothing from that row on.

## Expected

"short" is under 50 ms. "long" is over 1000 ms for "it stands" and over 150 ms for "a key waits".

| Row | Before | After | If not |
|---|---|---|---|
| the GIL is kept for 200 ms (positive control) | 200 ms; a key waits about 200 ms | the same | the instrument does not see a GIL that is kept: the second column proves nothing |
| nobody (control), every action | short | short | something else than our window is slow |
| after a paste: Ctrl+C / Ctrl+X raw, `setText` | **long** | short | before: our explanation (steps 3 and 4 of #278) is wrong |
| after a paste: Ctrl+V raw, `text`, right click raw | short: the data are there, nobody is asked | short | |
| after a paste, no override | short | short | |
| our offer: every raw row, `setText`, `text` | **long** | **long**: these calls are not repaired, they are forbidden in the program (`tests/test_clipboard_calls.py`) | the danger during a paste is smaller than we think |
| our offer: every row "no override" | short | short | the GIL is not all there is to it: tell us |
| our offer: `clipboard_key`, `copy_text` | (not there) | short | **the repair does not work** |

The lines before the table, after the repair:

- `after put()`: no owner; the text is there: True; ANSI text too: True. Before the repair: an owner.
- `the sequence number changed by reading: 0`, `within 1 s: 0`. The reading includes the ANSI text that Windows
  makes itself. Microsoft says that the number changes when an OFFERED format is rendered (an offer is therefore
  known by its owner), and nothing about formats that Windows makes. Another number than 0 is no failure: the
  module then compares the text itself. But we want to know it.
- `the module still knows it as its own: True`, if the two numbers are 0.

The paste test (#256), before and after alike: `new 20` and `old content back 20` for both targets, `OLD 0`,
`NOTHING 0`. One OLD is a failure. With pastes "not tried", bring the target window to the front and run again.

## What it does not show

The program itself with its real hooks, a real microphone and other programs' clipboards; the clipboard
history's list; a remote desktop or a remote viewer. After this probe the maintainer's own way is the test:
one dictation, then select and copy a word in the correction window.
