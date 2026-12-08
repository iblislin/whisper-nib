#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one-time migration of profiles/ to per-model overrides (0.2.1 #13, design section 9,
answer 9): a profile keeps only what picks the model (model_path); its model-scoped values move
into the configuration file's `model_overrides`, under the id of the model the profile selects.
A value for a model the app recommends a setting for is also recorded as accepted, so the review
does not offer it again.

The effective configuration of every profile (and of no profile) is computed before and after;
the files are written only when every one of them is identical, and only with --write. Without
it the tool prints what it would do and the comparison, and changes nothing.

    tools/migrate_profiles.py --config src/config.yaml --profiles profiles           # dry run
    tools/migrate_profiles.py --config src/config.yaml --profiles profiles --write

--write first copies every file it replaces to <file>.before-profile-migration.bak (a new,
timestamped name when that exists already: a backup is never replaced).

A profile that is a symlink (e.g. breeze-turbo-r32.yaml -> whisper-turbo-zhtw-r3.2.yaml, #42)
is compared like the others but written once, through its target. Comments of a rewritten
profile above its first key are kept; the configuration file is rewritten by the program's own
saver (ConfigManager.save_config), as the settings window does.
"""
import argparse
import contextlib
import copy
import io
import os
import sys
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import config_models  # noqa: E402
from whisperwriter import config_upgrade  # noqa: E402
from whisperwriter import model_recommendations  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import utils  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


def effective(config_path, profiles_dir, profile):
    """The configuration the program would run with: (config dict, model id or None)."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    # never resolve a whisper.cpp model from the disk: the configured path is the model
    cm.model_resolver = (lambda configured: models.ModelChoice(configured, 'configured')
                         if configured else models.NO_MODEL)
    # only the folder being migrated: never the user's own profiles folder (#43)
    with mock.patch.object(utils, 'profile_dirs', lambda: [profiles_dir]), \
            mock.patch.dict(os.environ, {utils.PROFILE_ENV: profile}), \
            contextlib.redirect_stdout(io.StringIO()):
        cm.load_user_config(config_path)
    return copy.deepcopy(cm.config), cm.current_model_id()


def read_profile(path):
    with open(path, encoding='utf-8') as handle:
        text = handle.read()
    data = yaml.safe_load(text) or {}
    config_upgrade.upgrade(data)
    return text, data


def split(data):
    """(the profile without its model-scoped values, {keys: value} of them)."""
    kept = copy.deepcopy(data)
    moved = {}
    for keys in config_models.model_scoped_paths():
        node = kept
        for key in keys[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and keys[-1] in node:
            moved[keys] = node.pop(keys[-1])
    _prune(kept)
    return kept, moved


def _prune(node):
    for key in list(node):
        if isinstance(node[key], dict):
            _prune(node[key])
            if not node[key]:
                del node[key]


def header_comments(text):
    lines = []
    for line in text.splitlines():
        if line.startswith('#') or not line.strip():
            lines.append(line)
        else:
            break
    return '\n'.join(lines).rstrip() + '\n' if lines else ''


def plan(config_path, profiles_dir):
    names = sorted(name[:-5] for name in os.listdir(profiles_dir) if name.endswith('.yaml'))
    real = {name: os.path.realpath(os.path.join(profiles_dir, name + '.yaml')) for name in names}
    recommended = model_recommendations.load()
    steps = []          # (name, model id, moved, kept, text, is_link)
    for name in names:
        path = os.path.join(profiles_dir, name + '.yaml')
        text, data = read_profile(path)
        kept, moved = split(data)
        _, model = effective(config_path, profiles_dir, name)
        steps.append((name, model, moved, kept, text, os.path.islink(path)))
    return names, real, recommended, steps


def migrate(config_path, profiles_dir, out_config, out_profiles):
    """Write the migrated configuration to `out_config` and the stripped profiles to
    `out_profiles` (a directory). Returns (lines of the report, every-effective-equal)."""
    names, real, recommended, steps = plan(config_path, profiles_dir)
    report = []
    overrides = {}
    for name, model, moved, kept, _text, is_link in steps:
        if not moved:
            report.append(f'{name}: nothing model-scoped; unchanged')
            continue
        if model is None:
            report.append(f'{name}: no model id; NOT migrated')
            return report, False
        for keys, value in moved.items():
            earlier = overrides.setdefault(model.family, {}).get(keys, value)
            if earlier != value:
                report.append(f'{name}: {".".join(keys)} conflicts with another profile of '
                              f'{model.family}; NOT migrated')
                return report, False
            overrides[model.family][keys] = value
        report.append(f'{name}: {model.family} <- '
                      + ', '.join(f'{".".join(k)}={v!r}' for k, v in moved.items())
                      + (' (symlink)' if is_link else ''))

    # the configuration with the overrides (and accepted reviews), saved by the program itself
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    saved = ConfigManager._instance
    ConfigManager._instance = cm
    try:
        with mock.patch.dict(os.environ, {utils.PROFILE_ENV: ''}), \
                contextlib.redirect_stdout(io.StringIO()):
            cm.load_user_config(config_path)
            for model, flat in overrides.items():
                for keys, value in flat.items():
                    ConfigManager.set_model_override(model, keys, value)
                    rec = recommended.get(model, {}).get('.'.join(keys))
                    if rec is not None and rec.value == value:
                        ConfigManager.record_review(model, accepted={'.'.join(keys): value})
            ConfigManager.save_config(out_config)
    finally:
        ConfigManager._instance = saved

    os.makedirs(out_profiles, exist_ok=True)
    for name, _model, moved, kept, text, is_link in steps:
        target = os.path.join(out_profiles, name + '.yaml')
        if is_link:
            link = os.readlink(os.path.join(profiles_dir, name + '.yaml'))
            if not os.path.lexists(target):
                os.symlink(link, target)
            continue
        if not moved:
            with open(target, 'w', encoding='utf-8') as handle:
                handle.write(text)
            continue
        with open(target, 'w', encoding='utf-8') as handle:
            handle.write(header_comments(text))
            yaml.safe_dump(kept, handle, allow_unicode=True, default_flow_style=False,
                           sort_keys=False)

    equal = True
    report.append('')
    report.append('effective configuration, before vs after:')
    for name in [''] + names:
        before, _ = effective(config_path, profiles_dir, name)
        after, _ = effective(out_config, out_profiles, name)
        same = before == after
        equal = equal and same
        report.append(f'  {name or "(no profile)"}: {"identical" if same else "DIFFERENT"}')
        if not same:
            for keys in config_models.setting_paths():
                a, b = config_models.lookup(before, keys), config_models.lookup(after, keys)
                if a != b:
                    report.append(f'    {".".join(keys)}: {a!r} -> {b!r}')
    return report, equal


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[1])
    parser.add_argument('--config', required=True)
    parser.add_argument('--profiles', required=True)
    parser.add_argument('--write', action='store_true',
                        help='replace the files (only when every effective configuration is '
                             'identical); without it nothing is changed')
    args = parser.parse_args(argv)
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out_config = os.path.join(tmp, 'config.yaml')
        out_profiles = os.path.join(tmp, 'profiles')
        report, equal = migrate(args.config, args.profiles, out_config, out_profiles)
        print('\n'.join(report))
        if not equal:
            print('\nNot written: an effective configuration would change.')
            return 1
        if not args.write:
            print('\nDry run: nothing written (pass --write).')
            return 0
        import shutil
        backups = [backup_of(args.config)]
        shutil.copyfile(out_config, args.config)
        for name in sorted(os.listdir(out_profiles)):
            source = os.path.join(out_profiles, name)
            target = os.path.join(args.profiles, name)
            if os.path.islink(source) or _same_bytes(source, target):
                continue        # a symlink, or a profile with nothing to move: not rewritten
            backups.append(backup_of(target))
            shutil.copyfile(source, target)
        print(f'\nWritten: {args.config} and {args.profiles}/; backups: ' + ', '.join(backups))
    return 0


BACKUP_SUFFIX = '.before-profile-migration'


def backup_of(path):
    """Copy `path` to <path>.before-profile-migration.bak, or, when that exists already (an
    earlier run), to a new name with the time in it; an existing backup is never replaced."""
    import datetime
    import shutil
    backup = path + BACKUP_SUFFIX + '.bak'
    if os.path.exists(backup):
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        backup = f'{path}{BACKUP_SUFFIX}-{stamp}.bak'
        count = 1
        while os.path.exists(backup):
            count += 1
            backup = f'{path}{BACKUP_SUFFIX}-{stamp}-{count}.bak'
    shutil.copy2(path, backup)
    return backup


def _same_bytes(a, b):
    try:
        with open(a, 'rb') as one, open(b, 'rb') as two:
            return one.read() == two.read()
    except OSError:
        return False


if __name__ == '__main__':
    sys.exit(main())
