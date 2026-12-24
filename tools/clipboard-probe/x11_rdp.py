#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#263, Linux: the clipboard of a real remote desktop client. Something is copied on the far computer (xrdp in the
same container); what does the client (xfreerdp, Remmina) offer here, and does it refuse a request that it would
answer a moment later? In the container of x11_managers.py, which this file uses:

  x11_rdp.py ask   --client remmina [--kinds text,picture-bmp] [--delay-ms 100]
      the requests themselves. Each copy: the list of types, each type that WhisperNib would read, at once and
      again after 0.1, 0.3 or 1 s; and two programs that ask in the same moment.
  x11_rdp.py paste --client remmina [--target here|far] [--delay-ms 100]
      our real paste after such a copy. --client none: the controls, an ordinary owner and one that lists text
      and refuses it. With a client and the target here, a line `keys` says where each paste key went.
  x11_rdp.py keys  --client xfreerdp [--rounds 52]
      without any paste of ours: does the program in front get its keys when its window comes together with the
      client's? (2026-12-24: 9 of 624 times not, xfreerdp had taken the keyboard.)
--delay-ms: the network, one way. PROBE_SRC says which src/ is used.
"""
import argparse
import array
import os
import queue
import socket
import statistics
import subprocess
import sys
import threading
import time
import traceback

import x11_managers as base
from x11_managers import say

GAPS_S = (0.1, 0.3, 1.0)


def network(delay_s, port=3391, to=3390):
    """A TCP connection that takes `delay_s` each way."""
    def carry(source, sink):
        late = queue.Queue()

        def send():
            while (each := late.get()) is not None:
                time.sleep(max(0, each[0] - time.monotonic()))
                sink.sendall(each[1])
        threading.Thread(target=send, daemon=True).start()
        while data := source.recv(65536):
            late.put((time.monotonic() + delay_s, data))

    def serve():
        while True:
            near = door.accept()[0]
            far = socket.create_connection(('127.0.0.1', to))
            for each in (near, far):
                each.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            for pair in ((near, far), (far, near)):
                threading.Thread(target=carry, args=pair, daemon=True).start()
    door = socket.create_server(('127.0.0.1', port))
    threading.Thread(target=serve, daemon=True).start()
    return port


def ask(reading, names, seconds=8):
    """Each of `names` over one connection: {name: (what came, ms)}."""
    reader, answers = reading._Reader(seconds, 'CLIPBOARD'), {}
    try:
        for name in names:
            begun = time.monotonic()
            reader.end = begun + seconds
            try:
                found = reader.ask(name)
            except reading.Late:
                answers[name] = ('NO ANSWER', round(seconds * 1000))
                break
            what = 'REFUSED' if found is None else 'too large' if found == reading.LOST else f'{len(found[2])} bytes'
            answers[name] = (what, round((time.monotonic() - begun) * 1000, 1))
            if name == 'TARGETS' and found not in (None, reading.LOST):
                answers['listed'] = [reader.display.get_atom_name(atom) for atom in array.array('I', found[2])]
        return answers
    finally:
        reader.close()


def ask_round(probe, client, kind, number, gap, together):
    from whisperwriter.clipboard_types import worth_keeping
    owner = probe.owner(kind, f'{kind}{number}-{gap}-{int(together)}', probe.far)
    seen = len(probe.changes.seen)
    copied = time.monotonic()
    owner.tell()
    while len(probe.changes.seen) == seen and time.monotonic() < copied + 5:
        time.sleep(0.001)
    row = dict(client=client, kind=kind, number=number, gap=gap, together=together, offered=False)
    if len(probe.changes.seen) > seen:
        at, _process, name = probe.changes.seen[seen]
        first = ask(probe.reading, ['TARGETS'])
        listed = first.pop('listed', [])
        wanted = worth_keeping(listed)
        row.update(offered=name, after_ms=round((at - copied) * 1000), targets=first, listed=listed)
        if together and wanted:
            text, both = 'UTF8_STRING' if 'UTF8_STRING' in wanted else wanted[0], {}
            threads = [threading.Thread(target=lambda each=each: both.update(
                {each: ask(probe.reading, [text])[text]})) for each in 'AB']
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            row['both'] = both
        else:
            row['first'] = ask(probe.reading, wanted)
        time.sleep(gap)
        row['second'] = ask(probe.reading, wanted)
    # what has got as far as the program over there
    row['far_asked'] = [f"{line['asked']} {round((line['at'] - copied) * 1000)}"
                        for line in owner.lines if 'asked' in line]
    say(**row)
    owner.end()
    return row


class Keys:
    """Where the paste key goes: what has the focus before our code does anything and right before the key, and
    who gets the V (the target says it itself; here is the ear on the far display)."""

    def __init__(self, probe):
        from Xlib import X, display
        from whisperwriter import input_simulation as sim
        self.probe, self.X, self.here, self.far = probe, X, display.Display(), []
        self._far = display.Display(probe.far)
        self._far.screen().root.change_attributes(event_mask=X.KeyPressMask)
        self._far.sync()
        threading.Thread(target=self._listen, daemon=True).start()
        before, self.at_key = sim.X11Route._right_before_the_key, None

        def hooked(route, text, target):
            before(route, text, target)
            self.at_key = self.state(target)
        sim.X11Route._right_before_the_key = hooked

    def _listen(self):
        while True:
            event = self._far.next_event()
            if event.type == self.X.KeyPress:
                self.far.append(event.detail)

    def name(self, window):
        """`window` or the first one around it that has a name."""
        while hasattr(window, 'query_tree'):
            try:
                if window.get_wm_name():
                    return window.get_wm_name()
                window = window.query_tree().parent
            except Exception as error:
                return type(error).__name__
        return str(window)

    def state(self, target=None):
        root = self.here.screen().root
        active = root.get_full_property(self.here.intern_atom('_NET_ACTIVE_WINDOW'), self.X.AnyPropertyType)
        active = active.value[0] if active and len(active.value) else 0
        focus = self.here.get_input_focus().focus
        return dict(active=active, active_name=self.name(self.here.create_resource_object('window', active))
                    if active else None, focus=getattr(focus, 'id', focus), focus_name=self.name(focus), target=target)

    def paste(self, cell, number):
        lines = self.probe.target.lines
        start, heard, far = self.state(), len(lines), len(self.far)
        self.at_key = None
        result = self.probe.cell(cell, number)
        say(keys=dict(number=number, pasted=result['pasted'], start=start, at_key=self.at_key,
                      target_window=self.probe.window, target_got=[each['key'] for each in lines[heard:] if 'key' in each],
                      far_got=self.far[far:],
                      keyboard=self.keyboard() if result['pasted'] != 'right' else None))
        return result

    def keyboard(self):
        """Is it somebody's alone? (Asked only after a failure: the question itself moves the focus for a moment.)"""
        answer = self.here.screen().root.grab_keyboard(
            False, self.X.GrabModeAsync, self.X.GrabModeAsync, self.X.CurrentTime)
        self.here.ungrab_keyboard(self.X.CurrentTime)
        self.here.sync()
        return {self.X.GrabSuccess: 'free', self.X.AlreadyGrabbed: 'GRABBED'}.get(answer, str(answer))


