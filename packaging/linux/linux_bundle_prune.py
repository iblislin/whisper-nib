# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which files PyInstaller collects that the AppImage does not carry (#33, docs/linux-appimage.md).

whispernib.spec filters Analysis.binaries and Analysis.datas through keep(), as the Windows spec
does with packaging/windows/bundle_prune.py. Its rules live here so that
tests/test_linux_packaging.py can check them. Standard library only.

HOST_LIBRARIES are the ones a desktop always has and whose bundled copy would do harm: they talk
to something of the host (the graphics driver, the sound server's ALSA plugins, the font
configuration, the session bus) or are loaded into this process by a host library that needs the
host's, possibly newer, version (libstdc++ for Mesa). check_bundle.py fails the build when the
bundle needs a library that is neither in it nor listed here.
"""

# SONAME prefixes
HOST_LIBRARIES = (
    # the C and C++ runtimes; the glibc floor decides where the AppImage runs
    'ld-linux', 'libc.so', 'libm.so', 'libdl.so', 'libpthread.so', 'librt.so', 'libutil.so',
    'libresolv.so', 'libcrypt.so', 'libstdc++.so', 'libgcc_s.so',
    # graphics: libglvnd and the driver behind it. libQt6Gui links libEGL even though a Widgets
    # program never opens a GL context
    'libGL.so', 'libGLX.so', 'libGLdispatch.so', 'libOpenGL.so', 'libEGL.so', 'libdrm.so',
    'libgbm.so', 'libvulkan.so',
    # X11 / Wayland client libraries and the bus: part of every desktop session
    'libX11.so', 'libX11-xcb.so', 'libxcb.so', 'libXau.so', 'libXdmcp.so',
    'libwayland-', 'libdbus-1.so',
    # text: must match the host's /etc/fonts
    'libfontconfig.so', 'libfreetype.so',
    # GLib: loaded into the process by the host's libraries as well
    'libglib-2.0.so', 'libgthread-2.0.so', 'libgobject-2.0.so', 'libgio-2.0.so', 'libgmodule-2.0.so',
    # ALSA: its pipewire / pulse plugins are the host's and match the host's library
    'libasound.so',
    # Kerberos, which libQt6Network links: reads the host's /etc/krb5.conf and plugins, and
    # curl, CUPS and the SSH client bring it to every desktop
    'libgssapi_krb5.so',
    # low-level libraries of every distribution
    'libz.so', 'libmvec.so',
)

# Qt plugin folders dropped whole. Kept, unlike on Windows: platforminputcontexts (ibus, which
# fcitx5 speaks too, and compose).
DROP_PLUGIN_DIRS = (
    'qmltooling', 'sqldrivers', 'designer', 'virtualkeyboard', 'generic', 'networkinformation',
    'egldeviceintegrations', 'xcbglintegrations',
    # QSslSocket is never created (packaging/windows/bundle_prune.py, #15)
    'tls',
    # the OpenGL buffer sharing of the Wayland plugin; a raster window uses wl_shm
    'wayland-graphics-integration-client', 'wayland-graphics-integration-server',
)
DROP_PLUGINS = (
    # it would load the host's GTK 3 into the process; the portal theme gives the file dialog
    'libqgtk3.so',
    # needs libqtvirtualkeyboard's QML stack
    'libqtvirtualkeyboardplugin.so',
    # platforms no desktop session uses
    'libqeglfs.so', 'libqlinuxfb.so', 'libqvkkhrdisplay.so', 'libqvnc.so', 'libqminimalegl.so',
    'libqminimal.so', 'libqwayland-brcm-egl.so', 'libqwayland-egl.so',
)
DROP_QT_LIBRARIES = (
    'libqt6quick', 'libqt6qml', 'libqt6pdf', 'libqt6opengl', 'libqt6virtualkeyboard',
    'libqt6designer', 'libqt6sql', 'libqt6help', 'libqt6uitools', 'libqt6eglfs',
    'libqt6wlshellintegration-server', 'libqt6waylandcompositor',
)
# as packaging/windows/bundle_prune.py (#15): build artefacts of the opencc wheel
DROP_TREES = ('opencc/clib/bin/', 'opencc/clib/include/', 'opencc/clib/lib/')


# Where a library of the build container (Ubuntu), as opposed to one of a wheel, comes from
SYSTEM_FOLDERS = ('/lib/', '/usr/lib/', '/lib64/', '/usr/lib64/')


def needed_by(path):
    """The SONAMEs an ELF file asks for."""
    import re
    import subprocess
    text = subprocess.run(['objdump', '-p', path], capture_output=True, text=True).stdout
    return re.findall(r'^\s+NEEDED\s+(\S+)', text, re.M)


def drop_orphans(entries, needed=needed_by):
    """
    PyInstaller's binaries [(dest, source, kind)] without the Ubuntu libraries that nothing left in
    the list needs: they came in as dependencies of a library or plugin that keep() removed
    (GLib alone brings libmount, libselinux, libblkid and libpcre).
    """
    by_name = {e[0].rsplit('/', 1)[-1]: e for e in entries if e[1].startswith(SYSTEM_FOLDERS)}
    kept = [e for e in entries if not e[1].startswith(SYSTEM_FOLDERS)]
    queue, reached = [e[1] for e in kept], set()
    while queue:
        for name in needed(queue.pop()):
            if name in by_name and name not in reached:
                reached.add(name)
                queue.append(by_name[name][1])
    return [e for e in entries
            if not e[1].startswith(SYSTEM_FOLDERS) or e[0].rsplit('/', 1)[-1] in reached]


def is_host_library(name):
    """Whether the AppImage leaves the library `name` (a SONAME) to the host."""
    return name.startswith(HOST_LIBRARIES)


def keep(dest):
    """False for a bundle entry the AppImage does not carry."""
    parts = dest.split('/')
    name, lowered = parts[-1], parts[-1].lower()
    if '.so' in name and is_host_library(name):
        return False
    if lowered.startswith(DROP_QT_LIBRARIES):
        return False
    if 'plugins' in parts and (name in DROP_PLUGINS
                               or any(d in parts for d in DROP_PLUGIN_DIRS)):
        return False
    return not dest.lower().startswith(DROP_TREES)
