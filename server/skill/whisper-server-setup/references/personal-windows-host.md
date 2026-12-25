# Personal use: the Windows app's whisper-server.exe as a sidecar

Read this only when `SKILL.md` step 0 chose the **sidecar** path: one person, the machine that
decodes runs Windows with the WhisperNib app installed (or installable), and the WhisperNib that
dictates is a VM on that machine or a machine on the same private network. Typical case: a Linux
guest in VMware Workstation, the GPU on the Windows host, and the dictation hotkey that cannot reach
the Windows app while the guest has the keyboard.

Everything here follows the rules of `SKILL.md` ("Rules that hold for the whole task"): ask before
a system change, never `0.0.0.0` by accident, touch only what you made, do not edit the user's
app configuration (the user types the address into the app, or imports a connection file).

## What this is, and what it is not

It is the `whisper-server.exe` that ships inside the Windows app, started by hand with the flags
the app itself uses, listening on **one** address of the host (the virtual adapter the VM can
reach) and answering the OpenAI-style route the WhisperNib app already speaks
(`/v1/audio/transcriptions`). No Docker, no gateway, no account service.

| It has | It does not have |
|---|---|
| the same engine, GPU backend and models as the Windows app | **no authentication**: anyone who can reach the address and port can use it. Bound to one private adapter plus a firewall rule, that is the whole protection |
| a plain `/health` (`{"status":"ok"}`) | no API keys, no limits, no per-person anything: one user |
| the app's decoding flags (below) | no server-side post-processing: the app does OpenCC, replacements and punctuation itself when the server sends plain text (read from `transcription.transcribe_api`; the post-processing itself was not run in this check) |
| | the app's **hotwords** list is not read (`whisper-server` has no such field); only the **initial prompt** (`prompt`) reaches the decoder. Put the terms that matter into the initial prompt (Settings, the prompt field; at most 223 tokens). Whether that matches the hotwords' accuracy is not measured |

Not for a team, not for the internet. For those use the Docker path in `SKILL.md`.

## Who runs what

Two machines are involved: the **host** (Windows, the GPU, this sidecar) and the **client** (where
the WhisperNib app dictates). Run a command only on the machine you are on. If your shell is on the
client (a Linux guest), you cannot reach the host: give the user the PowerShell blocks below, one at
a time, to paste on the host, and ask them for the output. If your shell is on the host, run them
yourself, except where a step says to ask first.

## 1. Find the host adapter's address (host, PowerShell)

```powershell
Get-NetIPAddress -AddressFamily IPv4 |
  Where-Object { $_.InterfaceAlias -like 'VMware*' } |
  Select-Object InterfaceAlias, IPAddress, PrefixLength
```

| The client is | The address to use |
|---|---|
| a VMware guest on NAT | the host's `VMware Network Adapter VMnet8` address (VMware's default is `<subnet>.1`; the NAT gateway the guest sees is `.2`) |
| a VMware guest on host-only | `VMware Network Adapter VMnet1` |
| a VMware guest on bridged, or another machine on the LAN | the host's own LAN adapter (`Ethernet` or `Wi-Fi`) address. A DHCP address can change: ask the user to reserve it in the router, or the server will refuse to start one day (troubleshooting) |
| VirtualBox, Hyper-V, WSL2 | the host's address on that virtual switch (`Get-NetIPAddress` lists it). Not tried here; the rest of this document does not depend on VMware |

Check from the client that the address is on the client's own subnet (`ip -4 addr` in a Linux
guest: the first three octets match for a `/24`). Write down the address and the prefix length; the
blocks below use `$ip` and `$prefix`. **Never** use `0.0.0.0`, and do not bind a LAN adapter unless
that is where the client is.

A server bound to that address does **not** answer on `127.0.0.1` (measured): check from the host
with the adapter's address, not with `localhost`.

## 2. Find the files (host, PowerShell)

