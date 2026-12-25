#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#263, Linux: does a dictation go through, and does the user's clipboard come back, while a clipboard manager
or a remote desktop program works on the same X server?

Everything runs in a container (x11_managers.Dockerfile), on X servers of its own; the program is started for
real, our real InputSimulator pastes with a real key into a GTK window. From a checkout:

  docker build --build-arg RUN_UID=$(id -u) -t x11-managers - < tools/clipboard-probe/x11_managers.Dockerfile
  docker run --rm --user $(id -u) -v $PWD/src:/src:ro -v $PWD/tools/clipboard-probe:/probe:ro \\
      x11-managers --program copyq --rounds 10 > copyq.jsonl

  --program NAME   see PROGRAMS; `none` and the planted ones (bad-...) are the controls
  --cells A,B      only these (CELLS); --list shows both
Each line of the output is one paste, as JSON; the last one is the summary. The texts are made up.

The controls come first: `none` must be right everywhere, also with `--cells refuses,answers-late` (a notice has to
come), and every bad-... must be found. `sleeper` must come out as not measured, `reader` as measured and right. If
not, the other rows say nothing. A row counts only when `measured` is true in the summary, and `shown_by` says how we
know that the program was there at all. (A dialog of the program in its place looks green as well.)

`virgin` is a dictation into a clipboard that never had an owner, in a fresh home: one container for each.
"""
import argparse
import collections
import json
import os
import re
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import threading
import time
import traceback
import zlib

HERE = os.path.abspath(__file__)
SRC = os.environ.get('PROBE_SRC', '/src')
SETTLE_S = 0.8          # after the user's copy: a manager reads it, perhaps takes it over
AFTER_S, LONG_AFTER_S = 5.0, 15.0
NEWER_S = 0.2
LATIN = 'deaf-latin'    # the same with a text that x11vnc can read (it asks for Latin-1 only)
CELLS = ('text', 'slow', 'deaf','picture', 'html', 'files', 'secret', 'empty', 'double', 'newer')
DEAF = 'deaf'           # the program in front ignores Ctrl+V: is another one's reading taken for the paste?
MARK = 'x-kde-passwordManagerHint'
REMOTE_CELLS = ('by-hand', 'text', 'slow', 'double', 'newer', 'far-text', 'far-picture')
LOSSES = ('refuses', 'answers-late', 'incr', 'too-large', 'ends')


def say(**what):
    print(json.dumps(what, ensure_ascii=False), flush=True)


# -- the parts that run as processes of their own ----------------------------------------------------

def png(seed, side=200):
    """A real picture (a manager may decode it), about 120 KB."""
    import random
    rows = b''.join(b'\0' + random.Random(f'{seed}{y}').randbytes(side * 3) for y in range(side))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', side, side, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows, 0)) + chunk(b'IEND', b''))


def content_of(kind, tag):
    from whisperwriter.x11_loan import text_content
    text = f'{tag} 使用者的內容'
    if kind == 'picture':
        return {'image/png': ('image/png', 8, png(tag))}
    if kind == 'html':
        return {'text/html': ('text/html', 8, f'<table><tr><td>{tag}</td><td>表格</td></tr></table>'.encode()),
                **text_content(text)}
    if kind == 'files':
        uri = f'file:///home/probe/{tag}.txt'
        return {'text/uri-list': ('text/uri-list', 8, f'{uri}\r\n'.encode()),
                'x-special/gnome-copied-files': ('x-special/gnome-copied-files', 8, f'copy\n{uri}'.encode()),
                **text_content(f'/home/probe/{tag}.txt')}
    if kind == 'picture-bmp':           # GTK programs offer both; xrdp carries only BMP
        side = 60
        pixels = tag.encode().ljust(side * 3, b'.') + bytes(range(180)) * (side - 1)
        header = struct.pack('<2sIHHIIiiHHIIiiII', b'BM', 54 + len(pixels), 0, 0, 54,
                             40, side, side, 1, 24, 0, len(pixels), 2835, 2835, 0, 0)
        return {'image/png': ('image/png', 8, png(tag, side)), 'image/bmp': ('image/bmp', 8, header + pixels)}
    if kind == 'secret':
        return {'x-kde-passwordManagerHint': ('x-kde-passwordManagerHint', 8, b'secret'), **text_content(text)}
    if kind == 'incr':
        return text_content(text + 'x' * 3_000_000)
    if kind == 'too-large':
        return {'image/png': ('image/png', 8, bytes(210_000_000))}
    return text_content(text)


def offer_of(kind, tag):
    """What x11_clipboard.read() has to find of it when nobody has touched it."""
    from whisperwriter.clipboard_types import LOST, TEXT, worth_keeping
    if kind == 'refuses':
        return None                     # it gives nobody anything, so there is nothing to keep
    if kind == 'too-large':
        return LOST
    content = content_of(kind, tag)
    names = worth_keeping(list(content))
    if all(name in TEXT for name in names):
        return content['UTF8_STRING'][2].decode()
    return {name: content[name] for name in names}


# -- the verdicts (RULE of the measurement: docs/clipboard-programs.md) ---------------------------------

def judge_back(offer, before, after, words):
    """What is on the clipboard at the end. `offer`: what the user's program offered (None: nothing);
    `before`: what was there right before the paste. `words`: {'old': its mark in the texts, ...}."""
    text = after if isinstance(after, str) else (after or {}).get('UTF8_STRING', ('', 8, b''))[2].decode()
    if words['dictated'] in text or words['second'] in text:
        return 'THE DICTATION'
    if words['newer'] in text:
        return 'newer'
    if 'dictated-' in text or 'second-' in text:
        return 'AN OLDER DICTATION'
    if after == offer:
        return 'right'
    if offer is None and 'old-' in text:
        return 'an older text'          # the program's own doing, and the user's text
    if after == before:
        return 'changed before the dictation'
    if words['old'] in text:
        return 'only its text'
    return 'nothing' if after is None else 'something else'


def judge_notice(cell, pasted, back, notices):
    """Was the user told exactly when something was lost?"""
    has_it = pasted in ('right', 'other characters')       # (what the remote program makes of Chinese: by-hand)
    if {'PasteNotRead', 'PasteOvertaken'} & set(notices) and has_it or 'ClipboardNotKept' in notices and back == 'right':
        return 'FALSE NOTICE'
    not_pasted = not has_it and not (cell == 'newer' and pasted == 'newer')
    not_back = back not in ('right', 'an older text', 'changed before the dictation') and not (
        cell == 'newer' and back == 'newer')
    return 'SILENT LOSS' if (not_pasted or not_back) and not notices else 'right'


def play_owner(kind, tag):
    """The program the user copies in. It takes the clipboard at a line on its standard input."""
    sys.path.insert(0, SRC)
    from whisperwriter import x11_loan
    content = content_of(kind, tag)

    def asked(target, process):
        found = content.get(target)
        say(asked=target, by=x.name_of(process), process=process, at=time.monotonic())
        if kind == 'answers-late':
            time.sleep(1.5)
        return None if kind == 'refuses' else found
    x = x11_loan.X11(asked, lambda: say(lost=True))
    print('ready', flush=True)
    sys.stdin.readline()
    ok = x.take(content, x.now())
    say(taken=ok)
    x.serve()


def play_bad(what):
    """The planted managers: what the probe has to find, or (`sleeper`, `reader`) must not find."""
    sys.path.insert(0, SRC)
    from whisperwriter import x11_clipboard, x11_loan
    held, changed = [None], [None]
    x = x11_loan.X11(lambda target, _process: (held[0] or {}).get(target), lambda: None)
    print('ready', flush=True)
    seen = x.changes
    while True:
        event = x.event(0.02)
        if event is not None:
            x._handle(event)
        if x.changes != seen:
            seen = x.changes
            owner = x.display.get_selection_owner(x.clipboard)
            if not owner and what == 'restorer' and held[0]:
                x.take(held[0], x.now())
                seen = x.changes
            if owner in (x.window, 0) or what == 'sleeper':
                continue
            if what in ('reader', 'restorer'):
                text = x11_clipboard.read_text(1)
                if isinstance(text, str) and text != x11_clipboard.LOST:
                    held[0] = x11_loan.text_content(text)
            elif what == 'replace':
                held[0] = x11_loan.text_content('BAD')
                x.take(held[0], x.now())
                seen = x.changes
            else:
                changed[0] = time.monotonic()
                x11_clipboard.read_text(1)
        if changed[0] and what == 'clear' and time.monotonic() > changed[0] + 1:
            x.let_go(x.now())
            changed[0] = None
        if changed[0] and what == 'fight' and time.monotonic() > changed[0] + 0.3:
            if x.display.get_selection_owner(x.clipboard) != x.window:
                text = x11_clipboard.read_text(1)
                held[0] = x11_loan.text_content(text if isinstance(text, str) else 'BAD')
            x.take(held[0], x.now())
            changed[0] = time.monotonic()


def play_target():
    """The window in front: a GTK text field. Lines on standard input: `clear`, `delay SECONDS`."""
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import GLib, Gtk
    delay = [0.0]
    window, field = Gtk.Window(title='probe target'), Gtk.Entry()
    window.set_default_size(500, 60)
    window.add(field)
    field.connect('changed', lambda *_: say(shows=field.get_text(), at=time.monotonic()))

    def key(_field, event):
        say(key=event.keyval)
        if event.keyval in (ord('v'), ord('V')):
            if delay[0] < 0:
                return True             # deaf
            time.sleep(delay[0])        # busy, as an Electron program is
        return False
    field.connect('key-press-event', key)

    def order(channel, _condition):
        # (not readline(): it keeps a second line in its buffer, and nobody is called for that one)
        orders = os.read(channel.fileno(), 4096).decode()
        if not orders:
            Gtk.main_quit()
        for line in orders.splitlines():
            if line == 'clear':
                field.set_text('')
            else:
                delay[0] = float(line.split()[1])
            say(done=line)
        return True
    GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP, order)
    window.show_all()
    say(ready=True)
    Gtk.main()


# -- the programs ------------------------------------------------------------------------------------

LIB = '/usr/lib/x86_64-linux-gnu'
PLANTED = ('bad-replace', 'bad-clear', 'bad-fight', 'bad-restorer', 'sleeper', 'reader')
# name: the commands that start it, in order
PROGRAMS = {
    'none': [],
    **{name: [[sys.executable, '-B', HERE, '--play', 'bad', name.removeprefix('bad-')]] for name in PLANTED},
    'xfce4-clipman': [['xfce4-clipman']],
    'xfce4-panel': [['xfconf-query', '-c', 'xfce4-panel', '-p', '/panels', '-n', '-a', '-t', 'int', '-s', '1'],
                    ['xfconf-query', '-c', 'xfce4-panel', '-p', '/panels/panel-1/plugin-ids', '-n', '-a',
                     '-t', 'int', '-s', '1'],
                    ['xfconf-query', '-c', 'xfce4-panel', '-p', '/plugins/plugin-1', '-n', '-t', 'string',
                     '-s', 'xfce4-clipman-plugin'],
                    ['xfce4-panel']],
    'clipit': [['clipit.real']],        # (the name of Debian's; /usr/bin/clipit there only says that it is gone)
    'copyq': [['copyq']],
    'diodon': [['diodon']],
    'gpaste': [['gpaste-client', 'start']],
    'qlipper': [['qlipper']],
    'autocutsel': [['autocutsel', '-selection', 'CLIPBOARD'], ['autocutsel', '-selection', 'PRIMARY']],
    'kdeconnect': [['kdeconnectd']],
    'xfsettingsd': [['xfsettingsd', '--no-daemon']],
    'mate-settings': [['mate-settings-daemon']],
    'csd-clipboard': [['csd-clipboard']],
    'greenclip': [['greenclip', 'daemon']],
    'clipcat': [['clipcatd', '--no-daemon']],
    'clipmenu': [['clipmenud']],
    'parcellite': [['parcellite']],
    'plasmashell': [['plasmashell']],   # the clipboard of KDE Plasma 6 is a part of it (klipper)
    'fcitx5': [['fcitx5']],
    'xfreerdp': 'rdp', 'remmina': 'rdp',
    'xtigervncviewer': 'vnc', 'xtightvncviewer': 'vnc', 'remmina-vnc': 'vnc', 'krdc': 'vnc',
    'gnome-connections': 'vnc',
    # our own screen, shown to somebody elsewhere
    'x11vnc': 'shown', 'krfb': 'shown',
}
# The program file (/proc/<pid>/exe) of what works on the clipboard, where it is not the name above.
FILES = {
    'gpaste': ('gpaste-daemon',), 'xfce4-panel': ('wrapper-2.0',), 'kdeconnect': ('kdeconnectd',),
    'mate-settings': ('mate-settings-daemon',), 'clipcat': ('clipcatd',), 'xfreerdp': ('xfreerdp3', 'xfreerdp'),
    'remmina-vnc': ('remmina',), 'clipit': ('clipit', 'clipit.real'), 'clipmenu': ('clipmenud', 'clipserve'),
}
START_S = {'plasmashell': 40, 'kdeconnect': 20}      # how long a program needs before it looks at the clipboard, where 3 s are too short
PLACES = ['/opt/probe/bin', '/usr/bin', '/usr/libexec', '/usr/libexec/gpaste', LIB, f'{LIB}/libexec',
          f'{LIB}/cinnamon-settings-daemon', f'{LIB}/xfce4/panel']


def found(command):
    path = shutil.which(command[0], path=os.pathsep.join([*PLACES, os.environ['PATH']]))
    if path is None:
        raise SystemExit(f'{command[0]} is not in the image')
    return [path, *command[1:]]


class Child:
    """One of the parts above, or a program; `lines` is what it has said."""

    def __init__(self, command, display=None, talks=True):
        shown = {name: value for name, value in os.environ.items() if name != 'QT_QPA_PLATFORM'}
        if display:
            shown['DISPLAY'] = display
        self.lines, self._ready = [], threading.Event()
        self.process = subprocess.Popen(
            command, env=shown, text=True, stdin=subprocess.PIPE if talks else subprocess.DEVNULL,
            stdout=subprocess.PIPE if talks else LOG, stderr=LOG, start_new_session=True)
        if talks:
            threading.Thread(target=self._read, daemon=True).start()
            if not self._ready.wait(120):
                raise SystemExit(f'{command} did not start')

    def _read(self):
        for line in self.process.stdout:
            line = json.loads(line) if line.startswith('{') else {'ready': True} if line == 'ready\n' else {}
            if line.get('ready'):
                self._ready.set()
            self.lines.append(line)

    def tell(self, order=''):
        self.process.stdin.write(order + '\n')
        self.process.stdin.flush()

    def end(self):
        self.process.kill()
        self.process.wait()


LOG = open('/tmp/programs.log', 'w')
SERVERS = []


def start_x_server(command):
    read_end, write_end = os.pipe()
    SERVERS.append(subprocess.Popen([*command, '-displayfd', str(write_end)], pass_fds=[write_end],
                                    stdout=LOG, stderr=LOG))
    os.close(write_end)
    with open(read_end) as pipe:
        number = pipe.readline().strip()
    if not number:
        raise SystemExit(f'{command[0]} did not start')
    return f':{number}'


def wait_for(condition, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = condition()
        if value:
            return value
        time.sleep(0.02)
    raise SystemExit(f'waited {seconds} s in vain for {what}')


def window_named(name, display=None, kind='--name'):
    shown = {**os.environ, 'DISPLAY': display or os.environ['DISPLAY']}

    def look():
        return subprocess.run(['xdotool', 'search', '--onlyvisible', kind, name], env=shown,
                              capture_output=True, text=True).stdout.split()
    return wait_for(look, 120, f'the window {name}')[-1]


RDP_PORT = 3390         # for the client; x11_rdp.py puts a slow network in between
XRDP = '''[Globals]
ini_version=1
fork=false
port=3390
use_vsock=false
security_layer=tls
crypt_level=high
certificate=/etc/xrdp/cert.pem
key_file=/etc/xrdp/key.pem
autorun=probe
allow_channels=true
max_bpp=32
[Logging]
LogFile=/tmp/xrdp.log
LogLevel=INFO
EnableSyslog=false
[Channels]
rdpdr=false
rdpsnd=false
drdynvc=true
cliprdr=true
rail=false
[probe]
name=probe
lib=libxup.so
username=na
password=na
port=/run/xrdp/sockdir/xrdp_display_NUMBER
chansrvport=/run/xrdp/sockdir/UID/xrdp_chansrv_socket_NUMBER
code=20
'''


def start_rdp(client):
    """xrdp without its login: an Xorg with xorgxrdp and the clipboard's xrdp-chansrv, started by hand."""
    number, home = 20, os.path.expanduser('~')
    os.environ['XRDP_SOCKET_PATH'] = '/run/xrdp/sockdir'
    os.makedirs(f'/run/xrdp/sockdir/{os.getuid()}', mode=0o700, exist_ok=True)
    far = f':{number}'
    SERVERS.append(subprocess.Popen(
        ['/usr/lib/xorg/Xorg', far, '-config', '/etc/X11/xrdp/xorg.conf', '-noreset', '-nolisten', 'tcp',
         '-logfile', '/tmp/xorg.log', '-novtswitch', '-sharevts'], stdout=LOG, stderr=LOG))
    wait_for(lambda: os.path.exists(f'/tmp/.X11-unix/X{number}'), 20, 'the far X server')
    others = [Child(['/usr/sbin/xrdp-chansrv'], far, talks=False)]
    with open('/tmp/xrdp.ini', 'w') as file:
        file.write(XRDP.replace('NUMBER', str(number)).replace('UID', str(os.getuid())))
    others.append(Child(['/usr/sbin/xrdp', '--nodaemon', '--config', '/tmp/xrdp.ini'], far, talks=False))
    time.sleep(1.5)
    if client == 'xfreerdp':
        name = shutil.which('xfreerdp3') or shutil.which('xfreerdp')
        others.append(Child([name, f'/v:127.0.0.1:{RDP_PORT}', '/u:na', '/p:na', '/cert:ignore', '/sec:tls',
                             '+clipboard', '/size:900x600', '/t:far screen'], talks=False))
    else:
        others.append(remmina(home, 'RDP', f'127.0.0.1:{RDP_PORT}', 'security=tls\ncert_ignore=1\n'
                              'username=na\nresolution_mode=2\nresolution_width=900\nresolution_height=600\n'))
        window = window_named('far screen')
        time.sleep(4)                   # it asks for a password, which this xrdp does not look at
        subprocess.run(['xdotool', 'windowactivate', '--sync', window, 'type', 'na'], timeout=30, check=True)
        subprocess.run(['xdotool', 'key', 'Return'], check=True)
        time.sleep(3)
    return far, others, 'far screen'


