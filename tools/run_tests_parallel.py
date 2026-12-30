#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Run the whole test suite in N parallel shards (issue #66).

    ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py            # 12 shards
    ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --jobs 6
    ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_tray test_chime

The serial command keeps working and runs the same tests:

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -t .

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
- A shard that dies of a signal writes the Python and C stacks into its log (faulthandler), and the
  summary shows the end of that log: on 2026-12-23 one died with exit -11 on another machine, and
  nothing was left to say where.
- Every shard runs with MALLOC_PERTURB_=165 and GLIBC_TUNABLES=glibc.malloc.tcache_count=0 (#268):
  glibc fills what is freed, so that a use of freed memory tends to crash near its cause instead of
  rarely. The second switches off the per-thread cache: a small block (up to 1032 bytes, most Qt
  objects) that went into it was not filled. For each of the two, a value set by the caller wins
  (MALLOC_PERTURB_=0 turns the filling off, GLIBC_TUNABLES= leaves the cache on). A caller who has
  set GLIBC_TUNABLES for something else keeps exactly that: the runner does not add to it, so the
  cache stays on then. Child processes inherit both unless a test gives them an environment without
  them, and the summary of a shard that died of a signal names both. Only glibc reads them (other C
  libraries, Windows and macOS do not), and a glibc ignores a tunable that it does not know.
- The exit status is 0 only when every shard finished and no test failed or errored.

On GitHub Actions the suite runs as a matrix of jobs (#239, .github/workflows/tests.yml):

    python tools/run_tests_parallel.py --shard 3/6 --jobs 4 --log-dir logs     # one matrix job
    python tools/run_tests_parallel.py --shard timing --log-dir logs           # the job that runs alone
    python tools/run_tests_parallel.py --verify reports --expect-artifacts 7   # the last job

`--shard i/n` splits the modules WITHOUT the timing ones into n lists by the durations recorded in
`tools/test-durations.json` (committed, so every job computes the same split; `--shard-durations`
names another file; a sharded run never writes it) and runs list i with the usual `--jobs`
processes on this machine. `--shard timing` runs the timing modules, one at a time, and before them
the modules that declare `NEEDS_LFS_PICTURES = True`: they read the files of docs/images, which are in
Git LFS, and only that job fetches them (each fetch counts against the account's monthly traffic,
#408). A run without --shard needs them in the checkout. Every
module is in exactly one of the n + 1 selections. `--verify DIR` reads the `shard-*.json` of every
job (one sub-directory per job) and fails unless the modules they ran are exactly the module
list, each once, with nothing failed and every shard complete; `--write-durations FILE` writes
the durations it read, the way to refresh the committed file. A directory named `<job>-attempt-<n>`
is one attempt of a job: the newest one counts, and what was red before is named (#422).

`--coverage DIR` records which lines ran (#378): every shard, and every Python program that a test
starts, writes a data file into DIR/shard-NN, and at the end tools/coverage_report.py joins them into
DIR/coverage.data. The interpreter of the shards needs the `coverage` package. A shard that recorded
nothing fails the run; the durations are not saved, because recording makes the tests slower. Without
the option nothing changes.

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
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS_DIR = os.path.join(REPO, 'tests')
DURATIONS_FILE = os.path.join(REPO, '.test-durations.json')
# What `--shard` splits by (#239): committed, so every matrix job computes the same split.
SHARD_DURATIONS_FILE = os.path.join(REPO, 'tools', 'test-durations.json')
DEFAULT_JOBS = 12
DEFAULT_TIMEOUT = 3600
TEST_LIMIT_S = 300      # one test; the longest module of the suite takes 102 s (#194)
# Of a dead shard's log: how long a report of faulthandler may be, what is shown without one, and
# how much before one.
CRASH_LINES, CRASH_TAIL, CRASH_BEFORE = 400, 40, 30
PERTURB = '165'         # of MALLOC_PERTURB_: any value but 0; this one is 10100101 in bits
TUNABLES = 'glibc.malloc.tcache_count=0'    # without it a small freed block is not filled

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


# A module that reads the pictures of docs/images (Git LFS) declares `NEEDS_LFS_PICTURES = True` (#408).
# On GitHub it runs in the one job that fetches them.
LFS_PICTURES_MARKER = re.compile(r'^NEEDS_LFS_PICTURES\s*=\s*True\b', re.MULTILINE)


def _marked(marker, modules, tests_dir):
    found = []
    for name in modules:
        with open(module_path(name, tests_dir), encoding='utf-8') as handle:
            if marker.search(handle.read()):
                found.append(name)
    return found


def timing_modules(modules, tests_dir=TESTS_DIR):
    """The modules among `modules` whose source declares `PARALLEL_SAFE = False`."""
    return _marked(PARALLEL_SAFE_MARKER, modules, tests_dir)


def picture_modules(modules, tests_dir=TESTS_DIR):
    """The modules among `modules` whose source declares `NEEDS_LFS_PICTURES = True`."""
    return _marked(LFS_PICTURES_MARKER, modules, tests_dir)


def timing_job_modules(modules, tests_dir=TESTS_DIR):
    """What `--shard timing` runs: the timing modules and the ones that need the LFS pictures."""
    return sorted({*timing_modules(modules, tests_dir), *picture_modules(modules, tests_dir)})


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


def partition(modules, weight, count):
    """Longest-processing-time-first: each module, heaviest first, goes to the list with the
    least weight so far (ties: the lowest index). Returns exactly `count` lists (an empty one
    when there are fewer modules than lists), each keeping the heaviest-first order."""
    lists = [[] for _ in range(count)]
    loads = [0.0] * count
    for module in sorted(modules, key=lambda m: (-weight[m], m)):
        i = min(range(count), key=lambda k: (loads[k], k))
        lists[i].append(module)
        loads[i] += weight[module]
    return lists


def shard(modules, weight, jobs):
    """`partition` into at most `jobs` lists, without the empty ones."""
    jobs = max(1, min(jobs, len(modules)))
    return [s for s in partition(modules, weight, jobs) if s]


TIMING_SHARD = 'timing'


def parse_shard(spec):
    """`i/n` -> (i, n) with 1 <= i <= n; `timing` -> (TIMING_SHARD, None). ValueError otherwise."""
    if spec == TIMING_SHARD:
        return TIMING_SHARD, None
    match = re.fullmatch(r'(\d+)/(\d+)', spec)
    if match is None:
        raise ValueError(f"--shard wants i/n (for example 2/6) or '{TIMING_SHARD}', not {spec!r}")
    index, count = int(match.group(1)), int(match.group(2))
    if not 1 <= index <= count:
        raise ValueError(f'--shard {spec}: i must be from 1 to n')
    return index, count


def select_shard(modules, timing, weight, index, count):
    """The modules of matrix job `index` of `count` (`index` is TIMING_SHARD for the job that runs
    the timing modules). `timing` are the modules of that job (timing_job_modules); every module of
    `modules` is selected by exactly one of the count + 1 jobs."""
    if index == TIMING_SHARD:
        return sorted(set(timing) & set(modules))
    rest = [m for m in modules if m not in set(timing)]
    return partition(rest, weight, count)[index - 1]


# ---------------------------------------------------------------- the worker (one shard)

def _test_ids(pairs):
    return [{'id': test.id(), 'traceback': text} for test, text in pairs]


def _module_skip(name, seconds, reason):
    """The report entry of a module that raised SkipTest at import: one skip, no test run."""
    return {'seconds': round(seconds, 3), 'run': 0, 'failures': [], 'errors': [], 'skipped': 1,
            'expected_failures': 0, 'unexpected_successes': [],
            'skip_reason': reason or 'no reason given',
            'skip_details': [{'id': name, 'reason': reason or 'no reason given'}]}


def reset_fomantic_config():
    """Put fomantic-qt's process-wide root em, font family, theme variables and animation curves
    back to its defaults, unfrozen.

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
        config._easing, config._animations = None, {}       # (since fomantic-qt 0.20.0)
        config._frozen = False
        apply_variables = getattr(config, '_apply_variables', None)   # fomantic-qt with variables
        if apply_variables is not None:
            apply_variables({})         # the app's regular progress weight (theme.configure_fomantic)


def reset_engine_gate():
    """No dictation goes on when a module begins. One that ended with the program's status at "recording" left the
    gate of the engine paused, and a transcript in a later module waited until the shard was ended (2026-12-29)."""
    module = sys.modules.get('whispernib.engine_gate')
    if module is not None:
        for reason in module.GATE.state()['paused_reasons']:
            module.GATE.set_paused(reason, False)


def flush_deferred_deletes():
    """Really delete what was scheduled with `deleteLater()`: after each test, and between modules.

    unittest never runs an event loop, so a test's `addCleanup(widget.deleteLater)` leaves the
    widget alive; a settings window kept like that is still a live object with timers and a
    stylesheet to restyle when the next module starts work (measured 2026-12-12: test_keycap_fit
    took 181 s instead of 10 s after test_settings_widgets, and test_debug_trace counted a second
    stall after test_settings_rc4d). Honouring the request is what the test meant. Only when Qt was
    already imported, and only objects already scheduled for deletion.

    After each test, because many windows at once cost far more than one by one. For each animation
    that dies PySide 6.12 looks through all connections to plain Python functions that the process has
    (measured 2026-12-23: 1000 objects with one such connection 0.02 s, 20,000 of them 7.5 s). The
    45 settings windows of test_review_dialog cost the module behind it 100 to 280 s (#135).

    Three times, because Qt leaves what a deletion schedules for the next call: a window, then the
    helpers of its animations, then what those schedule. A call with nothing to do costs nothing.
    """
    core = sys.modules.get('PySide6.QtCore')
    if core is not None and core.QCoreApplication.instance() is not None:
        for _ in range(3):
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


def living_widgets():
    """How many widgets the process has (0 without a QApplication). Call it behind
    collect_garbage_widgets(): a widget that the collector frees while Qt walks its list is a crash."""
    widgets = sys.modules.get('PySide6.QtWidgets')
    app = None if widgets is None else widgets.QApplication.instance()
    if app is None or not app.inherits('QApplication'):
        return 0
    enabled = gc.isenabled()
    gc.disable()
    try:
        return len(app.allWidgets())
    finally:
        if enabled:
            gc.enable()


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
    theme = sys.modules.get('whispernib.ui.theme')
    if theme is not None:
        theme.remove_theme_helpers(app)
    if app.styleSheet():
        from whispernib.ui.widgets.widget_lists import set_style_sheet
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


# A module that leaves more than this fails. The program styles every widget again when its style sheet
# changes: 4000 left behind cost each module after it minutes (#135).
LEFT_WIDGETS_MAX = 1000


def _left_widgets(name, count):
    return {'id': f'{name} (after its last test)',
            'traceback': f'{name} left {count} widgets behind, more than {LEFT_WIDGETS_MAX}. close() only '
                         f'hides a widget: end it with close_and_delete() of tests/widget_support.py.'}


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
    names the wait. The parent reports the shard's modules as having no result.

    What a test and its cleanups scheduled for deletion goes behind them, as a cleanup of the same test:
    only that of tests/modal_guard.py comes later, so a modal that a deletion opens has its name.

    A test during which Qt says LOST_TIMER fails (#513): from then on the process can die at each event loop."""

    def startTest(self, test):
        super().startTest(test)
        self._log_read = log_since(None)[1]
        test.addCleanup(flush_deferred_deletes)
        faulthandler.dump_traceback_later(test_limit_s(), exit=True, file=sys.__stderr__)

    def stopTest(self, test):
        faulthandler.cancel_dump_traceback_later()
        if LOST_TIMER in log_since(self._log_read)[0]:
            self.errors.append((test, LOST_TIMER_TEXT))
        super().stopTest(test)


# What Qt says when an object with a running timer is destroyed on another thread than its own.
LOST_TIMER = 'QObject::~QObject: Timers cannot be stopped from another thread'
LOST_TIMER_TEXT = (
    f'Qt said "{LOST_TIMER}" during this test. A QObject whose timer ran was freed on a worker thread, mostly by '
    "Python's collector, and mostly one that an EARLIER test of the module has left behind. Its timer stays in the "
    'list of the main thread, whose next event loop reads freed memory. Delete such an object at the end of its '
    'test, on the main thread (tests/test_timer_owners.py).')


def log_since(position):
    """(what this process has written to its log from `position` on, where the log ends now). The log is
    stderr, when that is a file, as in a shard; else nothing. None: only the end."""
    try:
        if not stat.S_ISREG(os.fstat(2).st_mode):
            return '', 0
        end = os.fstat(2).st_size
        if position is None or end == position:
            return '', end
        with open('/proc/self/fd/2', 'rb') as log:
            log.seek(position)
            return log.read().decode('utf-8', 'replace'), end
    except OSError:                     # (no /proc)
        return '', 0


def cpu_times(path='/proc/self/schedstat'):
    """(seconds this process computed, seconds its main thread was ready and got no CPU), None for
    what the system does not tell. They say why a module took minutes instead of seconds: the
    machine was busy (it waited), our own code (it computed), or neither: it slept."""
    try:
        with open(path, encoding='ascii') as f:
            waited = int(f.read().split()[1]) / 1e9
    except (OSError, ValueError, IndexError):
        waited = None
    return time.process_time(), waited


def times_text(before, after):
    computed = f'cpu {after[0] - before[0]:.1f}'
    if before[1] is None or after[1] is None:
        return computed
    return f'{computed} waited {after[1] - before[1]:.1f}'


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
    before = living_widgets()
    for index, name in enumerate(modules, 1):
        started, times = time.monotonic(), cpu_times()
        reset_application_look()
        reset_fomantic_config()        # before the import: a module may apply the theme there
        reset_engine_gate()
        try:
            suite = loader.loadTestsFromName(name)
        except unittest.SkipTest as skip:
            # Raised while the module is imported. It used to escape from here and kill the
            # whole shard (issue #24); now the module is one skip and the shard goes on.
            seconds = time.monotonic() - started
            entry = _module_skip(name, seconds, str(skip))
            status, run, left_widgets = 'SKIP', 0, 0
        else:
            result = runner.run(suite)
            seconds = time.monotonic() - started
            entry = {'seconds': round(seconds, 3), 'run': result.testsRun,
                     'failures': _test_ids(result.failures), 'errors': _test_ids(result.errors),
                     'skipped': len(result.skipped),
                     'skip_details': [{'id': t.id(), 'reason': reason}
                                      for t, reason in result.skipped],
                     'expected_failures': len(result.expectedFailures),
                     'unexpected_successes': [t.id() for t in result.unexpectedSuccesses]}
            left = left_without_widgets(name)
            if left is not None:
                entry['errors'].append(left)
            flush_deferred_deletes()
            collect_garbage_widgets()
            flush_deferred_deletes()       # what the collected widgets scheduled (their animations)
            widgets = living_widgets()
            left_widgets, before = widgets - before, widgets
            if left_widgets > LEFT_WIDGETS_MAX:
                entry['errors'].append(_left_widgets(name, left_widgets))
            bad =(len(entry['failures']) + len(entry['errors'])
                   + len(entry['unexpected_successes']))
            status, run = ('FAIL' if bad else 'ok'), result.testsRun
        report['modules'][name] = entry
        left_text = f' left {left_widgets} widgets' if left_widgets > 0 else ''
        print(f'{PROGRESS_PREFIX}{index}/{len(modules)} {name} {run} {status} {seconds:.1f} '
              f'({times_text(times, cpu_times())}{left_text})', file=progress, flush=True)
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
    # a shard that dies of a signal writes the stacks into its log (crash_text() shows them)
    env['PYTHONFAULTHANDLER'] = '1'
    env.setdefault('MALLOC_PERTURB_', PERTURB)      # glibc overwrites what is freed (#268)
    env.setdefault('GLIBC_TUNABLES', TUNABLES)
    # tests/test_user_dirs_guard.py: this is the sandbox the shard's HOME lives in
    env[SANDBOX_ENV] = shard_root
    # #48: no test reaches the real OS credential store (tests/user_dirs_sandbox.py)
    env['PYTHON_KEYRING_BACKEND'] = 'keyring.backends.fail.Keyring'
    # #142: nor logind: a suite that runs while the developer's screen is locked would paste nothing
    env['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=/nonexistent/no-system-bus-in-tests'
    # #49: nor the desktop's portal on the session bus (whispernib/wayland/portal.py)
    env['DBUS_SESSION_BUS_ADDRESS'] = 'unix:path=/nonexistent/no-session-bus-in-tests'
    # #154: nor GitHub (a source run asks it for the model lists): every request that is not for
    # this machine goes to a proxy nobody listens on (tests/user_dirs_sandbox.py)
    for name in ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY'):
        env[name] = 'http://127.0.0.1:9'
    for name in ('no_proxy', 'NO_PROXY'):
        env[name] = '127.0.0.1,localhost,::1'
    return env


def coverage_env(folder):
    """The variables that make a shard, and every Python program that inherits them, record into `folder`
    (#378): coverage's .pth file in site-packages reads the first one when an interpreter starts."""
    return {'COVERAGE_PROCESS_START': os.path.join(REPO, 'pyproject.toml'),
            'COVERAGE_FILE': os.path.join(folder, 'data'),
            'COVERAGE_DEBUG': 'process',            # one entry for each process that starts, ...
            'COVERAGE_DEBUG_FILE': os.path.join(folder, 'processes.txt'),       # ... also a killed one
            'WN_COVERAGE_ROOT': REPO}


def join_coverage(python, folder, shards):
    """Join what the shards recorded. Returns (text, ok)."""
    done = subprocess.run([python, os.path.join(REPO, 'tools', 'coverage_report.py'), 'join', folder,
                           '--shards', str(shards)], capture_output=True, text=True, check=False)
    return (done.stdout + done.stderr).rstrip(), done.returncode == 0


def summarize(shard_results):
    """Totals over the shards.

    shard_results: list of {'index', 'modules' (planned), 'seconds', 'returncode',
    'report' (the worker JSON or None), 'log', optionally 'heap' (what it set for glibc)}.
    Returns a dict with the totals, the failing / erroring test ids (each with its module and
    traceback), the modules that never reported (a crashed or killed shard) and `ok`."""
    totals = {'run': 0, 'failures': 0, 'errors': 0, 'skipped': 0, 'expected_failures': 0,
              'unexpected_successes': 0}
    problems, missing, shards, module_skips, test_skips = [], [], [], [], []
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
            else:
                test_skips += entry.get('skip_details', [])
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
                       'seconds': res['seconds'], 'returncode': res['returncode'],
                       'log': res['log'], 'heap': res.get('heap')})
    bad_exit = [s for s in shards if s['returncode'] != 0 and not any(
        p['shard'] == s['index'] for p in problems)]
    ok = not problems and not missing and not bad_exit
    return {'totals': totals, 'problems': problems, 'missing': missing, 'shards': shards,
            'bad_exit': bad_exit, 'module_skips': module_skips, 'ok': ok,
            # sorted, whichever shard had them: the logs of two commits can be compared line by line
            'test_skips': sorted(test_skips, key=lambda skip: (skip['reason'], skip['id']))}


def crash_text(log):
    """What the log of a dead shard says of its end: from shortly before faulthandler's report on, or
    else its last lines; above them every test that had failed, because the results died with the
    shard. The log itself is often gone with the machine or the container that ran it."""
    try:
        with open(log, encoding='utf-8', errors='replace') as handle:
            lines = handle.read().splitlines()
    except OSError as error:
        return f'(its log cannot be read: {error})'
    # not only at the start of a line: unittest has just written "test_x (...) ... " without a newline
    reports = [index for index, line in enumerate(lines)
               if re.search(r'Fatal Python error: |Windows fatal exception: |Timeout \(\d+:', line)]
    # (one far from the end is a child's, in a test that looks at such a crash)
    if not reports or len(lines) - reports[-1] > CRASH_LINES:
        begin = max(0, len(lines) - CRASH_TAIL)
    else:
        begin = max(0, reports[-1] - CRASH_BEFORE)         # the lines before it name the test
    failed = failed_tests(lines)
    if failed:
        failed = ['These tests had failed:', *failed, '']
    return '\n'.join(failed + lines[begin:])


def failed_tests(lines):
    """'FAIL: test_x (id)' for each test that failed. unittest writes that line only at the end of a
    module; until then there is "test_x (id) ... FAIL", in which the verdict stands on a line of its
    own when the test printed something, and the id on the line before when it has a docstring."""
    failed, name = {}, '(a test without a name)'
    for line in lines:
        verdict = re.match(r'(FAIL|ERROR): \w+ \([\w.]+\)', line)
        if verdict:
            failed[line] = None
            continue
        test = re.match(r'\s*(\w+ \([\w.]+\).*?)( \.\.\. |$)', line)
        if test:
            name = test[1]
        verdict = re.match(r'(?:.* \.\.\. )?(FAIL|ERROR)$', line)
        if verdict:
            failed[f'{verdict[1]}: {name}'] = None
    return list(failed)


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
    if summary['test_skips']:
        lines += ['', *(f"SKIPPED: {k['id']}: {k['reason']}" for k in summary['test_skips'])]
    for k in summary['module_skips']:
        lines.append('')
        lines.append(f"SKIPPED MODULE: {k['module']}  (shard {k['shard']}): {k['reason']}")
    died = {s['index']: (s['log'], 'after its last test') for s in summary['bad_exit']}
    for m in reversed(summary['missing']):          # so that a shard's first one is what stays
        died[m['shard']] = (m['log'], f"probably in {m['module']}")
    for index, (log, where) in sorted(died.items()):
        lines += ['', f'SHARD {index} DIED, {where}. The end of its log:', crash_text(log), '']
        for s in summary['shards']:
            if s['index'] == index and s['returncode'] < 0 and s['heap']:
                lines += [f"It ran with {s['heap']} (glibc fills freed memory); set the same to "
                          'repeat it.', '']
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


def run_parallel(modules, jobs, python, tests_dir, log_dir, timeout, durations_path, save=True,
                 coverage_dir=None):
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
        if coverage_dir:
            folder = os.path.join(coverage_dir, f'shard-{index:02d}')
            os.makedirs(folder)
            env.update(coverage_env(folder))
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
                 'heap': ' '.join(f'{n}={env[n]}' for n in ('MALLOC_PERTURB_', 'GLIBC_TUNABLES')),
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
                        'returncode': p['returncode'], 'report': report, 'log': p['log'],
                        'heap': p['heap']})
    summary = summarize(results)
    new = {}
    for r in results:
        for module, entry in ((r['report'] or {}).get('modules') or {}).items():
            new[module] = entry['seconds']
    if new and durations_path and save:
        save_durations(new, durations_path)
    if coverage_dir:
        text, joined = join_coverage(python, coverage_dir, len(procs))
        print(text, flush=True)
        # for the report: what these did not reach is missing in it
        with open(os.path.join(coverage_dir, 'failed.json'), 'w', encoding='utf-8') as handle:
            json.dump([p['id'] for p in summary['problems']]
                      + [f"{m['module']} (no result)" for m in summary['missing']], handle)
        summary['ok'] = summary['ok'] and joined
    print(format_summary(summary, wall), flush=True)
    return 0 if summary['ok'] else 1


# ---------------------------------------------------------------- the last matrix job (#239)

ATTEMPT = re.compile(r'(?P<job>.+)-attempt-(?P<number>\d+)')


def newest_attempts(names):
    """The artifacts to read, when "Re-run failed jobs" (#422) made some jobs run again: each job's artifact
    is named `<job>-attempt-<n>`, and those of an earlier attempt stay in the run. Returns ({job: its newest
    name}, [the earlier names]); a name without an attempt is a job of its own."""
    names, found = set(names), {}
    for name in names:
        match = ATTEMPT.fullmatch(name)
        job, number = (match['job'], int(match['number'])) if match else (name, 0)
        found.setdefault(job, []).append((number, name))
    newest = {job: max(attempts)[1] for job, attempts in found.items()}
    return newest, sorted(names - set(newest.values()))


def _red_tests(entry, module):
    """[{module, id, kind}] of one module's entry in a result file."""
    red = [{'module': module, 'id': item['id'], 'kind': kind} for kind in ('failures', 'errors') for item in entry[kind]]
    return red + [{'module': module, 'id': test_id, 'kind': 'unexpected success'}
                  for test_id in entry['unexpected_successes']]


def verify_reports(root, expected, expect_artifacts=None):
    """Check the result files of every matrix job against the module list.

    `root` holds one sub-directory per job (the downloaded artifacts), each with the
    `shard-NN.json` files that job's runner wrote. Of a job that ran more than once only the newest attempt
    counts (`newest_attempts`); what was red in an earlier one and is not now is in `red_first`. Returns a dict with `ok` and what is wrong:
    `missing` (in the module list, run by no job), `extra` (run, not in the list), `duplicated`
    (run by more than one shard), `incomplete` (a result file that never reached the end of its
    shard), `unreadable`, `failing` (module and test id), plus the per-job totals, the merged
    `durations` and every skip with its reason. The check fails on an empty corpus: no result
    file, or no test run, is a failure, never a pass."""
    seen, durations, skips = {}, {}, {}
    incomplete, unreadable, failing, jobs, red_before = [], [], [], {}, []
    folders = [name for name in os.listdir(root) if os.path.isdir(os.path.join(root, name))] if os.path.isdir(root) else []
    newest, earlier = newest_attempts(folders)
    job_of = {name: job for job, name in newest.items()}
    for directory, _, files in sorted(os.walk(root)):
        for name in sorted(files):
            if not (name.startswith('shard-') and name.endswith('.json')):
                continue
            path = os.path.join(directory, name)
            relative = os.path.relpath(path, root)
            folder = relative.split(os.sep)[0] if os.sep in relative else '.'
            old, job = folder in earlier, job_of.get(folder, folder)
            try:
                with open(path, encoding='utf-8') as handle:
                    report = json.load(handle)
                modules = report['modules']
            except (OSError, ValueError, KeyError, TypeError):
                if not old:
                    unreadable.append(relative)
                continue
            if old:
                for module, entry in modules.items():
                    red_before += _red_tests(entry, module)
                if not report.get('complete'):
                    red_before.append({'module': '', 'id': relative, 'kind': 'did not reach its end'})
                continue
            if not report.get('complete'):
                incomplete.append(relative)
            total = jobs.setdefault(job, {'modules': 0, 'tests': 0, 'skipped': 0, 'seconds': 0.0})
            for module, entry in modules.items():
                seen.setdefault(module, []).append(relative)
                durations[module] = entry['seconds']
                total['modules'] += 1
                total['tests'] += entry['run']
                total['skipped'] += entry['skipped']
                total['seconds'] += entry['seconds']
                skips.setdefault(job, []).extend(entry.get('skip_details', []))
                failing += _red_tests(entry, module)
    still = {item['id'] for item in failing}
    red_first = list({item['id']: item for item in red_before if item['id'] not in still}.values())
    expected = set(expected)
    missing = sorted(expected - set(seen))
    extra = sorted(set(seen) - expected)
    duplicated = {m: where for m, where in sorted(seen.items()) if len(where) > 1}
    tests = sum(j['tests'] for j in jobs.values())
    wrong_count = expect_artifacts is not None and len(jobs) != expect_artifacts
    ok = not (missing or extra or duplicated or incomplete or unreadable or failing
              or wrong_count) and bool(seen) and tests > 0
    return {'ok': ok, 'missing': missing, 'extra': extra, 'duplicated': duplicated,
            'incomplete': incomplete, 'unreadable': unreadable, 'failing': failing, 'red_first': red_first,
            'jobs': dict(sorted(jobs.items())), 'expected_modules': len(expected),
            'seen_modules': len(seen), 'tests': tests, 'wrong_artifact_count': wrong_count,
            'artifacts_found': len(jobs), 'expected_artifacts': expect_artifacts,
            'durations': durations, 'skips': skips}


def format_verdict(verdict):
    lines = [f"{'job':<28} {'modules':>7} {'tests':>6} {'skipped':>7} {'seconds':>8}"]
    for job, j in verdict['jobs'].items():
        lines.append(f"{job:<28} {j['modules']:>7} {j['tests']:>6} {j['skipped']:>7} "
                     f"{j['seconds']:>8.0f}")
    total_skipped = sum(j['skipped'] for j in verdict['jobs'].values())
    lines.append(f"{'all':<28} {verdict['seen_modules']:>7} {verdict['tests']:>6} "
                 f"{total_skipped:>7}")
    reasons = {}
    for details in verdict['skips'].values():
        for skip in details:
            reasons[skip['reason']] = reasons.get(skip['reason'], 0) + 1
    if reasons:
        lines.append('')
        lines.append('skips by reason:')
        for reason, count in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:30]:
            lines.append(f"  {count:5d}  {reason[:110]}")
    lines.append('')
    lines.append(f"module list: {verdict['expected_modules']}, run: {verdict['seen_modules']}")
    for key, label in (('missing', 'NOT RUN BY ANY JOB'), ('extra', 'RUN, NOT IN THE LIST'),
                       ('incomplete', 'INCOMPLETE RESULT'), ('unreadable', 'UNREADABLE RESULT')):
        for item in verdict[key]:
            lines.append(f'{label}: {item}')
    for module, where in verdict['duplicated'].items():
        lines.append(f"RUN MORE THAN ONCE: {module} ({', '.join(where)})")
    for item in verdict['failing']:
        lines.append(f"{item['kind'].upper()}: {item['id']} (module {item['module']})")
    for item in verdict['red_first']:       # it passed when it ran again: a weak test, to be looked at
        lines.append(f"RED IN AN EARLIER ATTEMPT: {item['id']} ({item['kind']})")
    if verdict['wrong_artifact_count']:
        lines.append(f"EXPECTED {verdict['expected_artifacts']} JOBS, FOUND "
                     f"{verdict['artifacts_found']}")
    if not verdict['tests']:
        lines.append('NO TEST RAN: an empty corpus is not a pass')
    lines.append('OK' if verdict['ok'] else 'FAILED')
    return '\n'.join(lines)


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
    parser.add_argument('--shard', metavar='i/n|timing',
                        help='run only matrix job i of n (the modules without the timing ones, '
                        f'split by --shard-durations), or the timing modules alone ({TIMING_SHARD})')
    parser.add_argument('--shard-durations', default=SHARD_DURATIONS_FILE,
                        help='the committed durations --shard splits by; never written by a '
                        'sharded run (default: %(default)s)')
    parser.add_argument('--verify', metavar='DIR',
                        help='check the shard-*.json files under DIR (one sub-directory per matrix '
                        'job) against the module list and exit 1 on any gap')
    parser.add_argument('--expect-artifacts', type=int, metavar='N',
                        help='with --verify: also fail unless DIR has exactly N sub-directories')
    parser.add_argument('--write-durations', metavar='FILE',
                        help='with --verify: write the durations that were read to FILE')
    parser.add_argument('--write-skips', metavar='FILE',
                        help='with --verify: write every skipped test and its reason to FILE')
    parser.add_argument('--coverage', metavar='DIR',
                        help='record which lines ran, into DIR (new or empty); needs the coverage '
                        'package (tools/coverage_report.py makes the report)')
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
    if args.verify:
        verdict = verify_reports(args.verify, modules, args.expect_artifacts)
        print(format_verdict(verdict), flush=True)
        if args.write_durations:
            save_durations(verdict['durations'], args.write_durations)
        if args.write_skips:
            with open(args.write_skips, 'w', encoding='utf-8') as handle:
                json.dump(verdict['skips'], handle, indent=1, sort_keys=True)
                handle.write('\n')
        return 0 if verdict['ok'] else 1
    if args.modules:
        unknown = sorted(set(args.modules) - set(modules))
        if unknown:
            parser.error('unknown module(s): ' + ' '.join(unknown))
        modules = sorted(set(args.modules))
    durations_path, save = args.durations_file, True
    if args.shard:
        if args.modules:
            parser.error('--shard and --modules select modules in two ways; use one')
        try:
            index, count = parse_shard(args.shard)
        except ValueError as problem:
            parser.error(str(problem))
        durations_path, save = args.shard_durations, False
        sizes = {m: os.path.getsize(module_path(m, tests_dir)) for m in modules}
        modules = select_shard(modules, timing_job_modules(modules, tests_dir),
                               weights(modules, load_durations(durations_path), sizes),
                               index, count)
        print(f'--shard {args.shard}: {len(modules)} modules', flush=True)
        if not modules:
            parser.error(f'--shard {args.shard} selects no module')
    coverage_dir = None
    if args.coverage:
        coverage_dir, save = os.path.abspath(args.coverage), False
        if os.path.isdir(coverage_dir) and os.listdir(coverage_dir):
            parser.error(f'--coverage {args.coverage}: the directory is not empty')
        if subprocess.run([args.python, '-c', 'import coverage'], capture_output=True,
                          check=False).returncode:
            parser.error(f'--coverage: {args.python} has no coverage package (pyproject.toml, group test)')
    log_dir = args.log_dir or tempfile.mkdtemp(prefix='ww-test-logs-')
    # SIGTERM (a stopped systemd scope, kill) unwinds like Ctrl-C, so the shards are killed
    # and the sandbox is removed by run_parallel's `finally`.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    return run_parallel(modules, args.jobs, args.python, tests_dir, log_dir, args.timeout,
                        durations_path, save, coverage_dir)


if __name__ == '__main__':
    sys.exit(main())
