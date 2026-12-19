# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Fakes that tests/test_live_try.py (TheModelsOwnProcess) hands to the child process of
live_try.ProcessEngine by name ('live_try_fake_engine:open_runner', '...:pieces'): no model, no
GPU. The child imports this module from the sys.path it inherits from the test.
"""
import os


def open_runner(model, ep, backend, inplace, mode):
    """live_try.open_runner's shape: (runner, description, note)."""
    return object(), f'FAKE {mode} pid {os.getpid()}', ''


class Piece:
    """Text = the mode and the step number; the last step has '!'."""

    def __init__(self, mode):
        self.mode = mode

    def step(self, x, k, last):
        return f'{self.mode}:{k}{"!" if last else ""} ', '' if last else 'prov'


def pieces(mode):
    """live_try.piece_for's shape: mode -> (runner -> a new piece)."""
    return lambda r: Piece(mode)
