# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child processes whose text has coloured edges (subpixel antialiasing) or grey ones, whatever this computer
is set to. Some Linux systems have the one, some the other (fontconfig's `rgba`), and a test that
compares pictures sees different faults with each.
"""
import os

CONFIG = """<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <include>{system}</include>
  <match target="pattern"><edit name="rgba" mode="assign" binding="strong"><const>{rgba}</const></edit></match>
  <match target="font"><edit name="rgba" mode="assign" binding="strong"><const>{rgba}</const></edit></match>
</fontconfig>
"""


def environment(folder, coloured, **more):
    """The environment for a child process; its fontconfig file is written into `folder`."""
    rgba = 'rgb' if coloured else 'none'
    path = os.path.join(folder, f'fonts-{rgba}.conf')
    with open(path, 'w', encoding='utf-8') as file:
        file.write(CONFIG.format(rgba=rgba, system=os.environ.get('FONTCONFIG_FILE')
                                 or '/etc/fonts/fonts.conf'))
    return dict(os.environ, FONTCONFIG_FILE=path, **more)


def coloured_pixels(image):
    """How many pixels of a QImage are neither grey nor nearly so."""
    count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            c = image.pixelColor(x, y)
            count += max(c.red(), c.green(), c.blue()) - min(c.red(), c.green(), c.blue()) > 6
    return count
