# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The marker of a whisper.cpp folder built from the fork's patch series (#168), for the tests that
stage one: what packaging/windows/build-whispercpp.ps1 writes as whisper.cpp-fork.txt and
`ci.py stage` reads. Synthetic only: it writes the text, it builds nothing.
"""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATCH_DIR = os.path.join(REPO, 'packaging', 'whisper.cpp', 'patches')
MARKER = 'whisper.cpp-fork.txt'


def pinned_tree():
    """WHISPER_CPP_PATCHED_TREE of packaging/linux/pins.env."""
    with open(os.path.join(REPO, 'packaging', 'linux', 'pins.env'), encoding='utf-8') as f:
        return re.search(r'(?m)^WHISPER_CPP_PATCHED_TREE=([0-9a-f]{40})$', f.read()).group(1)


def patch_names():
    return sorted(n for n in os.listdir(PATCH_DIR) if n.startswith('0') and n.endswith('.patch'))


def marker_text(tree=None, patches=None):
    lines = ['whisper.cpp v1.9.6 96ec4d9823e9d0211944172da35f9f29134af990', f'tree: {tree or pinned_tree()}']
    lines += [f'patch: {name}' for name in (patch_names() if patches is None else patches)]
    return '\n'.join(lines) + '\n'


def write_marker(folder, tree=None, patches=None):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, MARKER), 'w', encoding='utf-8', newline='\n') as f:
        f.write(marker_text(tree, patches))
