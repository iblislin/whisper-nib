#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85 spike: can text pasted into each program be found again and replaced over AT-SPI?

Runs INSIDE the container of run.sh (own X server, own session bus) and refuses to run elsewhere:
it types, uses the clipboard and switches accessibility on.

  matrix.py [--mode default|enabled|reader|forced] [--before plain|emoji] [--only NAME[,NAME]]
            [--repeat N] [--out FILE] [--shots DIR]

mode: what the programs are told before they start. default: nothing; enabled: the session's
org.a11y.Status.IsEnabled is true; reader: ScreenReaderEnabled as well (what a running screen reader
sets); forced: IsEnabled and each program's own switch.

What a program shows is read back independently of AT-SPI: Ctrl+A, Ctrl+C, xclip. Where its caret
really is: a typed `|`. One JSON line per program; no text, only verdicts, counts and times.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
import traceback
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import atspi  # noqa: E402
import span  # noqa: E402
from span import Refused  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser('~')
# What is in the field before the paste; the emoji tells code points from UTF-16 units.
BEFORE = {'plain': '前文abc ', 'emoji': '前文😀abc '}
PASTED = '今天天氣很好,我們去散步。'
FIXED = '今天天氣很好,我們一起去公園散步吧。'
SECRET = 'not-a-real-password'

PAGE = 'file://' + os.path.join(HERE, 'page.html')
CHROMIUM = ['chromium-browser', '--no-sandbox', '--no-first-run', '--disable-gpu', '--password-store=basic',
            f'--user-data-dir={HOME}/chromium']
FIREFOX = ['firefox', '--no-remote', '--profile', f'{HOME}/firefox', '--new-window']
TARGET = ['python3', os.path.join(HERE, 'target.py')]
FORCE_CHROMIUM = ['--force-renderer-accessibility']
FORCE_ENV = {'GNOME_ACCESSIBILITY': '1', 'QT_LINUX_ACCESSIBILITY_ALWAYS_ON': '1',
             'ACCESSIBILITY_ENABLED': '1'}

# name: (command, extra arguments in forced mode, kind)
PROGRAMS = {
    'gtk3-textview': (TARGET + ['gtk3', 'text'], [], 'text'),
    'gtk4-textview': (TARGET + ['gtk4', 'text'], [], 'text'),
    'qt6-plaintextedit': (TARGET + ['qt', 'text'], [], 'text'),
    'mousepad': (['mousepad'], [], 'text'),
    'gnome-text-editor': (['gnome-text-editor', '--standalone'], [], 'text'),
    'kwrite': (['kwrite', f'{HOME}/note.txt'], [], 'text'),
    'chromium-textarea': (CHROMIUM + [f'--app={PAGE}#textarea'], FORCE_CHROMIUM, 'text'),
    'chromium-editable': (CHROMIUM + [f'--app={PAGE}#editable'], FORCE_CHROMIUM, 'text'),
    'vscodium': (['codium', '--no-sandbox', '--disable-gpu', '--password-store=basic',
                  '--skip-welcome', '--skip-release-notes', '--disable-workspace-trust',
                  f'{HOME}/note.txt'], FORCE_CHROMIUM, 'text'),
    'firefox-textarea': (FIREFOX + [f'{PAGE}#textarea'], [], 'text'),
    'firefox-editable': (FIREFOX + [f'{PAGE}#editable'], [], 'text'),
    'libreoffice-writer': (['soffice', '--writer', '--norestore', '--nologo', '--nofirststartwizard'],
                           [], 'text'),
    'xterm': (['xterm', '-e', 'cat'], [], 'terminal'),
    'xfce4-terminal': (['xfce4-terminal', '--disable-server', '-x', 'cat'], [], 'terminal'),
    'konsole': (['konsole', '-e', 'cat'], [], 'terminal'),
    'gtk3-password': (TARGET + ['gtk3', 'password'], [], 'password'),
    'gtk4-password': (TARGET + ['gtk4', 'password'], [], 'password'),
    'qt6-password': (TARGET + ['qt', 'password'], [], 'password'),
    'chromium-password': (CHROMIUM + [f'--app={PAGE}#password'], FORCE_CHROMIUM, 'password'),
    'firefox-password': (FIREFOX + [f'{PAGE}#password'], [], 'password'),
}

