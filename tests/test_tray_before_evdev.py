# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#426: the tray does not wait for the key listener's import of evdev.

On a slow Linux computer that import was most of the time between "Qt ready" and the tray. It is not made
at all when the setting names pynput, and otherwise on a thread of its own; the listener chooses and starts
its backend on the GUI thread (a signal handler can be set nowhere else) once the import has ended.

These tests count order, not milliseconds: `HeldEvdev` is an evdev whose import ends when the test says so.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tray_before_evdev
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.machinery
import signal
import subprocess
import textwrap
import threading
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import test_deferred_window as deferred  # noqa: E402  the start with everything beside the tray stubbed
from wait_support import assert_within  # noqa: E402
from whispernib import key_listener as kl, main  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

LIMIT_S = 20
F13 = 183                   # evdev's KEY_F13


class Device:
    """An input device with one key press waiting in it."""
    path = '/dev/input/event0'

    def __init__(self, _path=None):
        self.reader, self.writer = os.pipe()
        self.closed = False
        os.write(self.writer, b'.')

    def fileno(self):
        return self.reader

    def read(self):
        os.read(self.reader, 1)
        return [types.SimpleNamespace(type=1, code=F13, value=1)]

    def close(self):
        if not self.closed:
            self.closed = True
            os.close(self.reader)
            os.close(self.writer)


class HeldEvdev:
    """In sys.meta_path: `import evdev` on a worker ends only after `release`. On the GUI thread it does not
    wait, because the test would stand still with it; `ended` says then that nobody waited for the tray."""

    def __init__(self, events, error=None):
        self.events, self.error, self.release = events, error, threading.Event()
        self.threads = []

    def find_spec(self, name, _path=None, _target=None):
        return importlib.machinery.ModuleSpec(name, self) if name == 'evdev' else None

    def create_module(self, _spec):
        return None

    def exec_module(self, module):
        self.threads.append(threading.current_thread())
        if threading.current_thread() is not threading.main_thread():
            self.release.wait(LIMIT_S)
        self.events.append('evdev imported')
        if self.error is not None:
            raise self.error
        module.list_devices = lambda: [Device.path]
        module.InputDevice = Device
        names = {name: number for number, name in enumerate(kl._evdev_name_table(), 1000)}
        module.ecodes = types.SimpleNamespace(**{**names, 'KEY_F13': F13, 'EV_KEY': 1})


def is_evdev(name):
    return name.partition('.')[0] == 'evdev'


class Base(deferred.Base):
    backend = 'auto'

    def setUp(self):
        super().setUp()
        self.handlers = {}                      # signal number -> the thread that set a handler for it
        self.pynput = []
        for patch in (mock.patch.object(main, 'KeyListener', kl.KeyListener),
                      mock.patch.object(kl.signal, 'signal', self.set_handler),
                      mock.patch.object(kl.PynputBackend, 'is_available', classmethod(lambda cls: True)),
                      mock.patch.object(kl.PynputBackend, 'start', lambda _b: self.pynput.append('start')),
                      mock.patch.object(kl.PynputBackend, 'stop', lambda _b: self.pynput.append('stop')),
                      mock.patch.object(main.WhisperWriterApp, 'on_activation',
                                        lambda _host: self.events.append('activated'))):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.put_back, {name: m for name, m in sys.modules.items() if is_evdev(name)})
        ConfigManager.set_config_value(self.backend, 'recording_options', 'input_backend')
        ConfigManager.set_config_value(['f13'], 'recording_options', 'activation_key')
        self.evdev = self.hold()

    def set_handler(self, signum, _handler):
        self.handlers[signum] = threading.current_thread()
        return signal.SIG_DFL

    def put_back(self, evdev):
        """Only evdev. `mock.patch.dict(sys.modules)` also takes out what the program imported meanwhile, and its
        package keeps the old module as an attribute: a later test then has two classes of one name."""
        for name in [name for name in sys.modules if is_evdev(name)]:
            del sys.modules[name]
        sys.modules.update(evdev)

    def hold(self, error=None):
        for name in [name for name in sys.modules if is_evdev(name)]:
            del sys.modules[name]
        held = HeldEvdev(self.events, error)
        sys.meta_path.insert(0, held)
        self.addCleanup(sys.meta_path.remove, held)
        self.addCleanup(self.join, held)
        return held

    def join(self, held):
        held.release.set()
        for thread in held.threads:
            if thread is not threading.main_thread():
                thread.join(LIMIT_S)

    def start(self, settle=False):
        host = super().start(settle=settle)
        self.addCleanup(host.key_listener.stop)
        return host


