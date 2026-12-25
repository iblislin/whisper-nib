# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the transcripts are, and how the folder of one is deleted (#358).

`transcript.json` goes last: a transcript of which something is left, because the program was ended or a
file is held open, is still in the list and can be deleted again. A file `.deleting` in the folder, made
before anything goes, says that the user has deleted it, and which texts there were: the next start
finishes it (`finish`). A folder that has neither is not touched by anybody here.

No Qt here: the start-up worker loads this without the rest of the transcriber.
"""
import errno
import json
import os
import re
import shutil
import threading

from whisperwriter.transcripts import unsaved_copies

FILE_NAME = 'transcript.json'
MARK = '.deleting'
ID_PATTERN = re.compile(r'^[0-9a-f-]+$')
_LOCK = threading.Lock()        # the start-up worker, and the page that is opened meanwhile
_looked = set()                 # the folders that a store shows in this run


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
            _mark(folder, tid, copy_places)
        return _delete(folder, tid, copy_places)


def finish(root, copy_places, at_start=False):
    """Finish each deletion that an earlier run did not get to the end of. Returns the folders that hold
    something but no transcript, although nobody deleted them: they are left alone.

    The store calls it before it reads anything, and the worker of the start (`at_start`) for a run in
    which nobody opens the page. The worker does nothing once the store has looked: the page shows the
    transcripts then, and can hold a change of one that is not written yet.

    A start deletes a transcript only when the user has deleted it and nobody has written it since: the
    mark tells the size and time of each of its texts then, and another text, or a mark that says
    nothing, keeps it."""
    strays = []
    with _LOCK:
        if at_start and os.path.abspath(root) in _looked:
            return strays
        if not at_start:
            _looked.add(os.path.abspath(root))
        try:
            names = sorted(name for name in os.listdir(root) if ID_PATTERN.match(name))
        except OSError:
            return strays
        for tid in names:
            folder = os.path.join(root, tid)
            try:
                since = os.stat(os.path.join(folder, MARK)).st_mtime_ns
            except OSError:
                if _is_stray(folder):
                    print(f'transcripts: no transcript in {folder}; it is left as it is')
                    strays.append(folder)
                continue
            try:                    # OSError: nothing says whether the user has gone on with it
                if not _untouched(folder, tid, copy_places, since):
                    _remove_file(os.path.join(folder, MARK))
                    continue
                error = _delete(folder, tid, copy_places)
            except Exception as e:  # noqa: BLE001 -- one that breaks does not stop the others
                error = e
            if error is not None:
                print(f'transcripts: the deletion of {tid} could not be finished: {type(error).__name__}')
    return strays


def _is_stray(folder):
    """Whether something is in it that no list shows. An empty one is what a kill in the very last step
    leaves."""
    try:
        return not os.path.lexists(os.path.join(folder, FILE_NAME)) and bool(os.listdir(folder))
    except OSError:
        return False


def _texts(folder, tid, copy_places):
    """[size, time] of every file that holds the text of `tid`, wherever it is: a rename changes neither.
    OSError when one cannot be looked at."""
    texts = []
    for path in [os.path.join(folder, FILE_NAME + end) for end in ('', '.tmp', '.tmp2')] + \
            unsaved_copies.paths(copy_places, tid):
        try:
            info = os.stat(path)
        except FileNotFoundError:
            continue
        texts.append([info.st_size, info.st_mtime_ns])
    return texts


def _mark(folder, tid, copy_places):
    """Numbers only: what `_texts` says now."""
    try:
        texts = _texts(folder, tid, copy_places)
    except OSError:
        texts = None                # cannot be compared: it is kept
    try:
        fd = os.open(os.path.join(folder, MARK), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            json.dump(texts, f)
    except OSError:                 # no folder, or no room: the order alone keeps it in the list
        pass


def _untouched(folder, tid, copy_places, since):
    """Whether each text that is there now was there when the mark was made, at the time `since`. One of
    that very moment may be of before or after, on a file system with a coarse time. False when the mark was
    read and does not say; OSError when something cannot be looked at now."""
    with open(os.path.join(folder, MARK), 'rb') as f:
        raw = f.read()
    try:
        before = json.loads(raw)
    except ValueError:
        return False
    return isinstance(before, list) and all(
        text in before and text[1] != since for text in _texts(folder, tid, copy_places))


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
