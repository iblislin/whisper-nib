# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Static analysis of src/, tools/ and server/ with a baseline (#269): the CI job `static` and the same check here.

    ~/venv/whisper-nib-static/bin/python tools/static_check.py            # exit 1: something new
    ~/venv/whisper-nib-static/bin/python tools/static_check.py --write    # renew tools/static-check/baseline.json

It runs with the Python of a venv that holds tools/static-check/requirements.txt (docs/dev-setup.md); the
program's own dependencies are read from another one, --python.

The rules are few on purpose: each has found a fault or a trap here, or prevents a kind that we had. The findings
of the others were read on 2026-12-24 (#269), and what they found was no fault. These are left:

    ruff      PLW1514 (src, server)               `open()` without an encoding: cp950 on a Chinese Windows
                                                  (1a2b75b0: the program did not start)
    pyright   reportUndefinedVariable
              reportAttributeAccessIssue          a name that is gone: it is defined nowhere in our code, in
                                                  fomantic-qt or in Qt (9e03d942: two tools did not start); an
                                                  import that a module does not have; `self.pressed = None` over
                                                  a method or a signal of Qt
              reportIncompatibleVariableOverride  a mixin's method over the tuple of a library class (#249)
              reportIncompatibleMethodOverride    a method that answers something else than the one of Qt or
                                                  of fomantic-qt with its name
              reportAssignmentType                a signal over a method of Qt

`wanted` is the filter. Without it pyright's part is about 1,400 findings, nearly all of them noise: gaps of the stubs
(`Qt.AlignCenter`), mixins, `hasattr`. Its price: a name that is gone from one class is not reported while
something else still has that name.

The baseline holds what was there before. A finding is known by its rule, file, enclosing function, the text of
its line and its message, not by its line number: code may move inside a function, and a function in
its file. Only what is new fails. An entry whose finding is gone is a warning, so that nobody turns main red
by a repair; the baseline is renewed before each release (docs/windows-msi.md), so the list gets shorter.

What it does not see: a private name of fomantic-qt that the locked version has. A development version renamed
`Progress._sync_sheen`, and the program crashed with it on 2026-12-23. The released versions have the name, so a
call of it is no finding; it becomes one in the commit that bumps the library to a version without it.

A check that looks at nothing also reports nothing. Every run therefore reads
tests/fixtures/static_check_planted.py as well and fails (exit 2) when a fault planted there is not found, when
pyright read fewer files than there are, or when the libraries are not the versions of poetry.lock.
"""
import argparse
import ast
import collections
import concurrent.futures
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import NamedTuple

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = 'tools/static-check/baseline.json'
RENEW = '~/venv/whisper-nib-static/bin/python tools/static_check.py --write'
PINS = 'tools/static-check/requirements.txt'
PLANTED = 'tests/fixtures/static_check_planted.py'
RUFF_RULES = ('PLW1514',)           # a syntax error is reported too, whatever is selected
RUFF_TREES = ('src', 'server')      # tools/ has 38 of them, in probes and tests that run on Linux
PYRIGHT_RULES = ('reportUndefinedVariable', 'reportAttributeAccessIssue', 'reportIncompatibleVariableOverride',
                 'reportIncompatibleMethodOverride', 'reportAssignmentType')
# tree: the folders its scripts put on sys.path (a script's own folder is always searched)
TREES = {'src': ['src'], 'tools': ['src', 'tools', 'tools/gpu-train'], 'server': ['server', 'src']}
# whose types the rules read: with another version the findings are others
LIBRARIES = ('fomantic-qt', 'PySide6-Essentials')


class Broken(Exception):
    """The check itself did not work: exit 2, whatever it found."""


class Finding(NamedTuple):
    rule: str
    path: str           # from the repository root, with /
    line: int
    message: str

    def key(self, scopes):
        name, text = scopes.at(self.path, self.line)
        return ' | '.join((self.rule, self.path, name, text, self.message))


class Scopes:
    """The enclosing class / function and the text of a line, for the files below `root`."""

    def __init__(self, root):
        self.root, self._files = root, {}

    def _read(self, path):
        with open(os.path.join(self.root, path), encoding='utf-8') as f:
            source = f.read()
        spans = []

        def walk(node, name):
            for child in ast.iter_child_nodes(node):
                inner = name
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    inner = f'{name}.{child.name}' if name else child.name
                    spans.append((child.lineno, child.end_lineno, inner))
                walk(child, inner)
        try:
            walk(ast.parse(source), '')
        except SyntaxError:         # it is a finding itself (E999)
            pass
        return source.split('\n'), spans

    def at(self, path, line):
        if path not in self._files:
            self._files[path] = self._read(path)
        lines, spans = self._files[path]
        around = [s for s in spans if s[0] <= line <= s[1]]
        text = lines[line - 1] if line <= len(lines) else ''
        return max(around)[2] if around else '', ' '.join(text.split())


def python_files(root, tree):
    found = []
    for folder, folders, names in os.walk(os.path.join(root, tree)):
        folders[:] = [f for f in folders if f != '__pycache__']
        found += [os.path.join(folder, n) for n in names if n.endswith('.py')]
    return found


class Names(NamedTuple):
    """What `wanted` compares a finding with."""
    classes: dict       # {class of the program or of fomantic-qt: the names of its bases}
    library: set        # the classes of fomantic-qt alone
    defined: set        # functions, classes, attributes and module names of both
    qt: set             # methods and signals of Qt
    modules: set        # the first parts of the names of our modules, and fomantic_qt

    def is_qt(self, cls, seen=()):
        """Whether a class of Qt is among the bases of `cls`. (Two classes of one name count as one.)"""
        return bool(re.match('Q[A-Z]', cls)) or any(
            self.is_qt(base, (*seen, cls)) for base in self.classes.get(cls, ()) if base not in (*seen, cls))


def read_names(paths):
    """({class: its bases}, every name that `x.name` could mean: all but the local variables of a function)"""
    classes, names = {}, set()

    def walk(node, local):
        for child in ast.iter_child_nodes(node):
            function = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            if function or isinstance(child, ast.ClassDef):
                names.add(child.name)
            elif isinstance(child, ast.Attribute) and isinstance(child.ctx, ast.Store):
                names.add(child.attr)
            elif isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store) and not local:
                names.add(child.id)
            if isinstance(child, ast.ClassDef):
                classes.setdefault(child.name, set()).update(
                    aliases.get(name, name) for name in (ast.unparse(b).rpartition('.')[2] for b in child.bases))
            walk(child, function or (local and not isinstance(child, ast.ClassDef)))
    for path in paths:
        with open(path, encoding='utf-8') as f:
            source = f.read()
        try:
            tree = ast.parse(source)
        except SyntaxError:         # a finding of its own (E999)
            continue
        aliases = {a.asname: a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                   for a in n.names if a.asname}
        walk(tree, False)
    return classes, names


def qt_names(folder):
    """The methods and signals in PySide6's stubs."""
    names = set()
    for name in os.listdir(folder):
        if name.startswith('Qt') and name.endswith('.pyi'):
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                for method, signal in re.findall(r'^ +(?:def (\w+)|(\w+)\s*: typing\.ClassVar\[Signal\])', f.read(), re.M):
                    names.add(method or signal)
    if not {'viewport', 'destroyed'} <= names:
        raise Broken(f'{folder} has no stubs with the methods and signals of Qt')
    return names


def wanted(rule, message, names):
    """Whether a finding of pyright counts; `message` with all its lines."""
    if rule in ('reportUndefinedVariable', 'reportIncompatibleVariableOverride'):
        return True
    if rule == 'reportAttributeAccessIssue':
        if re.match(r'"\w+" is unknown import symbol', message):
            return True
        if m := re.match(r'"\w+" is not a known attribute of module "(\w+)', message):
            return m[1] in names.modules
        # `self` in C is `C` or `C*`, by the other settings of pyright
        if m := re.match(r'Cannot access attribute "(\w+)" for class "(?:type\[)?(\w+)\*?\]?"', message):
            return m[2] in names.classes and m[1] not in names.defined and m[1] not in names.qt
        m = re.match(r'Cannot assign to attribute "(\w+)" for class "(\w+)\*?"', message)
        return bool(m) and m[2] in names.classes and names.is_qt(m[2]) and m[1] in names.qt
    if rule == 'reportIncompatibleMethodOverride':
        m = re.match(r'Method "\w+" overrides class "(\w+)"', message)
        return (bool(m) and 'Return type mismatch' in message
                and (m[1] in names.library or bool(re.match('Q[A-Z]', m[1]))))
    return rule == 'reportAssignmentType' and message.startswith('Type "Signal" is not assignable to declared type')


def run(command, **kw):
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding='utf-8', **kw)


