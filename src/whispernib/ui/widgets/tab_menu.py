# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui top attached tabular menu` over the parts of one page (#224, the 「詞庫」 page): fomantic-qt's `Menu`,
selectable. In Fomantic a tab's `a.item` without an `href` takes no focus, so its menu does not either;
a selectable one is one tab stop, Left / Right / Home / End choose, the chosen tab has the library's focus
ring, and a screen reader hears its title and its place.
"""
from fomantic_qt.menu import ItemSpec, Menu
from PySide6.QtCore import QCoreApplication


class TabMenu(Menu):
    """`activeChanged(index)`, `active_index()` and `set_active_index(index)` are the library's."""

    def __init__(self, titles, parent=None):
        super().__init__([ItemSpec(title) for title in titles], 'tabular', active=0, parent=parent,
                         selectable=True, place_text=QCoreApplication.translate(
                             'widgets', '{text}, tab {number} of {count}'))
