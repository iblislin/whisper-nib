# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which language tags mean Traditional Chinese: the one rule that i18n.py (Qt) and early_notice.py
(no Qt, #138) must agree on.

Its own module, with the standard library only, so the second launch's early notification can
use it without importing PySide6 (docs/single-instance-design.md §6.4); i18n re-exports the name.
"""

_TRADITIONAL_REGIONS = {'tw', 'hk', 'mo'}


def is_traditional_chinese(tag):
    """True for a BCP-47 / POSIX tag naming Traditional Chinese (zh-Hant-*, zh-TW, zh-HK)."""
    parts = [p.lower() for p in str(tag).replace('_', '-').split('-') if p]
    if not parts or parts[0] != 'zh' or 'hans' in parts:
        return False
    return 'hant' in parts or any(p in _TRADITIONAL_REGIONS for p in parts[1:])
