# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Exercises the helper without any sound: bad arguments, a process that does not exist or is another
# one, stdin closing, stdout closing, the target exiting, --seconds, the list. It needs no sound device,
# plays nothing and opens no window, so it is safe on a machine nobody is sitting at.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File error-paths.ps1 -Exe .\app-audio-helper.exe
#
# Every case prints one line, "PASS", "FAIL" or "SKIP" with the reason, then the helper's stderr lines.
# With the Windows Audio service stopped the cases that capture are SKIP; -NeedAudio makes that a failure.
param([Parameter(Mandatory = $true)][string]$Exe, [string]$Version = '', [switch]$NeedAudio)

$ErrorActionPreference = 'Stop'
$Exe = (Resolve-Path $Exe).Path
$script:failed = 0
$script:skipped = 0

function Start-Helper([string[]]$ArgList) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Exe
    $psi.Arguments = ($ArgList -join ' ')
    $psi.UseShellExecute = $false
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = New-Object System.Text.UTF8Encoding $false
    $psi.CreateNoWindow = $true
    return [System.Diagnostics.Process]::Start($psi)
}

function Read-Lines($p) { $p.StandardError.ReadToEnd().Trim() }

function Report([string]$Name, [bool]$Ok, [string]$Detail, [string]$Stderr) {
    if (-not $Ok) { $script:failed++ }
    $verdict = if ($Ok) { 'PASS' } else { 'FAIL' }
    Write-Output "$verdict  $Name  ($Detail)"
    foreach ($l in ($Stderr -split "`r?`n")) { if ($l) { Write-Output "      stderr: $l" } }
}

function Skip([string]$Name) {
    $script:skipped++
    Write-Output "SKIP  $Name  (the Windows Audio service is not running)"
}

# Runs to its end: (exit code, stdout, stderr)
function Invoke-Helper([string[]]$ArgList) {
    $p = Start-Helper $ArgList
    $out = $p.StandardOutput.ReadToEnd().Trim()
    $err = Read-Lines $p
    $p.WaitForExit()
    return $p.ExitCode, $out, $err
}

# Waits for the end of a helper that has to stop by itself: (exited, stderr)
function Wait-Helper($p, [int]$Milliseconds = 5000) {
    if ($p.WaitForExit($Milliseconds)) { return $true, (Read-Lines $p) }
    $p.Kill()
    return $false, ''
}

# --- without a stream ------------------------------------------------------------------------

foreach ($bad in @(@('--pid', 'abc'), @('--pid', $PID, '--no-tree'), @('--watch'))) {
    $code, $out, $err = Invoke-Helper $bad
    Report "usage error exits 2: $bad" (($code -eq 2) -and ($err -match '"code":"usage"')) "exit $code" $err
}

$code, $out, $err = Invoke-Helper @('--pid', '4000000', '--seconds', '3')
Report 'no such process exits 4' (($code -eq 4) -and ($err -match 'no_such_process')) "exit $code" $err

$began = (Get-Process -Id $PID).StartTime.ToFileTimeUtc()
$code, $out, $err = Invoke-Helper @('--pid', $PID, '--started', ($began - 10000000), '--seconds', '1')
Report 'another process with this id exits 4' (($code -eq 4) -and ($err -match 'another_process')) "exit $code" $err

$info = (Get-Item $Exe).VersionInfo
$code, $out, $err = Invoke-Helper @('--version')
$same = ($out -eq "app-audio-helper $($info.ProductVersion)") -and (($Version -eq '') -or ($info.ProductVersion -eq $Version))
Report 'the version and the names of the exe' ($same -and ($info.ProductName -eq 'WhisperNib') -and $info.CompanyName) "$out; $($info.ProductName), $($info.FileDescription), $($info.CompanyName)" $err

$code, $out, $err = Invoke-Helper @('--probe')
$probe = $out | ConvertFrom-Json
Report '--probe prints one JSON line' (($code -in 0, 3) -and ($probe.supported -eq ($code -eq 0))) "exit ${code}: $out" $err
$audio = $probe.hint -ne 'audio_service_not_running'

# --- the list --------------------------------------------------------------------------------

$code, $out, $err = Invoke-Helper @('--list', '--without', $PID)
if ($audio) {
    $list = $out | ConvertFrom-Json
    Report '--list prints one JSON line, exit 0' (($code -eq 0) -and ($null -ne $list.programs)) "exit $code, $(@($list.programs).Count) program(s)" $err
} else {
    # an empty list would say that no program plays
    Report '--list without the audio service says so and gives no list' (($code -eq 1) -and ($out -eq '') -and ($err -match 'hresult')) "exit $code" $err
}

