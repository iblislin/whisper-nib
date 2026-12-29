# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless self-test: config -> local backend -> transcription -> post-processing, no GUI.

    WhisperNib.exe --selftest <wav> [--report <json>] [--no-gpu] [--load-only] [--transcript <file>]
                   [--hold <seconds>]

Used by the Windows MSI workflow, whose runners have no GPU and no user at the keyboard,
to prove that the frozen app finds its config, starts the bundled whisper-server, gets
text back and post-processes it with the bundled OpenCC. It loads the real user config
(seeded from the bundled default on first run), so it exercises exactly what a first
launch would, minus the windows.

Prints the character counts (not the text) and writes a JSON report with the details,
because a windowed executable may have no usable stdout. --hold keeps the backend up
after the report is written, so CI can kill this process and check that the
whisper-server child dies with it (the Job Object in win_job.py).

--load-only (CI, #12) stops after the engine is up, with no transcription. whisper.cpp's encoder
always runs a fixed 30 s window, so a request costs the same on a 1 s clip as on an 11 s one
(measured on the windows-2022 runner: 46 s for 1 s of silence, 49 s for jfk.wav); skipping the
requests is the only way to make a smoke step cheap. The engine's start-up prompt-token count used
to be such a request and the run cleared the hotwords to avoid it; since #49 the count is computed
from the model file (whispercpp_tokens), so the configured hotwords stay and the run exercises that
path. The report carries `prompt_tokens` and `prompt_source` ('local', or 'server probe' when the
model file could not be read, which CI treats as a failure). It says `load_only: true` and CI keeps
ONE step that runs without it.

Exit status: 0 on success, 1 if the transcription came back empty, 2 on an error.

No model is a case of its own (rc.5 item 22): an app-only install has no ggml model until the
user downloads one, which is a normal state. When the local whisper.cpp engine has no model
(models.resolve_model finds none), the run does not read the wav or start a server; it checks
that the engine really is not started, that no whisper-server child exists, that API mode is
not counted as missing a model, and that the notice text is there, and passes. The report says
`no_model: true`; CI runs this on the installed app-only MSI. With a model the report names the
rule that found it (`model_source`: configured, models_dir or bundled).
"""
import argparse
import json
import os
import sys
import time
import traceback

# Fixed Simplified-Chinese input for the post-processing check: it covers plain s2tw
# conversion and opencc_keep shielding (文件 and 參數 are on the shipped keep list), so the
# expected output is the same for the OpenCC CLI and the PyPI package. CI compares the
# result with the value tests/test_windows_default_config.py pins.
OPENCC_PROBE = '我们用软件通过网络发送这个文件的参数'
# rc.6 item 5: counted with the bundled Whisper tokenizer; the expected number is
# packaging/windows/smoke-expect.json's token_probe_count (tests/test_bundled_tokenizer.py).
TOKEN_PROBE = 'Claude Code, glab snippet, MCP'


def _read_wav(path):
    from whispernib import audio_clip
    return audio_clip.read_model(path)


def _variant():
    try:
        from whispernib import app_paths
        with open(os.path.join(app_paths.install_dir(), 'models', 'variant.txt'), encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return None


def dependency_versions():
    """Versions of the compiled packages the frozen app must carry (the config models need
    pydantic-core); importing them here is the check that the bundle really has them."""
    import pydantic
    import pydantic_core
    return {'pydantic': pydantic.VERSION, 'pydantic_core': pydantic_core.__version__}


def check_resources(snapshot, server_pid, platform=None):
    """(summary, problems) of a resources.Snapshot taken while the backend is up.

    The checks of rc.5 item 21: the memory of the app pid plus its children is > 0, the
    whisper-server child is among them, and -- on Windows -- the PDH query opened and
    collected without error. A machine with no WDDM GPU may report no GPU instance at all
    (`unused`) or no GPU counter object (`pdh_no_counters`); both are fine, the window
    renders them in words. Off Windows the GPU reading is reported, not judged."""
    platform = platform or sys.platform
    problems = []
    ram, gpu = snapshot.ram, snapshot.gpu
    summary = {'gpu_state': gpu.state, 'gpu_reason': gpu.reason, 'gpu_instances': gpu.instances,
               'gpu_instances_total': gpu.instances_total, 'gpu_source': gpu.source}
    if ram is None or ram.total <= 0:
        why = snapshot.ram_reason or '0 bytes'
        problems.append(f'memory of the app and its children not measured ({why})')
        summary.update(ram_bytes=0, ram_pids=[], server_counted=None)
    else:
        summary.update(ram_bytes=ram.total, ram_pids=list(ram.pids), server_counted=None)
        if server_pid is not None:
            summary['server_counted'] = server_pid in ram.pids
            if not summary['server_counted']:
                problems.append(f'whisper-server (pid {server_pid}) not counted in {list(ram.pids)}')
    if platform == 'win32' and gpu.state == 'unavailable' and gpu.reason != 'pdh_no_counters':
        problems.append(f'PDH GPU query failed: {gpu.reason} {gpu.detail}'.strip())
    return summary, problems


def resources_line(summary):
    """One printed line for the CI log: sizes and counts, never text."""
    mb = round(summary['ram_bytes'] / 2 ** 20)
    server = {True: ', server counted', False: ', server NOT counted', None: ''}[summary['server_counted']]
    gpu = {'ok': f"GPU {summary['gpu_instances']} instance(s)", 'unused': 'GPU unused',
           'unavailable': f"GPU unavailable ({summary['gpu_reason']})"}[summary['gpu_state']]
    return (f"selftest: resources: {mb} MB over {len(summary['ram_pids'])} processes{server}; "
            f"{gpu}, {summary['gpu_instances_total']} instance(s) on the machine")


def model_state(options):
    """(source, file name, missing) of the whisper.cpp model for these model_options: source is
    the rule models.resolve_model used ('configured' / 'models_dir' / 'bundled'), None with
    no model, and (None, None, False) when this run needs none (API mode, another backend)."""
    from whispernib import models
    options = options or {}
    if options.get('use_api') or (options.get('local') or {}).get('backend') != 'whispercpp':
        return None, None, False
    choice = models.resolve_model(models.configured_model_path(options))
    name = os.path.basename(choice.path) if choice.path else None
    return choice.source, name, choice.path is None


def server_children():
    """Names of the whisper-server processes among this process's children (none expected
    when no model is loaded)."""
    try:
        import psutil
        return [c.name() for c in psutil.Process().children(recursive=True)
                if 'whisper-server' in c.name().lower()]
    except Exception:       # a process vanishing mid-walk, psutil missing: nothing to report
        return []


def add_chime(report):
    """rc.6 item 14: the completion chime must be found in the bundle (a path from the assets
    dir, not the working directory); CI fails a build whose selftest says it was not."""
    from whispernib import audio_player
    info = audio_player.chime_info()
    report['chime_file'] = info['file']
    report['chime_found'] = info['found']
    report['chime_seconds'] = info['seconds']
    print(f'selftest: completion chime {"found" if info["found"] else "NOT FOUND"}: {info["file"]}',
          flush=True)


def fomantic_files():
    """#16 Task A1: how many data files of each kind fomantic-qt finds next to its modules, or
    {'error': ...} when the package cannot be imported. In the frozen app the package lives in
    _internal/fomantic_qt; a freezer that collected only the .py files finds none of these."""
    try:
        import fomantic_qt
        from fomantic_qt import fonts
    except ImportError as e:
        return {'error': str(e)}
    from pathlib import Path
    root = Path(fomantic_qt.__file__).resolve().parent
    return {'fonts': len(list(Path(fonts.FONT_DIR).glob('*.ttf'))),
            # .woff up to 0.25.0, which Qt on Windows does not load (#483)
            'checkbox_font': any((root / 'assets' / 'fonts' / 'fomantic').glob('Checkbox.*')),
            'divider_image': (root / 'assets' / 'images' / 'fomantic' / 'divider-horizontal.png').is_file(),
            'icons': len(list((root / 'icons' / 'phosphor').rglob('*.svg'))),
            'noto_flags': len(list((root / 'noto' / 'flags').glob('*.png')))}


def add_fomantic(report):
    """Put `fomantic_files()` in the report; CI fails a build whose bundle lacks a kind."""
    report['fomantic_qt'] = fomantic_files()
    print(f'selftest: fomantic-qt data files: {report["fomantic_qt"]}', flush=True)


def add_fonts(report, platform=None):
    """#483: every font file of the program and a painted tick, on the real platform of Windows, in a process of
    its own (font_check.py): a fault there ends that process and not this report. None on another system,
    where a self-test may have no screen. CI fails a font that does not load (ci.check_fonts)."""
    from whispernib import font_check
    report['fonts'] = font_check.run() if (platform or sys.platform) == 'win32' else None
    print(f'selftest: fonts and ticks: {report["fonts"]}', flush=True)


SKILL_PROBE_VERSION = '0.0.0'       # what the probe export stamps: a release's shape, never the app's


def skill_export_probe(skill=None):
    """#126: write the server setup skill's zip as the button does, to a temporary folder, with an
    explicit release version. The app's own version is None on a dev build, which skips the stamp
    (and with it the front matter check): the reason a CRLF skill went unnoticed. Returns
    {'ok', 'error' ('Type: message' or None), 'entries', 'cr' (text entries holding a CR byte),
    'stamped' (SKILL.md carries SKILL_PROBE_VERSION)}; never raises. `skill`: another skill than
    the server one (#68: skill_export.TRAINING)."""
    import tempfile
    import zipfile
    from whispernib import skill_export
    skill = skill or skill_export.SERVER
    result = {'ok': False, 'error': None, 'entries': 0, 'cr': 0, 'stamped': False}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, 'skill.zip')
            skill_export.write_zip(dest, SKILL_PROBE_VERSION, **skill_export.skill_kw(skill))
            with zipfile.ZipFile(dest) as z:
                entries = {info.filename: z.read(info) for info in z.infolist()}
        prefix = skill.name + '/'
        result['entries'] = len(entries)
        result['cr'] = sum(1 for name, data in entries.items()
                           if skill_export.is_text(name) and b'\r' in data)
        skill_md = entries.get(prefix + 'SKILL.md', b'').decode('utf-8', 'replace')
        result['stamped'] = f'whispernib-version: "{SKILL_PROBE_VERSION}"' in skill_md
        result['ok'] = True
    except Exception as e:
        result['error'] = f'{type(e).__name__}: {e}'
    return result


