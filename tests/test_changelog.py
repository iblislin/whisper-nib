# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
CHANGELOG.md after a merge. The final version folds the sections of its candidates into one. A branch that is older
than that brings them back without a conflict, as it happened on 2026-12-30 with 0.5.0-rc.10 and -rc.11.

Run:  python -m unittest tests.test_changelog
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import re
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEADING = re.compile(r'^## (\d+\.\d+\.\d+)(-rc\.\d+)?$', re.M)


def returned(text):
    """The headings of candidates that stand over their final version, and those that stand twice. (Under it, as
    history, the candidates of 0.3.x still are.)"""
    found = [m.groups() for m in HEADING.finditer(text)]
    return [version + (candidate or '') for i, (version, candidate) in enumerate(found)
            if (candidate and (version, None) in found[i:]) or (version, candidate) in found[:i]]


def from_version(text, version):
    """The section of `version` and everything under it."""
    return text[re.search(rf'^## {re.escape(version)}$', text, re.M).start():]


class TheChangelog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'CHANGELOG.md'), encoding='utf-8', newline='') as f:
            cls.text = f.read().replace('\r\n', '\n')

    def test_no_candidate_of_a_final_version_has_a_section_and_none_stands_twice(self):
        self.assertEqual(returned(self.text), [])

    def test_control_both_are_found(self):
        text = '## 0.6.0-rc.1\n\n## 0.5.0-rc.11\n- x\n\n## 0.5.0-rc.10\n## 0.5.0\n\n## 0.4.3\n\n## 0.4.3\n## 0.4.3-rc.1\n'
        self.assertEqual(returned(text), ['0.5.0-rc.11', '0.5.0-rc.10', '0.4.3'])

    def test_what_was_released_is_as_in_its_tag(self):
        """From the newest final version down. Changed on purpose? Then say it in the section of the next version."""
        newest = next(version for version, candidate in HEADING.findall(self.text) if not candidate)
        done = subprocess.run(['git', '-C', REPO, 'show', f'v{newest}:CHANGELOG.md'], capture_output=True)
        if done.returncode:
            self.skipTest(f'no tag v{newest} here')
        released = done.stdout.decode('utf-8').replace('\r\n', '\n')
        self.assertEqual(from_version(self.text, newest), from_version(released, newest))


if __name__ == '__main__':
    unittest.main()
