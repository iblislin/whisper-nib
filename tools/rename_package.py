# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Rename the package src/whisperwriter to src/whispernib, on any branch (#377). Two ways:

    python tools/rename_package.py [WORKTREE] [--python VENV/bin/python]
        The rename itself, on the branch that is checked out there. Two commits: `git mv` alone, then the
        imports and strings.

    python tools/rename_package.py [WORKTREE] --onto LINE [--python ...]
        Carry an OPEN branch over: a branch that was made before the rename, while LINE has it already. Afterwards
        an ordinary `git merge` with LINE has conflicts only where both changed the same lines.

--dry-run shows what would be done and changes nothing. --python is an interpreter with PySide6: it builds the .qm
files again with tools/update_translations.py. Without it they are renamed only (their content does not hold the name).

What is renamed: tools/module_names.py (`Names`, the rules) and tools/old_names.toml (what stays). Each line is decided
by itself, so the same line becomes the same line on every branch. What no rule decides is left alone and
printed; tests/test_old_names.py then fails until somebody has decided. A second run changes nothing. A worktree
with changes or with new files is refused. The script does not push and does not touch how commits are signed.

How a branch is carried over. LINE has the commits  P (the last one with the old name) - R1 (moved) - R2 (renamed).

  1. `git merge P` into the branch, both with the old name. A conflict here is a real one: solve it, commit, and
     start the script again.
  2. One commit whose files are the renamed files of 1, and whose parents are 1 and R2. The branch and LINE then
     have R2 in common, so a later merge compares files that all have the new name, and git has to guess no renames.

Why not simply rename on the branch and merge? Then the last common commit has the old name. Every import line has
changed on both sides, and git reports a conflict wherever a branch changed a line beside an import. Why not
rebase? It writes the commits of the branch anew, and each could stop with a conflict. Files that the branch
added, and the imports in them, come along because the rules read files and not a list.
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import module_names  # noqa: E402
from module_names import ALIAS, LIST, NEW, OLD  # noqa: E402

MARK = 'Package-Rename'         # a trailer of the commits: how the script finds them again
MOVED, RENAMED, CARRIED = f'{MARK}: moved', f'{MARK}: renamed', f'{MARK}: carried'

ALIAS_TEXT = f'''\
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`python -m {OLD}`: the name of the package until 0.4.x (#377), kept for a service file or a script that
somebody wrote, and for a program of the old version that restarts itself after `git pull`. It starts `{NEW}`
exactly as `python -m {NEW}` does, and nothing else is imported here first
(.claude/rules/startup-fast-paths.md). `import {OLD}.x` does not work any more.

main.py writes the note into the log as soon as that is open. It gets it as a global of its own: a variable of the
environment would reach the program that a restart starts, which has the new name.
"""
import runpy

NOTE = '`python -m {OLD}` is the old name of this command: write `python -m {NEW}`.'

if __name__ == '__main__':
    runpy.run_module('{NEW}.main', {{'_COMMAND_NOTE': NOTE}}, run_name='__main__', alter_sys=True)
'''


class Refused(Exception):
    """The script does not start, or stops before it has changed anything."""


class Repo:
    def __init__(self, root, trailers=()):
        self.root, self.trailers = os.path.abspath(root), trailers

    def git(self, *args, check=True, text=None):
        done = subprocess.run(['git', '-C', self.root, *args], capture_output=True, encoding='utf-8', input=text)
        if check and done.returncode:
            raise Refused(f'git {" ".join(args[:4])}: {(done.stderr or done.stdout).strip()}')
        return done.stdout.strip() if check else done

    def has(self, commit, path):
        return self.git('cat-file', '-e', f'{commit}:{path}', check=False).returncode == 0

    def is_ancestor(self, older, newer):
        return self.git('merge-base', '--is-ancestor', older, newer, check=False).returncode == 0

    def refuse_changes(self):
        if self.git('status', '--porcelain'):
            raise Refused(f'{self.root} has changes or new files: commit them or take them away first')
        folder = self.git('rev-parse', '--absolute-git-dir')
        for name in ('MERGE_HEAD', 'rebase-merge', 'rebase-apply', 'CHERRY_PICK_HEAD'):
            if os.path.exists(os.path.join(folder, name)):
                raise Refused(f'{self.root}: a merge or rebase is not finished')
        if self.git('symbolic-ref', '-q', 'HEAD', check=False).returncode:
            raise Refused(f'{self.root}: no branch is checked out')

    def stage(self, paths):
        """`git add` of exactly these files."""
        for i in range(0, len(paths), 200):
            self.git('add', '--', *paths[i:i + 200])

    def commit(self, subject, body, trailer):
        self.git('commit', '-q', '-F', '-', text='\n'.join((subject, '', body, '', trailer, *self.trailers, '')))
        return self.git('rev-parse', 'HEAD')


