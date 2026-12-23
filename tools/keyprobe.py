# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Print what pynput receives for each key and what WhisperNib's own map makes of it.

Press the keys you want to test; press Esc to quit. Output is mirrored to keyprobe.log
in the repository root.
"""
import argparse
import os
import sys

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(repo, 'src'))


def program_key_map(keyboard, mouse):
    """The program's own map for pynput's two modules, built as PynputBackend.start() builds it."""
    from whisperwriter.key_listener import PynputBackend
    backend = PynputBackend()
    backend.keyboard, backend.mouse = keyboard, mouse
    return backend._build_key_map()


def main(argv=None):
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    # after the help: importing pynput connects to the X server
    from pynput import keyboard, mouse
    key_map = program_key_map(keyboard, mouse)

    def vk_of(k):
        if isinstance(k, keyboard.Key):
            k = k.value
        return getattr(k, 'vk', None)

    by_vk = {}
    for native, code in key_map.items():
        v = vk_of(native)
        if v is not None:
            by_vk.setdefault(v, code)

    with open(os.path.join(repo, 'keyprobe.log'), 'w', encoding='utf-8') as log:
        def out(line):
            print(line, flush=True)
            log.write(line + '\n')
            log.flush()

        out('press keys to test (Esc quits). columns: event | pynput object | vk | WhisperNib map | vk-only match')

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


if __name__ == '__main__':
    main()
