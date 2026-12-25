# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which model files have not been used for a long time (#309).

The program writes down by itself on which day it starts an engine with a file, in a small file of
its own (`app_paths.model_use_path`): the access times of the file system change when anything
reads a file, and the log is for people. In the record:

    files   {name: {"seen": day, "started": day}} for each file of our rounds that is on the disk:
            the day on which the record first had it, and the last start of an engine with it
    turns   [[name, day], ...]: the model files an engine was started with, one entry for each
            change; OTHER is any model that is none of our rounds, NOTHING a run with no local engine
    kept    the names the user chose to keep; nobody asks about them again

`note_start()` is called where an engine starts, on the thread that starts it; `look()` says what
is unused. A file is unused when for UNUSED_DAYS days
- no engine was started with it, counted from the first day it was on record, and
- every start was with a file of a newer round (`_newer_since`): somebody who runs another model, or
  an API, has not settled on the newer round.
A file that is newer than that itself, a link, and what `model_delete.why_not` holds are never named.
Neither is a model without a round: one the user put there, or an original OpenAI one.

The clock is a parameter. A day that is written is never before the latest day on record, so a clock
that is wrong for a while (an empty battery: 1970) does not make a start look old later on; what
is unused is judged by the day of today, so a clock that goes back only makes things younger. A clock
before FIRST_DAY is wrong for sure: then no record is begun.

A missing or damaged record means "no record": a new one begins, and with it the 30 days.
"""
import collections
import datetime
import json
import os
import threading

from whisperwriter import app_paths
from whisperwriter import ct2_models
from whisperwriter import model_delete
from whisperwriter import models

UNUSED_DAYS = 30
FIRST_DAY = datetime.date(2026, 12, 25)     # there was no such record before
OTHER, NOTHING = 'other', 'none'
MAX_TURNS = 400                             # the oldest go: the 30 days then begin later
FILE, PART = 'file', 'part'

# One thing to ask about: `name` (what `keep` remembers), the catalogue's `spec`, `kind` FILE or PART
# (what an unfinished download left), the bytes it takes, and for how many days nobody used it.
Unused = collections.namedtuple('Unused', 'name spec kind size days')

_lock = threading.Lock()                    # a record is read, changed and written under it


# -- names and rounds --------------------------------------------------------------------------

def _specs():
    return models.downloadable_assets() + ct2_models.own_models()


def name_of(spec):
    """What the record calls the file of a catalogue row; a CT2 model is a folder."""
    if isinstance(spec, ct2_models.Ct2Spec):
        return f'{ct2_models.SUBDIR}/{spec.key}'
    return spec.file


def part_name(spec):
    return name_of(spec) + models.PART_SUFFIX


def round_of(spec):
    """The ModelRound of a row of either list, or None."""
    if isinstance(spec, ct2_models.Ct2Spec):
        return next((r for r in models.ROUNDS if r.tag == spec.tag), None)
    return models.round_of(spec)


def _ranks():
    """{name: the place of its round in models.ROUNDS, 0 is the newest}."""
    return {name_of(spec): models.ROUNDS.index(round_of(spec))
            for spec in _specs() if round_of(spec) is not None}


def name_of_file(path):
    """The record's name of the whisper.cpp file at `path`, wherever it is; else OTHER."""
    asset = models.asset_of(path)
    if asset is None:
        name = os.path.basename(path)
        asset = next((a for a in models.ADAPTER_ASSETS if name in models.asset_names(a)), None)
    return OTHER if asset is None else name_of(asset)


def name_of_ct2(model_path, model_name=None, environ=None):
    """The record's name of the CT2 model that the settings select; else OTHER."""
    key = ct2_models.in_use_key(model_path, model_name, environ)
    spec = next((s for s in ct2_models.own_models() if s.key == key), None)
    return OTHER if spec is None else name_of(spec)


# -- the record --------------------------------------------------------------------------------

def _day(value):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


class _Record:
    def __init__(self, data):
        """`data`: what the file holds. Whatever has another shape is left out."""
        data = data if isinstance(data, dict) else {}
        files, turns, kept = data.get('files'), data.get('turns'), data.get('kept')
        self.files = {}                 # name -> {'seen': date, 'started': date}
        for name, entry in (files if isinstance(files, dict) else {}).items():
            days = {k: _day(entry.get(k)) for k in ('seen', 'started')} if isinstance(
                entry, dict) else {}
            if days.get('seen'):
                self.files[name] = {k: v for k, v in days.items() if v}
        turns = turns if isinstance(turns, list) else []
        pairs = [(t[0], _day(t[1])) for t in turns if isinstance(t, list) and len(t) == 2]
        whole = len(pairs) == len(turns) and all(isinstance(n, str) and d for n, d in pairs)
        self.turns = pairs if whole else []         # a gap could hide a start: none, or all of them
        self.kept = [n for n in kept if isinstance(n, str)] if isinstance(kept, list) else []

    def as_json(self):
        return {'version': 1,
                'files': {name: {k: v.isoformat() for k, v in entry.items()}
                          for name, entry in self.files.items()},
                'turns': [[name, day.isoformat()] for name, day in self.turns],
                'kept': list(self.kept)}

    def day(self, today):
        """The day to write: today, or the latest one on record when the clock went back."""
        return max([today, *(day for _name, day in self.turns),
                    *(day for entry in self.files.values() for day in entry.values())])

    def see(self, present, day):
        """`present`: the names that are on the disk. One that is new begins to count; one that is
        gone is forgotten, so that it is new when it comes again."""
        self.files = {name: self.files.get(name, {'seen': day}) for name in present}

    def turn(self, name, day):
        if self.turns and self.turns[-1][0] == name:
            return
        self.turns = [t for t in self.turns if t != (name, day)] + [(name, day)]
        del self.turns[:-MAX_TURNS]