def remmina(home, protocol, server, more):
    path = f'{home}/far.remmina'
    with open(path, 'w') as file:
        file.write(f'[remmina]\nname=far screen\nprotocol={protocol}\nserver={server}\ndisableclipboard=0\n'
                   f'viewmode=1\nwindow_width=1000\nwindow_height=700\n{more}')
    return Child(['remmina', '-c', path], talks=False)


def start_vnc(client):
    far = start_x_server(['Xtigervnc', '-geometry', '900x600', '-depth', '24', '-SecurityTypes', 'None',
                          '-rfbport', '5999', '-AlwaysShared'])
    others = [Child(['tigervncconfig', '-nowin'], far, talks=False)]
    time.sleep(1)
    if client == 'remmina-vnc':
        others.append(remmina(os.path.expanduser('~'), 'VNC', '127.0.0.1:5999', 'quality=9\ncolordepth=32\n'))
        return far, others, 'far screen'
    if client.startswith('xt'):
        others.append(Child(found([client, '127.0.0.1::5999']), talks=False))
        return far, others, 'TigerVNC|TightVNC'
    others.append(Child(found([client, 'vnc://127.0.0.1:5999']), talks=False))
    # each asks something at its first start: KRDC the settings of the connection, Connections shows a tour
    title, question, answer = {'krdc': ('vnc://', 'Host Configuration', 'Return'),
                               'gnome-connections': ('^Connections$', '^gnome-connections$', 'Escape')}[client]
    window = window_named(question)
    subprocess.run(['xdotool', 'windowactivate', '--sync', window], timeout=30, check=True)
    subprocess.run(['xdotool', 'key', answer], timeout=30, check=True)
    time.sleep(3)
    return far, others, title


