# app-audio-helper (#213, #376)

A small Windows program that gives the sound of **one program** as PCM on stdout. WhisperNib starts
it for 「錄製視窗的聲音」. It uses the Application Loopback API of Windows
(`AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK`, include mode). Nothing is put into the other program.

```
app-audio-helper --pid N [--started T] [--seconds N] [--out FILE]
app-audio-helper --list [--watch] [--without PID]...
app-audio-helper --probe
```

## `--pid N`: the sound of process N and all that it started

- **48 kHz, stereo, 16 bit little-endian.** The `started` event says it: `"rate":48000,"channels":2,"bits":16`.
- **stdout holds only PCM.** Events and errors go to **stderr, one JSON object per line**: `started`,
  `warn`, `error`, `target_exited`, `stopped`. The `code` of an error is a fixed word; its `message` is
  for people and may be in the language of Windows.
- **It stops** when stdin closes, when nobody reads stdout, after `--seconds`, or when the process ends.
  It also stops when Windows asks it to (`asked_to_end` in `stopped`): an installer that replaces the exe,
  or the end of the session. A window that is never shown hears that; `--list --watch` has one too.
  The CI shows that the helper ends by this window when the Restart Manager asks. It does **not** show that
  Windows Installer can close it: on a CI machine a program without a window is closed too, by Ctrl+C. That
  has to be tried with a real MSI, started by hand while the helper runs.
  So the caller keeps stdin open. A stdin of `NUL` stops it at once.
- **`--started T`** refuses the process when it did not begin at T, the number that `--list` gave.
  Windows gives the number of a process that has ended to another one. While the helper runs it holds
  the process open, so the number stays its own.
- **Silence is written while nothing plays**, so the bytes keep up with the clock. At most half a
  second at once: after a sleep of the computer the rest is skipped (`skipped_ms` in `stopped`).
- **There is no "only this process".** Windows knows "this process and what it started" and "all
  others". The crate's flag `include_tree = false` means the second one. An option of the first
  version used it by mistake, and is gone.

## `--list`: the programs that play, or did a moment ago

```
{"programs":[{"pid":4711,"started":134112345678901234,"name":"Finch Browser","exe":"finch.exe","active":true}]}
```

- One line. With `--watch` a line every second until stdin closes.
- One entry for each program, not for each process. A browser's sound comes from a child process;
  `pid` is its main process.
- A web view (`msedgewebview2.exe`) belongs to the program that shows it. From documentation, **not tried**.
- `name`: the product name from the file's version resource. A part of Windows has "Windows" there, so
  its description is taken. Without both: the name of the file. **Names of programs never go into a log.**
- `exe`: the name of the main process's file. WhisperNib knows a browser by it, whose tabs come in together.
- `started` can be `null` when Windows does not say it. Then leave `--started` out.
- Left out: the system sounds, and the program of `--without PID` (WhisperNib gives its own). A browser
  that it opened stays in the list.
- When the sessions cannot be read there is no line, but an error on stderr. An empty list means that
  no program plays. The same error is said once, not every second.

## `--probe`

Whether this Windows can do it, as one JSON line. `"hint":"audio_service_not_running"` when only the
Windows Audio service is missing.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | stopped as asked |
| 1 | error while running |
| 2 | wrong arguments |
| 3 | process loopback is not supported |
| 4 | no such process, or another one than `--started` says |
| 5 | Windows did not answer within 8 s |
| 10 | the process has ended |

## Build

```sh
APP_VERSION=0.5.0 tools/app-audio/build.sh [OUT_DIR]
tools/app-audio/build.sh --update-lock   # the only way the dependencies change; read the diff
```

It needs Docker. It runs the tests, builds for `x86_64-pc-windows-gnu` and puts this into OUT_DIR
(default `tools/app-audio/dist`, ignored by git):

- `app-audio-helper.exe`, the program;
- `app-audio-helper-tests.exe`, all tests, for Windows. It is not shipped;
- `licenses/`, the licence texts of all that is inside the exe (`licenses.sh`).

All inputs are pinned in `pins.env` and `Cargo.lock`. Two builds give the same bytes. The exe needs only
DLLs of Windows. `build.rs` gives it a manifest and a version resource with the names of WhisperNib.exe.

`.github/workflows/windows-msi.yml` builds the exe that ships, with the version of the program
([`docs/windows-msi.md`](../../docs/windows-msi.md)).
`.github/workflows/app-audio.yml` builds it twice, and runs the tests and `error-paths.ps1` on Windows.
Real sound is tried by hand: [`TESTING.md`](TESTING.md).

## Dependencies

23 crates, all from crates.io. Direct: `wasapi` 0.28.0 (MIT) and `windows` 0.62.2 (MIT OR Apache-2.0).
Through them: Microsoft's `windows-*` crates, `log`, `num-integer`, `num-traits`, `autocfg`, `thiserror`,
`thiserror-impl`, `proc-macro2`, `quote`, `syn` 2 and 3 (all MIT OR Apache-2.0), and `unicode-ident`
((MIT OR Apache-2.0) AND Unicode-3.0). The licences were read from crates.io for each version in
`Cargo.lock`.

**The exe holds more than these crates** (`pins.env` decides the versions):

| What | Version | Licence |
|---|---|---|
| The Rust standard library | 1.100.1 | MIT OR Apache-2.0 |
| The 13 crates inside it | `library-crates.txt` | MIT for all, as one of several to choose from |
| The MinGW-w64 runtime | 10.0.0-3 of Debian | ZPL-2.1, and others for single files |
| libgcc, possibly | 12.2.0-14 of Debian | GPL-3.0-or-later WITH GCC-exception-3.1 |

Not every crate of the library was seen in the exe itself; all are named, which does no harm.

**The texts ship with the exe**, in `THIRD_PARTY_NOTICES.txt` of the Windows packages:

1. `licenses.sh` takes them from the crates, the pinned Rust library and the packages of the compiler. A
   part without a text stops the build.
2. `packaging/windows/notices.py` compares them with `Cargo.lock` and `library-crates.txt`, and puts them in.

**When Rust changes** (`pins.env`): take name, version and checksum for `library-crates.txt` from
`library/Cargo.lock` of that release. The build stops when the library holds a crate that is not in the list.
Rust's own `COPYRIGHT-library.html` is not enough: in 1.100.1 it leaves out `addr2line`, `object`,
`miniz_oxide` and `adler2`.

## What was measured

| What | Where |
|---|---|
| Real sound, one browser, no other program in it | Windows 10 22H2, with the first version (16 kHz mono) |
| Start, stop, errors; about 100 packets a second also while nothing plays | Windows Server 2022 without a sound device, with the first version |
| All tests; `--list` with an empty list; `--watch`; the refusal of another process | this version, under Wine without a sound device |

**Not measured:** this version on any Windows, 48 kHz stereo with real sound, a call program, a game, a
web view, a change of the output device, a program that Windows protects, the version resource shown by
Windows.
