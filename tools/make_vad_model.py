#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Make the voice detection file of the packages again, byte for byte (#306):

    python tools/make_vad_model.py --out ggml-silero-v6.0.0.bin

The original is silero_vad.jit of the tag v6.0 of https://github.com/snakers4/silero-vad (Silero Team,
MIT). The converter is whisper.cpp's own, models/convert-silero-vad-to-ggml.py of the pinned commit
(packaging/linux/pins.env, MIT). Both are downloaded and checked by SHA-256, and so is the result,
against VAD_MODEL_SHA256. With `--version 6.2` the file that the packages carried up to 0.4 comes out:
the control that the way is right.

A DEVELOPER tool: it needs torch and numpy (tried with torch 2.9.1 and numpy 2.5.1, on the processor).
"""
import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JIT_URL = 'https://raw.githubusercontent.com/snakers4/silero-vad/v{}/src/silero_vad/data/silero_vad.jit'
CONVERTER_URL = 'https://raw.githubusercontent.com/ggml-org/whisper.cpp/{}/models/convert-silero-vad-to-ggml.py'
CONVERTER_SHA256 = '7e4cf0ee6988f835bb0255a5b0e9509b4b4e04cbc8c13e8da69b034bc28d1aa2'
# tag -> (version in the file, SHA-256 of the original, SHA-256 of the result)
VERSIONS = {
    '6.0': ('6.0.0', 'b178b4bc39467ecd5e9eb0bc6f2fcc291c1cc1cc55a68fea8c0c2c0d5fbbe66c',
            '91af2d40eb04dc54292ff7f43238fc64715bea7d44ac911bbe6748b352a68c96'),
    '6.2': ('6.2.0', 'e1122837f4154c511485fe0b9c64455f7b929c96fbb8d79fbdb336383ebd3720',
            '2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987'),
}
# The converter asks the package silero_vad for the model and its version. This stands in for it.
STAND_IN = '''\
import torch
__version__ = {version!r}
def load_silero_vad():
    return torch.jit.load({jit!r}, map_location='cpu')
'''


def pin(name):
    with open(os.path.join(REPO, 'packaging', 'linux', 'pins.env'), encoding='utf-8') as f:
        return re.search(rf'(?m)^{name}=(\S+)$', f.read()).group(1)


def checked(data, want, what):
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise SystemExit(f'{what}: sha256 {got}, not {want}')
    return data


def download(url, want):
    with urllib.request.urlopen(url, timeout=60) as r:
        return checked(r.read(), want, url)


def make(tag):
    """The bytes of the ggml file for the tag v<tag>."""
    version, original, result = VERSIONS[tag]
    with tempfile.TemporaryDirectory() as tmp:
        jit, converter = os.path.join(tmp, 'silero_vad.jit'), os.path.join(tmp, 'convert.py')
        for path, data in ((jit, download(JIT_URL.format(tag), original)),
                           (converter, download(CONVERTER_URL.format(pin('WHISPER_CPP_SHA')), CONVERTER_SHA256)),
                           (os.path.join(tmp, 'silero_vad.py'),
                            STAND_IN.format(version=version, jit=jit).encode())):
            with open(path, 'wb') as f:
                f.write(data)
        # beside the stand-in, so that it is found before an installed silero_vad; no graphics card
        subprocess.run([sys.executable, converter, '--output', os.path.join(tmp, 'out.bin')], check=True,
                       stdout=subprocess.DEVNULL, env=dict(os.environ, CUDA_VISIBLE_DEVICES=''))
        with open(os.path.join(tmp, f'out-v{version}-ggml.bin'), 'rb') as f:
            return checked(f.read(), result, f'the result for v{tag}')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', required=True)
    parser.add_argument('--version', choices=sorted(VERSIONS), default='6.0')
    args = parser.parse_args(argv)
    data = make(args.version)
    with open(args.out, 'wb') as f:
        f.write(data)
    print(f'{args.out}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    main()
