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
  with `ok`, as main.on_ipc_ready does, for --stay seconds, with a running event loop. A
  negative --stay serves until stdin has a line or is closed (#160): a primary that leaves after
  a fixed time hands its lock to a partner that was held up longer, so the race test keeps it
  until it has read both outcomes;
- hang:  listen, but never run the event loop (a hung primary), for --stay seconds;
- hold:  keep the lock, open no socket, for --stay seconds.

The phase a second launch can read (#137): the primary is "starting" from its claim until it calls
single_instance.mark_ready(), as main.py does when its event loop runs.

    --starting <s>   stay in the starting phase for this many seconds first; a negative value
                     stays until a line arrives on stdin (so a test decides when "startup" ends
                     instead of guessing a time)
    --old-version    behave like a holder from before #137: its lock file carries the pid alone
                     and it never says it is ready
    --starting-timeout <s>   the claim's limit while the holder says it is starting
    --notice [--notice-delay <s>]   let a waiting launch show the real early notification (#138;
                     off by default, so no test pops a notification on a developer's desktop)

After the phase the helper calls mark_ready() and prints `ready` (mode hang prints `listening`
instead, once it listens), so a test can wait for the line.
"""
import argparse
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtCore import QCoreApplication, QSocketNotifier, QTimer  # noqa: E402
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


def serve(app, stay_s, ready):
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
    if stay_s < 0:
        # until the test says so (a line, or stdin closed), never after a guessed time (#160)
        notifier = QSocketNotifier(sys.stdin.fileno(), QSocketNotifier.Type.Read)
        notifier.activated.connect(app.quit)
    else:
        QTimer.singleShot(int(stay_s * 1000), app.quit)
    QTimer.singleShot(0, ready)         # from the loop's first turn, as main.run() does
    app.exec()


def hang(stay_s, ready):
    server = listen()                   # noqa: F841 -- kept alive, never serviced
    ready()
    print('listening', flush=True)      # the test waits for this line, not for a time (#135)
    time.sleep(stay_s)                # the event loop never runs: connections are never answered


def wait_starting(starting_s):
    """The starting phase: a time, or (negative) until the test sends a line on stdin."""
    if starting_s < 0:
        sys.stdin.readline()
    elif starting_s > 0:
        time.sleep(starting_s)


def old_version_marker():
    """What a holder from before #137 left in its lock file: the pid alone, no phase line."""
    lock = single_instance.held()
    os.ftruncate(lock.fd, 0)
    os.pwrite(lock.fd, f'{os.getpid()}\n'.encode('ascii'), 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start-at', type=float, default=0.0)
    ap.add_argument('--timeout', type=float, default=5.0)
    ap.add_argument('--mode', choices=('serve', 'hang', 'hold'), default='serve')
    ap.add_argument('--stay', type=float, default=3.0)
    ap.add_argument('--delay', type=float, default=0.0)
    ap.add_argument('--starting', type=float, default=0.0)
    ap.add_argument('--starting-timeout', type=float,
                    default=single_instance.STARTING_TIMEOUT_S)
    ap.add_argument('--old-version', action='store_true')
    ap.add_argument('--notice', action='store_true')
    ap.add_argument('--notice-delay', type=float, default=0.0)
    ap.add_argument('--log-file', default='',
                    help='append claim()\'s log lines here, so a test can wait for one')
    args = ap.parse_args()

    def log(line):
        print(line, file=sys.stderr)
        if args.log_file:
            with open(args.log_file, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
    app = QCoreApplication(sys.argv)
    if args.notice:
        from whisperwriter import early_notice

        def notice_factory(now):
            return early_notice.make_notice(now, delay_s=args.notice_delay)
    else:
        def notice_factory(now):
            return None             # never a real notification from a test by accident
    spin_entered = time.time()
    while time.time() < args.start_at - 0.002:
        time.sleep(0.0005)
    while time.time() < args.start_at:      # the last 2 ms busy, for a tight start
        pass
    started = time.time()
    outcome = single_instance.claim(timeout_s=args.timeout, ensure_app=lambda: app,
                                    starting_timeout_s=args.starting_timeout,
                                    notice_factory=notice_factory, log=log)
    if outcome == single_instance.PRIMARY and args.old_version:
        old_version_marker()            # before the line below: the test reads it as "marker set"
    print(f'{outcome} {started:.6f} {spin_entered:.6f}', flush=True)
    if outcome != single_instance.PRIMARY:
        return 0

    def ready():
        if not args.old_version:
            single_instance.mark_ready()
        if args.mode != 'hang':
            print('ready', flush=True)

    wait_starting(args.starting)
    if args.mode == 'serve':
        time.sleep(args.delay)
        serve(app, args.stay, ready)
    elif args.mode == 'hang':
        hang(args.stay, ready)
    else:
        ready()
        time.sleep(args.stay)
    return 0


if __name__ == '__main__':
    sys.exit(main())