# Seconds from the window until the program can be used.
STARTS_SLOWLY = {'codium': 15, 'soffice': 12, 'firefox': 6, 'chromium-browser': 6}


def xdo(*args):
    return subprocess.run(['xdotool', *map(str, args)], capture_output=True, text=True).stdout.strip()


def key(*keys):
    xdo('key', '--clearmodifiers', '--delay', 30, *keys)
    time.sleep(0.15)


def clipboard(text=None):
    if text is None:
        out = subprocess.run(['xclip', '-selection', 'clipboard', '-o'], capture_output=True,
                             text=True, timeout=5)
        return out.stdout if out.returncode == 0 else None
    subprocess.run(['xclip', '-selection', 'clipboard', '-i'], input=text, text=True, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def paste(text, chord='ctrl+v'):
    clipboard(text)
    time.sleep(0.15)
    key(chord)
    time.sleep(0.25)


def shown():
    """What the program shows, by its own copy; the caret moves."""
    clipboard('(nothing was copied)')
    key('ctrl+a')
    key('ctrl+c')
    time.sleep(0.2)
    return (clipboard() or '').rstrip('\n')


def clear():
    key('ctrl+a')
    key('Delete')


def family(pid):
    """`pid` and its descendants."""
    out = subprocess.run(['ps', '-eo', 'pid=,ppid='], capture_output=True, text=True).stdout
    children = {}
    for line in out.splitlines():
        child, parent = map(int, line.split())
        children.setdefault(parent, []).append(child)
    todo, seen = [pid], set()
    while todo:
        p = todo.pop()
        seen.add(p)
        todo += children.get(p, [])
    return seen


def ms(function, *args):
    begin = time.perf_counter()
    result = function(*args)
    return result, round((time.perf_counter() - begin) * 1000, 1)


def verdict(function, *args):
    """'ok', the reason of the refusal, or the failed call."""
    try:
        function(*args)
        return 'ok'
    except Refused as error:
        return error.reason
    except atspi.CallFailed as error:
        return str(error)


class Run:
    def __init__(self, bus, pids, result, before):
        self.bus, self.pids, self.r, self.before = bus, pids, result, before

    def field(self):
        field, self.visited = atspi.wait_focused(self.bus, self.pids, 5)
        return field

    def fresh(self, text=PASTED, before=None):
        """An empty field, `before`, `text` pasted; (field, anchor)."""
        clear()
        paste(self.before if before is None else before)
        paste(text)
        field = self.field()
        return field, span.remember(field, text)

    def scenario(self, name, function):
        try:
            self.r[name] = function()
        except Refused as error:
            self.r[name] = f'refused: {error.reason}'
        except atspi.CallFailed as error:
            self.r[name] = f'failed: {error}'

    # -- the scenarios ---------------------------------------------------------------------

    def describe(self):
        field = self.field()
        if field is None:
            return None
        self.r['role'], self.r['editable'] = field.role(), atspi.EDITABLE in field.states()
        self.r['interfaces'] = sorted(field.interfaces() & {'Text', 'EditableText'})
        (_, visited), took = ms(atspi.focused, self.bus, self.pids)
        self.r['find_focus'] = {'nodes': visited, 'ms': took}
        return field

    def replace_with(self, method):
        """Replace at once by `method`; is the text right, the caret, and what does undo do?"""
        field, anchor = self.fresh()
        took = self.replace_by(method, field, anchor)
        result = dict(self.marked(self.before + FIXED, ''), ms=took)
        # undo, from a second replacement without the typed character
        self.replace_by(method, *self.fresh())
        result['undo_steps'] = None
        for step in range(1, 5):
            key('ctrl+z')
            if shown() == self.before + PASTED:
                result['undo_steps'] = step
                break
        return result

    @staticmethod
    def replace_by(method, field, anchor):
        """Replace the anchor's text; the milliseconds until the program shows it, for 'select'
        without the clipboard's 150 ms and the time the key takes to send."""
        waited = 0

        def paste_over():
            nonlocal waited
            begin = time.perf_counter()
            clipboard(FIXED)
            time.sleep(0.15)
            xdo('key', '--clearmodifiers', 'ctrl+v')
            waited = time.perf_counter() - begin

        begin = time.perf_counter()
        if method == 'edit':
            span.replace(field, anchor, FIXED)
        else:
            span.replace_by_paste(field, anchor, FIXED, paste_over)
        took = time.perf_counter() - begin - waited
        time.sleep(0.2)
        return round(took * 1000, 1)

    @staticmethod
    def marked(front, back):
        """Type `|` where the caret really is: does the text say front + back, and is it between?"""
        key('bar')
        text = shown()
        return {'text': text.replace('|', '') == front + back, 'caret': text == front + '|' + back}

    def moved(self, method):
        """The user put the caret at the front, typed, and is still there."""
        field, anchor = self.fresh()
        key('ctrl+Home')
        xdo('type', 'xy')
        time.sleep(0.2)
        self.replace_by(method, field, anchor)
        return self.marked('xy', self.before + FIXED)

    def typed_on(self, method):
        """The user went on typing behind the pasted text."""
        field, anchor = self.fresh()
        xdo('type', 'xy')
        time.sleep(0.2)
        self.replace_by(method, field, anchor)
        return self.marked(self.before + FIXED + 'xy', '')

    def changed(self):
        """A character inside the pasted text was changed (autocorrect): must be refused."""
        field, anchor = self.fresh()
        key('Left', 'Left', 'BackSpace')
        xdo('type', 'z')
        time.sleep(0.2)
        same_length = verdict(span.locate, field, anchor)
        xdo('type', 'z')
        time.sleep(0.2)
        return [same_length, verdict(span.locate, field, anchor)]

    def twice(self):
        """The same text is there twice and the field changed: must be refused."""
        field, anchor = self.fresh(before=PASTED)
        key('ctrl+Home')
        xdo('type', 'x')
        time.sleep(0.2)
        return verdict(span.locate, field, anchor)

    def other_window(self):
        """Another window had the focus in between: is it the same field again?"""
        field, anchor = self.fresh()
        window = xdo('getactivewindow')
        other = subprocess.Popen(TARGET + ['gtk3', 'text'], stderr=subprocess.DEVNULL)
        end = time.monotonic() + 10
        while xdo('getactivewindow') == window and time.monotonic() < end:
            time.sleep(0.1)
        meanwhile = xdo('getactivewindow') != window
        xdo('windowactivate', '--sync', window)
        time.sleep(0.5)
        other.kill()
        other.wait()
        again = self.field()
        return {'left': meanwhile, 'found': again is not None and verdict(span.locate, again, anchor)}

    def text(self):
        paste('x')                              # a program that ignores the paste shows here
        self.r['paste_arrives'] = shown() == 'x'
        for method in ('edit', 'select'):
            self.scenario(method, lambda: self.replace_with(method))
            self.scenario(method + '_moved', lambda: self.moved(method))
            self.scenario(method + '_typed_on', lambda: self.typed_on(method))
        self.scenario('changed_must_refuse', self.changed)
        self.scenario('twice_must_refuse', self.twice)
        self.scenario('other_window', self.other_window)

    def repeat(self, method, times):
        """The two scenarios with a moved caret, again and again: how often is the text right?"""
        count = Counter()
        for n in range(times):
            scenario = (self.moved, self.typed_on)[n % 2]
            try:
                got = scenario(method)
                count['right' if got['text'] and got['caret'] else
                      'caret-wrong' if got['text'] else 'WRONG'] += 1
            except Refused as error:
                count[error.reason] += 1
            except atspi.CallFailed as error:
                count[str(error)] += 1
        self.r[f'repeat_{method}'] = dict(count)

    def terminal(self):
        paste(PASTED, 'shift+Insert')
        self.scenario('remember', lambda: verdict(span.remember, self.field(), PASTED))

    def password(self):
        xdo('type', SECRET)
        time.sleep(0.3)
        field = self.field()
        self.bus.calls.clear()
        self.r['remember'] = verdict(span.remember, field, SECRET)
        self.r['text_reads'] = self.bus.calls['GetText']
        # What the program would have given to a careless reader: only whether, never what.
        try:
            self.r['secret_exposed'] = field.read(0, field.count()) == SECRET
        except atspi.CallFailed as error:
            self.r['secret_exposed'] = str(error)


def stop(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    except ProcessLookupError:
        pass


def try_program(bus, name, mode, shots, before_text, repeat):
    command, extra, kind = PROGRAMS[name]
    if mode == 'forced':
        command = command[:1] + extra + command[1:]
    env = dict(os.environ, **(FORCE_ENV if mode == 'forced' else {}))
    before = xdo('search', '--onlyvisible', '--name', '.').split()
    process = subprocess.Popen(command, env=env, start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    result = {'program': name, 'mode': mode, 'before': before_text}
    try:
        end = time.monotonic() + 40
        window = None
        while window is None and time.monotonic() < end:
            time.sleep(0.3)
            new = [w for w in xdo('search', '--onlyvisible', '--name', '.').split()
                   if w not in before]
            active = xdo('getactivewindow')
            window = active if active in new else None
        if window is None:
            return dict(result, error='no window')
        time.sleep(STARTS_SLOWLY.get(command[0], 1.5))
        if command[0] == 'soffice':
            # Its objects are made when somebody first asks for them, and one made after the page got
            # the focus does not say that it has it: ask, then give the focus again with a click.
            atspi.focused(bus)
            xdo('mousemove', 600, 400, 'click', 1)
            time.sleep(0.5)
        # The process that owns the window, as the program itself would have to ask: `codium` is a
        # script that starts the editor and ends.
        owner = xdo('getwindowpid', window)
        run = Run(bus, family(int(owner) if owner else process.pid), result, BEFORE[before_text])
        field = run.describe()
        if shots:
            subprocess.run(['import', '-window', 'root', os.path.join(shots, f'{name}-{mode}.png')])
        if field is None:
            result['error'] = 'no focused object on the accessibility bus'
        elif repeat:
            for method in ('edit', 'select') if 'EditableText' in result['interfaces'] else ('select',):
                run.repeat(method, repeat)
        else:
            getattr(run, kind)()
    finally:
        stop(process)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--mode', choices=('default', 'enabled', 'reader', 'forced'),
                        default='enabled')
    parser.add_argument('--before', choices=tuple(BEFORE), default='plain')
    parser.add_argument('--repeat', type=int, default=0,
                        help='only replace, this many times, and count how often it was right')
    parser.add_argument('--only', default='')
    parser.add_argument('--out')
    parser.add_argument('--shots')
    options = parser.parse_args()
    if os.environ.get('A11Y_PROBE_CONTAINER') != '1':
        sys.exit('matrix.py types and uses the clipboard: run it with run.sh, in its container')
    open(f'{HOME}/note.txt', 'w').close()
    os.makedirs(f'{HOME}/firefox', exist_ok=True)
    atspi.set_status('IsEnabled', options.mode != 'default')
    atspi.set_status('ScreenReaderEnabled', options.mode == 'reader')
    bus = atspi.Bus()
    for name in options.only.split(',') if options.only else PROGRAMS:
        try:
            result = try_program(bus, name, options.mode, options.shots, options.before,
                                 options.repeat)
        except Exception as error:              # one program's failure is not the others'
            result = {'program': name, 'mode': options.mode, 'error': type(error).__name__}
            traceback.print_exc()
        line = json.dumps(result, ensure_ascii=False)
        print(line, flush=True)
        if options.out:
            with open(options.out, 'a', encoding='utf-8') as out:
                out.write(line + '\n')


if __name__ == '__main__':
    main()
