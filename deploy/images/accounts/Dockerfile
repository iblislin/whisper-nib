# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The WhisperNib account service image (#43): web sign-in with an OpenID Connect provider and
# self-service API keys (server/accounts/, its templates and the vendored Fomantic-UI assets),
# on python:3.14-slim. It writes the key store the gateway reads, so the two share one SQLite
# file on a volume. Image name: whisper-server-accounts:<ver>. It has no GPU and no decoding.
#
# Build from the repository root (the build context is the whole checkout; the allow-list in
# Dockerfile.dockerignore next to this file sends only what the image needs):
#
#   docker build -f deploy/images/accounts/Dockerfile \
#       --build-arg WHISPERNIB_VERSION=0.3.0 -t whisper-server-accounts:0.3.0 .
#
# BASE_REGISTRY is the registry prefix of the base image (docker.io for the public Docker Hub);
# set it to a pull-through mirror's prefix to pull through that mirror. The digest below pins the
# bytes either way, and is the same one the gateway image uses. Refresh both together:
#   docker buildx imagetools inspect docker.io/library/python:3.14-slim
#
# No client secret, session secret or key goes into the image: the provider list, its client
# secret files and the session secret are mounted at run time (server/accounts/config.py,
# deploy/compose/README.md).

ARG BASE_REGISTRY=docker.io

# Multi-arch index digest of python:3.14-slim (Debian 13 "trixie"), resolved 2026-12-10.
FROM ${BASE_REGISTRY}/library/python:3.14-slim@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58 AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build

# The locked, hash-checked dependency sets only: the gateway's lock plus what the account
# service adds on top of it (requirements-accounts.txt is constrained by requirements.txt).
# --require-hashes together with --no-deps makes pip install exactly the files listed and
# nothing it did not list.
COPY server/requirements.txt server/requirements-accounts.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/python -m pip install --require-hashes --no-deps \
         -r requirements.txt -r requirements-accounts.txt

# Collect the licence files of the installed Python packages for /licenses (written once the
# build knows what was installed, so it cannot drift from the two lock files). Babel also carries
# the Unicode CLDR data, whose licence sits beside the data, not in its dist-info.
RUN mkdir -p /licenses/python-packages \
    && cp /opt/venv/lib/python3.14/site-packages/babel/locale-data/LICENSE.unicode \
          /licenses/LICENSE-Unicode-CLDR.txt \
    && /opt/venv/bin/python -m pip list --format=freeze > /licenses/python-packages.txt \
    && for d in /opt/venv/lib/python3.14/site-packages/*.dist-info; do \
         name="$(basename "$d" .dist-info)"; \
         find "$d" -type f \( -iname 'LICEN[CS]E*' -o -iname 'COPYING*' -o -iname 'NOTICE*' \) \
           -exec sh -c 'mkdir -p "/licenses/python-packages/$0" && cp "$@" "/licenses/python-packages/$0/"' "$name" {} +; \
       done

FROM ${BASE_REGISTRY}/library/python:3.14-slim@sha256:38252129834048ebaf378a26f982717f92dc6328708291e8638eb3d9c5940e58

# The release this image belongs to: a label, so `docker inspect` says which one it is. Required
# for the same reason as in the gateway image: an image that cannot say which release it is
# should not be built. Exactly the forms a release tag carries, like the gateway image: X.Y.Z and
# X.Y.Z-rc.N (a shell glob cannot say "digits only", hence grep).
ARG WHISPERNIB_VERSION
RUN printf '%s\n' "${WHISPERNIB_VERSION}" | grep -Eqx '[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?' \
    || { echo "build-arg WHISPERNIB_VERSION=X.Y.Z or X.Y.Z-rc.N is required" >&2; exit 1; }

LABEL org.opencontainers.image.title="whisper-server-accounts" \
      org.opencontainers.image.description="WhisperNib account service: OpenID Connect sign-in and self-service API keys for the transcription gateway" \
      org.opencontainers.image.source="https://github.com/iblislin/whisper-nib" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${WHISPERNIB_VERSION}"

# Non-root, fixed UID/GID (the same as the gateway's) so the key store volume they share can be
# written by both.
RUN groupadd --gid 10001 whispernib \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
               --shell /usr/sbin/nologin whispernib \
    && install -d -o 10001 -g 10001 -m 0700 /var/lib/whisper-nib

COPY --from=build /opt/venv /opt/venv
COPY --from=build /licenses /licenses
COPY LICENSE NOTICE /licenses/
# The account service imports the gateway's key store and accounting modules (the one schema both
# processes use), the public-address rule both services apply (publicurl.py) and the key-file
# helper those import; nothing else of the gateway.
COPY server/keyauth.py /app/keyauth.py
COPY server/gateway/__init__.py server/gateway/keys.py server/gateway/accounting.py server/gateway/publicurl.py /app/gateway/
# The service with its templates and its static files (the Fomantic-UI CSS and fonts, the icons,
# the logo, each with its licence beside it).
COPY server/accounts/ /app/accounts/

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    WHISPERNIB_ACCOUNTS_HOST=0.0.0.0 \
    WHISPERNIB_ACCOUNTS_PORT=8002

# Inside the container the service must listen on every interface or the published port could
# not reach it; what limits exposure is the publish address and the reverse proxy in front.
EXPOSE 8002
WORKDIR /app
USER 10001:10001

# /health answers without a session and shows no data.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8002/health', timeout=4)"]

CMD ["python", "-m", "accounts.app"]
