# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the 「關於」 section says about this build (rc.4 wave E): the version facts, and the
licence notice GPL-3.0 §5(d) calls "Appropriate Legal Notices".

The frozen Windows build reads the facts from build-info.json, which CI writes
(packaging/windows/ci.py build-info: version, commit, build date); a run from the source tree
asks git (`git describe`, or 「dev (<sha>)」 without a tag, or 「dev」 without git).
"""
import os
import subprocess

import app_paths
from i18n import QT_TRANSLATE_NOOP, translate

# English source texts (context 'app_info'), translated where they are shown.
UNKNOWN = QT_TRANSLATE_NOOP('app_info', 'Unknown')
FROM_SOURCE = QT_TRANSLATE_NOOP('app_info', '— (running from source)')
TITLE = 'WhisperWriter zh-TW'

# GPL-3.0 §5(d) and §15/16; LICENSING.md says the same at length.
LICENCE_NOTICE = QT_TRANSLATE_NOOP(
    'app_info',
    'The program as a whole is released under the GNU General Public License version 3 '
    '(GPL-3.0). The files this fork wrote from scratch, marked Apache-2.0 in their header, are '
    'also available under the Apache License 2.0.\n\n'
    'This program comes with NO WARRANTY: to the extent permitted by law, there is no warranty '
    'of merchantability or fitness for a particular purpose; see sections 15 and 16 of the '
    'GPL-3.0.\n\n'
    'Source code: the GitHub release of every version carries that version\'s source archive '
    'whisper-nib-<version>-src.zip, on the same page as the installer.\n\n'
    "This program is modified from Sav Bell's WhisperWriter (savbell/whisper-writer, "
    'GPL-3.0).\n\n'
    'The icon (logo) is this fork\'s own work (© 2026 Iblis Lin), licensed under Apache-2.0.'
    '\n\n'
    'The third-party components shipped with the program and the full texts of their licences '
    'are listed in THIRD_PARTY_NOTICES.')


def tr(text):
    return translate('app_info', text)


def licence_notice():
    """LICENCE_NOTICE in the interface language."""
    return tr(LICENCE_NOTICE)


def _git(repo, args, run):
    try:
        done = run(['git', '-C', repo, *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.strip() or None


def source_build(repo, run=subprocess.run):
    """{'version', 'commit', 'build_date'} of a source checkout, from git."""
    commit = _git(repo, ('rev-parse', '--short', 'HEAD'), run)
    described = _git(repo, ('describe', '--tags', '--always', '--dirty'), run)
    if described and described != commit:
        version = described
    else:
        version = f'dev ({commit})' if commit else 'dev'
    date = _git(repo, ('log', '-1', '--format=%cs'), run)
    return {'version': version, 'commit': commit, 'build_date': date}


def mode_text(config):
    options = (config or {}).get('model_options') or {}
    if options.get('use_api'):
        return 'API'
    backend = (options.get('local') or {}).get('backend') or tr(UNKNOWN)
    return translate('app_info', 'Local ({backend})').format(backend=backend)


def version_facts(config, frozen, build, variant, qt_version, pyside_version):
    """[(label, value)] for 「關於」, in display order (labels in the interface language)."""
    build = build or {}
    unknown, from_source = tr(UNKNOWN), tr(FROM_SOURCE)
    commit = build.get('commit')
    if commit and len(commit) > 12:
        commit = commit[:7]
    channel = ((config or {}).get('updates') or {}).get('channel') or 'stable'
    return [
        (translate('app_info', 'Version'), build.get('version') or unknown),
        (translate('app_info', 'Update channel'), channel if frozen else from_source),
        ('Commit', commit or unknown),
        (translate('app_info', 'Build date'), build.get('build_date') or unknown),
        (translate('app_info', 'Model'),
         variant if frozen and variant else (from_source if not frozen else unknown)),
        (translate('app_info', 'Recognition'), mode_text(config)),
        ('Qt / PySide6', f'{qt_version} / {pyside_version}'),
    ]


def facts_text(facts):
    """The facts as plain text for the clipboard (「複製版本資訊」)."""
    line = translate('app_info', '{label}: {value}')
    return TITLE + '\n' + ''.join(line.format(label=label, value=value) + '\n'
                                  for label, value in facts)


def current_build(frozen=None):
    """build-info.json of the frozen build, or what git says about the source tree."""
    import updater
    if app_paths.is_frozen(frozen):
        return updater.load_build_info(app_paths.bundle_dir(frozen))
    return source_build(app_paths.bundle_dir(frozen))


def current_facts(config, frozen=None):
    """version_facts() for this process."""
    import PySide6
    from PySide6.QtCore import qVersion
    import updater
    frozen = app_paths.is_frozen(frozen)
    variant = updater.installed_variant(app_paths.install_dir(frozen)) if frozen else None
    return version_facts(config, frozen, current_build(frozen), variant,
                         qVersion(), PySide6.__version__)


# The MSI installs these under <install dir>\licenses\ (packaging/windows/ci.py stage); a source
# checkout has the program's two licences at the repository root and no notices file.
LICENCE_FILES = {
    'gpl': ('WhisperWriter-LICENSE.txt', 'LICENSE'),
    'apache': ('WhisperWriter-LICENSE-APACHE.txt', 'LICENSE-APACHE'),
    'notices': ('THIRD_PARTY_NOTICES.txt', None),
}


def licence_path(kind, frozen=None):
    """The file of one of LICENCE_FILES' kinds, or None when this build does not have it."""
    installed, source = LICENCE_FILES[kind]
    if app_paths.is_frozen(frozen):
        path = os.path.join(app_paths.install_dir(frozen), 'licenses', installed)
    elif source:
        path = os.path.join(app_paths.bundle_dir(frozen), source)
    else:
        return None
    return path if os.path.isfile(path) else None
