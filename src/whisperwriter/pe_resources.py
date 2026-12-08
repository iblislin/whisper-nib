# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Read resources out of a Windows executable (a PE file) with the standard library only, so it
works on any OS and needs no Windows API.

What it is for (#79): whisper.cpp reads the `-m` / `-vm` paths from its narrow `argv` and
opens them with the ANSI APIs, which mangles a path with Chinese characters. The Windows
build of whisper-server.exe therefore carries an application manifest with
`<activeCodePage>UTF-8</activeCodePage>` (packaging/windows/whisper-server.manifest), which
(Windows 10 1903 and later) makes both argv and the ANSI APIs UTF-8, so the full path works as
it is. The app asks the executable it is about to start whether it carries that setting
(`declares_utf8_code_page`), and the build checks the staged file the same way
(packaging/windows/ci.py check-server-manifest).
"""
import re
import struct

RT_MANIFEST = 24


def resource_blobs(data, type_id):
    """
    The raw bytes of every resource of type `type_id` in the PE image `data`, in the order of
    the resource directory (one per name and language). An image without resources gives [].

    Raises:
        ValueError: when `data` is not a PE image or its resource tree points outside it.
        struct.error / IndexError: for a truncated one (callers treat them like ValueError).
    """
    if data[:2] != b'MZ':
        raise ValueError('no MZ header')
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    if data[pe:pe + 4] != b'PE\0\0':
        raise ValueError('no PE signature')
    sections = struct.unpack_from('<H', data, pe + 6)[0]
    opt_size = struct.unpack_from('<H', data, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from('<H', data, opt)[0]
    dirs = opt + {0x10B: 96, 0x20B: 112}[magic]
    rsrc_rva = struct.unpack_from('<I', data, dirs + 8 * 2)[0]        # data directory 2: resources
    if not rsrc_rva:
        return []
    table = opt + opt_size

    def offset(rva):
        for i in range(sections):
            vsize, vaddr, rawsize, rawptr = struct.unpack_from('<IIII', data, table + 40 * i + 8)
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                return rva - vaddr + rawptr
        raise ValueError(f'RVA {rva:#x} is in no section')
    base = offset(rsrc_rva)

    def entries(at):
        named, ids = struct.unpack_from('<HH', data, base + at + 12)
        for i in range(named + ids):
            name, target = struct.unpack_from('<II', data, base + at + 16 + 8 * i)
            yield name, target

    blobs = []
    for entry_type, type_target in entries(0):
        if entry_type != type_id or not type_target & 0x80000000:
            continue
        for _, name_target in entries(type_target & 0x7FFFFFFF):
            if not name_target & 0x80000000:
                continue
            for _, lang_target in entries(name_target & 0x7FFFFFFF):
                rva, size = struct.unpack_from('<II', data, base + lang_target)
                start = offset(rva)
                if start + size > len(data):
                    raise ValueError('a resource runs past the end of the file')
                blobs.append(bytes(data[start:start + size]))
    return blobs


def manifests(data):
    """The application manifests of the PE image `data`, as text (usually zero or one)."""
    return [blob.decode('utf-8-sig', errors='replace') for blob in resource_blobs(data, RT_MANIFEST)]


_COMMENT = re.compile(r'<!--.*?-->', re.DOTALL)
_ACTIVE_CODE_PAGE = re.compile(r'<(?:\w+:)?activeCodePage(?:\s[^>]*)?>\s*UTF-8\s*</(?:\w+:)?activeCodePage\s*>',
                               re.IGNORECASE)


def manifest_utf8_code_page(text):
    """
    Whether manifest XML `text` declares <activeCodePage>UTF-8</activeCodePage>. A pattern, not
    an XML parser: the text comes from an executable the user chose, and the one element is all
    that matters. Comments are dropped first so a commented-out line does not count.
    """
    return bool(_ACTIVE_CODE_PAGE.search(_COMMENT.sub('', text)))


def declares_utf8_code_page(path):
    """
    Whether the executable at `path` carries a manifest with activeCodePage UTF-8. False for a
    file that cannot be read or parsed: the caller then does not rely on the setting.
    """
    try:
        with open(path, 'rb') as f:
            data = f.read()
        return any(manifest_utf8_code_page(text) for text in manifests(data))
    except (OSError, ValueError, KeyError, IndexError, struct.error):
        return False