def add_skill(report):
    """#67: how many files of the server setup skill the app finds where it reads them
    (`<bundle>/server/skill/whisper-server-setup`). A build whose spec forgot the skill finds 0
    and the button saves an empty zip; CI compares the count with the repository's
    (ci.check_skill). #126: and whether a real export of it works (`skill_export_probe`)."""
    from whispernib import skill_export
    try:
        report['skill_files'] = len(skill_export.skill_files()) if os.path.isdir(
            skill_export.skill_dir()) else 0
    except OSError:
        report['skill_files'] = 0
    print(f'selftest: server setup skill files: {report["skill_files"]}', flush=True)
    probe = skill_export_probe()
    report['skill_export_ok'] = probe['ok']
    report['skill_export_error'] = probe['error']
    report['skill_export_entries'] = probe['entries']
    report['skill_export_cr'] = probe['cr']
    report['skill_export_stamped'] = probe['stamped']
    print(f'selftest: server setup skill export: ok={probe["ok"]} entries={probe["entries"]} '
          f'cr_entries={probe["cr"]} stamped={probe["stamped"]} error={probe["error"]}', flush=True)
    # #68: the personal model training skill of the 修正 page, the same two checks
    training = skill_export.TRAINING
    try:
        report['training_skill_files'] = len(skill_export.skill_files(skill=training)) \
            if os.path.isdir(skill_export.skill_dir(training)) else 0
    except OSError:
        report['training_skill_files'] = 0
    probe = skill_export_probe(training)
    for key in ('ok', 'error', 'entries', 'cr', 'stamped'):
        report[f'training_skill_export_{key}'] = probe[key]
    print(f'selftest: training skill files: {report["training_skill_files"]}; export: '
          f'ok={probe["ok"]} entries={probe["entries"]} cr_entries={probe["cr"]} '
          f'stamped={probe["stamped"]} error={probe["error"]}', flush=True)


