# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#43: bin/whisper-review-web's "sent" column reads Claude Code's own history file. It is optional
(an absent file is an empty column) and its path is configurable with WHISPER_REVIEW_HISTORY.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_review_web_history

Every file is in a temp dir; the real ~/.claude is never read.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

SCRIPT = os.path.join(REPO, 'bin', 'whisper-review-web')


class ReviewWebHistory(unittest.TestCase):
    def load(self, env):
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in old.items()])
        loader = importlib.machinery.SourceFileLoader('whisper_review_web_under_test', SCRIPT)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_the_default_is_claude_codes_own_file(self):
        saved = os.environ.pop('WHISPER_REVIEW_HISTORY', None)
        if saved is not None:
            self.addCleanup(os.environ.__setitem__, 'WHISPER_REVIEW_HISTORY', saved)
        module = self.load({})
        self.assertEqual(module.HISTORY, os.path.join(os.path.expanduser('~'), '.claude', 'history.jsonl'))

    def test_the_environment_variable_moves_it_and_its_rows_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'h.jsonl')
            with open(path, 'w', encoding='utf-8') as f:
                f.write(json.dumps({'display': 'second', 'timestamp': 2000}) + '\n')
                f.write(json.dumps({'display': 'first', 'timestamp': 1000}) + '\n')
                f.write('not json\n')
                f.write(json.dumps({'display': '', 'timestamp': 3000}) + '\n')
            module = self.load({'WHISPER_REVIEW_HISTORY': path})
            self.assertEqual(module.HISTORY, path)
            self.assertEqual(module.load_history_entries(), [(1000, 'first'), (2000, 'second')])

    def test_an_absent_file_means_no_entries_and_no_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            module = self.load({'WHISPER_REVIEW_HISTORY': os.path.join(tmp, 'nothing-here.jsonl')})
            self.assertEqual(module.load_history_entries(), [])

    def test_the_docstring_says_it_is_optional(self):
        with open(SCRIPT, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('OPTIONAL', text)
        self.assertIn('WHISPER_REVIEW_HISTORY', text)


if __name__ == '__main__':
    unittest.main()
