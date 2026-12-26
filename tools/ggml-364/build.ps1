# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# build.ps1 -Arm old|new -Out DIR -Llama COMMIT: whisper-server for the comparison of #364, on GitHub's Windows. "old" is
# what the MSI carries; "new" has the ggml of a newer llama.cpp under the same whisper.cpp and patches. Both have the
# clocks of #363 and lines about shaders and attention: for measuring only.
param(
    [Parameter(Mandatory = $true)] [ValidateSet('old', 'new')] [string] $Arm,
    [Parameter(Mandatory = $true)] [string] $Out,
    [Parameter(Mandatory = $true)] [string] $Llama
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$work = 'C:\w'      # short: the shader compiler's sources have long paths
New-Item -ItemType Directory -Force $work | Out-Null
$src = "$work\s"
$build = "$work\b"
$git = '-c', 'user.name=build', '-c', 'user.email=build@invalid', '-c', 'core.autocrlf=false', '-c', 'core.longpaths=true', '-c', 'advice.detachedHead=false'

git @git clone -q --depth 1 --branch $env:WHISPER_CPP_TAG https://github.com/ggml-org/whisper.cpp $src
$patches = Get-ChildItem "$repo\packaging\whisper.cpp\patches\0*.patch" | Sort-Object Name | ForEach-Object { $_.FullName }
git -C $src @git am -q $patches
$tree = (git -C $src rev-parse 'HEAD^{tree}').Trim()
if ($tree -ne $env:WHISPER_CPP_PATCHED_TREE) { throw "the patched tree is $tree" }
if ($Arm -eq 'new') {
    git @git init -q "$work\l"
    git -C "$work\l" @git fetch -q --depth 1 https://github.com/ggml-org/llama.cpp $Llama
    git -C "$work\l" @git checkout -q FETCH_HEAD -- ggml
    Remove-Item -Recurse -Force "$src\ggml"
    Move-Item "$work\l\ggml" "$src\ggml"
}
# the runner checked the patch out with CRLF, the sources have LF
$clocks = "$work\clocks.patch"
[IO.File]::WriteAllText($clocks, [IO.File]::ReadAllText("$PSScriptRoot\clocks.patch").Replace("`r`n", "`n"))
git -C $src @git apply $clocks
python "$PSScriptRoot\measure.py" $src

git @git clone -q --depth 1 --branch $env:SPIRV_HEADERS_TAG https://github.com/KhronosGroup/SPIRV-Headers "$work\h"
cmake -S "$work\h" -B "$work\hb" -DSPIRV_HEADERS_ENABLE_TESTS=OFF
cmake --install "$work\hb" --config Release --prefix "$work\hi"
# the options of packaging/windows/build-whispercpp.ps1
cmake -S $src -B $build -A x64 `
    -DCMAKE_BUILD_TYPE=Release `
    -DBUILD_SHARED_LIBS=ON `
    -DGGML_NATIVE=OFF `
    -DGGML_BACKEND_DL=ON `
    -DGGML_CPU_ALL_VARIANTS=ON `
    -DGGML_VULKAN=ON `
    -DWHISPER_BUILD_TESTS=OFF `
    -DWHISPER_SDL2=OFF `
    "-DCMAKE_PREFIX_PATH=$work\hi"
# the clocks include <cmath> before whisper.cpp asks for M_PI
$env:CL = '/D_USE_MATH_DEFINES'
$clock = [Diagnostics.Stopwatch]::StartNew()
cmake --build $build --config Release -j $env:NUMBER_OF_PROCESSORS
Write-Host "BUILD $Arm took $([int] $clock.Elapsed.TotalSeconds) s"

New-Item -ItemType Directory -Force $Out | Out-Null
Copy-Item "$build\bin\Release\whisper-server.exe", "$build\bin\Release\*.dll", "$src\LICENSE" $Out
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = (& $vswhere -latest -products * -property installationPath).Trim()
$redist = Get-ChildItem "$vs\VC\Redist\MSVC" -Directory | Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } |
    Sort-Object { [version] $_.Name } -Descending | Select-Object -First 1
foreach ($pattern in 'Microsoft.VC*.CRT', 'Microsoft.VC*.OpenMP') {
    Copy-Item "$($redist.FullName)\x64\$pattern\*.dll" $Out
}
Get-ChildItem $Out | Format-Table Name, Length

# it starts and hears, on the processor (the runner has no graphics card)
$model = "$work\base.bin"
curl.exe -sSfL -o $model https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin
$full = (Resolve-Path $Out).Path
$server = Start-Process "$full\whisper-server.exe" "-m $model -ng --port 8099" -PassThru -WorkingDirectory $full `
    -RedirectStandardError "$work\e.txt" -RedirectStandardOutput "$work\o.txt"
try {
    foreach ($i in 1..60) {
        Start-Sleep 1
        try { if ((Invoke-WebRequest http://127.0.0.1:8099/health -UseBasicParsing).StatusCode -eq 200) { break } } catch { }
    }
    $said = curl.exe -sSf -F "file=@$src\samples\jfk.wav" -F response_format=text -F language=en http://127.0.0.1:8099/inference
    Write-Host "jfk: $said"
    if ("$said" -notmatch 'country') { throw 'the server does not hear the sample' }
    if (-not (Select-String -Path "$work\e.txt" -SimpleMatch 'wn-clock: {' -Quiet)) { throw 'the clocks are missing' }
} finally {
    Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
    Get-Content "$work\e.txt" -Tail 30
}
