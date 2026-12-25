# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#310: every place in the program that opens a file to APPEND is listed here, with the limit of
that file or the reason why it needs none. A new one that is not listed fails: a file that only
grows is how whisperwriter.log got as large as it liked.

Found by reading the syntax tree of src/whisperwriter: open() / .open() with a mode holding 'a',
os.O_APPEND, a FileHandler of logging, RotatingTextLog, and line_files.append.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_appending_files
"""
import ast
import collections
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(REPO, 'src', 'whisperwriter')

WITH_RECORDINGS = 'rows of the recordings; a row goes when its recording is pruned or deleted'
USERS_OWN = "the user's own labels and choices, written by hand actions; never thrown away"

# (file, how many places) -> limit or reason
LISTED = {
    ('app_paths.py', 1): 'whisperwriter.log: 2 MB and two old ones (RotatingTextLog)',
    ('debug_trace.py', 1): 'stall-traces.log: 2 MB and two old ones (RotatingTextLog)',
    ('rotating_log.py', 1): 'the class that limits: O_APPEND behind RotatingTextLog',
    ('whispercpp_backend.py', 1): 'whisper-server.log: 2 MB and five old ones',
    ('cursor_trace.py', 1): 'cursor-trace.log: 1 MB and one old one',
    ('audio_stats.py', 2): 'audio-input.log: 512 KB and two old ones (the class and its use)',
    ('decode_log.py', 1): 'decode.jsonl: ' + WITH_RECORDINGS,
    ('transcription.py', 3): 'index.tsv and sessions.tsv, also the row of a late text: ' + WITH_RECORDINGS,
    ('training_exclusion.py', 1): USERS_OWN,
    ('evalset/store.py', 1): USERS_OWN,
    ('ui/correction_panel.py', 1): USERS_OWN,
    ('line_files.py', 1): 'what the ones above write through (#354); each caller is listed itself',
    ('evalset/score.py', 1): 'evalset/runs/: a new file for each scored profile, a line for each clip',
    ('unfinished.py', 1): 'the sign of a recording without a text (#296): one short line, for the first '
                          'failure only; it goes with its text or its recording',
}

HANDLERS = re.compile(r'(FileHandler|^RotatingTextLog)$')


def _name(node):
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, 'id', '')


def appending_places(source):
    """The line numbers in `source` that open a file to append."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr == 'O_APPEND':
            found.append(node.lineno)
        if isinstance(node, ast.ClassDef) and any(HANDLERS.search(_name(b)) for b in node.bases):
            found.append(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        name = _name(node.func)
        if HANDLERS.search(name) or name == '_LogFileHandler':
            found.append(node.lineno)
        elif name == 'append' and isinstance(node.func, ast.Attribute) and _name(node.func.value) == 'line_files':
            found.append(node.lineno)
        elif name == 'open':
            # open(path, mode), io.open(path, mode), path.open(mode)
            modes = node.args[:2] + [k.value for k in node.keywords if k.arg == 'mode']
            if any(isinstance(m, ast.Constant) and isinstance(m.value, str)
                   and re.fullmatch(r'[rwxbt+]*a[rwxbt+]*', m.value) for m in modes):
                found.append(node.lineno)
    return found


def scan():
    found = collections.Counter()
    for folder, _, files in os.walk(PACKAGE):
        for name in files:
            if not name.endswith('.py'):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding='utf-8') as f:
                count = len(appending_places(f.read()))
            if count:
                found[os.path.relpath(path, PACKAGE).replace(os.sep, '/')] = count
    return dict(found)


class EveryAppendedFileHasALimitOrAReason(unittest.TestCase):
    def test_the_scan_finds_each_way_of_appending(self):
        for source in ("open(p, 'a')", "open(p, mode='ab')", "io.open(p, 'a+')",
                       "path.open('a')", 'os.open(p, os.O_WRONLY | os.O_APPEND)',
                       'logging.handlers.RotatingFileHandler(p)', 'logging.FileHandler(p)',
                       'RotatingTextLog(p)', 'line_files.append(p, text)'):
            self.assertEqual(len(appending_places(source)), 1, source)
        for source in ("open(p)", "open(p, 'rb')", "open(p, 'w')", "open('a.txt', 'r')", 'rows.append(p)'):
            self.assertEqual(appending_places(source), [], source)

    def test_every_place_is_listed(self):
        listed = dict(LISTED.keys())
        self.assertEqual(
            scan(), listed,
            'a file is appended to that this test does not list (or a listed one is gone): give '
            'it a size limit, or say why it needs none')

    def test_every_entry_says_why(self):
        for key, reason in LISTED.items():
            self.assertTrue(reason.strip(), key)


if __name__ == '__main__':
    unittest.main()
