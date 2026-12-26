# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every import and every module path in a string names a module that exists (#377, tools/module_names.py). A name that
is wrong inside a function, in a string or in code for Windows makes no other test fail.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_module_names
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import fnmatch
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import module_names  # noqa: E402

RIGHT = {
    'src/@/__init__.py': '',
    'src/@/main.py': 'import os\nfrom @ import utils\nfrom @.ui import theme\n\n\nclass App:\n    pass\n',
    'src/@/utils.py': 'try:\n    import json\nexcept ImportError:\n    json = None\nA, B = 1, 2\n\n\ndef load():\n    pass\n',
    'src/@/ui/__init__.py': '',
    'src/@/ui/theme.py': 'COLOUR = 1\n',
    'src/@/data.yaml': 'a: 1\n',
    'tests/test_main.py': "from unittest import mock\nmock.patch('@.utils.load')\nmock.patch('@.main.os.path')\n"
                          "os.path.join(REPO, 'src', '@', 'ui', 'theme.py')\nos.path.join(data, '@', 'of-the-user')\n",
    'tools/run.sh': 'python -m @ --flag\n"$PY" -m unittest tests.test_main\npython tools/tool.py\n',
    'tools/tool.py': 'import numpy\n',
    'build/app.spec': "hidden = ['@.ui.theme']\ndatas = [(os.path.join(SRC, '@', 'data.yaml'), '@')]\n",
    '.github/workflows/a.yml': 'paths:\n  - src/@/ui/**\n  - src/@/{main,utils}.py\n',
    'docs/a.md': 'See `src/@/main.py` and `@.utils.load`.\n',
}
# (file, what it holds instead, the name that is to be found)
WRONG = (
    ('src/@/utils.py', 'def f():\n    import @.uttils\n', '@.uttils'),
    ('src/@/utils.py', 'def f():\n    from @.ui import them\n', '@.ui.them'),
    ('src/@/utils.py', 'def f():\n    from @.ui.theme import COLOR\n', '@.ui.theme.COLOR'),
    ('src/@/utils.py', 'def f():\n    from . import nothing\n', '.'),
    ('src/@/utils.py', 'import whispernob.main\n', 'whispernob.main'),
    ('tests/test_main.py', "mock.patch('@.util.load')\n", '@.util.load'),
    ('tests/test_main.py', "mock.patch('@.utils.laod')\n", '@.utils.laod'),
    ('tests/test_main.py', "mock.patch('tests.test_mian.x')\n", 'tests.test_mian.x'),
    ('tests/test_main.py', "os.path.join(REPO, 'src', '@', 'ui', 'them.py')\n", '@/ui/them.py'),
    ('tests/test_main.py', "code = 'import sys; from @ import util; util.x()'\n", '@.util'),
    ('tools/run.sh', 'python -m @.mian\n', '@.mian'),
    ('tools/run.sh', 'exec "$VENV/bin/python" -m whispernob\n', '-m whispernob'),
    ('tools/run.sh', 'python tools/tol.py\n', 'tools/tol.py'),
    ('tools/run.sh', 'cp src/@/dta.yaml x\n', 'src/@/dta.yaml'),
    ('build/app.spec', "hidden = ['@.ui.them']\n", '@.ui.them'),
    ('build/app.spec', "datas = [(os.path.join(SRC, '@', 'dta.yaml'), '@')]\n", '@/dta.yaml'),
    ('.github/workflows/a.yml', 'paths:\n  - src/@/iu/**\n', 'src/@/iu/**'),
    ('.github/workflows/a.yml', 'run: python -m unittest tests.test_mian\n', 'tests.test_mian'),
    ('docs/a.md', '    python -m @.mian\n', '@.mian'),
)


