# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The server setup skill as a zip (#67): the folder `server/skill/whisper-server-setup/` of the
repository, which the Windows MSI ships as `<bundle>/server/skill/whisper-server-setup/`
(packaging/windows/whisperwriter.spec), written to one `.zip` file without any network access.

The personal model training skill (#68, `tools/gpu-train/skill/whisper-personal-training/`, on the
修正 page) is packaged, zipped and installed the same way: every function that reads a skill takes
`skill=` (a `Skill`, default `SERVER`), and everything below holds for both.

- The zip has one top folder, `whisper-server-setup/`, holding exactly the skill folder's files
  (`skill_files`): no directory entries, no bytecode.
- The shell scripts (`*.sh`) get the Unix mode 0755 in the zip's external attributes and every
  other file 0644, whatever the source files' modes are: the bundle of a Windows build has no
  executable bits to copy, and an unzip on Linux or macOS honours these ones.
- Every text file (`is_text`, by suffix) is written with LF line ends, whatever the folder holds
  (#126: the Windows runner's checkout makes the skill's files CRLF and the MSI packages them so);
  any other file is written byte for byte.
- The zipped SKILL.md has `metadata.whispernib-version` set to the app's version (`stamp`), so
  the skill installs the server of the release it came with. The repository's copy is never
  changed. A build that is not a release (a source checkout between tags: `dev (abc1234)`, a
  `git describe` with a distance) has no version to stamp, and the skill keeps its own.
- A skill folder that is missing or holds no file raises ValueError (`skill_contents`), for the zip
  and the install alike: an empty zip is never written (#128).
- The file is written under a temporary name next to the destination and moved into place at the
  end, so a failure leaves nothing behind.

Nothing here imports Qt: the button that calls it is ui/setting_actions.py.
"""
import os
import re
import stat
import zipfile
from typing import NamedTuple, Tuple

from whisperwriter import app_paths, simulate



class Skill(NamedTuple):
    """A skill the app ships: its folder name (the zip's top folder and the folder in Claude Code's
    `skills/`) and where the folder is, relative to the repository and to the frozen bundle."""
    name: str
    relative: Tuple[str, ...]


SKILL_NAME = 'whisper-server-setup'
SKILL_RELATIVE = ('server', 'skill', SKILL_NAME)
SERVER = Skill(SKILL_NAME, SKILL_RELATIVE)
TRAINING_NAME = 'whisper-personal-training'
TRAINING = Skill(TRAINING_NAME, ('tools', 'gpu-train', 'skill', TRAINING_NAME))
SKILLS = (SERVER, TRAINING)
# a fixed time in every entry, so the same files and version make the same zip
ENTRY_TIME = (2026, 1, 1, 0, 0, 0)
EXECUTABLE = 0o755
PLAIN = 0o644
# the files of the skill whose line ends are normalised to LF (`to_lf`); every other suffix is data
TEXT_SUFFIXES = frozenset({'.md', '.sh', '.yaml', '.yml', '.conf', '.json', '.txt', '.toml', '.env',
                           '.py'})      # .py: the training skill's scripts (#68)

_RELEASE = re.compile(r'^(?:win-)?v?(\d+\.\d+\.\d+(?:-rc\.\d+)?)$')
_VERSION_LINE = re.compile(r'(?m)^(  whispernib-version:[ \t]*)"?[^"\n]*"?[ \t]*$')


def skill_kw(skill):
    """`skill=` for a call into this module or skill_install: nothing for the server setup skill
    (the default, so its calls read, and can be replaced in a test, as they always could)."""
    return {} if skill == SERVER else {'skill': skill}


def skill_dir(skill=SERVER):
    """The skill's folder: the repository's in a source run, the bundle's in the frozen app."""
    return os.path.join(app_paths.bundle_dir(), *skill.relative)


def skill_files(root=None, skill=SERVER):
    """The files of the skill, as sorted '/'-separated paths relative to the folder. Bytecode
    folders are not part of the skill."""
    root = root or skill_dir(skill)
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


def default_name(version, skill=SERVER):
    return f'{skill.name}-{version or "dev"}.zip'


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


def stamped_version(skill_md):
    """The `metadata.whispernib-version` that SKILL.md's front matter holds (str: the text of a
    SKILL.md), or None when there is no front matter, no such line or an empty value. Reading
    only: `stamp` is the writer."""
    if not skill_md.startswith('---\n'):
        return None
    end = skill_md.find('\n---', 4)
    if end < 0:
        return None
    match = _VERSION_LINE.search(skill_md[:end])
    if match is None:
        return None
    value = match.group(0)[len(match.group(1)):].strip().strip('"').strip()
    return value or None


def is_text(name):
    """Whether the skill file `name` is read as text (its line ends are the skill's to set):
    decided by the suffix, never by sniffing the content, so a binary file added to the skill
    later keeps every byte as it is. A text suffix not listed here is exported unchanged too:
    add it to TEXT_SUFFIXES (the .gitattributes rule for `server/skill/**` makes git check out
    every file of the folder as text, so a binary one needs its own `binary` line there)."""
    return os.path.splitext(name)[1].lower() in TEXT_SUFFIXES


def to_lf(name, data):
    """`data` of the file `name` with CRLF line ends turned into LF when it is a text file (#126:
    the Windows runner's checkout makes every text file CRLF, the shell scripts then do not run
    on Linux and `stamp` does not find `---\\n`); any other file, and a lone CR, as it is."""
    return data.replace(b'\r\n', b'\n') if is_text(name) else data


def skill_contents(version, root=None, skill=SERVER):
    """(name, bytes, unix mode) of every file of the skill, text files with LF line ends whatever
    the checkout made of them (`to_lf`), SKILL.md stamped with `version` (None: unchanged); the
    one reading of the folder that the zip and the install share. A folder that is missing or
    holds no file raises ValueError at the first item: an empty zip, or an install of an empty
    folder, is never the answer (the installation's skill is damaged, not the disk)."""
    root = root or skill_dir(skill)
    simulate.fire('skill')          # #126: `--simulate-error skill` (a no-op without the switch)
    names = skill_files(root)
    if not names:
        raise ValueError(f'the skill folder {root} is missing or has no files')
    for name in names:
        with open(os.path.join(root, *name.split('/')), 'rb') as f:
            data = to_lf(name, f.read())
        if name == 'SKILL.md' and version:
            data = stamp(data.decode('utf-8'), version).encode('utf-8')
        yield name, data, EXECUTABLE if name.endswith('.sh') else PLAIN


def _entry(name, mode, skill=SERVER):
    info = zipfile.ZipInfo(f'{skill.name}/{name}', ENTRY_TIME)
    info.create_system = 3                       # Unix: the mode below is read on extraction
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def write_zip(dest, version, root=None, skill=SERVER):
    """Write the skill to `dest` as a zip, SKILL.md stamped with `version` (None: unchanged).
    Raises OSError (or ValueError for a SKILL.md without its version line) and leaves no file
    at `dest` and no half-written one next to it. Returns `dest`."""
    partial = f'{dest}.part'
    try:
        simulate.fire('export')     # #69: `--simulate-error export` (a no-op without the switch)
        with zipfile.ZipFile(partial, 'w') as z:
            for name, data, mode in skill_contents(version, root, **skill_kw(skill)):
                z.writestr(_entry(name, mode, skill), data)
        os.replace(partial, dest)
    except BaseException:
        try:
            os.remove(partial)
        except OSError:
            pass
        raise
    return dest
