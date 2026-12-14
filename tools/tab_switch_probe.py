#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Measure how long the main window takes to switch pages (the left tab list).

    xvfb-run -a ~/venv/whisper-nib-314/bin/python tools/tab_switch_probe.py --scale 1.5 \
        [--platform xcb|offscreen] [--rounds 5] [--profile]

For every tab: the time from `tabs.setCurrentIndex(i)` to the page's FIRST COMPLETED PAINT (an
event filter on the page's scroll-area viewport waits for its Paint event while the event loop
runs), split into the synchronous part (`setCurrentIndex` itself: the stack's show, the layout
pass, the `currentChanged` slots) and the wait for the paint. The first visit of each tab is
reported apart from the later ones (`--rounds` revisits, the median is shown); the time spent
in the window's own `_tab_changed` slot is measured too. `--profile` then runs the slowest tab's
first visit under cProfile in a fresh window and prints the top functions by cumulative time.

The window is the real `AppWindow` with synthetic data, built as tools/semantic_gap.py builds
it, in a throwaway HOME (nothing of the machine's configuration is read). QT_SCALE_FACTOR is
read when the QApplication is created, so one run is one process is one scale. `--platform
offscreen` (the default when there is no $DISPLAY) paints into memory only; `xcb` (under
xvfb-run) goes through a real X connection, which is the nearer of the two to a desktop.
"""
import argparse
import cProfile
import io
import os
import pstats
import shutil
import statistics
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform)

PAINT_TIMEOUT_S = 5.0


def median(values):
    return statistics.median(values) if values else float('nan')


# the maintainer's list at its cap (2026-12-14): 50 entries of these categories, tracebacks to ~2,300
SYNTHETIC_ERRORS = (('model_load', 'model-load', 'model_load', 'RuntimeError', 36),
                    ('transcribe', 'transcribe', 'transcribe', 'RuntimeError', 9),
                    ('paste', 'paste', 'paste', 'OSError', 3),
                    ('microphone', 'microphone', 'recording', 'OSError', 2))


def synthetic_entries(counts=SYNTHETIC_ERRORS):
    """Invented failures shaped like a full recent-errors list (`error_log.ErrorLog` entries,
    oldest first): the categories of `counts`, a traceback of about 2,300 characters each."""
    entries = []
    for category, code, stage, error_type, number in counts:
        for n in range(number):
            frames = ''.join(
                f'  File "/synthetic/site-packages/pkg{n % 7}/module_{depth}.py", line {100 + depth},'
                f' in function_{depth}\n    result = function_{depth + 1}(argument, option=value)\n'
                for depth in range(14))
            entries.append({
                'category': category, 'code': code, 'stage': stage, 'error_type': error_type,
                'message': f'synthetic failure {len(entries)}', 'fallback': None,
                'traceback': ('Traceback (most recent call last):\n' + frames
                              + f'{error_type}: synthetic failure {len(entries)}\n')[:2300]})
    for index, entry in enumerate(entries):     # distinct, increasing times, newest last
        entry['time'] = f'2026-12-14T{7 + index // 60:02d}:{index % 60:02d}:00'
    return entries


def place_errors(spec, destination):
    """Put the recent-errors file the probe's window will read at `destination`: `spec` is
    'none' (no failures), 'synthetic' (`synthetic_entries()`), or the path of a JSON file to copy
    (read only; the original is never opened for writing)."""
    import json
    if spec == 'none':
        return 0
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if spec == 'synthetic':
        with open(destination, 'w', encoding='utf-8') as f:
            json.dump({'version': 1, 'entries': synthetic_entries()}, f)
    else:
        shutil.copyfile(spec, destination)
    with open(destination, encoding='utf-8') as f:
        return len(json.load(f)['entries'])


def switch_and_wait(app, tabs, index, clock=time.perf_counter):
    """Switch to tab `index`; returns (synchronous_ms, total_ms): the time `setCurrentIndex`
    itself took, and the time until the page's viewport had completed its first paint."""
    from PySide6.QtCore import QEvent, QObject

    class Watch(QObject):
        def __init__(self):
            super().__init__()
            self.painted_at = None

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Paint and self.painted_at is None:
                self.painted_at = clock()
            return False

    page = tabs.widget(index)
    target = page.viewport() if hasattr(page, 'viewport') else page
    watch = Watch()
    target.installEventFilter(watch)
    try:
        start = clock()
        tabs.setCurrentIndex(index)
        sync = clock()
        while watch.painted_at is None and clock() - start < PAINT_TIMEOUT_S:
            app.processEvents()
        done = watch.painted_at if watch.painted_at is not None else clock()
    finally:
        target.removeEventFilter(watch)
    return (sync - start) * 1000, (done - start) * 1000


def build_window(app, scenes):
    """The real AppWindow, shown, settled on its first tab."""
    from whisperwriter.ui.app_window import AppWindow
    window = AppWindow()
    scenes.keep.append(window)
    window.setWindowTitle('WhisperNib')
    # the 診斷 page is not refreshed here: the app does it on the first visit, so the probe's first
    # visit of that page pays for building its tables, as the user's does
    window.show()
    for _ in range(20):
        app.processEvents()
    return window


def measure(app, window, rounds):
    """{index: dict(name, first=(sync, total), later=[(sync, total), ...])}."""
    tabs = window.tabs
    count = tabs.count()
    names = [tabs.tabText(i) for i in range(count)]
    result = {}
    # the first visit of each tab, in order, then the first tab again so that every revisit
    # starts from another page than the one it goes to
    tabs.setCurrentIndex(0)
    for _ in range(20):
        app.processEvents()
    for index in range(1, count):
        result[index] = {'name': names[index], 'first': switch_and_wait(app, tabs, index), 'later': []}
    result[0] = {'name': names[0], 'first': None, 'later': []}
    for _ in range(rounds):
        for index in list(range(count)):
            result[index]['later'].append(switch_and_wait(app, tabs, index))
    return result


def profile_first_visit(app, scenes, index, limit=15):
    window = build_window(app, scenes)
    window.tabs.setCurrentIndex(0)
    for _ in range(20):
        app.processEvents()
    profiler = cProfile.Profile()
    profiler.enable()
    switch_and_wait(app, window.tabs, index)
    profiler.disable()
    out = io.StringIO()
    stats = pstats.Stats(profiler, stream=out)
    stats.sort_stats('cumulative').print_stats(limit + 5)
    return out.getvalue()


def table(result, scale):
    lines = [f'scale {scale}  (ms: sync = setCurrentIndex itself, total = until the first paint)',
             f'{"tab":<24}{"1st sync":>9}{"1st total":>10}{"rev sync":>10}{"rev total":>10}{"rev max":>9}']
    for index, row in sorted(result.items()):
        first = row['first']
        later = row['later']
        lines.append(f'{index:>2} {row["name"]:<21}'
                     f'{(f"{first[0]:.1f}" if first else "-"):>9}{(f"{first[1]:.1f}" if first else "-"):>10}'
                     f'{median([s for s, _t in later]):>10.1f}{median([t for _s, t in later]):>10.1f}'
                     f'{max((t for _s, t in later), default=float("nan")):>9.1f}')
    return '\n'.join(lines)


def run(scale, rounds, platform, profile, profile_tab=None, errors='none'):
    root = tempfile.mkdtemp(prefix='tab-probe-')
    try:
        xauthority = os.path.join(os.path.expanduser('~'), '.Xauthority')
        if 'XAUTHORITY' not in os.environ and os.path.isfile(xauthority):
            os.environ['XAUTHORITY'] = xauthority
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(scale, root) \
            if platform == 'offscreen' else platform
        os.environ['QT_SCALE_FACTOR'] = str(scale)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        return _run(scale, rounds, profile, profile_tab, errors)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _run(scale, rounds, profile, profile_tab=None, errors='none'):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)

    from whisperwriter import i18n
    from whisperwriter.ui import app_window, theme
    import semantic_gap as gap

    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    theme.apply_theme(app)

    slot_ms = []
    original = app_window.AppWindow._tab_changed

    def timed(self, index):
        start = time.perf_counter()
        try:
            return original(self, index)
        finally:
            slot_ms.append((index, (time.perf_counter() - start) * 1000))
    app_window.AppWindow._tab_changed = timed

    holder = gap.Scenes()
    patches = holder.patches()
    for patch in patches:
        patch.start()
    try:
        # after the patches: they move APPDATA, which is where the default error log lives
        from whisperwriter import app_paths
        count = place_errors(errors, app_paths.error_log_path())
        print(f'platform {app.platformName()}  scale {scale}  rounds {rounds}  '
              f'recent errors {count}')
        window = build_window(app, holder)
        result = measure(app, window, rounds)
        print(table(result, scale))
        per_index = {}
        for index, ms in slot_ms:
            per_index.setdefault(index, []).append(ms)
        slow_slots = {i: max(v) for i, v in per_index.items() if max(v) >= 1}
        print('_tab_changed slot, max ms per tab (>= 1 ms only):',
              {result[i]['name']: round(v, 1) for i, v in slow_slots.items()} or 'none')
        if profile:
            slowest = profile_tab if profile_tab is not None else max(
                (i for i in result if result[i]['first']), key=lambda i: result[i]['first'][1])
            print(f'\ncProfile of the first visit of {result[slowest]["name"]!r} (a fresh window):')
            print(profile_first_visit(app, holder, slowest))
    finally:
        app_window.AppWindow._tab_changed = original
        for patch in patches:
            patch.stop()
        holder.close()
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--scale', type=float, default=1.0, help='device pixel ratio (default 1.0)')
    parser.add_argument('--rounds', type=int, default=5, help='revisits of every tab (default 5)')
    parser.add_argument('--platform', choices=('xcb', 'offscreen'),
                        default='xcb' if os.environ.get('DISPLAY') else 'offscreen')
    parser.add_argument('--profile', action='store_true', help='cProfile the slowest first visit')
    parser.add_argument('--profile-tab', type=int, default=None, metavar='INDEX',
                        help='with --profile: this tab instead of the slowest one')
    parser.add_argument('--errors', default='none', metavar='none|synthetic|FILE',
                        help='the 診斷 page\'s recent errors: none (default), synthetic (a full list '
                             'of 50 invented ones) or a recent-errors.json to copy (read only)')
    args = parser.parse_args(argv)
    return run(args.scale, args.rounds, args.platform, args.profile, args.profile_tab, args.errors)


if __name__ == '__main__':
    sys.exit(main())
