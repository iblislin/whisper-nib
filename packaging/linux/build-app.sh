#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Freeze the app and make the AppImage (#33), inside the container of Dockerfile:
#
#   DOWNLOADS=/cache/downloads WORK=/tmp/app VERSION=0.3.2 COMMIT=<sha> BUILD_DATE=2026-12-15 \
#       packaging/linux/build-app.sh NATIVE OUT
#
# NATIVE is what build-native.sh made. The result is OUT/WhisperNib-<version>-x86_64.AppImage and
# OUT/build-manifest.txt (what it was built from). The checkout is only read.
. "$(dirname "$0")/common.sh"

NATIVE="$(cd "${1:?usage: build-app.sh NATIVE OUT}" && pwd)"
mkdir -p "${2:?usage: build-app.sh NATIVE OUT}"
OUT="$(cd "$2" && pwd)"
: "${VERSION:?}" "${COMMIT:?}" "${BUILD_DATE:?}"
WORK="${WORK:-$(mktemp -d)}"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?$ ]] || die "version '$VERSION' is not x.y.z or x.y.z-rc.N"

# The same input gives the same bytes as far as the tools allow: file times and hash order fixed
export SOURCE_DATE_EPOCH PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
SOURCE_DATE_EPOCH="$(date -u -d "$BUILD_DATE" +%s)"
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-$WORK/pip-cache}"

rm -rf "$WORK/python" "$WORK/cfg" "$WORK/dist" "$WORK/pyi" "$WORK/AppDir"
mkdir -p "$WORK/python" "$WORK/cfg"

step "Python $PYTHON_VERSION"
tar -C "$WORK/python" --strip-components=1 -xf "$(fetch "$PYTHON_URL" "$PYTHON_SHA256")"
PY="$WORK/python/bin/python3"
[ "$("$PY" -c 'import platform; print(platform.python_version())')" = "$PYTHON_VERSION" ] \
    || die "the pinned Python is not $PYTHON_VERSION"

step 'Python packages (hash-locked)'
# evdev has no wheel. Everything else first, as wheels only; then evdev is compiled with the
# locked setuptools that came with them, never with one pip would download for the build.
# (CC: this Python's own build configuration names clang, which the image does not have.)
"$PY" -m pip install --quiet --require-hashes --no-deps --no-compile --only-binary :all: \
    -r <(awk '/^evdev==/ {skip=1; next} /^[A-Za-z0-9]/ {skip=0} !skip' "$LINUX_DIR/requirements.txt")
CC=gcc "$PY" -m pip install --quiet --require-hashes --no-deps --no-compile --no-build-isolation \
    --no-binary evdev -r <(awk '/^[A-Za-z0-9]/ {keep=/^evdev==/} keep' "$LINUX_DIR/requirements.txt")
"$PY" -m pip check

step 'configuration and build facts'
COMMIT="$COMMIT" BUILD_DATE="$BUILD_DATE" \
    "$PY" "$REPO/tools/make_linux_default_config.py" "$WORK/cfg/default-config.yaml"
"$PY" "$REPO/packaging/windows/ci.py" build-info --version "$VERSION" --commit "$COMMIT" \
    --date "$BUILD_DATE" --out "$WORK/cfg/build-info.json"

step 'freeze (PyInstaller)'
candidate_model="$(fetch "$CANDIDATE_MODEL_URL" "$CANDIDATE_MODEL_SHA256")"
WW_DEFAULT_CONFIG="$WORK/cfg/default-config.yaml" WW_BUILD_INFO="$WORK/cfg/build-info.json" \
WW_CANDIDATE_MODEL="$candidate_model" \
WW_PORTAUDIO="$NATIVE/lib/libportaudio.so.2" PYINSTALLER_CONFIG_DIR="$WORK/pyi-config" \
    "$PY" -m PyInstaller --noconfirm --clean "$LINUX_DIR/whispernib.spec" \
    --distpath "$WORK/dist" --workpath "$WORK/pyi" > "$WORK/pyinstaller.log" 2>&1 \
    || { tail -60 "$WORK/pyinstaller.log"; die 'PyInstaller'; }

