#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Steps of the Windows MSI workflow (.github/workflows/windows-msi.yml), in Python rather
than PowerShell so the logic can be run and tested off Windows where possible.

Subcommands:
    verify-sha256 SUMS FILE...       check files against a sha256sum-style list
    f16-wanted --version V           print true/false: does this version also get an f16 MSI?
                                     (every version below 0.2.1 does; see F16_UNTIL)
    fetch-models                     download a full MSI's model (q8_0, or --variant f16), the VAD
                                     and the checksums from the models release (src/whispernib/models.py
                                     names them), verified, and the same bytes as the legacy
                                     release (#42)
    check-legacy-models              read-only: the legacy models release 0.2.0 reads (models-r32)
                                     still has its files, sizes and checksums (#42)
    patch-bootloader SRC             the unpacked PyInstaller sdist: exception dialog icon through
                                     LoadIconW, so the bootloader imports no COMCTL32 (#148)
    install-bootloader SRC           the bootloaders `waf all` built in SRC, checked, over the
                                     installed PyInstaller's (same version as SRC required)
    check-no-comctl32 PATH...        none of the PE files imports COMCTL32.dll (#148)
    bootloader-patch-digest          the digest of the bootloader patch, part of its cache key (#240)
    keep-bootloader SRC OUT          what install-bootloader needs of a built SRC, and no more (#240)
    handoff-list FILE...             `sha256  path` of the files the build job hands on (#240)
    handoff-check                    the files of $HANDOFF (those lines) are here, unchanged, and
                                     no other MSI or zip is beside them (#240)
    pack-folders OUT PATH...         one tar file of folders and files, for another job (#539)
    unpack-folders TAR...            ... and back to the same places
    stage                            assemble app + whisper.cpp (+ the variant's model) into one
                                     folder; --variant app is the app-only package (no ggml model);
                                     --ffmpeg adds the decode-only FFmpeg as ffmpeg\\ (#14);
                                     --app-audio (required) the helper as app-audio\\ (#376)
    smoke-server                     bundled whisper-server.exe on the CPU answers jfk.wav
    smoke-selftest                   the frozen app's --selftest (config, backend, OpenCC)
    smoke-kill                       killing the app also kills its whisper-server child
    close-while-starting --exe EXE   the app ends when the Restart Manager (what msiexec uses) asks it
                                     to, before and after its event loop runs (#248)
    check-server-manifest PATH       whisper-server.exe carries the activeCodePage UTF-8 manifest (#79)
    check-ffmpeg DIR                 the decode-only FFmpeg (#14): LGPL build configuration, imports only
                                     system DLLs and its own, under 20 MiB, decodes a fixture and
                                     writes a WAV and a FLAC clip of three of them, each keeping
                                     the source's sample rate and channels (#123)
                                     (--no-run: the file checks only, on any OS)
    check-app-audio DIR --version V  the helper of tools/app-audio (#376): its version, its size, imports only
                                     system DLLs, the licence texts of all its parts (any OS, nothing
                                     is run)
    decode-fixtures EXE              every file of tests/fixtures/transcripts/ (and one copied into a
                                     folder named with Chinese characters and spaces) decodes with
                                     EXE through media.decode_to_pcm; the one without audio is no_audio
    queue-repair-test LIBRARY        a stale base_library.zip queued for the next restart (MoveFileEx,
                                     the real registry value, put back afterwards) is repaired by
                                     install_files.repair(); no restart (#133)
    smoke-nonascii                   the staged app copied into a folder named with Chinese characters
                                     and a space still loads its model, from its full UTF-8 path (#79)
    build-info                       write build-info.json (version, commit, build date)
    notices                          write THIRD_PARTY_NOTICES.txt; fail on a missing licence
    update-check                     the frozen app's updater check against the real API
    install-test                     install the MSI per-user, run it, check the variant; a full
                                     install's model must be in the models folder (rc.6 item 1),
                                     and --keeps-model: still there after the app-only MSI
    app-audio-test                   the installed helper records a process for 1 s (#376); needs the
                                     Windows Audio service
    app-audio-close                  the helper ends by its window when the Restart Manager asks (#376)
    no-model-test                    the installed app-only app with no model: the no-model selftest
    models-dir-test                  the installed app finds and uses a model in a models folder
    install-test --fresh             ... and the models folder holds no legacy model name (#42)
    install-test --sums FILE         ... and a full MSI's installed model has the sha256 the models
                                     release's SHA256SUMS.txt lists for it (#78)
    previous-upgrade-test            the previous PUBLIC release of this repository (its app-only and
                                     full MSIs, verified), then this build's MSIs over it: an
                                     upgrade and not a second install, the shim at the old path
                                     (when the previous release installed one) still starts the new
                                     exe, data folders and the model are kept, an uninstall is clean
                                     (#6); no file goes back in version (an update would lose
                                     it). No previous release is a failure, except for the first
                                     public release (0.2.2)
    portable-zip                     zip a staged package as the portable download (#2): one
                                     WhisperNib folder, models/variant.txt = portable
    smoke-portable                   unzip a portable zip into a folder with a non-ASCII name, run the
                                     selftest there with an EMPTY APPDATA / LOCALAPPDATA (#2)
    next-version --version V         print the update test's target version (patch + 1, numeric)
    restage-version                  copy a staged package with another build-info.json version
    update-test                      the in-app update end to end, no network (#77): the
                                     installed app's --update-from-file starts msiexec and ends;
                                     first a file that is no package (1620), then while another
                                     installation runs (1618: the program starts itself again),
                                     then with a failure in its second half: the older version
                                     is back, started again and says so (#211); then for good:
                                     ordering before InstallValidate, no file in use, the MSI
                                     relaunches the program, the outcome is reported, no
                                     PowerShell (Security event 4688)
    release-assets                   print the files a release uploads (before SHA256SUMS.txt)
    check-shim PATH                  the built rename shim is a small Windows executable
    model-file --variant V           print the file name a full MSI's model gets in the models folder
    model-file --staged              print the name the staged package keeps its model under
    model-file --adapter             print the preview adapter's file name (#208)
    smoke-stream                     bundled whisper-server with model and preview adapter on the
                                     CPU: the stream routes answer jfk.wav (#208)
    uninstall-test                   remove it again and check the folder is gone (--keeps-model:
                                     and the model is still in the models folder)
    sums OUT FILE...                 write SHA256SUMS.txt
    notes                            render the zh-TW release notes

Every check prints what it measured and exits non-zero on failure.
"""
import argparse
import collections
import contextlib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import models  # noqa: E402  (stdlib only; the models release and its files are named THERE)
from whispernib import app_paths  # noqa: E402  (stdlib only; the folder rule, #44 Q4)

# rc.5 item 22: the models release name and its asset list are one constant, src/whispernib/models.py,
# shared by this script and the app.
# #78: the full MSI bundles the NEWEST round (models.MODELS_TAG): its file names by variant. The
# older rounds are still listed in the app and still recognised, but no package carries them.
MODEL_NAME = {a.variant: a.file for a in models.assets_of(models.NEWEST.key)}
VAD_NAME = models.VAD_FILE

def _vad_pin():
    """(release tag, sha256) of the VAD file, from packaging/linux/pins.env: every package carries the
    same one. It belongs to no round of the speech model, so no round's checksums list it (#306)."""
    with open(os.path.join(REPO, 'packaging', 'linux', 'pins.env'), encoding='utf-8') as f:
        pins = dict(re.findall(r'(?m)^(VAD_MODEL_\w+)=(\S+)$', f.read()))
    tag, name = pins['VAD_MODEL_URL'].split('/')[-2:]
    if name != VAD_NAME:
        raise ValueError(f'pins.env names {name}, models.VAD_FILE is {VAD_NAME}')
    return tag, pins['VAD_MODEL_SHA256']


VAD_PIN = _vad_pin()
INSTALLED_MODEL_NAME = models.BUNDLED_FILE           # see tools/make_windows_default_config.py
APP_VARIANT = models.APP_VARIANT                     # the app-only MSI: no ggml model
FULL_VARIANT = models.FULL_VARIANT                   # the full MSI's model
# #208: the full packages (the q8_0 MSI and the full portable zip) also carry the live preview's
# adapter of the bundled round, under its catalogue name (src/whispernib/models.py
# ADAPTER_ASSETS, where the app looks for it). The adapter has a release of its own; its tag and the
# SHA-256 of the published file are pinned here, so a new newest round fails until it is pinned.
ADAPTER_PINS = {
    'r7.1': ('models-whisper-turbo-zhtw-r7.1-blockcausal1-v2',
             '02275bbd2c29927d6c5dee9c312575b069506903099260c8e46df2b098c114f2'),
}
ADAPTER_DOWNLOADS = 'adapter'    # fetch-models' subfolder: that release has a SHA256SUMS.txt too
MARKER_NAME = 'ci-marker.txt'                        # a file the upgrades must leave in the models dir
# #44 step 3 (docs/project-rename-design.md): the program, its folder, its shortcut and the
# product name are WhisperNib; the old names are what an older install left behind.
APP_DISPLAY_PREFIX = 'WhisperNib'
INSTALL_DIR_NAME = 'WhisperNib'
APP_EXE = 'WhisperNib.exe'
SHORTCUT_NAME = 'WhisperNib.lnk'
LEGACY_INSTALL_DIR_NAME = 'WhisperWriter-zhTW'
LEGACY_EXE = 'WhisperWriter.exe'                     # the old program, then the rename shim
LEGACY_SHORTCUT_NAME = 'WhisperWriter zh-TW.lnk'
LEGACY_REG_KEY = r'Software\WhisperWriter-zhTW'      # the old shortcut component's key path
APP_REG_KEY = r'Software\WhisperNib'
SHIM_MARKER_VALUE = 'LegacyPathShim'                 # HKCU\Software\WhisperNib, set by the shim component
FIRST_NIB_VERSION = '0.2.2'                          # WhisperWriter.wxs FirstNibVersion
SHIM_MAX_BYTES = 512 * 1024                          # the C# shim plus its icon is ~130 KB
GIB = 1024 ** 3
EXPECT_WORD = 'country'                              # in the jfk.wav transcript (the one full run)

# rc.5 item 22, the f16 transition: rc.4-and-earlier updaters only look for an MSI of their own
# variant, so every version BELOW this one (rc.5 ... the final 0.2.0) also publishes a full f16
# MSI, and an f16 install keeps finding updates. From this version on the f16 MSI is not built
# (the in-app updater fetches the app-only MSI, and f16 is downloadable from inside the app).
F16_UNTIL = (0, 2, 1)
VERSION_RE = re.compile(r'(\d+)\.(\d+)\.(\d+)(-rc\.\d+)?')       # x.y.z or x.y.z-rc.N, as the workflow


def f16_wanted(version):
    """Whether `version` (x.y.z or x.y.z-rc.N) also gets a full f16 MSI: the numeric part is
    below F16_UNTIL (so 0.2.1-rc.1 does not, 0.2.0-rc.5 and 0.2.0 do)."""
    m = VERSION_RE.fullmatch(version)
    if not m:
        fail(f'version {version!r} is not x.y.z or x.y.z-rc.N')
    return tuple(int(g) for g in m.groups()[:3]) < F16_UNTIL


def cmd_f16_wanted(args):
    print('true' if f16_wanted(args.version) else 'false')


def fail(msg):
    print(f'FAIL: {msg}', flush=True)
    sys.exit(1)


def ok(msg):
    print(f'ok: {msg}', flush=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 22), b''):
            h.update(block)
    return h.hexdigest()


# --- checksums ----------------------------------------------------------------------------

def parse_sums(text):
    """{filename: sha256} from `sha256  name` / `sha256 *name` lines."""
    sums = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        digest, name = line.split(None, 1)
        sums[name.lstrip('*').strip()] = digest.lower()
    return sums


def verify_files(sums_path, files):
    with open(sums_path, encoding='utf-8') as f:
        sums = parse_sums(f.read())
    if not sums:
        fail(f'{sums_path} lists no files')
    for path in files:
        name = os.path.basename(path)
        if name not in sums:
            fail(f'{name} is not listed in {sums_path}')
        got = sha256(path)
        if got != sums[name]:
            fail(f'{name}: sha256 {got} != {sums[name]}')
        ok(f'{name} sha256 {got} ({os.path.getsize(path)} bytes)')


HANDOFF_PACKAGES = ('.msi', '.zip')


def handoff_list(files):
    """`sha256  path` of each file, the path relative with forward slashes: what the build job
    hands the install tests and the release (#240)."""
    return [f'{sha256(p)}  {p.replace(os.sep, "/")}' for p in files]


def handoff_check(listing):
    """Every file of `listing` (handoff_list lines) is here with that sha256, and none of the
    folders they are in holds an MSI or zip that the listing does not name."""
    want = parse_sums(listing)
    if not want:
        fail('HANDOFF names no files: the build job passed no digests')
    for path, digest in want.items():
        if not os.path.isfile(path):
            fail(f'{path} is missing: it was not handed over')
        got = sha256(path)
        if got != digest:
            fail(f'{path}: sha256 {got}, the build job made {digest}')
        ok(f'{path} is the file the build job made ({digest})')
    for folder in sorted({os.path.dirname(p) or '.' for p in want}):
        for name in sorted(os.listdir(folder)):
            path = name if folder == '.' else f'{folder}/{name}'
            if name.lower().endswith(HANDOFF_PACKAGES) and path not in want:
                fail(f'{path} is not one of the files the build job made')


def cmd_handoff_list(args):
    print('\n'.join(handoff_list(args.files)))


def cmd_handoff_check(args):
    handoff_check(os.environ.get('HANDOFF', ''))


def pack_folders(out, paths):
    """One uncompressed tar file of `paths` (relative: they come back to the same places), so that a
    staged package of thousands of files has one digest on its way to another job (#539)."""
    for path in paths:
        if os.path.isabs(path) or '..' in path.replace('\\', '/').split('/'):
            fail(f'{path} is not below the current folder')
        if not os.path.exists(path):
            fail(f'{path} is missing: nothing to pack')
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with tarfile.open(out, 'w', format=tarfile.PAX_FORMAT) as tar:
        for path in paths:
            tar.add(path)
    ok(f'{out}: {", ".join(paths)}, {os.path.getsize(out) / GIB:.2f} GiB')


def unpack_folders(tars):
    for name in tars:
        with tarfile.open(name) as tar:
            tar.extractall('.', filter='data')
        ok(f'{name}: unpacked')


def cmd_pack_folders(args):
    pack_folders(args.out, args.paths)


def cmd_unpack_folders(args):
    unpack_folders(args.tars)


def cmd_verify_sha256(args):
    verify_files(args.sums, args.files)


def fetch_models(out, variant=FULL_VARIANT, repo=None, runner=subprocess.run):
    """Download the models the full MSI needs from the models release (tag, file names and
    the checksums file all from src/whispernib/models.py) and the pinned VAD file with `gh`, and
    verify them. Returns the paths."""
    repo = repo or os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        fail('GITHUB_REPOSITORY is not set and no --repo was given')
    name = MODEL_NAME[variant]
    cmd = ['gh', 'release', 'download', models.MODELS_TAG, '-R', repo, '-D', out, '--clobber',
           '-p', models.SUMS_FILE, '-p', name]
    print('$', ' '.join(cmd), flush=True)
    runner(cmd, check=True)
    paths = [os.path.join(out, name)]
    verify_files(os.path.join(out, models.SUMS_FILE), paths)
    check_same_bytes_as_legacy(os.path.join(out, models.SUMS_FILE))
    paths.append(fetch_vad(out, repo, runner))
    if variant == FULL_VARIANT:
        paths.append(fetch_adapter(out, repo, runner))
    return paths


def fetch_vad(out, repo, runner=subprocess.run):
    """Download the VAD file into `out`, verified against its pin. Returns its path."""
    tag, want = VAD_PIN
    cmd = ['gh', 'release', 'download', tag, '-R', repo, '-D', out, '--clobber', '-p', VAD_NAME]
    print('$', ' '.join(cmd), flush=True)
    runner(cmd, check=True)
    path = os.path.join(out, VAD_NAME)
    if not os.path.isfile(path):
        fail(f'{path} is missing: every package carries the VAD file')
    got = sha256(path)
    if got != want:
        fail(f'{VAD_NAME}: sha256 {got}, pinned {want}')
    ok(f'{VAD_NAME} sha256 {got} is the pinned one ({os.path.getsize(path)} bytes)')
    return path


def bundled_adapter_name():
    """The file name of the preview adapter the full packages carry (the newest round's)."""
    adapter = models.adapter_asset(models.NEWEST.key)
    if adapter is None or adapter.round not in ADAPTER_PINS:
        fail(f'no pinned preview adapter for round {models.NEWEST.key}: add it to ADAPTER_PINS')
    return adapter.file


def adapter_pin():
    """(release tag, sha256) of the bundled preview adapter."""
    bundled_adapter_name()
    return ADAPTER_PINS[models.NEWEST.key]


def check_adapter_file(path):
    """`path` is the pinned preview adapter, byte for byte."""
    if not os.path.isfile(path):
        fail(f'{path} is missing: the full package must carry the live preview adapter')
    got = sha256(path)
    want = adapter_pin()[1]
    if got != want:
        fail(f'{os.path.basename(path)}: sha256 {got}, pinned {want}')
    ok(f'{os.path.basename(path)} sha256 {got} is the pinned one ({os.path.getsize(path)} bytes)')


def fetch_adapter(out, repo, runner=subprocess.run):
    """Download the preview adapter into <out>\\adapter, verified against its release's checksums
    and against the pin. Returns its path."""
    name = bundled_adapter_name()
    folder = os.path.join(out, ADAPTER_DOWNLOADS)
    cmd = ['gh', 'release', 'download', adapter_pin()[0], '-R', repo, '-D', folder, '--clobber',
           '-p', models.SUMS_FILE, '-p', name]
    print('$', ' '.join(cmd), flush=True)
    runner(cmd, check=True)
    path = os.path.join(folder, name)
    verify_files(os.path.join(folder, models.SUMS_FILE), [path])
    check_adapter_file(path)
    return path


def legacy_name(name):
    """The name a file of the models release had in the legacy release (#42): the model's old
    name, or the same name (the VAD file of then); None for a file it did not have."""
    for spec in models.MODEL_ASSETS:
        if spec.file == name:
            # only the r3.2 round had an earlier name; r4's, r6's and r7.1's files are new bytes (None)
            return next(iter(models.asset_names(spec)[1:]), None)
    return name if name in LEGACY_RELEASE else None


def check_same_bytes_as_legacy(sums_path):
    """#42: the models release under the new names carries the very bytes of the legacy one, so a
    file a user has under an old name verifies against the new SHA256SUMS.txt. Every file the
    new sums list that the legacy release had must have the legacy digest."""
    with open(sums_path, encoding='utf-8') as f:
        sums = parse_sums(f.read())
    for name, digest in sums.items():
        old = legacy_name(name)
        if old is None or old not in LEGACY_RELEASE:
            continue
        want = LEGACY_RELEASE[old][1]
        if digest != want:
            fail(f'{name}: sha256 {digest} differs from {old} in {models.LEGACY_MODELS_TAG} ({want})')
        ok(f'{name} has the bytes of {old}')


def cmd_fetch_models(args):
    fetch_models(args.out, args.variant, args.repo)


# #42: the release every installed 0.2.0 reads (models.LEGACY_MODELS_TAG). It is never changed:
# its tag, these file names, their sizes and the digests its SHA256SUMS.txt lists are constants
# in shipped binaries. Recorded from `gh release view models-r32` and its SHA256SUMS.txt
# (2026-12-07, docs/model-rename-design.md); the new release must carry the same bytes.
LEGACY_RELEASE = {
    'ggml-breeze-turbo-r32-q8_0.bin':
        (874188075, 'b671fe55fc542b8f8bb09adebd06d43c4325f34a75471bd1b67788c47531898a'),
    'ggml-breeze-turbo-r32-f16.bin':
        (1624555275, 'dbe073bbff390034cf5324cdfcab3cc55485187cc3ee9838a3a87da482f054f9'),
    'ggml-silero-v6.2.0.bin':
        (885098, '2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987'),
}


def check_legacy_models(repo=None, runner=subprocess.run):
    """Read-only: the legacy models release is still there exactly as 0.2.0 needs it -- every
    file of LEGACY_RELEASE uploaded with its size, and SHA256SUMS.txt listing each with its
    digest. Anyone touching that release turns CI red. Downloads only the checksums file."""
    repo = repo or os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        fail('GITHUB_REPOSITORY is not set and no --repo was given')
    tag = models.LEGACY_MODELS_TAG
    cmd = ['gh', 'release', 'view', tag, '-R', repo, '--json', 'assets']
    print('$', ' '.join(cmd), flush=True)
    r = runner(cmd, check=True, capture_output=True, text=True)
    assets = {a.get('name'): a for a in json.loads(r.stdout).get('assets') or []}
    cmd = ['gh', 'release', 'download', tag, '-R', repo, '-p', models.SUMS_FILE, '-O', '-']
    print('$', ' '.join(cmd), flush=True)
    sums = parse_sums(runner(cmd, check=True, capture_output=True, text=True).stdout)
    if models.SUMS_FILE not in assets:
        fail(f'{tag} has no {models.SUMS_FILE}: every installed 0.2.0 loses the model download')
    for name, (size, digest) in LEGACY_RELEASE.items():
        asset = assets.get(name)
        if asset is None:
            fail(f'{tag} lacks {name}')
        if asset.get('state', 'uploaded') != 'uploaded' or int(asset.get('size') or 0) != size:
            fail(f"{tag}: {name} is {asset.get('size')} bytes ({asset.get('state')}), not {size}")
        if sums.get(name) != digest:
            fail(f'{tag}: {models.SUMS_FILE} lists {sums.get(name)!r} for {name}, not {digest}')
        ok(f'{tag}: {name} {size} bytes, sha256 {digest}')


def cmd_check_legacy_models(args):
    check_legacy_models(args.repo)


def cmd_sums(args):
    lines = [f'{sha256(p)}  {os.path.basename(p)}' for p in args.files]
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))


# --- staging ------------------------------------------------------------------------------

# #15: the ggml CPU variants (GGML_CPU_ALL_VARIANTS) the MSI does not ship. whisper-server's
# ggml_backend_load_best() loads every ggml-cpu-*.dll next to it, asks each for its score and
# keeps the highest; a variant scores 0 on a CPU lacking any feature it was built for, and the
# baseline ggml-cpu-x64.dll requires nothing, so it scores at least 1 on every x86-64 CPU
# (ggml v1.9.6: ggml-backend-reg.cpp, ggml-cpu/arch/x86/cpu-feats.cpp). Leaving a variant out
# therefore only moves the CPUs it served to the next-best variant: slower, never wrong.
#   cannonlake  (AVX-512 + VBMI): Cannon Lake shipped as two low-end laptop chips; Ice Lake and
#               later, and Zen 4/5, have VNNI too and score higher on icelake -> skylakex
#   cascadelake (AVX-512 + VNNI): Xeon Scalable 2nd gen / Xeon W / Core X servers and
#               workstations -> skylakex (loses AVX-512 VNNI for the quantised dot products)
STAGE_DROPPED_CPU_VARIANTS = ('ggml-cpu-cannonlake.dll', 'ggml-cpu-cascadelake.dll')
CPU_BASELINE = 'ggml-cpu-x64.dll'

# #14: the decode-only LGPL FFmpeg (packaging/windows/build-ffmpeg.sh), staged as <install>\ffmpeg\,
# the folder src/whispernib/transcripts/media.py (BUNDLED_FFMPEG) opens in the frozen app.
FFMPEG_DIR = 'ffmpeg'
FFMPEG_EXE = 'ffmpeg.exe'
FFMPEG_LIBS = ('avcodec', 'avformat', 'avutil', 'swresample', 'avfilter')   # <name>-<major>.dll
FFMPEG_TEXTS = ('CONFIGURE.txt', 'SOURCE.txt', 'COPYING.LGPLv2.1', 'MINGW-W64-RUNTIME.txt',
                'GCC-RUNTIME-EXCEPTION.txt')
FFMPEG_MAX_BYTES = 20 * 1024 * 1024          # the MSI must not double in size (spec estimate ~10 MB)
FFMPEG_FORBIDDEN = ('--enable-gpl', '--enable-nonfree', '--enable-libx264', '--enable-libx265')
# What the bundled FFmpeg may import besides its own DLLs: DLLs every supported Windows has in
# System32. msvcrt.dll is the C runtime mingw-w64 links against by default; bcrypt (avutil's
# random seed), shell32 (ffmpeg.exe's wide argv), ole32 / psapi (ffmpeg_suggest) are system DLLs.
# Anything else, above all libwinpthread-1.dll / libgcc_s_*.dll of the cross toolchain, would be
# missing on the user's PC.
WINDOWS_SYSTEM_DLLS = frozenset(('kernel32.dll', 'msvcrt.dll', 'bcrypt.dll', 'shell32.dll', 'ole32.dll',
                                 'psapi.dll', 'user32.dll', 'advapi32.dll'))
# #376: the helper that records the sound of one program (tools/app-audio/build.sh), staged as
# <install>\app-audio\, where src/whispernib/app_capture opens it in the frozen app.
APP_AUDIO_DIR = 'app-audio'
APP_AUDIO_EXE = 'app-audio-helper.exe'
APP_AUDIO_MAX_BYTES = 2 * 1024 * 1024        # 0.35 MB when it came in
# besides WINDOWS_SYSTEM_DLLS: the audio engine, COM, version resources, Rust's random numbers
APP_AUDIO_SYSTEM_DLLS = WINDOWS_SYSTEM_DLLS | {'ntdll.dll', 'bcryptprimitives.dll', 'combase.dll', 'mmdevapi.dll',
                                               'oleaut32.dll', 'version.dll'}
FFMPEG_FIXTURE = os.path.join(REPO, 'tests', 'fixtures', 'transcripts', 'tones.mp4')
FFMPEG_FIXTURE_SAMPLES = 6 * 16000           # 6 s at 16 kHz (tools/make_transcript_fixtures.py)
FFMPEG_SAMPLE_TOLERANCE = 800                # 0.05 s, as tests/test_transcript_media.py
# #123: the audio of each transcript segment is cut with the bundled FFmpeg (media.cut_clip), so the
# build must be able to WRITE what the exporter offers. Each fixture below is cut into both formats
# and the clip read back; `FFMPEG_CLIP_SOURCES` is fixture -> (sample rate, channels) of the SOURCE,
# which the clip must keep: AAC in MP4 decodes to floats (the build converts them to 16-bit),
# 8 kHz mono PCM must not be resampled, and Opus in Matroska is 48 kHz.
FFMPEG_CLIP_FORMATS = ('wav', 'flac')
FFMPEG_CLIP_SOURCES = {'tones.mp4': (44100, 2), 'tones.wav': (8000, 1), 'tones.mkv': (48000, 2)}
FFMPEG_CLIP_START_S = 1.0
FFMPEG_CLIP_LENGTH_S = 2.0
FFMPEG_CLIP_TOLERANCE_S = 0.05


# #168, #208: the whisper.cpp folder is the FORK (v1.9.6 + packaging/whisper.cpp/patches), built by
# build-whispercpp.ps1, which writes this marker beside the files. `stage` reads it, so a cached or
# hand-made folder of the stock server cannot be staged by accident.
FORK_MARKER = 'whisper.cpp-fork.txt'
FORK_PATCH_DIR = os.path.join(REPO, 'packaging', 'whisper.cpp', 'patches')
# the programs the patches add for their `--api-test` runs (whisper-stream-encode.exe, -decode.exe),
# with DLLs of their own: built into <build>\test-programs when asked for (build-whispercpp.ps1
# -TestPrograms), never installed. The first name also drops a copy of them beside the server.
FORK_TEST_PROGRAMS = ('test-programs', 'whisper-stream-*')


def fork_patch_names():
    return sorted(n for n in os.listdir(FORK_PATCH_DIR) if n.startswith('0') and n.endswith('.patch'))


def check_fork_build(whispercpp, expected_tree=None):
    """
    Fail unless `whispercpp` was built from the patch series of this checkout: its marker lists
    exactly the patches of packaging/whisper.cpp/patches, in order, and (when `expected_tree`, by
    default the WHISPER_CPP_PATCHED_TREE of the workflow) names the tree they must produce.
    """
    marker = os.path.join(whispercpp, FORK_MARKER)
    if not os.path.isfile(marker):
        fail(f'{whispercpp} has no {FORK_MARKER}: it is not a build of the patched whisper.cpp '
             '(packaging/windows/build-whispercpp.ps1)')
    with open(marker, encoding='utf-8') as f:
        lines = [line.strip() for line in f if line.strip()]
    trees = [line[len('tree: '):] for line in lines if line.startswith('tree: ')]
    patches = [line[len('patch: '):] for line in lines if line.startswith('patch: ')]
    want = fork_patch_names()
    if not want:
        fail(f'no patches in {FORK_PATCH_DIR}')
    if patches != want:
        fail(f'{marker} lists patches {patches}, the checkout has {want}: the whisper.cpp build is stale')
    if len(trees) != 1 or not re.fullmatch(r'[0-9a-f]{40}', trees[0]):
        fail(f'{marker} has no single "tree: <sha>" line')
    expected_tree = expected_tree or os.environ.get('WHISPER_CPP_PATCHED_TREE')
    if expected_tree and trees[0] != expected_tree:
        fail(f'{marker}: tree {trees[0]}, WHISPER_CPP_PATCHED_TREE says {expected_tree}')
    return trees[0]


def stage(app, whispercpp, models_src, variant, out, app_audio, notices=None, ffmpeg=None):
    """
    The folder the MSI installs:

        WhisperNib.exe, _internal\\             PyInstaller one-folder bundle (#44)
        whisper.cpp\\                           whisper-server.exe of the fork (#168; not its test
                                                programs), ggml/whisper DLLs, CRT
        models\\ggml-whisper-turbo-zhtw.bin     the variant's model under a neutral name
                                                (NOT in the app-only package, variant 'app')
        models\\whisper-turbo-zhtw-*-adapter.gguf the live preview's adapter (#208; only 'q8_0')
        models\\ggml-silero-v6.0.0.bin
        models\\variant.txt                     'q8_0', 'f16' or 'app'
        ffmpeg\\                               the decode-only LGPL FFmpeg (#14): ffmpeg.exe, its
                                                libav* DLLs and the FFMPEG_TEXTS
                                                (build-ffmpeg.sh; `--ffmpeg`)
        app-audio\\app-audio-helper.exe         records the sound of one program (#376; `--app-audio`);
                                                its licence texts are in THIRD_PARTY_NOTICES.txt
        licenses\\                             Apache text and NOTICE of this app, the GPL-3.0 text
                                                the LGPL texts build on, whisper.cpp's MIT,
                                                THIRD_PARTY_NOTICES.txt
    """
    if variant != APP_VARIANT and variant not in MODEL_NAME:
        fail(f'unknown variant {variant!r}')
    helper = os.path.join(app_audio, APP_AUDIO_EXE)
    if not os.path.isfile(helper):
        fail(f'{app_audio} lacks {APP_AUDIO_EXE} (tools/app-audio/build.sh)')
    check_fork_build(whispercpp)
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(app, out)
    shutil.copytree(whispercpp, os.path.join(out, 'whisper.cpp'),
                    ignore=shutil.ignore_patterns('samples', 'LICENSE*', FORK_MARKER, *FORK_TEST_PROGRAMS,
                                                  *STAGE_DROPPED_CPU_VARIANTS))
    # the fallback every CPU can run must be there whenever any CPU variant is
    wdir = os.path.join(out, 'whisper.cpp')
    if (any(n.lower().startswith('ggml-cpu-') for n in os.listdir(wdir))
            and not os.path.isfile(os.path.join(wdir, CPU_BASELINE))):
        fail(f'staged whisper.cpp has CPU variants but not the baseline {CPU_BASELINE}')
    mdir = os.path.join(out, 'models')
    os.makedirs(mdir)
    if variant != APP_VARIANT:
        shutil.copyfile(os.path.join(models_src, MODEL_NAME[variant]),
                        os.path.join(mdir, INSTALLED_MODEL_NAME))
    if variant == FULL_VARIANT:
        name = bundled_adapter_name()
        shutil.copyfile(os.path.join(models_src, ADAPTER_DOWNLOADS, name), os.path.join(mdir, name))
    shutil.copyfile(os.path.join(models_src, VAD_NAME), os.path.join(mdir, VAD_NAME))
    with open(os.path.join(mdir, 'variant.txt'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(variant + '\n')
    if ffmpeg:
        # where src/whispernib/transcripts/media.py looks in the frozen app (BUNDLED_FFMPEG)
        shutil.copytree(ffmpeg, os.path.join(out, FFMPEG_DIR))
    os.makedirs(os.path.join(out, APP_AUDIO_DIR))
    shutil.copyfile(helper, os.path.join(out, APP_AUDIO_DIR, APP_AUDIO_EXE))
    ldir = os.path.join(out, 'licenses')
    os.makedirs(ldir)
    # the program's own licence (Apache-2.0 since 0.2.0-rc.8) and NOTICE, and the GPL-3.0 text
    # that the LGPL-3.0 texts of PySide6 and pynput (THIRD_PARTY_NOTICES.txt) build on
    shutil.copyfile(os.path.join(REPO, 'LICENSE'), os.path.join(ldir, 'WhisperNib-LICENSE.txt'))
    shutil.copyfile(os.path.join(REPO, 'NOTICE'), os.path.join(ldir, 'WhisperNib-NOTICE.txt'))
    shutil.copyfile(os.path.join(HERE, 'licenses', 'GPL-3.0.txt'), os.path.join(ldir, 'GPL-3.0.txt'))
    if notices:
        shutil.copyfile(notices, os.path.join(ldir, 'THIRD_PARTY_NOTICES.txt'))
    wlic = os.path.join(whispercpp, 'LICENSE')
    if os.path.exists(wlic):
        shutil.copyfile(wlic, os.path.join(ldir, 'whisper.cpp-LICENSE.txt'))
    required = [APP_EXE, os.path.join('whisper.cpp', 'whisper-server.exe')]
    if ffmpeg:
        required.append(os.path.join(FFMPEG_DIR, FFMPEG_EXE))
    for name in required:
        if not os.path.isfile(os.path.join(out, name)):
            fail(f'staged folder lacks {name}')
    total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
    ok(f'staged {variant} into {out}: {total / GIB:.2f} GiB')
    return total


def pe_imports(data):
    """
    The DLL names a PE image (`data`, bytes) imports, from its import table and its delay-load
    table, in file order. Standard library only, like src/whispernib/pe_resources.py.

    Raises ValueError when `data` is not a PE image or a table points outside it.
    """
    try:
        if data[:2] != b'MZ':
            raise ValueError('no MZ header')
        pe = struct.unpack_from('<I', data, 0x3C)[0]
        if data[pe:pe + 4] != b'PE\0\0':
            raise ValueError('no PE signature')
        sections = struct.unpack_from('<H', data, pe + 6)[0]
        opt_size = struct.unpack_from('<H', data, pe + 20)[0]
        opt = pe + 24
        magic = struct.unpack_from('<H', data, opt)[0]
        if magic not in (0x10B, 0x20B):
            raise ValueError(f'unknown optional header magic {magic:#x}')
        dirs = opt + {0x10B: 96, 0x20B: 112}[magic]
        count = struct.unpack_from('<I', data, dirs - 4)[0]           # NumberOfRvaAndSizes
        table = opt + opt_size

        def offset(rva):
            for i in range(sections):
                vsize, vaddr, rawsize, rawptr = struct.unpack_from('<IIII', data, table + 40 * i + 8)
                if vaddr <= rva < vaddr + max(vsize, rawsize):
                    return rva - vaddr + rawptr
            raise ValueError(f'RVA {rva:#x} is in no section')

        def c_string(rva):
            start = offset(rva)
            end = data.index(b'\0', start)
            return data[start:end].decode('ascii')

        names = []
        # (data directory, descriptor size, offset of the name RVA): 1 = IMAGE_IMPORT_DESCRIPTOR,
        # 13 = the delay-load descriptor
        for index, size, name_at in ((1, 20, 12), (13, 32, 4)):
            if index >= count:
                continue
            rva = struct.unpack_from('<I', data, dirs + 8 * index)[0]
            if not rva:
                continue
            at = offset(rva)
            while True:
                entry = data[at:at + size]
                if len(entry) < size:
                    raise ValueError('an import table runs past the end of the file')
                if not any(entry):
                    break
                names.append(c_string(struct.unpack_from('<I', data, at + name_at)[0]))
                at += size
        return names
    except (struct.error, IndexError) as e:
        raise ValueError(f'truncated PE image: {e}') from None


def _run_text(runner, cmd):
    proc = runner(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
    return (proc.stdout or '') + (proc.stderr or '')


def decode_file(path, exe):
    """Decode `path` with `exe` through the app's own code path (media.decode_to_pcm); the
    sample count. Raises media.MediaError as the app would see it."""
    from whispernib.transcripts import media
    with tempfile.TemporaryDirectory() as tmp:
        return media.decode_to_pcm(path, exe, os.path.join(tmp, 'out.pcm'),
                                   lambda _s: None, lambda: False)


def decode_fixture(exe):
    """Decode FFMPEG_FIXTURE with `exe`; the sample count."""
    return decode_file(FFMPEG_FIXTURE, exe)


FIXTURES_DIR = os.path.dirname(FFMPEG_FIXTURE)
NO_AUDIO_FIXTURES = ('video-no-audio.mp4',)
# Review Focus 2 of the plan: a source path with Chinese characters and spaces
NON_ASCII_FIXTURE = os.path.join('會議 錄影', '第 3 次.mp4')


def fixture_decode_problems(exe, decode=None):
    """
    (problems, [(fixture, outcome)]) of decoding every file of tests/fixtures/transcripts/ with
    `exe`, plus tones.mp4 copied under NON_ASCII_FIXTURE: each decodes to
    FFMPEG_FIXTURE_SAMPLES +- FFMPEG_SAMPLE_TOLERANCE, and the NO_AUDIO_FIXTURES fail with
    MediaError('no_audio'). `decode(path, exe)` -> samples (default: decode_file).
    """
    from whispernib.transcripts import media
    decode = decode or decode_file
    problems, results = [], []
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, NON_ASCII_FIXTURE)
        os.makedirs(os.path.dirname(copy))
        shutil.copyfile(FFMPEG_FIXTURE, copy)
        paths = [os.path.join(FIXTURES_DIR, n) for n in sorted(os.listdir(FIXTURES_DIR))
                 if not n.startswith('.')] + [copy]
        for path in paths:
            name = os.path.relpath(path, tmp) if path == copy else os.path.basename(path)
            try:
                outcome = decode(path, exe)
            except media.MediaError as e:
                outcome = f'{e.kind}: {e.detail}'
                if os.path.basename(path) in NO_AUDIO_FIXTURES and e.kind == 'no_audio':
                    results.append((name, outcome))
                    continue
                problems.append(f'{name}: {outcome}')
                results.append((name, outcome))
                continue
            results.append((name, outcome))
            if os.path.basename(path) in NO_AUDIO_FIXTURES:
                problems.append(f'{name}: decoded {outcome} samples, expected no_audio')
            elif abs(outcome - FFMPEG_FIXTURE_SAMPLES) > FFMPEG_SAMPLE_TOLERANCE:
                problems.append(f'{name}: {outcome} samples, expected '
                                f'{FFMPEG_FIXTURE_SAMPLES} +- {FFMPEG_SAMPLE_TOLERANCE}')
    return problems, results


def cmd_decode_fixtures(args):
    problems, results = fixture_decode_problems(args.exe)
    for name, outcome in results:
        print(f'  {name}: {outcome}', flush=True)
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{args.exe}: {len(problems)} fixture(s) did not decode as expected')
    ok(f'{args.exe}: {len(results)} files decoded as expected')


WAITING_NAME = 'TBM2A37.tmp'                          # what Windows Installer called it (#130)
PYTHON_312_MAGIC = (3531).to_bytes(2, 'little') + b'\r\n'      # the library 0.2.4 bundled


def queue_repair_problems(library, root, later, link):
    """
    #133: the repair of a queued stale library, on real files below `root` and a real queue, up to
    the restart itself, which is played by hand here. `later(source, target or None)` queues an
    operation for the next restart, `link(folder, link)` makes a junction. Returns [problem].
    """
    import zipfile
    from whispernib import install_files as files
    folder = os.path.join(root, '非 ASCII 路徑', 'WhisperNib')
    internal = os.path.join(folder, '_internal')
    os.makedirs(internal)
    installed, waiting = os.path.join(internal, files.LIBRARY), os.path.join(internal, WAITING_NAME)
    shutil.copyfile(library, installed)
    with zipfile.ZipFile(waiting, 'w') as z:
        z.writestr('encodings/__init__.pyc', PYTHON_312_MAGIC + b'\0' * 12)
    good, old = sha256(installed), sha256(waiting)
    problems = []

    def expect(what, got, wanted):
        print(f'  {what}: {got!r}', flush=True)
        if got != wanted:
            problems.append(f'{what}: {got!r}, expected {wanted!r}')

    def broken():
        return [os.path.basename(p) for p in files.broken_by_restart(files.read_operations(), folder)]

    expect('broken before anything is queued', broken(), [])
    later(installed, None)
    later(waiting, installed)
    for op in files.queued_here(files.read_operations(), folder):
        print(f'  queued: {op.source} -> {op.target or "(delete)"}', flush=True)
    expect('broken once the old library is queued', broken(), [files.LIBRARY])
    with open(waiting, 'rb'):                        # no FILE_SHARE_DELETE: it cannot be replaced
        expect('repair while the waiting file is held open', files.repair(folder), False)
    expect('the waiting file is untouched by that', sha256(waiting) == old, True)
    expect('nothing is left behind', sorted(os.listdir(internal)), sorted([WAITING_NAME, files.LIBRARY]))
    with open(installed, 'rb'):                      # reading the installed one is enough
        expect('repair', files.repair(folder), True)
    expect('the waiting file holds the installed library', sha256(waiting) == good, True)
    expect('broken after the repair', broken(), [])
    os.remove(installed)                             # what the restart does with the two entries
    os.rename(waiting, installed)
    expect('the library after the restart, played by hand', sha256(installed) == good, True)

    elsewhere, junction = os.path.join(root, 'elsewhere'), os.path.join(internal, 'linked')
    os.mkdir(elsewhere)
    with open(os.path.join(elsewhere, WAITING_NAME), 'wb') as f:
        f.write(b'not ours')
    link(elsewhere, junction)
    try:
        later(installed, None)
        later(os.path.join(junction, WAITING_NAME), installed)
        expect('broken by a file behind a junction', broken(), [files.LIBRARY])
        expect('repair through a junction', files.repair(folder), False)
        with open(os.path.join(elsewhere, WAITING_NAME), 'rb') as f:
            expect('the file behind the junction', f.read(), b'not ours')
    finally:
        os.rmdir(junction) if sys.platform == 'win32' else os.remove(junction)
    return problems


def cmd_queue_repair_test(args):
    """queue_repair_problems with the real MoveFileEx queue (HKLM: the runner is an administrator),
    which is put back as it was; the runner is never restarted."""
    import ctypes
    import winreg
    from ctypes import wintypes
    from whispernib import install_files as files
    name = files.QUEUE_VALUES[0]
    move = ctypes.WinDLL('kernel32', use_last_error=True).MoveFileExW
    move.argtypes, move.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD], wintypes.BOOL

    def later(source, target):
        if not move(source, target, 4):              # MOVEFILE_DELAY_UNTIL_REBOOT
            raise ctypes.WinError(ctypes.get_last_error())

    def link(target, path):
        subprocess.run(['cmd', '/c', 'mklink', '/J', path, target], check=True)

    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, files.SESSION_MANAGER_KEY, 0, access) as key:
        try:
            before = winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            before = None
        try:
            with tempfile.TemporaryDirectory() as root:
                problems = queue_repair_problems(args.library, root, later, link)
        finally:
            if before is None:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:            # nothing was queued in the end
                    pass
            else:
                winreg.SetValueEx(key, name, 0, winreg.REG_MULTI_SZ, before)
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{len(problems)} problem(s) repairing a queued replace')
    ok('a queued stale library is repaired before the restart')


def audio_file_info(path, fmt):
    """(sample rate, channels, bits per sample, frames) of the WAV or FLAC file `path`, read from
    its header (no FFmpeg, no third-party package): a WAV through `wave`, a FLAC from its
    STREAMINFO block. Raises ValueError for a file that is not one."""
    if fmt == 'wav':
        try:
            with wave.open(path, 'rb') as w:
                return w.getframerate(), w.getnchannels(), w.getsampwidth() * 8, w.getnframes()
        except (wave.Error, EOFError) as e:
            raise ValueError(f'not a WAV file: {e}') from None
    with open(path, 'rb') as f:
        head = f.read(34)
    if len(head) < 34 or head[:4] != b'fLaC':
        raise ValueError('not a FLAC file (no fLaC marker and STREAMINFO block)')
    # STREAMINFO: 2+2 bytes of block sizes, 3+3 of frame sizes, then 20 bits of rate, 3 of
    # channels - 1, 5 of bits per sample - 1 and 36 of samples
    packed = int.from_bytes(head[18:26], 'big')
    return packed >> 44, ((packed >> 41) & 7) + 1, ((packed >> 36) & 31) + 1, packed & (2 ** 36 - 1)


def cut_fixture(path, exe, fmt, out_path):
    """Cut FFMPEG_CLIP_LENGTH_S seconds of `path` into `out_path` through the app's own code path
    (media.cut_clip); raises media.MediaError as the app would see it."""
    from whispernib.transcripts import media
    media.cut_clip(path, exe, FFMPEG_CLIP_START_S, FFMPEG_CLIP_LENGTH_S, out_path, fmt)


def clip_problems(exe, cut=None, info=None):
    """
    (problems, [(fixture, format, rate, channels, bits, seconds)]) of cutting a WAV and a FLAC clip
    from each of FFMPEG_CLIP_SOURCES with `exe` (#123): the clip must be written, be a file of
    that format, keep the source's sample rate and channels, be 16-bit, and be
    FFMPEG_CLIP_LENGTH_S long (+- FFMPEG_CLIP_TOLERANCE_S). `cut(path, exe, fmt, out)` and
    `info(path, fmt)` default to cut_fixture and audio_file_info.
    """
    from whispernib.transcripts import media
    cut, info = cut or cut_fixture, info or audio_file_info
    problems, results = [], []
    with tempfile.TemporaryDirectory() as tmp:
        for name, (rate, channels) in FFMPEG_CLIP_SOURCES.items():
            for fmt in FFMPEG_CLIP_FORMATS:
                label = f'{name} -> {fmt}'
                out = os.path.join(tmp, f'{name}.{fmt}')
                try:
                    cut(os.path.join(FIXTURES_DIR, name), exe, fmt, out)
                    got_rate, got_channels, bits, frames = info(out, fmt)
                except media.MediaError as e:
                    problems.append(f'{label}: {e.kind}: {e.detail}')
                    continue
                except (OSError, ValueError) as e:
                    problems.append(f'{label}: the clip cannot be read back: {e}')
                    continue
                seconds = frames / got_rate if got_rate else 0.0
                results.append((name, fmt, got_rate, got_channels, bits, seconds))
                if (got_rate, got_channels) != (rate, channels):
                    problems.append(f'{label}: {got_rate} Hz, {got_channels} channel(s); the source '
                                    f'has {rate} Hz, {channels} and the clip must keep both')
                if bits != 16:
                    problems.append(f'{label}: {bits}-bit, expected 16')
                if abs(seconds - FFMPEG_CLIP_LENGTH_S) > FFMPEG_CLIP_TOLERANCE_S:
                    problems.append(f'{label}: {seconds:.3f} s long, expected {FFMPEG_CLIP_LENGTH_S} '
                                    f'+- {FFMPEG_CLIP_TOLERANCE_S}')
    return problems, results


def ffmpeg_problems(folder, runner=subprocess.run, decode=None, run_it=True, clips=None):
    """
    (problems, measured) of a decode-first FFmpeg folder (build-ffmpeg.sh's output, or the staged
    <install>\\ffmpeg\\). The files: ffmpeg.exe, one DLL of each FFMPEG_LIBS, the FFMPEG_TEXTS, under
    FFMPEG_MAX_BYTES, every import a Windows system DLL or a DLL of the folder. With `run_it`
    (Windows only, it executes ffmpeg.exe): `-buildconf` printed a configuration without any of
    FFMPEG_FORBIDDEN, `-L` names the GNU Lesser General Public License, the fixture decodes
    to its length (`decode(exe)` -> samples; default: the app's media.decode_to_pcm), and it writes
    a WAV and a FLAC clip of FFMPEG_CLIP_SOURCES that keep each source's rate and channels
    (`clips(exe)` -> (problems, results); default: clip_problems).
    """
    problems = []
    measured = {'files': {}, 'imports': {}}
    exe = os.path.join(folder, FFMPEG_EXE)
    if not os.path.isfile(exe):
        return [f'{folder} lacks {FFMPEG_EXE}'], measured
    names = sorted(os.listdir(folder))
    for lib in FFMPEG_LIBS:
        if not any(re.fullmatch(rf'{lib}-\d+\.dll', n, re.I) for n in names):
            problems.append(f'{folder} lacks {lib}-<major>.dll')
    for text in FFMPEG_TEXTS:
        if not os.path.isfile(os.path.join(folder, text)):
            problems.append(f'{folder} lacks {text}')
    total = 0
    for d, _dirs, files in os.walk(folder):
        for f in files:
            size = os.path.getsize(os.path.join(d, f))
            total += size
            measured['files'][os.path.relpath(os.path.join(d, f), folder)] = size
    measured['bytes'] = total
    if total >= FFMPEG_MAX_BYTES:
        problems.append(f'{folder} is {total / 2 ** 20:.1f} MiB, not under {FFMPEG_MAX_BYTES / 2 ** 20:.0f} MiB')
    bundled = {n.lower() for n in names if n.lower().endswith('.dll')}
    for name in names:
        if not name.lower().endswith(('.exe', '.dll')):
            continue
        with open(os.path.join(folder, name), 'rb') as f:
            try:
                imports = pe_imports(f.read())
            except ValueError as e:
                problems.append(f'{name}: {e}')
                continue
        measured['imports'][name] = imports
        for dll in imports:
            low = dll.lower()
            if low not in bundled and low not in WINDOWS_SYSTEM_DLLS and not low.startswith('api-ms-win-'):
                problems.append(f'{name} imports {dll}: neither a Windows system DLL nor a bundled FFmpeg DLL')
    if not run_it:
        return problems, measured
    buildconf = _run_text(runner, [exe, '-hide_banner', '-buildconf'])
    measured['buildconf'] = buildconf
    flags = re.findall(r'--[A-Za-z0-9_-]+', buildconf)
    if 'configuration:' not in buildconf or not flags:
        problems.append(f'{FFMPEG_EXE} -buildconf printed no configuration')
    for flag in FFMPEG_FORBIDDEN:
        if flag in flags:
            problems.append(f'{FFMPEG_EXE} was configured with {flag}')
    licence = ' '.join(_run_text(runner, [exe, '-hide_banner', '-L']).split())
    measured['licence'] = licence
    if 'GNU Lesser General Public License' not in licence:
        problems.append(f'{FFMPEG_EXE} -L does not name the GNU Lesser General Public License: {licence[:200]!r}')
    samples = (decode or decode_fixture)(exe)
    measured['samples'] = samples
    if abs(samples - FFMPEG_FIXTURE_SAMPLES) > FFMPEG_SAMPLE_TOLERANCE:
        problems.append(f'{os.path.basename(FFMPEG_FIXTURE)} decoded to {samples} samples, '
                        f'expected {FFMPEG_FIXTURE_SAMPLES} +- {FFMPEG_SAMPLE_TOLERANCE}')
    clip_issues, measured['clips'] = (clips or clip_problems)(exe)
    problems.extend(clip_issues)
    return problems, measured


def cmd_check_ffmpeg(args):
    problems, measured = ffmpeg_problems(args.folder, run_it=not args.no_run)
    for name, size in sorted(measured['files'].items()):
        print(f'  {size:>10}  {name}', flush=True)
    for name, imports in sorted(measured['imports'].items()):
        print(f'  {name} imports {", ".join(imports)}', flush=True)
    if 'buildconf' in measured:
        print(measured['buildconf'].rstrip(), flush=True)
        print(f'  -L: {measured["licence"][:160]}', flush=True)
        print(f'  {os.path.basename(FFMPEG_FIXTURE)}: {measured["samples"]} samples', flush=True)
        for name, fmt, rate, channels, bits, seconds in measured['clips']:
            print(f'  clip {name} -> {fmt}: {rate} Hz, {channels} ch, {bits}-bit, {seconds:.3f} s',
                  flush=True)
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{args.folder}: {len(problems)} problem(s) with the bundled FFmpeg')
    ok(f'{args.folder}: LGPL FFmpeg (decode, WAV and FLAC clips), {measured["bytes"] / 2 ** 20:.2f} MiB'
       + ('' if args.no_run else f', fixture decoded to {measured["samples"]} samples, '
                                 f'{len(measured["clips"])} clips written'))


def app_audio_problems(folder, version):
    """(problems, imports) of the --out of tools/app-audio/build.sh: the exe is there, is small, imports only
    DLLs of Windows and carries `version` in its version resource. Any OS: nothing is run."""
    exe = os.path.join(folder, APP_AUDIO_EXE)
    if not os.path.isfile(exe):
        return [f'{folder} lacks {APP_AUDIO_EXE}'], []
    with open(exe, 'rb') as f:
        data = f.read()
    problems = []
    if len(data) >= APP_AUDIO_MAX_BYTES:
        problems.append(f'{exe} is {len(data)} bytes, not under {APP_AUDIO_MAX_BYTES}')
    try:
        imports = pe_imports(data)
    except ValueError as e:
        return [*problems, f'{exe}: {e}'], []
    for dll in sorted({d.lower() for d in imports}):
        if dll not in APP_AUDIO_SYSTEM_DLLS and not dll.startswith('api-ms-win-'):
            problems.append(f'{exe} imports {dll}: not a Windows system DLL')
    # a String of the version resource: key, zero, padding to 4 bytes, value, zero, all UTF-16
    found = re.search('ProductVersion\0'.encode('utf-16le') + rb'(?:\0\0)?((?:[ -~]\0)+)\0\0', data)
    carried = found.group(1).decode('utf-16le') if found else None
    if carried != version:
        problems.append(f'{exe} carries the version {carried!r}, this build is {version!r}')
    return problems, imports


def cmd_check_app_audio(args):
    import notices
    problems, imports = app_audio_problems(args.folder, args.version)
    entries, missing = notices.app_audio_entries(os.path.join(args.folder, 'licenses'), REPO)
    problems += missing + notices.hand_problems(entries)
    ours, library = notices.helper_crates(REPO)
    print(f'  licence texts: {len(ours)} crates, {len(library)} crates in the Rust library')
    for entry in entries:
        print(f'  {entry.name} {entry.version}: {len(entry.texts)} text(s), {entry.source}')
    print(f'  {APP_AUDIO_EXE} imports {", ".join(imports)}', flush=True)
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{args.folder}: {len(problems)} problem(s) with the app-audio helper')
    ok(f'{args.folder}: {APP_AUDIO_EXE} {args.version}, {os.path.getsize(os.path.join(args.folder, APP_AUDIO_EXE))} '
       'bytes, imports only DLLs of Windows, every licence text is there')


def cmd_stage(args):
    stage(args.app, args.whispercpp, args.models, args.variant, args.out, args.app_audio, args.notices, args.ffmpeg)


# --- PyInstaller bootloader without COMCTL32 (#148) ---------------------------------------
#
# The windowed bootloader of PyInstaller (runw.exe, which becomes WhisperNib.exe) imports
# LoadIconMetric from COMCTL32.dll by ordinal 380, statically, for the icon of its
# unhandled-exception dialog. That export exists only in Common Controls 6; when a start gets
# no v6 activation context the loader binds system32's comctl32 5.82 and Windows refuses to
# start the program ("The ordinal 380 could not be located") before any of our code runs.
# The workflow builds the bootloader from PyInstaller's own source (the sdist pinned by
# version and SHA-256) with the stock icon call PyInstaller itself keeps under `#if 0`
# (LoadIconW, USER32), so COMCTL32 is not imported at all.

BOOTLOADER_SOURCE = os.path.join('bootloader', 'src', 'pyi_exception_dialog.c')
BOOTLOADER_UNPATCHED = (
    '#if 0\n'
    '    dialog->hErrorIcon = LoadIconW(NULL, IDI_ERROR);\n'
    '#else\n'
    '    LoadIconMetric(NULL, IDI_ERROR, LIM_LARGE, &dialog->hErrorIcon);\n'
    '#endif\n')
BOOTLOADER_PATCHED = (
    '    /* WhisperNib #148: no COMCTL32 import (ordinal 380, LoadIconMetric) */\n'
    '    dialog->hErrorIcon = LoadIconW(NULL, IDI_ERROR);\n')
# what `waf all` builds for 64-bit Windows, relative to the source tree and to the PyInstaller package
BOOTLOADER_DIR = os.path.join('PyInstaller', 'bootloader', 'Windows-64bit-intel')
BOOTLOADER_EXES = ('run.exe', 'run_d.exe', 'runw.exe', 'runw_d.exe')
FORBIDDEN_IMPORT = 'comctl32.dll'


def patch_bootloader(src):
    """Patch the unpacked PyInstaller sdist `src`: the exception dialog's icon through LoadIconW
    instead of LoadIconMetric. Fails unless the original block is there exactly once (a new
    PyInstaller version must be looked at, not patched blindly). Also deletes the prebuilt
    Windows bootloaders of the sdist, so only freshly built ones can be installed."""
    path = os.path.join(src, BOOTLOADER_SOURCE)
    with open(path, encoding='utf-8', newline='') as f:
        text = f.read()
    crlf = '\r\n' in text
    text = text.replace('\r\n', '\n')
    found = text.count(BOOTLOADER_UNPATCHED)
    if found != 1:
        fail(f'{path}: the LoadIconMetric block occurs {found} times, expected 1')
    text = text.replace(BOOTLOADER_UNPATCHED, BOOTLOADER_PATCHED)
    if re.search(r'LoadIconMetric\s*\(\s*[^)\s]', text):     # a call; the comment says "LoadIconMetric()"
        fail(f'{path}: LoadIconMetric is still called after the patch')
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(text.replace('\n', '\r\n') if crlf else text)
    ok(f'{path}: exception dialog icon through LoadIconW (no COMCTL32)')
    prebuilt = os.path.join(src, BOOTLOADER_DIR)
    for name in BOOTLOADER_EXES:
        if os.path.exists(os.path.join(prebuilt, name)):
            os.remove(os.path.join(prebuilt, name))
    ok(f'removed the prebuilt bootloaders of {prebuilt}')


def comctl32_problems(paths):
    """(problems, {path: imports}): each PE file of `paths` that imports COMCTL32.dll, through
    its import table or its delay-load table (#148), or that is no readable PE image."""
    problems, measured = [], {}
    for path in paths:
        try:
            with open(path, 'rb') as f:
                imports = pe_imports(f.read())
        except (OSError, ValueError) as e:
            problems.append(f'{path}: {e}')
            continue
        measured[path] = imports
        if any(dll.lower() == FORBIDDEN_IMPORT for dll in imports):
            problems.append(f'{path} imports COMCTL32.dll (#148: "The ordinal 380 could not be located")')
    return problems, measured


def check_no_comctl32(paths):
    problems, measured = comctl32_problems(paths)
    for path, imports in measured.items():
        print(f'  {path} imports {", ".join(imports) or "nothing"}', flush=True)
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{len(problems)} of {len(paths)} file(s) import COMCTL32 or could not be read')
    ok(f'{len(paths)} file(s), none imports COMCTL32')


def sdist_version(src):
    """The Version: of the unpacked sdist `src` (its PKG-INFO)."""
    with open(os.path.join(src, 'PKG-INFO'), encoding='utf-8') as f:
        for line in f:
            if line.startswith('Version:'):
                return line.split(':', 1)[1].strip()
    fail(f'{src}/PKG-INFO has no Version')


def install_bootloader(src, dest=None, installed_version=None):
    """Copy the bootloaders `waf all` built in `src` over those of the installed PyInstaller
    package (`dest`: its Windows-64bit-intel folder), after checking that the source is the
    installed version and that none of them imports COMCTL32."""
    import importlib.metadata
    if installed_version is None:
        installed_version = importlib.metadata.version('pyinstaller')
    version = sdist_version(src)
    if version != installed_version:
        fail(f'bootloader source is PyInstaller {version}, the installed one is {installed_version}')
    if dest is None:
        import importlib.util
        package = os.path.dirname(importlib.util.find_spec('PyInstaller').origin)
        dest = os.path.join(package, 'bootloader', os.path.basename(BOOTLOADER_DIR))
    built = [os.path.join(src, BOOTLOADER_DIR, name) for name in BOOTLOADER_EXES]
    missing = [p for p in built if not os.path.isfile(p)]
    if missing:
        fail(f'waf built no {", ".join(missing)}')
    check_no_comctl32(built)
    if not os.path.isdir(dest):
        fail(f'{dest} is not a folder (is PyInstaller installed?)')
    for path in built:
        shutil.copyfile(path, os.path.join(dest, os.path.basename(path)))
        ok(f'installed {os.path.basename(path)} ({os.path.getsize(path)} bytes) into {dest}')


def bootloader_patch_digest():
    """Changes with anything patch-bootloader does: the file, both blocks, the files built."""
    what = '\0'.join((BOOTLOADER_SOURCE.replace(os.sep, '/'), BOOTLOADER_UNPATCHED, BOOTLOADER_PATCHED,
                      *BOOTLOADER_EXES))
    return hashlib.sha256(what.encode('utf-8')).hexdigest()


def keep_bootloader(src, out):
    """Copy to `out` the PKG-INFO and the built bootloaders of `src`, laid out as in `src`, so
    install-bootloader reads `out` the same way: what the workflow caches."""
    os.makedirs(os.path.join(out, BOOTLOADER_DIR), exist_ok=True)
    for rel in ('PKG-INFO', *(os.path.join(BOOTLOADER_DIR, name) for name in BOOTLOADER_EXES)):
        path = os.path.join(src, rel)
        if not os.path.isfile(path):
            fail(f'{path} is missing: waf built no bootloader?')
        shutil.copyfile(path, os.path.join(out, rel))
    ok(f'{out}: PKG-INFO and {len(BOOTLOADER_EXES)} bootloaders of {src}')


def cmd_bootloader_patch_digest(args):
    print(bootloader_patch_digest())


def cmd_keep_bootloader(args):
    keep_bootloader(args.src, args.out)


def cmd_patch_bootloader(args):
    patch_bootloader(args.src)


def cmd_install_bootloader(args):
    install_bootloader(args.src, args.dest)


def cmd_check_no_comctl32(args):
    check_no_comctl32(args.paths)


# --- smoke tests --------------------------------------------------------------------------

def _wait_healthy(proc, port, log_path, seconds):
    """Until the server `proc` answers /health with 200; fails when it ends first or is too slow."""
    deadline = time.monotonic() + seconds
    while True:
        if proc.poll() is not None:
            fail(f'whisper-server exited with {proc.returncode}; see {log_path}')
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as r:
                if r.status == 200:
                    return
        except OSError:
            pass
        if time.monotonic() > deadline:
            fail(f'whisper-server not ready within {seconds} s')
        time.sleep(0.5)


def cmd_smoke_stream(args):
    """#208: the bundled whisper-server, started with the bundled model and preview adapter on the
    CPU, makes its stream at start-up and answers one take of jfk.wav on /stream/* with text."""
    from whispernib import whispercpp_backend as wcpp
    with wave.open(args.wav, 'rb') as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            fail(f'{args.wav} is not 16 kHz mono 16 bit')
        pcm = w.readframes(w.getnframes())
    port = wcpp.free_port()
    server = os.path.abspath(args.server)
    cmd = [server, '-m', os.path.abspath(args.model), '--host', '127.0.0.1', '--port', str(port),
           '-t', '4', '-ng', '--stream-adapter', os.path.abspath(args.adapter),
           '--stream-language', 'en']          # the fixture is English
    log_path = os.path.abspath(args.log)
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, 'wb') as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=os.path.dirname(server))

    def call(route, body=None, timeout=900):
        req = urllib.request.Request(f'http://127.0.0.1:{port}/stream/{route}', data=body,
                                     headers={'Content-Type': 'application/octet-stream'},
                                     method='GET' if body is None else 'POST')
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            fail(f'/stream/{route}: HTTP {e.code} {e.read().decode("utf-8", "replace")}')

    try:
        _wait_healthy(proc, port, log_path, 900)    # one /inference and one stream step on the CPU
        info = call('info')
        if info.get('status') != 'ready':
            fail(f'/stream/info: {info}')
        ok(f'the stream is ready: {info}')
        take = call('begin', b'')['take']
        t0 = time.monotonic()
        answer = call(f'feed?take={take}', pcm)
        text = f"{answer.get('committed', '')}{answer.get('provisional', '')}".strip()
        steps = answer.get('steps') or []
        print(f'preview ({time.monotonic() - t0:.1f} s, {len(steps)} steps): {text}')
        if answer.get('status') != 'ok' or not steps or EXPECT_WORD not in text.lower():
            fail(f'the preview of jfk.wav lacks "{EXPECT_WORD}": {answer}')
        ok('bundled whisper-server streams a preview with the bundled model and adapter (CPU)')
    finally:
        proc.kill()
        proc.wait(timeout=30)
        with open(log_path, encoding='utf-8', errors='replace') as f:
            print('\n'.join(line for line in f.read().splitlines() if line.startswith('whispernib-stream:')))


def cmd_smoke_server(args):
    """Start the bundled whisper-server on the CPU and transcribe jfk.wav in English. With
    --health-only it stops once /health answers 200: the binary, its DLLs and the model load,
    without the 47 s request (#12; the one full transcription is the installed MSI's)."""
    from whispernib import whispercpp_backend as wcpp
    with open(args.wav, 'rb') as f:
        wav = f.read()
    port = wcpp.free_port()
    server = os.path.abspath(args.server)
    cmd = [server, '-m', os.path.abspath(args.model), '--host', '127.0.0.1', '--port', str(port), '-t', '4']
    if not args.gpu:
        cmd.append('-ng')
    log_path = os.path.abspath(args.log)
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    with open(log_path, 'wb') as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=os.path.dirname(server))
    try:
        _wait_healthy(proc, port, log_path, 300)
        if args.health_only:
            ok(f"bundled whisper-server loaded its model ({'GPU allowed' if args.gpu else 'CPU, -ng'}); "
               'no request sent')
            return
        t0 = time.monotonic()
        body, ctype = wcpp.encode_multipart([('response_format', 'text'), ('language', 'en'),
                                             ('temperature', '0.0')], wav)
        req = urllib.request.Request(f'http://127.0.0.1:{port}/inference', data=body,
                                     headers={'Content-Type': ctype}, method='POST')
        with urllib.request.urlopen(req, timeout=900) as r:
            text = r.read().decode('utf-8', 'replace').strip()
        print(f'transcript ({time.monotonic() - t0:.1f} s): {text}')
        if EXPECT_WORD not in text.lower():
            fail(f'jfk.wav transcript lacks "{EXPECT_WORD}"')
        ok(f"bundled whisper-server transcribes ({'GPU allowed' if args.gpu else 'CPU, -ng'})")
    finally:
        proc.kill()
        proc.wait(timeout=30)
        with open(log_path, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
        print('--- server log (backend lines) ---')
        for line in lines:
            if any(k in line.lower() for k in ('backend', 'vulkan', 'cpu', 'system_info', 'error', 'ggml')):
                print(line)


def cmd_smoke_script_server(args):
    """#573: a .bat as server_path. Stopping the engine ends the whisper-server.exe that the script
    started, also when the script's cmd.exe has ended first. The app's own client (from the sources)
    and the bundled server on the CPU; no request is sent."""
    import psutil
    from whispernib import whispercpp_backend as wcpp
    server, model = os.path.abspath(args.server), os.path.abspath(args.model)
    with tempfile.TemporaryDirectory() as folder:
        script = os.path.join(folder, 'server.bat')
        with open(script, 'w', encoding='mbcs', newline='\r\n') as f:
            f.write(f'@echo off\n"{server}" %*\n')
        opts = wcpp.parse_options({'whispercpp': {'server_path': script, 'model_path': model, 'device': 'cpu'},
                                   'local': {}, 'common': {}})
        for script_ends_first in (False, True):
            engine = wcpp.WhisperCppServer(opts)
            engine.start()
            started = [p for p in psutil.Process(engine.proc.pid).children(recursive=True)
                       if p.name().lower() == 'whisper-server.exe']
            if len(started) != 1:
                engine.stop()
                fail(f'the script started {len(started)} whisper-server.exe, not one')
            if script_ends_first:
                engine.proc.kill()
                engine.proc.wait(timeout=30)
                if not started[0].is_running():
                    fail('control: the server ended with its script, so this says nothing')
            engine.stop()
            if psutil.wait_procs(started, timeout=10)[1]:
                started[0].kill()
                fail(f'whisper-server.exe stayed after the engine stopped (script ended first: {script_ends_first})')
            ok(f'whisper-server behind a .bat ended with the engine (script ended first: {script_ends_first})')


def app_log_tail(n=60, environ=None):
    # both names (#540): the previous release writes the former one, and so does this one while it is held
    for path in (app_paths.former_app_log_path(environ), app_paths.app_log_path(environ)):
        if os.path.exists(path):
            with open(path, encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()[-n:]
            print(f'--- tail of {path} ---')
            print('\n'.join(lines))


def read_report(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def check_chime(rep):
    """rc.6 item 14: the frozen app found its completion sound (assets/chime.wav) in the bundle."""
    if rep.get('chime_found') is not True:
        fail(f"the completion chime was not found in the bundle: {rep.get('chime_file')!r}")


def check_fomantic(rep):
    """#16 Task A1: the frozen app found every kind of data file fomantic-qt reads at run time
    (its three FQT Latin faces, the check-mark font, the divider image, Phosphor icons, flag images)
    next to its modules, so the freezer collected the package whole."""
    found = rep.get('fomantic_qt')
    if not isinstance(found, dict) or 'error' in found:
        fail(f'the frozen app could not use fomantic-qt: {found!r}')
    problems = []
    if found.get('fonts', 0) < 3:
        problems.append(f"fonts {found.get('fonts')!r} (3 FQT Latin .ttf faces expected)")
    for key in ('checkbox_font', 'divider_image'):
        if found.get(key) is not True:
            problems.append(f'{key} {found.get(key)!r}')
    for key in ('icons', 'noto_flags'):
        if not found.get(key):
            problems.append(f'{key} {found.get(key)!r}')
    if problems:
        fail('fomantic-qt data files missing from the bundle: ' + '; '.join(problems))
    ok(f"fomantic-qt data files: {found['fonts']} fonts, {found['icons']} icons, "
       f"{found['noto_flags']} flags")


def check_fonts(rep):
    """#483: on the real platform of Windows the frozen app loaded every font file that it brings, and painted
    a ticked, a dashed and a disabled box with their marks (font_check.py). 0.5.0-rc.1 ended at the first tick
    with 0xc0000409, and nothing here had painted one."""
    found = rep.get('fonts')
    if not isinstance(found, dict):
        fail(f'the selftest does not say whether the fonts load: {found!r}')
    problems = [f'Qt does not load the font {name}' for name, font_id in (found.get('fonts') or {}).items()
                if font_id < 0]
    problems += [f'an exception that nobody caught: {error}' for error in dict.fromkeys(found.get('errors') or ())]
    code = found.get('exit')
    if code != 0 or found.get('step') != 'done':
        shown = f'{code & 0xffffffff:#x}' if isinstance(code, int) else code
        problems.append(f"the process that paints ended with {shown} at the step {found.get('step', 'none, no report')!r}")
    else:
        if found.get('platform') != 'windows':
            problems.append(f"it painted on {found.get('platform')!r}, not on the real platform")
        problems += [f'no font file like {part} among {sorted(found["fonts"])}'
                     for part in ('WhisperNibLabel', 'FQTLatin', 'Checkbox')
                     if not any(name.startswith(part) for name in found['fonts'])]
        problems += [f'a {box} box has no mark' for box in ('ticked', 'dashed', 'disabled')
                     if not found['boxes'].get(box)]
    if problems:
        fail('fonts and ticks on Windows (#483): ' + '; '.join(problems))
    ok(f"fonts and ticks: {len(found['fonts'])} fonts load, marks of {found['boxes']} points")


TRAINING_SKILL = ('tools', 'gpu-train', 'skill', 'whisper-personal-training')


def repo_skill_files(relative=('server', 'skill', 'whisper-server-setup')):
    """How many files the server setup skill (or the skill at `relative`, #68: TRAINING_SKILL) has
    in this checkout (#67): every file of the folder but bytecode, the rule of
    skill_export.skill_files."""
    root = os.path.join(REPO, *relative)
    count = 0
    for _folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        count += sum(1 for name in names if not name.endswith('.pyc'))
    return count


def repo_dictionary():
    """The SHA-256 of the pronunciation dictionary in the checkout."""
    with open(os.path.join(REPO, 'src', 'whispernib', 'lexicon-1.bin'), 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def candidate_model_pin():
    """The SHA-256 of the language model of the list of candidates (#275)."""
    with open(os.path.join(REPO, 'packaging', 'linux', 'pins.env'), encoding='utf-8') as f:
        return re.search(r'(?m)^CANDIDATE_MODEL_SHA256=(\S+)$', f.read()).group(1)


def check_dictionary(rep):
    """#373, #275: the frozen app carries the pronunciation dictionary and the language model of the list of
    candidates, byte for byte (selftest.add_dictionary)."""
    if rep.get('dictionary') != repo_dictionary():
        fail(f'the frozen app has the pronunciation dictionary {rep.get("dictionary")!r}, the repository '
             f'{repo_dictionary()}: lexicon-1.bin (whisperwriter.spec datas)')
    ok('pronunciation dictionary: as in the repository')
    if rep.get('candidate_model') != candidate_model_pin():
        fail(f'the frozen app has the language model {rep.get("candidate_model")!r} for the list of candidates, '
             f'pinned {candidate_model_pin()} (packaging/linux/pins.env, whisperwriter.spec datas)')
    ok('language model of the list of candidates: the pinned one')


def check_skill(rep):
    """#67: the frozen app finds as many files of the server setup skill as the repository has,
    so Settings > API saves the whole skill offline. A spec that forgot the folder finds 0, one
    that lost a file finds fewer (selftest.add_skill)."""
    expected = repo_skill_files()
    if expected < 4:                 # the checkout is wrong, not the build: SKILL.md + 3 scripts
        fail(f'the repository has {expected} skill files under server/skill/whisper-server-setup')
    found = rep.get('skill_files')
    if found != expected:
        fail(f'the frozen app finds {found!r} files of the server setup skill, the repository '
             f'has {expected}: server/skill/whisper-server-setup is missing from the bundle '
             f'(whisperwriter.spec datas)')
    ok(f'server setup skill: {found} files, as in the repository')
    check_skill_export(rep, expected)
    check_training_skill(rep)


def check_training_skill(rep):
    """#68: the same two checks for the personal model training skill of the 修正 page: the frozen
    app finds all its files, and its zip exports with every file, LF only, stamped."""
    folder = '/'.join(TRAINING_SKILL)
    expected = repo_skill_files(TRAINING_SKILL)
    if expected < 4:                 # SKILL.md and the three scripts
        fail(f'the repository has {expected} skill files under {folder}')
    found = rep.get('training_skill_files')
    if found != expected:
        fail(f'the frozen app finds {found!r} files of the training skill, the repository has '
             f'{expected}: {folder} is missing from the bundle (whisperwriter.spec datas)')
    if rep.get('training_skill_export_ok') is not True:
        fail(f"the frozen app could not export the training skill: "
             f"{rep.get('training_skill_export_error')!r}")
    cr = rep.get('training_skill_export_cr')
    if not isinstance(cr, int) or isinstance(cr, bool) or cr != 0:
        fail(f'the exported training skill has {cr!r} text entries with a CR (CRLF line ends): '
             f'check .gitattributes and skill_export.to_lf')
    if rep.get('training_skill_export_entries') != expected:
        fail(f"the exported training skill has {rep.get('training_skill_export_entries')!r} "
             f'entries, the repository has {expected}')
    if rep.get('training_skill_export_stamped') is not True:
        fail('the exported training SKILL.md does not carry the version it was exported with')
    ok(f'training skill: {found} files; export: {expected} entries, LF only, stamped')


def check_skill_export(rep, expected):
    """#126: the frozen app wrote the skill's zip with an explicit release version (selftest.
    skill_export_probe) and it worked, held every file, stamped SKILL.md, and no text entry holds
    a CR. The count above passed for a CRLF skill that every release export then refused (the
    Windows runner's checkout makes the files CRLF; the app's own version is None on a dev build,
    so nothing exercised the stamp). A report that says nothing about the export fails too."""
    if rep.get('skill_export_ok') is not True:
        fail(f"the frozen app could not export the server setup skill: "
             f"{rep.get('skill_export_error')!r}")
    cr = rep.get('skill_export_cr')
    if not isinstance(cr, int) or isinstance(cr, bool) or cr != 0:
        fail(f'the exported server setup skill has {cr!r} text entries with a CR (CRLF line ends): '
             f'the shell scripts would not run on Linux; check .gitattributes and '
             f'skill_export.to_lf')
    if rep.get('skill_export_entries') != expected:
        fail(f"the exported server setup skill has {rep.get('skill_export_entries')!r} entries, "
             f'the repository has {expected}')
    if rep.get('skill_export_stamped') is not True:
        fail('the exported SKILL.md does not carry the version it was exported with')
    ok(f'server setup skill export: {expected} entries, LF only, stamped')


def check_tokenizer(rep):
    """rc.6 item 5: the frozen app counted the known string with the bundled Whisper tokenizer
    and got the number smoke-expect.json says (the prompt-token counters work in the MSI)."""
    with open(os.path.join(HERE, 'smoke-expect.json'), encoding='utf-8') as f:
        expect = json.load(f)
    if rep.get('token_probe_count') is None:
        fail(f"the app could not count tokens: {rep.get('token_probe_reason')!r}")
    if rep.get('token_probe') != expect['token_probe']:
        fail(f"the app counted {rep.get('token_probe')!r}, not {expect['token_probe']!r}")
    if rep['token_probe_count'] != expect['token_probe_count']:
        fail(f"{expect['token_probe']!r} counted as {rep['token_probe_count']} tokens, "
             f"expected {expect['token_probe_count']}")
    if rep.get('token_probe_table') is not True:
        fail('the app read the tokenizer and did not use its table (#381): assets/whisper-tokens.bin is missing '
             'or is not of this whisper-tokenizer.json (a checkout with CRLF?)')
    ok(f"token counting: {rep['token_probe_count']} tokens, as expected, with the table")


def smoke_expect():
    with open(os.path.join(HERE, 'smoke-expect.json'), encoding='utf-8') as f:
        return json.load(f)


def check_keyring(rep):
    """#48: the frozen app's keyring picked the backend smoke-expect.json names (WinVaultKeyring)
    and a throwaway entry survived a round trip. Without keyring's entry-point metadata the app
    gets the `fail` backend and no error, and quietly keeps keys in a 0600 file. The round trip
    expectation may be null (a runner without a usable Credential Manager); the backend never."""
    expect = smoke_expect()
    if rep.get('keyring_backend') != expect['keyring_backend']:
        fail(f"keyring backend in the frozen app is {rep.get('keyring_backend')!r}, "
             f"expected {expect['keyring_backend']!r}: keyring's entry-point metadata or its "
             f'Windows backend is missing from the bundle (whisperwriter.spec)')
    wanted = expect.get('keyring_roundtrip')
    if wanted is not None and rep.get('keyring_roundtrip') is not wanted:
        fail(f"keyring round trip (set, get, delete of a throwaway entry) is "
             f"{rep.get('keyring_roundtrip')!r}, expected {wanted!r} on backend "
             f"{rep.get('keyring_backend')!r}")
    ok(f"keyring: {rep['keyring_backend']}, round trip {rep.get('keyring_roundtrip')}")


def check_accessibility(rep):
    """#85: UI Automation starts in the frozen app (comtypes and the modules that use it are in the
    bundle), and nothing was generated for it in the install folder."""
    found = rep.get('accessibility') or {}
    if found.get('starts') is not True:
        fail(f"the accessibility backend does not start in the frozen app: {found!r} "
             '(comtypes or whispernib.accessibility.* missing from whisperwriter.spec?)')
    if found.get('generated') != []:
        fail(f"comtypes generated modules at run time: {found.get('generated')!r}; "
             'comtypes.client must stay out (src/whispernib/accessibility/uia_com.py)')
    ok('accessibility: the backend starts, nothing generated')


def check_packed_model(rep):
    """#274: the frozen app packed and unpacked a few KB (compression.zstd, _zstd and numpy are in the
    bundle). A fault already fails the selftest itself; a report that says nothing fails here."""
    found = rep.get('packed_model_problems')
    if found != []:
        fail(f'the frozen app cannot read packed models: {found!r} '
             '(compression.zstd or _zstd missing from whisperwriter.spec?)')
    ok('packed models: packed and unpacked')


def check_app_audio(rep, needs_audio=False):
    """#376: the frozen app started the helper that records the sound of one program: the helper carries the
    version of the program, and --probe answered. A runner's Windows Audio service may be off, which is an
    answer, but not with `needs_audio`: a step before this one has started it, and a recording has to be there.
    That this Windows cannot do it would be a fault, every runner can."""
    found = rep.get('app_audio')
    if not isinstance(found, dict):
        fail(f'the frozen app found no {APP_AUDIO_DIR}\\{APP_AUDIO_EXE}: {found!r}')
    if found.get('error') or not found.get('version') or found['version'] != rep.get('version'):
        fail(f"the app-audio helper is {found.get('version')!r}, the program {rep.get('version')!r}; "
             f"error {found.get('error')!r}")
    probe = found.get('probe')
    if not isinstance(probe, dict) or not (probe.get('supported') is True
                                           or probe.get('hint') == 'audio_service_not_running'):
        fail(f'the app-audio helper cannot work here: {probe!r}')
    if needs_audio and not probe['supported']:
        fail('the Windows Audio service was started for this run and does not run: nothing was recorded')
    if probe['supported']:
        # the program recorded itself: the way of the page, with the real helper
        made = found.get('recording') or {}
        if (made.get('events') != ['started'] or made.get('format') != [48000, 2]
                or not 1.0 <= made.get('seconds', 0) <= 3.0
                or made.get('in_job') is not True or made.get('ended') is not True):
            fail(f'the frozen app could not record itself with the app-audio helper: {made!r}')
    ok(f"app-audio helper {found['version']}: "
       + ('recorded, and ended' if probe['supported'] else 'the Windows Audio service does not run'))


def check_library_not_held(rep):
    """#130: the running program must not keep _internal\\base_library.zip open. Windows Installer
    can then replace that file only at a restart, and the queued replace outlives later updates:
    it once put an old Python's library under a newer program. None (the instrument did not see
    the process at all) fails as well."""
    held = rep.get('library_held')
    if held is not False:
        fail(f'base_library.zip held open by the running program: {held!r}, expected False '
             '(install_files.leave_library_closed, called by rth_library_closed.py, came too late or no longer works)')
    ok('the running program does not hold base_library.zip open')


def check_no_file_held(rep):
    """#533: the same for every other file of the folder, with the dictionary and the language model of the
    candidates in use. None (the control was not seen, or a file is missing) fails as well."""
    held = rep.get('files_held')
    if held != []:
        fail(f'files of the install folder that Windows Installer could not move: {held!r}, expected none '
             '(open them with shared_file.open_shared)')
    ok('the running program holds no file of its folder that cannot be moved')


def check_selftest_report(rep, expect_probe=None, variant=None, version=None, update_token=None,
                          model_source=None, model_file=None, load_only=False):
    """`load_only` says which kind of run this must be (#12): False is the full run (a
    transcription that holds EXPECT_WORD), True a `--load-only` run (the engine up, no request).
    A report of the other kind fails, so a step cannot silently stop doing what it says."""
    print(json.dumps({k: v for k, v in rep.items() if k not in ('raw_text', 'post_text')},
                     ensure_ascii=False, indent=1))
    print(f"raw_text: {rep.get('raw_text')!r}")
    if rep.get('status') != 0:
        fail(f"selftest status {rep.get('status')}: {rep.get('error')}")
    if bool(rep.get('load_only')) != load_only:
        fail(f"the selftest was {'a load-only run' if rep.get('load_only') else 'a full run'}, "
             f"expected {'a load-only run' if load_only else 'a full run'}")
    if rep.get('no_model'):
        fail('selftest found no model although one was expected '
             f"(model_source {rep.get('model_source')!r}); it took the no-model case")
    if model_source is not None and rep.get('model_source') != model_source:
        fail(f"the model came from {rep.get('model_source')!r}, expected {model_source!r}")
    if model_file is not None and rep.get('model_file') != model_file:
        fail(f"the model in use is {rep.get('model_file')!r}, expected {model_file!r}")
    check_chime(rep)
    check_tokenizer(rep)
    check_fomantic(rep)
    check_fonts(rep)
    check_skill(rep)
    check_keyring(rep)
    check_accessibility(rep)
    check_packed_model(rep)
    check_dictionary(rep)
    check_library_not_held(rep)
    check_no_file_held(rep)
    check_app_audio(rep)
    if rep.get('backend') != 'whispercpp' or rep.get('use_api'):
        fail('selftest did not run the whisper.cpp backend')
    if load_only:
        if rep.get('post_chars') or rep.get('raw_text') or rep.get('transcribe_s') is not None:
            fail('a load-only selftest reports a transcription')
        if not rep.get('server_pid'):
            fail('a load-only selftest has no whisper-server pid: the engine did not start')
        if rep.get('prompt_source') == 'server probe':
            fail('the prompt token count came from a whisper-server request (46 s on a CPU): '
                 'the model file vocabulary could not be read (#49)')
    else:
        if not rep.get('post_chars'):
            fail('empty transcription')
        if EXPECT_WORD not in (rep.get('raw_text') or '').lower():
            fail(f'the selftest transcript lacks "{EXPECT_WORD}": {rep.get("raw_text")!r}')
    if not rep.get('frozen'):
        fail('selftest did not run frozen')
    if rep.get('server_in_job') is not True or rep.get('server_in_job_checked') is not True:
        fail(f"whisper-server not in the app's job object: {rep.get('server_in_job')}, "
             f"{rep.get('server_in_job_checked')}")
    if expect_probe is not None and rep.get('opencc_probe') != expect_probe:
        fail(f"OpenCC probe {rep.get('opencc_probe')!r} != {expect_probe!r}")
    if variant is not None and rep.get('variant') != variant:
        fail(f"variant {rep.get('variant')!r} != {variant!r}")
    # 0.1.2: whisper-server's output goes to %APPDATA%\WhisperWriter\logs\whisper-server.log
    log = rep.get('server_log')
    if not log or not os.path.isfile(log):
        fail(f'no whisper-server log at {log!r}')
    with open(log, encoding='utf-8', errors='replace') as f:
        lines = f.read().splitlines()
    if not any('server | ' in line for line in lines) or not any('app    | ' in line for line in lines):
        fail(f'{log} lacks server output or backend events')
    print(f'--- {log}: device / flash attention lines ---')
    for line in lines:
        if any(k in line for k in ('ggml_vulkan', 'flash attn', 'whisper_backend_init_gpu', 'app    | ')):
            print(line)
    if rep.get('vendor') not in ('intel', 'amd', 'nvidia', 'other', 'cpu'):
        fail(f"selftest vendor {rep.get('vendor')!r}")
    # 0.1.3: the updater's inputs baked in at build time
    if rep.get('update_token') not in ('present', 'absent'):
        fail(f"selftest update_token {rep.get('update_token')!r}")
    if version is not None and rep.get('version') != version:
        fail(f"selftest version {rep.get('version')!r} != {version!r}")
    if update_token is not None and rep.get('update_token') != update_token:
        fail(f"selftest update_token {rep.get('update_token')!r} != {update_token!r}")
    print(f"version {rep.get('version')}, update_token {rep.get('update_token')}")
    # 0.2.0-rc.4: the config models need pydantic-core inside the bundle
    if not rep.get('pydantic') or not rep.get('pydantic_core'):
        fail(f"selftest lacks pydantic / pydantic-core: {rep.get('pydantic')!r}, "
             f"{rep.get('pydantic_core')!r}")
    print(f"pydantic {rep['pydantic']}, pydantic-core {rep['pydantic_core']}")
    if load_only:
        ok(f"selftest (load only): engine up in {rep['load_s']} s, no transcription")
    else:
        ok(f"selftest: {rep['post_chars']} chars, load {rep['load_s']} s, transcribe {rep['transcribe_s']} s")


def check_no_model_report(rep, expect_probe=None, variant=None, version=None, update_token=None):
    """The app-only install with no model (rc.5 item 22): `--selftest` must PASS the no-model
    case -- no engine, no whisper-server child, API mode not counted as missing a model, the
    notice there -- and the frozen bundle must still be complete (pydantic-core, resources)."""
    print(json.dumps({k: v for k, v in rep.items() if k not in ('raw_text', 'post_text')},
                     ensure_ascii=False, indent=1))
    if rep.get('status') != 0:
        fail(f"selftest status {rep.get('status')}: {rep.get('error')}")
    if not rep.get('frozen'):
        fail('selftest did not run frozen')
    check_chime(rep)
    check_tokenizer(rep)
    check_fomantic(rep)
    check_fonts(rep)
    check_skill(rep)
    check_keyring(rep)
    check_accessibility(rep)
    check_packed_model(rep)
    check_dictionary(rep)
    check_library_not_held(rep)
    check_no_file_held(rep)
    check_app_audio(rep)
    if rep.get('no_model') is not True:
        fail(f"the selftest did not take the no-model case (model_source {rep.get('model_source')!r}, "
             f"model_file {rep.get('model_file')!r}): a model is on this machine")
    if rep.get('model_source') is not None:
        fail(f"no_model with a model_source {rep.get('model_source')!r}")
    if rep.get('engine_started') is not False:
        fail('the whisper.cpp engine was started with no model')
    if rep.get('whisper_server_children') != []:
        fail(f"whisper-server is running with no model: {rep.get('whisper_server_children')!r}")
    if rep.get('missing_local') is not True:
        fail('models.model_missing() does not report the missing model')
    if rep.get('missing_with_api') is not False:
        fail('API mode is counted as missing a model')
    if not rep.get('notice'):
        fail('the no-model notice is empty')
    if rep.get('no_model_problems') or rep.get('resource_problems'):
        fail(f"selftest problems: {rep.get('no_model_problems')} {rep.get('resource_problems')}")
    if not (rep.get('resources') or {}).get('ram_bytes'):
        fail('the memory of the app was not measured')
    if not rep.get('pydantic') or not rep.get('pydantic_core'):
        fail('selftest lacks pydantic / pydantic-core')
    if variant is not None and rep.get('variant') != variant:
        fail(f"variant {rep.get('variant')!r} != {variant!r}")
    if rep.get('update_token') not in ('present', 'absent'):
        fail(f"selftest update_token {rep.get('update_token')!r}")
    if version is not None and rep.get('version') != version:
        fail(f"selftest version {rep.get('version')!r} != {version!r}")
    if update_token is not None and rep.get('update_token') != update_token:
        fail(f"selftest update_token {rep.get('update_token')!r} != {update_token!r}")
    ok('selftest, no-model case: no engine, no whisper-server, API mode unaffected, bundle complete')


def isolated_models_env(folder, base=None):
    """The environment of a run that must see a models folder of its own: LOCALAPPDATA (where
    models.models_dir looks) points into `folder`. The permanent model the full MSI installed is
    not touched, copied or hidden by deleting it."""
    env = dict(os.environ if base is None else base)
    env['LOCALAPPDATA'] = os.path.join(folder, 'LocalAppData')
    return env


def run_selftest(exe, wav, report, extra=(), timeout=900, env=None):
    report = os.path.abspath(report)
    os.makedirs(os.path.dirname(report), exist_ok=True)
    if os.path.exists(report):
        os.remove(report)
    cmd = [os.path.abspath(exe), '--selftest', os.path.abspath(wav), '--report', report, '--no-gpu', *extra]
    print('$', ' '.join(cmd), flush=True)
    r = subprocess.run(cmd, timeout=timeout, env=env)
    print(f'exit code {r.returncode}')
    if not os.path.exists(report):
        app_log_tail(environ=env)
        fail('no selftest report written')
    return read_report(report)


def load_only_flag(load_only):
    """The `--selftest` argument that stops the run once the engine is up (#12)."""
    return ('--load-only',) if load_only else ()


def expected_probe():
    with open(os.path.join(HERE, 'smoke-expect.json'), encoding='utf-8') as f:
        return json.load(f)['opencc_probe']


def cmd_smoke_selftest(args):
    rep = run_selftest(args.exe, args.wav, args.report, extra=load_only_flag(args.load_only))
    app_log_tail(25)
    check_selftest_report(rep, expect_probe=expected_probe(), variant=args.variant,
                          version=args.version, update_token=args.update_token,
                          model_source=args.model_source, load_only=args.load_only)


NON_ASCII_DIR = '非 ASCII 路徑'      # Chinese characters and a space, as in the #79 report
NON_ASCII_NOTE = 'the model path has non-ASCII characters'    # the backend's whisper-server.log line
NON_ASCII_UTF8 = 'as UTF-8'      # ... and the part of it that says the manifest route was taken


def check_server_manifest(path):
    """#79: whisper-server.exe carries a manifest with activeCodePage UTF-8, which is what lets
    it open a model whose path has Chinese characters. Reads the RT_MANIFEST resource (standard
    library only, src/whispernib/pe_resources.py); a build without it fails here instead of
    shipping."""
    from whispernib import pe_resources
    try:
        with open(path, 'rb') as f:
            texts = pe_resources.manifests(f.read())
    except (OSError, ValueError, KeyError, IndexError, struct.error) as e:
        fail(f'{path}: cannot read its manifest: {e}')
    if not texts:
        fail(f'{path} has no manifest resource: a model path with Chinese characters would not load')
    if not any(pe_resources.manifest_utf8_code_page(t) for t in texts):
        fail(f'{path} has a manifest without activeCodePage UTF-8:\n' + '\n'.join(texts))
    ok(f'{path}: manifest with activeCodePage UTF-8 ({os.path.getsize(path)} bytes)')


def cmd_check_server_manifest(args):
    check_server_manifest(args.path)


def cmd_smoke_nonascii(args):
    """#79: the whole staged app, with its model, in a folder whose name has Chinese characters
    and a space; the frozen app's selftest must still load the model (whisper.cpp opens its -m /
    -vm file through the ANSI code page, which broke the load with 0xC0000409 before). The
    load is the part that failed, so by default no transcription is requested (#12)."""
    dest = os.path.abspath(args.dest)
    if dest.isascii() or ' ' not in os.path.basename(dest):
        fail(f'the test folder must have non-ASCII characters and a space in its name: {dest!a}')
    if os.path.exists(dest):
        shutil.rmtree(dest)
    print(f'non-ASCII app folder: {dest}  (ascii form {dest!a})', flush=True)
    shutil.copytree(args.stage, dest)
    try:
        # The app hands whisper-server this full UTF-8 path, which its manifest makes readable
        # (activeCodePage UTF-8); no 8.3 names are needed, and the runner's D: has none.
        model = os.path.join(dest, 'models', INSTALLED_MODEL_NAME)
        print(f'model path given to whisper-server: {model}  (ascii form {model!a})', flush=True)
        check_server_manifest(os.path.join(dest, 'whisper.cpp', 'whisper-server.exe'))
        rep = run_selftest(os.path.join(dest, APP_EXE), args.wav, args.report,
                           extra=load_only_flag(args.load_only))
        app_log_tail(25)
        check_selftest_report(rep, expect_probe=expected_probe(), model_source='bundled',
                              load_only=args.load_only)
        check_non_ascii_log(rep)
        ok(f'selftest from a non-ASCII folder ({dest!a}): the model loaded from its full UTF-8 path')
    finally:
        shutil.rmtree(dest, ignore_errors=True)


def check_non_ascii_log(rep):
    """#79: whisper-server.log says the model path had non-ASCII characters AND that the server
    was given it as UTF-8 (the manifest route), not as an 8.3 short name."""
    with open(rep['server_log'], encoding='utf-8', errors='replace') as f:
        notes = [line.rstrip() for line in f if NON_ASCII_NOTE in line]
    print('\n'.join(notes), flush=True)
    if not notes:
        fail(f'the engine loaded, but whisper-server.log lacks "{NON_ASCII_NOTE}": '
             'the non-ASCII path was not what it was given')
    if not any(NON_ASCII_UTF8 in line for line in notes):
        fail(f'whisper-server was not given the path as UTF-8 (log: {notes[-1]!a}): the manifest '
             'route is what this step proves, and the 8.3 short path is only the fallback')


# --- the portable zip (#2) ------------------------------------------------------------------------

PORTABLE_VARIANT = 'portable'            # what models/variant.txt says in a portable package
PORTABLE_ROOT = 'WhisperNib'             # the one folder inside the zip
PORTABLE_DIR = '非 ASCII 可攜版'          # the folder the smoke unzips into: Chinese characters and a space


def portable_zip_name(version, with_model):
    """The asset name: WhisperNib-<version>-portable.zip (program only) or
    WhisperNib-<version>-q8_0-portable.zip (with the q8_0 model), beside the two MSIs' names."""
    return f"WhisperNib-{version}-{FULL_VARIANT + '-' if with_model else ''}portable.zip"


def portable_entries(stage_dir, with_model):
    """[(path on disk, name inside the zip)] of a staged package as the portable zip holds it:
    everything under PORTABLE_ROOT/, the model only when `with_model`. A staged package whose
    model does not match `with_model` is refused (a full stage for the program-only zip would
    ship 0.9 GB nobody asked for; an app stage for the full zip would ship no model)."""
    model = os.path.join(stage_dir, 'models', INSTALLED_MODEL_NAME)
    if with_model and not _is_file(model):
        fail(f'{stage_dir} holds no {INSTALLED_MODEL_NAME}: not a full package')
    if not with_model and os.path.exists(model):
        fail(f'{stage_dir} holds {INSTALLED_MODEL_NAME}: not the program-only package')
    adapter = os.path.join(stage_dir, 'models', bundled_adapter_name())
    if with_model and not _is_file(adapter):
        fail(f'{stage_dir} holds no {bundled_adapter_name()}: not a full package')
    if not with_model and os.path.exists(adapter):
        fail(f'{stage_dir} holds {bundled_adapter_name()}: not the program-only package')
    for required in (APP_EXE, os.path.join('whisper.cpp', 'whisper-server.exe'),
                     os.path.join('models', 'variant.txt'), os.path.join('models', VAD_NAME),
                     os.path.join(FFMPEG_DIR, FFMPEG_EXE), os.path.join(APP_AUDIO_DIR, APP_AUDIO_EXE)):
        if not os.path.isfile(os.path.join(stage_dir, required)):
            fail(f'{stage_dir} lacks {required}')
    entries = []
    for folder, dirs, files in os.walk(stage_dir):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, stage_dir).replace(os.sep, '/')
            entries.append((path, f'{PORTABLE_ROOT}/{rel}'))
    return entries


def make_portable_zip(stage_dir, zip_path, with_model):
    """
    The portable download (#2): a staged package (the folder the MSI installs) as one zip.

    - One top-level folder, WhisperNib/, so an extractor never spills files into the folder the
      user happens to be in; an "extract all" gives a folder of that name inside the one it makes.
    - models/variant.txt says `portable` whatever the stage said: the in-app updater then
      does not know the install ("installed variant unknown") and stays off, because its MSI
      step would install a SECOND copy instead of updating this folder.
    - The model, when there, sits at models/ggml-whisper-turbo-zhtw.bin: the place resolve_model's
      third rule ('bundled') reads, so the unzipped folder works from where it is.
    - Written to <zip>.part and renamed, so a failed run leaves no half zip under the real name.
    Returns the size of the zip in bytes.
    """
    import zipfile
    entries = portable_entries(stage_dir, with_model)
    os.makedirs(os.path.dirname(os.path.abspath(zip_path)), exist_ok=True)
    part = zip_path + '.part'
    variant_entry = f'{PORTABLE_ROOT}/models/variant.txt'
    with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path, name in entries:
            if name == variant_entry:
                z.writestr(name, PORTABLE_VARIANT + '\n')
            elif name.endswith(('.bin', '.gguf')) and os.path.getsize(path) > (1 << 24):
                z.write(path, name, compress_type=zipfile.ZIP_STORED)    # weights: nothing to squeeze
            else:
                z.write(path, name)
    os.replace(part, zip_path)
    size = os.path.getsize(zip_path)
    ok(f'{os.path.basename(zip_path)}: {len(entries)} files, {size} bytes ({size / GIB:.3f} GiB)')
    return size


def cmd_portable_zip(args):
    make_portable_zip(args.stage, args.out, args.with_model)


def check_portable_layout(folder, with_model):
    """An unzipped portable package: the program, whisper-server, the VAD, variant.txt = portable,
    the licences, and the model exactly when it is the full one."""
    for required in (APP_EXE, '_internal', os.path.join('whisper.cpp', 'whisper-server.exe'),
                     os.path.join('models', VAD_NAME), os.path.join('licenses', 'THIRD_PARTY_NOTICES.txt'),
                     os.path.join(FFMPEG_DIR, FFMPEG_EXE), os.path.join(APP_AUDIO_DIR, APP_AUDIO_EXE)):
        if not os.path.exists(os.path.join(folder, required)):
            fail(f'the unzipped portable folder lacks {required}')
    with open(os.path.join(folder, 'models', 'variant.txt'), encoding='utf-8') as f:
        if f.read().strip() != PORTABLE_VARIANT:
            fail(f'models/variant.txt of the portable folder is not {PORTABLE_VARIANT!r}')
    model = os.path.join(folder, 'models', INSTALLED_MODEL_NAME)
    if with_model != _is_file(model):
        fail(f"the portable folder {'lacks' if with_model else 'holds'} {INSTALLED_MODEL_NAME}")
    adapter = os.path.join(folder, 'models', bundled_adapter_name())
    if with_model:
        check_adapter_file(adapter)
    elif os.path.exists(adapter):
        fail(f'the program-only portable folder holds {bundled_adapter_name()}')


def isolated_portable_env(folder, base=None):
    """The environment of a machine that has never run the app: APPDATA and LOCALAPPDATA are
    EMPTY folders of their own, so nothing found can come from this runner (#2: the portable
    package must not depend on anything on the machine)."""
    env = dict(os.environ if base is None else base)
    env['APPDATA'] = os.path.join(folder, 'Roaming')
    env['LOCALAPPDATA'] = os.path.join(folder, 'Local')
    for key in ('APPDATA', 'LOCALAPPDATA'):
        os.makedirs(env[key])
    return env


def cmd_smoke_portable(args):
    """
    #2: a portable zip unzipped into a folder with Chinese characters and a space in its name,
    run there with an empty APPDATA / LOCALAPPDATA (a machine that has never seen the app).

    With the model (-q8_0-portable.zip): the engine loads the model from the folder
    (model_source 'bundled', through the non-ASCII path as UTF-8), the config and logs are made
    under the EMPTY APPDATA (not beside the program), and nothing is written to the models folder.
    Without it: the selftest's no-model case, so the program-only zip really ships no model and
    needs none to start.
    """
    dest = os.path.abspath(args.dest)
    if dest.isascii() or ' ' not in os.path.basename(dest):
        fail(f'the test folder must have non-ASCII characters and a space in its name: {dest!a}')
    if os.path.exists(dest):
        shutil.rmtree(dest)
    import zipfile
    with zipfile.ZipFile(args.zip) as z:
        names = z.namelist()
        if not names or any(not n.startswith(PORTABLE_ROOT + '/') for n in names):
            fail(f'{args.zip} has entries outside {PORTABLE_ROOT}/: {[n for n in names if not n.startswith(PORTABLE_ROOT + "/")][:5]}')
        z.extractall(dest)
    folder = os.path.join(dest, PORTABLE_ROOT)
    print(f'portable folder: {folder}  (ascii form {folder!a})', flush=True)
    try:
        check_portable_layout(folder, args.with_model)
        check_server_manifest(os.path.join(folder, 'whisper.cpp', 'whisper-server.exe'))
        exe = os.path.join(folder, APP_EXE)
        with tempfile.TemporaryDirectory() as tmp:
            env = isolated_portable_env(tmp)
            if args.with_model:
                rep = run_selftest(exe, args.wav, args.report, extra=load_only_flag(args.load_only), env=env)
                app_log_tail(25, env)
                check_selftest_report(rep, expect_probe=expected_probe(), variant=PORTABLE_VARIANT,
                                      version=args.version, model_source='bundled',
                                      model_file=INSTALLED_MODEL_NAME, load_only=args.load_only)
                check_non_ascii_log(rep)
                config = os.path.normcase(os.path.normpath(rep.get('config_path') or ''))
                if not config.startswith(os.path.normcase(os.path.normpath(env['APPDATA'])) + os.sep):
                    fail(f"the config is at {rep.get('config_path')!r}, not under the APPDATA {env['APPDATA']}")
                if os.path.exists(os.path.join(folder, 'config.yaml')):
                    fail('a config.yaml appeared beside the program: the config belongs under %APPDATA%')
                if models.downloaded_models(env):
                    fail(f'the models folder is not empty: {models.downloaded_models(env)}')
            else:
                rep = run_selftest(exe, args.wav, args.report, env=env)
                app_log_tail(25, env)
                check_no_model_report(rep, variant=PORTABLE_VARIANT, version=args.version)
    finally:
        shutil.rmtree(dest, ignore_errors=True)
    ok(f"{os.path.basename(args.zip)}: unzipped into {dest!a}, ran with an empty APPDATA / LOCALAPPDATA")


def pid_alive(pid):
    out = subprocess.run(['tasklist', '/FI', f'PID eq {pid}', '/NH', '/FO', 'CSV'],
                         capture_output=True, text=True).stdout
    return f'"{pid}"' in out


def cmd_smoke_kill(args):
    """--selftest --hold keeps the app up; TerminateProcess it, the server must go too."""
    report = os.path.abspath(args.report)
    os.makedirs(os.path.dirname(report), exist_ok=True)
    if os.path.exists(report):
        os.remove(report)
    cmd = [os.path.abspath(args.exe), '--selftest', os.path.abspath(args.wav), '--report', report,
           '--no-gpu', *load_only_flag(args.load_only), '--hold', '600']
    print('$', ' '.join(cmd), flush=True)
    app = subprocess.Popen(cmd)
    deadline = time.monotonic() + 600
    while not os.path.exists(report):
        if app.poll() is not None:
            app_log_tail()
            fail(f'app exited with {app.returncode} before writing its report')
        if time.monotonic() > deadline:
            app.kill()
            fail('no report within 600 s')
        time.sleep(1)
    time.sleep(1)   # let the writer finish
    rep = read_report(report)
    pid = rep.get('server_pid')
    if not pid or not pid_alive(pid):
        app.kill()
        fail(f'whisper-server pid {pid} not running while the app holds it')
    ok(f'app pid {app.pid} holds whisper-server pid {pid}')
    app.kill()            # TerminateProcess: no atexit, no cleanup -- the crash case
    app.wait(timeout=30)
    for _ in range(20):
        if not pid_alive(pid):
            ok(f'whisper-server pid {pid} died with the app')
            return
        time.sleep(0.5)
    subprocess.run(['taskkill', '/f', '/pid', str(pid)])
    fail(f'whisper-server pid {pid} survived the app being killed')


# --- closed by an installer while it starts (#248) --------------------------------------------

# The event loop runs from about 0.7 s after the start on a CI machine, once the tray is shown: the
# settings window and the correction popup, which the log names seconds later, are built BY the loop.
# So a question after 1 s or later says nothing about the start itself (run 51419952504), and the
# time between the first window and the loop is 0.2 s. In the failed run of #248 it was 4.8 s, the
# first start after an installation. HELD makes it long: the process is suspended from outside so many
# seconds after its first window appeared, asked, and goes on HELD_FOR_S later.
CLOSE_AFTER_S = (0, 1, 3, 10)           # seconds after the program's start
CLOSE_HELD_S = (0, 0.05, 0.1, 0.15)     # seconds after its first window
HELD_FOR_S = 2.6                        # the failed run: asked at +3.8 s, the loop from +6.4 s
CLOSE_WAIT_S = 35                       # Windows Installer gave up after 34 s (#248)
BEFORE_THE_LOOP = ('app start', 'Qt ready')     # the phases of main.log_startup_phase until then
# Windows' class names of the windows that answer: Qt's for a QWindow (main._window_that_hears_the_end)
# and for the tray icon. Its observer windows, the first to exist, do not (runs 51426455363, 51426460762).
HEARS_THE_END, HEARS_A_CLOSE = 'QWindow', 'TrayIconMessageWindow'
ENDED_LINE = 'Ended from outside'       # main.py, _about_to_quit()
LOG_OFF, CANCELLED = 'log-off', 'cancelled log-off'     # instead of the Restart Manager: say_log_off()
STAYS_S = 5                             # after a cancelled log-off it runs on: looked at for so long
RM_KINDS = {0: 'unknown, closed by force only', 1: 'main window', 2: 'other window', 3: 'service',
            4: 'explorer', 5: 'console', 1000: 'critical'}
# when: what was asked for; took_s: RmShutdown's own time; code: the exit code; phase: the last start-up
# line in the program's log when it was asked; windows: the class names then; servers: whisper-server
# left; told: ENDED_LINE is in the log
Closed = collections.namedtuple('Closed', 'when kind answer took_s ended_s code phase windows servers told')


def windows_of(pid):
    """The class names of the top-level windows of process `pid`, hidden ones too."""
    import ctypes
    from ctypes import wintypes
    user, found = ctypes.WinDLL('user32'), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window, _):
        owner, name = wintypes.DWORD(0), ctypes.create_unicode_buffer(256)
        user.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        if owner.value == pid:
            user.GetClassNameW(wintypes.HWND(window), name, 256)
            found.append(name.value)
        return True
    user.EnumWindows(each, 0)
    return found


def set_suspended(app, suspended):
    """Stop every thread of the process `app` (Popen), or let them go on."""
    import ctypes
    from ctypes import wintypes
    ntdll = ctypes.WinDLL('ntdll')
    call = ntdll.NtSuspendProcess if suspended else ntdll.NtResumeProcess
    code = call(wintypes.HANDLE(int(app._handle)))
    if code:
        fail(f'{"NtSuspendProcess" if suspended else "NtResumeProcess"} gave {code & 0xffffffff:#x}')


def servers_running():
    out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq whisper-server.exe', '/NH', '/FO', 'CSV'],
                         capture_output=True, text=True).stdout
    return out.count('"whisper-server.exe"')


def app_log_since(offset):
    """(what the program's log says after `offset` bytes, its size now)."""
    path = app_paths.app_log_path()
    if not os.path.exists(path):
        return '', 0
    with open(path, 'rb') as f:
        data = f.read()
    return data[offset:].decode('utf-8', 'replace'), len(data)


def ask_to_close(app, file=None):
    """Ask the Restart Manager to close the process `app` (Popen), or who has `file` in use, `app` alone,
    without force, as Windows Installer does by default (MSIRMSHUTDOWN 0): (what it takes the program for, RM_KINDS; what RmShutdown
    returned; the seconds RmShutdown took)."""
    import ctypes
    from ctypes import wintypes

    class UniqueProcess(ctypes.Structure):
        _fields_ = [('pid', wintypes.DWORD), ('started', wintypes.FILETIME)]

    class ProcessInfo(ctypes.Structure):
        _fields_ = [('process', UniqueProcess), ('name', wintypes.WCHAR * 256),
                    ('service', wintypes.WCHAR * 64), ('kind', ctypes.c_int),
                    ('status', wintypes.ULONG), ('session', wintypes.DWORD),
                    ('restartable', wintypes.BOOL)]

    kernel, rm = ctypes.WinDLL('kernel32', use_last_error=True), ctypes.WinDLL('rstrtmgr')
    started, other = wintypes.FILETIME(), wintypes.FILETIME()
    if not kernel.GetProcessTimes(wintypes.HANDLE(int(app._handle)), ctypes.byref(started),
                                  ctypes.byref(other), ctypes.byref(other), ctypes.byref(other)):
        fail(f'GetProcessTimes: error {ctypes.get_last_error()}')
    session, key = wintypes.DWORD(0), ctypes.create_unicode_buffer(33)
    code = rm.RmStartSession(ctypes.byref(session), 0, key)
    if code:
        fail(f'RmStartSession gave {code}')
    try:
        process = UniqueProcess(app.pid, started)
        if file is None:
            code = rm.RmRegisterResources(session, 0, None, 1, ctypes.byref(process), 0, None)
        else:
            files = (wintypes.LPCWSTR * 1)(os.path.abspath(file))
            code = rm.RmRegisterResources(session, 1, files, 0, None, 0, None)
        if code:
            fail(f'RmRegisterResources gave {code}')
        needed, count, reason = wintypes.UINT(0), wintypes.UINT(4), wintypes.DWORD(0)
        found = (ProcessInfo * 4)()
        code = rm.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), found, ctypes.byref(reason))
        kinds = [p.kind for p in found[:count.value] if p.process.pid == app.pid]
        if code or len(kinds) != 1:
            fail(f'RmGetList gave {code} and {len(kinds)} entries for pid {app.pid}')
        begin = time.monotonic()
        answer = rm.RmShutdown(session, 0, None)
        return kinds[0], answer, round(time.monotonic() - begin, 1)
    finally:
        rm.RmEndSession(session)


def say_log_off(app, cancelled=False):
    """What Windows sends at a log-off, to every top-level window of `app`, without a log-off:
    WM_QUERYENDSESSION to all, then WM_ENDSESSION to all, with wParam 0 when another program has
    `cancelled` the log-off. In the form of ask_to_close()."""
    import ctypes
    from ctypes import wintypes
    user, windows, begin = ctypes.WinDLL('user32', use_last_error=True), [], time.monotonic()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window, _):
        owner = wintypes.DWORD(0)
        user.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        if owner.value == app.pid:
            windows.append(window)
        return True
    user.EnumWindows(each, 0)
    user.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                         wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    log_off = ctypes.c_long(0x80000000).value       # ENDSESSION_LOGOFF
    refused = 0
    for message, wparam in ((0x0011, 0), (0x0016, 0 if cancelled else 1)):
        for window in windows:
            answer = ctypes.c_size_t(0)
            done = user.SendMessageTimeoutW(window, message, wparam, log_off, 0, 5000, ctypes.byref(answer))
            refused += bool(message == 0x0011 and done and not answer.value)
    if refused:
        fail(f'{refused} of {len(windows)} windows refused a {LOG_OFF}: the program would stop the user from it')
    return 2, f'"yes" of {len(windows)} windows', round(time.monotonic() - begin, 1)


def say_cancelled(app):
    return say_log_off(app, cancelled=True)


def judge_closed(rows):
    """What is wrong with the rows (Closed), the last of them asked when the program was up. Before a
    window exists that answers (HEARS_THE_END, HEARS_A_CLOSE) nothing closes the program but force, so
    the first moments of a start are printed and no fault. From then on it has to end, with 0, without
    leaving whisper-server and through _about_to_quit(); only a log-off that was cancelled must not end
    it. And one row at least must have been asked with such a window and before the event loop: without
    one nothing here is about #248."""
    wrong = []
    for row in rows:
        if CANCELLED in row.when:
            if row.ended_s is not None or row.told:
                wrong.append(f'asked {row.when}, it ended or was about to')
            continue
        hears = any(name in window for window in row.windows for name in (HEARS_THE_END, HEARS_A_CLOSE))
        if row.ended_s is None:
            if hears:
                wrong.append(f'asked {row.when} ({RM_KINDS.get(row.kind, row.kind)}), it did not end '
                             f'within {CLOSE_WAIT_S} s')
        elif row.code != 0:
            wrong.append(f'asked {row.when}, it ended with {row.code}')
        elif row.servers:
            wrong.append(f'asked {row.when}, it left whisper-server running')
        elif not row.told:
            wrong.append(f'asked {row.when}, it ended without "{ENDED_LINE}" in its log: open text is lost (#281)')
    if not rows or rows[-1].ended_s is None:
        wrong.append('it was not closed when it was up: the instrument or the program is broken, the other '
                     'rows prove nothing')
    if not any(row.phase in BEFORE_THE_LOOP and any(HEARS_THE_END in w for w in row.windows) for row in rows):
        wrong.append('no row was asked before the event loop with a window that hears it: nothing here is about #248')
    return wrong


def close_once(exe, after=None, held=None, ask=None):
    """One row: start the program and ask the Restart Manager (or `ask`) to close it `after` seconds
    after its start, or `held` seconds after its first window, suspended for HELD_FOR_S from then on."""
    import concurrent.futures
    offset = app_log_since(0)[1]
    app = subprocess.Popen([exe])
    try:
        if held is None:
            when = f'{after} s after its start'
            time.sleep(after)
        else:
            when = f'{held} s after its first window, held for {HELD_FOR_S} s'
            wait_for('the first window of the program',
                     lambda: app.poll() is not None or windows_of(app.pid), 120, step=0.002)
            time.sleep(held)
        if app.poll() is not None:
            app_log_tail()
            fail(f'the program ended by itself with {app.returncode}, before it was asked {when}')
        if held is not None:
            set_suspended(app, True)
        asked, limit = time.monotonic(), STAYS_S if ask is say_cancelled else CLOSE_WAIT_S
        windows = windows_of(app.pid)
        phases = re.findall(r'^Startup: (.*?) at \+', app_log_since(offset)[0], re.M)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            question = pool.submit(ask or ask_to_close, app)
            if held is not None:
                time.sleep(HELD_FOR_S)
                set_suspended(app, False)
            kind, answer, took = question.result()
        try:
            app.wait(max(0, asked + limit - time.monotonic()))
            ended = round(time.monotonic() - asked, 1)
        except subprocess.TimeoutExpired:
            ended = None
        if ended is not None:
            time.sleep(1)               # whisper-server ends with its job object
        how = f', by the messages of a {CANCELLED if ask is say_cancelled else LOG_OFF}' if ask else ''
        row = Closed(when + how, kind, answer, took, ended,
                     app.returncode, phases[-1] if phases else 'none', windows,
                     servers_running() if ended is not None else 0, ENDED_LINE in app_log_since(offset)[0])
        print(f'asked {row.when}: phase "{row.phase}"; {RM_KINDS.get(kind, kind)} {windows}; '
              f'the answer {answer} after {took} s; '
              + (f'ended {ended} s after the question with {row.code}, "{ENDED_LINE}" '
                 f'{"in the log" if row.told else "NOT in the log"}, '
                 f'{row.servers} whisper-server left' if ended is not None
                 else f'STILL RUNS after {limit} s'), flush=True)
        return row
    finally:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(app.pid)], capture_output=True)
        app.wait(30)


def cmd_close_while_starting(args):
    """#248, #281: ask the Restart Manager to close the program at several moments of its start, held at
    some of them (CLOSE_HELD_S); send it the messages of a log-off; print every answer."""
    exe = os.path.abspath(args.exe)
    if servers_running():
        fail('a whisper-server runs already: the count of those left behind would be wrong')
    rows = [close_once(exe, held=held) for held in CLOSE_HELD_S]
    rows += [close_once(exe, after=3, ask=ask) for ask in (say_cancelled, say_log_off)]
    rows += [close_once(exe, after=after) for after in CLOSE_AFTER_S]
    app_log_tail(150)
    wrong = judge_closed(rows)
    if wrong:
        fail('closing the program from outside:\n  ' + '\n  '.join(wrong))
    ok('the program ends when it is asked from outside, also before its event loop runs, and saves the '
       'open text first')


# --- updater --------------------------------------------------------------------------------

def cmd_build_info(args):
    """build-info.json for the bundle: the version the in-app updater compares against."""
    # x.y.z, or x.y.z-rc.N for a release candidate (the MSI itself gets only x.y.z)
    if not re.match(r'^\d+\.\d+\.\d+(-rc\.\d+)?$', args.version):
        fail(f'version {args.version!r} is not x.y.z or x.y.z-rc.N')
    # the 「關於」 section's build date: the day CI built the bundle (UTC), unless given
    date = args.date or time.strftime('%Y-%m-%d', time.gmtime())
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
        fail(f'build date {date!r} is not YYYY-MM-DD')
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        json.dump({'version': args.version, 'commit': args.commit, 'build_date': date}, f)
        f.write('\n')
    ok(f'{args.out}: version {args.version}, commit {args.commit}, built {date}')


def cmd_notices(args):
    """THIRD_PARTY_NOTICES.txt (packaging/windows/notices.py); fails when a locked package or a
    required hand entry has no licence text, or a locked package is missing from the file."""
    import notices
    with open(args.requirements, encoding='utf-8') as f:
        packages = notices.lock_packages(f.read())
    if not packages:
        fail(f'{args.requirements}: no `name==version` lines')
    entries, problems = notices.collect(packages)
    hand = notices.hand_entries(args.whispercpp_licence, args.whispercpp_version,
                                notices.python_licence_path(), REPO, ffmpeg_dir=args.ffmpeg_dir)
    hand += notices.runtime_entries(args.ffmpeg_dir)
    helper, helper_problems = notices.app_audio_entries(args.app_audio_licences, REPO)
    hand += helper
    problems += helper_problems + notices.hand_problems(hand)
    text = notices.render(entries, hand)
    problems += [f'{m}: not in the notices file' for m in notices.missing_from(text, packages)]
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{len(problems)} licence problem(s)')
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    ok(f'{args.out}: {len(entries)} locked packages, {len(hand)} other components')


def files_containing(secret, paths):
    """The files under `paths` whose bytes contain `secret` (a leak check; prints no value)."""
    needle = secret.encode('utf-8')
    hits = []
    for top in paths:
        walk = [(os.path.dirname(top), [], [os.path.basename(top)])] if os.path.isfile(top) else os.walk(top)
        for d, _, fs in walk:
            for name in fs:
                p = os.path.join(d, name)
                try:
                    with open(p, 'rb') as f:
                        data = f.read()
                except OSError:
                    continue
                if needle in data or secret.encode('utf-16-le') in data:
                    hits.append(p)
    return hits


def check_update_report(rep):
    """Validate a `--update-check` report; returns a one-line summary. The build embeds no token
    since 0.2.2 (#44), so the updater must be enabled and the report must say the token is absent."""
    shown = {k: v for k, v in rep.items() if k != 'log'}
    print(json.dumps(shown, ensure_ascii=False, indent=1))
    for line in rep.get('log') or []:
        print(f'  log: {line}')
    if rep.get('token') != 'absent':
        fail(f"update token {rep.get('token')!r}: a build must not embed one")
    if not rep.get('enabled'):
        fail(f"updater disabled: {rep.get('reason')!r}")
    if rep.get('result') not in ('update available', 'up to date'):
        fail(f"update check failed: {rep.get('error')!r}")
    if rep.get('result') == 'update available':
        return (f"installed {rep.get('installed')} ({rep.get('variant')}): newer {rep.get('chosen')} "
                f"-> {rep.get('asset')} ({rep.get('size')} bytes) + {rep.get('sums_asset')}")
    return f"installed {rep.get('installed')} ({rep.get('variant')}): up to date"


def cmd_update_check(args):
    """The frozen app's --update-check: the baked version against the real API, no token."""
    report = os.path.abspath(args.report)
    os.makedirs(os.path.dirname(report), exist_ok=True)
    if os.path.exists(report):
        os.remove(report)
    cmd = [os.path.abspath(args.exe), '--update-check', '--report', report]
    print('$', ' '.join(cmd), flush=True)
    r = subprocess.run(cmd, timeout=300)
    print(f'exit code {r.returncode}')
    if not os.path.exists(report):
        app_log_tail()
        fail('no update-check report written')
    ok(check_update_report(read_report(report)))


# --- MSI install / uninstall ----------------------------------------------------------------

UPGRADE_CODE = '{AC4A2375-0075-4F29-9FC8-4FE2BB8CBF66}'   # packaging/windows/WhisperWriter.wxs


def installed_products():
    """
    (ProductCode, ProductName) of every installed product with our UpgradeCode, asked of
    Windows Installer itself (MsiEnumRelatedProducts).

    Not the HKCU Uninstall key: a per-user MSI keeps its ARP data under Installer\\UserData,
    so that key lists nothing (CI run 46908840412 read it and found 0 products after a
    successful install).
    """
    import ctypes
    msi = ctypes.WinDLL('msi')
    found = []
    i = 0
    while True:
        buf = ctypes.create_unicode_buffer(39)
        rc = msi.MsiEnumRelatedProductsW(UPGRADE_CODE, 0, i, buf)
        if rc != 0:          # 259 ERROR_NO_MORE_ITEMS; anything else is reported below
            if rc != 259:
                print(f'MsiEnumRelatedProductsW returned {rc}')
            break
        name = ctypes.create_unicode_buffer(512)
        size = ctypes.c_uint32(512)
        msi.MsiGetProductInfoW(buf.value, 'ProductName', name, ctypes.byref(size))
        found.append((buf.value, name.value))
        i += 1
    return found


def install_dir(environ=None):
    environ = os.environ if environ is None else environ
    return os.path.join(environ['LOCALAPPDATA'], 'Programs', INSTALL_DIR_NAME)


def installed_exe(environ=None):
    return os.path.join(install_dir(environ), APP_EXE)


def legacy_install_dir(environ=None):
    """%LOCALAPPDATA%\\Programs\\WhisperWriter-zhTW: the old install, then the rename shim's folder."""
    environ = os.environ if environ is None else environ
    return os.path.join(environ['LOCALAPPDATA'], 'Programs', LEGACY_INSTALL_DIR_NAME)


def shim_path(environ=None):
    return os.path.join(legacy_install_dir(environ), LEGACY_EXE)


def start_menu(name, environ=None):
    environ = os.environ if environ is None else environ
    return os.path.join(environ['APPDATA'], 'Microsoft', 'Windows', 'Start Menu', 'Programs', name)


def shim_expected(old_name_product, old_install_dir, shim_marker):
    """WhisperWriter.wxs LegacyPathShim's condition, spelled out for the checks below and the
    unit tests: an older install was detected by any one of the three."""
    return bool(old_name_product or old_install_dir or shim_marker)


def read_hkcu(key, name):
    """A value under HKEY_CURRENT_USER, or None when the key or the value is missing."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except FileNotFoundError:
        return None


def hkcu_key_exists(key):
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, key))
        return True
    except FileNotFoundError:
        return False


def check_no_shim(environ=None):
    """A fresh install, and every uninstall: no shim, no old folder, no marker (#44 Q3)."""
    if os.path.exists(legacy_install_dir(environ)):
        fail(f'{legacy_install_dir(environ)} exists: no older install was there, so no shim belongs here')
    if read_hkcu(APP_REG_KEY, SHIM_MARKER_VALUE) is not None:
        fail(f'HKCU\\{APP_REG_KEY} {SHIM_MARKER_VALUE} is set without a shim')
    ok('no rename shim, no old install folder, no shim marker')


def check_shim(environ=None):
    """An upgrade from an older install (#44 Q3): the shim is the only file at the old path, it
    is small and is not the app, and the marker that keeps it on later upgrades is set."""
    shim = shim_path(environ)
    if not _is_file(shim):
        fail(f'no rename shim at {shim}')
    size = os.path.getsize(shim)
    if size > SHIM_MAX_BYTES:
        fail(f'{shim} is {size} bytes: not the shim (at most {SHIM_MAX_BYTES})')
    left = sorted(os.path.relpath(os.path.join(d, f), legacy_install_dir(environ))
                  for d, _, fs in os.walk(legacy_install_dir(environ)) for f in fs)
    if left != [LEGACY_EXE]:
        fail(f'the old install folder holds {left}, expected only the shim')
    if read_hkcu(APP_REG_KEY, SHIM_MARKER_VALUE) != 1:
        fail(f'HKCU\\{APP_REG_KEY} {SHIM_MARKER_VALUE} is {read_hkcu(APP_REG_KEY, SHIM_MARKER_VALUE)!r}, not 1')
    ok(f'rename shim at {shim} ({size} bytes), alone in its folder; marker set')


def check_shortcuts(environ=None):
    """The new Start-menu shortcut is there and the old one (and its key path) is gone (#44 A7)."""
    new, old = start_menu(SHORTCUT_NAME, environ), start_menu(LEGACY_SHORTCUT_NAME, environ)
    if not os.path.isfile(new):
        fail(f'no Start-menu shortcut at {new}')
    if os.path.exists(old):
        fail(f'the old Start-menu shortcut {old} is still there')
    if hkcu_key_exists(LEGACY_REG_KEY):
        fail(f'HKCU\\{LEGACY_REG_KEY} is still there')
    ok(f'Start-menu shortcut {SHORTCUT_NAME}; the old one and its key are gone')


def msiexec(*args, log, ui='/qn'):
    cmd = ['msiexec', *args, ui, '/norestart', '/l*v', os.path.abspath(log)]
    print('$', ' '.join(cmd), flush=True)
    t0 = time.monotonic()
    r = subprocess.run(cmd)
    print(f'msiexec exit {r.returncode} after {time.monotonic() - t0:.0f} s')
    if r.returncode not in (0, 3010):
        with open(log, 'rb') as f:
            raw = f.read()
        # Verbose MSI logs are UTF-16LE with a BOM on current Windows; ANSI otherwise.
        text = raw.decode('utf-16', 'replace') if raw[:2] == b'\xff\xfe' else raw.decode('cp1252', 'replace')
        print('\n'.join(text.splitlines()[-60:]))
        fail(f'msiexec failed with {r.returncode}')


def models_marker(environ=None):
    """The file the install steps leave in the user's models folder and expect to find again:
    what a downloaded model is, to an upgrade in either direction (full <-> app-only)."""
    return os.path.join(models.models_dir(environ), MARKER_NAME)


def write_models_marker(environ=None):
    path = models_marker(environ)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('left by ci.py install-test; an upgrade must not touch it\n')
    return path


def remove_models_marker(path):
    try:
        os.remove(path)
        os.rmdir(os.path.dirname(path))      # only when nothing else is in it
    except OSError:
        pass


def model_in_folder(variant, environ=None):
    """Where the full MSI of `variant` puts its model (rc.6 item 1): the user's models folder,
    under the catalogue name, as a permanent component."""
    return os.path.join(models.models_dir(environ), MODEL_NAME[variant])


def check_model_kept(variant, environ=None):
    """The model of `variant` is in the models folder and is not empty: an upgrade (either
    direction) or an uninstall must leave it there."""
    path = model_in_folder(variant, environ)
    if not os.path.isfile(path):
        fail(f'{path} is gone: the model of a full install must stay in the models folder')
    if os.path.getsize(path) == 0:
        fail(f'{path} is empty')
    ok(f'{os.path.basename(path)} is in the models folder ({os.path.getsize(path)} bytes)')


def check_model_matches_release(variant, sums_path, environ=None):
    """#78: the model the full MSI of `variant` installed into the models folder has the sha256 the
    models release lists for it (`sums_path` is the SHA256SUMS.txt `fetch-models` downloaded), so
    the package carries exactly what the release published, not merely a file of the right name."""
    path = model_in_folder(variant, environ)
    if not os.path.isfile(path):
        fail(f'{path} is missing: nothing to compare with the release')
    with open(sums_path, encoding='utf-8') as f:
        sums = parse_sums(f.read())
    name = os.path.basename(path)
    if name not in sums:
        fail(f'{name} is not listed in {sums_path}')
    got = sha256(path)
    if got != sums[name]:
        fail(f'{name}: the installed model has sha256 {got}, the release lists {sums[name]}')
    ok(f'{name} sha256 {got} is the one the release lists ({os.path.getsize(path)} bytes)')


def adapter_in_folder(environ=None):
    """Where the full q8_0 MSI puts the preview adapter (#208): beside its model."""
    return os.path.join(models.models_dir(environ), bundled_adapter_name())


def check_adapter_kept(variant, environ=None):
    """After a `variant` full MSI: the preview adapter is in the models folder with the pinned
    digest. Only the q8_0 MSI brings one; an install, an update and an uninstall all leave it."""
    if variant == FULL_VARIANT:
        check_adapter_file(adapter_in_folder(environ))


def make_newest(variant, environ=None):
    """Touch the model of `variant` so the app picks it (the newest model of the folder wins):
    an f16 install lands next to the q8_0 model that is still there, and the selftest must be
    able to say which file it used."""
    os.utime(model_in_folder(variant, environ), None)


def legacy_model_names():
    """Every name a model had before #42, in the models folder or the install dir."""
    names = [n for spec in models.MODEL_ASSETS for n in models.asset_names(spec)[1:]]
    return names + list(models.LEGACY_BUNDLED_FILES)


def check_no_legacy_names(environ=None):
    """#42, a new install: the models folder holds the model under its new name only. Called on a
    machine that never had an older version (the first install of the run)."""
    folder = models.models_dir(environ)
    there = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    print(f'models folder {folder}: {there}')
    old = [n for n in there if n in legacy_model_names()]
    if old:
        fail(f'a new install left legacy model names in the models folder: {old}')
    new = [n for n in there if n in MODEL_NAME.values()]
    if not new:
        fail('no model under its new name in the models folder')
    ok(f'the models folder holds {new} and no legacy name')


def check_variant_layout(variant, folder, environ=None):
    """What an install must hold. The install dir carries NO ggml model for any variant (rc.6
    item 1): the full MSI puts its model in the user's models folder, under its catalogue name,
    as a permanent component. The app-only MSI carries none. Both carry the Silero VAD and say
    which they are in models/variant.txt."""
    mdir = os.path.join(folder, 'models')
    for name in (INSTALLED_MODEL_NAME, bundled_adapter_name()):
        bundled = os.path.join(mdir, name)
        if os.path.exists(bundled):
            fail(f'the {variant} install still holds {bundled}: it belongs in the models folder')
    if variant != APP_VARIANT:
        check_model_kept(variant, environ)
        check_adapter_kept(variant, environ)
    if not os.path.isfile(os.path.join(mdir, VAD_NAME)):
        fail(f'the {variant} install lacks the VAD model {VAD_NAME}')
    with open(os.path.join(mdir, 'variant.txt'), encoding='utf-8') as f:
        if f.read().strip() != variant:
            fail('models/variant.txt does not match')


def cmd_install_test(args):
    marker = write_models_marker()
    try:
        msiexec('/i', os.path.abspath(args.msi), log=args.log)
        products = installed_products()
        print(f'installed products: {products}')
        if len(products) != 1:
            fail(f'expected exactly one installed {APP_DISPLAY_PREFIX} product, found {len(products)}')
        if f'({args.variant})' not in products[0][1] or not products[0][1].startswith(APP_DISPLAY_PREFIX):
            fail(f'installed product is {products[0][1]!r}, not the {APP_DISPLAY_PREFIX} {args.variant} one')
        exe = installed_exe()
        if not os.path.isfile(exe):
            fail(f'{exe} missing after install')
        check_variant_layout(args.variant, install_dir())
        # The model that must be in the models folder and in use afterwards: a full install's own
        # (a permanent component, rc.6 item 1) or, for the app-only MSI over a full install, the
        # one the full MSI left there.
        model = args.variant if args.variant != APP_VARIANT else args.keeps_model
        if args.variant == APP_VARIANT and model:
            check_model_kept(model)
            check_adapter_kept(model)
        if args.sums and args.variant != APP_VARIANT:
            check_model_matches_release(args.variant, args.sums)       # #78
        if args.fresh:
            check_no_legacy_names()
            # #44 Q3: nothing older was ever installed here, so the MSI put no shim at the old path
            check_no_shim()
        if not os.path.isfile(marker):
            fail(f'{marker} did not survive the install: an upgrade touched the models folder')
        check_shortcuts()
        ok(f'installed {products[0][1]} to {install_dir()} with a Start-menu shortcut; '
           'the models folder is untouched')
        if args.wav:
            if model:
                make_newest(model)
                rep = run_selftest(exe, args.wav, args.report, extra=load_only_flag(args.load_only))
                check_selftest_report(rep, expect_probe=expected_probe(), variant=args.variant,
                                      model_source='models_dir', model_file=MODEL_NAME[model],
                                      load_only=args.load_only)
            else:
                rep = run_selftest(exe, args.wav, args.report)
                check_no_model_report(rep, expect_probe=None, variant=args.variant)
            check_app_audio(rep, needs_audio=args.needs_audio)
        elif args.needs_audio:
            fail('--needs-audio says something about a selftest: give --wav too')
    finally:
        remove_models_marker(marker)


APP_AUDIO_BYTES_PER_S = 48000 * 2 * 2         # 48 kHz, stereo, 16 bit (tools/app-audio/README.md)
APP_AUDIO_TOLERANCE_S = 0.2


def app_audio_recording_problems(helper, pid, seconds=1, limit_s=60):
    """Record `seconds` of process `pid` with `helper` (the command as a list): it has to say `started` with the
    format, write that many seconds, silence included, and end by itself with 0. Returns [problem]."""
    with tempfile.TemporaryFile() as said:
        # stdin stays open: closing it stops the helper
        with subprocess.Popen([*helper, '--pid', str(pid), '--seconds', str(seconds)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=said) as proc:
            guard = threading.Timer(limit_s, proc.kill)
            guard.start()
            try:
                size = len(proc.stdout.read())
                code = proc.wait()
            finally:
                guard.cancel()
        said.seek(0)
        lines = said.read().decode('utf-8', 'replace').splitlines()
    print(f'  exit {code}, {size} bytes', *lines, sep='\n  ', flush=True)
    problems = [] if code == 0 else [f'the helper ended with {code}']
    started = [line for line in lines if '"event":"started"' in line]
    if len(started) != 1 or '"rate":48000,"channels":2,"bits":16' not in started[0]:
        problems.append(f'no single `started` with 48 kHz, stereo, 16 bit: {started}')
    if abs(size / APP_AUDIO_BYTES_PER_S - seconds) > APP_AUDIO_TOLERANCE_S or size % 4:
        problems.append(f'{size} bytes, not {seconds} s')
    return problems


def cmd_app_audio_test(args):
    """#376, with the Windows Audio service on: the INSTALLED helper records this very process for 1 s. Nothing
    plays, so it is silence, but the whole way through Windows. A runner has no real sound."""
    exe = os.path.join(install_dir(), APP_AUDIO_DIR, APP_AUDIO_EXE)
    if not os.path.isfile(exe):
        fail(f'{exe} is not installed')
    problems = app_audio_recording_problems([exe], os.getpid())
    # (That the program itself can record with it is shown by the self-tests after this step: check_app_audio.)
    for problem in problems:
        print(f'  {problem}', flush=True)
    if problems:
        fail(f'{len(problems)} problem(s) with the installed app-audio helper')
    ok('the installed app-audio helper records a process')


ENDED_BY_CTRL_C = 0xC000013A        # STATUS_CONTROL_C_EXIT


def judge_audio_close(rows):
    """What is wrong with `rows`: (name, is it the helper, RmShutdown's answer, the exit code or None, what it
    said on stderr)."""
    problems = []
    for name, helper, answer, code, said in rows:
        if not helper:
            if code not in (None, ENDED_BY_CTRL_C):
                problems.append(f'{name}: it ended with {code}: the exit code does not tell the two ways apart')
        elif answer != 0 or code != 0:
            problems.append(f'{name}: the Restart Manager gave {answer}, '
                            + ('it still runs' if code is None else f'it ended with {code}'))
        elif name == '--pid' and '"asked_to_end"' not in said:      # (the list says nothing at its end)
            problems.append(f'{name}: it ended, but not because its window was asked')
    return problems


def cmd_app_audio_close(args):
    """#376: when the Restart Manager asks, the running helper ends by itself, with 0, because its window was
    asked. The control has no window: Ctrl+C ends it, with another code, or it stays. stdin stays open, so
    nothing else ends the helper.

    This does NOT show that Windows Installer can close it. Here the control is closed as well (run
    52077369454), and on a test machine Windows Installer did not get the helper closed while it had no window;
    why is not known. Only a real MSI, started by hand while the helper runs, shows that."""
    exe, rows = os.path.abspath(args.exe), []
    forever = [sys.executable, '-c', 'import time; print("runs", flush=True); time.sleep(300)']
    for name, command, file in (
            ('the control without a window', forever, None),
            ('--list --watch', [exe, '--list', '--watch'], exe),
            ('--pid', [exe, '--pid', str(os.getpid())], exe)):
        # (as app_capture/windows.py starts it)
        words = tempfile.TemporaryFile()
        app = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=words,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            if not app.stdout.read(1):      # it runs and has its window
                fail(f'{name}: it ended with {app.wait(30)} before it was asked')
            reading = threading.Thread(target=app.stdout.read, daemon=True)
            reading.start()
            kind, answer, took = ask_to_close(app, file)
            try:
                code = app.wait(5)
            except subprocess.TimeoutExpired:
                code = None
            print(f'  {name}: {RM_KINDS.get(kind, kind)}; the answer {answer} after {took} s; '
                  f'{"still runs" if code is None else f"ended with {code}"}', flush=True)
            words.seek(0)
            rows.append((name, file is not None, answer, code, words.read().decode('utf-8', 'replace')))
        finally:
            app.kill()
            app.wait(30)
            words.close()
    problems = judge_audio_close(rows)
    if problems:
        fail('closing the app-audio helper from outside:\n  ' + '\n  '.join(problems))
    ok('the app-audio helper ends by its window when the Restart Manager asks')


def cmd_no_model_test(args):
    """The app-only install and NO model: the frozen app's no-model selftest case. The full MSI's
    model is a permanent component of the real models folder (and stays there), so the selftest
    runs with a LOCALAPPDATA of its own that holds no model; the real folder is not touched."""
    exe = installed_exe()
    if not os.path.isfile(exe):
        fail(f'{exe} is not installed')
    with tempfile.TemporaryDirectory() as tmp:
        rep = run_selftest(exe, args.wav, args.report, env=isolated_models_env(tmp))
    check_no_model_report(rep, variant=args.variant)


def cmd_models_dir_test(args):
    """On the installed app (the app-only MSI has no model of its own): a model in the user's
    models folder is found and transcribes -- what the in-app download leaves behind. Done in a
    models folder of its own (LOCALAPPDATA of a throwaway folder), never in the real one, where
    the full MSI's permanent model may be."""
    exe = installed_exe()
    if not os.path.isfile(exe):
        fail(f'{exe} is not installed')
    with tempfile.TemporaryDirectory() as tmp:
        env = isolated_models_env(tmp)
        folder = models.models_dir(env)
        os.makedirs(folder)
        shutil.copyfile(args.model, os.path.join(folder, os.path.basename(args.model)))
        rep = run_selftest(exe, args.wav, args.report, env=env, extra=load_only_flag(args.load_only))
        check_selftest_report(rep, expect_probe=expected_probe(), variant=args.variant,
                              model_source='models_dir', load_only=args.load_only)
        if rep.get('model_file') != os.path.basename(args.model):
            fail(f"the model in use is {rep.get('model_file')!r}, not {os.path.basename(args.model)!r}")
    ok(f'the app-only install transcribes with a model from a models folder of its own ({folder})')


def legacy_msi_name(version, variant=FULL_VARIANT):
    """The asset name under the old name (src/whispernib/updater.py msi_asset_name): the MSIs of
    older releases, and the f16 MSI of versions below 0.2.1."""
    return f'WhisperWriter-zhTW-{version}-{variant}.msi'


def msi_name(version, variant):
    """The asset name of this build's MSI (#44 Q1; updater.renamed_msi_asset_name)."""
    return f'WhisperNib-{version}-{variant}.msi'


def release_assets(version, f16, out='out'):
    """
    Every file the release uploads, SHA256SUMS.txt excluded (it is written over these, last):
    the MSIs under the new name, the f16 MSI below 0.2.1 under the old name only (it exists for
    rc.4-and-earlier updaters, which know only that name), the two portable zips (#2) and the
    source zip. The copy of the app MSI under the old name (#44 Q6) ended with 0.4.3 (#470).
    """
    # '/' on every platform: the workflow compares these with paths it spells with '/'
    names = [msi_name(version, FULL_VARIANT), msi_name(version, APP_VARIANT)]
    if f16:
        names.append(legacy_msi_name(version, 'f16'))
    # the portable zips (#2): the program alone, and with the q8_0 model
    names += [portable_zip_name(version, False), portable_zip_name(version, True)]
    names.append(f'whisper-nib-{version}-src.zip')
    return [f'{out}/{name}' for name in names]


def cmd_release_assets(args):
    print('\n'.join(release_assets(args.version, args.f16 == 'true', args.out)))


def ico_sizes(data):
    """[(width, height)] of every image in an .ico file (0 means 256)."""
    import struct
    reserved, kind, count = struct.unpack_from('<HHH', data, 0)
    if reserved != 0 or kind != 1:
        raise ValueError('not an .ico file')
    return [tuple(v or 256 for v in struct.unpack_from('<BB', data, 6 + 16 * i)) for i in range(count)]


RT_ICON, RT_GROUP_ICON = 3, 14


def pe_icon_groups(data):
    """
    The icon groups in a PE file's resources: [[(width, height), ...], ...], one list per
    RT_GROUP_ICON (GRPICONDIR), in the order of the resource directory. Standard library only,
    so the check runs off Windows too. Raises ValueError for a file that is not a PE image.
    """
    import struct
    if data[:2] != b'MZ':
        raise ValueError('no MZ header')
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    if data[pe:pe + 4] != b'PE\0\0':
        raise ValueError('no PE signature')
    sections, opt_size = struct.unpack_from('<H', data, pe + 6)[0], struct.unpack_from('<H', data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from('<H', data, opt)[0]
    dirs = opt + {0x10B: 96, 0x20B: 112}[magic]
    rsrc_rva = struct.unpack_from('<I', data, dirs + 8 * 2)[0]        # data directory 2: resources
    if not rsrc_rva:
        return []
    table = opt + opt_size

    def offset(rva):
        for i in range(sections):
            vsize, vaddr, rawsize, rawptr = struct.unpack_from('<IIII', data, table + 40 * i + 8)
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                return rva - vaddr + rawptr
        raise ValueError(f'RVA {rva:#x} is in no section')
    base = offset(rsrc_rva)

    def entries(at):
        named, ids = struct.unpack_from('<HH', data, base + at + 12)
        for i in range(named + ids):
            name, target = struct.unpack_from('<II', data, base + at + 16 + 8 * i)
            yield name, target

    groups = []
    for type_id, type_target in entries(0):
        if type_id != RT_GROUP_ICON or not type_target & 0x80000000:
            continue
        for _, name_target in entries(type_target & 0x7FFFFFFF):
            for _, lang_target in entries(name_target & 0x7FFFFFFF):
                rva, size = struct.unpack_from('<II', data, base + lang_target)
                g = offset(rva)
                reserved, kind, count = struct.unpack_from('<HHH', data, g)
                groups.append([tuple(v or 256 for v in struct.unpack_from('<BB', data, g + 6 + 14 * i))
                               for i in range(count)])
    return groups


def check_shim_file(path, icon=None):
    """The built rename shim (#44 Q3): a Windows executable, small, and -- when `icon` is given --
    carrying that icon with every one of its sizes, because shortcuts a user made by hand to the
    old WhisperWriter.exe path take their icon from the exe they point at."""
    with open(path, 'rb') as f:
        data = f.read()
    size = len(data)
    if data[:2] != b'MZ':
        fail(f'{path} is not a Windows executable')
    if size > SHIM_MAX_BYTES:
        fail(f'{path} is {size} bytes, more than {SHIM_MAX_BYTES}')
    extra = ''
    if icon:
        with open(icon, 'rb') as f:
            want = sorted(ico_sizes(f.read()))
        try:
            groups = pe_icon_groups(data)
        except (ValueError, KeyError, IndexError, struct.error) as e:
            fail(f'{path}: cannot read its resources: {e}')
        if not groups:
            fail(f'{path} has no icon resource: shortcuts to the old path would lose the app icon')
        if sorted(groups[0]) != want:
            fail(f'{path} carries an icon of sizes {sorted(groups[0])}, not those of {icon}: {want}')
        extra = f'; icon of {len(want)} sizes as {os.path.basename(icon)} ({os.path.getsize(icon)} bytes)'
    ok(f'rename shim {path}: {size} bytes{extra}')


def cmd_check_shim(args):
    check_shim_file(args.path, args.icon)


def only_product(variant):
    products = installed_products()
    print(f'installed products: {products}')
    if len(products) != 1 or f'({variant})' not in products[0][1]:
        fail(f'expected exactly the {variant} product installed, found {products}')
    return products[0][1]


def check_runs_new_exe(rep):
    """The selftest report came from the NEW exe (sys.executable), whatever path was started."""
    got = os.path.normcase(os.path.normpath(rep.get('executable') or ''))
    if got != os.path.normcase(os.path.normpath(installed_exe())):
        fail(f"the report came from {rep.get('executable')!r}, not {installed_exe()}")


def run_through_shim(wav, report, load_only, timeout=600):
    """Start the OLD path (the shim) with selftest arguments: the shim starts the new exe and
    exits at once, so the report is waited for, not the process."""
    report = os.path.abspath(report)
    os.makedirs(os.path.dirname(report), exist_ok=True)
    if os.path.exists(report):
        os.remove(report)
    cmd = [shim_path(), '--selftest', os.path.abspath(wav), '--report', report, '--no-gpu',
           *load_only_flag(load_only)]
    print('$', ' '.join(cmd), flush=True)
    t0 = time.monotonic()
    r = subprocess.run(cmd, timeout=60)
    print(f'shim exit code {r.returncode} after {time.monotonic() - t0:.1f} s')
    if r.returncode != 0:
        fail(f'the shim exited with {r.returncode}')
    deadline = time.monotonic() + timeout
    while not os.path.exists(report):
        if time.monotonic() > deadline:
            app_log_tail()
            fail(f'no report from the program the shim started within {timeout} s')
        time.sleep(1)
    time.sleep(1)       # let the writer finish
    return read_report(report)


def clean_rename_state(environ=None):
    """CI runner only: forget what earlier steps of this run left (the fresh install's WhisperNib
    data folders), so the folder rule (#44 Q4/Q5) can only see what the previous release's MSI
    and this test put there."""
    environ = os.environ if environ is None else environ
    for base in (environ['APPDATA'], environ['LOCALAPPDATA']):
        for name in (app_paths.NEW_APP_DIR_NAME, app_paths.LEGACY_APP_DIR_NAME):
            path = os.path.join(base, name)
            if os.path.isdir(path):
                shutil.rmtree(path)
                print(f'removed {path} (left by an earlier step of this run)')


def _is_file(path):
    return os.path.isfile(path) and os.path.getsize(path) > 0


# --- the upgrade from the previous public release (#6) ------------------------------------------

# The first release this repository published (win-v0.2.2). It has no earlier release to upgrade
# from; every later build must find one, and the step fails when it does not.
FIRST_PUBLIC_VERSION = (0, 2, 2)
# A final release only: an -rc tag, a draft and a pre-release are never "the previous public
# release" (a release candidate is what the beta channel sees, not what a user upgrades from).
# #32: from 0.3.0 a release is vX.Y.Z; win-vX.Y.Z is the old name. Every 0.3.x release also has a
# win-v mirror (it holds only what the old updaters fetch, so a version with both tags is taken
# from the v release: the mirror has no full MSI). From 0.4.0 there is none.
PREVIOUS_TAG_RE = re.compile(r'(win-)?v(\d+\.\d+\.\d+)')

Previous = collections.namedtuple('Previous', 'version tag assets')


def version_order(version):
    """Sort key of x.y.z / x.y.z-rc.N with semver precedence: an rc sorts below its final release."""
    m = VERSION_RE.fullmatch(version or '')
    if not m:
        fail(f'version {version!r} is not x.y.z or x.y.z-rc.N')
    x, y, z, rc = m.groups()
    return (int(x), int(y), int(z), 0 if rc else 1, int(rc[len('-rc.'):]) if rc else 0)


def numeric_version(version):
    """The MSI ProductVersion of a build version: x.y.z (a release candidate gets its final's)."""
    return '.'.join(str(n) for n in version_order(version)[:3])


def pick_previous(version, releases):
    """
    (Previous, None) for the release a build of `version` must upgrade from, or (None, note) when
    no such release is expected; fails when one is missing.

    The previous release is the highest FINAL vX.Y.Z or win-vX.Y.Z release (not a draft, not a
    pre-release) that is older than `version` with semver precedence, so 0.2.3-rc.1 and 0.2.3
    both upgrade from 0.2.2, and a build of 0.2.2 itself finds nothing older. A version that has
    both tags is taken from its v release (#32).

    No such release:
      - a build below the first public release (the default 0.0.<run> of a manual run) is not
        what this step is about: (None, note);
      - the first public release itself (0.2.2, release candidates included) has nothing to
        upgrade from: (None, note);
      - anything else FAILS (#6): a missing previous release must never look like a pass.
    """
    this = version_order(version)
    core = this[:3]
    if core < FIRST_PUBLIC_VERSION:
        return None, (f'{version} is below the first public release '
                      f'{".".join(map(str, FIRST_PUBLIC_VERSION))}: no public release can be older')
    best = None
    held_back = []
    for rel in releases or []:
        m = PREVIOUS_TAG_RE.fullmatch(rel.get('tag_name') or '')
        if not m or version_order(m.group(2)) >= this:
            continue
        if rel.get('draft') or rel.get('prerelease'):
            held_back.append(rel['tag_name'])
            continue
        order = version_order(m.group(2))
        neutral = m.group(1) is None
        # one version, two tags (#32): the v release wins whatever the list order is
        if best is None or order > best[0] or (order == best[0] and neutral and not best[3]):
            best = (order, m.group(2), rel, neutral)
    if best is not None:
        _, found, rel, _ = best
        return Previous(found, rel['tag_name'], list(rel.get('assets') or [])), None
    if core == FIRST_PUBLIC_VERSION:
        return None, f'{version} is the first public release: there is no earlier one to upgrade from'
    hint = (f'; {", ".join(held_back)} exist but are a draft or still marked pre-release: '
            'publish it as a regular release') if held_back else ''
    fail(f'no final v* / win-v* release older than {version} among {len(releases or [])} release(s)'
         f'{hint}. Only the first public release may be built without one')


def parse_json_pages(text):
    """The releases of `gh api --paginate`: one JSON array per page, back to back, flattened."""
    decoder = json.JSONDecoder()
    found, at = [], 0
    while True:
        while at < len(text) and text[at].isspace():
            at += 1
        if at >= len(text):
            return found
        page, at = decoder.raw_decode(text, at)
        found.extend(page if isinstance(page, list) else [page])


def list_releases(repo, runner=subprocess.run):
    cmd = ['gh', 'api', f'repos/{repo}/releases?per_page=100', '--paginate']
    print('$', ' '.join(cmd), flush=True)
    r = runner(cmd, check=True, capture_output=True, text=True)
    return parse_json_pages(r.stdout)


def previous_asset_names(version):
    """{variant: file name} of the previous release's two MSIs: the app-only and the full one."""
    return {variant: msi_name(version, variant) for variant in (APP_VARIANT, FULL_VARIANT)}


def check_previous_assets(previous):
    """The previous release carries both MSIs and the checksums, uploaded. A release without them
    is a broken release and fails the step: it never makes the step fall back to an older one."""
    have = {a.get('name') for a in previous.assets if a.get('state', 'uploaded') == 'uploaded'}
    missing = [n for n in (*previous_asset_names(previous.version).values(), models.SUMS_FILE)
               if n not in have]
    if missing:
        fail(f'{previous.tag} lacks {missing}: it cannot be the release to upgrade from')


def download_previous(previous, repo, out, runner=subprocess.run):
    """Download the previous release's MSIs and checksums into `out`, verified; {variant: path}."""
    names = previous_asset_names(previous.version)
    cmd = ['gh', 'release', 'download', previous.tag, '-R', repo, '-D', out, '--clobber',
           '-p', models.SUMS_FILE] + [arg for n in names.values() for arg in ('-p', n)]
    print('$', ' '.join(cmd), flush=True)
    runner(cmd, check=True)
    paths = {variant: os.path.join(out, name) for variant, name in names.items()}
    verify_files(os.path.join(out, models.SUMS_FILE), list(paths.values()))
    return paths


# How many files with a version a comparison must find in both packages: 121 in 0.3.6 and 0.4.0-rc.1.
# Fewer means that the tables were not read, which must not look like "nothing is lower".
MIN_VERSIONED_FILES = 100


def msi_rows(path, query, columns):
    """The rows of a query over the tables of an .msi file, as tuples of text (Windows only)."""
    import ctypes
    msi = ctypes.WinDLL('msi')
    opened = []

    def call(function, *args):
        status = function(*args)
        if status not in (0, 259):              # ERROR_NO_MORE_ITEMS
            fail(f'{path}: {function.__name__} gave {status} for {query!r}')
        return status

    def handle(function, *args):
        value = ctypes.c_ulong()                # MSIHANDLE
        status = call(function, *args, ctypes.byref(value))
        if status == 0:
            opened.append(value)
        return value if status == 0 else None
    rows = []
    try:
        database = handle(msi.MsiOpenDatabaseW, ctypes.c_wchar_p(os.path.abspath(path)), None)     # read only
        view = handle(msi.MsiDatabaseOpenViewW, database, ctypes.c_wchar_p(query))
        call(msi.MsiViewExecute, view, None)
        while (record := handle(msi.MsiViewFetch, view)) is not None:
            row = []
            for column in range(1, columns + 1):
                size = ctypes.c_ulong(1024)
                text = ctypes.create_unicode_buffer(size.value)
                call(msi.MsiRecordGetStringW, record, column, text, ctypes.byref(size))
                row.append(text.value)
            rows.append(tuple(row))
            msi.MsiCloseHandle(opened.pop())
    finally:
        for value in reversed(opened):
            msi.MsiCloseHandle(value)
    return rows


def installed_paths(directories, files):
    """{path: version} of a package's files. `directories`: (key, parent key, DefaultDir),
    `files`: (FileName, Version, directory key), the rows as the tables have them."""
    parents = {key: (parent, name.split(':')[0].split('|')[-1]) for key, parent, name in directories}

    def folder(key):
        parent, name = parents[key]
        above = folder(parent) if parent and parent != key else ''
        return above if name == '.' else f'{above}{name}/'
    return {folder(key) + name.split('|')[-1]: version for name, version, key in files}


def file_versions(path):
    return installed_paths(
        msi_rows(path, 'SELECT `Directory`, `Directory_Parent`, `DefaultDir` FROM `Directory`', 3),
        msi_rows(path, 'SELECT `File`.`FileName`, `File`.`Version`, `Component`.`Directory_` FROM `File`, '
                       '`Component` WHERE `File`.`Component_` = `Component`.`Component`', 3))


def lower_versions(old, new):
    """(files with a version in the old package that are in the new one too, [(path, old, new)] of
    those whose version is lower in the new one, or gone). {path: version} each."""
    def number(text):
        return tuple(int(n) for n in text.split('.')) if re.fullmatch(r'\d+(\.\d+){0,3}', text or '') else None
    both = [p for p in old if p in new and number(old[p])]
    return len(both), sorted((p, old[p], new[p]) for p in both
                             if number(new[p]) is None or number(new[p]) < number(old[p]))


def check_file_versions(old_msi, new_msi, read=None):
    """
    No file goes back in version. Windows Installer decides before the older product is removed that
    the installed file, whose version is higher, stays; then the removal takes it away. The file is
    missing after an update that reports success (measured). So a library that must go back needs
    another name, or a version of its own that is not lower.
    """
    read = read or file_versions
    compared, lower = lower_versions(read(old_msi), read(new_msi))
    names = f'{os.path.basename(old_msi)} -> {os.path.basename(new_msi)}'
    if compared < MIN_VERSIONED_FILES:
        fail(f'{names}: only {compared} files with a version were found in both, expected at least '
             f'{MIN_VERSIONED_FILES}: the comparison proves nothing')
    if lower:
        fail(f'{names}: an update would lose these files, their version is lower than the installed one:\n'
             + '\n'.join(f'  {path}: {was} -> {now or "none"}' for path, was, now in lower))
    ok(f'{names}: {compared} files with a version, none goes back')


def product_version_of(variant, version):
    """Exactly one product is installed, it is the `variant` one, named WhisperNib, and Windows
    Installer says its version is `version`. Returns its name."""
    name = only_product(variant)
    if not name.startswith(APP_DISPLAY_PREFIX):
        fail(f'the installed product is named {name!r}, not {APP_DISPLAY_PREFIX} ...')
    got = installed_version(installed_products()[0][0])
    if got != version:
        fail(f'{name} is version {got!r}, expected {version!r}')
    return name


def shim_installed(environ=None):
    """Whether an older install's rename shim is on this machine (the folder or the marker)."""
    return shim_expected(False, os.path.isdir(legacy_install_dir(environ)),
                         read_hkcu(APP_REG_KEY, SHIM_MARKER_VALUE) is not None)


def data_folders(environ=None):
    """(the %APPDATA% folder in use, the %LOCALAPPDATA% folder in use, the other candidates of
    both): what the folder rule (#44 Q4) picked now, and the folders it did not pick."""
    environ = os.environ if environ is None else environ
    roaming = app_paths.user_data_dir(environ)
    local = os.path.dirname(models.models_dir(environ))
    others = list(app_paths.user_data_dir_candidates(environ)[1:])
    others += [os.path.dirname(d) for d in models.model_dirs(environ)[1:]]
    return roaming, local, others


def data_marker(environ=None):
    """A file the upgrade must leave in the user-data folder (a stand-in for a recording)."""
    return os.path.join(data_folders(environ)[0], app_paths.RECORDINGS_DIR_NAME, MARKER_NAME)


def write_upgrade_markers(environ=None):
    """Mark the machine as a used one: a recording-like file beside the config, and the models
    folder's marker. Returns the paths an upgrade and an uninstall must both leave."""
    path = data_marker(environ)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('left by ci.py previous-upgrade-test; an upgrade must keep using this folder\n')
    return [path, write_models_marker(environ)]


Prior = collections.namedtuple('Prior', 'shim model model_size folders markers')


def snapshot_prior(variant, version, environ=None):
    """The machine right after the previous release's `variant` MSI went on: one product of that
    version, a model in the models folder (any name: the previous release's own), whether it
    installed a rename shim, and the data folders in use. Markers are written here, so everything
    after this point is an upgrade of a used machine."""
    product_version_of(variant, version)
    found = models.downloaded_models(environ)
    if not found:
        fail('the previous release left no model in the models folder: nothing to keep')
    model = found[0][0]
    markers = write_upgrade_markers(environ)
    shim = shim_installed(environ)
    print(f"previous release: {os.path.basename(model)} ({os.path.getsize(model)} bytes), "
          f"rename shim {'installed' if shim else 'not installed'}, data folders {data_folders(environ)[:2]}")
    return Prior(shim, model, os.path.getsize(model), data_folders(environ), markers)


def check_kept(prior):
    """After an upgrade or an uninstall: the model of the previous release, the markers and the
    data folders are as they were (#6: data folders reused, model kept)."""
    if not _is_file(prior.model) or os.path.getsize(prior.model) != prior.model_size:
        fail(f'{prior.model} is gone or changed: an upgrade or an uninstall must keep the model')
    for marker in prior.markers:
        if not os.path.isfile(marker):
            fail(f'{marker} is gone: an upgrade or an uninstall touched the user data')
    now = data_folders()
    if now[:2] != prior.folders[:2]:
        fail(f'the data folders in use changed from {prior.folders[:2]} to {now[:2]}')
    for other in now[2]:
        if os.path.exists(other) and other not in prior.folders[2]:
            fail(f'{other} appeared: the upgrade must keep using {prior.folders[:2]}')
    ok(f'model {os.path.basename(prior.model)}, markers and data folders kept')


def check_upgraded(label, variant, prior, args):
    """This build's `variant` MSI went over the previous release: ONE product (a replacement, not
    a second install) of this build's version; the new exe; the shim at the old path when the
    previous release had one, and it starts the new exe; the model and the user data kept; and the
    installed app loads the model it found."""
    product_version_of(variant, numeric_version(args.version))
    exe = installed_exe()
    if not _is_file(exe):
        fail(f'{exe} missing after the upgrade')
    check_variant_layout(variant, install_dir())
    check_shortcuts()
    check_kept(prior)
    if prior.shim:
        check_shim()
    else:
        check_no_shim()
        print('::notice::the previous release installed no rename shim, so the shim-starts-the-new-exe '
              'check has nothing to run on this machine', flush=True)
    expect_models = {os.path.basename(prior.model), MODEL_NAME[FULL_VARIANT]} if variant == FULL_VARIANT \
        else {os.path.basename(prior.model)}
    rep = run_selftest(exe, args.wav, os.path.join(args.report_dir, f'selftest-previous-{label}.json'),
                       extra=load_only_flag(args.load_only))
    check_selftest_report(rep, expect_probe=expected_probe(), variant=variant, version=args.version,
                          model_source='models_dir', load_only=args.load_only)
    if rep.get('model_file') not in expect_models:
        fail(f"the model in use is {rep.get('model_file')!r}, expected one of {sorted(expect_models)}")
    check_runs_new_exe(rep)
    if os.path.normcase(os.path.dirname(rep.get('config_path') or '')) != os.path.normcase(prior.folders[0]):
        fail(f"the upgraded app uses {rep.get('config_path')!r}, not a config in {prior.folders[0]}")
    if prior.shim:
        rep = run_through_shim(args.wav, os.path.join(args.report_dir, f'selftest-previous-{label}-shim.json'),
                               load_only=True)
        check_selftest_report(rep, expect_probe=expected_probe(), variant=variant, version=args.version,
                              model_source='models_dir', load_only=True)
        check_runs_new_exe(rep)
        ok(f'starting the old path {shim_path()} runs {installed_exe()}')
    ok(f'{label}: upgraded to {args.version} as one product; the previous release\'s data is in use')


def check_uninstalled(prior):
    """Nothing is registered, the program and the shim are gone; the model and the user data stay
    (the full MSI's model is a permanent component, and settings are never the MSI's)."""
    if installed_products():
        fail(f'still registered after the uninstall: {installed_products()}')
    if os.path.exists(installed_exe()):
        fail(f'{installed_exe()} still present after the uninstall')
    left = [os.path.join(d, f) for d, _, fs in os.walk(install_dir()) for f in fs] \
        if os.path.isdir(install_dir()) else []
    print(f'leftover files in the install dir: {left}')
    check_no_shim()
    check_kept(prior)
    ok('uninstalled cleanly; model and user data stay')


def run_previous_upgrade(args, previous, old):
    """The two upgrade paths, each ending in an uninstall (so the second starts on a clean machine
    that still has the first one's model and data):
      1. previous FULL -> this APP (what the in-app updater leaves a full install with) -> this
         FULL (a manual install) -> uninstall;
      2. previous APP -> this APP (the in-app update itself) -> uninstall.
    #139, the desktop: path 1 has no shortcut there and gets none; path 2 has the user's own
    WhisperNib.lnk, which nothing touches; 3. previous APP -> this APP opened by hand shows no
    page; 4. the same while the previous program runs: one question, as before #139."""
    import first_install_ci as desktop
    desktop.check_desktop('before the previous release', None, False)
    new ={APP_VARIANT: os.path.abspath(args.app_msi), FULL_VARIANT: os.path.abspath(args.full_msi)}

    def log(name):
        return os.path.join(args.log_dir, f'previous-{name}.log')

    msiexec('/i', old[FULL_VARIANT], log=log('1-prev-full'))
    prior = snapshot_prior(FULL_VARIANT, previous.version)
    msiexec('/i', new[APP_VARIANT], log=log('1-this-app'))
    check_upgraded('full-to-app', APP_VARIANT, prior, args)
    msiexec('/i', new[FULL_VARIANT], log=log('1-this-full'))
    check_upgraded('app-to-full', FULL_VARIANT, prior, args)
    desktop.check_desktop('upgraded from the previous release', None, False)
    msiexec('/x', new[FULL_VARIANT], log=log('1-uninstall'))
    check_uninstalled(prior)

    msiexec('/i', old[APP_VARIANT], log=log('2-prev-app'))
    prior = snapshot_prior(APP_VARIANT, previous.version)
    own = desktop.write_own_link()
    msiexec('/i', new[APP_VARIANT], log=log('2-this-app'))
    check_upgraded('app-to-app', APP_VARIANT, prior, args)
    desktop.check_desktop("upgraded beside the user's own shortcut", own, False)
    msiexec('/x', new[APP_VARIANT], log=log('2-uninstall'))
    check_uninstalled(prior)
    desktop.check_desktop("uninstalled beside the user's own shortcut", own, False)
    os.remove(desktop.desktop_link())
    for running in (False, True):
        desktop.check_previous_by_hand(args, old[APP_VARIANT], new[APP_VARIANT], running)
    for marker in prior.markers[1:]:
        remove_models_marker(marker)


def cmd_previous_upgrade_test(args):
    """
    #6, what only Windows Installer can show: the previous PUBLIC release (the newest final
    vX.Y.Z or win-vX.Y.Z release of this repository older than this build) is installed from its own
    verified MSIs, then this build's. See pick_previous for the rule when there is none, and
    run_previous_upgrade / check_upgraded for what is asserted.
    """
    repo = args.repo or os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        fail('GITHUB_REPOSITORY is not set and no --repo was given')
    previous, note = pick_previous(args.version, list_releases(repo))
    if previous is None:
        print(f'::notice::previous-release upgrade test not run: {note}', flush=True)
        return
    ok(f'upgrading from {previous.tag} to {args.version}')
    check_previous_assets(previous)
    if installed_products():
        fail(f'a product is still installed: {installed_products()}; run this after the uninstall')
    clean_rename_state()
    with tempfile.TemporaryDirectory() as tmp:
        old = download_previous(previous, repo, tmp)
        check_file_versions(old[APP_VARIANT], args.app_msi)
        check_file_versions(old[FULL_VARIANT], args.full_msi)
        run_previous_upgrade(args, previous, old)


# --- the in-app update, end to end (#77) -------------------------------------------------------

# auditpol's "Process Creation" subcategory, by GUID (its name is localised)
PROCESS_CREATION_AUDIT = '{0CCE922B-69AE-11D9-BED3-505054503030}'
EVENT_NS = '{http://schemas.microsoft.com/win/2004/08/events/event}'
FORBIDDEN_CHILDREN = ('powershell.exe', 'pwsh.exe')
# A verbose msiexec log says a file was in use with one of these (Restart Manager detection, the
# in-use replacement property, the classic "Info 1603. The file ... is being held in use").
# Not the bare word FilesInUse: a table lookup note may name that dialog in a clean log.
FILES_IN_USE_MARKERS = ('holds file[s] in use', 'ReplacedInUseFiles', 'is being held in use')
UPDATE_TIMEOUT_S = 600


def next_version(version):
    """A version above `version` for the update test's target MSI: the patch number plus one,
    without an -rc suffix (MSI ProductVersion is numeric, and it must be HIGHER than the
    installed one's numeric X.Y.Z, so 0.2.2-rc.1 -> 0.2.3, 0.0.57 -> 0.0.58)."""
    m = VERSION_RE.fullmatch(version or '')
    if not m:
        fail(f'not a version: {version!r}')
    return f'{m.group(1)}.{m.group(2)}.{int(m.group(3)) + 1}'


def cmd_next_version(args):
    print(next_version(args.version))


# A file only the update test's newer package has: where it belongs, the test puts a folder, so that
# the installation fails after the older version was removed (#211).
UPDATE_ONLY_FILE = os.path.join('_internal', 'update-test-only.txt')
# packaging/windows/busy-installation.wxs, built beside the update test's newer package (#211)
BUSY_MSI = 'busy-installation.msi'


def restage_version(stage, version, out):
    """A copy of the staged package whose build-info.json says `version`, with UPDATE_ONLY_FILE: the
    update test's newer program, without a second PyInstaller run (the files are the same build)."""
    if os.path.exists(out):
        fail(f'{out} exists')
    shutil.copytree(stage, out)
    path = os.path.join(out, '_internal', 'build-info.json')
    with open(path, encoding='utf-8-sig') as f:
        info = json.load(f)
    info['version'] = version
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(info, f, indent=1)
    with open(os.path.join(out, UPDATE_ONLY_FILE), 'w', encoding='utf-8') as f:
        f.write('only in the newer package of ci.py update-test\n')
    return path


def cmd_restage_version(args):
    path = restage_version(args.stage, args.version, args.out)
    ok(f'{args.out}: {path} says {args.version}')


def decode_msi_log(raw):
    """Verbose MSI logs are UTF-16LE with a BOM on current Windows; ANSI otherwise."""
    if raw[:2] == b'\xff\xfe':
        return raw.decode('utf-16', 'replace')
    return raw.decode('cp1252', 'replace')


_ACTION_RE = r'\[(\d\d):(\d\d):(\d\d):(\d\d\d)\]: Doing action: {}\b'


def action_clock(text, action):
    """Seconds after midnight (local time, the log's clock) of the first 'Doing action:
    <action>' line, or None."""
    m = re.search(_ACTION_RE.format(re.escape(action)), text)
    if not m:
        return None
    h, mi, s, ms = (int(g) for g in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000


def clock_of(dt):
    return dt.hour * 3600 + dt.minute * 60 + dt.second + dt.microsecond / 1e6


# The app stays until msiexec's log says that our sequence began (#211), so it ends this much closer to
# InstallValidate than before. Below this it is a matter of luck on a slower computer.
LEAST_MARGIN_S = 0.3


def update_margin(text, app_exit_clock):
    """The seconds from the end of the app to InstallValidate, printed with the time of our
    sequence's first line; fails below LEAST_MARGIN_S."""
    validate, begun = action_clock(text, 'InstallValidate'), action_clock(text, 'INSTALL')
    if validate is None:
        fail('the msiexec log has no InstallValidate action')

    def until_validate(clock):
        seconds = validate - clock
        return seconds + 24 * 3600 if seconds < -12 * 3600 else seconds      # the run crossed midnight
    margin = until_validate(app_exit_clock)
    sequence = 'no INSTALL line' if begun is None else f'INSTALL {until_validate(begun):.3f} s before it'
    print(f'margin: the app ended {margin:.3f} s before InstallValidate ({sequence}; at least '
          f'{LEAST_MARGIN_S} s wanted)', flush=True)
    if margin <= 0:
        fail(f'InstallValidate began {-margin:.3f} s BEFORE the app had ended')
    if margin < LEAST_MARGIN_S:
        fail(f'the app ended only {margin:.3f} s before InstallValidate, less than {LEAST_MARGIN_S} s')
    return margin


def check_update_log(text, app_exit_clock):
    """
    The msiexec log of the in-app update (#77): InstallValidate -- where Windows Installer
    looks for files in use, right before MajorUpgrade removes the older product -- began
    AFTER the app process had ended; no file was in use; the final status is 0 (not 3010, a
    file replaced at the next reboot). Returns the margin in seconds (update_margin).
    """
    from whispernib import updater
    margin = update_margin(text, app_exit_clock)
    hits = [line.strip() for line in text.splitlines()
            if any(marker in line for marker in FILES_IN_USE_MARKERS)]
    if hits:
        fail('the msiexec log reports files in use:\n' + '\n'.join(hits[:20]))
    status = updater.msiexec_log_status_text(text)
    if status != 0:
        fail(f'msiexec final status {status!r}, expected 0')
    return margin


def enable_process_audit():
    """Process-creation auditing (Security event 4688), the instrument that sees every process
    msiexec and the app start, however short-lived. Needs an administrator (the runner is)."""
    r = subprocess.run(['auditpol', '/set', f'/subcategory:{PROCESS_CREATION_AUDIT}',
                        '/success:enable'], capture_output=True, text=True)
    if r.returncode != 0:
        fail(f'cannot enable process-creation auditing ({r.returncode}): {r.stdout} {r.stderr}')


# One Security event 4688: the new image, its parent image, the new pid, the creator's pid, and
# TimeCreated (the event's SystemTime, UTC ISO text).
ProcEvent = collections.namedtuple('ProcEvent', 'new parent pid creator time')


def utc_now():
    """The current time as the event log's @SystemTime spells it (UTC, ISO 8601, 'Z')."""
    import datetime
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.strftime('%Y-%m-%dT%H:%M:%S.') + f'{now.microsecond // 1000:03d}Z'


def events_query(since):
    """The XPath of the 4688 events created at or after `since` (utc_now() text). An absolute
    lower bound taken right before the action measured: a window reaching back from "now"
    also holds the processes of earlier workflow steps (run 48080957259 counted the three
    --selftest launches of the steps before as a manual install's)."""
    return f"*[System[(EventID=4688) and TimeCreated[@SystemTime>='{since}']]]"


def process_creations(since):
    """[ProcEvent] of the 4688 events created at or after `since`, oldest first."""
    import xml.etree.ElementTree as ET
    r = subprocess.run(['wevtutil', 'qe', 'Security', f'/q:{events_query(since)}', '/f:xml',
                        '/e:Events'],
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode != 0:
        fail(f'wevtutil failed ({r.returncode}): {r.stderr.strip()}')
    return parse_process_creations(r.stdout, ET)


def parse_process_creations(xml_text, ET=None):
    # The input is the local Security log as wevtutil prints it, not data from elsewhere.
    if ET is None:
        import xml.etree.ElementTree as ET
    found = []
    for event in ET.fromstring(xml_text).iter(f'{EVENT_NS}Event'):
        data = {d.get('Name'): (d.text or '') for d in event.iter(f'{EVENT_NS}Data')}
        created = next(event.iter(f'{EVENT_NS}TimeCreated'), None)
        found.append(ProcEvent(data.get('NewProcessName', ''), data.get('ParentProcessName', ''),
                               int(data.get('NewProcessId', '0'), 16),
                               int(data.get('ProcessId', '0'), 16),
                               created.get('SystemTime', '') if created is not None else ''))
    return found


def print_events(label, events):
    """Every 4688 event a check looked at, so a failure explains itself in the step's output."""
    print(f'--- {label}: {len(events)} process-creation events (4688) ---')
    for e in events:
        print(f'  {e.time}  pid {e.pid} <- creator {e.creator}  {e.new}  (parent {e.parent})')


def _base(path):
    return os.path.basename(path.replace('\\', '/')).lower()


def check_process_tree(events, app_pid, exe):
    """
    What the 4688 events of the update must show: msiexec.exe started by the app (the positive
    control: without it the instrument saw nothing and every other check here is void), the
    installed exe started again by msiexec (the relaunch), and no PowerShell started by the app,
    by msiexec, or by anything they started. Returns the relaunched pid.
    """
    if not any(_base(e.new) == 'msiexec.exe' and e.creator == app_pid for e in events):
        fail(f'no 4688 event of msiexec.exe started by the app (pid {app_pid}): the audit saw '
             'nothing, so this run proves nothing')
    tree = {app_pid}
    for e in events:
        if e.creator in tree or _base(e.parent) in ('msiexec.exe', _base(exe)):
            tree.add(e.pid)
            if _base(e.new) in FORBIDDEN_CHILDREN:
                fail(f'{e.new} was started by {e.parent} (pid {e.creator}) during the update')
    for e in events:
        if _base(e.new) in FORBIDDEN_CHILDREN:
            print(f'note: {e.new} pid {e.pid} started by {e.parent}, outside the update tree')
    relaunched = [e.pid for e in events if is_relaunch(e, exe, app_pid)]
    if not relaunched:
        fail(f'msiexec did not start {exe} again (no 4688 event)')
    return relaunched[-1]


def is_relaunch(event, exe, app_pid=None):
    """The installed exe started by msiexec (RelaunchApp), not by the app itself."""
    return (os.path.normcase(event.new) == os.path.normcase(exe)
            and _base(event.parent) == 'msiexec.exe' and event.pid != app_pid)


def check_manual_install(events, exe):
    """A manual install (no WWRELAUNCH) must start the program in no way: no event of the
    installed exe at all in its window, and above all none whose parent is msiexec."""
    by_msiexec = [e for e in events if is_relaunch(e, exe)]
    if by_msiexec:
        fail(f'the manual install relaunched the program: {[tuple(e) for e in by_msiexec]}')
    started = [e for e in events if os.path.normcase(e.new) == os.path.normcase(exe)]
    if started:
        fail(f'the program was started during the manual install: {[tuple(e) for e in started]}')


def installed_version(product_code):
    import ctypes
    msi = ctypes.WinDLL('msi')
    buf = ctypes.create_unicode_buffer(64)
    size = ctypes.c_uint32(64)
    msi.MsiGetProductInfoW(product_code, 'VersionString', buf, ctypes.byref(size))
    return buf.value


def bundle_version(install):
    with open(os.path.join(install, '_internal', 'build-info.json'), encoding='utf-8-sig') as f:
        return json.load(f).get('version')


def wait_for(what, predicate, timeout, step=0.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    fail(f'timed out after {timeout} s waiting for {what}')


def run_install_step(exe, msi, sums, version, report):
    """The installed program's own install step (`--update-from-file`): (the ended process, the time
    of its end, msiexec's command line)."""
    import datetime
    from whispernib import updater
    cmd = [exe, updater.CLI_INSTALL_FLAG, msi, '--sums', sums, '--version', version, '--report', report]
    print('$', ' '.join(cmd), flush=True)
    app = subprocess.Popen(cmd)
    try:
        code = app.wait(timeout=120)
    except subprocess.TimeoutExpired:
        app.kill()
        fail('the app did not end within 120 s of starting msiexec')
    exited = datetime.datetime.now()
    rep = read_report(report) if os.path.exists(report) else {}
    print(f'app pid {app.pid} exit {code}; report {rep}')
    if code != 0 or rep.get('result') != 'starting msiexec':
        fail(f'the install step failed: exit {code}, {rep.get("error")!r}')
    argv = rep.get('argv') or []
    if not argv or _base(argv[0]) != 'msiexec.exe' or not os.path.isabs(argv[0]):
        fail(f'msiexec argv {argv!r}')
    if f'{updater.RELAUNCH_PROPERTY}=1' not in argv:
        fail(f'the argv lacks {updater.RELAUNCH_PROPERTY}=1: {argv!r}')
    ok(f'the app ended (exit 0) after starting {argv}')
    return app, exited, argv


def finished_log(path):
    """The text of msiexec's log once it has a final status, else None."""
    from whispernib import updater
    if not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        text = decode_msi_log(f.read())
    return text if updater.msiexec_log_status_text(text) is not None else None


def tree_digest(folder):
    """{relative path: SHA-256} of a folder's files."""
    return {os.path.relpath(os.path.join(d, name), folder): sha256(os.path.join(d, name))
            for d, _, names in os.walk(folder) for name in names}


def check_same_tree(before, after):
    """The older version is back as it was."""
    if not before:
        fail('no file was listed before the update: the comparison proves nothing')
    gone, new = sorted(before.keys() - after.keys()), sorted(after.keys() - before.keys())
    changed = sorted(p for p in before.keys() & after.keys() if before[p] != after[p])
    if gone or new or changed:
        fail(f'the older version did not come back as it was: {len(gone)} files gone {gone[:5]}, '
             f'{len(new)} new {new[:5]}, {len(changed)} changed {changed[:5]}')


def check_failed_report(text, version):
    """What the older version, started again, wrote into its log: the update failed, once."""
    lines = [line for line in text.splitlines() if 'updater: previous update result' in line]
    if len(lines) != 1 or not re.search(rf"result (1603|'\?') for '{re.escape(version)}'", lines[0]):
        fail(f'expected one report that the update to {version} failed, found {lines}')


def check_failed_after_removal(text):
    """
    The log of an update that was to fail late (#211): status 1603, and only after the removal of the
    older version was done. 'Doing action: RemoveExistingProducts' says that it began. Its end is
    'Return value 1'; the removal's own log, which stands inside this one, ends that action with 0.
    """
    from whispernib import updater
    status = updater.msiexec_log_status_text(text)
    about = [line.strip()[:300] for line in text.splitlines()
             if os.path.basename(UPDATE_ONLY_FILE) in line or re.search(r'\bError 1\d{3}\b', line)]
    print('--- the file that cannot be written, in the log ---\n  ' + '\n  '.join(about[-20:]), flush=True)
    if status in (0, 3010):
        fail(f'the update did NOT fail (status {status}): the folder in the place of {UPDATE_ONLY_FILE} '
             'stopped nothing')
    if status != 1603:
        fail(f'the update was to fail with 1603, not {status!r}')
    if not re.search(r'Action ended [\d:]+: RemoveExistingProducts\. Return value 1\.', text):
        fail('the update failed TOO EARLY (1603), before the older version was removed: this says nothing '
             'about what is left after a late failure')


def check_failed_update(args, exe, msi, sums, app_log):
    """
    #211: the same update, but one file of the newer package cannot be written: a folder stands in
    its place (Windows Installer error 1301, "A directory with this name already exists"; /passive
    shows no message). By then the older version is removed. The folder is not empty, so the removal
    leaves it (RemoveFolders takes empty ones only). Nobody holds a file in it: the program's own check
    for files in use would refuse the update before msiexec starts.
    Asserted: msiexec ends with 1603 after the removal; the older version is back, file by file, and
    registered; msiexec started it again; it says once that the update failed.
    """
    from whispernib import updater
    install, products, version = install_dir(), installed_products(), bundle_version(install_dir())
    before = tree_digest(install)
    log_start = os.path.getsize(app_log) if os.path.exists(app_log) else 0
    obstacle = os.path.join(install, UPDATE_ONLY_FILE)
    os.mkdir(obstacle)
    inside = os.path.join(obstacle, 'not-empty.txt')
    with open(inside, 'w', encoding='utf-8') as f:      # closed again before the update
        f.write('ci.py update-test\n')
    since = utc_now()
    app, exited, argv = run_install_step(exe, msi, sums, args.new_version, os.path.join(
        os.path.abspath(args.log_dir), 'update-fails.json'))
    msi_log = argv[argv.index('/l*v') + 1]
    text = wait_for('the final status in the msiexec log', lambda: finished_log(msi_log), UPDATE_TIMEOUT_S)
    shutil.copyfile(msi_log, os.path.join(args.log_dir, 'update-1-fails-msiexec.log'))
    print_relaunch_lines(msi_log)
    check_failed_after_removal(text)
    update_margin(text, clock_of(exited))
    if not os.path.isfile(inside):
        fail(f'the folder in the place of {UPDATE_ONLY_FILE} did not survive the update')
    shutil.rmtree(obstacle)
    relaunched = []

    def started_again():
        return [e.pid for e in process_creations(since) if is_relaunch(e, exe, app.pid)]
    try:
        relaunched = wait_for('the older version started again', started_again, 120)
        if installed_products() != products or bundle_version(install) != version:
            fail(f'{version} is not the installed version again: {installed_products()}, '
                 f'{bundle_version(install)}')
        check_same_tree(before, tree_digest(install))
        ok(f'the update failed (1603) after the removal; {version} is back, {len(before)} files as before')
        pending = updater.pending_path(updater.updates_dir())
        wait_for('the report of the failed update', lambda: not os.path.exists(pending), UPDATE_TIMEOUT_S, step=2)
        time.sleep(5)                           # a second start, or a second report, would be here by now
        relaunched = started_again()
    finally:
        for pid in relaunched:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(pid)])
        app_log_tail(40)
    if len(relaunched) != 1:
        fail(f'the older version was started {len(relaunched)} times')
    with open(app_log, encoding='utf-8', errors='replace') as f:
        f.seek(log_start)
        check_failed_report(f.read(), args.new_version)
    ok(f'msiexec started {version} again, and it said once that the update failed')


# --- msiexec ends before our package runs (#211) ---------------------------------------------

# How long a refused msiexec is waited for: it may go on trying, or show a window (nobody clicks here).
REFUSED_WAIT_S = 60
# What the program itself waits is counted from its own start of msiexec; a refusal that takes nearly
# as long may or may not be seen by it.
SEEN_SLACK_S = 0.5


def starts_of(events, exe, app_pid):
    """[pid], [pid] of the 4688 events: the installed program started by somebody else than msiexec,
    and by msiexec. Without the run that is being tested (`app_pid`) and what a started program
    starts of itself."""
    mine = [e for e in events if os.path.normcase(e.new) == os.path.normcase(exe) and e.pid != app_pid]
    pids = {e.pid for e in mine}
    first = [e for e in mine if e.creator not in pids]
    package = [e.pid for e in first if _base(e.parent) == 'msiexec.exe']
    return [e.pid for e in first if e.pid not in package], package


# A text file named .msi: MsiVerifyPackageW said 1619 on Windows Server 2022 (run 51515305389); 1620 is the
# documented code of a file that is no package. The program treats both alike.
NO_PACKAGE_CODES = (1619, 1620)


def refused_by_msiexec(msi, log, *expected):
    """
    The real msiexec with the program's own command line on `msi`, which it must refuse with one of the
    codes `expected` without running a package; the program's own question (updater.install_never_began) is
    asked about it at the same time. Returns the seconds msiexec took, None when it did not end (it is
    stopped then). WWRELAUNCH is left out.
    """
    from whispernib import updater
    argv = updater.install_command(msi, os.path.abspath(log))[:-1]
    print('$', ' '.join(argv), flush=True)
    begin = time.monotonic()
    process = subprocess.Popen(argv)
    seen = updater.install_never_began(process, os.path.abspath(log))
    asked = time.monotonic() - begin
    try:
        code = process.wait(timeout=REFUSED_WAIT_S)
    except subprocess.TimeoutExpired:
        process.kill()
        code = None
    took = time.monotonic() - begin
    text = ''
    if os.path.exists(log):
        with open(log, 'rb') as f:
            text = decode_msi_log(f.read())
    print(f'msiexec exit {code} after {took:.3f} s; install_never_began said {seen!r} after {asked:.3f} s; '
          f'the last lines of its log ({len(text)} characters):\n  '
          + '\n  '.join(line[:300] for line in text.splitlines()[-12:]), flush=True)
    problems = refusal_problems(code, code if code in expected else expected[0], took, seen, asked, text)
    if problems:
        fail('; '.join(problems))
    return None if code is None else took


def refusal_problems(code, expected, took, seen, asked, text):
    """What is wrong with refused_by_msiexec's figures: a list of sentences. `code` None: it did not end,
    which is Windows' affair; the program must have left it all the same."""
    from whispernib import updater
    wrong = []
    if code not in (None, expected):
        wrong.append(f'msiexec ended with {code}, not {expected}')
    if updater.SEQUENCE_BEGINS in text:
        wrong.append(f'the log of a refused installation has "{updater.SEQUENCE_BEGINS}": the line does '
                     'not tell who starts the program again')
    if asked > updater.SEQUENCE_WAIT_S + SEEN_SLACK_S:
        wrong.append(f'install_never_began took {asked:.3f} s, its limit is {updater.SEQUENCE_WAIT_S} s')
    if took < updater.SEQUENCE_WAIT_S - SEEN_SLACK_S and seen != code:
        wrong.append(f'msiexec ended after {took:.3f} s, but install_never_began said {seen!r}')
    return wrong


def check_refused_report(text, version, code):
    """What the program, started again, wrote into its log: why the update did not happen, once."""
    lines = [line for line in text.splitlines() if 'updater: previous update result' in line]
    if len(lines) != 1 or f"result {code} for '{version}'" not in lines[0]:
        fail(f'expected one report of {code} for the update to {version}, found {lines}')


@contextlib.contextmanager
def another_installation(msi, log):
    """busy-installation.msi is under way; afterwards it is ended (it fails and leaves nothing)."""
    from whispernib import msi_ready
    cmd = ['msiexec', '/i', os.path.abspath(msi), '/qn', '/norestart', '/l*v', os.path.abspath(log)]
    print('$', ' '.join(cmd), flush=True)

    def begun():
        if not os.path.exists(log):
            return False
        with open(log, 'rb') as f:
            return 'Doing action: INSTALL' in decode_msi_log(f.read())

    def waits():
        r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq waitfor.exe', '/NH'], capture_output=True, text=True)
        return 'waitfor.exe' in r.stdout.lower()
    process = subprocess.Popen(cmd)
    try:
        wait_for('the other installation to begin', lambda: begun() and waits(), 60)
        yield process
        if process.poll() is not None:
            fail(f'the other installation ended ({process.returncode}) before the test did: void')
    finally:
        subprocess.run(['taskkill', '/F', '/IM', 'waitfor.exe'])
        try:
            print(f'the other installation ended with {process.wait(timeout=60)} (1603: it was stopped)')
        except subprocess.TimeoutExpired:
            process.kill()
            fail('the other installation did not end')
    wait_for('the installer to be free again', lambda: not msi_ready.installer_busy(), 60)


def print_busy(when):
    """Windows' own answer about the mutex, and the program's reading of it."""
    from whispernib import msi_ready
    raw, busy = msi_ready._Win32().open_mutex(msi_ready.MUTEX), msi_ready.installer_busy()
    print(f'{when}: OpenMutex gave {raw} (0 it exists, 5 no access, 2 there is none); busy: {busy}', flush=True)
    return busy


def check_update_while_busy(args, exe, msi, sums, app_log):
    """
    #211: the same update while another installation runs (1618). The tray would wait (msi_ready); this
    is the program that went on, so its install step is run in the middle of it. Asserted: the mutex
    is seen exactly then; the real msiexec refuses, without our sequence in its log; the program
    then starts itself again, once, and says 1618 once; nothing was installed. When Windows Installer
    needs longer to refuse than the program waits, that is printed and the program is not run: such an
    update is not covered, and its msiexec could still install once the other one is over.
    """
    from whispernib import updater
    log_dir, version, products = os.path.abspath(args.log_dir), bundle_version(install_dir()), installed_products()
    busy_msi = os.path.join(os.path.dirname(os.path.abspath(args.new_msi)), BUSY_MSI)
    pending = updater.pending_path(updater.updates_dir())
    if print_busy('before the other installation'):
        fail('the installer is busy although nothing is being installed')
    ours, package = [], []
    with another_installation(busy_msi, os.path.join(log_dir, 'busy-installation.log')):
        if not print_busy('during the other installation'):
            fail('the other installation is not seen: an update would not wait for it')
        took = refused_by_msiexec(msi, os.path.join(log_dir, 'update-1618-bare.log'), 1618)
        if took is None or took >= updater.SEQUENCE_WAIT_S - SEEN_SLACK_S:
            print(f'NOT COVERED: msiexec refuses after {took} s (None: not within {REFUSED_WAIT_S} s), the program '
                  f'waits {updater.SEQUENCE_WAIT_S} s: after such a 1618 nobody starts it again', flush=True)
            return
        log_start = os.path.getsize(app_log) if os.path.exists(app_log) else 0
        since = utc_now()
        app, _, argv = run_install_step(exe, msi, sums, args.new_version, os.path.join(log_dir, 'update-1618.json'))
        try:
            wait_for('the program to start again',
                     lambda: any(starts_of(process_creations(since), exe, app.pid)), 60)
            wait_for('its report', lambda: not os.path.exists(pending), 120, step=2)
            time.sleep(5)                       # a second start, or a second report, would be here by now
            events = process_creations(since)
            ours, package = starts_of(events, exe, app.pid)
            print_events(f'update while busy, since {since}', events)
        finally:
            for pid in {*ours, *package}:
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(pid)])
            app_log_tail(40)
        shutil.copyfile(argv[argv.index('/l*v') + 1], os.path.join(log_dir, 'update-1618-msiexec.log'))
    if (installed_products(), bundle_version(install_dir())) != (products, version):
        fail(f'{version} is not the installed version any more: {installed_products()}')
    if (len(ours), len(package)) != (1, 0):
        fail(f'after 1618 the program was started {len(ours)} times by itself and {len(package)} times by msiexec')
    with open(app_log, encoding='utf-8', errors='replace') as f:
        f.seek(log_start)
        check_refused_report(f.read(), args.new_version, 1618)
    ok(f'1618 after {took:.3f} s: the program started itself again, once, and said why once; {version} is untouched')


def check_update_no_package(args, exe, msi):
    """
    #211: a file that is no installation package (NO_PACKAGE_CODES). Asserted: Windows says so before anything is
    released, so the program refuses and starts nothing; the good package passes; the real msiexec
    refuses the file too, without our sequence in its log.
    """
    from whispernib import msi_ready, updater
    log_dir = os.path.abspath(args.log_dir)
    broken = os.path.join(updater.updates_dir(), 'WhisperNib-broken-app.msi')
    with open(broken, 'w', encoding='utf-8') as f:
        f.write('This is no installation package.\n' * 200)
    codes = msi_ready.package_error(msi), msi_ready.package_error(broken)
    print(f'MsiVerifyPackage: {codes[0]} for the package, {codes[1]} for a text file', flush=True)
    if codes[0] != 0 or codes[1] not in NO_PACKAGE_CODES:
        fail(f'expected 0 and one of {NO_PACKAGE_CODES}, not {codes}')
    sums, report = os.path.join(log_dir, 'update-broken-SHA256SUMS.txt'), os.path.join(log_dir, 'update-1620.json')
    with open(sums, 'w', encoding='utf-8') as f:
        f.write(f'{sha256(broken)}  {os.path.basename(broken)}\n')
    since = utc_now()
    app = subprocess.Popen([exe, updater.CLI_INSTALL_FLAG, broken, '--sums', sums, '--version', args.new_version,
                            '--report', report])
    try:
        code = app.wait(timeout=120)
    except subprocess.TimeoutExpired:
        app.kill()
        fail('the install step of a file that is no package did not end')
    said = read_report(report)
    print(f'app pid {app.pid} exit {code}; report {said}')
    if code != 2 or said.get('result') != 'error' or str(codes[1]) not in str(said.get('error')):
        fail(f'the program did not refuse the file with {codes[1]}: exit {code}, {said}')
    events = process_creations(since)
    print_events(f'a file that is no package, since {since}', events)
    if not any(e.pid == app.pid for e in events):
        fail('the audit did not see the app itself: it proves nothing about msiexec')
    started = [e.pid for e in events if _base(e.new) == 'msiexec.exe' and e.creator == app.pid]
    if started or any(starts_of(events, exe, app.pid)):
        fail('something was started for a file that is no package')
    if os.path.exists(updater.pending_path(updater.updates_dir())):
        fail('the refused update left its record')
    took = refused_by_msiexec(broken, os.path.join(log_dir, 'update-1620-bare.log'), *NO_PACKAGE_CODES)
    os.remove(broken)
    ok(f'a file that is no package: refused before anything was released; msiexec too, after {took} s '
       f'(None: not within {REFUSED_WAIT_S} s)')


def cmd_update_test(args):
    """
    #77, the in-app update end to end, with no network: this build's app-only MSI is installed
    (a manual install: the MSI must start nothing), then the INSTALLED program's real install
    step (`--update-from-file`, updater.cli_install_main -> install_and_exit) installs a newer
    app-only MSI of the same build from the updates folder. Asserted: the app process ended;
    it ended before msiexec's InstallValidate; no file was in use; msiexec installed the newer
    version (status 0); msiexec started the installed program again; that program reported the
    outcome (its log, and the pending file gone); no PowerShell was started. Before that, three
    updates that must fail (#211): a file that is no package (check_update_no_package), another
    installation under way (check_update_while_busy), and a failure in the second half
    (check_failed_update).
    """
    from whispernib import updater

    os.makedirs(args.log_dir, exist_ok=True)
    enable_process_audit()
    exe = installed_exe()
    # 1. a manual install of the older build: the relaunch property is unset, nothing starts.
    # Its own window: from right before msiexec to right after it (earlier steps' launches of
    # the same exe are outside it).
    manual_since = utc_now()
    old_log = os.path.join(args.log_dir, 'update-0-old.log')
    msiexec('/i', os.path.abspath(args.old_msi), log=old_log)
    manual_events = process_creations(manual_since)
    print_events(f'manual install, since {manual_since}', manual_events)
    print_relaunch_lines(old_log)
    products = installed_products()
    if len(products) != 1:
        fail(f'expected one installed product, found {products}')
    old_version = bundle_version(install_dir())
    check_manual_install(manual_events, exe)
    ok(f'installed {products[0][1]} {old_version}; the manual install started no program')
    # 2. the newer MSI in the updates folder, as a download leaves it, with its checksum
    dest = updater.updates_dir()
    os.makedirs(dest, exist_ok=True)
    msi = os.path.join(dest, os.path.basename(args.new_msi))
    shutil.copyfile(args.new_msi, msi)
    sums = os.path.join(os.path.abspath(args.log_dir), 'update-SHA256SUMS.txt')
    with open(sums, 'w', encoding='utf-8') as f:
        f.write(f'{sha256(msi)}  {os.path.basename(msi)}\n')
    report = os.path.join(os.path.abspath(args.log_dir), 'update-from-file.json')
    app_log = app_paths.app_log_path()
    check_update_no_package(args, exe, msi)
    check_update_while_busy(args, exe, msi, sums, app_log)
    check_failed_update(args, exe, msi, sums, app_log)
    log_start = os.path.getsize(app_log) if os.path.exists(app_log) else 0
    # 2b. what a NORMAL start of the installed program looks like to Qt's font loader: the
    # baseline the relaunched program's `fonts:` lines in its log are compared with
    font_report = os.path.join(os.path.abspath(args.log_dir), 'font-diag-normal.txt')
    subprocess.run([exe, '--font-diag', font_report], timeout=120)
    if os.path.exists(font_report):
        with open(font_report, encoding='utf-8', errors='replace') as f:
            print('--- font-diag, normal start ---\n' + f.read(), flush=True)
    else:
        print('--- font-diag, normal start: no report written ---', flush=True)
    # 3. the installed program's own install step
    update_since = utc_now()
    app, exited, argv = run_install_step(exe, msi, sums, args.new_version, report)
    # 4. msiexec finishes: the newer version is the installed product
    # args.new_version is numeric x.y.z (next-version), so it is also the MSI ProductVersion
    wait_for(f'product version {args.new_version}',
             lambda: [p for p in installed_products() if installed_version(p[0]) == args.new_version],
             UPDATE_TIMEOUT_S)
    msi_log = argv[argv.index('/l*v') + 1]
    text = wait_for('the final status in the msiexec log', lambda: finished_log(msi_log), UPDATE_TIMEOUT_S)
    shutil.copyfile(msi_log, os.path.join(args.log_dir, 'update-1-msiexec.log'))
    print_relaunch_lines(msi_log)
    margin = check_update_log(text, clock_of(exited))
    ok(f'msiexec reached InstallValidate {margin:.3f} s after the app had ended; no file in use; '
       'status 0')
    if bundle_version(install_dir()) != args.new_version:
        fail(f'the install dir holds {bundle_version(install_dir())}, not {args.new_version}')
    # 5. the relaunch and the process tree
    def relaunch_seen():
        return [e.pid for e in process_creations(update_since) if is_relaunch(e, exe, app.pid)]
    try:
        relaunched = wait_for('the relaunched program', relaunch_seen, 120)[-1]
    finally:
        print_events(f'update, since {update_since}', process_creations(update_since))
    try:
        events = process_creations(update_since)
        pid = check_process_tree(events, app.pid, exe)
        ok(f'msiexec started {exe} again (pid {pid}); no PowerShell anywhere in the update')
        # 6. the relaunched program reports the outcome
        expect = f"updater: previous update result 0 for '{args.new_version}'"

        def reported():
            if not os.path.exists(app_log):
                return False
            with open(app_log, encoding='utf-8', errors='replace') as f:
                f.seek(log_start)
                return expect in f.read()
        wait_for(f'"{expect}" in {app_log}', reported, UPDATE_TIMEOUT_S, step=2)
        with open(app_log, encoding='utf-8', errors='replace') as f:
            f.seek(log_start)
            relaunch_log = f.read()
        font_lines = [ln for ln in relaunch_log.splitlines() if 'fonts:' in ln]
        print('--- the relaunched program, font lines ---\n' + '\n'.join(font_lines), flush=True)
        if "fonts: loaded 'FQT Latin'" not in relaunch_log:
            fail("the relaunched program did not load the bundled font (no \"fonts: loaded 'FQT "
                 "Latin'\" line in its log)")
        ok("the relaunched program loaded the bundled font 'FQT Latin'")
        if os.path.exists(updater.pending_path(dest)):
            fail(f'{updater.pending_path(dest)} is still there after the outcome was reported')
        ok(f'the relaunched program reported the update to {args.new_version}')
    finally:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(relaunched)])
        app_log_tail(40)
    msiexec('/x', os.path.abspath(args.new_msi), log=os.path.join(args.log_dir, 'update-2-uninstall.log'))
    if installed_products():
        fail(f'still registered after uninstall: {installed_products()}')
    ok('uninstalled')


def relaunch_lines(text):
    """The lines of a verbose MSI log about the two relaunch actions: 'Doing action' / 'Skipping action
    (condition is false)', and the WWRELAUNCH property as the install saw it."""
    return [line.strip() for line in text.splitlines()
            if any(name in line for name in ('RelaunchApp', 'RelaunchAfterFailure', 'WWRELAUNCH'))]


def print_relaunch_lines(log):
    if not os.path.exists(log):
        print(f'--- {log}: not there ---')
        return
    with open(log, 'rb') as f:
        lines = relaunch_lines(decode_msi_log(f.read()))
    print(f'--- RelaunchApp in {os.path.basename(log)} ---')
    for line in lines:
        print('  ' + line[:300])


def cmd_model_file(args):
    if args.adapter:
        print(bundled_adapter_name())
        return
    print(INSTALLED_MODEL_NAME if args.staged else MODEL_NAME[args.variant])


def cmd_uninstall_test(args):
    msiexec('/x', os.path.abspath(args.msi), log=args.log)
    if installed_products():
        fail(f'still registered after uninstall: {installed_products()}')
    exe = installed_exe()
    if os.path.exists(exe):
        fail(f'{exe} still present after uninstall')
    leftovers = []
    if os.path.isdir(install_dir()):
        leftovers = [os.path.join(d, f) for d, _, fs in os.walk(install_dir()) for f in fs]
    print(f'leftover files in the install dir: {leftovers}')
    check_no_shim()
    if args.keeps_model:
        # documented in the README: uninstalling leaves the models, like settings and recordings
        check_model_kept(args.keeps_model)
        check_adapter_kept(args.keeps_model)
    ok('uninstalled')


def cmd_check_size(args):
    for path in args.files:
        size = os.path.getsize(path)
        print(f'{os.path.basename(path)}: {size} bytes ({size / GIB:.3f} GiB)')
        if size >= 2 * GIB:
            fail(f'{path} is not below 2 GiB (GitHub release asset limit)')
    ok('all below 2 GiB')


# --- release notes --------------------------------------------------------------------------

# The part of the template that only a release candidate shows, with the version it was written for.
RC_BLOCK = re.compile(r'^<!-- rc:begin (\S+) -->\n(.*?)^<!-- rc:end -->\n', re.DOTALL | re.MULTILINE)
COMMENT = re.compile(r'<!--.*?-->\n?', re.DOTALL)
FEATURES = re.compile(r'^## (\d+\.\d+\.\d+) 的新功能$', re.MULTILINE)


def render_notes(template_text, version, commit, sizes):
    """The release page for `version`. A release candidate keeps the part between the rc markers,
    a final version does not; HTML comments go; the placeholders are filled.

    A release is refused when the text was written for another version: the heading 「X.Y.Z 的新功能」
    has to name its X.Y.Z, and the rc:begin marker the exact candidate. A 0.0.<run> CI build is not
    a release: it is never refused and shows no rc part."""
    m = VERSION_RE.fullmatch(version)
    if not m:
        fail(f'version {version!r} is not x.y.z or x.y.z-rc.N')
    base, candidate = '.'.join(m.groups()[:3]), m.group(4)
    if m.groups()[:2] != ('0', '0'):
        features = FEATURES.findall(template_text)
        if features != [base]:
            fail(f'{version}: the release notes template needs one heading "## {base} 的新功能", '
                 f'it has {features}; update it before tagging')
        blocks = [block[0] for block in RC_BLOCK.findall(template_text)]
        if candidate and blocks != [version]:
            fail(f'{version}: the rc part of the release notes template is for {blocks}; '
                 'write it for this candidate before tagging')
    text = RC_BLOCK.sub(lambda block: block.group(2) if candidate else '', template_text)
    text = COMMENT.sub('', text)
    text = text.replace('@VERSION@', version).replace('@COMMIT@', commit)
    for key, value in sizes.items():
        text = text.replace(f'@SIZE_{key}@', value)
    return text


def size_text(size):
    """956172947 -> '956 MB': the unit the documents use."""
    return f'{size / 1e9:.2f} GB' if size >= 1e9 else f'{size / 1e6:.0f} MB'


def cmd_notes(args):
    with open(args.template, encoding='utf-8') as f:
        template = f.read()
    sizes = {}
    for item in args.size or []:
        key, path = item.split('=', 1)
        sizes[key] = size_text(os.path.getsize(path)) if os.path.exists(path) else '—'
    text = render_notes(template, args.version, args.commit, sizes)
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    print(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('verify-sha256')
    p.add_argument('sums')
    p.add_argument('files', nargs='+')
    p.set_defaults(func=cmd_verify_sha256)

    p = sub.add_parser('sums')
    p.add_argument('out')
    p.add_argument('files', nargs='+')
    p.set_defaults(func=cmd_sums)

    p = sub.add_parser('f16-wanted')
    p.add_argument('--version', required=True)
    p.set_defaults(func=cmd_f16_wanted)

    p = sub.add_parser('fetch-models')
    p.add_argument('--out', required=True)
    p.add_argument('--variant', default=FULL_VARIANT, choices=sorted(MODEL_NAME))
    p.add_argument('--repo', help='owner/name (default: $GITHUB_REPOSITORY)')
    p.set_defaults(func=cmd_fetch_models)

    p = sub.add_parser('stage')
    for name in ('--app', '--whispercpp', '--models', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--variant', required=True, choices=sorted(MODEL_NAME) + [APP_VARIANT])
    p.add_argument('--notices', help='THIRD_PARTY_NOTICES.txt to install under licenses\\')
    p.add_argument('--ffmpeg', help='the decode-only FFmpeg (build-ffmpeg.sh --out) to install as ffmpeg\\ (#14)')
    p.add_argument('--app-audio', required=True,
                   help='the --out of tools/app-audio/build.sh; its exe goes to app-audio\\ (#376)')
    p.set_defaults(func=cmd_stage)

    p = sub.add_parser('patch-bootloader')
    p.add_argument('src', help='the unpacked PyInstaller sdist')
    p.set_defaults(func=cmd_patch_bootloader)

    p = sub.add_parser('install-bootloader')
    p.add_argument('src', help='the unpacked PyInstaller sdist, after `waf all`')
    p.add_argument('--dest', help='the bootloader folder to copy into (default: the installed PyInstaller\'s)')
    p.set_defaults(func=cmd_install_bootloader)

    p = sub.add_parser('check-no-comctl32')
    p.add_argument('paths', nargs='+', help='PE files that must not import COMCTL32.dll (#148)')
    p.set_defaults(func=cmd_check_no_comctl32)

    p = sub.add_parser('bootloader-patch-digest')
    p.set_defaults(func=cmd_bootloader_patch_digest)

    p = sub.add_parser('keep-bootloader')
    p.add_argument('src', help='the unpacked PyInstaller sdist, after `waf all`')
    p.add_argument('out')
    p.set_defaults(func=cmd_keep_bootloader)

    p = sub.add_parser('handoff-list')
    p.add_argument('files', nargs='+')
    p.set_defaults(func=cmd_handoff_list)

    p = sub.add_parser('handoff-check')
    p.set_defaults(func=cmd_handoff_check)

    p = sub.add_parser('pack-folders')
    p.add_argument('out')
    p.add_argument('paths', nargs='+')
    p.set_defaults(func=cmd_pack_folders)

    p = sub.add_parser('unpack-folders')
    p.add_argument('tars', nargs='+')
    p.set_defaults(func=cmd_unpack_folders)

    p = sub.add_parser('check-ffmpeg')
    p.add_argument('folder')
    p.add_argument('--no-run', action='store_true',
                   help='check the files only (any OS); without it ffmpeg.exe is run (Windows)')
    p.set_defaults(func=cmd_check_ffmpeg)

    p = sub.add_parser('check-app-audio')
    p.add_argument('folder')
    p.add_argument('--version', required=True, help='the version the exe must carry')
    p.set_defaults(func=cmd_check_app_audio)

    p = sub.add_parser('decode-fixtures')
    p.add_argument('exe', help='the ffmpeg.exe to decode tests/fixtures/transcripts/ with')
    p.set_defaults(func=cmd_decode_fixtures)

    p = sub.add_parser('queue-repair-test')
    p.add_argument('library', help='the built base_library.zip')
    p.set_defaults(func=cmd_queue_repair_test)

    p = sub.add_parser('smoke-server')
    for name in ('--server', '--model', '--wav'):
        p.add_argument(name, required=True)
    p.add_argument('--log', default='logs/smoke-server.log')
    p.add_argument('--health-only', action='store_true',
                   help='stop once /health answers: the model loads, no transcription request (#12)')
    p.add_argument('--gpu', action='store_true', help='leave the GPU on (no -ng); for a software Vulkan run')
    p.set_defaults(func=cmd_smoke_server)

    p = sub.add_parser('smoke-script-server', help='a server behind a .bat ends with the engine (#573)')
    for name in ('--server', '--model'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_smoke_script_server)

    p = sub.add_parser('smoke-stream', help='one /stream take with the model and the preview adapter (#208)')
    for name in ('--server', '--model', '--adapter', '--wav'):
        p.add_argument(name, required=True)
    p.add_argument('--log', default='logs/smoke-stream.log')
    p.set_defaults(func=cmd_smoke_stream)

    p = sub.add_parser('smoke-selftest')
    for name in ('--exe', '--wav', '--report'):
        p.add_argument(name, required=True)
    p.add_argument('--variant')
    p.add_argument('--version', help='the version build-info.json must carry')
    p.add_argument('--update-token', choices=('present', 'absent'))
    p.add_argument('--model-source', choices=('configured', 'models_dir', 'bundled'),
                   help='the rule that must have found the model')
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.set_defaults(func=cmd_smoke_selftest)

    p = sub.add_parser('check-server-manifest')
    p.add_argument('path')
    p.set_defaults(func=cmd_check_server_manifest)

    p = sub.add_parser('smoke-nonascii')
    for name in ('--stage', '--wav', '--report'):
        p.add_argument(name, required=True)
    p.add_argument('--dest', default=os.path.join('build', NON_ASCII_DIR),
                   help='the folder the staged app is copied to; its name needs non-ASCII characters '
                        'and a space (default: %(default)s)')
    p.add_argument('--load-only', action='store_true',
                   help='stop once the engine is up: no transcription (#12)')
    p.set_defaults(func=cmd_smoke_nonascii)

    p = sub.add_parser('build-info')
    for name in ('--version', '--commit', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--date', help='build date YYYY-MM-DD (default: today, UTC)')
    p.set_defaults(func=cmd_build_info)

    p = sub.add_parser('notices')
    for name in ('--requirements', '--whispercpp-licence', '--whispercpp-version', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--ffmpeg-dir', help='the FFmpeg build (build-ffmpeg.sh --out): its licence, '
                                         'configure line and source (#14); required by the check')
    p.add_argument('--app-audio-licences', help='licenses/ of tools/app-audio/build.sh (#376); required by the check')
    p.set_defaults(func=cmd_notices)

    p = sub.add_parser('update-check')
    for name in ('--exe', '--report'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_update_check)

    p = sub.add_parser('close-while-starting')
    p.add_argument('--exe', required=True)
    p.set_defaults(func=cmd_close_while_starting)

    p = sub.add_parser('smoke-kill')
    for name in ('--exe', '--wav', '--report'):
        p.add_argument(name, required=True)
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.set_defaults(func=cmd_smoke_kill)

    p = sub.add_parser('next-version')
    p.add_argument('--version', required=True)
    p.set_defaults(func=cmd_next_version)

    p = sub.add_parser('restage-version')
    for name in ('--stage', '--version', '--out'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_restage_version)

    p = sub.add_parser('update-test')
    for name in ('--old-msi', '--new-msi', '--new-version', '--log-dir'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_update_test)

    p = sub.add_parser('install-test')
    for name in ('--msi', '--variant', '--log'):
        p.add_argument(name, required=True)
    p.add_argument('--wav')
    p.add_argument('--report', default='install-selftest.json')
    p.add_argument('--keeps-model', choices=sorted(MODEL_NAME),
                   help='app-only MSI over a full install: the model of this variant must still be '
                        'in the models folder, and the app must use it')
    p.add_argument('--sums',
                   help='the models release\'s SHA256SUMS.txt (what fetch-models downloaded): a full '
                        'MSI\'s installed model must have the sha256 it lists (#78)')
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.add_argument('--fresh', action='store_true',
                   help='the first install of a clean machine: the models folder must hold the '
                        'model under its new name and no legacy name (#42)')
    p.add_argument('--needs-audio', action='store_true',
                   help='the Windows Audio service was started before: the selftest must have recorded the '
                        'program itself (#376)')
    p.set_defaults(func=cmd_install_test)

    p = sub.add_parser('check-legacy-models')
    p.add_argument('--repo', help='owner/name (default: $GITHUB_REPOSITORY)')
    p.set_defaults(func=cmd_check_legacy_models)

    p = sub.add_parser('previous-upgrade-test')
    for name in ('--app-msi', '--full-msi', '--wav', '--version'):
        p.add_argument(name, required=True)
    p.add_argument('--repo', help='owner/name (default: $GITHUB_REPOSITORY)')
    p.add_argument('--log-dir', default='logs')
    p.add_argument('--report-dir', default='logs')
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.set_defaults(func=cmd_previous_upgrade_test)

    p = sub.add_parser('portable-zip')
    for name in ('--stage', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--with-model', action='store_true',
                   help='the -q8_0-portable.zip: the stage must hold the model')
    p.set_defaults(func=cmd_portable_zip)

    p = sub.add_parser('portable-name')
    p.add_argument('--version', required=True)
    p.add_argument('--with-model', action='store_true')
    p.set_defaults(func=lambda a: print(portable_zip_name(a.version, a.with_model)))

    p = sub.add_parser('smoke-portable')
    for name in ('--zip', '--wav', '--report', '--version'):
        p.add_argument(name, required=True)
    p.add_argument('--dest', default=os.path.join('build', PORTABLE_DIR),
                   help='the folder the zip is unzipped into; its name needs non-ASCII characters '
                        'and a space (default: %(default)s)')
    p.add_argument('--with-model', action='store_true',
                   help='the -q8_0-portable.zip: the model must load from the folder; without it the '
                        'program-only zip must take the selftest\'s no-model case')
    p.add_argument('--load-only', action='store_true',
                   help='stop once the engine is up: no transcription (#12)')
    p.set_defaults(func=cmd_smoke_portable)

    p = sub.add_parser('app-audio-test')
    p.set_defaults(func=cmd_app_audio_test)

    p = sub.add_parser('app-audio-close')
    p.add_argument('exe')
    p.set_defaults(func=cmd_app_audio_close)

    p = sub.add_parser('no-model-test')
    for name in ('--wav', '--report', '--variant'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_no_model_test)

    p = sub.add_parser('models-dir-test')
    for name in ('--model', '--wav', '--report', '--variant'):
        p.add_argument(name, required=True)
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.set_defaults(func=cmd_models_dir_test)

    p = sub.add_parser('model-file')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--variant', choices=sorted(MODEL_NAME))
    g.add_argument('--staged', action='store_true',
                   help="the variant-neutral name the staged package keeps its model under")
    g.add_argument('--adapter', action='store_true', help="the preview adapter's file name (#208)")
    p.set_defaults(func=cmd_model_file)

    p = sub.add_parser('uninstall-test')
    p.add_argument('--msi', required=True)
    p.add_argument('--log', required=True)
    p.add_argument('--keeps-model', choices=sorted(MODEL_NAME),
                   help='the model of this variant must still be in the models folder afterwards')
    p.set_defaults(func=cmd_uninstall_test)

    p = sub.add_parser('release-assets')
    p.add_argument('--version', required=True)
    p.add_argument('--f16', required=True, choices=('true', 'false'))
    p.add_argument('--out', default='out')
    p.set_defaults(func=cmd_release_assets)

    p = sub.add_parser('check-shim')
    p.add_argument('path')
    p.add_argument('--icon')
    p.set_defaults(func=cmd_check_shim)

    p = sub.add_parser('check-size')
    p.add_argument('files', nargs='+')
    p.set_defaults(func=cmd_check_size)

    p = sub.add_parser('notes')
    for name in ('--template', '--version', '--commit', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--size', action='append', help='KEY=path, fills @SIZE_KEY@')
    p.set_defaults(func=cmd_notes)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
