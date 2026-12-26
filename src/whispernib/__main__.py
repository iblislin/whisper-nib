# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`python -m whisperwriter`: the program's entry point from source (bin/whisperwriter, #18).

whisperwriter.main is run as `__main__`, so its `if __name__ == '__main__'` block -- the
single-instance claim before the heavy imports, the headless modes, the app -- behaves exactly as
it did when main.py was a script at the top of src/. Nothing else is imported here first (#57).
The frozen Windows build names whisperwriter/main.py as its script directly and does not come through here
(packaging/windows/whisperwriter.spec).
"""
import runpy

runpy.run_module('whisperwriter.main', run_name='__main__', alter_sys=True)
