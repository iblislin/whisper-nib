# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# The environment tools/remote_suite.sh runs the test suite in (docs/dev-setup.md, "Run the suite on
# another machine's CPUs"): Python 3.14, the Python packages of the groups main, linux and test
# of poetry.lock (the same ones `poetry install --only main,linux,test` gives the development
# venv), the packages of the server's tests (server/requirements-dev.txt and
# requirements-accounts.txt: fastapi, joserfc ...), and the system libraries the suite needs. The
# checkout is not in the image: the script mounts it at run time, so the image only changes when
# one of the copied files or this file does (remote_suite.sh tags it with a hash of them).
# Without the server packages 509 tests are skipped, on the workstation too.
#
# What the suite needs from the system, and why:
#   - the Qt runtime libraries that the PySide6-Essentials wheel does not bundle (EGL, GL, fontconfig,
#     xkbcommon, dbus), for QT_QPA_PLATFORM=offscreen;
#   - Xvfb: pynput connects to $DISPLAY when it is imported, even for a test that never types;
#   - xclip and xdotool: tests/test_x11_loan.py pastes on an X server of its own, and fails without them;
#   - ffmpeg: tests/test_transcript_media.py decodes real media and fails without it;
#   - libportaudio2 / libsndfile1: sounddevice and soundfile load them at import;
#   - git and jq: tests read `git ls-files`, build throwaway repositories, and run the release
#     workflow's shell steps;
#   - rsync, flock and shellcheck: tests/test_remote_suite.py runs tools/remote_suite.sh against stand-ins
#     for ssh and docker and shellchecks it;
#   - a C compiler (tests/test_linux_packaging.py builds packaging/linux/send-line.c; evdev has no
#     wheel and compiles against the kernel headers) and the docker CLI with its compose plugin:
#     tests/test_compose_static.py runs `docker compose config` on the shipped files. It needs no
#     daemon, and nothing in the image can reach one;
#   - Noto Sans, Noto Sans Mono, Noto Sans CJK and WenQuanYi Zen Hei: tests measure rendered text
#     (badge heights, pixel colours), which depends on the fonts Qt finds. The theme names Noto
#     Sans CJK TC as the first CJK fallback and Qt falls back to WenQuanYi Zen Hei for the rest,
#     which is what the development workstation has (see the font step below).
#
# Where it comes from: the base image and the Python index are build arguments, so a machine that
# reaches the internal mirrors can use them (docs/dev-setup.md). The defaults are the public ones.
ARG BASE_IMAGE=python:3.14-slim
FROM ${BASE_IMAGE}

# The label is how remote_suite.sh finds the images that are ours: it removes older tags that carry
# it after a rebuild, and nothing else on a shared host.
LABEL org.whispernib.suite=1

# A Python index to read wheels from; empty = pip's default (PyPI). With an index that is not the
# default, give it with a trailing slash. A build argument stays in `docker history`, so this is
# for a public index only: remote_suite.sh refuses a URL that has credentials in it.
ARG PIP_INDEX_URL=

RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        xvfb xauth xclip xdotool ffmpeg libportaudio2 libsndfile1 git jq procps \
        gcc libc6-dev linux-libc-dev docker-cli docker-compose rsync util-linux shellcheck \
        fontconfig fonts-noto-core fonts-noto-mono fonts-noto-cjk fonts-wqy-zenhei \
        libegl1 libgl1 libopengl0 libglib2.0-0 libfontconfig1 libfreetype6 libdbus-1-3 \
        libxkbcommon0 libxkbcommon-x11-0 \
        libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 \
        libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 \
        curl ca-certificates; \
    rm -rf /var/lib/apt/lists/*

# 1: the fonts and the Python packages of GitHub's test jobs (.github/actions/test-env) instead of the
# workstation's, for `tools/remote_suite.sh --as-github`. Empty: the workstation's.
ARG AS_GITHUB=

# The fonts of the ubuntu-24.04 jobs: what the action installs (Debian's fonts-noto-core and -mono are the
# same version), what the runner image brings (the colour emoji; DejaVu, and Liberation with Chrome), no
# WenQuanYi, and the action's alias for sans-serif. From Ubuntu's snapshot service: the archive
# drops a version when a newer one comes.
RUN set -eu; \
    [ -n "$AS_GITHUB" ] || exit 0; \
    mkdir /tmp/debs; \
    fetch() { \
        curl -fsSL --retry 3 -o "/tmp/debs/${1##*/}" "https://snapshot.ubuntu.com/ubuntu/20261201T000000Z/pool/main/f/$1"; \
        echo "$2  /tmp/debs/${1##*/}" | sha256sum -c -; \
    }; \
    fetch fonts-noto-cjk/fonts-noto-cjk_20230817+repack1-3_all.deb 7d64b985f6fe128c99eae5610d5c047338e572bdcfb2bb09736be01b824a7f6c; \
    fetch fonts-noto-color-emoji/fonts-noto-color-emoji_2.047-0ubuntu0.24.04.1_all.deb b102b62ce6a7313315223cff5e052bdf8fc0ad162c9e961ce0dc2202bc139ce2; \
    fetch fonts-dejavu/fonts-dejavu-core_2.37-8_all.deb 40049660c194f3b8a2541fc7369efebb10e9f94bdac836a2f38fafedd10fa73a; \
    fetch fonts-dejavu/fonts-dejavu-mono_2.37-8_all.deb 8a599d6553307db7ecb795d2f0e5a301e03234afc75c7358b0ba43466454c89a; \
    fetch fonts-liberation/fonts-liberation_2.1.5-3_all.deb 065c2ab1abc9108b17d401016dc594b79750904390f095845c93bb06e1153acc; \
    dpkg --purge fonts-wqy-zenhei; \
    dpkg -i /tmp/debs/*.deb; \
    rm -r /tmp/debs; \
    printf '%s\n' '<?xml version="1.0"?>' '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">' '<fontconfig>' \
        '<alias><family>sans-serif</family><prefer><family>Noto Sans</family></prefer></alias>' \
        '</fontconfig>' > /etc/fonts/conf.d/99-test-fonts.conf; \
    fc-cache -f

# Noto Sans and Noto Sans Mono exactly as the development workstation has them. Debian ships
# Noto Sans 2.004 (2020); the workstation has 2.015, and tests/test_rec_indicator.py counts the
# anti-aliased pixels of its text (7 where it expects more than 15 with the Debian font). The
# files are the hinted ones of the upstream repository at a fixed commit, each checked against its
# SHA-256; they replace the Debian files of the same names so that fontconfig has one candidate.
ARG NOTO_COMMIT=28b15b4b43b7bed62b5cf6e6b0b5ff5846270535
RUN set -eu; \
    [ -z "$AS_GITHUB" ] || exit 0; \
    dir=/usr/local/share/fonts/noto-pinned; mkdir -p "$dir"; \
    base="https://raw.githubusercontent.com/notofonts/notofonts.github.io/${NOTO_COMMIT}/fonts"; \
    fetch() { \
        curl -fsSL --retry 3 -o "$dir/$2.ttf" "$base/$1/hinted/ttf/$2.ttf"; \
        echo "$3  $dir/$2.ttf" | sha256sum -c -; \
        find /usr/share/fonts -name "$2.ttf" -delete; \
    }; \
    fetch NotoSans NotoSans-Regular 478c558ea716033cd60c03438f628dfa75694dcf6b5f6d505a2f05fd2b4f3823; \
    fetch NotoSans NotoSans-Bold 1df075a380fc7cb898acf64c1f7b3b4dd780de3caa860178bf929de35817a913; \
    fetch NotoSans NotoSans-Italic 467e3f89eeca4108bb8710a2b9e0cf2281ac56d5b0609211a83776d0505eecb5; \
    fetch NotoSans NotoSans-BoldItalic 1b602a9d6353be42c91df097a4857b69fa2696f26703d7a33b54a15d87c2622c; \
    fetch NotoSansMono NotoSansMono-Regular 65b5e2b2c4a1fba9ae8be1f026cb35b03dcb8886d9b2a4147054fde12f7e767d; \
    fetch NotoSansMono NotoSansMono-Bold a21ea0ba6ea49fda7b34ca39a504b487f1130885d36e1a4f9f4255b3ba6994bc; \
    fc-cache -f

# The lock decides the versions; poetry only reads it here (export), then pip installs the
# hashed list with --require-hashes --no-deps, the way the Windows and AppImage builds do. Poetry
# lives in a throwaway venv, so it is not in the image.
COPY pyproject.toml poetry.lock /build/
COPY server/requirements.txt server/requirements-dev.txt server/requirements-accounts.txt /build/server/
RUN set -eu; \
    if [ -n "${PIP_INDEX_URL}" ]; then export PIP_INDEX_URL; fi; \
    python -m venv /tmp/poetry-venv; \
    /tmp/poetry-venv/bin/pip install --no-cache-dir 'poetry>=2,<3' poetry-plugin-export; \
    cd /build; \
    /tmp/poetry-venv/bin/poetry export --only main,linux,test -o /tmp/requirements.txt; \
    : "server packages first, the app lock last: where the two pin different versions (idna, protobuf, python-dotenv) the app's win"; \
    [ -n "$AS_GITHUB" ] || pip install --no-cache-dir --require-hashes --no-deps -r /build/server/requirements-dev.txt -r /build/server/requirements-accounts.txt; \
    pip install --no-cache-dir --require-hashes --no-deps -r /tmp/requirements.txt; \
    pip check; \
    rm -rf /tmp/poetry-venv /tmp/requirements.txt /build /root/.cache

# oasdiff, as .github/workflows/server.yml installs it (same version, same SHA-256): the API
# compatibility gate (tests/test_api_compat_gate.py) skips its integration test without it.
RUN set -eu; \
    version=1.42.0; \
    sha256=38e86350eac8a1cb6e0dfe2e87b0fee04ebb44f552e2db693ce7284cbaed9462; \
    curl -fsSL --retry 3 -o /tmp/oasdiff.tar.gz \
        "https://github.com/oasdiff/oasdiff/releases/download/v${version}/oasdiff_${version}_linux_amd64.tar.gz"; \
    echo "${sha256}  /tmp/oasdiff.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/oasdiff.tar.gz -C /usr/local/bin oasdiff; \
    rm /tmp/oasdiff.tar.gz; \
    oasdiff --version

# Tools of GitHub's runner image that tests look for on PATH: without them 10 tests were skipped here that run
# there (9 of tests/test_helm_chart.py, 1 of tests/test_linux_packaging.py). helm is the runner image's version, not
# the pinned one of server.yml. Four tests run here and not there: `opencc` and oasdiff are on PATH.
RUN set -eu; \
    [ -n "$AS_GITHUB" ] || exit 0; \
    apt-get update; \
    apt-get install -y --no-install-recommends zstd; \
    rm -rf /var/lib/apt/lists/*; \
    curl -fsSL --retry 3 -o /tmp/helm.tar.gz https://get.helm.sh/helm-v3.22.1-linux-amd64.tar.gz; \
    echo "896cf63684a42a723d61c980369d6e588330927deb13676ca0d85006dd6da0ea  /tmp/helm.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/helm.tar.gz -C /usr/local/bin --strip-components=1 linux-amd64/helm; \
    rm /tmp/helm.tar.gz; \
    helm version

# No PYTHONUNBUFFERED: tests/test_run_tests_parallel.py reads a nested run's log for lines that
# start with what a test printed, and unbuffered output puts them after the test's name instead.
ENV PYTHONDONTWRITEBYTECODE=1 \
    QT_QPA_PLATFORM=offscreen
WORKDIR /work
