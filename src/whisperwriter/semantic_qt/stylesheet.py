# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Moved to whisperwriter.ui.stylesheet (#16, Task A2); this name is that very module until Task Z
deletes semantic_qt."""
import sys

from whisperwriter.ui import stylesheet as _moved

sys.modules[__name__] = _moved
