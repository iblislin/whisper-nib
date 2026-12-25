# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Deleting a downloaded model or preview adapter (#232). `delete` is the one way the program
removes one.

What may be removed is named, never matched: the file names a catalogue row has had
(models.asset_names) directly in a models directory, and for a CT2 row the files of CT2_FILES in
`<models directory>/ct2/<key>`. A copy kept elsewhere (the install folder of a portable package,
a path the user typed) is not looked at. A symbolic link in a models directory is removed, not
what it points to, and a linked CT2 folder is left alone.

`why_not` says why a row may not be deleted now: the program is using its file, or a profile
selects it.
"""
import errno
import os
import stat

from whisperwriter import app_paths
from whisperwriter import ct2_models
from whisperwriter import models
from whisperwriter import resumable
from whisperwriter import simulate

# every file a CT2 model folder of ours holds (ct2_catalogue.json's, and our releases');
# model.bin first: when it cannot be removed (a program holds it), nothing else is
CT2_FILES = ('model.bin', 'config.json', 'preprocessor_config.json', 'tokenizer.json',
             'vocabulary.json', 'vocabulary.txt')

IN_USE = 'in_use'           # the model the program runs, or would on its next start
PREVIEW = 'preview'         # the adapter the live preview uses
PROFILE = 'profile'         # a profile selects it; the reason is (PROFILE, its name)


def _is_ct2(spec):
    return isinstance(spec, ct2_models.Ct2Spec)


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def _there(path):
    """A file, or a link (whatever it points to); never a folder."""
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode)


def _ct2_folders(spec, environ):
    folders = [os.path.join(d, ct2_models.SUBDIR, spec.key) for d in models.model_dirs(environ)]
    return [f for f in folders if os.path.isdir(f) and not os.path.islink(f)]


def files_of(spec, environ=None):
    """The files `delete(spec)` would remove, in the order it would."""
    if _is_ct2(spec):
        found = [os.path.join(folder, name) for folder in _ct2_folders(spec, environ)
                 for name in CT2_FILES]
    else:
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
    """Remove `files_of(spec)` and return the bytes freed. A CT2 folder goes too once it is
    empty; a file of the user's in it stays, and so does the folder. What is kept of an
    interrupted download of the row goes with it (#274). Stops at the first file that cannot be
    removed (OSError: on Windows, a file another program holds open)."""
    paths = files_of(spec, environ)
    freed = size_of(paths)
    simulate.fire('model-delete')
    for path in paths:
        os.remove(path)
    if _is_ct2(spec):
        for folder in _ct2_folders(spec, environ):
            try:
                os.rmdir(folder)        # only an empty folder
            except OSError:
                pass
    else:
        freed += sum(resumable.discard(os.path.join(folder, name))
                     for folder in models.model_dirs(environ) for name in models.asset_names(spec))
    print(f'models: deleted {spec.key} ({len(paths)} file(s), {freed} bytes)')
    return freed


# -- what a broken download left (#309) --------------------------------------------------------

def _part_folders(spec, environ):
    """The folders that a CT2 download was being put together in (`<key>.part`); a link is not one."""
    folders = [os.path.join(d, ct2_models.SUBDIR, spec.key + models.PART_SUFFIX)
               for d in models.model_dirs(environ)]
    return [f for f in folders if os.path.isdir(f) and not os.path.islink(f)]


def _part_finals(spec, environ):
    """The files that a download of the row `spec` would have become, here or not."""
    return [os.path.join(folder, name) for folder in models.model_dirs(environ)
            for name in models.asset_names(spec)]


def parts_of(spec, environ=None):
    """The files that an unfinished download of `spec` left. One of the whisper.cpp files stays after
    an error or the end of the program (#274), a CT2 folder only after a crash."""
    if _is_ct2(spec):
        found = [os.path.join(folder, name + suffix) for folder in _part_folders(spec, environ)
                 for name in CT2_FILES for suffix in ('', models.PART_SUFFIX)]
    else:
        found = [final + suffix for final in _part_finals(spec, environ)
                 for suffix in resumable.SUFFIXES if suffix != resumable.LOCK_SUFFIX]
    return [path for path in found if _there(path)]


def delete_parts(spec, environ=None):
    """Remove `parts_of(spec)` and return the bytes freed. OSError when something is still there:
    a program holds it, or the download runs."""
    size = size_of(parts_of(spec, environ))
    simulate.fire('model-delete')
    if _is_ct2(spec):
        for path in parts_of(spec, environ):
            os.remove(path)
        for folder in _part_folders(spec, environ):
            try:
                os.rmdir(folder)        # only an empty folder
            except OSError:
                pass
    else:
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
    """{normalised path or CT2 key: (PROFILE, name)} of what the profiles select."""
    found = {}
    for name, options in _profile_names().items():
        reason = (PROFILE, name)
        path = _section(options, 'whispercpp').get('model_path')
        if isinstance(path, str) and path:
            found.setdefault(_norm(app_paths.resolve_install_path(path)), reason)
        local = _section(options, 'local')
        folder, size = local.get('model_path'), local.get('model')
        key = ct2_models.in_use_key(folder if isinstance(folder, str) else None,
                                    size if isinstance(size, str) else None, environ)
        if key:
            found.setdefault(key, reason)
    return found


def in_use(model_options, preview_on, engine=None, environ=None):
    """{normalised path or CT2 key: IN_USE or PREVIEW} of what the saved settings
    `model_options` and the running `engine` (None: none, or still being built) hold."""
    from whisperwriter import whispercpp_preview
    options = model_options or {}
    local, section = _section(options, 'local'), _section(options, 'whispercpp')
    found = {}

    def hold(path, reason=IN_USE):
        if path:
            found[_norm(path)] = reason

    selected = models.resolve_model(section.get('model_path'), environ).path
    hold(selected)
    key = ct2_models.in_use_key(local.get('model_path'), local.get('model'), environ)
    if key:
        found[key] = IN_USE
    facts = whispercpp_preview.engine_facts(engine)
    if facts is not None:
        for name in ('model_path', 'selected_model', 'stream_fallback'):
            hold(facts.opts.get(name))
        hold(getattr(engine, 'running_model', None))
        hold(facts.opts.get('stream_adapter'), PREVIEW)
    elif preview_on and selected and local.get('backend') == 'whispercpp':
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
    if _is_ct2(spec):
        return held.get(spec.key)
    return next((held[_norm(p)] for p in files_of(spec, environ) if _norm(p) in held), None)
