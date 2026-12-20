# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The WhisperNib Vulkan backend image (#21, server plan Task 17): LocalAI's Vulkan image with its
# whisper.cpp backend pre-installed by digest, for AMD and Intel GPUs. The gateway image
# (deploy/images/gateway) sits in front of it. Image name: whisper-server:<ver>-vulkan.
#
# NOT YET RELEASED. The maintainer's decision (2026-12-09): the Vulkan image ships only if its
# accuracy and latency are measured on a real AMD or Intel GPU (server plan Task 9 S3 and Task 20);
# otherwise it slips to 0.3.1. This definition builds and is checked statically in CI, but it has
# not been run on a GPU, so CI does not publish it and nothing may call it a release artefact.
#
# Build from the repository root:
#
#   docker build -f deploy/images/vulkan/Dockerfile \
#       --build-arg WHISPERNIB_VERSION=0.3.0 -t whisper-server:0.3.0-vulkan .
#
# BASE_REGISTRY is the registry prefix of the LocalAI image (docker.io for Docker Hub) and
# BACKEND_REGISTRY that of the whisper.cpp backend image (quay.io); set either to a mirror's
# prefix to pull through it. The digests pin the bytes either way.
#
# Run: GPU through `/dev/dri` (Compose `devices`) plus the host's render group. LocalAI's own
# account system stays off; its one static API key is the secret shared with the gateway,
# mounted as /configuration/api_keys.json (a JSON list with that single key), see
# docs/server-auth-evaluation.md. Do not publish port 8080. Weights and the model config
# (a LocalAI model YAML naming a ggml file) are mounted at /models at run time.

ARG BASE_REGISTRY=docker.io
ARG BACKEND_REGISTRY=quay.io

# LocalAI v5.2.0 "gpu-vulkan" multi-arch index (image revision 238b1cbdb5d3c60cb33e62f3afef347c520a6921,
# the v5.2.0 tag commit), resolved 2026-12-09.
FROM ${BASE_REGISTRY}/localai/localai@sha256:07269dbed7b28d362c9a981c598733865cb69109b6872dcc7356d55e846fccc5

ARG BACKEND_REGISTRY
# Exactly the forms a release tag carries, like the gateway image: X.Y.Z and X.Y.Z-rc.N (a shell
# glob cannot say "digits only", hence grep).
ARG WHISPERNIB_VERSION
RUN printf '%s\n' "${WHISPERNIB_VERSION}" | grep -Eqx '[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?' \
    || { echo "build-arg WHISPERNIB_VERSION=X.Y.Z or X.Y.Z-rc.N is required" >&2; exit 1; }

LABEL org.opencontainers.image.title="whisper-server (Vulkan backend)" \
      org.opencontainers.image.description="WhisperNib transcription backend for AMD and Intel GPUs (LocalAI, whisper.cpp); put whisper-server-gateway in front of it" \
      org.opencontainers.image.source="https://github.com/iblislin/whisper-nib" \
      org.opencontainers.image.licenses="Apache-2.0 AND MIT" \
      org.opencontainers.image.version="${WHISPERNIB_VERSION}"

# The whisper.cpp backend (LocalAI's separate OCI image, v5.2.0-gpu-vulkan-whisper), installed at
# build time by digest so the server never fetches a backend from the moving gallery at run time.
# LocalAI warns that an OCI backend is installed without signature verification; the digest is
# the pin. Installed as the image's own user (UID 10001) so /backends stays owned by it.
USER 10001:10001
RUN LOCALAI_BACKENDS_PATH=/backends LOCALAI_MODELS_PATH=/models LOCALAI_CONFIG_DIR=/configuration \
    LOCALAI_DATA_PATH=/data HOME=/data/home \
    /local-ai backends install \
      "oci://${BACKEND_REGISTRY}/go-skynet/local-ai-backends@sha256:783290baebc083546c580c6b92b4da6cdbf17cf2b989de2d6dfb433584511d1c" \
      whisper

USER root

# /licenses: the Debian copyright file of every installed package (Mesa and the Vulkan loader
# among them), LocalAI's and whisper.cpp's licences, and our own.
RUN mkdir -p /licenses/debian \
    && for d in /usr/share/doc/*/; do \
         pkg="$(basename "$d")"; \
         if [ -f "$d/copyright" ]; then \
           mkdir -p "/licenses/debian/$pkg" && cp -L "$d/copyright" "/licenses/debian/$pkg/copyright"; \
         fi; \
       done
COPY LICENSE NOTICE /licenses/
COPY deploy/images/vulkan/licenses/ /licenses/

# Our defaults: quieter logs than LocalAI's, and no key, model or host named here.
ENV LOCALAI_LOG_LEVEL=info \
    WHISPERNIB_VERSION=${WHISPERNIB_VERSION}

# The upstream entrypoint starts as root only to fix the ownership of its data folders, then
# drops to UID 10001 (setpriv); a container started with a non-root user (Kubernetes
# runAsUser, docker --user) skips that and is left alone. Either way LocalAI runs as UID 10001.
# The config volume must be readable by UID 10001.
USER 10001:10001

# /readyz is public and has an empty body (docs/server-spike-report.md).
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["curl", "-fsS", "-o", "/dev/null", "http://127.0.0.1:8080/readyz"]

CMD ["run"]
