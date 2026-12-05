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

UNKNOWN = '未知'
FROM_SOURCE = '—（從原始碼執行）'
TITLE = 'WhisperWriter zh-TW'

# GPL-3.0 §5(d) and §15/16; LICENSING.md says the same at length.
LICENCE_NOTICE = (
    '整個程式依 GNU General Public License 第 3 版（GPL-3.0）發佈。'
    '本分支從零寫成、檔頭標有 Apache-2.0 的檔案，另外也可以依 Apache License 2.0 取得。\n\n'
    '本程式不提供任何擔保（NO WARRANTY）：在法律允許的範圍內，不保證可以販售或適合特定用途，'
    '詳見 GPL-3.0 第 15、16 條。\n\n'
    '原始碼：每個版本的 GitHub release 都附有該版本的原始碼壓縮檔 '
    'whisper-nib-<版本>-src.zip，和安裝檔在同一個頁面。\n\n'
    '本程式修改自 Sav Bell 的 WhisperWriter（savbell/whisper-writer，GPL-3.0）。\n\n'
    '圖示（logo）是本分支自己的作品（© 2026 Iblis Lin），依 Apache-2.0 授權。\n\n'
    '程式內附的第三方元件與它們的授權全文列在 THIRD_PARTY_NOTICES。'
)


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
    backend = (options.get('local') or {}).get('backend') or UNKNOWN
    return f'本機（{backend}）'


def version_facts(config, frozen, build, variant, qt_version, pyside_version):
    """[(label, value)] for 「關於」, in display order."""
    build = build or {}
    commit = build.get('commit') or UNKNOWN
    if commit != UNKNOWN and len(commit) > 12:
        commit = commit[:7]
    channel = ((config or {}).get('updates') or {}).get('channel') or 'stable'
    return [
        ('版本', build.get('version') or UNKNOWN),
        ('更新管道', channel if frozen else FROM_SOURCE),
        ('Commit', commit),
        ('建置日期', build.get('build_date') or UNKNOWN),
        ('模型', variant if frozen and variant else (FROM_SOURCE if not frozen else UNKNOWN)),
        ('辨識方式', mode_text(config)),
        ('Qt / PySide6', f'{qt_version} / {pyside_version}'),
    ]


def facts_text(facts):
    """The facts as plain text for the clipboard (「複製版本資訊」)."""
    return TITLE + '\n' + ''.join(f'{label}：{value}\n' for label, value in facts)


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
