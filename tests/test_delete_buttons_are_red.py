# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A button that deletes is red (#309, maintainer 2026-12-25; .claude/rules/ui-design.md, section Look).

Walks the syntax tree of `src/` as tests/test_no_ellipsis_in_buttons.py does, and finds every button
- whose text, accessible name or tooltip begins with "Delete", or with 「刪除」 in the zh-TW catalogue;
- whose variable is named after deleting (`delete_button`, `trash`): its text may be made at run time;
- of NAMED: other words, for something saved that goes.
Each must be made red: `Button(text, 'red')`, `add_action(..., variant='red')`, a question whose yes is
red. There is no exception (maintainer, 2026-12-25).

A small mark on each of many things has a form of its own: grey at rest, red under the mouse and where
the keyboard is. There are two, and MARKS names the tests that hold them to it: the x on a chip, and
the x of a rule in `ui/widgets/list_editor.py` (the 「詞庫」 page's 固定替換), a cell that a delegate
paints and this scan cannot see. Menus are `DangerMenu`'s (#327).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_delete_buttons_are_red
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import unittest
from typing import NamedTuple

import test_no_ellipsis_in_buttons as scan  # noqa: E402  (its reading of texts and catalogues)

DELETES = re.compile(r'Delete\b')
DELETES_ZH = '刪除'
NAMED_AFTER_IT = re.compile(r'delete|trash')
CLASSES = {'Button', 'QPushButton'}
SAYS = {'setText', 'setAccessibleName', 'setToolTip'}

# (file, source text) of buttons with another word
NAMED = {
    ('ui/setting_actions.py', 'Remove'),            # a skill's files
    ('ui/api_account.py', 'Clear'),                 # the stored API key
    ('ui/recent_errors.py', 'Clear the list'),
}
# (file, name): (the module of tests, the class that holds the mark to its form)
MARKS = {
    ('ui/widgets/chip_editor.py', '_DeleteButton'): ('test_semantic_chip_editor', 'TheXOfAChip'),
    ('ui/widgets/list_editor.py', '_CellDelegate'): ('test_settings_widgets', 'TheXOfARow'),
}


# (file, name of the variable): not red yet, and red in 0.4.0-rc.11 (#354). When that is merged, a test
# fails until the entry is taken out.
WAITING = {
    ('ui/transcripts_view.py', ''),                 # the yes of the question
    ('ui/setting_actions.py', ''),                  # the same, for a skill
    ('ui/api_account.py', 'remove_button'),
    ('ui/recent_errors.py', 'clear_button'),
}


class Found(NamedTuple):
    file: str
    line: int
    name: str           # of the variable or the class; '' for an action of a dialog
    texts: tuple
    red: bool


def _name(node):
    return (node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute)
            else '')


def _is_red(node):
    return (isinstance(node, ast.Constant) and node.value == 'red') or _name(node) == 'RED_VARIANT'


def _made_red(call):
    return any(_is_red(a) for a in call.args) or any(_is_red(k.value) for k in call.keywords)


def _makes_button(node):
    if not isinstance(node, ast.Call):
        return False
    name = scan.callee(node) or ''
    return name in CLASSES or (isinstance(node.func, ast.Attribute) and name.endswith('_button')
                               and bool(node.args))


def _buttons_of(rel, scope, constants):
    """The buttons made in one class, or in the module outside of its classes."""
    nodes, todo = [], list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        nodes.append(node)
        if not isinstance(node, ast.ClassDef):          # a class is a scope of its own
            todo.extend(ast.iter_child_nodes(node))
    said, reds, named = {}, set(), {}
    for node in nodes:
        if isinstance(node, ast.Assign) and _makes_button(node.value):
            named[node.value] = _name(node.targets[0])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
            owner = _name(node.func.value)
            if node.func.attr in SAYS:
                said.setdefault(owner, []).extend(scan.texts(node.args[0], constants))
            elif node.func.attr == 'set_variant' and _is_red(node.args[0]):
                reds.add(owner)
    for node in nodes:
        if _makes_button(node):
            name = named.get(node, '')
            texts = [t for a in (*node.args, *(k.value for k in node.keywords))
                     for t in scan.texts(a, constants)]
            yield Found(rel, node.lineno, name, tuple(texts + (said.get(name, []) if name else [])),
                        _made_red(node) or bool(name and name in reds))
        elif isinstance(node, ast.Call) and scan.callee(node) == 'add_action' and node.args:
            yield Found(rel, node.lineno, '', tuple(scan.texts(node.args[0], constants)),
                        _made_red(node))
        elif isinstance(node, ast.Call) and scan.callee(node) == 'confirm':
            yes = [k.value for k in node.keywords if k.arg == 'yes']
            yield Found(rel, node.lineno, '', tuple(t for y in yes for t in scan.texts(y, constants)),
                        _made_red(node))
    if isinstance(scope, ast.ClassDef) and any(_name(b) in CLASSES for b in scope.bases):
        inits = [n for n in nodes if isinstance(n, ast.Call) and scan.callee(n) == '__init__']
        yield Found(rel, scope.lineno, scope.name, tuple(said.get('self', [])),
                    any(_made_red(n) for n in inits))