def _read(path):
    """The record at `path`, a new one where there is none or a damaged one; None when the file is
    there and cannot be read now."""
    try:
        with open(path, encoding='utf-8') as f:
            return _Record(json.load(f))
    except FileNotFoundError:
        return _Record(None)
    except (ValueError, RecursionError):
        return _Record(None)
    except OSError as e:
        print(f'model use: could not read {os.path.basename(path)}: {type(e).__name__}')
        return None


def _change(change, environ, today):
    """Read the record, `change(record, day)` it, and write it when it says something else then.
    The record, or None when there is none to go by."""
    path = app_paths.model_use_path(environ)
    with _lock:
        record = _read(path)
        if record is None or (today < FIRST_DAY and not record.turns and not record.files):
            return None
        before = record.as_json()
        change(record, record.day(today))
        if record.as_json() != before:
            models.write_json_atomic(path, record.as_json())
        return record


def _present(environ):
    """The names of what is on the disk: the files of our rounds, and what downloads left."""
    names = []
    for spec in _specs():
        if model_delete.files_of(spec, environ):
            names.append(name_of(spec))
        if model_delete.parts_of(spec, environ):
            names.append(part_name(spec))
    return names


def _note(names, environ, today):
    """An engine runs now: `names[0]` is its model, the others are files it uses beside it. Never
    raises: a record is no reason for an engine to fail."""
    def change(record, day):
        record.see(_present(environ), day)
        for name in names:
            if name in record.files:
                record.files[name]['started'] = day
        record.turn(names[0], day)
    try:
        _change(change, environ, today or datetime.date.today())
    except Exception as e:      # noqa: BLE001
        print(f'model use: could not note the start of an engine: {type(e).__name__}')


def note_start(paths, environ=None, today=None):
    """whisper-server runs with the files `paths`, the model first."""
    _note([name_of_file(path) for path in paths if path], environ, today)


def note_ct2_start(model_path, model_name=None, environ=None, today=None):
    """faster-whisper runs with the model that these two settings select."""
    _note([name_of_ct2(model_path, model_name, environ)], environ, today)


def note_no_engine(environ=None, today=None):
    """The program runs without a local engine: an API transcribes, or there is no model."""
    _note([NOTHING], environ, today)


def keep(names, environ=None, today=None):
    """「保留」: never ask about `names` again."""
    def change(record, _day):
        record.kept += [name for name in names if name not in record.kept]
    _change(change, environ, today or datetime.date.today())


# -- what is unused ----------------------------------------------------------------------------

def _newer_since(turns, rank, ranks):
    """Since which day every start was with a file of a newer round than `rank`; None when the last
    one was not."""
    since = None
    for name, day in reversed(turns):
        if ranks.get(name, rank) >= rank:
            break
        since = day
    return since


def _written(paths):
    """The day on which the newest of the files was written; None when one is gone."""
    try:
        return datetime.date.fromtimestamp(max(os.lstat(p).st_mtime for p in paths))
    except (OSError, ValueError, OverflowError):
        return None


def look(model_options, preview_on, engine=None, environ=None, today=None):
    """[Unused], the newest round first, of what is on the disk now. `model_options`, `preview_on`
    and `engine` as in model_delete.in_use. Looks at the disk and reads the profiles: for a worker."""
    today = today or datetime.date.today()
    record = _change(lambda record, day: record.see(_present(environ), day), environ, today)
    if record is None:
        return []
    held = {**model_delete.profile_selections(environ),
            **model_delete.in_use(model_options, preview_on, engine, environ)}
    ranks = _ranks()
    found = []
    for spec in _specs():
        file = _unused_file(spec, record, ranks, held, environ, today)
        if file is not None:
            found.append(file)
        part = _old_part(spec, record, environ, today)
        # deleting a whisper.cpp file takes its part with it: one entry
        if part is not None and (file is None or isinstance(spec, ct2_models.Ct2Spec)):
            found.append(part)
    return found


def _unused_file(spec, record, ranks, held, environ, today):
    name, paths = name_of(spec), model_delete.files_of(spec, environ)
    if (not paths or name not in ranks or name not in record.files or name in record.kept
            or any(os.path.islink(p) for p in paths)
            or model_delete.why_not(spec, held, environ) is not None):
        return None
    since, written = _newer_since(record.turns, ranks[name], ranks), _written(paths)
    if since is None or written is None:
        return None
    days = (today - max(since, written, *record.files[name].values())).days
    if days < UNUSED_DAYS:
        return None
    if not isinstance(spec, ct2_models.Ct2Spec):
        paths = paths + model_delete.parts_of(spec, environ)
    return Unused(name, spec, FILE, model_delete.size_of(paths), days)


def _old_part(spec, record, environ, today):
    """What an unfinished download left UNUSED_DAYS days ago. One that runs writes all the time."""
    name, paths = part_name(spec), model_delete.parts_of(spec, environ)
    if not paths or name not in record.files or name in record.kept:
        return None
    written = _written(paths)
    if written is None:
        return None
    days = (today - max(written, record.files[name]['seen'])).days
    if days < UNUSED_DAYS:
        return None
    return Unused(name, spec, PART, model_delete.size_of(paths), days)