def start_shown(server):
    """A VNC server for our own display, with a viewer on another one."""
    if server == 'x11vnc':
        command = ['x11vnc', '-forever', '-nopw', '-quiet', '-rfbport', '5998']
    else:
        command = ['krfb', '--nodialog']
        with open(os.path.expanduser('~/.config/krfbrc'), 'w') as file:
            file.write('[Security]\nallowUnattendedAccess=true\naskOnConnect=false\nnoWallet=true\n'
                       '[TCP]\nport=5998\nuseDefaultPort=false\n[MainWindow]\nstartMinimized=true\n')
    others = [Child(found(command), talks=False)]
    time.sleep(5)
    away = start_x_server(['Xvfb', '-screen', '0', '1300x920x24', '-nolisten', 'tcp', '-noreset'])
    others.append(Child(found(['xtigervncviewer', '127.0.0.1::5998']), away, talks=False))
    time.sleep(3)
    return others


# -- one paste ---------------------------------------------------------------------------------------

class Changes(threading.Thread):
    """Every new owner of the clipboard on our display: (when, process, program)."""

    def __init__(self):
        super().__init__(daemon=True)
        from whisperwriter import x11_loan
        self.seen, self._x = [], x11_loan.X11(lambda *_: None, lambda: None)

    def run(self):
        while True:
            event = self._x.event(None)
            if event is not None and event.type == self._x._change:
                process = self._x.owner()
                self.seen.append((time.monotonic(), process,
                                  self._x.name_of(process) if process else 'nobody'))