def ruff(binary, root, paths):
    done = run([binary, 'check', '--isolated', '--no-cache', '--preview', '--target-version', 'py314',
                '--select', ','.join(RUFF_RULES), '--output-format', 'json', '--exit-zero',
                *(os.path.join(root, p) for p in paths)])
    if done.returncode:
        raise Broken(f'ruff ended with {done.returncode}: {done.stderr[-1000:]}')
    for f in json.loads(done.stdout):
        path = relative(f['filename'], root)
        if f['code'] not in RUFF_RULES:     # a syntax error; some versions give it no code
            yield Finding('E999', path, f['location']['row'], f['message'])
        elif path == PLANTED or path.split('/')[0] in RUFF_TREES:
            yield Finding(f['code'], path, f['location']['row'], f['message'])


def relative(path, root):
    return os.path.relpath(os.path.realpath(path), os.path.realpath(root)).replace(os.sep, '/')


def pyright(binary, python, root, include, search, least_files, names):
    with tempfile.TemporaryDirectory(prefix='static-check-') as folder:
        def from_here(path):        # pyright takes only relative paths, from the folder of its configuration
            return os.path.relpath(os.path.realpath(os.path.join(root, path)), os.path.realpath(folder))
        config = {'include': [from_here(include)], 'extraPaths': [from_here(p) for p in search],
                  # the default leaves out every folder below a dot folder, e.g. a worktree in .claude/
                  'exclude': ['**/__pycache__'], 'pythonVersion': '3.14', 'pythonPlatform': 'Linux',
                  'typeCheckingMode': 'off', **{rule: 'error' for rule in PYRIGHT_RULES}}
        path = os.path.join(folder, 'pyrightconfig.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(config, f)
        done = run([binary, '-p', path, '--pythonpath', python, '--outputjson'],
                   env=dict(os.environ, PYRIGHT_PYTHON_IGNORE_WARNINGS='1'))
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        raise Broken(f'pyright on {include}: exit {done.returncode}, {(done.stdout + done.stderr)[-1000:]}') from None
    if done.stderr.strip():         # an unknown setting is only a line here, and its rule then finds nothing
        raise Broken(f'pyright on {include} warns: {done.stderr.strip()[-1000:]}')
    read = answer['summary']['filesAnalyzed']
    if read < least_files:
        raise Broken(f'pyright read {read} files of {include}, there are {least_files}')
    found = []
    for f in answer['generalDiagnostics']:
        rule, message = f.get('rule', 'syntax'), f['message']
        if wanted(rule, message, names):
            found.append(Finding(rule, relative(f['file'], root), f['range']['start']['line'] + 1,
                                 message.split('\n')[0].strip()))
    return found


def check_versions(root, python):
    """The tools are the pinned ones, and the libraries behind --python those of poetry.lock. Returns the
    folders of fomantic-qt and of PySide6."""
    with open(os.path.join(root, PINS), encoding='utf-8') as f:
        pins = dict(re.findall(r'^([\w.-]+)==([\w.]+)', f.read(), re.M))
    for name in ('ruff', 'pyright'):
        try:
            have = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            have = None
        if have != pins[name]:
            raise Broken(f'{name} {pins[name]} is wanted, this Python ({sys.executable}) has {have}: '
                         f'pip install --require-hashes -r {PINS}')
    with open(os.path.join(root, 'poetry.lock'), 'rb') as f:
        locked = {p['name'].lower(): p['version'] for p in tomllib.load(f)['package']}
    ask = ('import importlib.metadata as m, importlib.util as u, json, sys; '
           'print(json.dumps([{n: m.version(n) for n in sys.argv[1:]}, '
           '*(list(u.find_spec(p).submodule_search_locations)[0] for p in ("fomantic_qt", "PySide6"))]))')
    done = run([python, '-c', ask, *LIBRARIES])
    if done.returncode:
        raise Broken(f'{python} cannot tell the versions of {", ".join(LIBRARIES)}: {done.stderr.strip()[-300:]}')
    versions, fomantic, pyside = json.loads(done.stdout)
    for name, version in versions.items():
        if version != locked[name.lower()]:
            raise Broken(f'{name} {locked[name.lower()]} is in poetry.lock, {python} has {version}: '
                         'the findings would be those of another library. Update that venv, or name one with --python')
    return fomantic, pyside


def collect(root, python):
    """Every finding of the trees that is not one of the control's."""
    fomantic, pyside = check_versions(root, python)
    tools = os.path.dirname(sys.executable)
    suffix = '.exe' if os.name == 'nt' else ''
    files = {tree: python_files(root, tree) for tree in TREES}
    library = python_files(fomantic, '')
    ours = [p for paths in files.values() for p in paths] + [os.path.join(root, PLANTED)]
    classes, defined = read_names(ours + library)
    modules = {'whisperwriter', 'fomantic_qt', *(os.path.splitext(os.path.basename(p))[0] for p in ours)}
    names = Names(classes, set(read_names(library)[0]), defined, qt_names(pyside), modules)
    found = list(ruff(os.path.join(tools, 'ruff' + suffix), root, [*TREES, PLANTED]))
    jobs = [(tree, search, len(files[tree])) for tree, search in TREES.items()] + [(PLANTED, ['src'], 1)]
    with concurrent.futures.ThreadPoolExecutor(len(jobs)) as pool:
        running = [pool.submit(pyright, os.path.join(tools, 'pyright' + suffix), python, root, *job, names) for job in jobs]
        for job in running:
            found += job.result()
    return check_control(root, found)


def planted(root):
    """{(rule, line)} of the marks `# PLANTED rule` in the control file."""
    with open(os.path.join(root, PLANTED), encoding='utf-8') as f:
        return {(rule, n) for n, line in enumerate(f, 1) for rule in re.findall(r'# PLANTED (\w+)', line)}


def check_control(root, found):
    """`found` without the control's own; Broken when a planted fault is not among them."""
    here = {(f.rule, f.line) for f in found if f.path == PLANTED}
    missed = planted(root) - here
    if missed or not planted(root):
        raise Broken(f'the check does not find what {PLANTED} plants: {sorted(missed) or "nothing is planted"}')
    return [f for f in found if f.path != PLANTED]


def count(found, scopes):
    """({key: how often}, {key: one finding})"""
    keys, where = collections.Counter(), {}
    for finding in sorted(found):
        key = finding.key(scopes)
        keys[key] += 1
        where.setdefault(key, finding)
    return keys, where


def write_baseline(path, keys):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(dict(sorted(keys.items())), f, indent=0, ensure_ascii=False)
        f.write('\n')


def compare(keys, where, baseline, out=print):
    """Say what is new and what is gone; the exit status."""
    new, gone = keys - baseline, baseline - keys
    for key, n in sorted(new.items()):
        f = where[key]
        out(f'NEW   {f.path}:{f.line}: {f.rule}: {f.message}' + (f' ({n} times)' if n > 1 else ''))
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            out(f'::error file={f.path},line={f.line}::{f.rule}: {f.message}')
    for key, n in sorted(gone.items()):
        out(f'GONE  {key}' + (f' ({n} times)' if n > 1 else ''))
    out(f'{sum(keys.values())} findings, {sum(new.values())} new, {sum(gone.values())} gone')
    if new:
        out('New: repair it. When it is wrong, say so in the code (declare the attribute, `# noqa: RULE` for ruff), '
            'or renew the baseline with --write and commit it with the reason.')
    if gone:
        out(f'Gone: repaired, or moved to another function. No failure. Renew the baseline and commit it: {RENEW}')
        if os.environ.get('GITHUB_ACTIONS') == 'true':
            out(f'::warning::{sum(gone.values())} finding(s) of the baseline are gone. '
                f'Renew it before the next release: {RENEW}')
    return 1 if new else 0


def default_python():
    here = os.path.join(REPO, '.venv', 'bin', 'python')
    if os.path.exists(here):
        return here
    venv = os.environ.get('WHISPERNIB_VENV') or os.path.expanduser('~/venv/whisper-nib-314')
    return os.path.join(venv, 'bin', 'python')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--python', default=default_python(),
                   help="the Python with the program's dependencies (default: .venv, $WHISPERNIB_VENV, ~/venv/whisper-nib-314)")
    p.add_argument('--write', action='store_true', help='renew the baseline')
    a = p.parse_args(argv)
    path = os.path.join(REPO, BASELINE)
    began = time.monotonic()
    try:
        keys, where = count(collect(REPO, a.python), Scopes(REPO))
    except Broken as e:
        print(f'static_check: the check itself failed: {e}', file=sys.stderr)
        return 2
    print(f'src, tools and server read in {time.monotonic() - began:.0f} s; every planted fault was found')
    if a.write:
        write_baseline(path, keys)
        print(f'{BASELINE}: {sum(keys.values())} findings')
        return 0
    with open(path, encoding='utf-8') as f:
        return compare(keys, where, collections.Counter(json.load(f)))


if __name__ == '__main__':
    sys.exit(main())
