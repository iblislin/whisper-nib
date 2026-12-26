# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
WhisperNib (formerly WhisperWriter zh-TW): the application package (#18). It was called
`whisperwriter` until 0.4.x (#377); what keeps the old name is listed in tools/old_names.toml.

Start it with `python -m whispernib` with src/ on the path (bin/whispernib does this).

This file must stay empty of imports: `python -m whispernib` imports it before the
single-instance claim at the top of whispernib.main, and a second launch that only wakes the
running copy must load nothing heavy (#57, .claude/rules/startup-fast-paths.md).
"""