KEYRING_PROBE_SERVICE = 'WhisperNib-selftest'     # not the service of the user's own keys
KEYRING_PROBE_USER = 'probe'
KEYRING_PROBE_TIMEOUT_S = 10.0


def keyring_roundtrip():
    """Set, get, compare and delete a throwaway entry through `keyring` itself: True when the
    value came back unchanged, False for anything else (a `fail` backend, a locked store, a
    different value, no answer within KEYRING_PROBE_TIMEOUT_S). The value is random and is never
    printed or returned."""
    import secrets
    import threading
    import keyring
    value = secrets.token_urlsafe(24)
    box = {}

    def run():
        try:
            keyring.set_password(KEYRING_PROBE_SERVICE, KEYRING_PROBE_USER, value)
            try:
                box['same'] = (keyring.get_password(KEYRING_PROBE_SERVICE, KEYRING_PROBE_USER)
                               == value)
            finally:
                keyring.delete_password(KEYRING_PROBE_SERVICE, KEYRING_PROBE_USER)
        except Exception:         # the verdict is False; the reason is not worth a secret's risk
            box.setdefault('same', False)

    thread = threading.Thread(target=run, name='selftest-keyring', daemon=True)
    thread.start()
    thread.join(KEYRING_PROBE_TIMEOUT_S)
    return bool(box.get('same')) and not thread.is_alive()


