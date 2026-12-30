# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Build the fork of whisper.cpp (the pinned tag plus packaging/whisper.cpp/patches, #168, #208)
# with the Vulkan backend for the Windows MSI.
#
#   pwsh packaging/windows/build-whispercpp.ps1 -Out wcpp-out [-TestPrograms]
#
# The patch series is applied with `git am` on the pinned commit, and the resulting tree must be
# WHISPER_CPP_PATCHED_TREE (windows-msi.yml, equal to packaging/linux/pins.env): a changed,
# missing or reordered patch stops the build. The fork's server is the one that ships. The
# test programs the patches add (whisper-stream-encode, whisper-stream-decode: the `--api-test`
# runs before a release) do not call ggml_backend_load_all(), so with -TestPrograms they get a
# second build whose backends are linked in (GGML_BACKEND_DL=OFF), and land in <Out>\test-programs
# with their own DLLs. Without the switch nothing of them is collected, and `ci.py stage` leaves
# them out of the MSI either way.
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
# GGML_LLAMAFILE is off in whisper.cpp and on in llama.cpp; q8_0 on the processor needs it (patch 0041, #366).
#
# Output (-Out): whisper-server.exe, whisper.dll, ggml*.dll, the MSVC runtime DLLs
# (app-local, since the target PC may lack the VC++ redistributable), LICENSE, samples/jfk.wav
# for the smoke test, and whisper.cpp-fork.txt (the tag, the tree and the patch names, which
# `ci.py stage` checks so that a cached build of the stock server can never be staged).
#
#   pwsh packaging/windows/build-whispercpp.ps1 -NameTools
#
# builds nothing: it prints the versions of the runner's own tools that go into the result (the
# compiler, the runtime DLLs, the Windows SDKs, cmake), for the cache key of windows-msi.yml (#539).
#
# Any change to this file changes that key too, and so does each parameter that comes from the
# environment (tests/test_windows_engine_cache.py).
param(
    [string] $Out,
    [switch] $NameTools,
    [string] $Tag = $env:WHISPER_CPP_TAG,
    [string] $Sha = $env:WHISPER_CPP_SHA,
    [string] $SpirvTag = $env:SPIRV_HEADERS_TAG,
    [string] $PatchedTree = $env:WHISPER_CPP_PATCHED_TREE,
    [switch] $TestPrograms
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

function Step($msg) { Write-Host "==> $msg" }

# The runner's tools, found in one place: -NameTools has to name what the build then uses.
$kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10'
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath).Trim()
$redist = Get-ChildItem (Join-Path $vs 'VC\Redist\MSVC') -Directory |
    Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
    Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1
if (-not $redist) { throw "no VC redist folder under $vs" }
$mt = Get-ChildItem (Join-Path $kits 'bin\*\x64\mt.exe') -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
if (-not $mt) { throw 'mt.exe (Windows SDK) not found' }

if ($NameTools) {
    # the toolset that cmake's Visual Studio generator takes, and every SDK that it can choose from
    $msvc = (Get-Content -Raw (Join-Path $vs 'VC\Auxiliary\Build\Microsoft.VCToolsVersion.default.txt')).Trim()
    $sdks = @(Get-ChildItem (Join-Path $kits 'Include') -Directory | ForEach-Object { $_.Name } | Sort-Object)
    $cmake = "$(@(cmake --version)[0])".Trim()
    if (-not $msvc -or $sdks.Count -eq 0 -or -not $cmake) { throw 'the compiler, the SDK or cmake has no version' }
    "msvc $msvc; redist $($redist.Name); sdk $($sdks -join ' '); mt $($mt.FullName); $cmake"
    return
}
if (-not $Out) { throw '-Out is missing: the folder for the build' }

$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)

$work = Join-Path $env:RUNNER_TEMP 'wcpp'
if (Test-Path $work) { Remove-Item -Recurse -Force $work }
New-Item -ItemType Directory -Force -Path $work | Out-Null
$src = Join-Path $work 'whisper.cpp'
$build = Join-Path $src 'build'

Step "whisper.cpp $Tag"
# core.autocrlf=false: the runner's git would check the sources out with CRLF, and the patches
# (LF, .gitattributes) would no longer apply
git -c advice.detachedHead=false -c core.autocrlf=false clone --depth 1 --branch $Tag https://github.com/ggml-org/whisper.cpp $src
$head = (git -C $src rev-parse HEAD).Trim()
if ($head -ne $Sha) { throw "whisper.cpp $Tag is $head, expected $Sha" }

