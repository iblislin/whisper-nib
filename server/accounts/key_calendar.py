# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The end of a key as a calendar file (#342): an iCalendar object (RFC 5545) with all-day events that
remind its owner to renew it. No mail is sent, so the service needs no mail account.

ONE EVENT PER REMINDER, 30 days and 14 days before the last day and on it, not one event with three
alarms: Outlook takes the first alarm of an event and drops the others ([MS-STANOICAL] 2.2.48, V0068).
Even where a calendar takes no alarm from a file, the events themselves are there. Each event has one
alarm at 9 o'clock on the day before. It is a duration before the start because Outlook reads the
number of minutes without its sign ([MS-OXCICAL], TRIGGER): one after the start would come too early.

The file names the key and the service's address. It never holds the key, its visible prefix, the id
of its owner or the number of the key: a calendar is often shared. The UIDs are derived from the
address and the key's number, so the same key gives the same events at every download, and a
calendar that knows UIDs updates them instead of adding them again.
"""
import datetime
import time
import uuid

from accounts.i18n import _

LEAD_DAYS = (30, 14, 0)
ALARM = '-PT15H'                # 9:00 on the day before an all-day event
CONTENT_TYPE = 'text/calendar; charset=utf-8'
MAX_LINE = 75                   # octets of a content line without its CRLF (RFC 5545, 3.1)


def escape(text):
    """`text` as an RFC 5545 TEXT value. A line break becomes `\\n`; other characters that are not
    printable become spaces: the format forbids control characters, and some readers take U+2028
    for the end of a line."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    safe = '\n'.join(''.join(c if c.isprintable() else ' ' for c in line) for line in lines)
    return safe.replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')


def fold(line):
    """The bytes of a content line, cut so that no line is longer than MAX_LINE octets and no
    character is cut in two, with its CRLF."""
    out, used = bytearray(), 0
    for char in line:
        piece = char.encode('utf-8')
        if used + len(piece) > MAX_LINE:
            out += b'\r\n '             # the space belongs to the next line's octets
            used = 1
        out += piece
        used += len(piece)
    return bytes(out) + b'\r\n'


def _summary(name, lead, last_day):
    """The title. It says the date and not "today" or "in 30 days": the alarm shows it a day early."""
    if lead == 0:
        return _('Last day of the WhisperNib key "{name}"').format(name=name)
    return _('Renew the WhisperNib key "{name}": it ends on {day}').format(name=name, day=last_day)


def key_events(record, last_day, today, now, address, zone):
    """The .ics file (bytes) for the key `record`, whose last day is `last_day` in the calendar of
    the person for whom it is `today`. `zone` names the time zone that day is counted in, as the
    pages write it: the file says it, so that a zone nobody chose is not taken silently. `address`
    is the service's own, without a path. A reminder whose day is not after today is left out; the
    event of the last day is always there."""
    page = address + '/keys'
    # the address stands on a line of its own: a calendar makes a link of it, and of a comma after it
    about = _('The key works until {day} ({zone}). To renew it, create a new key on this page and put '
              'it into WhisperNib under Settings › Model options (Recognition: API):\n{page}\nIf the '
              'app got this key by signing in, press Sign in there again instead.\nAfter you renew or revoke the key, delete '
              'these events: they do not change by themselves.').format(day=last_day, zone=zone,
                                                                        page=page)
    lines = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//WhisperNib//Account service//EN',
             'CALSCALE:GREGORIAN']
    for lead in LEAD_DAYS:
        day = last_day - datetime.timedelta(days=lead)
        if lead and day <= today:
            continue
        uid = uuid.uuid5(uuid.NAMESPACE_URL, '%s/%d/%d/%d' % (page, record.id, record.created, lead))
        summary = escape(_summary(record.name, lead, last_day))
        lines += ['BEGIN:VEVENT', 'UID:%s' % uid,
                  'DTSTAMP:%s' % time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(now)),
                  'DTSTART;VALUE=DATE:%s' % day.strftime('%Y%m%d'),
                  'DTEND;VALUE=DATE:%s' % (day + datetime.timedelta(days=1)).strftime('%Y%m%d'),
                  'SUMMARY:' + summary, 'DESCRIPTION:' + escape(about), 'URL:' + page,
                  'TRANSP:TRANSPARENT',
                  'BEGIN:VALARM', 'ACTION:DISPLAY', 'DESCRIPTION:' + summary, 'TRIGGER:' + ALARM,
                  'END:VALARM', 'END:VEVENT']
    return b''.join(fold(line) for line in lines + ['END:VCALENDAR'])
