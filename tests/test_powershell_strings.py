# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""PowerShell parses `$name:` inside a double-quoted string as a scope or drive qualifier
(`$env:PATH`, `$script:x`), so "says $PatchedTree: change it" is a ParserError and the whole
script fails before its first line runs (windows-msi run 50628115259, 2026-12-20: the MSI build
stopped in build-whispercpp.ps1). Write `${name}:` instead. This scans every .ps1 in the repo."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401  (the user-dirs sandbox first: tests/test_user_dirs_bootstrap.py)
import re  # noqa: E402
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# a scope or drive PowerShell does know: these are meant
QUALIFIERS = {'env', 'script', 'global', 'local', 'private', 'using', 'variable', 'function',
              'alias'}
DOUBLE_QUOTED = re.compile(r'"(?:[^"`]|`.)*"')
VAR_COLON = re.compile(r'(?<![`$])\$([A-Za-z_][A-Za-z0-9_]*):')


def offending(text):
    """(line number, variable name) of every `$name:` inside a double-quoted string."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith('#'):
            continue
        for literal in DOUBLE_QUOTED.findall(line):
            for name in VAR_COLON.findall(literal):
                if name.lower() not in QUALIFIERS:
                    found.append((number, name))
    return found


def powershell_files():
    for top, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in ('.git', '.claude', 'node_modules', 'build')]
        for name in files:
            if name.endswith('.ps1'):
                yield os.path.join(top, name)


class DoubleQuotedVariableColon(unittest.TestCase):
    def test_the_check_finds_the_trap_and_allows_the_fixes(self):
        self.assertEqual(offending('throw "says $PatchedTree: change it"'), [(1, 'PatchedTree')])
        self.assertEqual(offending('throw "says ${PatchedTree}: change it"'), [])
        self.assertEqual(offending('"$env:PATH and $script:x"'), [])
        self.assertEqual(offending("'single $quoted: is literal'"), [])

    def test_no_powershell_script_has_it(self):
        files = list(powershell_files())
        self.assertTrue(files, 'no .ps1 file found: the scan did not run')
        problems = []
        for path in files:
            with open(path, encoding='utf-8-sig') as handle:
                text = handle.read()
            problems += [f'{os.path.relpath(path, REPO)}:{line}: ${name}:'
                         for line, name in offending(text)]
        self.assertEqual(problems, [])


if __name__ == '__main__':
    unittest.main()
