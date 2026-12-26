# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
LICENSING.md's promise, from 0.2.0-rc.8 on: the program is Apache-2.0, every source file carries
the exact two-line Apache-2.0 header, LICENSE is the unmodified Apache License 2.0, and no
upstream (savbell/whisper-writer, GPL-3.0) file or licence text is left as the program's own.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_licensing
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import os
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HEADER = ('Copyright 2026 Iblis Lin <iblis@apache.org>', 'SPDX-License-Identifier: Apache-2.0')

# What counts as a source file that must carry the header: by extension, by name, or by living
# in a folder of executables (bin/ and libexec/ have no extension).
SOURCE_SUFFIXES = ('.py', '.pyw', '.sh', '.ps1', '.wxs', '.yml', '.rs')
SOURCE_NAMES = ('Dockerfile',)
SOURCE_FOLDERS = ('bin/', 'libexec/')

# Until 0.2.0-rc.8 some files were deliberately untagged (GPL-3.0 only, or borderline); the
# tuple is empty now and the test below keeps it that way.
UNTAGGED_SOURCE = ()

# The eval set's sentence script and term list: the user's own text data, not source.
EVAL_SET_DATA = ('src/whisperwriter/evalset/read_script.txt', 'src/whisperwriter/evalset/terms.txt')

APACHE_2_0_SHA256 = 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'


def tracked_text_files():
    out = subprocess.run(['git', '-C', REPO, 'ls-files'], capture_output=True, text=True, check=True).stdout
    for rel in out.split('\n'):
        if not rel or rel.startswith('recordings/') or rel in EVAL_SET_DATA:
            continue
        try:
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                yield rel, f.read()
        except (UnicodeDecodeError, OSError):
            continue    # binary (png, gif, wav, ico)


def header_lines(text):
    """The first lines after an optional shebang / XML declaration, comment markers stripped."""
    lines = text.split('\n')
    start = 1 if lines and (lines[0].startswith('#!') or lines[0].startswith('<?xml')) else 0
    out = []
    for line in lines[start:start + 2]:
        for prefix, suffix in (('# ', ''), ('// ', ''), ('<!-- ', ' -->')):
            if line.startswith(prefix) and line.endswith(suffix):
                out.append(line[len(prefix):len(line) - len(suffix)])
                break
        else:
            out.append(None)
    return tuple(out)


class Headers(unittest.TestCase):
    def test_every_spdx_file_has_exactly_the_header_in_place(self):
        # a file counts as tagged when a line STARTS with a comment marker and the SPDX tag
        # (LICENSING.md quotes the header indented inside a code fence; that is not a tag)
        tagged = [(rel, text) for rel, text in tracked_text_files()
                  if any(line.startswith(('# SPDX', '// SPDX', '<!-- SPDX')) for line in text.split('\n'))]
        self.assertGreater(len(tagged), 50, 'control: the sweep finds the tagged files')
        for rel, text in tagged:
            self.assertEqual(header_lines(text), HEADER, rel)

    def test_shebang_stays_the_first_line(self):
        with open(os.path.join(REPO, 'bin', 'whisperwriter'), encoding='utf-8') as f:
            self.assertEqual(f.readline().rstrip('\n'), '#!/bin/sh')
        with open(os.path.join(REPO, 'packaging', 'windows', 'ci.py'), encoding='utf-8') as f:
            self.assertEqual(f.readline().rstrip('\n'), '#!/usr/bin/env python3')

    def test_every_source_file_is_tagged(self):
        rels = subprocess.run(['git', '-C', REPO, 'ls-files'], capture_output=True, text=True,
                              check=True).stdout.split('\n')
        sources = [rel for rel in rels if rel and rel not in UNTAGGED_SOURCE
                   and (rel.endswith(SOURCE_SUFFIXES) or os.path.basename(rel) in SOURCE_NAMES
                        or rel.startswith(SOURCE_FOLDERS))]
        self.assertGreater(len(sources), 150, 'control: the sweep finds the source files')
        for rel in ('src/whisperwriter/main.py', 'src/whisperwriter/utils.py', 'tools/keyprobe.py', 'server/server.py', 'bin/whisperwriter'):
            self.assertIn(rel, sources, 'control: ' + rel)
        untagged = []
        for rel in sources:
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                if header_lines(f.read()) != HEADER:
                    untagged.append(rel)
        self.assertEqual(untagged, [])

    def test_the_untagged_exceptions_are_gone(self):
        self.assertEqual(UNTAGGED_SOURCE, ())

    def test_new_source_files_are_tagged(self):
        for rel in ('src/whisperwriter/updater.py', 'src/whisperwriter/whispercpp_backend.py', 'packaging/windows/ci.py',
                    '.github/workflows/windows-msi.yml', 'packaging/windows/WhisperWriter.wxs',
                    'tools/replay.py', 'tools/gpu-train/launch_r4.sh', 'bin/whisper-correct',
                    # rc.4 wave E: written from scratch in place of upstream's windows
                    'src/whisperwriter/ui/window_base.py', 'src/whisperwriter/ui/app_window.py', 'src/whisperwriter/app_info.py',
                    'src/whisperwriter/diagnostics.py', 'packaging/windows/notices.py',
                    # rc.5 item 15: the tray menu, rewritten clean-room out of main.py
                    'src/whisperwriter/tray.py',
                    # rc.8: rewritten clean-room from the behavioural specifications
                    'src/whisperwriter/main.py',
                    # #17: the dependency manifest that replaced requirements.txt
                    'pyproject.toml',
                    'tools/export_ios_settings.py',
                    # rc.5 item 19: rewritten clean-room from the app and the release notes
                    'README.md', 'README.en.md', 'CHANGELOG.md',
                    'tests/test_windows_default_config.py', 'packaging/windows/whisperwriter.spec'):
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                self.assertEqual(header_lines(f.read()), HEADER, rel)


