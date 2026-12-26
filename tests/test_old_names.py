# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The old name of the program (#377, tools/old_names.toml).

1. Names that installations depend on do not change: folders of users, the socket and the lock, the old MSI, the
   environment variables. Each is pinned as a line of a file.
2. The old name of the package, whisperwriter, does not come back. This half has ONE switch, `renamed` in
   tools/old_names.toml: tools/rename_package.py turns it on. While it is off, the test asks for the opposite (the
   old name is everywhere, and a rule decides about each occurrence), so it is never green because it did not look.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_old_names
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import module_names  # noqa: E402

NAMES = module_names.Names.load(REPO)
PACKAGE = module_names.NEW if NAMES.renamed else module_names.OLD


def missing(read=lambda path: module_names.read(REPO, path)):
    """[(name, path, text)]: the pinned lines that are not where they were."""
    gone = []
    for entry in NAMES.data['stays']:
        for path, text in entry.get('pins', ()):
            path = path.format(package=PACKAGE)
            if text not in (read(path) or ''):
                gone.append((entry['name'], path, text))
    return gone


class WhatStays(unittest.TestCase):
    def test_every_pinned_name_is_there(self):
        self.assertEqual(missing(), [], 'an installation depends on this name: read `why` in tools/old_names.toml')

    def test_a_changed_name_is_found(self):
        """Control: each pin, changed alone, is reported, and nothing else is."""
        pins = [(p.format(package=PACKAGE), t) for e in NAMES.data['stays'] for p, t in e.get('pins', ())]
        self.assertGreater(len(pins), 30)
        for path, text in pins:
            def read(asked, path=path, text=text):
                content = module_names.read(REPO, asked)
                return content.replace(text, re.sub('(?i)whisper-?writer', 'whispernib', text)) if asked == path else content
            with self.subTest(path, text=text):
                self.assertIn((path, text), [gone[1:] for gone in missing(read)])

    def test_the_links_and_the_build_file(self):
        for entry in NAMES.data['stays']:
            for path, target in entry.get('links', ()):
                self.assertEqual(module_names.tracked(REPO).get(path), '120000', path)
                if os.path.islink(os.path.join(REPO, path)):        # (a checkout on Windows may have none)
                    self.assertEqual(os.readlink(os.path.join(REPO, path)), target)
            for path in entry.get('paths', ()):
                self.assertTrue(os.path.isfile(os.path.join(REPO, path)), path)

    def test_every_entry_says_why(self):
        for entry in (*NAMES.data['stays'], *NAMES.data['untouched'], *NAMES.data['leads_nowhere']):
            self.assertGreater(len(entry['why']), 5, entry)


class TheOldPackage(unittest.TestCase):
    def test_the_switch_says_what_is_there(self):
        there = [name for name in (module_names.OLD, module_names.NEW)
                 if os.path.isfile(os.path.join(REPO, 'src', name, '__init__.py'))]
        self.assertEqual(there, [PACKAGE], '`renamed` in tools/old_names.toml does not say what src/ holds')

    def test_the_old_name_does_not_come_back(self):
        left = NAMES.left(REPO)
        undecided = [entry for entry in left if entry[3] == 'unknown']
        self.assertEqual(undecided, [], 'is this the package or a name that stays? tools/old_names.toml')
        if NAMES.renamed:
            self.assertEqual(left, [], 'the package is src/whispernib')
        else:                       # not renamed yet: the same look must find all of it
            self.assertGreater(len(left), 4000)

    def test_where_it_comes_back_it_is_found(self):
        """Control, before and after the rename."""
        planted = {
            'src/whispernib/a.py': 'from whisperwriter import utils\n',
            'tests/test_a.py': "patch('whisperwriter.main.x')\n",
            'tools/a.sh': 'python -m whisperwriter\n',
            'packaging/a.spec': "os.path.join(SRC, 'whisperwriter', 'main.py')\n",
            'docs/a.md': 'see src/whisperwriter/main.py\n',
            'docs/b.md': 'the whisperwriter thing\n',
            'src/whisperwriter/new.py': '\n',
        }
        kept = {
            'docs/c.md': 'the file whisperwriter.log and ~/.config/whisperwriter/profiles/mine.yaml, bin/whisperwriter\n',
            'src/whispernib/b.py': "f'whisperwriter-{uid}-{tag}.sock'\n",
        }
        with tempfile.TemporaryDirectory() as root:
            for path, text in {**planted, **kept}.items():
                os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
                with open(os.path.join(root, path), 'w', encoding='utf-8') as f:
                    f.write(text)
            found = NAMES.left(root, dict.fromkeys({**planted, **kept}, '100644'))
        self.assertEqual({path for path, *_ in found}, set(planted))

    @unittest.skipUnless(NAMES.renamed, 'the package has its old name, so `python -m whisperwriter` is the program itself')
    def test_the_old_command_starts_the_program_and_loads_nothing_before(self):
        with open(os.path.join(REPO, module_names.ALIAS), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        self.assertEqual([ast.unparse(node) for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))],
                         ['import runpy'])


