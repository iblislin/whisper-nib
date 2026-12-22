# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Encryption of the refresh tokens the account service keeps (#29, docs/research/
accounts-refresh-recheck.md).

AES-256-GCM, from the `cryptography` package the OIDC client already brings in, with a fresh random
96-bit nonce per token: what was changed, or sealed with another key, does not open. The owner is
the associated data, so a row copied to another owner in the database does not open either.

The keys are in a file of their own, never in the database: one key per line (32 random bytes in
base64), blank lines and lines starting with `#` ignored. The FIRST key seals, every key opens. To
change the key, put a new line on top, restart the service (it seals every stored token again),
then remove the old line and restart. Make a key with

    openssl rand -base64 32

PRIVACY: nothing here logs, and no error carries a token, a key or a line of the key file.
"""
import base64
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from gateway import keys

KEY_BYTES = 32
NONCE_BYTES = 12
VERSION = 'v1.'


class SealError(Exception):
    """A stored token does not open: another key, a changed row, or another owner's row."""


def _key(line):
    raw = base64.b64decode(line, validate=True)
    if len(raw) != KEY_BYTES:
        raise ValueError('wrong length')
    return AESGCM(raw)


def _owner_data(owner):
    return json.dumps(['refresh-token', owner[0], owner[1]]).encode('utf-8')


class TokenBox:
    def __init__(self, key_lines):
        try:
            self._ciphers = [_key(line) for line in key_lines]
        except ValueError:
            self._ciphers = []
        if not self._ciphers:
            raise keys.KeyConfigError('refusing to start: the token key file must hold one or '
                                      'more keys, one per line, each 32 bytes in base64')

    @classmethod
    def from_file(cls, path):
        try:
            with open(path, encoding='ascii') as f:
                lines = [line.strip() for line in f]
        except (OSError, UnicodeDecodeError):
            raise keys.KeyConfigError('refusing to start: cannot read the token key file') \
                from None
        return cls([line for line in lines if line and not line.startswith('#')])

    def seal(self, owner, refresh_token, login_nonce):
        """The text to store for `owner` (provider, subject). `login_nonce` is the one of the
        sign-in: a refreshed ID token that carries a nonce must carry that one."""
        content = json.dumps([refresh_token, login_nonce]).encode('utf-8')
        return self._seal(owner, content)

    def _seal(self, owner, content):
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._ciphers[0].encrypt(nonce, content, _owner_data(owner))
        return VERSION + base64.b64encode(nonce + sealed).decode('ascii')

    def _open(self, owner, sealed):
        """(content, index of the key that opened it)."""
        try:
            if not sealed.startswith(VERSION):
                raise ValueError('unknown format')
            raw = base64.b64decode(sealed[len(VERSION):], validate=True)
        except ValueError:
            raise SealError('a stored token does not open') from None
        for index, cipher in enumerate(self._ciphers):
            try:
                return cipher.decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:],
                                      _owner_data(owner)), index
            except (InvalidTag, ValueError):
                continue
        raise SealError('a stored token does not open')

    def open(self, owner, sealed):
        """(refresh token, login nonce)."""
        refresh_token, login_nonce = json.loads(self._open(owner, sealed)[0])
        return refresh_token, login_nonce

    def reseal(self, owner, sealed):
        """The same content under the first key; `sealed` itself when it already is."""
        content, index = self._open(owner, sealed)
        return sealed if index == 0 else self._seal(owner, content)