def moves(repo):
    names = module_names.Names.load(repo.root)
    return [(p, new) for p in sorted(module_names.tracked(repo.root)) if (new := names.new_path(p)) != p]


def move(repo, pairs):
    for old, new in pairs:
        os.makedirs(os.path.dirname(os.path.join(repo.root, new)), exist_ok=True)
        if os.path.lexists(os.path.join(repo.root, new)):
            raise Refused(f'{new} is there already')
    for old, new in pairs:
        repo.git('mv', '--', old, new)


def rewrite(repo, write=True):
    """(changed paths, {kept name: count}, [(path, line, text)] that nobody decided). The files have their new names."""
    names = module_names.Names.load(repo.root)
    changed, kept, unknown = [], {}, []
    missing = {path: set(lines) for path, lines in names.sentences.items()}
    for path, mode in sorted(module_names.tracked(repo.root).items()):
        source, path = path, names.new_path(path)       # (the same, but for --dry-run)
        if mode == '120000' or path in names.untouched:
            continue
        text = module_names.read(repo.root, source)
        if text is None or OLD not in text:
            continue
        lines = text.split('\n')
        for i, line in enumerate(lines):
            if OLD not in line and line.removesuffix('\r') not in names.sentences.get(path, ()):
                continue
            missing.get(path, set()).discard(line.removesuffix('\r'))
            lines[i], occurrences = names.new_line(path, line)
            for _start, verdict, why in occurrences:
                if verdict == 'stays':
                    kept[why] = kept.get(why, 0) + 1
                elif verdict == 'unknown':
                    unknown.append((path, i + 1, line.strip()))
        if (new := '\n'.join(lines)) != text:
            changed.append(path)
            if write:
                with open(os.path.join(repo.root, path), 'w', encoding='utf-8', newline='') as f:
                    f.write(new)
    for path, lines in missing.items():
        there = module_names.read(repo.root, path) if os.path.exists(os.path.join(repo.root, path)) else ''
        unknown += [(path, 0, f'the sentence of tools/old_names.toml is not there: {old}') for old in sorted(lines)
                    if write and names.sentences[path][old] not in (there or '')]
    return changed, kept, unknown


def switch_on(repo):
    path = os.path.join(repo.root, LIST)
    with open(path, encoding='utf-8', newline='') as f:
        text = f.read()
    new, count = re.subn(r'(?m)^renamed = (?:false|true)$', 'renamed = true', text)
    if count != 1:
        raise Refused(f'{LIST}: the line `renamed = false` is there {count} times')
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(new)
    with open(os.path.join(repo.root, ALIAS), 'w', encoding='utf-8', newline='\n') as f:
        f.write(ALIAS_TEXT)
    return [LIST, ALIAS]


def translations(repo, python):
    """Build the .qm files again. The .ts files stay as they are: they name no source files."""
    if not python:
        print('translations: the .qm files are renamed, not built again (no --python)')
        return []
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'QT_QPA_PLATFORM': 'offscreen'}
    subprocess.run([python, 'tools/update_translations.py', '--release'], cwd=repo.root, env=env, check=True,
                   stdout=subprocess.DEVNULL)
    subprocess.run([python, 'tools/update_translations.py', '--check'], cwd=repo.root, env=env, check=True)
    paths = [p for p in repo.git('diff', '--name-only', '--', 'translations').split('\n') if p]
    print(f'translations: built again, {len(paths)} files differ from the renamed ones')
    return paths


def report(changed, kept, unknown):
    print(f'{len(changed)} files with the new name in them. Left as they are:')
    for why, count in sorted(kept.items(), key=lambda item: -item[1]):
        print(f'  {count:5}  {why}')
    if unknown:
        print(f'{len(unknown)} places that no rule decides, left as they are. Write each into tools/old_names.toml, or '
              'change it by hand:')
        for path, line, text in unknown:
            print(f'  {path}:{line}: {text[:150]}')


def edit(repo, python):
    """The second half, after the files were moved: contents, switch, alias, translations. Everything is staged."""
    changed, kept, unknown = rewrite(repo)
    changed += switch_on(repo)
    changed += translations(repo, python)
    repo.stage(sorted(set(changed)))
    report(changed, kept, unknown)
    if strange := repo.git('diff', '--name-only') + repo.git('ls-files', '--others', '--exclude-standard'):
        raise Refused(f'files are changed that the script did not change: {strange[:300]}')
    return unknown


def renamed_already(repo):
    return repo.has('HEAD', f'src/{NEW}/__init__.py') and not repo.has('HEAD', f'src/{OLD}/__init__.py')


