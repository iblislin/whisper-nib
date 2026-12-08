# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Motion helpers: CSS easing curves for Qt animations and the platform's reduced-motion setting.

Self-contained like the rest of the package: PySide6 and the standard library only.
"""
import shutil
import subprocess
import sys

from PySide6.QtCore import QEasingCurve, QPointF


def cubic_bezier_curve(x1, y1, x2, y2):
    """A QEasingCurve that is CSS `cubic-bezier(x1, y1, x2, y2)`: the spline from (0, 0) to
    (1, 1) with those two control points (tokens.EASE_IN_OUT is one such tuple)."""
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1.0, 1.0))
    return curve


def _windows_client_animations():
    """True / False: Windows' 「Show animations in Windows」 (SPI_GETCLIENTAREAANIMATION)."""
    import ctypes
    from ctypes import wintypes
    spi_getclientareaanimation = 0x1042
    enabled = wintypes.BOOL()
    if not ctypes.windll.user32.SystemParametersInfoW(
            spi_getclientareaanimation, 0, ctypes.byref(enabled), 0):
        return None
    return bool(enabled.value)


def _gnome_animations():
    """True / False from GNOME's `enable-animations` (the Settings accessibility switch), None
    when gsettings is missing or does not answer."""
    exe = shutil.which('gsettings')
    if exe is None:
        return None
    try:
        out = subprocess.run([exe, 'get', 'org.gnome.desktop.interface', 'enable-animations'],
                             capture_output=True, text=True, timeout=1, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    answer = out.stdout.strip()
    return {'true': True, 'false': False}.get(answer) if out.returncode == 0 else None


def client_animations_enabled():
    """Whether the desktop asks for animations: True, False, or None when this platform
    does not say (Qt has no reduced-motion hint of its own, as of 6.12)."""
    try:
        if sys.platform == 'win32':
            return _windows_client_animations()
        if sys.platform.startswith('linux'):
            return _gnome_animations()
    except Exception:       # a platform probe must never break a click
        return None
    return None


def animations_reduced():
    """True when the user turned animations off in the system settings; an unknown answer
    animates (the setting is opt-out)."""
    return client_animations_enabled() is False
