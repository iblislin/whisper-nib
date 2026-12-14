# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The server setup skill as a zip (#67): the folder `server/skill/whisper-server-setup/` of the
repository, which the Windows MSI ships as `<bundle>/server/skill/whisper-server-setup/`
(packaging/windows/whisperwriter.spec), written to one `.zip` file without any network access.

- The zip has one top folder, `whisper-server-setup/`, holding exactly the skill folder's files
  (`skill_files`): no directory entries, no bytecode.
- The shell scripts (`*.sh`) get the Unix mode 0755 in the zip's external attributes and every
  other file 0644, whatever the source files' modes are: the bundle of a Windows build has no
  executable bits to copy, and an unzip on Linux or macOS honours these ones.
- The zipped SKILL.md has `metadata.whispernib-version` set to the app's version (`stamp`), so
  the skill installs the server of the release it came with. The repository's copy is never
  changed. A build that is not a release (a source checkout between tags: `dev (abc1234)`, a
  `git describe` with a distance) has no version to stamp, and the skill keeps its own.
- The file is written under a temporary name next to the destination and moved into place at the
  end, so a failure leaves nothing behind.

Nothing here imports Qt: the button that calls it is ui/setting_actions.py.
"""
import os
import re
import stat
import zipfile

from whisperwriter import app_paths, simulate

SKILL_NAME = 'whisper-server-setup'
SKILL_RELATIVE = ('server', 'skill', SKILL_NAME)
# a fixed time in every entry, so the same files and version make the same zip
ENTRY_TIME = (2026, 1, 1, 0, 0, 0)
EXECUTABLE = 0o755
PLAIN = 0o644

_RELEASE = re.compile(r'^(?:win-)?v?(\d+\.\d+\.\d+(?:-rc\.\d+)?)$')
_VERSION_LINE = re.compile(r'(?m)^(  whispernib-version:[ \t]*)"?[^"\n]*"?[ \t]*$')


def skill_dir():
    """The skill's folder: the repository's in a source run, the bundle's in the frozen app."""
    return os.path.join(app_paths.bundle_dir(), *SKILL_RELATIVE)


def skill_files(root=None):
    """The files of the skill, as sorted '/'-separated paths relative to the folder. Bytecode
    folders are not part of the skill."""
    root = root or skill_dir()
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != '__pycache__']
        for name in names:
            if name.endswith('.pyc'):
                continue
            found.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, '/'))
    return sorted(found)


def release_version(raw):
    """'0.3.0-rc.11' from 'win-v0.3.0-rc.11' (the tag), '0.3.0' from '0.3.0'; None for anything
    that is not exactly a release (dev builds, `git describe` with a distance or `-dirty`)."""
    match = _RELEASE.match(raw or '')
    return match.group(1) if match else None


def app_version():
    """The version of this app as a release spells it, or None when this is not a release."""
    try:
        from whisperwriter import app_info
        return release_version((app_info.current_build() or {}).get('version'))
    except Exception:
        return None


def default_name(version):
    return f'{SKILL_NAME}-{version or "dev"}.zip'


def stamp(skill_md, version):
    """`skill_md` with `metadata.whispernib-version` set to `version`. Only the front matter is
    looked at; a file without that line raises ValueError rather than ship unstamped."""
    if not skill_md.startswith('---\n'):
        raise ValueError('SKILL.md has no front matter')
    end = skill_md.find('\n---', 4)
    if end < 0:
        raise ValueError('SKILL.md front matter is not closed')
    head, rest = skill_md[:end], skill_md[end:]
    stamped, count = _VERSION_LINE.subn(lambda m: f'{m.group(1)}"{version}"', head)
    if count != 1:
        raise ValueError(f'SKILL.md front matter has {count} whispernib-version lines, expected 1')
    return stamped + rest


def skill_contents(version, root=None):
    """(name, bytes, unix mode) of every file of the skill, SKILL.md stamped with `version`
    (None: unchanged); the one reading of the folder that the zip and the install share."""
    root = root or skill_dir()
    for name in skill_files(root):
        with open(os.path.join(root, *name.split('/')), 'rb') as f:
            data = f.read()
        if name == 'SKILL.md' and version:
            data = stamp(data.decode('utf-8'), version).encode('utf-8')
        yield name, data, EXECUTABLE if name.endswith('.sh') else PLAIN


def _entry(name, mode):
    info = zipfile.ZipInfo(f'{SKILL_NAME}/{name}', ENTRY_TIME)
    info.create_system = 3                       # Unix: the mode below is read on extraction
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def write_zip(dest, version, root=None):
    """Write the skill to `dest` as a zip, SKILL.md stamped with `version` (None: unchanged).
    Raises OSError (or ValueError for a SKILL.md without its version line) and leaves no file
    at `dest` and no half-written one next to it. Returns `dest`."""
    partial = f'{dest}.part'
    try:
        simulate.fire('export')     # #69: `--simulate-error export` (a no-op without the switch)
        with zipfile.ZipFile(partial, 'w') as z:
            for name, data, mode in skill_contents(version, root):
                z.writestr(_entry(name, mode), data)
        os.replace(partial, dest)
    except BaseException:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise
    return dest