class Probe:
    def __init__(self, program, mark=False):
        self.program, self.mark, self.others, self.far = program, mark, [], None
        self.window = None

    def hold_the_empty_clipboard(self):
        give_back = self.loans.Clipboard._give_back

        def held(clipboard, given_up, loan, moment):
            if loan.saved is not None:
                return give_back(clipboard, given_up, loan, moment)
            if given_up() or loan is not clipboard._loan or moment is None and not clipboard._owner:
                return False
            clipboard._owner = loan.back = clipboard._x.take({}, moment)
            if loan.back:
                loan.content = {}
            return loan.back
        self.loans.Clipboard._give_back = held

    def mark_the_dictation(self):
        """As if WhisperNib offered it with KDE's mark for secrets."""
        loans, begin, asked = self.loans, self.loans.Loan.__init__, self.loans.Clipboard._asked

        def marked(loan, *arguments):
            begin(loan, *arguments)
            loan.content = {MARK: (MARK, 8, b'secret'), **loan.content}

        def answer(clipboard, target, process):
            if target != MARK or target not in clipboard._loan.content:
                return asked(clipboard, target, process)
            clipboard._loan.asked(process, False)           # the mark alone is not the text
            return clipboard._loan.content[MARK]
        loans.Loan.__init__, loans.Clipboard._asked = marked, answer

    def start(self, here=False):
        """`here`: the target is on our own display, although a remote desktop runs."""
        from whisperwriter import input_simulation as sim, x11_clipboard, x11_loan
        from whisperwriter.utils import ConfigManager
        self.sim, self.reading, self.loans = sim, x11_clipboard, x11_loan
        self.lines, self.reported = [], []
        ConfigManager.get_config_value = classmethod(
            lambda cls, *keys: {'input_method': 'clipboard'}.get(keys[-1], 0))
        ConfigManager.console_print = classmethod(lambda cls, line: self.lines.append(line))
        sim.blocked_reason = lambda: None
        sim.InputSimulator._report_paste = lambda _typist, error: self.reported.append(type(error).__name__)
        self.changes = Changes()
        self.changes.start()
        Child(['openbox'], talks=False)
        Child(['stalonetray'], talks=False)     # xfce4-clipman ends itself after a minute without a tray
        time.sleep(0.5)
        if self.mark:
            self.mark_the_dictation()
        what, title = PROGRAMS[self.program], 'probe target'
        if what in ('rdp', 'vnc'):
            self.far, self.others, title = (start_rdp if what == 'rdp' else start_vnc)(self.program)
        elif what == 'shown':
            self.others = start_shown(self.program)
        else:
            for command in what:
                self.others.append(Child(found(command), talks=False))
                time.sleep(0.4)
            time.sleep(START_S.get(self.program, 3) if what else 0)     # (none of them says when it is ready)
        if here and self.far:
            # Not both at once: when our window comes 0.04 to 0.08 s after xfreerdp's start, xfreerdp now and then keeps
            # the whole keyboard, although the focus is on our window (x11_rdp.py keys: 9 of 624).
            window_named(title)
            time.sleep(3)
        self.target = Child(['/usr/bin/python3', '-B', HERE, '--play', 'target'], None if here else self.far)
        if here:
            title = 'probe target'
        elif self.far:
            inside = window_named('probe target', self.far)
            subprocess.run(['xdotool', 'windowfocus', inside], env={**os.environ, 'DISPLAY': self.far}, check=True)
            time.sleep(3)
        self.window = window_named(title)
        subprocess.run(['xdotool', 'windowactivate', '--sync', self.window], timeout=30, check=True)
        if self.far and not here:   # some give the keyboard to the picture of the far screen only after a click on it
            subprocess.run(['xdotool', 'mousemove', '--window', self.window, '450', '400', 'click', '1'],
                           timeout=30, check=True)
        if here:
            # as with a user who works in it: Connections keeps the keyboard while the mouse is over its picture
            subprocess.run(['xdotool', 'mousemove', '--window', self.window, '20', '20'], timeout=30, check=True)
            time.sleep(1)
            x, root = self.probe_x(), self.probe_x().display.screen().root
            taken = root.grab_keyboard(False, x.X.GrabModeAsync, x.X.GrabModeAsync, x.X.CurrentTime)
            x.display.ungrab_keyboard(x.X.CurrentTime)
            x.display.sync()
            if taken != x.X.GrabSuccess:
                raise SystemExit('another program has taken the keyboard: no key would come to the target')
        self.typist = sim.InputSimulator()
        time.sleep(1)

    def alive(self):
        return [os.path.basename(each.process.args[0]) for each in self.others if each.process.poll() is None]

    def is_program(self, process, name):
        """Is this process the program itself, not something it has started (a dialog)?"""
        if self.program in PLANTED:
            return process == self.others[0].process.pid
        return name in FILES.get(self.program, (self.program,))

    def owner(self, kind, tag, display=None):
        return Child([sys.executable, '-B', HERE, '--play', 'owner', kind, tag], display)

    def names(self, content):
        """What a content is, for the table."""
        if content is None:
            return 'nothing'
        if content == self.loans.LOST:
            return 'LOST'
        return 'text' if isinstance(content, str) else '+'.join(sorted(content))

    def paste(self, text, thread_too=True):
        self.typist.target_window_id = self.window

        def work():
            try:
                self.typist.typewrite(text)
            except Exception as error:
                self.reported.append(f'raised {type(error).__name__}')
        thread = threading.Thread(target=work)
        thread.start()
        return thread

    def by_hand(self, number):
        """The user copies a text here and pastes it with the keys, without WhisperNib: what the remote program
        cannot do at all is not our fault."""
        self.target.tell('delay 0')
        self.target.tell('clear')
        time.sleep(0.5)
        shown, mark = len(self.target.lines), f'old-by-hand{number}.'
        owner = self.owner('text', mark)
        owner.tell()
        time.sleep(SETTLE_S * 2)
        subprocess.run(['xdotool', 'windowactivate', '--sync', self.window], timeout=30, check=True)
        subprocess.run(['xdotool', 'key', 'ctrl+v'], timeout=30, check=True)
        time.sleep(3)
        texts = [line['shows'] for line in self.target.lines[shown:] if line.get('shows')]
        owner.end()
        result = dict(program=self.program, cell='by-hand', number=number, pasted=(
            'nothing' if not texts else 'right' if texts[-1] == offer_of('text', mark) else 'other characters'
            if mark in texts[-1] else 'something else'), back='-', notice='-', program_seen=[], notices=[], changes=0,
            late_changes=0, delay_ms=None, read_by=[], old_read_by=[])
        say(**result)
        return result

    def cell(self, cell, number):
        if cell == 'by-hand':
            return self.by_hand(number)
        far = cell.startswith('far-')
        kind = {'slow': 'text', DEAF: 'text', LATIN: 'text', 'double': 'text', 'newer': 'text',
                'ends': 'text', 'far-twice': 'text', 'far-busy': 'answers-late'}.get(cell, cell.removeprefix('far-'))
        mark = f'{cell}{number}.'       # (the dot: text1 is not text10)
        words = {word: f'{word}-{mark}' for word in ('old', 'dictated', 'second', 'newer')}
        old, new, second, newer = words.values()
        began = len(self.changes.seen)
        new_text, second_text = f'{new} {"one" if cell == LATIN else "口述一"}。'.replace(
            '。', '' if cell == LATIN else '。'), f'{second} 口述二。'
        orders = len(self.target.lines)
        self.target.tell(f'delay {({"slow": 1, DEAF: -1, LATIN: -1}).get(cell, 0)}')
        self.target.tell('clear')
        wait_for(lambda: {'done': 'clear'} in self.target.lines[orders:], 10, 'the empty field')
        self.lines.clear()
        self.reported.clear()
        waiting = self.owner('text', newer) if cell == 'newer' else None
        owner = offer = None
        if cell == 'empty':
            self.probe_x().let_go(self.x.now())
        elif cell == 'virgin':
            if self.changes.seen:
                raise SystemExit('somebody has had the clipboard before the first dictation')
        else:
            offer = offer_of(kind, old)
            owner = self.owner(kind, old, self.far if far else None)
            owner.tell()
        time.sleep(self.copied * (3 if far else 1))
        # (not a far one: the first to read it is the program, as with the user)
        before = None if far else self.reading.read(8)
        offered = self.changes.seen[-1][2] if self.changes.seen else None
        if cell == 'far-busy':          # another program has asked, and has no answer yet
            subprocess.Popen(['xclip', '-selection', 'clipboard', '-o', '-t', 'UTF8_STRING'],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.2)
        other = self.ask_just_before_us() if cell == 'far-twice' else None
        if cell == 'ends':
            owner.end()
            time.sleep(0.5)
        shown, last = len(self.target.lines), self.sim._x11_clipboard.last()
        started = time.monotonic()
        thread = self.paste(new_text)

        def loan_sent():
            loan = self.sim._x11_clipboard.last()
            return loan if loan is not last and loan is not None and loan.key_at else None
        loan = wait_for(loan_sent, 20, 'the key')
        if waiting is not None:
            time.sleep(max(0, loan.key_at + NEWER_S - time.monotonic()))
            waiting.tell()
        thread.join(30)
        loans = [loan]
        if cell == 'double':
            self.paste(second_text).join(30)
            loans.append(self.sim._x11_clipboard.last())
        key_at = loans[-1].key_at or loan.key_at        # (None: the second paste sent no key)
        time.sleep(max(0, key_at + (LONG_AFTER_S if cell == 'text' else AFTER_S) - time.monotonic()))
        for later in threading.enumerate():
            if later.name == 'clipboard-later':
                later.join(20)
        after = self.reading.read(8)
        texts = [(line['at'], line['shows']) for line in list(self.target.lines)[shown:] if line.get('shows')]
        pasted = texts[-1][1] if texts else ''
        changes = [each for each in list(self.changes.seen) if each[0] > key_at]
        wanted = new_text + (second_text if cell == 'double' else '')
        if far:                         # what the program has read, when it is the user's
            before = loan.saved
            datas = [before.encode()] if isinstance(before, str) else [
                data for _type, _size, data in before.values()] if isinstance(before, dict) else []
            if any(old.encode() in data for data in datas):
                offer = before
        back = judge_back(offer, before, after, words)
        # the marks alone, in their order: a program that has no Chinese carries them all the same
        marks = re.findall(r'(?:old|dictated|second|newer)-[a-z-]+\d+\.', pasted)
        came = ('right' if pasted == wanted else 'newer' if newer in marks else
                'THE OLD CLIPBOARD' if old in marks else 'nothing' if not pasted else
                'other characters' if marks == re.findall(r'[a-z]+-[a-z-]+\d+\.', wanted) else
                f'other: {pasted[:60]}')
        readers = {(process, name) for each in loans for process, name in each._names.items()}
        readers |= {(line['process'], line['by']) for line in (owner.lines if owner else ()) if 'by' in line}
        seen = [word for word, who in (
            ('read', readers), ('owned', {each[1:] for each in self.changes.seen[began:]}))
            if any(self.is_program(*each) for each in who)]
        result = dict(
            program=self.program, cell=cell, number=number, pasted=came,
            back=back, notice=judge_notice(cell, came, back, self.reported), program_seen=seen,
            running=self.alive(),
            before=self.names(before), after=self.names(after), held_by=offered, notices=list(self.reported),
            changes=len(changes), late_changes=sum(each[0] > key_at + 10 for each in changes),
            delay_ms=round((texts[0][0] - loan.key_at) * 1000) if texts else None,
            before_key_ms=round((loan.key_at - started) * 1000),
            read_by=sorted({name for each in loans for name in each._names.values()}),
            old_read_by=sorted({line['by'] for line in owner.lines if 'by' in line}) if owner else [],
            last_owner=self.changes.seen[-1][2] if self.changes.seen else None,
            log=[line for line in self.lines if line.startswith('Clipboard')])
        if other is not None:
            result['other_asker'] = other()
        say(**result)
        for each in (owner, waiting):
            if each is not None:
                each.end()
        return result

    def ask_just_before_us(self):
        """Another program asks for the text between our question for the types and our first one for a content.
        Returns what says how that went."""
        reading, names = self.reading, self.reading._names
        asker = reading._Reader(20, 'CLIPBOARD')
        target, asked = asker.atom('UTF8_STRING'), []

        def hooked(reader):
            listed = names(reader)
            if not asked:
                asker.window.convert_selection(asker.clipboard, target, asker.property, asker.X.CurrentTime)
                asker.display.sync()        # the server has passed it on before our question comes
                asked.append(True)
            return listed
        reading._names = hooked

        def result():
            reading._names = names
            try:
                asker.end = time.monotonic() + 1
                event = asker.wait(lambda each: each.type == asker.X.SelectionNotify)
                return 'came' if event.property else 'REFUSED'
            except reading.Late:
                return 'NO ANSWER' if asked else 'NEVER ASKED'
            finally:
                asker.close()
        return result

    x, copied = None, SETTLE_S

    def session_manager(self):
        """Who owns CLIPBOARD_MANAGER (freedesktop's clipboard manager specification)?"""
        x = self.probe_x()
        window = x.display.get_selection_owner(x.atom('CLIPBOARD_MANAGER'))
        return x.name_of(x.process_of(window.id)) if window else None

    def probe_x(self):
        if self.x is None:
            self.x = self.loans.X11(lambda *_: None, lambda: None)
        return self.x

    def history(self):
        """What the program has kept: the marks of our texts in its files, and in what it lists itself."""
        listed = []
        if self.program == 'copyq':
            listed = [subprocess.run(['copyq', 'eval', 'for (i=0;i<size();++i) print(str(read(i)) + "\\n")'],
                                     capture_output=True, env=shown_env()).stdout]
        elif self.program == 'gpaste':
            listed = [subprocess.run(['gpaste-client', 'history', '--oneline'], capture_output=True,
                                     env=shown_env()).stdout]
        for each in self.others:
            if each.process.poll() is None:
                os.killpg(each.process.pid, signal.SIGTERM)
        time.sleep(2)
        for top in (os.path.expanduser('~'), os.environ['XDG_RUNTIME_DIR']):
            for place, _folders, files in os.walk(top):
                for path in (os.path.join(place, name) for name in files):
                    try:
                        if os.path.isfile(path):        # (parcellite keeps a pipe there: opening it waits)
                            with open(path, 'rb') as file:
                                listed.append(file.read())
                    except OSError:
                        pass
        counts = collections.Counter()
        for data in listed:
            for plain in (data, data.replace(b'\0', b'')):
                here = collections.Counter(re.findall(rb'(?:old|dictated|second|newer)-[a-z-]+\d+\.', plain))
                for mark, count in here.items():
                    counts[mark.decode()] = max(counts[mark.decode()], count)
        return {word: {'texts': sum(mark.startswith(word) for mark in counts),
                       'more than once': sum(mark.startswith(word) and count > 1 for mark, count in counts.items())}
                for word in ('old', 'dictated', 'second')} | {
                    'secret': sum('secret' in mark and mark.startswith('old') for mark in counts)}


