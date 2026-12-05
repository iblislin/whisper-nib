# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Console-less launcher for running the model locally on this Windows box's GPU.

start-whisperwriter.ps1 is for the remote-API setup and needs no CUDA. Running
locally needs the pip-installed CUDA 12 / cuDNN 9 DLLs on PATH, and pythonw has
no stdout/stderr, so both are redirected to whisperwriter.log (tqdm crashes on a
None stream while huggingface_hub downloads).
"""

import os
import subprocess
import sys
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE)

nvidia = os.path.join(BASE, ".venv", "Lib", "site-packages", "nvidia")
if os.path.isdir(nvidia):
    dll_dirs = [os.path.join(root, "bin") for root, dirs, _ in os.walk(nvidia) if "bin" in dirs]
    os.environ["PATH"] = os.pathsep.join(dll_dirs + [os.environ.get("PATH", "")])

os.environ["PYTHONIOENCODING"] = "utf-8"

log = open(os.path.join(BASE, "whisperwriter.log"), "a", encoding="utf-8", buffering=1)
if sys.stdout is None:
    sys.stdout = log
if sys.stderr is None:
    sys.stderr = log

log.write(f"\n===== WhisperWriter start {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")

# sys.executable is the venv's pythonw.exe; python.exe would open an empty console window.
sys.exit(subprocess.run([sys.executable, "-u", os.path.join("src", "main.py")], stdout=log, stderr=log).returncode)
