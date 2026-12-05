# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Keep the ssh tunnel to the gpu-host whisper-server alive, restarting it when it
# exits. Started hidden by start-whisperwriter.ps1; killed by stop-whisperwriter.ps1.
#
# Why restart at all: measured 2026-09-23, traffic through a long-lived tunnel stalled
# 15-40 s in either direction while a freshly started tunnel on the same route answered
# in 0.04 s. Aggressive keepalives make a stalled tunnel exit within ~15 s; a new one
# starts clean.
#
# Why the restarts are throttled: every restart is a fresh SSH login to hub and to
# gpu-host, and a tight reconnect loop is indistinguishable from brute force to the
# network's monitoring. So: back off 1 s, 10 s, 60 s, then every 300 s; reset only after
# a tunnel stays up for 5 minutes; and give up after MaxPerHour restarts in any hour.
# Keepalives themselves travel inside the existing connection and are not logins.
param(
    [int]$LocalPort = 8080,
    [Parameter(Mandatory = $true)][int]$RemotePort,
    [int]$MaxPerHour = 12
)

$repo = Split-Path -Parent $MyInvocation.MyCommand.Path
$log = Join-Path $repo 'tunnel.log'
$backoff = @(1, 10, 60, 300)
$stableAfter = 300

function Write-Log($msg) {
    "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg | Out-File -Encoding utf8 -Append $log
}

function Read-RemotePort {
    # Only called after a tunnel failed to come up, in case the server moved ports.
    # Bounded, because ssh.exe has been seen never to exit in some contexts; an
    # unbounded call here would park the watchdog forever and nothing would restart.
    $job = Start-Job { ssh -n -o BatchMode=yes -o ConnectTimeout=10 gpu-host 'cat ~/whisper-server/.port' 2>$null }
    $v = $null
    if (Wait-Job $job -Timeout 20) { $v = Receive-Job $job | Select-Object -First 1 }
    else {
        Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" |
            Where-Object { $_.CommandLine -match 'whisper-server/\.port' } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }
    Remove-Job $job -Force -ErrorAction SilentlyContinue
    if ($v -and "$v".Trim() -match '^\d+$') { return [int]"$v".Trim() }
    return $null
}

Write-Log "watchdog start (pid $PID): 127.0.0.1:$LocalPort -> gpu-host:$RemotePort, max $MaxPerHour restarts/hour"
$step = 0
$restarts = New-Object System.Collections.Generic.List[datetime]
while ($true) {
    $started = Get-Date
    $p = Start-Process ssh -WindowStyle Hidden -PassThru -ArgumentList @(
        '-n', '-N', '-L', "127.0.0.1:${LocalPort}:127.0.0.1:${RemotePort}",
        '-o', 'ExitOnForwardFailure=yes',
        '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=3',
        '-o', 'ConnectTimeout=10', 'gpu-host')
    $p.WaitForExit()
    $lived = ((Get-Date) - $started).TotalSeconds
    Write-Log ("tunnel pid {0} exited with code {1} after {2:N0} s" -f $p.Id, $p.ExitCode, $lived)

    if ($lived -ge $stableAfter) { $step = 0 }
    if ($lived -lt 15) {
        # Never got going: the server may have restarted on another port.
        $np = Read-RemotePort
        if (-not $np) { Write-Log "tunnel died within 15 s and the server port could not be re-read; keeping $RemotePort" }
        elseif ($np -ne $RemotePort) { Write-Log "server port changed $RemotePort -> $np"; $RemotePort = $np }
    }

    $now = Get-Date
    $restarts.RemoveAll({ param($t) ($now - $t).TotalMinutes -ge 60 }) | Out-Null
    if ($restarts.Count -ge $MaxPerHour) {
        Write-Log "giving up: $MaxPerHour restarts within the last hour. Restart WhisperWriter by hand once the network is fine."
        break
    }
    $wait = $backoff[[math]::Min($step, $backoff.Count - 1)]
    Write-Log "restarting in $wait s (restart $($restarts.Count + 1) of at most $MaxPerHour this hour)"
    Start-Sleep -Seconds $wait
    $restarts.Add((Get-Date))
    $step++
}
Write-Log "watchdog exit (pid $PID)"
