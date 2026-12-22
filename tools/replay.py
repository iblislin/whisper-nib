# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Replay a saved recording through the same API path WhisperNib uses, and time it.

    python tools/replay.py              # newest file in recordings/
    python tools/replay.py NAME.wav     # a specific one
    python tools/replay.py NAME.wav 5   # send it 5 times
"""
import os
import sys
import time

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(repo)
sys.path.insert(0, os.path.join(repo, 'src'))

from dotenv import load_dotenv
load_dotenv(os.path.join(repo, '.env'))

from whisperwriter import audio_clip
from whisperwriter.utils import ConfigManager
from whisperwriter.transcription import RECORDINGS_DIR, transcribe_api, post_process_transcription

ConfigManager.initialize()
names = sorted(f for f in os.listdir(RECORDINGS_DIR) if audio_clip.is_clip_name(f))
name = sys.argv[1] if len(sys.argv) > 1 else names[-1]
repeat = int(sys.argv[2]) if len(sys.argv) > 2 else 1
audio = audio_clip.read_model(os.path.join(RECORDINGS_DIR, name))

for i in range(repeat):
    t = time.monotonic()
    text = post_process_transcription(transcribe_api(audio))
    line = f'{name}  run {i}: {time.monotonic() - t:6.2f}s  {text}\n'
    sys.stdout.buffer.write(line.encode('utf-8'))
    sys.stdout.flush()
