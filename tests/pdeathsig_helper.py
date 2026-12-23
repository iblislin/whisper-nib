# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A stand-in app for tests/test_pdeathsig.py: starts a long-sleeping child the way
WhisperCppServer.start does, prints "<child pid>" and then idles until it is killed.

    pdeathsig_helper.py MODE

    spawn   pdeathsig.spawn(subprocess.Popen, ...) from a worker thread that ends at once
            (the 'engine-reload' case); the child must outlive that thread
    plain   subprocess.Popen without any guard (the control: it must survive a SIGKILL)
    naive   PDEATHSIG set from the short-lived worker thread without the spawner thread;
            the child is killed when that thread ends, which is why the spawner exists
    busy    as `spawn`, with a child that does not react to SIGTERM: whisper-server in the
            middle of a request (#270)
"""
import os
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import pdeathsig  # noqa: E402

CHILD = [sys.executable, '-c', 'import time; time.sleep(120)']


def start(mode):
    if mode == 'plain':
        return subprocess.Popen(CHILD)
    if mode == 'naive':
        return subprocess.Popen(CHILD, preexec_fn=pdeathsig.make_preexec(os.getpid()))
    return pdeathsig.spawn(subprocess.Popen, CHILD)


def main():
    box = []
    if sys.argv[1] == 'busy':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)   # the child inherits it, from its first moment
    worker = threading.Thread(target=lambda: box.append(start(sys.argv[1])))
    worker.start()
    worker.join()    # the forking thread is gone, the app is still running
    print(box[0].pid, flush=True)
    time.sleep(120)


if __name__ == '__main__':
    main()
