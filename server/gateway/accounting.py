# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's accounting and audit records (server plan Task 13; #20, server/DESIGN-accounts.md).

Two tables, in the key store's SQLite file by default (the account service of Task 15 reads the
same file) or in a file of their own (settings.accounting_db):

    usage_daily(key_id, day, requests, audio_s, decode_s, errors)    one row per key per UTC day
    audit(id, ts, actor, action, target, detail_json)                append-only

`usage_daily` is the durable record of what each key used. It is NOT what enforces the daily
audio quota: that is gateway/limits.py, per process, reset by a restart. The two are
deliberately separate (a quota refund must never rewrite history).

Usage is booked after the response has gone out (a Starlette background task), so a slow or
locked database never delays a transcription; a write that fails is logged by its exception
class and lost, never retried and never allowed to fail the request.

PRIVACY: a row holds numbers, a UTC day and a key id; an audit row holds an actor, an action, a
target and a `detail` whose keys come from an allow-list and whose values are short plain data.
A value that looks like a whole API key is refused. Nothing here logs. No transcript text, audio,
prompt, hotword, post-processing rule or key can be stored, by construction rather than by care.

Like KeyStore, every operation opens its own short-lived connection: the gateway, keyctl and the
account service are separate processes sharing one file.
"""
import json
import math
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass

from gateway import keys

KeyConfigError = keys.KeyConfigError

ACTIONS = ('sign_in', 'key_issued', 'key_revoked', 'key_expired', 'limit_changed',
           'admin_action')
# `result` is on the list beyond the plan's seven: Task 15 records a refused sign-in as
# detail.result=denied.
DETAIL_KEYS = frozenset({'name', 'prefix', 'expires', 'allowed_models', 'limit', 'old', 'new',
                         'result'})
MAX_TEXT = 200          # longest string a detail value, actor or target may be
MAX_ITEMS = 64          # longest list a detail value may be
_KEY_LIKE = re.compile(r'wn_[A-Za-z0-9_-]{43}')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_daily (
    key_id    INTEGER NOT NULL,
    day       TEXT    NOT NULL,
    requests  INTEGER NOT NULL DEFAULT 0,
    audio_s   REAL    NOT NULL DEFAULT 0,
    decode_s  REAL    NOT NULL DEFAULT 0,
    errors    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (key_id, day)
);
CREATE TABLE IF NOT EXISTS audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          INTEGER NOT NULL,
    actor       TEXT    NOT NULL,
    action      TEXT    NOT NULL CHECK (action IN (%s)),
    target      TEXT    NOT NULL,
    detail_json TEXT    NOT NULL
);
""" % ', '.join("'%s'" % a for a in ACTIONS)


@dataclass(frozen=True)
class UsageRow:
    key_id: int
    day: str
    requests: int
    audio_s: float
    decode_s: float
    errors: int


@dataclass(frozen=True)
class AuditRow:
    id: int
    ts: int
    actor: str
    action: str
    target: str
    detail: dict


def _text(value, what):
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise ValueError('%s must be a string of at most %d characters' % (what, MAX_TEXT))
    if _KEY_LIKE.search(value):
        raise ValueError('%s looks like an API key; keys are never recorded' % what)
    return value


