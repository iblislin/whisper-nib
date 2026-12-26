# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The per-day dictation tally behind the activity heatmap of the 「狀態」 page (#16).

Every finished dictation adds one utterance and its counts to today's row: how many Han
characters, Latin words, characters in all, and Whisper tokens the post-processed text has.
Only counts are kept, never text. The file lives in the per-user data dir
(`app_paths.daily_stats_path`), is never rotated, and is not part of the recordings folder.

The counting rules are `tools/dictation_stats.py`'s, copied rather than imported (that script
needs the `tokenizers` package at import time and is not part of an installed app):
`HAN` / `LATIN_WORD` are its patterns, `total_chars` is `len(text.strip())`, and tokens are
the ids of `tokenizer.encode(text, add_special_tokens=False)` -- no leading space, unlike the
prompt counters of `prompt_budget`. `tests/test_daily_stats.py` pins the two against each other.
Without a tokenizer the token count is 0 for that dictation, never an error.

The file is JSON, replaced atomically (temp file + `os.replace`), so a crash mid-write leaves
the previous version. A file that cannot be read is set aside as `*.unreadable` and counting
starts again, rather than overwriting what might be recoverable.

On Linux the older `dictation-stats.tsv` (made from the journal by `tools/dictation_stats.py`)
is merged in once: per day the larger of each counter wins, so a day that both know about is
never counted twice. The file records that the import ran.

Nothing here touches Qt. `record_async` runs the counting and the write on one worker thread so
the GUI thread only queues the text.
"""
import csv
import datetime
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

# the counters of one day, in the order of tools/dictation_stats.py FIELDS[1:]
COUNTERS = ('utterances', 'han_chars', 'latin_words', 'total_chars', 'whisper_tokens')
VERSION = 1

# The tool's patterns. HAN is the same character set as the tool's literal ranges (CJK Extension
# A, the Unified Ideographs, the Compatibility Ideographs), built from code points because
# tests/test_i18n_coverage.py allows no Han literal in the code; the test pins the two to the
# same characters.
HAN = re.compile('[' + ''.join(f'{chr(first)}-{chr(last)}' for first, last in (
    (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF))) + ']')
LATIN_WORD = re.compile('[A-Za-z]+')

LEGACY_TSV_ENV = 'WHISPER_STATS_TSV'        # the same override tools/dictation_stats.py reads


def legacy_tsv_path(environ=None, platform=None):
    """The Linux `dictation-stats.tsv` to import (tools/dictation_stats.py STATS_TSV), or None
    on any other platform."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    from whisperwriter import app_paths
    if not platform.startswith('linux') or app_paths.is_appimage_build(environ):
        return None         # (the AppImage, #33, takes nothing over from a source install)
    return environ.get(LEGACY_TSV_ENV) or os.path.expanduser(
        '~/.local/share/whisperwriter/dictation-stats.tsv')


def count_text(text, tokenizer=None):
    """The counters of ONE dictation (utterances is 1). `tokenizer` is what prompt_budget.load_tokenizer
    gives, or None / failing, which counts 0 tokens."""
    text = (text or '').strip()
    tokens = 0
    if tokenizer is not None:
        try:
            from whisperwriter import prompt_budget
            tokens = prompt_budget.token_length(text, tokenizer)
        except Exception:
            tokens = 0
    return {
        'utterances': 1,
        'han_chars': len(HAN.findall(text)),
        'latin_words': len(LATIN_WORD.findall(text)),
        'total_chars': len(text),
        'whisper_tokens': tokens,
    }


def _empty_row():
    return dict.fromkeys(COUNTERS, 0)


