# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/rename_package.py (#377) on small repositories: the rename, a branch that is carried over, a second run, and
what it refuses. The script and this file can go when no branch from before the rename is left.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rename_package
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import contextlib
import io
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
import rename_package  # noqa: E402

LIST = '''\
renamed = false
sentence = [
    {path = "docs/names.md", old = "- the package `whisperwriter`", new = "- the command `bin/whisperwriter`"},
    {path = "docs/names.md", old = "- the package keeps its name", new = "- the command keeps its name"},
]
leads_nowhere = []
untouched = [{path = "CHANGELOG.md", why = "history"}, {path = "tools/old_names.toml", why = "this list"}]
[[stays]]
name = "log"
why = "users"
match = ['\\bwhisperwriter\\.log\\b']
[[stays]]
name = "command"
why = "links"
match = ['bin/whisperwriter\\b']
links = [["bin/whisperwriter", "whispernib"]]
'''
MAIN = '''\
import os
from whisperwriter import utils
from whisperwriter.ui import theme

LOG = 'whisperwriter.log'


def first():
    return utils, theme


def second():
    return os.path.join('src', 'whisperwriter', 'main.py')
'''
FILES = {
    'tools/old_names.toml': LIST,
    'src/whisperwriter/__init__.py': '',
    'src/whisperwriter/main.py': MAIN,
    'src/whisperwriter/utils.py': 'A = 1\n',
    'src/whisperwriter/ui/theme.py': 'B = 2\n',
    'translations/whisperwriter_en.ts': '<TS>whisperwriter.log</TS>\n',
    'tests/test_a.py': "patch('whisperwriter.utils.A')\r\n",
    'docs/names.md': '- the package `whisperwriter`\n- see src/whisperwriter/main.py\n- the package keeps its name\n',
    'CHANGELOG.md': 'the package whisperwriter\n',
    'bin/whispernib': 'python -m whisperwriter "$@"\n',
}


