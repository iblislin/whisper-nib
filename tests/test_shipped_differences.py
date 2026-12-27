# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#495: every value in which the settings file of a new installation differs from the program's own
default, each with its reason. A new installation begins with that file (app_paths.seed_user_config):
the Windows installer's is tools/make_windows_default_config.py's, the Linux AppImage's is
tools/make_linux_default_config.py's. The review of an imported file compares with it
(config_review.import_rows), so a difference that is not meant would be a setting that nobody
chose and everybody has. A new difference is added here with its reason, or removed from the template.

Run:  python -m unittest tests.test_shipped_differences
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))

import make_linux_default_config as linux  # noqa: E402
import make_windows_default_config as windows  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib import config_review  # noqa: E402
from whispernib import config_upgrade  # noqa: E402

# {setting: shipped value}; the reasons are those of config.zh-TW.windows.yaml's comments and of
# make_windows_default_config.OVERRIDES
MEANT = {
    # the program is for zh-TW dictation; the engine's own guess is the built-in default
    'model_options.common.language': 'zh',
    # #325: the released model won nothing by it, and the stock model fell into a repetition loop
    'model_options.local.condition_on_previous_text': False,
    # the large-v3 family makes up text over silence
    'model_options.local.vad_filter': True,
    # the right Ctrl key alone, chosen for the Windows setup
    'recording_options.activation_key': ['ctrl_right'],
    # Chinese text takes no space after it
    'post_processing.add_trailing_space': False,
    # the model repeats punctuation and writes "！" far too often (measured 2026-10-01); the
    # maintainer's choice to write "。"
    'post_processing.collapse_punctuation': True,
    'post_processing.exclamation_to_period': True,
    # a space between Chinese and Latin letters or digits, the Taiwan way of writing
    'post_processing.cjk_latin_spacing': True,
    # Simplified characters to Traditional, no other vocabulary
    'post_processing.opencc_config': 's2tw',
    # words that OpenCC changes although they were said as they are
    'post_processing.opencc_keep': ['文件', '參數', '函數', '權限', '類型', '設備'],
    # the 修正 page lists the logged dictations, so some are kept, and not without end
    'misc.save_recordings': 500,
}


def differences(built):
    """{setting: value} of the portable settings in which the built file differs from the defaults."""
    config_upgrade.upgrade(built)
    defaults = config_models.Config().model_dump()
    out = {}
    for keys in config_review.portable_paths():
        value = config_models.lookup(built, keys, config_review.MISSING)
        if value is not config_review.MISSING and not config_review.same(
                keys, value, config_models.lookup(defaults, keys)):
            out['.'.join(keys)] = value
    return out


class TheShippedFile(unittest.TestCase):
    def test_the_windows_installers(self):
        self.assertEqual(differences(windows.build_config()), MEANT)

    def test_the_linux_appimages(self):
        self.assertEqual(differences(linux.build_config()), MEANT)


if __name__ == '__main__':
    unittest.main()
