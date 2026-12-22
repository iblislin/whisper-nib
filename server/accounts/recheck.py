# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Who may STILL have access: the scheduled re-check of the sign-in gate (#29; the evidence, the
threat notes and the bounds are in docs/research/accounts-refresh-recheck.md).

For a provider with `recheck: true` the service keeps the refresh token of each owner's last
sign-in, encrypted (accounts/tokenbox.py), and uses it every `recheck_interval_minutes` to get a
new ID token, whose claims are judged like those of a sign-in. What follows from the answer:

    the gate holds                      access is confirmed for another `recheck_grace_hours`
    the gate is lost, or the provider   ENDED: every key of the owner is revoked, their web
    refuses the token                   sessions end, the token is deleted
    the provider refuses a token that   SUSPENDED now, not revoked: the provider may have replaced
    may be out of date (see below)      the token and the replacement was lost; a sign-in resumes
    anything else: provider down, our   nothing changes, and the confirmation runs out: when the
    client secret expired, group        grace period is over the owner is suspended, until a check
    overage, the person must sign in    or a sign-in succeeds

"Suspended" is not a flag anybody sets: it is `owner_access.valid_until` having passed
(gateway/keys.py). The gateway looks at that time itself, so access also ends when this service
does not run at all.

A provider may rotate refresh tokens: each use replaces the token and kills the old one. Between
"the provider replaced it" and "we stored the replacement" this process can die. So the row says
`in_flight` BEFORE the request goes out, and the mark is taken away only by an answer. A refusal
of a token that carries the mark, or that was stored longer ago than two intervals (a database
restored from a backup), is therefore not taken as proof about the person.

One refresh at a time per owner, also with several processes on the same database: a check begins
by taking a lease on the row, and every result is written only while that lease is still held. A
sign-in, a sign-out or another process taking over after LEASE_S makes the late result void.

What happened is put in `access_events` in the same transaction that did it, and copied from
there to the audit log afterwards: a crash in between delays a record and cannot lose one (it can,
in the worst case, write one twice).

PRIVACY: log lines carry a provider id, a fixed word and counts; never a token, a claim or a
subject.
"""
import json
import logging
import random
import secrets
import threading
import time
from contextlib import closing
from dataclasses import dataclass

from accounts import oidc, tokenbox
from gateway import keys

log = logging.getLogger('whispernib.accounts')

TICK_S = 30                     # how often the worker looks for due owners
LEASE_S = 180                   # far above one check: three requests with a 10 s timeout per step
STOP_WAIT_S = 5                 # a stop waits this long for a request; cut off, it is `in_flight`
JITTER = 0.1                   # a check comes up to this fraction of the interval EARLY
BACKOFF_FIRST_S = 60            # after a provider problem, doubled each time ...
BACKOFF_MAX_S = 900             # ... up to this
SESSION_SLACK_S = 120           # a consent just before a session ends is redeemed within 60 s

# Why an owner's last check did not confirm them; `None`: it did. Those in SIGN_IN_HELPS go away
# when the person signs in again (`owner_access.ask_sign_in`): the keys page asks them to, and the
# gateway tells their app in the `X-WhisperNib-Sign-In-By` header of a transcription.
SIGN_IN_HELPS = ('first_sign_in', 'no_token', 'token_outdated', 'token_unreadable', 'interaction',
                 'no_id_token', 'invalid_token')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS owner_rechecks (
    provider      TEXT    NOT NULL,
    subject       TEXT    NOT NULL,
    token         TEXT,
    token_stored  INTEGER NOT NULL,
    next_check    INTEGER NOT NULL,
    session_until INTEGER NOT NULL,
    in_flight     INTEGER NOT NULL DEFAULT 0,
    lease         TEXT,
    lease_until   INTEGER NOT NULL DEFAULT 0,
    reason        TEXT,
    suspended     INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, subject)
);
CREATE TABLE IF NOT EXISTS access_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action      TEXT    NOT NULL,
    target      TEXT    NOT NULL,
    detail_json TEXT    NOT NULL,
    taken_until INTEGER NOT NULL DEFAULT 0
);
"""
_OWNER = ' provider = ? AND subject = ?'
_LIVE_KEYS = ('FROM keys WHERE owner_provider = ? AND owner_subject = ? AND revoked IS NULL '
              'AND (expires IS NULL OR expires > ?)')


@dataclass(frozen=True)
class Claim:
    """One owner whose check this process has taken."""
    owner: tuple
    token: str
    token_stored: int
    uncertain: bool         # an earlier request with this token has no known outcome
    lease: str


