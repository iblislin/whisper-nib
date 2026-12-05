#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Steps of the Windows MSI workflow (.github/workflows/windows-msi.yml), in Python rather
than PowerShell so the logic can be run and tested off Windows where possible.

Subcommands:
    verify-sha256 SUMS FILE...       check files against a sha256sum-style list
    stage                            assemble app + whisper.cpp + models into one folder
    smoke-server                     bundled whisper-server.exe on the CPU answers jfk.wav
    smoke-selftest                   the frozen app's --selftest (config, backend, OpenCC)
    smoke-kill                       killing the app also kills its whisper-server child
    build-info                       write build-info.json (version, commit, build date)
    notices                          write THIRD_PARTY_NOTICES.txt; fail on a missing licence
    update-check                     the frozen app's updater check against the real API
    install-test                     install the MSI per-user, run it, check the variant
    uninstall-test                   remove it again and check the folder is gone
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
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, 'src'))

MODEL_NAME = {
    'q8_0': 'ggml-breeze-turbo-r32-q8_0.bin',
    'f16': 'ggml-breeze-turbo-r32-f16.bin',
}
VAD_NAME = 'ggml-silero-v6.2.0.bin'
INSTALLED_MODEL_NAME = 'ggml-breeze-turbo-r32.bin'   # see tools/make_windows_default_config.py
APP_DISPLAY_PREFIX = 'WhisperWriter zh-TW'
INSTALL_DIR_NAME = 'WhisperWriter-zhTW'
GIB = 1024 ** 3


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


def cmd_verify_sha256(args):
    with open(args.sums, encoding='utf-8') as f:
        sums = parse_sums(f.read())
    if not sums:
        fail(f'{args.sums} lists no files')
    for path in args.files:
        name = os.path.basename(path)
        if name not in sums:
            fail(f'{name} is not listed in {args.sums}')
        got = sha256(path)
        if got != sums[name]:
            fail(f'{name}: sha256 {got} != {sums[name]}')
        ok(f'{name} sha256 {got} ({os.path.getsize(path)} bytes)')


def cmd_sums(args):
    lines = [f'{sha256(p)}  {os.path.basename(p)}' for p in args.files]
    with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))


# --- staging ------------------------------------------------------------------------------

