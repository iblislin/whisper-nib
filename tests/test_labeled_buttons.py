# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A button with an icon AND a text is a labeled icon button (#450, maintainer 2026-12-26;
.claude/rules/ui-design.md section Look). `widgets/buttons.py` `Button` does it by itself, whenever
the button has both, also when either comes later. An icon alone stays `ui icon button`.

Three layers:

- the widget: every order in which a button gets and loses its icon and its text;
- the SOURCE (`src/whisperwriter/`): no sign (▶ ● ■) in the text of a button in place of an icon,
  no `labeled=False` without its reason beside it, and no other way to make a button with an icon;
- the BUILT widgets (`wrong_forms`): tests/test_window_min_width.py walks the main window with it,
  tests/test_evalset_ui.py and tests/test_correction_popup.py their windows.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_labeled_buttons
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from button_form import has_square, is_labeled, sign_in, wrong_forms  # noqa: E402
from test_no_ellipsis_in_buttons import (catalogue_translations, callee,  # noqa: E402
                                         package_trees)
from theme_support import apply_theme_fresh  # noqa: E402
from whisperwriter.ui.widgets.buttons import Button  # noqa: E402

TRANSLATIONS = os.path.join(REPO, 'translations')

# file -> why it may give a plain Qt button an icon (each is no Fomantic `ui button`)
OTHER_BUTTONS = {
    'ui/widgets/vertical_tabs.py': 'an item of `ui vertical tabular menu`, not a button',
    'ui/widgets/chip_editor.py': 'the delete icon of a chip: an icon alone',
    'ui/window_base.py': 'the close button of a frameless window: an icon alone',
}


def setUpModule():
    saved = APP.font(), APP.palette(), APP.styleSheet()

    def restore():
        from whisperwriter.ui import theme
        from whisperwriter.ui.widgets.widget_lists import set_style_sheet
        theme.remove_theme_helpers(APP)
        set_style_sheet(APP, saved[2])
        APP.setPalette(saved[1])
        APP.setFont(saved[0])

    unittest.addModuleCleanup(restore)
    apply_theme_fresh(APP)


class TheWidgetTakesTheForm(unittest.TestCase):
    """Whatever the order, a button with an icon and a text has the square; else it has not."""

    def button(self, *args, **kwargs):
        button = Button(*args, **kwargs)
        self.addCleanup(button.deleteLater)
        return button

    def assert_labeled(self, button):
        self.assertTrue(is_labeled(button))
        self.assertEqual(button.icon_rect().left(), 0)          # the square stands at the edge
        self.assertGreater(button.text_x(), button.icon_rect().right())

    def test_icon_and_text_at_the_start(self):
        for variant in ('default', 'primary', 'basic', 'red'):
            with self.subTest(variant):
                self.assert_labeled(self.button('加入', variant, icon='plus'))

    def test_an_icon_alone_is_an_icon_button(self):
        button = self.button(icon='plus')
        self.assertFalse(has_square(button))
        self.assertEqual(button.sizeHint(), self.button(icon='plus', labeled=False).sizeHint())
        self.assertLess(button.sizeHint().width(), self.button('加', icon='plus').sizeHint().width())

    def test_a_text_alone_is_as_wide_as_before(self):
        plain = self.button('加入')
        self.assertFalse(has_square(plain))
        self.assertIsNone(plain.icon_rect())
        other = self.button('加入', labeled=False)
        self.assertEqual(plain.sizeHint(), other.sizeHint())

    def test_the_text_comes_later(self):
        button = self.button(icon='plus')
        button.setText('加入')
        self.assert_labeled(button)
        self.assertEqual(button.sizeHint(), self.button('加入', icon='plus').sizeHint())

    def test_the_icon_comes_later(self):
        button = self.button('加入')
        button.set_icon('plus')
        self.assert_labeled(button)
        self.assertEqual(button.sizeHint(), self.button('加入', icon='plus').sizeHint())

    def test_both_come_later_in_either_order(self):
        first = self.button('')
        first.setText('下載')
        first.set_icon('download-simple')
        self.assert_labeled(first)
        second = self.button()
        second.set_icon('download-simple')
        second.setText('下載')
        self.assert_labeled(second)

    def test_losing_and_getting_back(self):
        button = self.button('下載', icon='download-simple')
        wide = button.sizeHint()
        button.set_icon(None)
        self.assertFalse(has_square(button))
        self.assertEqual(button.sizeHint(), self.button('下載').sizeHint())
        button.set_icon('download-simple')
        self.assert_labeled(button)
        button.setText('')
        self.assertFalse(has_square(button))
        self.assertEqual(button.sizeHint(), self.button(icon='download-simple').sizeHint())
        button.setText('下載')
        self.assert_labeled(button)
        self.assertEqual(button.sizeHint(), wide)
        self.assertEqual(button.icon_name(), 'download-simple')

    def test_an_exception_says_so(self):
        button = self.button('加入', icon='plus', labeled=False)
        button.setText('加入詞')
        button.set_icon('check')
        self.assertFalse(has_square(button))

    def test_loading_hides_the_square_and_keeps_the_size(self):
        button = self.button('加入', icon='plus')
        size = button.sizeHint()
        button.set_loading(True)
        self.assertEqual(button.sizeHint(), size)
        self.assertFalse(has_square(button))
        button.set_loading(False)
        self.assert_labeled(button)


