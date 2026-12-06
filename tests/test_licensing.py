# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
LICENSING.md's promise: files written from scratch in this fork carry the exact two-line
Apache-2.0 header, files derived from upstream (savbell/whisper-writer, GPL-3.0) carry none,
and LICENSE-APACHE is the unmodified Apache License 2.0.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_licensing
"""
import hashlib
import os
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HEADER = ('Copyright 2026 Iblis Lin <iblis@apache.org>', 'SPDX-License-Identifier: Apache-2.0')

# Files that exist in upstream (merge-base 370333b) and were modified here: GPL-3.0 only.
UPSTREAM_DERIVED = (
    # (tests/fixtures/config_schema_rc3.yaml was replaced in rc.8 by data without upstream text;
    # run.py, src/main.py and src/utils.py were rewritten clean-room in rc.8, #2;
    # src/ui/base_window.py and src/ui/main_window.py were removed in rc.4 wave E, unread;
    # src/ui/window_base.py and src/ui/app_window.py are new, written from a description;
    # src/transcription.py and src/result_thread.py were rewritten clean-room, #2;
    # src/ui/status_window.py was removed in rc.5 item 10;
    # src/ui/settings_window.py was rewritten clean-room in rc.5 item 14)
)
# (tests/test_windows_default_config.py and packaging/windows/whisperwriter.spec were untagged
# until rc.8, #5: the first re-implemented upstream's merge helpers, rewritten since; both ours.)
BORDERLINE_UNTAGGED = ()

APACHE_2_0_SHA256 = 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30'


def tracked_text_files():
    out = subprocess.run(['git', '-C', REPO, 'ls-files'], capture_output=True, text=True, check=True).stdout
    for rel in out.split('\n'):
        if not rel or rel.startswith(('recordings/', 'eval/')):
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

    def test_upstream_files_are_not_tagged(self):
        for rel in UPSTREAM_DERIVED + BORDERLINE_UNTAGGED:
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                self.assertNotIn('SPDX-License-Identifier', f.read(), rel)

    def test_new_source_files_are_tagged(self):
        for rel in ('src/updater.py', 'src/whispercpp_backend.py', 'packaging/windows/ci.py',
                    '.github/workflows/windows-msi.yml', 'packaging/windows/WhisperWriter.wxs',
                    'start-whisperwriter.ps1', 'tools/gpu-train/launch_r4.sh', 'bin/whisper-correct',
                    # rc.4 wave E: written from scratch in place of upstream's windows
                    'src/ui/window_base.py', 'src/ui/app_window.py', 'src/app_info.py',
                    'src/diagnostics.py', 'packaging/windows/notices.py',
                    # rc.5 item 15: the tray menu, rewritten clean-room out of main.py
                    'src/tray.py',
                    # rc.8: rewritten clean-room from the behavioural specifications
                    'run.py', 'src/main.py', 'requirements.txt',
                    'tools/export_ios_settings.py',
                    # rc.5 item 19: rewritten clean-room from the app and the release notes
                    'README.md', 'README.en.md', 'CHANGELOG.md',
                    'tests/test_windows_default_config.py', 'packaging/windows/whisperwriter.spec'):
            with open(os.path.join(REPO, rel), encoding='utf-8') as f:
                self.assertEqual(header_lines(f.read()), HEADER, rel)


class Texts(unittest.TestCase):
    def test_apache_license_is_the_unmodified_text(self):
        with open(os.path.join(REPO, 'LICENSE-APACHE'), 'rb') as f:
            data = f.read()
        self.assertEqual(len(data), 11358)
        self.assertEqual(hashlib.sha256(data).hexdigest(), APACHE_2_0_SHA256)

    def test_licensing_md_states_the_header_and_the_third_parties(self):
        with open(os.path.join(REPO, 'LICENSING.md'), encoding='utf-8') as f:
            text = f.read()
        for line in HEADER:
            self.assertIn('# ' + line, text)
        for needle in ('GPL-3.0', 'Apache-2.0', 'PySide6', 'LGPL-3.0', 'whisper.cpp', 'MIT', 'OpenCC',
                       'whisper-large-v3-turbo', '繁體中文', 'English'):
            self.assertIn(needle, text, needle)


if __name__ == '__main__':
    unittest.main()
