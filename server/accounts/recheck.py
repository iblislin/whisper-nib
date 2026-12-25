# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Who may STILL have access: the scheduled re-check of the sign-in gate (#29; the evidence, the
threat notes and the bounds are in docs/research/accounts-refresh-recheck.md).

For a provider with `recheck: true` the service keeps the refresh token of each owner's last
sign-in, encrypted (accounts/tokenbox.py), and uses it every `recheck_interval_minutes` to get a
new ID token, whose claims are judged like those of a sign-in. What follows from the answer:

    the gate holds                      access is confirmed for another `recheck_grace_hours`
    proof that the gate is lost: its    ENDED: every key of the owner is revoked, their web
    claim is there and does not fit     sessions end, the token is deleted
    a sign that it may be lost: the     SUSPENDED now: the keys stop and the sessions end just as
    provider refuses the token, the     fast, but nothing is destroyed. A sign-in that passes the
    claim is missing, or the gate was   gate brings the keys back, and so does a later check when
    changed since the last confirmation there is still a token to make it with
    anything else: provider down, our   nothing changes, and the confirmation runs out: when the
    client secret expired, group        grace period is over the owner is suspended too
    overage, the person must sign in

A revocation cannot be undone, so it needs PROOF; everything that can happen to many innocent
people at once ends in a suspension. A refused token: Conditional Access rules, a crash between
"the provider replaced the token" and "we stored the replacement", a database restored from a
backup. A missing claim: a provider that leaves it out of refreshed tokens. A changed gate: a
mistyped group id; each confirmation keeps the fingerprint of the gate it was made under, and a
loss counts as proof only under that same gate.

"Suspended" is not a flag anybody sets: it is `owner_access.valid_until` having passed
(gateway/keys.py). The gateway looks at that time itself, so access also ends when this service
does not run at all. Nothing but a passed gate, or an administrator (`keyctl resume`), moves a time
that has passed: not switching the re-check off, and not removing the provider.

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
STOP_WAIT_S = 5                 # a stop waits this long for a request that is under way
JITTER = 0.1                   # a check comes up to this fraction of the interval EARLY
BACKOFF_FIRST_S = 60            # after a provider problem, doubled each time ...
BACKOFF_MAX_S = 900             # ... up to this
SESSION_SLACK_S = 120           # a consent just before a session ends is redeemed within 60 s

# Why an owner's last check did not confirm them; `None`: it did. These suspend at once (_suspend):
# refused, claim_missing, gate_changed, gate_unconfirmed. The others leave the owner alone until the
# confirmation runs out, and those of them in SIGN_IN_HELPS go away when the person signs in again
# (`owner_access.ask_sign_in`): the keys page asks them to, and the gateway tells their app in the
# `X-WhisperNib-Sign-In-By` header of a transcription.
SIGN_IN_HELPS = ('first_sign_in', 'no_token', 'token_unreadable', 'interaction', 'no_id_token',
                 'invalid_token')

