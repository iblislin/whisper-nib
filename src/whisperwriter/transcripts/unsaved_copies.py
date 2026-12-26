# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A transcript that could not be saved in its place when the program ended (#351).

`TranscriptStore.save_copies` writes it whole, as `<id>.json`, into the first of `places` that takes
it, and the store of the next start puts it back (`TranscriptStore._take_copies`). Nobody else
reads these files, and no other user can. No Qt here.

A copy goes when its text is in its place, or when the user deletes the transcript. One with a text
that is nowhere else is never put back over a later transcript and never thrown away: `keep` gives it
a name of its own, and it goes with the transcript, or when the user deletes the `kept` ones on the
「逐字稿」 page (#369).
"""
import json
import os
import re
import stat
import tempfile
from typing import NamedTuple

FOLDER = 'transcripts-unsaved'
_NAME = re.compile(r'^([0-9a-f-]+)\.json$')
_KEPT = re.compile(r'^[0-9a-f-]+\.kept-\d+\.json$')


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
    """A real folder of this user: in the temp folder another one could have put it there. OSError when
    nobody can say: then there may be a copy in it."""
    try:
        info = os.lstat(folder)
    except (FileNotFoundError, NotADirectoryError):
        return False
    if os.path.isjunction(folder):      # Windows: lstat calls it a folder
        return False
    return stat.S_ISDIR(info.st_mode) and (not hasattr(os, 'getuid') or info.st_uid == os.getuid())


def _close_to_others(folder):
    """The rights of a folder of ours that was there already, or was made wider since."""
    if not hasattr(os, 'getuid'):
        return                  # Windows: the rights of the folder above, which is the user's
    try:
        if os.stat(folder).st_mode & 0o077:
            os.chmod(folder, 0o700)
    except OSError as e:        # a disk that knows no rights; the text matters more
        print(f'transcripts: the rights of {FOLDER} stay as they are: error {e.errno}')


def _for_this_user(path, flags):
    # O_EXCL: what is there already has rights of its own
    return os.open(path, flags | os.O_EXCL, 0o600)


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
            _close_to_others(place.folder)
            _remove(f'{path}.tmp')
            # the session may end at any moment: on the disk, and never half under its name
            with open(f'{path}.tmp', 'w', encoding='utf-8', errors='backslashreplace',
                      opener=_for_this_user) as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f'{path}.tmp', path)
            return path
        except OSError as e:
            print(f'transcripts: no copy in {place.folder}: error {e.errno}')
            _remove(f'{path}.tmp')
    return None


def _in_place(folder, tid):
    """The paths of the copies of `tid` in the folder of one place, also of one that is half written and of
    those that are kept. OSError when it cannot be looked at."""
    if not _is_ours(folder):
        return []
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return []
    return [os.path.join(folder, name) for name in sorted(names)
            if name in (f'{tid}.json', f'{tid}.json.tmp') or name.startswith(f'{tid}.kept-')]


def paths(where, tid):
    """Every copy of `tid`. OSError when a place cannot be looked at."""
    return [path for place in where for path in _in_place(place.folder, tid)]


def found(where):
    """{id: path of its newest copy}."""
    newest = {}
    for place in where:
        try:
            if not _is_ours(place.folder):
                continue
            _close_to_others(place.folder)
            for name in os.listdir(place.folder):
                if name.endswith('.json.tmp'):
                    _finish_write(os.path.join(place.folder, name))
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


def _finish_write(tmp):
    """What a program that was ended in the middle of `write` has left: a whole text gets its name,
    half of one goes."""
    try:
        with open(tmp, 'rb') as f:
            json.loads(f.read())
        os.replace(tmp, tmp.removesuffix('.tmp'))
    except ValueError:
        _remove(tmp)
    except OSError:
        pass                    # at the next start


def keep(path):
    """Out of the way of the next copy of the same transcript, and no longer `found`."""
    os.replace(path, f'{path.removesuffix(".json")}.kept-{os.stat(path).st_mtime_ns}.json')


def kept(where):
    """The paths of all copies that `keep` has put aside. A place that cannot be looked at has none."""
    paths = []
    for place in where:
        try:
            if _is_ours(place.folder):
                paths += [os.path.join(place.folder, name) for name in sorted(os.listdir(place.folder))
                          if _KEPT.match(name)]
        except OSError as error:
            print(f'transcripts: a folder of copies cannot be looked at: {type(error).__name__}')
    return paths


def remove_kept(paths):
    """Delete these of `kept`. The OSError of the first one that stayed, None when none is left."""
    errors = [_remove(path) for path in paths]
    for folder in {os.path.dirname(path) for path in paths}:
        try:
            os.rmdir(folder)                # only when nothing else is in it
        except OSError:
            pass
    return next((error for error in errors if error is not None), None)


def remove(where, tid, kept=True):
    """Every copy of `tid`: the user deleted it, or (not `kept`) it is in its place now. The OSError of the
    first one that stayed, or of a place that cannot be looked at; None when none is left."""
    first = None
    for place in where:
        try:
            copies = _in_place(place.folder, tid)
        except OSError as error:
            first = first or error
            continue
        for path in copies:
            if kept or not os.path.basename(path).startswith(f'{tid}.kept-'):
                error = _remove(path)
                first = first or error
        if copies:
            try:
                os.rmdir(place.folder)      # only when nothing else is in it
            except OSError:
                pass
    return first


def _remove(path):
    """The OSError when it stays."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        return error
    return None