def add_keyring(report):
    """#48 P1: which backend `keyring` picked in this process (the class name of
    `keyring.get_keyring()`) and whether a probe entry survives a round trip. A freezer that left
    keyring's entry-point metadata out gets the `fail` backend and NO error, and credentials.py
    then keeps the key in a 0600 file: CI compares both values with smoke-expect.json."""
    try:
        import keyring
        report['keyring_backend'] = type(keyring.get_keyring()).__name__
    except Exception as e:        # keyring itself missing from the bundle
        report['keyring_backend'] = f'unavailable ({type(e).__name__})'
        report['keyring_roundtrip'] = False
    else:
        report['keyring_roundtrip'] = keyring_roundtrip()
    print(f'selftest: keyring backend {report["keyring_backend"]}, '
          f'round trip {report["keyring_roundtrip"]}', flush=True)


def add_accessibility(report):
    """#85: the backend of the exact replacement (UI Automation, through comtypes) comes up in the
    frozen app, and nothing was generated for it: `comtypes.client` would write modules into
    `_internal/comtypes/gen`, inside the install folder. Names no window and reads no text. CI fails
    a build whose backend does not start or that generated something (ci.check_accessibility)."""
    from whispernib import app_paths
    from whispernib.accessibility.replacer import Replacer
    replacer = Replacer()
    try:
        starts = replacer.starts()
    finally:
        replacer.close()
    generated = sorted(m for m in ('comtypes.client', 'comtypes.gen') if m in sys.modules)
    if app_paths.is_frozen() and os.path.exists(os.path.join(app_paths.bundle_dir(), 'comtypes')):
        generated.append('_internal/comtypes')      # the package itself is inside the executable
    report['accessibility'] = {'starts': starts, 'generated': generated}
    print(f'selftest: accessibility backend starts: {starts}, generated: {generated}', flush=True)


def packed_model_problems():
    """#274: what is wrong when a few KB are packed and unpacked with packed_model, as lines: a bundle
    without `compression.zstd`, its C part `_zstd` or numpy would download every model in the plain,
    larger form and say so only in the log."""
    try:
        from whispernib import packed_model
        plain = bytes(range(256)) * 32
        head = packed_model.Head('selftest', len(plain), '0' * 64)
        chunk = packed_model.encode_chunk(plain, 2, 2)
        reader = packed_model.Reader(head.name, head.size)
        back = b''.join(reader.feed(packed_model.encode_head(head) + chunk))
        reader.finish()
        if len(chunk) >= len(plain) or back != plain:
            return [f'packed models: {len(plain)} bytes gave {len(chunk)} and came back as {len(back)}']
    except Exception as e:      # a missing module above all; the report names whatever it is
        return [f'packed models cannot be read: {type(e).__name__}: {e}']
    return []


