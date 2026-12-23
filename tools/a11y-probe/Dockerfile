# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The programs tools/a11y-probe/matrix.py tries (#85): an X server without a screen, a window
# manager, the accessibility bus, and one program per toolkit. Nothing of the desktop the container
# runs on is mounted into it (run.sh), so only the text the probe typed itself can be read.
ARG BASE=fedora@sha256:a7d72ba2745b100a3351087472e5ee7b2450af7cf331e7673007e3817612839c
FROM ${BASE}
RUN set -eu; \
    dnf install -y --setopt=install_weak_deps=False --setopt=max_parallel_downloads=8 \
        xorg-x11-server-Xvfb openbox xdotool xclip dbus-daemon dbus-tools procps-ng psmisc \
        at-spi2-core at-spi2-atk python3 python3-jeepney python3-gobject gobject-introspection gtk3 gtk4 \
        python3-pyside6 mousepad gnome-text-editor kwrite chromium firefox \
        libreoffice-writer libreoffice-gtk3 xterm xfce4-terminal konsole \
        ImageMagick google-noto-sans-cjk-fonts mesa-dri-drivers glibc-langpack-en; \
    dnf clean all
# VSCodium: the Electron program most like the editors and chat programs people dictate into
ARG CODIUM_URL=
RUN set -eu; if [ -n "$CODIUM_URL" ]; then dnf install -y --setopt=install_weak_deps=False "$CODIUM_URL"; dnf clean all; fi
RUN rpm -qa --qf '%{NAME} %{VERSION}\n' | sort > /versions.txt; useradd -m tester
USER tester
WORKDIR /home/tester
