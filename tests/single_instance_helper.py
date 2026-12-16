# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A stand-in launch for tests/test_single_instance.py: the real src/whisperwriter/single_instance.py, without
the rest of WhisperWriter (no model, no tray, no window).

    single_instance_helper.py --start-at <epoch s> --timeout <s> --mode serve|hang|hold
                              [--stay <s>] [--delay <s>]

The lock and socket come from the environment exactly as in the app (the test override
WHISPERWRITER_IPC_NAME, an absolute socket path with the lock beside it), so each test gets its
own. The helper waits until the wall clock reaches --start-at (so two helpers race for real),
calls single_instance.claim(), and prints one line:

    <outcome> <claim start, epoch s> <spin entered, epoch s>

"spin entered" is when the helper, its imports done, began waiting for --start-at; the race
test requires it to be before --start-at, or the helper did not take part in the race.
When it is the primary:

- serve: after --delay seconds without a socket (a model loading), listen and answer `show`
  with `ok`, as main.on_ipc_ready does, for --stay seconds, with a running event loop;
- hang:  listen, but never run the event loop (a hung primary), for --stay seconds;
- hold:  keep the lock, open no socket, for --stay seconds.
"""
import argparse
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtCore import QCoreApplication, QTimer  # noqa: E402
from PySide6.QtNetwork import QLocalServer  # noqa: E402

from whisperwriter import single_instance  # noqa: E402
from whisperwriter.correction_ipc import ipc_name  # noqa: E402


def listen():
    name = ipc_name()
    if os.path.isabs(name):
        os.makedirs(os.path.dirname(name), mode=0o700, exist_ok=True)
    QLocalServer.removeServer(name)
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.UserAccessOption)
    if not server.listen(name):
        print('listen failed', server.errorString(), file=sys.stderr, flush=True)
    return server


def serve(app, stay_s):
    server = listen()

    def on_connection():
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()

            def ready(sock=sock):
                if not sock.canReadLine():
                    return
                line = bytes(sock.readLine()).decode('utf-8', 'replace').strip()
                if line == single_instance.SHOW_REQUEST:
                    sock.write(single_instance.SHOW_ACK)
                sock.disconnectFromServer()

            sock.readyRead.connect(ready)
            sock.disconnected.connect(sock.deleteLater)
            ready()

    server.newConnection.connect(on_connection)
    QTimer.singleShot(int(stay_s * 1000), app.quit)
    app.exec()


def hang(stay_s):
    server = listen()                   # noqa: F841 -- kept alive, never serviced
    print('listening', flush=True)      # the test waits for this line, not for a time (#135)
    time.sleep(stay_s)                # the event loop never runs: connections are never answered


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start-at', type=float, default=0.0)
    ap.add_argument('--timeout', type=float, default=5.0)
    ap.add_argument('--mode', choices=('serve', 'hang', 'hold'), default='serve')
    ap.add_argument('--stay', type=float, default=3.0)
    ap.add_argument('--delay', type=float, default=0.0)
    args = ap.parse_args()
    app = QCoreApplication(sys.argv)
    spin_entered = time.time()
    while time.time() < args.start_at - 0.002:
        time.sleep(0.0005)
    while time.time() < args.start_at:      # the last 2 ms busy, for a tight start
        pass
    started = time.time()
    outcome = single_instance.claim(timeout_s=args.timeout, ensure_app=lambda: app,
                                    log=lambda line: print(line, file=sys.stderr))
    print(f'{outcome} {started:.6f} {spin_entered:.6f}', flush=True)
    if outcome != single_instance.PRIMARY:
        return 0
    if args.mode == 'serve':
        time.sleep(args.delay)
        serve(app, args.stay)
    elif args.mode == 'hang':
        hang(args.stay)
    else:
        time.sleep(args.stay)
    return 0


if __name__ == '__main__':
    sys.exit(main())
