# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #77: the in-app update starts nothing but msiexec.exe. Until 0.2.1 it started a hidden,
encoded, policy-bypassing script interpreter, which a behaviour-based antivirus flagged as a
trojan downloader. These tests keep it out and pin the MSI side of the new path:

- SourceScan: no file under src/ names the script interpreter or its switches (outside `#`
  comments, which may explain why), with mutation proofs that the scan catches each form.
- RelaunchAction: WhisperWriter.wxs starts the installed program after an install only when the
  relaunch property is set (never on a manual install, a repair or an uninstall), asynchronously.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_update_no_script
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import io
import os
import re
import tempfile
import tokenize
import unittest
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
WXS = os.path.join(REPO, 'packaging', 'windows', 'WhisperWriter.wxs')
WIX = '{http://wixtoolset.org/schemas/v4/wxs}'

# Case-insensitive; `\s*` and `-?` so "-WindowStyle  Hidden" or a split argv list still matches
# once the scanned text is joined.
FORBIDDEN = {
    'powershell': re.compile(r'powershell', re.I),
    'EncodedCommand': re.compile(r'-?\bEncodedCommand\b', re.I),
    'ExecutionPolicy': re.compile(r'-?\bExecutionPolicy\b', re.I),
    'WindowStyle Hidden': re.compile(r'WindowStyle\W*Hidden', re.I),
}
TEXT_SUFFIXES = ('.py', '.yaml', '.yml', '.txt', '.json', '.md', '.ts', '.qss', '.ps1', '.cmd', '.bat')


def python_without_comments(source):
    """Every token of a Python source except `#` comments, joined by spaces (strings, docstrings
    included: an explanation goes in a comment)."""
    out = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                            tokenize.DEDENT, tokenize.ENDMARKER):
            out.append(tok.string)
    return ' '.join(out)


def findings(path, text):
    scanned = python_without_comments(text) if path.endswith('.py') else text
    return [name for name, rx in FORBIDDEN.items() if rx.search(scanned)]


def scan(root):
    hits = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in files:
            if not name.endswith(TEXT_SUFFIXES):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding='utf-8', errors='replace') as f:
                found = findings(path, f.read())
            if found:
                hits[os.path.relpath(path, root)] = found
    return hits


class SourceScan(unittest.TestCase):
    def test_the_scan_reads_something(self):
        # control: the scan really walks src/ and really reads the updater
        files = [os.path.join(d, n) for d, _, ns in os.walk(SRC) for n in ns if n.endswith('.py')]
        self.assertGreater(len(files), 20)
        with open(os.path.join(SRC, 'whisperwriter', 'updater.py'), encoding='utf-8') as f:
            self.assertIn('msiexec', python_without_comments(f.read()))

    def test_src_starts_no_script_interpreter(self):
        self.assertEqual(scan(SRC), {})

    def test_each_form_is_caught(self):
        # mutation proofs, one per forbidden form, in code and in a string
        for line in ("cmd = ['powershell.exe', '-File', 'x']",
                     "cmd = ['PowerShell', '-NoProfile']",
                     "args = ['-EncodedCommand', blob]",
                     "args = ['-ExecutionPolicy', 'Bypass']",
                     "args = ['-WindowStyle', 'Hidden']",
                     "args = '-WindowStyle Hidden'",
                     '"""Runs powershell."""'):
            with self.subTest(line=line):
                self.assertTrue(findings('m.py', line + '\n'), line)
        self.assertTrue(findings('notes.txt', 'run PowerShell -EncodedCommand'))

    def test_a_comment_may_explain(self):
        self.assertEqual(findings('m.py', '# never start powershell -EncodedCommand (#77)\nx = 1\n'), [])

    def test_the_old_helper_in_the_real_tree_is_caught(self):
        # the 0.2.1 helper's argv, put back into a copy of the real updater.py
        with open(os.path.join(SRC, 'whisperwriter', 'updater.py'), encoding='utf-8') as f:
            source = f.read()
        old = ("\n\ndef helper_command(script, powershell='powershell.exe'):\n"
               "    return [powershell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', "
               "'Bypass',\n            '-WindowStyle', 'Hidden', '-EncodedCommand', script]\n")
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, 'whisperwriter'))
            with open(os.path.join(tmp, 'whisperwriter', 'updater.py'), 'w', encoding='utf-8') as f:
                f.write(source + old)
            self.assertEqual(scan(tmp), {os.path.join('whisperwriter', 'updater.py'): list(FORBIDDEN)})
        ast.parse(source + old)       # the mutation is valid Python, not a syntax accident


def wxs_root():
    return ET.parse(WXS).getroot()