_SCHEMA = """
CREATE TABLE IF NOT EXISTS owner_rechecks (
    provider      TEXT    NOT NULL,
    subject       TEXT    NOT NULL,
    token         TEXT,
    gate          TEXT,
    next_check    INTEGER NOT NULL DEFAULT 0,
    session_until INTEGER NOT NULL DEFAULT 0,
    lease        TEXT,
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
        self.flush_events()

    def _connect(self):
        db = keys.connect(self._store.path)
        db.execute('PRAGMA secure_delete = ON')     # a deleted token leaves no bytes in the file
        return db

    def _now(self):
        return int(self._clock())

    def covers(self, provider_id):
        return provider_id in self._providers

    # ---- what the web pages do -------------------------------------------------------------

    def signed_in(self, owner, refresh_token, nonce, session_until, expected):
        """A sign-in that passed the gate: access is confirmed as of now. The generation the new
        session belongs to is returned.

        `expected` is the owner's generation from before the provider was asked. Another one now
        means that their access was ended meanwhile, and what the provider said is older than
        that: keys.OwnerChangedError, and nothing is written."""
        if not self.covers(owner[0]):
            return self._signed_in_uncovered(owner, expected)
        now = self._now()
        sealed = None
        if refresh_token is None:
            log.warning('sign-in provider=%s gave no refresh token: access cannot be re-checked '
                        'and ends after the grace period', owner[0])
        else:
            sealed = self._box.seal(owner, refresh_token, nonce)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._unchanged(db, owner, expected)
            self._resumed(db, owner)
            db.execute(
                'INSERT INTO owner_rechecks (provider, subject, token, gate, next_check, '
                'session_until, reason) VALUES (?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT (provider, subject) DO UPDATE SET token = excluded.token, '
                'gate = excluded.gate, next_check = excluded.next_check, '
                'session_until = MAX(session_until, excluded.session_until), '
                'reason = excluded.reason, lease = NULL, lease_until = 0, suspended = 0',
                owner + (sealed, self._providers[owner[0]].gate_fingerprint(),
                         self._next_check(now), int(session_until),
                         None if sealed else 'no_token'))
            generation = self._confirm(db, owner, now + self._grace, ask=sealed is None)
        self._store.forget_cached()
        return generation

    @staticmethod
    def _unchanged(db, owner, expected):
        if keys.owner_generation(db, owner) != expected:
            raise keys.OwnerChangedError('the sessions of the owner were ended')

    def _signed_in_uncovered(self, owner, expected):
        """The provider is not re-checked (any more): a time limit from when it was goes away,
        because the person has just passed the gate."""
        generation, valid_until = self._store.owner_access(owner)
        if valid_until is None:
            if generation != expected:
                raise keys.OwnerChangedError('the sessions of the owner were ended')
            return generation
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._unchanged(db, owner, expected)
            if valid_until <= self._now():
                self._event(db, 'access_resumed', self._label(*owner))
            generation = self._confirm(db, owner, None)
        self._store.forget_cached()
        self.flush_events()
        return generation

    def end_sessions(self, owner):
        """The person signed out: all their web sessions end (a copied cookie too) and codes that
        were not redeemed are void. Their keys stay, so the token stays as long as there are any."""
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._next_generation(db, owner)
            db.execute('UPDATE owner_rechecks SET session_until = 0 WHERE' + _OWNER, owner)
            self._retire(db, owner)

    def sign_in_refused(self, owner, claims):
        """A sign-in with a verified ID token did not pass the gate: the same knowledge a re-check
        would have found, with the same consequences."""
        if self.covers(owner[0]):
            verdict = self._providers[owner[0]].judge(claims)
            if verdict in ('lost', 'missing'):
                self._not_admitted(owner, verdict)
                self._note_suspended()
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
                'SELECT provider, subject, token FROM owner_rechecks '
                'WHERE token IS NOT NULL AND next_check <= ? AND lease_until <= ? AND provider IN (%s) ORDER BY next_check LIMIT 1' % ', '.join('?' * len(ready)),
                [now, now] + ready).fetchone()
            if row is None:
                return None
            db.execute('UPDATE owner_rechecks SET lease = ?, lease_until = ? WHERE' + _OWNER,
                       (lease, now + LEASE_S, row[0], row[1]))
        return Claim((row[0], row[1]), row[2], lease)

    def _check(self, claim):
        provider = self._providers[claim.owner[0]]
        try:
            refresh_token, nonce = self._box.open(claim.owner, claim.token)
        except tokenbox.SealError:
            # kept, not deleted: with the right key file back it works again
            log.error('re-check provider=%s: a stored token does not open (token key file?)',
                      provider.id)
            return self._defer(claim, 'token_unreadable')
        try:
            tokens = self._client.refresh(provider, self._redirect_uri(provider), refresh_token)
        except oidc.RefreshError as err:
            log.warning('re-check provider=%s: %s', provider.id, err.code)
            if err.kind == 'refused':     # the token is dead, whatever the reason was
                return self._suspend(claim.owner, 'refused', claim, drop_token=True)
            if err.kind == 'interaction':
                return self._defer(claim, 'interaction')
            return self._provider_failed(claim)
        # An answer: the replacement is stored before anything else can go wrong.
        sealed = claim.token if tokens.refresh_token is None \
            else self._box.seal(claim.owner, tokens.refresh_token, nonce)
        if not self._update(claim, 'token = ?', (sealed,)):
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
            return self._provider_failed(claim)      # its keys or discovery
        self._backoff.pop(provider.id, None)
        verdict = provider.judge(claims)
        if verdict in ('lost', 'missing'):
            return self._not_admitted(claim.owner, verdict, claim)
        if verdict == 'overage':
            log.warning('re-check provider=%s: the gate claim was left out of the token (too '
                        'many groups)', provider.id)
            return self._defer(claim, 'overage')
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self._holds(db, claim):
                self._resumed(db, claim.owner)
                db.execute('UPDATE owner_rechecks SET next_check = ?, gate = ?, reason = NULL, '
                           'suspended = 0, lease = NULL, lease_until = 0 WHERE' + _OWNER,
                           (self._next_check(now), provider.gate_fingerprint()) + claim.owner)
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

    def _defer(self, claim, reason):
        """No verdict about this owner: ask again after an interval, the confirmation runs on."""
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self._holds(db, claim):
                db.execute('UPDATE owner_rechecks SET next_check = ?, reason = ?, lease = NULL, '
                           'lease_until = 0 WHERE' + _OWNER,
                           (self._next_check(self._now()), reason) + claim.owner)
                db.execute('UPDATE owner_access SET ask_sign_in = ? WHERE' + _OWNER,
                           (int(reason in SIGN_IN_HELPS),) + claim.owner)

    def _provider_failed(self, claim):
        """No verdict about anybody: leave the provider alone for a while. The owner goes to the
        back of the queue too, so one that always fails cannot keep the others from being asked."""
        now = self._now()
        delay = self._backoff.get(claim.owner[0], (0, BACKOFF_FIRST_S))[1]
        self._backoff[claim.owner[0]] = (now + delay, min(2 * delay, BACKOFF_MAX_S))
        self._update(claim, 'next_check = ?, lease = NULL, lease_until = 0', (now + delay,))

    def _not_admitted(self, owner, verdict, claim=None):
        """A verified ID token did not pass the gate. Revoke only on proof: the claim is there and
        does not fit ('lost'), and the gate is the one this owner last passed."""
        if verdict == 'missing':
            return self._suspend(owner, 'claim_missing', claim)
        with closing(self._connect()) as db:
            row = db.execute('SELECT gate FROM owner_rechecks WHERE' + _OWNER, owner).fetchone()
        passed = None if row is None else row[0]
        if passed == self._providers[owner[0]].gate_fingerprint():
            return self._end(owner, 'gate_lost', claim)
        self._suspend(owner, 'gate_unconfirmed' if passed is None else 'gate_changed', claim)

    def _suspend(self, owner, reason, claim=None, drop_token=False):
        """Stop the owner's access now and destroy nothing. While there is a token the checks go
        on: a gate that is put right again brings everybody back by itself."""
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if claim is not None:
                if not self._holds(db, claim):
                    return
            elif not self._known(db, owner):
                return                    # a stranger the gate refused: nothing to stop
            db.execute('INSERT OR IGNORE INTO owner_rechecks (provider, subject) VALUES (?, ?)',
                       owner)
            db.execute('UPDATE owner_rechecks SET token = CASE WHEN ? THEN NULL ELSE token END, '
                       'next_check = ?, reason = ?, lease = NULL, lease_until = 0 WHERE' + _OWNER,
                       (drop_token, self._next_check(now), reason) + owner)
            self._next_generation(db, owner)
            db.execute('UPDATE owner_access SET ask_sign_in = 1, '
                       'valid_until = MIN(COALESCE(valid_until, ?), ?) WHERE' + _OWNER,
                       (now, now) + owner)
        self._store.forget_cached()

    def _known(self, db, owner):
        """Is there anything of this owner here: a row, or a key that could be used?"""
        return db.execute('SELECT 1 FROM owner_rechecks WHERE' + _OWNER, owner).fetchone() \
            or db.execute('SELECT 1 ' + _LIVE_KEYS, owner + (self._now(),)).fetchone()

    def _end(self, owner, reason, claim=None):
        """The owner has lost access for good. One transaction: there is no moment at which a part
        of it is done, and no key can be issued in between (KeyStore.issue checks the
        generation)."""
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if claim is not None and not self._holds(db, claim):
                return
            db.execute('DELETE FROM owner_rechecks WHERE' + _OWNER, owner)
            held = db.execute('SELECT id, prefix ' + _LIVE_KEYS + ' ORDER BY id',
                              owner + (now,)).fetchall()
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
            # providers that are no longer re-checked: no tokens, and no time limit for those who
            # have access now. Who is suspended may have left: they stay so until a sign-in
            # passes the gate (_signed_in_uncovered) or an administrator decides (keyctl).
            db.execute('DELETE FROM owner_rechecks WHERE provider NOT IN (%s)' % marks, on)
            db.execute('UPDATE owner_access SET valid_until = NULL, ask_sign_in = 0 WHERE '
                       'valid_until > ? AND provider NOT IN (%s)' % marks, [now] + on)
            # owners with keys and no sign-in since the re-check was switched on
            for owner in db.execute(
                    'SELECT DISTINCT owner_provider, owner_subject FROM keys WHERE revoked IS '
                    'NULL AND (expires IS NULL OR expires > ?) AND owner_provider IN (%s) '
                    'AND NOT EXISTS (SELECT 1 FROM owner_rechecks WHERE '
                    'provider = owner_provider AND subject = owner_subject)' % marks,
                    [now] + on).fetchall():
                past = db.execute('SELECT 1 FROM owner_access WHERE%s AND valid_until <= ?'
                                  % _OWNER, owner + (now,)).fetchone() is not None
                db.execute('INSERT INTO owner_rechecks (provider, subject, reason, suspended) '
                           "VALUES (?, ?, 'first_sign_in', ?)", owner + (past,))
                if not past:              # who is suspended gets no new time from this
                    self._confirm(db, owner, now + self._first, ask=True)
            for owner in db.execute('SELECT provider, subject FROM owner_rechecks WHERE '
                                    'session_until <= ?', (now - SESSION_SLACK_S,)).fetchall():
                self._retire(db, owner)

    def _retire(self, db, owner):
        """Forget the token of an owner with no key and no session: it guards nothing. (A time
        that has passed stays: see housekeeping.)"""
        now = self._now()
        if db.execute('SELECT 1 ' + _LIVE_KEYS, owner + (now,)).fetchone() is None:
            db.execute('DELETE FROM owner_rechecks WHERE' + _OWNER, owner)
            db.execute('UPDATE owner_access SET valid_until = NULL, ask_sign_in = 0 WHERE%s '
                       'AND valid_until > ?' % _OWNER, owner + (now,))

    def _note_suspended(self):
        """Write down, once, whose confirmation has run out. (It ran out by itself.)"""
        now = self._now()
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            # an administrator gave some of them time again (keyctl resume, which wrote it down)
            db.execute('UPDATE owner_rechecks SET suspended = 0 WHERE suspended = 1 AND EXISTS '
                       '(SELECT 1 FROM owner_access a WHERE a.provider = owner_rechecks.provider '
                       'AND a.subject = owner_rechecks.subject AND a.valid_until > ?)', (now,))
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
