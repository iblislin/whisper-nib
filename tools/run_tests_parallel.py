#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Run the whole test suite in N parallel shards (issue #66).

    ~/venv/whisper-writer/bin/python tools/run_tests_parallel.py            # 12 shards
    ~/venv/whisper-writer/bin/python tools/run_tests_parallel.py --jobs 6
    ~/venv/whisper-writer/bin/python tools/run_tests_parallel.py --modules test_tray test_chime

The serial command keeps working and runs the same tests:

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest discover -s tests -t .

(`-t .` imports tests/__init__.py, which gives the process a throwaway HOME; see
tests/test_user_dirs_guard.py.)

How it works:

- The module list is what `unittest discover -s tests` finds (top level = tests/, so the
  names are `test_x` and `rewrite_specs.test_y`): `test*.py` files with a valid module name,
  recursing only into directories that are packages (have an `__init__.py`).
- Modules are spread over the shards longest-first onto the least-loaded shard. A module's
  weight is its duration from the last run (kept in `.test-durations.json`, git-ignored);
  a module with no recorded duration is weighted by its file size, scaled to seconds by the
  ratio of the modules that have both.
- Each shard is one `python` subprocess that runs its modules one after another with the
  standard unittest runner and writes a JSON result. It gets its own HOME, XDG_CONFIG_HOME,
  XDG_DATA_HOME, XDG_CACHE_HOME and TMPDIR, all fresh temp directories that are removed
  afterwards, plus QT_QPA_PLATFORM=offscreen. Nothing a test writes through those can reach
  the real ~/.config/WhisperWriter, and two shards never share a temp dir.
- Between two modules of a shard the worker deletes what the first scheduled with
  `deleteLater()` (unittest runs no event loop, so those objects would stay alive), collects
  the widgets it left in reference cycles and puts fomantic-qt's configuration back to its
  defaults.
- A module that asserts real wall-clock timing declares `PARALLEL_SAFE = False` at module
  level. Those run after the parallel shards have finished, one at a time, each alone in its
  own isolated shard, so no other shard competes for the CPU while they measure.
- A module that raises `unittest.SkipTest` while it is imported is a skipped module: it counts
  once in `skipped`, its name and reason are printed in the summary, and the shard goes on.
  Any other import error is still an error.
