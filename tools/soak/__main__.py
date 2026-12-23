# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The soak test (#268): repeat one user action many times and say what stays behind.

    python tools/soak --list
    python tools/soak --suite window --action 'dictation: one take' [--rounds 12] [--repeats 25] [-v]
    python tools/soak --suite window --all --jobs 4 --out DIR       one process per action, and a table

Suites: `controls` (leaks made on purpose, and none), `window` (WhisperNib) and `fomantic` (each component of
fomantic-qt). measure.py explains the figures. It runs offscreen in a temporary home directory with
invented data, never against a running program. docs/soak.md has the results and the plan for Windows.
Exit status of one action: 0 nothing grows, 1 something grows, 2 the action failed.
"""
import argparse
import concurrent.futures
import faulthandler
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [HERE, os.path.dirname(HERE)]

import measure  # noqa: E402

SUITES = ('controls', 'window', 'fomantic')


def actions(suite):
    """{name: (make, repeats)} of a suite; `make(program)` returns the function to repeat."""
    if suite == 'controls':
        return {name: (lambda _program, make=make: make(), 25)
                for name, (_grows, make) in measure.controls().items()}
    if suite == 'window':
        import window
        return window.ACTIONS
    import fomantic
    return fomantic.ACTIONS


class Bare:
    """The stand-in for window.Program in the suites that need only an application."""

    def __init__(self, app):
        self.app, self.loop = app, measure.Loop()

    def settle(self):
        self.loop(400)


def run_one(suite, name, rounds, repeats, verbose=False, where=False):
    root = tempfile.mkdtemp(prefix='soak-')
    try:
        import readme_screenshot as shared
        shared.isolate_environment(root)
        # (offscreen has no GDI or USER objects: on Windows the real windows appear on the desktop)
        os.environ['QT_QPA_PLATFORM'] = 'windows' if sys.platform == 'win32' else 'offscreen'
        sys.path.insert(0, os.path.join(REPO, 'src'))
        # before the application and all it makes
        live = None if sys.platform == 'win32' else measure.LiveQObjects()
        from PySide6.QtWidgets import QApplication
        app = QApplication(sys.argv[:1])
        if suite == 'window':
            from whisperwriter import i18n
            from whisperwriter.ui import theme
            import window
            i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
            theme.apply_theme(app)
            app.setQuitOnLastWindowClosed(False)
            program = window.Program(app, root)
        else:
            app.setQuitOnLastWindowClosed(False)
            program = Bare(app)
        make, usual = actions(suite)[name]
        once = make(program)
        if once is None:
            return None
        if where:
            print(measure.trace(once, settle=program.settle, repeats=repeats or usual))
            return None
        return measure.soak(name, once, settle=program.settle, reader=measure.Reader(live),
                            rounds=rounds, repeats=repeats or usual,
                            log=(lambda text: print(text, flush=True)) if verbose else None)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def table(results):
    """A Markdown table: growth per 100 repeats, a figure that grows in bold."""
    figures = [f for f in measure.LIMITS if any(f in r.get('per_100', ()) for r in results)]
    lines = ['| action | ' + ' | '.join(figures) + ' | verdict |', '|---|' + '---:|' * len(figures) + '---|']
    for r in results:
        if 'failed' in r:
            lines.append(f"| {r['name']} |" + ' |' * len(figures) + f" FAILED: {r['failed']} |")
            continue
        cells = []
        for figure in figures:
            value = r['per_100'].get(figure)
            text = '' if value is None else f'{value:,.0f}'
            cells.append(f'**{text}**' if figure in r['growing'] else text)
        lines.append(f"| {r['name']} | " + ' | '.join(cells)
                     + (' | grows |' if r['growing'] else ' | |'))
    return '\n'.join(lines)


def run_all(suite, names, args):
    """One process for each action: what one leaves behind is never counted for the next."""
    os.makedirs(args.out, exist_ok=True)

    def child(name):
        path = os.path.join(args.out, re.sub(r'\W+', '-', name).strip('-') + '.json')
        command = [sys.executable, HERE, '--suite', suite, '--action', name, '--rounds',
                   str(args.rounds), '--json', path] + (
                       ['--repeats', str(args.repeats)] if args.repeats else [])
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=args.limit + 30,
                                  env={**os.environ, 'SOAK_LIMIT_S': str(args.limit)})
        except subprocess.TimeoutExpired:
            return {'name': name, 'failed': f'no end after {args.limit} s'}
        if done.returncode in (0, 1) and os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                return json.load(f)
        if done.returncode == 0:
            return None                         # (a page this build does not have)
        said = (done.stderr.strip().splitlines() or ['nothing said'])[-1]
        with open(path + '.log', 'w', encoding='utf-8') as f:
            f.write(done.stdout + done.stderr)
        return {'name': name, 'failed': f'exit {done.returncode}: {said[:150]}'}

    results = []
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for result in pool.map(child, names):
            if result is not None:
                results.append(result)
                print(result['name'], result.get('failed') or result['growing'] or 'nothing grows',
                      flush=True)
    text = table(results)
    with open(os.path.join(args.out, 'table.md'), 'w', encoding='utf-8') as f:
        f.write(text + '\n')
    print(text)
    return 2 if any('failed' in r for r in results) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--suite', choices=SUITES, default='window')
    parser.add_argument('--action')
    parser.add_argument('--all', action='store_true')
    parser.add_argument('--match', default='', help='with --all: only the actions with this text')
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--rounds', type=int, default=12)
    parser.add_argument('--repeats', type=int, help='in each round (default: per action)')
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--limit', type=int, default=1200, help='seconds for one action')
    parser.add_argument('--out', default='soak-results')
    parser.add_argument('--json')
    parser.add_argument('--where', action='store_true',
                        help='instead of the figures: where Python allocated what stays (slow)')
    parser.add_argument('-v', '--verbose', action='store_true')
    args = parser.parse_args()
    if args.list:
        for suite in SUITES:
            print(suite, *actions(suite), sep='\n    ')
        return 0
    if args.all:
        return run_all(args.suite, [n for n in actions(args.suite) if args.match in n], args)
    try:
        result = run_one(args.suite, args.action, args.rounds, args.repeats, args.verbose, args.where)
    except Exception:
        traceback.print_exc()
        return 2
    if result is None:
        return 0
    found = result.as_dict()
    if args.json:
        with open(args.json, 'w', encoding='utf-8') as f:
            json.dump(found, f, ensure_ascii=False)
    found.pop('readings')
    print(json.dumps(found, ensure_ascii=False, indent=1))
    return 1 if found['growing'] else 0


if __name__ == '__main__':
    if 'SOAK_LIMIT_S' in os.environ:        # a process that hangs says where
        faulthandler.dump_traceback_later(float(os.environ['SOAK_LIMIT_S']), exit=True)
    faulthandler.enable()
    status = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(status)        # the windows are not taken down one by one: that is not measured here
