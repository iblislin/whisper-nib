#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The licence texts of everything inside app-audio-helper.exe (#376). build.sh runs it in the container,
# before the compiler starts: a part without its text stops the build here.
#
#   licenses.sh SRC STD OUT     SRC: this folder, STD: the unpacked standard library for Windows
#                               (in the writable copy of the sources, where cargo runs)
#
# OUT gets what packaging/windows/notices.py reads:
#   crates.txt                  "name version licence" of each crate, ours and those inside the library
#   crates/<name>-<version>/    the texts that the crate itself brings
#   rust/                       the standard library's own texts
#   MINGW-W64-RUNTIME.txt, GCC-RUNTIME-EXCEPTION.txt    of the packages of the compiler in the image
#   SOURCE.txt                  version of Rust; version and source package of both runtimes
set -eu
src=$1 std=$2 out=$3
export LC_ALL=C
target=x86_64-pc-windows-gnu
rm -rf "$out"
mkdir -p "$out/crates" "$out/rust"

keep_crate() {     # <name> <version> <unpacked crate>
    to=$out/crates/$1-$2
    [ ! -d "$to" ] || return 0         # windows-link is ours and the library's
    mkdir "$to"
    for file in "$3"/*; do
        case $(basename "$file" | tr '[:lower:]' '[:upper:]') in
            LICENSE*|LICENCE*|COPYING*|NOTICE*|UNLICENSE*) if [ -f "$file" ]; then cp "$file" "$to/"; fi ;;
        esac
    done
    licence=$(sed -n 's/^license = "\(.*\)"$/\1/p' "$3/Cargo.toml")
    if [ -z "$(ls "$to")" ] || [ -z "$licence" ]; then
        echo "$1 $2: no licence text or no licence in the crate" >&2
        exit 1
    fi
    echo "$1 $2 $licence" >> "$out/crates.txt"
}

# --- our crates, as cargo unpacks them (it checks their SHA-256 against Cargo.lock) --------------
cargo fetch --locked --quiet
awk '/^name = /{n=$3} /^version = /{v=$3} /^checksum = /{gsub(/"/, "", n); gsub(/"/, "", v); print n, v}' \
    "$src/Cargo.lock" > /tmp/ours
[ -s /tmp/ours ]
while read -r name version; do
    keep_crate "$name" "$version" "$(echo "$CARGO_HOME"/registry/src/*/"$name-$version")"
done < /tmp/ours

# --- the crates inside the standard library ------------------------------------------------------
sed '/^#/d; /^$/d' "$src/library-crates.txt" > /tmp/library
for file in "$std/rust-std-$target/lib/rustlib/$target/lib"/*.rlib; do
    name=$(basename "$file" | sed 's/^lib\(.*\)-[0-9a-f]*\.rlib$/\1/')
    case $name in
        # Rust's own
        alloc|core|compiler_builtins|panic_abort|panic_unwind|proc_macro|std|std_detect|sysroot|test|unwind) ;;
        rustc_std_workspace_*) ;;
        *) if ! cut -d' ' -f1 /tmp/library | tr - _ | grep -qx "$name"; then
               echo "$name is in the standard library and not in library-crates.txt" >&2
               exit 1
           fi ;;
    esac
done
mkdir /tmp/library-crates
while read -r name version sha256; do
    crate=/tmp/library-crates/$name-$version
    curl -sSfL --retry 5 --retry-all-errors --retry-delay 5 -o "$crate.crate" "https://static.crates.io/crates/$name/$name-$version.crate"
    echo "$sha256  $crate.crate" | sha256sum -c --quiet -
    tar xzf "$crate.crate" -C /tmp/library-crates
    keep_crate "$name" "$version" "$crate"
done < /tmp/library

# --- the library's own texts ---------------------------------------------------------------------
# COPYRIGHT-library.html is not taken whole: it leaves out four of the crates above (1.100.1), so only
# its first part is used, about the files of the library itself.
docs=$(rustc --print sysroot)/share/doc/rust
cp "$std/COPYRIGHT" "$std/LICENSE-MIT" "$std/LICENSE-APACHE" "$out/rust/"
cp "$docs/licenses/Unicode-3.0.txt" "$docs/licenses/LLVM-exception.txt" "$out/rust/"
awk '/<h2 id="out-of-tree-dependencies">/{on=0} /<h2 id="in-tree-files">/{on=1} on' "$docs/COPYRIGHT-library.html" |
    sed 's/<[^>]*>//g; s/^ *//; /^$/d' > "$out/rust/IN-TREE-FILES.txt"
grep -q 'License: Unicode-3.0' "$out/rust/IN-TREE-FILES.txt"

# --- the runtimes of the C compiler that links the exe -------------------------------------------
package_of() {     # <binary package>: its version, then its source package
    dpkg-query -W -f '${Version} ${source:Package}/${source:Version}\n' "$1"
}
cp /usr/share/doc/mingw-w64-x86-64-dev/copyright "$out/MINGW-W64-RUNTIME.txt"
last='requirements of the license of GCC.'
sed -n "/^GCC RUNTIME LIBRARY EXCEPTION\$/,/^$last\$/p" /usr/share/doc/gcc-mingw-w64-base/copyright \
    > "$out/GCC-RUNTIME-EXCEPTION.txt"
if [ "$(tail -n 1 "$out/GCC-RUNTIME-EXCEPTION.txt")" != "$last" ]; then
    echo "the GCC Runtime Library Exception is not in the package of the compiler" >&2
    exit 1
fi
{
    echo "rust: $RUST_VERSION"
    echo "mingw-w64: $(package_of mingw-w64-x86-64-dev)"
    echo "gcc: $(package_of gcc-mingw-w64-base)"
} > "$out/SOURCE.txt"
echo "licences: $(wc -l < "$out/crates.txt") crates, Rust $RUST_VERSION, MinGW-w64, GCC"
