#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#263, Linux: a password copied in KeePassXC goes off the clipboard by itself after 10 s, if it is still its own.
Does it also when a dictation was pasted meanwhile, and the password given back by us? In the container of
x11_managers.py, which this file uses:

  x11_keepassxc.py [--rounds 10]

Each round copies the (made-up) password three times: with nothing else, with a dictation 2 s later, and with one
9 s later into a program that is busy for 2 s, so that the timer ends while our text is on the clipboard. Each line
says what was there so many seconds after the copy: the password, its mark, or nothing.
"""
import argparse
import collections
import os
import subprocess
import sys
import time
import traceback

import x11_managers as base
from x11_managers import say

PASSWORD, DATABASE, KEY = 'probe-secret-42', '/tmp/probe.kdbx', 'probe'
LOOK_AFTER_S = (1.5, 8, 16, 25)
WAYS = {'nothing else': None, 'a dictation after 2 s': (2, 0), 'a dictation over the end of the timer': (9, 2)}


def command_line(*arguments, lines):
    subprocess.run(['keepassxc-cli', *arguments], input=''.join(line + '\n' for line in lines), text=True, check=True,
                   stdout=base.LOG, stderr=base.LOG)


def start_keepassxc():
    command_line('db-create', '-p', DATABASE, lines=[KEY, KEY])
    command_line('add', '-p', DATABASE, 'entry', lines=[KEY, PASSWORD])
    folder = os.path.expanduser('~/.config/keepassxc')
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'keepassxc.ini'), 'w') as file:
        file.write('[General]\nUpdateCheckMessageShown=true\nMinimizeOnCopy=false\n'
                   '[Security]\nClearClipboard=true\nClearClipboardTimeout=10\nLockDatabaseIdle=false\n')
    program = base.Child(base.found(['keepassxc', DATABASE]), talks=False)     # (--pw-stdin crashes it: 2.7.10)
    window = base.window_named('Locked')
    time.sleep(2)
    subprocess.run(['xdotool', 'windowactivate', '--sync', window], timeout=30, check=True)
    subprocess.run(['xdotool', 'type', KEY], check=True)
    subprocess.run(['xdotool', 'key', 'Return'], check=True)
    base.wait_for(lambda: 'Locked' not in subprocess.run(
        ['xdotool', 'getwindowname', window], capture_output=True, text=True).stdout, 60, 'the open database')
    time.sleep(2)
    return program, window


def what_is_there(probe):
    content = probe.reading.read(3)
    if isinstance(content, dict) and 'UTF8_STRING' in content:
        text, marked = content['UTF8_STRING'][2].decode(), base.MARK in content
    else:
        text, marked = content if isinstance(content, str) else '', False
    name = 'the password' if text == PASSWORD else 'THE DICTATION' if 'dictated-' in text else (
        'nothing' if content is None else 'something else')
    return name + (', marked' if marked else '')


def one_copy(probe, window, number, way):
    probe.target.tell(f'delay {WAYS[way][1] if WAYS[way] else 0}')
    subprocess.run(['xdotool', 'windowactivate', '--sync', window], timeout=30, check=True)
    # the entry is the only one of the list; a click on it, then the keys of KeePassXC for "copy password"
    subprocess.run(['xdotool', 'key', 'Home'], check=True)
    subprocess.run(['xdotool', 'key', 'ctrl+c'], check=True)
    copied, seen = time.monotonic(), {}
    time.sleep(LOOK_AFTER_S[0])
    seen[LOOK_AFTER_S[0]] = what_is_there(probe)
    shown, todo = len(probe.target.lines), WAYS[way]
    for after in LOOK_AFTER_S[1:]:
        if todo and todo[0] < after:
            time.sleep(max(0, copied + todo[0] - time.monotonic()))
            subprocess.run(['xdotool', 'windowactivate', '--sync', probe.window], timeout=30, check=True)
            probe.paste(f'dictated-{number}. ').join(30)
            todo = None
        time.sleep(max(0, copied + after - time.monotonic()))
        seen[after] = what_is_there(probe)
    texts = [line['shows'] for line in probe.target.lines[shown:] if line.get('shows')]
    say(number=number, way=way, pasted=bool(texts) and f'dictated-{number}.' in texts[-1],
        clipboard=seen, notices=list(probe.reported))
    probe.reported.clear()
    return way, seen[LOOK_AFTER_S[0]], seen[LOOK_AFTER_S[-1]]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--rounds', type=int, default=10)
    options = parser.parse_args()
    if 'DBUS_SESSION_BUS_ADDRESS' not in os.environ:        # a session bus of our own
        os.execvp('dbus-run-session', ['dbus-run-session', '--', sys.executable, '-B', *sys.argv])
    base.prepare_the_session()
    probe, status = base.Probe('none'), 1
    try:
        probe.start()
        _program, window = start_keepassxc()
        results = [one_copy(probe, window, number, way) for number in range(options.rounds) for way in WAYS]
        say(summary=f'keepassxc: on the clipboard {LOOK_AFTER_S[-1]} s after the copy', counts={
            way: dict(collections.Counter(end for each, _start, end in results if each == way)) for way in WAYS},
            copied=sum(each[1].startswith('the password') for each in results), of=len(results))
        status = 0
    except BaseException:
        traceback.print_exc()
    finally:
        for server in base.SERVERS:
            server.kill()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(status)


if __name__ == '__main__':
    main()
