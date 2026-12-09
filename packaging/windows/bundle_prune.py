# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which files PyInstaller collects that the frozen app never loads (#15, docs/windows-msi.md).

whisperwriter.spec filters Analysis.binaries and Analysis.datas through keep(). The rules
live here, not in the spec, so that tests/test_windows_ci.py can check them off Windows
against the file list of a real MSI. Standard library only.

A path is the entry's destination inside the bundle's _internal folder, as PyInstaller
records it ('PySide6\\plugins\\tls\\qopensslbackend.dll'); either separator is accepted and
the match is case-insensitive.
"""

# File names dropped by prefix.
DROP_BINARIES = (
    # A Widgets app paints with the raster engine, so the ~20 MB software OpenGL fallback is
    # dead weight, and the Quick/Qml/Pdf/... DLLs only arrive as dependencies of plugins we do
    # not need.
    'opengl32sw.dll', 'd3dcompiler_47.dll',
    'qt6quick', 'qt6qml', 'qt6pdf', 'qt6opengl', 'qt6virtualkeyboard', 'qt6designer',
    'qt6sql', 'qt6help', 'qt6uitools',
)

# Qt plugin folders dropped whole (only below a 'plugins' folder).
DROP_PLUGIN_DIRS = (
    'qmltooling', 'sqldrivers', 'designer', 'virtualkeyboard', 'platforminputcontexts',
    'generic', 'networkinformation',
)


def keep(dest):
    """False for a bundle entry the app never loads."""
    dest = dest.replace('\\', '/').lower()
    name = dest.rsplit('/', 1)[-1]
    if any(name.startswith(p) for p in DROP_BINARIES):
        return False
    parts = dest.split('/')
    return not ('plugins' in parts and any(d in parts for d in DROP_PLUGIN_DIRS))
