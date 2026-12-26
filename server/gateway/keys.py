# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's API keys (server plan Task 11; #20, server/DESIGN-accounts.md).

A key is `wn_` + 43 URL-safe base64 characters (32 random bytes). The store keeps only:

    prefix   the first 8 characters after `wn_`, visible, so a person can tell keys apart
    hash     hex SHA-256 of the whole key

A fast hash is enough because the key is 256 random bits: there is nothing to guess, so a
slow, salted hash (bcrypt, Argon2) would add latency to every request and no strength. The
plaintext key is returned by KeyStore.issue() once and never stored, logged or listed.

KeyStore is the SQLite layer (shared by the gateway, tools like keyctl and the account service of
Task 15, each in its own process, hence a short-lived connection per operation). A lookup cache
keeps a valid key's record for CACHE_TTL_S seconds: a revocation made by ANOTHER process shows up
at most that late; a revocation through the same KeyStore object is immediate; EXPIRY is checked
on every lookup, cached or not.

A key can also be SUSPENDED: the account service keeps, per owner, the time until which the
owner's access has been confirmed with their identity provider (`owner_access.valid_until`, #29).
Past it every key of that owner is refused, and works again as soon as the time is moved forward.
It is a time and not a flag on purpose: when nobody confirms anything any more (the account
service is stopped, the provider is unreachable), access ends by itself. No row, or no time in
it, means the owner is not re-checked.

Authenticator combines the store with the snapshot server's static key file (keyauth.py,
fail-closed, ALLOW_NO_AUTH exactly "1") and is what the gateway asks "who is this?".

PRIVACY: nothing here logs. A key never appears in a message, exception or log record.
"""
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass

import keyauth

KeyConfigError = keyauth.KeyConfigError


class KeyLimitError(ValueError):
    """The owner already holds as many active keys as issue(max_active=...) allows."""


class OwnerChangedError(ValueError):
    """The owner's sessions were ended after the caller looked (issue(generation=...))."""


class KeyExpiredError(ValueError):
    """The end asked for is not in the future (any more) when the key is written."""


CACHE_TTL_S = 30
# The latest end a key may get: 9999-12-30T00:00:00Z. Dates stop with the year 9999, and this
# leaves room for the time zone it is shown in and for the day after it (a calendar file's DTEND).
MAX_EXPIRES = 253402128000
KEY_PREFIX = 'wn_'
_KEY_RE = re.compile(r'^wn_[A-Za-z0-9_-]{43}$')
ROLES = ('user', 'admin')
SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS keys (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    prefix         TEXT    NOT NULL,
    hash           TEXT    NOT NULL UNIQUE,
    owner_provider TEXT    NOT NULL,
    owner_subject  TEXT    NOT NULL,
    name           TEXT    NOT NULL,
    created        INTEGER NOT NULL,
    expires        INTEGER,
    revoked        INTEGER,
    allowed_models TEXT,
    role           TEXT    NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin'))
);
CREATE INDEX IF NOT EXISTS keys_prefix ON keys (prefix);
CREATE INDEX IF NOT EXISTS keys_owner ON keys (owner_provider, owner_subject);
"""
# What the account service knows about an owner as a whole (#29): `generation` counts how often
# all web sessions of the owner were ended (a session cookie carries the number it was made
# under), `valid_until` is the time their keys and sessions are good for, or NULL for no limit, and
# `ask_sign_in` is 1 while only a new sign-in of the person can move that time forward.
_OWNER_SCHEMA = """
CREATE TABLE IF NOT EXISTS owner_access (
    provider    TEXT    NOT NULL,
    subject     TEXT    NOT NULL,
    generation  INTEGER NOT NULL DEFAULT 0,
    valid_until INTEGER,
    ask_sign_in INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, subject)
);
"""
_COLUMNS = ('id, prefix, owner_provider, owner_subject, name, created, expires, revoked, '
            'allowed_models, role, (SELECT valid_until FROM owner_access WHERE '
            'provider = owner_provider AND subject = owner_subject), '
            '(SELECT valid_until FROM owner_access WHERE provider = owner_provider AND '
            'subject = owner_subject AND ask_sign_in = 1)')


@dataclass(frozen=True)
class KeyRecord:
    """A key's metadata. Never the key and never its hash."""
    id: int
    prefix: str
    owner_provider: str
    owner_subject: str
    name: str
    created: int
    expires: int | None
    revoked: int | None
    allowed_models: tuple | None
    role: str
    valid_until: int | None = None      # the owner's (see the module docstring), not the key's
    sign_in_by: int | None = None       # the same time when only a new sign-in can move it

    @property
    def display_prefix(self):
        return KEY_PREFIX + self.prefix

    def allows_model(self, model):
        """True when `model` may be used. A restricted key needs a named model that is on its
        list; an unrestricted key may use anything (including the gateway's default)."""
        if self.allowed_models is None:
            return True
        return model is not None and model in self.allowed_models

    def status(self, now):
        if self.revoked is not None:
            return 'revoked'
        if self.expires is not None and self.expires <= now:
            return 'expired'
        if self.valid_until is not None and self.valid_until <= now:
            return 'suspended'
        return 'active'


