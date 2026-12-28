# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one way a test applies the application theme to the shared QApplication.

`theme.apply_theme` configures fomantic-qt (the app font's size and family), and fomantic-qt
refuses a `configure()` once any of its widgets exists: "must be called before the first widget
is created". Since #198/#203/#204/#205 many application widgets are fomantic-qt widgets, so a
test that called `apply_theme` directly failed whenever an earlier test of the same process had
built one with the default configuration (2026-12-20: `test_rec_indicator` after
`test_evalset_ui` in one shard; the runner resets the configuration between modules, but a
widget an earlier module left alive can freeze it again inside the next one).

    from theme_support import apply_theme_fresh

    base_px = apply_theme_fresh(app, self.addCleanup)       # instead of theme.apply_theme(app)

It deletes what an earlier test scheduled with `deleteLater()` (restyling such a window lays out
its fomantic-qt widgets, which freezes the configuration before `configure_fomantic` runs), puts
fomantic-qt's configuration back to its defaults, unfrozen, and then applies the theme. The second
argument is where the way back is registered: `self.addCleanup`, `cls.addClassCleanup` or
`unittest.addModuleCleanup`. It has no default: twelve modules undid the theme by hand, all of them left
fomantic-qt at the program's 17 px, and two left the style sheet and the font too (2026-12-27).

`tests/test_theme_apply_scan.py` fails for a test module that calls `apply_theme`,
`configure_fomantic` or `fomantic_qt.configure` itself, or `apply_theme_fresh` without the way back. A
probe that runs in a child process (a fresh process has no frozen configuration) passes the call as
source text and is not affected.
"""
import os
import sys

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'tools')
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

from run_tests_parallel import flush_deferred_deletes, reset_fomantic_config  # noqa: E402


def clean_up_of(testcase):
    """Where a helper registers its way back: the class's own place when `setUpClass` hands over the class.
    Never `cls.addCleanup = cls.addClassCleanup`: that puts off the clean-ups of every test as well."""
    return testcase.addClassCleanup if isinstance(testcase, type) else testcase.addCleanup


def reset_for_theme():
    """What has to be true before the theme is applied: no window waiting to be deleted, and
    fomantic-qt's configuration at its defaults and unfrozen."""
    flush_deferred_deletes()
    reset_fomantic_config()


def library_state():
    """fomantic-qt's process-wide configuration as it is now, for `put_library_back`."""
    from fomantic_qt import config
    return (config._em_px, config._families, dict(config._variables), config._easing, dict(config._animations),
            config._frozen)


def put_library_back(state):
    """Undo what applying the theme did to fomantic-qt. Otherwise a later module in the same process finds it at
    the program's 17 px (the runner resets it between modules, `python -m unittest a b` does not)."""
    from fomantic_qt import config
    flush_deferred_deletes()
    em_px, families, variables, easing, animations, frozen = state
    config._em_px, config._families = em_px, families
    config._easing, config._animations = easing, dict(animations)
    config._apply_variables(variables)
    config._frozen = frozen


def configure_fomantic_fresh(app):
    """`theme.configure_fomantic(app)` after `reset_for_theme()`, for a test that needs what the
    program gives fomantic-qt and not the look of the application. Undo it with
    `reset_for_theme()`."""
    from whispernib.ui import theme
    reset_for_theme()
    theme.configure_fomantic(app)


def apply_theme_fresh(app, add_cleanup):
    """`theme.apply_theme(app)` after `reset_for_theme()`; returns its base font size. `add_cleanup(function)`
    gets the one way back: afterwards the application and fomantic-qt are as they were."""
    from whispernib.ui import theme
    from whispernib.ui.widgets.widget_lists import set_style, set_style_sheet      # GC-safe (#119)
    font, palette, sheet, style, library = (
        app.font(), app.palette(), app.styleSheet(), app.style().name(), library_state())

    def restore():
        # The helpers' application event filter would otherwise stay on for every later test module
        # (and slow each restyle of the widgets the suite has accumulated).
        theme.remove_theme_helpers(app)
        put_library_back(library)       # before the sheet: a widget that is left lays itself out for that
        set_style_sheet(app, sheet)
        app.setPalette(palette)
        app.setFont(font)
        if app.style().name() != style:
            set_style(app, style)

    add_cleanup(restore)
    reset_for_theme()
    return theme.apply_theme(app)
