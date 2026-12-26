# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#373: the correction view writes its labels, and reads its clips, on two worker threads. A test that looks at
the files, or at the player, calls this first. So does its clean-up, before the folder goes: a label that
comes late would make it again.
"""
import os
import sys
import time

from PySide6.QtWidgets import QApplication

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
from whisperwriter.ui import correction_panel  # noqa: E402

LIMIT_S = 20


def workers_done():
    """Every label handed over so far is written, every clip asked for is read, and the views know."""
    for pool in (correction_panel._label_pool, correction_panel._clip_pool):
        pool().submit(time.monotonic).result(LIMIT_S)
    if QApplication.instance() is not None:
        QApplication.processEvents()
