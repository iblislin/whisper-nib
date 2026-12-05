# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Start the remote whisper-server on gpu-host (GPU1), tunnel it to 127.0.0.1:8080,
# then run WhisperWriter against it. Idempotent: safe to run when already started.
$ErrorActionPreference = 'Stop'
# Python is told to emit UTF-8 below; PowerShell 5.1 decodes native output with the
# console code page (cp950 here), which turned 測試 into 皜祈岫 in the console and log.
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$localPort = 8080

function Test-LocalPort($port) {
    $c = New-Object Net.Sockets.TcpClient
    try { $c.Connect('127.0.0.1', $port); return $true } catch { return $false } finally { $c.Close() }
}

Write-Host 'Starting whisper-server on gpu-host (first start downloads the model)...'
ssh gpu-host 'cd ~/whisper-server && bash serve.sh start'
if ($LASTEXITCODE -ne 0) { throw 'whisper-server failed to start on gpu-host' }
$remotePort = (ssh gpu-host 'cat ~/whisper-server/.port').Trim()
if ($remotePort -notmatch '^\d+$') { throw "could not read the server port (got '$remotePort')" }

# The tunnel is owned by tunnel-watchdog.ps1, which restarts it with throttling when it
# exits; see that file for why. Keep one watchdog, pointed at the current server port.
$watchdog = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match 'tunnel-watchdog\.ps1' }
if ($watchdog -and ($watchdog.CommandLine -notmatch "-RemotePort $remotePort\b")) {
    Write-Host 'Tunnel watchdog points at an old server port; restarting it.'
    $watchdog | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    $watchdog = $null
}
if (-not $watchdog) {
    # A tunnel left over from the pre-watchdog launcher would hold the port and make
    # every watchdog attempt fail ExitOnForwardFailure.
    Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" |
        Where-Object { $_.CommandLine -match "127\.0\.0\.1:${localPort}:127\.0\.0\.1:" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    Start-Sleep -Milliseconds 300
    if (Test-LocalPort $localPort) { throw "local port $localPort is already used by something else" }
    Start-Process powershell -WindowStyle Hidden -ArgumentList @(
        '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "$repo\tunnel-watchdog.ps1",
        '-LocalPort', $localPort, '-RemotePort', $remotePort)
}
foreach ($i in 1..60) { if (Test-LocalPort $localPort) { break }; Start-Sleep -Milliseconds 500 }
if (-not (Test-LocalPort $localPort)) { throw "ssh tunnel did not come up; see $repo\tunnel.log" }
Write-Host "Tunnel ready on 127.0.0.1:$localPort (restarts are logged in tunnel.log)"

Set-Location $repo
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
$log = "$repo\whisperwriter.log"
"=== $(Get-Date -Format s) start ===" | Out-File -Encoding utf8 $log
# Mirror all output to a log so a crash stays readable after this window is closed.
& "$repo\venv\Scripts\python.exe" run.py 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log -Append
"=== $(Get-Date -Format s) run.py exited with code $LASTEXITCODE ===" | Tee-Object -FilePath $log -Append
