# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Close the tunnel and stop the remote whisper-server so it stops holding GPU1.
$localPort = 8080
# The watchdog goes first: while it runs, it would restart the tunnel closed below.
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match 'tunnel-watchdog\.ps1' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "stopped tunnel watchdog (pid $($_.ProcessId))" }
Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" |
    Where-Object { $_.CommandLine -match "127\.0\.0\.1:${localPort}:127\.0\.0\.1:" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "closed tunnel (pid $($_.ProcessId))" }
ssh gpu-host 'cd ~/whisper-server && bash serve.sh stop'
