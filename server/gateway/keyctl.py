# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Manage the gateway's API keys from the shell (server plan Task 11; #20).

    python -m gateway.keyctl [--db PATH] issue --owner PROVIDER:SUBJECT --name NAME
                             [--expires-days N] [--models ID,ID]
    python -m gateway.keyctl [--db PATH] revoke ID
    python -m gateway.keyctl [--db PATH] revoke --owner PROVIDER:SUBJECT
    python -m gateway.keyctl [--db PATH] list [--owner PROVIDER:SUBJECT]

PATH defaults to $WHISPERNIB_KEY_DB (the gateway's own setting), so on the server host it is
usually just `python -m gateway.keyctl issue ...`.

Every key issued or revoked here is also written to the audit log (`key_issued`, `key_revoked`,
actor `keyctl`, target `key:<id>`, detail the visible prefix; never the key), the same log the
account service writes. It lives in the key database, or in --accounting-db / $WHISPERNIB_ACCOUNTING_DB
(the gateway's accounting_db setting) when the gateway keeps its records in a file of its own.
A revocation of a key that is already revoked, or of an unknown id, writes nothing.
`revoke --owner` revokes every active or suspended key of that owner (one audit row per key): the
way to cut off at once somebody who has left the group a sign-in gate checks. Without the account
service's re-check (`recheck: true`, #29) the gate is evaluated only when they sign in.

`issue` prints the key on stdout, alone on one line, and a notice on stderr that it will not be
shown again: `key=$(python -m gateway.keyctl issue ...)` captures only the key. The key is
printed once and exists nowhere else afterwards (the database holds a hash). `list` shows ids,
visible prefixes, owners, names and status, never a key. Exit status: 0 ok, 1 unknown key id,
2 bad arguments.

A revocation is seen by a running gateway within the lookup cache's TTL (keys.CACHE_TTL_S).
"""
import argparse
import os
import sqlite3
import sys
import time
import types

from gateway import accounting, keys

DAY = 86400


class UsageError(Exception):
    pass


def _owner(text):
    provider, sep, subject = text.partition(':')
    if not sep or not provider or not subject:
        raise UsageError('--owner must be PROVIDER:SUBJECT, for example github:12345')
    return provider, subject


def _parser():
    p = argparse.ArgumentParser(prog='python -m gateway.keyctl', description=__doc__.split('\n\n')[0])
    p.add_argument('--db', default=os.environ.get('WHISPERNIB_KEY_DB'),
                   help='the key database (default: $WHISPERNIB_KEY_DB)')
    p.add_argument('--accounting-db',
                   help='where the audit log is written (default: $WHISPERNIB_ACCOUNTING_DB, '
                        'else the key database)')
    sub = p.add_subparsers(dest='command', required=True)
    issue = sub.add_parser('issue', help='create a key and print it once')
    issue.add_argument('--owner', required=True, help='PROVIDER:SUBJECT')
    issue.add_argument('--name', required=True, help='a label to recognise the key by')
    issue.add_argument('--expires-days', type=float, help='the key stops working after N days')
    issue.add_argument('--models', help='comma-separated model ids the key may use (default: all)')
    revoke = sub.add_parser('revoke', help='revoke a key by id, or every active key of an owner')
    revoke.add_argument('id', type=int, nargs='?')
    revoke.add_argument('--owner', help='revoke all active keys of PROVIDER:SUBJECT instead '
                                        '(for example when they leave the group a sign-in gate '
                                        'checks)')
    lst = sub.add_parser('list', help='list keys (prefixes only)')
    lst.add_argument('--owner', help='only this owner, PROVIDER:SUBJECT')
    return p


def _table(rows):
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return '\n'.join('  '.join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows)


def _when(epoch):
    return '-' if epoch is None else time.strftime('%Y-%m-%d', time.gmtime(epoch))


def _audit(args, action, record):
    """Write `action` for `record` to the audit log: id and visible prefix, never the key. A
    failure is reported on stderr and does not undo the key operation (an issued key must still
    be shown: it exists nowhere else)."""
    try:
        path = args.accounting_db or os.environ.get('WHISPERNIB_ACCOUNTING_DB')
        ledger = accounting.Accounting.from_settings(
            types.SimpleNamespace(accounting_db=path, key_db=args.db))
        ledger.audit('keyctl', action, 'key:%d' % record.id, prefix=record.display_prefix)
    except (ValueError, sqlite3.Error, OSError, keys.KeyConfigError) as err:
        sys.stderr.write('keyctl: WARNING: the audit record for key %d was not written (%s)\n'
                         % (record.id, type(err).__name__))


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exit_:
        return 2 if exit_.code not in (0, None) else 0
    try:
        if not args.db:
            raise UsageError('no key database: pass --db or set WHISPERNIB_KEY_DB')
        if args.command == 'issue':
            owner = _owner(args.owner)
            name = args.name.strip()
            if not name:
                raise UsageError('--name must not be empty')
            expires = None
            if args.expires_days is not None:
                if args.expires_days <= 0:
                    raise UsageError('--expires-days must be positive')
                expires = time.time() + args.expires_days * DAY
            models = None
            if args.models is not None:
                models = [m.strip() for m in args.models.split(',') if m.strip()]
                if not models:
                    raise UsageError('--models needs at least one model id')
            store = keys.KeyStore(args.db)
            key = store.issue(owner, name, expires=expires, allowed_models=models)
            record = store.lookup(key)
            _audit(args, 'key_issued', record)
            sys.stderr.write('key %d (%s, %s) created. This is the only time the key is shown; '
                             'it will not be shown again, store it now.\n'
                             % (record.id, record.display_prefix, name))
            sys.stdout.write(key + '\n')
            return 0
        if args.command == 'revoke':
            if (args.id is None) == (args.owner is None):
                raise UsageError('give either a key id or --owner PROVIDER:SUBJECT')
            owner = _owner(args.owner) if args.owner else None
            store = keys.KeyStore(args.db, create=False)
            if owner is not None:
                now = time.time()
                active = [r for r in store.list(owner=owner) if r.status(now) in ('active', 'suspended')]
                if not active:
                    sys.stderr.write('no active key for %s:%s\n' % owner)
                    return 1
                for record in active:
                    store.revoke(record.id)
                    _audit(args, 'key_revoked', record)
                sys.stdout.write('revoked %d keys of %s:%s\n' % ((len(active),) + owner))
                return 0
            record = store.get(args.id)
            if record is None or not store.revoke(args.id):
                sys.stderr.write('no key with id %d\n' % args.id)
                return 1
            if record.revoked is None:      # revoking twice keeps the first time, one audit row
                _audit(args, 'key_revoked', record)
            sys.stdout.write('revoked %d\n' % args.id)
            return 0
        owner = _owner(args.owner) if args.owner else None
        store = keys.KeyStore(args.db, create=False)
        now = time.time()
        rows = [('ID', 'PREFIX', 'OWNER', 'NAME', 'CREATED', 'EXPIRES', 'STATUS')]
        for r in store.list(owner=owner):
            rows.append((str(r.id), r.display_prefix + '...', '%s:%s' % (r.owner_provider,
                         r.owner_subject), r.name, _when(r.created), _when(r.expires),
                         r.status(now)))
        sys.stdout.write(_table(rows) + '\n')
        return 0
    except UsageError as err:
        sys.stderr.write('keyctl: %s\n' % err)
        return 2
    except (ValueError, keys.KeyConfigError) as err:
        sys.stderr.write('keyctl: %s\n' % err)
        return 2


if __name__ == '__main__':
    sys.exit(main())
