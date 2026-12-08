# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A minimal PE32+ image with a resource section, for tests of whisperwriter.pe_resources and of
the CI steps that read a manifest (#79). Not a runnable executable: headers and one section,
nothing else.
"""
import struct

RT_MANIFEST = 24
SECTION_RVA = 0x1000
SECTION_RAW = 0x200


def pe_with_resources(resources, extra_sections=0):
    """
    PE bytes whose resource tree holds `resources`: a list of (type id, bytes), one name (id 1)
    and one language (0x409) each (the three-level tree a linker writes), in the order given.

    `extra_sections` puts that many empty sections in front of the resource one, so the
    RVA-to-file-offset step is exercised with a section that is not the first.
    """
    # resource tree: root dir -> per type: names dir -> languages dir -> data entry
    count = len(resources)
    blocks = []                                   # (offset, bytes), all relative to the tree
    root_size = 16 + 8 * count
    offset = root_size
    root = struct.pack('<IIHHHH', 0, 0, 0, 0, 0, count)
    data_at = []
    cursor = root_size + count * (2 * 24 + 16)    # after every type's two directories and data entry
    for i, (type_id, blob) in enumerate(resources):
        type_dir, name_dir, entry_at = offset, offset + 24, offset + 48
        root += struct.pack('<II', type_id, 0x80000000 | type_dir)
        blocks.append((type_dir, struct.pack('<IIHHHH', 0, 0, 0, 0, 0, 1) + struct.pack('<II', 1, 0x80000000 | name_dir)))
        blocks.append((name_dir, struct.pack('<IIHHHH', 0, 0, 0, 0, 0, 1) + struct.pack('<II', 0x409, entry_at)))
        blocks.append((entry_at, struct.pack('<IIII', SECTION_RVA + extra_sections * 0x1000 + cursor, len(blob), 0, 0)))
        data_at.append((cursor, blob))
        cursor += (len(blob) + 3) & ~3
        offset += 2 * 24 + 16
    tree = bytearray(cursor)
    tree[0:len(root)] = root
    for at, chunk in blocks + data_at:
        tree[at:at + len(chunk)] = chunk
    sections = extra_sections + 1
    opt_size = 240
    headers = bytearray(SECTION_RAW)
    headers[0:2] = b'MZ'
    struct.pack_into('<I', headers, 0x3C, 0x40)
    headers[0x40:0x44] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', headers, 0x44, 0x8664, sections, 0, 0, 0, opt_size, 0x22)
    opt = 0x40 + 24
    struct.pack_into('<H', headers, opt, 0x20B)
    struct.pack_into('<II', headers, opt + 112 + 8 * 2, SECTION_RVA + extra_sections * 0x1000, len(tree))
    table = opt + opt_size
    raw = bytearray()
    for i in range(sections):
        last = i == sections - 1
        size = len(tree) if last else 0x200
        struct.pack_into('<8sIIIIIIHHI', headers, table + 40 * i, b'.rsrc' if last else b'.pad%d' % i,
                         size, SECTION_RVA + i * 0x1000, size, SECTION_RAW + len(raw), 0, 0, 0, 0, 0x40000040)
        raw += bytes(tree) if last else bytes(size)
    return bytes(headers) + bytes(raw)


def pe_with_manifest(text, extra_sections=0):
    """A PE image carrying `text` (str) as its application manifest."""
    return pe_with_resources([(RT_MANIFEST, text.encode('utf-8'))], extra_sections)


UTF8_MANIFEST = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage>
    </windowsSettings>
  </application>
</assembly>
'''

PLAIN_MANIFEST = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>
    <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
  </requestedPrivileges></security></trustInfo>
</assembly>
'''
