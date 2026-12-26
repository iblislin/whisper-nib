#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the first opening of a page of the main window costs, and on what kind of work (#409).

    python tools/first_open_probe.py                        # every page, each in a process of its own
    python tools/first_open_probe.py --arm click --page 模型
    python tools/first_open_probe.py --list

One process is one start of the program with one page opened, so the page is as cold as after a start.
The window is the real one with invented data (tools/tab_switch_probe.py). Arms:

- click    the page is opened, then opened a second time; milliseconds of processor time of the GUI thread
           (a busy computer does not change them much), and the longest single stretch
- split    before the click the hidden page is given its work in pieces, each one timed: the style sheet
           (polish), the layout, one painting into memory; then the click, which costs what is left
- kinds    the first and the second opening by kind of work: the time of each event that Qt delivers and
           of the functions below (KINDS), each without what it calls in another kind. The accounts cost
           time themselves, so compare the shares, not the sums with `click`
- count    no times: events, signals and file calls of the first and of the second opening
- held     as count, with painting held back (setUpdatesEnabled(False)) and the signals of every
           widget of the page blocked while it is opened
- profile  the Python functions of the first opening, by their own time and with what they call

A page named `window` is the first showing of the window itself, on 狀態.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOW = 'window'
ARMS = ('click', 'split', 'kinds', 'count', 'held', 'profile')


# -- one process -----------------------------------------------------------------------------------

class Stage:
    """Processor time of this thread and time on the wall of a piece of work, in ms."""

    def __init__(self):
        self.ms = {}

    def run(self, name, work):
        wall, cpu = time.perf_counter(), time.thread_time()
        result = work()
        self.ms[name] = (round((time.thread_time() - cpu) * 1000, 1),
                         round((time.perf_counter() - wall) * 1000, 1))
        return result


def child(page_name, arm, errors, scale):
    root = tempfile.mkdtemp(prefix='first-open-')
    try:
        sys.path[:0] = [os.path.join(REPO, 'src'), os.path.join(REPO, 'tools'), os.path.join(REPO, 'tests')]
        import tab_switch_probe as probe
        probe.shared.isolate_environment(root)
        os.environ['QT_SCALE_FACTOR'] = str(scale)
        if sys.platform != 'win32':
            os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(scale, root)
        print(json.dumps(_child(page_name, arm, errors, root, probe), ensure_ascii=False), flush=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    os._exit(0)


def _child(page_name, arm, errors, root, probe):
    from PySide6.QtWidgets import QApplication
    accounts = Accounts() if arm == 'kinds' else None
    app = accounts.application() if accounts else QApplication(sys.argv[:1])
    app.setCursorFlashTime(0)
    from whisperwriter import app_paths, i18n
    from whisperwriter.ui import app_window, theme
    import semantic_gap
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    theme.apply_theme(app)
    scenes = semantic_gap.Scenes()
    for patch in scenes.patches():
        patch.start()
    probe.place_errors(errors, app_paths.error_log_path())
    stage = Stage()
    window = stage.run('build', app_window.AppWindow)
    probe.place_history(os.path.join(scenes.tmp.name, 'rec'))
    if page_name == WINDOW:
        tabs, index = window.tabs, 0
        opened, away = window.show, lambda: None
    else:
        window.show()
        settle(app)
        keep = probe.apply_full_data(app, window, scenes, root)     # noqa: F841 (must stay alive)
        settle(app)
        tabs = window.tabs
        names = [tabs.tabText(i) for i in range(tabs.count())]
        index = names.index(page_name)
        rest = names.index('關於') if page_name != '關於' else 0
        if page_name in ('狀態',):
            raise SystemExit('狀態 is what the window opens on: ask for `window`')

        def opened():
            tabs.setCurrentIndex(index)

        def away():
            tabs.setCurrentIndex(rest if rest != index else 0)
            settle(app)
            settle(app)
    page = tabs.widget(index)
    widgets = len(descendants(page))
    result = {'page': page_name, 'arm': arm, 'widgets': widgets}
    if arm == 'click':
        result['first'] = click(app, opened)
        if page_name != WINDOW:
            away()
            result['second'] = click(app, opened)
    elif arm == 'split':
        prepare(app, tabs, page, stage)
        result['first'] = click(app, opened)
        result['stages'] = stage.ms
    elif arm == 'kinds':
        accounts.watch_functions()
        result['first'] = accounts.of(lambda: click(app, opened, 0.0))
        if page_name != WINDOW:
            away()
            result['second'] = accounts.of(lambda: click(app, opened, 0.0))
    elif arm in ('count', 'held'):
        result['first'] = count(app, opened, page if arm == 'held' else None)
        if page_name != WINDOW:
            away()
            result['second'] = count(app, opened, page if arm == 'held' else None)
    elif arm == 'profile':
        result['profile'] = profile(app, opened)
    result['widgets_after'] = len(descendants(page))
    return result


def descendants(page):
    from PySide6.QtWidgets import QWidget
    return page.findChildren(QWidget)


def settle(app, seconds=0.6):
    """Workers and the glide of the marker end meanwhile."""
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.002)


