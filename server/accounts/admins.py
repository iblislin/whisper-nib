# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Who is an administrator of the account service: a table of (provider, subject) in the key
store's SQLite file. There is no default admin: the first one is named on the command line
(`python -m accounts.bootstrap_admin`), later ones by running that same command. The role is
looked up on every request, so removing a row takes effect at once.
"""
import sqlite3
import time
from contextlib import closing

_SCHEMA = """
CREATE TABLE IF NOT EXISTS account_admins (
    provider TEXT    NOT NULL,
    subject  TEXT    NOT NULL,
    granted  INTEGER NOT NULL,
    PRIMARY KEY (provider, subject)
);
"""


class Admins:
    def __init__(self, path, clock=time.time):
        self.path = str(path)
        self._clock = clock
        with closing(self._connect()) as db, db:
            db.executescript(_SCHEMA)

    def _connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def grant(self, provider, subject):
        """Make (provider, subject) an admin. True when that is new, False when it already was."""
        with closing(self._connect()) as db, db:
            return db.execute('INSERT OR IGNORE INTO account_admins (provider, subject, granted) '
                              'VALUES (?, ?, ?)',
                              (provider, subject, int(self._clock()))).rowcount == 1

    def is_admin(self, provider, subject):
        with closing(self._connect()) as db:
            return db.execute('SELECT 1 FROM account_admins WHERE provider = ? AND subject = ?',
                              (provider, subject)).fetchone() is not None