def add_packed_model(report):
    """Put `packed_model_problems()` in the report; any makes the selftest fail (main), and CI fails
    a report that does not say (ci.check_packed_model)."""
    report['packed_model_problems'] = packed_model_problems()
    print(f'selftest: packed models: {"; ".join(report["packed_model_problems"]) or "ok"}', flush=True)


def add_dictionary(report):
    """#373, #275: the SHA-256 of the pronunciation dictionary and of the language model of the list of
    candidates that this build carries, None without one; CI compares them with the repository's file and
    with the pin. A build without the first would download CC-CEDICT on the user's computer, one without the
    second would order the list worse, and nobody would see why."""
    import hashlib
    from whispernib import homophone_candidates as hc
    for key, path in (('dictionary', hc.shipped_lexicon_path()), ('candidate_model', hc.model_path())):
        try:
            with open(path, 'rb') as f:
                report[key] = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            report[key] = None
        print(f'selftest: {key}: {report[key]}', flush=True)


def add_library_held(report):
    """#130: whether this process keeps base_library.zip open. It must not: Windows Installer can
    then replace it only at a restart (install_files.py). Called after add_keyring, which
    asks for entry points, one of the things that can open it. None where it cannot be told (not frozen, not Windows)."""
    from whispernib import app_paths
    from whispernib import install_files
    report['library_held'] = None
    if app_paths.is_frozen() and sys.platform == 'win32':
        library = os.path.join(app_paths.bundle_dir(), install_files.LIBRARY)
        exe_users = install_files.programs_using([sys.executable])
        if os.getpid() in exe_users:          # the control: the instrument does see this process
            report['library_held'] = os.getpid() in install_files.programs_using([library])
    print(f'selftest: {install_files.LIBRARY} held open: {report["library_held"]}', flush=True)


def add_files_held(report):
    """#533: the files of the install folder that this process holds so that nobody can move them, with the two
    that the list of candidates maps in use. There must be none. None where it cannot be told (not frozen, not
    Windows, or the control was not seen: a file that is opened with Python's own `open`)."""
    from whispernib import app_paths, install_files
    from whispernib import homophone_candidates as hc
    report['files_held'] = None
    if app_paths.is_frozen() and sys.platform == 'win32':
        folder = os.path.dirname(sys.executable)
        control = os.path.normcase(os.path.join(app_paths.bundle_dir(), install_files.LIBRARY))
        in_use = []
        try:
            in_use = [hc.open_lexicon(hc.shipped_lexicon_path()), hc.load_ranker(hc.model_path())]
            with open(control, 'rb'):
                seen = control in map(os.path.normcase, install_files.held_files(folder))
            if seen:
                report['files_held'] = sorted(os.path.relpath(path, folder)
                                              for path in install_files.held_files(folder))
        except OSError as error:
            print(f'selftest: the files of the list of candidates: {type(error).__name__}', flush=True)
        for one in in_use:
            getattr(one, 'model', one).close()
    print(f'selftest: files held that nobody can move: {report["files_held"]}', flush=True)


APP_AUDIO_RECORDS_S = 1.0
APP_AUDIO_WAIT_S = 20.0


def app_audio_probe():
    """#376: what the helper that records the sound of one program says: {'version', 'probe', 'error'}, asked as
    the program asks it. `probe` is its JSON line: whether this Windows can do it, or why not. A Windows Audio
    service that does not run is such an answer. Never raises."""
    from whispernib.app_capture import windows
    from whispernib.transcripts.live_session import CaptureUnavailable
    result = {'version': None, 'probe': None, 'error': None}
    try:
        result['version'] = windows.ask('--version').removeprefix('app-audio-helper ')
        result['probe'] = windows.probe()
    except CaptureUnavailable as e:
        result['error'] = e.code
    return result


