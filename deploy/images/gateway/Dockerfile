# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The WhisperNib gateway image (#21, server plan Task 17): server/gateway/ plus the app's
# src/whisperwriter/postprocess.py, on python:3.14-slim. It does no decoding; it talks to a
# backend container (the CUDA or Vulkan image) over HTTP. Image name: whisper-server-gateway:<ver>.
#
# Build from the repository root (the build context is the whole checkout; the allow-list in
# Dockerfile.dockerignore next to this file sends only what the image needs):
#
#   docker build -f deploy/images/gateway/Dockerfile \
#       --build-arg WHISPERNIB_VERSION=0.3.0 -t whisper-server-gateway:0.3.0 .
#
# BASE_REGISTRY is the registry prefix of the base image (docker.io for the public Docker Hub);
# set it to a pull-through mirror's prefix to pull through that mirror. The digest below pins the
# bytes either way. Refresh the digest deliberately (a base-image update is a reviewed change):
#   docker buildx imagetools inspect docker.io/library/python:3.14-slim
#
# No key, weight or secret goes into the image: keys come from a mounted file or key store at run
# time (WHISPERNIB_KEY_FILE / WHISPERNIB_KEY_DB), see server/README.md.

ARG BASE_REGISTRY=docker.io

# Multi-arch index digest of python:3.14-slim (Debian 13 "trixie"), resolved 2026-12-10.
FROM ${BASE_REGISTRY}/library/python:3.14-slim@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build

# The locked, hash-checked dependency set only: --require-hashes together with --no-deps makes pip
# install exactly the files in server/requirements.txt and nothing it did not list.
COPY server/requirements.txt ./requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --require-hashes --no-deps -r requirements.txt

# Collect the licence files of the installed Python packages for /licenses (written once the
# build knows what was installed, so it cannot drift from requirements.txt).
RUN mkdir -p /licenses/python-packages \
    && /opt/venv/bin/python -m pip list --format=freeze > /licenses/python-packages.txt \
    && for d in /opt/venv/lib/python3.14/site-packages/*.dist-info; do \
         name="$(basename "$d" .dist-info)"; \
         find "$d" -type f \( -iname 'LICEN[CS]E*' -o -iname 'COPYING*' -o -iname 'NOTICE*' \) \
           -exec sh -c 'mkdir -p "/licenses/python-packages/$0" && cp "$@" "/licenses/python-packages/$0/"' "$name" {} +; \
       done

FROM ${BASE_REGISTRY}/library/python:3.14-slim@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58

# The release version the gateway reports on /health. Required: a gateway that cannot say which
# release it is refuses to start (server/gateway/version.py), so fail the build instead. Exactly
# the forms a release tag carries, like version.py: X.Y.Z and X.Y.Z-rc.N (a shell glob cannot say
# "digits only", hence grep).
ARG WHISPERNIB_VERSION
RUN printf '%s\n' "${WHISPERNIB_VERSION}" | grep -Eqx '[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?' \
    || { echo "build-arg WHISPERNIB_VERSION=X.Y.Z or X.Y.Z-rc.N is required" >&2; exit 1; }

LABEL org.opencontainers.image.title="whisper-server-gateway" \
      org.opencontainers.image.description="WhisperNib transcription gateway: API keys, limits, post-processing in front of a decoding backend" \
      org.opencontainers.image.source="https://github.com/iblislin/whisper-nib" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${WHISPERNIB_VERSION}"

# Non-root, fixed UID/GID so a mounted key store or secret can be given to it.
RUN groupadd --gid 10001 whispernib \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
               --shell /usr/sbin/nologin whispernib \
    && install -d -o 10001 -g 10001 -m 0700 /var/lib/whisper-nib

COPY --from=build /opt/venv /opt/venv
COPY --from=build /licenses /licenses
COPY LICENSE NOTICE /licenses/
COPY server/keyauth.py /app/keyauth.py
COPY server/gateway/ /app/gateway/
# The gateway imports only the pure content steps of the app, never the app's other modules;
# postprocess.py reads the built-in OpenCC keep list (a JSON file) when it is imported, and
# imports numerals.py (the numerals_to_digits rules, #5) and taiwan_script.py with its tables (#303).
COPY src/whisperwriter/__init__.py src/whisperwriter/postprocess.py src/whisperwriter/numerals.py src/whisperwriter/taiwan_script.py src/whisperwriter/opencc_tables.json src/whisperwriter/opencc_builtin_keep.json /app/whisperwriter/

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    WHISPERNIB_VERSION=${WHISPERNIB_VERSION} \
    WHISPERNIB_HOST=0.0.0.0 \
    WHISPERNIB_PORT=8000

# Inside the container the gateway must listen on every interface or the published port could not
# reach it; what limits exposure is the publish address (127.0.0.1 in the Compose project) and
# the key, not this bind.
EXPOSE 8000
WORKDIR /app
USER 10001:10001

# /health is public and answers while a decode runs (server plan, Concurrency).
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

CMD ["python", "-m", "gateway.app"]
