#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The client half of "a command that starts and stops the dictation" (issue #49, question 3).

    send_word.py WORD

Writes WORD and a newline to the running WhisperNib's socket (correction_ipc.py: the one file
~/.config/WhisperWriter/whisperwriter-<uid>-*.sock of this host). The program knows `open`,
`toggle` (the correction window) and `show` today; a word for the recording does not exist yet, so
this measures the way from a desktop shortcut to the running program, not a dictation. A line with
the time goes to ~/send_word.log.
"""
import os
import socket
import sys
import time
from pathlib import Path


def main():
    started = time.time()
    folder = Path.home() / '.config/WhisperWriter'
    answer = b''
    for candidate in folder.glob(f'whisperwriter-{os.getuid()}-*.sock'):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(2)
            try:
                sock.connect(str(candidate))
            except OSError:
                continue        # another host's, or left over
            sock.sendall(sys.argv[1].encode() + b'\n')
            answer = sock.recv(16)
            break
    else:
        answer = b'nobody listens'
    with open(Path.home() / 'send_word.log', 'a') as log:
        print(f'{started:.3f} {sys.argv[1]} {answer!r} {time.time() - started:.3f}', file=log)


if __name__ == '__main__':
    main()
