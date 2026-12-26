# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A reading set that only judges (#275, condition 1) is kept out of every training, tuning and choice.

Such a set lies in a folder whose name begins with `own-reading`, or in one that has a file `KEPT-OUT`.
The programs that build, tune or compare the list call `check` on their arguments and stop when one of
them is in such a folder, leads there by a link, or is a folder that holds one. The one program that
may read it is `reading_count.py`, which prints counts only.
"""
import os

NAME = 'own-reading'
MARK = 'KEPT-OUT'


def _is_kept_out(folder):
    return os.path.basename(folder).startswith(NAME) or os.path.exists(os.path.join(folder, MARK))


def holds(path):
    """Whether `path` is in a kept-out folder, is one, or is a folder that has one below it."""
    real = os.path.realpath(path)
    at = real
    while True:
        if _is_kept_out(at):
            return True
        above = os.path.dirname(at)
        if above == at:
            break
        at = above
    if os.path.isdir(real):
        return any(name.startswith(NAME) or MARK in files
                   for _, folders, files in os.walk(real) for name in folders or [''])
    return False


def check(args):
    """Ends the program when one of the parsed arguments (an argparse.Namespace) names such a path."""
    for value in vars(args).values():
        for one in value if isinstance(value, (list, tuple)) else (value,):
            if isinstance(one, str) and one and holds(one):
                raise SystemExit('refused: this is a reading set that only judges (tools/kept_out.py)')
