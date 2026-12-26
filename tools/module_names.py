# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Does every import and every module path in a string name a module that exists? Nothing is run or imported (#377).

    python tools/module_names.py            # exit 1: a name that leads nowhere
    python tools/module_names.py --unseen   # the names that are put together at run time: to be read by a person

It looks at the files that git tracks:

    Python (by its syntax tree)   every import, the names in `from ours import name` too; the first argument of
                                  patch(), import_module(), run_module(), find_spec(); a string that is a dotted name
                                  of the package; os.path.join(REPO, 'src', <package>, ...) and pathlib.Path(...)
    every text file, by line      <package>.a.b, src/<package>/a/b.py, `from <package>.a import b` inside a string,
                                  `python -m x`, `python tools/x.py`: shell, YAML, specs, Dockerfiles, comments,
                                  documents (not those of HISTORY)

What it does not see: names that are put together while the program runs (--unseen lists the places), an attribute
of a class in a patch target ('a.Class.method': only a.Class is looked up), names in binary files, and whether a
module of somebody else has the name that is imported from it.

The second half of this file, `Names`, holds the rules for the old name of the package, whisperwriter: which
occurrence is the package and which one stays (tools/old_names.toml). tools/rename_package.py and
tests/test_old_names.py use it.
"""
import argparse
import ast
import builtins
import fnmatch
import functools
import os
import re
import subprocess
import sys
import tomllib
from typing import NamedTuple

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD, NEW = 'whisperwriter', 'whispernib'
LIST = 'tools/old_names.toml'
ALIAS = f'src/{OLD}.py'

# Modules of other people. A name that is neither here, nor in the standard library, nor ours is a finding: that is
# how a misspelled import is found without importing anything. A new dependency is added here.
ELSEWHERE = frozenset('''
    PIL PyInstaller PySide6 Xlib _soundfile_data annotated_types babel comtypes coverage cryptography ctranslate2
    dbusmock dotenv evdev fastapi faster_whisper fomantic_qt fontTools gi httpcore httpx huggingface_hub jeepney joserfc
    jsonschema kenlm keyring librosa nbformat numpy onnxruntime onnxruntime_ep_webgpu openai opencc opentelemetry
    packaging peft pip psutil pyarrow pydantic pydantic_core pydantic_settings pynput pynvml pyperclip pypinyin
    rapidfuzz safetensors sherpa_onnx shiboken6 sounddevice soundfile starlette tokenizers torch transformers
    truststore uvicorn venv webrtcvad winui3 yaml'''.split())

# `whispernib.x` that is not the package: files and a label of the test image; and in the files of the server its
# loggers and measurements. (Everywhere, `audio` or `model` would hide a wrong name of a module.)
TAKEN = frozenset('service desktop png spec yaml exe suite'.split())
TAKEN_BY_THE_SERVER = frozenset('''
    accounts gateway outcome request audio model backend device tokens queue decode status bytes seconds post_process
    post_processing'''.split())
SERVER = ('server/*', 'deploy/*', 'tests/test_gateway*.py', 'tests/test_accounts*.py')

# Records of what was: a file that they name may be gone. (docs/ otherwise is checked.)
HISTORY = ('CHANGELOG.md', 'docs/superpowers/*', 'docs/rewrite-*', 'docs/research/*', 'docs/rc*-*.md', 'docs/r[0-9]*',
           'docs/project-rename-design.md', 'docs/model-rename-design.md', 'docs/single-instance-design.md',
           'docs/NOTES-zh-TW.md', 'docs/provenance.md', 'tests/fixtures/*.tsv',
           'tools/static-check/baseline.json')
# These hold wrong names on purpose, or both names.
NOT_CHECKED = ('tools/old_names.toml', 'tools/module_names.py', 'tools/rename_package.py', 'tests/test_module_names.py',
               'tests/test_old_names.py', 'tests/test_rename_package.py', 'tests/fixtures/static_check_planted.py', ALIAS)
# Files beside a module that git does not track.
UNTRACKED = ('*.ngram', '*.ngram.part')

CALLS = ('patch', 'import_module', 'run_module', 'find_spec', 'resolve_name', '__import__')


class Finding(NamedTuple):
    path: str
    line: int
    name: str
    why: str

    def __str__(self):
        return f'{self.path}:{self.line}: {self.name}: {self.why}'


def tracked(root):
    """{path: mode} of what git tracks in `root` and is there."""
    out = subprocess.run(['git', '-C', root, 'ls-files', '-s', '-z'], capture_output=True, check=True).stdout.decode()
    found = {}
    for entry in filter(None, out.split('\0')):
        about, path = entry.split('\t', 1)
        if os.path.lexists(os.path.join(root, path)):
            found[path] = about.split()[0]
    return found


def read(root, path):
    """The text of a file, None for a binary one. Line ends are kept."""
    with open(os.path.join(root, path), 'rb') as f:
        data = f.read()
    if b'\0' in data:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


# -- the names of a module, from its syntax tree -------------------------------------------------------------------

def bound(tree):
    """Every name that the top level of a module binds, or None when that cannot be said (import *)."""
    names = set()

    def target(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Name):
                names.add(n.id)

    def walk(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
                for n in ast.walk(node):            # a function that sets a global
                    if isinstance(n, ast.Global):
                        names.update(n.names)
                continue
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    names.add((alias.asname or alias.name).split('.')[0])
            for n in ast.walk(node) if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Expr)) else ():
                if isinstance(n, (ast.Name, ast.NamedExpr)) and isinstance(getattr(n, 'ctx', None), ast.Store):
                    names.add(n.id)
            for field in ('target', 'items', 'pattern'):
                part = getattr(node, field, None)
                for one in part if isinstance(part, list) else [part]:
                    if isinstance(one, ast.withitem):
                        one = one.optional_vars
                    if isinstance(one, ast.AST):
                        target(one)
            for field in ('body', 'orelse', 'finalbody'):
                walk(getattr(node, field, None) or [])
            for handler in getattr(node, 'handlers', None) or []:
                walk(handler.body)
    walk(tree.body)
    return None if '*' in names or '__getattr__' in names else names | {
        '__name__', '__file__', '__doc__', '__path__', '__spec__', '__dict__'}


class Tree:
    """The files of a checkout, and what a dotted name leads to."""

    def __init__(self, root, files=None):
        self.root = root
        self.files = tracked(root) if files is None else files
        self.folders = {''}
        for path in self.files:
            while path := os.path.dirname(path):
                self.folders.add(path)
        self.package = NEW if f'src/{NEW}' in self.folders else OLD
        # a module's name at the top: every folder that holds a script is on sys.path of somebody
        self.tops = {}
        for path in self.files:
            if path.endswith('.py'):
                self.tops.setdefault(os.path.basename(path)[:-3], []).append(path)
                folder = os.path.dirname(path)
                while folder:
                    if folder not in self.tops.setdefault(os.path.basename(folder), []):
                        self.tops[os.path.basename(folder)].append(folder)
                    folder = os.path.dirname(folder)
        for name in (OLD, NEW):         # the package has one place
            self.tops[name] = [f'src/{name}'] if f'src/{name}' in self.folders else []

    @functools.lru_cache(maxsize=None)
    def parse(self, path):
        text = read(self.root, path)
        try:
            return ast.parse(text or '')
        except SyntaxError:
            return None

    @functools.lru_cache(maxsize=None)
    def names(self, path):
        tree = self.parse(path)
        return None if tree is None else bound(tree)

    def _from(self, place, parts):
        """What is wrong with `parts` below the file or folder `place`, or None."""
        for i, part in enumerate(parts):
            if place in self.folders:
                if f'{place}/{part}' in self.folders and any(
                        f.startswith(f'{place}/{part}/') and f.endswith('.py') for f in self.files):
                    place = f'{place}/{part}'
                    continue
                if f'{place}/{part}.py' in self.files:
                    place = f'{place}/{part}.py'
                    continue
                init = f'{place}/__init__.py'
                if init not in self.files:
                    return f'there is no {part} in {place}/'
                names = self.names(init)
                where = f'{place}/'
            else:
                names, where = self.names(place), place
            if names is None or part in names or part in vars(builtins):
                return None
            return f'there is no {part} in {where}'
        return None

    def lookup(self, dotted):
        """None when the name leads to a module or to a name of one, else what is wrong."""
        top, *rest = dotted.split('.')
        if top in (OLD, NEW) and not self.tops[top]:
            return f'there is no package {top}'
        places = self.tops.get(top)
        if places is None or (top not in (OLD, NEW) and (top in sys.stdlib_module_names or top in ELSEWHERE)):
            known = top in sys.stdlib_module_names or top in ELSEWHERE
            return None if known else f'no module {top} (one of somebody else: add it to ELSEWHERE in tools/module_names.py)'
        wrong = [self._from(place, rest) for place in places]
        return None if None in wrong else wrong[0]

    def there(self, path):
        """Whether a path, with * or {a,b} in it perhaps, is in the checkout."""
        if any(fnmatch.fnmatch(os.path.basename(path), p) for p in UNTRACKED):
            return True
        path = re.sub(r'\{\w*\}', '*', path)            # f'src/whisperwriter/{name}'
        if m := re.search(r'\{([^{}]*)\}', path):
            return all(self.there(path[:m.start()] + part + path[m.end():]) for part in m[1].split(','))
        path = path.rstrip('/')
        if '*' in path or '?' in path:
            pattern = path.replace('/**', '/*')
            return any(fnmatch.fnmatch(f, pattern) for f in (*self.files, *self.folders))
        return path in self.files or path in self.folders


# -- the check -----------------------------------------------------------------------------------------------------

_BOTH = f'(?:{OLD}|{NEW})'
_DOTTED = re.compile(rf'(?<![\w./\\-]){_BOTH}(?:\.[A-Za-z_]\w*)+(?![\w/*{{])')
_IN_TEXT = re.compile(rf'\bfrom ({_BOTH}[\w.]*) import ((?:\w+(?: as \w+)?)(?:, *\w+(?: as \w+)?)*)')
_PATH = re.compile(rf'(?<![\w-])((?:src|_internal)/{_BOTH}(?:/[\w./*{{}},-]*)?|(?<![/.}}]){_BOTH}/[\w/-]+\.py\b)')
_MINUS_M = re.compile(r'''(?:python[\w.]*["']?|\$\{?\w*PY\w*\}?["']?)\s+(?:-[A-Zu]+\s+)*-m\s+([A-Za-z_][\w.]*)''')
_SCRIPT = re.compile(r'''python[\w.]*["']?\s+(?:-\w+\s+)*((?:tools|packaging|server|tests|src)/[\w./-]+\.py)\b''')
_UNITTEST = re.compile(r'-m unittest\s+((?:tests\.[\w.]+\s*)+)')


def is_taken(path, dotted):
    top, word = dotted.split('.')[:2]
    return top == NEW and (word in TAKEN or word in TAKEN_BY_THE_SERVER
                           and any(fnmatch.fnmatch(path, p) for p in SERVER))


def _is_history(path):
    return any(fnmatch.fnmatch(path, p) for p in HISTORY)


def _is_python(path, mode, text):
    if mode == '120000' or text is None:
        return False
    if path.endswith(('.py', '.spec')):
        return True
    return path.startswith('bin/') and '__doc__ =' in text       # sh and Python in one file


def text_findings(tree, path, text):
    names = _names(tree.root)
    for number, line in enumerate(text.split('\n'), 1):
        kept = names.kept_spans(line)

        def stays(match):
            return any(a <= match.start() and match.start() < b for a, b in kept)
        for m in _DOTTED.finditer(line):
            dotted = m[0]
            if stays(m) or is_taken(path, dotted):
                continue
            if dotted.rsplit('.', 1)[-1] in ('py', 'md', 'yaml', 'json'):
                continue
            if why := tree.lookup(dotted):
                yield Finding(path, number, dotted, why)
        for m in _IN_TEXT.finditer(line):
            for name in re.split(', *', m[2]):
                dotted = f'{m[1]}.{name.split(" as ")[0]}'
                if why := tree.lookup(dotted):
                    yield Finding(path, number, dotted, why)
        for m in _PATH.finditer(line):
            where = m[1].rstrip('.,')
            if where.count('{') != where.count('}') or stays(m) or where.endswith(('/-', '-')):
                continue
            place = re.sub('^_internal/', 'src/', where)
            if not tree.there(place if place.startswith('src/') else f'src/{place}'):
                yield Finding(path, number, where, 'there is no such file or folder')
        for m in _MINUS_M.finditer(line):
            if (tree.package, m[1]) != (NEW, OLD) and (why := tree.lookup(m[1].rstrip('.'))):
                yield Finding(path, number, f'-m {m[1]}', why)
        for m in _SCRIPT.finditer(line):
            if not tree.there(m[1]):
                yield Finding(path, number, m[1], 'there is no such file')
        for m in _UNITTEST.finditer(line):
            for dotted in m[1].split():
                if dotted.strip('.').count('.') and (why := tree.lookup(dotted.strip('.'))):
                    yield Finding(path, number, dotted, why)


def _constants(node):
    """The strings in a call to join() or Path(), None for what is no constant."""
    return [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in node.args]


def _called(node):
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ''


def python_findings(tree, path, text):
    try:
        root = ast.parse(text)
    except SyntaxError as error:
        yield Finding(path, error.lineno or 0, 'syntax', str(error))
        return
    folder = os.path.dirname(path)
    absent = set()          # assertFalse(os.path.exists(join(...))): that file must not be there
    for node in ast.walk(root):
        if isinstance(node, ast.Call) and _called(node) in ('assertFalse', 'assertNotIn'):
            absent.update(id(n) for n in ast.walk(node))
    for node in ast.walk(root):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if why := tree.lookup(alias.name):
                    yield Finding(path, node.lineno, alias.name, why)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                place = folder
                for _ in range(node.level - 1):
                    place = os.path.dirname(place)
                for alias in node.names:
                    parts = [*filter(None, base.split('.')), *([] if alias.name == '*' else [alias.name])]
                    if why := tree._from(place, parts):
                        yield Finding(path, node.lineno, '.' * node.level + base, why)
                continue
            top = base.split('.')[0]
            for alias in node.names:
                dotted = base if alias.name == '*' else f'{base}.{alias.name}'
                if top in sys.stdlib_module_names or top in ELSEWHERE:
                    dotted = base
                if why := tree.lookup(dotted):
                    yield Finding(path, node.lineno, dotted, why)
        elif isinstance(node, ast.Call):
            called, strings = _called(node), _constants(node)
            if called in CALLS and strings and strings[0] and re.fullmatch(r'[A-Za-z_]\w*(\.\w+)+', strings[0]):
                if why := tree.lookup(strings[0]):
                    yield Finding(path, node.lineno, strings[0], why)
            elif called in ('join', 'Path', 'read', 'PurePath') and tree.package in strings and id(node) not in absent:
                at = strings.index(tree.package)
                if at and strings[at - 1] != 'src' and not re.search('(?i)src', ast.unparse(node.args[at - 1])):
                    continue            # ~/.local/share/whispernib/..., a folder that a test makes
                parts = []
                for one in strings[at:]:
                    if one is None:
                        break
                    parts.append(one)
                if set(parts) & {'profiles', 'profile', 'dictation-stats.tsv'}:
                    continue
                if not tree.there('src/' + '/'.join(parts)):
                    yield Finding(path, node.lineno, '/'.join(parts), 'there is no such file or folder in src/')


def check(root=REPO, tree=None, allowed=True):
    """Every finding, in the order of the files; without those of [[leads_nowhere]] in tools/old_names.toml."""
    tree = tree or Tree(root)
    known = [(entry['path'].replace(OLD, tree.package), entry['name'].format(package=tree.package))
             for entry in _names(tree.root).data['leads_nowhere']] if allowed else []
    found, seen = [], 0
    for path, mode in sorted(tree.files.items()):
        if mode == '120000' or path in NOT_CHECKED:
            continue
        text = read(tree.root, path)
        if text is None:
            continue
        python = _is_python(path, mode, text)
        seen += python
        if python:
            found += python_findings(tree, path, text)
        if not _is_history(path):
            found += text_findings(tree, path, text)
    if not seen or f'src/{tree.package}' not in tree.folders:
        raise SystemExit(f'{root}: no package and no Python file there: nothing was checked')
    return sorted(f for f in dict.fromkeys(found)
                  if not any(fnmatch.fnmatch(f.path, path) and fnmatch.fnmatch(f.name, name) for path, name in known))


def unseen(root=REPO, tree=None):
    """[(path, line, code)]: names of modules that are put together at run time."""
    tree, found = tree or Tree(root), []
    for path, mode in sorted(tree.files.items()):
        text = None if mode == '120000' else read(tree.root, path)
        if path in NOT_CHECKED or not _is_python(path, mode, text):
            continue
        for node in ast.walk(tree.parse(path) or ast.Module([], [])):
            strings = []
            if isinstance(node, ast.JoinedStr):
                strings = [v.value for v in node.values if isinstance(v, ast.Constant)]
            elif isinstance(node, ast.BinOp):
                strings = [n.value for n in (node.left, node.right)
                           if isinstance(n, ast.Constant) and isinstance(n.value, str)]
            elif isinstance(node, ast.Call) and _called(node) == 'format' and isinstance(node.func, ast.Attribute):
                strings = [node.func.value.value] if isinstance(node.func.value, ast.Constant) else []
            glued = any(re.search(rf'(?<![\w-]){tree.package}[\w.]*\.(\{{|%|$)|(?<![\w.-]){tree.package}/[\w/]*(\{{|%|$)',
                                  str(s)) and not re.search(r'\.config/|share/', str(s)) for s in strings)
            # (CALLS without a constant: the name comes from a variable)
            variable = (isinstance(node, ast.Call) and _called(node) in CALLS[1:] and node.args
                        and not isinstance(node.args[0], ast.Constant) and 'PathFinder' not in ast.unparse(node.func))
            target = (isinstance(node, ast.Call) and ast.unparse(node.func) in ('patch', 'mock.patch') and node.args
                      and isinstance(node.args[0], (ast.BinOp, ast.JoinedStr, ast.Name)))
            if isinstance(node, ast.Call) and _called(node) in ('join', 'Path') and tree.package in _constants(node):
                rest = _constants(node)
                variable = None in rest[rest.index(tree.package):] and 'PROFILES' not in ast.unparse(node)
            if glued or variable or target:
                found.append((path, node.lineno, ast.get_source_segment(text, node).split('\n')[0][:110]))
    return sorted(set(found))


# -- which occurrence of the old name is the package ---------------------------------------------------------------

# The package, by what is around the name on its line. Whatever is neither here nor in `stays` is left alone and
# named: nobody guesses.
PACKAGE = [re.compile(p) for p in (
    rf'(?:\b|\\n)(?:from|import)\s+{OLD}\b',                            # 'import sys\nfrom whisperwriter import x'
    rf'\bsrc/{OLD}\b',
    rf'''(?<![A-Za-z0-9]){OLD}\\{{0,2}}\.(?=[A-Za-z_*{{<%(\['"`])''',   # whisperwriter.ui, 'whisperwriter.'
    rf'(?<![A-Za-z0-9]){OLD}/',                                         # whisperwriter/ui/theme.py
    rf'''(?<!\\)['"`]{OLD}['"`]''',                                     # 'whisperwriter'
    rf'-m {OLD}\b',
    rf'''(?<![A-Za-z0-9]){OLD}_(?=zh|en\b|en\.|[<{{*'"`])''',           # whisperwriter_zh_TW.ts
    rf'\({OLD}, ',                                                      # patch.object(whisperwriter, ...)
    rf'\bpackage {OLD}\b', rf'\b{OLD} package\b', rf'_WITH_{OLD}\b',
    rf'<bundle>/{OLD}\b', rf"\+ '/{OLD}'",
)]


class Names:
    """What stays and what is the package (tools/old_names.toml)."""

    def __init__(self, data):
        self.data = data
        self.renamed = data['renamed']
        self.stays = [(entry, [re.compile(p) for p in entry.get('match', ())]) for entry in data['stays']]
        self.untouched = {entry['path']: entry['why'] for entry in data['untouched']}
        self.kept_paths = {p for entry in data['stays'] for p in entry.get('paths', ())}
        self.kept_paths |= {link[0] for entry in data['stays'] for link in entry.get('links', ())} | {ALIAS}
        # {path in the renamed tree: {old line: new line}}
        self.sentences = {}
        for s in data['sentence']:
            self.sentences.setdefault(s['path'].format(package=NEW), {})[s['old']] = s['new']

    @classmethod
    def load(cls, root=REPO):
        with open(os.path.join(root, LIST), 'rb') as f:
            return cls(tomllib.load(f))

    def kept_spans(self, line):
        return [m.span() for _entry, patterns in self.stays for p in patterns for m in p.finditer(line)] \
            if OLD in line else []

    def occurrences(self, line):
        """[(start, verdict, why)] of the old name on a line: 'stays', 'package' or 'unknown'."""
        found = []
        for m in re.finditer(OLD, line):
            def inside(pattern):
                return any(k.start() <= m.start() and m.end() <= k.end() for k in pattern.finditer(line))
            why = next((entry['name'] for entry, patterns in self.stays if any(map(inside, patterns))), None)
            if why:
                found.append((m.start(), 'stays', why))
            else:
                found.append((m.start(), 'package' if any(map(inside, PACKAGE)) else 'unknown', ''))
        return found

    def new_path(self, path):
        """Where a file is after the rename."""
        if path in self.kept_paths or path in self.untouched:
            return path
        for old, new in ((f'src/{OLD}/', f'src/{NEW}/'), (f'translations/{OLD}_', f'translations/{NEW}_')):
            if path.startswith(old):
                return new + path[len(old):]
        return path

    def new_line(self, path, line):
        """(the line after the rename, its occurrences). `path` is that of the renamed tree."""
        end = '\r' if line.endswith('\r') else ''
        sentence = self.sentences.get(path, {}).get(line.removesuffix('\r'))
        if sentence is not None:
            return sentence + end, []
        occurrences = self.occurrences(line)
        for start, verdict, _why in reversed(occurrences):
            if verdict == 'package':
                line = line[:start] + NEW + line[start + len(OLD):]
        return line, occurrences

    def left(self, root, files=None):
        """[(path, line, text, verdict)]: every old name that no rule keeps. Empty after the rename."""
        found = []
        done = {(path, new) for path, lines in self.sentences.items() for new in lines.values()}
        for path, mode in sorted((files or tracked(root)).items()):
            if path in self.untouched:
                continue
            if OLD in path and path not in self.kept_paths:
                found.append((path, 0, path, 'path'))
            text = None if mode == '120000' else read(root, path)
            if text is None or OLD not in text:
                continue
            for number, line in enumerate(text.split('\n'), 1):
                if OLD in line and (path, line.rstrip('\r')) not in done:
                    found += [(path, number, line.strip(), verdict)
                              for _start, verdict, _why in self.occurrences(line) if verdict != 'stays']
        return found


@functools.lru_cache(maxsize=None)
def _names(root):
    path = os.path.join(root, LIST)
    return Names.load(root) if os.path.exists(path) else Names.load(REPO)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--unseen', action='store_true', help='list the names that are put together at run time')
    parser.add_argument('--root', default=REPO, help='another checkout')
    args = parser.parse_args(argv)
    if args.unseen:
        for path, line, code in unseen(args.root):
            print(f'{path}:{line}: {code}')
        return 0
    tree = Tree(args.root)
    found = check(args.root, tree)
    print(*found, sep='\n', end='\n' if found else '')
    print(f'{len(found)} names lead nowhere ({len(tree.files)} files, package {tree.package})')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
