# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#197: nothing the key listener calls touches a widget on the listener's own thread.

On Windows the key listener's callbacks run on pynput's low-level keyboard hook thread. A widget
call there (RecIndicator.set_session_text -> TranscriptBox.place -> hide()) sends a message to the
GUI thread and waits for it; with the previous session's paste in progress that deadlocked the
program, and a blocked hook thread also stalls the whole desktop's keyboard. Whatever such a
callback wants of Qt goes through `_run_on_gui` (gui_thread.py, #52).

The scan parses main.py, takes the callbacks main.py registers with the key listener
(`add_callback('on_activate', self.on_activation)` ...), and follows every call made on that
thread: `self.<method>(...)` of WhisperWriterApp and main.py's module functions (whose `host`
parameter is the app). The body of a lambda or nested function is not followed: it is handed on
(`_run_on_gui`, a signal's `connect`), not run here. It reports a `Finding` for

    widget     a call on one of the app's GUI objects (`GUI_ATTRS`): `self.rec_indicator.x()`,
               or a local taken from one (`indicator = getattr(host, 'rec_indicator', None)`)
    gui-only   a call of a method that starts with `gui_thread.assert_gui_thread(...)`

What it cannot see: a GUI object behind a plain value (an attribute that is not in GUI_ATTRS),
and a callback registered from outside main.py's `self` (`ELSEWHERE` names each one with its
reason; a stale entry fails).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_key_listener_scan
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import textwrap
import unittest
from typing import NamedTuple

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(REPO, 'src', 'whisperwriter', 'main.py')
APP_CLASS = 'WhisperWriterApp'

WIDGET, GUI_ONLY = 'widget', 'gui-only'

# Attributes of WhisperWriterApp that hold a widget or another QObject of the GUI thread.
GUI_ATTRS = frozenset({
    'app', 'chime', 'correction_popup', 'elevated_timer', 'ipc_server', 'key_timer',
    'rec_indicator', 'settings_window', 'tray', 'tray_icon', 'tray_icons',
})

# Key listener callbacks main.py registers that are not WhisperWriterApp methods: why each is safe.
ELSEWHERE = {
    'last_paste.on_activity': 'LastPaste (last_paste.py) is plain Python under its own lock and '
                              'imports no Qt (test_the_activity_callback_imports_no_qt)',
}

# The names a module function of main.py gives the app.
HOST_NAMES = frozenset({'self', 'host'})


class Finding(NamedTuple):
    path: tuple         # the calls from the entry point down to `scope`
    line: int
    kind: str
    text: str


def _dotted(node):
    """'self.rec_indicator.set_session_text' for an attribute chain over a name, else None."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return '.'.join(reversed(parts))
    return None


def _gui_source(node):
    """True when `node` evaluates to one of the app's GUI objects: `self.tray`,
    `getattr(host, 'rec_indicator', None)`."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return node.value.id in HOST_NAMES and node.attr in GUI_ATTRS
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'getattr' and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name) and node.args[0].id in HOST_NAMES
            and isinstance(node.args[1], ast.Constant) and node.args[1].value in GUI_ATTRS):
        return True
    return False


def _direct_nodes(function):
    """Every node of `function`'s body, without descending into a lambda or a nested def."""
    pending = list(function.body)
    while pending:
        node = pending.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if not isinstance(child, (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)):
                pending.append(child)


def _asserts_gui_thread(function):
    for node in function.body[:3]:
        call = getattr(node, 'value', None)
        if isinstance(call, ast.Call) and _dotted(call.func) == 'gui_thread.assert_gui_thread':
            return True
    return False


class Scan:
    def __init__(self, source):
        tree = ast.parse(source)
        self.functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        self.methods = {}
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and node.name == APP_CLASS:
                self.methods = {n.name: n for n in node.body if isinstance(n, ast.FunctionDef)}
        self.tree = tree

    def registrations(self):
        """The callables registered with `add_callback(event, callable)`, as dotted names."""
        found = []
        for node in ast.walk(self.tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == 'add_callback' and len(node.args) == 2):
                found.append(_dotted(node.args[1]))
        return found

    def entry_points(self):
        return sorted(name.split('.', 1)[1] for name in self.registrations()
                      if name and name.startswith('self.') and name.split('.', 1)[1] in self.methods)

    def run(self):
        """(findings, the names of every function reached)."""
        findings, reached = [], set()
        for entry in self.entry_points():
            self._visit(self.methods[entry], (entry,), findings, reached)
        return findings, reached

    def _visit(self, function, path, findings, reached):
        if function.name in reached:
            return
        reached.add(function.name)
        tainted = set()             # locals that hold a GUI object
        for node in _direct_nodes(function):
            if isinstance(node, ast.Assign) and _gui_source(node.value):
                tainted.update(t.id for t in node.targets if isinstance(t, ast.Name))
        for node in _direct_nodes(function):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute):
                receiver = func.value
                if _gui_source(receiver) or (isinstance(receiver, ast.Name)
                                             and receiver.id in tainted):
                    findings.append(Finding(path, node.lineno, WIDGET, ast.unparse(node)))
                    continue
                if (isinstance(receiver, ast.Name) and receiver.id in HOST_NAMES
                        and func.attr in self.methods):
                    callee = self.methods[func.attr]
                    if _asserts_gui_thread(callee):
                        findings.append(Finding(path, node.lineno, GUI_ONLY, ast.unparse(node)))
                        continue
                    self._visit(callee, path + (func.attr,), findings, reached)
            elif isinstance(func, ast.Name) and func.id in self.functions:
                self._visit(self.functions[func.id], path + (func.id,), findings, reached)


