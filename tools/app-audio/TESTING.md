# Testing app-audio-helper on a real PC (issues #213, #376)

README.md, "What was measured", says what has been shown so far. What follows is what has to be shown on a real PC with real sound:
**30 seconds each from Chrome, Discord and a game, with another app's sound absent from the capture.**
It takes about 30 minutes and it plays sound, so do it when that is fine.

You need: `app-audio-helper.exe`, `analyze_leak.py` and `make_tone.py` from this folder, Python 3.9
or newer (standard library only; any machine will do for the analysis, copy the `.pcm` files over),
and any player that can play a WAV file in a loop (VLC, Windows Media Player, the browser, ...).
Work in one folder, in **PowerShell**.

**Never use `>` in PowerShell to save the output.** PowerShell re-encodes redirected output as text
and the PCM is destroyed. Use `--out file.pcm` (below), or `cmd /c "app-audio-helper.exe --pid N > a.pcm"`.

## 0. Write down the machine

```powershell
[System.Environment]::OSVersion.VersionString
(Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion') | Select ProductName, DisplayVersion, CurrentBuild, UBR
.\app-audio-helper.exe --probe
```

Keep the output. `--probe` prints one JSON line; `"supported":true` means process loopback could
be activated here. Exit code 3 means it could not (the line says at which stage and why).

If a second PC with Windows 10 22H2 is available, do this whole file on it as well; the goal is one
run on Windows 10 22H2 and one on Windows 11.

## 1. Make the other app's sound and the detector self-test

```powershell
python make_tone.py                      # tone_1234.wav, 1234.5 Hz, 40 s, -20 dBFS
python -I analyze_leak.py selftest       # must end with SELFTEST PASSED
```

If the self-test does not pass, stop: the checker is broken and every result below would mean nothing.

Open `tone_1234.wav` in a player (call it the **tone player**) and set it to repeat. Do not start
it yet; set the system volume to something you can stand: the tone is loud enough to hear and not
loud enough to hurt.

## 2. Positive control: the tone player's own capture MUST contain the tone

If this fails, the "absent" results below mean nothing.

1. Start the tone player (tone playing).
2. Find its process:
   ```powershell
   (.\app-audio-helper.exe --list | ConvertFrom-Json).programs
   ```
   Each row is one program. `active` is true while it plays. Take the `pid` of the tone player.
3. Capture 10 seconds:
   ```powershell
   .\app-audio-helper.exe --pid <pid> --seconds 10 --out control.pcm
   ```
   The helper prints a `started` line and a `stopped` line (JSON) on the screen. Keep them.
4. ```powershell
   python -I analyze_leak.py check control.pcm --tone-hz 1234.5 --expect present
   ```
   Expect `PASS`.

Leave the tone player playing for the rest of the test (or restart it whenever it stops).

## 3. The leak test, once per app: Chrome, Discord, a game

For each target app, with the tone player still playing the tone:

1. Make the target app play something that is not silent and not the tone: a music or speech video
   in Chrome; in Discord a voice channel with someone talking, the soundboard, or a video file
   posted in a private channel and played in the app; in a game, the menu music or the game itself.
   Game with kernel anti-cheat (EAC, BattlEye, Vanguard): try it last, and note whether the game
   complains. The helper does not touch the game's memory, but that is not proven here.
2. Take the target's `pid` from the list, as above. There should be ONE row for the program, with the
   name that you know it by. Write down when there are more, or another name.
3. Capture 30 seconds. Keep making sound in the target for the whole time:
   ```powershell
   .\app-audio-helper.exe --pid <pid> --seconds 30 --out chrome.pcm
   ```
4. Analyse:
   ```powershell
   python -I analyze_leak.py check chrome.pcm --tone-hz 1234.5 --expect absent
   ```
   `PASS` = the tone is absent and the test could have seen it. `FAIL` = the tone leaked in.
   `VOID` = not measured (the capture was silent, or the detector is unreliable on this content,
   or it could not even see a synthetic leak); the reason is on the last line. Fix the cause and
   record again; VOID is never a pass.
5. Listen to it as well: `python -I analyze_leak.py wav chrome.pcm chrome.wav`, open the WAV. You
   should hear only the target app, and no tone.

Repeat with `discord.pcm` and `game.pcm`.

## 4. Optional runs that settle open points

- **A program with a web view**, for example a call program that shows web pages. The list should have
  the name of that program, not "Microsoft Edge WebView2".
- **Silence.** Pause the target app for 10 seconds in the middle of a capture. The file must still be
  about 5760000 bytes for 30 seconds (192000 bytes a second). The `stopped` line shows `padded_ms`
  (how much silence the helper had to make up itself, 0 if Windows kept sending packets),
  `silent_packets` and `discontinuities`.
- **Target ends.** Close the target during a capture. The helper must stop by itself within a
  second, print `target_exited`, and exit with code 10 (`$LASTEXITCODE` in PowerShell).
- **Stop from the caller.** `--out` is for testing; the real use is a pipe. Closing stdin ends the
  helper: from Python, `subprocess.Popen([...], stdin=PIPE, stdout=PIPE)` then `proc.stdin.close()`.

## 5. What to send back

For each of the three apps and the control: the `check` output, the `started`/`stopped` stderr
lines, the output of `--list`, and Windows build number, plus anything you heard: tone, clicks, gaps, the wrong app, or silence.

The error and stop paths need no sound and can be checked on any machine with
`powershell -NoProfile -ExecutionPolicy Bypass -File error-paths.ps1 -Exe .\app-audio-helper.exe`
(plays nothing; all lines must say PASS; SKIP means that the Windows Audio service is not running).