def shown_env():
    return {name: value for name, value in os.environ.items() if name != 'QT_QPA_PLATFORM'}


def summary(program, results, history, alive, session_manager=None, ended=None):
    cells = {}
    history = history or {'old': {'texts': 0}, 'dictated': {'texts': 0}}
    shown = [name for name, yes in (
        ('it read or owned the clipboard', any(each['program_seen'] for each in results)),
        ('its files hold our texts', history['old']['texts'] or history['dictated']['texts']),
        ('it is the clipboard manager of the session',
         session_manager in FILES.get(program, (program,)))) if yes]
    for name in dict.fromkeys(each['cell'] for each in results):
        rows = [each for each in results if each['cell'] == name]
        delays = [each['delay_ms'] for each in rows if each['delay_ms'] is not None]
        cells[name] = dict(
            n=len(rows), pasted=dict(collections.Counter(each['pasted'] for each in rows)),
            back=dict(collections.Counter(each['back'] for each in rows)),
            notice=dict(collections.Counter(each['notice'] for each in rows)),
            notices=dict(collections.Counter(notice for each in rows for notice in each['notices'])),
            program_seen=sum(bool(each['program_seen']) for each in rows),
            changes=[min(each['changes'] for each in rows), max(each['changes'] for each in rows)],
            late_changes=max(each['late_changes'] for each in rows),
            delay_ms=[round(statistics.median(delays)), max(delays)] if delays else None)
    say(summary=program, measured=program == 'none' or bool(shown), shown_by=shown, ended=ended,
        session_manager=session_manager, cells=cells, history=history, alive=alive,
        read_by=sorted({name for each in results for name in each['read_by'] + each['old_read_by']}))


