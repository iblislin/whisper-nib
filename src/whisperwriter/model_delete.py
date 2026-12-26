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

`why_not` says why a row may not be deleted now: the program is using its file, or would after a
change of the profile (#397).
"""
import collections
import errno
import functools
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
STANDBY = 'standby'         # the file the live preview goes on with when it cannot start (#464)
PROFILE = 'profile'         # a profile selects it; the reason is (PROFILE, its name)
PROFILE_PREVIEW = 'profile_preview'     # the live preview needs it with a profile: (PROFILE_PREVIEW, its name)
BELOW_PROFILE = 'below_profile'         # the settings need it when the active profile is gone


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

def _profiles():
    """{profile name: its settings, as ConfigManager.apply_profile lays them over} of every profile that
    can be read."""
    from whisperwriter import config_upgrade, utils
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
                    options = yaml.safe_load(handle)
            except (OSError, UnicodeDecodeError, yaml.YAMLError):
                continue
            if isinstance(options, dict):
                try:
                    config_upgrade.upgrade(config_upgrade.without_engine(options))
                except (AttributeError, KeyError, TypeError, ValueError):
                    pass            # not one that can be applied; what it names stays all the same
                found[name] = options
    return found


def _section(options, key):
    value = options.get(key)
    return value if isinstance(value, dict) else {}


# The settings without the active profile: whether there is one, their model_options and misc sections.
Below = collections.namedtuple('Below', 'covered model_options misc')


def below_profile():
    """The Below of the saved settings. For the GUI thread, which changes them."""
    from whisperwriter.utils import ConfigManager
    try:
        name, settings = ConfigManager.below_profile()
    except RuntimeError:            # no configuration (a list built on its own)
        return Below(False, {}, {})
    return Below(bool(name), _section(settings, 'model_options'), _section(settings, 'misc'))


def _over(below, above):
    """The section `above` of a profile laid over `below`."""
    merged = dict(below)
    for key, value in above.items():
        merged[key] = _over(merged[key], value) if (
            isinstance(value, dict) and isinstance(merged.get(key), dict)) else value
    return merged


def _preview_plan(options, selected, environ):
    """What the live preview would start with for the model file `selected`, or None."""
    from whisperwriter import whispercpp_preview
    section = _section(options, 'whispercpp')
    plan = whispercpp_preview.plan(
        selected, section.get('stream_precision') or whispercpp_preview.DEFAULT_PRECISION,
        section.get('device') != 'cpu', environ, language=_section(options, 'common').get('language'))
    return plan if plan.adapter else None


def profile_selections(environ=None, below=None):
    """{normalised path: reason} of what the program would use after a change of the profile:
    (PROFILE, name), (PROFILE_PREVIEW, name), and BELOW_PROFILE for the settings that the active one
    covers (#397). `below` is `below_profile()`; without it the settings are read here, on the GUI thread."""
    below = below or below_profile()
    found = {}

    def hold(path, reason):
        if path:
            found.setdefault(_norm(path), reason)

    @functools.lru_cache(maxsize=1)
    def model_below():      # (it can search every folder, and the model list asks on the GUI thread)
        return models.resolve_model(_section(below.model_options, 'whispercpp').get('model_path'), environ).path

    def hold_preview(options, misc, selected, reason):
        if misc.get('whisper_stream_preview') is not True:
            return
        selected = selected or model_below()
        plan = _preview_plan(options, selected, environ) if selected else None
        if plan is not None:
            for path in (plan.adapter, plan.model, plan.fallback):
                hold(path, reason)

    profiles, own = _profiles(), {}
    for name, settings in profiles.items():
        path = _section(_section(settings, 'model_options'), 'whispercpp').get('model_path')
        if isinstance(path, str) and path:
            own[name] = app_paths.resolve_install_path(path)
            hold(own[name], (PROFILE, name))
    if below.covered:
        hold(model_below(), BELOW_PROFILE)
        hold_preview(below.model_options, below.misc, None, BELOW_PROFILE)
    for name, settings in profiles.items():
        hold_preview(_over(below.model_options, _section(settings, 'model_options')),
                     _over(below.misc, _section(settings, 'misc')), own.get(name), (PROFILE_PREVIEW, name))
    return found


def in_use(model_options, preview_on, engine=None, environ=None):
    """{normalised path: IN_USE, PREVIEW or STANDBY} of what the saved settings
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
        running = getattr(engine, 'running_model', None)
        hold(facts.opts.get('selected_model'))
        # a stand-in (#308) that was given up is loaded no more (#464)
        if not facts.opts.get('stream_earlier') or running in (None, facts.opts.get('model_path')):
            hold(facts.opts.get('model_path'))
        hold(running)
        hold(facts.opts.get('stream_adapter'), PREVIEW)
        standby = facts.opts.get('stream_fallback')
        if standby:
            found.setdefault(_norm(standby), STANDBY)
    elif preview_on and selected:
        # no engine to ask: what the next one would be started with
        plan = _preview_plan(options, selected, environ)
        if plan is not None:
            hold(plan.model)
            hold(plan.adapter, PREVIEW)
            if plan.fallback:
                found.setdefault(_norm(plan.fallback), STANDBY)
    return found


def why_not(spec, held, environ=None, paths=None):
    """Why the row of `spec` may not be deleted (one of the reasons above), or None.
    `held` is `in_use()` and `profile_selections()` merged. `paths`: the files asked about
    instead of `files_of` (#427: with a copy in the package, which is never deleted)."""
    paths = files_of(spec, environ) if paths is None else paths
    return next((held[_norm(p)] for p in paths if _norm(p) in held), None)
