# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Importing the package (`python -m unittest tests.test_x`, `discover -s tests -t .`) moves HOME
and the XDG folders into a throwaway directory before any test module runs, so no test can
write the user's real WhisperWriter / WhisperNib folder (see user_dirs_sandbox).

The parallel runner imports the modules as top-level `test_x` and sets the same sandbox in each
shard's environment instead.
"""
from . import user_dirs_sandbox

user_dirs_sandbox.install()