# main.py really runs, up to its --selftest, which is a stand-in: that mode takes no lock and starts no engine
PROBE = '''\
import os, runpy, sys, types
old, package, src = sys.argv.pop(1), sys.argv.pop(1), sys.argv.pop(1)
sys.path.insert(0, src)
module = types.ModuleType(package + '.selftest')
module.main = lambda argv: print('the program', argv) or 0
sys.modules[module.__name__] = module
setattr(__import__(package), 'selftest', module)
if os.environ.get('SAY') != 'errors':
    sys.stderr = open(os.devnull, 'w')      # it goes nowhere
if old:
    exec(compile(old, 'alias', 'exec'), {'__name__': '__main__'})
else:
    runpy.run_module(package, run_name='__main__', alter_sys=True)
'''


class TheOldCommand(unittest.TestCase):
    def output(self, old):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, 'HOME': home, 'QT_QPA_PLATFORM': 'offscreen', 'PYNPUT_BACKEND': 'dummy'}
            done = subprocess.run([sys.executable, '-c', PROBE, old, PACKAGE, os.path.join(REPO, 'src'), '--selftest'],
                                  capture_output=True, encoding='utf-8', env=env, cwd=home, timeout=120)
        self.assertEqual(done.returncode, 0, 'with SAY=errors in the environment the reason is in here: ' + done.stderr)
        self.assertIn("the program ['--selftest']", done.stdout)
        return done.stdout

    def alias(self):
        if NAMES.renamed:
            with open(os.path.join(REPO, module_names.ALIAS), encoding='utf-8') as f:
                return f.read()
        import rename_package           # not renamed yet: the file that the script will write, for this package
        return rename_package.ALIAS_TEXT.replace("'whispernib.main'", "'whisperwriter.main'")

    def test_the_old_name_says_once_that_it_is_old_and_the_new_one_never(self):
        """In the log of a source install, its stdout; without a stderr."""
        old, new = self.output(self.alias()), self.output('')
        self.assertEqual(old.count('`python -m whisperwriter` is the old name of this command: '
                                   'write `python -m whispernib`.'), 1, old)
        self.assertNotIn('old name', new)

    def test_nothing_of_it_reaches_a_program_that_is_started_from_here(self):
        """A restart starts `-m <package>` (tests/rewrite_specs/test_main_spec.py) and inherits the environment."""
        self.assertNotIn('environ', ''.join(ast.unparse(n) for n in ast.parse(self.alias()).body[1:]))


class TheNewNameIsTakenOnTheServer(unittest.TestCase):
    def test_what_the_gateway_takes_from_the_package_has_no_logger(self):
        """server/gateway/telemetry.py sends every record below the logger `whispernib` to the collector. Since the
        rename that is also the start of `__name__` of our modules, and these work on dictated text."""
        with open(os.path.join(REPO, 'deploy', 'images', 'gateway', 'Dockerfile'), encoding='utf-8') as f:
            modules = re.findall(rf'src/{PACKAGE}/(\w+\.py)', re.search(rf'(?m)^COPY src/{PACKAGE}/.*$', f.read())[0])
        self.assertIn('postprocess.py', modules)
        for name in modules:
            with open(os.path.join(REPO, 'src', PACKAGE, name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
            imported = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
            imported |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            self.assertNotIn('logging', imported, name)


if __name__ == '__main__':
    unittest.main()