def app_audio_recording():
    """This very process recorded for a second, the way the 「逐字稿」 page records a program: silence, but the
    whole way through Windows, the pipes and the threads. {'seconds', 'format' (rate, channels), 'events',
    'in_job', 'ended'}; `in_job`: Windows says that the helper is in the program's job object; `ended`: none is
    left after the stop."""
    from whispernib import win_job
    from whispernib.app_capture import windows
    from whispernib.transcripts.live_session import CaptureEvents
    blocks, events = [], []         # events: (kind, detail)
    capture = windows.WindowsCapture()
    capture.start((os.getpid(), None), blocks.append, lambda kind, detail=None: events.append((kind, detail)))
    process, wanted = capture.process(), APP_AUDIO_RECORDS_S * windows.BYTES_PER_S
    end = time.monotonic() + APP_AUDIO_WAIT_S
    while (sum(map(len, blocks)) < wanted and time.monotonic() < end
           and all(kind == CaptureEvents.STARTED for kind, _detail in events)):     # (another one is the end)
        time.sleep(0.05)
    in_job = process is not None and win_job.in_app_job(process)
    capture.stop()
    sound_format = next((list(detail) for kind, detail in events if kind == CaptureEvents.STARTED), None)
    return {'seconds': round(sum(map(len, blocks)) / windows.BYTES_PER_S, 2), 'format': sound_format,
            'events': [kind for kind, _detail in events], 'in_job': in_job,
            'ended': process is not None and process.poll() is not None}


def add_app_audio(report):
    """The answers of the helper beside the program, None where there is none (from source, on Linux), and with
    a running audio service a recording. It is asked whether the function is shown or not: the file is in every
    Windows package (ci.check_app_audio)."""
    from whispernib import app_capture
    found = report['app_audio'] = app_audio_probe() if os.path.isfile(app_capture.helper_path()) else None
    if found is not None:
        can = (found['probe'] or {}).get('supported') is True
        found['recording'] = app_audio_recording() if can else None
    print(f'selftest: app-audio helper: {found}', flush=True)


def add_tokenizer(report):
    """rc.6 item 5: the prompt-token counters work in the frozen app. Count a known string with
    the tokenizer the app would use (the bundled assets/whisper-tokenizer.json) and report the
    number, or the reason there is none; CI compares it with packaging/windows/smoke-expect.json.
    `token_probe_table`: whether it counted with the table (#381), which says nothing by itself when it
    cannot be used."""
    from whispernib import prompt_budget
    report['token_probe'] = TOKEN_PROBE
    report['token_probe_count'] = None
    report['token_probe_reason'] = None
    report['token_probe_table'] = False
    try:
        tokenizer = prompt_budget.tokenizer_for(None, None)
        report['token_probe_count'] = prompt_budget.count_tokens(TOKEN_PROBE, tokenizer)
        report['token_probe_table'] = getattr(tokenizer, 'with_table', False)
    except prompt_budget.TokenizerUnavailable as e:
        report['token_probe_reason'] = e.reason
    print(f'selftest: token counting: {report["token_probe_count"]} tokens for the probe'
          + (f' ({report["token_probe_reason"]})' if report['token_probe_reason'] else ''),
          flush=True)


TRANSCRIPT_LIMIT_S = 300.0


def libraries_of(program, environ=None, prefixes=('libav', 'libsw')):
    """(those beside `program`, the others): where the loader of Linux finds its libraries whose names begin with
    one of `prefixes`, in `environ`. Asked of the loader; the program itself does not run."""
    import subprocess
    environ = dict(os.environ if environ is None else environ, LD_TRACE_LOADED_OBJECTS='1')
    said = subprocess.run([program], env=environ, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=60).stdout
    folder, own, other = os.path.dirname(os.path.realpath(program)), [], []
    for line in said.splitlines():
        name, _arrow, found = line.strip().partition(' => ')
        if name.startswith(prefixes):
            path = found.rpartition(' (')[0] or f'{name}: {found}'      # `not found` has no address behind it
            (own if os.path.dirname(os.path.realpath(path)) == folder else other).append(path)
    return own, other


