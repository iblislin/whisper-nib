# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The canary of tests/test_user_dirs_bootstrap.py: a test module (not named test*, so no run
discovers it by itself) that writes a user file through the app's own path functions, exactly
as a careless test does, and reports where the file went. The test runs it in a subprocess in
each way a developer starts a module, with HOME pointed at a throwaway "real home".

WW_CANARY_REPORT names the JSON file the report goes to; without it the canary writes nothing.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

import json  # noqa: E402
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402


class Canary(unittest.TestCase):
    def test_writes_a_user_file_through_the_apps_own_paths(self):
        folder = app_paths.user_data_dir()
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, 'recent-errors.json')
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write('["boom"]')
        report = os.environ.get('WW_CANARY_REPORT')
        if report:
            with open(report, 'w', encoding='utf-8') as handle:
                json.dump({'path': path, 'written': os.path.isfile(path),
                           'sandbox': os.environ.get('WW_TEST_SANDBOX'),
                           'home': os.path.expanduser('~')}, handle)


if __name__ == '__main__':
    unittest.main()
