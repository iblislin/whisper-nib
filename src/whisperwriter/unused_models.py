# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the program says about model files that nobody has used for a long time (#309): one line, with
「刪除」 and 「保留」, on the 「狀態」 page and in the model list (ui/unused_line.py shows it).

`model_use` decides what is unused; this is the state between it and the two pages.

- A worker looks at the disk (`look`), when a page with the line is shown and something can have
  changed since the last look: another day, a download or a deletion, another engine (`outdate`).
  Showing a page again costs a comparison. Nothing is looked at while the first engine loads.
- Nothing is deleted without a click on 「刪除」. What it is about to delete is asked once more then
  (`model_delete.why_not`): much may have happened since the look. The rows of the model lists follow,
  because their controllers delete.
- 「保留」 is remembered for each file (`model_use.keep`).
- The models of the former faster-whisper engine (#272) are asked about alone, before anything else:
  there is another reason for them, and the program cannot fetch them again.

GUI thread only, but for the worker, which gets plain values and a relay.
"""
import collections
import collections.abc
import copy
import datetime
import functools
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal

from whisperwriter import error_log
from whisperwriter import model_delete
from whisperwriter import model_use
from whisperwriter import models
from whisperwriter import updater
from whisperwriter.i18n import translate
from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit

# What 「刪除」 did: the bytes freed, whether something is still there, and whether the files can be
# downloaded again from the list.
Done = collections.namedtuple('Done', 'freed failed again')


def _still(engine):
    """What model_delete.in_use reads of a running engine, so that no worker holds the engine."""
    opts = getattr(engine, 'opts', None)
    if not isinstance(opts, collections.abc.Mapping):
        return None
    return SimpleNamespace(opts=dict(opts), running_model=getattr(engine, 'running_model', None))


class UnusedModels(QObject):
    """`controller` is the model list's controller. `facts()` gives
    (model_options, whether the live preview is on, the engine or None), or None while the first
    engine loads. `clock()` is the day of today."""

    changed = Signal()                      # there is another line to show, or none
    outdated = Signal()                     # a page that is in view may look again
    _looked = Signal(object, object, object)    # token, [model_use.Unused], error

    def __init__(self, controller, facts, parent=None, clock=datetime.date.today):
        super().__init__(parent)
        self.controller = controller
        self.facts, self.clock = facts, clock
        self.done = None                    # a Done, until the page that shows it is left
        self._found = []
        self._picked = {}                   # a list -> the key of the model its path field shows
        self._day = None                    # of the last look; None: look again
        self._token = None                  # of the look whose answer counts
        self._deleting = False
        self._looked.connect(self._on_looked)
        self._relay = WorkerRelay()
        self._relay.ready.connect(self._from_worker)
        controller.stateChanged.connect(self.outdate)

    def _from_worker(self, message):
        reemit(self, message)

    # -- looking -------------------------------------------------------------------------------
    def outdate(self):
        """A file or the engine changed: the next page that is shown looks again."""
        if self._deleting:
            return
        self._day = self._token = None      # nor does the answer of a look under way count
        self.outdated.emit()

    def look(self):
        """A page with the line is shown."""
        today = self.clock()
        if self._day == today:
            return
        facts = self.facts()
        if facts is None:
            return
        self._day, self._token = today, object()
        options, preview_on, engine = facts
        options, engine, below = copy.deepcopy(options), _still(engine), model_delete.below_profile()
        updater.Worker(
            lambda: model_use.look(options, preview_on, engine, today=today, below=below),
            functools.partial(self._relay.send, '_looked', self._token)).start()

    def _on_looked(self, token, found, error):
        if token is not self._token:
            return                          # something changed meanwhile
        self._token = None
        self._show([] if error is not None else found)

    def _show(self, found):
        before = self.items()
        self._found = found
        if self.items() != before:
            self.changed.emit()

    # -- what the line says --------------------------------------------------------------------
    def items(self):
        """The [model_use.Unused] to ask about: the old engine's models first, alone; then not a
        model that a list's path field shows (it is about to be used), nor one that is being
        downloaded."""
        old_engine = [item for item in self._found if item.kind == model_use.OLD_ENGINE]
        if old_engine:
            return old_engine
        return [item for item in self._found if item.spec.key not in self._picked.values()
                and not self._busy(item.spec)]

    def pick(self, owner, key):
        """The list `owner` shows the model `key` in its path field, perhaps not applied yet."""
        if self._picked.get(owner) == key:
            return
        before = self.items()
        self._picked[owner] = key
        if self.items() != before:
            self.changed.emit()

    def leave(self):
        """The page was left: what 「刪除」 did has been read."""
        if self.done is not None:
            self.done = None
            self.changed.emit()

    def _busy(self, spec):
        """Whether the row of `spec` downloads or waits for it."""
        return self.controller.download_key == spec.key or self.controller.queued(spec.key)

    def checking(self):
        """Whether a file of the line is being hashed: the hashing thread has it open."""
        return any(self.controller.check(item.spec.key) in ('verifying', 'queued')
                   for item in self.items() if item.spec is not None)

    # -- the two answers -------------------------------------------------------------------------
    def keep(self):
        """「保留」"""
        items = self.items()
        model_use.keep([item.name for item in items], today=self.clock())
        self._show([item for item in self._found if item not in items])

    def delete(self):
        """「刪除」"""
        items = self.items()
        if not items or self.checking():
            return
        held = {**model_delete.profile_selections(), **(self.controller.held or dict)()}
        freed, error, gone = 0, None, []
        self._deleting = True
        try:
            for item in items:
                if (item.kind == model_use.FILE
                        and model_delete.why_not(item.spec, held) is not None):
                    continue
                before = self._size(item)
                try:
                    self._delete(item)
                except OSError as e:
                    error = error or e
                freed += before - self._size(item)
                gone.append(item.spec)
        finally:
            self._deleting = False
        if error is not None:
            error_log.report(error, stage=error_log.MODEL_DELETE)
        if freed or error is not None:
            self.done = Done(freed, error is not None, self._can_download(gone))
        self._found = []
        self.changed.emit()
        self.outdate()

    @staticmethod
    def _size(item):
        if item.kind == model_use.OLD_ENGINE:
            return model_delete.size_of(model_delete.old_engine_files())
        paths = model_delete.parts_of(item.spec)
        if item.kind == model_use.FILE:
            paths = paths + model_delete.files_of(item.spec)
        return model_delete.size_of(paths)

    def _delete(self, item):
        if item.kind == model_use.OLD_ENGINE:
            model_delete.delete_old_engine()
        elif item.kind == model_use.FILE:
            self.controller.delete(item.spec.key)
        else:
            model_delete.delete_parts(item.spec)

    def _can_download(self, specs):
        """Whether this build can fetch them again; every file of the list comes from our releases,
        and the old engine's models (no spec) from nowhere."""
        return bool(specs) and None not in specs and self.controller.can_download()


def size_text(items):
    from fomantic_qt.contrib.download import format_size
    return format_size(sum(item.size for item in items))


def line_text(items):
    """「r6 的模型已經 30 天沒有使用，佔 874 MB。」, with the sum of all of `items`."""
    if items[0].kind == model_use.OLD_ENGINE:
        return translate('unused_models', 'The program no longer uses faster-whisper. Its models take '
                                          '{size}.').format(size=size_text(items))
    files = [item for item in items if item.kind == model_use.FILE]
    days = min(item.days for item in files or items)
    if not files:
        text = translate('unused_models', 'What is left of an unfinished model download has been '
                                          'here for {days} days and takes {size}.')
    elif len(files) == len(items):
        text = translate('unused_models', 'Model files of {rounds} have not been used for {days} '
                                          'days and take {size}.')
    else:
        text = translate('unused_models', 'Model files of {rounds} have not been used for {days} '
                                          'days. With what is left of unfinished downloads they '
                                          'take {size}.')
    keys = dict.fromkeys(model_use.round_of(item.spec).key for item in files)
    rounds = translate('unused_models', ', ').join(keys)
    return text.format(rounds=rounds, days=days, size=size_text(items))


def delete_text(items):
    """The button. For more than one it says how many and how much, so that nobody deletes several
    without seeing it. A preview file, and what a download left, is a file and not a model."""
    if len(items) == 1:
        return translate('unused_models', 'Delete')
    # literal texts with a count: what lupdate reads as plural texts
    if any(item.kind == model_use.PART or models.is_adapter(item.spec) for item in items):
        text = translate('unused_models', 'Delete %n file(s) ({size})', '', len(items))
    else:
        text = translate('unused_models', 'Delete %n model(s) ({size})', '', len(items))
    return text.format(size=size_text(items))


def done_text(done):
    from fomantic_qt.contrib.download import format_size
    size = format_size(done.freed)
    if done.failed:
        return translate('unused_models', 'Not every file could be deleted. {size} freed.').format(
            size=size)
    if not done.again:
        return translate('unused_models', 'Deleted. {size} freed.').format(size=size)
    return translate('unused_models', 'Deleted. {size} freed. You can download the model again from '
                                      '"Available models" in the model settings.').format(size=size)
