#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#263, Linux: paste into a real Chromium window whose page is held up when the paste key comes, as an
Electron program that is busy is. How often does it get the dictated text, how often the old clipboard?

  chromium_x11.py [--src DIR] [--pastes 50] [--hold-ms 1000] [--browser chromium|firefox|.../electron]

Everything runs on an X server of its own (Xvfb), with a throwaway browser profile; the display it is
started from is never touched. --src: the src/ directory whose InputSimulator pastes, to compare two
versions. The texts are made up. Needs Xvfb, xclip and xdotool, and the program's Python environment.

  --also COMMAND   (may be repeated) a program to run on that display too: a window manager, a clipboard
                   manager
  --ask COMMAND    a shell command to run at the end, to see that a clipboard manager did read
  --picture        the user has a picture on the clipboard, once, before all the pastes
  --no-sandbox     for a browser inside a container
"""
import argparse
import collections
import http.server
import os
import queue
import shlex
import subprocess
import sys
import tempfile
import threading
import time

PAGE = '''<!doctype html><title>paste target</title><textarea id=t autofocus></textarea><script>
const t = document.getElementById('t');
addEventListener('keydown', e => {
  if (e.key !== 'Control') return;
  const end = performance.now() + HOLD;
  while (performance.now() < end);
});
t.addEventListener('paste', e => {
  const text = e.clipboardData.getData('text/plain');
  e.preventDefault();
  fetch('/pasted', {method: 'POST', body: text});
});
fetch('/ready', {method: 'POST', body: ''});
</script>'''


# not a real picture, but nobody here opens it
PICTURE = b'\x89PNG\r\n\x1a\n' + bytes(range(256)) * 2000


def server(hold_ms, heard):
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = PAGE.replace('HOLD', str(hold_ms)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = self.rfile.read(int(self.headers['Content-Length'] or 0)).decode()
            self.send_response(204)
            self.end_headers()
            heard.put((self.path, body))

        def log_message(self, *_):
            pass
    made = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Page)
    threading.Thread(target=made.serve_forever, daemon=True).start()
    return made.server_port


def command(browser, profile, address, more=()):
    name = os.path.basename(browser)
    if name == 'firefox':
        return [browser, '--no-remote', '--profile', profile, address]
    chromium = [f'--user-data-dir={profile}', '--no-first-run', '--ozone-platform=x11', '--disable-gpu',
                '--password-store=basic', '--window-size=600,400', *more]
    if name != 'electron':
        return [browser, *chromium, address]
    app = os.path.join(profile, 'app')
    os.mkdir(app)
    with open(os.path.join(app, 'package.json'), 'w') as file:
        file.write('{"name": "target", "version": "1.0.0", "main": "main.js"}')
    with open(os.path.join(app, 'main.js'), 'w') as file:
        file.write("const {app, BrowserWindow} = require('electron');"
                   f"app.whenReady().then(() => new BrowserWindow({{width: 600, height: 400}}).loadURL('{address}'));")
    return [browser, *chromium, app]


def start_x_server():
    read_end, write_end = os.pipe()
    process = subprocess.Popen(['Xvfb', '-displayfd', str(write_end), '-screen', '0', '1024x768x24',
                                '-nolisten', 'tcp', '-noreset'], pass_fds=[write_end],
                               stderr=subprocess.DEVNULL)
    os.close(write_end)
    with open(read_end) as pipe:
        number = pipe.readline().strip()
    if not number:
        raise SystemExit('Xvfb did not start')
    return process, f':{number}'


def copy(data, *arguments):
    subprocess.run(['xclip', '-selection', 'clipboard', '-i', *arguments], input=data,
                   stdout=subprocess.DEVNULL, check=True)


def paste(*arguments):
    return subprocess.run(['xclip', '-selection', 'clipboard', '-o', *arguments], capture_output=True,
                          timeout=10).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--src', default=os.path.join(os.path.dirname(__file__), '..', '..', 'src'))
    parser.add_argument('--pastes', type=int, default=50)
    parser.add_argument('--hold-ms', type=int, default=1000)
    parser.add_argument('--browser', default='chromium')
    parser.add_argument('--also', action='append', default=[], metavar='COMMAND')
    parser.add_argument('--ask', metavar='COMMAND')
    parser.add_argument('--picture', action='store_true')
    parser.add_argument('--no-sandbox', action='store_true')
    options = parser.parse_args()

    x_server, display = start_x_server()
    for name in ('WAYLAND_DISPLAY', 'DBUS_SESSION_BUS_ADDRESS', 'XAUTHORITY'):
        os.environ.pop(name, None)
    os.environ.update(DISPLAY=display, XDG_SESSION_TYPE='x11', QT_QPA_PLATFORM='offscreen')
    sys.path.insert(0, os.path.abspath(options.src))
    from whisperwriter import input_simulation
    from whisperwriter.utils import ConfigManager
    ConfigManager.get_config_value = classmethod(
        lambda cls, *keys: {'input_method': 'clipboard'}.get(keys[-1], 0))
    ConfigManager.console_print = classmethod(lambda cls, line: print('   ', line))
    input_simulation.blocked_reason = lambda: None
    problems = []
    for name in ('_report_paste', '_paste_not_read'):       # now, and before #257
        setattr(input_simulation.InputSimulator, name, lambda self, error: problems.append(error))

    heard, browser, others = queue.Queue(), None, []
    results = collections.Counter()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        try:
            for each in options.also:
                shown = {name: value for name, value in os.environ.items() if name != 'QT_QPA_PLATFORM'}
                others.append(subprocess.Popen(shlex.split(each), stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL, env=shown))
                time.sleep(3)               # (none of them says when it is ready)
            browser = subprocess.Popen(
                command(options.browser, profile, f'http://127.0.0.1:{server(options.hold_ms, heard)}/',
                        ['--no-sandbox'] * options.no_sandbox),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            heard.get(timeout=60)
            window = subprocess.run(['xdotool', 'search', '--sync', '--onlyvisible', '--name', 'paste target'],
                                    capture_output=True, text=True, timeout=30, check=True).stdout.split()[0]
            subprocess.run(['xdotool', 'windowfocus', '--sync', window], timeout=30, check=True)
            typist = input_simulation.InputSimulator()
            typist.target_window_id = window
            if options.picture:
                copy(PICTURE, '-t', 'image/png')
            for number in range(options.pastes):
                old, new = f'old {number}', f'dictated {number}'
                if not options.picture:
                    copy(old.encode())
                thread = threading.Thread(target=typist.typewrite, args=(new,))
                thread.start()
                try:
                    _path, got = heard.get(timeout=options.hold_ms / 1000 + 10)
                except queue.Empty:
                    got = None
                thread.join()
                for later in threading.enumerate():
                    if later.name == 'clipboard-later':
                        later.join()
                results[{new: 'the dictated text', old: 'THE OLD CLIPBOARD', None: 'nothing'}.get(
                    got, 'SOMETHING ELSE, an earlier dictation?')] += 1
                results['old content back afterwards'] += (
                    paste('-t', 'image/png') == PICTURE if options.picture else paste() == old.encode())
            for other in others:
                results[f'{" ".join(other.args)} still runs'] = other.poll() is None
            if options.ask:
                print('   ', options.ask, '->', subprocess.run(
                    options.ask, shell=True, capture_output=True, text=True, timeout=30).stdout.strip()[-300:])
        finally:
            if browser is not None:
                browser.terminate()
                browser.wait(30)
            for other in others:
                other.kill()
            x_server.kill()
            x_server.wait()
    print(f'{options.pastes} pastes, page held up for {options.hold_ms} ms:', dict(results),
          f'reported as not pasted: {len(problems)}')


if __name__ == '__main__':
    main()