def add_transcript(report, path, model):
    """--transcript (#509): the file `path` made into a transcript the way 「逐字稿」 does it, from the search for
    FFmpeg to the end of the job. `ffmpeg`: 'bundled', or the path of another one, or None; on Linux also whose
    libraries it takes. CI's clean systems have no FFmpeg, so the bundled one has to be found and to work there."""
    from types import SimpleNamespace
    from whispernib import app_paths
    from whispernib.transcripts import job, media
    ffmpeg, found = media.ffmpeg_path(), {}
    bundled = ffmpeg is not None and app_paths.is_frozen() and os.path.realpath(ffmpeg).startswith(
        os.path.realpath(app_paths.install_dir()) + os.sep)
    found['ffmpeg'] = 'bundled' if bundled else ffmpeg
    if ffmpeg is not None and sys.platform.startswith('linux'):
        own, found['other_libraries'] = libraries_of(ffmpeg, media.ffmpeg_environment(ffmpeg))
        found['own_libraries'] = len(own)
    texts, until = [], time.monotonic() + TRANSCRIPT_LIMIT_S

    def finished(status, error):
        found.update(status=status, error=None if error is None else str(error))
    heard = {'cues': lambda cues, _until_s: texts.extend(cue.text for cue in cues), 'finished': finished}
    events = SimpleNamespace(**{name: SimpleNamespace(emit=heard.get(name, lambda *_: None)) for name in (
        'phase', 'progress', 'waiting', 'engineChanged', 'cues', 'finished')})
    job.run_job(path, ffmpeg=ffmpeg, engine=lambda: model, unavailable=lambda: None, events=events,
                cancelled=lambda: time.monotonic() > until, log=lambda _line: None)
    found['text'] = ' '.join(texts)
    report['transcript'] = found
    print(f'selftest: transcript of a file: ffmpeg {found["ffmpeg"]}, {found["status"]}, '
          f'{len(found["text"])} chars, error {found["error"]}', flush=True)


def run_no_model(report, options):
    """The no-model case: nothing is started, and the report proves it."""
    from whispernib import models
    from whispernib import resources
    from whispernib import transcription
    engine = transcription.create_local_model()
    children = server_children()
    report.update(no_model=True, engine_started=engine is not None,
                  missing_local=models.model_missing(options),
                  missing_with_api=models.model_missing(dict(options, use_api=True)),
                  notice=models.no_model_notice(), whisper_server_children=children)
    problems = []
    if engine is not None:
        problems.append('the engine was started although there is no model')
    if children:
        problems.append(f'whisper-server is running with no model: {children}')
    if report['missing_local'] is not True:
        problems.append('models.model_missing() does not report the missing model')
    if report['missing_with_api'] is not False:
        problems.append('API mode is counted as missing a model')
    if not report['notice']:
        problems.append('the no-model notice is empty')
    report['no_model_problems'] = problems
    print(f'selftest: no model: engine not started, {len(children)} whisper-server child(ren), '
          f'API mode unaffected: {report["missing_with_api"] is False}', flush=True)

    meter = resources.ResourceMeter()
    try:
        summary, resource_problems = check_resources(meter.sample(), None)
    finally:
        meter.close()
    report['resources'] = summary
    report['resource_problems'] = resource_problems
    print(resources_line(summary), flush=True)
    for problem in problems + resource_problems:
        print(f'selftest: PROBLEM: {problem}', flush=True)
    return engine, report