| Install | Server | VAD model | Model |
|---|---|---|---|
| MSI (either variant) | `%LOCALAPPDATA%\Programs\WhisperNib\whisper.cpp\whisper-server.exe` | `…\Programs\WhisperNib\models\ggml-silero-*.bin` | `%LOCALAPPDATA%\WhisperNib\models\ggml-*.bin` (the with-model MSI puts `ggml-whisper-turbo-zhtw-r4-q8_0.bin` there; the app-only MSI has none until the app downloaded one; a machine that used the program under its old name has `…\WhisperWriter\models`) |
| portable zip, unpacked | `<unpacked>\WhisperNib\whisper.cpp\whisper-server.exe` (measured on `WhisperNib-0.3.1-rc.2-portable.zip`) | `<unpacked>\WhisperNib\models\ggml-silero-*.bin` | the with-model zip has `<unpacked>\WhisperNib\models\ggml-whisper-turbo-zhtw.bin`; the app-only zip has none |
| a model the user downloaded | | | any multilingual ggml file (not `*.en`), e.g. `ggml-tiny.bin` / `ggml-base.bin` from `ggerganov/whisper.cpp` on Hugging Face; its path |

No app installed yet: the release assets `WhisperNib-<version>-app.msi` or
`WhisperNib-<version>-portable.zip` (check the digest GitHub lists against `Get-FileHash`); an
unsigned zip needs "Unblock" in its Properties before unpacking. Installing is a change on the
user's machine: ask first. The app does not have to run, or to be configured, on the host.

Which model: the one the user already uses in the app (Settings, Model). Do not pick for them; a
larger model needs VRAM that the host's other programs may be using (`nvidia-smi` on NVIDIA, Task
Manager's GPU page otherwise; say how much is free).

## 3. Start it (host, PowerShell)

Port `18080` (the Docker gateway uses `18180`; any free port will do, check it first with
`Get-NetTCPConnection -LocalPort 18080 -ErrorAction SilentlyContinue`).

```powershell
# Where the app put things (an MSI install; for a portable zip set $app to the unpacked WhisperNib folder)
$app    = Join-Path $env:LOCALAPPDATA 'Programs\WhisperNib'
$server = Join-Path $app 'whisper.cpp\whisper-server.exe'
# Its name has the version (v6.2.0 up to WhisperNib 0.4, then v6.0.0): the newest file, not the highest number
$vad    = Get-ChildItem (Join-Path $app 'models') -Filter 'ggml-silero-*.bin' -ErrorAction SilentlyContinue |
          Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
# The newest model the app knows: its own folder first, the pre-0.2.2 folder name second
$folders = 'WhisperNib','WhisperWriter' | ForEach-Object { Join-Path $env:LOCALAPPDATA "$_\models" } | Where-Object { Test-Path $_ }
$model  = Get-ChildItem $folders -Filter 'ggml-*.bin' | Where-Object Name -notlike 'ggml-silero*' |
          Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
$ip     = '<address from step 1>'
$prefix = 24                      # its PrefixLength from step 1 (used by the firewall rule, step 4)
$port   = 18080
foreach ($f in $server, $vad, $model) { if (-not $f -or -not (Test-Path $f)) { Write-Host "MISSING: $f"; return } }

$flags = @('-m', $model, '--host', $ip, '--port', "$port",
  '--inference-path', '/v1/audio/transcriptions',
  '-l', 'auto', '-bs', '5', '-bo', '5', '-sns', '--carry-initial-prompt',
  '--vad', '-vm', $vad, '-vt', '0.5', '-vspd', '0', '-vsd', '2000', '-vp', '400')
# CPU only (no GPU, or none the program may use): add '-ng'.   Intel integrated graphics: add '-nfa'.
# Several GPUs: add '-dev', '<number>'.
Set-Location (Split-Path $server)
& $server @flags
```

Before the last line starts the server, make the firewall rule (step 4): it needs the variables set
here. The window stays open and shows the log; `Ctrl+C` stops the server. Run it in the foreground the
first time so that an error is visible. The block ran as written on Windows Server 2022 (below), from
a folder with a space and Chinese characters in its name (`$env:LOCALAPPDATA` pointed there), so a
user name that is not ASCII is not a problem for this server build.

The flags, and where each comes from (`src/whisperwriter/whispercpp_backend.py`,
`transcription.py`):

