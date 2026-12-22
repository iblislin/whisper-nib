#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Write the default value of every setting, as a git revision defined it, to a JSON snapshot
(0.2.1 #68). tests/test_default_history.py compares today's defaults with each committed
tests/fixtures/defaults-*.json: a default that changed since a snapshot must have its old value
listed in config_defaults.HISTORICAL_DEFAULTS.

    ~/venv/whisper-nib-314/bin/python tools/snapshot_defaults.py win-v0.2.1-rc.2 \
        tests/fixtures/defaults-0.2.1-rc.2.json

AT RELEASE TIME (the release checklist): once the release tag exists, run the command above for
the new tag and commit the file as tests/fixtures/defaults-<version>.json. Keep the older
snapshots: a file written by any of those releases can still be on somebody's disk, and the test
checks every snapshot. If the guard test fails first, list the old value in HISTORICAL_DEFAULTS
(it is the test telling you a default changed); do NOT regenerate a snapshot to make it pass.

The revision is exported with `git archive` into a temporary folder and imported there by a
separate `python -I`, so nothing of the working tree (or of the revision) is imported here.
`--label` overrides the "source" text written into the file (default: the revision as given).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Runs inside the exported revision. Before #18 the models were `src/config_models.py`.
DUMP = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
try:
    from whisperwriter import config_models as m
except ImportError:
    import config_models as m
dumped = m.Config().model_dump()
flat = {'.'.join(keys): m.lookup(dumped, keys) for keys in m.setting_paths()}
print(json.dumps(flat, sort_keys=True))
'''


def snapshot(revision, label=None):
    """{'source', 'commit', 'defaults'} for the defaults at `revision`."""
    commit = subprocess.run(['git', '-C', REPO, 'rev-parse', '--verify', revision + '^{commit}'],
                            capture_output=True, text=True, check=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix='defaults-snapshot-') as folder:
        archive = subprocess.run(['git', '-C', REPO, 'archive', commit, 'src'],
                                 capture_output=True, check=True).stdout
        subprocess.run(['tar', '-x', '-C', folder], input=archive, check=True)
        env = {k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'LANG')}
        env['QT_QPA_PLATFORM'] = 'offscreen'
        out = subprocess.run([sys.executable, '-I', '-c', DUMP, os.path.join(folder, 'src')],
                             capture_output=True, text=True, env=env)
    if out.returncode:
        raise SystemExit(f'importing {revision} failed:\n{out.stderr}')
    return {'source': label or revision, 'commit': commit, 'defaults': json.loads(out.stdout)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('revision', help='a tag or commit, e.g. win-v0.2.1-rc.2')
    parser.add_argument('output', help='the JSON file to write')
    parser.add_argument('--label', help='the "source" text to record instead of the revision')
    args = parser.parse_args(argv)
    data = snapshot(args.revision, args.label)
    with open(args.output, 'w', encoding='utf-8') as handle:
        json.dump(data, handle, indent=1, sort_keys=True, ensure_ascii=False)
        handle.write('\n')
    print(f"{args.output}: {len(data['defaults'])} defaults from {data['commit'][:7]}")


if __name__ == '__main__':
    main()