def run(args):
    from whispernib.utils import ConfigManager
    from whispernib import app_paths
    from whispernib import transcription

    from whispernib import updater
    report = {'frozen': app_paths.is_frozen(), 'config_path': app_paths.user_config_path(),
              # #44 Q3: CI starts the old exe path (the shim) and checks the NEW exe ran
              'executable': sys.executable,
              'variant': _variant(),
              # build-info.json and the update token, both written into the bundle by CI;
              # the token is reported as present/absent only, never its value.
              'version': updater.load_build_info(app_paths.bundle_dir()).get('version'),
              'update_token': updater.token_state()}
    report.update(dependency_versions())
    add_chime(report)
    add_tokenizer(report)
    add_fomantic(report)
    add_fonts(report)
    add_skill(report)
    add_keyring(report)
    add_accessibility(report)
    add_packed_model(report)
    add_dictionary(report)
    add_library_held(report)
    add_files_held(report)
    add_app_audio(report)
    ConfigManager.initialize()
    if args.no_gpu:
        ConfigManager.set_config_value('cpu', 'model_options', 'whispercpp', 'device')
    load_only = bool(getattr(args, 'load_only', False))
    if load_only:
        report['load_only'] = True
    report['backend'] = transcription.BACKEND_WHISPERCPP
    report['use_api'] = bool(ConfigManager.get_config_value('model_options', 'use_api'))
    options = ConfigManager.get_config_section('model_options')
    source, name, missing = model_state(options)
    report['model_source'] = source
    report['model_file'] = name
    if missing:
        return run_no_model(report, options)

    audio = None if load_only else _read_wav(args.wav)
    t0 = time.monotonic()
    model = transcription.create_local_model()
    report['load_s'] = round(time.monotonic() - t0, 2)
    server = getattr(model, 'server', None)
    if server is not None:
        from whispernib import win_job
        report['server_pid'] = server.proc.pid
        report['server_in_job'] = server.in_job
        report['server_in_job_checked'] = win_job.in_app_job(server.proc)
        report['server_path'] = model.opts['server_path']
        report['use_gpu'] = model.opts['use_gpu']
        report['device_name'] = model.device_name
        report['vendor'] = model.vendor
        report['flash_attn'] = model.flash_attn
        report['prompt_tokens'] = model.prompt_tokens
        report['prompt_source'] = model.prompt_source
        report['server_log'] = model.server_log.path
    report['opencc_probe'] = transcription.post_process_transcription(OPENCC_PROBE)
    if load_only:
        print(f'selftest: backend {report["backend"]}, load {report["load_s"]} s, load only '
              '(no transcription)', flush=True)
    else:
        t0 = time.monotonic()
        raw = transcription.transcribe_local(audio, model)
        report['transcribe_s'] = round(time.monotonic() - t0, 2)
        post = transcription.post_process_transcription(raw)
        report['raw_chars'] = len(raw.strip())
        report['post_chars'] = len(post.strip())
        report['raw_text'] = raw
        report['post_text'] = post
        print(f'selftest: backend {report["backend"]}, load {report["load_s"]} s, '
              f'transcribe {report["transcribe_s"]} s, raw {report["raw_chars"]} chars, '
              f'post-processed {report["post_chars"]} chars', flush=True)
        if getattr(args, 'transcript', None):
            add_transcript(report, args.transcript, model)

    # rc.5 item 21: the 「狀態」 page's measurements, with the server up and just used
    from whispernib import resources
    meter = resources.ResourceMeter()
    try:
        summary, problems = check_resources(
            meter.sample(), server.proc.pid if server is not None else None)
    finally:
        meter.close()
    report['resources'] = summary
    report['resource_problems'] = problems
    print(resources_line(summary), flush=True)
    for problem in problems:
        print(f'selftest: resources: PROBLEM: {problem}', flush=True)
    return model, report


def main(argv):
    ap = argparse.ArgumentParser(prog='WhisperNib --selftest')
    ap.add_argument('--selftest', dest='wav', required=True, help='16-bit WAV to transcribe')
    ap.add_argument('--report', help='write a JSON report here')
    ap.add_argument('--no-gpu', action='store_true', help='run whisper-server on the CPU (-ng)')
    ap.add_argument('--load-only', action='store_true',
                    help='start the engine and stop: no hotwords probe, no transcription (CI)')
    ap.add_argument('--transcript', metavar='FILE',
                    help='also transcribe this media file as the Transcripts page does, with FFmpeg (CI, #509)')
    ap.add_argument('--hold', type=float, default=0.0,
                    help='keep the backend running this many seconds after the report')
    args = ap.parse_args(argv)

    model = None
    try:
        model, report = run(args)
        status = 0 if (report.get('post_chars', 0) > 0 or report.get('no_model')
                       or report.get('load_only')) else 1
        problems = (report.get('no_model_problems', []) + report.get('resource_problems', [])
                    + report.get('packed_model_problems', []))
        if problems:
            report['error'] = 'selftest: ' + '; '.join(problems)
            status = 2
    except Exception as e:  # report every failure, then exit non-zero
        traceback.print_exc()
        report = {'error': f'{type(e).__name__}: {e}'}
        status = 2
    report['status'] = status
    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    if status == 0 and args.hold > 0:
        time.sleep(args.hold)
    close = getattr(model, 'close', None)
    if callable(close):
        close()
    return status


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
