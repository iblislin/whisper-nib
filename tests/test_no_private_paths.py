# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
This repository is public, so no tracked text file may name a private path of the maintainer's
workstation: the home directory of the maintainer's login, or the scratch folder the agent
sessions write to. Every file `git ls-files` lists is read and checked, with a positive control
on a temporary file and a negative one on a placeholder path (those stay allowed).

Run:  python -m unittest tests.test_no_private_paths -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Joined from pieces, so that this file does not contain the strings it looks for.
PRIVATE_PATHS = ('/' + 'home/' + 'ib' + 'lis', '/' + 'tmp/' + 'claude')

# Placeholder home paths in docs and fixtures (/home/user, /home/USER, /home/ubuntu) are not the
# maintainer's and are deliberately not checked.


def tracked_text_files():
    out = subprocess.run(['git', '-C', REPO, 'ls-files'], capture_output=True, text=True,
                         check=True).stdout
    for rel in out.split('\n'):
        if not rel:
            continue
        try:
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                yield rel, f.read()
        except (UnicodeDecodeError, OSError):
            continue    # binary (png, gif, wav, ico), or deleted in the worktree


def private_paths_in(text):
    return [p for p in PRIVATE_PATHS if p in text]


class NoPrivatePaths(unittest.TestCase):
    def test_no_tracked_file_names_a_private_path(self):
        files = list(tracked_text_files())
        self.assertGreater(len(files), 1000, 'control: the sweep reads the tracked text files')
        hits = []
        for rel, text in files:
            found = private_paths_in(text)
            if found:
                hits.append((rel, found))
        self.assertEqual(hits, [])

    def test_the_detector_flags_a_private_path_in_a_temporary_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'probe.txt')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('Run: python ' + PRIVATE_PATHS[0] + '/x.py and ' + PRIVATE_PATHS[1] + '/y\n')
            with open(path, encoding='utf-8') as f:
                text = f.read()
        self.assertEqual(private_paths_in(text), list(PRIVATE_PATHS), 'control: both are flagged')

    def test_a_placeholder_home_path_is_not_flagged(self):
        self.assertEqual(private_paths_in('Run: python /home/user/x.py'), [])
