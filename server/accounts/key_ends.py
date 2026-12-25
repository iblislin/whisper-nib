# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
When a key made on the web page ends (#342): the limit, who sets it, and what a chosen day means.

THE LIMIT is a KeyPolicy: how many days ahead the last day of a key may be, and whether a key may
have no end. The operator's `MAX_KEY_DAYS` stands above everything; only when it is unset does the
row an administrator wrote on /admin count, and without that row WEB_KEY_DAYS and no endless keys.
The row lives in the key store's SQLite file, in a table of its own that is made when the service
starts (so a database from before #342 gets it then). It is a rule for keys that are made from now
on: nothing here touches a key that exists.

A DAY is a calendar day in the person's time zone, and the key works to its last second. The pages
have no script and no header tells the zone, so the form asks for it. What arrives is text from
anybody: the zone must be one of zones(), the day must be written YYYY-MM-DD, and the limit is
applied to the day in that zone. A key can so outlive "limit x 24 hours" by the rest of its last
day, whatever zone is named, and by no more.
"""
import datetime
import functools
import re
import zoneinfo
from contextlib import closing
from dataclasses import dataclass

from babel.dates import get_timezone_location

from accounts import i18n
from gateway import keys

WEB_KEY_DAYS = 365              # the limit when neither the operator nor an administrator set one
MAX_DAYS = 3650                 # the farthest ahead a last day may ever be
QUICK_DAYS = (30, 90, 365)      # the choices beside "on a date"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS account_key_policy (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    max_days    INTEGER NOT NULL CHECK (max_days BETWEEN 1 AND %d),
    allow_never INTEGER NOT NULL CHECK (allow_never IN (0, 1))
);
""" % MAX_DAYS


class NotAdminError(Exception):
    """Whoever asked for the change is not an administrator (any more)."""


@dataclass(frozen=True)
class KeyPolicy:
    max_days: int
    allow_never: bool
    fixed: bool = False             # MAX_KEY_DAYS is set: /admin cannot change it

    def choices(self):
        """The numbers of days the form offers: the quick ones within the limit, and the limit
        itself when it is shorter than the longest of them."""
        days = {d for d in QUICK_DAYS if d <= self.max_days}
        if self.max_days < QUICK_DAYS[-1]:
            days.add(self.max_days)
        return sorted(days)


DEFAULT_POLICY = KeyPolicy(WEB_KEY_DAYS, False)


def configured(max_key_days):
    """The policy the operator's setting fixes, or None when it is unset (None)."""
    if max_key_days is None:
        return None
    if max_key_days == 0:
        return KeyPolicy(MAX_DAYS, True, fixed=True)
    return KeyPolicy(min(max_key_days, MAX_DAYS), False, fixed=True)


class PolicyStore:
    """The administrators' setting in the key database at `path`. The table of administrators
    (accounts/admins.py) must be there already: it says who may change the setting."""

    def __init__(self, path):
        self.path = str(path)
        with closing(keys.connect(self.path)) as db, db:
            db.executescript(_SCHEMA)

    @staticmethod
    def read(db):
        row = db.execute('SELECT max_days, allow_never FROM account_key_policy').fetchone()
        return DEFAULT_POLICY if row is None else KeyPolicy(row[0], bool(row[1]))

    def get(self):
        with closing(keys.connect(self.path)) as db:
            return self.read(db)

    def set(self, policy, admin, check=None):
        """Store `policy` for `admin` (provider, subject) and return the one it replaces. The
        role is read in the transaction that writes: a request of somebody who lost it a moment
        ago raises NotAdminError and changes nothing. `check(db)` is called in the same
        transaction, for what else must still hold; what it raises leaves the row as it was."""
        with closing(keys.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM account_admins WHERE provider = ? AND subject = ?',
                          tuple(admin)).fetchone() is None:
                raise NotAdminError
            if check is not None:
                check(db)
            old = self.read(db)
            db.execute('INSERT OR REPLACE INTO account_key_policy (id, max_days, allow_never) '
                       'VALUES (1, ?, ?)', (policy.max_days, int(policy.allow_never)))
        return old


# ---- days and time zones -------------------------------------------------------------------

_REGIONS = ('Africa/', 'America/', 'Antarctica/', 'Arctic/', 'Asia/', 'Atlantic/', 'Australia/',
            'Europe/', 'Indian/', 'Pacific/')
_DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
HOME_ZONE = {'zh_TW': 'Asia/Taipei'}            # the zone a page starts with, by its language


@functools.lru_cache(maxsize=1)
def zones():
    """The time zones the form offers, the only names ever accepted: this system's places, one
    name for each and UTC. Of several names of a place (Europe/London, Europe/Belfast) the one
    that says its city is taken, the others are left out."""
    places = {}
    for name in sorted(zoneinfo.available_timezones()):
        if name.startswith(_REGIONS):
            city = get_timezone_location(name, locale='en', return_city=True)
            named_so = name.rsplit('/', 1)[1].replace('_', ' ') == city
            place = get_timezone_location(name, locale='en')
            if named_so or place not in places:
                places[place] = name
    return frozenset(places.values()) | {'UTC'}


def zone_or_default(name):
    """`name` when it is one of zones(), else the zone that goes with the page's language."""
    if name in zones():
        return name
    home = HOME_ZONE.get(i18n.language())
    return home if home in zones() else 'UTC'


def _zone(name):
    # 'UTC' needs no time zone data, so the page works on a system that has none
    return datetime.timezone.utc if name == 'UTC' else zoneinfo.ZoneInfo(name)


@functools.lru_cache(maxsize=len(i18n.LANGUAGES))
def _cities(language):
    return {name: 'UTC' if name == 'UTC' else
            get_timezone_location(name, locale=language, return_city=True) for name in zones()}


def local(epoch, zone):
    """The time `epoch` as a datetime in `zone`."""
    return datetime.datetime.fromtimestamp(epoch, _zone(zone))


def zone_label(name, now):
    """'UTC+08:00 Taipei', in the page's language, with the offset the zone has at `now`."""
    city = _cities(i18n.language())[name]
    if name == 'UTC':
        return city
    minutes = round(local(now, name).utcoffset().total_seconds() / 60)
    hours, rest = divmod(abs(minutes), 60)
    return 'UTC%s%02d:%02d %s' % ('-' if minutes < 0 else '+', hours, rest, city)


def zone_choices(now):
    """[(name, label)] of zones(), from west to east."""
    rows = sorted((local(now, name).utcoffset(), zone_label(name, now), name) for name in zones())
    return [(name, label) for _offset, label, name in rows]


def parse_day(text):
    """The date written YYYY-MM-DD (what a date field sends), or None."""
    if not _DAY.fullmatch(text):
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def last_second(day, zone):
    """The last second of `day` in `zone`, as epoch seconds: one before the next day begins,
    which is not always 24 hours after this one did (summer time)."""
    following = day + datetime.timedelta(days=1)
    midnight = datetime.datetime.combine(following, datetime.time(), tzinfo=_zone(zone))
    return int(midnight.timestamp()) - 1
