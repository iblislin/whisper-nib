# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#134: no worker thread holds a widget or emits a signal of an object the GUI thread may delete
(.claude/rules/pyside-pitfalls.md, rules 3 and 6; the crashes are #116, #117 and #131).

The scan parses every `.py` file under src/ and looks at each place that starts work on another
thread, or hands a callable to one (`HANDOFFS` lists them by name). It reports a `Finding`:

    holds        a worker is given a QObject: `self`, a bound method of a QObject, a lambda or
                 nested function that closes over one, or an attribute / local built from a Qt class
    emits        an `emit` inside a worker's body on a signal of such an object
    bound-emit   a worker is given `<signal>.emit` itself. PySide's bound emit does not keep the
                 sender alive, so not even a relay is safe that way: pass `relay.send` or the relay
    parented     a relay (`CARRIERS`) built with a parent, whose death would delete it
    deleteLater  a signal connected straight to an object's `deleteLater` (#131, core 642844)

A worker's body is the function it is given, every function and method of the same module that one
calls, and `run` of a QThread or QRunnable subclass.

What it cannot see: a widget inside a plain value (`self._reader`, itself somebody's closure over a
widget), a module function's parameter that happens to be a widget (`host` in main.py), and a
helper that starts a thread for its caller but is not in HANDOFFS: add a new one there.

ALLOWED names what must stay, each with its reason; a stale entry fails.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_worker_scan
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import tempfile
import textwrap
import unittest
from typing import NamedTuple

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = 'src/whisperwriter'

HOLDS, EMITS, BOUND_EMIT, PARENTED, DELETE = (
    'holds', 'emits', 'bound-emit', 'parented', 'deleteLater')


class Handoff(NamedTuple):
    """A call whose callables run on another thread. `args`: the positions and keywords that do
    (None: all of them). `where`: only a name imported from this module, or used in this file."""
    args: tuple = None
    where: str = None


HANDOFFS = {
    # the standard library
    'Thread': Handoff(),
    '_Thread': Handoff(),                       # pdeathsig.py's unpatched threading.Thread
    'Timer': Handoff(),                         # threading.Timer (Qt's is QTimer)
    'submit': Handoff(),                        # ThreadPoolExecutor, typing_worker.OrderedWorker
    'add_done_callback': Handoff(),
    'run_in_executor': Handoff(),
    'start_new_thread': Handoff(),
    # sounddevice: PortAudio's own thread calls back
    'InputStream': Handoff(('callback',)),
    'Microphone': Handoff((4, 'callback')),     # capture.py opens the stream with it (#247)
    # this program's own
    'Worker': Handoff(),                        # updater.Worker
    'OrderedWorker': Handoff(),
    'PartialsWorker': Handoff(),
    'PreviewWorker': Handoff(),                 # whisper_stream (#71)
    'ServerPreviewWorker': Handoff(),           # whisper_stream_wcpp (#208)
    'start_for_take': Handoff(),                # streaming_partials, whisper_stream, whisper_stream_wcpp
    'report_async': Handoff(),                  # transcription_timing
    'Progress': Handoff(None, 'whisperwriter.transcribe_progress'),
    'LoadProgress': Handoff(),                  # the engine loader and whisper-server's log reader
    'AudioExportJob': Handoff((0, 'work')),
    '_start': Handoff((1,), 'ui/api_account.py'),
    '_run_off_gui': Handoff((0,)),              # main.py; its `done` runs on the GUI thread
    'begin': Handoff((0,), 'ui/settings_widgets.py'),       # the key listener's thread
    'add_callback': Handoff(),                  # the key listener's thread
    'add_listener': Handoff(),                  # error_log: whichever thread failed
    'set_notifier': Handoff(),                  # server_version, key_health, the engine
    'ResourceSampler': Handoff((0, 'meter_factory')),
    'LabelStats': Handoff(('read',)),
    'SkillButtons': Handoff((2, 'reader')),
    'set_activity_source': Handoff((0,)),       # the heatmap's reader
    'UpdateController': Handoff(('before_install',)),
    'TranscriptQueue': Handoff(('engine', 'unavailable', 'transcribe', 'gate', 'runner')),
}

# QObjects made to be held and emitted on by a worker. They are only that without a parent.
CARRIERS = frozenset({'WorkerRelay', 'JobEvents', '_Relay'})

_RECORDER = ('a recorder has no parent and nobody calls its deleteLater(): the app drops it once '
             'its run() has returned, so a thread that holds it is what keeps it alive under the '
             'emit. Emitting its own signals from run() is the QThread pattern')
_APP = ('there is one WhisperWriterApp, made on the GUI thread without a parent and never deleted '
        'while the program runs')
_CLIPS = ('the source owns the pool, and ~QThreadPool waits for its clip jobs before the relay '
          'and the source die (#118, tests/test_transcript_source_clip.py); both the '
          'source and the panel its answer goes to have a parent, so a job that drops them last '
          'destroys nothing')
# (file, class or class.method, kind): why. A class stands for all its methods.
ALLOWED = {
    ('result_thread.py', 'ResultThread', HOLDS): _RECORDER,
    ('result_thread.py', 'ResultThread', EMITS): _RECORDER,
    ('result_thread.py', 'ContinuousRecorder', HOLDS): _RECORDER,
    ('result_thread.py', 'ContinuousRecorder', EMITS): _RECORDER,
    ('main.py', 'WhisperWriterApp', HOLDS): _APP,
    ('main.py', 'WhisperWriterApp._run_off_gui', EMITS): _APP,
    ('main.py', 'WhisperWriterApp.attach_backend_notices', BOUND_EMIT): _APP,
    ('main.py', 'WhisperWriterApp.on_ipc_connection', DELETE):
        'a QLocalSocket, not a widget, and a child of its QLocalServer: Qt owns it, so its Python '
        'wrapper deletes nothing',
    ('ui/widgets/live_animation.py', '_stage', DELETE):
        'a plain QObject, not a widget, and a child of the application: Qt owns it, so its Python '
        'wrapper deletes nothing. No Python may run here: its owner is being destroyed',
    ('ui/transcript_source.py', 'TranscriptSource.__init__', PARENTED): _CLIPS,
    ('ui/transcript_source.py', 'TranscriptSource.load_audio', HOLDS): _CLIPS,
}


# ---------------------------------------------------------------- the scan

class Finding(NamedTuple):
    path: str
    line: int
    scope: str          # 'Class.method', or a module function's name
    kind: str
    text: str


class _Class:
    def __init__(self, node, module):
        self.node, self.module, self.name = node, module, node.name
        self.bases = [_last_name(base) for base in node.bases]
        self.methods = {n.name: n for n in node.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.attributes = {}        # self.<name> = <Class>(...): {name: class name}
        for n in ast.walk(node):
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                for target in n.targets:
                    if isinstance(target, ast.Attribute) and _is_name(target.value, 'self'):
                        self.attributes[target.attr] = _last_name(n.value.func)


class _Module:
    def __init__(self, path, source):
        self.path = path
        self.tree = ast.parse(source)
        self.imports = {}           # local name -> the module it was imported from
        self.parents = {}
        for node in ast.walk(self.tree):
            for child in ast.iter_child_nodes(node):
                self.parents[child] = node
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    self.imports[alias.asname or alias.name] = node.module or ''
        self.classes = {n.name: _Class(n, self) for n in ast.walk(self.tree)
                        if isinstance(n, ast.ClassDef)}
        self.functions = {n.name: n for n in self.tree.body if isinstance(n, _FUNCTIONS[:2])}


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _is_name(node, name):
    return isinstance(node, ast.Name) and node.id == name


def _last_name(node):
    """`c` of `a.b.c`, `a` of `a`."""
    if isinstance(node, ast.Attribute):
        return node.attr
    return node.id if isinstance(node, ast.Name) else ''


def _root(node):
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node


class Scan:
    """The findings of a set of modules: {path: source}. `starts` are the (path, name) of every
    hand-off seen, for the controls."""

    def __init__(self, sources):
        self.modules = [_Module(path, source) for path, source in sorted(sources.items())]
        self.by_name = {}
        for module in self.modules:
            for cls in module.classes.values():
                self.by_name.setdefault(cls.name, []).append(cls)
        self.starts, self._found = [], set()
        for module in self.modules:
            self._scan(module)
        self.findings = sorted(self._found)

    # -- what is a QObject ------------------------------------------------------------------
    def _derives(self, module, name, wanted, seen=()):
        """Whether the class `name`, as `module` sees it, derives from one `wanted(name, module)`."""
        if not name or name in seen:
            return False
        if name in module.classes:
            classes = [module.classes[name]]
        else:
            if wanted(name, module):
                return True
            classes = self.by_name.get(name, [])
        return any(self._derives(cls.module, base, wanted, (*seen, name))
                   for cls in classes for base in cls.bases)

    def is_qobject(self, module, name):
        def qt(name_, module_):
            origin = module_.imports.get(name_, '')
            if origin.startswith(('PySide6', 'fomantic_qt')):
                return name_ != 'QRunnable'
            return len(name_) > 1 and name_[0] == 'Q' and name_[1].isupper() and (
                name_ not in ('QRunnable', 'QT_TRANSLATE_NOOP'))
        return self._derives(module, name, qt)

    def is_a(self, module, name, qt_class):
        return self._derives(module, name, lambda name_, _module: name_ == qt_class)

    def _held_class(self, module, name):
        """`name` when it is a Qt object a worker must not have (a carrier is one it may)."""
        return bool(name) and name not in CARRIERS and self.is_qobject(module, name)

    def _method(self, cls, name, seen=()):
        """(class, FunctionDef) of a method, its own or inherited from a class of src/."""
        if name in cls.methods:
            return cls, cls.methods[name]
        for base in cls.bases:
            if base in seen:
                continue
            known = ([cls.module.classes[base]] if base in cls.module.classes
                     else self.by_name.get(base, []))
            for parent in known:
                found = self._method(parent, name, (*seen, base))
                if found is not None:
                    return found
        return None

    # -- where a node is --------------------------------------------------------------------
    def _context(self, module, node):
        """(enclosing functions from the inside out, the enclosing class, the name of `self`)."""
        functions, cls = [], None
        while node in module.parents:
            node = module.parents[node]
            if isinstance(node, _FUNCTIONS):
                functions.append(node)
            elif isinstance(node, ast.ClassDef):
                cls = module.classes[node.name]
                break
        this = None
        if cls is not None and functions:
            method = functions[-1]
            decorators = {_last_name(d) for d in getattr(method, 'decorator_list', ())}
            arguments = method.args.posonlyargs + method.args.args
            if arguments and not decorators & {'staticmethod', 'classmethod'}:
                this = arguments[0].arg
        return functions, cls, this

    @staticmethod
    def _scope(functions, cls):
        names = [cls.name] if cls is not None else []
        if functions:
            names.append(getattr(functions[-1], 'name', '<lambda>'))
        return '.'.join(names) or '<module>'

    # -- names --------------------------------------------------------------------------------
    @staticmethod
    def _definitions(functions, name):
        """What `name` is bound to in the enclosing functions: nested defs and assigned values."""
        for function in functions:
            found = []
            for node in ast.walk(function):
                if isinstance(node, _FUNCTIONS[:2]) and node is not function and node.name == name:
                    found.append(node)
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        if _is_name(target, name):
                            found.append(node.value)
                        elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                            found += [value for t, value in zip(target.elts, node.value.elts)
                                      if _is_name(t, name)]
            arguments = function.args
            parameters = [a.arg for a in (*arguments.posonlyargs, *arguments.args,
                                          *arguments.kwonlyargs)]
            if found or name in parameters:
                return found
        return []

    # -- the findings ------------------------------------------------------------------------
    def _scan(self, module):
        for node in ast.walk(module.tree):
            if isinstance(node, ast.ClassDef):
                cls = module.classes[node.name]
                if 'run' in cls.methods and (self.is_a(module, cls.name, 'QThread')
                                             or self.is_a(module, cls.name, 'QRunnable')):
                    self.starts.append((module.path, f'{cls.name}.run'))
                    self._scan_body(module, cls.methods['run'], set())
            if not isinstance(node, ast.Call):
                continue
            name = _last_name(node.func)
            functions, cls, this = self._context(module, node)
            where = self._scope(functions, cls)
            if name in CARRIERS and (node.args or node.keywords):
                self._add(module, node, where, PARENTED, node)
            if name in ('connect', 'singleShot'):
                for arg in node.args:
                    if isinstance(arg, ast.Attribute) and arg.attr == 'deleteLater':
                        self._add(module, node, where, DELETE, arg)
            for arg in self._handed_over(module, node, name):
                self._scan_value(module, node, where, (functions, cls, this), arg, set())

    def _handed_over(self, module, call, name):
        """The arguments of `call` that end up on another thread."""
        handoff = HANDOFFS.get(name)
        if handoff is not None and handoff.where is not None:
            if handoff.where.endswith('.py'):
                if module.path != handoff.where:
                    handoff = None
            elif module.imports.get(name) != handoff.where:
                handoff = None
        if handoff is None and isinstance(call.func, (ast.Name, ast.Attribute)) and (
                self.is_a(module, name, 'QRunnable') and name != 'QRunnable'):
            handoff = Handoff()
        if handoff is None:
            return []
        self.starts.append((module.path, name))
        return [arg for index, arg in enumerate(call.args)
                if handoff.args is None or index in handoff.args] + [
            keyword.value for keyword in call.keywords
            if handoff.args is None or keyword.arg in handoff.args]

    def _scan_value(self, module, call, where, context, value, seen):
        """One value a worker gets: does it hold a QObject, and what does it run?"""
        functions, cls, this = context
        if value in seen:
            return
        seen.add(value)

        def again(values):
            for each in values:
                self._scan_value(module, call, where, context, each, seen)

        def hold(what):
            self._add(module, call, where, HOLDS, what)

        mine = cls is not None and self.is_qobject(module, cls.name)
        if isinstance(value, ast.Name):
            if value.id == this and mine:
                hold(value)
                return
            found = self._definitions(functions, value.id)
            again(found)
            if not found and value.id in module.functions:
                self._scan_body(module, module.functions[value.id], set())
        elif isinstance(value, ast.Attribute):
            if value.attr == 'emit':
                self._add(module, call, where, BOUND_EMIT, value)
            elif this is not None and _is_name(value.value, this):
                method = self._method(cls, value.attr)
                if method is not None:
                    owner, function = method
                    decorators = {_last_name(d) for d in function.decorator_list}
                    if mine and not decorators & {'staticmethod', 'classmethod', 'property'}:
                        hold(value)
                    self._scan_body(owner.module, function, set())
                elif self._held_class(module, cls.attributes.get(value.attr)):
                    hold(value)
        elif isinstance(value, _FUNCTIONS):
            for name in sorted(self._captured(value, functions, set())):
                if name == this and mine:
                    hold(value)
                elif any(isinstance(d, ast.Call) and self._held_class(module, _last_name(d.func))
                         for d in self._definitions(functions, name)):
                    hold(value)
            self._scan_body(module, value, set())
        elif isinstance(value, ast.Call):
            called = _last_name(value.func)
            if called in ('partial', 'dict', 'list', 'tuple'):
                again([*value.args, *(k.value for k in value.keywords)])
            elif self._held_class(module, called):
                hold(value)
        else:                           # a tuple of args, a dict of kwargs, `a if b else c`, *rest
            again([n for n in ast.iter_child_nodes(value) if isinstance(n, ast.expr)])

    def _captured(self, function, functions, seen):
        """The names `function` uses from outside it, its nested callees' included."""
        seen.add(function)
        own = {a.arg for a in ast.walk(function.args) if isinstance(a, ast.arg)}
        names = {n.id for n in ast.walk(function)
                 if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)} - own
        for name in list(names):
            for found in self._definitions(functions, name):
                if isinstance(found, _FUNCTIONS) and found not in seen:
                    names |= self._captured(found, functions, seen)
        return names

    def _scan_body(self, module, function, seen):
        """The emits of a function that runs on a worker, and of what it calls in this module."""
        if function in seen:
            return
        seen.add(function)
        for node in ast.walk(function):
            if not isinstance(node, ast.Call):
                continue
            functions, cls, this = self._context(module, node)
            called = node.func
            if isinstance(called, ast.Name):
                found = [d for d in self._definitions(functions, called.id)
                         if isinstance(d, _FUNCTIONS)]
                if not found and called.id in module.functions:
                    found = [module.functions[called.id]]
                for each in found:
                    self._scan_body(module, each, seen)
            elif isinstance(called, ast.Attribute):
                root = _root(called)
                if called.attr == 'emit':
                    if self._emits_unsafely(module, functions, cls, this, root):
                        self._add(module, node, self._scope(functions, cls), EMITS, called)
                elif this is not None and _is_name(called.value, this):
                    method = self._method(cls, called.attr)
                    if method is not None:
                        self._scan_body(method[0].module, method[1], seen)

    def _emits_unsafely(self, module, functions, cls, this, root):
        if not isinstance(root, ast.Name):
            return False
        if root.id == this:
            return self.is_qobject(module, cls.name)
        for value in self._definitions(functions, root.id):     # `signal = self.done`; `w = W()`
            if isinstance(value, ast.Call):
                if self._held_class(module, _last_name(value.func)):
                    return True
            elif isinstance(value, ast.Attribute) and this is not None and (
                    _is_name(_root(value), this) and self.is_qobject(module, cls.name)):
                if not (_is_name(value.value, this)
                        and cls.attributes.get(value.attr) in CARRIERS):
                    return True
        return False

    def _add(self, module, node, scope, kind, what):
        text = ' '.join(ast.unparse(what).split())
        self._found.add(Finding(module.path, node.lineno, scope, kind, text[:100]))


def allowed_by(finding, allowed):
    """The key of `allowed` that covers `finding`, or None."""
    for path, scope, kind in allowed:
        if (path, kind) == (finding.path, finding.kind) and (
                finding.scope == scope or finding.scope.startswith(scope + '.')):
            return path, scope, kind
    return None


def read_sources(root):
    sources = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in files:
            if name.endswith('.py'):
                full = os.path.join(folder, name)
                with open(full, encoding='utf-8') as f:
                    sources[os.path.relpath(full, root).replace(os.sep, '/')] = f.read()
    return sources


# ---------------------------------------------------------------- src/

class Workers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scan = Scan(read_sources(os.path.join(REPO, SRC)))

    def test_no_worker_holds_a_qobject_or_emits_its_signals(self):
        outside = [f'{f.path}:{f.line} {f.scope}: {f.kind}: {f.text}' for f in self.scan.findings
                   if allowed_by(f, ALLOWED) is None]
        self.assertEqual(outside, [], '\nGive the worker what it needs as arguments of a static '
                         '`_work` and let it report on a WorkerRelay (ui/widgets/worker_relay.py); '
                         'see .claude/rules/pyside-pitfalls.md rules 3 and 6 (#116, #131, #134)')

    def test_every_allowed_place_still_needs_its_entry(self):
        used = {allowed_by(f, ALLOWED) for f in self.scan.findings}
        self.assertEqual(sorted(set(ALLOWED) - used), [], 'stale: remove it')

    def test_every_entry_says_why(self):
        for key, why in ALLOWED.items():
            with self.subTest(key=key):
                self.assertGreater(len(why), 20)

    def test_control_the_scan_sees_the_workers_of_the_program(self):
        for start in [('ui/label_stats.py', 'submit'), ('ui/status_page.py', 'submit'),
                      ('ui/activity_heatmap.py', 'submit'), ('ui/skill_buttons.py', 'Thread'),
                      ('ui/token_budget.py', 'Thread'), ('ui/api_account.py', 'Thread'),
                      ('ui/api_account.py', '_start'), ('ui/audio_export_job.py', 'Thread'),
                      ('ui/transcripts_view.py', 'AudioExportJob'),
                      ('ui/transcript_source.py', '_ClipJob'),
                      ('ui/settings_widgets.py', 'begin'), ('update_ui.py', 'Worker'),
                      ('update_ui.py', 'Thread'), ('ct2_controller.py', 'Worker'),
                      ('evalset/ui.py', 'Thread'), ('transcripts/queue.py', 'Thread'),
                      ('main.py', 'Thread'), ('result_thread.py', 'ResultThread.run'),
                      ('result_thread.py', 'report_async'), ('result_thread.py', 'Progress')]:
            with self.subTest(start=start):
                self.assertIn(start, self.scan.starts)

    def test_every_handoff_is_one_the_program_still_makes(self):
        # a name nobody calls any more would be a rule that looks at nothing
        standard = {'add_done_callback', 'run_in_executor', 'start_new_thread'}
        seen = {name for _path, name in self.scan.starts}
        self.assertEqual(set(HANDOFFS) - standard - seen, set())


# ---------------------------------------------------------------- the scan itself

HEAD = '''\
import functools
import threading
from PySide6.QtCore import QObject, QRunnable, QThread, Signal
from PySide6.QtWidgets import QWidget
from whisperwriter import updater
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

'''


class ScanCase(unittest.TestCase):
    def kinds(self, body, head=HEAD, **more):
        """The kinds found in a fixture module, in the order of its lines."""
        with tempfile.TemporaryDirectory() as tree:
            for name, text in {'planted.py': head + textwrap.dedent(body), **more}.items():
                with open(os.path.join(tree, name), 'w', encoding='utf-8') as f:
                    f.write(text)
            self.found = Scan(read_sources(tree)).findings
        return [f.kind for f in self.found]


class TheScanCatches(ScanCase):
    def test_a_bound_method_handed_to_a_thread(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    threading.Thread(target=self._work).start()
                def _work(self):
                    pass
            '''), [HOLDS])
        self.assertEqual(self.found[0].scope, 'Panel.start')

    def test_a_bound_method_handed_to_an_executor(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    self._executor.submit(self._work, 1)
                def _work(self, n):
                    pass
            '''), [HOLDS])

    def test_an_inherited_bound_method_of_an_indirect_qobject(self):
        self.assertEqual(self.kinds('''
            from base import Base
            class Panel(Base):
                def start(self):
                    threading.Thread(target=self._work).start()
            ''', **{'base.py': HEAD + 'class Base(QWidget):\n    def _work(self):\n        pass\n'}),
            [HOLDS])

    def test_a_lambda_over_self(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    updater.Worker(lambda: self.client.read(), print).start()
            '''), [HOLDS])

    def test_a_nested_function_over_self(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    def run():
                        return self.count
                    threading.Thread(target=run).start()
            '''), [HOLDS])

    def test_a_nested_function_that_reaches_self_through_another(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    def say():
                        print(self.count)
                    def run():
                        say()
                    threading.Thread(target=run).start()
            '''), [HOLDS])

    def test_self_in_the_arguments_of_a_static_worker(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    threading.Thread(target=self._work, args=(self,)).start()
                @staticmethod
                def _work(panel):
                    pass
            '''), [HOLDS])

    def test_a_bound_method_through_a_variable_or_a_partial(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def start(self):
                    work = self._work
                    threading.Thread(target=work).start()
                    threading.Thread(target=functools.partial(self._work, 1)).start()
                def _work(self):
                    pass
            '''), [HOLDS, HOLDS])

    def test_another_widget_of_the_function(self):
        self.assertEqual(self.kinds('''
            class Dialog(QWidget):
                pass
            def ask():
                dialog = Dialog()
                threading.Thread(target=lambda: dialog.text).start()
            '''), [HOLDS])

    def test_a_qobject_child_that_carries_signals(self):
        # evalset/ui.py until #134: the worker emitted on a child of the window
        self.assertEqual(self.kinds('''
            class Bridge(QObject):
                loaded = Signal(list)
            class Window(QWidget):
                def __init__(self):
                    self._bridge = Bridge(self)
                    threading.Thread(target=self._load, args=(self._bridge,)).start()
                @staticmethod
                def _load(bridge):
                    bridge.loaded.emit([])
            '''), [HOLDS])

    def test_a_runnable_given_self(self):
        self.assertEqual(self.kinds('''
            class Job(QRunnable):
                def __init__(self, owner):
                    self.owner = owner
            class Source(QObject):
                def load(self):
                    self.pool.start(Job(self))
            '''), [HOLDS])

    def test_an_emit_of_the_widgets_own_signal(self):
        # ui/api_account.py until #134
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                done = Signal(object)
                def start(self, work):
                    def run():
                        self.done.emit(work())
                    threading.Thread(target=run).start()
            '''), [EMITS, HOLDS])

    def test_an_emit_further_down_the_worker(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                done = Signal(object)
                def start(self):
                    threading.Thread(target=self._work).start()
                def _work(self):
                    self._finish(1)
                def _finish(self, n):
                    signal = self.done
                    signal.emit(n)
            '''), [HOLDS, EMITS])
        self.assertEqual(self.found[1].scope, 'Panel._finish')

    def test_an_emit_in_the_run_of_a_qthread(self):
        self.assertEqual(self.kinds('''
            class Recorder(QThread):
                done = Signal()
                def run(self):
                    self.done.emit()
            '''), [EMITS])

    def test_a_bound_emit_even_of_a_relay(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                done = Signal(object, object)
                def start(self):
                    self._relay = WorkerRelay()
                    updater.Worker(print, self.done.emit).start()
                    updater.Worker(print, self._relay.ready.emit).start()
            '''), [BOUND_EMIT, BOUND_EMIT])

    def test_a_relay_with_a_parent(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                def __init__(self):
                    self._relay = WorkerRelay(self)
            '''), [PARENTED])

    def test_a_signal_connected_to_delete_later(self):
        self.assertEqual(self.kinds('''
            def show(label, box):
                label.destroyed.connect(box.deleteLater)
            '''), [DELETE])

    def test_the_workers_of_before_134(self):
        # the shapes this issue removed from src/, as they were
        self.assertEqual(self.kinds('''
            class Controller(QObject):
                progress = Signal(int, int)
                finished = Signal(object, object)
                def start(self):
                    updater.Worker(
                        lambda: fetch(progress=lambda a, b: self.progress.emit(a, b)),
                        lambda path, error: self.finished.emit(path, error)).start()
            '''), [HOLDS, HOLDS, EMITS, EMITS])


class TheScanLeavesAlone(ScanCase):
    def test_the_house_pattern(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                shown = Signal(object)
                def __init__(self, read):
                    self._read = read
                    self._relay = WorkerRelay()
                    self._relay.ready.connect(self._apply)
                def start(self):
                    self._executor.submit(self._work, self._read, self._relay)
                @staticmethod
                def _work(read, relay):
                    relay.deliver(read())
                def _apply(self, result):
                    self.shown.emit(result)
            '''), [])

    def test_a_closure_over_the_relay_and_plain_values(self):
        self.assertEqual(self.kinds('''
            class Controller(QObject):
                finished = Signal(object, object)
                def __init__(self):
                    self._relay = WorkerRelay()
                def start(self):
                    relay, client = self._relay, self.client
                    def work():
                        return client.read(progress=functools.partial(relay.send, 'progress'))
                    updater.Worker(work, functools.partial(relay.send, 'finished')).start()
                    updater.Worker(work, lambda a, b: relay.deliver(a)).start()
            '''), [])

    def test_a_worker_of_a_class_that_is_no_qobject(self):
        self.assertEqual(self.kinds('''
            class Store:
                def start(self):
                    threading.Thread(target=self._work, args=(self,)).start()
                def _work(self):
                    self.listeners.emit(1)
            '''), [])

    def test_a_callback_on_the_gui_thread(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                done = Signal()
                def __init__(self):
                    self.button.clicked.connect(self._clicked)
                    self.timer.timeout.connect(lambda: self.done.emit())
                def _clicked(self):
                    self.done.emit()
            '''), [])

    def test_a_delete_later_called_from_python(self):
        self.assertEqual(self.kinds('''
            def close(box, label):
                box.deleteLater()
                label.destroyed.connect(lambda: box.deleteLater())
            '''), [])

    def test_a_comment_and_a_docstring(self):
        self.assertEqual(self.kinds('''
            class Panel(QWidget):
                """threading.Thread(target=self._work) is what not to do."""
                def _work(self):
                    pass    # executor.submit(self._work)
            '''), [])


class TheAllowList(unittest.TestCase):
    FOUND = Finding('a.py', 3, 'Panel.start', HOLDS, 'self._work')

    def test_an_entry_covers_its_class_and_its_method_only(self):
        for scope, covered in [('Panel', True), ('Panel.start', True), ('Pan', False),
                               ('Panel.stop', False)]:
            with self.subTest(scope=scope):
                key = ('a.py', scope, HOLDS)
                self.assertEqual(allowed_by(self.FOUND, {key: 'why'}), key if covered else None)

    def test_an_entry_covers_one_kind_in_one_file(self):
        self.assertIsNone(allowed_by(self.FOUND, {('a.py', 'Panel', EMITS): 'why'}))
        self.assertIsNone(allowed_by(self.FOUND, {('b.py', 'Panel', HOLDS): 'why'}))


if __name__ == '__main__':
    unittest.main()
