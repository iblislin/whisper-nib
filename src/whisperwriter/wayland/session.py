# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Which kind of desktop session this is."""
import os


def is_wayland(environ=None):
    """Whether this is a Wayland session, also when Qt itself runs on XWayland."""
    environ = os.environ if environ is None else environ
    session = (environ.get('XDG_SESSION_TYPE') or '').lower()
    return session == 'wayland' or (session != 'x11' and bool(environ.get('WAYLAND_DISPLAY')))


def is_gnome(environ=None):
    """Whether the desktop is GNOME (XDG_CURRENT_DESKTOP lists it, e.g. 'ubuntu:GNOME')."""
    environ = os.environ if environ is None else environ
    return 'GNOME' in (environ.get('XDG_CURRENT_DESKTOP') or '').upper().split(':')


def prefer_xwayland(environ=None):
    """In a Wayland session with XWayland, run Qt's windows on XWayland (#180): sets
    QT_QPA_PLATFORM to 'xcb' and returns it, or returns None and changes nothing. A platform the
    user chose wins. Call before anything creates a QGuiApplication.

    With Qt's own Wayland plugin the REC label takes the focus when it opens, and a dictation is then
    judged `own-window` and not pasted: Wayland has no way to show a window that is never focused
    (measured on GNOME 51, tools/gnome-test: Tool and SplashScreen windows are focused, ToolTip and
    Popup are not shown at all without a parent window). On XWayland the label is an override-redirect
    window, as on X11. packaging/linux/AppRun makes the same choice for the AppImage."""
    environ = os.environ if environ is None else environ
    if environ.get('QT_QPA_PLATFORM') or not is_wayland(environ) or not environ.get('DISPLAY'):
        return None
    environ['QT_QPA_PLATFORM'] = 'xcb'
    return 'xcb'


def can_place_windows(environ=None):
    """Whether the program can put a window where it wants (#254, the status window's free place):
    not in a Wayland session whose Qt does not run on XWayland. Ask after prefer_xwayland()."""
    environ = os.environ if environ is None else environ
    if not is_wayland(environ):
        return True
    platform = (environ.get('QT_QPA_PLATFORM') or '').split(';')[0].split(':')[0]
    return platform == 'xcb'


def windows_on(platform_name, environ=None):
    """In a Wayland session, what this program's windows run on: 'xwayland' or 'wayland', from
    QGuiApplication.platformName(). None in any other session and for any other platform (#236)."""
    if not is_wayland(environ):
        return None
    return {'xcb': 'xwayland', 'wayland': 'wayland'}.get(platform_name)
