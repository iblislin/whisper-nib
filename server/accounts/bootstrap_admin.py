# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Name an administrator of the account service (server plan Task 15; #20).

    python -m accounts.bootstrap_admin [--db PATH] --provider ID --subject SUB

`ID` is a provider id from the provider list, `SUB` the person's `sub` claim at that provider:
the account is (provider, subject), so the same person at two providers is two accounts. PATH
defaults to $WHISPERNIB_ACCOUNTS_KEY_DB, the account service's own setting. There is no default
admin: until this command has run, nobody can open /admin. Running it again for the same account
changes nothing. Each new grant is written to the audit log (`admin_action`, actor
`bootstrap_admin`). Exit status: 0 ok, 2 bad arguments.
"""
import argparse
import os
import sys

from accounts.admins import Admins
from accounts.config import PROVIDER_ID
from gateway import accounting, keys


def _parser():
    p = argparse.ArgumentParser(prog='python -m accounts.bootstrap_admin',
                                description=__doc__.split('\n\n')[0])
    p.add_argument('--db', default=os.environ.get('WHISPERNIB_ACCOUNTS_KEY_DB'),
                   help='the key database (default: $WHISPERNIB_ACCOUNTS_KEY_DB)')
    p.add_argument('--provider', required=True, help='provider id')
    p.add_argument('--subject', required=True, help="the person's `sub` at that provider")
    return p


def main(argv=None):
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exit_:
        return 2 if exit_.code not in (0, None) else 0
    problem = None
    if not args.db:
        problem = 'no key database: pass --db or set WHISPERNIB_ACCOUNTS_KEY_DB'
    elif not PROVIDER_ID.match(args.provider):
        problem = '--provider must match %s' % PROVIDER_ID.pattern
    elif not args.subject.strip() or len(args.subject) > 190:
        problem = '--subject must be 1 to 190 characters'
    if problem:
        sys.stderr.write('bootstrap_admin: %s\n' % problem)
        return 2
    try:
        keys.KeyStore(args.db)            # creates the database and its schema when absent
        granted = Admins(args.db).grant(args.provider, args.subject)
        if granted:
            accounting.Accounting(args.db).audit(
                'bootstrap_admin', 'admin_action', '%s:%s' % (args.provider, args.subject),
                new='admin')
    except (keys.KeyConfigError, ValueError) as err:
        sys.stderr.write('bootstrap_admin: %s\n' % err)
        return 2
    sys.stdout.write('%s:%s is an admin%s\n' % (args.provider, args.subject,
                                               '' if granted else ' (already was)'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
