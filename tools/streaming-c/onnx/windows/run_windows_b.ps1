# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# #71 ONNX experiment on a Windows machine (Windows B): the same numbers as on Linux, with the
# DirectML, WebGPU and Windows ML execution providers, plus the r6 control through the
# whisper-server.exe the app ships. Windows PowerShell 5.1 or PowerShell 7.
#
# Run from the bundle folder that bundle.py made (tools\, models\, clips\, reference\):
#   powershell -ExecutionPolicy Bypass -File tools\windows\run_windows_b.ps1
#   ... -Steps setup,cpu                  (only some steps)
#   ... -Limit 20                         (fewer clips, for a first try)
# Results go to results\: one .json summary (numbers only) per run, .jsonl rows (with text, keep
# private), .compare.txt (counts only) and .err (the tool's messages).

param(
    [string]$Steps = 'setup,cpu,dml,webgpu,winml,whispercpp',
    [int]$Limit = 0,              # clips per GPU run; 0 = all
    [int]$CpuLimit = 40,          # clips per CPU run (the CPU is slow; 0 = all)
    [string]$Python = 'py -3.12',
    [string]$WhisperServer = "$env:LOCALAPPDATA\Programs\WhisperNib\whisper.cpp\whisper-server.exe"
)
# Continue, not Stop: Windows PowerShell 5.1 turns any stderr line of a native program (pip's
# warnings, onnxruntime's notices) into a terminating error under Stop, which ended the first VM
# run in the middle. Every step checks its own result instead.
$ErrorActionPreference = 'Continue'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Tools = Join-Path $Root 'tools'
$Models = Join-Path $Root 'models'
$Clips = Join-Path $Root 'clips\manifest.jsonl'
$Audio = Join-Path $Root 'clips\wav'
$Ref = Join-Path $Root 'reference'
$Out = Join-Path $Root 'results'
New-Item -ItemType Directory -Force $Out | Out-Null
$todo = $Steps.Split(',') | ForEach-Object { $_.Trim() }

# Exact versions measured on Linux (2026-12-18); change only together with the results doc.
$Venvs = @{
    'webgpu' = @('onnxruntime==1.32.0', 'onnxruntime-ep-webgpu==0.6.0')
    'dml'    = @('onnxruntime-directml==1.24.4')
    # unpinned, pip took MachineLearning 1.8 with Bootstrap 2.3 (a mismatch); both 2.3.0 need the
    # Windows App SDK 2.3 runtime installed (windows-b.md). MachineLearning 2.3.0 itself pins
    # onnxruntime-windowsml 1.25.2 (with 1.30.1 pip reports ResolutionImpossible on a fresh venv).
    'winml'  = @('onnxruntime-windowsml==1.25.2.202605110140',
                 'wasdk-Microsoft.Windows.AI.MachineLearning[all]==2.3.0',
                 'wasdk-Microsoft.Windows.ApplicationModel.DynamicDependency.Bootstrap==2.3.0')
}
$Common = @('numpy==2.5.5', 'tokenizers==0.22.2', 'psutil==7.2.2')

function VenvPy($name) { Join-Path $Root "venv-$name\Scripts\python.exe" }

function Log($msg) { Write-Host "[$(Get-Date -Format HH:mm:ss)] $msg" }

function RunTool($name, [string[]]$toolArgs, $venv) {
    # One run: summary to results\$name.json, messages to results\$name.err; never stops the others.
    $py = VenvPy $venv
    Log "$name"
    $json = Join-Path $Out "$name.json"
    $err = Join-Path $Out "$name.err"
    $p = Start-Process -FilePath $py -ArgumentList $toolArgs -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $json -RedirectStandardError $err
    if ($p.ExitCode -eq 3) { Log "  FELL BACK TO CPU (the EP found no device); not counted; see $err" }
    elseif ($p.ExitCode -ne 0) { Log "  FAILED (exit $($p.ExitCode)); see $err" } else { Log "  ok: $json" }
}

function Bench($name, $venv, $model, $ep, $limit, [string[]]$extra = @()) {
    if (-not (Test-Path (Join-Path $Models "$model\meta.json"))) { Log "$name skipped: models\$model is missing"; return }
    $rows = Join-Path $Out "$name.jsonl"
    $a = @("$Tools\bench.py", '--model', (Join-Path $Models $model), '--clips', $Clips, '--audio', $Audio,
           '--ep', $ep, '--limit', "$limit", '--out', $rows) + $extra
    RunTool $name $a $venv
    if (Test-Path $rows) {
        $kind = if ($model -like 'bc1*') { 'bc1' } else { 'r6' }
        & (VenvPy $venv) "$Tools\check.py" compare (Join-Path $Ref "$kind-torch-cuda.jsonl") $rows |
            Out-File -Encoding utf8 (Join-Path $Out "$name.compare.txt")
    }
}

