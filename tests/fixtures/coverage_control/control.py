# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control of the coverage report (#378). tests/test_coverage_control.py runs each function in the way
its name says; tools/coverage_report.py fails when one of them is not shown as run, or `never` is not
shown as not run. Nothing may call `never`.
"""


def in_process():
    return 'in_process'


def in_a_python_thread():
    return 'in_a_python_thread'


def in_a_qt_thread():
    return 'in_a_qt_thread'


def in_a_child():
    return 'in_a_child'


def in_a_child_that_ends_hard():
    return 'in_a_child_that_ends_hard'


def never():
    return 'never'
