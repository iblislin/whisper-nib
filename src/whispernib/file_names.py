# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A name that every file system of ours takes. A transcript of a recording is named after the program
and the time, `14:05` in it, which Windows refuses in a file or folder name.
"""
import re

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# devices of Windows, whatever extension follows
_RESERVED = re.compile(r'^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(COM|LPT)[0-9¹²³]) *(\.|$)', re.IGNORECASE)


def valid_name(name):
    """`name`, one part of a path, as Windows takes it: a forbidden character becomes `-`, a dot or a
    space at the end goes, a device's name gets `_` in front."""
    name = _FORBIDDEN.sub('-', name).rstrip('. ')
    if not name:
        return '_'
    return f'_{name}' if _RESERVED.match(name) else name