if ($todo -contains 'setup') {
    Log 'machine'
    $info = [ordered]@{
        os = (Get-CimInstance Win32_OperatingSystem).Caption + ' ' + [Environment]::OSVersion.Version.ToString()
        cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
        ram_gb = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
        gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { "$($_.Name) | driver $($_.DriverVersion)" })
    }
    $info | ConvertTo-Json | Out-File -Encoding utf8 (Join-Path $Out 'machine.json')
    foreach ($v in $Venvs.Keys) {
        $dir = Join-Path $Root "venv-$v"
        if (-not (Test-Path (VenvPy $v))) {
            Log "venv $v"
            $pyCmd = $Python.Split(' ')
            & $pyCmd[0] $pyCmd[1..($pyCmd.Length - 1)] -m venv $dir
        }
        & (VenvPy $v) -m pip install --disable-pip-version-check -q ($Venvs[$v] + $Common)
        if ($LASTEXITCODE -ne 0) { Log "  pip for $v FAILED (that step will be skipped)" }
    }
}

if ($todo -contains 'cpu') {
    Bench 'bc1-cpu' 'webgpu' 'bc1-fp32' 'cpu' $CpuLimit
    Bench 'r6-cpu' 'webgpu' 'r6-fp32' 'cpu' $CpuLimit
}
if ($todo -contains 'dml') {
    Bench 'bc1-dml' 'dml' 'bc1-fp16' 'dml' $Limit
    Bench 'r6-dml' 'dml' 'r6-fp16' 'dml' $Limit
    Bench 'bc1-dml-profile' 'dml' 'bc1-fp16' 'dml' 2 @('--profile', (Join-Path $Out 'prof-dml'))
}
if ($todo -contains 'webgpu') {
    Bench 'bc1-webgpu' 'webgpu' 'bc1-fp16' 'webgpu' $Limit
    Bench 'r6-webgpu' 'webgpu' 'r6-fp16' 'webgpu' $Limit
    Bench 'bc1-webgpu-profile' 'webgpu' 'bc1-fp16' 'webgpu' 2 @('--profile', (Join-Path $Out 'prof-webgpu'))
}
if ($todo -contains 'winml') {
    # Which EPs Windows ML offers here (it may download some), then every GPU/NPU one of them.
    $listFile = Join-Path $Out 'winml-eps.txt'
    $p = Start-Process -FilePath (VenvPy 'winml') -ArgumentList @("$Tools\winml_eps.py") -NoNewWindow -PassThru `
        -RedirectStandardOutput $listFile -RedirectStandardError (Join-Path $Out 'winml-eps.err')
    if (-not $p.WaitForExit(1200000)) {          # an EP download may take minutes, not more than 20
        $p.Kill(); Log 'winml: no answer within 20 minutes; skipped (see results\winml-eps.err)'
    }
    $list = if (Test-Path $listFile) { Get-Content $listFile } else { @() }
    $names = $list | Where-Object { $_ -like 'DEVICE *' -and $_ -notlike '*CPUExecutionProvider*' } |
        ForEach-Object { $_.Split(' ')[1] } | Sort-Object -Unique
    foreach ($n in $names) {
        $tag = $n -replace 'ExecutionProvider', ''
        Bench "bc1-winml-$tag" 'winml' 'bc1-fp16' "device:$n" $Limit @('--winml')
        Bench "r6-winml-$tag" 'winml' 'r6-fp16' "device:$n" $Limit @('--winml')
    }
}
if ($todo -contains 'whispercpp') {
    $ggml = Join-Path $Models 'ggml-whisper-turbo-zhtw-r6-f16.bin'
    if (-not (Test-Path $WhisperServer)) {
        Log "whisper-server.exe not found at $WhisperServer; pass -WhisperServer <path>"
    } else {
        $rows = Join-Path $Out 'r6-whispercpp.jsonl'
        RunTool 'r6-whispercpp' @("$Tools\whispercpp_server.py", '--server', $WhisperServer, '--model', $ggml,
            '--clips', $Clips, '--audio', $Audio, '--limit', "$Limit", '--out', $rows) 'webgpu'
        if (Test-Path $rows) {
            & (VenvPy 'webgpu') "$Tools\check.py" compare (Join-Path $Ref 'r6-torch-cuda.jsonl') $rows |
                Out-File -Encoding utf8 (Join-Path $Out 'r6-whispercpp.compare.txt')
        }
    }
}
Log "done; send back the results folder without the .jsonl files: $Out"