class Repository(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = os.path.join(folder.name, 'repo')
        os.mkdir(self.root)
        config = os.path.join(folder.name, 'config')
        with open(config, 'w', encoding='utf-8') as f:
            f.write('[user]\nname = a\nemail = a@example.com\n[init]\ndefaultBranch = line\n[core]\nautocrlf = false\n')
        env = mock.patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': config, 'GIT_CONFIG_NOSYSTEM': '1'})
        env.start()
        self.addCleanup(env.stop)
        self.git('init', '-q')
        self.put(FILES)
        os.symlink('whispernib', os.path.join(self.root, 'bin', 'whisperwriter'))
        self.save('start', 'bin/whisperwriter', *FILES)

    def git(self, *args, check=True):
        done = subprocess.run(['git', '-C', self.root, *args], capture_output=True, encoding='utf-8')
        if check and done.returncode:
            self.fail(f'git {args}: {done.stdout}{done.stderr}')
        return done.stdout.strip()

    def put(self, files):
        for path, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.root, path)) or '.', exist_ok=True)
            with open(os.path.join(self.root, path), 'w', encoding='utf-8', newline='') as f:
                f.write(text)

    def save(self, message, *paths):
        self.git('add', '--', *paths)
        self.git('commit', '-q', '-m', message)

    def change(self, path, old, new):
        text = self.text(path)
        self.assertIn(old, text)
        self.put({path: text.replace(old, new)})
        self.save(f'change {path}', path)

    def text(self, path):
        with open(os.path.join(self.root, path), encoding='utf-8', newline='') as f:
            return f.read()

    def run_it(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = rename_package.main([self.root, *args])
        return code, out.getvalue()


class TheRename(Repository):
    def test_two_commits_and_what_they_hold(self):
        code, out = self.run_it()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.assertEqual(self.git('rev-list', '--count', 'HEAD'), '3')
        moved = self.git('diff', '--name-status', '-M100%', 'HEAD~2', 'HEAD~1').split('\n')
        self.assertEqual({line.split('\t')[0] for line in moved}, {'R100'})       # `git mv` and nothing else
        self.assertEqual(self.text('src/whispernib/main.py'), MAIN.replace('from whisperwriter', 'from whispernib')
                         .replace("'src', 'whisperwriter'", "'src', 'whispernib'"))
        self.assertEqual(self.text('tests/test_a.py'), "patch('whispernib.utils.A')\r\n")
        self.assertEqual(self.text('docs/names.md'), '- the command `bin/whisperwriter`\n- see src/whispernib/main.py\n'
                                                      '- the command keeps its name\n')
        self.assertEqual(self.text('CHANGELOG.md'), FILES['CHANGELOG.md'])
        self.assertEqual(self.text('translations/whispernib_en.ts'), FILES['translations/whisperwriter_en.ts'])
        self.assertEqual(os.readlink(os.path.join(self.root, 'bin', 'whisperwriter')), 'whispernib')
        self.assertIn('renamed = true', self.text('tools/old_names.toml'))
        self.assertRegex(out, r' 2 +log\n')
        ast.parse(self.text('src/whisperwriter.py'))
        self.assertEqual(len(self.git('log', '--follow', '--format=%h', 'src/whispernib/ui/theme.py').split()), 2)

    def test_the_old_command_starts_the_program(self):
        """Also where the old folder is still there, because it holds files that git does not track."""
        self.run_it()
        self.put({'src/whispernib/main.py': 'import sys\nprint(__name__, sys.argv[1:], sorted(m for m in sys.modules'
                                            " if m.startswith('whisper')))\n",
                  'src/whisperwriter/model.ngram': ''})
        said = [subprocess.run([sys.executable, '-m', name, '--flag'], capture_output=True, encoding='utf-8',
                               env={**os.environ, 'PYTHONPATH': os.path.join(self.root, 'src')})
                for name in ('whisperwriter', 'whispernib.main')]
        self.assertEqual([done.stdout for done in said], ["__main__ ['--flag'] ['whispernib']\n"] * 2, said)

    def test_a_second_run_changes_nothing(self):
        self.run_it()
        before = self.git('rev-parse', 'HEAD')
        for args in ((), ('--onto', 'line')):
            code, out = self.run_it(*args)
            self.assertEqual((code, self.git('rev-parse', 'HEAD'), self.git('status', '--porcelain')), (0, before, ''))
            self.assertIn('nothing to do', out)

    def test_a_dry_run_changes_nothing(self):
        before = self.git('rev-parse', 'HEAD')
        code, out = self.run_it('--dry-run')
        self.assertEqual((code, self.git('rev-parse', 'HEAD'), self.git('status', '--porcelain')), (0, before, ''))
        self.assertIn('5 files move', out)

    def test_what_no_rule_decides_is_left_and_named(self):
        self.put({'docs/x.md': 'hello whisperwriter there\n'})
        self.save('x', 'docs/x.md')
        code, out = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn('docs/x.md:1: hello whisperwriter there', out)
        self.assertEqual(self.text('docs/x.md'), 'hello whisperwriter there\n')

    def test_changes_and_new_files_are_refused(self):
        for path, text in (('src/whisperwriter/utils.py', 'A = 2\n'), ('new.txt', 'x\n')):
            self.put({path: text})
            state = self.git('status', '--porcelain')
            code, out = self.run_it()
            self.assertEqual((code, self.git('rev-list', '--count', 'HEAD')), (2, '1'), out)
            self.assertEqual(self.git('status', '--porcelain'), state)
            self.git('checkout', '-q', '--', '.')

    def test_no_word_of_git_that_must_not_be_there(self):
        with open(rename_package.__file__, encoding='utf-8') as f:
            strings = [n.value for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Constant)]
        for word in ('push', '-A', '--all', 'stash', '--no-gpg-sign', 'commit.gpgsign=false', '--force', '--no-verify'):
            self.assertNotIn(word, strings)


