# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Which kind of desktop session this is."""
import os


def is_wayland(environ=None):
    """Whether this is a Wayland session, also when Qt itself runs on XWayland."""
    environ = os.environ if environ is None else environ
    session = (environ.get('XDG_SESSION_TYPE') or '').lower()
    return session == 'wayland' or (session != 'x11' and bool(environ.get('WAYLAND_DISPLAY')))
