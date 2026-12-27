# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#44 step 4: every name a person can read says WhisperNib; the old name stays only where it is a
deliberate exception (docs/project-rename-design.md, section C and the internal identifiers).

The sweep reads the SOURCE (string literals, not comments or docstrings) and the translation
catalogue, so a new "WhisperWriter" in a window title, a notification or a message fails here.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_product_name
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import app_info, tray, updater, update_ui  # noqa: E402
from whispernib.ui import app_window, correction_popup, status_page  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader  # noqa: E402

PACKAGE = os.path.join(REPO, 'src', 'whispernib')
OLD, NEW = 'WhisperWriter', 'WhisperNib'

# (file, the start of the literal) -> why the old name is still there. A literal that is
# not listed here, and contains the old name, fails the sweep.
ALLOWED_LITERALS = {
    ('app_info.py', 'This program is released under'):
        "the upstream credit: Sav Bell's WhisperWriter (C row of the design note)",
    ('app_paths.py', 'WhisperWriter'):
        'LEGACY_APP_DIR_NAME: the folder an existing install keeps (Q4)',
    ('correction_ipc.py', 'WhisperWriter'):
        'the lock and socket folder, never renamed (A15)',
    ('legacy_install.py', 'WhisperWriter-zhTW'): 'the old install folder, where the shim stands (Q3)',
    ('legacy_install.py', 'WhisperWriter.exe'): 'the old exe path, where the shim stands (Q3)',
    ('main.py', 'WhisperWriterApp.'): 'the class name in a thread-assertion label (internal)',
    ('updater.py', 'WhisperWriter-zhTW-'):
        'the old asset name, still read; releases had it up to 0.4.3 (A9, Q6, #470)',
}


def string_literals(path):
    """(line, text) of every string literal that is not a docstring."""
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                docstrings.add(id(body[0].value))
    return [(node.lineno, node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and id(node) not in docstrings]


def sources():
    for directory, _dirs, files in os.walk(PACKAGE):
        for name in sorted(files):
            if name.endswith('.py'):
                yield os.path.relpath(os.path.join(directory, name), PACKAGE), \
                    os.path.join(directory, name)


def allowed(rel, text):
    return any(rel == f and text.startswith(start) for f, start in ALLOWED_LITERALS)


class SourceSweep(unittest.TestCase):
    def test_control_the_scan_reads_literals_and_finds_the_new_name(self):
        found = [text for rel, path in sources() if rel == 'tray.py'
                 for _line, text in string_literals(path)]
        self.assertIn(NEW, found, 'a literal the scan must see (so the zeros below are real)')
        scanned = sum(1 for _ in sources())
        self.assertGreater(scanned, 50, 'the scan walked the package')

    def test_the_scan_flags_a_literal_of_the_old_name(self):
        tree = ast.parse('"""doc WhisperWriter"""\nTITLE = "WhisperWriter zh-TW"\n')
        flagged = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
                   and isinstance(n.value, str) and OLD in n.value]
        self.assertEqual(len(flagged), 2, 'the instrument sees both; only the docstring is skipped')

    def test_no_string_names_the_old_product_except_the_listed_ones(self):
        unexpected = [(rel, line, text[:60]) for rel, path in sources()
                      for line, text in string_literals(path)
                      if OLD in text and not allowed(rel, text)]
        self.assertEqual(unexpected, [], 'say WhisperNib, or list it in ALLOWED_LITERALS with a reason')

    def test_every_allowed_literal_is_still_there(self):
        used = {(rel, start) for rel, path in sources() for _line, text in string_literals(path)
                for f, start in ALLOWED_LITERALS if rel == f and text.startswith(start)}
        self.assertEqual(set(ALLOWED_LITERALS) - used, set(), 'stale allow-list entries')


class Catalogue(unittest.TestCase):
    def test_the_old_name_is_in_the_zh_tw_catalogue_only_as_the_upstream_credit(self):
        path = os.path.join(REPO, 'translations', 'whispernib_zh_TW.ts')
        with open(path, encoding='utf-8') as f:
            text = f.read()
        self.assertGreater(text.count(NEW), 10, 'the catalogue was read and names the product')
        lines = [line for line in text.splitlines() if OLD in line]
        self.assertTrue(lines, 'the credit sentence is there')
        for line in lines:
            self.assertTrue('savbell/whisper-writer' in line or 'Sav Bell' in line, line[:80])


