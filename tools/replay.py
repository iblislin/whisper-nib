# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Replay a saved recording through the same API path WhisperNib uses, and time it.

    python tools/replay.py              # newest file in recordings/
    python tools/replay.py NAME.wav     # a specific one
    python tools/replay.py NAME.wav 5   # send it 5 times
"""
import argparse
import os
import sys
import time

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(repo, 'src'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('name', nargs='?', help='a file of the recordings folder (default: the newest)')
    parser.add_argument('times', nargs='?', type=int, default=1, help='how often it is sent (default 1)')
    a = parser.parse_args(argv)

    os.chdir(repo)
    import dotenv
    dotenv.load_dotenv(os.path.join(repo, '.env'))
    from whisperwriter import audio_clip
    from whisperwriter.transcription import post_process_transcription, recordings_dir, transcribe_api
    from whisperwriter.utils import ConfigManager

    ConfigManager.initialize()
    folder = recordings_dir()
    name = a.name or max((f for f in os.listdir(folder) if audio_clip.is_clip_name(f)), default=None)
    if name is None:
        parser.error(f'no recording in {folder}')
    audio = audio_clip.read_model(os.path.join(folder, name))

    for i in range(a.times):
        t = time.monotonic()
        text = post_process_transcription(transcribe_api(audio))
        print(f'{name}  run {i}: {time.monotonic() - t:6.2f}s  {text}', flush=True)


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')        # the text is Chinese, a Windows console may not be
    main()
