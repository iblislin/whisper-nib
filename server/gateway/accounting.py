# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's accounting and audit records (server plan Task 13; #20, server/DESIGN-accounts.md).

Three tables, in the key store's SQLite file by default (the account service of Task 15 reads the
same file) or in a file of their own (settings.accounting_db):

    usage_daily(key_id, day, <counters>)              one row per key per UTC day
    usage_server_daily(day, model, device, <counters>)   server-wide, per day, model and device
    audit(id, ts, actor, action, target, detail_json)    append-only

The counters (#46) are the same in both usage tables: `requests`; `successes`; the failures
split by class (`refused` = 401/403, `limited` = 429 rate or quota, `busy` = 503 queue full or
timed out, or the client hung up before its text was ready (#357), `upstream` = the backend failed or rejected the request, `invalid` = the request was
malformed), so requests = successes + the five classes; `audio_s` (audio decoded);
`decode_s` = PROCESSING seconds: the time from forwarding the audio to the backend until its
result returned, which with max_concurrent=1 approximates the GPU (or CPU) time the request
occupied; `queue_s` = the wait for a decode slot; `tokens` = the output tokens, ESTIMATED from
the text (estimate_tokens: the backend answers plain text and the gateway has no tokenizer).
`errors` is kept from before #46: failures in total.

`usage_daily` is the durable record of what each key used (a request with no key, a refused 401,
is only in the server-wide table: there is no key to book it under). `usage_server_daily` is the
server-wide totals, split by the model that decoded and the device it ran on (the operator's
WHISPERNIB_BACKEND_DEVICE: the gateway cannot see the backend's device itself). Neither is what
enforces the daily audio quota: that is gateway/limits.py, per process, reset by a restart. The
two are deliberately separate (a quota refund must never rewrite history).

A database made before #46 is migrated on open: the new columns are added to `usage_daily`
(`successes` backfilled as requests - errors; the failure classes of old rows are not known and
stay 0) and `usage_server_daily` is seeded from it, once, without model or device.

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
           'admin_action', 'app_code_issued', 'app_code_reused',    # the last two: #48
           # the re-check of an owner's access (#29): the owner lost it (their keys are revoked,
           # one key_revoked row each, and their sessions ended), is suspended, works again
           'access_ended', 'access_suspended', 'access_resumed')
# `result` is on the list beyond the plan's seven: Task 15 records a refused sign-in as
# detail.result=denied. `via` (how a key was issued or revoked: 'app'), `device` (the app's
# device name), `port` (the app's loopback port) and `key_id` (the key a replayed code had made)
# were added for the app sign-in (#48). `reason` is a fixed word of the re-check (#29).
DETAIL_KEYS = frozenset({'name', 'prefix', 'expires', 'allowed_models', 'limit', 'old', 'new',
                         'result', 'via', 'device', 'port', 'key_id', 'reason'})
MAX_TEXT = 200          # longest string a detail value, actor or target may be
MAX_ITEMS = 64          # longest list a detail value may be
_KEY_LIKE = re.compile(r'wn_[A-Za-z0-9_-]{43}')

OUTCOMES = ('ok', 'refused', 'limited', 'busy', 'upstream', 'invalid')
FAILURE_CLASSES = OUTCOMES[1:]
# (column, SQL type) of the counters #46 added to usage_daily; a fresh database has them from
# the start, an older one gets them from _migrate.
_ADDED_COLUMNS = (('successes', 'INTEGER'), ('refused', 'INTEGER'), ('limited', 'INTEGER'),
                  ('busy', 'INTEGER'), ('upstream', 'INTEGER'), ('invalid', 'INTEGER'),
                  ('queue_s', 'REAL'), ('tokens', 'INTEGER'))
_COUNTERS = ('requests', 'successes') + FAILURE_CLASSES + ('audio_s', 'decode_s', 'queue_s',
                                                           'tokens')
_SUMS = ', '.join('COALESCE(SUM(%s), 0)' % c for c in _COUNTERS)
_LABEL = re.compile(r'^[A-Za-z0-9._:/@+-]{1,100}$')
# What the model's own tokenizer measured on this project's text (2026-12-11, Whisper large-v3
# turbo vocabulary): 14,055 Han characters = 15,729 tokens (1.12 per character); 7,855 letters of
# English words = 1,663 tokens (4.7 letters per token).
TOKENS_PER_HAN = 1.12
LETTERS_PER_TOKEN = 4.7
_HAN = re.compile('[　-ヿ㐀-䶿一-鿿＀-￯]')

# The audit table's CHECK lists the actions, and SQLite cannot alter a CHECK: a table made before an
# action was added is rebuilt by _migrate_audit.
_AUDIT_TABLE = """CREATE TABLE audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          INTEGER NOT NULL,
    actor       TEXT    NOT NULL,
    action      TEXT    NOT NULL CHECK (action IN (%s)),
    target      TEXT    NOT NULL,
    detail_json TEXT    NOT NULL
)""" % ', '.join("'%s'" % a for a in ACTIONS)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_daily (
    key_id    INTEGER NOT NULL,
    day       TEXT    NOT NULL,
    requests  INTEGER NOT NULL DEFAULT 0,
    audio_s   REAL    NOT NULL DEFAULT 0,
    decode_s  REAL    NOT NULL DEFAULT 0,
    errors    INTEGER NOT NULL DEFAULT 0,
    successes INTEGER NOT NULL DEFAULT 0,
    refused   INTEGER NOT NULL DEFAULT 0,
    limited   INTEGER NOT NULL DEFAULT 0,
    busy      INTEGER NOT NULL DEFAULT 0,
    upstream  INTEGER NOT NULL DEFAULT 0,
    invalid   INTEGER NOT NULL DEFAULT 0,
    queue_s   REAL    NOT NULL DEFAULT 0,
    tokens    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (key_id, day)
);
CREATE TABLE IF NOT EXISTS usage_server_daily (
    day       TEXT    NOT NULL,
    model     TEXT    NOT NULL,
    device    TEXT    NOT NULL,
    requests  INTEGER NOT NULL DEFAULT 0,
    successes INTEGER NOT NULL DEFAULT 0,
    refused   INTEGER NOT NULL DEFAULT 0,
    limited   INTEGER NOT NULL DEFAULT 0,
    busy      INTEGER NOT NULL DEFAULT 0,
    upstream  INTEGER NOT NULL DEFAULT 0,
    invalid   INTEGER NOT NULL DEFAULT 0,
    audio_s   REAL    NOT NULL DEFAULT 0,
    decode_s  REAL    NOT NULL DEFAULT 0,
    queue_s   REAL    NOT NULL DEFAULT 0,
    tokens    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, model, device)
);
""" + _AUDIT_TABLE.replace('CREATE TABLE audit', 'CREATE TABLE IF NOT EXISTS audit') + ';\n'


@dataclass(frozen=True)
class UsageRow:
    key_id: int
    day: str
    requests: int
    audio_s: float
    decode_s: float
    errors: int


@dataclass(frozen=True)
class Totals:
    """Counters summed over some rows (#46). See the module docstring for what each is."""
    requests: int = 0
    successes: int = 0
    refused: int = 0
    limited: int = 0
    busy: int = 0
    upstream: int = 0
    invalid: int = 0
    audio_s: float = 0.0
    processing_s: float = 0.0
    queue_s: float = 0.0
    tokens: int = 0

    @property
    def failures(self):
        return self.requests - self.successes

    def __add__(self, other):
        return Totals(**{name: getattr(self, name) + getattr(other, name)
                         for name in self.__dataclass_fields__})


@dataclass(frozen=True)
class ServerRow:
    """One row of the server-wide table: a day, the model that decoded and the device."""
    day: str
    model: str
    device: str
    totals: Totals


@dataclass(frozen=True)
class AuditRow:
    id: int
    ts: int
    actor: str
    action: str
    target: str
    detail: dict


def _totals(row):
    """Totals from a row of _SUMS, in the order of _COUNTERS (audio_s, decode_s, queue_s and
    tokens last: decode_s is the processing time)."""
    values = dict(zip(_COUNTERS, row))
    values['processing_s'] = values.pop('decode_s')
    return Totals(**values)


def clean_label(value):
    """A model id or device name safe to store and to show: itself when it is 1 to 100 plain
    characters (letters, digits and . _ : / @ + -), '' for None or '', else 'other'. Nothing that
    came from a request is stored as it arrived: this is the only door a label passes."""
    if value is None or value == '':
        return ''
    if isinstance(value, str) and _LABEL.match(value):
        return value
    return 'other'


def estimate_tokens(text):
    """About how many Whisper output tokens `text` is: 1.12 per Han character (kana, CJK and
    full-width punctuation included) plus 1 per 4.7 other non-blank characters, rounded, and at
    least 1 for any text. 0 for nothing. An estimate, not a count: the backend returns plain
    text and the gateway has no tokenizer; the two ratios are what the model's tokenizer
    measured on this project's text (see TOKENS_PER_HAN)."""
    if not isinstance(text, str):
        return 0
    stripped = ''.join(text.split())
    if not stripped:
        return 0
    han = len(_HAN.findall(stripped))
    other = len(stripped) - han
    return max(1, round(han * TOKENS_PER_HAN + other / LETTERS_PER_TOKEN))


def outcome_for_status(status):
    """The outcome class of an HTTP status when the caller did not say which: 401/403 refused,
    429 limited, 503 busy, other 5xx upstream, other 4xx invalid."""
    if status < 400:
        return 'ok'
    if status in (401, 403):
        return 'refused'
    if status == 429:
        return 'limited'
    if status == 503:
        return 'busy'
    return 'upstream' if status >= 500 else 'invalid'


def _migrate(db):
    """Bring a usage table made before #46 up to date, safely when several processes open the
    same file at once: the columns are added one by one and a duplicate-column error from a
    process that lost the race is ignored (the column is there, which is the point); the
    server-wide table is seeded from the key rows by a single INSERT .. SELECT that runs only
    while that table is empty, so it happens once however many processes get here."""
    have = {row[1] for row in db.execute('PRAGMA table_info(usage_daily)')}
    for name, sql_type in _ADDED_COLUMNS:
        if name in have:
            continue
        try:
            db.execute('ALTER TABLE usage_daily ADD COLUMN %s %s NOT NULL DEFAULT 0'
                       % (name, sql_type))
        except sqlite3.OperationalError:
            if name not in {row[1] for row in db.execute('PRAGMA table_info(usage_daily)')}:
                raise
            continue
        if name == 'successes':
            db.execute('UPDATE usage_daily SET successes = requests - errors')
    db.commit()
    columns = ', '.join('SUM(%s)' % c for c in ('requests', 'successes') + FAILURE_CLASSES
                        + ('audio_s', 'decode_s', 'queue_s', 'tokens'))
    db.execute("INSERT INTO usage_server_daily (day, model, device, requests, successes, refused, "
               "limited, busy, upstream, invalid, audio_s, decode_s, queue_s, tokens) "
               "SELECT day, '', '', " + columns + " FROM usage_daily "
               "WHERE NOT EXISTS (SELECT 1 FROM usage_server_daily) GROUP BY day")
    db.commit()


def _audit_current(db):
    """True when the audit table's CHECK names every action in ACTIONS."""
    row = db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'audit'"
                     ).fetchone()
    return row is not None and all("'%s'" % action in row[0] for action in ACTIONS)


def _migrate_audit(db):
    """Rebuild an audit table whose CHECK predates an action in ACTIONS: the rows keep their ids
    (so does the numbering that follows). The write lock is taken first and the question asked
    again under it, so when several processes open an old file together exactly one rebuilds
    and the others find it done; an old version of the gateway that is still running only ever
    inserts actions the new CHECK also allows."""
    if _audit_current(db):
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        if not _audit_current(db):
            db.execute('ALTER TABLE audit RENAME TO audit_old')
            db.execute(_AUDIT_TABLE)
            db.execute('INSERT INTO audit (id, ts, actor, action, target, detail_json) '
                       'SELECT id, ts, actor, action, target, detail_json FROM audit_old')
            db.execute('DROP TABLE audit_old')
        db.commit()
    except BaseException:
        db.rollback()
        raise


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
                _migrate(db)
                _migrate_audit(db)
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
        return keys.connect(self.path)

    # ---- writing ---------------------------------------------------------------------------

    def record_usage(self, key_id, audio_s, decode_s, status, *, outcome=None, queue_s=0.0,
                     tokens=0, model='', device=''):
        """Add one request to today's rows (UTC): `key_id`'s row, and the server-wide row of
        (today, `model`, `device`), in one transaction. `key_id` None (no key: a refused 401)
        books the server-wide row only.

        `audio_s` is the audio the request had decoded, `decode_s` the time from forwarding it to
        the backend until the result returned (processing time), `queue_s` the wait for a decode
        slot, `tokens` the output tokens (estimate_tokens), `status` the HTTP status it got. The
        `outcome` (one of OUTCOMES) says which counter the request belongs to; left out, the status
        decides (outcome_for_status). `model` and `device` are labels (clean_label); a request
        that did not reach the decoder has none."""
        if key_id is not None and (isinstance(key_id, bool) or not isinstance(key_id, int)):
            raise ValueError('key_id must be an integer')
        for name, value in (('audio_s', audio_s), ('decode_s', decode_s), ('queue_s', queue_s)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(value) or value < 0:
                raise ValueError('%s must be a finite number, not negative' % name)
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
            raise ValueError('tokens must be a non-negative integer')
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise ValueError('status must be an HTTP status code')
        if outcome is None:
            outcome = outcome_for_status(status)
        elif outcome not in OUTCOMES:
            raise ValueError('outcome must be one of %s' % ', '.join(OUTCOMES))
        day = time.strftime('%Y-%m-%d', time.gmtime(self._clock()))
        failed = 0 if outcome == 'ok' else 1
        counts = {name: 1 if name == outcome else 0 for name in ('ok',) + FAILURE_CLASSES}
        values = (counts['ok'], counts['refused'], counts['limited'], counts['busy'],
                  counts['upstream'], counts['invalid'], float(audio_s), float(decode_s),
                  float(queue_s), tokens)
        with closing(self._connect()) as db, db:
            if key_id is not None:
                db.execute(
                    'INSERT INTO usage_daily (key_id, day, requests, errors, successes, refused, '
                    'limited, busy, upstream, invalid, audio_s, decode_s, queue_s, tokens) '
                    'VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                    'ON CONFLICT (key_id, day) DO UPDATE SET '
                    'requests = requests + 1, errors = errors + excluded.errors, '
                    'successes = successes + excluded.successes, '
                    'refused = refused + excluded.refused, limited = limited + excluded.limited, '
                    'busy = busy + excluded.busy, upstream = upstream + excluded.upstream, '
                    'invalid = invalid + excluded.invalid, audio_s = audio_s + excluded.audio_s, '
                    'decode_s = decode_s + excluded.decode_s, queue_s = queue_s + excluded.queue_s, '
                    'tokens = tokens + excluded.tokens', (key_id, day, failed) + values)
            db.execute(
                'INSERT INTO usage_server_daily (day, model, device, requests, successes, '
                'refused, limited, busy, upstream, invalid, audio_s, decode_s, queue_s, tokens) '
                'VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT (day, model, device) DO UPDATE SET '
                'requests = requests + 1, successes = successes + excluded.successes, '
                'refused = refused + excluded.refused, limited = limited + excluded.limited, '
                'busy = busy + excluded.busy, upstream = upstream + excluded.upstream, '
                'invalid = invalid + excluded.invalid, audio_s = audio_s + excluded.audio_s, '
                'decode_s = decode_s + excluded.decode_s, queue_s = queue_s + excluded.queue_s, '
                'tokens = tokens + excluded.tokens',
                (day, clean_label(model), clean_label(device)) + values)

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

    def _day(self, days_ago=0):
        """The UTC day `days_ago` days before now, 'YYYY-MM-DD'."""
        return time.strftime('%Y-%m-%d', time.gmtime(self._clock() - days_ago * 86400))

    def first_day(self, days):
        """The first UTC day of a window of the last `days` days, today included."""
        return self._day(days - 1)

    def totals_since(self, first_day):
        """Server-wide Totals from `first_day` ('YYYY-MM-DD', UTC) to now, models and devices
        together."""
        with closing(self._connect()) as db:
            return _totals(db.execute('SELECT %s FROM usage_server_daily WHERE day >= ?'
                                      % _SUMS, (first_day,)).fetchone())

    def window(self, days):
        """Server-wide Totals of the last `days` UTC days, today included (1 = today)."""
        return self.totals_since(self._day(days - 1))

    def daily_totals(self, days):
        """[(day, Totals)] for each of the last `days` UTC days, oldest first, today included;
        a day on which nothing happened is an all-zero Totals, so a chart has no gaps."""
        first = self._day(days - 1)
        with closing(self._connect()) as db:
            found = {row[0]: _totals(row[1:]) for row in db.execute(
                'SELECT day, %s FROM usage_server_daily WHERE day >= ? GROUP BY day' % _SUMS,
                (first,))}
        return [(self._day(ago), found.get(self._day(ago), Totals()))
                for ago in range(days - 1, -1, -1)]

    def by_model_device(self, first_day):
        """[(model, device, Totals)] from `first_day` on, the one with the most processing time
        first."""
        with closing(self._connect()) as db:
            rows = [(row[0], row[1], _totals(row[2:])) for row in db.execute(
                'SELECT model, device, %s FROM usage_server_daily WHERE day >= ? '
                'GROUP BY model, device' % _SUMS, (first_day,))]
        return sorted(rows, key=lambda r: (-r[2].processing_s, -r[2].requests, r[0], r[1]))

    def server_rows(self):
        """Every server-wide row, oldest day first."""
        with closing(self._connect()) as db:
            return [ServerRow(row[0], row[1], row[2], _totals(row[3:])) for row in db.execute(
                'SELECT day, model, device, %s FROM usage_server_daily '
                'GROUP BY day, model, device ORDER BY day, model, device' % _SUMS)]

    def usage_by_key(self, first_day, key_ids=None):
        """{key_id: Totals} from `first_day` on, for every key with usage, or only for `key_ids`
        (an empty list: nothing)."""
        sql = 'SELECT key_id, %s FROM usage_daily WHERE day >= ?' % _SUMS
        args = [first_day]
        if key_ids is not None:
            key_ids = [int(k) for k in key_ids]
            if not key_ids:
                return {}
            # SQLite's variable limit is 32766 here; a user holds a handful of keys, an admin
            # asking for everyone passes None.
            sql += ' AND key_id IN (%s)' % ', '.join('?' * len(key_ids))
            args += key_ids
        with closing(self._connect()) as db:
            return {row[0]: _totals(row[1:]) for row in db.execute(
                sql + ' GROUP BY key_id', args)}

    def usage_for(self, first_day, key_ids):
        """The Totals of all of `key_ids` together from `first_day` on (a person's keys)."""
        return sum(self.usage_by_key(first_day, key_ids).values(), Totals())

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