@unittest.skipUnless(sys.platform == 'linux', 'evdev exists on Linux only')
class TheTrayIsThereFirst(Base):
    def test_the_tray_is_there_before_the_import_has_ended(self):
        import_evdev, begun_after = kl.KeyListener.import_evdev, []

        def begin(listener):
            begun_after.extend(self.events)
            import_evdev(listener)
        with mock.patch.object(kl.KeyListener, 'import_evdev', begin):
            host = self.start()
        self.assertEqual(begun_after, ['tray'])     # beside the tray it would take its processor time
        self.assertEqual(self.events, ['tray'])
        self.evdev.release.set()
        assert_within(self, lambda: 'evdev imported' in self.events, 'the import ends')
        assert_within(self, lambda: host.key_listener.active_backend is not None, 'a backend is chosen')

    def test_the_listener_works_afterwards(self):
        host = self.start()
        self.evdev.release.set()
        assert_within(self, lambda: 'activated' in self.events, 'the key press of the device arrives')
        self.assertIsInstance(host.key_listener.active_backend, kl.EvdevBackend)
        self.assertEqual(self.handlers, {signal.SIGTERM: threading.main_thread(),
                                         signal.SIGINT: threading.main_thread()})
        self.assertEqual(self.pynput, [])

    def test_a_start_during_the_wait_is_not_a_failure(self):
        host = self.start()
        host.key_listener.start()               # as after a dictation that `--record` started
        self.evdev.release.set()
        assert_within(self, lambda: 'activated' in self.events, 'the key press of the device arrives')

    def test_an_evdev_that_cannot_be_imported_falls_back_to_pynput(self):
        for error in (ImportError('no such library'), OSError('a broken package')):
            with self.subTest(error=error):
                self.pynput.clear()
                held = self.hold(error)
                host = self.start()
                self.assertEqual(self.pynput, [])
                held.release.set()
                assert_within(self, lambda: self.pynput == ['start'], 'pynput listens instead')
                self.assertIsInstance(host.key_listener.active_backend, kl.PynputBackend)

    def test_an_exit_during_the_wait_starts_nothing_later(self):
        host = self.start()
        host.key_listener.stop()                # cleanup()'s call
        self.evdev.release.set()
        self.join(self.evdev)
        deferred.pump(lambda: False, limit=20)  # the thread's job for the GUI thread runs here
        self.assertIn('evdev imported', self.events)        # the control: the wait is over
        self.assertIsNone(host.key_listener.active_backend)
        self.assertEqual((self.handlers, self.pynput), ({}, []))

    def test_the_desktops_shortcut_is_asked_for_only_when_the_backend_is_known(self):
        """evdev with its devices needs no portal (#49): answered too early, the program would ask for one."""
        with mock.patch.object(main.wayland_session, 'is_wayland', lambda: True), \
                mock.patch('whispernib.wayland.shortcut.start') as started:
            self.start()
        direct, answers = started.call_args.kwargs['direct'], []
        asking = threading.Thread(target=lambda: answers.append(direct()))      # ShortcutKeys' own thread
        asking.start()
        self.addCleanup(asking.join, LIMIT_S)
        self.assertEqual(answers, [])
        self.evdev.release.set()
        assert_within(self, lambda: answers == [True], 'the answer comes with the backend')

    def test_an_exit_does_not_leave_the_shortcuts_thread_waiting(self):
        host = self.start()
        asking = threading.Thread(target=host.key_listener.wait_until_settled)
        asking.start()
        host.key_listener.stop()
        asking.join(LIMIT_S)
        self.assertFalse(asking.is_alive())

    def test_the_process_ends_while_the_import_is_held(self):
        program = textwrap.dedent('''
            import sys
            import test_tray_before_evdev as t
            from whispernib import key_listener as kl
            case = t.Base('setUp')
            case.setUp()
            host = t.Base.start(case)
            assert case.events == ['tray'], case.events
            host.cleanup()
            print('cleaned up', flush=True)
            sys.exit(0)
        ''')
        environ = dict(os.environ, PYTHONPATH=os.pathsep.join([os.path.join(REPO, 'tests'),
                                                             os.path.join(REPO, 'src')]))
        # below LIMIT_S, the time after which the held import would go on by itself
        run = subprocess.run([sys.executable, '-c', program], env=environ, cwd=REPO, text=True,
                             capture_output=True, timeout=LIMIT_S * 3)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('cleaned up', run.stdout)
        self.assertNotIn('Traceback', run.stderr)


@unittest.skipUnless(sys.platform == 'linux', 'evdev exists on Linux only')
class TheSettingNamesEvdev(TheTrayIsThereFirst):
    backend = 'evdev'


class TheSettingNamesPynput(Base):
    backend = 'pynput'

    def test_evdev_is_not_imported(self):
        host = self.start()
        self.assertEqual(self.events, ['tray'])
        self.assertEqual(self.evdev.threads, [])
        self.assertIsInstance(host.key_listener.active_backend, kl.PynputBackend)
        self.assertIn('start', self.pynput)

    @unittest.skipUnless(sys.platform == 'linux', 'evdev exists on Linux only')
    def test_without_pynput_evdev_is_asked(self):
        with mock.patch.object(kl.PynputBackend, 'is_available', classmethod(lambda cls: False)):
            host = self.start()
            self.evdev.release.set()
            assert_within(self, lambda: isinstance(host.key_listener.active_backend, kl.EvdevBackend),
                          'evdev is chosen')


class OnWindows(Base):
    def test_the_backend_is_there_at_once(self):
        """Nothing waits there: evdev does not exist, and the listener listens before the tray, as ever."""
        self.evdev.error = ImportError('no evdev on Windows')
        with mock.patch.object(sys, 'platform', 'win32'):
            listener = kl.KeyListener(on_gui=self.fail)
            listener.start()
        self.assertIsInstance(listener.active_backend, kl.PynputBackend)
        self.assertEqual(self.pynput, ['start'])
        self.assertTrue(all(thread is threading.main_thread() for thread in self.evdev.threads))


if __name__ == '__main__':
    unittest.main()
