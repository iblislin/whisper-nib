# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Print what pynput receives for each key and what WhisperWriter's own map makes of it.

Press the keys you want to test; press Esc to quit. Output is mirrored to keyprobe.log
in the repository root.
"""
import os
import sys

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(repo, 'src'))

from pynput import keyboard, mouse
from whisperwriter.key_listener import PynputBackend

backend = PynputBackend()
# Same two attributes PynputBackend.start() sets before building its map.
backend.keyboard = keyboard
backend.mouse = mouse
key_map = backend._create_key_map()


def vk_of(k):
    if isinstance(k, keyboard.Key):
        k = k.value
    return getattr(k, 'vk', None)


by_vk = {}
for native, code in key_map.items():
    v = vk_of(native)
    if v is not None:
        by_vk.setdefault(v, code)

log = open(os.path.join(repo, 'keyprobe.log'), 'w', encoding='utf-8')


def out(line):
    print(line, flush=True)
    log.write(line + '\n'); log.flush()


out('press keys to test (Esc quits). columns: event | pynput object | vk | WhisperWriter map | vk-only match')


def show(key, what):
    mapped = key_map.get(key)
    vk = vk_of(key)
    vk_match = by_vk.get(vk) if mapped is None else '-'
    out(f'{what:7} | {key!r:32} | vk={vk!s:5} | map={mapped} | vk-match={vk_match}')


def on_press(key):
    show(key, 'press')


def on_release(key):
    show(key, 'release')
    if key == keyboard.Key.esc:
        return False


with keyboard.Listener(on_press=on_press, on_release=on_release) as listener:
    listener.join()
out('done')