| Flag | Why |
|---|---|
| `--inference-path /v1/audio/transcriptions` | the route the app's OpenAI client posts to (`<Base URL>/audio/transcriptions`). Without it the server only knows `/inference` and answers 404 (measured) |
| `--host $ip --port $port` | one adapter address, never `0.0.0.0` |
| `-l auto` | the app sends its language setting with every request, and that wins. This only decides when the app sends none; the server's own default would be English (`en`) |
| `-bs 5 -bo 5` | the app's own decoding uses beam search with 5 beams and best-of 5. Over the API the app sends neither, so the server's greedy default would apply |
| `-sns` | suppress non-speech tokens (the app's `suppress_nst`, on by default) |
| `--carry-initial-prompt` | the app's own decoding repeats the prompt in every 30 s window. The API request carries only the initial prompt, and without this flag only the first window sees it |
| `--vad -vm … -vt 0.5 -vspd 0 -vsd 2000 -vp 400` | the app's VAD settings. The request field `vad_filter` that the app sends over the API is **not read** by whisper-server (it only reads `vad`), so VAD is on only if the server is started with `--vad` |
| `-ng` | no GPU. The same binary as the app's; without `-ng` it uses the Vulkan GPU, and with none it says `no GPU found` and decodes on the CPU |
| `-nfa` | no flash attention: the app turns it off on Intel integrated graphics (`docs/whispercpp-backend.md`, "Intel") |

Left out on purpose: `-pp` (a progress line per window for the app's own progress bar), `-t 4` (the
server's default is already 4; raise it on a CPU-only host), `-pr` (prints the transcript: do not).
The request fields the app sends that this server does not read (`hotwords`, `vad_filter`,
`condition_on_previous_text`, `temperature_fallback`) are ignored without an error (measured: a
request carrying them answers 200; the field list is `examples/server/server.cpp` of whisper.cpp
v1.9.6, the version the app ships).

The log has no transcript in it (checked after dictating a sentence; `-pr` would add it), only
`processing '<file>'` lines. It grows without a limit when redirected to a file.

**Running it hidden** (a user who does not want a window): `Start-Process $server -ArgumentList $flags
-WorkingDirectory (Split-Path $server) -WindowStyle Hidden -PassThru -RedirectStandardError
"$env:TEMP\wn-sidecar.err.log"`. It started and listened when tried; whether it survives the end of the
session it was started from depends on how that session is run (started from an SSH session it ended
with the session), so tell the user to start it from their own desktop session, and how to stop it
(`Stop-Process -Id <id>`, the id `-PassThru` printed, or "stop" below).

## 4. Let the client in: the firewall (host, administrator PowerShell)

Without a rule the client times out (measured: `curl` exit 28 until the rule existed). This is a
system change on the host: **say what it will do and ask first.** The rule below allows exactly this
program, this port, this local address, and only the subnet the client is on:

```powershell
New-NetFirewallRule -DisplayName 'WhisperNib sidecar' -Direction Inbound -Action Allow -Protocol TCP `
  -Program $server -LocalAddress $ip -LocalPort $port -RemoteAddress "$ip/$prefix" -Profile Any
```

`$prefix` is the `PrefixLength` of step 1 (24 for a `/24`). A host address with the prefix is fine
(measured: `192.168.80.1/24` is stored as `192.168.80.0/255.255.255.0`).

An administrator window is a **new** shell: `$server`, `$ip`, `$prefix` and `$port` of step 3 are
empty there. Print them in the first window and set them again in this one before the rule (with
`$server` as the full path: another administrator account has another `$env:LOCALAPPDATA`).

**Make this rule before the first start of step 3**, so that Windows does not ask. If its "allow
whisper-server.exe" dialog appears anyway, do not press Cancel: Windows then records **Block** rules
for the program, and a Block rule wins over the Allow rule above (Windows' documented behaviour;
the dialog was not seen on the test machine). To find and remove such rules, after asking:

```powershell
Get-NetFirewallApplicationFilter -Program $server | Get-NetFirewallRule |
  Where-Object { $_.Direction -eq 'Inbound' -and $_.Action -eq 'Block' }      # look first
# then the same line with:  | Remove-NetFirewallRule
```

To check it: `Get-NetFirewallRule -DisplayName 'WhisperNib sidecar' | Get-NetFirewallAddressFilter`
shows `LocalAddress` and `RemoteAddress`.

## 5. Check it

From the host (use the adapter's address):

```powershell
curl.exe -sS "http://${ip}:${port}/health"          # {"status":"ok"}
```

From the client (a Linux guest; the sample and its hash are the ones of `SKILL.md` step 7, point 5):

```bash
IP=<the address>; PORT=18080
curl -sS -m 5 "http://$IP:$PORT/health"                                  # {"status":"ok"}
curl -sS -m 120 "http://$IP:$PORT/v1/audio/transcriptions" \
  -F file=@jfk.wav -F model=whisper-1 -F language=en                       # {"text":" And so, my fellow Americans, ..."}
```

`/health` answering and the transcription timing out means the model is still loading or the host
is decoding on a slow CPU: look at the window's log. `/health` alone proves only that the port is
reachable; the transcription that comes back proves the route, the flags and the model.

## 6. What to enter in the app (client)

Settings, with the recognition set to **API** (「辨識方式」, the "Use API" switch):

- **Base URL** (「API 網址」): `http://<address>:18080/v1`
- **API key** (「API 金鑰」): **leave it empty** (from the app version that has #129, 0.3.1 on). The
  server has no authentication and the app sends a placeholder when no key is stored; it is never
  stored or shown. An app from before that fails with `OpenAIError: Missing credentials` on an
  empty key: enter any text (for example `local`; it is stored like a real key, so never a real one).
- **Model**: leave as it is; the server decodes with the model it was started with and ignores the name.

Or import a connection file instead of typing the address, made on the machine the app runs on:

```bash
scripts/write-connection.sh http://<address>:18080/v1 no-sign-in
```

then Settings, API, 「匯入連線設定」, press Apply. The importer accepts this address (a private
`http` address; the form shows its usual plain-http warning, which is true: nothing here is encrypted,
and the only protection is the adapter and the firewall rule). The page says "This server has no
sign-in: enter an API key below if it asks for one": this server does not, so leave the key empty.

From the app version that has #129 (0.3.1 on) the app shows no notice for this server: its `/health`
has no `version` and is not a WhisperNib server's, so it is not taken for an older one. An older app
shows once, in the tray, "The server is older than this app; please update the server."; ignore it,
dictation works and there is no server to update.

If the host cannot decode within about 15 seconds (the app's request timeout, three retries), the
dictation fails with a timeout (measured on a CPU with a large model). A GPU host with the model the
app uses does not come near that; on a CPU host use a small model.

## 7. Client notes (a Linux guest)

- The microphone must be attached to the VM (VMware: VM, Removable Devices, the audio device;
  connect it), or the app records silence.
- The Linux app is a source install today (no package): `README.md` and `docs/dev-setup.md` of the
  release's source zip have the steps.
- Wayland support is not finished (#49): on a guest with a choice, log in to an **X11** session.
- The host's own WhisperNib, if it runs with its local model, loads the same model into the same GPU a
  second time. Close it or turn its local model off if VRAM is short.

## 8. Keep it running at logon (only if the user asks)

Not by default: a server that listens without anyone having started it is something the user should
have chosen. **This block was not run** (it was not tried on the test machine), so run it once, check
that the server listens after `Start-ScheduledTask -TaskName 'WhisperNib sidecar'`, and tell the user
if you could not:

```powershell
$action  = New-ScheduledTaskAction -Execute 'powershell.exe' `
           -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$HOME\wn-sidecar.ps1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
Register-ScheduledTask -TaskName 'WhisperNib sidecar' -Action $action -Trigger $trigger
```

where `wn-sidecar.ps1` is the block of step 3 saved to a file. The adapter must exist at logon, or the
server stops with the bind error below.

## 9. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `couldn't bind to server socket: hostname=… port=…`, exit 1 (measured) | the address is not one of this host's (a DHCP address changed, the adapter is down, a typo). Re-run step 1 |
| the second copy started on a port that is taken does not exit and does not listen (measured) | a copy is already running. Look at `Get-NetTCPConnection -LocalPort 18080` and `Get-Process whisper-server` before starting |
| client: `curl: (28)` timeout, host-side `curl` works | the firewall (step 4): no rule, a Block rule for the program (the dialog was cancelled once), or the rule's `RemoteAddress` is not the client's subnet. Rule narrowed to `LocalSubnet` blocked a client on another subnet (measured) |
| client: connection refused | nothing listens on that address and port: the server is not running, or it was started for another address |
| HTTP 404 on `/v1/audio/transcriptions` | started without `--inference-path` (the default route is `/inference`) |
| HTTP 400 `Invalid request` / `no 'file' field` | the request had no `file` part: a test with the wrong `curl` flags |
| the app: `Missing credentials` | an app from before #129 with an empty API key field: update the app, or enter any text |
| the app: "This server needs an API key" | the address is not this sidecar, but a server that asks for a key; check the Base URL |
| the app: timeout on a long dictation | the host is too slow for that model (step 6) |
| the text is in the wrong language | the app's language setting is empty and `-l auto` guessed; set the language in the app |
| transcript is accurate but a custom term is wrong | hotwords are not read by this server (above): use the initial prompt |

## 10. Undo (host)

```powershell
# the server: Ctrl+C in its window, or whoever listens on the sidecar's address and port ($ip, $port
# as in step 3). Never by program name or path: the WhisperNib app runs its own copy of the same
# whisper-server.exe on 127.0.0.1, and stopping that one breaks the user's local dictation.
Get-NetTCPConnection -State Listen -LocalAddress $ip -LocalPort $port |
  ForEach-Object { Stop-Process -Id $_.OwningProcess }
# the firewall rule (administrator):
Remove-NetFirewallRule -DisplayName 'WhisperNib sidecar'
# the logon task, if one was made:
Unregister-ScheduledTask -TaskName 'WhisperNib sidecar' -Confirm:$false
```

After the rule is removed the client times out again (measured). The app, the models and the
user's app settings are not touched by any of this; the connection file, if one was written, is
the user's to delete (it has no secret in it).

## What was tested, and what was not

Tested, 2026-12-15:

- **Windows** (Windows Server 2022 evaluation, PowerShell 5.1, no GPU, a LAN address on another
  subnet than the client, reached over SSH): the released `WhisperNib-0.3.1-rc.2-portable.zip` (digest checked),
  `ggml-tiny.bin` (SHA-1 checked) and its Silero VAD, unpacked in a new folder; the block of step 3
  started the server on the adapter address, with a path that had a space and Chinese characters in
  it; `/health`, a plain `curl` transcription, a request in the shape of the app (OpenAI Python client,
  the extension fields, the `Systran/faster-whisper-large-v3` model name) and one with a prompt all
  answered correctly from another machine; the firewall rule (program, port, local address, remote
  subnet) was needed, `LocalSubnet` blocked, the rule's removal blocked again; loopback does not
  answer; the bind error; the log has no transcript text.
- **Linux, through the app's own code** (`transcription.transcribe_api`, `server_version`): the same
  flags with `whisper-server` v1.9.6 on a loopback address, CPU, tiny model: the transcription is
  returned. With the app before #129, no key raised `Missing credentials` and the "older server"
  notice appeared. With #129 (measured 2026-12-15, a sandboxed home, no key stored, no
  `OPENAI_API_KEY`): the transcription is returned with no key, `server_version` classifies
  `{"status":"ok"}` as not a WhisperNib server, no notice, nothing stored.

**Not tested:** a VMware (or any) guest reaching the host's VMnet8 address; the GPU (the test machine
has none: Vulkan or CUDA decoding, `-nfa` on Intel, `-dev`); an MSI install (the paths in step 2 come
from `docs/windows-msi.md` and `docs/models.md`); the app's own Linux or Windows UI importing the
file or dictating through the sidecar (the code path was called, the window was not); the Windows
firewall dialog; the hidden start surviving a logoff; the logon task; the hotwords-in-the-prompt
advice; a model larger than tiny.
