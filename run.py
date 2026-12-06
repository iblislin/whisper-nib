# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Launcher for users who start the program as `python run.py` from the repository root.

It loads a `.env` file from the working directory (it matters when the API backend is used) and
runs `src/main.py` in a child process. There is deliberately no main guard, the child's exit
status is not passed on, and arguments given to this script are not forwarded; `bin/whisperwriter`
starts `src/main.py` directly instead.
"""
import os
import subprocess
import sys

from dotenv import load_dotenv

print('Starting WhisperWriter...')
load_dotenv()
subprocess.run([sys.executable, os.path.join('src', 'main.py')])