def start_late(probe):
    """The client comes after the target, and its window with the focus."""
    client, probe.program = probe.program, 'none'
    probe.start()
    probe.program = client
    probe.far, probe.others, title = base.start_rdp(client)
    base.window_named(title)


def who_gets_the_keys(probe, rounds):
    """No paste of ours at all: the target starts 0 to 0.5 s after the client, so that both windows come at about the
    same time; seconds later the target is activated, and xdotool presses Ctrl+V twice. Does the target get them?"""
    client, probe.program = probe.program, 'none'
    probe.start()
    probe.far, others, title = base.start_rdp(client)
    watch, viewer, missed = Keys(probe), others[-1], 0
    for number in range(rounds):
        for each in (viewer, probe.target):
            each.end()
        time.sleep(0.5)
        wait_s = number % 26 * 0.02
        viewer = base.Child(viewer.process.args, talks=False)
        time.sleep(wait_s)
        probe.target = base.Child(probe.target.process.args)
        time.sleep(2.5)
        base.window_named(title)
        probe.window = base.window_named('probe target')
        lines, far, before = probe.target.lines, len(watch.far), watch.state()
        subprocess.run(['xdotool', 'windowactivate', '--sync', probe.window], timeout=30, check=True)
        for _ in range(2):
            subprocess.run(['xdotool', 'key', 'ctrl+v'], check=True)
            time.sleep(0.3)
        got = [each['key'] for each in lines if 'key' in each].count(118)
        row = dict(number=number, wait_s=wait_s, target_got=got, far_got=watch.far[far:], before=before,
                   state=watch.state())
        if got != 2:
            missed += 1
            row['keyboard'] = watch.keyboard()
        say(**row)
    say(summary='who gets the keys', rounds=rounds, missed=missed)


