#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Cross-build app-audio-helper.exe for Windows (x86_64-pc-windows-gnu) in a throwaway container,
# after running the unit tests of the platform-independent modules on Linux.
#
#   tools/app-audio/build.sh [OUT_DIR]       build from the committed Cargo.lock
#   tools/app-audio/build.sh --update-lock   re-resolve the dependencies and rewrite Cargo.lock
#
# Reproducible on purpose: the image is pinned by digest, the Windows standard library by SHA-256,
# the Debian packages by snapshot date and version (all in pins.env), and the crates by Cargo.lock
# with `--locked`, so a Cargo.toml that disagrees with Cargo.lock FAILS the build instead of being
# re-resolved. Changing the dependencies is its own step, --update-lock, whose diff a person reads.
#
# OUT_DIR defaults to tools/app-audio/dist. Beside the exe it gets licenses/, the texts of all that is
# inside the exe (licenses.sh); packaging/windows/notices.py reads them. RUST_IMAGE_REPO (env) overrides the image name, for a
# mirror of Docker Hub that serves the same digest. SRC_DIR (env) builds another copy of this folder.
# APP_VERSION (env), x.y.z or x.y.z-rc.N, is the version that the exe carries; 0.0.0 without it.
# DOCKER_RUN_ARGS (env) goes to docker run, for example "--cpus 4 --memory 8g".
set -eu

here=$(cd "$(dirname "$0")" && pwd)
src=${SRC_DIR:-$here}
# shellcheck source=tools/app-audio/pins.env
set -a
. "$here/pins.env"
set +a
image="${RUST_IMAGE_REPO}@${RUST_IMAGE_DIGEST}"

update_lock=0
if [ "${1:-}" = "--update-lock" ]; then
    update_lock=1
    shift
fi
out=${1:-$here/dist}
mkdir -p "$out"
out=$(cd "$out" && pwd)

# A network that fails for a moment does not fail the build: the image, the packages, the library and the
# crates are each asked for again. What arrives is checked against its pin as before.
tries=0
until docker image inspect "$image" >/dev/null 2>&1 || docker pull --quiet "$image"; do
    tries=$((tries + 1))
    [ "$tries" -lt 5 ] || { echo "no image $image after $tries tries" >&2; exit 1; }
    sleep $((tries * 5))
done

# shellcheck disable=SC2086  # several arguments
docker run --rm ${DOCKER_RUN_ARGS:-} \
    -v "$src":/src:ro \
    -v "$out":/out \
    -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
    -e UPDATE_LOCK="$update_lock" -e APP_VERSION="${APP_VERSION:-0.0.0}" \
    -e RUST_VERSION -e RUST_STD_URL -e RUST_STD_SHA256 -e DEBIAN_SNAPSHOT -e MINGW_GCC_VERSION \
    -e CARGO_NET_RETRY=5 \
    "$image" sh -ec '
        # The Rust the digest should carry; a different one means the pin and the image disagree.
        have=$(rustc --version | cut -d" " -f2)
        [ "$have" = "$RUST_VERSION" ] || { echo "rustc is $have, pins.env says $RUST_VERSION" >&2; exit 1; }

        # Debian packages from the pinned snapshot, at the pinned version.
        cat > /etc/apt/sources.list.d/debian.sources <<EOF
Types: deb
URIs: https://snapshot.debian.org/archive/debian/$DEBIAN_SNAPSHOT
Suites: bookworm bookworm-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: https://snapshot.debian.org/archive/debian-security/$DEBIAN_SNAPSHOT
Suites: bookworm-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
        echo "Acquire::Retries \"5\";" > /etc/apt/apt.conf.d/80-retries
        apt-get -o Acquire::Check-Valid-Until=false -o APT::Update::Error-Mode=any update -qq
        apt-get install -y -qq --no-install-recommends "gcc-mingw-w64-x86-64=$MINGW_GCC_VERSION" >/dev/null

        # The Windows standard library, checked against the pinned hash before it is installed.
        mkdir /std && cd /std
        curl -sSfL --retry 5 --retry-all-errors --retry-delay 5 -o std.tar.xz "$RUST_STD_URL"
        echo "$RUST_STD_SHA256  std.tar.xz" | sha256sum -c -
        tar xf std.tar.xz
        "./rust-std-$RUST_VERSION-x86_64-pc-windows-gnu/install.sh" --prefix="$(rustc --print sysroot)" \
            --components=rust-std-x86_64-pc-windows-gnu >/dev/null

        mkdir /work && cp -r /src/Cargo.toml /src/build.rs /src/helper.manifest /src/src /work/ && cd /work
        if [ "$UPDATE_LOCK" = 1 ]; then
            cp /src/Cargo.lock .
            cargo update
            cp Cargo.lock /out/Cargo.lock.new
            chown "$HOST_UID:$HOST_GID" /out/Cargo.lock.new
            exit 0
        fi
        cp /src/Cargo.lock .
        # first the licence texts of all that goes into the exe: one that is missing stops the build
        sh /src/licenses.sh /src "/std/rust-std-$RUST_VERSION-x86_64-pc-windows-gnu" /out/licenses
        chown -R "$HOST_UID:$HOST_GID" /out/licenses
        cargo test --locked --quiet
        # No build time in the PE header and no build paths in the binary, so the same inputs give
        # the same bytes (the Windows target only: GNU ld on Linux does not know the first flag).
        export CARGO_TARGET_X86_64_PC_WINDOWS_GNU_RUSTFLAGS="-C link-arg=-Wl,--no-insert-timestamp --remap-path-prefix=/work=/build --remap-path-prefix=$CARGO_HOME=/cargo --remap-path-prefix=$(rustc --print sysroot)=/rust"
        cargo build --locked --release --target x86_64-pc-windows-gnu
        cp target/x86_64-pc-windows-gnu/release/app-audio-helper.exe /out/
        # all tests as one exe, those that need Windows with them; it is not shipped
        tests=$(cargo test --locked --quiet --no-run --target x86_64-pc-windows-gnu --message-format=json |
            sed -n "s/.*\"executable\":\"\([^\"]*\)\".*/\1/p")
        cp "$tests" /out/app-audio-helper-tests.exe
        chown "$HOST_UID:$HOST_GID" /out/app-audio-helper.exe /out/app-audio-helper-tests.exe
    '

if [ "$update_lock" = 1 ]; then
    mv "$out/Cargo.lock.new" "$here/Cargo.lock"
    echo "Cargo.lock rewritten; read 'git diff tools/app-audio/Cargo.lock' before committing it"
else
    ls -l "$out/app-audio-helper.exe"
    sha256sum "$out/app-audio-helper.exe"
fi
