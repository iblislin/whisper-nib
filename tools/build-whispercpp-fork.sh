#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Build the fork of whisper.cpp (v1.9.6 + packaging/whisper.cpp/patches) for a run from source (#208,
# docs/whispercpp-backend.md "Building the fork from source"), with the step the AppImage uses:
#
#   tools/build-whispercpp-fork.sh [--out DIR] [--test-programs] [--cache DIR] [--cpus N] [--memory 8g]
#
#   --out DIR         where the build goes. Default ~/.local/share/whispernib/whisper.cpp-fork
#   --test-programs   also build whisper-stream-encode and whisper-stream-decode, the programs that
#                     run the fork's `--api-test` (done by hand before a release), into
#                     DIR/whisper.cpp/test-programs/ with libraries of their own (a second build:
#                     they need the backends linked in); never part of an installed package
#   --cache DIR       the verified downloads (the Vulkan SDK, about 0.5 GB), reused between builds.
#                     Default ~/.cache/whispernib-appimage, the AppImage build's own
#
# Needs docker and git. The build runs in the AppImage's container (Ubuntu 22.04), so the result
# runs on any glibc 2.35 or newer system; nothing is installed on the host. The result is
# DIR/whisper.cpp/whisper-server with its libraries beside it (Vulkan and every CPU variant; no CUDA),
# and fork.txt, which names the patches it was built with. Point the app at it with
#
#   model_options:
#     whispercpp:
#       server_path: DIR/whisper.cpp/whisper-server
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="${XDG_DATA_HOME:-$HOME/.local/share}/whispernib/whisper.cpp-fork"
build_args=()
usage() { sed -n '6,24p' "${BASH_SOURCE[0]}" >&2; exit 2; }
while [ $# -gt 0 ]; do
    case "$1" in
        --out) out="$2"; shift 2 ;;
        --test-programs) export WCPP_TEST_PROGRAMS=1; shift ;;
        --cache|--cpus|--memory) build_args+=("$1" "$2"); shift 2 ;;
        *) usage ;;
    esac
done

command -v docker > /dev/null || { echo 'ERROR: docker is not installed' >&2; exit 1; }
"$REPO/packaging/linux/build.sh" --whispercpp-only --out "$out" ${build_args[@]+"${build_args[@]}"}

server="$out/whisper.cpp/whisper-server"
[ -x "$server" ] || { echo "ERROR: the build left no $server" >&2; exit 1; }
echo
sed -n '1,2p' "$out/whisper.cpp/fork.txt"
echo "patches: $(grep -c '^patch: ' "$out/whisper.cpp/fork.txt")"
echo "server_path: $server"
