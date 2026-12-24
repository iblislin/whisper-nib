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
import sys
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


# An owner that lists types and gives only some of them, as a remote desktop client can for what is on the
# other computer: `OWNER LISTED RETAKE LATE BUSY AWAY SELECTION TYPE=HEX...`. AWAY: it refuses every content
# for so many seconds after the first one was asked for. LISTED: the types, comma separated ('' for
# none, '-' to refuse the list itself). A type that has no TYPE=HEX is refused. RETAKE > 0: it takes the
# clipboard again so often. LATE: it answers for a content only so many seconds after it was asked. BUSY:
# it refuses the first so many requests for a content, also for a type it has (as while it still fetches
# it).
OWNER = r'''
import select, sys, time
from Xlib import X, Xatom, display
from Xlib.protocol import event as events
d = display.Display()
w = d.screen().root.create_window(-10, -10, 1, 1, 0, X.CopyFromParent)
clipboard = d.intern_atom('CLIPBOARD')
listed, retake, late = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
busy, away = int(sys.argv[4]), float(sys.argv[5])
clipboard = d.intern_atom(sys.argv[6])
first = None        # when the first content was asked for
given = dict((d.intern_atom(n), (n, bytes.fromhex(h))) for n, h in (a.split('=') for a in sys.argv[7:]))
w.set_selection_owner(clipboard, X.CurrentTime)
d.sync()
print('window', w.id, flush=True)
again = time.monotonic() + retake
while True:
    d.flush()
    if not d.pending_events():
        select.select([d.fileno()], [], [], max(0, again - time.monotonic()) if retake else None)
    if retake and time.monotonic() >= again:
        w.set_selection_owner(clipboard, X.CurrentTime)
        d.sync()
        again = time.monotonic() + retake
    while d.pending_events():
        request = d.next_event()
        if request.type != X.SelectionRequest:
            continue
        place = request.property
        if request.target == d.intern_atom('TARGETS') and listed != '-':
            names = [d.intern_atom(n) for n in listed.split(',') if n]
            request.requestor.change_property(place, Xatom.ATOM, 32, [request.target, *names])
        elif busy > 0 or away and time.monotonic() < (first := first or time.monotonic()) + away:
            busy -= 1
            place = X.NONE
        elif request.target in given:
            time.sleep(late)
            request.requestor.change_property(place, request.target, 8, given[request.target][1])
        else:
            place = X.NONE
        request.requestor.send_event(events.SelectionNotify(
            time=request.time, requestor=request.requestor, selection=request.selection,
            target=request.target, property=place))
'''


def own(test, listed, given=None, retake=0, late=0, busy=0, away=0, selection='CLIPBOARD'):
    """Have OWNER on the clipboard: `listed` types, of which it gives those in `given` ({type: bytes})."""
    process = subprocess.Popen(
        [sys.executable, '-c', OWNER, listed, str(retake), str(late), str(busy), str(away), selection,
         *(f'{name}={data.hex()}' for name, data in (given or {}).items())],
        stdout=subprocess.PIPE, text=True)

    def end():
        process.kill()
        process.wait()
        process.stdout.close()
    test.addCleanup(end)
    # (python-xlib prints a warning first when the display has no key file)
    test.assertTrue(any(line.startswith('window') for line in process.stdout), 'the owner started')
    return process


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