def rename(repo, python=None):
    pairs = moves(repo)
    if not pairs:
        raise Refused(f'there is nothing to move and no src/{NEW}: is this the repository?')
    move(repo, pairs)
    first = repo.commit(f'#377 move src/{OLD} to src/{NEW}',
                        f'- `git mv` and nothing else, so that `git log --follow` finds the history of each file\n'
                        f'- {len(pairs)} files: the package, and the catalogues in translations/\n'
                        '- the program does not start on this commit; the next one has the imports', MOVED)
    unknown = edit(repo, python)
    second = repo.commit(f'#377 the package is called {NEW} in every import and string',
                         '- written by tools/rename_package.py after the rules of tools/module_names.py\n'
                         '- what keeps the old name is listed in tools/old_names.toml, with the reason\n'
                         f'- `python -m {OLD}` still starts the program ({ALIAS})\n'
                         f'- a branch that is still open: python tools/rename_package.py WORKTREE --onto <this line>',
                         RENAMED)
    print(f'moved: {first}\nrenamed: {second}')
    return unknown


def find_rename(repo, line):
    """(P, R2) of LINE: the commit before the rename and the one that ends it."""
    ends = repo.git('log', '--format=%H', '--extended-regexp', f'--grep=^{RENAMED}$', line).split()
    if len(ends) != 1:
        raise Refused(f'{line} has {len(ends)} commits with "{RENAMED}", not one')
    before = repo.git('rev-parse', f'{ends[0]}~2')
    if not repo.has(before, f'src/{OLD}/__init__.py') or not repo.has(ends[0], f'src/{NEW}/__init__.py'):
        raise Refused(f'{ends[0]} is not the second of the two commits of the rename')
    return before, ends[0]


def only_the_branch(repo, before, own, renamed):
    """A file that the branch did not touch is taken from the line's own rename: somebody may have finished that one
    by hand, or built the .qm files with another version of Qt."""
    names = module_names.Names.load(repo.root)

    def files(*args):
        return {p for p in repo.git('diff', '--no-renames', '--name-only', '-z', *args).split('\0') if p}
    others = files('--cached', renamed) - {names.new_path(p) for p in files(before, own)}
    for path in sorted(others):
        if repo.has(renamed, path):
            repo.git('checkout', renamed, '--', path)
        else:
            repo.git('rm', '-q', '-f', '--', path)
    if others:
        print(f'taken from {renamed[:8]}, because the branch did not change them: {", ".join(sorted(others))}')


def carry(repo, line, python=None):
    before, renamed = find_rename(repo, line)
    if not repo.is_ancestor(before, 'HEAD'):
        done = repo.git('merge', '--no-edit', before, check=False)
        if done.returncode:
            print(done.stdout + done.stderr)
            raise Refused(f'the branch and the last commit with the old name ({before[:8]}) changed the same lines, as in '
                          'any merge. Solve it with the old name, commit, and start this again')
        print(f'merged {before[:8]}, the last commit with the old name')
    own = repo.git('rev-parse', 'HEAD')
    # the merge that says "R2 is in here", with the files of the branch: they are renamed below
    repo.git('merge', '-q', '-s', 'ours', '--no-commit', '--no-ff', renamed)
    try:
        move(repo, moves(repo))
        unknown = edit(repo, python)
        only_the_branch(repo, before, own, renamed)
    except BaseException:
        print(f'stopped in the middle; `git -C {repo.root} reset --hard {own[:8]}` takes it back')
        raise
    new = repo.commit(f'#377 carry this branch over the rename to {NEW}',
                      f'- the files of {own[:8]}, renamed by tools/rename_package.py as in {renamed[:8]}', CARRIED)
    print(f'carried over: {new}. Now: git merge {line}')
    return unknown


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('worktree', nargs='?', default=module_names.REPO)
    parser.add_argument('--onto', metavar='LINE', help='carry the branch over: the line that is renamed already')
    parser.add_argument('--python', help='an interpreter with PySide6, for the .qm files')
    parser.add_argument('--trailer', action='append', default=[], help='a line for the end of each commit message')
    parser.add_argument('--dry-run', action='store_true', help='show it, change nothing')
    args = parser.parse_args(argv)
    repo = Repo(args.worktree, args.trailer)
    try:
        repo.root = repo.git('rev-parse', '--show-toplevel')
        if renamed_already(repo):
            print(f'{repo.root}: the package is src/{NEW} already, nothing to do')
            return 0
        if args.dry_run:
            print(f'{len(moves(repo))} files move')
            report(*rewrite(repo, write=False))
            return 0
        repo.refuse_changes()
        unknown = carry(repo, args.onto, args.python) if args.onto else rename(repo, args.python)
    except Refused as error:
        print(f'rename_package: {error}', file=sys.stderr)
        return 2
    return 1 if unknown else 0


if __name__ == '__main__':
    sys.exit(main())
