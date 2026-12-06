import faulthandler
import os
import signal
import re
import sys
import threading
import time
from pynput.keyboard import Controller

# `systemctl --user kill -s USR1 --kill-whom=main whisperwriter.service` dumps every
# thread's Python stack to stderr (the journal) without stopping the app. --kill-whom=main
# matters: without it the signal also reaches child processes such as a running xclip,
# whose default action on USR1 is to exit -- which changes the very hang being inspected.
# Added 2026-10-23 after a hang whose ResultThread sat in a futex wait: ptrace_scope=1
# forbids attaching py-spy/gdb without sudo, so the in-process dump is the only way to see
# where a live hang is stuck.
# Windows has neither SIGUSR1 nor faulthandler.register, so the dump is POSIX-only.
if hasattr(signal, 'SIGUSR1'):
    faulthandler.register(signal.SIGUSR1, all_threads=True)

# Seconds after an accepted activation during which further activations are ignored
# (pedal switch bounce). The user's choice, 2026-10-23.
ACTIVATION_GRACE_S = 0.5

# audioplayer is only needed for the optional completion beep, but on Linux it pulls
# in GStreamer via PyGObject. Import it lazily so a machine without those libraries
# can still run WhisperWriter with noise_on_completion disabled.
try:
    from audioplayer import AudioPlayer
except Exception:
    AudioPlayer = None
# On Windows, the old Qt 5 binding shipped msvcp140.dll 14.26; once Qt loaded it, CTranslate2
# 4.x bound to that old copy and crashed with an access violation while loading the model.
# Importing ctranslate2 first loads the system's newer runtime, which Qt then shares. Found
# 2026-10-23 under Qt 5; kept for PySide6, which also bundles an MSVC runtime (not re-measured).
# The MSI build ships without faster-whisper/CTranslate2 (whisper.cpp backend only), so the
# import is optional there; without ctranslate2 there is nothing for the old DLL to break.
if os.name == 'nt':
    try:
        import ctranslate2  # noqa: F401
    except ImportError:
        pass
from PySide6.QtCore import QObject, QProcess, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication

from correction_ipc import ipc_name
from correction_paste import paste_correction
from key_listener import KeyListener
from result_thread import ContinuousRecorder, ResultThread
from ui.app_window import AppWindow
from ui.rec_indicator import RecIndicator
from ui.correction_panel import CorrectionState
from ui.correction_popup import CorrectionPopup
from ui.status_page import ResourceSampler
from ui import theme
from ui.theme import apply_theme
from transcription import create_local_model
# The tray's texts moved to src/tray.py; they stay importable from here.
from tray import (  # noqa: F401
    CORRECT_LABEL, EXIT_LABEL, OPEN_LOGS_LABEL, SETTINGS_LABEL, TRAY_STATES, Tray, tray_tooltip)
from input_simulation import InputSimulator
from typing_worker import OrderedWorker
from utils import ConfigManager
import app_paths
import i18n
import load_times
import models
from i18n import QT_TRANSLATE_NOOP, translate


# English source texts (context 'main'), translated where they are shown.
TRAY_HINT_TITLE = 'WhisperWriter'
TRAY_HINT_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'WhisperWriter is still running in the tray; choose Exit in the tray menu to quit')
# A launch with a config file starts in the tray (rc.4 wave E); this says so, once.
LAUNCH_HINT_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'WhisperWriter is running in the tray: press the recording hotkey to dictate. '
            'Click the tray icon or choose "Settings" to open the window; choose Exit to '
            'quit.')
ENGINE_RELOADED = QT_TRANSLATE_NOOP(
    'main', 'The transcription engine now follows the new settings.')
ENGINE_FAILED = QT_TRANSLATE_NOOP('main', 'The transcription engine could not be loaded: {error}')
ENGINE_RELOADING = QT_TRANSLATE_NOOP(
    'main', 'The transcription engine is reloading; try again in a moment.')
API_DEVICE = QT_TRANSLATE_NOOP('main', 'API (a remote server)')
NO_UPDATER_REASON = 'not a frozen build'


def tr(text):
    return translate('main', text)


def keep_running_without_windows(app):
    """
    Closing a window must never end the application; only the tray menu's Exit does.

    Qt's default quits when the last visible window closes, and the app window is often the
    only one, so closing it would take the whole app down. (correction_popup.py sets
    WA_QuitOnClose False for the same reason; this is the application-wide form.)
    """
    app.setQuitOnLastWindowClosed(False)


