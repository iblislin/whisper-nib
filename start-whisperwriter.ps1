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

$tunnel = Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" |
    Where-Object { $_.CommandLine -match "127\.0\.0\.1:${localPort}:127\.0\.0\.1:" }
if ($tunnel -and ($tunnel.CommandLine -notmatch "127\.0\.0\.1:${localPort}:127\.0\.0\.1:${remotePort}\b")) {
    Write-Host 'Existing tunnel points at an old server port; restarting it.'
    $tunnel | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
    $tunnel = $null
}
if (-not $tunnel) {
    if (Test-LocalPort $localPort) { throw "local port $localPort is already used by something else" }
    # -n (stdin from NUL): hypothesis under test. 2026-09-23 this desktop-launched tunnel
    # stalled new connections for 29s/15s/5s while a same-route tunnel started without
    # a console answered in 0.04s; the difference suspected is the hidden console's stdin.
    Start-Process ssh -WindowStyle Hidden -ArgumentList @(
        '-n', '-N', '-L', "127.0.0.1:${localPort}:127.0.0.1:${remotePort}",
        '-o', 'ExitOnForwardFailure=yes', '-o', 'ServerAliveInterval=30', 'gpu-host')
    foreach ($i in 1..30) { if (Test-LocalPort $localPort) { break }; Start-Sleep -Milliseconds 500 }
    if (-not (Test-LocalPort $localPort)) { throw 'ssh tunnel did not come up' }
}
Write-Host "Tunnel ready: 127.0.0.1:$localPort -> gpu-host:$remotePort"

Set-Location $repo
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
$log = "$repo\whisperwriter.log"
"=== $(Get-Date -Format s) start ===" | Out-File -Encoding utf8 $log
# Mirror all output to a log so a crash stays readable after this window is closed.
& "$repo\venv\Scripts\python.exe" run.py 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $log -Append
"=== $(Get-Date -Format s) run.py exited with code $LASTEXITCODE ===" | Tee-Object -FilePath $log -Append
