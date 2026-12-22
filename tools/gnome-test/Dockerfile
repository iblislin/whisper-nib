# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# A headless GNOME on Wayland in a container (#49, steps 6-7): gnome-shell with a virtual monitor,
# xdg-desktop-portal and its GNOME backend on the container's own session bus, XWayland for the
# clipboard tools, and the program's Python dependencies. gnome-control-center holds the dialog of
# the GlobalShortcuts portal (step 8). The checkout is mounted at run time
# (tools/gnome-test/run.sh), so nothing of the program is baked in.
#
# Fedora 45: gnome-shell 51.2, xdg-desktop-portal 1.22.2, xdg-desktop-portal-gnome 51.0.
ARG BASE=fedora@sha256:a7d72ba2745b100a3351087472e5ee7b2450af7cf331e7673007e3817612839c
FROM ${BASE}
# a Python package index near the machine, or empty for PyPI
ARG PIP_INDEX_URL=
RUN set -eu; \
    dnf install -y --setopt=install_weak_deps=False --setopt=max_parallel_downloads=8 \
        gnome-shell mutter xdg-desktop-portal xdg-desktop-portal-gnome gnome-control-center \
        pipewire wireplumber dbus-daemon dbus-tools glib2 gsettings-desktop-schemas \
        xorg-x11-server-Xwayland xsel xclip xdotool flatpak \
        xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil \
        libxkbcommon-x11 \
        mesa-dri-drivers mesa-libEGL mesa-libgbm \
        at-spi2-core at-spi2-atk python3-gobject gtk4 google-noto-sans-cjk-fonts \
        python3.14 python3.14-devel gcc kernel-headers portaudio alsa-lib libsndfile \
        procps-ng psmisc python3-dbusmock; \
    dnf clean all; \
    rpm -q gnome-shell mutter xdg-desktop-portal xdg-desktop-portal-gnome > /versions.txt; \
    useradd -m tester
# the AppImage's locked list (main + appimage groups of poetry.lock): run.sh passes
# --build-context appimage=packaging/linux
COPY --from=appimage requirements.txt /tmp/requirements.txt
RUN set -eu; \
    python3.14 -m venv /opt/venv; \
    PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple/}" \
        /opt/venv/bin/pip install --no-cache-dir --require-hashes --no-deps -r /tmp/requirements.txt; \
    rm /tmp/requirements.txt
# gnome-shell creates its lock screen only where systemd-logind runs (misc/loginManager.js
# haveSystemd() looks for this folder) and GDM answers (session.sh mocks both on its own bus)
RUN mkdir -p /run/systemd/seats
USER tester
WORKDIR /home/tester