# The READMEs are short (#312): their details are in these pages, which the checks follow.
GUIDES, ENGLISH_GUIDES = (
    sorted(os.path.join(folder, name) for name in os.listdir(os.path.join(REPO, folder))
           if name.startswith('guide-') and name.endswith('.md'))
    for folder in ('docs', os.path.join('docs', 'en')))

# A README line may name the old product only to explain the rename, a folder or file that the
# old name still has, or the upstream credit; these words mark such a line.
EXPLAINS_THE_OLD_NAME = ('改名', '升級', '舊', '以前', '原本', '原名', '沿用', 'upgrade', 'formerly',
                         'was called', 'older', 'old ', 'before', 'Sav Bell', 'savbell', 'keeps')


class Documents(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
            return f.read()

    def test_the_readmes_are_titled_with_the_new_name(self):
        for name in ('README.md', 'README.en.md'):
            with self.subTest(readme=name):
                title = next(line for line in self.read(name).splitlines() if line.startswith('# '))
                self.assertTrue(title.endswith(' WhisperNib'), title)

    def test_a_readme_names_the_old_product_only_to_explain_it(self):
        mentions = 0
        for name in ('README.md', 'README.en.md', *GUIDES, *ENGLISH_GUIDES,
                     os.path.join('packaging', 'windows', 'release-notes.md')):
            history = False         # the notes of releases up to 0.2.1 keep their original wording
            for number, line in enumerate(self.read(name).splitlines(), 1):
                if line.startswith('## '):
                    history = line.startswith('## 0.2.1 ') or (history and not line.startswith('## 下載'))
                if OLD in line and not history:
                    mentions += 1
                    with self.subTest(file=name, line=number):
                        self.assertTrue(any(word in line for word in EXPLAINS_THE_OLD_NAME), line[:100])
        self.assertGreater(mentions, 10, 'the scan read the rename explanations (control)')

    def test_every_uploaded_msi_is_named_in_the_release_notes_and_the_readmes(self):
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        try:
            import ci
        finally:
            sys.path.pop(0)
        notes = self.read('packaging', 'windows', 'release-notes.md')
        chinese = self.read('README.md') + ''.join(self.read(name) for name in GUIDES)
        english = self.read('README.en.md') + ''.join(self.read(name) for name in ENGLISH_GUIDES)
        for asset in ci.release_assets('0.2.2', True):
            if asset.endswith('.zip'):
                continue
            base = os.path.basename(asset)
            with self.subTest(asset=base):
                if not base.endswith('-f16.msi'):       # built below 0.2.1 only
                    self.assertIn(base.replace('0.2.2', '@VERSION@'), notes)
                self.assertIn(base.replace('0.2.2', '<版本>'), chinese)
                self.assertIn(base.replace('0.2.2', '<version>'), english)
        self.assertIn('WhisperNib-', self.read('README.md') + self.read('README.en.md'))


class Names(unittest.TestCase):
    """What a person reads: the title of every window and dialog, the tray, the About page."""

    def test_titles_and_labels(self):
        self.assertEqual(app_info.TITLE, 'WhisperNib')
        self.assertEqual(app_window.WINDOW_TITLE, 'WhisperNib')
        self.assertEqual(correction_popup.WINDOW_TITLE, 'WhisperNib correction')
        self.assertEqual(update_ui.DIALOG_TITLE, 'WhisperNib update')
        self.assertEqual(status_page.APP_NAME, 'WhisperNib')

    def test_the_tray_tooltip_is_built_in_one_place(self):
        self.assertEqual(tray.message_tooltip('x'), 'WhisperNib — x')
        self.assertEqual(tray.tray_tooltip('idle'), tray.message_tooltip('idle'))
        self.assertEqual(tray.loading_tooltip('loading'), tray.message_tooltip('loading'))

    def test_the_updater_introduces_itself_as_the_new_name(self):
        self.assertEqual(updater.USER_AGENT, 'WhisperNib-updater')

    def test_the_licence_files_of_the_install_are_named_after_the_new_name(self):
        self.assertEqual(app_info.LICENCE_FILES['apache'][0], 'WhisperNib-LICENSE.txt')

    def test_the_about_page_shows_the_new_name(self):
        page = app_window.AboutPage([('Version', '1')])
        labels = [w.text() for w in page.findChildren(QLabel) + page.findChildren(DividingHeader)]
        self.assertIn('WhisperNib', labels)
        for text in labels:
            if OLD in text:
                self.assertIn("Sav Bell's WhisperWriter", text, 'only the upstream credit may say it')


if __name__ == '__main__':
    unittest.main()