class Texts(unittest.TestCase):
    def test_apache_license_is_the_unmodified_text(self):
        with open(os.path.join(REPO, 'LICENSE'), 'rb') as f:
            data = f.read()
        self.assertEqual(len(data), 11358)
        self.assertEqual(hashlib.sha256(data).hexdigest(), APACHE_2_0_SHA256)

    def test_there_is_one_licence_file_and_it_is_not_the_gpl(self):
        self.assertFalse(os.path.exists(os.path.join(REPO, 'LICENSE-APACHE')))
        with open(os.path.join(REPO, 'LICENSE'), encoding='utf-8') as f:
            self.assertNotIn('GNU GENERAL PUBLIC LICENSE', f.read())

    def test_the_gpl_text_that_ships_is_the_one_the_lgpl_builds_on(self):
        # THIRD_PARTY_NOTICES quotes the LGPL-3.0 of PySide6 and pynput, which incorporates GPL-3.0
        folder = os.path.join(REPO, 'packaging', 'windows', 'licenses')
        with open(os.path.join(folder, 'GPL-3.0.txt'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('GNU GENERAL PUBLIC LICENSE', text)
        self.assertIn('Version 3, 29 June 2007', text)
        self.assertGreater(len(text), 30000)
        with open(os.path.join(folder, 'LGPL-3.0.txt'), encoding='utf-8') as f:
            self.assertIn('GNU LESSER GENERAL PUBLIC LICENSE', f.read())

    def test_notice_credits_the_origin_and_says_what_stays_gpl(self):
        with open(os.path.join(REPO, 'NOTICE'), encoding='utf-8') as f:
            text = f.read()
        for needle in ('Copyright 2026 Iblis Lin', 'Apache License, Version 2.0', 'savbell/whisper-writer',
                       '0.2.0-rc.8', 'GPL-3.0'):
            self.assertIn(needle, text, needle)

    def test_licensing_md_states_the_header_and_the_third_parties(self):
        with open(os.path.join(REPO, 'LICENSING.md'), encoding='utf-8') as f:
            text = f.read()
        for line in HEADER:
            self.assertIn('# ' + line, text)
        for needle in ('GPL-3.0', 'Apache-2.0', 'PySide6', 'LGPL-3.0', 'whisper.cpp', 'MIT', 'OpenCC',
                       'whisper-large-v3-turbo', '繁體中文', 'English', '0.2.0-rc.8', 'NOTICE'):
            self.assertIn(needle, text, needle)
        self.assertNotIn('LICENSE-APACHE', text)

    def test_the_readmes_say_apache_and_name_the_switch_over(self):
        for name in ('README.md', 'README.en.md'):
            with open(os.path.join(REPO, name), encoding='utf-8') as f:
                text = f.read()
            self.assertIn('Apache-2.0', text, name)
            self.assertIn('0.2.0-rc.8', text, name)
            self.assertNotIn('LICENSE-APACHE', text, name)


if __name__ == '__main__':
    unittest.main()
