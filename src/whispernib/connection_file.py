# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The server connection file (#112): `whispernib-connection.json`, which the server setup skill
(server/skill/whisper-server-setup/scripts/write-connection.sh) writes at the end of a setup and
which Settings > API reads with 「匯入連線設定」. The format is documented in
docs/server-connection-file.md; this module is its one validator, and the skill's tests run the
script's output through it.

    {"format": "whispernib-connection", "version": 1, "server_url": "https://host/v1",
     "sign_in": true, "models": ["..."], "created": "2026-12-14T10:00:00Z"}

- It never holds a secret. A key (at any depth) whose name contains `key`, `token`, `secret` or
  `password`, in any case, makes the whole file refused: a file that carries a credential must not
  be imported or kept around. So does a server URL with a user name or password in it.
- Other unknown keys are ignored, so a later skill may add fields without breaking this reader.
- The server URL is https, or http only for a host on this machine or the local network
  (`Connection.warnings` then says `insecure_http`: the reader shows it, the file is accepted).
- Only `server_url` and `sign_in` are needed beyond `format` and `version`; `models` (a list of
  model names the server serves) and `created` (ISO 8601) are kept when present and valid.

Nothing here imports Qt, so the skill's tests and the window both use it as it is. Errors are
`ConnectionFileError`s with a machine-readable `kind`; the words the user reads are the window's
(ui/setting_actions.py), in the interface language.
"""
import datetime
import ipaddress
import json
import re
import unicodedata
from typing import NamedTuple, Tuple
from urllib.parse import urlsplit

FORMAT = 'whispernib-connection'
VERSION = 1
FILE_NAME = 'whispernib-connection.json'
MAX_BYTES = 64 * 1024           # the file is a few hundred bytes; anything bigger is not ours

# A key name containing any of these (case-insensitive) is a credential or looks like one.
SECRET_WORDS = ('key', 'token', 'secret', 'password')

# host-name endings that only ever mean this machine or a private network
_LOCAL_SUFFIXES = ('.localhost', '.local', '.lan', '.internal', '.home.arpa')

# the kinds of ConnectionFileError
UNREADABLE = 'unreadable'       # not UTF-8 JSON, not an object, too big
NOT_OURS = 'not_ours'           # no `format` of ours
VERSION_MISMATCH = 'version'    # `version` is not one this reader knows (detail: what it is)
SECRET = 'secret'               # a key named like a credential (detail: the name)
BAD_FIELD = 'field'             # a needed field is missing or has the wrong type (detail: name)
BAD_URL = 'url'                 # server_url is not an http(s) address
URL_CREDENTIALS = 'url_credentials'     # server_url carries a user name or password
INSECURE = 'insecure'           # plain http to a host that is neither this machine nor a LAN host


class ConnectionFileError(ValueError):
    def __init__(self, kind, detail=''):
        super().__init__(f'{kind}: {detail}' if detail else kind)
        self.kind = kind
        self.detail = detail


class Connection(NamedTuple):
    server_url: str
    sign_in: bool
    models: Tuple[str, ...] = ()
    created: str = ''
    warnings: Tuple[str, ...] = ()      # 'insecure_http'


def is_secret_name(name):
    lowered = str(name).lower()
    return any(word in lowered for word in SECRET_WORDS)


def find_secret_name(value):
    """The first key, at any depth of `value` (parsed JSON), whose name is a credential's, or None."""
    if isinstance(value, dict):
        for name, inner in value.items():
            if is_secret_name(name):
                return str(name)
            found = find_secret_name(inner)
            if found is not None:
                return found
    elif isinstance(value, list):
        for inner in value:
            found = find_secret_name(inner)
            if found is not None:
                return found
    return None


def is_local_host(host):
    """Whether `host` is this machine or a host of the local network: `localhost`, a loopback,
    private or link-local address, a name that is one label (no dot) or ends in .local / .lan /
    .internal / .home.arpa. A number alone is no name: the system takes it for an address, which can be any."""
    # (whoever connects takes the full-width dots for dots, and other wide signs for plain ones)
    host = re.sub('[\u3002\uff0e\uff61]', '.', host or '').lower().strip('[]').rstrip('.')
    if not host or re.fullmatch('[0-9]+|0x[0-9a-f]*', host) or ('.' not in host and not host.isascii()):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host == 'localhost' or '.' not in host or host.endswith(_LOCAL_SUFFIXES)
    return address.is_loopback or address.is_private or address.is_link_local


def check_url(url):
    """`url` stripped, and the warnings for it; raises ConnectionFileError for a URL that must
    not be used (not http(s), no host, a credential in it, or http to a public host)."""
    if not isinstance(url, str) or not url.strip():
        raise ConnectionFileError(BAD_FIELD, 'server_url')
    url = url.strip()
    # with a backslash or an invisible sign (a direction, a control character) the address would look like another one
    if re.search(r'[\s\\]', url) or any(unicodedata.category(c) in ('Cc', 'Cf') for c in url):
        raise ConnectionFileError(BAD_URL, url)
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port                  # noqa: B018 -- raises ValueError for a port out of range
    except ValueError:
        raise ConnectionFileError(BAD_URL, url) from None
    if parts.scheme not in ('http', 'https') or not host:
        raise ConnectionFileError(BAD_URL, url)
    if parts.username is not None or parts.password is not None:
        raise ConnectionFileError(URL_CREDENTIALS)
    if parts.scheme == 'http':
        if not is_local_host(host):
            raise ConnectionFileError(INSECURE, host)
        return url, ('insecure_http',)
    return url, ()


def parse(text):
    """The Connection in `text` (a str or UTF-8 bytes); ConnectionFileError when it is not a
    usable connection file."""
    if isinstance(text, bytes):
        if len(text) > MAX_BYTES:
            raise ConnectionFileError(UNREADABLE, 'too big')
        try:
            text = text.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise ConnectionFileError(UNREADABLE, 'not UTF-8') from None
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise ConnectionFileError(UNREADABLE, 'not JSON') from None
    if not isinstance(data, dict):
        raise ConnectionFileError(UNREADABLE, 'not an object')
    if data.get('format') != FORMAT:
        raise ConnectionFileError(NOT_OURS)
    version = data.get('version')
    if isinstance(version, bool) or version != VERSION:
        raise ConnectionFileError(VERSION_MISMATCH, str(version))
    secret = find_secret_name(data)
    if secret is not None:
        raise ConnectionFileError(SECRET, secret)
    url, warnings = check_url(data.get('server_url'))
    sign_in = data.get('sign_in')
    if not isinstance(sign_in, bool):
        raise ConnectionFileError(BAD_FIELD, 'sign_in')
    models = data.get('models', [])
    if not isinstance(models, list) or not all(isinstance(m, str) and m for m in models):
        raise ConnectionFileError(BAD_FIELD, 'models')
    created = data.get('created', '')
    if created != '' and not _is_iso8601(created):
        raise ConnectionFileError(BAD_FIELD, 'created')
    return Connection(url, sign_in, tuple(models), created, warnings)


def _is_iso8601(value):
    if not isinstance(value, str):
        return False
    try:
        datetime.datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def load(path):
    """parse() of the file at `path`; OSError when it cannot be read."""
    with open(path, 'rb') as f:
        data = f.read(MAX_BYTES + 1)
    return parse(data)
