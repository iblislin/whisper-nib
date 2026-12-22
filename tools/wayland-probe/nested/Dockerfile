# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Four headless Wayland desktops for the window probe of #236 (tools/wayland-probe/windows.py):
# sway, weston, KWin and GNOME Shell, each with XWayland. session.sh starts one of them in a
# container; the checkout is mounted at run time. Qt is the PySide6 of poetry.lock.
#
# Fedora 45: sway 1.12, weston 15.0.2, KWin 6.8.4, gnome-shell 51.2, Xwayland 24.1.15.
FROM fedora@sha256:a7d72ba2745b100a3351087472e5ee7b2450af7cf331e7673007e3817612839c
# a Python package index near the machine, or empty for PyPI
ARG PIP_INDEX_URL=
RUN set -eu; \
    dnf install -y --setopt=install_weak_deps=False --setopt=max_parallel_downloads=8 \
        gnome-shell mutter sway weston kwin grim \
        dbus-daemon dbus-tools glib2 gsettings-desktop-schemas \
        xorg-x11-server-Xwayland xwininfo xinput \
        xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil \
        libxkbcommon-x11 mesa-dri-drivers mesa-libEGL mesa-libgbm \
        python3-gobject gtk4 google-noto-sans-cjk-fonts \
        python3.14 procps-ng psmisc python3-dbusmock libcap; \
    dnf clean all; \
    # their "run with real-time priority" capability: a container without it refuses to start them
    setcap -r /usr/bin/sway; setcap -r /usr/bin/kwin_wayland; \
    useradd -m tester; \
    python3.14 -m venv /opt/venv; \
    PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple/}" /opt/venv/bin/pip install \
        --no-cache-dir PySide6-Essentials==6.12.1 shiboken6==6.12.1 python-xlib==0.33; \
    mkdir -p /run/systemd/seats
USER tester
WORKDIR /home/tester
