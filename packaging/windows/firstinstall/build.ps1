# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Build the custom action DLL with the first install's two pages (#139, FirstInstallPages.c):
# MSVC of the installed Visual Studio, static runtime (/MT), the app's icon from assets/.
#   ./packaging/windows/firstinstall/build.ps1 -Out build/firstinstall
param([Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true

$here = $PSScriptRoot
$assets = (Resolve-Path (Join-Path $here '..\..\..\assets')).Path
New-Item -ItemType Directory -Force $Out | Out-Null
$Out = (Resolve-Path $Out).Path
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = (& $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath).Trim()
if (-not $vs) { throw 'no Visual Studio with the C++ tools' }

# vcvars64 sets the compiler's environment for the one cmd.exe that runs cl and rc.
$build = Join-Path $Out 'build.cmd'
@"
@echo off
call "$vs\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
cd /d "$Out" || exit /b 1
rc /nologo /i "$assets" /fo FirstInstallPages.res "$here\FirstInstallPages.rc" || exit /b 1
cl /nologo /W4 /WX /O2 /MT /GS /guard:cf /utf-8 /LD "$here\FirstInstallPages.c" FirstInstallPages.res /Fe:FirstInstallPages.dll ^
  /link /DEF:"$here\FirstInstallPages.def" /MANIFEST:EMBED,ID=2 /guard:cf msi.lib user32.lib || exit /b 1
dumpbin /nologo /dependents /exports FirstInstallPages.dll || exit /b 1
"@ | Set-Content -Encoding oem $build
cmd /c $build
