# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows version resource of WhisperNib.exe (#44 step 3, A6): Task Manager, the file's
Properties and the taskbar show FileDescription / ProductName, so the renamed program reads
"WhisperNib" there.

whisperwriter.spec writes version_text() to a file and passes it to EXE(version=...), the
documented PyInstaller input: a Python expression building
PyInstaller.utils.win32.versioninfo.VSVersionInfo. Standard library only, testable off Windows.
"""
import re

PRODUCT = 'WhisperNib'
EXE_NAME = PRODUCT + '.exe'
COMPANY = 'iblislin'
COPYRIGHT = 'Copyright 2026 Iblis Lin'

_VERSION = re.compile(r'(\d+)\.(\d+)\.(\d+)(?:-rc\.\d+)?')


def numeric(version):
    """'0.2.2-rc.1' -> (0, 2, 2, 0): the fixed part of the resource is four integers."""
    m = _VERSION.fullmatch(version)
    if not m:
        raise ValueError(f'version {version!r} is not x.y.z or x.y.z-rc.N')
    return tuple(int(g) for g in m.groups()) + (0,)


def strings(version):
    """The StringFileInfo table: the names Windows shows."""
    return {
        'CompanyName': COMPANY,
        'FileDescription': PRODUCT,
        'FileVersion': version,
        'InternalName': PRODUCT,
        'LegalCopyright': COPYRIGHT,
        'OriginalFilename': EXE_NAME,
        'ProductName': PRODUCT,
        'ProductVersion': version,
    }


def version_text(version):
    """The version file PyInstaller reads (repr() quotes every string safely)."""
    nums = numeric(version)
    table = ',\n            '.join(f'StringStruct({k!r}, {v!r})' for k, v in strings(version).items())
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums!r}, prodvers={nums!r}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
        StringTable('040904B0', [
            {table}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
