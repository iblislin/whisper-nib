# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tools/run_tests_parallel.py (issue #66): the order pair of group 3 (ORDER_GROUPS in
run_tests_parallel_support.py): pair 6, test_settings_rc4d then test_debug_trace.

This is the longest test of the suite: about 266 s on the workstation (2026-12-30), close to
the runner's per-test limit of 300 s (TEST_LIMIT_S). It is alone in this module because any
other pair here would wait behind its time in the same shard. It is not shortened: the test
is kept as it is.

The other groups are in test_run_tests_parallel_order_1.py and
test_run_tests_parallel_order_2.py.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_run_tests_parallel_order_3
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

from run_tests_parallel_support import (  # noqa: E402
    ORDER_GROUPS,
    OrderDependenceChecks,
    add_pair_tests,
)


class OrderDependenceTest(OrderDependenceChecks, unittest.TestCase):
    """The order pair of group 3: two test modules run after each other in one shard process,
    which must give the same result as each does alone."""


add_pair_tests(OrderDependenceTest, ORDER_GROUPS[2])


if __name__ == '__main__':
    unittest.main()