def _owner_access(db, owner):
    row = db.execute('SELECT generation, valid_until FROM owner_access WHERE provider = ? AND '
                     'subject = ?', tuple(owner)).fetchone()
    return (0, None) if row is None else (row[0], row[1])


def owner_generation(db, owner):
    """The owner's generation as `db` sees it: for a caller that compares it inside the
    transaction that writes what must not outlive the owner's access."""
    return _owner_access(db, owner)[0]


def access_holds(db, owner, generation, now):
    """True while `owner`'s sessions made under `generation` count: neither ended nor suspended."""
    current, valid_until = _owner_access(db, owner)
    return current == generation and (valid_until is None or valid_until > now)


def _hash(key):
    return hashlib.sha256(key.encode('ascii')).hexdigest()


def _record(row):
    models = None if row[8] is None else tuple(json.loads(row[8]))
    return KeyRecord(id=row[0], prefix=row[1], owner_provider=row[2], owner_subject=row[3],
                     name=row[4], created=row[5], expires=row[6], revoked=row[7],
                     allowed_models=models, role=row[9], valid_until=row[10],
                     sign_in_by=row[11])


BUSY_TIMEOUT_S = 5.0


def connect(path):
    """A connection to the shared SQLite file at `path` (key store, usage and audit tables,
    administrators): write-ahead logging, and a busy timeout.

    The file is written by the gateway, the account service and keyctl, separate processes (in
    Compose, separate containers on one volume). In WAL mode a reader never waits for the writer
    and the one writer never waits for readers; only two writers exclude each other, and the
    second waits up to BUSY_TIMEOUT_S for the first's commit before failing ('database is
    locked'). The mode is a property of the file and persists, so setting it on every open is
    free once set, and a file made by an older version is converted the first time a current
    process opens it (a brief exclusive lock, covered by the same timeout).

    WAL needs the database's directory to be writable (it keeps `<file>-wal` and `<file>-shm`
    beside it) and a local file system on one host (not NFS): both hold for the Compose `keydb`
    volume. If the file system cannot do WAL, SQLite keeps the old journal mode and nothing here
    fails.

    Switching a file to WAL while another connection is switching it too can answer 'database is
    locked' at once, without waiting for the busy timeout (measured: about 1 in 70 when six
    processes open an old file together), so that one statement is retried until the same
    deadline."""
    db = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S)
    deadline = time.monotonic() + BUSY_TIMEOUT_S
    while True:
        try:
            db.execute('PRAGMA journal_mode=WAL')
            return db
        except sqlite3.OperationalError as err:
            if 'locked' not in str(err) or time.monotonic() >= deadline:
                db.close()
                raise
            time.sleep(0.005 + random.random() * 0.02)


