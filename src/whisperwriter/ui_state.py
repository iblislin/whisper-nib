# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui-state.json (`app_paths.ui_state_path`): what the user last chose in the windows, and which notices
were shown, in one small JSON object that several modules share (#385). Only this module opens it.

A change replaces the file whole (a temporary file beside it, then a rename), so a write that fails,
or a program that ends during one, leaves the old choices. A file that is there but cannot be read
now is not written over, or every other choice would be lost. A broken one is replaced.

Nothing here raises for the file: read() answers {}, a write answers with what went wrong, and the
caller says so in its own words. Which keys there are and what their values may be is the caller's.
"""
import contextlib
import json
import os
import tempfile

from whisperwriter import app_paths


def _load(path):
    """The object in the file; {} when there is no file or it is broken. OSError when it is there
    and cannot be read."""
    try:
        with open(path, encoding='utf-8') as f:
            state = json.load(f)
    except (FileNotFoundError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def read(environ=None):
    """The object in the file; {} when there is none that can be used."""
    try:
        return _load(app_paths.ui_state_path(environ))
    except OSError:
        return {}


def change(mutate, environ=None):
    """Replace the file with its object as `mutate(object)` leaves it. None, or the OSError or
    ValueError that stopped it (the file is then as it was)."""
    path = app_paths.ui_state_path(environ)
    part = None
    try:
        state = _load(path)
        mutate(state)
        folder = os.path.dirname(path)
        os.makedirs(folder, exist_ok=True)
        handle, part = tempfile.mkstemp(prefix=os.path.basename(path) + '.', suffix='.tmp', dir=folder)
        with os.fdopen(handle, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(state, f)
        os.replace(part, path)
        part = None
    except (OSError, ValueError) as e:
        return e
    finally:
        if part is not None:
            with contextlib.suppress(OSError):
                os.remove(part)
    return None


def remember(key, value, environ=None):
    """change() for one key."""
    return change(lambda state: state.__setitem__(key, value), environ)
