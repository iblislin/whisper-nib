# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one-time authorization codes of the app's browser sign-in (#48, docs/superpowers/specs/
2026-12-11-app-sign-in-design.md).

After the person agrees on the consent page, the account service issues a code and sends the
browser back to the app's loopback address with it. The app redeems it at /app/token, together
with the PKCE verifier it kept to itself, and only then does a key come into being. A code that
nobody redeems therefore guards nothing.

    issue(owner, challenge, redirect_uri, device_name) -> code
        a 32-byte random code, good for CODE_TTL_S (60) seconds. Only its SHA-256 is stored,
        with the S256 challenge, the redirect URI, the owner and the device name.
    redeem(code, verifier, redirect_uri) -> Grant | Refusal
        the code is USED UP by the first attempt, right or wrong (one UPDATE ... WHERE used = 0
        AND expires > now claims it, so two racing requests cannot both win), and only then are
        the verifier and the redirect URI checked. A wrong verifier therefore burns the code.
        A Refusal carries one fixed word, never the reason. Presenting a code that was already
        used is refused too and names the key the first redemption produced
        (`reused_key_id`), so the caller can revoke it (RFC 6749 section 4.1.2). When that key is
        still being made there is none to name: the row is marked and attach_key() refuses it.
    attach_key(code_hash, key_id)
        the caller records which key a Grant became.
    purge()
        deletes the rows that expired more than a day ago; a used row is kept that long so a
        replay is noticed.

The table lives in the key store's SQLite file (gateway/keys.py: one file, short-lived
connections). PRIVACY: nothing here logs, and a code is never stored, only its hash.
"""
import hashlib
import hmac
import re
import secrets
import time
from contextlib import closing
from dataclasses import dataclass

from accounts import oidc
from gateway import keys

CODE_TTL_S = 60
PURGE_AFTER_S = 86400
INVALID_GRANT = 'invalid_grant'
_VERIFIER = re.compile(r'[A-Za-z0-9._~-]{43,128}')       # RFC 7636 section 4.1
MAX_CODE_LENGTH = 256

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_codes (
    hash           TEXT    PRIMARY KEY,
    challenge      TEXT    NOT NULL,
    redirect_uri   TEXT    NOT NULL,
    owner_provider TEXT    NOT NULL,
    owner_subject  TEXT    NOT NULL,
    device_name    TEXT    NOT NULL,
    created        INTEGER NOT NULL,
    expires        INTEGER NOT NULL,
    used           INTEGER NOT NULL DEFAULT 0,
    key_id         INTEGER
);
"""


@dataclass(frozen=True)
class Grant:
    """A redeemed code: who it was issued to and for which device. `code_hash` is what
    attach_key() wants."""
    owner: tuple
    device_name: str
    code_hash: str


@dataclass(frozen=True)
class Refusal:
    """A refused redemption. `error` is always the same word, the only thing a client is told;
    `reused_key_id` is set only when the code had been redeemed before and that redemption was
    given a key; `reason` (malformed, unknown, expired, reused, pkce_mismatch, redirect_mismatch)
    is for the service's own log line and never leaves it."""
    error: str = INVALID_GRANT
    reused_key_id: int | None = None
    reason: str = 'unknown'


def _digest(code):
    return hashlib.sha256(code.encode('ascii')).hexdigest()


def _same(a, b):
    return hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8'))


class AppCodes:
    def __init__(self, path, clock=time.time):
        self.path = str(path)
        self._clock = clock
        with closing(self._connect()) as db, db:
            db.executescript(_SCHEMA)
        self.purge()

    def _connect(self):
        return keys.connect(self.path)

    def issue(self, owner, challenge, redirect_uri, device_name, generation=None):
        """Store a new code for `owner` (provider, subject) and return it, the only time it
        exists outside the database's hash.

        `generation`: raise keys.OwnerChangedError, writing nothing, unless the owner's generation
        is still this one (same transaction). Ending somebody's access deletes their codes, so a
        code written just afterwards would otherwise survive it."""
        provider, subject = owner
        code = secrets.token_urlsafe(32)
        now = int(self._clock())
        self.purge()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if generation is not None and keys.owner_generation(db, owner) != generation:
                raise keys.OwnerChangedError('the sessions of the owner were ended')
            db.execute('INSERT INTO app_codes (hash, challenge, redirect_uri, owner_provider, '
                       'owner_subject, device_name, created, expires, used, key_id) '
                       'VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL)',
                       (_digest(code), challenge, redirect_uri, provider, subject, device_name,
                        now, now + CODE_TTL_S))
        return code

    def redeem(self, code, verifier, redirect_uri):
        """A Grant, or a Refusal. See the module docstring for what counts and in what order."""
        if not isinstance(code, str) or not code or len(code) > MAX_CODE_LENGTH \
                or not code.isascii():
            return Refusal(reason='malformed')
        digest = _digest(code)
        now = int(self._clock())
        with closing(self._connect()) as db, db:
            claimed = db.execute('UPDATE app_codes SET used = 1 WHERE hash = ? AND used = 0 '
                                 'AND expires > ?', (digest, now)).rowcount == 1
            row = db.execute('SELECT challenge, redirect_uri, owner_provider, owner_subject, '
                             'device_name, used, key_id FROM app_codes WHERE hash = ?',
                             (digest,)).fetchone()
            if row is not None and not claimed and row[5]:
                # presented again: 2 makes attach_key() refuse, should the first redemption
                # still be on its way to its key
                db.execute('UPDATE app_codes SET used = 2 WHERE hash = ?', (digest,))
        if row is None:
            return Refusal(reason='unknown')
        if not claimed:
            if row[5]:                # used before: name its key (if it got one) for revocation
                return Refusal(reused_key_id=row[6], reason='reused')
            return Refusal(reason='expired')
        challenge, stored_uri, provider, subject, device = row[:5]
        if not isinstance(verifier, str) or not _VERIFIER.fullmatch(verifier) \
                or not _same(challenge, oidc.pkce_challenge(verifier)):
            return Refusal(reason='pkce_mismatch')
        if not isinstance(redirect_uri, str) or not _same(stored_uri, redirect_uri):
            return Refusal(reason='redirect_mismatch')
        return Grant((provider, subject), device, digest)

    def attach_key(self, code_hash, key_id, db=None):
        """Record that the redemption of `code_hash` produced key `key_id`. False, and the caller
        must not hand the key out, when the code is gone (the owner's access was cut while it was
        being redeemed: ending it deletes their codes) or was presented a second time
        meanwhile. `db`: an open connection whose transaction this belongs to (KeyStore.issue)."""
        if db is not None:
            return db.execute('UPDATE app_codes SET key_id = ? WHERE hash = ? AND used = 1',
                              (int(key_id), code_hash)).rowcount == 1
        with closing(self._connect()) as db, db:
            return db.execute('UPDATE app_codes SET key_id = ? WHERE hash = ? AND used = 1',
                              (int(key_id), code_hash)).rowcount == 1

    def purge(self):
        """Delete the codes that expired more than PURGE_AFTER_S ago; how many went."""
        with closing(self._connect()) as db, db:
            return db.execute('DELETE FROM app_codes WHERE expires < ?',
                              (int(self._clock()) - PURGE_AFTER_S,)).rowcount
