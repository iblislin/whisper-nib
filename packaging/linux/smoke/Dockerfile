# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The systems run.sh tests the AppImage on (#33): a distribution's bare image plus ONLY the host
# libraries the AppImage expects (docs/linux-appimage.md lists them and shows that every stock
# desktop has them), a Chinese font and fuse3. Nothing that would hide a missing library may be
# added here; the X server and the paste target run in the `display` image.
ARG BASE=ubuntu:22.04
ARG GLIB=libglib2.0-0
ARG ALSA=libasound2
# an Ubuntu mirror near the machine, or empty
ARG UBUNTU_MIRROR=

FROM ${BASE} AS deb
ARG GLIB
ARG ALSA
ARG UBUNTU_MIRROR
RUN set -eu; \
    if [ -n "$UBUNTU_MIRROR" ]; then \
        find /etc/apt -name '*.list' -o -name '*.sources' | xargs sed -i \
            -e "s@http://archive.ubuntu.com/ubuntu@$UBUNTU_MIRROR@" \
            -e "s@http://security.ubuntu.com/ubuntu@$UBUNTU_MIRROR@"; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        libegl1 libgl1 libfontconfig1 libfreetype6 libdbus-1-3 "$GLIB" libgssapi-krb5-2 "$ALSA" \
        libx11-6 libx11-xcb1 libwayland-client0 libwayland-cursor0 fonts-noto-cjk fuse3; \
    useradd -m tester

FROM ${BASE} AS rpm
RUN set -eu; \
    dnf install -y --setopt=install_weak_deps=False \
        libglvnd-egl libglvnd-glx fontconfig freetype dbus-libs glib2 krb5-libs alsa-lib \
        libX11 libX11-xcb libxcb libwayland-client libwayland-cursor \
        google-noto-sans-cjk-fonts fuse3; \
    useradd -m tester

FROM ubuntu:24.04 AS display
ARG UBUNTU_MIRROR
RUN set -eu; \
    if [ -n "$UBUNTU_MIRROR" ]; then \
        find /etc/apt -name '*.list' -o -name '*.sources' | xargs sed -i \
            -e "s@http://archive.ubuntu.com/ubuntu@$UBUNTU_MIRROR@" \
            -e "s@http://security.ubuntu.com/ubuntu@$UBUNTU_MIRROR@"; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends xvfb openbox xterm imagemagick
