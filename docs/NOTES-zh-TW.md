# Local zh-TW deviations from upstream

This clone of [savbell/whisper-writer](https://github.com/savbell/whisper-writer) is
patched for Traditional Chinese (Taiwan) dictation on this workstation. Upstream has
been dormant since its last commit on 2024-08-24 (`370333b`), so these changes are
maintained here rather than sent as pull requests.

There is no maintained fork worth rebasing onto. `verbumeng/whisper-writer` is
described online as actively maintained, but it has 0 stars, was created 2026-04-10,
last received a commit 2026-04-13, and is a re-upload rather than a GitHub fork, so it
shares no history to cherry-pick from.

## Environment this targets

| | |
|---|---|
| OS / desktop | Arch Linux, X11 + awesome 4.3 |
| Input method | fcitx5 + rime |
| GPU | RTX 5060 Ti, Blackwell (sm_120), 8 GB, driver 610.43.03 |
| Audio | PipeWire 1.6.8 + WirePlumber, Bluetooth headset microphone (HFP) |
| Python | 3.14, venv at `~/venv/whisper-nib-314` |

## Why upstream's dependency pins had to be replaced

Upstream pinned `ctranslate2==4.2.1` and `faster-whisper==1.0.2` (frozen 2024-08).
CTranslate2 only gained working Blackwell support in 4.5, so those pins cannot run on this
GPU at all. The fork's own list replaced them; since #17 it is `pyproject.toml` (the
`linux` group holds faster-whisper and the CUDA runtime), locked in `poetry.lock`, and
`docs/dev-setup.md` says how to install it.

Deliberately not listed, carried over from the list #17 replaced:

- `audioplayer`: upstream's only use was the completion beep, and it needs GStreamer +
  PyGObject on Linux. 0.2.0-rc.6 dropped it; the chime plays through
  `src/whisperwriter/audio_player.py` (sounddevice).
- `numba`, `llvmlite`, `Pillow`, `pyautogui` and friends: artefacts of upstream's flat
  pip freeze; nothing in `src/` imports them.

What actually got installed: `ctranslate2` 4.8.1, `faster-whisper` 1.2.1,
`nvidia-cudnn-cu12` 9.24.0.43, `nvidia-cublas-cu12` 12.9.2.10, `numpy` 2.5.1,
`PyQt5` 5.15.11, `pynput` 1.8.2. (2026-12-05: the GUI moved to Qt 6 --
`PySide6-Essentials` 6.12.1 replaced PyQt5; the fcitx5 route through Qt's bundled ibus
plugin and `libexec/fake-ibus` is unchanged, see `bin/whisperwriter`.)

**`LD_LIBRARY_PATH` is mandatory**, and its absence fails in a misleading way.
CTranslate2 `dlopen()`s `libcublas.so.12` and `libcudnn.so.9` only when it runs the
encoder, and the pip nvidia wheels put them under `site-packages/nvidia/*/lib` where
the dynamic loader does not look. Everything before that point succeeds:
`ctranslate2.get_cuda_device_count()` returns 1 and the model loads, because those
paths go through the CUDA driver API and never touch cuBLAS. The failure surfaces at
the first transcription as `RuntimeError: Library libcublas.so.12 is not found or
cannot be loaded`. `~/bin/whisperwriter` exports the path; anything launching the app
another way has to do the same.

`evdev` is imported only by key_listener's Wayland backend, which this X11 host never
takes, but pynput 1.8 declares it as a hard dependency on Linux anyway, so it is in the
venv (built from source); `pyproject.toml` lists it in the `linux` group.

Two consequences worth remembering:

- **`compute_type` can be `float16` or `int8_float16`.** An older note here said "never int8", because
  an earlier CTranslate2 failed on sm_120. That is out of date: with CTranslate2 4.8.1 on an RTX 5060 Ti
  both run. One encoder pass of a turbo model, warm: 0.151 s with `int8_float16`, 0.168 s with `float16`
  (2026-12-23). A stored plain `int8` runs as `int8_float16` on CUDA (#51).
- **CUDA comes from pip, not from pacman.** CTranslate2 ships precompiled kernels and
  needs only the cuBLAS and cuDNN 9 runtime libraries, so `nvidia-cublas-cu12` and
  `nvidia-cudnn-cu12` live inside the venv. There is no system `cuda` package and none
  is wanted; the full toolkit would be about 5 GB of compiler that never gets used.

## Patches

### 1. `src/whisperwriter/main.py` — no `audioplayer` (superseded in 0.2.0-rc.6)

Upstream imports `AudioPlayer` at module scope even though it is only used for the
`noise_on_completion` beep. On Linux that import pulls in GStreamer through PyGObject, so
this fork first guarded the import (the beep then never played where it was missing, as on
the Windows MSI, which excludes it). Since rc.6 the third-party `audioplayer` is gone: the
completion chime (`assets/chime.wav`, made by `tools/make_chime.py`) plays through the
app's own `src/whisperwriter/audio_player.py` (sounddevice) without blocking, so `noise_on_completion`
needs nothing beyond the packages the app already has.

### 2. `src/whisperwriter/transcription.py` — OpenCC variant conversion

Whisper emits Simplified Chinese for `language: zh` no matter what the initial prompt
says, so `convert_with_opencc()` runs the output through the system `opencc` binary,
driven by the new `post_processing.opencc_config` setting.

`s2tw` is the configured value since 2026-10-05: it converts characters only. `s2twp`,
configured before, also substitutes Taiwanese vocabulary, and on 207 drafts every word it
swapped was one the user had really said (文件 → 檔案). The difference is not cosmetic:

```
input   他用软件通过网络发送信息，程序打印出内存地址
s2tw    他用軟件通過網絡發送信息，程序打印出內存地址
s2twp   他用軟體通過網路傳送資訊，程式打印出記憶體地址
```

The system binary is used rather than a Python binding because it carries the full,
better-maintained OpenCC dictionaries. Conversion failures are logged and return the
raw transcription: the conversion is cosmetic and must never lose a dictation.

### 3. `src/whisperwriter/input_simulation.py` — `clipboard` input method

Upstream's `pynput` method presses and releases each character individually, which
goes through XTest keysym remapping. That is unreliable for CJK and can be intercepted
by fcitx5. The new `clipboard` method copies the text, sends `Ctrl+V` via `xdotool`,
and restores the previous clipboard contents.

The two delay constants at the top of the file exist because the X11 clipboard is
asynchronous — `pyperclip` hands off to `xclip`, which forks a process that owns the
selection, and the target application only fetches the text after it sees the paste
keystroke. Raise `CLIPBOARD_RESTORE_DELAY` if a slow application ever pastes the
restored clipboard instead of the transcription.

This method needs `xclip` and `xdotool`, both installed from the system packages.

Two things about it were only discovered by using it, and both produced a paste that
failed silently with no error anywhere:

**The paste shortcut is not `Ctrl+V` everywhere.** urxvt has no `Ctrl+V` binding at
all — its manual gives `Shift+Insert` for PRIMARY and `Ctrl+Meta+V` for CLIPBOARD.
Pasting into Firefox worked while pasting into urxvt did nothing. `PASTE_KEY_BY_WINDOW_CLASS`
maps the window class to the right keystroke; add an entry for any other application
that turns out to swallow the paste.

**An empty transcription must not reach the clipboard at all.** `on_transcription_complete()`
calls `typewrite()` unconditionally, so a recording the VAD filter emptied out arrived
here as `''`. Inserting nothing is not a no-op for this method: it cleared the
clipboard, sent the paste keystroke, and restored the previous contents 0.4 s later.
Because X11 selection fetches are asynchronous, a target reading the selection after
that restore pasted whatever had been on the clipboard beforehand — an unrelated
fragment appearing from nowhere, with no visible cause. `typewrite()` now returns
early when the text is blank.

The same race can in principle bite a real paste against a slow enough application;
that is what `CLIPBOARD_RESTORE_DELAY` is for.

**Naming the modifier keysym matters, because keyd moved Alt.** The obvious spelling,
`ctrl+alt+v`, still failed. xdotool's `alt` alias means `Alt_L`, and keyd remaps this
keyboard's left Alt to Super, which leaves `Alt_L` bound to no keycode at all:

```
mod1    Alt_R (0x6c),  Meta_L (0xcd)
mod4    Super_L (0x85),  Super_R (0x86),  Super_L (0xce)
```

xdotool copes by binding `Alt_L` to a spare keycode, but that keycode belongs to no
modifier, so the synthetic keystroke never raises the Mod1 bit urxvt tests for and the
paste is dropped without a word. The map therefore names `Meta_L`, which is in mod1.
Measured by sending each candidate into a `urxvtc` client and reading what arrived:
`ctrl+alt+v` delivered nothing, `ctrl+Alt_R+v` delivered the text behind a stray ESC,
`ctrl+Meta_L+v` delivered it cleanly.

If keyd's config changes again, re-check `xmodmap -pm` before trusting this entry.

#### urxvt is still unresolved

Do not read the above as a fix. `ctrl+Meta_L+v` is verified to work when sent to a
`urxvtc` client spawned for the test, and the application log confirms it now targets
the right window and picks that keystroke:

```
Pasting into window 12582922 (class urxvt) with ctrl+Meta_L+v.
```

Pasting into the real urxvt windows still produces nothing. Firefox has worked
throughout. So something differs between a freshly spawned `urxvtc` client and the
long-lived ones, and it is not the window class, the target window, or the modifier
map — those are all confirmed identical.

The next step is measurement rather than another guess: attach to one of the live
urxvt windows and record the X events it actually receives when the keystroke is
sent, which distinguishes "the key never arrived" from "the key arrived and urxvt
declined to act on it".

Deferred by choice. The user is considering moving to a different terminal, which
would make the question moot. Note that `foot` specifically will not help here — it
is Wayland-only and cannot run under this Xorg session; it only becomes an option
after the separate Wayland migration. `alacritty`, `kitty` and `wezterm` all run on
X11 and use the conventional `ctrl+shift+v`.

**The focused window at paste time is not the window you dictated into.** The status
window is `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool` shown without
`WA_ShowWithoutActivating`, so it takes focus while recording. Whether it still holds
focus when the text is ready depends on pointer position and timing under a
focus-follows-mouse window manager, which made this look intermittent — the same
dictation would land in Firefox and vanish in urxvt. `main.py` now calls
`InputSimulator.remember_target_window()` from `on_activation()`, before the status
window exists, and the paste re-activates that window rather than trusting focus.

### `input_backend` must be pinned to `pynput`

Not a patch, but a config choice that upstream's `auto` gets wrong on this machine.
`initialize_backends()` builds the candidate list as `[EvdevBackend, PynputBackend]`
and `auto` takes the first one whose `is_available()` returns true. `EvdevBackend`
only checks that `import evdev` succeeds, which it always does: pynput 1.8 declares
evdev as a hard dependency on Linux, so it is present whether or not it is wanted.

Selecting it here fails twice:

- `/dev/input/event*` is `root:input` and this user is only in `wheel`, so opening
  the devices raises `PermissionError`.
- `keyd` (installed 2026-08-03, `/etc/keyd/default.conf`) holds an exclusive
  `EVIOCGRAB` on the matched keyboard, so even with permission the events would go
  to keyd rather than to WhisperNib.

`pynput` reads X11 events instead, which is both permitted and correct: keyd sits
below X, so its remapping is already applied by the time the events arrive.

keyd itself does not conflict with the hotkey. Its config remaps only `capslock`,
`leftalt` and `compose`, and matches only the Machenike Raid68 (`2e3c:c365`), so
`ctrl+shift+space` on the real Ctrl and Shift keys passes through untouched.

### 4. `src/config_schema.yaml` — new options

- `large-v3-turbo` and `turbo` added to the local model list. Upstream froze before
  turbo was released, so the settings GUI had no way to select it.
- `clipboard` added to `input_method`.
- `opencc_config` added, defaulting to `off` so the schema stays neutral. The active
  value lives in `src/config.yaml`.

### 5. `src/whisperwriter/key_listener.py` — an unmapped key must not become SPACE

`PynputBackend._translate_key_event()` ended with `self.key_map.get(pynput_key,
KeyCode.SPACE)`, so every key the map did not know became the space bar. With an
activation key of `ctrl+shift+space` that meant **any `Ctrl+Shift+<letter>` started a
recording** — Firefox's `Ctrl+Shift+R` was how this surfaced.

The map does contain all 26 letters, but only in lower case. Holding Shift makes X
deliver `'R'`, and `KeyCode.from_char('R') != KeyCode.from_char('r')`; adding Ctrl can
deliver the control character `'\x12'` instead. Both miss the lookup and both used to
land on SPACE:

```
'r' in map -> True      'R' in map -> False      '\x12' in map -> False
```

It now returns None and `_handle_key_event()` drops the event, which is what the evdev
backend already did. Verified by sending `ctrl+shift+r`, `ctrl+shift+t` and
`ctrl+shift+p` — zero recordings — then `ctrl+shift+space`, which recorded for exactly
the 1.50 s it was held.

Worth knowing that `verbumeng/whisper-writer` lists this same fix in its changelog
("Unknown keys no longer default to SPACE, preventing phantom activations"). That fork
was rejected as a base for good reasons, but its bug list is a useful map of the traps
still present upstream.

### 6. `src/whisperwriter/transcription.py` — restore the temperature fallback ladder

faster-whisper defends against two decoding pathologies: `compression_ratio_threshold`
catches repetition loops, and `log_prob_threshold` catches low-confidence output. Both
work by *retrying the segment at a higher temperature*, so both are inert unless
`temperature` is a sequence — the library's own default is
`[0.0, 0.2, 0.4, 0.6, 0.8, 1.0]`.

Upstream passes the scalar straight from the config, which disables the retry: the bad
output is detected and then returned anyway. One 3-second utterance came back as 為了
repeated several hundred times. `temperature_ladder()` rebuilds the ascending sequence
from the configured starting value, so `temperature: 0.0` restores the library default
rather than defeating it.

This is worth separating from the microphone. Measured on a real recording from the
Bluetooth headset, the noise floor is −81 dBFS against speech at −29 dBFS, an SNR of
about 52 dB — the room is quiet and ambient noise is not the trigger. Bluetooth HFP
does make repetition loops more likely, because mSBC is a lossy 16 kHz narrowband codec
and the ambiguity it adds is what tips the decoder in; a wired microphone genuinely
sees this less. But the loop escaping to the screen was a configuration fault, not an
audio fault.

## Configuration files

`src/config.yaml` is the live configuration and is in upstream's `.gitignore`, so it is
not tracked. `config.zh-TW.yaml` at the repository root is a tracked, commented copy of
the same content; install it with `cp config.zh-TW.yaml src/config.yaml`.

Keeping the reference copy matters for a second reason: the settings GUI saves through
`yaml.dump`, which rewrites `src/config.yaml` and discards every comment in it. After
changing anything through the GUI, re-read the reasoning here or in the tracked copy.

## Model choice

`large-v3-turbo` is large-v3's encoder with a 4-layer decoder instead of 32: roughly
8x faster for a small accuracy cost, about 1.6 GB of weights and 2.7 GB of VRAM in
float16.

Two alternatives were evaluated and rejected as the default:

- **zh-TW fine-tunes** such as `shooding/faster-whisper-large-v3-zh-TW` and
  `asadfgglie/faster-whisper-large-v3-zh-TW` are CTranslate2-ready and would drop
  straight into `model_path`. They were rejected because they have almost no adoption
  or peer-reviewed error rates, and their own model cards say they are constrained to
  `language=zh` and untested on noisy audio — which is exactly this setup, since
  Bluetooth HFP is narrowband and the dictation is Chinese carrying English technical
  terms.
- **SenseVoice / FunASR** reports substantially better Chinese CER than Whisper, though
  the published comparison comes from FunASR's own materials. It is not a CTranslate2
  model, so it cannot use the local backend. It would instead run behind
  `funasr-server`, which exposes `/v1/audio/transcriptions`, and be reached through the
  existing `use_api` and `base_url` settings. That seam means switching later costs a
  config change and a service, not a rewrite.
- **`MediaTek-Research/Breeze-ASR-25`** (Taiwan Mandarin + code-switching, a
  `whisper-large-v2` fine-tune) was tried on 2026-09-29 as the CT2 fp16 conversion
  `SoybeanMilk/faster-whisper-Breeze-ASR-25`, chosen because five independent uploads
  share one `model.bin` sha256 (`32110e9b…`) and its `tokenizer.json` is byte-identical
  to the official one — `twmht/breeze-asr-ct2` ships a *different* tokenizer, avoid it.
  On one real 15 s recording: 0.52 s vs turbo's 0.28 s, +3786 vs +2258 MiB VRAM, and it
  **drops most punctuation**. With the hotword list it wrote GitHub for the spoken
  GitLab; without it, it was right — the list was tuned on turbo's mistakes and does not
  transfer. One sample decides nothing: re-run on `recordings/` once it has filled.
  Breeze-ASR-**26** is not a smaller version but a Taigi model that outputs Mandarin
  characters. Retraining the same recipe on a v3 base is written up, unstarted, in
  [`IDEA-breeze-on-large-v3.md`](IDEA-breeze-on-large-v3.md).

## Running it

`ConfigManager` resolves the config as the relative path `src/config.yaml`, so the app
must be started from the repository root. `~/bin/whisperwriter` handles that, and also
exports `LD_LIBRARY_PATH` for the CUDA libraries.

Both Linux helper scripts live in this repo under `bin/` and are **symlinked** into
`~/bin/`, so the systemd unit's `ExecStart=%h/bin/whisperwriter` keeps working and the
scripts are versioned with the code they launch. On a fresh clone:

    ln -s ~/git/whisper-writer/bin/whisperwriter   ~/bin/whisperwriter
    ln -s ~/git/whisper-writer/bin/whisper-profile ~/bin/whisper-profile

- `bin/whisperwriter` — the launcher. It also reads the active profile name from
  `~/.config/whisperwriter/profile` and exports it as `WHISPERWRITER_PROFILE`.
- `bin/whisper-profile [name|none]` — switch the config profile (`<name>.yaml`, overlaid on
  `src/config.yaml`) and restart the unit; with no argument it lists the profiles it finds.
  Branches cannot do this, because `src/config.yaml` is gitignored and never changes on checkout.
- Where profiles live (#43): your own profiles go in your profiles folder outside the repository,
  `${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles` (next to the `profile` selection file;
  it may be a symlink), or wherever `WHISPERWRITER_PROFILES_DIR` points
  (`app_paths.user_profiles_dir`). The app (`ConfigManager.apply_profile`), `bin/whisper-profile`
  and the eval-set scorer look there first, then in the repository's `profiles/`, which ships
  only the example `whisper-turbo-zhtw-r3.2.yaml`. A name in both folders comes from yours; a
  missing folder is skipped. The launcher exports nothing for this.

The launcher execs `python -m whisperwriter` directly (#18: src/ on PYTHONPATH), with no
wrapper process. An earlier
`run.py` (removed in #18) started the application through `subprocess.run()`, so a
signal sent to it killed the wrapper and left `main.py` orphaned under init, still
holding the GPU and the hotkey.

Day to day it runs as a systemd user unit, `~/.config/systemd/user/whispernib.service`
(`whisperwriter.service` before 0.2.2; the journal keeps the old unit's lines under that name):

```
systemctl --user start|stop|restart|status whispernib
journalctl --user -u whispernib -f
```

The unit file itself is tracked as `systemd/whispernib.service` and registered with
`systemctl --user link`, which leaves a symlink in `~/.config/systemd/user/` and reports
`UnitFileState=linked`. Use `link` rather than a hand-made `ln -s` so systemd records it
as a linked unit. On a fresh clone:

    systemctl --user link ~/git/whisper-writer/systemd/whispernib.service
    systemctl --user daemon-reload

A machine set up before the 0.2.2 rename (#44) has the old unit linked; after `git pull` that
link points at a file that no longer exists. `tools/migrate-linux-names.sh` shows what it would
change (`--apply` does it): the `~/bin` and unit links, the unit's enablement, `daemon-reload`,
and the `~/.xinitrc` lines to edit by hand (it never edits them). `bin/whisperwriter` stays a
symlink to `bin/whispernib` until 0.4.0, so a `~/bin/whisperwriter` link keeps working meanwhile.

After editing the tracked file, run `systemctl --user daemon-reload` before restarting;
systemd caches the unit and will keep running the old definition otherwise.

The unit is deliberately not `enable`d. This session comes up through startx rather
than a display manager, so `graphical-session.target` is never reached and a
`WantedBy` install would either never fire or fire before X exists. `~/.xinitrc`
starts the unit explicitly instead, once X is running.

## Windows (remote transcription)

A second install runs on a Windows box whose only GPU is an RX570. CTranslate2 has
no ROCm or DirectML backend and Polaris predates AMD's Windows HIP support, so that
card cannot accelerate faster-whisper at all. Instead `use_api` points at a
self-hosted faster-whisper server on a remote GPU machine (GPU1), reached through an ssh
tunnel via `jump.example.net`.

- Config: `config.zh-TW.windows.yaml` → `src\config.yaml`; its header lists the
  exact deltas from `config.zh-TW.yaml`.
- The Windows install is the MSI (`packaging/windows/`, `docs/windows-msi.md`), which
  runs `whisperwriter/main.py` (frozen) itself. The server and the ssh tunnel
  (`ssh -n -N -L 127.0.0.1:8080:…`) are started outside this repository. The earlier
  PowerShell launchers (`start-whisperwriter.ps1`, `stop-whisperwriter.ps1`,
  `tunnel-watchdog.ps1`) and the `run.py` they used were removed in #18; git history
  keeps them.
- Dependencies: the zh-TW set without the `nvidia-*` wheels, plus `opencc` from PyPI.

What had to change, each found by measurement on that box:

- **API parity.** OpenAI's audio API has no hotwords, VAD or temperature ladder, so
  `transcribe_api` sends them as extra form fields when `base_url` is not OpenAI's,
  and the server forwards them. Without VAD, 3 s of noise came back as a repeated
  hallucination; with it, as an empty string.
- **cp950.** zh-TW Windows' default encoding cannot read the Chinese prompt;
  `utils.py` now opens config and schema as UTF-8.
- **OpenCC.** There is no `opencc` binary; `convert_with_opencc` falls back to the
  PyPI package (s2twp verified: 软件数据网络默认接口 → 軟體資料網路預設介面).
- **Pinyin IME.** pynput types ASCII as real key presses, which the IME composes;
  only characters absent from the layout go through as Unicode. `clipboard` now
  pastes with a pynput Ctrl+V on Windows, which the IME passes through.
- **Right Alt** arrives as `Key.alt_gr` (vk 165), never `alt_r`, so it was
  unmapped. Insert and Scroll Lock never reached the low-level hook at all on that
  keyboard. `tools/keyprobe.py` prints what pynput sees and what the map makes of it.
- **Diagnosis.** `misc.save_recordings: N` keeps the last N recordings plus
  `recordings/index.tsv` (name, seconds, text); `tools/replay.py` resends one through the
  same API path. The server logs timing and options per request, never the text.

Unresolved: for about an hour on 2026-09-23 every new connection through the
desktop-launched tunnel stalled ~60 s while the server answered locally in 1 ms and
a freshly started tunnel on the same route answered in 0.04 s; it then recovered on
its own. `-n` on the tunnel is the current hypothesis, not a confirmed fix.

## Draft review: building a personal eval/training set

`misc.save_recordings` keeps a pool of the user's own dictation wavs under
`recordings/` (2000 as of 2026-10-01, up from 200, so the pool is large enough to
draw a real eval/training set from rather than a rolling short-term window). Two
pieces turn that pool into something the user can correct:

- **`tools/make_drafts.py`** decodes every wav in a directory with the round-3
  model and this repo's own `post_process_transcription` (OpenCC, replacements,
  collapse_punctuation, exclamation_to_period — the same four steps that are
  actually live in `config.zh-TW.yaml`; `add_trailing_space` is never applied here,
  which is also what that config already does). It is meant to run on the GPU box
  (the remote GPU machine) inside the `breeze-train:cu124` container, against the r3
  model at `~/gpu-train/models/r3/r3-final-ct2/` there — not locally, since
  this workstation has no GPU strong enough for a timely batch decode. Output is
  `recordings/drafts.jsonl`: one record per wav with the raw and post-processed
  text, plus `avg_logprob` / `compression_ratio` / `no_speech_prob` / `duration`,
  which is what the review tool sorts on. Resumable by wav name, so re-running
  after an interruption costs nothing.

- **`bin/whisper-review`** (symlinked into `~/bin/` like `bin/whisper-profile`)
  walks `recordings/drafts.jsonl` lowest-confidence-first (`avg_logprob`
  ascending — the clips most likely to need a correction come first), plays each
  wav (`pw-play`, falling back to `aplay`), shows the draft, and takes one
  keystroke: Enter accepts the draft as correct, `e` opens it in `$EDITOR` for a
  correction, `r` replays, `s` skips for now, `x` excludes (bad audio), `q` quits.
  Every decision is appended to `recordings/corrections.jsonl` immediately (wav,
  draft, corrected text, action, timestamp), so quitting mid-review loses
  nothing, and a clip already decided is skipped on the next run. `--stats`
  prints counts only.

**Both `drafts.jsonl` and `corrections.jsonl` live under the gitignored
`recordings/` directory, next to the wavs and `index.tsv` — same reason: this is
the user's own voice and what they dictated, never committed.**

**Privacy rule for the GPU-side decode step**: the wavs are this user's voice. A
batch copied to the remote GPU machine for `make_drafts.py` goes under a dedicated
`~/gpu-train/private-voice/` directory created with `umask 077` (mode 700),
*.wav only — never `index.tsv` — and every copied wav plus every output file is
shredded there (through a container, since files a container writes are
root-owned) as soon as the resulting `drafts.jsonl` is safely back on this
workstation; the directory itself is then removed. Nothing about this workflow
trains anything — it only produces drafts for the user to correct.

### Keeping the review board fed automatically

`make_drafts.py` is a manual batch run against a GPU-box copy. Between those
runs, `tools/refresh_drafts.py` keeps `drafts.jsonl` fresh **locally, in
place** — no copying anything off this workstation:

- Scans `recordings/` for wavs with no row yet in `drafts.jsonl`, decodes only
  those, and reuses `make_drafts.py`'s `post_process()` unchanged (same four
  steps, same `config.zh-TW.yaml`), so the two tools can never silently drift
  apart on what counts as post-processing.
- Picks `cuda`/`float16` when this GPU has ≥ 3 GB free, else `cpu`/`int8` — a
  small headroom check so it never contends with `whispernib.service`,
  which stays resident on the same card and must never be restarted or
  stopped to make room.
- Also drops rows whose wav file has since fallen off the back of the
  `misc.save_recordings` pool, and rewrites `drafts.jsonl` atomically (temp
  file + rename) so `whisper-review-web` never reads a half-written file.
- Takes an exclusive file lock (`recordings/.refresh_drafts.lock`) so an
  overrunning run and the next timer tick can't race on the same file.

Run it by hand:

```
~/git/whisper-writer/tools/refresh_drafts.py
```

Install the daily timer (03:00, catches up on the next boot if the machine
was off — `Persistent=true`). It is deliberately **not** `enable`d here, same
reasoning as `whispernib.service` above — that step is left to the user:

```
systemctl --user link ~/git/whisper-writer/systemd/whisper-drafts.service \
                       ~/git/whisper-writer/systemd/whisper-drafts.timer
systemctl --user enable --now whisper-drafts.timer
```

**`bin/whisper-review-web` picks up a `refresh_drafts.py` rewrite with no
restart.** Every request checks `drafts.jsonl`'s mtime and rebuilds its
in-memory state (including the journal/history "sent" correlation) only when
it changed, so a new timer run shows up on the page's next load. The
"重新整理草稿" button forces that rebuild on demand (`POST /api/reload`) for
the case where the mtime didn't move enough to notice, or the page has been
open since before the refresh ran.