$p = Start-Helper @('--list', '--watch')
$reading = $p.StandardOutput.ReadToEndAsync()
Start-Sleep -Milliseconds 2600
$alive = -not $p.HasExited
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$p.StandardInput.Close()
$exited, $err = Wait-Helper $p
$sw.Stop()
$lines = @($reading.Result -split "`r?`n" | Where-Object { $_ })
$wanted = if ($audio) { ($lines.Count -ge 2) -and ($lines.Count -le 4) } else { ($lines.Count -eq 0) -and (@($err -split "`n").Count -eq 1) }
Report '--list --watch goes on until stdin closes' ($alive -and $exited -and ($p.ExitCode -eq 0) -and $wanted) "alive=$alive exited=$exited after $($sw.ElapsedMilliseconds) ms, exit $($p.ExitCode), $($lines.Count) line(s) in 2.6 s" $err

if ($audio) {
    $p = Start-Helper @('--list', '--watch')
    $null = $p.StandardOutput.ReadLine()
    $p.StandardOutput.Close()
    $exited, $err = Wait-Helper $p
    Report '--list --watch ends when nobody reads' ($exited -and ($p.ExitCode -eq 0)) "exited=$exited exit $($p.ExitCode)" $err
} else { Skip '--list --watch ends when nobody reads' }

# --- a stream --------------------------------------------------------------------------------

$names = '--seconds 3 gives 3 s of sound, 192000 bytes each', 'stdin closing stops the helper, exit 0',
    'stdout closing stops the helper, exit 0', 'the target exiting stops the helper, exit 10'
if (-not $audio) {
    $names | ForEach-Object { Skip $_ }
} else {
    $tmp = Join-Path $env:TEMP "app-audio-$PID.pcm"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $code, $out, $err = Invoke-Helper @('--pid', $PID, '--started', $began, '--seconds', '3', '--out', "`"$tmp`"")
    $sw.Stop()
    $len = (Get-Item $tmp).Length
    Remove-Item $tmp
    $okLen = ($len -ge 540000) -and ($len -le 612000) -and ($len % 4 -eq 0)
    $said = $err -match '"event":"started","rate":48000,"channels":2,"bits":16'
    Report $names[0] (($code -eq 0) -and $okLen -and $said) "exit $code, $len bytes, $([int]$sw.ElapsedMilliseconds) ms" $err

    $p = Start-Helper @('--pid', $PID)
    $drain = $p.StandardOutput.BaseStream.CopyToAsync([System.IO.Stream]::Null)
    Start-Sleep -Milliseconds 700
    $p.StandardInput.Close()
    $exited, $err = Wait-Helper $p
    Report $names[1] ($exited -and ($p.ExitCode -eq 0) -and ($err -match 'stdin_closed')) "exited=$exited exit $($p.ExitCode)" $err

    $p = Start-Helper @('--pid', $PID)
    $buf = New-Object byte[] 19200
    $got = $p.StandardOutput.BaseStream.Read($buf, 0, $buf.Length)
    $p.StandardOutput.Close()
    $exited, $err = Wait-Helper $p
    Report $names[2] ($exited -and ($p.ExitCode -eq 0) -and ($err -match 'stdout_closed')) "read $got bytes first, exited=$exited exit $($p.ExitCode)" $err

    $target = Start-Process -FilePath ping.exe -ArgumentList '-n', '4', '127.0.0.1' -PassThru -WindowStyle Hidden
    $p = Start-Helper @('--pid', $target.Id)
    $drain = $p.StandardOutput.BaseStream.CopyToAsync([System.IO.Stream]::Null)
    $exited, $err = Wait-Helper $p 15000
    Report $names[3] ($exited -and ($p.ExitCode -eq 10) -and ($err -match 'target_exited')) "exited=$exited exit $($p.ExitCode)" $err
    if (-not $target.HasExited) { $target.Kill() }
}

if ($script:skipped -gt 0) { Write-Output "SKIPPED: $($script:skipped)" }
if (($script:failed -gt 0) -or ($NeedAudio -and ($script:skipped -gt 0))) { Write-Output "FAILED: $($script:failed)"; exit 1 }
Write-Output $(if ($script:skipped -gt 0) { 'PASSED, WITHOUT A STREAM' } else { 'ALL PASSED' })
