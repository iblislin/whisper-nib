#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which processor variants multiply q8_0 weights in tiles, and are the bits the same? (#366)

    whispercpp_q8_tiles.py --build BUILD --source WHISPER_CPP

BUILD is a folder with libggml.so and the libggml-cpu-*.so of a build with -DGGML_CPU_ALL_VARIANTS=ON (Linux);
WHISPER_CPP the source it was made from, for its headers. Needs g++ and objdump.
`--program FILE` takes a q8_tiles that is compiled already (then no --source and no g++), `--variant NAME` one variant only.

For each variant the table says two things that are found out apart from each other:

- whether its matrix product calls the tile kernel at all (read from the library's machine code);
- whether the product has the same bits with and without the tiles (q8_tiles.cpp computes them). "cannot run here":
  this processor lacks an instruction set of the variant, so nothing is shown about it.

Exit 1 when a variant gives other bits, or when no variant with tiles could run: a build without -DGGML_LLAMAFILE=ON
has no tiles, and the same bits would then say nothing.
"""
import argparse
import glob
import os
import re
import subprocess
import sys
import tempfile

PROGRAM = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'whispercpp-q8-tiles', 'q8_tiles.cpp')
PRODUCT, KERNEL = 'ggml_compute_forward_mul_mat', 'llamafile_sgemm'


def calls_of(listing, function, target):
    """How often `function` calls `target` in the output of `objdump -d`; None when the function is not in it."""
    found = re.search(r'^[0-9a-f]+ <' + re.escape(function) + r'>:\n(.*?)(?=^\S|\Z)', listing, re.M | re.S)
    if found is None:
        return None
    return len(re.findall(r'\b(?:call|jmp)\w*\s.*<' + re.escape(target) + r'(?:@plt)?>', found[1]))


def tiles_in(library):
    listing = subprocess.run(['objdump', '-d', '--no-show-raw-insn', library], capture_output=True, text=True,
                             check=True).stdout
    calls = calls_of(listing, PRODUCT, KERNEL)
    if calls is None:
        raise SystemExit(f'{library}: no {PRODUCT} in it (stripped?)')
    return calls > 0


def verdict(rows):
    """What is wrong with [(state, has tiles)], one for each variant, or None."""
    if any(state == 'different' for state, _ in rows):
        return 'a variant gives other bits'
    if not any(state == 'same' and tiles for state, tiles in rows):
        return 'no variant with tiles ran, so nothing was compared'
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--build', required=True)
    parser.add_argument('--source')
    parser.add_argument('--program')
    parser.add_argument('--variant', default='*')
    args = parser.parse_args(argv)
    if not args.source and not args.program:
        parser.error('one of --source and --program')
    build = os.path.abspath(args.build)
    libraries = sorted(glob.glob(os.path.join(build, f'libggml-cpu-{args.variant}.so')))
    if not libraries:
        raise SystemExit(f'no libggml-cpu-{args.variant}.so in {build}')
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        program = os.path.abspath(args.program) if args.program else os.path.join(folder, 'q8_tiles')
        if not args.program:
            subprocess.run(['g++', '-O2', '-std=c++17', '-I', os.path.join(args.source, 'ggml', 'include'), PROGRAM, '-o',
                            program, '-L', build, '-lggml', '-lggml-base', '-Wl,-rpath,$ORIGIN:' + build], check=True)
        print(f"{'variant':16}{'tiles':8}{'bits':20}products, different")
        for library in libraries:
            ran = subprocess.run([program, library], capture_output=True, text=True)
            if ran.returncode not in (0, 1, 77):
                raise SystemExit(f'{library}: exit {ran.returncode}\n{ran.stderr[-1000:]}')
            state, products, different = ran.stdout.split()
            tiles = tiles_in(library)
            rows.append((state, tiles))
            print(f"{os.path.basename(library)[len('libggml-cpu-'):-3]:16}{'yes' if tiles else 'no':8}"
                  f"{'cannot run here' if state == 'not-here' else state:20}{products}, {different}", flush=True)
    wrong = verdict(rows)
    if wrong:
        print(wrong, file=sys.stderr)
    return 1 if wrong else 0


if __name__ == '__main__':
    sys.exit(main())
