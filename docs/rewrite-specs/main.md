# Behavioural specification: `src/whispernib/main.py`

Status: written 2026-12-06 for the clean-room rewrite (rc.8, GitHub issue #2). This document
describes what the module must do, in our own words, so that a new implementation can be written
without reading the current one. The executable form of this document is
`tests/rewrite_specs/test_main_spec.py`; where the two disagree, the tests win and this text must
be fixed. (§21 records the removal of the old `run.py` launcher.)

Module names in this document (`main`, `tray`, `ui.theme`, ...) are relative to the
`whispernib` package since #18: `main` is `whispernib.main`, and tests patch
`whispernib.<module>.<name>`.

Items marked **[QUIRK]** describe current behaviour that looks unintended or fragile. The rewrite
must reproduce them unless the user decides otherwise; each is pinned by a test, or, where a test
would have to hang or touch a real platform, described here only.

Two things are not part of this specification and must not be carried over: the file contains
one import that nothing uses (a keyboard `Controller` from pynput) and one local variable that is
assigned and never read (the model path read from `model_options.local` during component
start-up). Neither has an observable effect.

## 1. Purpose

`main.py` is the application's entry point and its glue. Run as the program (`python -m whispernib
[args]` with `src/` on the path, working directory = the repository root, or the bundle directory
in the frozen Windows build; `whispernib/__main__.py` runs this module as `__main__`) it:

- starts the Qt application, the theme, the interface language and the one application window;
- builds every component (key listener, input simulator, typing worker, recording-label overlay,
  correction popup, transcription engine, tray, updater, model-download flow) and wires them to
  each other;
- turns activation-key presses into recordings (one `ResultThread` or one `ContinuousRecorder`
  per recording) and routes their status and results to the tray, the REC label, the typing
  worker and the popup;
- listens on a per-user local socket so that `bin/whisper-correct` can open or toggle the
  correction popup from a window-manager key binding;
- reacts to the settings window's "settings applied" signal (nudge the activation chord, show or
  hide the REC label, rebuild the transcription engine in place);
- shuts down and restarts itself on request;
- offers two headless command-line modes, `--selftest` and `--update-check`, for CI.

**Single instance (changed in 0.2.1, issue #5).** rc.8 pinned "no single-instance guard" as a
[QUIRK]: a second copy started normally and took over the correction-popup socket name. Users
then got two tray icons, the model loaded twice on the GPU and every dictation typed twice. Now
a GUI launch first claims a per-user atomic lock (`single_instance.claim()`, §18). Only the
holder builds the application. Any other launch wakes the holder through the correction socket
(`show`, §10) and exits. Design and evidence: `docs/single-instance-design.md`. "IPC" in this
document always means the correction-popup socket.

## 2. Dependencies and the module-level names tests patch

`main.py` imports (and the tests patch, on the `main` module, so each of these names must exist
at module level and be the object actually used at call time):

| name in `main` | what it is | used for |
|---|---|---|
| `time` | the `time` module | only `time.monotonic()` (clocks, grace window, stopwatch); tests replace the whole name with an object that has just `monotonic` |
| `os`, `sys`, `re`, `threading` | stdlib modules | paths and `sys.argv`/`sys.platform`/`sys.executable`/`sys.frozen`; one regex split on a file name; the worker thread |
| `ConfigManager` | `utils.ConfigManager` | see §2.1 |
| `QApplication`, `QObject`, `QProcess`, `QTimer`, `QUrl`, `Signal`, `Slot`, `QIcon`, `QDesktopServices`, `QLocalServer` | PySide6 classes | as described per function |
| `AppWindow` | `ui.app_window.AppWindow` | the one window |
| `apply_theme` | `ui.theme.apply_theme` | called with the application object |
| `theme` | the `ui.theme` module | `theme.GREEN`, `theme.ORANGE` colour tokens |
| `Chime` | `audio_player.Chime` | completion sound |
| `Tray`, `tray_tooltip`, `CORRECT_LABEL`, `EXIT_LABEL`, `OPEN_LOGS_LABEL`, `SETTINGS_LABEL`, `TRAY_STATES` | `tray` module | **must stay importable from `main`** (the same objects as in `tray`) |
| `KeyListener` | `key_listener.KeyListener` | activation key |
| `InputSimulator` | `input_simulation.InputSimulator` | typing / pasting |
| `OrderedWorker` | `typing_worker.OrderedWorker` | typing off the GUI thread |
| `ResultThread`, `ContinuousRecorder` | `result_thread` classes | one recording each |
| `RecIndicator` | `ui.rec_indicator.RecIndicator` | the floating REC label |
| `CorrectionState`, `CorrectionPopup` | `ui.correction_panel` / `ui.correction_popup` | the popup |
| `ResourceSampler` | `ui.status_page.ResourceSampler` | the status page's sampler |
| `create_local_model` | `transcription.create_local_model` | building the engine (called with no arguments) |
| `paste_correction` | `correction_paste.paste_correction` | inserting corrected text |
| `ipc_name` | `correction_ipc.ipc_name` | the socket name |
| `app_paths`, `i18n`, `load_times`, `models` | modules | see per function |
| `single_instance` | module (0.2.1) | `claim`, `release`, the `show` request and its answer; tests patch `single_instance.claim` / `.release` on that module |
| `Modal` | `ui.widgets.modal.Modal` | the not-responding report (§18) |
| `report_not_responding`, `report_cannot_wake` | module functions | §18 |
| `translate`, `QT_TRANSLATE_NOOP` | `i18n` functions | texts |

Lookups that happen **inside functions, at call time, through the owning module** (so a test can
patch the attribute on that module and the new code must see it): `update_ui.UpdateController`,
`update_ui.ModelController`, `updater.from_environment`, `updater.client_from_environment`,
`updater.cli_main`, `key_capture.ListenerCaptureSource`, `win_hotkey.WinHotkey`,
`win_hotkey.HotkeyController`, `win_hotkey.display_hotkey`,
`ui.correction_popup.set_active_hotkey`, `sound_devices.list_input_devices`,
`app_info.mode_text`, `selftest.main`, `app_paths.prepare_frozen_environment`. These modules are
imported lazily on purpose: the packaging spec lists several of them as hidden imports precisely
because they are not imported at the top of `main.py`, and the Windows-only ones must not be
imported on other platforms.

### 2.1 What `main.py` calls on `utils.ConfigManager` (class-level calls)

`utils` is specified elsewhere; this is exactly what `main.py` needs from it:

- `ConfigManager.initialize()` — once, in the constructor (also hands the configured folders to
  `app_paths`).
- `ConfigManager.config_file_exists()` — once, in the constructor, unless the config was seeded.
- `ConfigManager.get_config_value(*keys)` with these key paths (a missing value comes back as
  `None`): `('misc','ui_language')`, `('misc','status_indicator')`, `('misc','noise_on_completion')`,
  `('model_options','use_api')`, `('model_options','local','backend')`,
  `('recording_options','activation_key')`, `('recording_options','recording_mode')`,
  `('updates','channel')`, `('updates','auto_check')`, `('correction_popup','hotkey')`,
  `('post_processing','add_trailing_space')`.
- `ConfigManager.get_config_section('model_options')` — returns a dict (possibly empty or
  `None`); `main.py` reads `use_api`, `local` (`backend`, `model_path`, `model`, `device`),
  `api` (`model`) and `whispercpp` (via `models.configured_model_path`) from it.
- `ConfigManager.console_print(text)` — the console log (printed only when
  `misc.print_to_terminal` is on). Wording of these lines is free.

Values are read at the moment they are needed, never cached: tests change the configuration
between calls.

## 3. Public interface

Everything other modules, tests or tools use (found with `rg` over `src/`, `tests/`, `tools/`,
`bin/`, 2026-12-06):

**Module level:** `WhisperWriterApp`, `ACTIVATION_GRACE_S`, `activation_grace_s(min_duration_ms)`,
`keep_running_without_windows(app)`,
`tr(text)`, the text constants of §5 (`TRAY_HINT_TITLE`, `TRAY_HINT_MESSAGE`,
`LAUNCH_HINT_MESSAGE`, `ENGINE_RELOADED`, `ENGINE_FAILED`, `ENGINE_RELOADING`, `CHIME_FAILED`,
`API_DEVICE`, `NO_UPDATER_REASON`), and the re-exported names of §2.

**`class WhisperWriterApp(QObject)`.** Signals: `backendNotice(str, str)` and `guiJob(object)`.
Class attribute `_tray_hint_shown = False`. Constructor `WhisperWriterApp(config_seeded=False)`.
Methods (all take only `self` unless a parameter is shown), grouped as the sections below:

- construction/window: `__init__`, `connect_window`, `initialize_components`, `attach_window`,
  `show_window`, `on_window_closed`, `notify(title, message)`;
- settings: `on_settings_applied(level, paths)`, `apply_status_indicator`;
- engine rebuild: `reload_backend`, `reload_backend_if_pending`, `rebuild_backend`,
  `_build_engine(old)`, `_engine_rebuilt(model, error)`, `_show_reloading(reloading,
  last_seconds=None)`, `_run_off_gui(work, done)`, `_connect_gui_jobs`, `_on_gui(job)`,
  `_run_gui_job(job)` (a Qt slot taking one object);
- first engine (#50): `load_engine`, `_load_first_engine`, `_engine_loaded(model, error)`,
  `_record_first_load(model)`, `when_engine_ready(callback)`, `announce_engine_loading`; module
  functions `log_startup_phase(phase, detail='')`, `_engine_load_detail(model)`,
  `_close_engine(model)`, `_run_logged(what, function)` and `_tray_status_if_any(host, status)`
  (module functions, so stub hosts that borrow `_engine_rebuilt` need nothing new);
- facts: `runtime_facts`, `status_facts`, `note_status(status)`,
  `note_transcription_timing(timing)`;
- hotkeys: `attach_key_capture`, `suspend_correction_hotkey`, `resume_correction_hotkey`,
  `setup_correction_hotkey`, `watch_elevated_windows`;
- updater/models: `setup_updater`, `preserve_model`, `setup_model_download`,
  `on_model_installed(path)`, `attach_backend_notices`;
- misc UI: `open_log_folder`, `open_correction_popup(prev=None)`,
  `open_correction_popup_from_tray`, `paste_correction(text, target)`,
  `announce_paste(kind, message)`, `create_tray_icon`, `update_tray_status(status)`;
- IPC: `start_ipc_server`, `on_ipc_connection`, `on_ipc_ready(sock)`;
- lifecycle: `cleanup`, `exit_app`, `restart_app`, `run`;
- recording: `on_activation`, `on_deactivation`, `start_result_thread`, `stop_result_thread`,
  `on_transcription_complete(result)`.

Method names are public in the sense that **other test files borrow them**: they create an
instance with `WhisperWriterApp.__new__` (no constructor), or build a stub object and assign
`WhisperWriterApp.on_activation` etc. to it, and give it only a few attributes. A rewrite must
therefore keep these method names, keep each method dependent only on the attributes listed in
§4 (using the stated defaults where an attribute may be missing), and call the other methods of
the same object through `self.<name>` (tests replace those with Mocks on the instance). In
particular the methods that start with an underscore in §3 are part of the contract too.

**Callers outside `main.py`:** `tools/stall_probe.py` (builds a host with `__new__`, runs
`initialize_components`, `start_result_thread`, `on_transcription_complete`, replaces
`start_ipc_server`, `create_tray_icon`, `setup_updater`, `notify`); `bin/whisperwriter` (execs
`python -m whispernib "$@"` from the repository root, `PYTHONPATH` = `src/`); the PyInstaller
spec (entry script `src/whispernib/__main__.py`); `bin/whisper-correct` (the socket client of §10). Other test files:
`test_window_lifecycle`, `test_apply_dispatch`, `test_activation_grace`, `test_no_model`,
`test_continuous_recording`, `test_status_wiring`, `test_reload_overlay`, `test_model_download`,
`test_updater`, `test_chime`, `test_tray`, `test_theme`, `test_status_indicator`,
`test_apply_metadata`, `test_rc4d_misc`, `test_correction_popup`, `test_winq_settings`,
`test_i18n_coverage`, `test_stall_probe`.

## 4. State carried on the object

| attribute | set by | meaning / default when a method reads it from a bare object |
|---|---|---|
| `app` | constructor | the `QApplication` |
| `settings_window` | constructor (`None`), then `_ensure_settings_window()` | the one window; **`None` until it is built** (#69: after the tray, §8.1). Methods that need it call `_ensure_settings_window()`; those that only push state to it (`_show_reloading`, `refresh_model_review`, …) read it with a default and skip a window that is not there yet |
| `correction_popup` | constructor (`None`), then `_ensure_correction_popup()` | the floating popup; `None` until built, like the window (§8.1) |
| `chime` | constructor | the completion sound player |
| `load_times` | constructor | store of how long each model took to load; **optional**: code reads it with a default of "none" |
| `result_thread` | initialize | the current recording thread or `None`; read directly |
| `_last_activation` | initialize | monotonic time of the last accepted activation, initially minus infinity; read directly |
| `local_model` | initialize (`None`, before the listener exists) / `_engine_loaded` / rebuild | the engine or `None`; read directly by activation and thread start, with a default of `None` by the fact methods and `attach_backend_notices` |
| `_engine_loading` | initialize (**True**, before the listener exists) / `load_engine` / `_engine_loaded` | True until this run's first engine has arrived (#50, §9.1); **read with default False** by `on_activation`, `on_deactivation`, `reload_backend`, `when_engine_ready`, `status_facts` |
| `_engine_ready_callbacks` | initialize / `when_engine_ready` / `_engine_loaded` | callables waiting for the first engine; emptied when it arrives |
| `_engine_error` | initialize / `_engine_loaded` / `_engine_rebuilt` | the exception of the last failed engine build (first load or rebuild), `None` once one succeeds; default `None`; while set, an activation shows it (§17.1 rule 4) |
| `_engine_lock`, `_arriving_engine` | initialize / `_load_first_engine` / `_engine_loaded` / `cleanup` | hand-over of the first engine between its worker and `cleanup()` (§9.1); a missing lock means a fresh one per use (stub hosts) |
| `_first_load_key`, `_first_load_started` | `load_engine` | model key and start time of the first load, for `load_times` (§9.1); default none |
| `_shutting_down` | `cleanup` | Exit or restart was chosen; an engine arriving afterwards is closed, not adopted; default False |
| `key_listener`, `input_simulator`, `typist`, `correction_popup`, `resource_sampler`, `rec_indicator` | initialize | collaborators; `rec_indicator` is `None` when the label is off; `typist`, `resource_sampler`, `ipc_server`, `win_hotkey` are read with a default of "none" by `cleanup` |
| `ipc_server`, `tray`, `tray_icon`, `tray_icons`, `update_controller`, `update_reason`, `model_controller`, `win_hotkey`, `hotkey_controller` | their setup methods | see the sections; `tray` and `update_controller` are read with a default of none |
| `_backend_reloading` | initialize / rebuild | True while a rebuild runs; **read with default False** by `on_activation`, `status_facts`; read directly by `reload_backend` |
| `_backend_reload_pending` | initialize / reload / rebuild | a rebuild was asked for while busy; read with default False by `reload_backend_if_pending` |
| `last_transcription_s` | initialize / `note_transcription_timing` | seconds the last transcription took (measured by the recorder around its `transcribe()` call), or `None`; default `None` where read |
| `last_audio_s` | `note_transcription_timing` | length in seconds of the audio that transcription was given (the take, or one continuous-mode segment); the status page divides the time by the 30 s windows it started (0.2.1 #8, #26); default `None` where read |
| `last_output_tokens` | `note_transcription_timing` | how many tokens the transcribed text is in the active model's vocabulary, `None` when there is no tokenizer for it (API mode included); the status page's token rate (#26); default `None` where read |
| `_gui_job_connected` | initialize / `_run_off_gui` | the worker-to-GUI signal is connected; default False |
| `_tray_hint_shown` | constructor / `on_window_closed` | the "still in the tray" hint was given this session (instance flag shadowing the class default) |
| `_suspended_hotkey` | `suspend_correction_hotkey` | the hotkey spec to restore; default none |
| `_reload_key`, `_reload_started` | `rebuild_backend` | which model is loading and since when (monotonic seconds); read with defaults of none |
| `_clock` | nobody (a test seam) | **optional** instance attribute: a zero-argument callable used instead of `time.monotonic` to time a rebuild; tests set it |

## 5. Constants and texts

- `ACTIVATION_GRACE_S = 0.5` (seconds).
- `TRAY_HINT_TITLE = 'WhisperWriter'` — also the title of every notice raised by `main.py`
  except where §§6–12 give another.
- `NO_UPDATER_REASON = 'not a frozen build'` — passed untranslated to the window when there is no
  updater and no reason was given.
- The following English source strings are **lookup keys of the translation catalogue**
  (`translations/whispernib_*.ts`, context `main`); the exact words are therefore load-bearing
  and must be reproduced letter for letter, and each must be translated at the moment it is shown
  (not when defined): `TRAY_HINT_MESSAGE` = "WhisperWriter is still running in the tray; choose
  Exit in the tray menu to quit"; `LAUNCH_HINT_MESSAGE` = "WhisperWriter is running in the tray:
  press the recording hotkey to dictate. Click the tray icon or choose "Settings" to open the
  window; choose Exit to quit."; `ENGINE_RELOADED` = "The transcription engine now follows the
  new settings."; `ENGINE_FAILED` = "The transcription engine could not be loaded: {error}";
  `ENGINE_RELOADING` = "The transcription engine is reloading; try again in a moment.";
  `ENGINE_LOADING` = "The model is loading; please wait." (#50, zh-TW 「模型載入中，請稍候」;
  shown with the REC label icon `ENGINE_LOADING_ICON = 'dots-three-circle'`);
  `CHIME_FAILED` = "The completion sound cannot be played ({reason}); this is shown once";
  `API_DEVICE` = "API (a remote server)". Further keys used inline (same context, same rule):
  "Cannot create {path}: {error}", "Cannot open {path}", "The correction popup has no hotkey",
  "No hotkey could be registered; open the correction popup from the tray icon menu.",
  "Correction popup hotkey: {hotkey}", "{explanation}. See why, or make it available, in
  Settings › Correction.". Placeholders are filled with `str.format` keywords.
- `tr(text)` translates `text` in context `main`. The definitions use the `QT_TRANSLATE_NOOP`
  marker so the lupdate tool finds them.
- Static scans (`tests/test_i18n_coverage.py`) read the source of this file: every user-visible
  string handed to a notice or Qt text setter must pass through `translate()` /
  `tr()` / a `QT_TRANSLATE_NOOP` constant, except the two literals `'WhisperWriter'` (the
  program name as a notice title) and `'WhisperWriter — '` (the program name before a
  translated message, see `announce_paste`); and no string literal containing a Han character
  may appear outside a translation call or docstring.
- Other source-text scans (kept working by the rewrite): `tests/test_tray.py` parses `main.py`
  and requires methods named `create_tray_icon` and `update_tray_status` whose bodies (not
  counting a docstring) are at most six statements and do not mention `QMenu`, `QAction`,
  `QSystemTrayIcon` or `QIcon`; `tests/test_chime.py` requires the text `self.chime = Chime(` and
  `self.chime.failed.connect(` to occur in the file, and no `import audioplayer` /
  `from audioplayer`; `tests/test_winq_settings.py` requires `create_tray_icon` to appear and
  forbids the old `enable_win_q_action` name.

## 6. Import-time behaviour

On a platform that has `signal.SIGUSR1` (not Windows), importing the module registers
`faulthandler` so that this signal dumps the stack of every thread to stderr without stopping the
process (`faulthandler.register(signal.SIGUSR1, all_threads=True)`). On other platforms nothing
is registered. (Purpose: diagnosing a hang of a live service; `systemctl --user kill -s USR1
--kill-whom=main whisperwriter.service`.)

This may not be moved after the Qt imports or made unconditional. (Until 0.5.0 the module also
imported `ctranslate2` before Qt on Windows; it went with that engine, #272.)

## 7. Construction: `WhisperWriterApp(config_seeded=False, guest=False)`

Steps, in this order (the test records the order):

1. `super().__init__()`, then the start-up timing line `app start` (§9.2); `guest` (default
   `False`) is kept as `self.guest` (§10); the
   application object is `QApplication.instance()` when one exists (Qt allows only one per
   process; `single_instance.claim()` shuts down the `QCoreApplication` it makes while it waits
   for the lock, #57). Otherwise create `QApplication(sys.argv)`. Keep it as `app`. Its `aboutToQuit`
   is connected to `_about_to_quit` (§16, #281), and `_end_window` is
   `_window_that_hears_the_end()` (#248; `None` except on Windows): a `QWindow` that is created and
   never shown.
2. `apply_theme(app)` — before any window exists, so widgets are created with the theme font.
3. `keep_running_without_windows(app)` (module function: `app.setQuitOnLastWindowClosed(False)`;
   closing a window never ends the program, only the tray's Exit does).
4. `app.setWindowIcon(QIcon(<relative path 'assets/whispernib-logo.png'>))`, built with `os.path.join`.
   **[QUIRK]** the path is relative to the working directory, unlike the tray's icons, which
   resolve against the bundle directory; the program relies on being started from the repository
   (or bundle) root.
5. `ConfigManager.initialize()`, then, except for a guest, `shipped_files.repair()` (#252: a whisper.cpp
   path that does not exist gives way to the shipped file, before any engine is built; a failed build
   with whisper-server missing and none shipped is notified with the missing-file text instead of
   `ENGINE_FAILED`), then `_prepare_api_key()` (#48: moves a plaintext key of an
   earlier version into the credential store and warms the key cache; it reads the configuration
   and never raises), then `models.ensure_models_dir()` (0.2.1 #63: the models folder
   exists from the start; a failure is printed, never raised).
6. `chime = Chime(self)`; connect its `failed` signal (argument: a reason string) to a function
   that calls `self.notify(TRAY_HINT_TITLE, <CHIME_FAILED translated, formatted with reason>)`.
   The lookup of `self.notify` happens when the signal fires.
7. Interface language: `i18n.apply(<misc.ui_language>, app)` returns the language actually
   installed; print one console line (to stdout, via `print`) containing that language code.
   Then the timing line `Qt ready` (§9.2).
8. `first_run = config_seeded or not ConfigManager.config_file_exists()`. With `config_seeded`
   true the file lookup is **not** made.
9. `settings_window = None` and `correction_popup = None` (#69: both are built after the tray, §8.1).
10. `load_times = load_times.LoadTimes(app_paths.load_times_path())`.
11. `self.initialize_components()`.
12. If `first_run`: print one console line saying that no configuration file was found and the
    defaults are in use, then `self.show_window()` (which builds the window on the spot); `_tray_hint_shown` stays false (so the
    first window close will give the hint, §8). Otherwise: `_tray_hint_shown = True` and
    `self.notify(TRAY_HINT_TITLE, tr(LAUNCH_HINT_MESSAGE))` — the program starts in the tray and
    says so once.

## 8. The window

- `connect_window()`: `settings_window.settings_closed` → `on_window_closed`;
  `settings_applied` → `on_settings_applied`; `restart_requested` → `restart_app`;
  `correctionPopupRequested` → `open_correction_popup_from_tray`. (Connected to the bound
  methods, looked up when `connect_window` runs.) A window that has them also gets (#254)
  `set_recording_provider(self._dictation_under_way)`, and `watch_place_windows(window)`: its
  `place_windows_changed` → `name_own_targets`, its `destroyed` → `forget_own_targets` (no names).
- `attach_window()` hands the window its providers: `set_runtime_provider(self.runtime_facts)`,
  `set_log_folder_opener(self.open_log_folder)`, `set_status_provider(self.status_facts)`,
  `set_resource_sampler(self.resource_sampler)`; `set_model_controller(model_controller)` (the
  Model tab's model list reads and drives it, 0.2.1 #65); and calls `set_update_controller(controller, '')` when
  `update_controller` (default none) is not none, else
  `set_update_controller(None, <update_reason or NO_UPDATER_REASON>)` where a missing or empty
  `update_reason` falls back to the constant.
- `show_window()` calls `_ensure_settings_window().bring_to_front()`.

### 8.1 Building the window after the tray (#69)

On Windows B the tray appeared 3 s after "Qt ready", 2.4 s of it building `AppWindow()` and
0.44 s `CorrectionPopup`. Neither is needed to show the tray, so:

- `_ensure_settings_window()`: returns `settings_window` when there is one; else builds
  `AppWindow()`, runs `connect_window()` and, when the components exist
  (`_components_ready`, set by `initialize_components`), `_attach_built_window()`; prints the
  timing line `settings window ready` (§9.2).
- `_attach_built_window()`: `attach_key_capture()`, `attach_window()`, the hotkey controller
  (`window.set_hotkey_controller`, when `setup_correction_hotkey` made one), the load state the
  window missed (`_show_reloading` is remembered in `_reloading_state` and replayed), and
  `refresh_model_review()` once the first engine has arrived.
- `_ensure_correction_popup()`: returns `correction_popup` when there is one; else makes sure
  the window exists (the popup shares its `correction_state`), builds
  `CorrectionPopup(state=<that state if it is a CorrectionState, else None>)`, connects
  `paste_requested` to `paste_correction`, sets `popup.target_for = input_simulator.target_for`
  (#254: the window it was opened over is noted as a dictation's is) and
  `last_paste.popup_active = popup.in_use`, and prints `correction popup ready`.
- `_build_deferred()` (queued by `_schedule_deferred_build()` at the end of `_engine_loaded`,
  once, with `QTimer.singleShot(0, ...)`, when `initialize_components` left
  `_deferred_build_pending` set): the watch for pauses (#332), then `_start_idle_queue()` (#409):
  `idle_queue.IdleQueue` makes the window (`_settings_window_in_pieces()`: `AppWindow(at_once=False)`,
  then `build_piece()` until it says False), builds the correction popup, and lays out the window and
  its slow pages (`AppWindow.quiet_jobs`), all in short pieces and only while `update_blockers.find`
  names nothing. Then it makes the 「逐字稿」 page without its rows (`_transcripts_page_in_pieces()`):
  its store, queue, keeper and view wait in `_transcripts_parts`, no file is changed and no transcript
  read, and `transcripts_view`, `transcripts_store` and the others do not exist before
  `_ensure_transcripts_view()` takes them at the first opening. That makes what is missing, repairs the
  recordings of the last run, lets the view read the list (`begin()`) and then hands the finished
  recordings to the keeper. The last job hands the reading of the candidates' dictionary to its worker
  (`correction_panel.prepare_candidates`, #373). The window begins at once (`first_at_once`); what comes after it also needs 2 s
  without a key or the mouse in our windows. While the window is being made
  `settings_window` stays None; `_ensure_settings_window()` ends the one that was begun. **After the first
  engine, never during its load**: built while whisper-server loaded the model, the window cost
  Windows B 5 s of model load (2.7 s to 8.0 s: the GUI thread's Python work holds the GIL that
  the loader thread and whisper-server's log reader need) and the engine's hand-over, a queued
  GUI job, waited behind it. A launch
  that needs the window earlier (first run, a tray click, a wake request) builds it there; the
  queue then finds it built. Whoever needs the popup before its quiet moment builds it there.
- Nothing may see `None`: `open_correction_popup`, `toggle_correction_popup` (IPC `toggle` and
  the Windows hotkey) and `redownload_failed_model` go through the `_ensure_*` methods;
  `on_transcription_complete` skips `popup.refresh()` for a popup not built yet (it reads the
  history when it is).
- `on_window_closed()`: if `_tray_hint_shown` is false, set it true on the object (not on the
  class) and `notify(TRAY_HINT_TITLE, tr(TRAY_HINT_MESSAGE))`; otherwise do nothing. So the hint
  is given at most once per session and never after a launch that already said it.
- `notify(title, message, on_click=None)`: print `"<title>: <message>"` to stdout (a toast can be
  missed, so it is also logged), then `tray.show_message(title, message)` if the object has a
  `tray` that is not none; with an `on_click` (#144) it is passed on as a third argument.

## 9. Component start-up: `initialize_components()`

Order (pinned by a recorded-order test). **Changed in 0.2.1 (#50)**: until then the engine
was built synchronously at step 6, before the tray, so the tray icon appeared only once the
model was loaded (2–14 s on Windows B, longer on a CPU) and the user could not tell whether the
program was starting at all. Now the tray comes up first, in a `loading` state, and the engine
is built last, on a worker thread (§9.1).

1. State fields get their initial values: `_backend_reload_pending = False`,
   `_backend_reloading = False`, `last_transcription_s = None`,
   `_gui_job_connected = False`, then `self._connect_gui_jobs()` (the `guiJob` connection is
   made here, on the GUI thread and before the listener exists: `_on_gui` runs on the listener
   thread and never connects, since a check-then-connect from two threads could connect twice
   and run every job twice — code review round 2); `_engine_loading = True` (a chord delivered
   before `load_engine()` must get the loading notice, not a recording that builds an engine of
   its own on the recorder thread — round 2), `_engine_ready_callbacks = []`,
   `_engine_error = None`, `_engine_lock = threading.Lock()`, `_arriving_engine = None`.
2. `resource_sampler = ResourceSampler(parent=self)`; `input_simulator = InputSimulator()`;
   `typist = OrderedWorker('typing', on_error=...)` (typing runs off the GUI thread; 0.3.0 #69:
   a job that raises is reported to `error_log` as a failed paste, stage `paste`, through
   `on_error`; the error log's listener, registered right after, shows the toast and the label's
   reason: see "Failures" below).
3. **`result_thread = None`, `_last_activation = -inf` and `local_model = None` are set before
   the key listener is created**: the listener can deliver a chord from the moment it exists
   (an explicitly configured backend — both shipped templates say `input_backend: pynput` — is
   started by `KeyListener`'s own constructor, the [QUIRK] of key_listener.md §5.2), and
   `on_activation` reads all three. 0.2.0 set `local_model` only after building the engine, and
   a chord pressed during the load raised `AttributeError` in the pynput callback (#50).
4. `key_listener = KeyListener(on_gui=self._on_gui)`: an import of evdev does not hold up the tray. It
   begins with `key_listener.import_evdev()`, right after "tray shown" is logged, and the backend listens
   after it (#426, key_listener.md §5.1). Callbacks by name: `"on_activate"` →
   `self.on_activation`, `"on_deactivate"` → `self.on_deactivation`. The input simulator keeps a
   `last_paste` tracker; set `last_paste.monitor_ok` to a zero-argument function returning
   whether the listener's current backend (`key_listener.active_backend`, may be none) has a
   truthy `reports_activity` attribute and is not saying `listening` is false (a backend with no
   `listening` attribute counts as listening; #84: monitor_ok is true only while the listener
   really runs) (missing attribute or no backend → `False`, always a
   real `bool`); register `last_paste.on_activity` as callback `"on_activity"`.
5. (until #69 `self.attach_key_capture()`; it now runs in `_attach_built_window()`, §8.1, since
   it needs the window.)
6. `key_listener.start()` (once). Before the engine exists, deliberately: a chord pressed while
   it loads gets the "model is loading" notice (§17.1 rule 2) instead of nothing.
7. `rec_indicator = None`, then `self.apply_status_indicator()`.
8. (until #69 the `CorrectionPopup` was built here, sharing the window's 「修正」 state; it is now
   `_ensure_correction_popup()`'s, §8.1: `CorrectionPopup(state=<settings_window.correction_state
   if it is a CorrectionState instance, else None>)`, `paste_requested` connected to
   `self.paste_correction`, `last_paste.popup_active = correction_popup.in_use` — the
   attribute itself, not its value.)
9. `self.start_ipc_server()` — so a second launch is answered (and wakes this one) while the
   model still loads.
10. In this order: `setup_updater()`, `setup_model_download()`, `create_tray_icon()`,
    `update_tray_status('loading')` (tooltip 「WhisperWriter — 載入模型中…」, the idle logo),
    then the timing line `tray shown` (§9.2), then `_announce_update` (§14).
11. On `sys.platform == 'win32'` only: `watch_elevated_windows()` (#159), then
    `setup_correction_hotkey()` (after the tray, so what they find can be announced as a notice;
    neither needs the engine). Its hotkey calls
    `toggle_correction_popup`, which builds the popup when it is not there yet.
12. `_components_ready = True`; when a window already exists (handed in), `_attach_built_window()`
    at once (§8.1); `_deferred_build_pending = True` (`_engine_loaded` queues the build).
13. `self.load_engine()` (§9.1) — last; `initialize_components` returns without waiting for it.

### 9.1 The first engine: `load_engine()` and `_engine_loaded(model, error)` (#50)

- `load_engine()`: `_engine_loading = True`; `_first_load_key = load_times.model_key(<model_options
  section>)`, `_first_load_started = clock()` (clock as in §11.4);
  `self._show_reloading(True, <load_times.get(_first_load_key) if there is a store, else None>)`
  (the window's overlay and status page show the first load like a rebuild — round 2); then
  `self._run_off_gui(self._load_first_engine, self._engine_loaded)`. The GUI thread never waits.
- `_load_first_engine()` (worker thread): `model = self._build_engine(None)` — the rebuild's
  builder (§11.5): OpenCC is warmed, API mode yields `None`, otherwise `create_local_model()`
  (whisper-server start, model load, prompt token count). Then, under `_engine_lock`: if not
  `_shutting_down`, `_arriving_engine = model` and return it; otherwise (Exit or Restart came
  first) close the model here and return `None`. **Why on the worker** (round 2):
  `QApplication.quit()` ends the event loop, so the queued `_engine_loaded` may never run, and
  the daemon loader would otherwise leave whisper-server orphaned (a restart's new process
  would race it). PDEATHSIG (#37, Linux) and the Windows job object remain the backstop for a
  process that dies while the build is still running.
- `_engine_loaded(model, error)` (GUI thread), in this order:
  Every `update_tray_status(…)` in this section and in §9 step 10 goes through
  `_tray_status_if_any(self, status)`: only when the object has a `tray` that is not none (test
  hosts stub `create_tray_icon`). The same holds for the tray calls added to §11.6.
  1. Under `_engine_lock`: `_engine_loading = False`, `_arriving_engine = None`; if
     `_shutting_down` (default False), return — the engine was closed by `cleanup()` or by the
     worker and is neither adopted nor closed again; with no error, `local_model = model`.
  2. `_show_reloading(False)`.
  3. Error → `_engine_error = error`, the timing line `engine failed`,
     `update_tray_status('error')`, `notify(TRAY_HINT_TITLE, <ENGINE_FAILED translated,
     error=error>)`; `local_model` stays `None` and nothing retries (as a failed rebuild, §11.6).
     No error → `_engine_error = None`; when `model` is not none and a `load_times` store and
     `_first_load_started` exist, `load_times.record(_first_load_key, clock() -
     _first_load_started)`; `attach_backend_notices()`, `update_tray_status('idle')`, the timing
     line `engine ready` with ` (model load S.SS s)` appended when the engine has
     `server.load_s` as a number (whisper.cpp: the server's model load; the rest of the time is
     the process start).
  4. `update_controller.start()` if there is one (default none): the first update check wants
     the tray and the engine in place. It runs after a failure too.
  5. Every callable queued by `when_engine_ready`, in order; the queue is emptied.
  6. `reload_backend_if_pending()` — a rebuild asked for during the load (§11.3).
  Steps 4 and 5 go through `_run_logged(what, function)` (module function): an exception is
  printed as `Startup: <what> failed: <repr>` and swallowed, so step 6 is always reached.
- `when_engine_ready(callback)`: while `_engine_loading` (default False), queue `callback`;
  otherwise call it now. The `--replay` debug run (§18) starts its recording through it.
- `announce_engine_loading()` (GUI thread): `notify(TRAY_HINT_TITLE, tr(ENGINE_LOADING))`, then,
  when `rec_indicator` is truthy, `rec_indicator.show_notice(<the same text>, theme.ORANGE,
  icon=ENGINE_LOADING_ICON)`.
- `_on_gui(job)`: on the main (GUI) thread call `job()` at once; from any other thread emit
  `guiJob(job)`, which reaches `_run_gui_job` through the connection `initialize_components`
  made (§9 step 1). It never connects by itself.

### 9.2 Start-up timing lines (#50)

`log_startup_phase(phase, detail='')` (module function) prints one line
`Startup: <phase> at +S.SS s<detail>`, the seconds counted from `_PROCESS_START`, the monotonic
time taken when `main` was first imported (before Qt and the rest of the program). The phases,
in the order they appear: `app start` (constructor entry: the time before it is the imports,
the single-instance claim and the log set-up), `Qt ready` (§7 step 7), `tray shown` (§9 step
10), then `settings window ready` and `correction popup ready` (§8.1; each carries its own step
durations, and a first run or an early tray click puts them before or among the others),
then `engine ready` or `engine failed` (§9.1). They are always on: six lines per launch.
`tray shown` lists the steps of at least 0.05 s that came before it (`StartupSteps`, #69).

## 10. The correction popup's local socket

- `start_ipc_server()`: `name = ipc_name()`. A **guest** (`self.guest`, the `--replay` run of
  §18, which holds no single-instance lock) sets `ipc_server = None`, prints one line naming the
  socket, and returns. It must neither unlink the real primary's socket nor answer its
  requests. Otherwise, when `name` is an absolute path, `os.makedirs(dirname, 0o700,
  exist_ok=True)`. An `OSError` there (read-only home) prints one line naming the socket and
  the error, and carries on to the listen, which then fails and is reported in the same way
  (round 3, review B2). Then `QLocalServer.removeServer(name)` (a crashed
  earlier run leaves its socket file and `listen` would fail with "address in use"); create
  `ipc_server = QLocalServer(self)`; `setSocketOptions(QLocalServer.UserAccessOption)` (the
  socket is reachable by this user only — any process that can connect can open a window on the
  screen); connect `newConnection` to `on_ipc_connection`; `listen(name)`. A failed listen is
  not an error: print one line naming the socket and `ipc_server.errorString()`; the program
  continues without the socket. After a failed listen or a directory that could not be made
  (once, whichever happened), `_release_unreachable_lock()` calls `single_instance.release()`
  and prints that the guard is off for this run (round 5): a primary nobody can reach must not
  make every later launch report it as not responding. A `None` name keeps the lock instead,
  because a second launch then reports `CANNOT_WAKE` (§18).
  Changed in 0.2.1: rc.8 pinned as a **[QUIRK]** that there was no single-instance check, so a
  second program instance removed the first one's socket name and listened itself, leaving the
  first with a dead socket. Now only the holder of the single-instance lock reaches this point.
  Any socket file it finds is therefore stale by construction, and `removeServer` is safe.
- `on_ipc_connection()`: for every pending connection (`while hasPendingConnections()`):
  take it (`nextPendingConnection()`), connect its `readyRead` to a function that calls
  `on_ipc_ready(<this socket>)` (each socket its own), connect `disconnected` to the socket's
  `deleteLater`, create a single-shot `QTimer` **parented to the socket** that calls the socket's
  `abort` when it fires, start it with **2000 ms** (a client that connects and says nothing must
  not hold the socket); then, if the socket already `canReadLine()`, call `on_ipc_ready` at once.
- `on_ipc_ready(sock)`: one request is one line. If the socket cannot yet read a full line:
  `abort()` it if more than 64 bytes are waiting (64 exactly is still tolerated), and return.
  Otherwise read one line, decode as UTF-8 with replacement of bad bytes, strip surrounding
  whitespace (so `\r\n`, spaces and tabs are fine), then: `open` → `self.open_correction_popup()`
  (no argument); `toggle` → `correction_popup.toggle()`; `show` (0.2.1,
  `single_instance.SHOW_REQUEST`) → first `sock.write(b'ok\n')` (`single_instance.SHOW_ACK`),
  then `self.show_window()`. If `show_window()` raises, print one line and carry on. This is a
  second launch waking the primary. The answer proves this event loop is alive (§18), so it
  must not depend on the window coming up (round 2, review m4a). Anything else (comparison is
  case-sensitive and exact) → ignored. In every case where a line was read — including an
  unknown one — end with `sock.disconnectFromServer()` (which waits for a pending answer to be
  written).
- `bin/whisper-correct` is the client: it writes `open` or `toggle` (default) and a newline.
  The socket is `correction_ipc.ipc_name()`, a function of the user and the host alone (0.2.1
  rounds 2 to 4):
  - Linux: the absolute path
    `<passwd home>/.config/WhisperWriter/whisperwriter-<uid>-<host tag>.sock`. It is never
    derived from `$HOME`, `$XDG_RUNTIME_DIR` or `$TMPDIR` (Qt would resolve a bare name under
    `$TMPDIR`). The host is there because an NFS home is shared and a Unix socket is not.
    `<host tag>` is a 12-hex-digit salted hash of `/etc/machine-id`, else
    `/var/lib/dbus/machine-id`, else the host name. A path too long for Qt (106 bytes) moves
    to `/run/user/<uid>` when that is private, otherwise there is no socket (`None`).
    `start_ipc_server` first creates its directory (mode 0700). A uid without a passwd entry
    falls back to the process's own absolute `$HOME`, with a printed line. Without that
    either, `ipc_name()` returns `None` (never a name in the shared temp dir), and
    `start_ipc_server` sets `ipc_server = None`, prints one line and returns.
    `ipc_name()` never raises.
  - Windows: the pipe name `whisperwriter-<DOMAIN_user>`, the token's user with its domain and
    the backslash replaced by `_`.

  It is overridable through the environment variable `WHISPERWRITER_IPC_NAME`, which only the
  tests set, to avoid colliding with a real instance.

## 11. Settings applied and the engine rebuild

### 11.1 `on_settings_applied(level, paths)`

`paths` is any iterable of dotted setting paths; it is turned into a set. `level` is the
strongest apply level among the changed settings (`'live'`, `'reload_backend'`, `'restart'`).
The three checks are independent of each other:

- path `recording_options.activation_key` present → `key_listener.update_activation_keys()`, then (#49
  step 8, only where there is one) `shortcut_keys.chords_changed(<the chords>)`, then
  `settings_window.show_activation_keys()`;
- path `misc.status_indicator` present → `self.apply_status_indicator()`;
- `level == 'reload_backend'` → `self.reload_backend()`;
- **added in #208**: `level == 'live'`, path `misc.whisper_stream_preview` present (or, with that
  setting on, `model_options.common.language`: the preview is for Chinese only) and
  `_preview_changes_engine(self)` → `self.reload_backend()`. The live preview's adapter is a start
  flag of whisper-server, so there the setting restarts it: true only for the local whisper.cpp
  engine, when its model file or adapter would be another one (or while an engine is being built).

Nothing else happens for `'live'` or `'restart'` (the window itself offers the restart). Only
the exact paths count (a longer path that merely starts the same does not).

### 11.2 `apply_status_indicator()`

`wanted = bool(misc.status_indicator)`. Wanted and no indicator → `rec_indicator =
RecIndicator()` (no arguments). Wanted and one exists → keep it (no new object). Not wanted and
one exists → `hide()`, `deleteLater()`, attribute set to `None`. Neither → nothing.

### 11.3 Reload decision

- `reload_backend()`: if `_backend_reloading` is truthy, **or** `_engine_loading` is (default
  False; the first engine is still being built, §9.1 — #50), **or** `result_thread` is set and
  `isRunning()`, then set `_backend_reload_pending = True`, write one console line, and return;
  otherwise `self.rebuild_backend()`. (A recording holds the old engine; a second request while
  one rebuild runs is deferred.)
- `reload_backend_if_pending()`: `reload_backend()` iff `_backend_reload_pending` is truthy
  (missing → no).

### 11.4 `rebuild_backend()`

0. (#448) Steps 1 and 2 are done with the module's lock `_ENGINE_TURN` held. Under it, first: a recorder
   that is just being started (`_recorder_starting`, missing → false, §17.1 step 7) or that runs by now puts the
   rebuild off as §11.3 does, and nothing below is done.
1. `_backend_reload_pending = False`, `_backend_reloading = True`.
2. The old engine is detached: `local_model = None` (so until the rebuild is done there is **no
   engine**, and an activation is refused, §17.1).
3. `_reload_key = load_times.model_key(<model_options section>)`;
   `_reload_started = clock()` where `clock` is the instance's `_clock` if it has one, else
   `time.monotonic`.
4. `self._show_reloading(True, <load_times.get(_reload_key) if there is a store, else None>)` —
   the overlay tells how long this model took last time.
5. `_leaving_engine = old`, `_engine_changed` = a new event;
   `self._run_off_gui(<job calling self._build_engine(old)>, self._engine_rebuilt)`. The job hands the new
   engine over as the first load does (`_hand_over`: `_arriving_engine` under `_engine_lock`, or closed here when
   `_shutting_down`), and at its end, whatever happened, clears `_leaving_engine` and sets the event (#505).

### 11.5 `_build_engine(old)` (runs on the worker thread)

If `old` has a callable `close` attribute, call it (the whisper.cpp backend owns a server child
process holding the model and GPU memory, which must be gone before the new one starts; `None`
and objects without `close` are fine). Then: `None` when `_shutting_down` (#505) or `model_options.use_api` is truthy,
else `create_local_model()`. Exceptions propagate to the caller.

### 11.6 `_engine_rebuilt(model, error)` (GUI thread)

0. (#505) Under `_engine_lock`: `_arriving_engine = None`; with `_shutting_down` nothing else is done.
1. `_backend_reloading = False`; `_show_reloading(False)`.
2. If there was no error, `model` is not none, and both `_reload_started` and a `load_times`
   store exist (missing attributes count as none): `load_times.record(_reload_key, clock() -
   _reload_started)`, `clock` as in 11.4.
3. Error → `_engine_error = error`, `update_tray_status('error')` when the object has a `tray`
   that is not none (#50), then `notify(TRAY_HINT_TITLE, <ENGINE_FAILED translated,
   error=error>)`. `local_model` stays `None`. After a failed rebuild the program has no engine
   and nothing retries. **Changed in 0.2.1 (#50, code review round 2):** activations no longer
   proceed with `local_model = None` — that made each recording build an engine of its own (a
   second whisper-server); they show the failure instead (§17.1 rule 4).
   No error → in this order: `_engine_error = None`, `local_model = model` (also `None`, which is what API mode
   yields), `self.attach_backend_notices()` (which reads `local_model`, so the new engine must
   already be in place), `update_tray_status('idle')` when there is a tray (#50: clears the error
   state a failed load left), `notify(TRAY_HINT_TITLE, tr(ENGINE_RELOADED))`.
4. In both cases, finally `self.reload_backend_if_pending()`.

### 11.7 `_show_reloading(reloading, last_seconds=None)`

`settings_window.set_reloading(reloading, last_seconds)` if the object has a window that is not
none.

### 11.8 `_run_off_gui(work, done)` and `_run_gui_job(job)`

Run `work()` on a new **daemon** thread named `engine-reload`; any `Exception` it raises is
caught and passed on as the error. When it ends, emit `guiJob` with a callable that calls
`done(result, error)` (`(None, error)` on failure); `_run_gui_job` is the slot connected to
`guiJob` and just calls the job, so `done` runs on the GUI thread through Qt's queued
delivery. The connection `guiJob → _run_gui_job` is made on the first call only
(`_gui_job_connected`) — a second connection would run every job twice (pinned: three
successive jobs run once each). Only `Exception` is caught; other `BaseException`s are not
(not pinned).

## 12. Facts handed to the window; small helpers

### 12.1 `status_facts()` → dict (GUI thread, cheap)

Keys exactly: `activation_key` (the configured value: the list of chords), `mode` (`app_info.mode_text({'model_options':
<options>})`), `model`, `model_missing`, `device`, `last_transcription_s` (default none),
`last_audio_s` (default none), `last_output_tokens` (default none, #26), `reloading` (`bool(_backend_reloading or _engine_loading)`, each
default false — the first load counts, #50), `engine_failure` (#62: none while the engine is
fine, loading or rebuilding; after a failed build `{'text', 'redownload'}` — the engine's own
error text until the failing model has been checked, then `model_check.failure_text()` of the
checked model; `redownload` is true only for a catalogue model that is not known to be intact;
#208: also while the engine runs but the live preview's model file did not load
(`engine.failed_model`), once that file has been checked and unless the check is `OTHER`),
`path_problems` (`diagnostics.whispercpp_problems({'model_options': options})`, 0.2.1 #59: the
Status page's hint, [] when nothing is missing; #252: a path that does not exist but has a shipped file
(`shipped_files`) is not missing), `preview_problem` (#208: why there is
no live preview, only for a reason a click can help with or a preview that was tried and failed (#235), or that it runs as q8_0 instead of f16, in
words; '' when there is nothing to say; since #235 found by a worker through `_run_off_gui`, asked again when the options, the preview's
switch, the status window's or the engine changed and otherwise every `PREVIEW_PROBLEM_KEEP_S`, the last answer meanwhile:
the page asks every second and the answer needs the disk), `device_question` (#307: `device_advice.question()`,
none where there is no advice or in API mode; with one, `device` is `device_advice.row()` of the engine's name). Derivation of the rest, with
`options = model_options section or {}`, `local = options.local or {}`, `engine = local_model`
(missing → none):

- API mode (`options.use_api` truthy): `model` = `options.api.model`; `device` = the translated
  `API_DEVICE`; `model_missing = False` (the engine's own device name is not used).
- Otherwise: `path` = `engine.opts['model_path']` if the engine has an
  `opts` mapping with a truthy value (`engine.running_model` in its place when that is a string,
  #208: the q8_0 file after an f16 preview did not fit), else `models.resolve_model(models.configured_model_path(
  options)).path`; `model_missing = (path is None)`.
- `model` = the last component of `path` split on both `/` and `\` (a Windows path is split
  correctly on any platform); none when `model_missing`.
- `device` (non-API) = `engine.device_name`, none when the engine has none.

### 12.2 `runtime_facts()` → dict (for the 「診斷」 page; never contains secrets)

Keys exactly: `key_listener_backend` (class name of `key_listener.active_backend`, or none when
there is no backend or no listener attribute), `activation_keys` (the configured activation keys joined with `', '`, one text for the page),
`correction_hotkey` (`hotkey_controller.registered`, none when there is no controller), and from
`sound_devices.list_input_devices()` (returns `(devices, default)`): `input_devices`,
`default_input`; `gpu`: when the engine has a truthy `device_name` or `vendor`, the text
`"<device_name or ?> (vendor <vendor or ?>)"`, else none; `mode`: `app_info.mode_text(x)` with
`x = {'model_options': options}` when the options section is non-empty, **else the empty section
itself passed through** (**[QUIRK]**: `mode_text` then receives `{}`/`None`, not a wrapper); `windows_on` (#236):
`wayland.session.windows_on(QApplication.platformName())`, `'xwayland'` or `'wayland'` in a Wayland
session, else none; `shortcut` (#49 step 8): `'<state>'` or `'<state> (<reason>)'` of
`shortcut_keys.status`, none where there is no `shortcut_keys` (X11, Windows, a guest).

### 12.3 `note_status(status)`

Pauses the engine gate's `dictation` reason for `'recording'` / `'transcribing'` and releases it
for anything else (#14). It starts no stopwatch (#26: until 0.2.3 a `'transcribing'` status
started `_transcribing_since`, which the result then read; the continuous recorder emits
`'transcribing'` only once its session has ended, so that clock never timed a segment).

For `'recording'` alone it also calls `settings_window.end_place_editor()` (#254): a dictation has
priority over the view that places the status label, which ends and keeps in the form what was
dragged so far. No window is built for it, and a host without `settings_window`, or a window
without that method, is left alone. `note_status` is connected before the label's `updateStatus`
(§ `start_result_thread`), so no sample is on the screen when REC shows.

`name_own_targets(ids)` stores `frozenset(ids)` as `input_simulator.own_targets` (nothing without a
simulator); `_dictation_under_way()` is `_thread_running(result_thread)`.

### 12.4 `note_transcription_timing(timing)` (#26)

The slot of both recorders' `timingSignal`: `timing` is `{'seconds', 'audio_s', 'tokens'}`
(`transcription_timing.report_async`, emitted after the result from that module's worker).
Stores `last_transcription_s = timing.get('seconds')`, `last_audio_s = timing.get('audio_s')`,
`last_output_tokens = timing.get('tokens')` — all three replaced together, a missing key read as
none. (0.3.0, #47) Also `last_api_timing = timing.get('api')` (the network / queue / decode split
of an API take, none for any other take so a local dictation never shows an earlier API split),
offered to the status page as the fact `last_api_timing`.

## 13. Hotkeys: capture, suspension, the correction hotkey

- `attach_key_capture()`: `from whispernib.key_capture import ListenerCaptureSource`;
  `settings_window.set_capture_source(ListenerCaptureSource(key_listener, suspend, resume))`
  with two positional lists: on `sys.platform == 'win32'` `[self.suspend_correction_hotkey]` and
  `[self.resume_correction_hotkey]`, else both empty. So the window's 「錄製」 buttons record with
  the app's own listener, and the popup hotkey is released while recording on Windows.
- `suspend_correction_hotkey()`: `hotkey = win_hotkey attribute (missing → none)`;
  `_suspended_hotkey = hotkey.registered` (none when there is no hotkey object); if the object
  exists and a spec is registered, `hotkey.unregister()`.
- `resume_correction_hotkey()`: take `_suspended_hotkey` (missing → none) and reset it to none;
  if a hotkey object exists and a spec was remembered, `hotkey.register(self.app, spec)`.
- `watch_elevated_windows()` (Windows only, #159; imports `elevated_window` inside):
  `elevated_watcher = elevated_window.Watcher(self.notify, system=elevated_window.default_system())`;
  `elevated_timer = QTimer()` whose `timeout` calls `watcher.poll` through `_run_logged('the
  elevated-window check', ...)` (a failure is printed, the timer goes on), started at
  `elevated_window.POLL_MS` (1000 ms). The watcher tells, once per program in a run, that a program
  run as administrator keeps the hotkey from this app when this app is not elevated.
- `setup_correction_hotkey()` (Windows only; imports `win_hotkey` and
  `ui.correction_popup.set_active_hotkey` inside): `win_hotkey = WinHotkey(correction_popup.toggle)`;
  `hotkey_controller = HotkeyController(win_hotkey, app=self.app, parent=self)`; connect the
  controller's `changed` signal to a function calling `set_active_hotkey(controller.registered)`
  (read when it fires); `controller.apply(<correction_popup.hotkey config>)`;
  `settings_window.set_hotkey_controller(controller)`; print one console line per entry of
  `controller.failures` (each is `(spec, reason)`, both appear in the line). Then: if
  `controller.registered` is none →
  `notify(<"The correction popup has no hotkey" translated>, <"No hotkey could be registered; …"
  translated>)`; elif `not controller.in_use_as_configured()` → `header, _ = controller.explain()`
  and `notify(<"Correction popup hotkey: {hotkey}" translated, hotkey=display_hotkey(registered)>,
  <"{explanation}. See why, …" translated, explanation=header>)`; else no notice. (These two
  notices have their own titles, not `TRAY_HINT_TITLE`.)

## 14. Updater, model download, engine notices

- `setup_updater()`: `update_controller = None`; if `not app_paths.is_frozen()` return (no
  `update_reason` is set). Otherwise (`from whispernib import updater`, `from whispernib.update_ui import UpdateController`
  inside): `upd, reason = updater.from_environment(channel=<updates.channel>)`; `update_reason =
  reason`; `update_controller = UpdateController(self.notify, self.exit_app, auto_check=<updates.
  auto_check is not False>, upd=upd, reason=reason, parent=self, before_install=
  self.preserve_model, prepare_exit=self.prepare_update_exit, exit_now=updater.hard_exit,
  installed=<updater.load_build_info(app_paths.bundle_dir()).get('version')>,
  install_dir=app_paths.install_dir())` (the last one since #130), and since #144
  `show_page=self.open_updates_page, notify_click=self.notify, find_blockers=<a function that
  returns update_blockers.find(self)>`, and since #355 `hold_dictations=self.hold_dictations`. `auto_check` is
  true unless the setting is exactly `False` (`None` → true). The channel is read once per run.
  In the Linux AppImage (#33, `app_paths.is_appimage_build()`) the controller is
  `appimage_update_ui.controller(...)` with the same arguments except `before_install` and
  `install_dir` (no installer, no bundled model), `start_args=sys.argv[1:]` and
  `prepare_exit=self.prepare_appimage_exit`.
- `open_updates_page()` (#144): `_ensure_settings_window().open_updates()`.
- `prepare_appimage_exit()` (#33): `stop_result_thread()`, `prepare_update_exit()()` (the rest of
  the release runs at once, on the GUI thread), then every top-level window is hidden: the process lives on until the new version has reported.
- `prepare_update_exit()` (#77): `begin_cleanup()` (§16), then `tray_icon.hide()` when there is a
  `tray_icon` (missing → none); returns the function `begin_cleanup()` returned. The update
  controller calls it on the GUI thread before msiexec starts and runs the returned function on
  its worker (#250: closing the engine takes seconds, and the window goes on showing the step);
  `updater.hard_exit` then ends the process without Qt teardown, so the icon is taken away here.
- `_announce_update(host)` (#250, module function, after the timing line `tray shown`, through
  `_run_logged`): nothing without an `update_controller`; otherwise `update_toast.clear_old()` and
  `_say_ready = update_controller.announce_outcome(loading=<not use_api>)`, also with the API
  (#575: other notices of the start replace the first one). When the first engine is then in place
  without an error, `update_controller.tell_ready()`, once; it says the update again.
- `preserve_model()`: `models.preserve_bundled_model(models.configured_model_path(<model_options
  section>), log=ConfigManager.console_print)`; exceptions (which stop an update) propagate. Runs
  on the download worker's thread.
- `setup_model_download()`: `model_controller = ModelController(updater.client_from_environment,
  self.notify, self.on_model_installed, parent=self, queue=self.download_queue)` — the client
  factory is passed **uncalled**. `download_queue` (#246, one `DownloadQueue`) is shared with the
  preview files, and `cleanup()` closes it so that nothing more starts on the way out.
- `on_model_installed(path)`: if `use_api` is truthy, do nothing (the file waits in the models folder). Otherwise
  `self.reload_backend()` only when `path` is the model now in use:
  `models.resolve_model(<model_options.whispercpp.model_path>).path` names the same file
  (compared as normcase(abspath)). A model downloaded while another configured model is in use
  waits for the model list's 「使用」 and 套用 (0.2.1 #65: the download no longer rebuilds an
  engine that would load the same model again). **Added in #235**: also when `path` is the file the
  live preview of the model in use was waiting for (its round's adapter, or its round's model file in
  the preview's precision) and the engine would start with other files, or did not accept the adapter
  that was just replaced, or could not load the model file that was just replaced (#208,
  `engine.failed_model`) (`_brings_the_preview`).
- `attach_backend_notices()`: if the engine (missing → none) has a callable `set_notifier`:
  `self.backendNotice.connect(self.notify)` and `engine.set_notifier(self.backendNotice.emit)` —
  the queued signal brings notices raised on the engine's threads back to the GUI thread.
  Engines without `set_notifier` (API mode) → nothing. The signal is connected to
  `notify` at the first such call only, so a notice is shown once however often the engine was
  rebuilt (every rebuild calls this again, for the new engine). **Changed in #269**: until then every
  call added a connection, a quirk of the original, and a notice came once per rebuild more.

## 15. Other UI helpers

- `open_log_folder()`: `path = app_paths.log_dir()`; `os.makedirs(path, exist_ok=True)`; an
  `OSError` → `notify(tr(OPEN_LOGS_LABEL), <"Cannot create {path}: {error}" translated>)` and
  return; then `QDesktopServices.openUrl(QUrl.fromLocalFile(path))`; a falsy result →
  `notify(tr(OPEN_LOGS_LABEL), <"Cannot open {path}" translated>)`. (Title = the translated tray
  item label "Open log folder".)
- `open_correction_popup(prev=None, **how)`: `correction_popup.open_popup(prev, **how)` (`prev` = the window
  the result will be pasted into).
- `open_correction_popup_from_tray()`:
  `self.open_correction_popup(<the window of the newest entry>, from_tray=True)` (opened this way, every
  entry is `Submission.unrelated`, see `paste_correction`). The window of the newest entry is the
  window the last text with words was spoken for, kept as it arrives (§17.5 step 2; a segment's is its
  session's), or `input_simulator.target_window_id` while there was none. Not the active one (the tray click has
  just moved focus), nor that of a recording that is still going on (#287).
- `paste_correction(text, target)`: `paste_correction(input_simulator, text, target,
  correction_popup.submission, <post_processing.add_trailing_space>, self.announce_paste,
  report)` using the module-level function of that name; `report(error)` is
  `error_log.report(error, stage='replace')` (#84: a Shift+Enter that fell back to a plain paste is
  recorded as a paste-category event, code `replace-refused`; `show_error` lists it on the 診斷
  page without a second toast or label, `error_log.QUIET_CODES`). A `PasteNotSent` that comes out
  of it goes to `error_log.report(error, stage='paste')`, like a dictation's (#141, #142), and so does a
  `TargetWindowGone`.
  Where `input_simulator.corrects_on_the_worker()` (Windows and, since #528, X11, with `input_method: clipboard`)
  it is not called here but submitted to the typing worker: text, target, submission, the trailing space and
  whether the entry is on top (`Submission.on_top`, by which its window is chosen) are read before; whether the last paste can be replaced is judged when its turn comes, behind the
  dictations before it; `announce_paste` is called through `_on_gui`; any other exception is reported by the
  worker's `on_error`. So the GUI thread waits neither for the paste before nor for the clipboard's owner, nor on
  X11 for the deletion of the old text (8.6 ms for each character). A `TimeIsOver` is not reported.
  A submission of the whole session that `_session` still is (#321, the same `session_id`) is handed on with
  `missing=True`: more is to come, so the user is told that a part is missing.
  At the exit a correction that is still queued is dropped on Windows; on X11 it is not (#528), and nowhere is a
  dictation (#496, `_end_typing`).
  **Changed in #289**: `target` is only for the entry on top (no newer text was pasted), and only when the user
  chose `target` for it: `Submission.unrelated` is true when the correction window was opened from the tray, or
  before the entry was there. Any other entry goes into the window it was dictated in, which
  `input_simulator.entry_windows` knows by the file name (`Submission.wav`), also a text that came late (#296).
  Nothing is pasted and the text is on the clipboard when that window is closed or its number is another
  window's now (`TargetWindowGone`), does not come to the front (`PasteNotSent('another-window')`), or is not known
  (`PasteNotSent('window-unknown')`): an entry from before the start of the program, the newest one included, or
  an older one whose window the desktop did not name.
- `announce_paste(kind, message)`: `ConfigManager.console_print(message)`;
  `tray_icon.setToolTip('WhisperWriter — ' + message)` (em dash with spaces; set directly on the
  tray icon object, not through `Tray`); then, only when `rec_indicator` is truthy:
  `kind == 'replaced'` → `rec_indicator.show_notice(message, theme.GREEN,
  icon='arrows-clockwise')`, `'failed'` → `show_notice(message, theme.RED, icon='warning-circle')`, any
  other kind → `show_notice(message, theme.ORANGE, icon='copy')`.
  During a take the label shows it beside itself (#434), with the short sentence of a `notice.Notice`.
- `create_tray_icon()`: `tray = Tray(app, on_open_window=self.show_window,
  on_correct=self.open_correction_popup_from_tray, on_open_logs=self.open_log_folder,
  on_exit=self.exit_app, add_update_actions=<None when update_controller (missing → none) is
  none, else a function f(menu) calling update_controller.add_actions(menu, self.app)>,
  log_dir_text=app_paths.log_dir())` — exactly these keyword arguments, `app` positional;
  `tray_icon = tray.icon`, `tray_icons = tray.icons`; `tray.show()`.
- `update_tray_status(status)`: `tray.set_status(status)`.

## 16. Shutdown and restart

- `cleanup()` is `begin_cleanup()()` (#250): `begin_cleanup()` does the part that belongs to the GUI
  thread and returns a function with the rest, for any thread: `finish_recordings(
  RECORDINGS_EXIT_WAIT_S)` (#247; a time-out is printed), `_end_engine_change(self)`, closing the arriving engine,
  then the engine, then the instance lock.
- `_end_engine_change(host)` (#505): ends an engine whose constructor runs (`whispercpp_backend.close_starting()`).
  While a rebuild runs (`_engine_changed` is there and not set) it closes `_leaving_engine` and waits for the
  event, at most `ENGINE_EXIT_WAIT_S` (10; a time-out is printed). So a restart finds the graphics card free.
- `begin_cleanup()` first, under `_engine_lock` (a fresh lock when missing), sets `_shutting_down =
  True` and takes `_arriving_engine` (default none), setting it to `None`; the returned function
  closes that engine if it has a callable `close` — one the worker handed over but the GUI
  thread has not adopted; one still being built is closed by its worker (§9.1). Then
  `_save_open_text(self)` (#281): `transcripts_view.flush_drafts()`, then `transcripts_store.flush()`,
  each if present, a failure logged and not raised; it writes nothing the second time. A transcript that
  cannot be saved then (`transcripts_store.unsaved()`, #351) goes to another place with
  `save_copies()`, the temporary folder included, and the log says where. The two release, in this order, each only if present and truthy: `ipc_server.close()`;
  `win_hotkey.unregister()` (released before a restarted process registers it again);
  `key_listener.stop()`; `resource_sampler.close()`; `_end_typing(self, WAITING_PASTE_S)` (below), which ends with `typist.close()`; `input_simulator.cleanup()`;
  `download_queue.close()` (#246); the engine's `close()` if it has a callable one (the whisper.cpp backend owns a server child
  that must stop before a restart starts the next); last, `single_instance.release()` (0.2.1:
  once nothing holds the socket, the hotkey or whisper-server, a restarted or updated process
  can become the primary at once; harmless when no lock is held). `key_listener` and
  `input_simulator` are
  read directly (a missing attribute raises `AttributeError`; `key_listener` and
  `input_simulator` falsy → skipped); the others default to none. It does **not** stop a running
  recording thread and does not hide the tray.
- `_end_typing(host, seconds)` (#496): the finished dictations (`typewrite` or `_deliver_session` with a text that
  is not blank) that still wait in the typing worker's queue run in their order, all together for at most
  `seconds`: `WAITING_PASTE_S` (2) in `begin_cleanup()`, `WAITING_PASTE_OUTSIDE_S` (1) in `_end_paste()`.
  So does one that the worker has taken (`OrderedWorker.running`) and that is neither on the clipboard nor being
  typed yet (#511, `InputSimulator.limit_what_has_not_begun`); one that is, is `InputSimulator.cleanup()`'s.
  Everything else in the queue is dropped (`OrderedWorker.keep_only`), and without such a dictation nothing is
  waited for. `InputSimulator.until` stops one whose time is over before the clipboard is taken and before each
  key. Then `typist.close()`.
  **Changed in #528**: `_end_typing(host, seconds, correction_s=None)`. Where the route deletes key by key
  (`WAITS_WHILE_DELETING`: X11) a correction counts as a dictation does, and with one in the queue or under way the
  end waits for up to `correction_s` more: `CORRECTION_EXIT_WAIT_S` (10), from outside
  `CORRECTION_EXIT_WAIT_OUTSIDE_S` (2.5). Otherwise the end would stop the BackSpaces with half of the old text gone.
  The deletion has to be over `PASTE_AFTER_DELETION_S` (1) before that limit (`X11Route.delete_by`): a long one goes
  faster from here on, one that fits keeps its pace. What is still there at that moment stays (a busy computer), and
  the new text is pasted behind it, with a line in the log. A key of the user ends it without a paste, as ever.
  A deletion that has begun is followed by its paste also when `until`'s time is over. One that has not begun when
  `seconds` are over does not begin at all, whether it waits in the queue or for the paste before it. At SIGTERM the
  function runs twice (`_typing_ends`); the second time no correction is waited for. What the worker puts on the
  clipboard after `X11Route.leave()` goes to a tool that stays.
- After the first engine, the worker that sweeps temporary files also finishes the deletions that an earlier
  run did not get to the end of (#358: `record_delete.finish_open_deletions`, `transcripts.folders.finish`),
  only when `finishes_deletions` is set: by the `__main__` block, not for a guest. A failure is logged.
  It leaves the transcripts alone when their store has looked at them already in this run.
- `exit_app()` and `restart_app()` first ask every question (`_may_end(go_on)`), in this order: `_confirm_transcripts_exit()`,
  `_confirm_unsaved_exit()` (#351), `_confirm_settings_exit()` (#389). When one says no, the rest is not
  asked and nothing of the program ends. The second asks nothing when all is saved. Else the text goes
  to a lasting place (not the temporary folder) and the user is told where; without such a place the
  user chooses: try again, cancel, or lose the changes. The third asks about settings that are not
  applied (`settings_window.settle_unapplied(program_ends=True)`), and nothing without a window or edits.
  **The questions only ask (#400):** after the last yes `_may_end` stops a transcript that is still
  running or waiting (`_stop_transcripts`), then drops the changes given up in the second question.
- The program says once why it ends (#362): `Ending at <YYYY-MM-DD HH:MM:SS>: <why>` on stdout, flushed,
  after the questions and before the clean-up begins; only the first reason is printed, and a failed write
  is ignored. The reasons: `Exit was chosen in the tray menu`, `a restart was chosen`, `an update is being installed`
  (`prepare_update_exit()`), `the replay has finished`. SIGTERM and an end from outside keep their own lines.
- `exit_app(why='Exit was chosen in the tray menu')`: that line, `cleanup()`, then `QApplication.quit()`
  (the class-level call).
- `restart_app()`: that line, `cleanup()`, `QApplication.quit()`, then
  `QProcess.startDetached(sys.executable, args)` with `args = sys.argv[1:]` when `sys.frozen` is
  truthy (a frozen executable is its own interpreter), else `['-m', 'whispernib']` followed by
  `sys.argv[1:]` (changed in #18: from source `sys.argv[0]` is the path of
  `src/whispernib/main.py`, which cannot run as a script because it imports the
  `whispernib` package; the child finds the package through the inherited `PYTHONPATH`).
  On Linux a frozen program that runs from an AppImage (#33, `appimage.current_file()`, which follows a file renamed meanwhile) starts the
  `.AppImage` file instead, in the home folder: `sys.executable` is on a mount that ends with the
  process.
- `run()`: `signal_wakeup.install(app, on_signal=sigterm.limit)` (#180: a signal's Python handler, the evdev
  backend's SIGTERM, runs at once instead of when the loop next runs Python, 24 s later in
  tools/gnome-test; #282 below), then `sys.exit` with the code of `app.exec()`. In between (#285), first,
  when `_shutting_down` (default False) is not set, `_end_paste(self)`: `_end_typing(self, WAITING_PASTE_OUTSIDE_S)` and
  `input_simulator.cleanup()`, each if present, as `begin_cleanup()` does, so that a paste under way keeps the
  time its route gives it; then, however the loop ended, `_end_dictation(result_thread)`: a recorder that still runs gets `cancel()` and at
  most `DICTATION_EXIT_WAIT_S` (2 s). When it runs on (a transcription), a line is printed, the recordings
  are finished as in `cleanup()`, and `updater.hard_exit(code)` ends the process: Qt aborts the process
  (-6) when it destroys a thread that still runs, and systemd takes that for a crash.
- SIGTERM on Linux (#282, `sigterm.py`): the program's entry calls `sigterm.install()` before it makes
  `WhisperWriterApp`, so before the key listener exists. In the event loop SIGTERM ends it with
  `QCoreApplication.exit(0)` from a zero timer: `aboutToQuit` saves the text, no window is asked, a
  recording is still written. At most `LIMIT_S` (5 s) after the signal `alarm()` ends the process; a thread
  of `signal_wakeup` sets it, because no handler runs while the main thread stands in C code. A second
  SIGTERM, and one before the loop runs, end the process at once.
  After the loop (#318), when `sigterm.received()` and `_shutting_down` is not set, `_end_after_sigterm(self)`
  follows `_end_dictation()`: `begin_cleanup()`, the wait for every thread pool, the function that
  `begin_cleanup()` returned, and `updater.hard_exit(0)`, also when one of them fails. No exit function or
  destructor of a C library runs.
- `_about_to_quit()`, the slot of `aboutToQuit` (#281): `_save_open_text(self)`, then a line in the log when
  `_shutting_down` is not set. It is what is left when nobody called `cleanup()`: an installer closes
  the program, or the Windows session ends (`WM_ENDSESSION`, which `_end_window` hears). Windows may
  stop the process as soon as the message is answered, so the slot does nothing slow, asks nothing
  and runs no event loop. After `cleanup()` it finds nothing to write.
  Before the event loop runs (`QThread.loopLevel()` is 0), where Qt's `quit()` does nothing, it also
  starts a zero timer on `app.quit`: the start goes on, and the program ends at the loop's first turn (#248).

## 17. Activation key handling

### 17.1 `on_activation()` — the activation chord was pressed

Around all of it (#355): `_activating` is true while it runs, for `update_blockers.find`; while
`_dictations_held` is true (`hold_dictations(held)`, which the updater calls around its last look at the
blockers) it prints `Activation ignored: WhisperNib is being updated.` and does nothing else.

In this order; the first rule that applies ends the call:

1. **Grace window.** `now = time.monotonic()`; if `now - _last_activation < _current_grace_s()`
   write one console line and return (a pedal switch bounces and in `press_to_toggle` started a
   recording and stopped it again at once). Otherwise `_last_activation = now`. The comparison is
   strict, so a press exactly one window later counts; an ignored press does **not** move
   `_last_activation`. The window is `activation_grace_s(min_duration_ms)` =
   `max(ACTIVATION_GRACE_S, recording_options.min_duration / 1000)` (`ACTIVATION_GRACE_S = 0.5`,
   the floor) in `press_to_toggle` and `continuous` only, read from the configuration at each
   press; `hold_to_record` and `voice_activity_detection` keep the bare 0.5 s. **[QUIRK]** the
   time is stored before the checks below, so a press that is refused by 2, 3, 4 or 5 still
   starts a grace window.
2. **First engine still loading** (`_engine_loading`, missing → false; #50):
   `self._on_gui(self.announce_engine_loading)` (§9.1: the tray notice and the REC label's
   「模型載入中，請稍候」, delivered on the GUI thread because this method runs on the key
   listener's), return. Nothing is recorded and no paste target is remembered.
3. **Engine rebuilding** (`_backend_reloading`, missing → false): `notify(TRAY_HINT_TITLE,
   tr(ENGINE_RELOADING))`, return. This precedes the running-recording check: a press that
   would have stopped a recording is swallowed while a rebuild runs (**[QUIRK]**).
4. **The last engine build failed** (`_engine_error`, missing → none; first load or rebuild,
   #50 round 2): `self._on_gui(<notify(TRAY_HINT_TITLE, <ENGINE_FAILED translated,
   error=_engine_error>)>)`, return. Recording with no engine would make the recorder build an
   engine of its own (`transcribe_local` with none), a second whisper-server.
5. **No model**: if `local_model is None` **and** `models.model_missing(<model_options section>)`
   → `notify(TRAY_HINT_TITLE, models.no_model_notice())`, return. With an engine the file check
   is not made at all; in API mode `local_model` is none and `model_missing` answers false.
6. **A recording is running** (`result_thread` set and `isRunning()`): first
   `result_thread.press_in_long_wait()` (#357, `_pressed_in_long_wait`). `None`: go on. Else return, after
   a notice: for the first press, that the text is still being made and that another press within 5 s
   gives it up; for the second, that it was given up. Every notice, `tell_long_wait`'s too (once, as
   the wait gets long), also says what becomes of the recording: it stays in the list on the page
   "Correction", where "Transcribe" gets its text later (#296); with `misc.save_recordings` 0, the first
   press and `tell_long_wait` say that it is gone then, and the second that the text will not come. The same goes before each `stop_recording()` of the desktop's shortcut
   and of `--record`; a `stop` within `RECORD_REPEAT_S` of the one before is the held key and is no
   press. A release (§17.2) is no press either. Then in `press_to_toggle` and
   in `continuous` mode call `result_thread.stop_recording()` (continuous: finish the segment
   being said and transcribe what is queued — not a cancel); in every other mode do nothing.
   Return in all cases: a second recording is never started.
7. Otherwise: if `input_simulator` is truthy, `input_simulator.remember_target_window()` (before
   the recording starts, so the paste target is the window that had focus), its answer (the take's
   number, #180) kept as `_take` (None without a simulator), then `self.start_result_thread()`.
   (#448) Before that, under `_ENGINE_TURN`: a rebuild that has begun since step 3 → as step 3; another press
   that is as far as this → return; else `_recorder_starting = True`, so that the engine stays until the recorder
   has it. Afterwards, also after an exception, it is false again, and a rebuild that was put off meanwhile is asked
   for on the GUI thread. The lock is held for these assignments only: neither thread waits for the other's work.

### 17.2 `on_deactivation()` — the chord was released

Only when `recording_mode == 'hold_to_record'` and a recording is running (`result_thread` set,
`isRunning()`): `result_thread.stop_recording()`. Nothing in any other mode, and nothing while
the first engine is still loading (`_engine_loading`, default False; #50).

### 17.3 `start_result_thread()`

- If a thread is running, return (never replace a running thread).
- `recording_mode == 'continuous'` → `ContinuousRecorder(local_model)`, else
  `ResultThread(local_model)`; one positional argument, the current engine, read now. Keep it
  as `result_thread`.
- Connections, in this order, all to attributes looked up on `self` now: `statusSignal` →
  `update_tray_status`, then `note_status`; if `rec_indicator` is truthy: `statusSignal` →
  `rec_indicator.updateStatus`, `levelSignal` → `rec_indicator.push_level`, `bandsSignal` →
  `rec_indicator.push_bands` (#255: the spectrum of each frame; both recorders have the signal, it emits only with
  `wants_bands`, which is set here, before the start, from `label_style.configured_style().spectrum`; without the
  label it stays False) and `partialSignal` →
  `rec_indicator.set_partial` (#66 M0: the grey partial text, `(take id, text)`; both recorders have the signal, it
  emits only with `misc.streaming_partials` on) and `previewSignal` → `rec_indicator.set_preview` (#71: the live
  Whisper preview, `(take id, final, provisional)`; both recorders have the signal, it emits only with
  `misc.whisper_stream_preview` on); `resultSignal` →
  `on_transcription_complete`; **continuous mode only** (0.3.0, #75): `sessionEndedSignal` →
  `on_session_ended`, and a new `SessionBuffer` (`continuous_session.py`) is made as `_session`,
  holding the paste target (`input_simulator.target_window_id`, which `on_activation` has just
  remembered), the recorder's `mark` becomes `partial(OfSession, buffer)`, so that all it reports names its own
  buffer (#287; `_session` is only that of the newest session), its `note_session_id` becomes
  `buffer.set_session_id` (#321),
  and the label's session text is cleared (`rec_indicator.set_session_text('')`); every
  other mode sets `_session = None`; `timingSignal` → `note_transcription_timing` (#26, both
  recorders, with or without the label); `finished` → `reload_backend_if_pending` (a rebuild asked for
  during the recording happens when it is over); then, when `_take` is not None and no session is made, the
  recorder's `mark` becomes `partial(TakeText, target=input_simulator.target_window_id)`, so that the window this
  recording began in arrives with its text (§17.5). When `_take` is not None, for both recorders,
  `on_saved` becomes `partial(input_simulator.entry_windows.note, window=input_simulator.window_of_this_take())`
  (#289, #296), read now, so that a correction later finds the window by the file name. Then (#180) when `_take` is not None, `finished` →
  `functools.partial(end_take, take)` and `_take` is set back to None. The tray connection is
  unconditional: with the label off the tray icon is the only status feedback.
- `end_take(take)` (#180): `typist.submit(input_simulator.take_over, take)` when both exist, so the
  paste route hears that a take is over also when it delivered nothing (cancelled, too short, a
  session that heard nothing); queued behind the take's own paste. On GNOME this closes the
  RemoteDesktop session the take's start opened.
- Then `result_thread.start()` — after all connections.

### 17.4 `stop_result_thread()`

`result_thread.stop()` if the thread exists and is running (and then, #89, the transcript box beside
the REC label closes: `rec_indicator.end_session_text()`, since a cancelled session pastes nothing, and
`_session` is set to none, so that a segment still on its way does not open it again); otherwise nothing. (Nothing in `src/` calls it any more; the continuous-mode tests use it.)

### 17.5 `on_transcription_complete(result)` — the thread's `resultSignal`

In this order:

1. The 「最近一次轉寫」 figures are left alone: they arrive with the recorder's own timing
   (§12.4). (#26: this step used to time the result on the GUI thread and read
   `result_thread.audio_seconds` here, which is none for the continuous recorder — the default
   mode — and for a newer take started before this queued result was handled; the status page
   then fell back to bare absolute seconds.)
2. `typist.submit(input_simulator.typewrite, result, target=result.target)` for a `TakeText` (the text of a
   recording that `on_activation` began), else `typist.submit(input_simulator.typewrite, result)`. The window
   comes with the text and is not read here: this slot is queued, and the next recording may have begun, in
   another window, since the recorder emitted. Typing happens on the worker, in arrival
   order, never on the GUI thread (a long text takes about a second per 200 characters).
   **[QUIRK]** an empty string is submitted too (the thread emits `''` after an error), and the
   completion chime below also plays then. **A segment of a continuous session (an `OfSession`; or any result
   while `_session` is a `SessionBuffer`, #75) is not typed**: it is added to ITS buffer (a blank one adds
   nothing) and, when that is `_session`, `rec_indicator.set_session_text(buffer.text())` shows what the session
   has said so far (#89: in the transcript box beside the REC label, no longer inside it; it stays through
   Transcribing and closes only at §17.5a); steps 3 and the counts (`record_daily_stats`) still happen per segment, step 4 does not.
3. `correction_popup.refresh()` (the history file already has the new line).
4. If no session is running and `misc.noise_on_completion` is truthy: `chime.play()` — a call
   with no arguments that returns at once. (A session chimes once, for its paste, §17.5a.)
5. If `recording_mode != 'continuous'`: `key_listener.start()` (re-arm: the listener replaces its
   previous OS-level listeners on every start, see `docs/rewrite-specs/key_listener.md`, and may
   wait up to a couple of seconds for the new ones, on the GUI thread). A continuous session
   delivers many results and ends by itself.

### 17.5a `on_session_ended(failed=False)` — the continuous recorder's `sessionEndedSignal` (0.3.0, #75)

Why: continuous mode used to type each segment into whatever window had the focus the moment it
was ready, so a user who switched to a PDF while talking got the text in the PDF and lost the focus.
Now the segments pile up (§17.5) and are pasted once, here.

1. Take the buffer that the `OfSession` names, else `_session`; set `_session` to none when it is that one (when
   the next session has begun already, #287, it stays); with none, or a buffer that holds nothing (the session
   heard nothing), return: nothing is pasted, nothing chimes. `failed` makes no difference: a
   session that ended on a failure still pastes what was heard (the recorder reported the failure).
2. `typist.submit(_deliver_session, buffer.target, buffer.text(), buffer.segment_count,
   buffer.session_id)`. The text is the segments
   stitched in order by plain concatenation (`continuous_session.stitch`, which the correction window uses
   too, #321; each keeps the spacing `post_processing` gave it, so
   this is what the separate pastes added up to; a pair of marks that spans two segments is
   whole, there being one paste).
3. `_deliver_session(target, text, segments=1, session_id=None)`, on the typing worker: `input_simulator.paste_into(target,
   text)` (input_simulation.md §5.3a). When it raises `TargetWindowGone`: open the correction
   window on the GUI thread (`open_correction_popup()`), then let the exception go on to the
   worker's `on_error`, which reports it as a paste failure (the toast says the window was closed
   and the text is on the clipboard; the 診斷 page lists it). Otherwise call
   `input_simulator.last_paste.note_session_paste(segments, session_id)` (#84, #321:
   Shift+Enter replaces a session of one segment, or this whole session) and play the chime, on the GUI
   thread, when `misc.noise_on_completion` is truthy.
4. (#89) The transcript box beside the REC label closes AFTER the paste, whatever it did:
   `rec_indicator.end_session_text()` (when `rec_indicator` is truthy) runs on the GUI thread
   from the typing worker's `finally`; a session with nothing to paste (step 1) closes it at once. Neither
   does when the next session has begun meanwhile (#287): the box is that one's now.
   While the session's last segment is still being transcribed (the label says Transcribing) the
   box stays with the text so far, and that segment's text is appended when it arrives (§17.5).

A cancelled session (`stop()`) emits no `sessionEndedSignal` and pastes nothing; its segments are
in the correction history like every other transcription, and `stop_result_thread()` closes the box.

## 18. The `if __name__ == '__main__'` block

In this order. First `wayland_session.prefer_xwayland()` (#180): in a Wayland session with
XWayland and no `QT_QPA_PLATFORM` of the user's, Qt's windows go through XWayland (`xcb`), as
`packaging/linux/AppRun` has them, so the REC label never takes the focus; it comes before anything
makes a QApplication (pinned by `tests/test_qt_platform_choice.py`). Then
`tls.use_os_trust_store()`: it comes before any HTTPS, and it writes nothing (pinned by
`tests/test_tls.py`).

**(0) The single-instance guard** (0.2.1, replacing the rc.8 [QUIRK] of §1 and §10;
`docs/single-instance-design.md`).
- `headless = '--selftest' in sys.argv or '--update-check' in sys.argv`.
- `guest = _is_replay_run(sys.argv[1:])`: `debug_trace.REPLAY_FLAG` is present, bare or as
  `--replay=x`. `main` reads the arguments itself because it calls `debug_trace` only through
  `install_log_stamps()` and `attach()` (pinned by `tests/test_debug_trace.py`). A `--replay`
  run is a full GUI run next to the real app, so it takes no lock and no socket.
- Unless headless or a guest, `outcome = single_instance.claim()`, **before
  `prepare_frozen_environment()`** (round 2, review m3). Since #57 the claim is not in this
  block: it is the module's prologue, before the heavy imports,
  `_CLAIM = single_instance.claim_at_entry(sys.argv[1:]) if __name__ == '__main__' else None`
  (None for a headless or guest launch, `single_instance.guarded`), followed by
  `if _CLAIM in (single_instance.WOKE, single_instance.WAITING): sys.exit(0)`. This block acts on `_CLAIM`. Seeding `config.yaml` and opening
  the log file are first-run writes, and a losing launch must make none. It needs nothing
  from step (1), because the theme resolves assets through `app_paths.bundle_dir()`, not the
  working directory.
  - `WOKE`: a running primary answered `show`, so `sys.exit(0)`, having written nothing.
  - `NOT_RESPONDING`: a process holds the lock but did not answer within
    `single_instance.WAKE_TIMEOUT_S`. `report_not_responding()` prints the two texts and
    shows them in a themed `Modal.message`:
    - title `NOT_RESPONDING_TITLE` = "WhisperWriter is already running but not responding",
      zh-TW 「WhisperWriter 已在執行但沒有回應」;
    - body `NOT_RESPONDING_MESSAGE`, which says it may still be starting and how to end it.

    The dialog uses the system interface language, because reading the setting would run
    `ConfigManager.initialize()`, which may rewrite the configuration the other process
    owns. Then `sys.exit(single_instance.EXIT_NOT_RESPONDING)` (3). The other process is
    never killed. On Windows every report through `report_not_responding` asks for the
    foreground once its dialog is shown (a 0 ms timer: `single_instance.allow_foreground(os.getpid())`,
    `raise_()` and `activateWindow()` of the window the running `Modal` is in, #137).
  - `WAITING` (#137): the holder says it is still starting and another second launch waits for
    it (an earlier one; on Windows a newer one), so `sys.exit(0)` at the top of the module like `WOKE`, nothing shown.
    The prologue is `if _CLAIM in (WOKE, WAITING): sys.exit(0)`.
  - `STILL_STARTING` (#137): the holder said it was still starting and
    `single_instance.STARTING_TIMEOUT_S` (120 s) ran out. `report_still_starting()` shows
    `STILL_STARTING_TITLE` = "WhisperNib is still starting" (zh-TW 「WhisperNib 還在啟動中」) and
    `STILL_STARTING_MESSAGE` through `report_not_responding(title, message)`, then exit 3.
    `WhisperWriterApp.run()` schedules `single_instance.mark_ready` with `QTimer.singleShot(0, ...)`
    before `app.exec()`.
  - `CANNOT_WAKE` (round 5): a process holds the lock, and this user has no local socket to
    wake it with (`ipc_name()` is None). `report_cannot_wake()` shows `CANNOT_WAKE_TITLE` =
    "WhisperWriter is already running (its window cannot be brought up)", zh-TW
    「WhisperWriter 已在執行（無法喚醒視窗）」, and `CANNOT_WAKE_MESSAGE` (open it from its tray
    icon), through the same `report_not_responding(title, message)`. Then exit 3. It never
    starts a second instance.
  - `OTHER_INSTALL` (#33): this is the AppImage and the lock's holder is a source install
    (`single_instance.is_other_install`). `OTHER_INSTALL_TITLE` / `OTHER_INSTALL_MESSAGE` through
    `report_not_responding`, then exit 3; the other program's window is left alone. Decided
    before any waiting, also while the source install is still starting.
  - `PRIMARY`: go on.

**(1)** `frozen_paths = app_paths.prepare_frozen_environment()`. On the frozen Windows build
this sets up the per-user config under the user's application-data folder, a log file, and
cwd = the bundle directory. From the source tree it is a no-op returning a falsy value.

**(2)** If `'--selftest'` is anywhere in `sys.argv`: `from whispernib import selftest` and
`sys.exit(selftest.main(sys.argv[1:]))`. The list still contains `--selftest` itself. This is a
headless check of config, backend and post-processing, used by CI.

**(3)** Else if `'--update-check'` is in `sys.argv`: `from whispernib import updater` and
`sys.exit(updater.cli_main(sys.argv[1:]))`, a CI dry run of the updater with the build's own
token. `--selftest` wins when both are present.

**(4)** Else `app = WhisperWriterApp(config_seeded=bool(frozen_paths and
frozen_paths.get('seeded')), guest=guest)`. `config_seeded` is true only when the frozen build
seeded the config just now (the MSI's first run). Then `app.run()`. `--debug-trace` alone is an
ordinary, guarded run.

## 19. Threading and timing

- All methods run on the GUI thread, except: `_build_engine` and the job closure in `rebuild_backend`
  (worker thread `engine-reload`), `preserve_model` (the download worker's thread), the typing
  worker's `typewrite`, and the backend-notice emission (any thread, delivered queued).
- The activation callbacks (`on_activation`, `on_deactivation`) are invoked on the key listener's
  own backend thread, not the GUI thread (see `key_listener.md` §8). **[QUIRK]** they nevertheless
  touch Qt objects: `on_activation` may call `notify` (tray) and creates, connects and starts the
  recording thread there. Not pinned (it would need a real listener thread); the rewrite must not
  add blocking work to these two callbacks. (`on_transcription_complete` is a queued slot on the
  GUI thread.)
- No sleeps. The only timers are the 2-second deadline on an IPC client (§10) and Qt's own.

## 20. Logging

Console lines through `ConfigManager.console_print` (honours `misc.print_to_terminal`):
the repeated-activation message, the engine-reload-deferred message, the paste announcement.
Lines through plain `print` (always, to stdout): the interface language, "no configuration file"
on first run, `"<title>: <message>"` for every notice, the correction-hotkey failure lines, the
IPC listen failure. Only the notice format and the presence of the named values in those lines
are pinned; the rest of the wording is free.

## 21. (removed) the `run.py` launcher

The root-level `run.py` launcher is gone (issue #18). It only printed a banner, loaded `.env`
and ran the main module in a child process; nothing in the repository used it: `bin/whisperwriter`,
the systemd units and the Windows MSI all start the main module directly (since #18 as
`python -m whispernib`, and the MSI as the frozen `whispernib/main.py`), and the extra process layer
left the real application orphaned when the wrapper was signalled. Its three tests were removed
together with this section.

## 22. Failures: the toast, the label's reason, the 診斷 page (0.3.0, #69)

Tests: tests/test_error_wiring.py (this file), test_error_toast.py, test_recent_errors.py.

- `initialize_components()` registers `_error_reported` on `error_log` (`_error_listener`; removed in
  `cleanup()`). A report from any thread reaches `show_error(entry)` on the GUI thread through
  `_run_on_gui`, in the order made.
- `show_error(entry)` (GUI thread; nothing once `_shutting_down`): `ErrorToaster.notify(entry)`
  (not for an entry whose code is in `error_log.QUIET_CODES`, i.e. `replace-refused`, #84: the
  correction paste has already told the user; such an entry only refreshes the list below and
  sets no label)
  (made on first use; its `detailsRequested` is `show_error_details`, which opens the 診斷 page,
  `AppWindow.show_diagnostics()`); the open window re-reads its list (`refresh_recent_errors`);
  then the REC label: nothing for an entry with a `fallback` (the take went through; the toast
  says so), nor for one with `told`: `paste_correction` has shown what happened and what to do, as
  `announce_paste('failed', …)` (#434); `set_error_reason(error_log.entry_label(entry))`, which is
  `category_label(category)` and for a failed paste what to do, for a failure the recorder
  announces itself (the recorder's `'error'` status follows and uses the reason); for the stages
  in `error_log.STANDALONE_STAGES` (`'model_load'`, `'paste'`), which have no such status, the
  reason AND `updateStatus('error')`. While a recording thread runs the REC label is not taken away:
  `show_notice(<the reason>, theme.RED, icon='warning-circle')` instead, which stands beside it (#434).
- Reports made by main.py: a failed first engine load and a failed rebuild (stage `'model_load'`,
  beside the existing notice and tray state); the typing worker's `on_error` (stage `'paste'`).
- `connect_window()` connects the window's `simulateErrorRequested` to `on_simulate_error(kind)`:
  `'model-load'` rebuilds the engine now (`reload_backend()`), the other kinds wait for their take.
- The `__main__` block calls `_arm_simulated_errors()` before the application is made:
  `--simulate-error KIND` / WHISPERNIB_SIMULATE_ERROR arm one simulated failure; an unknown kind
  prints the list of kinds to stderr and exits with status 2.

## 23. Not pinned (could not be, or would hang / touch a platform)

- Actual Windows behaviour of the Win32 hotkey classes: only
  the call structure is tested, with fakes.
- That the SIGUSR1 handler really dumps stacks (only the registration call is tested).
- The wording of the console lines and the banner (see §20).
- Real notifications through a real tray (the `Tray` class is `src/whispernib/tray.py`'s subject).
- A running event loop: `run()` is tested with a fake application object.
