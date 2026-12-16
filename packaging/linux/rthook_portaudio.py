# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
PyInstaller run-time hook of the AppImage (#33): make `sounddevice` load the bundled PortAudio.

sounddevice asks ctypes.util.find_library('portaudio') and loads what that names. On Linux that
function asks ldconfig, so it finds the host's PortAudio or nothing, never the bundle's. Only
this one name is answered here; every other lookup (libX11 in ui/rec_indicator.py) is the host's.
"""


def _install():
    import ctypes.util
    import os
    import sys
    bundled = os.path.join(sys._MEIPASS, 'libportaudio.so.2')
    find_library = ctypes.util.find_library

    def find(name):
        return bundled if name == 'portaudio' else find_library(name)

    ctypes.util.find_library = find


_install()
del _install