def count(values):
    return {str(value): values.count(value) for value in dict.fromkeys(values)}


def ask_summary(client, rows):
    for kind in dict.fromkeys(row['kind'] for row in rows):
        mine = [row for row in rows if row['kind'] == kind]
        changed, firsts, seconds, times = [], [], [], []
        for row in mine:
            for name, (what, ms) in row.get('first', {}).items():
                again = row['second'].get(name, ('not asked', 0))[0]
                firsts.append('came' if what.endswith('bytes') else what)
                seconds.append('came' if again.endswith('bytes') else again)
                times.append(ms)
                if firsts[-1] != seconds[-1]:
                    changed.append((row['number'], row['gap'], name, what, again))
        both = [tuple(sorted('came' if what.endswith('bytes') else what for what, _ms in row['both'].values()))
                for row in mine if 'both' in row]
        say(summary=client, kind=kind, copies=len(mine), offered=count([row['offered'] for row in mine]),
            listed=count([' '.join(row.get('listed', [])) for row in mine]), first=count(firsts),
            second=count(seconds), changed=changed, together=count(both),
            ms=[round(statistics.median(times), 1), max(times)] if times else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('what', choices=('ask', 'paste', 'keys'))
    parser.add_argument('--client', choices=('xfreerdp', 'remmina', 'none'), required=True)
    parser.add_argument('--kinds', default='text,html,picture,picture-bmp,files,refuses,answers-late')
    parser.add_argument('--target', choices=('here', 'far'), default='here')
    parser.add_argument('--delay-ms', type=int, default=0)
    parser.add_argument('--rounds', type=int, default=10)
    parser.add_argument('--late', type=float, default=0, metavar='SECONDS',
                        help='start the client after the target, and paste SECONDS after its window is there')
    options = parser.parse_args()
    if 'DBUS_SESSION_BUS_ADDRESS' not in os.environ:        # a session bus of our own
        os.execvp('dbus-run-session', ['dbus-run-session', '--', sys.executable, '-B', *sys.argv])
    os.environ['DISPLAY'] = base.start_x_server(
        ['Xvfb', '-screen', '0', '1280x900x24', '-nolisten', 'tcp', '-noreset'])
    os.environ.update(XDG_SESSION_TYPE='x11', QT_QPA_PLATFORM='offscreen', NO_AT_BRIDGE='1',
                      XDG_RUNTIME_DIR='/tmp/run', XAUTHORITY=os.devnull)
    os.makedirs('/tmp/run', mode=0o700, exist_ok=True)
    sys.path.insert(0, base.SRC)
    if options.delay_ms:
        base.RDP_PORT = network(options.delay_ms / 1000)
    probe, status = base.Probe(options.client), 1
    try:
        if options.what == 'keys':
            who_gets_the_keys(probe, options.rounds)
            os._exit(0)
        if options.late:
            start_late(probe)
            time.sleep(options.late)
        else:
            probe.start(here=options.target == 'here')
        # always with a client and the target here: a run that lost 20 pastes could not say where the keys went
        recorded = options.what == 'paste' and options.client != 'none' and options.target == 'here'
        paste = Keys(probe).paste if recorded else probe.cell
        kinds = options.kinds.split(',')
        if options.what == 'ask':
            rows = []
            for kind in kinds:
                for number in range(options.rounds):
                    rows += [ask_round(probe, options.client, kind, number, gap, False) for gap in GAPS_S]
                    rows.append(ask_round(probe, options.client, kind, number, 0.3, True))
            ask_summary(options.client, rows)
        else:
            cells = kinds if options.client == 'none' else [f'far-{kind}' for kind in kinds]
            results = [paste(cell, number) for number in range(options.rounds) for cell in cells]
            base.summary(f'{options.client}, target {options.target}', results, {}, probe.alive())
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