def click(app, opened, seconds=0.6):
    """{call, paint, all, longest}: ms of processor time of the call itself, until nothing is due any
    more for the first time, of `seconds` together, and of the longest stretch without a look at events.
    `stood` is that first stretch by the clock on the wall: with what it waited, and with what other
    programs on the same core took."""
    start, clock = time.thread_time(), time.perf_counter()
    opened()
    call = longest = time.thread_time() - start
    before = time.thread_time()
    app.processEvents()
    longest = max(longest + time.thread_time() - before, longest)   # the window stands still for both
    paint, stood = time.thread_time() - start, time.perf_counter() - clock
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        before = time.thread_time()
        app.processEvents()
        longest = max(longest, time.thread_time() - before)
        time.sleep(0.002)
    return {name: round(value * 1000, 1) for name, value in
            (('call', call), ('paint', paint), ('all', time.thread_time() - start), ('longest', longest),
             ('stood', stood))}


def prepare(app, tabs, page, stage):
    """The work of the first opening on the hidden page, one kind after the other."""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QWidget
    room = tabs.currentWidget().size()

    def polish():
        for widget in [page, *descendants(page)]:
            widget.ensurePolished()

    def lay_out():
        page.resize(room)
        for widget in reversed([page, *descendants(page)]):
            QApplication.sendPostedEvents(widget, QEvent.Type.LayoutRequest)
        for widget in [page, *descendants(page)]:
            layout = QWidget.layout(widget)     # some widgets have an attribute of that name
            if layout is not None:
                layout.activate()
    stage.run('polish', polish)
    stage.run('layout', lay_out)
    stage.run('picture', page.grab)
    stage.run('second picture', page.grab)
    settle(app, 0.2)


# -- the kinds of work --------------------------------------------------------------------------------

KINDS = ('polish', 'show', 'layout', 'paint', 'shadows', 'icons', 'our refresh', 'files', 'other')
EVENT_KINDS = {'Polish': 'polish', 'StyleChange': 'polish', 'PolishRequest': 'polish', 'FontChange': 'polish',
               'Show': 'show', 'ShowToParent': 'show', 'Hide': 'show', 'HideToParent': 'show',
               'Resize': 'layout', 'Move': 'layout', 'LayoutRequest': 'layout', 'ContentsRectChange': 'layout',
               'Paint': 'paint', 'UpdateRequest': 'paint'}


class Accounts:
    """A stack of what runs now; the processor time goes to the kind on top."""

    def __init__(self):
        self.on, self.stack, self.spent, self.classes, self.last = False, [], {}, {}, 0.0

    def _book(self):
        now = time.thread_time()
        kind, name = self.stack[-1]
        self.spent[kind] = self.spent.get(kind, 0.0) + now - self.last
        self.classes[kind, name] = self.classes.get((kind, name), 0.0) + now - self.last
        self.last = now

    def under(self, kind, name, work, *args, **kwargs):
        self._book()
        self.stack.append((kind, name))
        try:
            return work(*args, **kwargs)
        finally:
            self._book()
            self.stack.pop()

    def application(self):
        import threading
        from PySide6.QtWidgets import QApplication
        accounts, gui = self, threading.get_ident()

        class Application(QApplication):
            def notify(self, receiver, event):
                if not accounts.on or threading.get_ident() != gui:
                    return super().notify(receiver, event)
                kind = EVENT_KINDS.get(event.type().name)
                if kind is None:
                    return super().notify(receiver, event)
                return accounts.under(kind, type(receiver).__name__, super().notify, receiver, event)
        return Application(sys.argv[:1])

    def watch_functions(self):
        import builtins
        import threading
        from fomantic_qt import _box, icon as fomantic_icon
        from whisperwriter import icons
        from whisperwriter.ui import (activity_heatmap, app_window, correction_panel, dictionary_page,
                                      model_list, recent_errors, settings_window, status_page,
                                      transcripts_view)
        gui = threading.get_ident()

        def watch(owner, name, kind):
            work = getattr(owner, name)

            def watched(*args, **kwargs):
                if not self.on or threading.get_ident() != gui:
                    return work(*args, **kwargs)
                return self.under(kind, f'{getattr(owner, "__name__", owner)}.{name}', work, *args, **kwargs)
            setattr(owner, name, watched)
        for name in ('outer_shadow', 'inset_shadow', 'inset_shadow_full'):
            watch(_box, name, 'shadows')
        watch(fomantic_icon, 'render', 'icons')
        watch(icons, 'icon', 'icons')
        for owner, name in ((os, 'stat'), (os, 'listdir'), (os, 'scandir'), (builtins, 'open')):
            watch(owner, name, 'files')
        for owner, name in (
                (model_list.ModelList, 'refresh'), (app_window.DiagnosticsPage, 'refresh'),
                (recent_errors.RecentErrorsBlock, 'refresh'), (app_window.AppWindow, '_tab_changed'),
                (transcripts_view.TranscriptsView, 'refresh_lists'),
                (dictionary_page.DictionaryPage, '_show_words'), (correction_panel.CorrectionPanel, '_rebuild'),
                (status_page.StatusPage, 'refresh_facts'), (activity_heatmap.ActivityHeatmap, 'refresh'),
                (settings_window.SettingsWindow, 'refresh_conditions'),
                (settings_window.SettingsWindow, 'refresh_validation')):
            watch(owner, name, 'our refresh')

    def of(self, work):
        self.spent, self.classes, self.stack = {}, {}, [('other', '-')]
        self.last, self.on = time.thread_time(), True
        try:
            work()
        finally:
            self._book()
            self.on = False
        most = sorted(self.classes.items(), key=lambda item: -item[1])[:14]
        return {**{kind: round(self.spent.get(kind, 0.0) * 1000, 1) for kind in KINDS},
                'most': [[*name, round(seconds * 1000, 1)] for name, seconds in most]}


