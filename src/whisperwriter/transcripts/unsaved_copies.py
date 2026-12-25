# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A transcript that could not be saved in its place when the program ended (#351).

`TranscriptStore.save_copies` writes it whole, as `<id>.json`, into the first of `places` that takes
it, and the store of the next start puts it back (`TranscriptStore._take_copies`). Nobody else
reads these files. No Qt here.
"""
import os
import re
import stat
import tempfile
from typing import NamedTuple

FOLDER = 'transcripts-unsaved'
_NAME = re.compile(r'^([0-9a-f-]+)\.json$')


class Place(NamedTuple):
    folder: str
    lasting: bool       # False: a restart of the computer may empty it


def beside(root):
    """Next to the transcripts folder: for a folder that cannot be written on a disk that has room."""
    return Place(os.path.join(os.path.dirname(os.path.abspath(root)), FOLDER), True)


def places(root, environ=None):
    """In the order they are tried."""
    from whisperwriter import app_paths
    user = os.getuid() if hasattr(os, 'getuid') else 'user'
    return [beside(root), Place(os.path.join(app_paths.user_data_dir(environ), FOLDER), True),
            Place(os.path.join(tempfile.gettempdir(), f'whispernib-{user}-{FOLDER}'), False)]


def _is_ours(folder):
    """A real folder of this user: in the temp folder another one could have put it there."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and (not hasattr(os, 'getuid') or info.st_uid == os.getuid())


def write(where, tid, text):
    """The path of the copy, None when no place takes it."""
    for place in where:
        path = os.path.join(place.folder, f'{tid}.json')
        try:
            os.makedirs(os.path.dirname(place.folder), exist_ok=True)
            try:
                os.mkdir(place.folder, 0o700)
            except FileExistsError:
                pass
            if not _is_ours(place.folder):
                continue
            # the session may end at any moment: on the disk, and never half under its name
            with open(f'{path}.tmp', 'w', encoding='utf-8', errors='backslashreplace') as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f'{path}.tmp', path)
            return path
        except OSError as e:
            print(f'transcripts: no copy in {place.folder}: error {e.errno}')
            _remove(f'{path}.tmp')
    return None


def found(where):
    """{id: path of its newest copy}."""
    newest = {}
    for place in where:
        if not _is_ours(place.folder):
            continue
        try:
            names = os.listdir(place.folder)
        except OSError:
            continue
        for name in names:
            match = _NAME.match(name)
            if match is None:
                continue
            path = os.path.join(place.folder, name)
            try:
                written = os.stat(path).st_mtime_ns
            except OSError:
                continue
            if match[1] not in newest or written > newest[match[1]][0]:
                newest[match[1]] = written, path
    return {tid: path for tid, (_written, path) in newest.items()}


def remove(where, tid):
    """Every copy of `tid`: it is in its place now, or the user deleted it."""
    for place in where:
        if _is_ours(place.folder):
            _remove(os.path.join(place.folder, f'{tid}.json'))
            _remove(os.path.join(place.folder, f'{tid}.json.tmp'))
            try:
                os.rmdir(place.folder)      # only when nothing else is in it
            except OSError:
                pass


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
