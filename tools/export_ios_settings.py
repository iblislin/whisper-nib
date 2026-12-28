#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launcher and program in one file: sh runs the next line, which replaces it with the venv's
# Python ($WHISPERWRITER_PYTHON, else $WHISPERNIB_VENV; docs/dev-setup.md); to Python that line
# is a string that does nothing. So the module docstring is assigned to __doc__ below.
"exec" "${WHISPERWRITER_PYTHON:-${WHISPERNIB_VENV:-$HOME/venv/whisper-nib-314}/bin/python}" "$0" "$@"
__doc__ = """Export the desktop dictation settings for the iOS app and publish them to its repo.

Reads the live src/config.yaml (read-only, deep-merged over the defaults of the config
models in src/whispernib/config_models.py exactly like ConfigManager does; profiles are NOT applied) and
writes ios-settings.json:

    {"schema_version": N, "min_app_build": B, "generated_at": ISO8601,
     "source_commit": <whisper-writer HEAD short sha>, "hotwords": "...",   (strings!)
     "post_processing": {opencc_config, opencc_keep, replacements, fullwidth_comma,
                         exclamation_to_period,
                         collapse_punctuation, cjk_latin_spacing, add_trailing_space,
                         remove_trailing_period, remove_capitalization}}

then copies it to <ios repo>/settings/ios-settings.json, commits it there
("settings: sync from whisper-writer <sha>") and pushes origin main -- but only when
the content changed. generated_at and source_commit are metadata and are ignored by
that comparison, so an unrelated desktop commit does not produce an iOS commit.

The desktop stores hotwords, opencc_keep and replacements as YAML lists (schema version 4,
rc.8); the iOS app still reads comma-separated strings, so the lists are joined with ", " here
(a file still in the old string form is upgraded first). A replacements or opencc_keep item that
contains a comma cannot be written that way (the phone would split it), so the export refuses.
A hotword that the dictionary excludes is left out; the config keeps it.

schema_version is computed from the features the settings actually use (2 when any
replacements rule is a "~" loose rule, DSL v2; else 1) and min_app_build is looked up
in MIN_APP_BUILD. The iOS app refuses a file whose schema_version or min_app_build is
newer than itself and keeps its last good settings. Before anything is written, every
replacements item is checked with the DSL parser rules: the phone rejects the whole
file for one bad item, so the exporter refuses to publish it.

Usage:
    tools/export_ios_settings.py --dry-run     # summary of what would change, no writes
    tools/export_ios_settings.py               # write, commit and push if changed

The summary prints counts only for hotwords and replacements, never their text.
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(REPO, 'src', 'config.yaml')
SCHEMA_PATH = None   # None: the defaults of src/whispernib/config_models.py; a path: a YAML schema
OUT_PATH = os.path.join(REPO, 'ios-settings.json')
IOS_REPO = os.path.expanduser('~/git/whisper-dictate-ios')
IOS_REL_PATH = os.path.join('settings', 'ios-settings.json')
IOS_BRANCH = 'main'

# schema_version -> the first iOS build (CFBundleVersion = CI run number) that reads it.
# This is the ONE place the mapping lives; add a row when a new schema is introduced.
MIN_APP_BUILD = {
    1: 2,   # plain replacements only (build 2 loads Documents/settings.json)
    2: 4,   # "~" loose rules (replacements DSL v2) and settings sync
}

POST_PROCESSING_STR_KEYS = ('opencc_config', 'opencc_keep', 'replacements')
POST_PROCESSING_LIST_KEYS = ('opencc_keep', 'replacements')   # lists on the desktop (schema 4)
POST_PROCESSING_BOOL_KEYS = ('fullwidth_comma', 'exclamation_to_period', 'collapse_punctuation', 'cjk_latin_spacing',
                             'add_trailing_space', 'remove_trailing_period', 'remove_capitalization')
METADATA_KEYS = ('generated_at', 'source_commit')


def load_config(config_path=CONFIG_PATH, schema_path=SCHEMA_PATH):
    """Defaults from the schema, deep-merged with the user config (ConfigManager semantics)."""
    def extract_value(item):
        if isinstance(item, dict):
            if 'value' in item:
                return item['value']
            return {k: extract_value(v) for k, v in item.items()}
        return item

    def deep_update(source, overrides):
        for key, value in overrides.items():
            if isinstance(value, dict) and key in source:
                deep_update(source[key], value)
            else:
                source[key] = value

    sys.path.insert(0, os.path.join(REPO, 'src'))
    from whispernib import config_models
    from whispernib import config_upgrade
    if schema_path is None:
        config = config_models.Config().model_dump()
    else:
        with open(schema_path, encoding='utf-8-sig') as f:
            schema = yaml.safe_load(f)
        config = {category: extract_value(settings) for category, settings in schema.items()}
    with open(config_path, encoding='utf-8-sig') as f:
        user = yaml.safe_load(f) or {}
    config_upgrade.upgrade(user)     # an older file (the list settings as strings) reads the same
    deep_update(config, user)
    return config_models.normalise_lists(config)


def replacement_items(spec):
    """Non-blank items of a replacements spec (a list, or the comma-separated string), trimmed."""
    if isinstance(spec, (list, tuple)):
        return [item.strip() for item in spec if isinstance(item, str) and item.strip()]
    return [item.strip() for item in (spec or '').split(',') if item.strip()]


def replacement_problems(spec):
    """(1-based position, reason) for every non-blank item the DSL v2 would ignore, and for an
    item of a list that holds a comma (the iOS app splits the string on commas)."""
    problems = []
    is_list = isinstance(spec, (list, tuple))
    for pos, item in enumerate(spec if is_list else (spec or '').split(','), 1):
        if not isinstance(item, str) or not item.strip():
            continue
        if is_list and ',' in item:
            problems.append((pos, "contains a comma (the iOS app splits rules on commas)"))
            continue
        if '=>' not in item:
            problems.append((pos, "malformed (no '=>')"))
            continue
        wrong = item.split('=>', 1)[0].strip()
        loose = wrong.startswith('~')
        if loose:
            wrong = wrong[1:].strip()
        if not wrong:
            problems.append((pos, 'empty from'))
        elif loose and not wrong.isascii():
            problems.append((pos, "'~' needs an ASCII pattern"))
    return problems


def schema_version_for(post_processing):
    """2 when any replacements rule is a loose '~' rule (DSL v2), else 1."""
    return 2 if any(i.startswith('~') for i in replacement_items(post_processing['replacements'])) else 1


def source_commit(repo=REPO):
    return subprocess.run(['git', '-C', repo, 'rev-parse', '--short', 'HEAD'],
                          capture_output=True, text=True, check=True).stdout.strip()


def build_payload(config, commit, now=None):
    pp_in = config.get('post_processing') or {}
    pp = {}
    for key in POST_PROCESSING_STR_KEYS:
        value = pp_in.get(key)
        if key in POST_PROCESSING_LIST_KEYS:
            pp[key] = ', '.join(replacement_items(value))     # the iOS app reads a string
        else:
            pp[key] = '' if value is None else str(value)
    for key in POST_PROCESSING_BOOL_KEYS:
        pp[key] = bool(pp_in.get(key))
    from whispernib import personal_dictionary      # load_config put src on the path
    excluded = personal_dictionary.excluded_keys()      # the phone's model must not be told them (#507)
    hotwords = ', '.join(
        w for w in replacement_items(((config.get('model_options') or {}).get('common') or {}).get('hotwords'))
        if personal_dictionary.key_of(w) not in excluded)
    schema = schema_version_for(pp)
    now = now or datetime.datetime.now().astimezone()
    return {
        'schema_version': schema,
        'min_app_build': MIN_APP_BUILD[schema],
        'generated_at': now.isoformat(timespec='seconds'),
        'source_commit': commit,
        'hotwords': hotwords,
        'post_processing': pp,
    }


def serialize(payload):
    return json.dumps(payload, ensure_ascii=False, indent=2) + '\n'


def content_of(payload):
    """The payload without metadata, for change detection."""
    return {k: v for k, v in payload.items() if k not in METADATA_KEYS}


def summarize(old, new):
    """Human summary of old -> new; counts only for hotwords and replacements."""
    def hot(p):
        h = p.get('hotwords', '') if p else ''
        return f"{len([w for w in h.split(',') if w.strip()])} terms / {len(h)} chars"

    def rules(p):
        items = replacement_items(p['post_processing'].get('replacements', '')) if p else []
        return f"{len(items)} rules ({sum(1 for i in items if i.startswith('~'))} loose)"

    lines = []
    if old is None:
        lines.append('target: (no settings/ios-settings.json yet)')
    for key in ('schema_version', 'min_app_build'):
        lines.append(f"{key}: {old.get(key) if old else '-'} -> {new[key]}")
    lines.append(f"hotwords: {hot(old)} -> {hot(new)}")
    lines.append(f"replacements: {rules(old)} -> {rules(new)}")
    old_pp = (old or {}).get('post_processing', {})
    for key in POST_PROCESSING_STR_KEYS + POST_PROCESSING_BOOL_KEYS:
        if key == 'replacements' or old_pp.get(key) == new['post_processing'][key]:
            continue
        if key == 'opencc_keep':
            lines.append(f"{key}: changed ({len(new['post_processing'][key])} chars)")
        else:
            lines.append(f"{key}: {old_pp.get(key, '-')} -> {new['post_processing'][key]}")
    return lines


def git(ios_repo, *args):
    return subprocess.run(['git', '-C', ios_repo, *args], capture_output=True, text=True, check=True).stdout


def publish(ios_repo, text, commit, trailers=(), push=True):
    """Write, commit (only this path) and push. Returns the new short sha."""
    branch = git(ios_repo, 'rev-parse', '--abbrev-ref', 'HEAD').strip()
    if branch != IOS_BRANCH:
        raise SystemExit(f'{ios_repo} is on {branch!r}, not {IOS_BRANCH!r}; not committing')
    target = os.path.join(ios_repo, IOS_REL_PATH)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(tmp, target)
    message = f'settings: sync from whisper-writer {commit}'
    if trailers:
        message += '\n\n' + '\n'.join(trailers)
    git(ios_repo, 'add', '--', IOS_REL_PATH)
    # A pathspec commit records only this file, whatever else is staged in the iOS repo.
    git(ios_repo, 'commit', '-q', '-m', message, '--', IOS_REL_PATH)
    if push:
        git(ios_repo, 'push', '-q', 'origin', IOS_BRANCH)
    return git(ios_repo, 'rev-parse', '--short', 'HEAD').strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--dry-run', action='store_true', help='print the change summary only')
    parser.add_argument('--config', default=CONFIG_PATH)
    parser.add_argument('--schema', default=SCHEMA_PATH,
                        help='a YAML schema to take the defaults from (default: the config models)')
    parser.add_argument('--out', default=OUT_PATH, help='local copy of the exported file')
    parser.add_argument('--ios-repo', default=IOS_REPO)
    parser.add_argument('--source-repo', default=REPO, help='repo whose HEAD is source_commit')
    parser.add_argument('--no-push', action='store_true', help='commit in the iOS repo but do not push')
    parser.add_argument('--trailer', action='append', default=[], help='commit trailer line (repeatable)')
    args = parser.parse_args(argv)

    commit = source_commit(args.source_repo)
    config = load_config(args.config, args.schema)
    payload = build_payload(config, commit)
    pp_config = config.get('post_processing') or {}
    problems = [f'replacements item #{pos}: {reason}'
                for pos, reason in replacement_problems(pp_config.get('replacements'))]
    problems += [f'opencc_keep item #{pos}: contains a comma (the iOS app splits it on commas)'
                 for pos, item in enumerate(pp_config.get('opencc_keep') or [], 1) if ',' in item]
    if problems:
        for line in problems:
            print(line, file=sys.stderr)
        print('refusing to export: the iOS app rejects a file with any invalid rule', file=sys.stderr)
        return 2

    target = os.path.join(args.ios_repo, IOS_REL_PATH)
    old = None
    if os.path.isfile(target):
        with open(target, encoding='utf-8') as f:
            old = json.load(f)
    changed = old is None or content_of(old) != content_of(payload)

    for line in summarize(old, payload):
        print(line)
    if not changed:
        print('unchanged: nothing to commit')
        return 0
    if args.dry_run:
        print('dry run: would write, commit and push')
        return 0

    text = serialize(payload)
    with open(args.out, 'w', encoding='utf-8') as f:
        f.write(text)
    sha = publish(args.ios_repo, text, commit, args.trailer, push=not args.no_push)
    print(f"committed {IOS_REL_PATH} in {args.ios_repo} as {sha}" + ('' if args.no_push else ' and pushed'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