def _create_private(path):
    """Create `path` empty with mode 0600 in one step (O_EXCL: never follows a symlink, never
    widens an existing file). Already there is fine."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    os.close(fd)


class KeyStore:
    """The SQLite key store at `path`. `create=False` (the gateway) refuses a path that does
    not exist instead of silently creating an empty store at a mistyped location."""

    def __init__(self, path, clock=time.time, cache_ttl=CACHE_TTL_S, create=True):
        self.path = os.fspath(path)
        self._clock = clock
        self._ttl = cache_ttl
        self._cache = {}     # sha256 hex of a valid key -> (KeyRecord, fetched_at)
        if create:
            _create_private(self.path)
        elif not os.path.isfile(self.path):
            raise KeyConfigError('refusing to start: the key database %s does not exist. '
                                 'Create it with `python -m gateway.keyctl issue`.' % self.path)
        try:
            with closing(self._connect()) as db, db:
                if create:
                    version = db.execute('PRAGMA user_version').fetchone()[0]
                    if version > SCHEMA_VERSION:
                        raise KeyConfigError('the key database %s is from a newer version'
                                             % self.path)
                    db.executescript(_SCHEMA)
                    db.execute('PRAGMA user_version = %d' % SCHEMA_VERSION)
                # the gateway too: a database from before #29 has no such table, and the gateway
                # may open it before the account service does
                db.executescript(_OWNER_SCHEMA)
                db.execute('SELECT %s FROM keys LIMIT 1' % _COLUMNS).fetchall()
        except sqlite3.DatabaseError:
            raise KeyConfigError('refusing to start: %s is not a usable key database' % self.path)

    def _connect(self):
        return connect(self.path)

    # ---- writing ---------------------------------------------------------------------------

    def issue(self, owner, name, expires=None, allowed_models=None, role='user',
              max_active=None, generation=None, check=None, attach=None):
        """Create a key and return its plaintext, the only time it exists outside the caller.
        `owner` is (provider, subject); `expires` an absolute time (epoch seconds) or None;
        `allowed_models` a list of model ids or None for every model.

        `max_active`: raise KeyLimitError, writing nothing, when the owner already holds that
        many active (unrevoked, unexpired) keys. The count and the insert happen in one
        BEGIN IMMEDIATE transaction, so concurrent callers (threads, or other processes on the
        same file) cannot all pass the check and exceed the limit together.

        `generation`: raise OwnerChangedError, writing nothing, unless the owner's generation is
        still this one (same transaction): a request that was let in just before the owner's
        access was cut must not leave a new key behind.

        `check(db)`: called in that transaction before the insert; what it raises leaves the store
        unchanged. For a rule that may change while the request runs.

        `attach`: called as attach(key id, open connection) in the same transaction, after the
        insert. When it returns False the key is not written and OwnerChangedError is raised, and a
        process that ends in between leaves neither (#370)."""
        provider, subject = owner
        if not provider or not subject or not isinstance(provider, str) \
                or not isinstance(subject, str):
            raise ValueError('owner must be (provider, subject), both non-empty')
        if not isinstance(name, str) or not name.strip():
            raise ValueError('a key needs a name')
        now = int(self._clock())
        if expires is not None and not expires <= MAX_EXPIRES:     # `not`: nan is refused too
            raise ValueError('a key cannot end after the year 9999; leave the end out for a key '
                             'that has none')
        if expires is not None and expires <= now:
            raise KeyExpiredError('expires must be in the future')
        if allowed_models is not None:
            if isinstance(allowed_models, (str, bytes)) or \
                    not all(isinstance(m, str) and m for m in allowed_models):
                raise ValueError('allowed_models must be a list of model ids')
            allowed_models = json.dumps(list(allowed_models))
        if role not in ROLES:
            raise ValueError('role must be one of %s' % ', '.join(ROLES))
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')       # the write lock before the count is read
            if generation is not None and _owner_access(db, owner)[0] != generation:
                raise OwnerChangedError('the sessions of the owner were ended')
            if check is not None:
                check(db)
            if max_active is not None:
                held = db.execute('SELECT COUNT(*) FROM keys WHERE owner_provider = ? AND '
                                  'owner_subject = ? AND revoked IS NULL AND '
                                  '(expires IS NULL OR expires > ?)',
                                  (provider, subject, now)).fetchone()[0]
                if held >= max_active:
                    raise KeyLimitError('the owner already holds %d active keys' % held)
            key_id = db.execute(
                'INSERT INTO keys (prefix, hash, owner_provider, owner_subject, name, '
                'created, expires, revoked, allowed_models, role) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)',
                (key[len(KEY_PREFIX):len(KEY_PREFIX) + 8], _hash(key), provider, subject,
                 name.strip(), now, None if expires is None else int(expires),
                 allowed_models, role)).lastrowid
            if attach is not None and not attach(key_id, db):
                raise OwnerChangedError('what the key was made for is gone')
        return key

    def revoke(self, key_id, check=None):
        """Revoke a key. True when the id exists (revoking twice keeps the first time).
        `check(db)`: as for issue(), for who may revoke it."""
        with closing(self._connect()) as db, db:
            if check is not None:
                db.execute('BEGIN IMMEDIATE')       # nobody changes what it reads before the write
                check(db)
            exists = db.execute('SELECT 1 FROM keys WHERE id = ?', (key_id,)).fetchone()
            db.execute('UPDATE keys SET revoked = ? WHERE id = ? AND revoked IS NULL',
                       (int(self._clock()), key_id))
        self.forget_cached()    # this process stops accepting it at once; others after the TTL
        return exists is not None

    def revoke_owner(self, owner):
        """Revoke every unrevoked, unexpired key of `owner` (provider, subject) and return their
        records as they were.

        It also ends the owner's web sessions and voids their app sign-in codes that have no key
        yet, all in one transaction: whoever is about to make a key for them compares the
        generation (issue(generation=...)) and finds it changed, so none can appear afterwards
        from a request that was already let in."""
        owner = tuple(owner)
        now = int(self._clock())
        live = ('owner_provider = ? AND owner_subject = ? AND revoked IS NULL AND '
                '(expires IS NULL OR expires > ?)')
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            records = [_record(row) for row in db.execute(
                'SELECT %s FROM keys WHERE %s ORDER BY id' % (_COLUMNS, live), owner + (now,))]
            db.execute('UPDATE keys SET revoked = ? WHERE ' + live, (now,) + owner + (now,))
            db.execute('INSERT INTO owner_access (provider, subject, generation) VALUES (?, ?, 1) '
                       'ON CONFLICT (provider, subject) DO UPDATE SET '
                       'generation = generation + 1', owner)
            # the table is the account service's: a store that never ran one has none
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'app_codes'").fetchone():
                db.execute('DELETE FROM app_codes WHERE owner_provider = ? AND owner_subject = ? '
                           'AND key_id IS NULL', owner)
        self.forget_cached()
        return records

    def resume(self, owner, until):
        """Give a suspended owner (provider, subject) access again until the time `until`, by an
        administrator's decision. Always for a limited time: only a sign-in that passes the
        gate gives more. False, changing nothing, when the owner is not suspended."""
        now = int(self._clock())
        if until <= now:
            raise ValueError('until must be in the future')
        with closing(self._connect()) as db, db:
            changed = db.execute('UPDATE owner_access SET valid_until = ?, ask_sign_in = 1 WHERE '
                                 'provider = ? AND subject = ? AND valid_until <= ?',
                                 (int(until),) + tuple(owner) + (now,)).rowcount == 1
        self.forget_cached()
        return changed

    def forget_cached(self):
        """Drop the lookup cache: something else changed the database."""
        self._cache.clear()

    # ---- reading ---------------------------------------------------------------------------

    def list(self, owner=None, limit=None, newest_first=False):
        """The keys' records, oldest first (or newest first), optionally only `owner`'s
        (provider, subject) and at most `limit` of them."""
        sql, args = 'SELECT %s FROM keys' % _COLUMNS, ()
        if owner is not None:
            sql += ' WHERE owner_provider = ? AND owner_subject = ?'
            args = tuple(owner)
        sql += ' ORDER BY id DESC' if newest_first else ' ORDER BY id'
        if limit is not None:
            sql += ' LIMIT ?'
            args += (int(limit),)
        with closing(self._connect()) as db:
            return [_record(row) for row in db.execute(sql, args)]

    def get(self, key_id):
        """The record with this id, or None."""
        with closing(self._connect()) as db:
            row = db.execute('SELECT %s FROM keys WHERE id = ?' % _COLUMNS,
                             (key_id,)).fetchone()
        return None if row is None else _record(row)

    def owner_access(self, owner):
        """(generation, valid_until) of `owner` (provider, subject); (0, None) when nothing was
        ever recorded about them."""
        with closing(self._connect()) as db:
            return _owner_access(db, owner)

    def generations(self, provider):
        """{subject: generation} of everybody of `provider` something was recorded about (who is
        not listed is at 0)."""
        with closing(self._connect()) as db:
            return dict(db.execute('SELECT subject, generation FROM owner_access WHERE '
                                   'provider = ?', (provider,)))

    def sign_in_by(self, owner):
        """The time this owner's access ends unless they sign in again, or None when nothing is
        asked of them."""
        with closing(self._connect()) as db:
            row = db.execute('SELECT valid_until FROM owner_access WHERE provider = ? AND '
                             'subject = ? AND ask_sign_in = 1', tuple(owner)).fetchone()
        return None if row is None else row[0]

    def key_ids(self, owner):
        """The ids of every key `owner` (provider, subject) ever had, revoked and expired
        included: a person's usage is the usage of all of them."""
        with closing(self._connect()) as db:
            return [row[0] for row in db.execute(
                'SELECT id FROM keys WHERE owner_provider = ? AND owner_subject = ? ORDER BY id',
                tuple(owner))]

    def owners(self, key_ids):
        """{key id: (provider, subject)} for the ids that exist."""
        key_ids = [int(k) for k in key_ids]
        found = {}
        with closing(self._connect()) as db:
            for start in range(0, len(key_ids), 500):      # well under SQLite's variable limit
                chunk = key_ids[start:start + 500]
                for row in db.execute('SELECT id, owner_provider, owner_subject FROM keys '
                                      'WHERE id IN (%s)' % ', '.join('?' * len(chunk)), chunk):
                    found[row[0]] = (row[1], row[2])
        return found

    def count(self):
        """How many keys there are, revoked and expired ones included."""
        with closing(self._connect()) as db:
            return db.execute('SELECT COUNT(*) FROM keys').fetchone()[0]

    def lookup(self, presented, include_suspended=False, fresh=False):
        """The KeyRecord of a valid, unrevoked, unexpired key whose owner is not suspended
        (`include_suspended`: or is; for revoking it), else None.

        The candidate rows are found by prefix and the stored hash is compared with
        hmac.compare_digest. The cache is keyed by the hash, never the key."""
        if not isinstance(presented, str) or not _KEY_RE.match(presented):
            return None
        digest = _hash(presented)
        now = self._clock()
        hit = None if fresh else self._cache.get(digest)     # fresh: ask the database
        if hit is not None and now - hit[1] < self._ttl:
            record = hit[0]
        else:
            record = self._fetch(presented, digest)
            if record is None or record.revoked is not None:
                self._cache.pop(digest, None)
                return None
            self._cache[digest] = (record, now)
        state = record.status(now)                       # every call, cached or not
        return record if state == 'active' or (include_suspended and state == 'suspended') \
            else None

    def _fetch(self, presented, digest):
        prefix = presented[len(KEY_PREFIX):len(KEY_PREFIX) + 8]
        with closing(self._connect()) as db:
            rows = db.execute('SELECT %s, hash FROM keys WHERE prefix = ?' % _COLUMNS,
                              (prefix,)).fetchall()
        found = None
        for row in rows:     # no early exit: the work does not depend on which row matched
            if hmac.compare_digest(row[12], digest) and found is None:
                found = _record(row[:12])
        return found


@dataclass(frozen=True)
class Principal:
    """Who a request authenticated as. `key_id` is None for the static key file and for an
    open (ALLOW_NO_AUTH=1) server."""
    key_id: int | None
    name: str
    role: str
    allowed_models: tuple | None
    source: str      # 'store', 'file' or 'open'
    sign_in_by: int | None = None       # the key stops then unless its owner signs in again

    def allows_model(self, model):
        if self.allowed_models is None:
            return True
        return model is not None and model in self.allowed_models


OPEN = Principal(None, 'open', 'user', None, 'open')
_FILE = Principal(None, 'static-key-file', 'user', None, 'file')


class Authenticator:
    """The key store plus the static key file. `enabled` is False only for a server started
    with ALLOW_NO_AUTH=1 and no key anywhere."""

    def __init__(self, store=None, file_keys=()):
        self.store = store
        self.file_keys = list(file_keys)

    @classmethod
    def from_settings(cls, settings, clock=None):
        """Raises KeyConfigError when there is no key source and authentication was not
        explicitly switched off. A configured `key_db` that does not exist is an error even
        with ALLOW_NO_AUTH=1: that is a mistyped path, not a request to run open."""
        store = None
        if settings.key_db:
            store = KeyStore(settings.key_db, create=False, **({'clock': clock} if clock else {}))
        if store is None:
            file_keys = keyauth.load_keys(settings.key_file, allow_no_auth=settings.no_auth)
        else:
            try:    # the store is the source; the file is only an extra
                file_keys = keyauth.load_keys(settings.key_file, allow_no_auth=False)
            except KeyConfigError:
                file_keys = []
        return cls(store, file_keys)

    @property
    def enabled(self):
        return self.store is not None or bool(self.file_keys)

    def authenticate(self, authorization, fresh=False):
        """A Principal for `Authorization: Bearer <key>`, OPEN when authentication is off,
        else None. Blocking (SQLite) on a cache miss: call it off the event loop."""
        if not self.enabled:
            return OPEN
        if self.store is not None and isinstance(authorization, str) \
                and authorization.startswith('Bearer '):
            record = self.store.lookup(authorization[len('Bearer '):], fresh=fresh)
            if record is not None:
                return Principal(record.id, record.name, record.role, record.allowed_models,
                                 'store', record.sign_in_by)
        if self.file_keys and keyauth.key_matches(authorization, self.file_keys):
            return _FILE
        return None
