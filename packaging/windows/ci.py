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
                                     and the checksums from the models release (src/whisperwriter/models.py
                                     names them), verified, and the same bytes as the legacy
                                     release (#42)
    check-legacy-models              read-only: the legacy models release 0.2.0 reads (models-r32)
                                     still has its files, sizes and checksums (#42)
    stage                            assemble app + whisper.cpp (+ the variant's model) into one
                                     folder; --variant app is the app-only package (no ggml model)
    smoke-server                     bundled whisper-server.exe on the CPU answers jfk.wav
    smoke-selftest                   the frozen app's --selftest (config, backend, OpenCC)
    smoke-kill                       killing the app also kills its whisper-server child
    build-info                       write build-info.json (version, commit, build date)
    notices                          write THIRD_PARTY_NOTICES.txt; fail on a missing licence
    update-check                     the frozen app's updater check against the real API
    install-test                     install the MSI per-user, run it, check the variant; a full
                                     install's model must be in the models folder (rc.6 item 1),
                                     and --keeps-model: still there after the app-only MSI
    no-model-test                    the installed app-only app with no model: the no-model selftest
    models-dir-test                  the installed app finds and uses a model in a models folder
    install-test --fresh             ... and the models folder holds no legacy model name (#42)
    legacy-upgrade-test              the win-v0.2.0 full MSI, then this build's app-only and full
                                     MSIs over it: the old-name model is kept and used (#42); the
                                     rename (#44): new exe path, shim at the old path, shortcuts,
                                     data folders, GPU preferences
    release-assets                   print the files a release uploads (before SHA256SUMS.txt)
    legacy-app-copy                  copy the app MSI to its old asset name, same bytes (#44 Q6)
    check-shim PATH                  the built rename shim is a small Windows executable
    model-file --variant V           print the file name a full MSI's model gets in the models folder
    model-file --staged              print the name the staged package keeps its model under
    uninstall-test                   remove it again and check the folder is gone (--keeps-model:
                                     and the model is still in the models folder)
    sums OUT FILE...                 write SHA256SUMS.txt
    notes                            render the zh-TW release notes

Every check prints what it measured and exits non-zero on failure.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import models  # noqa: E402  (stdlib only; the models release and its files are named THERE)
from whisperwriter import app_paths  # noqa: E402  (stdlib only; the folder rule, #44 Q4)

# rc.5 item 22: the models release name and its asset list are one constant, src/whisperwriter/models.py,
# shared by this script and the app.
MODEL_NAME = {a.key: a.file for a in models.MODEL_ASSETS}
VAD_NAME = models.VAD_FILE
INSTALLED_MODEL_NAME = models.BUNDLED_FILE           # see tools/make_windows_default_config.py
APP_VARIANT = models.APP_VARIANT                     # the app-only MSI: no ggml model
FULL_VARIANT = models.FULL_VARIANT                   # the full MSI's model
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


def cmd_verify_sha256(args):
    verify_files(args.sums, args.files)


def fetch_models(out, variant=FULL_VARIANT, repo=None, runner=subprocess.run):
    """Download the models the full MSI needs from the models release (tag, file names and
    the checksums file all from src/whisperwriter/models.py) with `gh`, and verify them. Returns the paths."""
    repo = repo or os.environ.get('GITHUB_REPOSITORY')
    if not repo:
        fail('GITHUB_REPOSITORY is not set and no --repo was given')
    wanted = [MODEL_NAME[variant], VAD_NAME]
    cmd = ['gh', 'release', 'download', models.MODELS_TAG, '-R', repo, '-D', out, '--clobber',
           '-p', models.SUMS_FILE]
    for name in wanted:
        cmd += ['-p', name]
    print('$', ' '.join(cmd), flush=True)
    runner(cmd, check=True)
    paths = [os.path.join(out, name) for name in wanted]
    verify_files(os.path.join(out, models.SUMS_FILE), paths)
    check_same_bytes_as_legacy(os.path.join(out, models.SUMS_FILE))
    return paths


def legacy_name(name):
    """The name a file of the models release had in the legacy release (#42): the model's old
    name, or the same name (the VAD); None for a file it did not have."""
    for spec in models.MODEL_ASSETS:
        if spec.file == name:
            return next(iter(models.LEGACY_FILES.get(spec.key, ())), None)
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

def stage(app, whispercpp, models_src, variant, out, notices=None):
    """
    The folder the MSI installs:

        WhisperNib.exe, _internal\\             PyInstaller one-folder bundle (#44)
        whisper.cpp\\                           whisper-server.exe, ggml/whisper DLLs, CRT
        models\\ggml-whisper-turbo-zhtw.bin     the variant's model under a neutral name
                                                (NOT in the app-only package, variant 'app')
        models\\ggml-silero-v6.2.0.bin
        models\\variant.txt                     'q8_0', 'f16' or 'app'
        licenses\\                              Apache text and NOTICE of this app, the GPL-3.0 text
                                                the LGPL texts build on, whisper.cpp's MIT,
                                                THIRD_PARTY_NOTICES.txt
    """
    if variant != APP_VARIANT and variant not in MODEL_NAME:
        fail(f'unknown variant {variant!r}')
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(app, out)
    shutil.copytree(whispercpp, os.path.join(out, 'whisper.cpp'),
                    ignore=shutil.ignore_patterns('samples', 'LICENSE*'))
    mdir = os.path.join(out, 'models')
    os.makedirs(mdir)
    if variant != APP_VARIANT:
        shutil.copyfile(os.path.join(models_src, MODEL_NAME[variant]),
                        os.path.join(mdir, INSTALLED_MODEL_NAME))
    shutil.copyfile(os.path.join(models_src, VAD_NAME), os.path.join(mdir, VAD_NAME))
    with open(os.path.join(mdir, 'variant.txt'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(variant + '\n')
    ldir = os.path.join(out, 'licenses')
    os.makedirs(ldir)
    # the program's own licence (Apache-2.0 since 0.2.0-rc.8) and NOTICE, and the GPL-3.0 text
    # that the LGPL-3.0 texts of PySide6 and pynput (THIRD_PARTY_NOTICES.txt) build on
    shutil.copyfile(os.path.join(REPO, 'LICENSE'), os.path.join(ldir, 'WhisperWriter-LICENSE.txt'))
    shutil.copyfile(os.path.join(REPO, 'NOTICE'), os.path.join(ldir, 'WhisperWriter-NOTICE.txt'))
    shutil.copyfile(os.path.join(HERE, 'licenses', 'GPL-3.0.txt'), os.path.join(ldir, 'GPL-3.0.txt'))
    if notices:
        shutil.copyfile(notices, os.path.join(ldir, 'THIRD_PARTY_NOTICES.txt'))
    wlic = os.path.join(whispercpp, 'LICENSE')
    if os.path.exists(wlic):
        shutil.copyfile(wlic, os.path.join(ldir, 'whisper.cpp-LICENSE.txt'))
    for required in (APP_EXE, os.path.join('whisper.cpp', 'whisper-server.exe')):
        if not os.path.isfile(os.path.join(out, required)):
            fail(f'staged folder lacks {required}')
    total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
    ok(f'staged {variant} into {out}: {total / GIB:.2f} GiB')
    return total


def cmd_stage(args):
    stage(args.app, args.whispercpp, args.models, args.variant, args.out, args.notices)


# --- smoke tests --------------------------------------------------------------------------

def cmd_smoke_server(args):
    """Start the bundled whisper-server on the CPU and transcribe jfk.wav in English. With
    --health-only it stops once /health answers 200: the binary, its DLLs and the model load,
    without the 47 s request (#12; the one full transcription is the installed MSI's)."""
    from whisperwriter import whispercpp_backend as wcpp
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
        deadline = time.monotonic() + 300
        while True:
            if proc.poll() is not None:
                fail(f'whisper-server exited with {proc.returncode}; see {log_path}')
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                pass
            if time.monotonic() > deadline:
                fail('whisper-server not ready within 300 s')
            time.sleep(0.5)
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


def app_log_tail(n=60):
    path = os.path.join(app_paths.user_data_dir(), app_paths.LOG_FILE)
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
    ok(f"token counting: {rep['token_probe_count']} tokens, as expected")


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
        app_log_tail()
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
                                notices.python_licence_path(), REPO)
    problems += notices.hand_problems(hand)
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


def check_update_report(rep, expect_token):
    """Validate a `--update-check` report; returns a one-line summary."""
    shown = {k: v for k, v in rep.items() if k != 'log'}
    print(json.dumps(shown, ensure_ascii=False, indent=1))
    for line in rep.get('log') or []:
        print(f'  log: {line}')
    if rep.get('token') != expect_token:
        fail(f"update token {rep.get('token')!r}, expected {expect_token!r}")
    if expect_token == 'absent':
        if rep.get('enabled') or rep.get('reason') != 'update token absent':
            fail(f"updater should be disabled with 'update token absent': {rep.get('reason')!r}")
        if not any('update token absent' in line for line in rep.get('log') or []):
            fail("the log does not say 'update token absent'")
        return 'updater disabled: update token absent'
    if not rep.get('enabled'):
        fail(f"updater disabled although the token is present: {rep.get('reason')!r}")
    if rep.get('result') not in ('update available', 'up to date'):
        fail(f"update check failed: {rep.get('error')!r}")
    if rep.get('result') == 'update available':
        return (f"installed {rep.get('installed')} ({rep.get('variant')}): newer {rep.get('chosen')} "
                f"-> {rep.get('asset')} ({rep.get('size')} bytes) + {rep.get('sums_asset')}")
    return f"installed {rep.get('installed')} ({rep.get('variant')}): up to date"


def cmd_update_check(args):
    """The frozen app's --update-check: the baked token and version against the real API."""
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
    summary = check_update_report(read_report(report), args.expect_token)
    secret = os.environ.get('WW_UPDATE_TOKEN')
    if secret:
        scanned = [report, *app_paths.user_data_dir_candidates(), 'logs']
        hits = files_containing(secret, [p for p in scanned if os.path.exists(p)])
        if hits:
            fail(f'the update token appears in {hits}')
        ok('the update token appears in no report or log file')
    ok(summary)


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


def msiexec(*args, log):
    cmd = ['msiexec', *args, '/qn', '/norestart', '/l*v', os.path.abspath(log)]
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


def make_newest(variant, environ=None):
    """Touch the model of `variant` so the app picks it (the newest model of the folder wins):
    an f16 install lands next to the q8_0 model that is still there, and the selftest must be
    able to say which file it used."""
    os.utime(model_in_folder(variant, environ), None)


def legacy_model_names():
    """Every name a model had before #42, in the models folder or the install dir."""
    names = [n for spec in models.MODEL_ASSETS for n in models.LEGACY_FILES.get(spec.key, ())]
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
    bundled = os.path.join(mdir, INSTALLED_MODEL_NAME)
    if os.path.exists(bundled):
        fail(f'the {variant} install still holds {bundled}: the model belongs in the models folder')
    if variant != APP_VARIANT:
        check_model_kept(variant, environ)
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
    finally:
        remove_models_marker(marker)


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


LEGACY_VERSION = '0.2.0'           # the release whose full MSI installed the model under its old name


def legacy_msi_name(version=LEGACY_VERSION, variant=FULL_VARIANT):
    """The asset name of an older release's MSI (src/whisperwriter/updater.py msi_asset_name);
    also the name 0.1.3-0.2.1 updaters look for, hence the copy of the app MSI (#44 Q6)."""
    return f'WhisperWriter-zhTW-{version}-{variant}.msi'


def msi_name(version, variant):
    """The asset name of this build's MSI (#44 Q1; updater.renamed_msi_asset_name)."""
    return f'WhisperNib-{version}-{variant}.msi'


def release_assets(version, f16, out='out'):
    """
    Every file the release uploads, SHA256SUMS.txt excluded (it is written over these, last):
    the MSIs under the new name, the app MSI ALSO under the old name (#44 Q6: the 0.1.3-0.2.1
    updaters find a release only by `WhisperWriter-zhTW-<version>-app.msi`, so the same bytes go
    up under both names), the f16 MSI below 0.2.1 under the old name only (it exists for
    rc.4-and-earlier updaters, which know only that name), and the source zip.
    """
    # '/' on every platform: the workflow compares these with paths it spells with '/'
    names = [msi_name(version, FULL_VARIANT), msi_name(version, APP_VARIANT),
             legacy_msi_name(version, APP_VARIANT)]
    if f16:
        names.append(legacy_msi_name(version, 'f16'))
    names.append(f'whisper-nib-{version}-src.zip')
    return [f'{out}/{name}' for name in names]


def cmd_release_assets(args):
    print('\n'.join(release_assets(args.version, args.f16 == 'true', args.out)))


def legacy_app_copy(version, out='out'):
    """Copy the app MSI to its old asset name (#44 Q6) and prove the bytes are the same."""
    src = os.path.join(out, msi_name(version, APP_VARIANT))
    dst = os.path.join(out, legacy_msi_name(version, APP_VARIANT))
    shutil.copyfile(src, dst)
    if sha256(src) != sha256(dst):
        fail(f'{dst} differs from {src}')
    ok(f'{os.path.basename(dst)} = {os.path.basename(src)} (sha256 {sha256(dst)})')
    return dst


def cmd_legacy_app_copy(args):
    legacy_app_copy(args.version, args.out)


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


# The GPU preferences seeded before the upgrade (#44 Q3): the old exe and the old server have
# one, the new server already has a DIFFERENT one that must survive, the new exe has none.
GPU_PREFS_KEY = r'Software\Microsoft\DirectX\UserGpuPreferences'
GPU_HIGH = 'GpuPreference=2;'
GPU_SAVING = 'GpuPreference=1;'


def gpu_pref_paths(environ=None):
    """(old exe, old server, new exe, new server): the value names Windows keys them by."""
    server = os.path.join('whisper.cpp', 'whisper-server.exe')
    return (shim_path(environ), os.path.join(legacy_install_dir(environ), server),
            installed_exe(environ), os.path.join(install_dir(environ), server))


def seed_gpu_preferences():
    import winreg
    old_exe, old_server, new_exe, new_server = gpu_pref_paths()
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, GPU_PREFS_KEY, 0, winreg.KEY_ALL_ACCESS) as k:
        winreg.SetValueEx(k, old_exe, 0, winreg.REG_SZ, GPU_HIGH)
        winreg.SetValueEx(k, old_server, 0, winreg.REG_SZ, GPU_HIGH)
        winreg.SetValueEx(k, new_server, 0, winreg.REG_SZ, GPU_SAVING)
        try:
            winreg.DeleteValue(k, new_exe)
        except FileNotFoundError:
            pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APP_REG_KEY + r'\App', 0, winreg.KEY_ALL_ACCESS) as k:
            winreg.DeleteValue(k, 'GpuPreferencesCopied')
    except FileNotFoundError:
        pass
    ok(f'seeded GPU preferences: {old_exe}, {old_server} = {GPU_HIGH}; {new_server} = {GPU_SAVING}')


def check_gpu_preferences():
    """After the new exe ran: the old exe's value was copied to the new exe; the new server's own
    value was NOT overwritten; the old values are still there."""
    old_exe, old_server, new_exe, new_server = gpu_pref_paths()
    got = {p: read_hkcu(GPU_PREFS_KEY, p) for p in (old_exe, old_server, new_exe, new_server)}
    print(f'GPU preferences: {got}')
    want = {old_exe: GPU_HIGH, old_server: GPU_HIGH, new_exe: GPU_HIGH, new_server: GPU_SAVING}
    if got != want:
        fail(f'GPU preferences {got}, expected {want}')
    ok('GPU preference copied to the new exe; the new server kept its own; the old values stay')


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
    data folders), so the folder rule (#44 Q4/Q5) can only see what the 0.2.0 MSI and this test put
    there."""
    environ = os.environ if environ is None else environ
    for base in (environ['APPDATA'], environ['LOCALAPPDATA']):
        for name in (app_paths.NEW_APP_DIR_NAME, app_paths.LEGACY_APP_DIR_NAME):
            path = os.path.join(base, name)
            if os.path.isdir(path):
                shutil.rmtree(path)
                print(f'removed {path} (left by an earlier step of this run)')


def cmd_legacy_upgrade_test(args):
    """
    #42 and #44, what only a real Windows Installer can show: a machine that had the win-v0.2.0
    full MSI (WhisperWriter.exe in Programs\\WhisperWriter-zhTW; its model in
    %LOCALAPPDATA%\\WhisperWriter\\models under the OLD name, a permanent component) upgrades to
    this build (WhisperNib).

    1. Starts from no product and none of the app's data folders (CI runner only, see
       clean_rename_state), so every old name can only come from the 0.2.0 MSI. GPU preferences
       are seeded for the old paths.
    2. The 0.2.0 full MSI; a recording marker in %APPDATA%\\WhisperWriter (a used install).
    3. This build's app-only MSI over it (what the in-app updater runs): one product, named
       WhisperNib; WhisperNib.exe at the new path; the rename shim alone at the old path with its
       marker; the old shortcut and key gone, the new shortcut there; the old-name model kept and
       used; config in %APPDATA%\\WhisperWriter and no WhisperNib data folder created (Q4); the
       GPU preference carried over without overwriting; and starting the OLD path runs the NEW
       exe.
    4. This build's full MSI over that: the shim stays (its marker), BOTH model files are in
       %LOCALAPPDATA%\\WhisperWriter\\models (Q5: the MSI follows the app's folder rule), same
       size, and the app transcribes.
    5. Uninstall: both model files stay; shim, old folder and marker are gone.
    """
    if installed_products():
        fail(f'a product is still installed: {installed_products()}; run this after the uninstall')
    clean_rename_state()
    old_q8 = models.LEGACY_FILES[FULL_VARIANT][0]
    legacy_models = os.path.join(os.environ['LOCALAPPDATA'], app_paths.LEGACY_APP_DIR_NAME, 'models')
    new_models = os.path.join(os.environ['LOCALAPPDATA'], app_paths.NEW_APP_DIR_NAME, 'models')
    old_path = os.path.join(legacy_models, old_q8)
    new_path = os.path.join(legacy_models, MODEL_NAME[FULL_VARIANT])
    seed_gpu_preferences()
    with tempfile.TemporaryDirectory() as tmp:
        repo = args.repo or os.environ.get('GITHUB_REPOSITORY')
        if not repo:
            fail('GITHUB_REPOSITORY is not set and no --repo was given')
        name = legacy_msi_name(args.version)
        cmd = ['gh', 'release', 'download', 'win-v' + args.version, '-R', repo, '-D', tmp,
               '-p', name, '-p', models.SUMS_FILE]
        print('$', ' '.join(cmd), flush=True)
        subprocess.run(cmd, check=True)
        old_msi = os.path.join(tmp, name)
        verify_files(os.path.join(tmp, models.SUMS_FILE), [old_msi])

        msiexec('/i', old_msi, log=os.path.join(args.log_dir, 'legacy-0-old-full.log'))
        only_product(FULL_VARIANT)
        if not _is_file(old_path):
            fail(f'the {args.version} full MSI did not install {old_path}')
        if not _is_file(shim_path()) or os.path.getsize(shim_path()) <= SHIM_MAX_BYTES:
            fail(f'the {args.version} MSI did not install its WhisperWriter.exe at {shim_path()}')
        if not os.path.isfile(start_menu(LEGACY_SHORTCUT_NAME)):
            fail(f'the {args.version} MSI left no {LEGACY_SHORTCUT_NAME}')
        ok(f'the {args.version} full MSI installed {old_q8} ({os.path.getsize(old_path)} bytes), '
           f'{shim_path()} and {LEGACY_SHORTCUT_NAME}')
    old_appdata = os.path.join(os.environ['APPDATA'], app_paths.LEGACY_APP_DIR_NAME)
    os.makedirs(os.path.join(old_appdata, app_paths.RECORDINGS_DIR_NAME), exist_ok=True)
    with open(os.path.join(old_appdata, app_paths.RECORDINGS_DIR_NAME, MARKER_NAME), 'w', encoding='utf-8') as f:
        f.write('a recording of the old install; the upgrade must keep using this folder\n')
    exe = installed_exe()

    msiexec('/i', os.path.abspath(args.app_msi), log=os.path.join(args.log_dir, 'legacy-1-app.log'))
    name = only_product(APP_VARIANT)
    if not name.startswith(APP_DISPLAY_PREFIX):
        fail(f'the upgraded product is named {name!r}, not {APP_DISPLAY_PREFIX} ...')
    if not _is_file(exe):
        fail(f'{exe} missing after the upgrade')
    check_shim()
    check_shortcuts()
    if not _is_file(old_path):
        fail(f'{old_path} is gone after the app-only upgrade')
    os.utime(old_path, None)
    rep = run_selftest(exe, args.wav, os.path.join(args.report_dir, 'selftest-legacy-app.json'),
                       extra=load_only_flag(args.load_only))
    check_selftest_report(rep, expect_probe=expected_probe(), variant=APP_VARIANT,
                          model_source='models_dir', model_file=old_q8, load_only=args.load_only)
    check_runs_new_exe(rep)
    if os.path.normcase(os.path.dirname(rep.get('config_path') or '')) != os.path.normcase(old_appdata):
        fail(f"the upgraded app uses {rep.get('config_path')!r}, not a config in {old_appdata} (Q4)")
    for base in (os.environ['APPDATA'], os.environ['LOCALAPPDATA']):
        made = os.path.join(base, app_paths.NEW_APP_DIR_NAME)
        if os.path.exists(made):
            fail(f'the upgraded app created {made}: it must keep using the old folders (Q4)')
    check_gpu_preferences()
    ok(f'the app-only upgrade keeps and uses {old_q8} and the old data folders')

    rep = run_through_shim(args.wav, os.path.join(args.report_dir, 'selftest-legacy-shim.json'),
                           load_only=True)
    check_selftest_report(rep, expect_probe=expected_probe(), variant=APP_VARIANT,
                          model_source='models_dir', model_file=old_q8, load_only=True)
    check_runs_new_exe(rep)
    ok(f'starting the old path {shim_path()} runs {installed_exe()}')

    msiexec('/i', os.path.abspath(args.full_msi), log=os.path.join(args.log_dir, 'legacy-2-full.log'))
    only_product(FULL_VARIANT)
    check_shim()            # kept on a later upgrade: the marker / the old folder
    for path in (old_path, new_path):
        if not _is_file(path):
            fail(f'{path} is missing after the new full MSI went over the old model '
                 '(Q5: the full MSI must use the old models folder on an upgraded machine)')
    if os.path.exists(os.path.join(new_models, MODEL_NAME[FULL_VARIANT])):
        fail(f'the full MSI also put its model in {new_models} (Q5)')
    if os.path.getsize(old_path) != os.path.getsize(new_path):
        fail(f'{old_path} and {new_path} differ in size: not the same model')
    rep = run_selftest(exe, args.wav, os.path.join(args.report_dir, 'selftest-legacy-full.json'),
                       extra=load_only_flag(args.load_only))
    check_selftest_report(rep, expect_probe=expected_probe(), variant=FULL_VARIANT,
                          model_source='models_dir', load_only=args.load_only)
    if rep.get('model_file') not in (old_q8, MODEL_NAME[FULL_VARIANT]):
        fail(f"the model in use is {rep.get('model_file')!r}, neither name of the q8_0 model")
    ok(f"the new full MSI over the old model: both files kept in {legacy_models}, "
       f"the app uses {rep.get('model_file')}")

    msiexec('/x', os.path.abspath(args.full_msi), log=os.path.join(args.log_dir, 'legacy-3-uninstall.log'))
    if installed_products():
        fail(f'still registered after uninstall: {installed_products()}')
    for path in (old_path, new_path):
        if not _is_file(path):
            fail(f'{path} is gone after the uninstall: both are permanent')
    check_no_shim()
    ok('uninstalled; both model files stay; the shim and its marker are gone')


def _is_file(path):
    return os.path.isfile(path) and os.path.getsize(path) > 0


def cmd_model_file(args):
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
    ok('uninstalled')


def cmd_check_size(args):
    for path in args.files:
        size = os.path.getsize(path)
        print(f'{os.path.basename(path)}: {size} bytes ({size / GIB:.3f} GiB)')
        if size >= 2 * GIB:
            fail(f'{path} is not below 2 GiB (GitHub release asset limit)')
    ok('all below 2 GiB')


# --- release notes --------------------------------------------------------------------------

F16_BLOCK = re.compile(r'^<!-- f16:begin -->\n(.*?)^<!-- f16:end -->\n', re.DOTALL | re.MULTILINE)


def render_notes(template_text, version, commit, sizes):
    """The release notes: placeholders filled, and the lines between `<!-- f16:begin -->` and
    `<!-- f16:end -->` (the f16 MSI's table row, the f16 upgrade note) kept only for a version
    that has an f16 MSI (f16_wanted). The marker lines themselves never reach the notes."""
    keep = f16_wanted(version)
    text = F16_BLOCK.sub(lambda m: m.group(1) if keep else '', template_text)
    text = text.replace('@VERSION@', version).replace('@COMMIT@', commit)
    for key, value in sizes.items():
        text = text.replace(f'@SIZE_{key}@', value)
    return text


def cmd_notes(args):
    with open(args.template, encoding='utf-8') as f:
        template = f.read()
    sizes = {}
    for item in args.size or []:
        key, path = item.split('=', 1)
        sizes[key] = f'{os.path.getsize(path) / GIB:.2f} GiB' if os.path.exists(path) else '—'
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
    p.set_defaults(func=cmd_stage)

    p = sub.add_parser('smoke-server')
    for name in ('--server', '--model', '--wav'):
        p.add_argument(name, required=True)
    p.add_argument('--log', default='logs/smoke-server.log')
    p.add_argument('--health-only', action='store_true',
                   help='stop once /health answers: the model loads, no transcription request (#12)')
    p.add_argument('--gpu', action='store_true', help='leave the GPU on (no -ng); for a software Vulkan run')
    p.set_defaults(func=cmd_smoke_server)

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

    p = sub.add_parser('build-info')
    for name in ('--version', '--commit', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--date', help='build date YYYY-MM-DD (default: today, UTC)')
    p.set_defaults(func=cmd_build_info)

    p = sub.add_parser('notices')
    for name in ('--requirements', '--whispercpp-licence', '--whispercpp-version', '--out'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_notices)

    p = sub.add_parser('update-check')
    for name in ('--exe', '--report'):
        p.add_argument(name, required=True)
    p.add_argument('--expect-token', required=True, choices=('present', 'absent'))
    p.set_defaults(func=cmd_update_check)

    p = sub.add_parser('smoke-kill')
    for name in ('--exe', '--wav', '--report'):
        p.add_argument(name, required=True)
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.set_defaults(func=cmd_smoke_kill)

    p = sub.add_parser('install-test')
    for name in ('--msi', '--variant', '--log'):
        p.add_argument(name, required=True)
    p.add_argument('--wav')
    p.add_argument('--report', default='install-selftest.json')
    p.add_argument('--keeps-model', choices=sorted(MODEL_NAME),
                   help='app-only MSI over a full install: the model of this variant must still be '
                        'in the models folder, and the app must use it')
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.add_argument('--fresh', action='store_true',
                   help='the first install of a clean machine: the models folder must hold the '
                        'model under its new name and no legacy name (#42)')
    p.set_defaults(func=cmd_install_test)

    p = sub.add_parser('check-legacy-models')
    p.add_argument('--repo', help='owner/name (default: $GITHUB_REPOSITORY)')
    p.set_defaults(func=cmd_check_legacy_models)

    p = sub.add_parser('legacy-upgrade-test')
    for name in ('--app-msi', '--full-msi', '--wav'):
        p.add_argument(name, required=True)
    p.add_argument('--version', default=LEGACY_VERSION, help='the older release (win-v<version>)')
    p.add_argument('--repo', help='owner/name (default: $GITHUB_REPOSITORY)')
    p.add_argument('--log-dir', default='logs')
    p.add_argument('--report-dir', default='logs')
    p.add_argument('--load-only', action='store_true',
                   help='the installed app starts its engine and stops: no transcription (#12)')
    p.set_defaults(func=cmd_legacy_upgrade_test)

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

    p = sub.add_parser('legacy-app-copy')
    p.add_argument('--version', required=True)
    p.add_argument('--out', default='out')
    p.set_defaults(func=cmd_legacy_app_copy)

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