class WhisperWriterApp(QObject):
    # The "still running in the tray" balloon is shown once per session, not on every close.
    _tray_hint_shown = False
    # (title, message) from the whisper.cpp backend, which may run on the transcription
    # thread; a queued signal brings the tray notification back to the GUI thread.
    backendNotice = Signal(str, str)
    # A callable a worker thread hands back to run on the GUI thread (_run_off_gui).
    guiJob = Signal(object)

    def __init__(self, config_seeded=False):
        """
        Start everything at launch (rc.4 wave E: one window, no Start). The first run (no
        configuration file yet, or -- frozen build -- one just written from the bundled
        defaults, `config_seeded`) opens the window; a later launch stays in the tray and
        says so once.
        """
        super().__init__()
        self.app = QApplication(sys.argv)
        # Before any window exists, so every widget is created with the theme's font.
        apply_theme(self.app)
        keep_running_without_windows(self.app)
        self.app.setWindowIcon(QIcon(os.path.join('assets', 'ww-logo.png')))

        ConfigManager.initialize()   # also hands the configured folders to app_paths
        # Before any window or menu exists (texts are translated when they are created);
        # misc.ui_language, or under `auto` the system's display language (i18n.py).
        language = i18n.apply(ConfigManager.get_config_value('misc', 'ui_language'), self.app)
        print(f'Interface language: {language}')
        first_run = config_seeded or not ConfigManager.config_file_exists()

        # The one window: settings, a status header, 「關於」 and 「診斷」 (ui/app_window.py).
        # The attribute keeps its old name: the hotkey and key-capture wiring use it.
        self.settings_window = AppWindow()
        self.connect_window()
        # how long each model took to load last time: the reload overlay's 「上次約 N 秒」
        self.load_times = load_times.LoadTimes(app_paths.load_times_path())
        self.initialize_components()

        if first_run:
            print('No configuration file found: opening the window (defaults are in use).')
            self.show_window()
        else:
            self._tray_hint_shown = True    # the one notice of this session
            self.notify(TRAY_HINT_TITLE, tr(LAUNCH_HINT_MESSAGE))

    def connect_window(self):
        window = self.settings_window
        window.settings_closed.connect(self.on_window_closed)
        # Apply no longer restarts the program: what each changed setting needs follows its
        # `apply` metadata (on_settings_applied); a restart only on the Message's button.
        window.settings_applied.connect(self.on_settings_applied)
        window.restart_requested.connect(self.restart_app)
        # the 「修正」 page's button opens the floating popup, pasting into the window the
        # last dictation went to, like the tray item
        window.correctionPopupRequested.connect(self.open_correction_popup_from_tray)

    def initialize_components(self):
        """
        Initialize the components of the application.
        """
        self._backend_reload_pending = False
        self._backend_reloading = False
        self.last_transcription_s = None
        self._transcribing_since = None
        self._gui_job_connected = False
        self.resource_sampler = ResourceSampler(parent=self)
        self.input_simulator = InputSimulator()
        self.typist = OrderedWorker('typing')      # runs typewrite off the GUI thread

        # Set before the key listener is wired up: create_local_model() below takes
        # ~10s, and a hotkey pressed during that window reaches on_activation, which
        # dereferences this attribute. Assigning it later left the listener raising
        # AttributeError and dying on the first press after a restart.
        self.result_thread = None
        self._last_activation = float('-inf')

        self.key_listener = KeyListener()
        self.key_listener.add_callback("on_activate", self.on_activation)
        self.key_listener.add_callback("on_deactivate", self.on_deactivation)
        # Shift+Enter in the correction popup may replace the last paste in place, which is
        # safe only while nothing has moved the caret; every key and click reaches the
        # tracker through this callback (see last_paste.py).
        last_paste = self.input_simulator.last_paste
        last_paste.monitor_ok = lambda: bool(
            getattr(self.key_listener.active_backend, 'reports_activity', False))
        self.key_listener.add_callback("on_activity", last_paste.on_activity)
        self.attach_key_capture()

        model_options = ConfigManager.get_config_section('model_options')
        model_path = model_options.get('local', {}).get('model_path')
        self.local_model = create_local_model() if not model_options.get('use_api') else None
        # The listener runs from launch (rc.4: there is no Start any more). After the model is
        # loaded, because an activation needs it; key capture in the window works from here on.
        self.key_listener.start()

        self.rec_indicator = None
        self.apply_status_indicator()

        # The popup and the 「修正」 page of the window show one history / label / draft state.
        state = getattr(self.settings_window, 'correction_state', None)
        self.correction_popup = CorrectionPopup(
            state=state if isinstance(state, CorrectionState) else None)
        self.correction_popup.paste_requested.connect(self.paste_correction)
        last_paste.popup_active = self.correction_popup.in_use
        self.start_ipc_server()

        # Before the tray icon, which gets its 「檢查更新」 item from it.
        self.setup_updater()
        self.setup_model_download()
        self.create_tray_icon()
        # After the tray icon: notifications the backend raised while loading are held
        # until there is a tray to show them.
        self.attach_backend_notices()
        # After the tray icon and the backend: the first check runs once both are up.
        if self.update_controller is not None:
            self.update_controller.start()
        # After the tray icon: a hotkey fallback is announced as a tray notification.
        if sys.platform == 'win32':
            self.setup_correction_hotkey()
        self.attach_window()

    def on_settings_applied(self, level, paths):
        """What the settings window applied (config_models.strongest_apply): the strongest
        `apply` level among the changed settings, and their dotted paths.

        live: a few settings only need a nudge (the activation chord, the status label); the
        rest are read at every use. reload_backend: the local engine is rebuilt in place.
        restart: nothing here, the window's Message offers 「立即重新啟動」 -- though the live
        settings among the changed ones are applied all the same.
        """
        paths = set(paths)
        if 'recording_options.activation_key' in paths:
            self.key_listener.update_activation_keys()
            self.settings_window.show_activation_keys()
        if 'misc.status_indicator' in paths:
            self.apply_status_indicator()
        if level == 'reload_backend':
            self.reload_backend()

    def reload_backend(self):
        """Rebuild the local engine for the settings now in force (model, device, whisper.cpp
        server flags, or switching between the API and a local model).

        A recording that is running holds the old engine, so the rebuild waits until it ends
        (reload_backend_if_pending, connected to the thread's `finished`); so does a request
        that comes while an earlier rebuild is still loading."""
        if self._backend_reloading or (self.result_thread and self.result_thread.isRunning()):
            self._backend_reload_pending = True
            ConfigManager.console_print('Engine settings changed: reloading after this recording.')
            return
        self.rebuild_backend()

    def reload_backend_if_pending(self):
        if getattr(self, '_backend_reload_pending', False):
            self.reload_backend()

    def rebuild_backend(self):
        """Close the old engine (whisper-server holds the model and its GPU memory, so the
        new one is built after it is gone), then build the one the settings ask for: none
        in API mode.

        Loading a model takes seconds, so this happens on a worker thread (the window froze
        while it ran on the GUI thread). Until it is done there is no engine: the 「狀態」 page
        says 「正在重新載入引擎…」 and an activation is refused with a notice."""
        self._backend_reload_pending = False
        self._backend_reloading = True
        old, self.local_model = self.local_model, None
        # The overlay (rc.5 item 23) says how long this model took last time, when known.
        self._reload_key = load_times.model_key(ConfigManager.get_config_section('model_options'))
        self._reload_started = getattr(self, '_clock', time.monotonic)()
        store = getattr(self, 'load_times', None)
        self._show_reloading(True, store.get(self._reload_key) if store is not None else None)
        self._run_off_gui(lambda: self._build_engine(old), self._engine_rebuilt)

    def _build_engine(self, old):
        """The worker's part: the old engine is closed, the new one built (None in API mode)."""
        close = getattr(old, 'close', None)
        if callable(close):
            close()
        del old
        if ConfigManager.get_config_value('model_options', 'use_api'):
            return None
        return create_local_model()

    def _engine_rebuilt(self, model, error):
        """The GUI thread's part, once the worker is done."""
        self._backend_reloading = False
        self._show_reloading(False)
        started, store = getattr(self, '_reload_started', None), getattr(self, 'load_times', None)
        if error is None and model is not None and started is not None and store is not None:
            store.record(getattr(self, '_reload_key', None),
                         getattr(self, '_clock', time.monotonic)() - started)
        if error is not None:
            self.notify(TRAY_HINT_TITLE, translate('main', ENGINE_FAILED).format(error=error))
        else:
            self.local_model = model
            self.attach_backend_notices()
            self.notify(TRAY_HINT_TITLE, tr(ENGINE_RELOADED))
        self.reload_backend_if_pending()

    def _show_reloading(self, reloading, last_seconds=None):
        window = getattr(self, 'settings_window', None)
        if window is not None:
            window.set_reloading(reloading, last_seconds)

    def _run_off_gui(self, work, done):
        """Run work() on a worker thread; then done(result, error) on the GUI thread (a
        queued signal brings it back, as the whisper.cpp notices do)."""
        if not getattr(self, '_gui_job_connected', False):
            self.guiJob.connect(self._run_gui_job)
            self._gui_job_connected = True

        def run():
            result, error = None, None
            try:
                result = work()
            except Exception as exc:        # reported on the GUI thread
                error = exc
            self.guiJob.emit(lambda: done(result, error))

        threading.Thread(target=run, name='engine-reload', daemon=True).start()

    @Slot(object)
    def _run_gui_job(self, job):
        job()

    def apply_status_indicator(self):
        """Show or remove the floating RecIndicator to match misc.status_indicator. Run at
        start and again when the setting is applied (a live setting, no restart)."""
        wanted = bool(ConfigManager.get_config_value('misc', 'status_indicator'))
        if wanted and self.rec_indicator is None:
            self.rec_indicator = RecIndicator()
        elif not wanted and self.rec_indicator is not None:
            indicator, self.rec_indicator = self.rec_indicator, None
            indicator.hide()
            indicator.deleteLater()

    def attach_window(self):
        """Hand the window what its 「關於」 and 「診斷」 sections show and do."""
        window = self.settings_window
        window.set_runtime_provider(self.runtime_facts)
        window.set_log_folder_opener(self.open_log_folder)
        window.set_status_provider(self.status_facts)
        window.set_resource_sampler(self.resource_sampler)
        window.downloadModelRequested.connect(self.model_controller.open_dialog)
        controller = getattr(self, 'update_controller', None)
        if controller is not None:
            window.set_update_controller(controller, '')
        else:
            window.set_update_controller(None,
                                         getattr(self, 'update_reason', '') or NO_UPDATER_REASON)

    def runtime_facts(self):
        """What 「診斷」 shows about this run (diagnostics.environment_rows); never secrets."""
        import app_info
        import sound_devices
        backend = getattr(getattr(self, 'key_listener', None), 'active_backend', None)
        devices, default = sound_devices.list_input_devices()
        controller = getattr(self, 'hotkey_controller', None)
        model = getattr(self, 'local_model', None)
        gpu = None
        if getattr(model, 'device_name', None) or getattr(model, 'vendor', None):
            gpu = f'{model.device_name or "?"} (vendor {model.vendor or "?"})'
        options = ConfigManager.get_config_section('model_options')
        return {
            'key_listener_backend': type(backend).__name__ if backend is not None else None,
            'activation_keys': ConfigManager.get_config_value('recording_options', 'activation_key'),
            'correction_hotkey': getattr(controller, 'registered', None),
            'input_devices': devices,
            'default_input': default,
            'gpu': gpu,
            'mode': app_info.mode_text(options and {'model_options': options}),
        }

    def status_facts(self):
        """What the 「狀態」 page shows that is cheap to read (GUI thread): the listening key,
        the recognition mode, the model, the device it computes on, the last transcription's
        duration and whether the engine is being rebuilt."""
        import app_info
        options = ConfigManager.get_config_section('model_options') or {}
        local = options.get('local') or {}
        model = getattr(self, 'local_model', None)
        model_missing = False
        if options.get('use_api'):
            name = (options.get('api') or {}).get('model')
            device = tr(API_DEVICE)
        else:
            if local.get('backend') == 'whispercpp':
                # the model the engine runs, else the one it would run (configured path, models
                # folder, bundled: models.resolve_model); none is a normal state (item 22)
                path = (getattr(model, 'opts', None) or {}).get('model_path') \
                    or models.resolve_model(models.configured_model_path(options)).path
                model_missing = path is None
            else:
                path = local.get('model_path')
            name = re.split(r'[\\/]', path)[-1] if path else (
                None if model_missing else local.get('model'))
            device = getattr(model, 'device_name', None) or (
                local.get('device') if local.get('backend') != 'whispercpp' else None)
        return {
            'activation_key': ConfigManager.get_config_value('recording_options', 'activation_key'),
            'mode': app_info.mode_text({'model_options': options}),
            'model': name,
            'model_missing': model_missing,
            'device': device,
            'last_transcription_s': getattr(self, 'last_transcription_s', None),
            'reloading': bool(getattr(self, '_backend_reloading', False)),
        }

    def note_status(self, status):
        """The recording thread's status names, to time a transcription: it starts when the
        thread says 'transcribing' and ends when the text arrives (on_transcription_complete)."""
        if status == 'transcribing':
            self._transcribing_since = time.monotonic()

    def attach_key_capture(self):
        """
        Let the settings window's 「錄製」 buttons record hotkeys with this key listener, so the
        recorded names are exactly the ones it listens for. While recording, the listener's
        activation chord and (Windows) the correction popup's global hotkey are suspended.
        """
        from key_capture import ListenerCaptureSource
        suspend, resume = [], []
        if sys.platform == 'win32':
            suspend.append(self.suspend_correction_hotkey)
            resume.append(self.resume_correction_hotkey)
        self.settings_window.set_capture_source(
            ListenerCaptureSource(self.key_listener, suspend, resume))

    def suspend_correction_hotkey(self):
        hotkey = getattr(self, 'win_hotkey', None)
        self._suspended_hotkey = getattr(hotkey, 'registered', None)
        if hotkey is not None and self._suspended_hotkey:
            hotkey.unregister()

    def resume_correction_hotkey(self):
        spec, self._suspended_hotkey = getattr(self, '_suspended_hotkey', None), None
        hotkey = getattr(self, 'win_hotkey', None)
        if hotkey is not None and spec:
            hotkey.register(self.app, spec)

    def setup_updater(self):
        """
        The in-app updater of the frozen Windows build (updater.py, update_ui.py); None when
        running from source. A build without the update token gets a disabled 「檢查更新」.
        """
        self.update_controller = None
        if not app_paths.is_frozen():
            return
        import updater
        from update_ui import UpdateController
        # The channel is read once per run; saving the settings restarts the app.
        upd, reason = updater.from_environment(
            channel=ConfigManager.get_config_value('updates', 'channel'))
        self.update_reason = reason
        self.update_controller = UpdateController(
            self.notify, self.exit_app,
            auto_check=ConfigManager.get_config_value('updates', 'auto_check') is not False,
            upd=upd, reason=reason, parent=self, before_install=self.preserve_model)

    def preserve_model(self):
        """Before the updater runs the app-only MSI (which removes the model of a full install),
        copy the model in use into the models folder when it is the bundled one (rc.5 item 22).
        Runs on the download's worker thread; raises updater.UpdateError to stop the update."""
        models.preserve_bundled_model(
            models.configured_model_path(ConfigManager.get_config_section('model_options')),
            log=ConfigManager.console_print)

    def setup_model_download(self):
        """The 「下載模型」 flow of the 狀態 page (update_ui.ModelController): the same read-only
        token as the updater; a build without it says so in the dialog."""
        import updater
        from update_ui import ModelController
        self.model_controller = ModelController(
            updater.client_from_environment, self.notify, self.on_model_installed, parent=self)

    def on_model_installed(self, path):
        """A model was downloaded: start the engine with it, no restart (the item 3 path)."""
        if ConfigManager.get_config_value('model_options', 'use_api') or \
                ConfigManager.get_config_value('model_options', 'local', 'backend') != 'whispercpp':
            return          # API mode or another engine: the file waits in the models folder
        self.reload_backend()

    def attach_backend_notices(self):
        """Route the whisper.cpp backend's notifications to the tray, pending ones first."""
        set_notifier = getattr(getattr(self, 'local_model', None), 'set_notifier', None)
        if not callable(set_notifier):
            return   # API mode or faster-whisper: no backend notifications
        self.backendNotice.connect(self.notify)
        set_notifier(self.backendNotice.emit)

    def open_log_folder(self):
        """Tray 「開啟記錄資料夾」: the folder with whisper-server.log, created if missing."""
        path = app_paths.log_dir()
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            self.notify(tr(OPEN_LOGS_LABEL), translate('main', 'Cannot create {path}: {error}')
                        .format(path=path, error=e))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.notify(tr(OPEN_LOGS_LABEL), translate('main', 'Cannot open {path}').format(
                path=path))

    def on_window_closed(self):
        """Closing the window hides it to the tray; say once per session where the app went
        (a launch into the tray has already said it)."""
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.notify(TRAY_HINT_TITLE, tr(TRAY_HINT_MESSAGE))

    def show_window(self):
        self.settings_window.bring_to_front()

    def notify(self, title, message):
        """A tray balloon / Windows toast; also logged, since a toast can be missed."""
        print(f'{title}: {message}')
        tray = getattr(self, 'tray', None)
        if tray is not None:
            tray.show_message(title, message)

    def setup_correction_hotkey(self):
        """
        Register correction_popup.hotkey (default Win+Q), falling back to Ctrl+Alt+Q.

        Explorer owns Win+Q until DisabledHotkeys contains Q, so on a stock Windows the
        fallback is the normal first-run outcome. win_hotkey.HotkeyController keeps the
        registration; Settings → Correction popup shows which hotkey is in use and why, and
        offers 「讓 Win+<letter> 可以使用…」 (rc.4: no longer a tray action). The correction
        popup's shortcut table shows the hotkey actually registered.
        """
        from win_hotkey import HotkeyController, WinHotkey, display_hotkey
        from ui.correction_popup import set_active_hotkey
        self.win_hotkey = WinHotkey(self.correction_popup.toggle)
        self.hotkey_controller = HotkeyController(self.win_hotkey, app=self.app, parent=self)
        self.hotkey_controller.changed.connect(
            lambda: set_active_hotkey(self.hotkey_controller.registered))
        self.hotkey_controller.apply(ConfigManager.get_config_value('correction_popup', 'hotkey'))
        self.settings_window.set_hotkey_controller(self.hotkey_controller)
        for spec, reason in self.hotkey_controller.failures:
            print(f'Correction popup hotkey {spec!r} not registered: {reason}')
        active = self.hotkey_controller.registered
        if active is None:
            self.notify(translate('main', 'The correction popup has no hotkey'),
                        translate('main', 'No hotkey could be registered; open the correction '
                                          'popup from the tray icon menu.'))
        elif not self.hotkey_controller.in_use_as_configured():
            header, _variant = self.hotkey_controller.explain()
            self.notify(translate('main', 'Correction popup hotkey: {hotkey}').format(
                            hotkey=display_hotkey(active)),
                        translate('main', '{explanation}. See why, or make it available, in '
                                          'Settings → Correction popup.').format(
                            explanation=header))

    def start_ipc_server(self):
        """
        Listen for `bin/whisper-correct`, which a window-manager key binding runs.

        The popup has to be summoned from outside because this process has no global
        hotkey for it: the key listener is dedicated to the dictation chord.
        """
        name = ipc_name()
        # A crashed previous run leaves its socket file behind, and listen() then fails
        # with "address in use"; remove the stale name first.
        QLocalServer.removeServer(name)
        self.ipc_server = QLocalServer(self)
        # The socket lives in /tmp; restrict it to this user, since any process that can
        # connect can open a window on this user's screen.
        self.ipc_server.setSocketOptions(QLocalServer.UserAccessOption)
        self.ipc_server.newConnection.connect(self.on_ipc_connection)
        if not self.ipc_server.listen(name):
            print(f'Could not listen on local socket {name}: {self.ipc_server.errorString()}')

    def on_ipc_connection(self):
        while self.ipc_server.hasPendingConnections():
            sock = self.ipc_server.nextPendingConnection()
            sock.readyRead.connect(lambda s=sock: self.on_ipc_ready(s))
            sock.disconnected.connect(sock.deleteLater)
            # A client that connects and says nothing must not hold the socket forever.
            # Parented to the socket, so the timer dies with it.
            timeout = QTimer(sock)
            timeout.setSingleShot(True)
            timeout.timeout.connect(sock.abort)
            timeout.start(2000)
            if sock.canReadLine():
                self.on_ipc_ready(sock)

    def on_ipc_ready(self, sock):
        """One request is one line: `open`, or `toggle` (open, or close if already open,
        so one window-manager key both summons and dismisses it). Anything else is
        ignored."""
        if not sock.canReadLine():
            if sock.bytesAvailable() > 64:  # no newline in sight: not our client
                sock.abort()
            return
        line = bytes(sock.readLine()).decode('utf-8', errors='replace').strip()
        if line == 'open':
            self.open_correction_popup()
        elif line == 'toggle':
            self.correction_popup.toggle()
        sock.disconnectFromServer()

    def open_correction_popup(self, prev=None):
        """Open the popup; `prev` is the window the result will be pasted into."""
        self.correction_popup.open_popup(prev)

    def open_correction_popup_from_tray(self):
        # The active window cannot be read reliably here: the click on the tray menu has
        # just moved the pointer (and under focus-follows-mouse, focus) to the panel. The
        # window the last dictation was pasted into is the better guess, since that is
        # where the text being corrected lives. None falls back to the active window.
        self.open_correction_popup(self.input_simulator.target_window_id)

    def paste_correction(self, text, target):
        """Insert corrected text where the dictation went: Shift+Enter replaces the last
        paste in place when that is provably safe, anything else pastes as a dictation."""
        paste_correction(
            self.input_simulator, text, target, self.correction_popup.submission,
            ConfigManager.get_config_value('post_processing', 'add_trailing_space'),
            self.announce_paste)

    def announce_paste(self, kind, message):
        """Say what a correction paste did. The popup has already closed, so the console,
        the tray tooltip and the REC badge are the only places to say it."""
        ConfigManager.console_print(message)
        self.tray_icon.setToolTip(f'WhisperWriter — {message}')
        if self.rec_indicator:
            # Phosphor icons and Fomantic label colours (rc.4; were ↻ / ⎘ glyphs on Material
            # green / orange)
            if kind == 'replaced':
                self.rec_indicator.show_notice(message, theme.GREEN, icon='arrows-clockwise')
            else:
                self.rec_indicator.show_notice(message, theme.ORANGE, icon='copy')

    def create_tray_icon(self):
        """Create the tray icon and its menu (src/tray.py); keep what other code reads."""
        update_controller = getattr(self, 'update_controller', None)
        self.tray = Tray(
            self.app, on_open_window=self.show_window,
            on_correct=self.open_correction_popup_from_tray,
            on_open_logs=self.open_log_folder, on_exit=self.exit_app,
            add_update_actions=(None if update_controller is None else
                                lambda menu: update_controller.add_actions(menu, self.app)),
            log_dir_text=app_paths.log_dir())
        self.tray_icon = self.tray.icon
        self.tray_icons = self.tray.icons
        self.tray.show()

    def update_tray_status(self, status):
        """Show the recording / transcription state in the tray icon and its tooltip."""
        self.tray.set_status(status)

    def cleanup(self):
        if getattr(self, 'ipc_server', None):
            self.ipc_server.close()
        # Released before restart_app starts the next process, which registers it again.
        if getattr(self, 'win_hotkey', None):
            self.win_hotkey.unregister()
        if self.key_listener:
            self.key_listener.stop()
        sampler = getattr(self, 'resource_sampler', None)
        if sampler is not None:
            sampler.close()
        typist = getattr(self, 'typist', None)
        if typist is not None:
            typist.close()
        if self.input_simulator:
            self.input_simulator.cleanup()
        # The whisper.cpp backend owns a whisper-server child process holding the model;
        # stop it before a restart starts the next one (faster-whisper models have no close).
        close = getattr(getattr(self, 'local_model', None), 'close', None)
        if callable(close):
            close()

    def exit_app(self):
        """
        Exit the application.
        """
        self.cleanup()
        QApplication.quit()

    def restart_app(self):
        """Restart the application to apply the new settings."""
        self.cleanup()
        QApplication.quit()
        # A frozen executable is its own interpreter: argv[0] is the exe, not a script.
        args = sys.argv[1:] if getattr(sys, 'frozen', False) else sys.argv
        QProcess.startDetached(sys.executable, args)

    def on_activation(self):
        """
        Called when the activation key combination is pressed.
        """
        # Grace window: the foot pedal's switch bounces and sometimes fires twice, which in
        # press_to_toggle started a recording and stopped it again at once (user, 2026-10-23).
        # Any activation within ACTIVATION_GRACE_S of the last accepted one is ignored.
        now = time.monotonic()
        if now - self._last_activation < ACTIVATION_GRACE_S:
            ConfigManager.console_print('Ignored a repeated activation inside the grace window.')
            return
        self._last_activation = now

        if getattr(self, '_backend_reloading', False):
            # no engine until the rebuild is done; say so instead of recording into nothing
            self.notify(TRAY_HINT_TITLE, tr(ENGINE_RELOADING))
            return

        if self.local_model is None and models.model_missing(
                ConfigManager.get_config_section('model_options')):
            # an app-only install before the first download (rc.5 item 22): say what to do
            # instead of recording into nothing; API mode never gets here
            self.notify(TRAY_HINT_TITLE, models.no_model_notice())
            return

        if self.result_thread and self.result_thread.isRunning():
            recording_mode = ConfigManager.get_config_value('recording_options', 'recording_mode')
            if recording_mode == 'press_to_toggle':
                self.result_thread.stop_recording()
            elif recording_mode == 'continuous':
                # Finish the segment being said and transcribe everything queued.
                self.result_thread.stop_recording()
            return

        # Capture the paste target before the status window appears and steals focus.
        if self.input_simulator:
            self.input_simulator.remember_target_window()

        self.start_result_thread()

    def on_deactivation(self):
        """
        Called when the activation key combination is released.
        """
        if ConfigManager.get_config_value('recording_options', 'recording_mode') == 'hold_to_record':
            if self.result_thread and self.result_thread.isRunning():
                self.result_thread.stop_recording()

    def start_result_thread(self):
        """
        Start the result thread to record audio and transcribe it.
        """
        if self.result_thread and self.result_thread.isRunning():
            return

        if ConfigManager.get_config_value('recording_options', 'recording_mode') == 'continuous':
            self.result_thread = ContinuousRecorder(self.local_model)
        else:
            self.result_thread = ResultThread(self.local_model)
        # Connected unconditionally: with the status indicator off the tray icon is the ONLY
        # status feedback, and when the indicator is shown this is merely harmless duplication.
        self.result_thread.statusSignal.connect(self.update_tray_status)
        self.result_thread.statusSignal.connect(self.note_status)
        if self.rec_indicator:
            self.result_thread.statusSignal.connect(self.rec_indicator.updateStatus)
            self.result_thread.levelSignal.connect(self.rec_indicator.push_level)
        self.result_thread.resultSignal.connect(self.on_transcription_complete)
        # An engine rebuild asked for while this recording runs happens when it is over.
        self.result_thread.finished.connect(self.reload_backend_if_pending)
        self.result_thread.start()

    def stop_result_thread(self):
        """
        Stop the result thread.
        """
        if self.result_thread and self.result_thread.isRunning():
            self.result_thread.stop()

    def on_transcription_complete(self, result):
        """
        When the transcription is complete, type the result and start listening for the activation key again.
        """
        since, self._transcribing_since = getattr(self, '_transcribing_since', None), None
        if since is not None:
            self.last_transcription_s = time.monotonic() - since
        # Off the GUI thread (rc.6 item 17): typing a result takes about a second per 200
        # characters, and the REC label's waveform froze for all of it. The worker types the
        # results one at a time, in the order they arrived.
        self.typist.submit(self.input_simulator.typewrite, result)
        # index.tsv already has the new line (logged before the result was emitted), so an
        # open correction popup can show it now rather than on its next open.
        self.correction_popup.refresh()

        if ConfigManager.get_config_value('misc', 'noise_on_completion'):
            if AudioPlayer is None:
                ConfigManager.console_print(
                    'noise_on_completion is enabled but audioplayer is unavailable; skipping beep.'
                )
            else:
                AudioPlayer(os.path.join('assets', 'beep.wav')).play(block=True)

        # A continuous session delivers many results and ends by itself: nothing to restart.
        if ConfigManager.get_config_value('recording_options', 'recording_mode') != 'continuous':
            self.key_listener.start()

    def run(self):
        """
        Start the application.
        """
        sys.exit(self.app.exec())


if __name__ == '__main__':
    import app_paths
    # Frozen Windows build: per-user config under %APPDATA%, log file, cwd = bundle dir.
    # A no-op when run from the source tree.
    frozen_paths = app_paths.prepare_frozen_environment()
    if '--selftest' in sys.argv:
        # Headless check of config + backend + post-processing, used by CI (no GUI).
        import selftest
        sys.exit(selftest.main(sys.argv[1:]))
    if '--update-check' in sys.argv:
        # CI dry run of the updater with the build's own token: lists releases, never downloads.
        import updater
        sys.exit(updater.cli_main(sys.argv[1:]))
    # A config seeded from the bundled defaults just now = the MSI's first run: open the window.
    app = WhisperWriterApp(config_seeded=bool(frozen_paths and frozen_paths.get('seeded')))
    app.run()
