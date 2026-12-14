# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Install the server setup skill straight into Claude Code's skills folder (#112): the same files
and the same version stamp as the zip of skill_export.py, written to
`<Claude Code config folder>/skills/whisper-server-setup/`.

- The config folder is `$CLAUDE_CONFIG_DIR` when that is set and not empty, else `~/.claude`
  (the user's profile folder on Windows).
- A folder of that name that already exists is replaced, never merged: the new files are written
  to a hidden sibling folder first; only when all of them are there is the old folder renamed to
  `whisper-server-setup.bak`, the new one renamed into place and the `.bak` removed. A failure at
  any step leaves the old folder as it was (a failed second rename puts it back). The `.bak` is
  not a hidden name on purpose: it only exists for the instant between two renames, and a
  leftover one (a crash in that instant) is told to the caller as `leftover` because Claude Code
  would read its SKILL.md as a second skill.

Nothing here imports Qt; the button that calls it is ui/setting_actions.py.
"""
import os
import shutil
from typing import NamedTuple, Optional

from whisperwriter import simulate, skill_export

ENV_VAR = 'CLAUDE_CONFIG_DIR'


class Installed(NamedTuple):
    path: str                       # the skill's folder
    replaced: bool                  # an earlier folder was there and has been replaced
    leftover: Optional[str] = None  # a backup folder that could not be removed, or None


def config_dir(environ=None):
    """Claude Code's config folder: $CLAUDE_CONFIG_DIR if it is set, else ~/.claude."""
    environ = os.environ if environ is None else environ
    configured = (environ.get(ENV_VAR) or '').strip()
    return os.path.expanduser(configured) if configured else os.path.join(os.path.expanduser('~'), '.claude')


def skills_dir(environ=None):
    return os.path.join(config_dir(environ), 'skills')


def target(environ=None):
    """Where the skill goes: `<config folder>/skills/whisper-server-setup`."""
    return os.path.join(skills_dir(environ), skill_export.SKILL_NAME)


def exists(environ=None):
    return os.path.lexists(target(environ))


def _remove(path):
    """Remove a folder, a file or a link; what a failed install leaves is only ever ours."""
    if os.path.islink(path) or os.path.isfile(path):
        os.remove(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _write_tree(folder, version, root):
    os.mkdir(folder)
    for name, data, mode in skill_export.skill_contents(version, root):
        path = os.path.join(folder, *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        os.chmod(path, mode)            # a no-op for the execute bit on Windows


def install(version, dest=None, root=None):
    """Write the skill (SKILL.md stamped with `version`, None: unchanged) to `dest` (default:
    target()), replacing a folder that is there. Raises OSError (or ValueError for a SKILL.md
    without its version line) and leaves the old folder, if any, untouched; returns Installed."""
    dest = dest or target()
    parent = os.path.dirname(dest)
    name = os.path.basename(dest)
    fresh = os.path.join(parent, f'.{name}.new-{os.getpid()}')
    backup = f'{dest}.bak'
    os.makedirs(parent, exist_ok=True)
    try:
        _remove(fresh)                  # the leftover of an earlier crash of this very process id
        simulate.fire('export')         # #69: `--simulate-error export`, as a zip write
        _write_tree(fresh, version, root)
        replaced = os.path.lexists(dest)
        if replaced:
            _remove(backup)             # an old leftover would make the rename below fail
            os.rename(dest, backup)
            try:
                os.rename(fresh, dest)
            except BaseException:
                os.rename(backup, dest)
                raise
        else:
            os.rename(fresh, dest)
    except BaseException:
        try:
            _remove(fresh)
        except OSError:
            pass
        raise
    leftover = None
    if replaced:
        try:
            _remove(backup)
        except OSError:
            leftover = backup
    return Installed(dest, replaced, leftover)
