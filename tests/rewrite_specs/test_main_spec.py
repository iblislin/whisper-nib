# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whisperwriter/main.py (clean-room rewrite, rc.8 stage 1).

They pin the behaviour described in docs/rewrite-specs/main.md through the public interface of
`main.WhisperWriterApp` (its methods, one by one), the module-level names other code and tests
use, the `if __name__ == '__main__'` block, and the module's import-time effects.

Method: `WhisperWriterApp` is a QObject whose constructor builds the whole application, so
nearly every test builds a host with `WhisperWriterApp.__new__` + `QObject.__init__` (no
constructor) and gives it only the collaborators the method under test is documented to use,
as Mock objects. Where a method reads an attribute through getattr with a default, the tests
cover the absent case as well, because stub hosts like these exist in other test files.
Module-level names (`time`, `ConfigManager`, `InputSimulator`, `KeyListener`, ...) are patched
on the module, so a rewrite must keep them patchable there.

Nothing here opens a microphone, a socket outside a temp name, a window, a global hotkey, a
model or the network; the configuration is the schema's defaults held in memory.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_main_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import ast
import contextlib
import io
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject, QTimer  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from app_timer_support import stop_timers  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter import correction_ipc  # noqa: E402
from whisperwriter import i18n  # noqa: E402
from whisperwriter import single_instance  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

MAIN_PATH = os.path.join(REPO, 'src', 'whisperwriter', 'main.py')
App = main.WhisperWriterApp
TITLE = 'WhisperNib'


def setUpModule():  # noqa: N802
    i18n.uninstall()        # the English source strings, whatever an earlier test module installed


def pump(until, limit=300):
    """Process events until until() is true (a queued signal from a worker thread)."""
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


def mock_signal():
    return mock.MagicMock()


class Base(unittest.TestCase):
    """The default configuration held in memory, captured console and stdout, a fake clock."""

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        # #235: with the preview on, status_facts() starts a worker that nobody joins here, and it
        # reads what the NEXT test has patched; tests/test_preview_needs.py tests that worker
        cm.config['misc']['whisper_stream_preview'] = False
        self.cm = cm
        self.console = []
        self.out = io.StringIO()
        self.now = 100.0
        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print', lambda m: self.console.append(m)),
            mock.patch.object(main, 'time', SimpleNamespace(monotonic=lambda: self.now,
                                                            strftime=time.strftime)),
            mock.patch('sys.stdout', self.out),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def set(self, path, value):
        node = self.cm.config
        *parents, last = path.split('.')
        for key in parents:
            node = node[key]
        node[last] = value

    def host(self, **attrs):
        """An application object built without its constructor, plus the given attributes."""
        host = App.__new__(App)
        QObject.__init__(host)
        for name, value in attrs.items():
            setattr(host, name, value)
        return host

    def stub(self, host, *names):
        """Replace the named methods of host by Mocks (instance attributes); returns them."""
        out = []
        for name in names:
            m = mock.Mock(name=name)
            setattr(host, name, m)
            out.append(m)
        return out[0] if len(out) == 1 else out


# --------------------------------------------------------------------------------------------
# The module's surface
# --------------------------------------------------------------------------------------------

