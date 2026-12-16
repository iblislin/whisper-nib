#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
THIRD_PARTY_NOTICES.txt of the Linux AppImage (#33, docs/linux-appimage.md).

    linux_notices.py --native NATIVE --stage STAGE --runtime-version V --out FILE

The machinery is packaging/windows/notices.py (locked packages from their own metadata, the hand
list, the GPL / LGPL / MPL checks); this file evaluates the markers for Linux and adds what only the
AppImage carries: PortAudio, xdotool, xsel, the GCC OpenMP runtime, the AppImage runtime, the
libraries inside the soundfile wheel, and every library copied from Ubuntu, with the copyright file
of its package (`dpkg -S`). Runs in the build container, with the frozen program's Python.
Exits 1 when a text is missing, so a build never ships without one.
"""
import argparse
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'windows'))
import notices  # noqa: E402

REQUIREMENTS = os.path.join(HERE, 'requirements.txt')
TARGET = dict(notices.TARGET_ENVIRONMENT, os_name='posix', sys_platform='linux',
              platform_system='Linux', platform_machine='x86_64', platform_release='6.0')
# LGPLv2.1 section 6 / LGPLv3 section 4: where the source of the shipped version is, as
# notices.LGPL_SOURCES does for the packages Windows ships too
LGPL_SOURCES = {'python-xlib': 'https://github.com/python-xlib/python-xlib/tree/{version}'}

# pynvml carries its licence (BSD-3-Clause) as a comment at the top of pynvml.py only; the file is
# that comment
FALLBACKS = {'nvidia-ml-py': ('BSD-3-Clause',
                              os.path.join(HERE, 'licenses', 'nvidia-ml-py-LICENSE.txt'))}
# The libraries python-build-standalone links into this Python, with the texts of its full archive
# of the pinned release (python/licenses/). Not among them: Tcl/Tk and X11 (tkinter) and Berkeley DB
# (_dbm), which the frozen program leaves out.
PBS_LICENCES = os.path.join(HERE, 'licenses', 'python-build-standalone')

GCC_TEXT = ('libgomp.so.1 is part of the GCC runtime libraries: GPL-3.0-or-later WITH '
            'GCC-exception-3.1. The GCC Runtime Library Exception permits distributing it with a '
            'program under any licence. Unmodified, from the Ubuntu 22.04 package libgomp1.')


def locked_packages():
    """[(name, version)] that the AppImage's requirements.txt installs on Linux."""
    from packaging.markers import Marker
    out = []
    with open(REQUIREMENTS, encoding='utf-8') as f:
        for line in f:
            m = re.match(r'^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)\s*(?:;([^\\]*))?', line)
            if m and (not (m.group(3) or '').strip() or Marker(m.group(3)).evaluate(TARGET)):
                out.append((notices.normalise(m.group(1)), m.group(2)))
    return out


def pins():
    out = {}
    with open(os.path.join(HERE, 'pins.env'), encoding='utf-8') as f:
        for line in f:
            if re.match(r'^[A-Z0-9_]+=', line):
                key, value = line.rstrip('\n').split('=', 1)
                out[key] = value
    return out


def read(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return f.read()


def ubuntu_entries(stage, problems):
    """One Entry per Ubuntu package a library of the bundle was copied from."""
    found = {}
    for folder, _dirs, names in os.walk(stage):
        for name in names:
            if '.so' not in name or '.libs' in folder or name.startswith(('libggml', 'libwhisper',
                                                                          'libQt6', 'libpython')):
                continue
            host = next((p for p in (f'/usr/lib/x86_64-linux-gnu/{name}',
                                     f'/lib/x86_64-linux-gnu/{name}') if os.path.exists(p)), None)
            if host is None:
                continue
            real = os.path.realpath(host)
            for path in (host, real, real.removeprefix('/usr')):
                asked = subprocess.run(['dpkg', '-S', path], capture_output=True, text=True)
                if asked.returncode == 0:
                    found.setdefault(asked.stdout.split(':')[0], []).append(name)
                    break
            else:
                problems.append(f'{name}: no Ubuntu package owns {real}')
    entries = []
    for package, names in sorted(found.items()):
        version, source = subprocess.run(
            ['dpkg-query', '-W', '-f', '${Version} ${source:Package}/${source:Version}', package],
            capture_output=True, text=True, check=True).stdout.split()
        copyright_file = f'/usr/share/doc/{package}/copyright'
        if not os.path.isfile(copyright_file):
            problems.append(f'{package}: no {copyright_file}')
            continue
        entries.append(notices.Entry(
            f'Ubuntu package {package} ({", ".join(sorted(set(names)))})', version,
            'see its copyright file below', [('copyright', read(copyright_file))],
            f'https://launchpad.net/ubuntu/+source/{source}'))
    return entries


def sndfile_entry():
    """libsndfile and the codecs linked into it, inside the soundfile wheel (_soundfile_data)."""
    import soundfile
    import _soundfile_data
    version = soundfile.__libsndfile_version__
    return notices.Entry(
        'libsndfile (libsndfile_x86_64.so of the soundfile wheel; with FLAC, Ogg, Vorbis, Opus, '
        'LAME and mpg123 linked in)', version, 'LGPL-2.1-or-later (the codecs: BSD-3-Clause, and '
        'LGPL-2.x for LAME and mpg123)',
        [('COPYING', read(os.path.join(os.path.dirname(_soundfile_data.__file__), 'COPYING')))],
        f'https://github.com/libsndfile/libsndfile/tree/{version}; built by '
        'https://github.com/bastibe/libsndfile-binaries')


# Which libraries of the bundle each hand-written entry below (or a locked wheel) speaks for: a
# pattern of the path in the program's folder. Any other library must be named by its file name
# (the ones from Ubuntu packages are), or the build fails.
SPOKEN_FOR = tuple(re.compile(p) for p in (
    r'\.cpython-\d+-.*\.so$|\.abi3\.so(\.|$)',  # extension modules: the wheel's own entry
    r'\.libs/',                                 # what a wheel bundles: its licence lists it (numpy)
    r'^ffmpeg/lib(av|sw)\w+\.so\.\d+$',
    r'^whisper\.cpp/lib(ggml|whisper)[\w.-]*$',
    r'/PySide6/Qt/(lib/libQt6\w+\.so\.6|plugins/.*\.so)$',
    r'/libpython3[\w.]*$',
))


def unnamed_libraries(stage, text):
    """The shared libraries under `stage` that nothing in the notices `text` speaks for."""
    out = []
    for folder, _dirs, names in os.walk(stage):
        for name in names:
            path = os.path.relpath(os.path.join(folder, name), stage)
            if os.path.islink(os.path.join(stage, path)):       # PyInstaller's second names
                continue
            if re.search(r'\.so(\.|$)', name) and name not in text \
                    and not any(p.search(path) for p in SPOKEN_FOR):
                out.append(path)
    return sorted(out)


def qt_entries():
    """The Qt and ICU libraries inside the PySide6 wheel, whose own entry names only its source."""
    from importlib.metadata import version
    qt = version('pyside6-essentials')
    return [
        notices.Entry(
            'Qt (the libQt6*.so.6 libraries and the plugins under PySide6/Qt; modules qtbase, qtsvg '
            'and qtwayland), unmodified, from the PySide6 wheel', qt,
            'LGPL-3.0-only (chosen of LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only)',
            [('note', 'The text of the LGPL-3.0 is under pyside6-essentials above. The libraries are '
                      'separate files: to use your own build of them, unpack the AppImage '
                      '(--appimage-extract), replace the files and run squashfs-root/AppRun. '
                      'Third-party code inside Qt (HarfBuzz, FreeType, libjpeg-turbo, libpng, PCRE2 '
                      'and others) and its licences: https://doc.qt.io/qt-6/licenses-used-in-qt.html')],
            f'https://download.qt.io/official_releases/qt/{".".join(qt.split(".")[:2])}/{qt}/submodules/'),
        notices.Entry(
            'ICU (libicudata.so.73, libicui18n.so.73, libicuuc.so.73), from the PySide6 wheel', '73',
            'ICU / Unicode licence', [('LICENSE', read(os.path.join(HERE, 'licenses', 'ICU-LICENSE.txt')))],
            'https://github.com/unicode-org/icu/tree/release-73-2'),
    ]


def linux_entries(native, runtime_version):
    pin = pins()
    lic = os.path.join(native, 'licenses')
    return qt_entries() + [
        notices.Entry('Libraries linked into Python (python-build-standalone)',
                      pin['PYTHON_URL'].split('/')[-2], 'one text each, below',
                      [(name, read(os.path.join(PBS_LICENCES, name)))
                       for name in sorted(os.listdir(PBS_LICENCES))],
                      'https://github.com/astral-sh/python-build-standalone'),
        sndfile_entry(),
        notices.Entry('PortAudio (libportaudio.so.2)', '19.7.0', 'MIT',
                      [('LICENSE', read(os.path.join(lic, 'portaudio-LICENSE.txt')))],
                      f'{pin["PORTAUDIO_URL"]} (SHA-256 {pin["PORTAUDIO_SHA256"]})'),
        notices.Entry('xdotool (with libxdo.so.3)', '3.20211022.1', 'BSD-3-Clause',
                      [('COPYRIGHT', read(os.path.join(lic, 'xdotool-COPYRIGHT.txt')))],
                      f'{pin["XDOTOOL_URL"]} (SHA-256 {pin["XDOTOOL_SHA256"]})'),
        notices.Entry('xsel', '', 'X11 (HPND-sell-variant)',
                      [('copyright', read(os.path.join(lic, 'xsel-copyright.txt')))],
                      'https://github.com/kfish/xsel'),
        notices.Entry('GCC OpenMP runtime (libgomp)', '', 'GPL-3.0-or-later WITH GCC-exception-3.1',
                      [('note', GCC_TEXT)], 'https://gcc.gnu.org/'),
        notices.Entry('AppImage type-2 runtime (the first bytes of the file)', runtime_version,
                      'MIT; statically linked with libfuse (LGPL-2.1), squashfuse (BSD-2-Clause), '
                      'musl (MIT), zstd (BSD-3-Clause) and zlib (Zlib)',
                      [('note', 'Unmodified. Source, with the build scripts of exactly this '
                                'release: https://github.com/AppImage/type2-runtime/tree/'
                                + runtime_version)],
                      'https://github.com/AppImage/type2-runtime'),
    ]


def build(native, stage, runtime_version):
    """(text, problems, counts)."""
    notices.LGPL_SOURCES.update(LGPL_SOURCES)
    packages = locked_packages()
    entries, problems = notices.collect(packages, fallbacks={**notices.FALLBACKS, **FALLBACKS})
    if len(packages) < 30:
        problems.append(f'only {len(packages)} locked packages were read')
    hand = notices.hand_entries(os.path.join(native, 'whisper.cpp', 'LICENSE'),
                                pins()['WHISPER_CPP_TAG'], notices.python_licence_path(), REPO,
                                ffmpeg_dir=os.path.join(native, 'ffmpeg'))
    # the AppImage carries no speech model, only the VAD one
    hand = [e for e in hand if not e.name.startswith(('Model: whisper-large', 'Model: ggml-whisper'))]
    problems += notices.hand_problems(hand)     # (looks the FFmpeg entry up by its name)
    for e in hand:
        e.name = e.name.replace('ffmpeg.exe and its libav* DLLs', 'ffmpeg and its libav* libraries')
    hand += linux_entries(native, runtime_version) + ubuntu_entries(stage, problems)
    text = notices.render(entries, hand).replace('packaging/windows/requirements.txt',
                                                 'packaging/linux/requirements.txt')
    problems += [f'{m}: not in the notices file' for m in notices.missing_from(text, packages)]
    problems += [f'{path}: no notice names this library' for path in unnamed_libraries(stage, text)]
    return text, problems, (len(entries), len(hand))


def main(argv):
    ap = argparse.ArgumentParser()
    for name in ('native', 'stage', 'runtime-version', 'out'):
        ap.add_argument('--' + name, required=True)
    args = ap.parse_args(argv)
    text, problems, counts = build(args.native, args.stage, args.runtime_version)
    for problem in problems:
        print(f'PROBLEM: {problem}')
    if problems:
        return 1
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    print(f'{args.out}: {counts[0]} locked packages, {counts[1]} other components')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