class RelaunchAction(unittest.TestCase):
    def action(self, root=None, name='RelaunchApp'):
        root = root if root is not None else wxs_root()
        actions = [a for a in root.iter(f'{WIX}CustomAction') if a.get('Id') == name]
        self.assertEqual(len(actions), 1)
        return actions[0]

    def scheduled(self, root=None, name='RelaunchApp'):
        root = root if root is not None else wxs_root()
        customs = [c for seq in root.iter(f'{WIX}InstallExecuteSequence')
                   for c in seq.iter(f'{WIX}Custom') if c.get('Action') == name]
        self.assertEqual(len(customs), 1)
        return customs[0]

    def test_it_starts_the_installed_exe_asynchronously(self):
        action = self.action()
        self.assertEqual(action.get('Directory'), 'INSTALLFOLDER')
        self.assertEqual(action.get('ExeCommand'), '"[INSTALLFOLDER]WhisperNib.exe"')
        self.assertEqual(action.get('Return'), 'asyncNoWait')
        self.assertEqual(action.get('Execute'), 'immediate')
        # no elevation of its own: a per-user package, the user who ran msiexec
        self.assertNotIn(action.get('Impersonate'), ('no',))
        self.assertEqual(self.scheduled().get('After'), 'InstallFinalize')

    def test_a_failed_update_starts_the_older_version_in_the_same_way(self):
        # #211: the same program, the same condition, and a flag that says why
        import sys
        sys.path.insert(0, SRC)
        from whisperwriter import single_instance, updater
        action, scheduled = self.action(name='RelaunchAfterFailure'), self.scheduled(name='RelaunchAfterFailure')
        self.assertEqual(action.get('ExeCommand'),
                         f'{self.action().get("ExeCommand")} {updater.UPDATE_FAILED_FLAG}')
        for name in ('Directory', 'Return', 'Execute', 'Impersonate'):
            self.assertEqual(action.get(name), self.action().get(name), name)
        self.assertEqual(scheduled.get('OnExit'), 'error', 'when the rollback is complete')
        self.assertEqual((scheduled.get('After'), scheduled.get('Before')), (None, None))
        self.assertEqual(scheduled.get('Condition'), self.scheduled().get('Condition'))
        self.assertTrue(single_instance.guarded([updater.UPDATE_FAILED_FLAG]), 'a start like any other')

    def test_only_when_the_update_asks(self):
        condition = self.scheduled().get('Condition')
        self.assertEqual(condition, 'WWRELAUNCH = "1" AND NOT Installed AND NOT REMOVE')
        self.assertTrue(relaunches(condition, {'WWRELAUNCH': '1'}), 'the in-app update')
        self.assertFalse(relaunches(condition, {}), 'a manual install (double-click, msiexec /i)')
        self.assertFalse(relaunches(condition, {'WWRELAUNCH': '1', 'Installed': '1'}), 'a repair')
        self.assertFalse(relaunches(condition, {'WWRELAUNCH': '1', 'Installed': '1', 'REMOVE': 'ALL'}),
                         'an uninstall')
        self.assertFalse(relaunches(condition, {'WWRELAUNCH': '0'}))

    def test_the_property_has_no_default(self):
        props = [p for p in wxs_root().iter(f'{WIX}Property') if p.get('Id') == 'WWRELAUNCH']
        self.assertEqual(len(props), 1)
        self.assertIsNone(props[0].get('Value'), 'unset means no relaunch')
        self.assertEqual(props[0].get('Secure'), 'yes')

    def test_the_updater_passes_the_same_property(self):
        import sys
        sys.path.insert(0, SRC)
        from whisperwriter import updater
        self.assertIn(f'{updater.RELAUNCH_PROPERTY} = "1"', self.scheduled().get('Condition'))

    def test_mutations_are_caught(self):
        # a condition without the property would relaunch on a manual install
        self.assertTrue(relaunches('NOT Installed AND NOT REMOVE', {}))
        with open(WXS, encoding='utf-8') as f:
            text = f.read()
        mutated = text.replace('WWRELAUNCH = &quot;1&quot; AND ', '')
        self.assertNotEqual(mutated, text)
        with self.assertRaises(AssertionError):
            self.assertEqual(self.scheduled(ET.fromstring(mutated)).get('Condition'),
                             'WWRELAUNCH = "1" AND NOT Installed AND NOT REMOVE')


def relaunches(condition, props):
    """Evaluate the (small) MSI condition language this action uses: AND, NOT, `P = "v"`, a bare
    property (true when set). Enough for the decision table; not a general MSI evaluator."""
    def term(text):
        text = text.strip()
        if text.startswith('NOT '):
            return not term(text[4:])
        m = re.fullmatch(r'(\w+) = "([^"]*)"', text)
        if m:
            return props.get(m.group(1)) == m.group(2)
        if re.fullmatch(r'\w+', text):
            return bool(props.get(text))
        raise ValueError(f'unsupported condition term {text!r}')
    return all(term(part) for part in condition.split(' AND '))


if __name__ == '__main__':
    unittest.main()
