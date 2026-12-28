# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Who frees an object that has a running timer (#513).

A widget that Python frees on a worker thread is destroyed on the main thread all the same (PySide sees to it).
A plain QObject is destroyed right there. Its running timer cannot be taken out of the list of the main thread
then, and the next event loop reads freed memory: a segmentation fault, some seconds later and somewhere else.
So in the program each of them has a Qt parent, which frees it, or lives as long as the program.

Run:  python -m unittest tests.test_timer_owners
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import pathlib
import subprocess
import textwrap
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
SOURCE = REPO / 'src' / 'whispernib'

# Made without a parent. The reason says who holds it, and that it goes on the GUI thread or never.
WITHOUT_A_PARENT = {
    'cursor_trace.py: CursorTracer()': 'the one of the module, held for good',
    'debug_trace.py: QTimer() in start': 'the stall detector of the debug session, which the module holds',
    'debug_trace.py: QTimer() in _make_timer': 'held by the debug session, which the module holds',
    'main.py: WhisperWriterApp()': 'the program object',
    'main.py: QTimer() in report_not_responding': 'a local variable of the GUI thread, stopped before the end',
    'main.py: QTimer() in _connect_key_health': 'held by the program object, which lives to the end',
    'main.py: QTimer() in watch_elevated_windows': 'held by the program object, which lives to the end',
    'main.py: QTimer() in _stop_transcripts': 'a local variable of the GUI thread, stopped before the end',
    'ui/setting_actions.py: QTimer() in __init__': 'the one preview of the status window, held by the module',
}
# How a parent is handed over: `parent=`, or as an argument with one of these names.
PARENTS = {'self', 'host.app', 'button'}


def _name(node):
    return getattr(node, 'attr', getattr(node, 'id', ''))


def owners(trees):
    """The classes that have a timer of their own and are QObjects, but no widgets."""
    bases, timers = {}, set()
    for tree in trees.values():
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            bases[cls.name] = {_name(base) for base in cls.bases}
            if any(isinstance(n, ast.Call) and _name(n.func) == 'QTimer' and n.args for n in ast.walk(cls)):
                timers.add(cls.name)

    def plain(name):
        return 'QObject' in bases.get(name, ()) or any(plain(base) for base in bases.get(name, ()) if base != name)
    return {name for name in bases if plain(name) and (name in timers or bases[name] & timers)}


def without_a_parent(trees):
    classes, found = owners(trees), {}
    for path, tree in trees.items():
        for function in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.Module))):
            inner = {id(m) for n in ast.walk(function) if n is not function and isinstance(n, ast.FunctionDef)
                     for m in ast.walk(n)}
            for call in ast.walk(function):
                if not isinstance(call, ast.Call) or id(call) in inner:
                    continue
                name = _name(call.func)
                if name == 'QTimer' and not call.args:
                    found[f'{path}: QTimer() in {getattr(function, "name", "the module")}'] = call.lineno
                elif name in classes and not any(k.arg in ('parent', None) for k in call.keywords) \
                        and not {ast.unparse(a) for a in call.args} & PARENTS:
                    found[f'{path}: {name}()'] = call.lineno
    return found


class InTheProgram(unittest.TestCase):
    def test_each_has_a_parent_or_lives_as_long_as_the_program(self):
        trees = {path.relative_to(SOURCE).as_posix(): ast.parse(path.read_text(encoding='utf-8'))
                 for path in sorted(SOURCE.rglob('*.py'))}
        classes = owners(trees)
        for name in ('TranscriptStore', 'LiveSession', 'TranscriptSource', 'UpdateController'):     # controls
            self.assertIn(name, classes)
        self.assertNotIn('RecIndicator', classes, 'a widget')
        self.assertEqual(sorted(without_a_parent(trees)), sorted(WITHOUT_A_PARENT))

    def test_a_planted_one_is_found(self):
        source = textwrap.dedent('''
            class Owner(QObject):
                def __init__(self, parent=None):
                    self.timer = QTimer(self)

            class Heir(Owner):
                pass

            class View(QWidget):
                def __init__(self):
                    self.timer = QTimer(self)

            def make(self):
                Owner(parent=self), Owner(self), View()
                Heir()
                QTimer()
        ''')
        self.assertEqual(set(without_a_parent({'a.py': ast.parse(source)})),
                         {'a.py: Heir()', 'a.py: QTimer() in make'})


PROBE = '''
import gc, sys, tempfile, threading
from PySide6.QtCore import QObject, qInstallMessageHandler
from PySide6.QtWidgets import QApplication
from whispernib.transcripts.store import TranscriptStore
app = QApplication([])
said = []
qInstallMessageHandler(lambda kind, context, text: said.append(text))
gc.disable()
program = QObject() if sys.argv[1] == 'parent' else None
store = TranscriptStore(root=tempfile.mkdtemp(), parent=program)
store._retry_timer.start(3600 * 1000)
store.itself = store                    # garbage that only the collector finds
del store
worker = threading.Thread(target=gc.collect)
worker.start()
worker.join()
print(sum('another thread' in text for text in said), len(program.children()) if program else 0)
'''


class TheCollectorOnAWorker(unittest.TestCase):
    def collected(self, how):
        done = subprocess.run([sys.executable, '-c', PROBE, how], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen',
                                       PYTHONPATH=os.pathsep.join([str(SOURCE.parent), os.environ.get('PYTHONPATH', '')])))
        self.assertTrue(done.stdout, done.stderr)
        said, children = map(int, done.stdout.split())
        return said, children

    def test_a_store_with_a_parent_as_in_the_program_stays(self):
        self.assertEqual(self.collected('parent'), (0, 1))

    def test_control_without_one_qt_complains(self):
        self.assertGreater(self.collected('none')[0], 0)


if __name__ == '__main__':
    unittest.main()
