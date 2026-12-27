# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The folder that tools/app-audio/build.sh leaves (#376), for the tests that stage a Windows package:
`ci.py stage` refuses to go on without it. Synthetic only: the exe is a few bytes.
"""
import os

EXE = 'app-audio-helper.exe'
CONTENT = b'MZ app-audio helper'


def write_folder(root):
    """Makes `root` and returns it."""
    os.makedirs(os.path.join(root, 'licenses'), exist_ok=True)
    with open(os.path.join(root, EXE), 'wb') as f:
        f.write(CONTENT)
    with open(os.path.join(root, 'licenses', 'SOURCE.txt'), 'w', encoding='utf-8') as f:
        f.write('rust: 1.100.1\n')
    return root
