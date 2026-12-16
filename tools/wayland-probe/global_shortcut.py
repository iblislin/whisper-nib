#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A hotkey through the GlobalShortcuts portal (issue #49, question 3).

    global_shortcut.py [--trigger CTRL+ALT+d] [--seconds 60] [--list]

Binds one shortcut and prints every press (Activated) and release (Deactivated) with its time.
--trigger is the XDG shortcuts syntax (https://specifications.freedesktop.org/shortcuts-spec/);
Control_R is the right Ctrl alone. --list first asks which shortcuts an earlier run bound.
"""
import argparse
import time

from portal import Portal, Refused


def plain(shortcuts):
    return [(name, {k: v[1] for k, v in data.items()}) for name, data in shortcuts]


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--trigger', default='CTRL+ALT+d')
    parser.add_argument('--seconds', type=float, default=60)
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args()
    start = time.monotonic()

    def say(*words):
        print(f'{time.monotonic() - start:7.3f}', *words, flush=True)

    portal = Portal()
    say('GlobalShortcuts version', portal.version('GlobalShortcuts'))
    session = portal.create_session('GlobalShortcuts')
    if args.list:
        say('listed before:', plain(portal.request(
            'GlobalShortcuts', 'ListShortcuts', 'oa{sv}', session)['shortcuts']))
    say('binding', args.trigger)
    wanted = [('dictate', {'description': ('s', 'Start or stop dictation'),
                           'preferred_trigger': ('s', args.trigger)})]
    try:
        bound = portal.request('GlobalShortcuts', 'BindShortcuts', 'oa(sa{sv})sa{sv}', session,
                               wanted, '')
    except Refused as error:
        say('refused:', error)
        raise SystemExit(1) from None
    say('bound:', plain(bound.get('shortcuts', [])))
    deadline = time.monotonic() + args.seconds
    while (left := deadline - time.monotonic()) > 0:
        signal = portal.next_signal(left)
        if signal and signal[0] in ('Activated', 'Deactivated'):
            say(signal[0], signal[1][1], 'timestamp', signal[1][2])
        elif signal:
            say(signal[0], signal[1])


if __name__ == '__main__':
    main()