def stage(app, whispercpp, models, variant, out, notices=None):
    """
    The folder the MSI installs:

        WhisperWriter.exe, _internal\\          PyInstaller one-folder bundle
        whisper.cpp\\                           whisper-server.exe, ggml/whisper DLLs, CRT
        models\\ggml-breeze-turbo-r32.bin       the variant's model under a neutral name
        models\\ggml-silero-v6.2.0.bin
        models\\variant.txt                     'q8_0' or 'f16'
        licenses\\                              GPL and Apache texts of this app,
                                                whisper.cpp's MIT, THIRD_PARTY_NOTICES.txt
    """
    if os.path.exists(out):
        shutil.rmtree(out)
    shutil.copytree(app, out)
    shutil.copytree(whispercpp, os.path.join(out, 'whisper.cpp'),
                    ignore=shutil.ignore_patterns('samples', 'LICENSE*'))
    mdir = os.path.join(out, 'models')
    os.makedirs(mdir)
    shutil.copyfile(os.path.join(models, MODEL_NAME[variant]), os.path.join(mdir, INSTALLED_MODEL_NAME))
    shutil.copyfile(os.path.join(models, VAD_NAME), os.path.join(mdir, VAD_NAME))
    with open(os.path.join(mdir, 'variant.txt'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(variant + '\n')
    ldir = os.path.join(out, 'licenses')
    os.makedirs(ldir)
    shutil.copyfile(os.path.join(REPO, 'LICENSE'), os.path.join(ldir, 'WhisperWriter-LICENSE.txt'))
    shutil.copyfile(os.path.join(REPO, 'LICENSE-APACHE'),
                    os.path.join(ldir, 'WhisperWriter-LICENSE-APACHE.txt'))
    if notices:
        shutil.copyfile(notices, os.path.join(ldir, 'THIRD_PARTY_NOTICES.txt'))
    wlic = os.path.join(whispercpp, 'LICENSE')
    if os.path.exists(wlic):
        shutil.copyfile(wlic, os.path.join(ldir, 'whisper.cpp-LICENSE.txt'))
    for required in ('WhisperWriter.exe', os.path.join('whisper.cpp', 'whisper-server.exe')):
        if not os.path.isfile(os.path.join(out, required)):
            fail(f'staged folder lacks {required}')
    total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(out) for f in fs)
    ok(f'staged {variant} into {out}: {total / GIB:.2f} GiB')
    return total


def cmd_stage(args):
    stage(args.app, args.whispercpp, args.models, args.variant, args.out, args.notices)


# --- smoke tests --------------------------------------------------------------------------

def cmd_smoke_server(args):
    """Start the bundled whisper-server on the CPU and transcribe jfk.wav in English."""
    import whispercpp_backend as wcpp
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
        t0 = time.monotonic()
        body, ctype = wcpp.encode_multipart([('response_format', 'text'), ('language', 'en'),
                                             ('temperature', '0.0')], wav)
        req = urllib.request.Request(f'http://127.0.0.1:{port}/inference', data=body,
                                     headers={'Content-Type': ctype}, method='POST')
        with urllib.request.urlopen(req, timeout=900) as r:
            text = r.read().decode('utf-8', 'replace').strip()
        print(f'transcript ({time.monotonic() - t0:.1f} s): {text}')
        if 'country' not in text.lower():
            fail('jfk.wav transcript lacks "country"')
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
    path = os.path.join(os.environ.get('APPDATA', ''), 'WhisperWriter', 'whisperwriter.log')
    if os.path.exists(path):
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()[-n:]
        print(f'--- tail of {path} ---')
        print('\n'.join(lines))


def read_report(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def check_selftest_report(rep, expect_probe=None, variant=None, version=None, update_token=None):
    print(json.dumps({k: v for k, v in rep.items() if k not in ('raw_text', 'post_text')},
                     ensure_ascii=False, indent=1))
    print(f"raw_text: {rep.get('raw_text')!r}")
    if rep.get('status') != 0:
        fail(f"selftest status {rep.get('status')}: {rep.get('error')}")
    if rep.get('backend') != 'whispercpp' or rep.get('use_api'):
        fail('selftest did not run the whisper.cpp backend')
    if not rep.get('post_chars'):
        fail('empty transcription')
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
    ok(f"selftest: {rep['post_chars']} chars, load {rep['load_s']} s, transcribe {rep['transcribe_s']} s")


def run_selftest(exe, wav, report, extra=(), timeout=900):
    report = os.path.abspath(report)
    os.makedirs(os.path.dirname(report), exist_ok=True)
    if os.path.exists(report):
        os.remove(report)
    cmd = [os.path.abspath(exe), '--selftest', os.path.abspath(wav), '--report', report, '--no-gpu', *extra]
    print('$', ' '.join(cmd), flush=True)
    r = subprocess.run(cmd, timeout=timeout)
    print(f'exit code {r.returncode}')
    if not os.path.exists(report):
        app_log_tail()
        fail('no selftest report written')
    return read_report(report)


def expected_probe():
    with open(os.path.join(HERE, 'smoke-expect.json'), encoding='utf-8') as f:
        return json.load(f)['opencc_probe']


def cmd_smoke_selftest(args):
    rep = run_selftest(args.exe, args.wav, args.report)
    app_log_tail(25)
    check_selftest_report(rep, expect_probe=expected_probe(), variant=args.variant,
                          version=args.version, update_token=args.update_token)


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
           '--no-gpu', '--hold', '600']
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
        scanned = [report, os.path.join(os.environ.get('APPDATA', ''), 'WhisperWriter'), 'logs']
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


def install_dir():
    return os.path.join(os.environ['LOCALAPPDATA'], 'Programs', INSTALL_DIR_NAME)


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


def cmd_install_test(args):
    msiexec('/i', os.path.abspath(args.msi), log=args.log)
    products = installed_products()
    print(f'installed products: {products}')
    if len(products) != 1:
        fail(f'expected exactly one installed WhisperWriter zh-TW product, found {len(products)}')
    if f'({args.variant})' not in products[0][1]:
        fail(f'installed product is {products[0][1]!r}, not the {args.variant} one')
    exe = os.path.join(install_dir(), 'WhisperWriter.exe')
    if not os.path.isfile(exe):
        fail(f'{exe} missing after install')
    with open(os.path.join(install_dir(), 'models', 'variant.txt'), encoding='utf-8') as f:
        if f.read().strip() != args.variant:
            fail('models/variant.txt does not match')
    shortcut = os.path.join(os.environ['APPDATA'], 'Microsoft', 'Windows', 'Start Menu', 'Programs',
                            'WhisperWriter zh-TW.lnk')
    if not os.path.isfile(shortcut):
        fail(f'no Start-menu shortcut at {shortcut}')
    ok(f'installed {products[0][1]} to {install_dir()} with a Start-menu shortcut')
    if args.wav:
        rep = run_selftest(exe, args.wav, args.report)
        check_selftest_report(rep, expect_probe=expected_probe(), variant=args.variant)


def cmd_uninstall_test(args):
    msiexec('/x', os.path.abspath(args.msi), log=args.log)
    if installed_products():
        fail(f'still registered after uninstall: {installed_products()}')
    exe = os.path.join(install_dir(), 'WhisperWriter.exe')
    if os.path.exists(exe):
        fail(f'{exe} still present after uninstall')
    leftovers = []
    if os.path.isdir(install_dir()):
        leftovers = [os.path.join(d, f) for d, _, fs in os.walk(install_dir()) for f in fs]
    print(f'leftover files in the install dir: {leftovers}')
    ok('uninstalled')


def cmd_check_size(args):
    for path in args.files:
        size = os.path.getsize(path)
        print(f'{os.path.basename(path)}: {size} bytes ({size / GIB:.3f} GiB)')
        if size >= 2 * GIB:
            fail(f'{path} is not below 2 GiB (GitHub release asset limit)')
    ok('all below 2 GiB')


# --- release notes --------------------------------------------------------------------------

def render_notes(template_text, version, commit, sizes):
    text = template_text.replace('@VERSION@', version).replace('@COMMIT@', commit)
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

    p = sub.add_parser('stage')
    for name in ('--app', '--whispercpp', '--models', '--out'):
        p.add_argument(name, required=True)
    p.add_argument('--variant', required=True, choices=sorted(MODEL_NAME))
    p.add_argument('--notices', help='THIRD_PARTY_NOTICES.txt to install under licenses\\')
    p.set_defaults(func=cmd_stage)

    p = sub.add_parser('smoke-server')
    for name in ('--server', '--model', '--wav'):
        p.add_argument(name, required=True)
    p.add_argument('--log', default='logs/smoke-server.log')
    p.add_argument('--gpu', action='store_true', help='leave the GPU on (no -ng); for a software Vulkan run')
    p.set_defaults(func=cmd_smoke_server)

    p = sub.add_parser('smoke-selftest')
    for name in ('--exe', '--wav', '--report'):
        p.add_argument(name, required=True)
    p.add_argument('--variant')
    p.add_argument('--version', help='the version build-info.json must carry')
    p.add_argument('--update-token', choices=('present', 'absent'))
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
    p.set_defaults(func=cmd_smoke_kill)

    p = sub.add_parser('install-test')
    for name in ('--msi', '--variant', '--log'):
        p.add_argument(name, required=True)
    p.add_argument('--wav')
    p.add_argument('--report', default='install-selftest.json')
    p.set_defaults(func=cmd_install_test)

    p = sub.add_parser('uninstall-test')
    p.add_argument('--msi', required=True)
    p.add_argument('--log', required=True)
    p.set_defaults(func=cmd_uninstall_test)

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
