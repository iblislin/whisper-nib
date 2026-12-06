# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
THIRD_PARTY_NOTICES.txt for the Windows MSI (rc.4 wave E; the third-party licence notices,
shown from the app's 「關於」 section).

Two parts:

1. Every package of the hash-locked requirements.txt, with the licence its own metadata
   declares (License-Expression, else License, else the trove classifiers) and the full
   licence texts its dist-info carries. The lock is installed with --no-deps
   --require-hashes, so it is the complete set of Python distributions PyInstaller can bundle;
   listing build-only packages too (PyInstaller, setuptools, ...) over-attributes, which is
   harmless. A package without a text in its metadata needs an entry in FALLBACKS (a licence
   text kept in packaging/windows/licenses/), else generation fails.
2. A hand list of what pip does not install: the Python runtime, whisper.cpp, the Phosphor
   icons, the Semantic UI / Fomantic-UI values of the theme, the logo, and the model weights.
   A model's licence is written only when a file in this repository states it; otherwise the
   entry says SEE_MODEL_CARD -- never a guess.

The workflow runs `ci.py notices` before PyInstaller and fails when a locked package is
missing from the file or has no licence text.
"""
import importlib.metadata
import os
import re
import sysconfig

HERE = os.path.dirname(os.path.abspath(__file__))
LICENCES_DIR = os.path.join(HERE, 'licenses')

SEE_MODEL_CARD = 'licence: see model card'
RULE = '=' * 78

# Packages whose wheel carries no licence text, and the licence they are taken under. PySide6
# and shiboken6 are offered under LGPL-3.0 OR GPL-2.0 OR GPL-3.0; WhisperWriter takes them
# under LGPL-3.0 (docs/provenance.md), which builds on GPL-3.0 (licenses/GPL-3.0.txt ships with it).
FALLBACKS = {
    'pyside6-essentials': ('LGPL-3.0-only (chosen of LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only)',
                           os.path.join(LICENCES_DIR, 'LGPL-3.0.txt')),
    'shiboken6': ('LGPL-3.0-only (chosen of LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only)',
                  os.path.join(LICENCES_DIR, 'LGPL-3.0.txt')),
    # rc.6 item 5: Hugging Face tokenizers (Apache-2.0: the classifier of its metadata and its
    # repository) ships its wheel without the licence file.
    'tokenizers': ('Apache-2.0', os.path.join(LICENCES_DIR, 'Apache-2.0.txt')),
}

# rc.8 item 8: LGPLv3 section 4 asks where the corresponding source of the library can be had. The
# MSI ships these unmodified, as separate replaceable files (a PyInstaller one-folder build), so the
# source is the upstream's own, for exactly the locked version ({version} is the installed one).
# Each pattern was fetched on 2026-12-06 (HTTP 200 for the locked version, 404 for a made-up one):
#   PySide6 / shiboken6 6.12.1: the Qt for Python repository named by the wheel's own
#     `Project-URL: Repository` (https://code.qt.io/cgit/pyside/pyside-setup.git/), tag v6.12.1;
#   pynput 1.8.2: the `Home-page` of its metadata (https://github.com/moses-palmer/pynput), tag v1.8.2.
# A locked package that declares LGPL and has no entry here fails `ci.py notices` (see collect()).
LGPL_SOURCES = {
    'pyside6-essentials': 'https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v{version}',
    'shiboken6': 'https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v{version}',
    'pynput': 'https://github.com/moses-palmer/pynput/tree/v{version}',
}

_LICENCE_FILE = re.compile(r'(LICEN[CS]E|COPYING|NOTICE)', re.I)


class Entry:
    def __init__(self, name, version, licence, texts, source=''):
        self.name = name
        self.version = version
        self.licence = licence
        self.texts = texts          # [(file name, text)]
        self.source = source

    def __repr__(self):
        return f'Entry({self.name!r}, {self.version!r}, {self.licence!r}, {len(self.texts)} texts)'


def normalise(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def lock_packages(text):
    """[(normalised name, version)] of the `name==version` lines of a pip lock file."""
    out = []
    for line in text.splitlines():
        m = re.match(r'^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)', line)
        if m:
            out.append((normalise(m.group(1)), m.group(2)))
    return out


def declared_licence(meta):
    """The licence a distribution's metadata declares, or None."""
    expression = meta.get('License-Expression')
    if expression:
        return expression.strip()
    licence = (meta.get('License') or '').strip()
    if licence and '\n' not in licence and len(licence) <= 100:
        return licence
    classifiers = [c.split('::')[-1].strip() for c in (meta.get_all('Classifier') or [])
                   if c.startswith('License ::')]
    return ' OR '.join(classifiers) or None


def licence_texts(dist):
    """[(file name, text)] of the licence files in a distribution's dist-info."""
    texts = []
    seen = set()
    for path in (str(f) for f in (dist.files or [])):
        parts = path.replace('\\', '/').split('/')
        if not parts[0].endswith('.dist-info') or len(parts) < 2:
            continue
        if not _LICENCE_FILE.search(parts[-1]):
            continue
        text = dist.read_text(path) if hasattr(dist, 'read_text') else None
        if text is None:
            # importlib's read_text takes a path relative to the dist-info folder
            text = dist.read_text('/'.join(parts[1:]))
        if text and path not in seen:
            seen.add(path)
            texts.append(('/'.join(parts[1:]).removeprefix('licenses/'), text))
    return texts


def collect(packages, find=importlib.metadata.distribution, fallbacks=None):
    """(entries, problems) for the locked packages; a problem is a line saying what is wrong."""
    fallbacks = FALLBACKS if fallbacks is None else fallbacks
    entries, problems = [], []
    for name, version in packages:
        try:
            dist = find(name)
        except importlib.metadata.PackageNotFoundError:
            problems.append(f'{name} {version}: not installed, so its licence cannot be read')
            continue
        if dist.version != version:
            problems.append(f'{name}: locked {version} but {dist.version} is installed')
        licence = declared_licence(dist.metadata)
        texts = licence_texts(dist)
        if name in fallbacks:
            fallback_licence, path = fallbacks[name]
            licence = fallback_licence
            if not texts:
                with open(path, encoding='utf-8') as f:
                    texts = [(os.path.basename(path), f.read())]
        if not licence:
            problems.append(f'{name} {version}: no licence in its metadata')
        if not texts:
            problems.append(f'{name} {version}: no licence text in its dist-info and no fallback')
        source = LGPL_SOURCES.get(name, '').format(version=dist.version)
        if 'LGPL' in (licence or '').upper() and not source:
            problems.append(f'{name} {version}: LGPL, but no source location in LGPL_SOURCES')
        entries.append(Entry(name, dist.version, licence or 'UNKNOWN', texts, source))
    return entries, problems


def _read(path):
    if path and os.path.isfile(path):
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read()
    return None


def python_licence_path():
    """The running Python's LICENSE.txt (Windows: next to python.exe; Linux: the stdlib)."""
    import sys
    for path in (os.path.join(sys.base_prefix, 'LICENSE.txt'),
                 os.path.join(sysconfig.get_path('stdlib'), 'LICENSE.txt')):
        if os.path.isfile(path):
            return path
    return None


def hand_entries(whispercpp_licence, whispercpp_version, python_licence, repo):
    """What pip does not install. Texts come from files; None means the file was not found."""
    import platform

    def text(name, path):
        content = _read(path)
        return [(name, content)] if content else []

    css_notice = ('The theme copies values (colours, radii, paddings) from the CSS of this '
                  'project, whose files state: "Released under the MIT license '
                  '(http://opensource.org/licenses/MIT)".')
    return [
        Entry('Python', platform.python_version(), 'PSF-2.0',
              text('LICENSE.txt', python_licence), 'https://www.python.org/'),
        Entry('whisper.cpp', whispercpp_version, 'MIT', text('LICENSE', whispercpp_licence),
              'https://github.com/ggml-org/whisper.cpp'),
        Entry('Phosphor Icons', '2.1.1', 'MIT',
              text('LICENSE', os.path.join(repo, 'assets', 'phosphor', 'LICENSE')),
              'https://github.com/phosphor-icons/core'),
        Entry('Semantic UI (semantic-ui-css)', '2.5.0', 'MIT', [('notice', css_notice)],
              'https://github.com/Semantic-Org/Semantic-UI-CSS'),
        Entry('Fomantic-UI (fomantic-ui-css)', '2.9.4', 'MIT', [('notice', css_notice)],
              'https://github.com/fomantic/Fomantic-UI'),
        Entry('WhisperWriter logo', '', 'Apache-2.0',
              text('LICENSE', os.path.join(repo, 'assets', 'logo', 'LICENSE')), ''),
        Entry('Model: whisper-large-v3-turbo (base of the bundled fine-tuned model)', '',
              'MIT (as stated in LICENSING.md)', [],
              'https://huggingface.co/openai/whisper-large-v3-turbo'),
        Entry('Whisper tokenizer vocabulary (assets/whisper-tokenizer.json, counts prompt tokens)', '',
              'MIT (OpenAI Whisper, as stated in LICENSING.md)', [],
              'https://huggingface.co/openai/whisper-large-v3-turbo'),
        Entry('Model: ggml-breeze-turbo-r32 (bundled speech model)', 'r32', SEE_MODEL_CARD, [],
              'the model card of the models-r32 release'),
        Entry('Model: MediaTek-Research/Breeze-ASR-25 (training reference)', '', SEE_MODEL_CARD, [],
              'https://huggingface.co/MediaTek-Research/Breeze-ASR-25'),
        Entry('Model: Silero VAD (ggml-silero-v6.2.0.bin)', 'v6.2.0', SEE_MODEL_CARD, [],
              'https://github.com/snakers4/silero-vad'),
    ]


def hand_problems(entries):
    """Hand entries that must carry a text but do not (the CI build fails on these)."""
    required = ('Python', 'whisper.cpp', 'Phosphor Icons', 'WhisperWriter logo')
    return [f'{e.name}: licence text not found' for e in entries
            if e.name in required and not e.texts]


def render(entries, hand):
    out = ['WhisperWriter zh-TW: third-party notices',
           '',
           'WhisperWriter zh-TW is Apache-2.0 (WhisperWriter-LICENSE.txt, with WhisperWriter-NOTICE.txt)',
           'from version 0.2.0-rc.8; earlier releases are GPL-3.0. The components below keep their',
           'own licences; each section names the licence and quotes its full text. The LGPL-3.0',
           'texts build on the GNU GPL version 3, whose text is GPL-3.0.txt in the same folder.',
           '']
    out.append(RULE)
    out.append('Python packages (hash-locked packaging/windows/requirements.txt)')
    out.append(RULE)
    for e in entries:
        out.append(f'{e.name} {e.version}')
        out.append(f'  licence: {e.licence}')
        if e.source:
            out.append(f'  source: {e.source}')
    out.append('')
    out.append(RULE)
    out.append('Not installed by pip')
    out.append(RULE)
    for e in hand:
        out.append(f'{e.name} {e.version}'.rstrip())
        out.append(f'  licence: {e.licence}')
        if e.source:
            out.append(f'  source: {e.source}')
    out.append('')
    for e in list(entries) + list(hand):
        for file_name, body in e.texts:
            out.append(RULE)
            out.append(f'{e.name} {e.version}'.rstrip() + f' -- {file_name}')
            out.append(RULE)
            out.append(body.rstrip('\n'))
            out.append('')
    return '\n'.join(out) + '\n'


def missing_from(text, packages):
    """Locked packages whose `name version` line is not in a rendered notices file."""
    lines = set(text.splitlines())
    return [f'{n} {v}' for n, v in packages if f'{n} {v}' not in lines]
