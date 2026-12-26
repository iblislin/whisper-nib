# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#362: only a left click chooses an entry of the program's menus.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_left_click_menu -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import pathlib
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.danger_menu import DangerMenu  # noqa: E402
from whisperwriter.ui.widgets.left_click_menu import left_click_only  # noqa: E402

LEFT, RIGHT, MIDDLE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton
# menus that nobody ever sees, by file: why
ALLOWED = {'ui/widgets/danger_menu.py': "`danger_rules` is never shown: only its style rules are used"}


class Clicks(unittest.TestCase):
    def setUp(self):
        # a button that Qt still takes for held changes the clicks of every later test in this process
        self.addCleanup(lambda: self.assertEqual(APP.mouseButtons(), Qt.MouseButton.NoButton, 'left held'))

    def open(self, menu):
        self.chosen = []
        for name in ('first', 'second'):
            menu.addAction(name).triggered.connect(lambda _checked=False, n=name: self.chosen.append(n))
        menu.addAction('grey').setEnabled(False)
        menu.popup(QPoint(40, 40))
        self.addCleanup(menu.deleteLater)
        self.addCleanup(menu.close)
        self.move(menu, 0)
        return menu

    def place(self, menu, row):
        return menu.actionGeometry(menu.actions()[row]).center()

    def move(self, menu, row):
        """To the entry in small steps: Qt counts no release near the place where the menu opened."""
        for step in range(10, -1, -1):
            QTest.mouseMove(menu, self.place(menu, row) - QPoint(step, 0))

    def test_a_right_click_chooses_nothing_and_a_left_click_does(self):
        for make in (lambda: left_click_only(QMenu()), DangerMenu):
            for button in (RIGHT, MIDDLE):
                with self.subTest(menu=make().metaObject().className(), button=button.name):
                    menu = self.open(make())
                    for row in range(3):
                        QTest.mouseClick(menu, button, pos=self.place(menu, row))
                        QTest.mouseDClick(menu, button, pos=self.place(menu, row))
                        QTest.mouseRelease(menu, button, pos=self.place(menu, row))     # (it ends with the press)
                    self.assertEqual((self.chosen, menu.isVisible()), ([], True))
                    QTest.mouseClick(menu, LEFT, pos=self.place(menu, 1))
                    self.assertEqual((self.chosen, menu.isVisible()), (['second'], False))

    def test_a_plain_menu_takes_the_right_button(self):
        # the control: without the helper Qt chooses the entry
        menu = self.open(QMenu())
        QTest.mouseClick(menu, RIGHT, pos=self.place(menu, 1))
        self.assertEqual((self.chosen, menu.isVisible()), (['second'], False))

    def test_the_right_button_held_down_moved_and_let_go(self):
        # the press opened the menu, so the menu hears only the moves and the release
        menu = self.open(left_click_only(QMenu()))
        self.move(menu, 1)
        QTest.mouseRelease(menu, RIGHT, pos=self.place(menu, 1))
        self.assertEqual((self.chosen, menu.isVisible()), ([], True))
        QTest.mouseClick(menu, LEFT, pos=self.place(menu, 1))
        self.assertEqual(self.chosen, ['second'])

    def test_a_click_outside_closes_it(self):
        for button in (RIGHT, LEFT):
            with self.subTest(button.name):
                menu = self.open(left_click_only(QMenu()))
                QTest.mousePress(menu, button, pos=QPoint(-20, -20))
                self.assertEqual((self.chosen, menu.isVisible()), ([], False))
                QTest.mouseRelease(menu, button, pos=QPoint(-20, -20))

    def test_the_keyboard(self):
        menu = self.open(left_click_only(QMenu()))
        menu.setActiveAction(menu.actions()[0])
        QTest.keyClick(menu, Qt.Key.Key_Down)
        QTest.keyClick(menu, Qt.Key.Key_Return)
        self.assertEqual((self.chosen, menu.isVisible()), (['second'], False))


def menus(source):
    """(line, whether it is given to left_click_only) of each QMenu that `source` makes; a class made
    from QMenu counts as one, which has to give itself."""
    tree = ast.parse(source)

    def name(node):
        return getattr(node, 'id', getattr(node, 'attr', ''))
    given = {id(node.args[0]): node for node in ast.walk(tree)
             if isinstance(node, ast.Call) and name(node.func) == 'left_click_only' and node.args}
    found = [(node.lineno, id(node) in given) for node in ast.walk(tree)
             if isinstance(node, ast.Call) and name(node.func) == 'QMenu']
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any(name(base) == 'QMenu' for base in node.bases):
            inside = {id(child) for child in ast.walk(node)}
            found.append((node.lineno, any(id(call) in inside and name(call.args[0]) == 'self'
                                           for call in given.values())))
    return found


class EveryMenu(unittest.TestCase):
    def test_no_menu_of_the_program_takes_the_right_button(self):
        root = pathlib.Path(REPO, 'src', 'whisperwriter')
        seen, bare = 0, {}
        for path in sorted(root.rglob('*.py')):
            found = menus(path.read_text(encoding='utf-8'))
            seen += len(found)
            lines = [line for line, given in found if not given]
            if lines:
                bare[path.relative_to(root).as_posix()] = lines
        self.assertGreaterEqual(seen, 5, 'the scan finds nothing')
        self.assertEqual({name: len(lines) for name, lines in bare.items()}, dict.fromkeys(ALLOWED, 1),
                         f'give the menu to ui/widgets/left_click_menu.left_click_only: {bare}')

    def test_the_scan(self):
        for source, given in (('m = QMenu(self)', False), ('m = QtWidgets.QMenu()', False),
                              ('m = left_click_only(QMenu(self))', True),
                              ('class M(QMenu):\n    pass', False),
                              ('class M(QMenu):\n    def __init__(self):\n        left_click_only(self)', True)):
            with self.subTest(source):
                self.assertEqual([found for _line, found in menus(source)], [given])


if __name__ == '__main__':
    unittest.main()
