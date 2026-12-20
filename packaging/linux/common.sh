# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Shared by build-native.sh and build-app.sh (sourced by bash inside the build container).
set -euo pipefail

LINUX_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$LINUX_DIR/../.." && pwd)"
# shellcheck source=packaging/linux/pins.env
. "$LINUX_DIR/pins.env"

JOBS="${JOBS:-$(nproc)}"
DOWNLOADS="${DOWNLOADS:?the folder of the verified downloads}"

step() { printf '==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# fetch URL SHA256: the path of the verified file in $DOWNLOADS on stdout. The check runs on every
# call, also for a file that was already there, and BEFORE anything unpacks or runs it.
fetch() {
    local url="$1" sha="$2" file
    file="$DOWNLOADS/$(basename "$url")"
    mkdir -p "$DOWNLOADS"
    if [ ! -f "$file" ]; then
        printf '    download %s\n' "$url" >&2
        curl -sSfL --retry 5 --retry-all-errors -o "$file.part" "$url"
        mv "$file.part" "$file"
    fi
    if ! printf '%s  %s\n' "$sha" "$file" | sha256sum -c --quiet - >&2; then
        rm -f "$file"
        die "$url does not have the pinned SHA-256"
    fi
    printf '%s\n' "$file"
}

# apply_wcpp_patches SRC: the fork's patch series (packaging/whisper.cpp/patches, #168; the
# environment variable WCPP_PATCH_DIR names another folder, for the test) on the pinned
# whisper.cpp checkout SRC, then the check that the result is the tree pins.env names.
# A checkout left by an earlier run is put back on the pinned commit first (untracked files, the
# build folder among them, are kept). Prints the fork's description on stdout (the tag and commit,
# the tree, one line per patch), which build-native.sh stores beside the server as fork.txt.
apply_wcpp_patches() {
    local src="$1" dir="${WCPP_PATCH_DIR:-$REPO/packaging/whisper.cpp/patches}" tree patch
    local patches=("$dir"/0*.patch)
    [ -e "${patches[0]}" ] || die "no patches in $dir"
    git -C "$src" -c core.autocrlf=false reset -q --hard "$WHISPER_CPP_SHA"
    local ident=(-c user.name=whispernib-build -c user.email=build@invalid -c core.autocrlf=false)
    if ! git -C "$src" "${ident[@]}" am --quiet "${patches[@]}"; then
        git -C "$src" "${ident[@]}" am --abort || true
        die "the patch series does not apply on whisper.cpp $WHISPER_CPP_TAG"
    fi
    tree="$(git -C "$src" rev-parse 'HEAD^{tree}')"
    [ "$tree" = "$WHISPER_CPP_PATCHED_TREE" ] \
        || die "the patched whisper.cpp tree is $tree, pins.env says $WHISPER_CPP_PATCHED_TREE: " \
               "change WHISPER_CPP_PATCHED_TREE here, in windows-msi.yml and in the patches' README together"
    printf 'whisper.cpp %s %s\ntree: %s\n' "$WHISPER_CPP_TAG" "$WHISPER_CPP_SHA" "$tree"
    for patch in "${patches[@]}"; do printf 'patch: %s\n' "$(basename "$patch")"; done
}

# max_glibc DIR...: the newest GLIBC_ symbol version any ELF file below the folders asks for
max_glibc() {
    find "$@" -type f -print0 | xargs -0 -r file -N --mime-type 2>/dev/null \
        | awk -F': ' '/x-sharedlib|x-executable|x-pie-executable/ {print $1}' \
        | while IFS= read -r f; do objdump -T "$f" 2>/dev/null | grep -o 'GLIBC_2\.[0-9.]*' || true; done \
        | sort -uV | tail -1
}
