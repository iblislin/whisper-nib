# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The training container, `breeze-train:cu124`: every pipeline_*.sh and launch_*.sh here runs in it, and
# tools/streaming-c/part2_train.py did. The instructions are those of the image that trained the rounds; only
# comments were changed when it came into the repository (#288).
#
#   docker build -t breeze-train:cu124 tools/gpu-train
#
# Before the build, put nvlibs/ beside this file (not in the repository, they belong to the NVIDIA driver): the
# libraries of the computer's own driver that an old nvidia-container-cli does not hand to a container,
#   libcudadebugger libnvidia-allocator libnvidia-cfg libnvidia-gpucomp libnvidia-ml libnvidia-nvvm
#   libnvidia-pkcs11-openssl3 libnvidia-pkcs11 libnvidia-ptxjitcompiler      (each as .so.<driver version>)
# They must be of the driver that runs, so the image has to be built again after a driver update.
#
# A build today does not give the same image: apt and the packages that nothing here pins move on. What the
# rounds ran with is the image itself, id f0136a35656c.
FROM nvidia/cuda:12.4.1-cudnn-runtime-ubuntu22.04

# nvidia-container-cli 1.2.0 puts no compute driver libraries into a container unless these two are set. The base
# image sets them already; they stay in case the base changes.
ENV NVIDIA_VISIBLE_DEVICES=all
ENV NVIDIA_DRIVER_CAPABILITIES=compute,utility
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3.10 python3-pip python3.10-venv ffmpeg git curl \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3.10 /usr/bin/python

RUN python3 -m pip install --no-cache-dir --upgrade pip

# torch 2.5.1 is the last release whose cu124 wheels still have the kernels of a V100 (sm_70). A V100 has no
# bf16, so everything runs in fp16.
RUN pip install --no-cache-dir \
        torch==2.5.1 torchaudio==2.5.1 \
        --index-url https://download.pytorch.org/whl/cu124

# ctranslate2 >= 4.5.0 needs cuDNN 9, which the base image has. transformers 4.57.6 is the last 4.x:
# ctranslate2 4.8.2's converter passes `dtype=` to from_pretrained, which transformers has since 4.56.
RUN pip install --no-cache-dir \
        transformers==4.57.6 \
        peft==0.21.0 \
        accelerate==1.1.1 \
        datasets==3.1.0 \
        soundfile==0.12.1 \
        librosa==0.10.2.post1 \
        jiwer==3.0.5 \
        opencc-python-reimplemented==0.1.7 \
        faster-whisper==1.2.1 \
        ctranslate2==4.8.2

ENV HF_HOME=/root/.cache/huggingface
ENV TRANSFORMERS_CACHE=/root/.cache/huggingface

# The driver's libraries, see the top. ctranslate2 needs libnvidia-ptxjitcompiler for its kernels.
COPY nvlibs/ /usr/lib/x86_64-linux-gnu/
RUN ldconfig && ldconfig -p | grep -cE "libnvidia-gpucomp|libnvidia-nvvm|libnvidia-ptxjitcompiler"

WORKDIR /work
CMD ["/bin/bash"]