def _detail_value(name, value):
    """`value` if it is plain data (None, bool, a number, a short string, or a short list of
    short strings), else ValueError."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError('detail %s must be finite' % name)
        return value
    if isinstance(value, str):
        return _text(value, 'detail %s' % name)
    if isinstance(value, (list, tuple)) and len(value) <= MAX_ITEMS \
            and all(isinstance(item, str) for item in value):
        return [_text(item, 'detail %s' % name) for item in value]
    raise ValueError('detail %s must be plain data (a short string, a number, or a short list '
                     'of strings)' % name)


class Accounting:
    """Usage and audit records in the SQLite file at `path`. `clock` is wall-clock seconds
    (time.time); it names the UTC day of a usage row and stamps an audit row."""

    def __init__(self, path, clock=time.time):
        self.path = str(path)
        self._clock = clock
        try:
            with closing(self._connect()) as db, db:
                db.executescript(_SCHEMA)
        except sqlite3.DatabaseError:
            raise KeyConfigError('refusing to start: %s is not a usable accounting database'
                                 % self.path)

    @classmethod
    def from_settings(cls, settings, clock=None):
        """The Accounting the settings ask for, or None when there is no database to put it in
        (no key store and no accounting_db: a static key file has no key ids to book under)."""
        path = settings.accounting_db or settings.key_db
        if not path:
            return None
        if settings.accounting_db:
            keys._create_private(path)    # a database of its own is private like the key store
        return cls(path, **({'clock': clock} if clock else {}))

    def _connect(self):
        return sqlite3.connect(self.path, timeout=5)

    # ---- writing ---------------------------------------------------------------------------

    def record_usage(self, key_id, audio_s, decode_s, status):
        """Add one request to `key_id`'s row for today (UTC). `audio_s` is the audio the request
        had decoded, `decode_s` the time the decoder spent on it, `status` the HTTP status it got;
        400 and above counts as an error."""
        if isinstance(key_id, bool) or not isinstance(key_id, int):
            raise ValueError('key_id must be an integer')
        for name, value in (('audio_s', audio_s), ('decode_s', decode_s)):
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError('%s must be a finite number, not negative' % name)
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise ValueError('status must be an HTTP status code')
        day = time.strftime('%Y-%m-%d', time.gmtime(self._clock()))
        with closing(self._connect()) as db, db:
            db.execute('INSERT INTO usage_daily (key_id, day, requests, audio_s, decode_s, errors) '
                       'VALUES (?, ?, 1, ?, ?, ?) '
                       'ON CONFLICT (key_id, day) DO UPDATE SET '
                       'requests = requests + 1, audio_s = audio_s + excluded.audio_s, '
                       'decode_s = decode_s + excluded.decode_s, errors = errors + excluded.errors',
                       (key_id, day, float(audio_s), float(decode_s), 1 if status >= 400 else 0))

    def audit(self, actor, action, target, **detail):
        """Append an audit row. `action` is one of ACTIONS; `detail` keys must be in DETAIL_KEYS
        and their values plain data. Anything else raises ValueError and writes nothing."""
        if action not in ACTIONS:
            raise ValueError('action must be one of %s' % ', '.join(ACTIONS))
        unknown = sorted(set(detail) - DETAIL_KEYS)
        if unknown:
            raise ValueError('audit detail may only carry %s (got %s)'
                             % (', '.join(sorted(DETAIL_KEYS)), ', '.join(unknown)))
        row = (int(self._clock()), _text(actor, 'actor'), action, _text(target, 'target'),
               json.dumps({k: _detail_value(k, v) for k, v in detail.items()}, sort_keys=True))
        with closing(self._connect()) as db, db:
            db.execute('INSERT INTO audit (ts, actor, action, target, detail_json) '
                       'VALUES (?, ?, ?, ?, ?)', row)

    # ---- reading ---------------------------------------------------------------------------

    def usage_rows(self, key_id=None):
        """Usage rows, oldest day first, optionally only one key's."""
        sql, args = 'SELECT key_id, day, requests, audio_s, decode_s, errors FROM usage_daily', ()
        if key_id is not None:
            sql, args = sql + ' WHERE key_id = ?', (key_id,)
        with closing(self._connect()) as db:
            return [UsageRow(*row) for row in db.execute(sql + ' ORDER BY day, key_id', args)]

    def usage_totals(self):
        """{key_id: (requests, audio_s)} summed over every day, one row per key read from the
        database (not one per key per day)."""
        with closing(self._connect()) as db:
            return {row[0]: (row[1], row[2]) for row in db.execute(
                'SELECT key_id, SUM(requests), SUM(audio_s) FROM usage_daily GROUP BY key_id')}

    def audit_rows(self, action=None, limit=None, newest_first=False):
        """Audit rows in the order they were written (or newest first), optionally only one
        action and at most `limit` of them."""
        sql, args = 'SELECT id, ts, actor, action, target, detail_json FROM audit', ()
        if action is not None:
            sql, args = sql + ' WHERE action = ?', (action,)
        sql += ' ORDER BY id DESC' if newest_first else ' ORDER BY id'
        if limit is not None:
            sql, args = sql + ' LIMIT ?', args + (int(limit),)
        with closing(self._connect()) as db:
            return [AuditRow(r[0], r[1], r[2], r[3], r[4], json.loads(r[5]))
                    for r in db.execute(sql, args)]
