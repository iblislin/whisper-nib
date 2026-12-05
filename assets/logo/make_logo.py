# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Render the logo's generated files from its SVG sources (the source of truth):

    assets/ww-logo.png   256 px, from logo.svg (window icon, tray icon while idle)
    assets/ww-logo.ico   16, 20, 24, 32, 48, 64, 128, 256 px (the executable and MSI icon):
                         16-32 px from logo-small.svg, 48 px and up from logo.svg

    python assets/logo/make_logo.py [--sheet DIR]

--sheet also writes DIR/logo-ico-sheet.png: every ICO entry at 100 %, and below it what a
150 % display shows for each logical size (Windows picks the smallest entry at least as large
as the physical size and scales it down), on a light and a dark background.

Needs rsvg-convert (librsvg) and magick (ImageMagick 7) on PATH; the app itself never runs
this script, only the files it writes.
"""
import argparse
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.dirname(HERE)
LARGE = os.path.join(HERE, 'logo.svg')
SMALL = os.path.join(HERE, 'logo-small.svg')
ICO_SIZES = (16, 20, 24, 32, 48, 64, 128, 256)
SMALL_MAX_PX = 32       # entries up to this size come from logo-small.svg
PNG_PX = 256


def source_for(px):
    """The SVG an entry of px pixels is drawn from."""
    return SMALL if px <= SMALL_MAX_PX else LARGE


def rsvg(svg, px, out):
    subprocess.run(['rsvg-convert', '-w', str(px), '-h', str(px), svg, '-o', out], check=True)


def render_entries(workdir):
    entries = []
    for px in ICO_SIZES:
        out = os.path.join(workdir, f'entry-{px}.png')
        rsvg(source_for(px), px, out)
        entries.append(out)
    return entries


def _ico_directory(data):
    """[(width, height, entry_header_bytes, image_bytes)] of an .ico file's entries."""
    reserved, kind, count = struct.unpack_from('<HHH', data, 0)
    if (reserved, kind) != (0, 1):
        raise ValueError('not an .ico file')
    out = []
    for i in range(count):
        header = data[6 + 16 * i:6 + 16 * (i + 1)]
        w, h = header[0] or 256, header[1] or 256
        size, offset = struct.unpack_from('<II', header, 8)
        out.append((w, h, header, data[offset:offset + size]))
    return out


def _pack_ico(images):
    """An .ico from [(width, height, header_template, image_bytes)], offsets recomputed."""
    head = struct.pack('<HHH', 0, 1, len(images))
    offset = 6 + 16 * len(images)
    directory, blobs = b'', b''
    for _, _, template, blob in images:
        directory += template[:8] + struct.pack('<II', len(blob), offset)
        blobs += blob
        offset += len(blob)
    return head + directory + blobs


def write_ico(entries, out, workdir):
    """ImageMagick's BMP+alpha entries, except the largest, which is stored as its PNG.

    ImageMagick writes every entry as an uncompressed bitmap, 256 KB for the 256 px one
    alone; Windows (Vista and later) and Qt both read a PNG-compressed entry, which is how
    256 px icon entries are normally stored.
    """
    tmp = os.path.join(workdir, 'magick.ico')
    subprocess.run(['magick', *entries, tmp], check=True)
    with open(tmp, 'rb') as f:
        images = _ico_directory(f.read())
    with open(entries[-1], 'rb') as f:
        png = f.read()
    w, h, template, _ = images[-1]
    if (w, h) != (ICO_SIZES[-1], ICO_SIZES[-1]):
        raise ValueError(f'unexpected last ICO entry {w}x{h}')
    # bit depth 32, one plane, as for the bitmap entry it replaces
    images[-1] = (w, h, template, png)
    with open(out, 'wb') as f:
        f.write(_pack_ico(images))


def write_sheet(entries, sheet_dir, workdir):
    """Contact sheet: ICO entries at 100 % (top) and as a 150 % display shows them (bottom)."""
    by_px = dict(zip(ICO_SIZES, entries))
    tiles_100, tiles_150 = [], []
    for px in ICO_SIZES[:-1]:      # 256 logical px would be 384 at 150 %: not an icon size
        tiles_100.append(by_px[px])
        physical = math.ceil(px * 1.5)
        pick = min(s for s in ICO_SIZES if s >= physical)
        scaled = os.path.join(workdir, f'at150-{px}.png')
        subprocess.run(['magick', by_px[pick], '-filter', 'Lanczos', '-resize',
                        f'{physical}x{physical}', scaled], check=True)
        tiles_150.append(scaled)
    rows = []
    for name, tiles in (('100', tiles_100), ('150', tiles_150)):
        cell = math.ceil(ICO_SIZES[-2] * (1.5 if name == '150' else 1)) + 16
        for bg in ('#FFFFFF', '#202020'):
            cells = []
            for i, tile in enumerate(tiles):
                boxed = os.path.join(workdir, f'cell-{name}-{bg[1:]}-{i}.png')
                subprocess.run(['magick', tile, '-background', bg, '-gravity', 'center',
                                '-extent', f'{cell}x{cell}', boxed], check=True)
                cells.append(boxed)
            row = os.path.join(workdir, f'row-{name}-{bg[1:]}.png')
            subprocess.run(['magick', *cells, '+append', row], check=True)
            rows.append(row)
    os.makedirs(sheet_dir, exist_ok=True)
    out = os.path.join(sheet_dir, 'logo-ico-sheet.png')
    subprocess.run(['magick', '-background', '#FFFFFF', *rows, '-gravity', 'west', '-append', out],
                   check=True)
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--sheet', metavar='DIR', help='also write a contact sheet into DIR')
    args = parser.parse_args(argv)
    for tool in ('rsvg-convert', 'magick'):
        if shutil.which(tool) is None:
            sys.exit(f'make_logo.py: {tool} not found on PATH')
    with tempfile.TemporaryDirectory() as workdir:
        entries = render_entries(workdir)
        write_ico(entries, os.path.join(ASSETS, 'ww-logo.ico'), workdir)
        rsvg(LARGE, PNG_PX, os.path.join(ASSETS, 'ww-logo.png'))
        print('wrote', os.path.join(ASSETS, 'ww-logo.ico'), 'and', os.path.join(ASSETS, 'ww-logo.png'))
        if args.sheet:
            print('wrote', write_sheet(entries, args.sheet, workdir))


if __name__ == '__main__':
    main()
