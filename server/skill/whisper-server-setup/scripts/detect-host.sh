#!/usr/bin/env bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Read-only survey of the host a WhisperNib server is about to be installed on: container
# runtime, GPU and what lets a container use it, free ports, memory and disk. It prints facts and
# a one-line verdict per check; it changes nothing, installs nothing and reads no secret (it
# prints no environment, no container configuration and no file contents).
#
#   detect-host.sh [port ...]       ports default to the Compose defaults: 18180 18182
#
# Exit code: always 0; read the lines. A line starting `BLOCK` is something the install cannot
# get past without the user's decision (a missing runtime); `WARN` is something to tell the user.
set -u

ports=("$@")
[ "${#ports[@]}" -gt 0 ] || ports=(18180 18182)

say() { printf '%s\n' "$*"; }

say "== host"
say "os: $(uname -sr)"
say "cpus: $(nproc 2>/dev/null || echo '?')"
if [ -r /proc/meminfo ]; then
    say "memory: $(awk '/MemTotal/ {t=$2} /MemAvailable/ {a=$2} END {printf "%.1f GiB total, %.1f GiB available", t/1048576, a/1048576}' /proc/meminfo)"
fi

say "== container runtime"
if command -v docker >/dev/null 2>&1; then
    if docker info >/dev/null 2>&1; then
        say "docker: $(docker version --format '{{.Server.Version}}' 2>/dev/null)"
    else
        say "BLOCK docker is installed but the daemon is not reachable by this user (not running, or not in the docker group)"
    fi
    if docker compose version >/dev/null 2>&1; then
        say "compose: $(docker compose version --short 2>/dev/null)"
    else
        say "BLOCK the Docker Compose plugin is missing (docker compose version fails)"
    fi
else
    say "BLOCK docker is not installed"
fi
if command -v kubectl >/dev/null 2>&1; then
    say "kubectl present (the Helm chart is not published in 0.3.0; use Compose on one host)"
fi

say "== GPU"
nvidia=0
if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia=1
    nvidia-smi -L 2>&1 | sed 's/ (UUID: [^)]*)//' | head -8
    nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv,noheader 2>/dev/null |
        sed 's/^/gpu memory (index, used, total): /'
    say "driver: $(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1)"
else
    say "no nvidia-smi: no NVIDIA driver on this host"
fi
if [ "$nvidia" = 1 ]; then
    toolkit=0
    for bin in nvidia-ctk nvidia-container-runtime nvidia-container-cli; do
        if command -v "$bin" >/dev/null 2>&1; then
            toolkit=1
            say "toolkit binary: $bin"
        fi
    done
    if command -v docker >/dev/null 2>&1 && docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia; then
        toolkit=1
        say "docker runtime: nvidia registered"
    fi
    if [ -d /etc/cdi ] || [ -d /var/run/cdi ]; then
        ls /etc/cdi /var/run/cdi 2>/dev/null | sed 's/^/cdi spec: /'
    fi
    if [ "$toolkit" = 0 ]; then
        say "WARN an NVIDIA GPU is present but the NVIDIA Container Toolkit is not: containers cannot use the GPU (installing a system package needs the user's yes; the CPU variant works without it)"
    else
        say "next: docker run --rm --gpus device=<N> ubuntu:24.04 nvidia-smi -L   (the README's check; it pulls an image)"
    fi
fi
if [ -d /dev/dri ]; then
    say "/dev/dri: $(ls /dev/dri 2>/dev/null | tr '\n' ' ')(AMD / Intel path; the Vulkan image is a preview and not released in 0.3.0)"
fi

say "== ports (listening on this host)"
listing=$( (ss -ltnH 2>/dev/null || netstat -ltn 2>/dev/null | tail -n +3) | awk '{print $4}')
for p in "${ports[@]}"; do
    if printf '%s\n' "$listing" | grep -Eq "[:.]${p}\$"; then
        say "WARN port $p is already in use; pick another in .env (PORT, ACCOUNTS_PORT)"
    else
        say "port $p: free"
    fi
done

say "== disk (the images are a few GiB; model weights are on top)"
df -h --output=target,avail "${HOME:-/}" 2>/dev/null | tail -1 | sed 's/^/home: /'
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
    docker info --format 'docker root: {{.DockerRootDir}}' 2>/dev/null
    say "containers already running: $(docker ps -q 2>/dev/null | wc -l | tr -d ' ') (not listed: they are not yours to touch)"
fi
