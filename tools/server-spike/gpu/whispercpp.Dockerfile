# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# SPIKE ONLY (#41), not a released image: whisper.cpp v1.9.6 with our patches (packaging/whisper.cpp)
# as a CUDA server, to measure it behind the gateway. No key check and no non-root user of its own.
#
#   docker build -f tools/server-spike/gpu/whispercpp.Dockerfile -t wn41-whispercpp <context>
#
# The context is a folder with `whisper.cpp/`, the patched source tree (tools/server-spike/gpu/
# README.md); CUDA_REGISTRY is a registry prefix, for a mirror.
#
# The GPU architectures are ggml's own list for a distributed build (Maxwell to Hopper with
# CUDA 12.4), not only the card that is measured, so the image size is an honest one.
ARG CUDA_REGISTRY=docker.io
FROM ${CUDA_REGISTRY}/nvidia/cuda:12.4.1-devel-ubuntu22.04 AS build
RUN apt-get update && apt-get install -y --no-install-recommends cmake
COPY whisper.cpp/ /src/
ARG JOBS=16
# ggml's list has machine code for two generations only (86, 89); every other card compiles the
# kernels at the first start, which took more than two minutes on a V100. This one has machine code
# for Pascal to Hopper: --build-arg CUDA_ARCHITECTURES="61-real;70-real;75-real;80-real;86-real;89-real;90"
ARG CUDA_ARCHITECTURES=
RUN cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release \
        ${CUDA_ARCHITECTURES:+"-DCMAKE_CUDA_ARCHITECTURES=${CUDA_ARCHITECTURES}"} -DBUILD_SHARED_LIBS=OFF \
        -DGGML_CUDA=ON -DGGML_CUDA_NCCL=OFF -DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON \
        -DWHISPER_BUILD_TESTS=OFF \
    && cmake --build /build --target whisper-server -j "${JOBS}" \
    && strip /build/bin/whisper-server \
    && mkdir -p /out/lib \
    && cp /build/bin/whisper-server /out/ \
    && for l in libcudart.so.12 libcublas.so.12 libcublasLt.so.12; do \
           cp -L "/usr/local/cuda/lib64/$l" /out/lib/; done \
    && cp -L "$(ldconfig -p | awk '/libgomp.so.1 /{print $NF; exit}')" /out/lib/

FROM ${CUDA_REGISTRY}/nvidia/cuda:12.4.1-base-ubuntu22.04
COPY --from=build /out/lib/ /opt/whisper/lib/
COPY --from=build /out/whisper-server /opt/whisper/whisper-server
ENV LD_LIBRARY_PATH=/opt/whisper/lib
EXPOSE 8080
ENTRYPOINT ["/opt/whisper/whisper-server", "--host", "0.0.0.0", "--port", "8080"]
