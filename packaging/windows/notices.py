# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
THIRD_PARTY_NOTICES.txt for the Windows MSI (rc.4 wave E; the third-party licence notices,
shown from the app's 「關於」 section).

Two parts:

1. Every package of the hash-locked requirements.txt (exported from poetry.lock, #17) whose
   environment marker holds on the MSI's target, with the licence its own metadata
   declares (License-Expression, else License, else the trove classifiers) and the full
   licence texts its dist-info carries. The lock is installed with --no-deps
   --require-hashes, so it is the complete set of Python distributions PyInstaller can bundle;
   listing build-only packages too (PyInstaller, setuptools, ...) over-attributes, which is
   harmless. A package without a text in its metadata needs an entry in FALLBACKS (a licence
   text kept in packaging/windows/licenses/), else generation fails.
2. A hand list of what pip does not install: the Python runtime, whisper.cpp, the decode-only
   FFmpeg (#14; LGPL-2.1-or-later, its configure line and the exact source tarball), the Phosphor
   icons, the helper that records one program's sound (#376), the Semantic UI / Fomantic-UI values of the theme, the logo, the floating label's
   font (SIL OFL 1.1), and the model weights.
   A model's licence is written only when it was verified at its source or a file in this
   repository states it; what is not settled (the fine-tuned weights' own licence) is said to
   be not settled, pointing at the model card docs/models/whisper-turbo-zhtw-r7.1.md -- never a
   guess.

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

# #41: the bundled model's card, and the licence line written for it (every fact behind it is cited
# in the card). Change the line when the maintainer chooses a licence for the weights.
# #42: renamed from docs/models/breeze-turbo-r32.md, which stays as a pointer (0.2.0 links to it).
# #78, #152, #177: the MSI bundles the newest round (r7.1), so the entry and the link are r7.1's;
# the r6, r4 and r3.2 cards stay in the repository (the app still lists those rounds, and older
# versions link to them).
MODEL_CARD_PATH = 'docs/models/whisper-turbo-zhtw-r7.1.md'
MODEL_CARD_URL = 'https://github.com/iblislin/whisper-nib/blob/main/' + MODEL_CARD_PATH
MODEL_CARD_LICENCE = ('fine-tuned weights Apache-2.0; base model MIT (Copyright (c) 2022 OpenAI); '
                      'training data and their licences: ' + SEE_MODEL_CARD)
# #208: the card of the live preview adapters and the licence line written for the bundled one
ADAPTER_CARD_PATH = 'docs/models/whisper-turbo-zhtw-blockcausal1-adapter.md'
ADAPTER_CARD_URL = 'https://github.com/iblislin/whisper-nib/blob/main/' + ADAPTER_CARD_PATH
ADAPTER_CARD_LICENCE = ('adapter weights Apache-2.0; base model MIT (Copyright (c) 2022 OpenAI); '
                        'training data and their licences: ' + SEE_MODEL_CARD)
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

# #7: packages whose metadata names a GPL licence the MSI does not ship under plain GPL terms.
# The licence line written to the notices replaces the metadata's, and the optional text file is
# added when the package's own licence files do not already carry it (EXCEPTION_MARKER).
#   pyinstaller 6.22.3: COPYING.txt of the tag v6.22.3
#     (https://github.com/pyinstaller/pyinstaller/blob/v6.22.3/COPYING.txt) says "GNU General Public
#     License ... version 2 ... or any later version" plus a "Bootloader Exception", and puts only
#     ./bootloader/ and ./PyInstaller/loader under it. The MSI distributes the bootloader (the
#     frozen executable) and none of PyInstaller's other files, so the exception is what applies.
#     licenses/PyInstaller-bootloader-exception.txt is lines 6-36 of that COPYING.txt, verbatim.
#   pyinstaller-hooks-contrib 2026.10: its LICENSE offers Apache-2.0 or GPL-2.0-or-later; the hooks
#     are not distributed in the MSI, and Apache-2.0 is the one taken.
EXCEPTION_MARKER = 'unlimited permission to link or embed compiled bootloader'
LICENCE_OVERRIDES = {
    'pyinstaller': ('GPL-2.0-or-later WITH Bootloader-exception; only the bootloader is distributed, '
                    'not PyInstaller itself',
                    os.path.join(LICENCES_DIR, 'PyInstaller-bootloader-exception.txt')),
    'pyinstaller-hooks-contrib': ('Apache-2.0 (chosen of Apache-2.0 OR GPL-2.0-or-later)', None),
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

# #41: MPL-2.0 section 3.2(a) (https://www.mozilla.org/en-US/MPL/2.0/): whoever distributes Covered
# Software in Executable Form "must inform recipients of the Executable Form how they can obtain a
# copy of such Source Code Form". The MSI carries these as PyInstaller-compiled modules, so each
# entry names the upstream source tree of exactly the locked version. Fetched on 2026-12-07 (HTTP
# 200 for the locked version, 404 for a made-up one):
#   certifi 2026.11.20: the `Source` Project-URL of its metadata (github.com/certifi/python-certifi),
#     whose tags are the bare version;
#   tqdm 4.70.1: the `repository` Project-URL of its metadata (github.com/tqdm/tqdm), tag v4.70.1.
# A locked package that declares MPL and has no entry here fails `ci.py notices` (see collect()).
MPL_SOURCES = {
    'certifi': 'https://github.com/certifi/python-certifi/tree/{version}',
    'tqdm': 'https://github.com/tqdm/tqdm/tree/v{version}',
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


# #17: the MSI's target. requirements.txt is exported from poetry.lock for every platform, each
# line with an environment marker; a line ships only when its marker holds here. Fixed rather
# than read from the running interpreter, so the answer is the same in CI and in the Linux tests.
TARGET_ENVIRONMENT = {
    'os_name': 'nt',
    'sys_platform': 'win32',
    'platform_system': 'Windows',
    'platform_machine': 'AMD64',
    'platform_release': '10',
    'implementation_name': 'cpython',
    'platform_python_implementation': 'CPython',
    'python_version': '3.14',
    'python_full_version': '3.14.11',
    'implementation_version': '3.14.11',
}


def applies_to_target(marker):
    """True when an environment marker (None or '' for none) holds on the MSI's target."""
    if not marker or not marker.strip():
        return True
    from packaging.markers import Marker
    return Marker(marker).evaluate(TARGET_ENVIRONMENT)


def lock_packages(text):
    """[(normalised name, version)] of the `name==version` lines of a pip lock file whose
    environment marker, if any, holds on the MSI's target (TARGET_ENVIRONMENT)."""
    out = []
    for line in text.splitlines():
        m = re.match(r'^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)\s*(?:;([^\\]*))?', line)
        if m and applies_to_target(m.group(3)):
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


def collect(packages, find=importlib.metadata.distribution, fallbacks=None, overrides=None):
    """(entries, problems) for the locked packages; a problem is a line saying what is wrong."""
    fallbacks = FALLBACKS if fallbacks is None else fallbacks
    overrides = LICENCE_OVERRIDES if overrides is None else overrides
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
        if overrides.get(name):
            licence, extra = overrides[name]
            if extra and not any(EXCEPTION_MARKER in ' '.join(body.split()) for _n, body in texts):
                with open(extra, encoding='utf-8') as f:
                    texts = texts + [(os.path.basename(extra), f.read())]
        if not licence:
            problems.append(f'{name} {version}: no licence in its metadata')
        if not texts:
            problems.append(f'{name} {version}: no licence text in its dist-info and no fallback')
        template = LGPL_SOURCES.get(name) or MPL_SOURCES.get(name) or ''
        source = template.format(version=dist.version)
        if 'LGPL' in (licence or '').upper() and not source:
            problems.append(f'{name} {version}: LGPL, but no source location in LGPL_SOURCES')
        if 'MPL' in (licence or '').upper() and not source:
            problems.append(f'{name} {version}: MPL, but no source location in MPL_SOURCES')
        entries.append(Entry(name, dist.version, licence or 'UNKNOWN', texts, source))
    problems += gpl_problems(entries)
    return entries, problems


_GPL = re.compile(r'GPL|General Public License', re.I)
_NOT_GPL = re.compile(r'LGPL|Lesser General Public License|Library General Public License', re.I)


def names_gpl(licence):
    """True when a licence line names the (non-Lesser) GNU GPL."""
    return bool(_GPL.search(_NOT_GPL.sub('', licence)))


def gpl_problems(entries):
    """#7: an entry that names the GPL must also name the exception that makes it distributable
    here, or the licence chosen instead of it ("chosen of ..."), and a claimed Bootloader
    exception must come with its text."""
    problems = []
    for e in entries:
        lowered = e.licence.lower()
        if not names_gpl(e.licence):
            continue
        if 'exception' not in lowered and 'chosen of' not in lowered:
            problems.append(f'{e.name} {e.version}: licence "{e.licence}" names the GPL without an '
                            'exception or a chosen alternative (add it to LICENCE_OVERRIDES)')
        elif 'bootloader-exception' in lowered and not any(
                EXCEPTION_MARKER in ' '.join(body.split()) for _n, body in e.texts):
            problems.append(f'{e.name} {e.version}: claims the Bootloader exception but ships no text of it')
    return problems


def _read(path):
    if path and os.path.isfile(path):
        # utf-8-sig: the OFL.txt of the label font (#71) starts with a byte order mark
        with open(path, encoding='utf-8-sig', errors='replace') as f:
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


FFMPEG_ENTRY = 'FFmpeg (decode-only build: ffmpeg.exe and its libav* DLLs)'


def ffmpeg_entry(folder):
    """
    #14: the FFmpeg packaging/windows/build-ffmpeg.sh builds (`folder` is its --out; None when
    there is none). LGPL-2.1 section 4/6: its text goes with every copy, and the source of exactly
    this build can be had: SOURCE.txt names the release tarball by URL and SHA-256, CONFIGURE.txt
    is the configure line (no modification of the source). Empty texts when a file is missing;
    hand_problems() then fails the build.
    """
    def read(name):
        return _read(os.path.join(folder, name)) if folder else None

    version = url = sha = ''
    for line in (read('SOURCE.txt') or '').splitlines():
        if line.startswith('FFmpeg '):
            version = line.split(' ', 1)[1].strip()
        elif line.startswith('source: '):
            url = line.split(': ', 1)[1].strip()
        elif line.startswith('sha256: '):
            sha = line.split(': ', 1)[1].strip()
    texts = []
    lgpl, configure = read('COPYING.LGPLv2.1'), read('CONFIGURE.txt')
    if lgpl:
        texts.append(('COPYING.LGPLv2.1', lgpl))
    if configure:
        texts.append(('configure', configure))
    source = f'{url} (SHA-256 {sha})' if url and sha else ''
    return Entry(FFMPEG_ENTRY, version, 'LGPL-2.1-or-later', texts, source)


# #471: what the cross compiler links into ffmpeg.exe and the libav* DLLs: (name, key in SOURCE.txt,
# licence, file of the text). numpy's OpenBLAS is built with another version of the same compiler; numpy's own
# licence file names its GCC part, not MinGW-w64.
RUNTIMES = (
    ('MinGW-w64 runtime (parts of it are linked into the FFmpeg files; those of another version into '
     "numpy's libscipy_openblas64_*.dll)", 'mingw-w64',
     'ZPL-2.1, and the other licences in the text below for single files', 'MINGW-W64-RUNTIME.txt'),
    ('GCC runtime library libgcc (parts of it are linked into the FFmpeg files)', 'gcc',
     'GPL-3.0-or-later WITH GCC-exception-3.1 (the exception permits distributing it with a program under any '
     'licence; the GPL is GPL-3.0.txt in the same folder)', 'GCC-RUNTIME-EXCEPTION.txt'),
)


# #376: the same two in the helper, from the Debian packages of the compiler in its build image
HELPER_RUNTIMES = tuple((name, *rest) for name, (_name, *rest) in zip(
    ('MinGW-w64 runtime (parts of it are linked into app-audio-helper.exe)',
     'GCC runtime library libgcc (parts of it may be linked into app-audio-helper.exe)'), RUNTIMES, strict=True))


def runtime_entries(folder, runtimes=RUNTIMES, source_url='https://launchpad.net/ubuntu/+source/'):
    """The entries of `runtimes`, for Windows only (the AppImage's FFmpeg has another compiler). `folder` is the
    --out of build-ffmpeg.sh, which takes text, version and source from the compiler's Ubuntu packages (for
    HELPER_RUNTIMES what licenses.sh writes). What is missing there stays empty, and hand_problems() fails the
    build."""
    def read(name):
        return (_read(os.path.join(folder, name)) if folder else None) or ''

    packages = dict(re.findall(r'^([\w-]+): (\S+ \S+/\S+)$', read('SOURCE.txt'), re.M))
    entries = []
    for name, key, licence, text_file in runtimes:
        version, source = packages.get(key, ' ').split(' ')
        text = read(text_file)
        entries.append(Entry(name, version, licence, [(text_file, text)] if text else [],
                             f'{source_url}{source}' if source else ''))
    return entries


# #376: the texts of Rust's own library that licenses.sh keeps in rust/
RUST_TEXTS = ('COPYRIGHT', 'LICENSE-MIT', 'LICENSE-APACHE', 'IN-TREE-FILES.txt', 'Unicode-3.0.txt',
              'LLVM-exception.txt')


def helper_crates(repo):
    """([(name, version)] of our crates, the same of those inside Rust's standard library): what
    app-audio-helper.exe is made of, by tools/app-audio/Cargo.lock and library-crates.txt."""
    source = os.path.join(repo, 'tools', 'app-audio')
    ours = re.findall(r'^name = "(.+)"\nversion = "(.+)"\nsource = ', _read(os.path.join(source, 'Cargo.lock')) or '',
                      re.M)
    library = re.findall(r'^([\w-]+) (\S+) [0-9a-f]{64}$', _read(os.path.join(source, 'library-crates.txt')) or '',
                         re.M)
    return ours, library


def app_audio_entries(folder, repo):
    """(entries, problems) for app-audio-helper.exe (#376): its crates, Rust's standard library with the crates
    inside it, and the runtimes of its compiler. `folder` is the licenses/ that tools/app-audio/licenses.sh
    makes. Equal texts are quoted once, with the crates they came with."""
    def read(*parts):
        return (_read(os.path.join(folder, *parts)) if folder else None) or ''

    ours, library = helper_crates(repo)
    rust = ''.join(re.findall(r'^rust: (\S+)$', read('SOURCE.txt'), re.M))
    licences = {(name, version): licence for name, version, licence in
                re.findall(r'^(\S+) (\S+) (.+)$', read('crates.txt'), re.M)}
    problems = [f'app-audio-helper.exe: {what}' for what, there in (
        ('no crates in tools/app-audio/Cargo.lock', ours), ('no crates in library-crates.txt', library),
        ('the version of Rust (SOURCE.txt) not found', rust)) if not there]

    def crate_texts(crates):
        listed, texts = [], {}
        for name, version in crates:
            crate = os.path.join(folder or '', 'crates', f'{name}-{version}')
            bodies = [(n, read('crates', f'{name}-{version}', n))
                      for n in (sorted(os.listdir(crate)) if folder and os.path.isdir(crate) else ())]
            bodies = [(n, body) for n, body in bodies if body.strip()]
            licence = licences.get((name, version))
            if not licence or not bodies:
                problems.append(f'app-audio-helper.exe: {name} {version}: licence or licence text not found')
            listed.append(f'{name} {version}: {licence}')
            for file_name, body in bodies:
                users = texts.setdefault(' '.join(body.split()), (file_name, body, []))[2]
                if f'{name} {version}' not in users:         # miniz_oxide has its MIT text twice
                    users.append(f'{name} {version}')
        return [('crates and licences', '\n'.join(listed))] + [
            (f'{file_name} of {", ".join(users)}', body) for file_name, body, users in texts.values()]

    own = [(name, read('rust', name)) for name in RUST_TEXTS]
    problems += [f'app-audio-helper.exe: {name} of the Rust standard library not found' for name, body in own
                 if not body]
    entries = [
        Entry('Rust crates in app-audio-helper.exe (records the sound of one program)', '',
              'MIT or Apache-2.0 for most; the list below names the licence of each',
              crate_texts(ours), 'https://crates.io/'),
        Entry('Rust standard library, with the crates inside it (in app-audio-helper.exe)', rust,
              'MIT OR Apache-2.0; the list below names the licence of each crate',
              [(name, body) for name, body in own if body] + crate_texts(library),
              f'https://github.com/rust-lang/rust/tree/{rust}/library' if rust else ''),
        *runtime_entries(folder, HELPER_RUNTIMES, 'https://snapshot.debian.org/package/')]
    return entries, problems


DICTIONARY_CHANGES = (
    'Changed: only words of 1 to 4 Han characters, their readings and their number of lines are kept, without '
    'the English, in a binary form. Added: how common each word is, counted in Chinese Wikipedia (dump of '
    '2026-12-01, (c) its contributors, CC BY-SA 4.0, https://zh.wikipedia.org) and in sentences of Common Voice '
    'zh-TW (CC0 1.0, https://commonvoice.mozilla.org). The file is under CC BY-SA 4.0, not under the licence '
    'of the program.')


# The first sentences are the words that the Open Government Data License asks for; word_sources.ATTRIBUTION has the same
TERMS_CHANGES = (
    '國家教育研究院 2026 電子計算機學術名詞、資訊名詞-高中含以下資訊學術名詞。此開放資料依政府資料開放授權條款 (Open Government Data License) '
    '進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。政府資料開放授權條款：https://data.gov.tw/license\n'
    'Changed: only terms of 2 to 4 Han characters that CC-CEDICT does not have, without the English, in a binary '
    'form. Added: their sounds, made from CC-CEDICT ((c) its contributors, published by MDBG, CC BY-SA 4.0, '
    'https://cc-cedict.org). The file is under CC BY-SA 4.0, not under the licence of the program.')


CANDIDATE_MODEL_CHANGES = (
    'Changed: the text was extracted from the dump, parts in parentheses were dropped, it was converted with '
    'OpenCC s2tw and counted as character n-grams; rare units and groups were left out, values were rounded. '
    'The file is under CC BY-SA 4.0, not under the licence of the program.')


def hand_entries(whispercpp_licence, whispercpp_version, python_licence, repo, ffmpeg_dir=None):
    """What pip does not install. Texts come from files; None means the file was not found."""
    import platform

    def text(name, path):
        content = _read(path)
        return [(name, content)] if content else []

    # #41: the theme copies values (colours, radii, paddings) from these projects' CSS; their MIT
    # texts are kept verbatim in src/whispernib/ui/LICENSES/ (semantic-ui-css: LICENSE of the tag
    # Semantic-Org/Semantic-UI-CSS 2.5.0; fomantic-ui-css: LICENSE.md of the tag
    # fomantic/Fomantic-UI-CSS 2.9.4, byte-identical to the fomantic-ui 2.9.4 npm package's).
    # Fomantic's LICENSE.md has no copyright line, so the one its CSS header carries is quoted.
    css_licences = os.path.join(repo, 'src', 'whispernib', 'ui', 'LICENSES')
    # The MIT texts of the models the MSI ships (fetched 2026-12-07 from the tags named in the
    # entries' comments): MIT's one condition is that they go with every copy.
    openai_mit = text('LICENSE', os.path.join(LICENCES_DIR, 'openai-whisper-LICENSE.txt'))
    silero_mit = text('LICENSE', os.path.join(LICENCES_DIR, 'silero-vad-v6.0-LICENSE.txt'))
    fomantic_copyright = ('The header of dist/semantic.css of fomantic-ui 2.9.4 reads: '
                          '"Copyright 2025 Contributors. Released under the MIT license".')
    return [
        Entry('Python', platform.python_version(), 'PSF-2.0',
              text('LICENSE.txt', python_licence), 'https://www.python.org/'),
        Entry('whisper.cpp', whispercpp_version, 'MIT', text('LICENSE', whispercpp_licence),
              'https://github.com/ggml-org/whisper.cpp'),
        # #366: compiled in by GGML_LLAMAFILE=ON; its header names a copyright holder of its own
        Entry('llamafile sgemm (ggml/src/ggml-cpu/llamafile/sgemm.cpp, part of whisper.cpp)', '',
              'MIT (Copyright 2024 Mozilla Foundation)',
              text('LICENSE', os.path.join(LICENCES_DIR, 'llamafile-sgemm-LICENSE.txt')),
              'https://github.com/ggml-org/whisper.cpp'),
        ffmpeg_entry(ffmpeg_dir),
        Entry('Phosphor Icons', '2.1.1', 'MIT',
              text('LICENSE', os.path.join(repo, 'assets', 'phosphor', 'LICENSE')),
              'https://github.com/phosphor-icons/core'),
        Entry('Semantic UI (semantic-ui-css)', '2.5.0', 'MIT',
              text('LICENSE', os.path.join(css_licences, 'Semantic-UI-CSS-2.5.0-LICENSE')),
              'https://github.com/Semantic-Org/Semantic-UI-CSS'),
        Entry('Fomantic-UI (fomantic-ui-css)', '2.9.4', 'MIT',
              text('LICENSE.md', os.path.join(css_licences, 'Fomantic-UI-2.9.4-LICENSE.md'))
              + [('copyright', fomantic_copyright)],
              'https://github.com/fomantic/Fomantic-UI'),
        Entry('WhisperNib logo', '', 'Apache-2.0',
              text('LICENSE', os.path.join(repo, 'assets', 'logo', 'LICENSE')), ''),
        # #71, #89: the floating label's and the transcript box's font, the whole Iansui (But Ko /
        # Fontworks; the DTTO modification of it is named in the OFL.txt). SIL OFL 1.1 without a
        # Reserved Font Name; the OFL.txt is the upstream licence file with the renaming's line added.
        Entry('WhisperNib Label font (Iansui DTTO Light renamed, assets/fonts/)', '1.012',
              'OFL-1.1 (Copyright 2025 The Iansui Project Authors; modifications Copyright 2026 '
              'DTTO, CMUH)',
              text('OFL.txt', os.path.join(repo, 'assets', 'fonts', 'OFL.txt')),
              'https://github.com/ButTaiwan/iansui'),
        # #50: the desktop app's Latin font. The three FQTLatin faces come inside the fomantic-qt
        # 0.3.1 wheel (assets/fonts/lato/); they are Lato converted from WOFF2 to TrueType and
        # renamed "FQT Latin" (a Modified Version under the OFL). The wheel's own dist-info
        # carries no Lato licence, so the generic package walk would not put the OFL into this
        # file. The text is the repository's copy of the one that sits beside the font files
        # (byte-identical, a test compares them).
        Entry('Lato (modified: renamed "FQT Latin", TrueType; bundled by fomantic-qt, the desktop '
              'app\'s Latin font)', '',
              'OFL-1.1 (Copyright (c) 2010-2015 Łukasz Dziedzic, Reserved Font Name Lato)',
              text('LICENSE-Lato-OFL.txt',
                   os.path.join(repo, 'server', 'accounts', 'static', 'fomantic',
                                'LICENSE-Lato-OFL.txt')),
              'https://www.latofonts.com/'),
        # #373: a file of its own under its own licence. What was changed and the two texts that the word
        # frequencies come from stand in the entry too, as CC BY-SA 4.0 section 3(a) asks.
        Entry('Pronunciation dictionary (lexicon-1.bin, made from CC-CEDICT)', '2026-12-21',
              'CC-BY-SA-4.0 (CC-CEDICT, (c) its contributors, published by MDBG)',
              text('LICENSE.txt', os.path.join(LICENCES_DIR, 'CC-BY-SA-4.0.txt'))
              + [('changes', DICTIONARY_CHANGES)],
              'https://cc-cedict.org/'),
        # #556: the terms are open data that have to be named, their sounds come from CC-CEDICT
        Entry('Computer terms of the list of candidates (terms-1.bin, National Academy for Educational Research)',
              '2026-12-30', 'CC-BY-SA-4.0 (the terms: Open Government Data License, version 1.0)',
              text('LICENSE.txt', os.path.join(LICENCES_DIR, 'CC-BY-SA-4.0.txt')) + [('changes', TERMS_CHANGES)],
              'https://data.gov.tw/dataset/15416'),
        # #275: the same licence, another file. Not in git: packaging/linux/pins.env has its address.
        Entry('Language model of the list of candidates (zhwiki-20261201-s2tw-3gram.ngram, a character trigram '
              'of Chinese Wikipedia)', '2026-12-01',
              'CC-BY-SA-4.0 ((c) the contributors of Chinese Wikipedia)',
              text('LICENSE.txt', os.path.join(LICENCES_DIR, 'CC-BY-SA-4.0.txt'))
              + [('changes', CANDIDATE_MODEL_CHANGES)],
              'https://dumps.wikimedia.org/zhwiki/20261201/'),
        Entry('Model: whisper-large-v3-turbo (base of the bundled fine-tuned model)', '',
              'MIT (Copyright (c) 2022 OpenAI; see ' + MODEL_CARD_PATH + ')', openai_mit,
              'https://huggingface.co/openai/whisper-large-v3-turbo'),
        Entry('Whisper tokenizer vocabulary (assets/whisper-tokenizer.json and the table made of it, '
              'assets/whisper-tokens.bin; counts prompt tokens)', '',
              'MIT (OpenAI Whisper, as stated in LICENSING.md)', openai_mit,
              'https://huggingface.co/openai/whisper-large-v3-turbo'),
        # #41: MODEL_CARD_PATH is the model card. The base is MIT; the maintainer has not chosen a
        # licence for the fine-tuned weights yet, so the entry says so instead of guessing. Not
        # derived from Breeze-ASR-25 (only the comparison baseline), which is therefore not
        # listed: it is not distributed. #42: r3.2 was named breeze-turbo r3.2 up to 0.2.0; #78:
        # the MSI bundled r4 (public data with BreezyVoice synthetic speech, plus the
        # maintainer's own recordings); #152: it bundles r6 now. r6 was trained on recorded
        # human speech only (Common Voice 17 and 25 zh-TW, NTUML2021, the maintainer's own
        # recordings, which are not distributed): no BreezyVoice and no other synthetic speech
        # (model card, "沒有合成語音"; docs/train-data-licences.md). #177: it bundles r7.1 now:
        # r6's speech (less 18 NTUML2021 rows) plus background noise mixed in and empty-text
        # non-speech rows, from recordings under public domain, CC0 or CC BY only (the authors
        # are listed in the model release's ATTRIBUTION.txt); still no synthetic speech.
        Entry('Model: ggml-whisper-turbo-zhtw-r7.1 (bundled speech model; LoRA fine-tune of '
              'whisper-large-v3-turbo, trained on recorded human speech only, no synthetic '
              'speech, with background noise from public-domain, CC0 and CC BY recordings; '
              'not derived from MediaTek Breeze-ASR-25)', 'r7.1',
              MODEL_CARD_LICENCE, openai_mit, MODEL_CARD_URL),
        # #208: the full packages also carry the live preview's adapter of the bundled round, a LoRA
        # on the encoder (ADAPTER_CARD_PATH: Apache-2.0, the base model's MIT notice kept).
        Entry('Model: whisper-turbo-zhtw-r7.1-blockcausal1-adapter-v2.gguf (bundled live preview '
              'adapter; LoRA on the encoder of whisper-turbo-zhtw r7.1, trained on recorded human '
              'speech only, without the maintainer\'s recordings)', 'r7.1',
              ADAPTER_CARD_LICENCE, openai_mit, ADAPTER_CARD_URL),
        # snakers4/silero-vad, LICENSE of the tag v6.0 (fetched 2026-12-25; byte for byte the one of
        # v6.2): MIT, "Copyright (c) 2020-present Silero Team".
        Entry('Model: Silero VAD (ggml-silero-v6.0.0.bin)', 'v6.0.0', 'MIT (Copyright (c) 2020-present Silero Team)',
              silero_mit, 'https://github.com/snakers4/silero-vad/blob/v6.0/LICENSE'),
    ]


def hand_problems(entries):
    """Hand entries that must carry a text but do not (the CI build fails on these)."""
    required = ('Python', 'whisper.cpp', 'Phosphor Icons', 'WhisperNib logo',
                'Semantic UI (semantic-ui-css)', 'Fomantic-UI (fomantic-ui-css)')
    # Every shipped model and the tokenizer vocabulary too: MIT needs its text with every copy;
    # the label font (#71): the OFL must travel with every copy of the font.
    # CC BY-SA 4.0 must be named with every copy of the dictionary and of the trigram.
    required_prefixes = ('Model: ', 'Pronunciation dictionary', 'Language model','Whisper tokenizer', 'WhisperNib Label font', 'Lato (')
    problems = [f'{e.name}: licence text not found' for e in entries
                if (e.name in required or e.name.startswith(required_prefixes))
                and not any(n.startswith(('LICENSE', 'OFL')) for n, _t in e.texts)]
    # #14: the FFmpeg the MSI ships needs its LGPL text, its configure line and its source
    # (hand_entries() always lists it, empty when no build was given, so a build without
    # --ffmpeg-dir fails here)
    for e in (e for e in entries if e.name == FFMPEG_ENTRY):
        names = [n for n, _t in e.texts]
        if 'COPYING.LGPLv2.1' not in names:
            problems.append(f'{e.name}: licence text (COPYING.LGPLv2.1) not found')
        if 'configure' not in names:
            problems.append(f'{e.name}: configure line (CONFIGURE.txt) not found')
        if not e.source or not e.version:
            problems.append(f'{e.name}: version and source tarball (SOURCE.txt) not found')
    for e in (e for e in entries if e.name in {name for name, *_rest in RUNTIMES + HELPER_RUNTIMES}):
        if not e.texts:
            problems.append(f'{e.name}: licence text not found')
        if not e.source or not e.version:
            problems.append(f'{e.name}: version and source package (SOURCE.txt) not found')
    return problems


def render(entries, hand):
    out = ['WhisperNib: third-party notices',
           '',
           'WhisperNib is Apache-2.0 (WhisperNib-LICENSE.txt, with WhisperNib-NOTICE.txt)',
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