class AnOpenBranch(Repository):
    """`work` was made before the rename; `line` has the rename and went on."""

    def setUp(self):
        super().setUp()
        self.git('checkout', '-q', '-b', 'work')
        # beside an import, which is what a merge without the script stumbles over
        self.change('src/whisperwriter/main.py', 'import theme\n', 'import theme\nfrom whisperwriter import added\n')
        self.put({'src/whisperwriter/added.py': 'from whisperwriter.utils import A\n',
                  'tests/test_added.py': "patch('whisperwriter.added.A')\n"})
        self.save('new files', 'src/whisperwriter/added.py', 'tests/test_added.py')
        self.git('checkout', '-q', 'line')
        self.change('src/whisperwriter/main.py', 'return utils, theme', 'return theme, utils')     # before the rename

    def go_on(self):
        self.assertEqual(self.run_it()[0], 0)
        self.change('src/whispernib/main.py', "'main.py')", "'main.py', '')")                       # and after it

    def expected(self):
        """{path: text} of the line when the branch was merged first and the rename came last."""
        self.git('checkout', '-q', '-b', 'other-way', 'line')
        self.git('reset', '-q', '--hard', 'line~3')
        self.git('merge', '-q', '--no-edit', 'work')
        self.assertEqual(self.run_it()[0], 0)
        self.change('src/whispernib/main.py', "'main.py')", "'main.py', '')")
        return self.git('ls-tree', '-r', 'HEAD')

    def test_it_merges_and_the_result_is_the_rename_of_the_merge(self):
        self.go_on()
        want = self.expected()
        self.git('checkout', '-q', 'work')
        code, out = self.run_it('--onto', 'line')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git('status', '--porcelain'), '')
        self.git('merge', '-q', '--no-edit', 'line')
        self.assertEqual(self.git('ls-tree', '-r', 'HEAD'), want)
        self.assertEqual(self.text('src/whispernib/added.py'), 'from whispernib.utils import A\n')
        self.assertIn('from whispernib import added\n', self.text('src/whispernib/main.py'))
        self.assertEqual(self.text('tests/test_added.py'), "patch('whispernib.added.A')\n")
        # and into the line: nothing but what the branch did
        self.assertEqual(self.git('diff', '--name-only', 'line', 'work').split(),
                         ['src/whispernib/added.py', 'src/whispernib/main.py', 'tests/test_added.py'])

    def test_control_the_script_on_both_sides_and_a_merge_is_not_enough(self):
        """The way that was not taken: the common commit has the old name, and the import beside the new line is a
        conflict that nobody made."""
        self.go_on()
        self.git('checkout', '-q', 'work')
        self.assertEqual(self.run_it()[0], 0)
        subprocess.run(['git', '-C', self.root, 'merge', '--no-edit', 'line'], capture_output=True)
        self.assertIn('src/whispernib/main.py', self.git('diff', '--name-only', '--diff-filter=U'))

    def test_a_conflict_of_the_two_is_left_to_a_person_and_the_script_goes_on_after_it(self):
        self.git('checkout', '-q', 'work')
        self.change('src/whisperwriter/main.py', 'return utils, theme', 'return None')
        self.git('checkout', '-q', 'line')
        self.go_on()
        self.git('checkout', '-q', 'work')
        code, out = self.run_it('--onto', 'line')
        self.assertEqual(code, 2)
        self.assertIn('changed the same lines', out)
        text = self.text('src/whisperwriter/main.py')                       # still the old name
        self.put({'src/whisperwriter/main.py': text[:text.index('<<<<')] + '    return None\n'
                  + text[text.index('>>>>'):].split('\n', 1)[1]})
        self.assertEqual(self.run_it('--onto', 'line')[0], 2)               # not while the merge is open
        self.git('add', '--', 'src/whisperwriter/main.py')
        self.git('commit', '-q', '--no-edit')
        self.assertEqual(self.run_it('--onto', 'line')[0], 0)
        self.git('merge', '-q', '--no-edit', 'line')
        self.assertIn('return None', self.text('src/whispernib/main.py'))

    def test_what_somebody_finished_by_hand_in_the_rename_stays(self):
        self.assertEqual(self.run_it()[0], 0)
        self.put({'docs/names.md': 'by hand\n'})
        self.git('add', '--', 'docs/names.md')
        self.git('commit', '-q', '--amend', '--no-edit')
        self.git('checkout', '-q', 'work')
        code, out = self.run_it('--onto', 'line')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.text('docs/names.md'), 'by hand\n')
        self.assertIn('did not change them: docs/names.md', out)

    def test_a_line_without_the_rename_is_refused(self):
        self.git('checkout', '-q', 'work')
        before = self.git('rev-parse', 'HEAD')
        code, out = self.run_it('--onto', 'line')
        self.assertEqual((code, self.git('rev-parse', 'HEAD')), (2, before), out)


if __name__ == '__main__':
    unittest.main()
