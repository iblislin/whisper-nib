# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# X11 window managers for tools/wm-test/run.sh: two tiling ones (awesome, i3) and a floating one
# (openbox), under Xvfb. The source is mounted at run time; only its dependencies are in here.
# Xorg with its dummy driver has several outputs, so Qt and the managers see two monitors (--summon).
ARG BASE=python:3.14-slim
FROM ${BASE}
RUN apt-get update && apt-get install -y --no-install-recommends \
        awesome i3-wm openbox xvfb xserver-xorg-core xserver-xorg-video-dummy \
        xauth xdotool wmctrl x11-utils x11-xserver-utils imagemagick dbus \
        libgl1 libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
        libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 \
        libxcb-xkb1 libdbus-1-3 libfontconfig1 libglib2.0-0 fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
ARG PIP_INDEX_URL=
COPY requirements.txt /requirements.txt
RUN PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.org/simple/}" pip install --no-cache-dir --no-deps -r /requirements.txt