$patchDir = Join-Path $PSScriptRoot '..\whisper.cpp\patches'
$patches = @(Get-ChildItem $patchDir -Filter '0*.patch' | Sort-Object Name)
Step "the fork's patch series ($($patches.Count) patches)"
if ($patches.Count -eq 0) { throw "no patches in $patchDir" }
if (-not $PatchedTree) { throw 'WHISPER_CPP_PATCHED_TREE is not set' }
git -C $src -c user.name=whispernib-build -c user.email=build@invalid -c core.autocrlf=false am --quiet ($patches | ForEach-Object { $_.FullName })
$tree = (git -C $src rev-parse 'HEAD^{tree}').Trim()
if ($tree -ne $PatchedTree) {
    throw "the patched whisper.cpp tree is $tree, WHISPER_CPP_PATCHED_TREE says ${PatchedTree}: change it in windows-msi.yml, packaging/linux/pins.env and the patches' README together"
}
Write-Host "patched tree $tree"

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
    -DGGML_LLAMAFILE=ON `
    -DGGML_VULKAN=ON `
    -DWHISPER_BUILD_TESTS=OFF `
    -DWHISPER_SDL2=OFF `
    "-DCMAKE_PREFIX_PATH=$spirvPrefix"

Step 'build'
cmake --build $build --config Release -j $env:NUMBER_OF_PROCESSORS

$bin = Join-Path $build 'bin\Release'

# #79: whisper.cpp reads -m / -vm from its narrow argv through the ANSI code page, so a model
# path with Chinese characters is mangled and the load aborts (0xC0000409). An application
# manifest with activeCodePage UTF-8 (Windows 10 1903+) makes that code page UTF-8, and the full
# path then works as it is. mt.exe comes with the Windows SDK, which the runner has. It merges
# with the manifest the linker already embedded; an exe with none gets ours as its first.
Step 'embed the UTF-8 code page manifest in whisper-server.exe'
$manifest = Join-Path $PSScriptRoot 'whisper-server.manifest'
$server = Join-Path $bin 'whisper-server.exe'
try {
    & $mt.FullName -nologo -manifest $manifest "-inputresource:$server;#1" "-outputresource:$server;#1"
} catch {
    Write-Host "no manifest to merge with ($_); embedding ours alone"
    & $mt.FullName -nologo -manifest $manifest "-outputresource:$server;#1"
}
$readBack = Join-Path $work 'whisper-server.read-back.manifest'
& $mt.FullName -nologo "-inputresource:$server;#1" "-out:$readBack"
if ((Get-Content -Raw $readBack) -notmatch '(?i)<activeCodePage[^>]*>\s*UTF-8\s*</activeCodePage>') {
    throw 'whisper-server.exe has no activeCodePage UTF-8 manifest after mt.exe'
}
Write-Host 'whisper-server.exe carries activeCodePage UTF-8'

Step "collect from $bin"
if (Test-Path $Out) { Remove-Item -Recurse -Force $Out }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
Copy-Item (Join-Path $bin 'whisper-server.exe') $Out
Copy-Item (Join-Path $bin '*.dll') $Out
$testDir = Join-Path $Out 'test-programs'
if ($TestPrograms) {
    Step 'test programs (backends linked in)'
    $testBuild = Join-Path $src 'build-test'
    cmake -S $src -B $testBuild -A x64 `
        -DCMAKE_BUILD_TYPE=Release `
        -DBUILD_SHARED_LIBS=ON `
        -DGGML_NATIVE=OFF `
        -DGGML_VULKAN=ON `
        -DWHISPER_BUILD_TESTS=OFF `
        -DWHISPER_SDL2=OFF `
        "-DCMAKE_PREFIX_PATH=$spirvPrefix"
    cmake --build $testBuild --config Release -j $env:NUMBER_OF_PROCESSORS --target whisper-stream-encode whisper-stream-decode
    New-Item -ItemType Directory -Force -Path $testDir | Out-Null
    $testBin = Join-Path $testBuild 'bin\Release'
    Copy-Item (Join-Path $testBin 'whisper-stream-encode.exe') $testDir
    Copy-Item (Join-Path $testBin 'whisper-stream-decode.exe') $testDir
    Copy-Item (Join-Path $testBin '*.dll') $testDir
}
Copy-Item (Join-Path $src 'LICENSE') (Join-Path $Out 'LICENSE')
# what `ci.py stage` reads: one line per fact, the patch lines in the order they were applied
$forkLines = @("whisper.cpp $Tag $Sha", "tree: $tree") + ($patches | ForEach-Object { "patch: $($_.Name)" })
[System.IO.File]::WriteAllText((Join-Path $Out 'whisper.cpp-fork.txt'), (($forkLines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
New-Item -ItemType Directory -Force -Path (Join-Path $Out 'samples') | Out-Null
Copy-Item (Join-Path $src 'samples\jfk.wav') (Join-Path $Out 'samples\jfk.wav')

# App-local MSVC runtime (permitted by the VC++ redistributable terms).
foreach ($pattern in 'Microsoft.VC*.CRT', 'Microsoft.VC*.OpenMP') {
    $dir = Get-ChildItem (Join-Path $redist.FullName 'x64') -Directory -Filter $pattern | Select-Object -First 1
    if (-not $dir) { throw "no $pattern under $($redist.FullName)\x64" }
    Copy-Item (Join-Path $dir.FullName '*.dll') $Out
    if ($TestPrograms) { Copy-Item (Join-Path $dir.FullName '*.dll') $testDir }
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
if ($TestPrograms) { Get-ChildItem $testDir -File | ForEach-Object { $shipped[$_.Name.ToLower()] = $true } }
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
