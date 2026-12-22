# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 17: the zh-TW word for the hotwords setting is 「自訂詞彙（hotwords）」 everywhere the
user reads it (the translation catalogue and the docs), not the earlier 「熱詞」.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rc5_wording
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import glob
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import i18n  # noqa: E402

OLD, NEW = '熱詞', '自訂詞彙（hotwords）'
CONTEXT = 'config:model_options.common.hotwords'


class HotwordsWording(unittest.TestCase):
    def test_the_compiled_catalogue_gives_the_new_label(self):
        self.assertEqual(i18n.translate_in('zh_TW', CONTEXT, 'Hotwords'), NEW)

    def test_the_old_word_is_gone_from_user_facing_files(self):
        files = (glob.glob(os.path.join(REPO, 'translations', '*.ts'))
                 + glob.glob(os.path.join(REPO, 'src', '**', '*.py'), recursive=True)
                 + glob.glob(os.path.join(REPO, 'README*'))
                 + [p for p in glob.glob(os.path.join(REPO, 'docs', '**', '*.md'), recursive=True)
                    if not p.endswith('rc5-plan.md')])       # the plan quotes the old word
        self.assertGreater(len(files), 20, 'control: the sweep found the files')
        hits = []
        for path in files:
            with open(path, encoding='utf-8') as f:
                if OLD in f.read():
                    hits.append(os.path.relpath(path, REPO))
        self.assertEqual(hits, [])


if __name__ == '__main__':
    unittest.main()
