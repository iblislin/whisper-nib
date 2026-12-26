# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`python -m whisperwriter`: the name of the package until 0.4.x (#377), kept for a service file or a script that
somebody wrote, and for a program of the old version that restarts itself after `git pull`. It starts `whispernib`
exactly as `python -m whispernib` does, and nothing else is imported here first
(.claude/rules/startup-fast-paths.md). `import whisperwriter.x` does not work any more.

main.py writes the note into the log as soon as that is open. It gets it as a global of its own: a variable of the
environment would reach the program that a restart starts, which has the new name.
"""
import runpy

NOTE = '`python -m whisperwriter` is the old name of this command: write `python -m whispernib`.'

if __name__ == '__main__':
    runpy.run_module('whispernib.main', {'_COMMAND_NOTE': NOTE}, run_name='__main__', alter_sys=True)
