# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
No ellipsis in the text of a button (#237, maintainer 2026-12-21; .claude/rules/ui-design.md
section Look): a button reads 「匯出」, never 「匯出…」, in both languages, unless the rule's
allow-list below names a reason.

Two layers over the same set of texts:

- the SOURCE: every string that reaches a button, found by walking the syntax tree of `src/`: the
  text of `Button(...)` / `QPushButton(...)`, `<name>_button.setText(...)`, a Modal action
  (`add_action`, `yes=` / `no=` / `ok=`), a `ui(action=...)` text, and `self.setText(...)` inside a
  class whose name ends in `Button`; the string may be a literal, `translate(...)`,
  `QT_TRANSLATE_NOOP(...)`, or an upper-case constant (resolved through every module) or a dict of
  them;
- the CATALOGUES: for each of those source texts, its zh-TW translation (and the English plural
  catalogue's entry) in `translations/*.ts`, which is what a Chinese user reads.

`tests/test_no_ellipsis_in_buttons.py` is not about menu items, tray tooltips, progress or
status lines, which keep their 「…」 (「正在載入模型…」 says that something is going on; a button
says what it does).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_no_ellipsis_in_buttons
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import unittest
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(REPO, 'src', 'whisperwriter')
TRANSLATIONS = os.path.join(REPO, 'translations')

ELLIPSIS = re.compile(r'…|\.\.\.')
CONSTANT = re.compile(r'^[A-Z][A-Z0-9_]+$')
TRANSLATE = {'translate'}                       # translate(context, text)
SINGLE = {'tr', '_tr', '_skill_tr', '_import_tr', '_install_tr', 'QT_TR_NOOP'}      # tr(text)
NOOP = {'QT_TRANSLATE_NOOP'}                    # QT_TRANSLATE_NOOP(context, text)
BUTTON_CLASSES = {'Button', 'QPushButton'}
MODAL_KEYWORDS = {'yes', 'no', 'ok'}

# source text -> the stated reason a button may keep its ellipsis. An entry that no button
# needs any more fails the test, so the list cannot go stale. Empty today: the maintainer's
# rule has no exception yet.
ALLOWED = {}


def package_sources():
    for root, _dirs, files in os.walk(PACKAGE):
        for name in sorted(files):
            if name.endswith('.py'):
                path = os.path.join(root, name)
                yield os.path.relpath(path, PACKAGE).replace(os.sep, '/'), path


def parse(source, rel='<snippet>'):
    return ast.parse(source, filename=rel)


def callee(node):
    """The name a call goes through: `f(...)` -> 'f', `a.b.f(...)` -> 'f'."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def constants_of(trees):
    """name -> the AST nodes assigned to an upper-case name, or to a translate call, anywhere."""
    found = {}
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    name = (target.id if isinstance(target, ast.Name)
                            else target.attr if isinstance(target, ast.Attribute) else None)
                    translated = (name and name.endswith('_text') and isinstance(node.value, ast.Call)
                                  and callee(node.value) in TRANSLATE | SINGLE | NOOP)
                    # an upper-case constant, or a `..._text` bound to a translate call
                    # (`browse_text = translate('widgets', 'Browse')`, then `Button(browse_text)`)
                    if name and (CONSTANT.match(name) or translated):
                        found.setdefault(name, []).append(node.value)
    return found


def texts(node, constants, seen=()):
    """The source strings an expression can evaluate to (the English text of a translate call)."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.Call):
        name = callee(node)
        if name in TRANSLATE | NOOP and len(node.args) >= 2:
            return texts(node.args[1], constants, seen)
        if name in SINGLE and node.args:
            return texts(node.args[0], constants, seen)
        if name == 'format' and isinstance(node.func, ast.Attribute):
            return texts(node.func.value, constants, seen)
        return []
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = node.id if isinstance(node, ast.Name) else node.attr
        if name in seen:
            return []
        return [t for value in constants.get(name, []) for t in texts(value, constants, seen + (name,))]
    if isinstance(node, ast.Subscript):
        return texts(node.value, constants, seen)
    if isinstance(node, ast.Dict):
        return [t for value in node.values for t in texts(value, constants, seen)]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [t for value in node.elts for t in texts(value, constants, seen)]
    if isinstance(node, ast.IfExp):
        return texts(node.body, constants, seen) + texts(node.orelse, constants, seen)
    return []


class ButtonTexts(ast.NodeVisitor):
    """Collects (line, expression) for every place a button's text is given."""

    def __init__(self):
        self.found = []
        self.classes = []

    def visit_ClassDef(self, node):
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()

    def visit_Call(self, node):
        name = callee(node)
        if name in BUTTON_CLASSES:
            if node.args:
                self.found.append((node.lineno, node.args[0]))
            self.found.extend((node.lineno, k.value) for k in node.keywords if k.arg == 'text')
        elif name and name.lower().endswith('button') and name not in BUTTON_CLASSES:
            # a helper that makes a button from a text (`self._button('sign_in', SIGN_IN, ...)`):
            # the arguments that are constants or translate calls, not the bare name strings
            self.found.extend((node.lineno, a) for a in node.args
                              if isinstance(a, (ast.Name, ast.Attribute, ast.Call)))
        elif name == 'add_action' and node.args:
            self.found.append((node.lineno, node.args[0]))
        elif name in ('confirm', 'message'):
            self.found.extend((node.lineno, k.value) for k in node.keywords
                              if k.arg in MODAL_KEYWORDS)
        elif name == 'setText' and node.args and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            owner_name = (owner.attr if isinstance(owner, ast.Attribute)
                          else owner.id if isinstance(owner, ast.Name) else '')
            own_button = (owner_name == 'self' and self.classes
                          and self.classes[-1].endswith('Button'))
            if own_button or 'button' in owner_name or owner_name == 'btn':
                self.found.append((node.lineno, node.args[0]))
        self.generic_visit(node)

    def visit_Dict(self, node):
        # a `ui(action=...)` entry of setting_actions: {'text': IMPORT_TEXT, 'icon': ...}
        keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
        if 'text' in keys and 'icon' in keys:
            self.found.append((node.lineno, node.values[keys.index('text')]))
        self.generic_visit(node)


def button_texts(trees_by_name):
    """[(file, line, source text)] of every button text in the given {file: tree}."""
    constants = constants_of(trees_by_name.values())
    out = []
    for rel, tree in trees_by_name.items():
        visitor = ButtonTexts()
        visitor.visit(tree)
        for line, expression in visitor.found:
            for text in texts(expression, constants):
                out.append((rel, line, text))
    return out


def package_trees():
    trees = {}
    for rel, path in package_sources():
        with open(path, encoding='utf-8') as f:
            trees[rel] = parse(f.read(), rel)
    return trees


def catalogue_translations(path):
    """source text -> [translations] of one .ts file (any context)."""
    found = {}
    for message in ET.parse(path).getroot().iter('message'):
        source = message.findtext('source')
        found.setdefault(source, []).extend(
            t.text or '' for t in message.findall('translation'))
        for form in message.iter('numerusform'):
            found[source].append(form.text or '')
    return found


class SourceButtonTexts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found = button_texts(package_trees())

    def test_the_scan_finds_the_buttons(self):
        """Control: it reads the buttons it should, so a clean result is not a scan that never ran."""
        seen = {text for _file, _line, text in self.found}
        self.assertGreater(len(seen), 40, 'few button texts found: the scan reads nothing')
        for known in ('Export', 'Import', 'Browse', 'Export subtitles', 'Sign in', 'Apply',
                      'Revert', 'Press the keys (click again to cancel)'):
            self.assertIn(known, seen)

    def test_the_scan_catches_an_ellipsis(self):
        """Positive control: the same scan flags a button that has one, in each form it can take."""
        snippet = parse(
            "NOOP = QT_TRANSLATE_NOOP('c', 'Save as…')\n"
            "class KeyButton:\n"
            "    LATER = QT_TRANSLATE_NOOP('c', 'Wait...')\n"
            "    def go(self):\n"
            "        self.setText(translate('c', self.LATER))\n"
            "def build(self):\n"
            "    Button(translate('c', NOOP))\n"
            "    self.open_button.setText('Open…')\n"
            "    Modal.confirm(a, b, yes='Keep…')\n"
            "    modal.add_action(tr(NOOP))\n"
            "    {'text': NOOP, 'icon': 'x'}\n")
        found = {text for _f, _l, text in button_texts({'snippet': snippet})}
        self.assertEqual(found, {'Save as…', 'Wait...', 'Open…', 'Keep…'})

    def test_no_button_text_has_an_ellipsis(self):
        offending = {(rel, line, text) for rel, line, text in self.found
                     if ELLIPSIS.search(text) and text not in ALLOWED}
        self.assertEqual(sorted(offending), [], 'a button text with an ellipsis (#237); remove it '
                         'or name the reason in ALLOWED')

    def test_the_allow_list_has_no_stale_entry(self):
        used = {text for _f, _l, text in self.found if ELLIPSIS.search(text)}
        for text, reason in ALLOWED.items():
            self.assertTrue(reason.strip(), text)
            self.assertIn(text, used, f'{text!r} no longer needs its exception')


class CatalogueButtonTexts(unittest.TestCase):
    """What a Chinese (and an English) user reads: the translations of those same texts."""

    @classmethod
    def setUpClass(cls):
        cls.sources = {text for _f, _l, text in button_texts(package_trees())}
        cls.zh = catalogue_translations(os.path.join(TRANSLATIONS, 'whisperwriter_zh_TW.ts'))
        cls.en = catalogue_translations(os.path.join(TRANSLATIONS, 'whisperwriter_en.ts'))

    def test_the_catalogue_is_read_and_holds_the_buttons(self):
        """Control: the catalogue has entries, and the buttons' texts are in it translated."""
        self.assertGreater(len(self.zh), 1000)
        for text in ('Export', 'Import', 'Browse', 'Sign in'):
            self.assertTrue(any(self.zh.get(text, [])), text)
        self.assertEqual(self.zh['Browse'], ['瀏覽'])

    def test_no_button_has_an_ellipsis_in_a_translation(self):
        offending = []
        for text in sorted(self.sources):
            if text in ALLOWED:
                continue
            for catalogue in (self.zh, self.en):
                for translation in catalogue.get(text, []):
                    if ELLIPSIS.search(translation):
                        offending.append((text, translation))
        self.assertEqual(offending, [])

    def test_every_button_text_is_translated(self):
        """A button text with no zh-TW entry shows in English to a Chinese user (and could carry
        an ellipsis this scan cannot see)."""
        missing = [t for t in sorted(self.sources)
                   if re.search(r'[A-Za-z]', t) and not re.search(r'[㐀-鿿]', t)
                   and not any(self.zh.get(t, []))]
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
