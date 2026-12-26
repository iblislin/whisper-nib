# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Install the server setup skill straight into Claude Code's skills folder (#112), and look after it
afterwards (#128): the same files and the same version stamp as the zip of skill_export.py,
written to `<Claude Code config folder>/skills/whisper-server-setup/`, with a manifest that lets
the app tell later which version is there and whether anyone edited it.

The personal model training skill (#68) is installed, inspected and removed the same way, into
`skills/whisper-personal-training/`: `target`, `inspect`, `install` and `remove` take `skill=` (a
`skill_export.Skill`, default the server one), and what follows holds for each skill alone.

- The config folder is `$CLAUDE_CONFIG_DIR` when that is set and not empty, else `~/.claude`
  (the user's profile folder on Windows).
- **The manifest** `.whispernib-skill.json` sits in the skill's folder: `format` (1), `version`
  (the stamp, or null for a build that has none) and `files` (sha256 of every file as written). A
  dot-file that SKILL.md never names, so Claude Code does not read it as part of the skill; the
  zip of skill_export.py does not hold it. A manifest of a later `format`, or one that is not
  readable, counts as no manifest.
- **inspect()** says what is there: not installed, up to date, older, newer than this app, or
  unknown (no usable manifest: installed by 0.3.1-rc.1 / rc.2, or by hand), and whether the files
  were edited (which were changed, removed or added). Versions are ordered with the updater's own
  semver rule (0.3.1-rc.2 < 0.3.1-rc.10 < 0.3.1); the same version, or a build without one, is
  decided by the content. `.DS_Store`, `Thumbs.db`, `desktop.ini`, `__pycache__` and `*.pyc` are
  what the OS or Claude Code drop in, never an edit.
- **install()** replaces a folder that is there, never merges: the new files are written to a
  hidden sibling folder first; only when all of them are there is the old folder moved aside, the
  new one renamed into place and the old one dealt with. An old folder that was edited, or that
  has no usable manifest, is not deleted but KEPT as a backup outside the `skills` folder (inside
  it, Claude Code would load the backup as a second skill): `<config folder>/
  whispernib-skill-backups/whisper-server-setup-<YYYYMMDD-HHMMSS>`, a numbered name when that one
  exists, so an earlier backup is never overwritten. An unedited old folder is removed, as before:
  it is parked as `whisper-server-setup.bak` for the instant between two renames, and a leftover
  one is told to the caller (`leftover`, Claude Code would read its SKILL.md as a second skill).
  A failure at any step leaves the old folder as it was (a failed second rename puts it back).
- **remove()** deletes an unedited folder (it is first moved out of `skills`, then deleted: if the
  deleting fails half way, what is left is outside `skills` and told as `leftover`); an edited
  one, one with extra files and one with no usable manifest are moved to the backup place instead.
- **A link** (a symlink, or a Windows junction: a developer's checkout) is never followed:
  remove() removes the link only, install() replaces the link and writes into the folder that
  takes its place, never into the link's target, and inspect() does not read the target's tree.
  Windows junctions are told by `is_link`, which tests can replace.

Both actions look at the folder at the moment they act, not at what a page showed earlier. Nothing
outside `skills/whisper-server-setup` (and its hidden staging siblings) and the backup place is
touched. Nothing here imports Qt (the updater's version rule is imported at its first use).

The button that calls it is ui/setting_actions.py.
"""
import datetime
import hashlib
import json
import os
import shutil
from typing import NamedTuple, Optional, Tuple

from whisperwriter import simulate, skill_export

ENV_VAR = 'CLAUDE_CONFIG_DIR'
MANIFEST_NAME = '.whispernib-skill.json'
MANIFEST_FORMAT = 1
MANIFEST_LIMIT = 1 << 20                # bytes read of a manifest; a longer one is not ours
BACKUP_DIR = 'whispernib-skill-backups'

# the states of inspect()
NOT_INSTALLED = 'not-installed'
CURRENT = 'current'                     # the version and the content of this app
OLDER = 'older'                         # an update is offered (also: same version, other content)
NEWER = 'newer'                         # newer than this app: installing is a downgrade
UNKNOWN = 'unknown'                     # no usable manifest

# why a manifest is not used (Inspection.manifest)
MANIFEST_OK = 'ok'
MANIFEST_MISSING = 'missing'
MANIFEST_UNREADABLE = 'unreadable'
MANIFEST_NEWER_FORMAT = 'newer-format'

# what remove() did (Removed.action)
DELETED = 'deleted'
MOVED = 'moved'
UNLINKED = 'unlinked'
ABSENT = 'absent'

_IGNORED_FILES = frozenset({'.DS_Store', 'Thumbs.db', 'desktop.ini'})
_IGNORED_DIRS = frozenset({'__pycache__'})
_LINKED = 'link'                        # in the scan: a link or something that is not a file
_UNREADABLE = 'unreadable'              # in the scan: a file that could not be read


class Installed(NamedTuple):
    path: str                       # the skill's folder
    replaced: bool                  # an earlier folder was there and has been replaced
    leftover: Optional[str] = None  # a backup folder that could not be removed, or None
    backup: Optional[str] = None    # where the earlier folder was kept (edited / unknown), or None


class Removed(NamedTuple):
    path: str                       # the skill's folder
    action: str                     # DELETED, MOVED, UNLINKED or ABSENT (nothing was there)
    backup: Optional[str] = None    # where the folder went (MOVED), or None
    link_target: Optional[str] = None   # what the removed link pointed at (UNLINKED)
    leftover: Optional[str] = None  # a part of the deleted folder that could not be deleted


class Inspection(NamedTuple):
    state: str                              # NOT_INSTALLED, CURRENT, OLDER, NEWER or UNKNOWN
    path: str
    installed_version: Optional[str] = None  # the manifest's, else SKILL.md's, else None
    app_version: Optional[str] = None
    same_version: bool = False              # OLDER only: the version is the same, the content not
    edited: bool = False                    # something differs from the manifest (UNKNOWN: always)
    changed: Tuple[str, ...] = ()
    removed: Tuple[str, ...] = ()
    added: Tuple[str, ...] = ()
    manifest: Optional[str] = None          # MANIFEST_*; None when nothing is installed
    link: bool = False                      # the folder is a symlink or a junction
    link_target: Optional[str] = None

    @property
    def installed(self):
        return self.state != NOT_INSTALLED

    def touched(self):
        """Every file that differs from the manifest, as sorted names."""
        return tuple(sorted(self.changed + self.removed + self.added))


def config_dir(environ=None):
    """Claude Code's config folder: $CLAUDE_CONFIG_DIR if it is set, else ~/.claude."""
    environ = os.environ if environ is None else environ
    configured = (environ.get(ENV_VAR) or '').strip()
    return os.path.expanduser(configured) if configured else os.path.join(os.path.expanduser('~'), '.claude')


def skills_dir(environ=None):
    return os.path.join(config_dir(environ), 'skills')


def target(environ=None, skill=skill_export.SERVER):
    """Where the skill goes: `<config folder>/skills/<skill name>` (`whisper-server-setup`,
    `whisper-personal-training`)."""
    return os.path.join(skills_dir(environ), skill.name)


def backups_dir(dest=None):
    """The folder the old copies are kept in, beside `skills` (not inside it): `<config folder>/
    whispernib-skill-backups`."""
    dest = dest or target()
    return os.path.join(os.path.dirname(os.path.dirname(dest)), BACKUP_DIR)


def exists(environ=None, skill=skill_export.SERVER):
    return os.path.lexists(target(environ, skill))


def is_link(path):
    """Whether `path` is a symlink or a Windows junction: something that stands for another
    folder. Replace this function to pretend one (a junction cannot be made on Linux)."""
    if os.path.islink(path):
        return True
    junction = getattr(os.path, 'isjunction', None)     # Python 3.12 and later
    return bool(junction and junction(path))


def _remove_link(path):
    """Remove the link and nothing it points at. `os.unlink` does that for a symlink, and on
    Windows (Python 3.8 and later) for a directory symlink and a junction too; the `rmdir` is the
    fall-back for a platform that wants it, and never removes a folder that holds something."""
    try:
        os.unlink(path)
    except OSError:
        if os.path.islink(path) or not os.path.isdir(path):
            raise                       # a symlink that will not go: say why, never go on
        os.rmdir(path)                  # a junction: the removal of an EMPTY directory entry


def _remove(path):
    """Remove a folder, a file or a link; what a failed install leaves is only ever ours. A link
    is removed alone, whatever it points at."""
    if is_link(path):
        _remove_link(path)
    elif os.path.isfile(path):
        os.remove(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


# -- the manifest ---------------------------------------------------------------------------

def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for block in iter(lambda: f.read(1 << 16), b''):
                digest.update(block)
    except OSError:
        return _UNREADABLE
    return digest.hexdigest()


def _manifest_bytes(version, hashes):
    data = {'format': MANIFEST_FORMAT, 'version': version, 'files': dict(sorted(hashes.items()))}
    return (json.dumps(data, indent=2, ensure_ascii=False) + '\n').encode('utf-8')


def _safe_name(name):
    return (isinstance(name, str) and bool(name) and not name.startswith('/') and '\\' not in name
            and all(part not in ('', '.', '..') for part in name.split('/')))


def _is_digest(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in '0123456789abcdef' for c in value))


def _load_manifest(dest):
    """(manifest, MANIFEST_OK) with `version` and `files`, or (None, why it is not used)."""
    path = os.path.join(dest, MANIFEST_NAME)
    if not os.path.lexists(path):
        return None, MANIFEST_MISSING
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return None, MANIFEST_UNREADABLE
        with open(path, 'rb') as f:
            raw = f.read(MANIFEST_LIMIT + 1)
        if len(raw) > MANIFEST_LIMIT:
            return None, MANIFEST_UNREADABLE
        data = json.loads(raw.decode('utf-8'))
    except (OSError, ValueError):       # a UnicodeDecodeError and a JSONDecodeError are ValueErrors
        return None, MANIFEST_UNREADABLE
    if not isinstance(data, dict):
        return None, MANIFEST_UNREADABLE
    number = data.get('format')
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        return None, MANIFEST_UNREADABLE
    if number > MANIFEST_FORMAT:
        return None, MANIFEST_NEWER_FORMAT      # written by a later program: do not guess at it
    version, files = data.get('version'), data.get('files')
    if not (version is None or isinstance(version, str)) or not isinstance(files, dict):
        return None, MANIFEST_UNREADABLE
    if not all(_safe_name(name) and _is_digest(digest) for name, digest in files.items()):
        return None, MANIFEST_UNREADABLE
    return {'version': version, 'files': files}, MANIFEST_OK


def _scan(root):
    """{'/'-path: sha256} of every file under `root`, the OS's droppings left out. A link or a
    file that is not a regular one is listed as such (and so is an edit); a link is never followed."""
    found = {}

    def walk(folder, prefix):
        with os.scandir(folder) as entries:
            entries = sorted(entries, key=lambda e: e.name)
        for entry in entries:
            name = prefix + entry.name
            if entry.is_symlink() or is_link(entry.path):
                found[name] = _LINKED
            elif entry.is_dir(follow_symlinks=False):
                if entry.name not in _IGNORED_DIRS:
                    walk(entry.path, name + '/')
            elif entry.is_file(follow_symlinks=False):
                if entry.name in _IGNORED_FILES or entry.name.endswith('.pyc'):
                    continue
                if not prefix and entry.name == MANIFEST_NAME:
                    continue
                found[name] = _sha256_file(entry.path)
            else:
                found[name] = _LINKED
    walk(root, '')
    return found


def _read_installed_version(dest):
    """The version SKILL.md of the installed folder is stamped with, or None (not readable, not
    stamped). Reads 64 KiB at most."""
    try:
        with open(os.path.join(dest, 'SKILL.md'), 'rb') as f:
            text = f.read(1 << 16).decode('utf-8')
    except (OSError, ValueError):
        return None
    return skill_export.stamped_version(text)


def compare_versions(left, right):
    """-1, 0 or 1 as release `left` is older than, the same as or newer than `right`
    (0.3.1-rc.2 < 0.3.1-rc.10 < 0.3.1); None when either is not a release. It is the updater's
    own ordering."""
    from whisperwriter import updater       # imported here: it brings the i18n module (Qt) along
    a, b = updater.parse_version(left), updater.parse_version(right)
    if a is None or b is None:
        return None
    a, b = updater.version_key(a), updater.version_key(b)
    return (a > b) - (a < b)


def _app_hashes(version, root, skill=skill_export.SERVER):
    return {name: _sha256(data)
            for name, data, _mode in skill_export.skill_contents(
                version, root, **skill_export.skill_kw(skill))}


class _Audit(NamedTuple):
    manifest: Optional[dict]
    problem: str
    changed: Tuple[str, ...] = ()
    removed: Tuple[str, ...] = ()
    added: Tuple[str, ...] = ()

    @property
    def edited(self):
        return bool(self.changed or self.removed or self.added)

    @property
    def clean(self):
        """Proved unedited: a usable manifest and every file as it lists it."""
        return self.manifest is not None and not self.edited


def _audit(dest):
    """What a real folder (not a link) holds against its manifest."""
    manifest, problem = _load_manifest(dest)
    if manifest is None:
        return _Audit(None, problem)
    disk = _scan(dest)
    listed = manifest['files']
    changed = tuple(sorted(n for n in listed if n in disk and disk[n] != listed[n]))
    removed = tuple(sorted(n for n in listed if n not in disk))
    added = tuple(sorted(n for n in disk if n not in listed))
    return _Audit(manifest, MANIFEST_OK, changed, removed, added)


def _link_target(path):
    try:
        return os.path.realpath(path)
    except OSError:
        return None


def inspect(app_version, dest=None, root=None, compare_content=True, skill=skill_export.SERVER):
    """What is installed at `dest` (default: target() of `skill`) set against this app's `skill`
    (`root`, default: its own) stamped with `app_version` (None: a build without a version). Reads the
    folder's files, so it belongs on a worker thread when a page asks. A ValueError or an OSError
    from reading the app's own skill is raised.

    `compare_content=False` does not read the app's own skill: for a caller that wants only what
    the folder holds (the removal, which must work even when this installation's skill is
    damaged). A copy of the app's version, or of a build without one, is then called CURRENT
    without looking at its content."""
    dest = dest or target(skill=skill)
    if not os.path.lexists(dest):
        return Inspection(NOT_INSTALLED, dest, app_version=app_version)
    if is_link(dest) or not os.path.isdir(dest):
        link = is_link(dest)
        return Inspection(UNKNOWN, dest, _read_installed_version(dest) if link else None,
                          app_version, edited=True, manifest=MANIFEST_MISSING, link=link,
                          link_target=_link_target(dest) if link else None)
    audit = _audit(dest)
    if audit.manifest is None:
        return Inspection(UNKNOWN, dest, _read_installed_version(dest), app_version, edited=True,
                          manifest=audit.problem)
    installed = audit.manifest['version']
    order = compare_versions(installed, app_version)
    same_version = False
    if order is None or order == 0:     # the version cannot say: the content does
        if not compare_content or audit.manifest['files'] == _app_hashes(app_version, root, skill):
            state = CURRENT
        else:
            state, same_version = OLDER, order == 0
    else:
        state = OLDER if order < 0 else NEWER
    return Inspection(state, dest, installed, app_version, same_version, audit.edited, audit.changed,
                      audit.removed, audit.added, MANIFEST_OK)


# -- the backup place ---------------------------------------------------------------------

def _backup_path(dest, now=None):
    """A folder name in the backup place that does not exist yet, named after the skill and the
    time: `whisper-server-setup-20261216-153012`, then `-2`, `-3`. Nothing is created."""
    stamp = (now or datetime.datetime.now()).strftime('%Y%m%d-%H%M%S')
    base = os.path.join(backups_dir(dest), f'{os.path.basename(dest)}-{stamp}')
    path, number = base, 1
    while os.path.lexists(path):
        number += 1
        path = f'{base}-{number}'
    return path


def _make_backups_dir(dest):
    """Make the backup place; True when this call made it (so a failure may take it away again)."""
    folder = backups_dir(dest)
    made = not os.path.lexists(folder)
    os.makedirs(folder, exist_ok=True)
    return made


def _drop_if_empty(folder):
    try:
        os.rmdir(folder)
    except OSError:
        pass


def _move_aside(dest, now=None):
    """Move the folder `dest` into the backup place; the path it is at now. A failure leaves it
    where it was (and the backup place as it was found)."""
    made = _make_backups_dir(dest)
    held = _backup_path(dest, now)
    try:
        os.rename(dest, held)
    except BaseException:
        if made:
            _drop_if_empty(backups_dir(dest))
        raise
    return held


# -- install ----------------------------------------------------------------------------------

def _write_tree(folder, version, root, skill=skill_export.SERVER):
    os.mkdir(folder)
    hashes = {}
    for name, data, mode in skill_export.skill_contents(version, root,
                                                        **skill_export.skill_kw(skill)):
        path = os.path.join(folder, *name.split('/'))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
        os.chmod(path, mode)            # a no-op for the execute bit on Windows
        hashes[name] = _sha256(data)
    with open(os.path.join(folder, MANIFEST_NAME), 'wb') as f:
        f.write(_manifest_bytes(version, hashes))


def _proved_unedited(dest):
    """Whether the real folder `dest` has a usable manifest and every file as it lists them. A
    folder that cannot be read through is not proved."""
    if not os.path.isdir(dest):
        return False
    try:
        return _audit(dest).clean
    except OSError:
        return False


def _must_keep(dest):
    """Whether the old folder has to be kept rather than deleted: it is not proved unedited. A
    link is not (what it points at is not ours to keep or to delete)."""
    return not is_link(dest) and not _proved_unedited(dest)


def install(version, dest=None, root=None, now=None, skill=skill_export.SERVER):
    """Write `skill` (SKILL.md stamped with `version`, None: unchanged, and the manifest) to
    `dest` (default: target() of `skill`), replacing a folder that is there. The old folder is looked at now:
    an edited one, or one without a usable manifest, is kept in the backup place (`backup` of the
    result), a link is replaced and its target left alone, an unedited one is deleted. Raises
    OSError (or ValueError for a SKILL.md without its version line, or a skill folder without
    files) and leaves the old folder, if any, untouched; returns Installed."""
    dest = dest or target(skill=skill)
    parent = os.path.dirname(dest)
    name = os.path.basename(dest)
    fresh = os.path.join(parent, f'.{name}.new-{os.getpid()}')
    os.makedirs(parent, exist_ok=True)
    held = backup = None
    made_backups = False
    try:
        _remove(fresh)                  # the leftover of an earlier crash of this very process id
        simulate.fire('export')         # #69: `--simulate-error export`, as a zip write
        _write_tree(fresh, version, root, skill)
        replaced = os.path.lexists(dest)
        if replaced:
            parked = f'{dest}.bak'
            _remove(parked)             # the leftover of a crash: it would make a rename below
            # fail, and Claude Code would read its SKILL.md as a second skill
            if _must_keep(dest):
                made_backups = _make_backups_dir(dest)
                held = backup = _backup_path(dest, now)
            else:
                held = parked
            os.rename(dest, held)
            try:
                os.rename(fresh, dest)
            except BaseException:
                os.rename(held, dest)
                raise
        else:
            os.rename(fresh, dest)
    except BaseException:
        try:
            _remove(fresh)
        except OSError:
            pass
        if made_backups:
            _drop_if_empty(backups_dir(dest))
        raise
    leftover = None
    if replaced and backup is None:
        try:
            _remove(held)
        except OSError:
            leftover = held
    return Installed(dest, replaced, leftover, backup)


# -- remove -----------------------------------------------------------------------------------

def remove(dest=None, now=None, skill=skill_export.SERVER):
    """Take `skill` out of Claude Code, looking at the folder now. A link: the link only. A
    folder proved unedited: deleted. Any other (edited, extra files, no usable manifest): moved to
    the backup place. Raises OSError and leaves the folder as it was when the first step fails;
    returns Removed."""
    dest = dest or target(skill=skill)
    simulate.fire('skill-remove')       # `--simulate-error skill-remove`: a folder that will not go
    if not os.path.lexists(dest):
        return Removed(dest, ABSENT)
    if is_link(dest):
        pointed_at = _link_target(dest)
        _remove_link(dest)
        return Removed(dest, UNLINKED, link_target=pointed_at)
    if not _proved_unedited(dest):
        return Removed(dest, MOVED, backup=_move_aside(dest, now))
    # unedited: park it outside `skills` first (an atomic rename), then delete what is parked
    made = _make_backups_dir(dest)
    parked = os.path.join(backups_dir(dest), f'.deleting-{os.path.basename(dest)}-{os.getpid()}')
    try:
        _remove(parked)                 # the leftover of an earlier crash of this very process id
        os.rename(dest, parked)
    except BaseException:
        if made:
            _drop_if_empty(backups_dir(dest))
        raise
    leftover = None
    try:
        shutil.rmtree(parked)
    except OSError:
        leftover = parked
    if made and leftover is None:
        _drop_if_empty(backups_dir(dest))
    return Removed(dest, DELETED, leftover=leftover)
