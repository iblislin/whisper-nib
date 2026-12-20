# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The WhisperNib CUDA backend image (#21, server plan Task 17): the upstream speaches CUDA image
# (faster-whisper / CTranslate2 on NVIDIA GPUs) with our defaults, a non-root user, a file-based
# key entrypoint and /licenses. It decodes; the gateway image (deploy/images/gateway) sits in
# front of it and owns the contract, the keys and the limits. Image name: whisper-server:<ver>-cuda.
#
# PROVISIONAL BASE: this takes speaches "as-is". The spike's GPU arm (server plan Task 9) decides
# whether the CUDA image stays as-is, carries a patch, or becomes our own faster-whisper backend;
# until that decision is recorded in docs/server-spike-report.md, treat this definition as the
# working candidate, not a released image.
#
# Build from the repository root:
#
#   docker build -f deploy/images/cuda/Dockerfile \
#       --build-arg WHISPERNIB_VERSION=0.3.0 -t whisper-server:0.3.0-cuda .
#
# BASE_REGISTRY is the registry prefix of the base image (ghcr.io for the public GitHub Container
# Registry); set it to a mirror's prefix to pull through that mirror. The digest pins the bytes
# either way. Refresh it deliberately:
#   docker buildx imagetools inspect ghcr.io/speaches-ai/speaches:0.8.3-cuda
#
# Run (the gateway image is the only thing that should reach port 8000; never publish it):
#   - weights: mount a writable volume at /models (HF_HUB_CACHE=/models/hf), owned by UID 10001
#   - key: mount a file and set WHISPERNIB_BACKEND_KEY_FILE to its path (speaches reads one key,
#     entrypoint.sh turns the file into the API_KEY variable for the server process only)
#   - GPU: one explicit device (Compose `device_ids`, Kubernetes `nvidia.com/gpu: 1`); the image
#     never carries host driver libraries (the old `nvlibs/` workaround is not part of it).
#     entrypoint.sh logs the effective device and refuses to start when the container sees no
#     CUDA device, unless WHISPERNIB_ALLOW_CPU=1 (#30; deploy/compose/README.md, "The GPU is
#     not used")

ARG BASE_REGISTRY=ghcr.io

# Multi-arch index digest of speaches 0.8.3-cuda (CUDA 12.9, cuDNN 9; Ubuntu 24.04), resolved
# 2026-12-09. The speaches sources in it are identical to tag v0.8.3 (commit
# c78b77d5ce56f8c1042f6bc11209697cca2b2445), the same release the CPU spike measured.
FROM ${BASE_REGISTRY}/speaches-ai/speaches@sha256:9abc6968a883e77ead9286c38a6ccf3139dcad518b783deeebb7be2ced50e972

# The release version of this image. Required so every image of a release says which one it is.
# Exactly the forms a release tag carries, like the gateway image: X.Y.Z and X.Y.Z-rc.N (a shell
# glob cannot say "digits only", hence grep).
ARG WHISPERNIB_VERSION
RUN printf '%s\n' "${WHISPERNIB_VERSION}" | grep -Eqx '[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?' \
    || { echo "build-arg WHISPERNIB_VERSION=X.Y.Z or X.Y.Z-rc.N is required" >&2; exit 1; }

# The upstream image's own labels name the Ubuntu base (version "24.04"); ours replace them.
LABEL org.opencontainers.image.title="whisper-server (CUDA backend)" \
      org.opencontainers.image.description="WhisperNib transcription backend for NVIDIA GPUs (speaches, faster-whisper); put whisper-server-gateway in front of it" \
      org.opencontainers.image.source="https://github.com/iblislin/whisper-nib" \
      org.opencontainers.image.licenses="Apache-2.0 AND MIT AND LicenseRef-NVIDIA-CUDA-EULA" \
      org.opencontainers.image.version="${WHISPERNIB_VERSION}"

USER root

# A fixed non-root user. The upstream user (ubuntu, UID 1000) cannot be used by another UID
# because its home is mode 0750; the home is opened for traversal (the virtual environment is
# world-readable) and a user of our own owns the writable places.
RUN groupadd --gid 10001 whispernib \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/whispernib \
               --shell /usr/sbin/nologin whispernib \
    && chmod 0755 /home/ubuntu \
    && install -d -o 10001 -g 10001 -m 0755 /models /models/hf

# /licenses: the Debian copyright file of every installed package (NVIDIA CUDA runtime, cuDNN,
# cuBLAS, ffmpeg and its libraries, the Ubuntu base), the licence files of the Python packages
# in speaches' virtual environment, and a list of them. Collected at build time from what is
# actually installed, so it cannot drift from the base image.
RUN mkdir -p /licenses/debian /licenses/python-packages \
    && for d in /usr/share/doc/*/; do \
         pkg="$(basename "$d")"; \
         if [ -f "$d/copyright" ]; then \
           mkdir -p "/licenses/debian/$pkg" && cp -L "$d/copyright" "/licenses/debian/$pkg/copyright"; \
         fi; \
       done
RUN site=/home/ubuntu/speaches/.venv/lib/python3.12/site-packages \
    && ls "$site" | sed -n 's/\.dist-info$//p' | sort > /licenses/python-packages.txt \
    && for d in "$site"/*.dist-info; do \
         name="$(basename "$d" .dist-info)"; \
         find "$d" -type f \( -iname 'LICEN[CS]E*' -o -iname 'COPYING*' -o -iname 'NOTICE*' \) \
           -exec sh -c 'mkdir -p "/licenses/python-packages/$0" && cp "$@" "/licenses/python-packages/$0/"' "$name" {} +; \
       done

COPY LICENSE NOTICE /licenses/
COPY deploy/images/cuda/licenses/ /licenses/
COPY --chmod=0755 deploy/images/cuda/entrypoint.sh /usr/local/bin/whisper-server-backend

# Our defaults, over speaches' (its own defaults are debug logging and the web UI on). Device,
# compute type and the model are left to the operator and to the gateway; nothing here names a
# model, a key or a host. HF_HUB_CACHE points at the volume the operator mounts.
ENV HOME=/home/whispernib \
    LOG_LEVEL=info \
    ENABLE_UI=false \
    HF_HUB_CACHE=/models/hf \
    HF_HUB_DISABLE_TELEMETRY=1 \
    WHISPERNIB_VERSION=${WHISPERNIB_VERSION}

WORKDIR /home/ubuntu/speaches
USER 10001:10001
EXPOSE 8000

# speaches' /health sits behind its key, so the probe is a TCP connect: it says "listening", not
# "model loaded" (the gateway's /health reports readiness, server plan Task 10).
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import socket; socket.create_connection(('127.0.0.1', 8000), 4).close()"]

ENTRYPOINT ["/usr/local/bin/whisper-server-backend"]
# The upstream command; setting ENTRYPOINT clears the inherited CMD, so it is repeated here.
CMD ["uvicorn", "--factory", "speaches.main:create_app"]
