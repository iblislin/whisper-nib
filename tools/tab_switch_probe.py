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


# -- the other pages at their cap (#110) ----------------------------------------------------------
# A page that lists user data is measured, and guarded by tests/test_page_switch_widgets.py, with
# that data at its limit: an empty page hid a 0.5 s rebuild on every visit of the 診斷 page (#88).
# The builders live here, next to `synthetic_entries`, so the probe (`--full`) and the test share
# one definition of "full". Everything is invented; nothing of the machine's data is read.
HISTORY_ENTRIES = 100       # 修正: correction_panel.MAX_ENTRIES, the history the page lists
PAST_TRANSCRIPTS = 100      # 逐字稿: finished, failed and interrupted files in the list
QUEUED_TRANSCRIPTS = 10     # 逐字稿: the one running file and nine waiting ones
PROGRAM_NAMES = ('Islet Meeting', 'Fairday Player', 'Finch Browser (all tabs)')     # 逐字稿 (#376)
TOKEN_RATES = 500           # 狀態: token_rate.MAX_RECORDS, the longest chart (LENGTHS[-1])
HEATMAP_DAYS = 365          # 狀態: activity_heatmap.DAYS, every day of the grid filled
DICTIONARY_WORDS = 2000     # 詞庫: personal_dictionary.MAX_COMPUTED words in the dictionary,
DICTIONARY_ROWS = 100       # of which the table shows five times what it does at first


def synthetic_days(today=None, count=HEATMAP_DAYS):
    """{iso date: counters} for `count` days ending today, every day with a dictation: the
    provider shape of `daily_stats.DailyStats.snapshot`, so the 狀態 page's heatmap is full."""
    import datetime
    from whispernib import daily_stats
    today = today or datetime.date.today()
    days = {}
    for n in range(count):
        row = dict.fromkeys(daily_stats.COUNTERS, 0)
        row['utterances'] = 1 + (n * 7) % 23
        row['han_chars'] = row['utterances'] * (20 + n % 40)
        row['latin_words'] = row['utterances'] * (n % 5)
        row['total_chars'] = row['han_chars'] + row['latin_words'] * 6
        row['whisper_tokens'] = row['han_chars'] + row['latin_words']
        days[(today - datetime.timedelta(days=n)).isoformat()] = row
    return days


def synthetic_rates(count=TOKEN_RATES):
    """`count` output token rates (tokens per second), oldest first, as the chart's source gives."""
    return [20.0 + (n * 37) % 61 + (n % 7) * 0.5 for n in range(count)]


def rates_longest():
    """The longest chart the 狀態 page offers (`token_rate.LENGTHS`), the one that holds the most."""
    from whispernib import token_rate
    return max(token_rate.LENGTHS)


def place_history(recordings_dir, count=HISTORY_ENTRIES):
    """Write an `index.tsv` of more than `count` takes into `recordings_dir` (the 修正 page and
    the popup read the newest `history_length`); returns how many lines it holds."""
    os.makedirs(recordings_dir, exist_ok=True)
    total = count + 20
    with open(os.path.join(recordings_dir, 'index.tsv'), 'w', encoding='utf-8') as f:
        for n in range(total):
            f.write(f'20261201-{n // 60:02d}{n % 60:02d}00-{n:03d}.wav\t1.50\t'
                    f'合成的第 {n} 句測試用的句子 hello {n}\n')
    return total


class FakeQueue:
    """The part of `transcripts.queue.TranscriptQueue` the 逐字稿 view talks to: one running
    file and the ones waiting behind it, with fixed progress."""

    def __init__(self, current, queued):
        from PySide6.QtCore import QObject, Signal

        class Signals(QObject):
            queueChanged = Signal()
            jobProgress = Signal(str, float, float)
            jobFinished = Signal(str, str)
            engineNotice = Signal(str)

        self._signals = Signals()
        for name in ('queueChanged', 'jobProgress', 'jobFinished', 'engineNotice'):
            setattr(self, name, getattr(self._signals, name))
        self.current, self.queued = current, queued

    def current_id(self):
        return self.current

    def queued_ids(self):
        return list(self.queued)

    def phase(self):
        return 'transcribing'

    def remaining_s(self):
        return 90.0

    def cancel(self, tid):
        return True

    def resume(self, tid):
        return True

    def add(self, paths):
        return []

    def cancel_all(self):
        pass


