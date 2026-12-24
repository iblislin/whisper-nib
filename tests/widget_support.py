# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`close_and_delete(widget, ...)`: the end of a widget that a test made.

`close()` alone only hides it. The connections keep the test, and with it the widget, so the
collector does not free it either: test_correction_panel left 6956 hidden widgets behind, and each
change of the application's style sheet in the module behind it styled all of them (275 s for a
module of 2 s, measured 2026-12-23, #135).
"""


def close_and_delete(*widgets):
    """Close each widget and schedule its deletion, which the test runner makes at the end of the
    test (tools/run_tests_parallel.py, `flush_deferred_deletes`)."""
    for widget in widgets:
        widget.close()
        widget.deleteLater()