def prepare_the_session():
    """An X server, a home and an environment of our own, on the session bus we were started in."""
    for name in ('WAYLAND_DISPLAY', 'XAUTHORITY'):
        os.environ.pop(name, None)
    os.environ['DISPLAY'] = start_x_server(['Xvfb', '-screen', '0', '1280x900x24', '-nolisten', 'tcp', '-noreset'])
    os.environ.update(XDG_SESSION_TYPE='x11', QT_QPA_PLATFORM='offscreen', NO_AT_BRIDGE='1',
                      XDG_RUNTIME_DIR='/tmp/run', GTK_USE_PORTAL='0')
    os.makedirs('/tmp/run', mode=0o700, exist_ok=True)
    for folder in ('.config', '.cache', '.local/share'):        # as in any home that is not new
        os.makedirs(os.path.join(os.path.expanduser('~'), folder), exist_ok=True)
    # what the session bus starts (gpaste-daemon) has to know the X server too
    subprocess.run(['dbus-update-activation-environment', 'DISPLAY', 'XDG_SESSION_TYPE', 'XDG_RUNTIME_DIR',
                    'NO_AT_BRIDGE'], check=True, stdout=LOG, stderr=LOG)
    sys.path.insert(0, SRC)


def main():
    if sys.argv[1:2] == ['--play']:
        what, *more = sys.argv[2:]
        return {'owner': play_owner, 'bad': play_bad, 'target': play_target}[what](*more)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--program', choices=PROGRAMS, default='none')
    parser.add_argument('--rounds', type=int, default=10)
    parser.add_argument('--cells')
    parser.add_argument('--beside', action='store_true',
                        help='a remote desktop is open, and the dictation goes into a program here')
    parser.add_argument('--settle', type=float, metavar='SECONDS',
                        help='as if WhisperNib waited so long before the key (CLIPBOARD_SETTLE_DELAY)')
    parser.add_argument('--copied', type=float, metavar='SECONDS', default=SETTLE_S,
                        help='how long before the dictation the user copied something')
    parser.add_argument('--hold-empty', action='store_true',
                        help='a proposal: instead of nobody, we own the empty clipboard and offer nothing')
    parser.add_argument('--mark', action='store_true', help=f'offer the dictation with {MARK}')
    parser.add_argument('--list', action='store_true')
    options = parser.parse_args()
    if options.list:
        print('programs:', *PROGRAMS, '\ncells:', *CELLS, 'virgin', *REMOTE_CELLS[-2:], *LOSSES)
        return
    if 'DBUS_SESSION_BUS_ADDRESS' not in os.environ:        # a session bus of our own
        os.execvp('dbus-run-session', ['dbus-run-session', '--', sys.executable, '-B', HERE, *sys.argv[1:]])
    remote = PROGRAMS[options.program] in ('rdp', 'vnc') and not options.beside
    cells = options.cells.split(',') if options.cells else REMOTE_CELLS if remote else CELLS
    prepare_the_session()
    probe, results = Probe(options.program, options.mark), []
    try:
        probe.start(here=options.beside)
        probe.copied = options.copied
        if options.hold_empty:
            probe.hold_the_empty_clipboard()
        if options.settle:
            probe.sim.CLIPBOARD_SETTLE_DELAY = options.settle
        for number in range(options.rounds):
            for cell in cells:
                results.append(probe.cell(cell, number))
        alive, manager = probe.alive(), probe.session_manager()
        ended = {os.path.basename(each.process.args[0]): each.process.poll() for each in probe.others
                 if each.process.poll() is not None}        # before history(), which ends them all
        summary(options.program, results, probe.history(), alive, manager, ended)
    except BaseException:
        traceback.print_exc()
        results = []
    finally:
        for server in SERVERS:
            server.kill()
        sys.stdout.flush()
        os._exit(0 if results else 1)


if __name__ == '__main__':
    main()