class ModuleSurfaceSpec(Base):
    def test_the_application_class_is_a_qobject_with_two_signals(self):
        self.assertTrue(issubclass(App, QObject))
        host = self.host()
        seen = []
        host.backendNotice.connect(lambda title, text: seen.append(('notice', title, text)))
        host.guiJob.connect(lambda job: seen.append(('job', job)))
        host.backendNotice.emit('T', 'M')
        marker = object()
        host.guiJob.emit(marker)
        self.assertEqual(seen, [('notice', 'T', 'M'), ('job', marker)])

    def test_the_tray_hint_flag_defaults_to_false_on_the_class(self):
        self.assertIs(App._tray_hint_shown, False)

    def test_constants(self):
        self.assertEqual(main.ACTIVATION_GRACE_S, 0.5)
        self.assertEqual(main.TRAY_HINT_TITLE, 'WhisperNib')
        self.assertEqual(main.NO_UPDATER_REASON, 'not a frozen build')

    def test_source_texts_are_the_translation_catalogue_keys(self):
        # These English strings are the lookup keys of translations/whisperwriter_*.ts
        # (context 'main'); a changed word loses its zh-TW translation.
        self.assertEqual(main.TRAY_HINT_MESSAGE, 'WhisperNib is still running in the tray; '
                         'choose Exit in the tray menu to quit')
        self.assertEqual(main.LAUNCH_HINT_MESSAGE,
                         'WhisperNib is running in the tray: press the recording hotkey to '
                         'dictate. Click the tray icon or choose "Settings" to open the window; '
                         'choose Exit to quit.')
        self.assertEqual(main.ENGINE_RELOADED, 'The transcription engine now follows the new settings.')
        self.assertEqual(main.ENGINE_FAILED, 'The transcription engine could not be loaded: {error}')
        self.assertEqual(main.ENGINE_RELOADING,
                         'The transcription engine is reloading; try again in a moment.')
        self.assertEqual(main.CHIME_FAILED,
                         'The completion sound cannot be played ({reason}); this is shown once')
        self.assertEqual(main.API_DEVICE, 'API (a remote server)')

    def test_tr_translates_in_the_main_context(self):
        calls = []
        with mock.patch.object(main, 'translate', lambda ctx, text: calls.append((ctx, text)) or 'X'):
            self.assertEqual(main.tr('hello'), 'X')
        self.assertEqual(calls, [('main', 'hello')])

    def test_names_that_tests_and_tools_patch_or_read_live_in_the_module(self):
        for name in ('time', 'ConfigManager', 'QApplication', 'QDesktopServices', 'QObject',
                     'QProcess', 'QLocalServer', 'QTimer', 'QUrl', 'QIcon', 'AppWindow', 'apply_theme',
                     'ResultThread', 'ContinuousRecorder', 'KeyListener', 'InputSimulator',
                     'RecIndicator', 'CorrectionPopup', 'create_local_model', 'Chime', 'Tray',
                     'ResourceSampler', 'OrderedWorker', 'paste_correction', 'ipc_name',
                     'app_paths', 'i18n', 'models', 'load_times', 'theme', 'translate',
                     'QT_TRANSLATE_NOOP', 'threading', 'sys', 'os', 're',
                     'single_instance', 'Modal', 'report_not_responding'):
            self.assertTrue(hasattr(main, name), name)

    def test_tray_names_stay_importable_from_main(self):
        from whisperwriter import tray
        for name in ('CORRECT_LABEL', 'EXIT_LABEL', 'OPEN_LOGS_LABEL', 'SETTINGS_LABEL',
                     'TRAY_STATES', 'Tray', 'tray_tooltip'):
            self.assertIs(getattr(main, name), getattr(tray, name), name)

    def test_the_two_tray_methods_exist_as_short_delegations(self):
        # tests/test_tray.py inspects main.py's syntax tree for exactly this.
        with open(MAIN_PATH, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        methods = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        for name in ('create_tray_icon', 'update_tray_status'):
            body = [s for s in methods[name].body
                    if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
            self.assertLessEqual(len(body), 6, name)
            names = {n.id for n in ast.walk(methods[name]) if isinstance(n, ast.Name)}
            self.assertFalse(names & {'QMenu', 'QAction', 'QSystemTrayIcon', 'QIcon'}, name)

    def test_source_carries_the_chime_wiring_text_that_other_tests_grep_for(self):
        with open(MAIN_PATH, encoding='utf-8') as f:
            text = f.read()
        self.assertIn('self.chime = Chime(', text)
        self.assertIn('self.chime.failed.connect(', text)
        self.assertNotIn('import audioplayer', text)

    def test_keep_running_without_windows_turns_quit_on_last_window_off(self):
        app = mock.Mock()
        main.keep_running_without_windows(app)
        app.setQuitOnLastWindowClosed.assert_called_once_with(False)


# --------------------------------------------------------------------------------------------
# Import-time effects (the module's top-level statements, re-run in a scratch namespace)
# --------------------------------------------------------------------------------------------

class ImportTimeSpec(Base):
    def run_top_level(self, os_name=None, signal_module=None, modules=None):
        with open(MAIN_PATH, encoding='utf-8') as f:
            code = compile(f.read(), 'main_copy.py', 'exec')
        namespace = {'__name__': 'main_copy', '__file__': MAIN_PATH}
        patches = [mock.patch('faulthandler.register')]
        if os_name:
            patches.append(mock.patch.object(os, 'name', os_name))
        extra = dict(modules or {})
        if signal_module is not None:
            extra['signal'] = signal_module
        patches.append(mock.patch.dict(sys.modules, extra))
        with contextlib.ExitStack() as stack:
            register = stack.enter_context(patches[0])
            for p in patches[1:]:
                stack.enter_context(p)
            exec(code, namespace)
        return register, namespace

    def test_posix_registers_a_stack_dump_on_usr1_for_all_threads(self):
        import signal
        if not hasattr(signal, 'SIGUSR1'):
            self.skipTest('no SIGUSR1 on this platform')
        register, _ = self.run_top_level()
        register.assert_called_once_with(signal.SIGUSR1, all_threads=True)

    def test_no_dump_handler_where_the_platform_has_no_usr1(self):
        register, _ = self.run_top_level(signal_module=SimpleNamespace())
        register.assert_not_called()

    def test_windows_imports_ctranslate2_first_when_it_is_installed(self):
        fake = SimpleNamespace(marker=True)
        _, ns = self.run_top_level(os_name='nt', modules={'ctranslate2': fake})
        self.assertIn('WhisperWriterApp', ns)       # the module still finished loading

    def test_windows_without_ctranslate2_loads_fine(self):
        _, ns = self.run_top_level(os_name='nt', modules={'ctranslate2': None})
        self.assertIn('WhisperWriterApp', ns)

    def test_windows_import_happens_before_any_qt_import(self):
        order = []
        real_import = __import__

        def spy(name, *args, **kwargs):
            if name in ('ctranslate2', 'PySide6.QtCore'):
                order.append(name)
            return real_import(name, *args, **kwargs)

        with mock.patch('builtins.__import__', spy):
            self.run_top_level(os_name='nt', modules={'ctranslate2': SimpleNamespace()})
        self.assertEqual(order[:2], ['ctranslate2', 'PySide6.QtCore'])

    def test_other_platforms_do_not_import_ctranslate2(self):
        seen = []
        real_import = __import__

        def spy(name, *args, **kwargs):
            seen.append(name)
            return real_import(name, *args, **kwargs)

        with mock.patch('builtins.__import__', spy):
            self.run_top_level(os_name='posix', modules={'ctranslate2': SimpleNamespace()})
        self.assertNotIn('ctranslate2', seen)


# --------------------------------------------------------------------------------------------
# Construction
# --------------------------------------------------------------------------------------------

class ConstructionSpec(Base):
    existing_app = None     # what QApplication.instance() returns

    def launch(self, config_exists=True, seeded=False, language='zh_TW'):
        calls = self.calls = []
        self.fake_app = fake_app = mock.MagicMock(name='app')
        self.window = window = mock.MagicMock(name='window')
        self.chime = chime = mock.MagicMock(name='chime')
        self.fake_app.setQuitOnLastWindowClosed.side_effect = lambda v: calls.append(('quit_policy', v))
        window.bring_to_front.side_effect = lambda: calls.append('bring_to_front')

        def record(name, result=None):
            def fn(*args, **kwargs):
                calls.append((name,) + args)
                return result
            return fn

        def qapp(argv):
            calls.append(('QApplication', argv))
            return fake_app
        qapp.instance = lambda: self.existing_app

        def get_value(*keys):
            calls.append(('get_config_value',) + keys)
            return language

        def appwindow():
            calls.append('AppWindow')
            return window

        def chime_factory(parent):
            calls.append(('Chime', parent))
            return chime

        self.notify = mock.Mock(name='notify')
        patches = [
            mock.patch.object(main, 'QApplication', qapp),
            mock.patch.object(main, 'apply_theme', record('apply_theme')),
            mock.patch.object(main, 'QIcon', record('QIcon', 'ICON')),
            mock.patch.object(main.ConfigManager, 'initialize', record('initialize')),
            # #48: recorded, never run here (it would touch the real .env and credential store)
            mock.patch.object(main, '_prepare_api_key', record('prepare_api_key')),
            # 0.2.1 #63: recorded, never run here (it would create the real data folder)
            mock.patch.object(main.models, 'ensure_models_dir', record('ensure_models_dir')),
            mock.patch.object(main.ConfigManager, 'config_file_exists',
                              lambda: calls.append('config_file_exists') or config_exists),
            mock.patch.object(main.ConfigManager, 'get_config_value', get_value),
            mock.patch.object(main, 'Chime', chime_factory),
            mock.patch.object(main.i18n, 'apply', record('whisperwriter.i18n.apply', language)),
            mock.patch.object(main, 'AppWindow', appwindow),
            mock.patch.object(main.load_times, 'LoadTimes', record('LoadTimes', 'STORE')),
            mock.patch.object(main.app_paths, 'load_times_path', lambda: 'LOAD-TIMES-PATH'),
            mock.patch.object(App, 'connect_window', lambda self: calls.append('connect_window')),
            mock.patch.object(App, 'initialize_components',
                              lambda self: calls.append('initialize_components')),
            mock.patch.object(App, 'notify', lambda self, *a: self.notify_calls.append(a)),
        ]
        self.notify_calls = []
        App.notify_calls = self.notify_calls
        self.addCleanup(lambda: delattr(App, 'notify_calls'))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            self.app_obj = App(config_seeded=seeded)
            # the chime's failure slot is exercised while the patched notify is still in place
            self.ctor_notices = list(self.notify_calls)
            self.chime_slot = chime.failed.connect.call_args.args[0]
            self.chime_slot('no output device')
            self.chime_notices = self.notify_calls[len(self.ctor_notices):]
        return self.app_obj

    def test_steps_run_in_this_order(self):
        self.launch(config_exists=True)
        names = [c if isinstance(c, str) else c[0] for c in self.calls]
        order = ['QApplication', 'apply_theme', 'quit_policy', 'QIcon', 'initialize',
                 'prepare_api_key', 'ensure_models_dir', 'Chime',
                 'get_config_value', 'whisperwriter.i18n.apply', 'config_file_exists',
                 'LoadTimes', 'initialize_components']
        positions = [names.index(n) for n in order]
        self.assertEqual(positions, sorted(positions), names)
        # #69: the window is built after the tray, not here
        self.assertNotIn('AppWindow', names)
        self.assertNotIn('connect_window', names)

    def test_a_first_run_builds_the_window_after_the_components(self):
        self.launch(config_exists=False)
        names = [c if isinstance(c, str) else c[0] for c in self.calls]
        order = ['initialize_components', 'AppWindow', 'connect_window', 'bring_to_front']
        positions = [names.index(n) for n in order]
        self.assertEqual(positions, sorted(positions), names)

    def test_the_first_timing_lines_frame_the_qt_set_up(self):
        # #50: 'app start' on entry (before it: imports, the lock, the log), 'Qt ready' once the
        # application object, theme, configuration and language are in place.
        self.launch(config_exists=True)
        phases = [line.split(' at ')[0] for line in self.out.getvalue().splitlines()
                  if line.startswith('Startup:')]
        self.assertEqual(phases, ['Startup: app start', 'Startup: Qt ready'])
        out = self.out.getvalue()
        self.assertLess(out.index('Interface language:'), out.index('Startup: Qt ready'))

    def test_the_qt_application_gets_the_process_arguments(self):
        self.launch()
        self.assertIn(('QApplication', sys.argv), self.calls)
        self.assertIs(self.app_obj.app, self.fake_app)

    def test_an_application_object_the_single_instance_guard_made_is_reused(self):
        # claim() creates one when it had to wait for the lock (restart hand-over); Qt allows
        # only one per process.
        self.existing_app = mock.MagicMock(name='existing app')
        self.existing_app.setQuitOnLastWindowClosed.side_effect = \
            lambda v: self.calls.append(('quit_policy', v))
        self.launch()
        self.assertNotIn(('QApplication', sys.argv), self.calls)
        self.assertIs(self.app_obj.app, self.existing_app)

    def test_not_a_guest_unless_told(self):
        self.assertFalse(self.launch().guest)

    def test_theme_policy_and_icon(self):
        self.launch()
        self.assertIn(('apply_theme', self.fake_app), self.calls)
        self.assertIn(('quit_policy', False), self.calls)
        self.assertIn(('QIcon', os.path.join('assets', 'whispernib-logo.png')), self.calls)
        self.fake_app.setWindowIcon.assert_called_once_with('ICON')

    def test_the_interface_language_comes_from_misc_ui_language(self):
        self.launch(language='en')
        self.assertIn(('get_config_value', 'misc', 'ui_language'), self.calls)
        self.assertIn(('whisperwriter.i18n.apply', 'en', self.fake_app), self.calls)
        self.assertIn('en', self.out.getvalue())     # the chosen language is printed

    def test_the_chime_is_built_on_the_application_object_and_its_failure_is_a_notice(self):
        app = self.launch()
        self.assertIn(('Chime', app), self.calls)
        self.chime.failed.connect.assert_called_once()
        self.assertEqual(self.chime_notices, [(
            TITLE, 'The completion sound cannot be played (no output device); this is shown once')])

    def test_the_window_is_built_after_the_components_not_by_the_constructor(self):
        app = self.launch()
        self.assertIsNone(app.settings_window)      # #69: built after the tray
        self.assertIsNone(app.correction_popup)
        self.assertEqual(app.load_times, 'STORE')
        self.assertIn(('LoadTimes', 'LOAD-TIMES-PATH'), self.calls)

    def test_a_first_run_window_is_the_settings_window(self):
        app = self.launch(config_exists=False)
        self.assertIs(app.settings_window, self.window)

    def test_first_run_opens_the_window_and_keeps_the_close_hint_for_later(self):
        app = self.launch(config_exists=False)
        self.assertIn('bring_to_front', self.calls)
        self.assertEqual(self.ctor_notices, [])
        self.assertFalse(app._tray_hint_shown)

    def test_a_seeded_config_counts_as_first_run(self):
        app = self.launch(config_exists=True, seeded=True)
        self.assertIn('bring_to_front', self.calls)
        self.assertFalse(app._tray_hint_shown)

    def test_seeded_skips_the_config_file_lookup(self):
        self.launch(config_exists=False, seeded=True)
        self.assertNotIn('config_file_exists', self.calls)

    def test_later_launch_stays_in_the_tray_with_one_notice(self):
        app = self.launch(config_exists=True)
        self.assertNotIn('bring_to_front', self.calls)
        self.assertEqual(self.ctor_notices, [(TITLE, main.LAUNCH_HINT_MESSAGE)])
        self.assertTrue(app._tray_hint_shown)

    def test_default_is_not_seeded(self):
        import inspect
        self.assertIs(inspect.signature(App.__init__).parameters['config_seeded'].default, False)


# --------------------------------------------------------------------------------------------
# The window: wiring, notices
# --------------------------------------------------------------------------------------------

class WindowSpec(Base):
    def test_connect_window_wires_four_window_signals(self):
        window = mock.MagicMock()
        host = self.host(settings_window=window)
        host.connect_window()
        window.settings_closed.connect.assert_called_once_with(host.on_window_closed)
        window.settings_applied.connect.assert_called_once_with(host.on_settings_applied)
        window.restart_requested.connect.assert_called_once_with(host.restart_app)
        window.correctionPopupRequested.connect.assert_called_once_with(
            host.open_correction_popup_from_tray)

    def test_attach_window_with_an_update_controller(self):
        window = mock.MagicMock()
        controller = mock.Mock()
        host = self.host(settings_window=window, update_controller=controller,
                         resource_sampler='SAMPLER', model_controller=mock.Mock())
        host.attach_window()
        window.set_runtime_provider.assert_called_once_with(host.runtime_facts)
        window.set_log_folder_opener.assert_called_once_with(host.open_log_folder)
        window.set_status_provider.assert_called_once_with(host.status_facts)
        window.set_resource_sampler.assert_called_once_with('SAMPLER')
        window.set_model_controller.assert_called_once_with(host.model_controller)
        window.set_update_controller.assert_called_once_with(controller, '')

    def test_attach_window_without_controller_passes_the_reason(self):
        window = mock.MagicMock()
        host = self.host(settings_window=window, update_controller=None, update_reason='no token',
                         resource_sampler=None, model_controller=mock.Mock())
        host.attach_window()
        window.set_update_controller.assert_called_once_with(None, 'no token')

    def test_attach_window_falls_back_to_the_not_frozen_reason(self):
        for attrs in ({'update_controller': None}, {'update_controller': None, 'update_reason': ''},
                      {}):
            window = mock.MagicMock()
            host = self.host(settings_window=window, resource_sampler=None,
                             model_controller=mock.Mock(), **attrs)
            host.attach_window()
            window.set_update_controller.assert_called_once_with(None, 'not a frozen build')

    def test_show_window_brings_the_window_to_the_front(self):
        window = mock.Mock()
        self.host(settings_window=window).show_window()
        window.bring_to_front.assert_called_once_with()

    def test_closing_the_window_says_once_per_session_where_the_app_went(self):
        host = self.host()
        notify = self.stub(host, 'notify')
        host.on_window_closed()
        host.on_window_closed()
        notify.assert_called_once_with(TITLE, main.TRAY_HINT_MESSAGE)
        self.assertTrue(host._tray_hint_shown)
        self.assertIs(App._tray_hint_shown, False)      # per object, not per class

    def test_a_launch_that_already_gave_the_hint_stays_silent(self):
        host = self.host(_tray_hint_shown=True)
        notify = self.stub(host, 'notify')
        host.on_window_closed()
        notify.assert_not_called()

    def test_notify_prints_and_shows_a_tray_message(self):
        tray = mock.Mock()
        host = self.host(tray=tray)
        host.notify('Title', 'Body')
        tray.show_message.assert_called_once_with('Title', 'Body')
        self.assertEqual(self.out.getvalue(), 'Title: Body\n')

    def test_notify_without_a_tray_only_prints(self):
        host = self.host()
        host.notify('Title', 'Body')
        self.assertEqual(self.out.getvalue(), 'Title: Body\n')
        host.tray = None
        host.notify('Again', 'Body')
        self.assertTrue(self.out.getvalue().endswith('Again: Body\n'))


# --------------------------------------------------------------------------------------------
# initialize_components
# --------------------------------------------------------------------------------------------

class InitializeSpec(Base):
    def setUp(self):
        super().setUp()
        self.calls = calls = []
        self.window = mock.MagicMock(name='window')
        self.host_obj = self.host(settings_window=self.window, app=APP)
        host = self.host_obj
        # a deferred build still queued when a test ends must not run in the next test (#69)
        self.addCleanup(setattr, host, '_shutting_down', True)
        self.addCleanup(stop_timers, host)
        self.update_controller = None
        self.sim = mock.MagicMock(name='sim')
        self.listener = mock.MagicMock(name='listener')
        self.popup = mock.MagicMock(name='popup')
        self.sampler = mock.MagicMock(name='sampler')
        self.worker = mock.MagicMock(name='worker')
        self.indicator = mock.MagicMock(name='indicator')
        self.model = mock.MagicMock(name='model')
        self.seen_at_listener_birth = {}

        def listener_cls():
            self.seen_at_listener_birth.update(
                result_thread=host.__dict__.get('result_thread', 'ABSENT'),
                last=host.__dict__.get('_last_activation', 'ABSENT'),
                local_model=host.__dict__.get('local_model', 'ABSENT'),
                loading=host.__dict__.get('_engine_loading', 'ABSENT'),
                connected=host.__dict__.get('_gui_job_connected', 'ABSENT'))
            calls.append('KeyListener')
            return self.listener

        def make(name, result):
            def fn(*args, **kwargs):
                calls.append((name, args, kwargs))
                return result
            return fn

        self.create_model = mock.Mock(side_effect=lambda: calls.append('create_local_model')
                                      or self.model)
        self.listener.start.side_effect = lambda: calls.append('listener.start')

        def method(name):
            def fn(inst):
                calls.append(name)
                if name == 'setup_updater':
                    inst.update_controller = self.update_controller
                if name == 'create_tray_icon':
                    inst.tray = mock.Mock(name='tray')
            return fn

        patches = [
            mock.patch.object(main, 'ResourceSampler', make('ResourceSampler', self.sampler)),
            mock.patch.object(main, 'InputSimulator', make('InputSimulator', self.sim)),
            mock.patch.object(main, 'OrderedWorker', make('OrderedWorker', self.worker)),
            mock.patch.object(main, 'KeyListener', listener_cls),
            mock.patch.object(main, 'CorrectionPopup', make('CorrectionPopup', self.popup)),
            mock.patch.object(main, 'create_local_model', self.create_model),
        ]
        for name in ('attach_key_capture', 'apply_status_indicator', 'start_ipc_server',
                     'setup_updater', 'setup_model_download', 'create_tray_icon',
                     'attach_backend_notices', 'setup_correction_hotkey', 'attach_window',
                     'watch_elevated_windows'):
            patches.append(mock.patch.object(App, name, method(name)))
        # The tray's status changes are recorded with their status (#50: 'loading', then idle).
        patches.append(mock.patch.object(
            App, 'update_tray_status', lambda inst, status: calls.append(f'tray:{status}')))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.window.correction_state = 'not a state object'

    def init(self, platform=None, wait_for_engine=True):
        """initialize_components(), then (by default) process events until the engine, built on
        a worker thread since #50, has been handed back to the GUI thread."""
        with contextlib.ExitStack() as stack:
            if platform:
                stack.enter_context(mock.patch.object(sys, 'platform', platform))
            self.host_obj.initialize_components()
        if wait_for_engine:
            self.assertTrue(pump(lambda: not self.host_obj._engine_loading))
            # #69: the popup is built once the engine has arrived
            self.assertTrue(pump(lambda: self.host_obj.correction_popup is not None))
        return self.host_obj

    def test_state_fields_start_clean(self):
        host = self.init()
        self.assertIs(host._backend_reload_pending, False)
        self.assertIs(host._backend_reloading, False)
        self.assertIsNone(host.last_transcription_s)
        self.assertFalse(hasattr(host, '_transcribing_since'))     # #26: no GUI-side stopwatch
        # #50: connected on the GUI thread before the listener exists (_on_gui never connects).
        self.assertIs(host._gui_job_connected, True)
        self.assertIsNone(host._engine_error)
        self.assertIs(host._engine_loading, False)     # the engine has arrived
        self.assertIsNone(host.result_thread)
        self.assertEqual(host._last_activation, float('-inf'))
        self.assertIsNone(host.rec_indicator)          # until apply_status_indicator decides

    def test_collaborators_are_built(self):
        host = self.init()
        self.assertIs(host.resource_sampler, self.sampler)
        self.assertIs(host.input_simulator, self.sim)
        self.assertIs(host.typist, self.worker)
        self.assertIs(host.key_listener, self.listener)
        self.assertIs(host.correction_popup, self.popup)
        self.assertIn(('ResourceSampler', (), {'parent': host}), self.calls)
        # 0.3.0 #69: a job of the typing worker that raises is reported to the error log (a paste
        # failure), so the worker gets a handler; the name and the one positional are unchanged
        made = [call for call in self.calls if call[0] == 'OrderedWorker']
        self.assertEqual([(name, args, set(kwargs)) for name, args, kwargs in made],
                         [('OrderedWorker', ('typing',), {'on_error'})])
        self.assertTrue(callable(made[0][2]['on_error']))

    def test_activation_state_exists_before_the_listener_does(self):
        self.init()
        # #50: a chord can arrive as soon as the listener exists (an explicit backend is started
        # by KeyListener's constructor), so on_activation's whole state is there first -- and it
        # already says "loading" (code review round 2: a chord before load_engine() saw
        # not-loading + no engine and recorded, building a second engine on the recorder thread).
        self.assertEqual(self.seen_at_listener_birth, {'result_thread': None, 'last': float('-inf'),
                                                       'local_model': None, 'loading': True,
                                                       'connected': True})

    def test_a_chord_pressed_before_load_engine_gets_the_notice_and_builds_no_engine(self):
        host = self.host_obj
        start = mock.Mock(name='start_result_thread')
        host.start_result_thread = start
        # the earliest moment main.py itself acts on the listener, well before load_engine()
        self.listener.start.side_effect = lambda: (self.calls.append('listener.start'),
                                                   host.on_activation())
        self.init()
        start.assert_not_called()
        self.create_model.assert_called_once_with()
        self.assertIn('WhisperNib: The model is loading; please wait.', self.out.getvalue())

    def test_an_early_chord_on_the_listener_thread_leaves_exactly_one_gui_job_connection(self):
        from PySide6.QtCore import SIGNAL
        host = self.host_obj
        host.start_result_thread = mock.Mock(name='start_result_thread')

        def press_on_another_thread():
            self.calls.append('listener.start')
            worker = threading.Thread(target=host.on_activation)
            worker.start()
            worker.join(5)
        self.listener.start.side_effect = press_on_another_thread
        self.init()
        self.assertEqual(host.receivers(SIGNAL('guiJob(PyObject)')), 1)
        self.assertTrue(pump(lambda: 'The model is loading' in self.out.getvalue()))
        self.assertEqual(self.out.getvalue().count('The model is loading; please wait.'), 1)
        host.start_result_thread.assert_not_called()

    def test_listener_callbacks(self):
        host = self.init()
        added = {c.args[0]: c.args[1] for c in self.listener.add_callback.call_args_list}
        self.assertEqual(set(added), {'on_activate', 'on_deactivate', 'on_activity'})
        self.assertEqual(added['on_activate'], host.on_activation)
        self.assertEqual(added['on_deactivate'], host.on_deactivation)
        self.assertIs(added['on_activity'], self.sim.last_paste.on_activity)

    def test_last_paste_monitor_follows_the_listener_backend(self):
        self.init()
        monitor = self.sim.last_paste.monitor_ok
        self.listener.active_backend = SimpleNamespace(reports_activity=True)
        self.assertIs(monitor(), True)
        # #84: a backend that claims to report but whose listeners are not running proves nothing
        self.listener.active_backend = SimpleNamespace(reports_activity=True, listening=False)
        self.assertIs(monitor(), False)
        self.listener.active_backend = SimpleNamespace(reports_activity=True, listening=True)
        self.assertIs(monitor(), True)
        self.listener.active_backend = SimpleNamespace(reports_activity=0)
        self.assertIs(monitor(), False)
        self.listener.active_backend = SimpleNamespace()
        self.assertIs(monitor(), False)
        self.listener.active_backend = None
        self.assertIs(monitor(), False)

    def test_popup_in_use_flag_is_handed_to_last_paste(self):
        self.init()
        self.assertIs(self.sim.last_paste.popup_active, self.popup.in_use)

    def test_the_local_engine_is_built_unless_the_api_is_used(self):
        self.set('model_options.use_api', False)
        host = self.init()
        self.assertIs(host.local_model, self.model)
        self.create_model.assert_called_once_with()

    def test_api_mode_builds_no_engine(self):
        self.set('model_options.use_api', True)
        host = self.init()
        self.assertIsNone(host.local_model)
        self.create_model.assert_not_called()

    def test_correction_popup_shares_the_window_state_only_when_it_is_one(self):
        from whisperwriter.ui.correction_panel import CorrectionState
        self.init()
        self.assertIn(('CorrectionPopup', (), {'state': None}), self.calls)
        self.calls.clear()
        self.host_obj.correction_popup = None       # built again, now over a state object
        state = mock.Mock(spec=CorrectionState)
        self.window.correction_state = state
        self.init()
        self.assertIn(('CorrectionPopup', (), {'state': state}), self.calls)

    def test_popup_paste_requests_go_to_paste_correction(self):
        host = self.init()
        self.popup.paste_requested.connect.assert_called_once_with(host.paste_correction)

    def test_startup_order(self):
        # #50: the tray comes up (in its loading state) before the engine is built; the engine
        # is built last, off the GUI thread, and what needs it follows its arrival.
        self.update_controller = mock.Mock(name='controller')
        self.update_controller.start.side_effect = lambda: self.calls.append('update_controller.start')
        self.init()
        flat = [c if isinstance(c, str) else c[0] for c in self.calls]
        # #69: the popup is built one event-loop turn after the tray, so it lands anywhere among
        # the engine's own steps (the engine is built on a worker thread): only "after the tray"
        # is pinned, and the rest of the order is exact without it.
        self.assertGreater(flat.index('CorrectionPopup'), flat.index('tray:loading'))
        flat.remove('CorrectionPopup')
        expected = ['ResourceSampler', 'InputSimulator', 'OrderedWorker', 'KeyListener',
                    'listener.start',
                    'apply_status_indicator', 'start_ipc_server',
                    'setup_updater', 'setup_model_download', 'create_tray_icon', 'tray:loading',
                    'attach_key_capture', 'attach_window',
                    'create_local_model', 'attach_backend_notices', 'tray:idle',
                    'update_controller.start']
        self.assertEqual(flat, expected)

    def test_initialize_components_returns_before_the_engine_exists(self):
        # The GUI thread never waits for the engine: hold the build, and initialize_components
        # has already returned with the tray up and no engine.
        release = threading.Event()
        self.create_model.side_effect = lambda: release.wait(5) and self.model
        host = self.init(wait_for_engine=False)
        try:
            self.assertIs(host._engine_loading, True)
            self.assertIsNone(host.local_model)
            self.assertIn('tray:loading', self.calls)
            self.assertIn('attach_window', self.calls)
            self.assertNotIn('attach_backend_notices', self.calls)
        finally:
            release.set()
        self.assertTrue(pump(lambda: not host._engine_loading))
        self.assertIs(host.local_model, self.model)

    def test_the_start_up_timing_lines_come_in_order_with_growing_times(self):
        ticks = iter(range(1, 1000))
        clock = SimpleNamespace(monotonic=lambda: float(next(ticks)))
        with mock.patch.object(main, 'time', clock), mock.patch.object(main, '_PROCESS_START', 0.0):
            self.init()
        lines = [line for line in self.out.getvalue().splitlines() if line.startswith('Startup:')]
        phases = [line.split(' at ')[0][len('Startup: '):] for line in lines]
        # #69: the popup's line comes after the tray's, and before or after the engine's
        self.assertEqual([p for p in phases if p != 'correction popup ready'],
                         ['tray shown', 'engine ready'])
        self.assertGreater(phases.index('correction popup ready'), phases.index('tray shown'))
        times = [float(line.split('+')[1].split(' ')[0]) for line in lines]
        self.assertEqual(times, sorted(times))
        self.assertLess(times[0], times[1])

    def test_the_engine_is_built_on_a_worker_thread(self):
        threads = []
        self.create_model.side_effect = lambda: threads.append(threading.current_thread()) or self.model
        self.init()
        self.assertEqual(len(threads), 1)
        self.assertIsNot(threads[0], threading.main_thread())

    def test_the_listener_starts_exactly_once_and_before_the_engine(self):
        # #50: listening before the engine exists is what lets a chord pressed while it loads
        # get the "model is loading" notice (ActivationSpec) instead of nothing.
        self.init()
        self.listener.start.assert_called_once_with()
        flat = [c if isinstance(c, str) else c[0] for c in self.calls]
        self.assertLess(flat.index('listener.start'), flat.index('create_local_model'))

    def test_the_update_controller_starts_only_when_there_is_one(self):
        self.update_controller = None
        self.init()
        self.assertNotIn('update_controller.start', self.calls)

    def test_the_correction_hotkey_is_a_windows_only_step(self):
        self.init(platform='linux')
        self.assertNotIn('setup_correction_hotkey', self.calls)
        self.calls.clear()
        self.init(platform='win32')
        flat = [c if isinstance(c, str) else c[0] for c in self.calls]
        self.assertIn('setup_correction_hotkey', flat)
        self.assertEqual(flat.index('setup_correction_hotkey'),
                         flat.index('attach_key_capture') - 1)
        self.assertGreater(flat.index('setup_correction_hotkey'), flat.index('create_tray_icon'))

    def test_the_elevated_window_watch_is_a_windows_only_step(self):
        """#159: after the tray (it announces through it), right before the correction hotkey."""
        self.init(platform='linux')
        self.assertNotIn('watch_elevated_windows', self.calls)
        self.calls.clear()
        self.init(platform='win32')
        flat = [c if isinstance(c, str) else c[0] for c in self.calls]
        self.assertEqual(flat.index('watch_elevated_windows'),
                         flat.index('setup_correction_hotkey') - 1)
        self.assertGreater(flat.index('watch_elevated_windows'), flat.index('create_tray_icon'))


# --------------------------------------------------------------------------------------------
# The first engine, built off the GUI thread (#50)
# --------------------------------------------------------------------------------------------

class EngineLoadSpec(Base):
    def make(self, **attrs):
        defaults = dict(_engine_loading=True, _engine_ready_callbacks=[], local_model=None,
                        update_controller=None, _backend_reload_pending=False,
                        tray=mock.Mock(name='tray'))
        defaults.update(attrs)
        host = self.host(**defaults)
        self.notify, self.tray_status, self.attach, self.pending = self.stub(
            host, 'notify', 'update_tray_status', 'attach_backend_notices',
            'reload_backend_if_pending')
        return host

    def test_load_engine_hands_the_build_to_the_worker_and_marks_the_engine_loading(self):
        host = self.make(_engine_loading=False)
        run = self.stub(host, '_run_off_gui')
        build = self.stub(host, '_build_engine')
        host.load_engine()
        self.assertIs(host._engine_loading, True)
        work, done = run.call_args.args
        self.assertEqual(done, host._engine_loaded)
        work()
        build.assert_called_once_with(None)        # the reload's builder, with no old engine

    def test_success_adopts_the_engine_and_starts_what_waited_for_it(self):
        controller = mock.Mock(name='controller')
        order = []
        host = self.make(update_controller=controller)
        self.attach.side_effect = lambda: order.append(('attach', host.local_model))
        self.tray_status.side_effect = lambda s: order.append(('tray', s))
        controller.start.side_effect = lambda: order.append('controller.start')
        host._engine_ready_callbacks.append(lambda: order.append('callback'))
        self.pending.side_effect = lambda: order.append('pending')
        host._engine_loaded('ENGINE', None)
        self.assertIs(host._engine_loading, False)
        self.assertEqual(host.local_model, 'ENGINE')
        self.assertEqual(order, [('attach', 'ENGINE'), ('tray', 'idle'), 'controller.start',
                                 'callback', 'pending'])
        self.notify.assert_not_called()
        self.assertEqual(host._engine_ready_callbacks, [])

    def test_after_an_update_it_says_when_one_can_dictate(self):
        # #250: said at the tray icon that the model loads, so the end of that is said too, once,
        # and not after a load that failed; with the API nothing is loaded
        from whisperwriter import update_toast
        for use_api, told, error, ready in (
                (False, True, None, 1), (False, True, RuntimeError('no GPU'), 0),
                (False, False, None, 0), (True, True, None, 0)):
            with self.subTest(use_api=use_api, told=told, error=error):
                self.set('model_options.use_api', use_api)
                controller = mock.Mock(name='controller')
                controller.announce_outcome.return_value = told
                host = self.make(update_controller=controller)
                with mock.patch.object(update_toast, 'clear_old') as clear_old:
                    main._announce_update(host)
                clear_old.assert_called_once_with()
                controller.announce_outcome.assert_called_once_with(loading=not use_api)
                host._engine_loaded(None if error else 'ENGINE', error)
                host._engine_loaded(None if error else 'ENGINE', error)
                self.assertEqual(controller.tell_ready.call_count, ready)

    def test_failure_shows_the_error_state_and_the_failure_notice(self):
        controller = mock.Mock(name='controller')
        host = self.make(update_controller=controller)
        host._engine_loaded(None, RuntimeError('no GPU'))
        self.assertIs(host._engine_loading, False)
        self.assertIsNone(host.local_model)
        self.tray_status.assert_called_once_with('error')
        self.notify.assert_called_once_with(
            TITLE, 'The transcription engine could not be loaded: no GPU')
        self.attach.assert_not_called()
        controller.start.assert_called_once_with()      # the updater does not need an engine
        self.pending.assert_called_once_with()

    def test_after_exit_the_gui_thread_neither_adopts_nor_closes_the_engine(self):
        # cleanup() or the worker has closed it (the tests below); closing here too would
        # close it twice.
        engine = mock.Mock(name='engine')
        host = self.make(_shutting_down=True)
        host._engine_loaded(engine, None)
        engine.close.assert_not_called()
        self.assertIsNone(host.local_model)
        self.tray_status.assert_not_called()
        self.pending.assert_not_called()

    def test_cleanup_marks_the_app_as_shutting_down(self):
        host = self.host(key_listener=None, input_simulator=None)
        with mock.patch.object(main.single_instance, 'release'):
            host.cleanup()
        self.assertIs(host._shutting_down, True)

    def exit_during_load(self, handed_over_before_exit):
        """Load with a slow fake create_local_model, choose Exit while it runs, and never run
        the event loop again (QApplication.quit() ended it): the late engine must still be
        closed. Returns the engine."""
        engine = mock.Mock(name='late engine')
        building, finish = threading.Event(), threading.Event()

        def slow_create():
            building.set()
            finish.wait(5)
            return engine
        host = self.make(_engine_loading=False, key_listener=None, input_simulator=None,
                         _engine_lock=threading.Lock(), _arriving_engine=None)
        self.set('model_options.use_api', False)
        with mock.patch.object(main, 'create_local_model', slow_create), \
                mock.patch.object(main, '_warm_opencc_in_background', lambda: None), \
                mock.patch.object(main.single_instance, 'release'):
            host.load_engine()
            self.assertTrue(building.wait(5))
            if handed_over_before_exit:
                finish.set()
                self.assertTrue(self.wait_for(lambda: host._arriving_engine is engine))
            host.cleanup()                      # Exit, while the GUI thread never adopted it
            finish.set()
            self.assertTrue(self.wait_for(lambda: engine.close.called))
        self.assertIsNone(host.local_model)
        return engine

    @staticmethod
    def wait_for(condition, timeout_s=5):
        deadline = time.monotonic() + timeout_s
        while not condition() and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        return condition()

    def test_exit_during_the_load_closes_the_late_engine_on_its_worker(self):
        engine = self.exit_during_load(handed_over_before_exit=False)
        engine.close.assert_called_once_with()

    def test_exit_after_the_hand_over_but_before_adoption_closes_it_in_cleanup(self):
        engine = self.exit_during_load(handed_over_before_exit=True)
        engine.close.assert_called_once_with()

    def test_a_failing_controller_or_callback_does_not_stop_the_rest(self):
        controller = mock.Mock(name='controller')
        controller.start.side_effect = RuntimeError('updater broke')
        host = self.make(update_controller=controller)
        ran = []

        def bad():
            raise ValueError('callback broke')
        host._engine_ready_callbacks.extend([bad, lambda: ran.append('second')])
        host._engine_loaded('ENGINE', None)
        self.assertEqual(ran, ['second'])
        self.pending.assert_called_once_with()
        out = self.out.getvalue()
        self.assertIn("Startup: the update controller failed: RuntimeError('updater broke')", out)
        self.assertIn("Startup: a callback waiting for the engine failed: "
                      "ValueError('callback broke')", out)

    def test_the_first_load_shows_the_overlay_and_records_its_duration(self):
        window = mock.Mock(name='window')
        store = mock.Mock(name='store')
        store.get.return_value = 7.5
        host = self.make(_engine_loading=False, settings_window=window, load_times=store)
        self.stub(host, '_run_off_gui')
        self.now = 50.0
        host.load_engine()
        key = main.load_times.model_key(self.cm.config['model_options'])
        store.get.assert_called_once_with(key)
        # first=True: "Loading the model", not "Reloading the engine" (#51)
        window.set_reloading.assert_called_once_with(True, 7.5, first=True)
        self.assertIs(host.status_facts()['reloading'], True)
        self.now = 53.25
        host._engine_loaded('ENGINE', None)
        window.set_reloading.assert_called_with(False, None)
        store.record.assert_called_once_with(key, 3.25)
        self.assertIs(host.status_facts()['reloading'], False)

    def test_a_failed_or_empty_first_load_records_no_duration(self):
        store = mock.Mock(name='store')
        for model, error in ((None, RuntimeError('x')), (None, None)):
            host = self.make(_engine_loading=False, load_times=store)
            self.stub(host, '_run_off_gui')
            host.load_engine()
            host._engine_loaded(model, error)
        store.record.assert_not_called()

    def test_a_failed_load_is_remembered_and_a_good_rebuild_forgets_it(self):
        host = self.make()
        error = RuntimeError('no GPU')
        host._engine_loaded(None, error)
        self.assertIs(host._engine_error, error)
        host._backend_reloading = True
        host._engine_rebuilt('NEW', None)
        self.assertIsNone(host._engine_error)
        host._backend_reloading = True
        host._engine_rebuilt(None, RuntimeError('again'))
        self.assertEqual(str(host._engine_error), 'again')

    def test_when_engine_ready_waits_for_the_engine_or_runs_at_once(self):
        host = self.make()
        ran = []
        host.when_engine_ready(lambda: ran.append('early'))
        self.assertEqual(ran, [])
        host._engine_loaded('ENGINE', None)
        self.assertEqual(ran, ['early'])
        host.when_engine_ready(lambda: ran.append('late'))
        self.assertEqual(ran, ['early', 'late'])

    def test_a_rebuild_asked_for_while_the_first_engine_loads_waits_for_it(self):
        host = self.host(_engine_loading=True, _backend_reloading=False, result_thread=None,
                         _backend_reload_pending=False)
        rebuild = self.stub(host, 'rebuild_backend')
        host.reload_backend()
        rebuild.assert_not_called()
        self.assertIs(host._backend_reload_pending, True)

    def test_end_to_end_the_engine_arrives_on_the_gui_thread(self):
        host = self.make(_engine_loading=False)
        threads = []
        with mock.patch.object(main, 'create_local_model',
                               lambda: threads.append(threading.current_thread()) or 'ENGINE'), \
                mock.patch.object(main, '_warm_opencc_in_background', lambda: None):
            self.set('model_options.use_api', False)
            host.load_engine()
            self.assertTrue(pump(lambda: not host._engine_loading))
        self.assertEqual(host.local_model, 'ENGINE')
        self.assertIsNot(threads[0], threading.main_thread())


class StartupTimingSpec(Base):
    def test_a_phase_line_names_the_phase_and_the_time_since_the_module_was_imported(self):
        with mock.patch.object(main, '_PROCESS_START', 98.5):
            elapsed = main.log_startup_phase('tray shown')
        self.assertEqual(elapsed, 1.5)
        self.assertEqual(self.out.getvalue(), 'Startup: tray shown at +1.50 s\n')

    def test_the_engine_line_carries_the_model_load_when_the_backend_measured_it(self):
        engine = SimpleNamespace(server=SimpleNamespace(load_s=2.345))
        self.assertEqual(main._engine_load_detail(engine), ' (model load 2.35 s)')
        self.assertEqual(main._engine_load_detail(object()), '')
        self.assertEqual(main._engine_load_detail(None), '')
        self.assertEqual(main._engine_load_detail(mock.Mock()), '')   # not a number: left out

    def test_the_engine_ready_and_failed_lines(self):
        host = App.__new__(App)
        QObject.__init__(host)
        host._engine_loading, host._engine_ready_callbacks = True, []
        host.local_model, host.update_controller = None, None
        self.stub(host, 'notify', 'update_tray_status', 'attach_backend_notices',
                  'reload_backend_if_pending')
        host._engine_loaded(SimpleNamespace(server=SimpleNamespace(load_s=1.0)), None)
        host._engine_loaded(None, RuntimeError('x'))
        lines = [line for line in self.out.getvalue().splitlines() if line.startswith('Startup:')]
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r'^Startup: engine ready at \+-?\d+\.\d\d s \(model load 1\.00 s\)$')
        self.assertRegex(lines[1], r'^Startup: engine failed at \+-?\d+\.\d\d s$')


# --------------------------------------------------------------------------------------------
# The floating REC label
# --------------------------------------------------------------------------------------------

class StatusIndicatorSpec(Base):
    def test_it_is_created_when_wanted_and_absent(self):
        self.set('misc.status_indicator', True)
        host = self.host(rec_indicator=None)
        with mock.patch.object(main, 'RecIndicator') as cls:
            host.apply_status_indicator()
        cls.assert_called_once_with()
        self.assertIs(host.rec_indicator, cls.return_value)

    def test_it_is_kept_when_wanted_and_present(self):
        self.set('misc.status_indicator', True)
        existing = mock.Mock()
        host = self.host(rec_indicator=existing)
        with mock.patch.object(main, 'RecIndicator') as cls:
            host.apply_status_indicator()
        cls.assert_not_called()
        self.assertIs(host.rec_indicator, existing)
        existing.hide.assert_not_called()

    def test_it_is_hidden_and_released_when_no_longer_wanted(self):
        self.set('misc.status_indicator', False)
        existing = mock.Mock()
        host = self.host(rec_indicator=existing)
        host.apply_status_indicator()
        existing.hide.assert_called_once_with()
        existing.deleteLater.assert_called_once_with()
        self.assertIsNone(host.rec_indicator)

    def test_nothing_happens_when_unwanted_and_absent(self):
        self.set('misc.status_indicator', False)
        host = self.host(rec_indicator=None)
        with mock.patch.object(main, 'RecIndicator') as cls:
            host.apply_status_indicator()
        cls.assert_not_called()
        self.assertIsNone(host.rec_indicator)

    def test_the_setting_is_read_as_a_truth_value(self):
        self.set('misc.status_indicator', None)
        existing = mock.Mock()
        host = self.host(rec_indicator=existing)
        host.apply_status_indicator()
        self.assertIsNone(host.rec_indicator)


# --------------------------------------------------------------------------------------------
# Settings applied
# --------------------------------------------------------------------------------------------

class SettingsAppliedSpec(Base):
    def make(self):
        host = self.host(key_listener=mock.Mock(), settings_window=mock.Mock())
        self.apply_indicator, self.reload = self.stub(host, 'apply_status_indicator',
                                                      'reload_backend')
        return host

    def test_a_live_change_of_an_unrelated_setting_does_nothing(self):
        host = self.make()
        host.on_settings_applied('live', ['misc.print_to_terminal'])
        host.key_listener.update_activation_keys.assert_not_called()
        self.apply_indicator.assert_not_called()
        self.reload.assert_not_called()

    def test_the_activation_key_is_re_read_and_shown(self):
        host = self.make()
        host.on_settings_applied('live', ['recording_options.activation_key'])
        host.key_listener.update_activation_keys.assert_called_once_with()
        host.settings_window.show_activation_keys.assert_called_once_with()

    def test_the_status_indicator_is_re_evaluated(self):
        host = self.make()
        host.on_settings_applied('live', ('misc.status_indicator',))
        self.apply_indicator.assert_called_once_with()

    def test_the_reload_level_rebuilds_the_engine(self):
        host = self.make()
        host.on_settings_applied('reload_backend', ['model_options.local.model'])
        self.reload.assert_called_once_with()

    def test_the_level_and_the_paths_act_independently(self):
        host = self.make()
        host.on_settings_applied('reload_backend', ['recording_options.activation_key',
                                                    'misc.status_indicator'])
        host.key_listener.update_activation_keys.assert_called_once_with()
        self.apply_indicator.assert_called_once_with()
        self.reload.assert_called_once_with()

    def test_the_restart_level_still_applies_the_live_settings_among_the_changed(self):
        host = self.make()
        host.on_settings_applied('restart', ['recording_options.activation_key', 'misc.x'])
        host.key_listener.update_activation_keys.assert_called_once_with()
        self.reload.assert_not_called()

    def test_paths_may_be_any_iterable_and_repeats_count_once(self):
        host = self.make()
        host.on_settings_applied('live', iter(['misc.status_indicator', 'misc.status_indicator']))
        self.apply_indicator.assert_called_once_with()

    def test_only_exact_paths_count(self):
        host = self.make()
        host.on_settings_applied('live', ['recording_options.activation_key_extra',
                                          'misc.status_indicator.x'])
        host.key_listener.update_activation_keys.assert_not_called()
        self.apply_indicator.assert_not_called()


# --------------------------------------------------------------------------------------------
# Rebuilding the engine in place
# --------------------------------------------------------------------------------------------

class ReloadDecisionSpec(Base):
    def test_an_idle_app_rebuilds_at_once(self):
        host = self.host(_backend_reloading=False, result_thread=None)
        rebuild = self.stub(host, 'rebuild_backend')
        host.reload_backend()
        rebuild.assert_called_once_with()
        self.assertEqual(self.console, [])

    def test_a_finished_thread_does_not_hold_it_back(self):
        thread = mock.Mock()
        thread.isRunning.return_value = False
        host = self.host(_backend_reloading=False, result_thread=thread)
        rebuild = self.stub(host, 'rebuild_backend')
        host.reload_backend()
        rebuild.assert_called_once_with()

    def test_a_running_recording_defers_the_rebuild_and_says_so_on_the_console(self):
        thread = mock.Mock()
        thread.isRunning.return_value = True
        host = self.host(_backend_reloading=False, result_thread=thread)
        rebuild = self.stub(host, 'rebuild_backend')
        host.reload_backend()
        rebuild.assert_not_called()
        self.assertIs(host._backend_reload_pending, True)
        self.assertEqual(len(self.console), 1)

    def test_a_rebuild_in_progress_defers_another_request(self):
        host = self.host(_backend_reloading=True, result_thread=None)
        rebuild = self.stub(host, 'rebuild_backend')
        host.reload_backend()
        rebuild.assert_not_called()
        self.assertIs(host._backend_reload_pending, True)

    def test_pending_request_is_honoured_by_reload_backend_if_pending(self):
        host = self.host(_backend_reload_pending=True)
        reload = self.stub(host, 'reload_backend')
        host.reload_backend_if_pending()
        reload.assert_called_once_with()

    def test_nothing_pending_means_nothing_happens(self):
        for attrs in ({'_backend_reload_pending': False}, {}):
            host = self.host(**attrs)
            reload = self.stub(host, 'reload_backend')
            host.reload_backend_if_pending()
            reload.assert_not_called()


class RebuildSpec(Base):
    def make(self, store=None, **attrs):
        host = self.host(local_model='OLD', _backend_reload_pending=True, **attrs)
        if store is not None:
            host.load_times = store
        self.show, self.run_off = self.stub(host, '_show_reloading', '_run_off_gui')
        return host

    def test_state_changes_and_the_job_is_handed_to_the_worker(self):
        host = self.make()
        with mock.patch.object(main.load_times, 'model_key', return_value='KEY') as key:
            host.rebuild_backend()
        self.assertIs(host._backend_reload_pending, False)
        self.assertIs(host._backend_reloading, True)
        self.assertIsNone(host.local_model)
        self.assertEqual(host._reload_key, 'KEY')
        key.assert_called_once_with(self.cm.config['model_options'])
        self.run_off.assert_called_once()
        job, done = self.run_off.call_args.args
        self.assertEqual(done, host._engine_rebuilt)
        with mock.patch.object(host, '_build_engine') as build:
            job()
        build.assert_called_once_with('OLD')

    def test_the_overlay_is_told_how_long_this_model_took_last_time(self):
        store = mock.Mock()
        store.get.return_value = 12.5
        host = self.make(store)
        with mock.patch.object(main.load_times, 'model_key', return_value='KEY'):
            host.rebuild_backend()
        store.get.assert_called_once_with('KEY')
        self.show.assert_called_once_with(True, 12.5)

    def test_without_a_store_the_overlay_gets_none(self):
        host = self.make()
        with mock.patch.object(main.load_times, 'model_key', return_value='KEY'):
            host.rebuild_backend()
        self.show.assert_called_once_with(True, None)

    def test_the_start_time_comes_from_the_clock(self):
        host = self.make()
        self.now = 41.0
        with mock.patch.object(main.load_times, 'model_key', return_value=None):
            host.rebuild_backend()
        self.assertEqual(host._reload_started, 41.0)

    def test_an_instance_clock_replaces_the_monotonic_clock(self):
        host = self.make(_clock=lambda: 7.0)
        with mock.patch.object(main.load_times, 'model_key', return_value=None):
            host.rebuild_backend()
        self.assertEqual(host._reload_started, 7.0)


class BuildEngineSpec(Base):
    def test_the_old_engine_is_closed_then_a_new_one_is_built(self):
        order = []
        old = mock.Mock()
        old.close.side_effect = lambda: order.append('close')
        self.set('model_options.use_api', False)
        with mock.patch.object(main, 'create_local_model',
                               side_effect=lambda: order.append('create') or 'NEW'):
            self.assertEqual(self.host()._build_engine(old), 'NEW')
        self.assertEqual(order, ['close', 'create'])

    def test_api_mode_builds_nothing_but_still_closes_the_old_engine(self):
        old = mock.Mock()
        self.set('model_options.use_api', True)
        with mock.patch.object(main, 'create_local_model') as create:
            self.assertIsNone(self.host()._build_engine(old))
        old.close.assert_called_once_with()
        create.assert_not_called()

    def test_an_old_engine_without_close_or_none_is_fine(self):
        self.set('model_options.use_api', False)
        with mock.patch.object(main, 'create_local_model', return_value='NEW'):
            for old in (None, object(), SimpleNamespace(close=None)):
                self.assertEqual(self.host()._build_engine(old), 'NEW')

    def test_errors_propagate_to_the_caller(self):
        self.set('model_options.use_api', False)
        with mock.patch.object(main, 'create_local_model', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.host()._build_engine(None)


class EngineRebuiltSpec(Base):
    def make(self, store=None, started=10.0, key='KEY'):
        host = self.host(_backend_reloading=True, local_model=None)
        host._reload_started = started
        host._reload_key = key
        if store is not None:
            host.load_times = store
        self.show, self.notify, self.attach, self.pending = self.stub(
            host, '_show_reloading', 'notify', 'attach_backend_notices', 'reload_backend_if_pending')
        return host

    def test_success_adopts_the_engine_and_announces_it(self):
        host = self.make()
        host._engine_rebuilt('NEW', None)
        self.assertIs(host._backend_reloading, False)
        self.show.assert_called_once_with(False)
        self.assertEqual(host.local_model, 'NEW')
        self.attach.assert_called_once_with()
        self.notify.assert_called_once_with(TITLE, main.ENGINE_RELOADED)
        self.pending.assert_called_once_with()

    def test_the_load_time_is_recorded_for_a_real_engine(self):
        store = mock.Mock()
        host = self.make(store, started=10.0)
        self.now = 14.5
        host._engine_rebuilt('NEW', None)
        store.record.assert_called_once_with('KEY', 4.5)

    def test_an_instance_clock_is_used_for_the_duration(self):
        store = mock.Mock()
        host = self.make(store, started=1.0)
        host._clock = lambda: 3.0
        host._engine_rebuilt('NEW', None)
        store.record.assert_called_once_with('KEY', 2.0)

    def test_nothing_is_recorded_for_api_mode_failure_or_missing_pieces(self):
        store = mock.Mock()
        host = self.make(store)
        host._engine_rebuilt(None, None)          # API mode: no engine
        host._engine_rebuilt('NEW', RuntimeError('x'))
        store.record.assert_not_called()
        host = self.make(None)
        host._engine_rebuilt('NEW', None)         # no store
        host = self.make(store)
        del host._reload_started
        host._engine_rebuilt('NEW', None)
        store.record.assert_not_called()

    def test_the_engine_is_adopted_before_its_notices_are_attached(self):
        host = self.make()
        seen = []
        self.attach.side_effect = lambda: seen.append(host.local_model)
        host._engine_rebuilt('NEW', None)
        self.assertEqual(seen, ['NEW'])

    def test_api_mode_success_leaves_no_engine_and_still_announces(self):
        host = self.make()
        host._engine_rebuilt(None, None)
        self.assertIsNone(host.local_model)
        self.notify.assert_called_once_with(TITLE, main.ENGINE_RELOADED)
        self.attach.assert_called_once_with()

    def test_failure_notifies_with_the_error_and_leaves_no_engine(self):
        host = self.make()
        host._engine_rebuilt(None, ValueError('bad model'))
        self.notify.assert_called_once_with(
            TITLE, 'The transcription engine could not be loaded: bad model')
        self.assertIsNone(host.local_model)       # [QUIRK] the old engine is gone, no new one
        self.attach.assert_not_called()
        self.show.assert_called_once_with(False)
        self.pending.assert_called_once_with()

    def test_a_deferred_request_is_retried_in_every_case(self):
        for model, error in (('NEW', None), (None, RuntimeError('x'))):
            host = self.make()
            host._engine_rebuilt(model, error)
            self.pending.assert_called_once_with()


class RunOffGuiSpec(Base):
    def test_work_runs_on_a_named_daemon_thread_and_done_on_the_calling_thread(self):
        host = self.host()
        seen = {}
        result = []

        def work():
            t = threading.current_thread()
            seen.update(name=t.name, daemon=t.daemon, ident=t.ident)
            return 'RESULT'

        host._run_off_gui(work, lambda r, e: result.append((r, e, threading.get_ident())))
        self.assertTrue(pump(lambda: result))
        self.assertEqual(result, [('RESULT', None, threading.get_ident())])
        self.assertEqual(seen['name'], 'engine-reload')
        self.assertTrue(seen['daemon'])
        self.assertNotEqual(seen['ident'], threading.get_ident())

    def test_an_exception_is_handed_to_done_instead_of_raised(self):
        host = self.host()
        result = []
        err = RuntimeError('boom')

        def work():
            raise err

        host._run_off_gui(work, lambda r, e: result.append((r, e)))
        self.assertTrue(pump(lambda: result))
        self.assertEqual(result, [(None, err)])

    def test_the_queued_connection_is_made_once_however_many_jobs_run(self):
        host = self.host()
        results = []
        for i in range(3):
            host._run_off_gui(lambda i=i: i, lambda r, e: results.append(r))
            self.assertTrue(pump(lambda n=i + 1: len(results) == n))
        self.assertEqual(results, [0, 1, 2])         # not 1, 3, 6: no duplicate connections
        self.assertIs(host._gui_job_connected, True)

    def test_run_gui_job_just_calls_the_job(self):
        calls = []
        self.host()._run_gui_job(lambda: calls.append(1))
        self.assertEqual(calls, [1])


# --------------------------------------------------------------------------------------------
# Facts for the window
# --------------------------------------------------------------------------------------------

class StatusFactsSpec(Base):
    def test_the_always_present_keys(self):
        host = self.host(local_model=None)
        facts = host.status_facts()
        # load_stage_text / load_percent: where the first load is (#51); None unless loading.
        # path_problems: the Status page's whisper.cpp file hint (0.2.1 #59)
        # last_api_timing: the network / queue / decode split of the last API take (#47)
        self.assertEqual(set(facts), {'activation_key', 'mode', 'model', 'model_missing', 'device',
                                      'last_transcription_s', 'last_audio_s',
                                      'last_output_tokens', 'last_api_timing', 'reloading',
                                      'load_stage_text', 'load_percent', 'first_load',
                                      'engine_failure', 'path_problems',
                                      'preview_problem'})       # #208
        self.assertEqual(facts['preview_problem'], '')          # the preview is off
        self.assertEqual((facts['load_stage_text'], facts['load_percent']), (None, None))
        self.assertIsNone(facts['engine_failure'])      # #62: only after a failed build

    def test_activation_key_and_mode(self):
        self.set('recording_options.activation_key', 'f13')
        host = self.host(local_model=None)
        with mock.patch('whisperwriter.app_info.mode_text', return_value='MODE') as mode:
            facts = host.status_facts()
        self.assertEqual((facts['activation_key'], facts['mode']), ('f13', 'MODE'))
        mode.assert_called_once_with({'model_options': self.cm.config['model_options']})

    def test_last_transcription_and_reloading_default_when_absent(self):
        facts = self.host(local_model=None).status_facts()
        self.assertIsNone(facts['last_transcription_s'])
        self.assertIs(facts['reloading'], False)
        facts = self.host(local_model=None, last_transcription_s=1.84,
                          _backend_reloading=1).status_facts()
        self.assertEqual(facts['last_transcription_s'], 1.84)
        self.assertIs(facts['reloading'], True)

    def test_api_mode_names_the_api_model_and_the_translated_api_device_text(self):
        self.set('model_options.use_api', True)
        self.set('model_options.api.model', 'whisper-1')
        model = mock.Mock(device_name='GPU')
        facts = self.host(local_model=model).status_facts()
        self.assertEqual(facts['model'], 'whisper-1')
        self.assertEqual(facts['device'], 'API (a remote server)')
        self.assertIs(facts['model_missing'], False)

    def test_whispercpp_shows_the_engines_own_model_file_and_device(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        model = mock.Mock(opts={'model_path': 'C:\\app\\models\\ggml-large-v3.bin'},
                          device_name='AMD Radeon RX 570')
        facts = self.host(local_model=model).status_facts()
        self.assertEqual(facts['model'], 'ggml-large-v3.bin')       # file name of either style
        self.assertEqual(facts['device'], 'AMD Radeon RX 570')
        self.assertIs(facts['model_missing'], False)

    def test_whispercpp_without_an_engine_asks_the_resolver_for_the_model_it_would_run(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        with mock.patch.object(main.models, 'configured_model_path', return_value='CONF') as conf, \
                mock.patch.object(main.models, 'resolve_model',
                                  return_value=SimpleNamespace(path='/m/ggml-small.bin')) as res:
            facts = self.host(local_model=None).status_facts()
        conf.assert_called_once_with(self.cm.config['model_options'])
        res.assert_called_once_with('CONF')
        self.assertEqual(facts['model'], 'ggml-small.bin')
        self.assertIsNone(facts['device'])          # whisper.cpp never shows a configured device

    def test_whispercpp_with_no_model_anywhere_is_flagged_missing(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        with mock.patch.object(main.models, 'resolve_model', return_value=SimpleNamespace(path=None)):
            facts = self.host(local_model=None).status_facts()
        self.assertIsNone(facts['model'])
        self.assertIs(facts['model_missing'], True)

    def test_an_engine_with_empty_options_falls_back_to_the_resolver(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        with mock.patch.object(main.models, 'resolve_model',
                               return_value=SimpleNamespace(path='/m/x.bin')):
            facts = self.host(local_model=mock.Mock(opts={'model_path': None})).status_facts()
        self.assertEqual(facts['model'], 'x.bin')

    def test_ctranslate2_shows_the_configured_path_or_model_name_and_device(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'ctranslate2')
        self.set('model_options.local.model', 'large-v3')
        self.set('model_options.local.model_path', None)
        self.set('model_options.local.device', 'cuda')
        facts = self.host(local_model=object()).status_facts()
        self.assertEqual((facts['model'], facts['device'], facts['model_missing']),
                         ('large-v3', 'cuda', False))
        self.set('model_options.local.model_path', '/models/some/dir/fw-large')
        self.assertEqual(self.host(local_model=object()).status_facts()['model'], 'fw-large')

    def test_the_engines_device_name_beats_the_configured_device(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'ctranslate2')
        self.set('model_options.local.device', 'cuda')
        facts = self.host(local_model=mock.Mock(device_name='RTX')).status_facts()
        self.assertEqual(facts['device'], 'RTX')

    def test_a_missing_local_model_attribute_counts_as_no_engine(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'ctranslate2')
        self.set('model_options.local.device', 'cpu')
        facts = self.host().status_facts()
        self.assertEqual(facts['device'], 'cpu')


class RuntimeFactsSpec(Base):
    def facts(self, model=None, controller=None, backend='unset', mode='MODE', **extra):
        listener = SimpleNamespace(active_backend=None if backend == 'unset' else backend)
        attrs = dict(local_model=model, key_listener=listener, **extra)
        if controller is not None:
            attrs['hotkey_controller'] = controller
        host = self.host(**attrs)
        with mock.patch('whisperwriter.sound_devices.list_input_devices', return_value=(['mic A', 'mic B'], 'mic A')), \
                mock.patch('whisperwriter.app_info.mode_text', return_value=mode) as mode_text:
            self.mode_text = mode_text
            return host.runtime_facts()

    def test_the_keys(self):
        facts = self.facts()
        self.assertEqual(set(facts), {'key_listener_backend', 'activation_keys', 'correction_hotkey',
                                      'input_devices', 'default_input', 'gpu', 'mode', 'windows_on',
                                      'shortcut'})

    def test_the_hotkeys_portal_is_named_with_its_reason(self):      # #49 step 8
        self.assertIsNone(self.facts()['shortcut'])
        for status, text in ((SimpleNamespace(state='bound', reason=None), 'bound'),
                             (SimpleNamespace(state='not_asked', reason='lost'), 'not_asked (lost)')):
            keys = SimpleNamespace(status=status)
            self.assertEqual(self.facts(shortcut_keys=keys)['shortcut'], text)

    def test_what_the_windows_run_on_comes_from_qts_platform(self):      # #236
        with mock.patch.dict(os.environ, {'XDG_SESSION_TYPE': 'wayland'}), \
                mock.patch.object(main.QApplication, 'platformName', return_value='xcb'):
            self.assertEqual(self.facts()['windows_on'], 'xwayland')

    def test_devices_come_from_the_sound_devices_module(self):
        facts = self.facts()
        self.assertEqual((facts['input_devices'], facts['default_input']), (['mic A', 'mic B'], 'mic A'))

    def test_backend_is_named_by_its_class(self):
        class Fancy:
            pass
        self.assertEqual(self.facts(backend=Fancy())['key_listener_backend'], 'Fancy')
        self.assertIsNone(self.facts(backend=None)['key_listener_backend'])

    def test_a_host_without_a_listener_attribute_is_fine(self):
        host = self.host(local_model=None)
        with mock.patch('whisperwriter.sound_devices.list_input_devices', return_value=([], None)):
            self.assertIsNone(host.runtime_facts()['key_listener_backend'])

    def test_activation_keys_are_the_configured_value(self):
        self.set('recording_options.activation_key', 'ctrl+shift+space')
        self.assertEqual(self.facts()['activation_keys'], 'ctrl+shift+space')

    def test_the_correction_hotkey_is_the_controllers_registered_spec(self):
        self.assertIsNone(self.facts()['correction_hotkey'])
        self.assertEqual(self.facts(controller=SimpleNamespace(registered='win+q'))['correction_hotkey'],
                         'win+q')

    def test_gpu_text(self):
        self.assertIsNone(self.facts(model=None)['gpu'])
        self.assertIsNone(self.facts(model=SimpleNamespace(device_name=None, vendor=None))['gpu'])
        self.assertEqual(self.facts(model=SimpleNamespace(device_name='RX 570', vendor='AMD'))['gpu'],
                         'RX 570 (vendor AMD)')
        self.assertEqual(self.facts(model=SimpleNamespace(device_name='RX 570', vendor=None))['gpu'],
                         'RX 570 (vendor ?)')
        self.assertEqual(self.facts(model=SimpleNamespace(device_name=None, vendor='AMD'))['gpu'],
                         '? (vendor AMD)')

    def test_mode_text_gets_the_model_options_wrapped_in_a_config_shape(self):
        self.assertEqual(self.facts()['mode'], 'MODE')
        self.mode_text.assert_called_once_with({'model_options': self.cm.config['model_options']})

    def test_empty_model_options_are_passed_through_unwrapped(self):
        self.cm.config['model_options'] = {}
        self.facts()
        self.mode_text.assert_called_once_with({})


class NoteStatusSpec(Base):
    def test_no_status_starts_a_stopwatch_any_more(self):
        # #26: the recorder times its own transcription (TranscriptionTimingSpec)
        host = self.host()
        for status in ('recording', 'transcribing', 'idle', 'error', ''):
            host.note_status(status)
        self.assertFalse(hasattr(host, '_transcribing_since'))
        self.assertFalse(hasattr(host, 'last_transcription_s'))


# --------------------------------------------------------------------------------------------
# Key capture and the correction hotkey (Windows)
# --------------------------------------------------------------------------------------------

class KeyCaptureSpec(Base):
    def attach(self, platform):
        window = mock.Mock()
        host = self.host(settings_window=window, key_listener='LISTENER')
        with mock.patch('whisperwriter.key_capture.ListenerCaptureSource') as source, \
                mock.patch.object(sys, 'platform', platform):
            host.attach_key_capture()
        return host, window, source

    def test_the_window_records_hotkeys_through_the_live_listener(self):
        host, window, source = self.attach('linux')
        source.assert_called_once_with('LISTENER', [], [])
        window.set_capture_source.assert_called_once_with(source.return_value)

    def test_on_windows_the_correction_hotkey_is_suspended_while_recording(self):
        host, window, source = self.attach('win32')
        source.assert_called_once_with('LISTENER', [host.suspend_correction_hotkey],
                                       [host.resume_correction_hotkey])

    def test_suspend_unregisters_and_remembers_the_registered_spec(self):
        hotkey = mock.Mock(registered='win+q')
        host = self.host(win_hotkey=hotkey)
        host.suspend_correction_hotkey()
        hotkey.unregister.assert_called_once_with()
        self.assertEqual(host._suspended_hotkey, 'win+q')

    def test_suspend_with_nothing_registered_does_not_unregister(self):
        hotkey = mock.Mock(registered=None)
        host = self.host(win_hotkey=hotkey)
        host.suspend_correction_hotkey()
        hotkey.unregister.assert_not_called()
        self.assertIsNone(host._suspended_hotkey)

    def test_suspend_without_a_hotkey_object_is_fine(self):
        host = self.host()
        host.suspend_correction_hotkey()
        self.assertIsNone(host._suspended_hotkey)

    def test_resume_registers_the_remembered_spec_on_the_application_and_forgets_it(self):
        hotkey = mock.Mock()
        host = self.host(win_hotkey=hotkey, app='APP', _suspended_hotkey='ctrl+alt+q')
        host.resume_correction_hotkey()
        hotkey.register.assert_called_once_with('APP', 'ctrl+alt+q')
        self.assertIsNone(host._suspended_hotkey)

    def test_resume_without_a_remembered_spec_registers_nothing(self):
        hotkey = mock.Mock()
        for attrs in ({'_suspended_hotkey': None}, {}):
            host = self.host(win_hotkey=hotkey, app='APP', **attrs)
            host.resume_correction_hotkey()
        hotkey.register.assert_not_called()

    def test_resume_without_a_hotkey_object_still_clears_the_memory(self):
        host = self.host(_suspended_hotkey='x')
        host.resume_correction_hotkey()
        self.assertIsNone(host._suspended_hotkey)


class CorrectionHotkeySpec(Base):
    def setup_hotkey(self, registered='win+q', as_configured=True, failures=(), header='HEADER'):
        host = self.host(app='APP', settings_window=mock.Mock(),
                         correction_popup=mock.Mock())
        controller = mock.Mock(failures=list(failures), registered=registered)
        controller.in_use_as_configured.return_value = as_configured
        controller.explain.return_value = (header, 'variant')
        notify = self.stub(host, 'notify')
        from whisperwriter import win_hotkey
        from whisperwriter.ui import correction_popup as popup_mod
        self.win_hotkey_cls = mock.Mock(return_value='WINHOTKEY')
        self.controller_cls = mock.Mock(return_value=controller)
        self.set_active = mock.Mock()
        with mock.patch.object(win_hotkey, 'WinHotkey', self.win_hotkey_cls), \
                mock.patch.object(win_hotkey, 'HotkeyController', self.controller_cls), \
                mock.patch.object(win_hotkey, 'display_hotkey', lambda spec: f'<{spec}>'), \
                mock.patch.object(popup_mod, 'set_active_hotkey', self.set_active):
            host.setup_correction_hotkey()
        return host, controller, notify

    def test_objects_are_built_and_the_configured_hotkey_applied(self):
        self.set('correction_popup.hotkey', 'win+x')
        host, controller, notify = self.setup_hotkey()
        self.win_hotkey_cls.assert_called_once_with(host.toggle_correction_popup)
        self.controller_cls.assert_called_once_with('WINHOTKEY', app='APP', parent=host)
        self.assertIs(host.win_hotkey, self.win_hotkey_cls.return_value)
        self.assertIs(host.hotkey_controller, controller)
        controller.apply.assert_called_once_with('win+x')
        host.settings_window.set_hotkey_controller.assert_called_once_with(controller)

    def test_changes_are_passed_to_the_popups_hotkey_table(self):
        host, controller, notify = self.setup_hotkey()
        slot = controller.changed.connect.call_args.args[0]
        controller.registered = 'ctrl+alt+q'
        slot()
        self.set_active.assert_called_once_with('ctrl+alt+q')

    def test_the_hotkey_as_configured_gives_no_notice(self):
        host, controller, notify = self.setup_hotkey()
        notify.assert_not_called()

    def test_a_fallback_hotkey_is_announced_with_the_explanation(self):
        host, controller, notify = self.setup_hotkey(registered='ctrl+alt+q', as_configured=False,
                                                     header='Win+Q belongs to Explorer')
        notify.assert_called_once_with(
            'Correction popup hotkey: <ctrl+alt+q>',
            'Win+Q belongs to Explorer. See why, or make it available, in '
            'Settings → Correction popup.')

    def test_no_hotkey_at_all_is_announced(self):
        host, controller, notify = self.setup_hotkey(registered=None, as_configured=False)
        notify.assert_called_once_with(
            'The correction popup has no hotkey',
            'No hotkey could be registered; open the correction popup from the tray icon menu.')

    def test_each_failure_is_printed_to_the_console(self):
        host, controller, notify = self.setup_hotkey(failures=[('win+q', 'taken by explorer'),
                                                               ('ctrl+alt+q', 'denied')])
        text = self.out.getvalue()
        self.assertEqual(text.count('\n'), 2)
        for needle in ('win+q', 'taken by explorer', 'ctrl+alt+q', 'denied'):
            self.assertIn(needle, text)


class ElevatedWindowWatchSpec(Base):
    """#159: watch_elevated_windows() looks at the window in front every POLL_MS on the GUI thread
    and announces through the app's notify()."""

    def test_a_watcher_on_the_real_system_is_polled_by_a_timer(self):
        from whisperwriter import elevated_window
        host = self.host()
        notify = self.stub(host, 'notify')
        with mock.patch.object(elevated_window, 'default_system', return_value='SYSTEM'):
            host.watch_elevated_windows()
        self.addCleanup(host.elevated_timer.stop)
        watcher = host.elevated_watcher
        self.assertEqual(watcher._system, 'SYSTEM')
        self.assertTrue(host.elevated_timer.isActive())
        self.assertEqual(host.elevated_timer.interval(), elevated_window.POLL_MS)
        with mock.patch.object(watcher, 'poll') as poll:
            host.elevated_timer.timeout.emit()
        poll.assert_called_once_with()
        watcher._notify('T', 'M')
        notify.assert_called_once_with('T', 'M')

    def test_a_failing_check_is_logged_and_the_timer_goes_on(self):
        from whisperwriter import elevated_window
        host = self.host()
        with mock.patch.object(elevated_window, 'default_system', return_value=None):
            host.watch_elevated_windows()
        self.addCleanup(host.elevated_timer.stop)
        with mock.patch.object(host.elevated_watcher, 'poll', side_effect=RuntimeError('boom')), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            host.elevated_timer.timeout.emit()
        self.assertIn('the elevated-window check failed', out.getvalue())
        self.assertTrue(host.elevated_timer.isActive())


# --------------------------------------------------------------------------------------------
# Updater, model download, engine notices
# --------------------------------------------------------------------------------------------

class UpdaterSpec(Base):
    def test_a_source_run_has_no_updater(self):
        host = self.host()
        with mock.patch.object(main.app_paths, 'is_frozen', return_value=False):
            host.setup_updater()
        self.assertIsNone(host.update_controller)
        self.assertFalse(hasattr(host, 'update_reason'))

    def test_a_frozen_build_gets_a_controller_for_the_configured_channel(self):
        from whisperwriter import update_ui
        from whisperwriter import updater
        self.set('updates.channel', 'beta')
        self.set('updates.auto_check', True)
        host = self.host()
        with mock.patch.object(main.app_paths, 'is_frozen', return_value=True), \
                mock.patch.object(updater, 'from_environment',
                                  return_value=('UPD', 'why')) as env, \
                mock.patch.object(update_ui, 'UpdateController') as cls:
            host.setup_updater()
        env.assert_called_once_with(channel='beta')
        # #77: the update releases everything (prepare_update_exit) and ends with hard_exit
        cls.assert_called_once_with(host.notify, host.exit_app, auto_check=True, upd='UPD',
                                    reason='why', parent=host, before_install=host.preserve_model,
                                    prepare_exit=host.prepare_update_exit,
                                    exit_now=updater.hard_exit,
                                    # #144: the page, the clickable notice, what it waits for
                                    show_page=host.open_updates_page, notify_click=host.notify,
                                    find_blockers=mock.ANY,
                                    hold_dictations=host.hold_dictations,       # #355
                                    installed=updater.load_build_info(main.app_paths.bundle_dir()).get('version'),
                                    install_dir=main.app_paths.install_dir(frozen=True))      # #130
        self.assertIs(host.update_controller, cls.return_value)
        self.assertEqual(host.update_reason, 'why')

    def test_prepare_update_exit_cleans_up_then_hides_the_tray_icon(self):
        host = self.host()
        # #250: the GUI thread's part, and the rest comes back for the updater's worker
        order = []

        def begin_cleanup():
            order.append('cleanup')
            return lambda: order.append('rest')
        host.begin_cleanup = begin_cleanup
        host.tray_icon = mock.Mock()
        host.tray_icon.hide.side_effect = lambda: order.append('hide')
        rest = host.prepare_update_exit()
        self.assertEqual(order, ['cleanup', 'hide'])
        rest()
        self.assertEqual(order[-1], 'rest')
        bare = self.host()
        bare.begin_cleanup = begin_cleanup
        if hasattr(bare, 'tray_icon'):
            del bare.tray_icon
        bare.prepare_update_exit()           # no tray icon: nothing to hide
        self.assertEqual(order[-1], 'cleanup')

    def test_auto_check_is_on_unless_explicitly_false(self):
        from whisperwriter import update_ui
        from whisperwriter import updater
        for value, expected in ((False, False), (True, True), (None, True)):
            self.set('updates.auto_check', value)
            host = self.host()
            with mock.patch.object(main.app_paths, 'is_frozen', return_value=True), \
                    mock.patch.object(updater, 'from_environment', return_value=(None, 'r')), \
                    mock.patch.object(update_ui, 'UpdateController') as cls:
                host.setup_updater()
            self.assertIs(cls.call_args.kwargs['auto_check'], expected, value)

    def test_preserve_model_copies_the_bundled_model_and_logs_to_the_console(self):
        with mock.patch.object(main.models, 'configured_model_path', return_value='CONF') as conf, \
                mock.patch.object(main.models, 'preserve_bundled_model') as keep:
            self.host().preserve_model()
        conf.assert_called_once_with(self.cm.config['model_options'])
        keep.assert_called_once_with('CONF', log=ConfigManager.console_print)

    def test_preserve_model_errors_propagate(self):
        with mock.patch.object(main.models, 'preserve_bundled_model', side_effect=OSError('x')):
            with self.assertRaises(OSError):
                self.host().preserve_model()


class ModelDownloadSpec(Base):
    def test_the_controller_gets_the_client_factory_uncalled(self):
        from whisperwriter import update_ui
        from whisperwriter import updater
        host = self.host()
        with mock.patch.object(update_ui, 'ModelController') as cls:
            host.setup_model_download()
        cls.assert_called_once_with(updater.client_from_environment, host.notify,
                                    host.on_model_installed, parent=host,
                                    queue=host.download_queue)      # #246
        self.assertIs(host.model_controller, cls.return_value)

    def test_an_installed_model_rebuilds_the_whispercpp_engine_when_it_is_the_one_in_use(self):
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'ggml-x.bin')
            with open(path, 'wb') as f:
                f.write(b'm')
            self.set('model_options.whispercpp.model_path', path)
            host = self.host()
            reload = self.stub(host, 'reload_backend')
            host.on_model_installed(path)
        reload.assert_called_once_with()

    def test_a_model_downloaded_while_another_is_configured_rebuilds_nothing(self):
        # 0.2.1 #65: it waits for the model list's 「使用」 and 套用
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'whispercpp')
        with tempfile.TemporaryDirectory() as tmp:
            configured, other = (os.path.join(tmp, n) for n in ('ggml-a.bin', 'ggml-b.bin'))
            for p in (configured, other):
                with open(p, 'wb') as f:
                    f.write(b'm')
            self.set('model_options.whispercpp.model_path', configured)
            host = self.host()
            reload = self.stub(host, 'reload_backend')
            host.on_model_installed(other)
        reload.assert_not_called()

    def test_api_mode_or_another_engine_leaves_the_file_alone(self):
        host = self.host()
        reload = self.stub(host, 'reload_backend')
        self.set('model_options.use_api', True)
        self.set('model_options.local.backend', 'whispercpp')
        host.on_model_installed('p')
        self.set('model_options.use_api', False)
        self.set('model_options.local.backend', 'ctranslate2')
        host.on_model_installed('p')
        reload.assert_not_called()


class BackendNoticeSpec(Base):
    def test_notices_are_routed_through_a_queued_signal_to_notify(self):
        model = mock.Mock()
        host = self.host(local_model=model)
        notify = self.stub(host, 'notify')
        host.attach_backend_notices()
        model.set_notifier.assert_called_once_with(host.backendNotice.emit)
        host.backendNotice.emit('T', 'M')
        APP.processEvents()
        notify.assert_called_once_with('T', 'M')

    def test_nothing_to_attach_without_a_notifier(self):
        for model in (None, object(), SimpleNamespace(set_notifier=None)):
            host = self.host(local_model=model)
            notify = self.stub(host, 'notify')
            host.attach_backend_notices()
            host.backendNotice.emit('T', 'M')
            APP.processEvents()
            notify.assert_not_called()
        host = self.host()           # not even a local_model attribute
        host.attach_backend_notices()

    def test_a_notice_is_shown_once_after_three_rebuilds(self):
        # #269: every rebuild added a connection, so this notice came four times (a quirk of the
        # original that the specification kept at first)
        engines = [mock.Mock(name=f'engine {n}') for n in range(4)]
        host = self.host(local_model=engines[0])
        notify, *_ = self.stub(host, 'notify', '_show_reloading', 'reload_backend_if_pending')
        host.attach_backend_notices()                       # the first engine, as _engine_loaded does
        for engine in engines[1:]:
            host._engine_rebuilt(engine, None)
        notify.reset_mock()                                 # each rebuild says that it is done
        # the engine in use speaks through what it was given itself
        engines[-1].set_notifier.assert_called_once()
        engines[-1].set_notifier.call_args.args[0]('T', 'M')
        APP.processEvents()
        notify.assert_called_once_with('T', 'M')


# --------------------------------------------------------------------------------------------
# Opening the log folder
# --------------------------------------------------------------------------------------------

class LogFolderSpec(Base):
    def test_the_folder_is_created_if_missing_and_opened(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, 'a', 'logs')
            host = self.host()
            notify = self.stub(host, 'notify')
            with mock.patch.object(main.app_paths, 'log_dir', return_value=target), \
                    mock.patch.object(main.QDesktopServices, 'openUrl', return_value=True) as opener:
                host.open_log_folder()
            self.assertTrue(os.path.isdir(target))
            opener.assert_called_once()
            self.assertEqual(opener.call_args.args[0].toLocalFile(), target)
            notify.assert_not_called()

    def test_an_existing_folder_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = self.host()
            notify = self.stub(host, 'notify')
            with mock.patch.object(main.app_paths, 'log_dir', return_value=tmp), \
                    mock.patch.object(main.QDesktopServices, 'openUrl', return_value=True):
                host.open_log_folder()
            notify.assert_not_called()

    def test_a_folder_that_cannot_be_created_is_a_notice_and_nothing_is_opened(self):
        host = self.host()
        notify = self.stub(host, 'notify')
        with mock.patch.object(main.app_paths, 'log_dir', return_value='/x/logs'), \
                mock.patch.object(main.os, 'makedirs', side_effect=OSError('read-only')), \
                mock.patch.object(main.QDesktopServices, 'openUrl') as opener:
            host.open_log_folder()
        opener.assert_not_called()
        notify.assert_called_once_with('Open log folder', 'Cannot create /x/logs: read-only')

    def test_a_desktop_that_refuses_to_open_it_is_a_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            host = self.host()
            notify = self.stub(host, 'notify')
            with mock.patch.object(main.app_paths, 'log_dir', return_value=tmp), \
                    mock.patch.object(main.QDesktopServices, 'openUrl', return_value=False):
                host.open_log_folder()
            notify.assert_called_once_with('Open log folder', f'Cannot open {tmp}')


# --------------------------------------------------------------------------------------------
# The correction popup's local socket
# --------------------------------------------------------------------------------------------

class FakeSock:
    def __init__(self, line=None, readable=True, available=0):
        self.line = line
        self.readable = readable
        self.available = available
        self.calls = []
        self.readyRead = mock_signal()
        self.disconnected = mock_signal()

    def canReadLine(self):
        return self.readable

    def bytesAvailable(self):
        return self.available

    def readLine(self):
        return self.line

    def abort(self):
        self.calls.append('abort')

    def write(self, data):
        self.calls.append(('write', bytes(data)))

    def disconnectFromServer(self):
        self.calls.append('disconnectFromServer')

    def deleteLater(self):
        self.calls.append('deleteLater')


class IpcRequestSpec(Base):
    def handle(self, line, **kw):
        host = self.host(correction_popup=mock.Mock())
        opened = self.stub(host, 'open_correction_popup')
        sock = FakeSock(line=line, **kw)
        host.on_ipc_ready(sock)
        return host, opened, sock

    def test_open(self):
        host, opened, sock = self.handle(b'open\n')
        opened.assert_called_once_with()
        host.correction_popup.toggle.assert_not_called()
        self.assertEqual(sock.calls, ['disconnectFromServer'])

    def test_toggle(self):
        host, opened, sock = self.handle(b'toggle\n')
        host.correction_popup.toggle.assert_called_once_with()
        opened.assert_not_called()
        self.assertEqual(sock.calls, ['disconnectFromServer'])

    def test_show_brings_the_window_up_and_answers_ok_before_disconnecting(self):
        # 0.2.1 single instance: a second launch asks the primary to come to the front and
        # takes the `ok` as proof the primary is alive (docs/single-instance-design.md §6.1).
        host = self.host(correction_popup=mock.Mock())
        shown, opened = self.stub(host, 'show_window', 'open_correction_popup')
        sock = FakeSock(line=b'show\n')
        host.on_ipc_ready(sock)
        shown.assert_called_once_with()
        opened.assert_not_called()
        host.correction_popup.toggle.assert_not_called()
        self.assertEqual(sock.calls, [('write', b'ok\n'), 'disconnectFromServer'])

    def test_show_answers_ok_first_so_a_window_that_fails_never_looks_like_a_hung_primary(self):
        # round 2, m4a: the answer means "this event loop is alive"; it must not depend on
        # the window coming up.
        host = self.host(correction_popup=mock.Mock())
        order = []
        sock = FakeSock(line=b'show\n')
        sock.write = lambda data: order.append(('write', bytes(data)))
        sock.disconnectFromServer = lambda: order.append('disconnect')

        def broken():
            order.append('show_window')
            raise RuntimeError('no screen')
        host.show_window = broken
        host.on_ipc_ready(sock)
        self.assertEqual(order, [('write', b'ok\n'), 'show_window', 'disconnect'])
        self.assertIn('no screen', self.out.getvalue())

    def test_surrounding_whitespace_and_crlf_are_ignored(self):
        for raw in (b'  open \r\n', b'open\r\n', b'\topen\n'):
            host, opened, sock = self.handle(raw)
            opened.assert_called_once_with()

    def test_anything_else_is_ignored_but_the_client_is_still_disconnected(self):
        for raw in (b'close\n', b'OPEN\n', b'\n', b'open now\n', b'\xff\xfe\n', b'SHOW\n'):
            host, opened, sock = self.handle(raw)
            opened.assert_not_called()
            host.correction_popup.toggle.assert_not_called()
            self.assertEqual(sock.calls, ['disconnectFromServer'], raw)

    def test_an_incomplete_line_waits(self):
        host, opened, sock = self.handle(b'open', readable=False, available=4)
        opened.assert_not_called()
        self.assertEqual(sock.calls, [])

    def test_a_client_that_sends_a_lot_without_a_newline_is_cut_off_after_64_bytes(self):
        host, opened, sock = self.handle(b'', readable=False, available=64)
        self.assertEqual(sock.calls, [])
        host, opened, sock = self.handle(b'', readable=False, available=65)
        self.assertEqual(sock.calls, ['abort'])
        opened.assert_not_called()


class IpcConnectionSpec(Base):
    class FakeTimer:
        made = []

        def __init__(self, parent):
            self.parent = parent
            self.single = None
            self.timeout = mock_signal()
            self.started = None
            self.made.append(self)

        def setSingleShot(self, value):
            self.single = value

        def start(self, ms):
            self.started = ms

    class FakeServer:
        def __init__(self, socks):
            self.socks = list(socks)

        def hasPendingConnections(self):
            return bool(self.socks)

        def nextPendingConnection(self):
            return self.socks.pop(0)

    def run_connection(self, socks):
        self.FakeTimer.made = []
        host = self.host(ipc_server=self.FakeServer(socks))
        ready = self.stub(host, 'on_ipc_ready')
        with mock.patch.object(main, 'QTimer', self.FakeTimer):
            host.on_ipc_connection()
        return host, ready

    def test_every_pending_client_gets_a_handler_a_cleanup_and_a_two_second_deadline(self):
        socks = [FakeSock(readable=False), FakeSock(readable=False)]
        host, ready = self.run_connection(socks)
        self.assertEqual(len(self.FakeTimer.made), 2)
        for sock, timer in zip(socks, self.FakeTimer.made):
            sock.readyRead.connect.assert_called_once()
            sock.disconnected.connect.assert_called_once_with(sock.deleteLater)
            self.assertIs(timer.parent, sock)
            self.assertIs(timer.single, True)
            self.assertEqual(timer.started, 2000)
            timer.timeout.connect.assert_called_once()
            self.assertNotIn('abort', sock.calls)
            timer.timeout.connect.call_args.args[0]()       # it fires
            self.assertEqual(sock.calls, ['abort'])
        ready.assert_not_called()

    def test_the_ready_slot_passes_its_own_socket(self):
        socks = [FakeSock(readable=False), FakeSock(readable=False)]
        host, ready = self.run_connection(socks)
        socks[0].readyRead.connect.call_args.args[0]()
        socks[1].readyRead.connect.call_args.args[0]()
        self.assertEqual([c.args[0] for c in ready.call_args_list], socks)

    def test_a_client_whose_line_has_already_arrived_is_handled_at_once(self):
        sock = FakeSock(readable=True)
        host, ready = self.run_connection([sock])
        ready.assert_called_once_with(sock)

    def test_no_pending_client_means_no_work(self):
        host, ready = self.run_connection([])
        self.assertEqual(self.FakeTimer.made, [])


class IpcServerSpec(Base):
    def make_server_class(self, listen_ok=True):
        log = self.log = []
        outer = self

        class Server:
            UserAccessOption = main.QLocalServer.UserAccessOption

            @staticmethod
            def removeServer(name):
                log.append(('removeServer', name))

            def __init__(self, parent):
                log.append(('Server', parent))
                self.newConnection = mock_signal()
                outer.server = self

            def setSocketOptions(self, options):
                log.append(('options', options))

            def listen(self, name):
                log.append(('listen', name))
                return listen_ok

            def errorString(self):
                return 'ERR-TEXT'

        return Server

    def test_stale_name_removed_then_user_only_server_listens(self):
        # Only the holder of the single-instance lock gets here (0.2.1; rc.8 pinned the
        # opposite as a [QUIRK]), so a socket file it finds is stale by construction.
        host = self.host()
        with mock.patch.object(main, 'ipc_name', return_value='the-name'), \
                mock.patch.object(main, 'QLocalServer', self.make_server_class()):
            host.start_ipc_server()
        self.assertEqual(self.log, [('removeServer', 'the-name'), ('Server', host),
                                    ('options', QLocalServer.UserAccessOption),
                                    ('listen', 'the-name')])
        self.server.newConnection.connect.assert_called_once_with(host.on_ipc_connection)
        self.assertIs(host.ipc_server, self.server)

    def test_a_guest_neither_removes_nor_takes_the_socket(self):
        # --replay runs next to the real app without the lock: it must not unlink the primary's
        # socket (the rc.8 quirk) nor answer its requests.
        host = self.host(guest=True)
        with mock.patch.object(main, 'ipc_name', return_value='the-name'), \
                mock.patch.object(main, 'QLocalServer', self.make_server_class()):
            host.start_ipc_server()
        self.assertEqual(self.log, [])
        self.assertIsNone(host.ipc_server)
        self.assertIn('the-name', self.out.getvalue())

    def test_an_absolute_socket_path_gets_its_private_directory_first(self):
        # 0.2.1 round 2: the socket is <passwd home>/.config/WhisperWriter/…sock, not a name
        # Qt would resolve under $TMPDIR; its directory may not exist yet on a first run.
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'new', 'dir', 'ww.sock')
            host = self.host(correction_popup=mock.Mock())
            with mock.patch.dict(os.environ, {'WHISPERWRITER_IPC_NAME': path}):
                host.start_ipc_server()
            try:
                self.assertTrue(host.ipc_server.isListening())
                self.assertEqual(host.ipc_server.fullServerName(), path)
                self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o077, 0)
            finally:
                host.ipc_server.close()

    def test_an_unwritable_socket_directory_is_reported_like_a_failed_listen(self):
        # Round 3, B2b: a read-only home must not stop the app; it runs without the socket.
        host = self.host(correction_popup=mock.Mock())
        with mock.patch.dict(os.environ, {'WHISPERWRITER_IPC_NAME': '/ro/home/.config/ww.sock'}), \
                mock.patch.object(main.os, 'makedirs',
                                  side_effect=PermissionError(13, 'Permission denied')):
            host.start_ipc_server()          # must not raise
        try:
            self.assertFalse(host.ipc_server.isListening())
            self.assertIn('/ro/home/.config', self.out.getvalue())
            self.assertIn('Permission denied', self.out.getvalue())
        finally:
            host.ipc_server.close()

    def test_a_failed_listen_lets_go_of_the_single_instance_lock(self):
        # Round 5 (code review, nit 3): a primary nobody can reach must not make every later
        # launch report "not responding" against a healthy app; the guard degrades to off.
        host = self.host()
        released = []
        with mock.patch.object(main, 'ipc_name', return_value='the-name'), \
                mock.patch.object(main, 'QLocalServer', self.make_server_class(listen_ok=False)), \
                mock.patch.object(main.single_instance, 'release', lambda: released.append(1)):
            host.start_ipc_server()
        self.assertEqual(released, [1])
        self.assertIn('guard is off', self.out.getvalue())

    def test_a_socket_directory_that_cannot_be_made_lets_go_of_the_lock_too(self):
        host = self.host(correction_popup=mock.Mock())
        released = []
        with mock.patch.dict(os.environ, {'WHISPERWRITER_IPC_NAME': '/ro/home/.config/ww.sock'}), \
                mock.patch.object(main.os, 'makedirs',
                                  side_effect=PermissionError(13, 'Permission denied')), \
                mock.patch.object(main.single_instance, 'release', lambda: released.append(1)):
            host.start_ipc_server()
        try:
            self.assertEqual(released, [1])
        finally:
            host.ipc_server.close()

    def test_a_listening_primary_keeps_its_lock(self):
        host = self.host()
        released = []
        with mock.patch.object(main, 'ipc_name', return_value='the-name'), \
                mock.patch.object(main, 'QLocalServer', self.make_server_class()), \
                mock.patch.object(main.single_instance, 'release', lambda: released.append(1)):
            host.start_ipc_server()
        self.assertEqual(released, [])

    def test_no_socket_name_keeps_the_lock_so_a_second_launch_is_told_it_cannot_wake(self):
        # The None name is the same for every launch of this user on this host, so the lock
        # stays: a second launch reports CANNOT_WAKE instead of becoming a second primary.
        host = self.host()
        released = []
        with mock.patch.object(main, 'ipc_name', return_value=None), \
                mock.patch.object(main.single_instance, 'release', lambda: released.append(1)):
            host.start_ipc_server()
        self.assertEqual(released, [])

    def test_no_passwd_entry_does_not_stop_the_socket(self):
        # Round 3, B2a: ipc_name() itself must not raise when pwd has no entry for the uid.
        host = self.host(correction_popup=mock.Mock())
        correction_ipc.reset_cache()
        self.addCleanup(correction_ipc.reset_cache)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch('pwd.getpwuid', side_effect=KeyError('uid not found')), \
                mock.patch.dict(os.environ, {'HOME': d}, clear=True), \
                mock.patch.object(correction_ipc, '_note', lambda m: None):
            host.start_ipc_server()
            try:
                self.assertTrue(host.ipc_server.isListening())
                self.assertTrue(host.ipc_server.fullServerName().startswith(d))
            finally:
                host.ipc_server.close()

    def test_no_socket_location_at_all_runs_without_the_socket(self):
        # ipc_name() is None when the uid has neither a passwd entry nor an absolute $HOME
        host = self.host(correction_popup=mock.Mock())
        with mock.patch.object(main, 'ipc_name', return_value=None), \
                mock.patch.object(main, 'QLocalServer', self.make_server_class()):
            host.start_ipc_server()
        self.assertIsNone(host.ipc_server)
        self.assertEqual(self.log, [])
        self.assertIn('no local socket', self.out.getvalue())

    def test_a_host_is_not_a_guest_by_default(self):
        self.assertFalse(self.host().guest)

    def test_end_to_end_a_second_launch_wakes_this_primary(self):
        name = f'wwspec-wake-{os.getpid()}'
        host = self.host(correction_popup=mock.Mock())
        shown = self.stub(host, 'show_window')
        with mock.patch.dict(os.environ, {'WHISPERWRITER_IPC_NAME': name}):
            host.start_ipc_server()
        # The second launch's request, sent without blocking so this one event loop serves
        # both ends (single_instance.Waker itself is tested against real processes in
        # tests/test_single_instance.py).
        client = QLocalSocket()
        received = b''
        try:
            client.connectToServer(name)
            self.assertTrue(client.waitForConnected(2000))
            client.write(single_instance.SHOW_REQUEST.encode('ascii') + b'\n')
            deadline = time.monotonic() + 5
            while single_instance.SHOW_ACK not in received and time.monotonic() < deadline:
                QTest.qWait(20)
                received += bytes(client.readAll())
        finally:
            client.abort()
            host.ipc_server.close()
        self.assertEqual(received, single_instance.SHOW_ACK)
        shown.assert_called_once_with()

    def test_a_failed_listen_is_reported_on_the_console_and_does_not_raise(self):
        host = self.host()
        with mock.patch.object(main, 'ipc_name', return_value='the-name'), \
                mock.patch.object(main, 'QLocalServer', self.make_server_class(listen_ok=False)):
            host.start_ipc_server()
        text = self.out.getvalue()
        self.assertIn('the-name', text)
        self.assertIn('ERR-TEXT', text)

    def test_end_to_end_a_client_can_open_and_toggle_and_a_stale_socket_file_is_replaced(self):
        name = f'wwspec-main-{os.getpid()}'
        # a crashed earlier run leaves its socket file behind
        probe = QLocalServer()
        self.assertTrue(probe.listen(name))
        path = probe.fullServerName()
        probe.close()
        stale = socket.socket(socket.AF_UNIX)
        stale.bind(path)
        stale.close()
        self.assertTrue(os.path.exists(path))
        host = self.host(correction_popup=mock.Mock())
        opened = self.stub(host, 'open_correction_popup')
        with mock.patch.dict(os.environ, {'WHISPERWRITER_IPC_NAME': name}):
            host.start_ipc_server()
        self.assertTrue(host.ipc_server.isListening())

        def send(payload):
            client = QLocalSocket()
            client.connectToServer(name)
            self.assertTrue(client.waitForConnected(2000))
            client.write(payload)
            client.waitForBytesWritten(2000)
            # The server hangs up after every line it has read, understood or not: the hang-up
            # is the proof that the payload was handled (not a hope that 150 ms was enough).
            assert_within(self, lambda: client.state() == QLocalSocket.UnconnectedState,
                          f'the server to read {payload!r} and hang up')
            client.abort()

        try:
            send(b'open\n')
            opened.assert_called_once_with()
            send(b'toggle\n')
            host.correction_popup.toggle.assert_called_once_with()
            send(b'nonsense\n')
            self.assertEqual(opened.call_count, 1)
            mode = os.stat(host.ipc_server.fullServerName()).st_mode & 0o777
            self.assertEqual(mode & 0o077, 0, oct(mode))     # reachable by this user only
        finally:
            host.ipc_server.close()


# --------------------------------------------------------------------------------------------
# Correction popup helpers
# --------------------------------------------------------------------------------------------

class CorrectionHelpersSpec(Base):
    def test_open_correction_popup_passes_the_target_window(self):
        host = self.host(correction_popup=mock.Mock())
        host.open_correction_popup('0x1')
        host.correction_popup.open_popup.assert_called_once_with('0x1')
        host.correction_popup.reset_mock()
        host.open_correction_popup()
        host.correction_popup.open_popup.assert_called_once_with(None)

    def test_from_the_tray_the_last_dictation_target_is_used(self):
        host = self.host(input_simulator=SimpleNamespace(target_window_id='0xABC'))
        opened = self.stub(host, 'open_correction_popup')
        host.open_correction_popup_from_tray()
        opened.assert_called_once_with('0xABC')

    def test_paste_correction_delegates_with_the_popups_submission_and_the_trailing_space_setting(self):
        self.set('post_processing.add_trailing_space', False)
        popup = mock.Mock(submission='SUB')
        sim = SimpleNamespace(waits_for_the_clipboard=lambda: False)       # everywhere but on Windows
        host = self.host(input_simulator=sim, correction_popup=popup)
        with mock.patch.object(main, 'paste_correction') as paste:
            host.paste_correction('fixed text', 'TARGET')
        paste.assert_called_once_with(sim, 'fixed text', 'TARGET', 'SUB', False,
                                      mock.ANY, mock.ANY)
        with mock.patch.object(type(host), 'announce_paste') as told:
            paste.call_args.args[5]('replaced', 'MESSAGE')
        told.assert_called_once_with('replaced', 'MESSAGE')
        # #84: a refused replace goes to error_log as a paste-stage event
        error = ValueError('why')
        with mock.patch.object(main.error_log, 'report') as report:
            paste.call_args.args[6](error)
        report.assert_called_once_with(error, stage='replace')

    def test_paste_correction_is_the_typing_workers_job_where_a_paste_waits_for_the_clipboard(self):
        self.set('post_processing.add_trailing_space', True)
        sim, typist = SimpleNamespace(waits_for_the_clipboard=lambda: True), mock.Mock()
        host = self.host(input_simulator=sim, correction_popup=mock.Mock(submission='SUB'), typist=typist)
        with mock.patch.object(main, 'paste_correction') as paste:
            host.paste_correction('fixed text', 'TARGET')
            paste.assert_not_called()
            work, *arguments = typist.submit.call_args.args
            work(*arguments)
        paste.assert_called_once_with(sim, 'fixed text', 'TARGET', 'SUB', True, mock.ANY, mock.ANY)

    def announce(self, kind, indicator=True):
        host = self.host(tray_icon=mock.Mock(), rec_indicator=mock.Mock() if indicator else None)
        host.announce_paste(kind, 'MESSAGE')
        return host

    def test_replaced_paste_is_green_with_arrows(self):
        host = self.announce('replaced')
        host.rec_indicator.show_notice.assert_called_once_with(
            'MESSAGE', tokens.GREEN, icon='arrows-clockwise')

    def test_every_other_kind_is_orange_with_a_copy_icon(self):
        for kind in ('pasted', 'anything'):
            host = self.announce(kind)
            host.rec_indicator.show_notice.assert_called_once_with(
                'MESSAGE', tokens.ORANGE, icon='copy')

    def test_the_message_always_reaches_the_console_and_the_tray_tooltip(self):
        for indicator in (True, False):
            self.console.clear()
            host = self.announce('replaced', indicator=indicator)
            self.assertEqual(self.console, ['MESSAGE'])
            host.tray_icon.setToolTip.assert_called_once_with('WhisperNib — MESSAGE')


# --------------------------------------------------------------------------------------------
# Tray delegation
# --------------------------------------------------------------------------------------------

class TraySpec(Base):
    def create(self, controller):
        host = self.host(app='APP')
        if controller != 'absent':
            host.update_controller = controller
        with mock.patch.object(main, 'Tray') as cls, \
                mock.patch.object(main.app_paths, 'log_dir', return_value='/the/logs'):
            host.create_tray_icon()
        return host, cls

    def test_the_tray_is_built_from_the_applications_actions(self):
        host, cls = self.create(None)
        cls.assert_called_once()
        self.assertEqual(cls.call_args.args, ('APP',))
        kw = cls.call_args.kwargs
        self.assertEqual(kw['on_open_window'], host.show_window)
        self.assertEqual(kw['on_correct'], host.open_correction_popup_from_tray)
        self.assertEqual(kw['on_open_logs'], host.open_log_folder)
        self.assertEqual(kw['on_exit'], host.exit_app)
        self.assertEqual(kw['log_dir_text'], '/the/logs')
        # two additions to the rc.5 menu: #14 (plan Task 11) the 「逐字稿」 item, #376 the one that stops the
        # recording of a window's sound, there only while one runs
        self.assertEqual(kw['on_transcripts'], host.open_transcripts_page)
        host.program_recording = mock.Mock()
        kw['on_stop_recording']()
        host.program_recording.stop.assert_called_once_with()
        self.assertEqual(set(kw), {'on_open_window', 'on_correct', 'on_open_logs', 'on_exit', 'add_update_actions',
                                   'log_dir_text', 'on_transcripts', 'on_stop_recording'})

    def test_the_attributes_other_code_reads_are_kept_and_the_tray_is_shown(self):
        host, cls = self.create(None)
        self.assertIs(host.tray, cls.return_value)
        self.assertIs(host.tray_icon, cls.return_value.icon)
        self.assertIs(host.tray_icons, cls.return_value.icons)
        cls.return_value.show.assert_called_once_with()

    def test_no_update_controller_means_no_update_actions(self):
        for controller in (None, 'absent'):
            host, cls = self.create(controller)
            self.assertIsNone(cls.call_args.kwargs['add_update_actions'])

    def test_an_update_controller_adds_its_actions_to_the_menu_with_the_application(self):
        controller = mock.Mock()
        host, cls = self.create(controller)
        adder = cls.call_args.kwargs['add_update_actions']
        adder('MENU')
        controller.add_actions.assert_called_once_with('MENU', 'APP')

    def test_status_updates_go_to_the_tray(self):
        tray = mock.Mock()
        host = self.host(tray=tray)
        host.update_tray_status('recording')
        tray.set_status.assert_called_once_with('recording')


# --------------------------------------------------------------------------------------------
# Shutdown and restart
# --------------------------------------------------------------------------------------------

class CleanupSpec(Base):
    def make(self, **missing):
        order = []
        parts = {}
        for name in ('ipc_server', 'win_hotkey', 'key_listener', 'resource_sampler', 'typist',
                     'input_simulator', 'local_model'):
            m = mock.MagicMock(name=name)
            closer = {'ipc_server': 'close', 'win_hotkey': 'unregister', 'key_listener': 'stop',
                      'resource_sampler': 'close', 'typist': 'close', 'input_simulator': 'cleanup',
                      'local_model': 'close'}[name]
            getattr(m, closer).side_effect = lambda n=name: order.append(n)
            parts[name] = m
        host = self.host(**{k: v for k, v in parts.items() if k not in missing})
        return host, order, parts

    def test_everything_is_released_in_this_order(self):
        host, order, _ = self.make()
        host.cleanup()
        self.assertEqual(order, ['ipc_server', 'win_hotkey', 'key_listener', 'resource_sampler',
                                 'typist', 'input_simulator', 'local_model'])

    def test_the_engine_and_the_lock_are_left_to_the_function_it_returns(self):
        # #250: closing whisper-server takes seconds; the updater does it on its worker
        host, order, _ = self.make()
        host._arriving_engine = mock.Mock()
        host._arriving_engine.close.side_effect = lambda: order.append('arriving')
        with mock.patch.object(main.single_instance, 'release',
                               lambda: order.append('instance_lock')):
            finish = host.begin_cleanup()
            self.assertEqual(order[-1], 'input_simulator')
            self.assertTrue(host._shutting_down)
            finish()
        self.assertEqual(order[-3:], ['arriving', 'local_model', 'instance_lock'])

    def test_optional_parts_may_be_absent_or_none(self):
        host, order, _ = self.make(ipc_server=1, win_hotkey=1, resource_sampler=1, typist=1,
                                   local_model=1)
        host.cleanup()
        self.assertEqual(order, ['key_listener', 'input_simulator'])
        host, order, parts = self.make()
        host.ipc_server = host.win_hotkey = host.resource_sampler = host.typist = None
        host.local_model = None
        host.cleanup()
        self.assertEqual(order, ['key_listener', 'input_simulator'])

    def test_an_engine_without_a_close_method_is_skipped(self):
        host, order, _ = self.make()
        host.local_model = object()
        host.cleanup()
        self.assertEqual(order[-1], 'input_simulator')

    def test_the_listener_and_the_simulator_are_mandatory_attributes(self):
        host, order, _ = self.make(key_listener=1)
        with self.assertRaises(AttributeError):
            host.cleanup()

    def test_the_single_instance_lock_is_released_last(self):
        # After everything that holds the socket, the hotkey and whisper-server is gone, so a
        # restarted or updated process can become the primary at once (0.2.1).
        host, order, _ = self.make()
        with mock.patch.object(main.single_instance, 'release',
                               lambda: order.append('instance_lock')):
            host.cleanup()
        self.assertEqual(order[-2:], ['local_model', 'instance_lock'])

    def test_an_active_recording_thread_is_not_stopped_by_cleanup(self):
        thread = mock.Mock()
        host, order, _ = self.make()
        host.result_thread = thread
        host.cleanup()
        self.assertEqual(thread.method_calls, [])


class ExitAndRestartSpec(Base):
    def test_exit_cleans_up_then_quits(self):
        order = []
        host = self.host()
        host.cleanup = lambda: order.append('cleanup')
        with mock.patch.object(main.QApplication, 'quit', lambda: order.append('quit')):
            host.exit_app()
        self.assertEqual(order, ['cleanup', 'quit'])

    def ending(self, call, confirmed=True, saved=True):
        """What the log says when `call(host)` ends the program, and what it says before the clean-up."""
        host, out = self.host(), io.StringIO()
        before = []
        host._confirm_transcripts_exit = lambda: confirmed
        host._confirm_unsaved_exit = lambda _go_on: saved
        host.cleanup = lambda: before.append(out.getvalue())
        host.begin_cleanup = lambda: before.append(out.getvalue()) or (lambda: None)
        with contextlib.redirect_stdout(out), mock.patch.object(main.QApplication, 'quit'), \
                mock.patch.object(main.QProcess, 'startDetached'), \
                mock.patch.object(main.time, 'strftime', lambda _format: '2026-12-25 16:00:00'):
            call(host)
        self.assertEqual(before[:1], [out.getvalue()] if confirmed and saved else [])
        return out.getvalue()

    def test_the_log_says_why_and_when_before_the_clean_up(self):
        # #362: a program that was gone left nothing but "tray: activated (Context)"
        for call, why in ((lambda host: host.exit_app(), 'Exit was chosen in the tray menu'),
                          (lambda host: host.exit_app('the replay has finished'), 'the replay has finished'),
                          (lambda host: host.restart_app(), 'a restart was chosen'),
                          (lambda host: host.prepare_update_exit(), 'an update is being installed')):
            with self.subTest(why):
                self.assertEqual(self.ending(call), f'Ending at 2026-12-25 16:00:00: {why}\n')

    def test_an_update_that_ends_through_exit_app_is_still_an_update(self):
        def call(host):
            host.prepare_update_exit()
            host.exit_app()
        self.assertEqual(self.ending(call), 'Ending at 2026-12-25 16:00:00: an update is being installed\n')

    def test_an_exit_that_was_taken_back_says_nothing(self):
        for call in (lambda host: host.exit_app(), lambda host: host.restart_app()):
            self.assertEqual(self.ending(call, confirmed=False), '')
            self.assertEqual(self.ending(call, saved=False), '')       # #351: a transcript is not saved

    def test_a_log_that_cannot_be_written_does_not_keep_the_program(self):
        host = self.host()
        host.cleanup = mock.Mock()
        with mock.patch.object(sys, 'stdout', mock.Mock(write=mock.Mock(side_effect=OSError(28, 'full')))), \
                mock.patch.object(main.QApplication, 'quit') as leave:
            host.exit_app()
        host.cleanup.assert_called_once_with()
        leave.assert_called_once_with()

    def restart(self, frozen):
        order = []
        host = self.host()
        host.cleanup = lambda: order.append('cleanup')
        with mock.patch.object(main.QApplication, 'quit', lambda: order.append('quit')), \
                mock.patch.object(main.QProcess, 'startDetached',
                                  lambda exe, args, *folder: order.append(('start', exe, args, *folder))), \
                mock.patch.object(sys, 'argv', ['/app/src/whisperwriter/main.py', '--flag']), \
                mock.patch.object(sys, 'executable', '/usr/bin/python-x'), \
                mock.patch.object(sys, 'frozen', frozen, create=True):
            host.restart_app()
        return order

    def test_restart_cleans_up_quits_then_starts_the_next_process(self):
        # #18: from source the package is started again with -m; main.py's own path (argv[0])
        # cannot run as a script, since it imports the whisperwriter package
        order = self.restart(frozen=False)
        self.assertEqual(order, ['cleanup', 'quit',
                                 ('start', '/usr/bin/python-x', ['-m', 'whisperwriter', '--flag'])])

    def test_a_frozen_executable_is_started_without_its_own_path_as_a_script(self):
        order = self.restart(frozen=True)
        self.assertEqual(order[-1], ('start', '/usr/bin/python-x', ['--flag']))

    @unittest.skipUnless(sys.platform == 'linux', 'AppImages exist on Linux only')
    def test_an_appimage_is_restarted_through_its_file(self):
        # #33: sys.executable is on the image's own mount, which ends with this process
        with mock.patch.dict(os.environ, {'APPIMAGE': __file__, 'APPDIR': '/usr/bin',
                                          'HOME': '/home/u'}):
            order = self.restart(frozen=True)
            source = self.restart(frozen=False)
        self.assertEqual(order[-1], ('start', __file__, ['--flag'], '/home/u'))
        # a source install started from a terminal that is an AppImage is not one itself
        self.assertEqual(source[-1][1], '/usr/bin/python-x')

    def test_run_enters_the_event_loop_and_exits_with_its_code(self):
        app = mock.Mock()
        app.exec.return_value = 5
        host = self.host(app=app)
        with mock.patch.object(main.signal_wakeup, 'install') as install:
            with self.assertRaises(SystemExit) as caught:
                host.run()
        self.assertEqual(caught.exception.code, 5)
        app.exec.assert_called_once_with()
        # #180: signals wake the loop; #282: the end that SIGTERM asks for has a limit
        install.assert_called_once_with(app, on_signal=main.sigterm.limit)

    def test_run_makes_signals_wake_the_loop_before_entering_it(self):
        order = []
        app = mock.Mock()
        app.exec.side_effect = lambda: order.append('exec') or 0
        host = self.host(app=app)
        with mock.patch.object(main.signal_wakeup, 'install',
                               lambda parent, on_signal: order.append(('wakeup', parent))):
            with self.assertRaises(SystemExit):
                host.run()
        self.assertEqual(order, [('wakeup', app), 'exec'])

    def test_run_tells_a_second_launch_it_is_ready_from_the_event_loops_first_turn(self):
        # #137: "ready" is set by a zero timer, so it is not set until the loop runs, and
        # never before app.exec() is entered
        order = []
        app = mock.Mock()
        app.exec.side_effect = lambda: order.append('exec') or 0
        host = self.host(app=app)
        with mock.patch.object(main, 'QTimer') as timer, \
                mock.patch.object(main.signal_wakeup, 'install', lambda parent, on_signal: None):
            timer.singleShot.side_effect = lambda ms, fn: order.append(('timer', ms, fn))
            with self.assertRaises(SystemExit):
                host.run()
        self.assertEqual(order, [('timer', 0, single_instance.mark_ready), 'exec'])


# --------------------------------------------------------------------------------------------
# Activation key handling
# --------------------------------------------------------------------------------------------

class ActivationSpec(Base):
    def make(self, mode='press_to_toggle', thread=None, model='MODEL', **attrs):
        self.set('recording_options.recording_mode', mode)
        host = self.host(_last_activation=float('-inf'), local_model=model, result_thread=thread,
                         input_simulator=mock.Mock(), **attrs)
        self.notify = self.stub(host, 'notify')
        self.start = self.stub(host, 'start_result_thread')
        return host

    def running_thread(self):
        thread = mock.Mock()
        thread.isRunning.return_value = True
        return thread

    # -- grace window -----------------------------------------------------------------------
    def test_the_first_activation_starts_a_recording(self):
        host = self.make()
        host.on_activation()
        self.start.assert_called_once_with()

    def test_a_repeat_inside_the_grace_window_is_ignored_and_logged(self):
        host = self.make()
        host.on_activation()
        self.now += main.ACTIVATION_GRACE_S / 2
        host.on_activation()
        self.start.assert_called_once_with()
        self.assertEqual(len(self.console), 1)

    def test_after_the_grace_window_it_counts_again(self):
        host = self.make()
        host.on_activation()
        self.now += main.ACTIVATION_GRACE_S + 0.01
        host.on_activation()
        self.assertEqual(self.start.call_count, 2)

    def test_a_press_exactly_one_grace_period_later_counts(self):
        host = self.make()
        host.on_activation()
        self.now += main.ACTIVATION_GRACE_S          # exactly the grace: no longer "inside"
        host.on_activation()
        self.assertEqual(self.start.call_count, 2)

    def test_an_ignored_bounce_does_not_extend_the_window(self):
        host = self.make()
        host.on_activation()
        self.now += 0.4
        host.on_activation()                          # ignored, at t+0.4
        self.now += 0.2                               # t+0.6: past the grace of the ACCEPTED one
        host.on_activation()
        self.assertEqual(self.start.call_count, 2)

    def test_the_accepted_time_is_stored(self):
        host = self.make()
        self.now = 321.0
        host.on_activation()
        self.assertEqual(host._last_activation, 321.0)

    def test_a_toggle_repeat_inside_the_minimum_length_does_not_stop_the_take(self):
        # min_duration 1000 ms stretches the window to 1 s in press_to_toggle: the take goes on.
        self.set('recording_options.min_duration', 1000)
        host = self.make(mode='press_to_toggle')
        host.on_activation()                          # starts the take (the stub starts no thread)
        thread = self.running_thread()
        host.result_thread = thread
        self.now += 0.8
        host.on_activation()
        thread.stop_recording.assert_not_called()
        self.now += 0.3                               # t+1.1: past the one-second window
        host.on_activation()
        thread.stop_recording.assert_called_once_with()

    def test_hold_to_record_keeps_the_half_second_window_whatever_the_minimum(self):
        self.set('recording_options.min_duration', 1000)
        host = self.make(mode='hold_to_record')
        host.on_activation()
        self.now += 0.8
        host.on_activation()
        self.assertEqual(self.start.call_count, 2)

    # -- refusals ---------------------------------------------------------------------------
    def test_while_the_first_engine_loads_a_notice_replaces_the_recording(self):
        # #50: the AttributeError of 0.2.0 (on_activation before `local_model` existed) is gone
        # with local_model = None from the start; this is the press that used to hit it.
        indicator = mock.Mock(name='indicator')
        host = self.make(model=None, _engine_loading=True, rec_indicator=indicator)
        with mock.patch.object(main.models, 'model_missing') as missing:
            host.on_activation()
        self.start.assert_not_called()
        missing.assert_not_called()
        host.input_simulator.remember_target_window.assert_not_called()
        self.notify.assert_called_once_with(TITLE, 'The model is loading; please wait.')
        indicator.show_notice.assert_called_once_with(
            'The model is loading; please wait.', main.theme.ORANGE, icon='dots-three-circle')
        self.assertEqual(host._last_activation, self.now)     # it still opens a grace window

    def test_the_loading_notice_goes_through_the_gui_thread_when_pressed_on_the_listener_thread(self):
        host = self.make(model=None, _engine_loading=True, rec_indicator=None)
        host._connect_gui_jobs()        # initialize_components does this on the GUI thread
        seen = []
        self.notify.side_effect = lambda *a: seen.append(threading.current_thread())
        worker = threading.Thread(target=host.on_activation)
        worker.start()
        worker.join(5)
        self.assertTrue(pump(lambda: seen))
        self.assertEqual(seen, [threading.main_thread()])
        self.start.assert_not_called()

    def test_the_loading_notice_without_a_rec_label_is_only_a_tray_notice(self):
        host = self.make(model=None, _engine_loading=True, rec_indicator=None)
        host.on_activation()
        self.notify.assert_called_once_with(TITLE, 'The model is loading; please wait.')

    def test_loading_precedes_the_rebuild_and_running_recording_checks(self):
        thread = self.running_thread()
        host = self.make(thread=thread, model=None, _engine_loading=True, _backend_reloading=True,
                         rec_indicator=None)
        host.on_activation()
        thread.stop_recording.assert_not_called()
        self.notify.assert_called_once_with(TITLE, 'The model is loading; please wait.')

    def test_after_a_failed_engine_build_the_failure_is_shown_instead_of_recording(self):
        # Ruling (code review round 2): recording with no engine after a failed load made the
        # recorder build engines of its own; the press now repeats why there is none.
        host = self.make(model=None, _engine_error=RuntimeError('no GPU'))
        with mock.patch.object(main.models, 'model_missing', return_value=False):
            host.on_activation()
        self.start.assert_not_called()
        host.input_simulator.remember_target_window.assert_not_called()
        self.notify.assert_called_once_with(
            TITLE, 'The transcription engine could not be loaded: no GPU')

    def test_the_failure_notice_from_the_listener_thread_is_shown_on_the_gui_thread(self):
        host = self.make(model=None, _engine_error=RuntimeError('no GPU'))
        host._connect_gui_jobs()
        seen = []
        self.notify.side_effect = lambda *a: seen.append(threading.current_thread())
        worker = threading.Thread(target=host.on_activation)
        worker.start()
        worker.join(5)
        self.assertTrue(pump(lambda: seen))
        self.assertEqual(seen, [threading.main_thread()])

    def test_during_an_engine_rebuild_a_notice_replaces_the_recording(self):
        host = self.make(_backend_reloading=True)
        host.on_activation()
        self.start.assert_not_called()
        self.notify.assert_called_once_with(
            TITLE, 'The transcription engine is reloading; try again in a moment.')
        host.input_simulator.remember_target_window.assert_not_called()

    def test_the_rebuild_notice_still_starts_the_grace_window(self):
        host = self.make(_backend_reloading=True)
        host.on_activation()
        self.assertEqual(host._last_activation, self.now)

    def test_a_running_recording_is_not_stopped_while_an_engine_is_rebuilding(self):
        thread = self.running_thread()
        host = self.make(thread=thread, _backend_reloading=True)
        host.on_activation()
        thread.stop_recording.assert_not_called()

    def test_no_engine_and_no_model_file_gives_the_download_notice(self):
        host = self.make(model=None)
        with mock.patch.object(main.models, 'model_missing', return_value=True) as missing, \
                mock.patch.object(main.models, 'no_model_notice', return_value='GET A MODEL'):
            host.on_activation()
        missing.assert_called_once_with(self.cm.config['model_options'])
        self.notify.assert_called_once_with(TITLE, 'GET A MODEL')
        self.start.assert_not_called()

    def test_no_engine_but_a_model_that_is_not_missing_still_records(self):
        host = self.make(model=None)
        with mock.patch.object(main.models, 'model_missing', return_value=False):
            host.on_activation()
        self.start.assert_called_once_with()

    def test_with_an_engine_the_model_file_is_not_even_checked(self):
        host = self.make(model='MODEL')
        with mock.patch.object(main.models, 'model_missing') as missing:
            host.on_activation()
        missing.assert_not_called()

    def test_api_mode_has_no_engine_and_records(self):
        self.set('model_options.use_api', True)
        host = self.make(model=None)
        host.on_activation()
        self.start.assert_called_once_with()

    # -- a recording is running -------------------------------------------------------------
    def test_press_to_toggle_stops_the_running_recording(self):
        thread = self.running_thread()
        host = self.make('press_to_toggle', thread=thread)
        host.on_activation()
        thread.stop_recording.assert_called_once_with()
        self.start.assert_not_called()

    def test_continuous_asks_the_session_to_finish_instead_of_cancelling_it(self):
        thread = self.running_thread()
        host = self.make('continuous', thread=thread)
        host.on_activation()
        thread.stop_recording.assert_called_once_with()
        thread.stop.assert_not_called()
        self.start.assert_not_called()

    def test_hold_and_vad_modes_ignore_a_press_while_recording(self):
        for mode in ('hold_to_record', 'voice_activity_detection'):
            thread = self.running_thread()
            host = self.make(mode, thread=thread)
            host.on_activation()
            # press_in_long_wait does nothing while no request waits for a slow server (#357)
            self.assertEqual(thread.method_calls, [call for call in thread.method_calls
                                                   if call[0] in ('isRunning', 'press_in_long_wait')], mode)
            self.start.assert_not_called()

    def test_a_finished_thread_does_not_block_a_new_recording(self):
        thread = mock.Mock()
        thread.isRunning.return_value = False
        host = self.make(thread=thread)
        host.on_activation()
        self.start.assert_called_once_with()
        thread.stop_recording.assert_not_called()

    # -- starting ---------------------------------------------------------------------------
    def test_the_paste_target_is_remembered_before_the_recording_starts(self):
        host = self.make()
        order = []
        host.input_simulator.remember_target_window.side_effect = lambda: order.append('remember')
        self.start.side_effect = lambda: order.append('start')
        host.on_activation()
        self.assertEqual(order, ['remember', 'start'])

    def test_without_an_input_simulator_it_still_starts(self):
        host = self.make()
        host.input_simulator = None
        host.on_activation()
        self.start.assert_called_once_with()


class DeactivationSpec(Base):
    def make(self, mode, running):
        self.set('recording_options.recording_mode', mode)
        thread = mock.Mock()
        thread.isRunning.return_value = running
        return self.host(result_thread=thread), thread

    def test_hold_to_record_stops_a_running_recording_on_release(self):
        host, thread = self.make('hold_to_record', True)
        host.on_deactivation()
        thread.stop_recording.assert_called_once_with()

    def test_nothing_to_stop(self):
        host, thread = self.make('hold_to_record', False)
        host.on_deactivation()
        thread.stop_recording.assert_not_called()
        host = self.host(result_thread=None)
        host.on_deactivation()                           # no thread yet: nothing happens

    def test_other_modes_ignore_the_release(self):
        for mode in ('press_to_toggle', 'continuous', 'voice_activity_detection'):
            host, thread = self.make(mode, True)
            host.on_deactivation()
            thread.stop_recording.assert_not_called()

    def test_a_release_while_the_first_engine_loads_does_nothing(self):
        host, thread = self.make('hold_to_record', True)
        host._engine_loading = True
        host.on_deactivation()
        thread.stop_recording.assert_not_called()


# --------------------------------------------------------------------------------------------
# Starting and stopping the recording thread
# --------------------------------------------------------------------------------------------

class FakeThread:
    instances = []

    def __init__(self, model=None):
        self.model = model
        self.calls = []
        self.running = False
        self.statusSignal = mock_signal()
        self.resultSignal = mock_signal()
        self.levelSignal = mock_signal()
        self.bandsSignal = mock_signal()        # #255: both real recorders have it
        self.wants_bands = False
        self.partialSignal = mock_signal()      # #66 (M0): both real recorders have it
        self.previewSignal = mock_signal()      # #71: both real recorders have it
        self.timingSignal = mock_signal()
        self.sessionEndedSignal = mock_signal()     # #75: only the continuous recorder has it
        self.finished = mock_signal()
        FakeThread.instances.append(self)

    def start(self):
        self.calls.append('start')
        self.running = True

    def isRunning(self):
        return self.running

    def stop_recording(self):
        self.calls.append('stop_recording')

    def stop(self):
        self.calls.append('stop')


class RecordingThreadSpec(Base):
    def setUp(self):
        super().setUp()
        FakeThread.instances = []
        self.one_take = type('FakeResultThread', (FakeThread,), {})
        self.session = type('FakeContinuousRecorder', (FakeThread,), {})
        for p in (mock.patch.object(main, 'ResultThread', self.one_take),
                  mock.patch.object(main, 'ContinuousRecorder', self.session)):
            p.start()
            self.addCleanup(p.stop)

    def make(self, mode='press_to_toggle', indicator=None, thread=None, model='MODEL'):
        self.set('recording_options.recording_mode', mode)
        host = self.host(result_thread=thread, local_model=model, rec_indicator=indicator)
        self.tray_slot, self.note_slot, self.complete_slot, self.reload_slot = self.stub(
            host, 'update_tray_status', 'note_status', 'on_transcription_complete',
            'reload_backend_if_pending')
        return host

    def test_continuous_mode_uses_the_session_recorder_everything_else_the_one_take_thread(self):
        host = self.make('continuous')
        host.start_result_thread()
        self.assertIsInstance(host.result_thread, self.session)
        for mode in ('voice_activity_detection', 'press_to_toggle', 'hold_to_record'):
            host = self.make(mode)
            host.start_result_thread()
            self.assertIsInstance(host.result_thread, self.one_take, mode)

    def test_the_thread_gets_the_current_engine_and_is_started(self):
        host = self.make(model='THE-ENGINE')
        host.start_result_thread()
        self.assertEqual(host.result_thread.model, 'THE-ENGINE')
        self.assertEqual(host.result_thread.calls, ['start'])

    def test_a_running_thread_is_never_replaced(self):
        existing = FakeThread()
        existing.running = True
        host = self.make(thread=existing)
        host.start_result_thread()
        self.assertIs(host.result_thread, existing)
        self.assertEqual(FakeThread.instances, [existing])

    def test_a_finished_thread_is_replaced(self):
        existing = FakeThread()
        host = self.make(thread=existing)
        host.start_result_thread()
        self.assertIsNot(host.result_thread, existing)

    def test_signals_without_an_indicator(self):
        host = self.make()
        host.start_result_thread()
        t = host.result_thread
        self.assertEqual([c.args[0] for c in t.statusSignal.connect.call_args_list],
                         [host.update_tray_status, host.note_status])
        t.resultSignal.connect.assert_called_once_with(host.on_transcription_complete)
        t.finished.connect.assert_called_once_with(host.reload_backend_if_pending)
        t.levelSignal.connect.assert_not_called()
        t.partialSignal.connect.assert_not_called()
        t.previewSignal.connect.assert_not_called()

    def test_only_the_continuous_recorders_session_end_is_wired(self):
        # #75: a continuous session pastes its text once, when it ends; the one-take modes
        # have nothing to wait for
        host = self.make('continuous')
        host.start_result_thread()
        host.result_thread.sessionEndedSignal.connect.assert_called_once_with(host.on_session_ended)
        for mode in ('voice_activity_detection', 'press_to_toggle', 'hold_to_record'):
            host = self.make(mode)
            host.start_result_thread()
            host.result_thread.sessionEndedSignal.connect.assert_not_called()

    def test_every_recorder_reports_its_timing_to_the_app(self):
        # #26: both recorders, with or without the REC label (the continuous one is the default)
        for mode in ('continuous', 'press_to_toggle', 'hold_to_record', 'voice_activity_detection'):
            for indicator in (None, mock.Mock()):
                host = self.make(mode, indicator=indicator)
                host.start_result_thread()
                host.result_thread.timingSignal.connect.assert_called_once_with(
                    host.note_transcription_timing)

    def test_signals_with_an_indicator(self):
        indicator = mock.Mock()
        host = self.make(indicator=indicator)
        host.start_result_thread()
        t = host.result_thread
        self.assertEqual([c.args[0] for c in t.statusSignal.connect.call_args_list],
                         [host.update_tray_status, host.note_status, indicator.updateStatus])
        t.levelSignal.connect.assert_called_once_with(indicator.push_level)
        t.bandsSignal.connect.assert_called_once_with(indicator.push_bands)      # #255
        self.assertFalse(t.wants_bands)
        t.partialSignal.connect.assert_called_once_with(indicator.set_partial)   # #66 (M0)
        t.previewSignal.connect.assert_called_once_with(indicator.set_preview)   # #71

    def test_the_recorder_measures_the_spectrum_only_for_a_label_that_shows_it(self):
        # #255: known before the thread starts; without the label nothing is measured
        spectrum = main.label_style.LabelStyle(spectrum=True)
        for indicator, wanted in ((mock.Mock(), True), (None, False)):
            host = self.make(indicator=indicator)
            at_start = []
            with mock.patch.object(main.label_style, 'configured_style', lambda: spectrum), \
                    mock.patch.object(FakeThread, 'start',
                                      lambda thread: at_start.append(thread.wants_bands)):
                host.start_result_thread()
            self.assertEqual(at_start, [wanted])

    def test_everything_is_connected_before_the_thread_starts(self):
        host = self.make(indicator=mock.Mock())
        order = []
        original_start = FakeThread.start
        with mock.patch.object(FakeThread, 'start',
                               lambda self: order.append(('start', len(self.statusSignal.connect.call_args_list),
                                                          len(self.resultSignal.connect.call_args_list)))
                               or original_start(self)):
            host.start_result_thread()
        self.assertEqual(order, [('start', 3, 1)])

    def test_stop_result_thread_stops_only_a_running_thread(self):
        running = FakeThread()
        running.running = True
        host = self.host(result_thread=running)
        host.stop_result_thread()
        self.assertEqual(running.calls, ['stop'])
        idle = FakeThread()
        host = self.host(result_thread=idle)
        host.stop_result_thread()
        self.assertEqual(idle.calls, [])
        self.host(result_thread=None).stop_result_thread()


# --------------------------------------------------------------------------------------------
# A result arrives
# --------------------------------------------------------------------------------------------

class TranscriptionCompleteSpec(Base):
    def make(self, mode='press_to_toggle', chime=False, **attrs):
        self.set('recording_options.recording_mode', mode)
        self.set('misc.noise_on_completion', chime)
        parts = dict(typist=mock.Mock(), input_simulator=mock.Mock(),
                     correction_popup=mock.Mock(), key_listener=mock.Mock(), chime=mock.Mock())
        parts.update(attrs)
        return self.host(**parts)

    def test_the_text_is_typed_by_the_worker_not_on_the_calling_thread(self):
        host = self.make()
        host.on_transcription_complete('hello')
        host.typist.submit.assert_called_once_with(host.input_simulator.typewrite, 'hello')
        host.input_simulator.typewrite.assert_not_called()

    def test_the_window_of_the_recording_goes_with_its_text(self):
        host = self.make()
        host.input_simulator.target_window_id = 'THE NEXT ONE'
        host.on_transcription_complete(main.TakeText('hello', 'ITS OWN'))
        host.typist.submit.assert_called_once_with(host.input_simulator.typewrite, 'hello', target='ITS OWN')
        self.assertIs(type(host.typist.submit.call_args.args[1]), str)

    def test_the_real_worker_types_results_in_arrival_order(self):
        from whisperwriter.typing_worker import OrderedWorker
        typed = []
        worker = OrderedWorker('spec-typing')
        self.addCleanup(worker.close)
        host = self.make(typist=worker)
        host.input_simulator.typewrite.side_effect = typed.append
        for text in ('a', 'b', 'c'):
            host.on_transcription_complete(text)
        self.assertTrue(worker.drain(5))
        self.assertEqual(typed, ['a', 'b', 'c'])

    def test_an_empty_result_is_still_submitted(self):
        # [QUIRK] the thread also emits '' after an error; it is typed (nothing) and the chime
        # still plays.
        host = self.make(chime=True)
        host.on_transcription_complete('')
        host.typist.submit.assert_called_once_with(host.input_simulator.typewrite, '')
        host.chime.play.assert_called_once_with()

    def test_the_steps_run_in_this_order(self):
        host = self.make('press_to_toggle', chime=True)
        order = []
        host.typist.submit.side_effect = lambda *a: order.append('type')
        host.correction_popup.refresh.side_effect = lambda: order.append('refresh')
        host.chime.play.side_effect = lambda: order.append('chime')
        host.key_listener.start.side_effect = lambda: order.append('listen')
        host.on_transcription_complete('x')
        self.assertEqual(order, ['type', 'refresh', 'chime', 'listen'])

    def test_the_popup_is_refreshed(self):
        host = self.make()
        host.on_transcription_complete('x')
        host.correction_popup.refresh.assert_called_once_with()

    def test_the_chime_plays_only_when_the_setting_is_on_and_never_blocks(self):
        host = self.make(chime=False)
        host.on_transcription_complete('x')
        host.chime.play.assert_not_called()
        host = self.make(chime=True)
        host.on_transcription_complete('x')
        host.chime.play.assert_called_once_with()

    def test_outside_continuous_mode_the_key_listener_is_started_again(self):
        for mode in ('press_to_toggle', 'hold_to_record', 'voice_activity_detection'):
            host = self.make(mode)
            host.on_transcription_complete('x')
            host.key_listener.start.assert_called_once_with()

    def test_continuous_mode_does_not_restart_the_listener(self):
        host = self.make('continuous')
        host.on_transcription_complete('x')
        host.key_listener.start.assert_not_called()

    def test_the_text_leaves_the_last_transcription_figures_alone(self):
        # #26: the figures come with the recorder's own timing (note_transcription_timing). A
        # result used to read `audio_seconds` back from whatever `result_thread` was current:
        # None for the continuous recorder (the default mode), or a newer take's None.
        host = self.make(last_transcription_s=1.84, last_audio_s=7.5, last_output_tokens=42)
        host.result_thread = mock.Mock(audio_seconds=None)
        self.now = 100.0
        host.note_status('transcribing')
        self.now = 130.0
        host.on_transcription_complete('x')
        self.assertEqual((host.last_transcription_s, host.last_audio_s, host.last_output_tokens),
                         (1.84, 7.5, 42))


class TranscriptionTimingSpec(Base):
    """#26: one recorder's timing of one transcription, as the status page shows it."""

    def test_the_timing_is_kept_for_the_status_page(self):
        host = self.host()
        host.note_transcription_timing({'seconds': 1.84, 'audio_s': 7.5, 'tokens': 42})
        self.assertEqual((host.last_transcription_s, host.last_audio_s, host.last_output_tokens),
                         (1.84, 7.5, 42))
        facts = host.status_facts()
        self.assertEqual((facts['last_transcription_s'], facts['last_audio_s'],
                          facts['last_output_tokens']), (1.84, 7.5, 42))

    def test_each_timing_replaces_the_previous_one_whole(self):
        host = self.host()
        host.note_transcription_timing({'seconds': 1.84, 'audio_s': 7.5, 'tokens': 42})
        host.note_transcription_timing({'seconds': 0.9, 'audio_s': None, 'tokens': None})
        self.assertEqual((host.last_transcription_s, host.last_audio_s, host.last_output_tokens),
                         (0.9, None, None))

    def test_a_timing_missing_a_key_reads_as_unknown(self):
        host = self.host()
        host.note_transcription_timing({'seconds': 2.0})
        self.assertEqual((host.last_transcription_s, host.last_audio_s, host.last_output_tokens),
                         (2.0, None, None))


# --------------------------------------------------------------------------------------------
# The `if __name__ == '__main__'` block
# --------------------------------------------------------------------------------------------

class EntryPointSpec(Base):
    def run_block(self, argv, frozen_paths=None, selftest_code=None, update_code=None,
                  claim=single_instance.PRIMARY):
        with open(MAIN_PATH, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        guards = [n for n in tree.body if isinstance(n, ast.If)
                  and isinstance(n.test, ast.Compare)
                  and isinstance(n.test.left, ast.Name) and n.test.left.id == '__name__'
                  and isinstance(n.test.comparators[0], ast.Constant)
                  and n.test.comparators[0].value == '__main__']
        self.assertEqual(len(guards), 1)
        # #57: the claim is the module's prologue, before the heavy imports: the `_CLAIM = ...`
        # assignment and the `if _CLAIM == WOKE` exit. Run as __main__, they come first.
        prologue = [n for n in tree.body
                    if (isinstance(n, ast.Assign) and len(n.targets) == 1
                        and isinstance(n.targets[0], ast.Name) and n.targets[0].id == '_CLAIM')
                    or (isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                        and isinstance(n.test.left, ast.Name) and n.test.left.id == '_CLAIM')]
        self.assertEqual(len(prologue), 2)
        self.assertLess(tree.body.index(prologue[-1]), tree.body.index(guards[0]))
        code = compile(ast.Module(body=prologue + guards[0].body, type_ignores=[]),
                       'main_block', 'exec')
        self.fake_cls = mock.Mock(name='WhisperWriterApp')
        order = self.order = []
        namespace = dict(vars(main), WhisperWriterApp=self.fake_cls, __name__='__main__',
                         report_not_responding=lambda: order.append('not-responding dialog'),
                         report_still_starting=lambda: order.append('still-starting dialog'),
                         report_cannot_wake=lambda: order.append('cannot-wake dialog'))
        from whisperwriter import selftest
        from whisperwriter import updater
        patches = [
            mock.patch.object(single_instance, 'claim',
                              lambda: order.append('claim') or claim),
            # Some arguments here are debug flags (--replay, --debug-trace): the real calls
            # would install the trace, the stall watchdog and a replay in the test process.
            mock.patch.object(main.debug_trace, 'install_log_stamps', lambda: None),
            mock.patch.object(main.debug_trace, 'attach', lambda application: None),
            mock.patch.object(sys, 'argv', argv),
            mock.patch.object(main.app_paths, 'prepare_frozen_environment',
                              lambda: order.append('prepare') or frozen_paths),
            mock.patch.object(selftest, 'main',
                              lambda args: order.append(('selftest', args)) or selftest_code),
            mock.patch.object(updater, 'cli_main',
                              lambda args: order.append(('update-check', args)) or update_code),
        ]
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            exec(code, namespace)

    def test_a_normal_start_claims_the_single_instance_lock_then_builds_and_runs_the_app(self):
        # 0.2.1: rc.8 pinned "no single-instance guard" as a [QUIRK]; a GUI launch now claims
        # the lock before anything is loaded (docs/single-instance-design.md).
        self.run_block(['main.py'])
        self.fake_cls.assert_called_once_with(config_seeded=False, guest=False)
        self.fake_cls.return_value.run.assert_called_once_with()
        # Claimed BEFORE prepare_frozen_environment (round 2, m3): seeding the config and
        # opening the log are first-run writes that only the primary may make.
        self.assertEqual(self.order, ['claim', 'prepare'])

    def test_a_running_primary_that_answers_ends_this_launch_with_status_0(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py'], claim=single_instance.WOKE)
        self.assertEqual(caught.exception.code, 0)
        self.fake_cls.assert_not_called()
        self.assertEqual(self.order, ['claim'])       # wrote nothing: no seeding, no log

    def test_a_primary_that_does_not_answer_is_reported_never_silently(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py'], claim=single_instance.NOT_RESPONDING)
        self.assertEqual(caught.exception.code, single_instance.EXIT_NOT_RESPONDING)
        self.assertNotEqual(caught.exception.code, 0)
        self.fake_cls.assert_not_called()
        self.assertEqual(self.order, ['claim', 'not-responding dialog'])

    def test_a_second_launch_waiting_for_a_starting_primary_ends_this_one_quietly(self):
        # #137: another launch brings the window to the front, so this one only leaves
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py'], claim=single_instance.WAITING)
        self.assertEqual(caught.exception.code, 0)
        self.fake_cls.assert_not_called()
        self.assertEqual(self.order, ['claim'])

    def test_a_primary_that_was_still_starting_at_the_limit_is_told_so_not_called_hung(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py'], claim=single_instance.STILL_STARTING)
        self.assertEqual(caught.exception.code, single_instance.EXIT_NOT_RESPONDING)
        self.fake_cls.assert_not_called()
        self.assertEqual(self.order, ['claim', 'still-starting dialog'])

    def test_a_running_instance_with_no_wake_channel_is_reported_not_joined(self):
        # Round 5 (code review): never a second instance, never a traceback
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py'], claim=single_instance.CANNOT_WAKE)
        self.assertEqual(caught.exception.code, single_instance.EXIT_NOT_RESPONDING)
        self.fake_cls.assert_not_called()
        self.assertEqual(self.order, ['claim', 'cannot-wake dialog'])

    def test_replay_runs_as_a_guest_without_the_lock(self):
        for argv in (['main.py', '--replay', 'a.wav'], ['main.py', '--replay=a.wav'],
                     ['main.py', '--replay', 'a.wav', '--replay-exit']):
            self.run_block(argv)
            self.fake_cls.assert_called_once_with(config_seeded=False, guest=True)
            self.assertEqual(self.order, ['prepare'])

    def test_debug_trace_alone_is_an_ordinary_guarded_run(self):
        self.run_block(['main.py', '--debug-trace'])
        self.assertEqual(self.order, ['claim', 'prepare'])
        self.fake_cls.assert_called_once_with(config_seeded=False, guest=False)

    def test_a_seeded_frozen_config_opens_the_window(self):
        self.run_block(['main.py'], frozen_paths={'seeded': True})
        self.fake_cls.assert_called_once_with(config_seeded=True, guest=False)

    def test_a_frozen_environment_that_seeded_nothing_does_not(self):
        for paths in ({'seeded': False}, {}, None):
            self.run_block(['main.py'], frozen_paths=paths)
            self.fake_cls.assert_called_once_with(config_seeded=False, guest=False)

    def test_selftest_runs_headless_with_the_remaining_arguments_and_exits_with_its_code(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py', '--selftest', '--json'], selftest_code=3)
        self.assertEqual(caught.exception.code, 3)
        self.assertEqual(self.order, ['prepare', ('selftest', ['--selftest', '--json'])])
        self.fake_cls.assert_not_called()

    def test_update_check_dry_run_exits_with_the_updaters_code(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_block(['main.py', '--update-check'], update_code=4)
        self.assertEqual(caught.exception.code, 4)
        self.assertEqual(self.order, ['prepare', ('update-check', ['--update-check'])])
        self.fake_cls.assert_not_called()

    def test_selftest_wins_when_both_flags_are_given(self):
        with self.assertRaises(SystemExit):
            self.run_block(['main.py', '--update-check', '--selftest'], selftest_code=0)
        self.assertEqual([o for o in self.order if o != 'prepare'][0][0], 'selftest')

    def test_the_flags_are_found_anywhere_in_the_argument_list(self):
        with self.assertRaises(SystemExit):
            self.run_block(['main.py', 'config.yaml', '--selftest'], selftest_code=0)


class NotRespondingReportSpec(Base):
    def test_a_themed_modal_says_so_and_what_to_do(self):
        shown = []
        with mock.patch.object(main.Modal, 'message',
                               lambda parent, title, text: shown.append((parent, title, text))), \
                mock.patch.object(main, 'apply_theme') as theme, \
                mock.patch.object(main.i18n, 'apply', return_value='en') as language:
            main.report_not_responding()
        theme.assert_called_once_with(APP)            # the existing application object
        language.assert_called_once_with(None, APP)   # the system language (see §18)
        self.assertEqual(shown, [(None, main.NOT_RESPONDING_TITLE, main.NOT_RESPONDING_MESSAGE)])
        self.assertIn(main.NOT_RESPONDING_TITLE, self.out.getvalue())

    def activations(self, platform):
        """What the real dialog of a report asks the window system for, once shown."""
        self.REAL_MODALS = True         # it ends by itself (tests/modal_guard.py)
        asked, shown = [], []

        class Dialog(main.Modal):
            def __init__(self, *args):
                super().__init__(*args)
                shown.append(self)
                # what is asked of the window system is asked of the dialog's window (the Modal
                # is a widget in it: its own raise_ is fomantic-qt's, inside the window)
                window = self.window()
                raised, activated = window.raise_, window.activateWindow

                def raise_():
                    asked.append(('raise', window.isVisible()))
                    raised()

                def activate():
                    asked.append(('activate', window.isVisible()))
                    activated()
                    self.accept()
                window.raise_, window.activateWindow = raise_, activate

            def show_modal(self):
                super().show_modal()
                # nobody asked: the dialog ends by itself, well after the request was due (0 ms)
                QTimer.singleShot(300, self, self.accept)
        with mock.patch.object(main, 'Modal', Dialog), mock.patch.object(main, 'apply_theme'), \
                mock.patch.object(main.i18n, 'apply', return_value='en'), \
                mock.patch.object(single_instance, 'allow_foreground',
                                  lambda pid: asked.append(('right', pid, bool(shown)))), \
                mock.patch.object(main.sys, 'platform', platform):
            main.report_still_starting()
        return asked

    def test_windows_the_dialog_asks_for_the_foreground_once_it_is_shown(self):
        # Two minutes after the launch Windows no longer brings it to the front by itself, and
        # refuses the request unless the process passed the right on to itself before its first
        # window (#137). Elsewhere allow_foreground() does nothing.
        self.assertEqual(self.activations('win32'),
                         [('right', os.getpid(), False), ('raise', True), ('activate', True)])

    def test_elsewhere_it_does_not(self):
        self.assertEqual(self.activations('linux'), [('right', os.getpid(), False)])

    def test_the_cannot_wake_report_uses_its_own_texts(self):
        shown = []
        with mock.patch.object(main.Modal, 'message',
                               lambda parent, title, text: shown.append((title, text))), \
                mock.patch.object(main, 'apply_theme'), \
                mock.patch.object(main.i18n, 'apply', return_value='en'):
            main.report_cannot_wake()
        self.assertEqual(shown, [(main.CANNOT_WAKE_TITLE, main.CANNOT_WAKE_MESSAGE)])
        self.assertEqual(i18n.translate_in('zh_TW', 'main', main.CANNOT_WAKE_TITLE),
                         'WhisperNib 已在執行（無法喚醒視窗）')
        self.assertNotEqual(i18n.translate_in('zh_TW', 'main', main.CANNOT_WAKE_MESSAGE),
                            main.CANNOT_WAKE_MESSAGE)

    def test_the_still_starting_report_says_wait_not_that_it_hangs(self):
        shown = []
        with mock.patch.object(main.Modal, 'message',
                               lambda parent, title, text: shown.append((title, text))), \
                mock.patch.object(main, 'apply_theme'), \
                mock.patch.object(main.i18n, 'apply', return_value='en'):
            main.report_still_starting()
        self.assertEqual(shown, [(main.STILL_STARTING_TITLE, main.STILL_STARTING_MESSAGE)])
        self.assertNotIn('not responding', main.STILL_STARTING_TITLE)
        self.assertEqual(i18n.translate_in('zh_TW', 'main', main.STILL_STARTING_TITLE),
                         'WhisperNib 還在啟動中')
        body = i18n.translate_in('zh_TW', 'main', main.STILL_STARTING_MESSAGE)
        self.assertNotEqual(body, main.STILL_STARTING_MESSAGE)
        self.assertIn('稍等', body)
        self.assertNotIn('沒有回應', body)

    def test_the_texts_are_in_the_catalogue_in_zh_tw(self):
        self.assertEqual(i18n.translate_in('zh_TW', 'main', main.NOT_RESPONDING_TITLE),
                         'WhisperNib 已在執行但沒有回應')
        body = i18n.translate_in('zh_TW', 'main', main.NOT_RESPONDING_MESSAGE)
        self.assertNotEqual(body, main.NOT_RESPONDING_MESSAGE)
        self.assertIn('工作管理員', body)


if __name__ == '__main__':
    unittest.main()
