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

# max_glibc DIR...: the newest GLIBC_ symbol version any ELF file below the folders asks for
max_glibc() {
    find "$@" -type f -print0 | xargs -0 -r file -N --mime-type 2>/dev/null \
        | awk -F': ' '/x-sharedlib|x-executable|x-pie-executable/ {print $1}' \
        | while IFS= read -r f; do objdump -T "$f" 2>/dev/null | grep -o 'GLIBC_2\.[0-9.]*' || true; done \
        | sort -uV | tail -1
}
