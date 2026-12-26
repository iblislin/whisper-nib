# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which sign-in service each provider id stands for (#355).

An identity is (provider id, `sub`): keys, admin rights and suspensions hang on that pair. `sub`
means something only at the service that issued it, so a provider id that is pointed at another
service would hand all of them to whoever has the same ids there. The key database therefore
remembers the `issuer_url` of each id from the first start on which it saw it, also after the id
left the provider list, and the service refuses to start when it differs.

A service that only moved (same people, same ids) is confirmed with `previous_issuer_url` in the
provider list, which names the address the database has.
"""
from contextlib import closing

from gateway import keys

_SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_issuers (
    provider TEXT PRIMARY KEY,
    issuer   TEXT NOT NULL
);
"""


def _same(a, b):
    return a is not None and a.rstrip('/') == b.rstrip('/')


def check(path, providers, record):
    """Compare `providers` ({id: Provider}) with what the database at `path` remembers, and with
    `record` write down what is new. KeyConfigError, recording nothing, for an id that now means
    another service. The service asks before it does anything, and records only when its start is
    through (#370): the wrong address of a start that failed must not make the right one refused."""
    with closing(keys.connect(path)) as db, db:
        db.executescript(_SCHEMA)
        db.execute('BEGIN IMMEDIATE')
        for provider in providers.values():
            row = db.execute('SELECT issuer FROM provider_issuers WHERE provider = ?',
                             (provider.id,)).fetchone()
            if row is not None and not _same(row[0], provider.issuer_url) \
                    and not _same(provider.previous_issuer_url, row[0]):
                raise keys.KeyConfigError(
                    'refusing to start: provider %s now has issuer_url %s, but its keys and '
                    'rights belong to people of %s, and whoever has the same ids at the new one '
                    'would get them. Give another sign-in service an id of its own. If it is the '
                    'same service at a new address, with the same ids, add `previous_issuer_url: '
                    '%s` to the provider.'
                    % (provider.id, provider.issuer_url, row[0], row[0]))
            if record:
                db.execute('INSERT OR REPLACE INTO provider_issuers (provider, issuer) VALUES (?, ?)',
                           (provider.id, provider.issuer_url))
