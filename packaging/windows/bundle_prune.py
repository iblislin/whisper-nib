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
    # #15: Qt's own OpenSSL. The PySide6 wheel ships libssl-3-x64.dll / libcrypto-3-x64.dll
    # for Qt's TLS backend plugin, which loads them with LoadLibrary; nothing imports them
    # (in 0.2.3 the only static importer of libcrypto-3-x64 is libssl-3-x64). The app uses
    # QtNetwork only for QLocalServer/QLocalSocket, which never touch TLS. Python's own
    # libssl-3.dll / libcrypto-3.dll (imported by _ssl.pyd and _hashlib.pyd; the updater and
    # the model download are HTTPS through urllib + truststore) do not match these prefixes.
    'libssl-3-x64', 'libcrypto-3-x64',
)

# Qt plugin folders dropped whole (only below a 'plugins' folder).
DROP_PLUGIN_DIRS = (
    'qmltooling', 'sqldrivers', 'designer', 'virtualkeyboard', 'platforminputcontexts',
    'generic', 'networkinformation',
    # #15: the TLS backends (openssl, schannel, cert-only) behind QSslSocket, which the app
    # never creates; qopensslbackend.dll is what would load the -x64 OpenSSL above.
    'tls',
)

# #15: build and command line artefacts of the opencc wheel, dropped by path prefix. The app
# converts through the opencc_clib extension module and the dictionaries in clib/share (a
# frozen build always uses the package, transcription.convert_with_opencc, never the opencc
# command), so the CLI executables, the C++ headers and the static libraries with their cmake
# and pkg-config files are never read. The static opencc.lib alone is 5.7 MB.
DROP_TREES = (
    'opencc/clib/bin/', 'opencc/clib/include/', 'opencc/clib/lib/',
)


def keep(dest):
    """False for a bundle entry the app never loads."""
    dest = dest.replace('\\', '/').lower()
    name = dest.rsplit('/', 1)[-1]
    if any(name.startswith(p) for p in DROP_BINARIES):
        return False
    parts = dest.split('/')
    if 'plugins' in parts and any(d in parts for d in DROP_PLUGIN_DIRS):
        return False
    return not any(dest.startswith(t) for t in DROP_TREES)