class Rechecks:
    """The re-check of the owners of `providers` (those with `recheck: true`). Usable without any
    such provider: it then only undoes what a former configuration left behind."""

    def __init__(self, settings, providers, client, store, ledger, label, redirect_uri,
                 clock=time.time):
        self._providers = {pid: p for pid, p in providers.items() if p.recheck}
        self._client = client
        self._store = store
        self._ledger = ledger
        self._label = label                     # (provider, subject) -> its text in the audit log
        self._redirect_uri = redirect_uri       # provider -> the one used at sign-in
        self._clock = clock
        self._interval = settings.recheck_interval_minutes * 60
        self._grace = settings.recheck_grace_hours * 3600
        self._first = settings.recheck_first_sign_in_days * 86400
        self._backoff = {}                      # provider id -> (no request before, next delay)
        self._stop = threading.Event()
        self._thread = None
        self._box = None
        if self._providers:
            if not 1 <= settings.recheck_interval_minutes <= 1440:
                raise keys.KeyConfigError('refusing to start: recheck_interval_minutes must be '
                                          'from 1 to 1440')
            if self._grace < 2 * self._interval:
                raise keys.KeyConfigError('refusing to start: recheck_grace_hours must be at '
                                          'least two check intervals')
            if self._first <= 0:
                raise keys.KeyConfigError('refusing to start: recheck_first_sign_in_days must be '
                                          'more than 0')
            if not settings.token_key_file:
                raise keys.KeyConfigError('refusing to start: a provider has `recheck: true`, '
                                          'which needs token_key_file')
            self._box = tokenbox.TokenBox.from_file(settings.token_key_file)
        with closing(self._connect()) as db, db:
            db.executescript(_SCHEMA)
        self._reseal()
        self.housekeeping()

    def _connect(self):
        db = keys.connect(self._store.path)
        db.execute('PRAGMA secure_delete = ON')     # a deleted token leaves no bytes in the file
        return db

    def _now(self):
        return int(self._clock())

    def covers(self, provider_id):
        return provider_id in self._providers

    # ---- what the web pages do -------------------------------------------------------------

    def signed_in(self, owner, refresh_token, nonce, session_until):
        """A sign-in that passed the gate: access is confirmed as of now. The generation the new
        session belongs to is returned."""
        if not self.covers(owner[0]):
            return self._store.owner_access(owner)[0]
        now = self._now()
        sealed = None
        if refresh_token is None:
            log.warning('sign-in provider=%s gave no refresh token: access cannot be re-checked '
                        'and ends after the grace period', owner[0])
        else:
            sealed = self._box.seal(owner, refresh_token, nonce)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._resumed(db, owner)
            db.execute(
                'INSERT INTO owner_rechecks (provider, subject, token, token_stored, next_check, '
                'session_until, reason) VALUES (?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT (provider, subject) DO UPDATE SET token = excluded.token, '
                'token_stored = excluded.token_stored, next_check = excluded.next_check, '
                'session_until = MAX(session_until, excluded.session_until), '
                'reason = excluded.reason, in_flight = 0, lease = NULL, lease_until = 0, '
                'suspended = 0',
                owner + (sealed, now, self._next_check(now), int(session_until),
                         None if sealed else 'no_token'))
            generation = self._confirm(db, owner, now + self._grace, ask=sealed is None)
        self._store.forget_cached()
        return generation

    def end_sessions(self, owner):
        """The person signed out: all their web sessions end (a copied cookie too) and codes that
        were not redeemed are void. Their keys stay, so the token stays as long as there are any."""
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._next_generation(db, owner)
            db.execute('UPDATE owner_rechecks SET session_until = 0 WHERE' + _OWNER, owner)
            self._retire(db, owner)

    def gate_lost(self, owner):
        """A sign-in with a verified ID token was refused by the gate: the same knowledge a
        re-check would have found."""
        if self.covers(owner[0]):
            self._end(owner, 'gate_lost')
            self.flush_events()

    # ---- the worker ------------------------------------------------------------------------

    def start(self):
        """Run the checks in a thread of this process (nothing to do without a provider)."""
        if self._providers and self._thread is None:
            self._thread = threading.Thread(target=self._run, name='recheck', daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(STOP_WAIT_S)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as err:      # noqa: BLE001 - the worker must outlive any one failure
                log.error('re-check round failed (%s)', type(err).__name__)
            self._stop.wait(TICK_S)

    def tick(self):
        """One round: check every owner that is due, then note who ran out of time. In that
        order, so a service that was stopped for days asks before it says "suspended"."""
        self.housekeeping()
        while not self._stop.is_set():
            claim = self._claim()
            if claim is None:
                break
            try:
                self._check(claim)
            except Exception as err:      # noqa: BLE001 - one owner must not stop the others
                log.error('re-check provider=%s failed (%s)', claim.owner[0], type(err).__name__)
        self._note_suspended()
        self.flush_events()

    def _claim(self):
        """Take the check of the owner that has been due longest, or None."""
        now = self._now()
        ready = [pid for pid in self._providers if self._backoff.get(pid, (0, 0))[0] <= now]
        if not ready:
            return None
        lease = secrets.token_hex(16)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute(
                'SELECT provider, subject, token, token_stored, in_flight FROM owner_rechecks '
                'WHERE token IS NOT NULL AND next_check <= ? AND lease_until <= ? '
                'AND provider IN (%s) ORDER BY next_check LIMIT 1' % ', '.join('?' * len(ready)),
                [now, now] + ready).fetchone()
            if row is None:
                return None
            db.execute('UPDATE owner_rechecks SET in_flight = 1, lease = ?, lease_until = ? '
                       'WHERE' + _OWNER, (lease, now + LEASE_S, row[0], row[1]))
        return Claim((row[0], row[1]), row[2], row[3], bool(row[4]), lease)

    def _check(self, claim):
        provider = self._providers[claim.owner[0]]
        try:
            refresh_token, nonce = self._box.open(claim.owner, claim.token)
        except tokenbox.SealError:
            # kept, not deleted: with the right key file back it works again
            log.error('re-check provider=%s: a stored token does not open (token key file?)',
                      provider.id)
            return self._defer(claim, 'token_unreadable', in_flight=claim.uncertain)
        try:
            tokens = self._client.refresh(provider, self._redirect_uri(provider), refresh_token)
        except oidc.RefreshError as err:
            log.warning('re-check provider=%s: %s', provider.id, err.code)
            if err.kind == 'refused':
                if claim.uncertain or self._now() - claim.token_stored > 2 * self._interval:
                    return self._suspend(claim, 'token_outdated')
                return self._end(claim.owner, 'refused', claim)
            in_flight = claim.uncertain or err.spent
            if err.kind == 'interaction':
                return self._defer(claim, 'interaction', in_flight)
            return self._provider_failed(claim, in_flight)
        # An answer: the replacement is stored before anything else can go wrong.
        sealed = claim.token if tokens.refresh_token is None \
            else self._box.seal(claim.owner, tokens.refresh_token, nonce)
        if not self._update(claim, 'token = ?, token_stored = ?, in_flight = 0',
                            (sealed, self._now())):
            log.warning('re-check provider=%s: superseded', provider.id)
            return
        if tokens.id_token is None:       # GitLab answers like this for a blocked user
            log.warning('re-check provider=%s: no ID token in the answer', provider.id)
            return self._defer(claim, 'no_id_token')
        try:
            claims = self._client.verify(provider, tokens.id_token, nonce, refreshed=True)
            if claims['sub'] != claim.owner[1]:
                raise oidc.OidcError('invalid_token')
        except oidc.OidcError as err:
            log.warning('re-check provider=%s: %s', provider.id, err.code)
            if err.code == 'invalid_token':
                return self._defer(claim, 'invalid_token')
            return self._provider_failed(claim, in_flight=False)      # its keys or discovery
        self._backoff.pop(provider.id, None)
        verdict = provider.judge(claims)
        if verdict == 'lost':
            return self._end(claim.owner, 'gate_lost', claim)
        if verdict == 'unknown':
            log.warning('re-check provider=%s: the gate claim was left out of the token (too '
                        'many groups)', provider.id)
            return self._defer(claim, 'overage')
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self._holds(db, claim):
                self._resumed(db, claim.owner)
                db.execute('UPDATE owner_rechecks SET next_check = ?, reason = NULL, '
                           'suspended = 0, lease = NULL, lease_until = 0 WHERE' + _OWNER,
                           (self._next_check(now),) + claim.owner)
                self._confirm(db, claim.owner, now + self._grace)

    # ---- results ---------------------------------------------------------------------------

    def _next_check(self, now):
        return int(now + self._interval * (1 - JITTER * random.random()))

    def _update(self, claim, assignments, values):
        """Write to the claimed row if the lease is still ours; whether it was."""
        with closing(self._connect()) as db, db:
            return db.execute('UPDATE owner_rechecks SET %s WHERE%s AND lease = ?'
                              % (assignments, _OWNER),
                              tuple(values) + claim.owner + (claim.lease,)).rowcount == 1

    @staticmethod
    def _holds(db, claim):
        return db.execute('SELECT 1 FROM owner_rechecks WHERE%s AND lease = ?' % _OWNER,
                          claim.owner + (claim.lease,)).fetchone() is not None

    def _defer(self, claim, reason, in_flight=False):
        """No verdict about this owner: ask again after an interval, the confirmation runs on."""
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self._holds(db, claim):
                db.execute('UPDATE owner_rechecks SET next_check = ?, reason = ?, in_flight = ?, '
                           'lease = NULL, lease_until = 0 WHERE' + _OWNER,
                           (self._next_check(self._now()), reason, int(in_flight)) + claim.owner)
                db.execute('UPDATE owner_access SET ask_sign_in = ? WHERE' + _OWNER,
                           (int(reason in SIGN_IN_HELPS),) + claim.owner)

    def _provider_failed(self, claim, in_flight):
        """No verdict about anybody: leave the provider alone for a while. The owner goes to the
        back of the queue too, so one that always fails cannot keep the others from being asked."""
        now = self._now()
        delay = self._backoff.get(claim.owner[0], (0, BACKOFF_FIRST_S))[1]
        self._backoff[claim.owner[0]] = (now + delay, min(2 * delay, BACKOFF_MAX_S))
        self._update(claim, 'next_check = ?, in_flight = ?, lease = NULL, lease_until = 0',
                     (now + delay, int(in_flight)))

    def _suspend(self, claim, reason):
        """The token is dead and says nothing certain about the person: no access until they sign
        in again, and their keys are kept for then."""
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self._holds(db, claim):
                db.execute('UPDATE owner_rechecks SET token = NULL, in_flight = 0, reason = ?, '
                           'lease = NULL, lease_until = 0 WHERE' + _OWNER,
                           (reason,) + claim.owner)
                self._confirm(db, claim.owner, now, ask=True)
        self._store.forget_cached()

    def _end(self, owner, reason, claim=None):
        """The owner has lost access. One transaction: there is no moment at which a part of it
        is done, and no key can be issued in between (KeyStore.issue checks the generation)."""
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if claim is not None and not self._holds(db, claim):
                return
            known = db.execute('DELETE FROM owner_rechecks WHERE' + _OWNER, owner).rowcount
            held = db.execute('SELECT id, prefix ' + _LIVE_KEYS + ' ORDER BY id',
                              owner + (now,)).fetchall()
            if not known and not held:
                return                    # a stranger the gate refused: nothing to end
            db.execute('UPDATE keys SET revoked = ? WHERE owner_provider = ? AND '
                       'owner_subject = ? AND revoked IS NULL', (now,) + owner)
            for key_id, prefix in held:
                self._event(db, 'key_revoked', 'key:%d' % key_id,
                            prefix=keys.KEY_PREFIX + prefix, reason=reason)
            self._next_generation(db, owner)
            self._confirm(db, owner, None)
            self._event(db, 'access_ended', self._label(*owner), reason=reason)
        self._store.forget_cached()
        log.info('access ended provider=%s reason=%s keys=%d', owner[0], reason, len(held))

    @staticmethod
    def _confirm(db, owner, valid_until, ask=False):
        """Set the time the owner's access is good for, and whether they are asked to sign in
        before it; their generation is returned."""
        db.execute('INSERT INTO owner_access (provider, subject, valid_until, ask_sign_in) '
                   'VALUES (?, ?, ?, ?) ON CONFLICT (provider, subject) DO UPDATE SET '
                   'valid_until = excluded.valid_until, ask_sign_in = excluded.ask_sign_in',
                   owner + (None if valid_until is None else int(valid_until), int(ask)))
        return db.execute('SELECT generation FROM owner_access WHERE' + _OWNER,
                          owner).fetchone()[0]

    @staticmethod
    def _next_generation(db, owner):
        """End every web session of the owner, and void the app sign-in codes made in them."""
        db.execute('INSERT INTO owner_access (provider, subject, generation) VALUES (?, ?, 1) '
                   'ON CONFLICT (provider, subject) DO UPDATE SET generation = generation + 1',
                   owner)
        db.execute('DELETE FROM app_codes WHERE owner_provider = ? AND owner_subject = ? '
                   'AND key_id IS NULL', owner)

    def _resumed(self, db, owner):
        if db.execute('SELECT 1 FROM owner_rechecks WHERE%s AND suspended = 1' % _OWNER,
                      owner).fetchone() is not None:
            self._event(db, 'access_resumed', self._label(*owner))

    # ---- upkeep ----------------------------------------------------------------------------

    def housekeeping(self):
        """Bring the tables in line with the configuration and with what exists now."""
        now = self._now()
        on = list(self._providers)
        marks = ', '.join('?' * len(on))
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            # providers that are no longer re-checked: no tokens, and no time limit
            db.execute('DELETE FROM owner_rechecks WHERE provider NOT IN (%s)' % marks, on)
            db.execute('UPDATE owner_access SET valid_until = NULL, ask_sign_in = 0 WHERE '
                       'valid_until IS NOT NULL AND provider NOT IN (%s)' % marks, on)
            # owners with keys and no sign-in since the re-check was switched on
            for owner in db.execute(
                    'SELECT DISTINCT owner_provider, owner_subject FROM keys WHERE revoked IS '
                    'NULL AND (expires IS NULL OR expires > ?) AND owner_provider IN (%s) '
                    'AND NOT EXISTS (SELECT 1 FROM owner_rechecks WHERE '
                    'provider = owner_provider AND subject = owner_subject)' % marks,
                    [now] + on).fetchall():
                db.execute('INSERT INTO owner_rechecks (provider, subject, token_stored, '
                           'next_check, session_until, reason) VALUES (?, ?, ?, 0, 0, '
                           "'first_sign_in')", owner + (now,))
                self._confirm(db, owner, now + self._first, ask=True)
            for owner in db.execute('SELECT provider, subject FROM owner_rechecks WHERE '
                                    'session_until <= ?', (now - SESSION_SLACK_S,)).fetchall():
                self._retire(db, owner)

    def _retire(self, db, owner):
        """Forget the token of an owner with no key and no session: it guards nothing."""
        if db.execute('SELECT 1 ' + _LIVE_KEYS, owner + (self._now(),)).fetchone() is None:
            db.execute('DELETE FROM owner_rechecks WHERE' + _OWNER, owner)
            db.execute('UPDATE owner_access SET valid_until = NULL, ask_sign_in = 0 WHERE'
                       + _OWNER, owner)

    def _note_suspended(self):
        """Write down, once, whose confirmation has run out. (It ran out by itself.)"""
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            for provider, subject, reason in db.execute(
                    'SELECT provider, subject, reason FROM owner_rechecks r '
                    'JOIN owner_access a USING (provider, subject) '
                    'WHERE r.suspended = 0 AND a.valid_until <= ?', (now,)).fetchall():
                db.execute('UPDATE owner_rechecks SET suspended = 1 WHERE' + _OWNER,
                           (provider, subject))
                self._event(db, 'access_suspended', self._label(provider, subject),
                            reason=reason or 'provider_unavailable')
                log.warning('access suspended provider=%s reason=%s', provider,
                            reason or 'provider_unavailable')

    def _reseal(self):
        """Seal every stored token with the first key of the key file, so that an older key can be
        taken out of it after one start."""
        if self._box is None:
            return
        with closing(self._connect()) as db:
            rows = db.execute('SELECT provider, subject, token FROM owner_rechecks '
                              'WHERE token IS NOT NULL').fetchall()
        for provider, subject, sealed in rows:
            try:
                fresh = self._box.reseal((provider, subject), sealed)
            except tokenbox.SealError:
                continue                  # the check says so, loudly, when it is due
            if fresh == sealed:
                continue
            with closing(self._connect()) as db, db:      # unless it was replaced meanwhile
                db.execute('UPDATE owner_rechecks SET token = ? WHERE%s AND token = ?' % _OWNER,
                           (fresh, provider, subject, sealed))

    # ---- the audit log ---------------------------------------------------------------------

    @staticmethod
    def _event(db, action, target, **detail):
        db.execute('INSERT INTO access_events (action, target, detail_json) VALUES (?, ?, ?)',
                   (action, target, json.dumps(detail)))

    def flush_events(self):
        """Copy what happened to the audit log (which may be another file), oldest first. What
        cannot be written now stays and is tried again next round."""
        while True:
            now = self._now()
            with closing(self._connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT id, action, target, detail_json FROM access_events '
                                 'WHERE taken_until <= ? ORDER BY id LIMIT 1', (now,)).fetchone()
                if row is None:
                    return
                db.execute('UPDATE access_events SET taken_until = ? WHERE id = ?',
                           (now + LEASE_S, row[0]))
            try:
                self._ledger.audit('recheck', row[1], row[2], **json.loads(row[3]))
            except Exception as err:      # noqa: BLE001 - as audit() in accounts/app.py
                log.error('audit write failed (%s): action=%s', type(err).__name__, row[1])
                return
            with closing(self._connect()) as db, db:
                db.execute('DELETE FROM access_events WHERE id = ?', (row[0],))