# -- the source ----------------------------------------------------------------------------------

def names_a_button(name):
    return name == 'btn' or 'button' in name.lower()


class ButtonStrings(ast.NodeVisitor):
    """(line, string) of every literal in a call that gives a button its text: `Button(...)`,
    `..._button(...)`, `..._button.setText(...)`, `add_action(...)` and `self.setText` in a class
    that is a button. Constants by name count too (`PAUSE_TEXT`)."""

    def __init__(self):
        self.found, self.classes = [], []

    def visit_ClassDef(self, node):
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()

    def visit_Call(self, node):
        name = callee(node) or ''
        takes = name in ('Button', 'add_action') or name.lower().endswith('button')
        if name == 'setText' and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            owner_name = getattr(owner, 'attr', getattr(owner, 'id', ''))
            takes = names_a_button(owner_name) or (
                owner_name == 'self' and bool(self.classes) and self.classes[-1].endswith('Button'))
        if takes:
            for argument in [*node.args, *(k.value for k in node.keywords)]:
                self.found.extend((node.lineno, n.value) for n in ast.walk(argument)
                                  if isinstance(n, ast.Constant) and isinstance(n.value, str))
        self.generic_visit(node)

    def visit_Assign(self, node):
        for target in node.targets:
            name = getattr(target, 'attr', getattr(target, 'id', ''))
            if name.isupper() or name.endswith('_text'):
                if any(word in name.upper() for word in ('BUTTON', 'PAUSE', 'RESUME', 'RECORD',
                                                        'PLAY', 'SAVE', 'UPDATE', 'WITHDRAW')):
                    self.found.extend((node.lineno, n.value) for n in ast.walk(node.value)
                                      if isinstance(n, ast.Constant) and isinstance(n.value, str))
        self.generic_visit(node)


def signs(tree):
    visitor = ButtonStrings()
    visitor.visit(tree)
    return [(line, text) for line, text in visitor.found if sign_in(text)]


def quiet_exceptions(source):
    """Lines of `labeled=False` with no comment on the line or the two above it."""
    lines = source.splitlines()
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            for keyword in node.keywords:
                if (keyword.arg == 'labeled' and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is False):
                    around = lines[max(0, keyword.value.lineno - 3):keyword.value.lineno]
                    if not any('#' in line for line in around):
                        out.append(keyword.value.lineno)
    return out


