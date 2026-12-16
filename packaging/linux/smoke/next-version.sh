#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Run by run.sh in the build image (it has what appimagetool needs): the AppImage under test packed
# again as a later version, for the update test. Never published.
#
#   next-version.sh IMAGE DOWNLOADS NEW_VERSION OUT_FILE [broken]
#
# Only the version in build-info.json differs. `broken`: it answers --version, as every file is
# asked before it is installed, and ends with an error when it is really started.
set -euo pipefail
image="$1" downloads="$2" version="$3" out="$4" broken="${5:-}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
cd "$work"
"$image" --appimage-extract > /dev/null
app=squashfs-root/usr/lib/whispernib
info="$app/_internal/build-info.json"
sed -i 's/"version": "[^"]*"/"version": "'"$version"'"/' "$info"
grep -qF "\"version\": \"$version\"" "$info"
[ -z "$broken" ] || rm "$app"/_internal/libpython3*.so*
cp "$downloads/appimagetool-x86_64.AppImage" tool; chmod +x tool
ARCH=x86_64 ./tool --appimage-extract-and-run --no-appstream --comp zstd \
    --runtime-file "$downloads/runtime-x86_64" squashfs-root "$out" > tool.log 2>&1 || { cat tool.log; exit 1; }
chmod 755 "$out"
