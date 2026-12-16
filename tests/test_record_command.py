# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`--record toggle|start|stop` (#49): what the running program does with the request, and the source
install's way of sending it. The AppImage's way is in tests/test_linux_packaging.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import socket
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import main, record_command  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


class Recorder:
    def __init__(self, events):
        self.events, self.running = events, True

    def isRunning(self):
        return self.running

    def stop_recording(self):
        self.events.append('stop')
        self.running = False


class Host:
    """The parts of the application the request goes through, a real one or a sketch of it."""
    on_ipc_ready = main.WhisperWriterApp.on_ipc_ready
    request_recording = main.WhisperWriterApp.request_recording
    carry_out_recording = main.WhisperWriterApp.carry_out_recording
    open_correction_popup = toggle_correction_popup = show_window = None      # would raise

    def __init__(self):
        self.events, self.result_thread, self._last_activation = [], None, float('-inf')

    def on_activation(self):
        self.events.append('start')
        self.result_thread = Recorder(self.events)


class TheProgram(unittest.TestCase):
    def setUp(self):
        self.now, self.locked = 100.0, False
        for target, name, value in (
                (main.time, 'monotonic', lambda: self.now),
                (main.session_lock, 'is_locked', lambda: self.locked),
                (ConfigManager, 'console_print', lambda message: None)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.host = Host()

    def ask(self, *words, seconds=5):
        for word in words:
            self.now += seconds
            sock = mock.Mock()
            sock.canReadLine.return_value = True
            sock.readLine.return_value = f'{word}\n'.encode()
            self.host.on_ipc_ready(sock)
            sock.disconnectFromServer.assert_called_once_with()
        worker = getattr(self.host, '_record_worker', None)
        if worker:
            self.addCleanup(worker.close)
            self.assertTrue(worker.drain(20))
        return self.host.events

    def test_toggle_starts_and_ends(self):
        self.assertEqual(self.ask('record-toggle', 'record-toggle', 'record-toggle'),
                         ['start', 'stop', 'start'])

    def test_start_and_stop_do_one_thing_each(self):
        self.assertEqual(self.ask('record-stop'), [])
        self.assertEqual(self.ask('record-start', 'record-start'), ['start'])
        self.assertEqual(self.ask('record-stop', 'record-stop'), ['start', 'stop'])

    def test_a_key_pressed_and_let_go_at_once_still_ends_the_recording(self):
        self.assertEqual(self.ask('record-start', 'record-stop', seconds=0.01), ['start', 'stop'])

    def test_a_held_key_that_repeats_is_one_toggle(self):
        self.ask('record-toggle')
        self.assertEqual(self.ask('record-toggle', seconds=0.6), ['start'])
        self.assertEqual(self.ask(*['record-toggle'] * 30, seconds=0.04), ['start'])
        self.assertEqual(self.ask('record-toggle'), ['start', 'stop'])          # the control

    def test_nothing_starts_while_the_screen_is_locked_but_a_recording_can_be_ended(self):
        for ending in ('record-stop', 'record-toggle'):
            with self.subTest(ending=ending):
                self.host.events.clear()
                self.locked = True
                self.assertEqual(self.ask('record-toggle', 'record-start'), [])
                self.locked = False
                self.assertEqual(self.ask('record-toggle'), ['start'])
                self.locked = True
                self.assertEqual(self.ask(ending), ['start', 'stop'])
                self.assertEqual(self.ask('record-toggle'), ['start', 'stop'])

    def test_nobody_knows_about_the_lock_goes_on(self):
        self.locked = None
        self.assertEqual(self.ask('record-toggle'), ['start'])

    def test_the_programs_own_hotkey_on_the_same_key_does_not_end_what_it_began(self):
        self.host.on_activation()
        self.host._last_activation = self.now + 5
        self.assertEqual(self.ask('record-toggle'), ['start'])

    def test_another_word_is_not_a_command(self):
        self.assertEqual(self.ask('record', 'record-now', 'record-toggle x'), [])

    def test_both_sides_know_the_same_words(self):
        self.assertEqual(tuple(f'record-{word}' for word in record_command.COMMANDS),
                         main.RECORD_REQUESTS)


# The program's own server with a real client: one that sends a line and one that says nothing.
SERVER = '''
import os, socket, sys, time
sys.path.insert(0, sys.argv[1])
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication
from whisperwriter import main
app, W, asked = QApplication([]), main.WhisperWriterApp, []
main.IPC_CLIENT_DEADLINE_MS = 50
class Host(QObject):
    start_ipc_server, on_ipc_connection = W.start_ipc_server, W.on_ipc_connection
    on_ipc_ready, request_recording = W.on_ipc_ready, asked.append
host = Host()
host.start_ipc_server()
def connect():
    client = socket.socket(socket.AF_UNIX)
    client.connect(os.environ['WHISPERWRITER_IPC_NAME'])
    client.setblocking(False)
    return client
def closed(client):
    try:
        return client.recv(1) == b''
    except BlockingIOError:
        return False
speaks, silent = connect(), connect()
speaks.sendall(b'record-stop\\n')
end = time.monotonic() + 30
while not (closed(speaks) and closed(silent)) and time.monotonic() < end:
    app.processEvents()
print(asked, closed(speaks), closed(silent))
host.ipc_server.close()
'''


@unittest.skipIf(sys.platform == 'win32', 'a Unix socket')
class TheSocket(unittest.TestCase):
    def test_a_silent_client_is_dropped_and_nothing_is_printed(self):
        with tempfile.TemporaryDirectory(prefix='rs-') as folder:
            done = subprocess.run([sys.executable, '-c', SERVER, os.path.join(REPO, 'src')],
                                  capture_output=True, text=True, timeout=120,
                                  env=dict(os.environ, WHISPERWRITER_IPC_NAME=os.path.join(folder, 's')))
        self.assertEqual(done.stdout.splitlines()[-1], "['record-stop'] True True", done.stderr)
        self.assertNotIn('libpyside', done.stderr)


class TheSourceInstall(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='rc-')
        self.addCleanup(shutil.rmtree, self.folder)
        self.path = os.path.join(self.folder, 's')

    def run_launcher(self, *args):
        venv = os.path.join(self.folder, 'venv', 'bin')
        os.makedirs(venv, exist_ok=True)
        python = os.path.join(venv, 'python')
        if not os.path.exists(python):
            os.symlink(sys.executable, python)
        return subprocess.run([os.path.join(REPO, 'bin', 'whispernib'), '--record', *args],
                              capture_output=True, text=True, timeout=60,
                              env={'PATH': '/usr/bin:/bin', 'HOME': self.folder,
                                   'WHISPERNIB_VENV': os.path.dirname(venv),
                                   'WHISPERWRITER_IPC_NAME': self.path})

    @unittest.skipIf(sys.platform == 'win32', 'a POSIX launcher')
    def test_the_launcher_sends_the_line(self):
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(self.path)
            server.listen()
            server.settimeout(20)
            for word in record_command.COMMANDS:
                done = self.run_launcher(word)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
                client, _address = server.accept()
                with client:
                    self.assertEqual(client.recv(100), f'record-{word}\n'.encode())

    @unittest.skipIf(sys.platform == 'win32', 'a POSIX launcher')
    def test_no_program_and_a_wrong_word_are_said(self):
        done = self.run_launcher('toggle')
        self.assertEqual(done.returncode, 1)
        self.assertIn('not running', done.stderr)
        self.assertEqual([self.run_launcher(*wrong).returncode for wrong in ((), ('now',), ('stop', 'x'))],
                         [2, 2, 2])

    def test_it_loads_no_qt(self):
        code = (f'import sys; sys.path.insert(0, {os.path.join(REPO, "src")!r}); '
                'from whisperwriter import record_command as r; r.main(["stop"]); '
                'print([m for m in sys.modules if m.startswith("PySide6")])')
        done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, WHISPERWRITER_IPC_NAME=self.path))
        self.assertEqual(done.stdout.strip(), '[]')


if __name__ == '__main__':
    unittest.main()
