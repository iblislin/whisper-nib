#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Keeper of the lowest-dev-loss adapter (`--keep-best-dev` of train_lora_r32.py). Standard library only.

v3t's dev loss reached its minimum at step 1750 of 5,124 and rose afterwards (overfit), but only the
last periodic checkpoints were kept, so the best model was lost. With `--keep-best-dev` every dev-loss
evaluation that beats the best so far overwrites `<checkpoint-dir>/best-dev/`:

    best-dev/
      adapter_config.json, adapter_model.safetensors, tokenizer files ...   what `save` wrote (the
                                  trainer's save_adapter plus `ctc_head.pt` when the CTC loss is on)
      best.json                   {"step", "metric", "value", "saved_at", ...the extra numbers}

so `merge_adapter.py --best-dev <checkpoint-dir>` (or `merge_and_convert.sh --best-dev`) can merge it
like any adapter. The directory is replaced atomically: the new one is written to `best-dev.tmp`, the
old one is renamed to `best-dev.old`, the new one renamed into place, the old one deleted; `load()`
repairs whatever a crash between those steps left. After a restart `load()` takes the best value
back from `best.json`, so a resumed run does not forget an earlier best.

Only a STRICTLY lower value replaces it (a tie keeps the earlier step), and NaN / infinity never do.
"""
import json
import math
import os
import shutil
import time

DIR_NAME = "best-dev"
FILE_NAME = "best.json"
TMP_SUFFIX = ".tmp"
OLD_SUFFIX = ".old"


def _fsync_path(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_tree(root):
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            _fsync_path(os.path.join(dirpath, name))
        _fsync_path(dirpath)


class BestDev:
    def __init__(self, root, metric="dev_loss"):
        self.root, self.metric = root, metric
        self.dir = os.path.join(root, DIR_NAME)
        self.best = None                    # {"step", "metric", "value", ...} of the saved best

    # -- restart
    def load(self):
        """Repair what a crash left, then read `best.json` back (best stays None when there is
        none). Raises ValueError when the saved best was judged on another metric."""
        tmp, old = self.dir + TMP_SUFFIX, self.dir + OLD_SUFFIX
        if os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)          # this class's own half-written output
        if os.path.isdir(old):
            if os.path.isdir(self.dir):
                shutil.rmtree(old, ignore_errors=True)      # the swap finished, only the cleanup did not
            else:
                os.rename(old, self.dir)                    # crashed between the two renames
        path = os.path.join(self.dir, FILE_NAME)
        if not os.path.isfile(path):
            self.best = None
            return
        with open(path, encoding="utf-8") as f:
            best = json.load(f)
        if best.get("metric") != self.metric:
            raise ValueError(f"{path} was chosen by {best.get('metric')!r}, this run uses {self.metric!r}")
        self.best = best

    # -- new evaluation
    def consider(self, step, value, save, extra=None):
        """Save when `value` is a new best: `save(dir)` writes the adapter (and whatever else) into
        an empty directory. Returns True when it was saved. On a failing save (OSError...) the
        previous best-dev is left as it was, `self.best` does not change, and the error propagates."""
        if not math.isfinite(value):
            return False
        if self.best is not None and not value < self.best["value"]:
            return False
        record = dict(extra or {})
        record.update(step=step, metric=self.metric, value=value,
                      saved_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        tmp, old = self.dir + TMP_SUFFIX, self.dir + OLD_SUFFIX
        try:
            if os.path.isdir(tmp):
                shutil.rmtree(tmp)
            save(tmp)
            os.makedirs(tmp, exist_ok=True)
            with open(os.path.join(tmp, FILE_NAME), "w", encoding="utf-8") as f:
                json.dump(record, f, indent=1, sort_keys=True)
            _fsync_tree(tmp)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)          # free the space the failed write used
            raise
        os.makedirs(self.root, exist_ok=True)
        if os.path.isdir(self.dir):
            if os.path.isdir(old):
                shutil.rmtree(old)
            os.rename(self.dir, old)
        os.rename(tmp, self.dir)
        _fsync_path(self.root)
        shutil.rmtree(old, ignore_errors=True)
        self.best = record
        return True