def synthetic_transcripts(root, past=PAST_TRANSCRIPTS, queued=QUEUED_TRANSCRIPTS):
    """A real `TranscriptStore` under `root` holding `past` transcripts for the list (done, with
    cues; failed; interrupted) and `queued` more that a `FakeQueue` runs or holds waiting; returns
    (store, queue). The source files are 100-byte stubs under `root`."""
    from whispernib.transcripts import store as tstore
    store = tstore.TranscriptStore(root=os.path.join(root, 'transcripts'))
    made = []
    for n in range(past + queued):
        path = os.path.join(root, f'recording-{n:03d}.mp4')
        with open(path, 'wb') as f:
            f.write(b'x' * 100)
        made.append(store.create(path, 60.0 + n, 'model.bin', 'whisper.cpp'))
    for n, transcript in enumerate(made[queued:]):
        if n % 5 == 3:
            store.set_status(transcript.id, tstore.FAILED)
            continue
        cues = [tstore.TranscriptCue(float(k), k + 2.0, f'第 {k} 句') for k in range(1 + n % 12)]
        store.append_cues(transcript.id, cues, cues[-1].end)
        store.set_status(transcript.id,
                         tstore.INTERRUPTED if n % 5 == 4 else tstore.DONE)
    waiting = [t.id for t in made[1:queued]]
    return store, FakeQueue(made[0].id if queued else None, waiting)


def still_recording(names=PROGRAM_NAMES, live=False, silent_s=None, elapsed_s=751.0):
    """What the 逐字稿 page asks of a program_recording.ProgramRecording (#376), standing still: the
    programs `names` (the last one silent now); `live`: the first one is being recorded, for `silent_s`
    without sound. Its `level` is the level it says next, after a `changed`."""
    from PySide6.QtCore import QObject, Signal

    from whispernib.transcripts import live_session

    class StillRecording(QObject):
        changed = Signal()
        ended = Signal(str, str)
        sourcesChanged = Signal()

        def __init__(self):
            super().__init__()
            self.live, self.silent_s, self.level = live, silent_s, -120.0
            self.on_disk = None         # a program_recording.Room

        def available(self):
            return True

        def watch(self, _on):
            pass

        def room(self):
            return self.on_disk

        def sources(self):
            return [live_session.AudioSource(f'program-{n}', name, n + 1 < len(names))
                    for n, name in enumerate(names)]

        def why_unknown(self):
            return None

        def recording(self):
            return self.live

        def source(self):
            return self.sources()[0] if self.live else None

        def live_tid(self):
            return None                 # no live text (#218)

        def texts(self):
            return {}

        def state(self):
            return live_session.SessionState(
                phase=live_session.RECORDING, elapsed_s=elapsed_s, level_dbfs=self.level,
                silent_since_s=None if self.silent_s is None else elapsed_s - self.silent_s)

    return StillRecording()


def synthetic_dictionary(root, count=DICTIONARY_WORDS):
    """A personal dictionary (#224) of `count` invented words added by hand, over an empty
    recordings folder."""
    import json
    from whispernib import personal_dictionary
    folder = os.path.join(root, 'dictionary')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'personal-dictionary.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'format': personal_dictionary.FORMAT, 'words': [
            {'text': f'Word{n:04d}', 'state': 'added', 'readings': [],
             'at': '2026-12-01T00:00:00+00:00'} for n in range(count)]}, f)
    return personal_dictionary.PersonalDictionary(path, lambda: folder)


def apply_full_data(app, window, scenes, root):
    """Fill every page of `window` that lists data to its cap, as the app would have: the
    activity and token-rate sources of 狀態, the history file of 修正 (read when the page shows),
    the transcript view of 逐字稿 (built on its first visit, as main.py does). The recent errors
    of 診斷 are placed by `place_errors` before the window is built. Returns the objects that must
    stay alive for as long as the window does."""
    from whispernib.ui.transcripts_view import TranscriptsView
    days, rates = synthetic_days(), synthetic_rates()
    window.set_activity_source(lambda: days)
    window.set_token_rate_source(lambda n: rates[-n:])
    place_history(os.path.join(scenes.tmp.name, 'rec'))
    store, queue = synthetic_transcripts(root)
    view = TranscriptsView(queue, store, lambda: None, lambda: None, lambda: None,
                           ffmpeg=lambda: None, recording=still_recording())
    window.transcriptsRequested.connect(lambda: window.set_transcripts_view(view))
    window.status_page.token_rate_chart.length_group.set_value(rates_longest())
    heatmap = window.status_page.heatmap
    heatmap.refresh()     # the page is already showing: its own refresh ran before the source
    wait_until(app, lambda: heatmap.grid.days_with_dictation() > 0)
    page = window.dictionary_page
    page.set_dictionary(synthetic_dictionary(root))
    page.refresh()
    wait_until(app, lambda: page.table.row_count() > 0)
    while page.table.row_count() < DICTIONARY_ROWS and not page.more_button.isHidden():
        page.more_button.click()
    return store, queue, view, days, rates