def buttons(trees):
    constants = scan.constants_of(trees.values())
    return [found for rel, tree in trees.items()
            for scope in (tree, *(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)))
            for found in _buttons_of(rel, scope, constants)]


def deleting(found, chinese):
    """Those of `found` that delete. `chinese`: {source text: [translations]}."""
    return [b for b in found
            if NAMED_AFTER_IT.search(b.name.lower())
            or any(DELETES.match(t) or (b.file, t) in NAMED
                   or any(zh.startswith(DELETES_ZH) for zh in chinese.get(t, ())) for t in b.texts)]


class DeleteIsRed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chinese = scan.catalogue_translations(
            os.path.join(scan.TRANSLATIONS, 'whisperwriter_zh_TW.ts'))
        cls.found = deleting(buttons(scan.package_trees()), cls.chinese)

    def test_every_one_is_red(self):
        grey = [f'{b.file}:{b.line} {b.name} {b.texts}' for b in self.found
                if not b.red and (b.file, b.name) not in MARKS.keys() | WAITING]
        self.assertEqual(grey, [], 'a button that deletes and is not red (#309)')

    def test_the_scan_finds_the_ones_there_are(self):
        """Control: a clean result is not a scan that read nothing."""
        self.assertLessEqual(
            {('ui/model_list.py', 'trash'), ('ui/model_list.py', ''), ('ui/correction_panel.py', ''),
             ('ui/transcripts_view.py', 'delete_button'), ('ui/transcripts_view.py', ''),
             ('ui/unused_line.py', 'delete_button'), ('ui/setting_actions.py', ''),
             ('ui/api_account.py', 'remove_button')},
            {(b.file, b.name) for b in self.found})

    def test_each_way_to_make_one_is_seen(self):
        source = '''
YES = QT_TRANSLATE_NOOP('c', 'Delete')
class Page:
    def build(self):
        self.a = Button(tr(YES))
        self.b = Button('', icon='trash')
        self.b.setAccessibleName(tr('Delete selected'))
        self.delete_button = Button('')
        self.c = Button('')
        self.c.setText(translate('c', 'Erase it'))
        self.d = self._button('d', YES, self.go)
        box.add_action(tr(YES), ACCEPT, primary=True)
        Modal.confirm(self, 'x', 'y', yes=tr(YES))
class Cross(QPushButton):
    def __init__(self):
        super().__init__('')
        self.setToolTip(tr(YES))
'''
        red = (source.replace("tr(YES))\n        self.b", "tr(YES), 'red')\n        self.b")
               .replace("icon='trash')", "icon='trash', variant='red')")
               .replace("delete_button = Button('')", "delete_button = Button('', RED_VARIANT)")
               .replace("self.c.setText", "self.c.set_variant('red')\n        self.c.setText")
               .replace('self.go)', "self.go, variant='red')")
               .replace('primary=True)', "primary=True, variant='red')")
               .replace('yes=tr(YES))', "yes=tr(YES), variant='red')")
               .replace("super().__init__('')", "super().__init__('', 'red')"))
        chinese = {'Erase it': ['刪除它']}
        for text, colour in ((source, False), (red, True)):
            found = deleting(buttons({'x.py': scan.parse(text)}), chinese)
            self.assertEqual([b.red for b in found], [colour] * 8, found)

    def test_others_are_left_alone(self):
        source = "a = Button('Deleted files')\nb = Button('Keep')\nc = QAction('Delete')\n"
        self.assertEqual(deleting(buttons({'x.py': scan.parse(source)}), {}), [])

    def test_each_mark_is_held_to_its_form(self):
        for (file, name), (module, case) in MARKS.items():
            for path, wanted in ((os.path.join(scan.PACKAGE, file), name),
                                 (os.path.join(scan.REPO, 'tests', module + '.py'), case)):
                with open(path, encoding='utf-8') as f:
                    classes = {n.name for n in ast.walk(ast.parse(f.read()))
                               if isinstance(n, ast.ClassDef)}
                self.assertIn(wanted, classes, path)

    def test_no_name_is_stale(self):
        grey = {(b.file, b.name) for b in self.found if not b.red}
        self.assertLessEqual(WAITING, grey, 'red by now: take it out of WAITING')
        texts = {(b.file, t) for b in self.found for t in b.texts}
        self.assertLessEqual(NAMED, texts)


if __name__ == '__main__':
    unittest.main()