def _clean_row(row):
    """`row` as a dict of non-negative ints for every counter, or None when it is not a row."""
    if not isinstance(row, dict):
        return None
    out = _empty_row()
    for key in COUNTERS:
        value = row.get(key, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        out[key] = value
    return out


def _valid_day(text):
    try:
        datetime.date.fromisoformat(text)
    except (TypeError, ValueError):
        return False
    return True


def read_tsv(path):
    """The rows of a `dictation-stats.tsv` as {iso date: counters}; unreadable rows are skipped
    and an unreadable file is {}."""
    rows = {}
    try:
        with open(path, encoding='utf-8', newline='') as f:
            for record in csv.DictReader(f, delimiter='\t'):
                day = (record.get('date') or '').strip()
                try:
                    row = {key: int(record[key]) for key in COUNTERS}
                except (KeyError, TypeError, ValueError):
                    continue
                row = _clean_row(row)
                if row is not None and _valid_day(day):
                    rows[day] = row
    except (OSError, UnicodeDecodeError, csv.Error):
        return {}
    return rows


def merge_max(days, other):
    """Fold `other` into `days` ({iso date: counters}): per day the larger of each counter."""
    for day, row in other.items():
        mine = days.setdefault(day, _empty_row())
        for key in COUNTERS:
            mine[key] = max(mine[key], row[key])
    return days


class DailyStats:
    def __init__(self, path, legacy_tsv=None, today=datetime.date.today):
        self.path = path
        self.legacy_tsv = legacy_tsv
        self._today = today
        self._lock = threading.RLock()
        self._days = None               # loaded on first use
        self._imported = False
        self._executor = None

    # -- file ---------------------------------------------------------------------------------
    def _load(self):
        """Read the file (once) and run the TSV import (once, ever)."""
        if self._days is not None:
            return
        days, imported = {}, False
        try:
            with open(self.path, encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict) or not isinstance(data.get('days', {}), dict):
                raise ValueError('not a daily-stats file')
            for day, row in data.get('days', {}).items():
                row = _clean_row(row)
                if row is None or not _valid_day(day):
                    raise ValueError('a bad row')
                days[day] = row
            imported = bool(data.get('imported_tsv'))
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self._set_aside()
            days, imported = {}, False
        self._days, self._imported = days, imported
        if not self._imported and self.legacy_tsv and os.path.isfile(self.legacy_tsv):
            merge_max(self._days, read_tsv(self.legacy_tsv))
            self._imported = True
            self._save()

    def _set_aside(self):
        try:
            os.replace(self.path, self.path + '.unreadable')
        except OSError:
            pass

    def _save(self):
        data = {'version': VERSION, 'imported_tsv': self._imported,
                'days': {day: self._days[day] for day in sorted(self._days)}}
        try:
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
            tmp = f'{self.path}.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass            # counting is a courtesy: never let it break a dictation

    # -- use ----------------------------------------------------------------------------------
    def record(self, text, tokenizer=None, day=None):
        """Add one dictation to `day` (default: today). Empty text (the thread's result after
        an error) is not a dictation and adds nothing."""
        if not (text or '').strip():
            return
        counts = count_text(text, tokenizer)
        day = (day or self._today()).isoformat()
        with self._lock:
            self._load()
            row = self._days.setdefault(day, _empty_row())
            for key in COUNTERS:
                row[key] += counts[key]
            self._save()

    def record_async(self, text, tokenizer_source=None, day=None):
        """`record` on the worker thread. `tokenizer_source()` is called there and returns a
        tokenizer, or raises (no tokenizer on this machine: 0 tokens)."""
        if not (text or '').strip():
            return
        day = day or self._today()          # the day the dictation finished, not the day it ran
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='daily-stats')
            executor = self._executor
        executor.submit(self._work, text, tokenizer_source, day)

    def _work(self, text, tokenizer_source, day):
        tokenizer = None
        if tokenizer_source is not None:
            try:
                tokenizer = tokenizer_source()
            except Exception:
                tokenizer = None
        try:
            self.record(text, tokenizer, day)
        except Exception:
            import traceback
            traceback.print_exc()

    def snapshot(self):
        """{iso date: counters}: a copy, safe to use on any thread."""
        with self._lock:
            self._load()
            return {day: dict(row) for day, row in self._days.items()}

    def wait(self):
        """Block until the queued `record_async` calls are done (tests, and exit)."""
        with self._lock:
            executor = self._executor
        if executor is not None:
            executor.submit(lambda: None).result()

    def close(self):
        with self._lock:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=True)


_default = None
_default_lock = threading.Lock()


def default():
    """The app's one DailyStats (the user data dir's file, the Linux TSV as the import)."""
    global _default
    with _default_lock:
        if _default is None:
            from whisperwriter import app_paths
            _default = DailyStats(app_paths.daily_stats_path(), legacy_tsv_path())
        return _default


def tokenizer_source(model_dir=None, model_name=None):
    """A callable for `record_async`: the Whisper tokenizer the app counts its prompts with."""
    def source():
        from whisperwriter import prompt_budget
        return prompt_budget.tokenizer_for(model_dir, model_name)
    return source
