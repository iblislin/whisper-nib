#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Render a picture of every scene of the app, for before/after comparisons (#16, Task A0).

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/window_screenshots.py \
        --scale 1.5 --out build/screens/baseline [--scene 'modal / confirm' ...]

writes `<out>/<scene>@<scale>.png`, one per scene of tools/semantic_gap.py `Scenes` and, for a
scene that has pages (the main window's tabs), one per page: `main-window--<page>@1.5.png`.
The scenes are the ones the semantic-gap walk builds, in zh-TW (`--lang en`: in English; the
page names in the file names then are the English tab titles), from synthetic data in a
temporary directory (nothing of the machine's configuration or recordings is read).

The window is shown at its natural size at device-pixel-ratio `--scale` (QT_SCALE_FACTOR; the
offscreen plugin's windows do not follow a screen's own ratio), so a PNG is `scale` times the
window's logical size. QT_SCALE_FACTOR is read when the QApplication is created, so one run is
one process is one scale. A top-level dialog that a scene shows over another window (the modal
over a dimmed host) is not part of its host's picture; the modal has a scene of its own.

`--scene` takes a scene name as the semantic-gap walk calls it (`modal / confirm`), a page
(`main window / 狀態`) or a stem (`modal-confirm`); an unknown name is an error.

`--baseline` renders the baseline set instead of one scale: every scale of `BASELINE_SCALES`
(1.0, 1.5 and 2.0, the last being a 4K monitor at 200 %, #45), each in a process of its own, into
the same folder. Give it no `--scale`.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import readme_screenshot as shared  # noqa: E402  (isolate_environment, offscreen_platform)

# The device pixel ratios of the baseline set (build/screens/baseline) and of the per-scene
# comparison in tests/test_window_screenshots.py. 2.0 is a 4K monitor at 200 % scaling (#45).
BASELINE_SCALES = (1.0, 1.5, 2.0)


def slug(text):
    """A file-name part: lower case, runs of anything but letters / digits / Chinese -> '-'."""
    return re.sub(r'[^\w]+', '-', text.lower()).strip('-')


def stem(scene, page=None):
    """The file stem (without `@scale.png`) of a scene, or of one page of a scene."""
    return slug(scene) if page is None else f'{slug(scene)}--{slug(page)}'


def page_stems(scene, titles):
    """The stems of the pages of one scene. Two tabs may share a title (the main window has two
    called 修正): the later ones get `-2`, `-3`, ..., the first keeps the plain stem."""
    stems, counts = [], {}
    for title in titles:
        base = stem(scene, title)
        counts[base] = counts.get(base, 0) + 1
        stems.append(base if counts[base] == 1 else f'{base}-{counts[base]}')
    return stems


def render(scale, out, scenes=None, language='zh_TW'):
    """Write the pictures of `scenes` (None: all; else names as the module docstring says) at
    pixel ratio `scale` into the folder `out`, with the UI in `language` ('zh_TW' / 'en').
    Returns the paths written. Must run in a process that has no QApplication yet (the command
    line does)."""
    root = tempfile.mkdtemp(prefix='window-shots-')
    try:
        # The scenes import the correction popup, so pynput, which connects to $DISPLAY when it
        # is imported; with the fresh HOME below Xlib would no longer find ~/.Xauthority
        # (the same arrangement as tools/run_tests_parallel.py `isolated_env`; the file is
        # only read).
        xauthority = os.path.join(os.path.expanduser('~'), '.Xauthority')
        if 'XAUTHORITY' not in os.environ and os.path.isfile(xauthority):
            os.environ['XAUTHORITY'] = xauthority
        shared.isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = shared.offscreen_platform(scale, root)
        os.environ['QT_SCALE_FACTOR'] = str(scale)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        return _render(scale, out, scenes, language)
    finally:
        shutil.rmtree(root, ignore_errors=True)


READY_LIMIT_S = 20.0     # far above what a window needs to load synthetic data


def _wait_until_ready(app, widgets, limit_s=READY_LIMIT_S):
    """Wait until every window that loads its data off the GUI thread has it.

    Such a window (the evalset's listen window reads its queue on a thread) sets `is_ready` and
    changes its text, so its height, when the result arrives. Without the wait the picture is of
    whichever state the race caught: on a CI runner the 1.5 picture of the listen scene was 548
    px high (the loading state, 365 logical px) instead of 628 (the finished one, 419), while the
    1.0 picture had caught the finished one (#239). A window that never gets ready is an error,
    not a picture of half a window."""
    deadline = time.monotonic() + limit_s
    for top in widgets:
        while not getattr(top, 'is_ready', True):
            if time.monotonic() > deadline:
                raise RuntimeError(f'{type(top).__name__} was not ready after {limit_s:.0f} s')
            app.processEvents()
            time.sleep(0.005)


def _settle(app, widgets, ready_limit_s=READY_LIMIT_S):
    """Let `widgets` finish loading, then let their animations reach their end: a finite one is
    set to its last frame, an endless one (a spinner, the recording pulse) to its first, so the
    picture is the same every time."""
    from PySide6.QtCore import QAbstractAnimation
    app.processEvents()
    _wait_until_ready(app, widgets, ready_limit_s)
    app.processEvents()
    for animation in all_animations(app, widgets):
        if animation.state() == QAbstractAnimation.State.Stopped:
            continue
        total = animation.totalDuration()
        if total < 0:
            animation.setCurrentTime(0)
            animation.pause()
        else:
            animation.setCurrentTime(total)
    app.processEvents()


def all_animations(app, widgets):
    """Every animation of the program: those below `widgets`, and those below the application, where
    fomantic-qt keeps the ones of its components since 0.17.0 (an animation that is a child of its
    widget can be deleted in the middle of its own frame)."""
    from PySide6.QtCore import QAbstractAnimation
    return [animation for top in (*widgets, app) for animation in top.findChildren(QAbstractAnimation)]


def _render(scale, out, scenes, language='zh_TW'):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)

    from whisperwriter import i18n
    from whisperwriter.ui import theme
    import semantic_gap as gap

    loaded = i18n.install(language, app, [os.path.join(REPO, 'translations')])
    if 'whisperwriter' not in loaded:
        raise RuntimeError(f'translations/whisperwriter_{language}.qm did not load')
    theme.apply_theme(app)

    wanted = None if scenes is None else {slug(name) for name in scenes}
    seen, written = set(), []
    os.makedirs(out, exist_ok=True)
    holder = gap.Scenes()
    patches = holder.patches()
    for patch in patches:
        patch.start()
    try:
        for name, window, extra, pages in holder.build():
            if pages:
                targets = [(file_stem, name + ' / ' + title, index) for index, (file_stem, (title, _page))
                           in enumerate(zip(page_stems(name, [t for t, _p in pages]), pages))]
            else:
                targets = [(stem(name), name, None)]
            for file_stem, full_name, index in targets:
                seen.update({file_stem, slug(full_name)} | ({slug(name)} if pages else set()))
                if wanted is not None and not wanted & {file_stem, slug(full_name), slug(name)}:
                    continue
                if index is not None:
                    window.tabs.setCurrentIndex(index)
                window.show()
                _settle(app, [window, *extra])
                path = os.path.join(out, f'{file_stem}@{scale}.png')
                if not window.grab().save(path, 'PNG'):
                    raise RuntimeError(f'could not write {path}')
                written.append(path)
    finally:
        for patch in patches:
            patch.stop()
        holder.close()
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    unknown = [name for name in scenes or () if slug(name) not in seen]
    if unknown:
        raise SystemExit('no such scene: ' + ', '.join(unknown))
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--scale', type=float,
                        help='device pixel ratio, for example 1.0, 1.5 or 2.0')
    parser.add_argument('--baseline', action='store_true',
                        help='render every scale of the baseline set (%s), one process each, '
                             'instead of --scale' % ', '.join(str(s) for s in BASELINE_SCALES))
    parser.add_argument('--out', required=True, help='the folder the PNGs go to')
    parser.add_argument('--scene', action='append', metavar='NAME',
                        help='render only this scene or page (repeatable)')
    parser.add_argument('--lang', choices=('zh_TW', 'en'), default='zh_TW',
                        help='the UI language of the pictures (default zh_TW); the page names '
                             'in the file names and in --scene follow it, 狀態 in zh_TW')
    args = parser.parse_args(argv)
    if args.baseline == (args.scale is not None):
        parser.error('give either --scale or --baseline')
    if args.baseline:
        # QT_SCALE_FACTOR is read when the QApplication is created: one process per scale
        for scale in BASELINE_SCALES:
            command = [sys.executable, os.path.abspath(__file__), '--scale', str(scale),
                       '--out', args.out, '--lang', args.lang]
            for name in args.scene or ():
                command += ['--scene', name]
            done = subprocess.run(command)
            if done.returncode:
                return done.returncode
        return 0
    for path in render(args.scale, args.out, args.scene, args.lang):
        print(path)
    return 0


if __name__ == '__main__':
    sys.exit(main())
