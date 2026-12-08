# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
WhisperNib (formerly WhisperWriter zh-TW): the application package (#18). The package keeps its
import name `whisperwriter` (docs/project-rename-design.md, A21).

Start it with `python -m whisperwriter` with src/ on the path (bin/whispernib does this).

This file must stay empty of imports: `python -m whisperwriter` imports it before the
single-instance claim at the top of whisperwriter.main, and a second launch that only wakes the
running copy must load nothing heavy (#57, .claude/rules/startup-fast-paths.md).
"""
