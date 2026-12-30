#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Static check of the staged program folder before it becomes an AppImage (#33).

    check_bundle.py STAGE [--max-glibc 2.35]

- Every library an ELF file of the bundle needs is in the bundle, or is one the AppImage leaves to
  the host on purpose (linux_bundle_prune.HOST_LIBRARIES). The build container has far more installed
  than a user's desktop, so a program that runs there proves nothing about this.
- No ELF file asks for a glibc newer than the documented floor.
- The Qt platform plugins, the input-method plugins and the files the program starts are there.

Prints the host libraries with one example of who needs each. Needs `objdump` (binutils).
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import linux_bundle_prune  # noqa: E402

PLUGINS = '_internal/PySide6/Qt/plugins/'
REQUIRED = (
    'WhisperNib',
    'whisper.cpp/whisper-server', 'whisper.cpp/libggml-cpu-x64.so', 'whisper.cpp/libggml-vulkan.so',
    'ffmpeg/ffmpeg', 'ffmpeg/COPYING.LGPLv2.1', 'ffmpeg/CONFIGURE.txt', 'ffmpeg/SOURCE.txt',
    'tools/xdotool', 'tools/xsel', 'libexec/fake-ibus/ibus-daemon',
    'libexec/send-line',
    'models/ggml-silero-v6.0.0.bin', 'models/variant.txt',
    'licenses/WhisperNib-LICENSE.txt', 'licenses/WhisperNib-NOTICE.txt', 'licenses/GPL-3.0.txt',
    'licenses/THIRD_PARTY_NOTICES.txt',
    '_internal/whispernib/lexicon-1.bin', '_internal/whispernib/zhwiki-20261201-s2tw-3gram.ngram',
    '_internal/whispernib/terms-1.bin', '_internal/whispernib/extra-words.txt',
    '_internal/libportaudio.so.2', '_internal/default-config.yaml', '_internal/build-info.json',
    PLUGINS + 'platforms/libqxcb.so', PLUGINS + 'platforms/libqwayland.so',
    PLUGINS + 'platforms/libqoffscreen.so',
    PLUGINS + 'platforminputcontexts/libibusplatforminputcontextplugin.so',
    PLUGINS + 'platforminputcontexts/libcomposeplatforminputcontextplugin.so',
    PLUGINS + 'platformthemes/libqxdgdesktopportal.so',
)


def elf_files(stage):
    for folder, _dirs, names in os.walk(stage):
        for name in names:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                continue
            with open(path, 'rb') as f:
                if f.read(4) == b'\x7fELF':
                    yield path


def parse_objdump(text):
    """(needed SONAMEs, own SONAME or None, glibc versions asked for) of `objdump -p` output."""
    needed = re.findall(r'^\s+NEEDED\s+(\S+)', text, re.M)
    soname = re.search(r'^\s+SONAME\s+(\S+)', text, re.M)
    # only the references (what is asked for), not the definitions a library makes itself
    references = text.split('Version References:')[-1] if 'Version References:' in text else ''
    glibc = re.findall(r'\bGLIBC_(\d+(?:\.\d+)+)\b', references)
    return needed, soname.group(1) if soname else None, glibc


def version(text):
    return tuple(int(n) for n in text.split('.'))


def check(stage, max_glibc):
    problems, host, provided, wanted = [], {}, set(), []
    newest = ('0', '')
    for path in elf_files(stage):
        rel = os.path.relpath(path, stage)
        text = subprocess.run(['objdump', '-p', path], capture_output=True, text=True,
                              check=True).stdout
        needed, soname, glibc = parse_objdump(text)
        provided.add(os.path.basename(path))
        if soname:
            provided.add(soname)
        wanted.append((rel, needed))
        for v in glibc:
            if version(v) > version(newest[0]):
                newest = (v, rel)
    if not wanted:
        problems.append(f'no ELF file under {stage}')
    for rel, needed in wanted:
        for name in needed:
            if name in provided:
                continue
            if linux_bundle_prune.is_host_library(name):
                host.setdefault(name, rel)
            else:
                problems.append(f'{rel} needs {name}: neither bundled nor a host library')
    if version(newest[0]) > version(max_glibc):
        problems.append(f'{newest[1]} needs glibc {newest[0]}, above the floor {max_glibc}')
    problems += [f'{name} is missing' for name in REQUIRED
                 if not os.path.exists(os.path.join(stage, name))]
    return problems, host, newest, len(wanted)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument('stage')
    ap.add_argument('--max-glibc', default='2.35')
    args = ap.parse_args(argv)
    problems, host, newest, count = check(args.stage, args.max_glibc)
    print(f'{count} ELF files; newest glibc asked for: {newest[0]} ({newest[1]})')
    print('left to the host:')
    for name in sorted(host):
        print(f'  {name}  ({host[name]})')
    for problem in problems:
        print(f'PROBLEM: {problem}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
