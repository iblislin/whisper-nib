# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`bin/whispernib --record toggle|start|stop` (#49): tell the running program to start or end a
recording, for a desktop's own keyboard settings. Run as a file, with no Qt import, because the
user is waiting to speak. The AppImage's AppRun does the same without Python.
"""
import os
import socket
import sys

COMMANDS = ('toggle', 'start', 'stop')
TIMEOUT_S = 2.0


def send(command, path):
    """One request on the local socket of main.WhisperWriterApp."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(TIMEOUT_S)
        sock.connect(path)
        sock.sendall(f'record-{command}\n'.encode())


def main(arguments):
    if len(arguments) != 1 or arguments[0] not in COMMANDS:
        print(f"whispernib: --record {'|'.join(COMMANDS)}", file=sys.stderr)
        return 2
    from whisperwriter.correction_ipc import ipc_name
    path = ipc_name()
    try:
        if path is None:
            raise FileNotFoundError('there is no local socket for this user')
        send(arguments[0], path)
    except OSError as error:
        print(f'whispernib: WhisperNib is not running ({error})', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sys.exit(main(sys.argv[1:]))
