# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The user copies something in another program, for tests on an X server of their own: xclip plays the program.

`xclip -i` comes back before it has the clipboard (134 of 200 runs, 1.6 ms at most on an idle computer), and
its child takes it whenever it gets to it. On a busy one that was after the test's next step, so a copy made
in setUp() came last and stayed for good. Here xclip runs in the foreground, copy() returns when it has the
selection, and the test's cleanup ends it.
"""
import subprocess
import time

LIMIT_S = 20


def owner_of(selection='CLIPBOARD'):
    """The process that owns the selection, or None."""
    from Xlib import display
    from Xlib.ext import res
    server = display.Display()
    try:
        window = server.get_selection_owner(server.intern_atom(selection))
        if not window:
            return None
        found = server.res_query_client_ids([{'client': window.id, 'mask': res.LocalClientPIDMask}]).ids
        return next((int(each.value[0]) for each in found if each.value), None)
    finally:
        server.close()


def copy(test, data, *arguments, selection='CLIPBOARD'):
    """Have `data` (str or bytes) on the selection; `arguments`: more for xclip, as -t image/png."""
    process = subprocess.Popen(['xclip', '-selection', selection.lower(), '-i', '-quiet', *arguments],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def end():
        process.kill()
        process.wait()
    test.addCleanup(end)
    with process.stdin as pipe:
        pipe.write(data if isinstance(data, bytes) else data.encode())
    limit = time.monotonic() + LIMIT_S
    # (it ends when somebody takes the selection from it, which may have happened already)
    while owner_of(selection) != process.pid and process.poll() is None:
        if time.monotonic() > limit:
            test.fail(f'xclip did not get the {selection} within {LIMIT_S} s')
        time.sleep(0.002)
