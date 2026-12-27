# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A program that speaks as app-audio-helper.exe does (tools/app-audio/README.md): the same options, JSON lines
and exit codes, without any sound of this computer. For tests/test_app_capture_windows.py, which starts it as
the real one is started:

    python fake_app_audio_helper.py SCENARIO --pid 7 [--started T] | --list --watch [--without N] | --probe

SCENARIO is a JSON object: `do` (see below), `log` (a file that gets one line for each start: the options).
"""
import json
import os
import subprocess
import sys
import threading
import time

RATE, FRAME = 48000, 4
SERVICE = '0x88890010'              # AUDCLNT_E_SERVICE_NOT_RUNNING


def say(**what):
    sys.stderr.write(json.dumps(what, ensure_ascii=False) + '\n')
    sys.stderr.flush()


def line(**what):
    sys.stdout.buffer.write(json.dumps(what, ensure_ascii=False).encode() + b'\n')
    sys.stdout.buffer.flush()


def pcm(value, seconds):
    """Sound whose samples all have one value, so a test can say which part it is."""
    sys.stdout.buffer.write(int(value).to_bytes(2, 'little') * (round(seconds * RATE) * FRAME // 2))
    sys.stdout.buffer.flush()


def started():
    say(event='started', rate=RATE, channels=2, bits=16, pid=7, os_build=19045, target_exit_watch=True)


def until_stdin_closes(work=lambda: None):
    closed = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.buffer.read(), closed.set()), daemon=True).start()
    while not closed.wait(0.02):
        work()


def capture(do):
    if do == 'sound_first':             # two pipes have no common order
        pcm(1, 0.5)
        time.sleep(0.3)
        started()
        until_stdin_closes(lambda: pcm(2, 0.02))
    elif do == 'slow_start':            # Windows takes its time to open the stream
        time.sleep(1.5)
        started()
        until_stdin_closes(lambda: pcm(1, 0.02))
    elif do == 'exits':
        started()
        pcm(1, 0.5)
        say(event='target_exited', pid=7)       # and the last sound comes after the word
        time.sleep(0.2)
        pcm(3, 0.13)
        say(event='stopped', reason='target_exited')
        return 10
    elif do == 'gone':
        say(event='error', code='no_such_process', message='SECRET words of Windows')
        return 4
    elif do == 'another':
        say(event='error', code='another_process', message='SECRET')
        return 4
    elif do == 'service':
        say(event='error', code='initialize_failed', message='SECRET', hresult=SERVICE)
        return 3
    elif do == 'read_error':
        started()
        pcm(1, 0.2)
        say(event='error', code='read', message='SECRET', hresult='0x88890004')
        return 1
    elif do == 'crash':
        started()
        pcm(1, 0.2)
        os._exit(77)
    elif do == 'silent':                # neither sound nor silence: it hangs
        started()
        pcm(1, 0.2)
        until_stdin_closes()
    elif do == 'deaf':                  # it hangs, and closing stdin does not end it
        started()
        pcm(1, 0.2)
        time.sleep(600)
    elif do == 'asked':                 # Windows asks it to end: an installer, or the end of the session
        started()
        pcm(1, 0.2)
        say(event='stopped', reason='asked_to_end')
    elif do == 'nonsense':
        sys.stderr.write('not json\n[1]\n{"event":"warn","code":"target_exit_watch_unavailable"}\n')
        started()
        until_stdin_closes(lambda: pcm(1, 0.02))
    else:
        started()
        until_stdin_closes(lambda: pcm(1, 0.02))
        say(event='stopped', reason='stdin_closed')
    return 0


def list_programs(do):
    found = [dict(pid=7, started=134112345678901234, name='Finch Browser', active=True, exe='Chrome.exe'),
             dict(pid=8, started=None, name='山雀 "Wren"', active=False, exe='wren.exe')]
    if do == 'list_fails':
        say(event='error', code='enumerate', message='SECRET')
        until_stdin_closes()
        return 0
    if do == 'list_ends':
        line(programs=found)
        return 1
    if do == 'list_hangs':
        line(programs=found)
        until_stdin_closes()
        return 0
    until_stdin_closes(lambda: line(programs=found))
    return 0


def probe(do):
    base = dict(os_major=10, os_minor=0, os_build=19045)
    if do.__class__ is list:            # ['probe_held', file]: it does not answer, and its pipe stays open
        holder = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        with open(do[1], 'w', encoding='ascii') as f:
            f.write(str(holder.pid))
        time.sleep(60)
    if do == 'probe_service':
        line(**base, supported=False, stage='initialize', message='SECRET', hresult=SERVICE,
             hint='audio_service_not_running')
        return 3
    if do == 'probe_old':
        line(**base, supported=False, stage='activate', message='SECRET', hresult='0x80070057')
        return 3
    if do == 'probe_nothing':
        return 5
    line(**base, supported=True, stage='ok')
    return 0


def main():
    scenario, options = json.loads(sys.argv[1]), sys.argv[2:]
    if scenario.get('log'):
        with open(scenario['log'], 'a', encoding='utf-8') as f:
            f.write(' '.join(options) + '\n')
    do = scenario.get('do')
    if '--version' in options:
        print('app-audio-helper 0.5.0')
        return 0
    if '--probe' in options:
        return probe(do)
    return list_programs(do) if '--list' in options else capture(do)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except BrokenPipeError:             # nobody reads any more
        os._exit(0)
