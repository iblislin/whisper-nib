# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The folder that tools/app-audio/build.sh leaves (#376), for the tests that stage a Windows package or
write its notices: neither goes on without it. Also what the helper answers in a self-test. Synthetic only:
the exe is a few bytes, and each licence text is one line that names its crate.
"""
import os

EXE = 'app-audio-helper.exe'
CONTENT = b'MZ app-audio helper'
SOURCE = ('rust: 1.100.1\nmingw-w64: 10.0.0-3 mingw-w64/10.0.0-3\n'
          'gcc: 12.2.0-14+deb12u1+25.2+b1 gcc-mingw-w64/25.2\n')
RUST = ('COPYRIGHT', 'LICENSE-MIT', 'LICENSE-APACHE', 'IN-TREE-FILES.txt', 'Unicode-3.0.txt', 'LLVM-exception.txt')


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def write_folder(root):
    """Makes `root`, with the exe, and returns it."""
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, EXE), 'wb') as f:
        f.write(CONTENT)
    return root


def answers(version, service=True):
    """What a passing self-test says of the helper: on a Windows with or without the audio service."""
    probe = {'os_major': 10, 'os_minor': 0, 'os_build': 20348, 'supported': service,
             'stage': 'ok' if service else 'initialize'}
    if not service:
        probe |= {'message': 'words of Windows', 'hresult': '0x88890010', 'hint': 'audio_service_not_running'}
    recording = {'seconds': 1.0, 'format': [48000, 2], 'events': ['started'], 'in_job': True, 'ended': True} if service else None
    return {'version': version, 'probe': probe, 'error': None, 'recording': recording}


def write_licences(root, crates):
    """Makes `root` as tools/app-audio/licenses.sh does, for `crates` [(name, version)], and returns it."""
    _write(os.path.join(root, 'SOURCE.txt'), SOURCE)
    _write(os.path.join(root, 'MINGW-W64-RUNTIME.txt'), 'the notice of the helper\'s MinGW-w64\n')
    _write(os.path.join(root, 'GCC-RUNTIME-EXCEPTION.txt'), 'the exception of the helper\'s GCC\n')
    for name in RUST:
        _write(os.path.join(root, 'rust', name), f'{name} of the standard library\n')
    _write(os.path.join(root, 'crates.txt'), ''.join(f'{n} {v} MIT OR Apache-2.0\n' for n, v in crates))
    for name, version in crates:
        folder = os.path.join(root, 'crates', f'{name}-{version}')
        _write(os.path.join(folder, 'LICENSE-APACHE'), 'one Apache text for all crates\n')
        _write(os.path.join(folder, 'LICENSE-MIT'), f'(c) the author of {name} {version}\n')
    return root
