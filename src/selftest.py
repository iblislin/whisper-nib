# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless self-test: config -> local backend -> transcription -> post-processing, no GUI.

    WhisperWriter.exe --selftest <wav> [--report <json>] [--no-gpu] [--hold <seconds>]

Used by the Windows MSI workflow, whose runners have no GPU and no user at the keyboard,
to prove that the frozen app finds its config, starts the bundled whisper-server, gets
text back and post-processes it with the bundled OpenCC. It loads the real user config
(seeded from the bundled default on first run), so it exercises exactly what a first
launch would, minus the windows.

Prints the character counts (not the text) and writes a JSON report with the details,
because a windowed executable may have no usable stdout. --hold keeps the backend up
after the report is written, so CI can kill this process and check that the
whisper-server child dies with it (the Job Object in win_job.py).

Exit status: 0 on success, 1 if the transcription came back empty, 2 on an error.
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


def _read_wav(path):
    import numpy as np
    import soundfile as sf
    audio, rate = sf.read(path, dtype='int16', always_2d=True)
    audio = audio[:, 0]
    if rate != 16000:
        # Linear resampling is plenty for a smoke test; the app records at 16 kHz itself.
        n = int(round(len(audio) * 16000 / rate))
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)),
                          audio.astype(np.float32)).astype(np.int16)
    return audio


def _variant():
    try:
        import app_paths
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


def run(args):
    from utils import ConfigManager
    import app_paths
    import transcription

    import updater
    report = {'frozen': app_paths.is_frozen(), 'config_path': app_paths.user_config_path(),
              'variant': _variant(),
              # build-info.json and the update token, both written into the bundle by CI;
              # the token is reported as present/absent only, never its value.
              'version': updater.load_build_info(app_paths.bundle_dir()).get('version'),
              'update_token': updater.token_state()}
    report.update(dependency_versions())
    ConfigManager.initialize()
    if args.no_gpu:
        ConfigManager.set_config_value(False, 'model_options', 'whispercpp', 'use_gpu')
    report['backend'] = transcription.local_backend()
    report['use_api'] = bool(ConfigManager.get_config_value('model_options', 'use_api'))

    audio = _read_wav(args.wav)
    t0 = time.monotonic()
    model = transcription.create_local_model()
    report['load_s'] = round(time.monotonic() - t0, 2)
    server = getattr(model, 'server', None)
    if server is not None:
        import win_job
        report['server_pid'] = server.proc.pid
        report['server_in_job'] = server.in_job
        report['server_in_job_checked'] = win_job.in_app_job(server.proc)
        report['server_path'] = model.opts['server_path']
        report['use_gpu'] = model.opts['use_gpu']
        report['device_name'] = model.device_name
        report['vendor'] = model.vendor
        report['flash_attn'] = model.flash_attn
        report['server_log'] = model.server_log.path
    t0 = time.monotonic()
    raw = transcription.transcribe_local(audio, model)
    report['transcribe_s'] = round(time.monotonic() - t0, 2)
    post = transcription.post_process_transcription(raw)
    report['raw_chars'] = len(raw.strip())
    report['post_chars'] = len(post.strip())
    report['raw_text'] = raw
    report['post_text'] = post
    report['opencc_probe'] = transcription.post_process_transcription(OPENCC_PROBE)

    print(f'selftest: backend {report["backend"]}, load {report["load_s"]} s, '
          f'transcribe {report["transcribe_s"]} s, raw {report["raw_chars"]} chars, '
          f'post-processed {report["post_chars"]} chars', flush=True)

    # rc.5 item 21: the 「狀態」 page's measurements, with the server up and just used
    import resources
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
    ap = argparse.ArgumentParser(prog='WhisperWriter --selftest')
    ap.add_argument('--selftest', dest='wav', required=True, help='16-bit WAV to transcribe')
    ap.add_argument('--report', help='write a JSON report here')
    ap.add_argument('--no-gpu', action='store_true', help='run whisper-server on the CPU (-ng)')
    ap.add_argument('--hold', type=float, default=0.0,
                    help='keep the backend running this many seconds after the report')
    args = ap.parse_args(argv)

    model = None
    try:
        model, report = run(args)
        status = 0 if report['post_chars'] > 0 else 1
        if report.get('resource_problems'):
            report['error'] = 'resource check: ' + '; '.join(report['resource_problems'])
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