- One test runs at most TEST_LIMIT_S (300 s; `WW_TEST_LIMIT_S` overrides it): a shard held longer
  dumps the stack of every thread into its log and ends, and the summary lists its unfinished
  modules as `NO RESULT` (#194). Without it a test stuck in a lock or a Qt call held the shard for
  the whole `--timeout`, an hour, with nothing in the log to name the wait.
- The exit status is 0 only when every shard finished and no test failed or errored.

Wrap it the way every test run on the workstation is wrapped (docs/dev-setup.md).
Standard library only: it runs before any package is installed.
"""
import argparse
import faulthandler
import gc
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(REPO, 'tests')
DURATIONS_FILE = os.path.join(REPO, '.test-durations.json')
DEFAULT_JOBS = 12
DEFAULT_TIMEOUT = 3600
TEST_LIMIT_S = 300      # one test; the longest module of the suite takes 102 s (#194)

# unittest.loader.VALID_MODULE_NAME, which discover() uses to accept a file name.
VALID_MODULE_NAME = re.compile(r'[_a-z]\w*\.py$', re.IGNORECASE)
PATTERN = 'test*.py'

# The isolated directories each shard gets, as (environment variable, sub-directory).
ISOLATED_DIRS = (('HOME', 'home'), ('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'),
                 ('XDG_CACHE_HOME', 'cache'), ('TMPDIR', 'tmp'))

SANDBOX_ENV = 'WW_TEST_SANDBOX'     # tests/user_dirs_sandbox.py; read by tests/test_user_dirs_guard.py

PROGRESS_PREFIX = '@@ww-progress '


# ---------------------------------------------------------------- discovery

def discover_modules(tests_dir=TESTS_DIR):
    """Dotted module names, sorted, of the test files `unittest discover -s tests_dir` loads
    (with tests_dir as the top level): `test*.py` files with a valid module name, recursing
    only into packages, i.e. directories with an __init__.py (unittest ignores the rest)."""
    from fnmatch import fnmatch
    found = []

    def walk(directory, prefix):
        for entry in sorted(os.listdir(directory)):
            full = os.path.join(directory, entry)
            if os.path.isfile(full):
                if VALID_MODULE_NAME.match(entry) and fnmatch(entry, PATTERN):
                    found.append(prefix + entry[:-3])
            elif os.path.isdir(full) and os.path.isfile(os.path.join(full, '__init__.py')):
                walk(full, prefix + entry + '.')

    walk(tests_dir, '')
    return sorted(found)


def module_path(name, tests_dir=TESTS_DIR):
    return os.path.join(tests_dir, *name.split('.')) + '.py'


# A module that asserts real wall-clock timing (a GUI stall bound, a ticker gap) declares
# `PARALLEL_SAFE = False` at module level; it then runs alone after the parallel shards, where
# the other shards cannot steal its CPU. Read from the source, so the parent never imports a
# test module.
PARALLEL_SAFE_MARKER = re.compile(r'^PARALLEL_SAFE\s*=\s*False\b', re.MULTILINE)


def timing_modules(modules, tests_dir=TESTS_DIR):
    """The modules among `modules` whose source declares `PARALLEL_SAFE = False`."""
    found = []
    for name in modules:
        with open(module_path(name, tests_dir), encoding='utf-8') as handle:
            if PARALLEL_SAFE_MARKER.search(handle.read()):
                found.append(name)
    return found


# ---------------------------------------------------------------- balancing

def load_durations(path=DURATIONS_FILE):
    """{module: seconds} from the last run; {} when the file is missing or unreadable."""
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: float(v) for k, v in data.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and v >= 0}


def save_durations(new, path=DURATIONS_FILE):
    """Merge `new` into the file; modules not run this time keep their old duration."""
    merged = load_durations(path)
    merged.update(new)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(dict(sorted(merged.items())), handle, indent=1)
        handle.write('\n')
    os.replace(tmp, path)


def weights(modules, durations, sizes):
    """{module: weight in seconds}. A recorded duration wins; otherwise the file size, scaled
    by the seconds-per-byte of the modules that have both (1 s per KiB when none do)."""
    known = [m for m in modules if m in durations and sizes.get(m, 0) > 0]
    total_bytes = sum(sizes[m] for m in known)
    rate = (sum(durations[m] for m in known) / total_bytes) if total_bytes else 1 / 1024
    return {m: durations[m] if m in durations else sizes.get(m, 0) * rate for m in modules}


def shard(modules, weight, jobs):
    """Longest-processing-time-first: each module, heaviest first, goes to the shard with the
    least weight so far (ties: the lowest index). Returns a list of at most `jobs` non-empty
    module lists, each keeping the heaviest-first order."""
    jobs = max(1, min(jobs, len(modules)))
    shards = [[] for _ in range(jobs)]
    loads = [0.0] * jobs
    for module in sorted(modules, key=lambda m: (-weight[m], m)):
        i = min(range(jobs), key=lambda k: (loads[k], k))
        shards[i].append(module)
        loads[i] += weight[module]
    return [s for s in shards if s]


# ---------------------------------------------------------------- the worker (one shard)

def _test_ids(pairs):
    return [{'id': test.id(), 'traceback': text} for test, text in pairs]


def _module_skip(seconds, reason):
    """The report entry of a module that raised SkipTest at import: one skip, no test run."""
    return {'seconds': round(seconds, 3), 'run': 0, 'failures': [], 'errors': [], 'skipped': 1,
            'expected_failures': 0, 'unexpected_successes': [],
            'skip_reason': reason or 'no reason given'}


def reset_fomantic_config():
    """Put fomantic-qt's process-wide root em, font family and theme variables back to its
    defaults, unfrozen.

    fomantic-qt freezes that configuration at the first widget and then refuses a different
    `configure()`; the application theme configures it (the app font's size and family), so a
    module that applies the theme failed with "must be called before the first widget" whenever
    an earlier module in the same shard had built one, and a module that had applied the theme
    left every later one at its root. Each module starts from the defaults, like it starts
    from a fresh HOME. Only when the package was already imported (this runner imports nothing
    else of the project), and only its own private state is touched.
    """
    config = sys.modules.get('fomantic_qt.config')
    if config is not None:
        config._em_px = config.FOMANTIC_EM_PX
        config._families = None
        config._frozen = False
        apply_variables = getattr(config, '_apply_variables', None)   # fomantic-qt with variables
        if apply_variables is not None:
            apply_variables({})         # the app's regular progress weight (theme.configure_fomantic)


def flush_deferred_deletes():
    """Really delete what the last module scheduled with `deleteLater()`.

    unittest never runs an event loop, so a test's `addCleanup(widget.deleteLater)` leaves the
    widget alive; a settings window kept like that is still a live object with timers and a
    stylesheet to restyle when the next module starts work (measured 2026-12-12: test_keycap_fit
    took 181 s instead of 10 s after test_settings_widgets, and test_debug_trace counted a second
    stall after test_settings_rc4d). Honouring the request between modules is what the test
    meant. Only when Qt was already imported, and only objects already scheduled for deletion.
    """
    core = sys.modules.get('PySide6.QtCore')
    if core is not None and core.QCoreApplication.instance() is not None:
        core.QCoreApplication.sendPostedEvents(None, core.QEvent.Type.DeferredDelete)


def collect_garbage_widgets():
    """Run the cycle collector here, on the main thread, with no Qt call on the stack (#134).

    A widget that only a reference cycle keeps alive is freed whenever the collector next runs,
    in some later module: on a worker thread, or inside a Qt call that walks a widget list, that
    is a crash blamed on the wrong module (.claude/rules/pyside-pitfalls.md). Measured over the
    whole suite on 2026-12-16: live garbage widgets were left at 2 of 271 module boundaries (8 by
    the form-widgets module, 2 by test_app_logging); at 83 there were also wrappers of widgets Qt had
    deleted, 357,000 in all. The passes took 68 s of all shards together, 9 s of the worst one. Only when QtWidgets was
    imported: nothing else is at risk."""
    if 'PySide6.QtWidgets' in sys.modules:
        gc.collect()


def reset_application_look():
    """Give the next module an application that looks as a new one does.

    A module that applies the program's theme and leaves it there changes the font, the palette and
    the style sheet for every module behind it in the shard; which ones those are changes with the
    measured durations. Four unrelated tests failed that way on 2026-12-17 (#149)."""
    widgets = sys.modules.get('PySide6.QtWidgets')
    app = None if widgets is None else widgets.QApplication.instance()
    if app is None or not app.inherits('QApplication'):
        return
    from PySide6.QtGui import QFontDatabase, QPalette
    theme = sys.modules.get('whisperwriter.ui.theme')
    if theme is not None:
        theme.remove_theme_helpers(app)
    if app.styleSheet():
        from whisperwriter.ui.widgets.widget_lists import set_style_sheet
        set_style_sheet(app, '')
    app.setPalette(QPalette())
    app.setFont(QFontDatabase.systemFont(QFontDatabase.GeneralFont))


def left_without_widgets(name):
    """The report entry's error when module `name` left an application that can hold no widget
    behind (a QCoreApplication or QGuiApplication), else None.

    Qt has one application per process. The next module finds it with `QApplication.instance() or
    ...`, makes a widget and the whole shard aborts ("Cannot create a QWidget without
    QApplication"), or not, depending on which modules share the shard. The module that made it is
    the one to blame, so it is shut down here and the modules behind it still run."""
    core = sys.modules.get('PySide6.QtCore')
    app = None if core is None else core.QCoreApplication.instance()
    if app is None or app.inherits('QApplication'):
        return None
    kind = app.metaObject().className()
    app.shutdown()
    return {'id': f'{name} (after its last test)',
            'traceback': f'{name} left a {kind} behind. A module that needs an application makes a '
                         f'QApplication: every widget of a later module in this process would '
                         f'abort it.'}


def test_limit_s():
    """How long one test may run before the shard dumps every stack and ends (WW_TEST_LIMIT_S
    overrides it, for the test of this very mechanism)."""
    try:
        return float(os.environ.get('WW_TEST_LIMIT_S', ''))
    except ValueError:
        return TEST_LIMIT_S


class WatchedResult(unittest.TextTestResult):
    """A result that arms faulthandler's watchdog for every test (#194).

    Every wait in the tests has a limit (tests/wait_support.py), but a test can still be held in
    a place no such limit reaches: a lock, a join, a call into Qt. The shard then sat for the
    whole shard timeout (an hour) at 0.3 % CPU, and its log held nothing but the name of the
    test. The watchdog is C code on its own thread, so it fires while the main thread is stuck:
    it writes the stack of EVERY thread to the shard log and ends the process, whose log then
    names the wait. The parent reports the shard's modules as having no result."""

    def startTest(self, test):
        super().startTest(test)
        faulthandler.dump_traceback_later(test_limit_s(), exit=True, file=sys.__stderr__)

    def stopTest(self, test):
        faulthandler.cancel_dump_traceback_later()
        super().stopTest(test)


def run_worker(modules, result_path, tests_dir=TESTS_DIR):
    """Run `modules` one after another in this process and write the JSON result."""
    sys.path.insert(0, tests_dir)          # what discover does with its top-level dir
    # Progress lines go to the parent on the original stdout; everything else a test (or a
    # child it starts) prints to fd 1 goes to the shard log with stderr.
    progress = os.fdopen(os.dup(1), 'w', encoding='utf-8')
    sys.stdout.flush()
    os.dup2(2, 1)
    loader = unittest.TestLoader()
    runner = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=WatchedResult)
    report = {'modules': {}}
    for index, name in enumerate(modules, 1):
        started = time.monotonic()
        flush_deferred_deletes()
        collect_garbage_widgets()
        reset_application_look()
        reset_fomantic_config()        # before the import: a module may apply the theme there
        try:
            suite = loader.loadTestsFromName(name)
        except unittest.SkipTest as skip:
            # Raised while the module is imported. It used to escape from here and kill the
            # whole shard (issue #24); now the module is one skip and the shard goes on.
            seconds = time.monotonic() - started
            entry = _module_skip(seconds, str(skip))
            status, run = 'SKIP', 0
        else:
            result = runner.run(suite)
            seconds = time.monotonic() - started
            entry = {'seconds': round(seconds, 3), 'run': result.testsRun,
                     'failures': _test_ids(result.failures), 'errors': _test_ids(result.errors),
                     'skipped': len(result.skipped),
                     'expected_failures': len(result.expectedFailures),
                     'unexpected_successes': [t.id() for t in result.unexpectedSuccesses]}
            left = left_without_widgets(name)
            if left is not None:
                entry['errors'].append(left)
            bad =(len(entry['failures']) + len(entry['errors'])
                   + len(entry['unexpected_successes']))
            status, run = ('FAIL' if bad else 'ok'), result.testsRun
        report['modules'][name] = entry
        print(f'{PROGRESS_PREFIX}{index}/{len(modules)} {name} {run} {status} {seconds:.1f}',
              file=progress, flush=True)
        # Written after every module, so a crash later in the shard keeps what finished.
        with open(result_path + '.tmp', 'w', encoding='utf-8') as handle:
            json.dump(report, handle)
        os.replace(result_path + '.tmp', result_path)
    report['complete'] = True
    with open(result_path + '.tmp', 'w', encoding='utf-8') as handle:
        json.dump(report, handle)
    os.replace(result_path + '.tmp', result_path)
    failed = any(e['failures'] or e['errors'] or e['unexpected_successes']
                 for e in report['modules'].values())
    return 1 if failed else 0


# ---------------------------------------------------------------- the parent

def isolated_env(base_env, shard_root):
    """A copy of base_env whose HOME / XDG_*_HOME / TMPDIR point into shard_root (created
    here), with Qt forced offscreen.

    The X authority file stays the real one: pynput connects to $DISPLAY when it is imported,
    and without XAUTHORITY Xlib looks for $HOME/.Xauthority, which the fresh HOME lacks. It is
    only read, and the serial run uses exactly that file."""
    env = dict(base_env)
    if 'XAUTHORITY' not in env and 'HOME' in env:
        xauthority = os.path.join(env['HOME'], '.Xauthority')
        if os.path.isfile(xauthority):
            env['XAUTHORITY'] = xauthority
    for variable, sub in ISOLATED_DIRS:
        path = os.path.join(shard_root, sub)
        os.makedirs(path, mode=0o700, exist_ok=True)
        env[variable] = path
    env['QT_QPA_PLATFORM'] = 'offscreen'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    # tests/test_user_dirs_guard.py: this is the sandbox the shard's HOME lives in
    env[SANDBOX_ENV] = shard_root
    # #48: no test reaches the real OS credential store (tests/user_dirs_sandbox.py)
    env['PYTHON_KEYRING_BACKEND'] = 'keyring.backends.fail.Keyring'
    # #142: nor logind: a suite that runs while the developer's screen is locked would paste nothing
    env['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=/nonexistent/no-system-bus-in-tests'
    # #49: nor the desktop's portal on the session bus (whisperwriter/wayland/portal.py)
    env['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=/nonexistent/no-session-bus-in-tests'
    # #154: nor GitHub (a source run asks it for the model lists): every request that is not for
    # this machine goes to a proxy nobody listens on (tests/user_dirs_sandbox.py)
    for name in ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY'):
        env[name] = 'http://127.0.0.1:9'
    for name in ('no_proxy', 'NO_PROXY'):
        env[name] = '127.0.0.1,localhost,::1'
    return env


def summarize(shard_results):
    """Totals over the shards.

    shard_results: list of {'index', 'modules' (planned), 'seconds', 'returncode',
    'report' (the worker JSON or None), 'log'}. Returns a dict with the totals, the
    failing / erroring test ids (each with its module and traceback), the modules that never
    reported (a crashed or killed shard) and `ok`."""
    totals = {'run': 0, 'failures': 0, 'errors': 0, 'skipped': 0, 'expected_failures': 0,
              'unexpected_successes': 0}
    problems, missing, shards, module_skips = [], [], [], []
    for res in shard_results:
        report = res.get('report') or {}
        done = report.get('modules', {})
        for module in res['modules']:
            entry = done.get(module)
            if entry is None:
                missing.append({'module': module, 'shard': res['index'], 'log': res['log']})
                continue
            totals['run'] += entry['run']
            totals['skipped'] += entry['skipped']
            if 'skip_reason' in entry:
                module_skips.append({'module': module, 'shard': res['index'],
                                     'reason': entry['skip_reason']})
            totals['expected_failures'] += entry['expected_failures']
            for kind in ('failures', 'errors'):
                totals[kind] += len(entry[kind])
                for item in entry[kind]:
                    problems.append({'kind': kind[:-1] if kind == 'errors' else 'failure',
                                     'module': module, 'id': item['id'],
                                     'traceback': item['traceback'], 'shard': res['index']})
            totals['unexpected_successes'] += len(entry['unexpected_successes'])
            for test_id in entry['unexpected_successes']:
                problems.append({'kind': 'unexpected success', 'module': module,
                                 'id': test_id, 'traceback': '', 'shard': res['index']})
        shards.append({'index': res['index'], 'modules': len(res['modules']),
                       'tests': sum(done[m]['run'] for m in res['modules'] if m in done),
                       'seconds': res['seconds'], 'returncode': res['returncode']})
    bad_exit = [s for s in shards if s['returncode'] != 0 and not any(
        p['shard'] == s['index'] for p in problems)]
    ok = not problems and not missing and not bad_exit
    return {'totals': totals, 'problems': problems, 'missing': missing, 'shards': shards,
            'bad_exit': bad_exit, 'module_skips': module_skips, 'ok': ok}


def format_summary(summary, wall):
    lines = []
    for s in summary['shards']:
        lines.append(f"  shard {s['index']:2d}: {s['modules']:3d} modules {s['tests']:5d} tests "
                     f"{s['seconds']:7.1f}s  exit={s['returncode']}")
    for p in summary['problems']:
        lines.append('')
        lines.append(f"{p['kind'].upper()}: {p['id']}  (module {p['module']}, "
                     f"shard {p['shard']})")
        if p['traceback']:
            lines.append(p['traceback'].rstrip())
    for k in summary['module_skips']:
        lines.append('')
        lines.append(f"SKIPPED MODULE: {k['module']}  (shard {k['shard']}): {k['reason']}")
    for m in summary['missing']:
        lines.append(f"NO RESULT: module {m['module']} (shard {m['shard']} crashed or was "
                     f"killed; log {m['log']})")
    for s in summary['bad_exit']:
        lines.append(f"SHARD {s['index']} exited {s['returncode']} without a failing test")
    t = summary['totals']
    lines.append('')
    lines.append(f"Ran {t['run']} tests in {wall:.1f}s over {len(summary['shards'])} shards: "
                 f"failures={t['failures']} errors={t['errors']} skipped={t['skipped']} "
                 f"expected_failures={t['expected_failures']} "
                 f"unexpected_successes={t['unexpected_successes']} "
                 f"no_result_modules={len(summary['missing'])}")
    lines.append('OK' if summary['ok'] else 'FAILED')
    return '\n'.join(lines)


def _pump(index, stream, total, lock):
    """Echo a shard's progress lines as they arrive."""
    for raw in stream:
        line = raw.rstrip('\n')
        if line.startswith(PROGRESS_PREFIX):
            with lock:
                print(f'[shard {index:2d}] {line[len(PROGRESS_PREFIX):]}', flush=True)


def plan_runs(modules, weight, jobs, serial):
    """The shards for the parallel phase, then one single-module run per module in `serial`
    (the modules that measure wall-clock timing), which run alone after the parallel phase.
    Returns (parallel shards, serial runs)."""
    serial = set(serial)
    parallel = [m for m in modules if m not in serial]
    shards = shard(parallel, weight, jobs) if parallel else []
    return shards, [[m] for m in sorted(serial & set(modules))]


def run_parallel(modules, jobs, python, tests_dir, log_dir, timeout, durations_path):
    sizes = {m: os.path.getsize(module_path(m, tests_dir)) for m in modules}
    shards, serial_runs = plan_runs(
        modules, weights(modules, load_durations(durations_path), sizes), jobs,
        timing_modules(modules, tests_dir))
    os.makedirs(log_dir, exist_ok=True)
    sandbox = tempfile.mkdtemp(prefix='wwt-')
    print(f'{len(modules)} modules: {len(shards)} parallel shards, then {len(serial_runs)} '
          f'timing module(s) alone ({" ".join(r[0] for r in serial_runs) or "none"}); '
          f'logs in {log_dir}', flush=True)
    lock = threading.Lock()
    procs = []
    started = time.monotonic()

    def start(index, mods):
        root = os.path.join(sandbox, f's{index:02d}')
        env = isolated_env(os.environ, root)
        result_path = os.path.join(log_dir, f'shard-{index:02d}.json')
        log_path = os.path.join(log_dir, f'shard-{index:02d}.log')
        log = open(log_path, 'w', encoding='utf-8')
        cmd = [python, os.path.abspath(__file__), '--worker', '--result', result_path,
               '--tests-dir', tests_dir, '--', *mods]
        proc = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=subprocess.PIPE,
                                stderr=log, stdin=subprocess.DEVNULL, text=True,
                                start_new_session=True)
        pump = threading.Thread(target=_pump, args=(index, proc.stdout, len(mods), lock),
                                daemon=True)
        pump.start()
        entry = {'index': index, 'modules': mods, 'proc': proc, 'log': log_path,
                 'log_handle': log, 'result': result_path, 'pump': pump,
                 'started': time.monotonic(), 'seconds': None}
        procs.append(entry)
        return entry

    def wait(pending):
        pending = list(pending)
        while pending:
            time.sleep(0.2)
            for p in list(pending):
                code = p['proc'].poll()
                elapsed = time.monotonic() - p['started']
                if code is None and elapsed > timeout:
                    os.killpg(p['proc'].pid, 9)
                    code = p['proc'].wait()
                if code is not None:
                    p['seconds'] = elapsed
                    p['returncode'] = code
                    p['pump'].join(timeout=5)
                    p['log_handle'].close()
                    pending.remove(p)
                    with lock:
                        print(f'[shard {p["index"]:2d}] finished exit={code} in {elapsed:.1f}s '
                              f'({len(pending)} still running)', flush=True)

    try:
        wait([start(index, mods) for index, mods in enumerate(shards, 1)])
        for index, mods in enumerate(serial_runs, len(shards) + 1):
            print(f'[shard {index:2d}] {mods[0]} alone (it measures wall-clock timing)',
                  flush=True)
            wait([start(index, mods)])
    finally:
        for p in procs:
            if p['proc'].poll() is None:
                os.killpg(p['proc'].pid, 9)
                p['proc'].wait()
        shutil.rmtree(sandbox, ignore_errors=True)
    wall = time.monotonic() - started
    results = []
    for p in procs:
        try:
            with open(p['result'], encoding='utf-8') as handle:
                report = json.load(handle)
        except (OSError, ValueError):
            report = None
        results.append({'index': p['index'], 'modules': p['modules'], 'seconds': p['seconds'],
                        'returncode': p['returncode'], 'report': report, 'log': p['log']})
    summary = summarize(results)
    new = {}
    for r in results:
        for module, entry in ((r['report'] or {}).get('modules') or {}).items():
            new[module] = entry['seconds']
    if new and durations_path:
        save_durations(new, durations_path)
    print(format_summary(summary, wall), flush=True)
    return 0 if summary['ok'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[1].strip(),
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--jobs', '-j', type=int, default=DEFAULT_JOBS,
                        help=f'number of shards (default {DEFAULT_JOBS})')
    parser.add_argument('--modules', nargs='+', metavar='MODULE',
                        help='run only these modules (dotted names as --list prints them)')
    parser.add_argument('--list', action='store_true', help='print the module list and exit')
    parser.add_argument('--python', default=sys.executable,
                        help='interpreter for the shards (default: this one)')
    parser.add_argument('--log-dir', help='where shard logs and results go '
                        '(default: a new directory under the temp dir, kept)')
    parser.add_argument('--timeout', type=float, default=DEFAULT_TIMEOUT,
                        help=f'kill a shard after this many seconds (default {DEFAULT_TIMEOUT})')
    parser.add_argument('--durations-file', default=DURATIONS_FILE,
                        help='per-module durations used for balancing (default: %(default)s)')
    parser.add_argument('--tests-dir', default=TESTS_DIR, help=argparse.SUPPRESS)
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--result', help=argparse.SUPPRESS)
    parser.add_argument('worker_modules', nargs='*', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    tests_dir = os.path.abspath(args.tests_dir)
    if args.worker:
        return run_worker(args.worker_modules, args.result, tests_dir)
    modules = discover_modules(tests_dir)
    if args.list:
        print('\n'.join(modules))
        return 0
    if args.modules:
        unknown = sorted(set(args.modules) - set(modules))
        if unknown:
            parser.error('unknown module(s): ' + ' '.join(unknown))
        modules = sorted(set(args.modules))
    log_dir = args.log_dir or tempfile.mkdtemp(prefix='ww-test-logs-')
    # SIGTERM (a stopped systemd scope, kill) unwinds like Ctrl-C, so the shards are killed
    # and the sandbox is removed by run_parallel's `finally`.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    return run_parallel(modules, args.jobs, args.python, tests_dir, log_dir, args.timeout,
                        args.durations_file)


if __name__ == '__main__':
    sys.exit(main())