def look(files, package):
    """The names that the check finds in a checkout that holds these files."""
    with tempfile.TemporaryDirectory() as root:
        there = {}
        for path, text in files.items():
            path = path.replace('@', package)
            os.makedirs(os.path.dirname(os.path.join(root, path)), exist_ok=True)
            with open(os.path.join(root, path), 'w', encoding='utf-8') as f:
                f.write(text.replace('@', package))
            there[path] = '100644'
        return [(f.path, f.name) for f in module_names.check(root, module_names.Tree(root, there))]


class TheRepository(unittest.TestCase):
    def test_every_name_leads_somewhere(self):
        tree = module_names.Tree(REPO)
        found = module_names.check(REPO, tree, allowed=False)
        known = [(entry['path'].replace(module_names.OLD, tree.package), entry['name'].format(package=tree.package))
                 for entry in module_names.Names.load(REPO).data['leads_nowhere']]

        def is_known(finding, entry):
            return fnmatch.fnmatch(finding.path, entry[0]) and fnmatch.fnmatch(finding.name, entry[1])
        self.assertEqual([str(f) for f in found if not any(is_known(f, k) for k in known)], [])
        self.assertEqual([k for k in known if not any(is_known(f, k) for f in found)], [],
                         'found no more: take the entry out of tools/old_names.toml')

    def test_the_places_it_cannot_see_are_listed(self):
        """Read by a person at the rename; the list must not be empty because the search is broken."""
        places = module_names.unseen(REPO)
        self.assertGreater(len(places), 10)
        self.assertTrue([p for p in places if p[0] == 'tests/test_fomantic_theme.py'])


class Controls(unittest.TestCase):
    def test_a_right_tree_has_no_finding(self):
        for package in (module_names.OLD, module_names.NEW):
            with self.subTest(package):
                self.assertEqual(look(RIGHT, package), [])

    def test_each_planted_fault_is_found(self):
        for package in (module_names.OLD, module_names.NEW):
            for path, text, name in WRONG:
                with self.subTest(name, package=package, path=path):
                    self.assertIn((path.replace('@', package), name.replace('@', package)),
                                  look({**RIGHT, path: text}, package))

    def test_the_old_name_after_the_rename_and_the_new_one_before_it(self):
        for package, other in ((module_names.OLD, module_names.NEW), (module_names.NEW, module_names.OLD)):
            for path, text, name in (('src/@/utils.py', f'import {other}.main\n', f'{other}.main'),
                                     ('tests/test_main.py', f"mock.patch('{other}.main.App')\n", f'{other}.main.App'),
                                     ('build/app.spec', f"a = ['{other}.main']\n", f'{other}.main'),
                                     ('tools/run.sh', f'cat src/{other}/main.py\n', f'src/{other}/main.py')):
                with self.subTest(path, package=package):
                    self.assertIn((path.replace('@', package), name), look({**RIGHT, path: text}, package))

    def test_the_words_of_the_server_hide_nothing_elsewhere(self):
        text = "log = getLogger('whispernib.audio')\n"
        self.assertEqual(look({**RIGHT, 'server/gateway/app.py': text}, module_names.NEW), [])
        self.assertEqual(look({**RIGHT, 'tools/tool.py': text}, module_names.NEW), [('tools/tool.py', 'whispernib.audio')])

    def test_an_empty_checkout_is_no_pass(self):
        with self.assertRaises(SystemExit):
            look({'docs/a.md': 'nothing\n'}, module_names.NEW)

    def test_the_command_fails_for_a_finding(self):
        with tempfile.TemporaryDirectory() as root:
            for path, text in {**RIGHT, 'src/@/utils.py': 'import @.uttils\n'}.items():
                path = os.path.join(root, path.replace('@', module_names.NEW))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(text.replace('@', module_names.NEW))
            for args in (['init', '-q'], ['add', '--', '.']):
                subprocess.run(['git', '-C', root, *args], check=True)
            done = subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'module_names.py'), '--root', root],
                                  capture_output=True, encoding='utf-8')
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('src/whispernib/utils.py:1: whispernib.uttils', done.stdout)


if __name__ == '__main__':
    unittest.main()
