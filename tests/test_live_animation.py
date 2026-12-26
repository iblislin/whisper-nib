# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An animation is never freed inside its own tick (ui/widgets/live_animation.py).

`TheWindowIsFreedInsideATick` runs tests/fixtures/animation_gc_probe.py, one process for each
animation of the program: a crash is a SIGSEGV, and PySide prints an exception that leaves a slot
instead of raising it. `EveryAnimationGoesThroughTheHelper` reads src/, so a new animation without
the helper fails here.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_live_animation
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import pathlib
import subprocess
import unittest
import weakref

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import shiboken6  # noqa: E402
from PySide6.QtCore import QAbstractAnimation, QEvent, QObject  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.live_animation import (  # noqa: E402
    animations_of, live_animation, while_alive,
)

PROBE = os.path.join(REPO, 'tests', 'fixtures', 'animation_gc_probe.py')
ARMS = ('glide', 'logo', 'light', 'ratio', 'tab', 'scroll', 'focus', 'morph', 'pulse', 'fold',
        'leaving', 'block', 'aside', 'beat', 'timer')
ROUNDS = 5


class TheWindowIsFreedInsideATick(unittest.TestCase):
    def test_every_animation_of_the_program_survives_it(self):
        # Before the fix every arm but `timer` died of SIGSEGV or printed "already deleted".
        # glibc overwrites freed memory with MALLOC_PERTURB_, so no run passes by luck.
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', MALLOC_PERTURB_='165')
        for arm in ARMS:
            with self.subTest(arm=arm):
                done = subprocess.run([sys.executable, PROBE, arm, str(ROUNDS)], env=env,
                                      capture_output=True, text=True, timeout=240)
                self.assertEqual(done.returncode, 0, done.stderr[-3000:])
                # the number is the control: that many windows were freed inside a tick
                self.assertIn(f'survived {arm} {ROUNDS}', done.stdout)
                self.assertNotIn('Error', done.stderr)


class Owner(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.seen = []
        self.animation = live_animation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(100)
        self.animation.valueChanged.connect(while_alive(self, self.seen_value))

    def seen_value(self, value):
        self.seen.append(value)


def delete_deferred():
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class TheHelper(unittest.TestCase):
    def test_the_slot_gets_the_values(self):
        owner = Owner()
        self.addCleanup(owner.deleteLater)
        owner.animation.setCurrentTime(50)
        self.assertEqual(owner.seen, [0.5])
        self.assertEqual(animations_of(owner), [owner.animation])

    def test_an_animation_outlives_its_owner_for_a_moment_and_no_longer(self):
        owner = Owner()
        animation = owner.animation
        animation.start()
        shiboken6.delete(owner)
        self.assertTrue(shiboken6.isValid(animation))
        seen = len(owner.seen)
        animation.setCurrentTime(50)            # a tick before Qt deletes it
        self.assertEqual(len(owner.seen), seen)
        self.assertEqual(animation.state(), QAbstractAnimation.Stopped)
        delete_deferred()
        self.assertFalse(shiboken6.isValid(animation))

    def test_the_animation_does_not_keep_its_owner(self):
        owner = Owner()
        owner.animation.start()
        gone = weakref.ref(owner)
        del owner
        self.assertIsNone(gone())
        delete_deferred()

    def test_an_owner_that_is_no_widget_goes_with_the_widget_above_it(self):
        window = QWidget()
        below = QObject(window)
        seen = []
        slot = while_alive(below, seen.append)
        slot(1)
        shiboken6.delete(window)
        slot(2)
        self.assertEqual(seen, [1])

    def test_what_is_connected_is_a_method_of_a_qobject_below_the_stage(self):
        # not a closure: PySide looks through all of those for each sender that dies
        owner = Owner()
        receiver = while_alive(owner, owner.seen_value).__self__
        self.assertIsInstance(receiver, QObject)
        self.assertIs(receiver.parent(), owner.animation.parent())
        shiboken6.delete(owner)
        delete_deferred()
        self.assertFalse(shiboken6.isValid(receiver))

    def test_an_error_in_the_slot_is_not_hidden(self):
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        with self.assertRaises(ZeroDivisionError):
            while_alive(owner, lambda: 1 / 0)()


# -- the scan ----------------------------------------------------------------------------------
HELPER = 'src/whisperwriter/ui/widgets/live_animation.py'
CLASSES = frozenset({'QVariantAnimation', 'QPropertyAnimation', 'QPauseAnimation',
                     'QParallelAnimationGroup', 'QSequentialAnimationGroup',
                     'FrameAnimation', 'FrameSequence'})
MAKER = 'live_animation'


def _last_name(node):
    node = node.func if isinstance(node, ast.Call) else node
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, 'id', '')


def unsafe(source):
    """(line, what) of each animation that is not made by `live_animation`, a class of Qt's animations
    that is derived from, and each signal of an animation connected without `while_alive`."""
    tree = ast.parse(source)
    found, animations = [], set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            found += [(node.lineno, _last_name(base)) for base in node.bases
                      if _last_name(base) in CLASSES]
        elif isinstance(node, ast.Call) and _last_name(node) in CLASSES:
            found.append((node.lineno, _last_name(node)))
        elif isinstance(node, ast.Assign) and _last_name(node.value) == MAKER:
            animations |= {_last_name(target) for target in node.targets}
    for node in ast.walk(tree):         # <animation>.<signal>.connect(<slot>)
        if (isinstance(node, ast.Call) and _last_name(node) == 'connect'
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Attribute)
                and _last_name(node.func.value.value) in animations
                and _last_name(node.args[0]) != 'while_alive'):
            found.append((node.lineno, node.func.value.attr))
    return found


class EveryAnimationGoesThroughTheHelper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = {path.relative_to(REPO).as_posix(): path.read_text(encoding='utf-8')
                     for path in pathlib.Path(REPO, 'src').rglob('*.py')}

    def test_no_animation_outside_the_helper(self):
        found = {name: unsafe(text) for name, text in self.files.items() if name != HELPER}
        self.assertEqual({name: hits for name, hits in found.items() if hits}, {},
                         'use live_animation(owner) and while_alive(owner, slot) of '
                         'whisperwriter.ui.widgets.live_animation')

    def test_control_the_scan_reads_the_program(self):
        self.assertGreater(len(self.files), 100)
        self.assertEqual([what for _, what in unsafe(self.files[HELPER])], ['FrameAnimation'])
        users = [name for name, text in self.files.items()
                 if name != HELPER and f'{MAKER}(self)' in text]
        self.assertEqual(len(users), 12, users)    # a new one: give the probe an arm for it, too

    def test_the_scan_catches_each_unsafe_way(self):
        for text in ('self.a = QVariantAnimation(self)', 'a = QtCore.QPropertyAnimation(w, b"pos")',
                     'class Pulse(QVariantAnimation):\n    pass',
                     'self.a = live_animation(self)\nself.a.valueChanged.connect(self._tick)',
                     'a = live_animation(self)\na.finished.connect(lambda: self.hide())'):
            with self.subTest(text=text):
                self.assertEqual(len(unsafe(text)), 1)
        self.assertEqual(unsafe('self.a = live_animation(self)\n'
                                'self.a.valueChanged.connect(while_alive(self, self._tick))\n'
                                'self.spin.valueChanged.connect(self._changed)\n'), [])


if __name__ == '__main__':
    unittest.main()
