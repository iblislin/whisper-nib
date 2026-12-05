# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Build whisper.cpp (pinned tag) with the Vulkan backend for the Windows MSI.
#
#   pwsh packaging/windows/build-whispercpp.ps1 -Out wcpp-out
#
# Needs the Vulkan SDK (VULKAN_SDK set, glslc on it), Visual Studio 2022 with the C++
# tools, git and cmake: what the windows-2022 runner has plus the Vulkan SDK action.
#
# Backends are built as loadable modules (GGML_BACKEND_DL) with every CPU variant
# (GGML_CPU_ALL_VARIANTS), as whisper.cpp's own Windows x64 release does:
#   - whisper-server calls ggml_backend_load_all() and picks the best CPU variant for the
#     machine it runs on, so the build machine's CPU features never leak into the binary;
#   - ggml-vulkan.dll is loaded at run time, so a PC without a Vulkan driver
#     (vulkan-1.dll) still runs on the CPU instead of failing to start.
#
# Output (-Out): whisper-server.exe, whisper.dll, ggml*.dll, the MSVC runtime DLLs
# (app-local, since the target PC may lack the VC++ redistributable), LICENSE, and
# samples/jfk.wav for the smoke test.
#
# Any change to this file changes the cache key of the build in windows-msi.yml.
param(
    [Parameter(Mandatory = $true)] [string] $Out,
    [string] $Tag = $env:WHISPER_CPP_TAG,
    [string] $Sha = $env:WHISPER_CPP_SHA,
    [string] $SpirvTag = $env:SPIRV_HEADERS_TAG
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

function Step($msg) { Write-Host "==> $msg" }

$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)

$work = Join-Path $env:RUNNER_TEMP 'wcpp'
if (Test-Path $work) { Remove-Item -Recurse -Force $work }
New-Item -ItemType Directory -Force -Path $work | Out-Null
$src = Join-Path $work 'whisper.cpp'
$build = Join-Path $src 'build'

Step "whisper.cpp $Tag"
git -c advice.detachedHead=false clone --depth 1 --branch $Tag https://github.com/ggml-org/whisper.cpp $src
$head = (git -C $src rev-parse HEAD).Trim()
if ($head -ne $Sha) { throw "whisper.cpp $Tag is $head, expected $Sha" }

# ggml-vulkan does find_package(SPIRV-Headers CONFIG REQUIRED). The headers are taken from
# the Khronos tag matching the SDK instead of relying on the SDK's packaging of them.
Step "SPIRV-Headers $SpirvTag"
$spirvSrc = Join-Path $work 'spirv-headers'
$spirvPrefix = Join-Path $work 'spirv-install'
git -c advice.detachedHead=false clone --depth 1 --branch $SpirvTag https://github.com/KhronosGroup/SPIRV-Headers $spirvSrc
cmake -S $spirvSrc -B (Join-Path $work 'spirv-build') -DSPIRV_HEADERS_ENABLE_TESTS=OFF
cmake --install (Join-Path $work 'spirv-build') --config Release --prefix $spirvPrefix

Step 'configure'
cmake -S $src -B $build -A x64 `
    -DCMAKE_BUILD_TYPE=Release `
    -DBUILD_SHARED_LIBS=ON `
    -DGGML_NATIVE=OFF `
    -DGGML_BACKEND_DL=ON `
    -DGGML_CPU_ALL_VARIANTS=ON `
    -DGGML_VULKAN=ON `
    -DWHISPER_BUILD_TESTS=OFF `
    -DWHISPER_SDL2=OFF `
    "-DCMAKE_PREFIX_PATH=$spirvPrefix"

Step 'build'
cmake --build $build --config Release -j $env:NUMBER_OF_PROCESSORS

$bin = Join-Path $build 'bin\Release'
Step "collect from $bin"
if (Test-Path $Out) { Remove-Item -Recurse -Force $Out }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
Copy-Item (Join-Path $bin 'whisper-server.exe') $Out
Copy-Item (Join-Path $bin '*.dll') $Out
Copy-Item (Join-Path $src 'LICENSE') (Join-Path $Out 'LICENSE')
New-Item -ItemType Directory -Force -Path (Join-Path $Out 'samples') | Out-Null
Copy-Item (Join-Path $src 'samples\jfk.wav') (Join-Path $Out 'samples\jfk.wav')

# App-local MSVC runtime (permitted by the VC++ redistributable terms).
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath).Trim()
$redist = Get-ChildItem (Join-Path $vs 'VC\Redist\MSVC') -Directory |
    Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (-not $redist) { throw "no VC redist folder under $vs" }
foreach ($pattern in 'Microsoft.VC*.CRT', 'Microsoft.VC*.OpenMP') {
    $dir = Get-ChildItem (Join-Path $redist.FullName 'x64') -Directory -Filter $pattern | Select-Object -First 1
    if (-not $dir) { throw "no $pattern under $($redist.FullName)\x64" }
    Copy-Item (Join-Path $dir.FullName '*.dll') $Out
    Write-Host "runtime from $($dir.FullName)"
}

# Every DLL a shipped binary imports must be shipped, or be a Windows system DLL. The
# runner has the VC++ runtime in System32, so those are required to be app-local
# explicitly: a target PC may not. vulkan-1.dll comes with the GPU driver and is only
# imported by ggml-vulkan.dll, which is loaded at run time if at all.
Step 'dependency check'
$dumpbin = Get-ChildItem (Join-Path $vs 'VC\Tools\MSVC\*\bin\Hostx64\x64\dumpbin.exe') | Select-Object -First 1
$shipped = @{}
Get-ChildItem $Out -File | ForEach-Object { $shipped[$_.Name.ToLower()] = $true }
$problems = @()
foreach ($f in Get-ChildItem $Out -File -Include *.exe, *.dll -Recurse) {
    $deps = & $dumpbin.FullName /nologo /dependents $f.FullName |
        Where-Object { $_ -match '^\s+\S+\.dll\s*$' } | ForEach-Object { $_.Trim().ToLower() }
    Write-Host ("{0}: {1}" -f $f.Name, ($deps -join ', '))
    foreach ($d in $deps) {
        if ($shipped.ContainsKey($d)) { continue }
        if ($d -like 'api-ms-win-*' -or $d -like 'ext-ms-*') { continue }
        if ($d -eq 'vulkan-1.dll') { continue }
        if ($d -match '^(msvcp|vcruntime|vcomp|concrt)\d') { $problems += "$($f.Name) -> $d (runtime not app-local)"; continue }
        if (Test-Path (Join-Path $env:SystemRoot "System32\$d")) { continue }
        $problems += "$($f.Name) -> $d"
    }
}
if ($problems.Count -gt 0) { throw ("unresolved imports:`n" + ($problems -join "`n")) }

Get-ChildItem $Out -Recurse -File | Sort-Object Length -Descending |
    ForEach-Object { '{0,12:N0}  {1}' -f $_.Length, $_.FullName.Substring($Out.Length) }
