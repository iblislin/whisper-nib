# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The floating label at its reference size, whatever screen the test platform has.

The label's size follows the height of its screen (#253, ui/label_scale.py), and Qt's offscreen
platform has one 800x800 screen. A test module that pins the label's look in points or pixels (the
reference look, 2560x1440) calls `reference_label_size()` in its `setUpModule`. How the size follows
the screen is tests/test_label_scale.py's subject.
"""
import unittest
from unittest import mock


def reference_label_size():
    """Every label shown by the calling module has a factor of 1, until the module is done."""
    from whispernib.ui import rec_indicator
    patcher = mock.patch.object(rec_indicator, 'label_scale', lambda _geometry, percent=100: percent / 100)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)