def other_ways(tree):
    """What makes a button with an icon past `widgets/buttons.py`: fomantic-qt's own button
    classes, or a plain Qt button that gets an icon."""
    found, qt = [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'fomantic_qt.button':
            found += [a.name for a in node.names]
        if isinstance(node, ast.ImportFrom) and node.module == 'fomantic_qt':
            found += [a.name for a in node.names if a.name == 'button']
        if isinstance(node, ast.ImportFrom) and node.module == 'PySide6.QtWidgets':
            qt |= {a.name for a in node.names} & {'QPushButton', 'QToolButton', 'QAbstractButton'}
    if qt and any(isinstance(n, ast.Call) and callee(n) == 'setIcon' for n in ast.walk(tree)):
        # an icon on a menu's action or the tray is no button's
        if any(_is_button_icon(n) for n in ast.walk(tree)):
            found += sorted(qt)
    return found


def _is_button_icon(node):
    if not (isinstance(node, ast.Call) and callee(node) == 'setIcon'
            and isinstance(node.func, ast.Attribute)):
        return False
    owner = node.func.value
    name = getattr(owner, 'attr', getattr(owner, 'id', ''))
    return name == 'self' or names_a_button(name)


class NoOtherWay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trees = package_trees()

    def test_the_scan_reads_the_buttons(self):
        """Control."""
        found = set()
        for tree in self.trees.values():
            visitor = ButtonStrings()
            visitor.visit(tree)
            found |= {text for _line, text in visitor.found}
        for known in ('plus', '略過', '重錄', '暫停 (Ctrl+P)', 'download-simple'):
            self.assertIn(known, found)

    def test_the_scan_catches_a_sign(self):
        snippet = ast.parse("self._make_button('▶ 播放', f)\n"
                            "self.record_button.setText('■ 停' if x else '● 錄')\n"
                            "Button(tr('✕ Close'))\n"
                            "PAUSE_TEXT = '⏸ 暫停'\n"
                            "Button('0.3 → 0.4')\n"
                            "Button('−3 秒')\n")
        self.assertEqual(sorted(text for _line, text in signs(snippet)),
                         sorted(['▶ 播放', '■ 停', '● 錄', '✕ Close', '⏸ 暫停']))

    def test_no_sign_in_the_text_of_a_button(self):
        offending = [(rel, line, text) for rel, tree in self.trees.items()
                     for line, text in signs(tree)]
        self.assertEqual(sorted(offending), [], 'a sign in place of an icon: give the button '
                         'icon=<Phosphor name> (ui-design.md)')

    def test_no_sign_in_a_translation_of_a_button(self):
        sources = set()
        for tree in self.trees.values():
            visitor = ButtonStrings()
            visitor.visit(tree)
            sources |= {text for _line, text in visitor.found}
        for language in ('zh_TW', 'en'):
            catalogue = catalogue_translations(
                os.path.join(TRANSLATIONS, f'whisperwriter_{language}.ts'))
            offending = [(s, t) for s in sources for t in catalogue.get(s, []) if sign_in(t)]
            self.assertEqual(sorted(offending), [], language)

    def test_the_scan_catches_a_quiet_exception(self):
        self.assertEqual(quiet_exceptions("x = 1\ny = 2\nButton('a', icon='x', labeled=False)\n"),
                         [3])
        self.assertEqual(quiet_exceptions("# the row has no room for it (#999)\n"
                                          "Button('a', icon='x', labeled=False)\n"), [])

    def test_every_exception_has_its_reason(self):
        found = []
        for rel in self.trees:
            with open(os.path.join(REPO, 'src', 'whisperwriter', rel), encoding='utf-8') as f:
                found += [(rel, line) for line in quiet_exceptions(f.read())]
        self.assertEqual(found, [])

    def test_the_scan_catches_another_way(self):
        planted = ast.parse('from PySide6.QtWidgets import QPushButton\n'
                            'b = QPushButton("x")\nopen_button.setIcon(i)\n')
        self.assertEqual(other_ways(planted), ['QPushButton'])
        planted = ast.parse('from fomantic_qt.button import Button\n')
        self.assertEqual(other_ways(planted), ['Button'])

    def test_every_button_with_an_icon_is_made_by_the_one_class(self):
        found = {rel for rel, tree in self.trees.items() if other_ways(tree)}
        found.discard('ui/widgets/buttons.py')
        self.assertEqual(sorted(found - set(OTHER_BUTTONS)), [])
        for rel, reason in OTHER_BUTTONS.items():
            self.assertIn(rel, self.trees, rel)
            self.assertTrue(reason)


# -- the server's pages ----------------------------------------------------------------------------

ACCOUNTS = os.path.join(REPO, 'server', 'accounts')
# an element with its classes and everything up to its end tag (buttons are not nested)
ELEMENT = re.compile(r'<(a|button)\b[^>]*?class="([^"]*)"[^>]*>(.*?)</\1>', re.S)
ICON = re.compile(r'app-icon|<i\b|<svg\b|<img\b')


def plain_icon_buttons(markup):
    """The `ui button`s of `markup` with an icon and words that are not `ui labeled icon button`."""
    found = []
    for _tag, classes, inner in ELEMENT.findall(markup):
        names = classes.split()
        words = re.sub(r'<[^>]*>', '', inner).strip()
        if ('ui' in names and 'button' in names and ICON.search(inner) and words
                and not {'labeled', 'icon'} <= set(names)):
            found.append(classes)
    return found


class TheServersPages(unittest.TestCase):
    def test_the_scan_catches_one(self):
        button = '<a class="ui button" href="/"><i class="icon"></i>Back</a>'
        self.assertEqual(plain_icon_buttons(button), ['ui button'])
        self.assertEqual(plain_icon_buttons(button.replace('ui button', 'ui labeled icon button')), [])

    def test_no_button_has_an_icon_in_the_plain_form(self):
        seen, offending = 0, []
        folder = os.path.join(ACCOUNTS, 'templates')
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                markup = f.read()
            seen += len(ELEMENT.findall(markup))
            offending += [(name, classes) for classes in plain_icon_buttons(markup)]
        self.assertGreater(seen, 4, 'control: the buttons of the templates were read')
        self.assertEqual(offending, [])


# -- the built widgets ---------------------------------------------------------------------------

class TheWalkCatches(unittest.TestCase):
    """The planted cases of `wrong_forms`, which other modules run over their windows."""

    def test_planted(self):
        root = QWidget()
        self.addCleanup(root.deleteLater)
        good = Button('好', icon='plus', parent=root)
        alone = Button(icon='plus', parent=root)
        text = Button('好', parent=root)
        # planted: the plain form, a sign in the text, and a plain Qt button with an icon
        plain = Button('壞', icon='plus', labeled=False, parent=root)
        sign = Button('▶ 播放', parent=root)
        qt = QPushButton('壞', root)
        qt.setIcon(APP.style().standardIcon(APP.style().StandardPixmap.SP_MediaPlay))
        self.assertEqual({button for button, _why in wrong_forms(root)}, {plain, sign, qt})
        self.assertTrue(is_labeled(good))
        self.assertFalse(has_square(alone) or has_square(text))


if __name__ == '__main__':
    unittest.main()
