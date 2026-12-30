# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#540: nothing with dictated text is written into the log folder (app_paths.log_dir()).

The reason: two notifications of the program ("Please send ...\\logs to the developer") and the guides
("Report a problem") ask people to send that folder, and issues are public.

Every function in src/whispernib that asks for the folder is listed in LISTED, with what it writes there and why
that holds no dictated text. A new one turns the test red until it is named. "Asks for the folder" is, in the syntax
tree: a call of log_dir() or default_log_dir(), a join() that begins with something called log_dir, and the name
LOG_DIR_NAME.

What this cannot see:
- what a listed function writes. The words here are a person's reading; a second file in the same function changes
  nothing. That whisper-server.log has no text is tested in tests/test_whispercpp_intel.py (ServerLogFile);
- a path that is handed on under another name, or a 'logs' that is written out by hand;
- what the programs write that we start (msiexec, whisper-server);
- a user who chooses a folder with other files in it as the log folder (misc.log_dir).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_log_folder
"""
import ast
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(REPO, 'src', 'whispernib')
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import app_paths  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402

NOTHING = 'writes nothing: '
# (file, function) -> what it writes into the folder, and why that holds no dictated text
LISTED = {
    ('app_paths.py', ''): NOTHING + 'the name of the default folder',
    ('app_paths.py', 'default_log_dir'): NOTHING + 'where the folder is',
    ('app_paths.py', 'log_dir'): NOTHING + 'where the folder is',
    ('whispercpp_backend.py', 'ServerLog.__init__'):
        'whisper-server.log: lines of the server, which is never told to print its text, and counts and times of ours',
    ('whispercpp_backend.py', 'WhisperCppBackend.__init__'): 'hands the folder to ServerLog',
    ('whispercpp_backend.py', '_shown_log_dir'): NOTHING + 'the folder in the text of a notification',
    ('audio_stats.py', '_LogFileHandler.__init__'): 'audio-input.log: numbers and the state of the microphone',
    ('audio_stats.py', 'log_path'): NOTHING + 'the path of audio-input.log',
    ('cursor_trace.py', 'CursorTracer.start'): 'cursor-trace.log: names of classes, shapes and numbers, never a text',
    ('debug_trace.py', 'StallDetector.__init__'): 'stall-traces.log: times, and the places in the source of each thread',
    ('debug_trace.py', 'DebugSession.start'): NOTHING + 'the path of stall-traces.log in a message',
    ('debug_trace.py', 'Replay._suppress_side_effects'):
        'THE EXCEPTION: replay-recordings holds the sound and the text of the file that --replay was given. Only a '
        'person who starts the program with that debug flag has it (docs/debug-trace.md)',
    ('updater.py', '_fresh_msi_log'): 'msiexec-update.log and msiexec-update-2.log: Windows Installer about our files',
    ('updater.py', 'install_and_exit'): 'the same two',
    ('updater.py', 'cli_install_main'): 'the same, for the CI',
    ('diagnostics.py', 'precedence_rows'): NOTHING + 'the folder on the diagnostics page',
    ('diagnostics.py', 'path_rows'): NOTHING + 'the folder on the diagnostics page',
    ('main.py', 'WhisperWriterApp.open_log_folder'): NOTHING + 'opens the folder',
    ('main.py', 'WhisperWriterApp.create_tray_icon'): NOTHING + 'the folder in the tray menu',
    ('ui/app_window.py', 'DiagnosticsPage._logs_clicked'): NOTHING + 'opens the folder',
    ('ui/cursor_trace_block.py', 'CursorTraceBlock.open_log_folder'): NOTHING + 'opens the folder',
    ('ui/settings_window.py', 'path_default'): NOTHING + 'the default folder in the settings',
}


def _name(node):
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, 'id', '')


def asks_for_the_folder(node):
    if isinstance(node, ast.Call):
        if _name(node.func) in ('log_dir', 'default_log_dir'):
            return True
        return _name(node.func) == 'join' and bool(node.args) and _name(node.args[0]) == 'log_dir'
    return _name(node) in ('LOG_DIR_NAME', 'default_log_dir')


def functions(source):
    """The names of the functions in `source` that ask for the folder; '' outside of them."""
    found = set()

    def walk(node, inside):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inside = f'{inside}.{node.name}'.lstrip('.')
        if asks_for_the_folder(node):
            found.add(inside)
        for child in ast.iter_child_nodes(node):
            walk(child, inside)
    walk(ast.parse(source), '')
    return found


def scan():
    found = set()
    for folder, _, files in os.walk(PACKAGE):
        for name in files:
            if name.endswith('.py'):
                path = os.path.join(folder, name)
                with open(path, encoding='utf-8') as f:
                    where = os.path.relpath(path, PACKAGE).replace(os.sep, '/')
                    found |= {(where, function) for function in functions(f.read())}
    return found


class NothingDictatedInTheLogFolder(unittest.TestCase):
    def test_the_scan_finds_each_way_of_asking(self):
        for source in ('app_paths.log_dir()', 'log_dir(environ)', 'x = app_paths.default_log_dir()',
                       "os.path.join(log_dir, 'a.log')", "os.path.join(self.log_dir, 'a.log')",
                       'os.path.join(base, LOG_DIR_NAME)', "{'log_dir': app_paths.default_log_dir}"):
            self.assertEqual(functions(source), {''}, source)
        self.assertEqual(functions('class A:\n def b(self):\n  open(log_dir())'), {'A.b'})
        for source in ('log_dir = None', "os.path.join(folder, 'log_dir')", 'recordings_dir()'):
            self.assertEqual(functions(source), set(), source)

    def test_every_place_is_listed(self):
        self.assertEqual(
            scan(), set(LISTED),
            'a function uses the log folder that this test does not list (or a listed one is gone). People are asked '
            'to send that folder: say what is written there and why it holds no dictated text')

    def test_every_entry_says_why(self):
        for key, reason in LISTED.items():
            self.assertGreater(len(reason), 10, key)


class TheProgramsOwnLogIsNotInIt(unittest.TestCase):
    def test_the_log_with_dictated_text_is_not_in_the_folder_that_the_messages_name(self):
        """whispernib.log, its older files and its former name lie beside config.yaml: they can hold dictated text
        (misc.print_to_terminal), and these messages ask for the whole folder."""
        with tempfile.TemporaryDirectory() as data, \
                mock.patch.dict(app_paths._configured, {'log_dir': None}), \
                mock.patch.object(app_paths, 'user_data_dir', lambda _environ=None: data), \
                mock.patch.object(wcpp.sys, 'platform', 'linux'):
            asked_for = app_paths.log_dir()
            for message in (wcpp.cpu_fallback_message(), wcpp.failed_message()):
                self.assertIn(f' {asked_for} ', message)            # the control: the folder is what they name
            for log in (app_paths.app_log_path(), app_paths.former_app_log_path()):
                self.assertNotEqual(os.path.commonpath([asked_for, log]), asked_for, log)
                self.assertEqual(os.path.dirname(log), data)


if __name__ == '__main__':
    unittest.main()