# -- counts ------------------------------------------------------------------------------------------

class SignalSpy:
    """Counts every signal that Qt sends on this thread, by the class of its sender and its name, with
    Qt's own hook (qt_register_signal_spy_callbacks, the one of its test and debugging tools). Signals of
    a blocked object do not reach it. Linux only: the hook is found by its mangled name."""

    def __init__(self):
        import ctypes
        import glob
        import threading
        import PySide6
        begin = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p)
        end = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int)

        class Callbacks(ctypes.Structure):
            _fields_ = [('signal_begin', begin), ('slot_begin', begin),
                        ('signal_end', end), ('slot_end', end)]
        ask_meta = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p)
        self.seen, self.slots = [], 0
        gui = threading.get_ident()

        def signal(sender, index, _arguments):
            if threading.get_ident() == gui:
                # QObject::metaObject() is the first entry of the table of virtual methods. The class is
                # asked now: the sender may be gone when the names are looked up
                table = ctypes.cast(sender, ctypes.POINTER(ctypes.c_void_p))[0]
                ask = ctypes.cast(table, ctypes.POINTER(ctypes.c_void_p))[0]
                self.seen.append((ask_meta(ask)(sender), index))

        def slot(_receiver, _index, _arguments):
            if threading.get_ident() == gui:
                self.slots += 1
        self._set = Callbacks(begin(signal), begin(slot), end(), end())
        library = ctypes.CDLL(glob.glob(os.path.join(os.path.dirname(PySide6.__file__), 'Qt', 'lib',
                                                     'libQt6Core.so.6'))[0])
        self._register = library._Z32qt_register_signal_spy_callbacksP21QSignalSpyCallbackSet
        self._register.argtypes, self._register.restype = [ctypes.c_void_p], None
        self._address = ctypes.addressof(self._set)

    def __enter__(self):
        self._register(self._address)
        return self

    def __exit__(self, *_):
        self._register(None)

    def names(self):
        """{'Class.signal': how often}."""
        import collections
        import shiboken6
        from PySide6.QtCore import QMetaMethod, QMetaObject
        found = collections.Counter()
        for (address, index), number in collections.Counter(self.seen).items():
            meta = shiboken6.wrapInstance(address, QMetaObject)
            names = [bytes(meta.method(i).name()).decode() for i in range(meta.methodCount())
                     if meta.method(i).methodType() == QMetaMethod.MethodType.Signal]
            # the hook counts signals without the other methods
            found[f'{meta.className()}.{names[index] if index < len(names) else index}'] += number
        return found


def count(app, opened, hold):
    import builtins
    from PySide6.QtCore import QSignalBlocker
    from work_counter import WorkCounter
    methods = {'file calls': [(os, 'stat'), (os, 'listdir'), (os, 'scandir'), (builtins, 'open')]}
    blockers = []
    with WorkCounter(app, methods) as work, SignalSpy() as spy:
        if hold is not None:
            hold.setUpdatesEnabled(False)
            blockers = [QSignalBlocker(widget) for widget in descendants(hold)]
        opened()
        if hold is not None:
            for blocker in blockers:
                blocker.unblock()
            hold.setUpdatesEnabled(True)
        settle(app)
    names = spy.names()
    return {**work.totals(), 'signals': len(spy.seen), 'slots': spy.slots,
            'most signals': names.most_common(8),
            'most layouts': work.biggest('layouts', 5), 'most polishes': work.biggest('polishes', 5)}