def _read_main():
    with open(MAIN, encoding='utf-8') as handle:
        return handle.read()


class TheKeyListenerTouchesNoWidget(unittest.TestCase):
    def setUp(self):
        self.scan = Scan(_read_main())

    def test_nothing_reached_from_a_key_listener_callback_touches_a_widget(self):
        findings, _reached = self.scan.run()
        self.assertEqual(findings, [], 'post it to the GUI thread with _run_on_gui (#197)')

    def test_control_the_scan_finds_the_callbacks_and_follows_their_calls(self):
        self.assertEqual(self.scan.entry_points(), ['on_activation', 'on_deactivation'])
        _findings, reached = self.scan.run()
        # on_activation -> start_result_thread -> _mic_session / _adopt_on_gui_thread
        self.assertTrue({'start_result_thread', '_mic_session', '_adopt_on_gui_thread'} <= reached,
                        reached)

    def test_every_other_registration_is_listed_with_its_reason(self):
        others = {name for name in self.scan.registrations()
                  if not (name and name.startswith('self.'))}
        self.assertEqual(others, set(ELSEWHERE))

    def test_every_gui_attribute_is_one_the_app_still_has(self):
        assigned = set()
        for node in ast.walk(self.scan.tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    for element in (target.elts if isinstance(target, ast.Tuple) else [target]):
                        if isinstance(element, ast.Attribute) and _dotted(element.value) == 'self':
                            assigned.add(element.attr)
        self.assertEqual(GUI_ATTRS - assigned, set())

    def test_the_activity_callback_imports_no_qt(self):
        path = os.path.join(REPO, 'src', 'whisperwriter', 'last_paste.py')
        with open(path, encoding='utf-8') as handle:
            tree = ast.parse(handle.read())
        modules = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module)
        self.assertTrue(modules, 'the control: last_paste.py imports something')
        self.assertEqual({m for m in modules if 'PySide' in m or 'Qt' in m}, set())


SNIPPET_HEAD = '''
def _run_on_gui(host, job):
    job()


def _end_session_text(host):
    indicator = getattr(host, 'rec_indicator', None)
    if indicator:
        indicator.end_session_text()


class WhisperWriterApp:
    def initialize_components(self):
        self.rec_indicator = RecIndicator()
        self.key_listener.add_callback('on_activate', self.on_activation)
'''


class TheScanItself(unittest.TestCase):
    def findings(self, body):
        source = SNIPPET_HEAD + textwrap.indent(textwrap.dedent(body), '    ')
        return Scan(source).run()[0]

    def test_the_197_call_is_found(self):
        found = self.findings('''
            def on_activation(self):
                self.start_result_thread()

            def start_result_thread(self):
                if self.rec_indicator:
                    self.rec_indicator.set_session_text('')
            ''')
        self.assertEqual([(f.path, f.kind) for f in found],
                         [(('on_activation', 'start_result_thread'), WIDGET)])

    def test_a_posted_call_is_not_a_finding(self):
        self.assertEqual(self.findings('''
            def on_activation(self):
                indicator = self.rec_indicator
                _run_on_gui(self, lambda: indicator.set_session_text(''))
                _run_on_gui(self, lambda: _end_session_text(self))
            '''), [])

    def test_a_module_function_reached_with_the_host(self):
        found = self.findings('''
            def on_activation(self):
                _end_session_text(self)
            ''')
        self.assertEqual([(f.path, f.kind, f.text) for f in found],
                         [(('on_activation', '_end_session_text'), WIDGET,
                           'indicator.end_session_text()')])

    def test_a_method_that_asserts_the_gui_thread(self):
        found = self.findings('''
            def on_activation(self):
                self.announce('hi')

            def announce(self, text):
                gui_thread.assert_gui_thread('announce')
                print(text)
            ''')
        self.assertEqual([f.kind for f in found], [GUI_ONLY])

    def test_a_connection_is_not_a_call(self):
        self.assertEqual(self.findings('''
            def on_activation(self):
                thread.statusSignal.connect(self.rec_indicator.updateStatus)
            '''), [])


if __name__ == '__main__':
    unittest.main()
