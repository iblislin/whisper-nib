# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The build environment of the Linux AppImage (#33, docs/linux-appimage.md): tools only, the
# build itself is packaging/linux/build-native.sh and build-app.sh, run in it by build.sh as the
# calling user with the checkout mounted read-only.
#
# Ubuntu 22.04 (glibc 2.35): the PySide6 wheel needs glibc 2.34, so nothing older can run the app
# anyway, and 22.04 is the oldest distribution this package is tested on.
FROM ubuntu:22.04@sha256:b000e69a50ff940390233025e7a337fb8469b509e2334fa4d018ac30f3e18cdb

# Where apt reads from: build.sh passes the dated snapshot of pins.env. A moving mirror can be
# given instead (build.sh --apt-base) while the snapshot service is down; such a build is marked
# as not reproducible in build-manifest.txt and is not for a release.
ARG APT_BASE

# The snapshot server answers on HTTPS only and the base image has no CA certificates yet, so the
# certificate check is off for this one step; every package is still verified through the
# archive's own signature (InRelease, the keyring of the base image).
RUN set -eu; \
    test -n "$APT_BASE"; \
    printf 'deb %s %s main universe\n' \
        "$APT_BASE" jammy "$APT_BASE" jammy-updates "$APT_BASE" jammy-security > /etc/apt/sources.list; \
    printf 'Acquire::https::Verify-Peer "false";\nAcquire::Check-Valid-Until "false";\nAcquire::Retries "5";\nAPT::Update::Error-Mode "any";\n' \
        > /etc/apt/apt.conf.d/99build; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        ca-certificates curl xz-utils git file patchelf binutils \
        build-essential cmake pkg-config nasm \
        desktop-file-utils \
        linux-libc-dev libasound2-dev \
        libx11-dev libxtst-dev libxinerama-dev libxkbcommon-dev \
        libegl1 libgl1 libopengl0 libglib2.0-0 libfontconfig1 libfreetype6 libdbus-1-3 \
        libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
        libxcb-randr0 libxcb-render-util0 libxcb-render0 libxcb-shape0 libxcb-shm0 \
        libxcb-sync1 libxcb-util1 libxcb-xfixes0 libxcb-xinerama0 libxcb-xkb1 \
        libwayland-client0 libwayland-cursor0 \
        xsel; \
    rm -rf /var/lib/apt/lists/* /etc/apt/apt.conf.d/99build; \
    printf '%s\n' "$APT_BASE" > /etc/whispernib-apt-base
