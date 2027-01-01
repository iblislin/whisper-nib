#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Build the Linux AppImage (#33, docs/linux-appimage.md) from this checkout, in a container:
#
#   packaging/linux/build.sh --version 0.3.2 --out DIR [--cache DIR] [--cpus N] [--memory 8g]
#                            [--apt-base URL] [--native-only]
#   packaging/linux/build.sh --whispercpp-only --out DIR [--cache DIR] [--cpus N] [--memory 8g]
#                            [--apt-base URL]
#
# Needs docker and git; nothing is installed on the host and nothing in the checkout is written.
#   --cache        the verified downloads, the pip cache and the native parts (whisper.cpp, FFmpeg,
#                  ...), reused while the files they depend on are unchanged.
#                  Default ~/.cache/whispernib-appimage; about 2 GB
#   --apt-base     an Ubuntu mirror instead of the pinned snapshot (see Dockerfile; not for a release)
#   --native-only  stop after the native parts (CI fills its cache with it)
#   --whispercpp-only  build only the fork of whisper.cpp (v1.9.6 + packaging/whisper.cpp/patches)
#                  into DIR/whisper.cpp/, whisper-server inside it, and stop: what
#                  tools/build-whispercpp-fork.sh runs. WCPP_TEST_PROGRAMS=1 in the environment
#                  adds whisper-stream-encode and -decode (the fork's `--api-test` programs) in
#                  DIR/whisper.cpp/test-programs/, built with the backends linked in.
#                  Not cached: DIR is rebuilt every time, only the downloads are reused
#   PIP_INDEX_URL  in the environment is passed on (the hashes still decide what is installed)
set -euo pipefail

LINUX_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$LINUX_DIR/../.." && pwd)"
. "$LINUX_DIR/pins.env"

version='' out='' cache="$HOME/.cache/whispernib-appimage" cpus="$(nproc)" memory=8g
apt_base="https://snapshot.ubuntu.com/ubuntu/$UBUNTU_SNAPSHOT" native_only= wcpp_only=
usage() { sed -n '6,23p' "${BASH_SOURCE[0]}" >&2; exit 2; }
while [ $# -gt 0 ]; do
    case "$1" in
        --version) version="$2"; shift 2 ;;
        --out) out="$2"; shift 2 ;;
        --cache) cache="$2"; shift 2 ;;
        --cpus) cpus="$2"; shift 2 ;;
        --memory) memory="$2"; shift 2 ;;
        --apt-base) apt_base="$2"; shift 2 ;;
        --native-only) native_only=1; shift ;;
        --whispercpp-only) wcpp_only=1; shift ;;
        *) usage ;;
    esac
done
if [ -n "$wcpp_only" ]; then
    [ -n "$out" ] && [ -z "$native_only" ] || usage
else
    [ -n "$native_only" ] || { [ -n "$version" ] && [ -n "$out" ]; } || usage
fi

mkdir -p "$cache/downloads" "$cache/pip"
cache="$(cd "$cache" && pwd)"

# The native parts are a function of these files alone (and not of the pins only the app uses).
key="$({ cat "$LINUX_DIR"/{Dockerfile,common.sh,build-native.sh} "$REPO"/packaging/whisper.cpp/patches/0*.patch
         # whispernib-engine (#465) is built with them: a changed engine must not come from an old cache
         find "$REPO/engine" -type f -print0 | LC_ALL=C sort -z | xargs -0 cat
         grep -vE '^(#|$|PYTHON_|VAD_|SMOKE_|APPIMAGE)' "$LINUX_DIR/pins.env"
         echo "$apt_base"; } | sha256sum | cut -c1-16)"
native="$cache/native-$key"
image="whispernib-appimage-build:$({ cat "$LINUX_DIR/Dockerfile"; echo "$apt_base"; } | sha256sum | cut -c1-12)"
if ! docker image inspect "$image" > /dev/null 2>&1; then
    docker build --tag "$image" --build-arg APT_BASE="$apt_base" "$LINUX_DIR"
fi

work="$(mktemp -d "$cache/work.XXXXXX")"
trap 'rm -rf "$work"' EXIT

run() {
    docker run --rm --cpus="$cpus" --memory="$memory" --user "$(id -u):$(id -g)" \
        -e HOME=/work -e JOBS="$cpus" -e DOWNLOADS=/cache/downloads -e PIP_CACHE_DIR=/cache/pip \
        -e PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple}" "${docker_args[@]}" \
        -v "$REPO:/src:ro" -v "$cache:/cache" -v "$work:/work" "$image" "$@"
}

if [ -n "$wcpp_only" ]; then
    mkdir -p "$out" "$work/native"
    out="$(cd "$out" && pwd)"
    # WCPP_TEST_PROGRAMS goes on only here: the native parts the AppImage is built from (and
    # caches) never carry the test programs
    docker_args=(-e WORK=/work/native -e NATIVE_STEPS=whispercpp
                 -e WCPP_TEST_PROGRAMS="${WCPP_TEST_PROGRAMS:-}" -v "$out:/out")
    run /src/packaging/linux/build-native.sh /out
    exit 0
fi

docker_args=()
if [ ! -f "$native/.complete" ]; then
    rm -rf "$native"
    docker_args=(-e WORK=/work/native)
    run /src/packaging/linux/build-native.sh "/cache/native-$key"
    touch "$native/.complete"
fi
[ -z "$native_only" ] || exit 0

mkdir -p "$out"
out="$(cd "$out" && pwd)"
commit="${COMMIT:-$(git -C "$REPO" rev-parse HEAD)}"
# the commit's own day, so that a rebuild of the same commit says the same
build_date="${BUILD_DATE:-$(git -C "$REPO" log -1 --format=%cs "$commit")}"
docker_args=(-e WORK=/work/app -e VERSION="$version" -e COMMIT="$commit"
             -e BUILD_DATE="$build_date" -v "$out:/out")
mkdir -p "$work/app"
run /src/packaging/linux/build-app.sh "/cache/native-$key" /out
