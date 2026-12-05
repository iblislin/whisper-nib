# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one fact the running app and `bin/whisper-correct` must agree on: the socket name.

Kept in a module of its own, with no Qt import, so the tiny client script can read it
without loading the application. Two copies of this expression in two files would
drift the first time one of them is edited.
"""
import os

# Overridable so a test instance never collides with the real service.
IPC_NAME_ENV = 'WHISPERWRITER_IPC_NAME'


def ipc_name():
    """Per-user local-socket name; the uid keeps two logins on one box apart."""
    # Windows has no os.getuid; the user name serves the same purpose there.
    user = os.getuid() if hasattr(os, 'getuid') else os.environ.get('USERNAME', 'user')
    return os.environ.get(IPC_NAME_ENV) or f'whisperwriter-{user}'
