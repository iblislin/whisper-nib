# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
FROM python:3.11-slim-bookworm

# 官方 nvidia/cuda image 都內建這兩個 env var，nvidia-container-cli 靠它們決定
# --gpus all 時要注入哪些能力；純 python base image 沒有，舊版 cli（1.2.0）
# 對缺少宣告的容器不會注入 compute 相關驅動（libcuda.so.1 等），實測
# cudaDriverGetVersion 直接讀回 0（不是版本不夠，是驅動根本沒被注入）。
ENV NVIDIA_VISIBLE_DEVICES=all
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# ctranslate2 (faster-whisper's backend) does not bundle CUDA -- it dynamically
# loads cuBLAS/cuDNN at runtime, so these pip wheels are the actual CUDA
# runtime, independent of the host driver's reported CUDA version. Pinned
# below cuDNN 9: faster-whisper does not support it yet (same note as
# whisper-writer's own README).
RUN pip install --no-cache-dir \
    faster-whisper==1.0.2 \
    ctranslate2==4.2.1 \
    fastapi==0.111.0 \
    "uvicorn[standard]==0.29.0" \
    python-multipart==0.0.9 \
    requests \
    nvidia-cublas-cu12==12.4.5.8 \
    nvidia-cudnn-cu12==8.9.7.29

ENV LD_LIBRARY_PATH=/usr/local/lib/python3.11/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.11/site-packages/nvidia/cudnn/lib
ENV HF_HOME=/root/.cache/huggingface

# 補上主機 nvidia-container-toolkit（nvidia-container-cli 1.2.0，2020 年版）
# 沒注入的驅動元件 -- 跟 other-gpu-project/build-ctx/Dockerfile.gpufix 是同一個修法、
# 同一批 .so（驅動版本 580.105.08）。主機驅動升級時要跟著重建。
COPY nvlibs/ /usr/lib/x86_64-linux-gnu/
RUN ldconfig && ldconfig -p | grep -cE "libnvidia-gpucomp|libnvidia-nvvm"

COPY server.py keyauth.py /app/
WORKDIR /app

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
