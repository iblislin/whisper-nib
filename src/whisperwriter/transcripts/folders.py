# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the transcripts are, and how the folder of one is deleted (#358).

`transcript.json` goes last: a transcript of which something is left, because the program was ended or a
file is held open, is still in the list and can be deleted again. An empty file `.deleting` in the folder,
made before anything goes, says that the user has deleted it: the next start finishes it (`finish`). A
folder that has neither is not touched by anybody here.

No Qt here: the start-up worker loads this without the rest of the transcriber.
"""
import errno
import os
import re
import shutil
import threading

from whisperwriter.transcripts import unsaved_copies

FILE_NAME = 'transcript.json'
MARK = '.deleting'
ID_PATTERN = re.compile(r'^[0-9a-f-]+$')
_LOCK = threading.Lock()        # the start-up worker, and the page that is opened meanwhile


def transcripts_dir(environ=None):
    """The transcripts folder: `transcripts/` next to `models/`, under whichever local data
    folder the rename rule picks (WhisperWriter on an upgraded machine, WhisperNib on a new
    one; app_paths.app_dir_candidates, #44). Chosen exactly as the models folder is, so the
    two never end up in different folders. Never created here."""
    from whisperwriter import models
    return os.path.join(os.path.dirname(models.models_dir(environ)), 'transcripts')


def delete(root, tid, copy_places):
    """Delete the folder of `tid` and its copies elsewhere (unsaved_copies). None when it is gone, else
    the OSError of the first file that stayed."""
    folder = os.path.join(root, tid)
    with _LOCK:
        if not os.path.islink(folder):
            _mark(folder)
        return _delete(folder, tid, copy_places)


def finish(root, copy_places):
    """Finish each deletion that an earlier run did not get to the end of. Returns the folders that hold
    something but no transcript, although nobody deleted them: they are left alone.

    A transcript that was written after the deletion failed is kept: the user has gone on with it."""
    strays = []
    with _LOCK:
        try:
            names = sorted(name for name in os.listdir(root) if ID_PATTERN.match(name))
        except OSError:
            return strays
        copies = None
        for tid in names:
            folder = os.path.join(root, tid)
            try:
                since = os.stat(os.path.join(folder, MARK)).st_mtime_ns
            except OSError:
                if _is_stray(folder):
                    strays.append(folder)
                continue
            if copies is None:
                copies = unsaved_copies.found(copy_places)
            texts = [os.path.join(folder, FILE_NAME + end) for end in ('', '.tmp', '.tmp2')]
            try:
                written = max(_written(path) for path in (*texts, copies.get(tid)) if path)
            except OSError:         # nothing says whether the user has gone on with it: the next start
                continue
            if written > since:
                _remove_file(os.path.join(folder, MARK))
                continue
            error = _delete(folder, tid, copy_places)
            if error is not None:
                print(f'transcripts: the deletion of {tid} could not be finished: error {error.errno}')
    return strays


def _is_stray(folder):
    """Whether something is in it that no list shows. An empty one is what a kill in the very last step
    leaves."""
    try:
        return not os.path.lexists(os.path.join(folder, FILE_NAME)) and bool(os.listdir(folder))
    except OSError:
        return False


def _mark(folder):
    try:
        path = os.path.join(folder, MARK)
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        os.utime(path)              # a second try is a new decision of the user
    except OSError:                 # no folder, or no room: the order alone keeps it in the list
        pass


def _written(path):
    try:
        return os.stat(path).st_mtime_ns
    except FileNotFoundError:
        return 0


def _remove_file(path):
    """The OSError when it stays."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        return error
    return None


def _delete(folder, tid, copy_places):
    unsaved_copies.remove(copy_places, tid)         # first: else a kill brings the text back
    if os.path.islink(folder):          # what it points to is not ours
        return OSError(errno.ENOTDIR, 'the folder is a link', folder)
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return None
    except OSError as error:
        return error
    first = None
    for name in names:
        if name in (FILE_NAME, MARK):
            continue
        path = os.path.join(folder, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
            error = OSError(errno.ENOTEMPTY, 'the folder could not be removed', path) \
                if os.path.lexists(path) else None
        else:
            error = _remove_file(path)
        first = first or error
    if first is not None:
        return first
    for name in (FILE_NAME, MARK):
        error = _remove_file(os.path.join(folder, name))
        if error is not None:
            return error
    try:
        os.rmdir(folder)
    except FileNotFoundError:
        pass
    except OSError as error:
        return error
    return None
