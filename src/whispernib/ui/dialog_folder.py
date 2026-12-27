# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The folder a file dialog of the program starts in (#488). Never the working directory: an empty
start folder or a bare file name is resolved against it, and a frozen build's is its `_internal`.

In this order: the folder of the caller's own (the media of a transcript), the folder that the
same dialog used last in this run of the program, the user's documents folder, the home folder.
Nothing is written to disk.

Every `QFileDialog` call of the program takes its start from `folder()` or `file()`
(tests/test_dialog_folder.py reads the sources).
"""
import os

from PySide6.QtCore import QStandardPaths

from whispernib.ui.widgets.path_field import DIRECTORY, start_dir

_used = {}      # a dialog's key -> the folder of what was chosen there last


def documents():
    """The user's documents folder; '' when the system names none."""
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


def folder(*keys, own=''):
    """The absolute folder for a dialog. `own`: a folder that goes before the remembered ones.
    `keys`: the dialogs whose folder of last use is taken, the first that still exists."""
    for candidate in (own, *(_used.get(key) for key in keys)):
        if candidate and os.path.isabs(candidate) and os.path.isdir(candidate):
            return candidate
    return start_dir(None, DIRECTORY, documents)


def file(name, *keys, own=''):
    """The whole path a save dialog proposes: `name` in `folder()`."""
    return os.path.join(folder(*keys, own=own), name)


def used(key, path, directory=False):
    """Remember where the dialog `key` went: the folder of `path`, or `path` itself."""
    if path:
        path = os.path.abspath(path)
        _used[key] = path if directory else os.path.dirname(path)


def forget():
    """As at the start of the program (tests)."""
    _used.clear()