step 'stage'
APPDIR="$WORK/AppDir"
STAGE="$APPDIR/usr/lib/whispernib"
mkdir -p "$APPDIR/usr/lib"
mv "$WORK/dist/WhisperNib" "$STAGE"
mkdir -p "$STAGE/whisper.cpp" "$STAGE/models" "$STAGE/licenses"
cp "$NATIVE"/whisper.cpp/whisper-server "$NATIVE"/whisper.cpp/lib*.so* "$STAGE/whisper.cpp/"
cp -r "$NATIVE/ffmpeg" "$NATIVE/tools" "$STAGE/"
mkdir -p "$STAGE/libexec"; cp -r "$REPO/libexec/fake-ibus" "$STAGE/libexec/"
# Linked to the host's C library like everything else: static would be 800 KB for nothing.
gcc -std=gnu11 -Os -Wall -Wextra -Werror -s -o "$STAGE/libexec/send-line" "$LINUX_DIR/send-line.c"
cp "$(fetch "$VAD_MODEL_URL" "$VAD_MODEL_SHA256")" "$STAGE/models/"
printf 'appimage\n' > "$STAGE/models/variant.txt"
cp "$REPO/LICENSE" "$STAGE/licenses/WhisperNib-LICENSE.txt"
cp "$REPO/NOTICE" "$STAGE/licenses/WhisperNib-NOTICE.txt"
cp "$REPO/packaging/windows/licenses/GPL-3.0.txt" "$STAGE/licenses/GPL-3.0.txt"
runtime_version="$(basename "$(dirname "$APPIMAGE_RUNTIME_URL")")"
"$PY" "$LINUX_DIR/linux_notices.py" --native "$NATIVE" --stage "$STAGE" \
    --runtime-version "$runtime_version" --out "$STAGE/licenses/THIRD_PARTY_NOTICES.txt"

step 'check the bundle'
"$PY" "$LINUX_DIR/check_bundle.py" "$STAGE"

step 'AppDir'
install -m 755 "$LINUX_DIR/AppRun" "$APPDIR/AppRun"
install -m 644 "$LINUX_DIR/whispernib.desktop" "$APPDIR/whispernib.desktop"
install -m 644 "$REPO/assets/whispernib-logo.png" "$APPDIR/whispernib.png"
ln -s whispernib.png "$APPDIR/.DirIcon"
install -D -m 644 "$LINUX_DIR/whispernib.desktop" "$APPDIR/usr/share/applications/whispernib.desktop"
install -D -m 644 "$REPO/assets/whispernib-logo.png" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps/whispernib.png"
desktop-file-validate "$APPDIR/whispernib.desktop"
chmod -R u+rwX,go+rX,go-w "$APPDIR"

step 'AppImage'
tool="$(fetch "$APPIMAGETOOL_URL" "$APPIMAGETOOL_SHA256")"
runtime="$(fetch "$APPIMAGE_RUNTIME_URL" "$APPIMAGE_RUNTIME_SHA256")"
cp "$tool" "$WORK/appimagetool"; chmod +x "$WORK/appimagetool"
image="$OUT/WhisperNib-$VERSION-x86_64.AppImage"
rm -f "$image"
# no FUSE in a container; no AppStream file yet; the update channel is an open decision
ARCH=x86_64 VERSION="$VERSION" "$WORK/appimagetool" --appimage-extract-and-run \
    --no-appstream --comp zstd --runtime-file "$runtime" "$APPDIR" "$image"
chmod 755 "$image"

{
    echo "WhisperNib $VERSION ($COMMIT, $BUILD_DATE)"
    echo "apt: $(cat "$NATIVE/apt-base.txt")"
    echo "glibc floor: $(max_glibc "$STAGE")"
    grep -E '^[A-Z0-9_]+=' "$LINUX_DIR/pins.env"
    echo
    du -sb "$STAGE"/* "$STAGE/_internal"/* | sort -rn | head -40 | sed "s|$STAGE/||"
    echo
    (cd "$OUT" && sha256sum "$(basename "$image")")
} > "$OUT/build-manifest.txt"
tail -1 "$OUT/build-manifest.txt"
ls -l "$image"
