# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the transcripts are, and how the folder of one is deleted (#358).

`transcript.json` goes last: a transcript of which something is left, because the program was ended or a
file is held open, is still in the list and can be deleted again. A file `.deleting` in the folder, made
before anything goes, says that the user has deleted it, and which files there were: the next start
finishes it (`finish`). A folder that has neither is not touched by anybody here.

No Qt here: the start-up worker loads this without the rest of the transcriber.
"""
import errno
import json
import os
import re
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


def _is_link(path):
    """Whether it leads to another folder: a link, or a junction of Windows, which needs no right."""
    return os.path.islink(path) or os.path.isjunction(path)


def delete(root, tid, copy_places):
    """Delete the folder of `tid` and its copies elsewhere (unsaved_copies). None when it is gone, else
    the OSError of the first file that stayed."""
    folder = os.path.join(root, tid)
    with _LOCK:
        there = None if _is_link(folder) else _mark(folder, tid, copy_places)
        return _delete(folder, tid, copy_places, there)


def finish(root, copy_places, at_start=False):
    """Finish each deletion that an earlier run did not get to the end of. Returns the folders that hold
    something but no transcript, although nobody deleted them: they are left alone.

    The store calls it before it reads anything, and the worker of the start (`at_start`) for a run in
    which nobody opens the page. The worker does nothing once the store has looked: the page shows the
    transcripts then, and can hold a change of one that is not written yet.

    A start deletes a transcript only when the user has deleted it and nobody has worked on it since: the
    mark tells the size and time of each of its files then, text and sound, and one more, or anything that
    cannot be compared, keeps it."""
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
            if _is_link(folder):
                continue
            try:
                since = os.stat(os.path.join(folder, MARK)).st_mtime_ns
            except OSError:
                if _is_stray(folder):
                    print(f'transcripts: no transcript in {folder}; it is left as it is')
                    strays.append(folder)
                continue
            try:                    # OSError: nothing says whether the user has gone on with it
                there = _still_as_marked(folder, tid, copy_places, since)
                if there is None:
                    _remove_file(os.path.join(folder, MARK))
                    continue
                error = _delete(folder, tid, copy_places, there)
            except Exception as e:  # noqa: BLE001 -- one that breaks does not stop the others
                error = e
            if error is not None:
                print(f'transcripts: the deletion of {tid} could not be finished: {type(error).__name__}')
    return strays


def is_open(root, tid):
    """Whether the user has deleted `tid` and something is still there, after `finish`."""
    return os.path.lexists(os.path.join(root, tid, MARK))


def _is_stray(folder):
    """Whether something is in it that no list shows. An empty one is what a kill in the very last step
    leaves."""
    try:
        return not os.path.lexists(os.path.join(folder, FILE_NAME)) and bool(os.listdir(folder))
    except OSError:
        return False


def _walk(folder):
    """(the files in `folder` and in the folders in it, without the mark; those folders, each after the one
    it is in). A link counts as a file, and nobody goes into it: os.walk does go into a junction. OSError when
    a folder cannot be read."""
    def stop(error):
        if not isinstance(error, FileNotFoundError):
            raise error
    files, inner = [], []
    for top, folders, names in os.walk(folder, onerror=stop):
        links = [name for name in folders if _is_link(os.path.join(top, name))]
        folders[:] = [name for name in folders if name not in links]
        files += [os.path.join(top, name) for name in sorted(names + links) if top != folder or name != MARK]
        inner += [os.path.join(top, name) for name in folders]
    return files, inner


def _look(folder, tid, copy_places):
    """{path: [size, time]} of everything there is of `tid`: text, sound, whatever is in its folder, and the
    copies elsewhere. OSError when something cannot be looked at."""
    there = {}
    for path in _walk(folder)[0] + unsaved_copies.paths(copy_places, tid):
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        there[path] = [info.st_size, info.st_mtime_ns]
    return there


def _write_mark(folder, there):
    """Numbers only: size and time of each file, and None when nobody can say: it is kept then."""
    try:
        fd = os.open(os.path.join(folder, MARK), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            json.dump(None if there is None else sorted(there.values()), f)
    except OSError:                 # no folder, or no room: the order alone keeps it in the list
        pass


def _mark(folder, tid, copy_places):
    """Look once what there is, and note it. Returns it, None when it cannot be looked at."""
    try:
        there = _look(folder, tid, copy_places)
    except OSError:
        there = None
    _write_mark(folder, there)
    return there


def _still_as_marked(folder, tid, copy_places, since):
    """What there is now, when each file was there when the mark was made, at the time `since`: a rename
    changes neither size nor time. One of that very moment may be of before or after, on a file system with a
    coarse time. None when there is anything else, or when the mark was read and does not say; OSError when
    something cannot be looked at now."""
    with open(os.path.join(folder, MARK), 'rb') as f:
        raw = f.read()
    try:
        before = json.loads(raw)
    except ValueError:
        return None
    there = _look(folder, tid, copy_places)
    if isinstance(before, list) and all(one in before and one[1] != since for one in there.values()):
        return there
    return None


def _remove_file(path):
    """The OSError when it stays."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        return error
    return None


def _remove_folders(folder):
    """Remove the empty folders in `folder`. The OSError when more than its text and its mark is left."""
    try:
        for path in reversed(_walk(folder)[1]):
            try:
                os.rmdir(path)
            except OSError:
                pass                # seen right below
        left = [name for name in os.listdir(folder) if name not in (FILE_NAME, MARK)]
    except FileNotFoundError:
        return None
    except OSError as error:
        return error
    return OSError(errno.ENOTEMPTY, 'something is left in the folder', folder) if left else None


def _delete(folder, tid, copy_places, there):
    """Delete what is `there` (_look), and nothing that came since: then something is left, and the
    transcript stays in the list. The OSError of the first thing that stayed, else None."""
    copy_left = unsaved_copies.remove(copy_places, tid)     # first: else a kill brings the text back
    if _is_link(folder):                # what it points to is not ours
        return OSError(errno.ENOTDIR, 'the folder is a link', folder)
    text = os.path.join(folder, FILE_NAME)
    try:
        paths = _walk(folder)[0] if there is None else [path for path in there if path.startswith(folder + os.sep)]
    except OSError as error:
        return error
    errors = [copy_left] + [_remove_file(path) for path in paths if path != text]
    errors.append(_remove_folders(folder))
    first = next((error for error in errors if error is not None), None) or _remove_file(text)
    if first is not None:
        if there is not None:       # one that has gone and is put back is not what the user deleted
            _write_mark(folder, {path: one for path, one in there.items() if os.path.lexists(path)})
        return first
    error = _remove_file(os.path.join(folder, MARK))
    if error is not None:
        return error
    try:
        os.rmdir(folder)
    except FileNotFoundError:
        pass
    except OSError as error:
        return error
    return None
