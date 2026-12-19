# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The measurement of issue #159: which windows in front keep right Ctrl from a low-level keyboard
# hook. Run from an ELEVATED PowerShell on a test machine where the same user is logged on with an
# unlocked desktop; every process is started in that desktop session by a scheduled task, at the
# integrity level the case needs (RunLevel Limited = medium, Highest = high). Copy hookprobe.py to
# $HOME\nib159 first; afterwards run analyse.py on the *.log files of that folder.
#
# Keys are injected (SendInput). The injector of the elevated cases is itself elevated, because
# Windows drops input a lower-integrity process injects into a higher-integrity window before any
# hook sees it (case i5), which would say nothing about a real key.
param([string]$Python = "$env:LOCALAPPDATA\Programs\Python\Python312\pythonw.exe")
$ProgressPreference = 'SilentlyContinue'
$w = "$HOME\nib159"; $hp = "`"$w\hookprobe.py`""
function T($m) { "$(Get-Date -f HH:mm:ss) $m" }
function Start-In($name, $exe, $arg, $rl) {
    $a = if ($arg) { New-ScheduledTaskAction -Execute $exe -Argument $arg } else { New-ScheduledTaskAction -Execute $exe }
    $p = New-ScheduledTaskPrincipal -UserId (whoami) -LogonType Interactive -RunLevel $rl
    $s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances Parallel
    Register-ScheduledTask -TaskName "nib159-$name" -Action $a -Principal $p -Settings $s -Force | Out-Null
    Start-ScheduledTask "nib159-$name"
}
function Clean { Get-ScheduledTask 'nib159-*' -EA 0 | ForEach-Object { Unregister-ScheduledTask $_.TaskName -Confirm:$false } }
function P($n, $rl, $cmd, $stop = 'stop') { Start-In $n $Python "$hp $cmd --out `"$w\$n.log`" --tag $n --stop `"$w\$stop`"" $rl }
# bring the target up from an elevated process (that works whatever is in front), then inject
function Inj($n, $rl, $target) { P "front_$n" Highest "inject $target --n 0"; Start-Sleep 2; P $n $rl "inject $target --n 3"; Start-Sleep 4 }

Clean; Remove-Item "$w\*.log", "$w\stop*" -EA 0
P hookM Limited 'hook'; P hookH Highest 'hook'; Start-Sleep 3
P tgtM Limited 'target --title nib159-plain'; P tgtH Highest 'target --title nib159-admin'
P swM Limited 'target --title nib159-swallow --swallow'
$before = @(Get-Process notepad -EA 0).Id
Start-In notepadH "$env:WINDIR\System32\notepad.exe" '' Highest; Start-Sleep 4
$np = @(Get-Process notepad -EA 0 | Where-Object { $_.Id -notin $before }); T "elevated notepad: $($np.Id -join ',')"
Inj i1_plain_M Limited '--title nib159-plain'; P p1 Limited 'probe'; Start-Sleep 1
Inj i2_plain_H Highest '--title nib159-plain'
Inj i3_notepad_H Highest '--cls Notepad'; P p3 Limited 'probe'; Start-Sleep 1
Inj i4_admin_H Highest '--title nib159-admin'; P p4 Limited 'probe'; Start-Sleep 1
Inj i5_notepad_M Limited '--cls Notepad'
Inj i6_swallow_M Limited '--title nib159-swallow'
P eater Limited 'hook --eat' 'stop-eater'; Start-Sleep 2
Inj i7_plain_M_eater Limited '--title nib159-plain'
P hookM2 Limited 'hook'; Start-Sleep 2
Inj i8_plain_M_eater_then_hookM2 Limited '--title nib159-plain'
New-Item "$w\stop-eater" | Out-Null; Start-Sleep 2
Inj i9_plain_M_eater_gone Limited '--title nib159-plain'
New-Item "$w\stop" | Out-Null; Start-Sleep 2
$np | Stop-Process -EA 0
Clean