def settle(app, rounds=20):
    for _ in range(rounds):
        app.processEvents()


def wait_until(app, condition, timeout_s=PAINT_TIMEOUT_S):
    """Run the event loop until `condition()` holds (the heatmap's data arrives from a worker
    thread); False when it did not within `timeout_s`."""
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def full_data_report(window):
    """{page: what it holds} for the pages `apply_full_data` fills: the control that a revisit
    of a page is checked FULL (a page that silently holds nothing would pass for free)."""
    status = window.status_page
    errors = window.diagnostics_page.errors
    view = window.transcripts_page.view
    return {
        '狀態 heatmap days': status.heatmap.grid.days_with_dictation(),
        '狀態 chart points': len(status.token_rate_chart.canvas.rates()),
        '修正 history rows': window.correction_page.panel.list.count(),
        '逐字稿 queue items': len(view.queue_ids()) if view is not None else 0,
        '逐字稿 past rows': view.past_table.row_count() if view is not None else 0,
        '逐字稿 programs': programs_shown(view),
        '詞庫 rows': window.dictionary_page.table.row_count(),
        '診斷 errors': errors_row_count(errors),
    }


def programs_shown(view):
    """The programs offered for a recording (#376); the first entry of the dropdown is no program."""
    block = getattr(view, 'capture_block', None)
    return block.dropdown.count() - 1 if block is not None else 0


def errors_row_count(block):
    return block.row_count()


def measure_expand(app, window, clock=time.perf_counter):
    """Open the first of the 診斷 page's recent errors, as a click on its 「詳細」 does:
    (sync_ms, until_painted_ms, widgets_created), the last from the toggle to a grab of the
    window (everything now visible painted). Returns None when the page has no error."""
    from whispernib.ui.widgets.widget_lists import all_widgets
    tabs = window.tabs
    tabs.setCurrentIndex(window.diagnostics_index)
    settle(app)
    block = window.diagnostics_page.errors
    if not errors_row_count(block):
        return None
    window.grab()
    before = set(all_widgets())
    start = clock()
    block.toggle_details(0)
    sync = clock()
    app.processEvents()
    window.grab()
    done = clock()
    created = len(set(all_widgets()) - before)
    return (sync - start) * 1000, (done - start) * 1000, created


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
    from whispernib.ui.app_window import AppWindow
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


def run(scale, rounds, platform, profile, profile_tab=None, errors='none', full=False):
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
        return _run(scale, rounds, profile, profile_tab, errors, full, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _run(scale, rounds, profile, profile_tab=None, errors='none', full=False, root=None):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)

    from whispernib import i18n
    from whispernib.ui import app_window, theme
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
        from whispernib import app_paths
        count = place_errors(errors, app_paths.error_log_path())
        print(f'platform {app.platformName()}  scale {scale}  rounds {rounds}  '
              f'recent errors {count}')
        window = build_window(app, holder)
        keep = apply_full_data(app, window, holder, root) if full else None
        result = measure(app, window, rounds)
        print(table(result, scale))
        if full:
            print('full data:', full_data_report(window))
        expand = measure_expand(app, window)
        print('expanding one recent error (sync ms, until painted ms, widgets created):',
              tuple(round(v, 1) for v in expand) if expand else 'no error listed')
        del keep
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
    parser.add_argument('--full', action='store_true',
                        help='every page that lists data holds it at its cap (#110): 50 recent '
                             'errors, a 365-day heatmap, 500 token rates, 100 history entries, '
                             '100 past transcripts and a queue of 10; implies --errors synthetic')
    args = parser.parse_args(argv)
    errors = 'synthetic' if args.full and args.errors == 'none' else args.errors
    return run(args.scale, args.rounds, args.platform, args.profile, args.profile_tab, errors,
               args.full)


if __name__ == '__main__':
    sys.exit(main())