def profile(app, opened):
    import cProfile
    import io
    import pstats
    profiler = cProfile.Profile(time.thread_time)
    profiler.enable()
    opened()
    app.processEvents()
    profiler.disable()
    out = io.StringIO()
    stats = pstats.Stats(profiler, stream=out).strip_dirs()
    stats.sort_stats('tottime').print_stats(28)
    stats.sort_stats('cumulative').print_stats(45)
    return out.getvalue()


# -- all pages -----------------------------------------------------------------------------------------

PAGES = (WINDOW, '修正', '詞庫', '逐字稿', '診斷', '關於', '模型', '錄音', '後處理', '其他', '更新')


def ask(page, arm, args):
    command = [sys.executable, os.path.abspath(__file__), '--child', '--page', page, '--arm', arm,
               '--errors', args.errors, '--scale', str(args.scale)]
    run = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=300,
                         env={**os.environ, 'PYTHONUTF8': '1'})
    lines = [line for line in run.stdout.splitlines() if line.startswith('{')]
    if run.returncode or not lines:
        raise SystemExit(f'{page} {arm} failed ({run.returncode}):\n{run.stdout[-1500:]}\n{run.stderr[-3000:]}')
    return json.loads(lines[-1])


def middle(runs, *path):
    values = []
    for run in runs:
        for key in path:
            run = run.get(key) if isinstance(run, dict) else (run[key] if run is not None else None)
        if run is not None:
            values.append(run)
    return statistics.median(values) if values else None


def cell(value):
    return '-' if value is None else f'{value:g}' if isinstance(value, int) else f'{value:.0f}'


def rows_of(arm, runs):
    if arm == 'click':
        return [middle(runs, 'widgets')] + [
            middle(runs, visit, what) for visit in ('first', 'second')
            for what in ('call', 'paint', 'longest', 'stood')]
    if arm == 'split':
        return [middle(runs, 'stages', name, 0) for name in ('build', 'polish', 'layout', 'picture',
                                                             'second picture')] + [
            middle(runs, 'first', what) for what in ('call', 'paint', 'longest')]
    if arm == 'kinds':
        return [middle([run[visit] for run in runs if visit in run], kind)
                for visit in ('first', 'second') for kind in KINDS]
    kinds = ('signals', 'slots', 'polishes', 'layouts', 'resizes', 'paints', 'painted_px', 'file calls')
    return [middle([{kind: run.get(visit, {}).get(kind, 0) for kind in kinds}
                    for run in runs if visit in run], kind)
            for visit in ('first', 'second') for kind in kinds]


HEADS = {
    'click': ['widgets', '1st call', '1st paint', '1st longest', '1st stood',
              '2nd call', '2nd paint', '2nd longest', '2nd stood'],
    'split': ['build window', 'polish', 'layout', 'picture', '2nd picture',
              'click: call', 'click: paint', 'click: longest'],
}
HEADS['kinds'] = [f'{visit} {kind}' for visit in ('1st', '2nd') for kind in KINDS]
HEADS['count'] = HEADS['held'] = [f'{visit} {kind}' for visit in ('1st', '2nd') for kind in (
    'signals', 'slots', 'polishes', 'layouts', 'resizes', 'paints', 'px', 'files')]


def main():
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0].strip())
    parser.add_argument('--page', action='append', help='default: every page')
    parser.add_argument('--arm', action='append', choices=ARMS, help='default: click and split')
    parser.add_argument('--runs', type=int, default=3, help='processes for each page (default 3), the median')
    parser.add_argument('--errors', default='synthetic', choices=('none', 'synthetic'))
    parser.add_argument('--scale', type=float, default=1.0)
    parser.add_argument('--json', help='write every run into this file')
    parser.add_argument('--detail', action='store_true', help='print every run as it is')
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--list', action='store_true', help='the names of the pages')
    args = parser.parse_args()
    if args.list:
        print('\n'.join(PAGES))
        return
    if args.child:
        child(args.page[0], args.arm[0], args.errors, args.scale)
    everything = []
    for arm in args.arm or ('click', 'split'):
        if arm in HEADS:
            print(f'\n{arm}\n| page | ' + ' | '.join(HEADS[arm]) + ' |\n|---' * 1 + '|---' * len(HEADS[arm]) + '|')
        for page in args.page or PAGES:
            runs = [ask(page, arm, args) for _ in range(1 if arm in ('profile', 'count', 'held') else args.runs)]
            everything += runs
            if arm == 'profile':
                print(f'== {page}\n{runs[0]["profile"]}')
                continue
            print(f'| {page} | ' + ' | '.join(cell(value) for value in rows_of(arm, runs)) + ' |', flush=True)
            if args.detail:
                for run in runs:
                    print('   ', json.dumps(run, ensure_ascii=False))
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as handle:
            json.dump(everything, handle, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
