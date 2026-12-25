# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Deleting a downloaded model or preview adapter (#232). `delete` is the one way the program
removes one.

What may be removed is named, never matched: the file names a catalogue row has had
(models.asset_names) directly in a models directory. A copy kept elsewhere (the install folder of a
portable package, a path the user typed) is not looked at. A symbolic link in a models directory is
removed, not what it points to.

`delete_old_engine` removes what the program itself downloaded for faster-whisper, the engine that
went in 0.5.0 (#272): the files of CT2_FILES in `<models directory>/ct2/<key>` for the keys its list
had. A folder with another name, another file in one of these, a linked folder and the Hugging Face
cache are the user's and stay.

`why_not` says why a row may not be deleted now: the program is using its file, or a profile
selects it.
"""
import errno
import os
import stat

from whisperwriter import app_paths
from whisperwriter import models
from whisperwriter import resumable
from whisperwriter import simulate

# What the list of faster-whisper models downloaded, up to 0.4 (#54): the folders `ct2/<key>`, and
# every file one of them can hold. model.bin first: when it cannot be removed (a program holds it),
# nothing else of the folder is.
CT2_SUBDIR = 'ct2'
CT2_KEYS = ('whisper-turbo-zhtw-r7.1', 'whisper-turbo-zhtw-r6', 'whisper-turbo-zhtw-r4',
            'tiny', 'tiny.en', 'base', 'base.en', 'small', 'small.en', 'medium', 'medium.en',
            'large-v1', 'large-v2', 'large-v3', 'large-v3-turbo')
CT2_FILES = ('model.bin', 'config.json', 'preprocessor_config.json', 'tokenizer.json',
             'vocabulary.json', 'vocabulary.txt')

IN_USE = 'in_use'           # the model the program runs, or would on its next start
PREVIEW = 'preview'         # the adapter the live preview uses
PROFILE = 'profile'         # a profile selects it; the reason is (PROFILE, its name)


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def _there(path):
    """A file, or a link (whatever it points to); never a folder."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode)


def files_of(spec, environ=None):
    """The files `delete(spec)` would remove, in the order it would."""
    found = [os.path.join(folder, name) for folder in models.model_dirs(environ)
             for name in models.asset_names(spec)]
    return [path for path in found if _there(path)]


def size_of(paths):
    """The disk space removing `paths` frees: a link's own size, not its target's."""
    total = 0
    for path in paths:
        try:
            total += os.lstat(path).st_size
        except OSError:
            pass
    return total


def delete(spec, environ=None):
    """Remove `files_of(spec)` and return the bytes freed. What is kept of an interrupted download
    of the row goes with it (#274). Stops at the first file that cannot be removed (OSError: on
    Windows, a file another program holds open)."""
    paths = files_of(spec, environ)
    freed = size_of(paths)
    simulate.fire('model-delete')
    for path in paths:
        os.remove(path)
    freed += sum(resumable.discard(os.path.join(folder, name))
                 for folder in models.model_dirs(environ) for name in models.asset_names(spec))
    print(f'models: deleted {spec.key} ({len(paths)} file(s), {freed} bytes)')
    return freed


# -- what the faster-whisper engine left (#272) ------------------------------------------------

def _leads_elsewhere(path):
    """A link, or a junction of Windows, which os.path.islink does not know."""
    return os.path.islink(path) or os.path.isjunction(path)


def _old_engine_folders(environ):
    """The folders of its downloads, whole or broken off (`<key>.part`), below a models directory;
    none that leads elsewhere, itself or through its parent."""
    parents = [os.path.join(d, CT2_SUBDIR) for d in models.model_dirs(environ)]
    folders = [os.path.join(parent, key + suffix) for parent in parents
               if not _leads_elsewhere(parent) for key in CT2_KEYS for suffix in ('', models.PART_SUFFIX)]
    return [f for f in folders if os.path.isdir(f) and not _leads_elsewhere(f)]


def old_engine_files(environ=None):
    """The files `delete_old_engine()` would remove, in the order it would."""
    found = [os.path.join(folder, name + suffix) for folder in _old_engine_folders(environ)
             for name in CT2_FILES for suffix in ('', models.PART_SUFFIX)]
    return [path for path in found if _there(path)]


def delete_old_engine(environ=None):
    """Remove `old_engine_files()` and the folders that are empty then; the bytes freed. Stops at
    the first file that cannot be removed (OSError)."""
    folders, paths = _old_engine_folders(environ), old_engine_files(environ)
    freed = size_of(paths)
    simulate.fire('model-delete')
    for path in paths:
        os.remove(path)
    for folder in folders + sorted({os.path.dirname(folder) for folder in folders}):
        try:
            os.rmdir(folder)            # only an empty folder
        except OSError:
            pass
    print(f'models: deleted the faster-whisper models ({len(paths)} file(s), {freed} bytes)')
    return freed


# -- what a broken download left (#309) --------------------------------------------------------

def _part_finals(spec, environ):
    """The files that a download of the row `spec` would have become, here or not."""
    return [os.path.join(folder, name) for folder in models.model_dirs(environ)
            for name in models.asset_names(spec)]


def parts_of(spec, environ=None):
    """The files that an unfinished download of `spec` left, after an error or the end of the
    program (#274)."""
    found = [final + suffix for final in _part_finals(spec, environ)
             for suffix in resumable.SUFFIXES if suffix != resumable.LOCK_SUFFIX]
    return [path for path in found if _there(path)]


def delete_parts(spec, environ=None):
    """Remove `parts_of(spec)` and return the bytes freed. OSError when something is still there:
    a program holds it, or the download runs."""
    size = size_of(parts_of(spec, environ))
    simulate.fire('model-delete')
    for final in _part_finals(spec, environ):
        resumable.discard(final)
    left = parts_of(spec, environ)
    if left:
        raise PermissionError(errno.EACCES, 'in use', os.path.basename(left[0]))
    print(f'models: deleted what was left of a download of {spec.key} ({size} bytes)')
    return size


# -- what may not be deleted -----------------------------------------------------------------

def _profile_names():
    """{profile name: its model_options} of every profile that can be read."""
    from whisperwriter import utils
    import yaml
    found = {}
    for directory in utils.profile_dirs():
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for filename in names:
            name, ext = os.path.splitext(filename)
            if ext != '.yaml' or name in found:     # the first directory wins (profile_path)
                continue
            try:
                with open(os.path.join(directory, filename), encoding='utf-8') as handle:
                    options = yaml.safe_load(handle)['model_options']
            except (OSError, UnicodeDecodeError, yaml.YAMLError, KeyError, TypeError):
                continue
            if isinstance(options, dict):
                found[name] = options
    return found


def _section(options, key):
    value = options.get(key)
    return value if isinstance(value, dict) else {}


def profile_selections(environ=None):
    """{normalised path: (PROFILE, name)} of what the profiles select."""
    found = {}
    for name, options in _profile_names().items():
        reason = (PROFILE, name)
        path = _section(options, 'whispercpp').get('model_path')
        if isinstance(path, str) and path:
            found.setdefault(_norm(app_paths.resolve_install_path(path)), reason)
    return found


def in_use(model_options, preview_on, engine=None, environ=None):
    """{normalised path: IN_USE or PREVIEW} of what the saved settings
    `model_options` and the running `engine` (None: none, or still being built) hold."""
    from whisperwriter import whispercpp_preview
    options = model_options or {}
    section = _section(options, 'whispercpp')
    found = {}

    def hold(path, reason=IN_USE):
        if path:
            found[_norm(path)] = reason

    selected = models.resolve_model(section.get('model_path'), environ).path
    hold(selected)
    facts = whispercpp_preview.engine_facts(engine)
    if facts is not None:
        for name in ('model_path', 'selected_model', 'stream_fallback'):
            hold(facts.opts.get(name))
        hold(getattr(engine, 'running_model', None))
        hold(facts.opts.get('stream_adapter'), PREVIEW)
    elif preview_on and selected:
        # no engine to ask: what the next one would be started with
        plan = whispercpp_preview.plan(
            selected, section.get('stream_precision') or whispercpp_preview.DEFAULT_PRECISION,
            section.get('device') != 'cpu', environ,
            language=_section(options, 'common').get('language'))
        if plan.adapter:
            hold(plan.model)
            hold(plan.fallback)
            hold(plan.adapter, PREVIEW)
    return found


def why_not(spec, held, environ=None):
    """Why the row of `spec` may not be deleted: IN_USE, PREVIEW, (PROFILE, name) or None.
    `held` is `in_use()` and `profile_selections()` merged."""
    return next((held[_norm(p)] for p in files_of(spec, environ) if _norm(p) in held), None)
