# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's session cookie: a small JSON document signed with HMAC-SHA-256.

The cookie holds who is signed in (provider, subject), the CSRF token, and while a sign-in is
under way the login transaction (state, nonce, PKCE verifier). It is signed, not encrypted: the
only reader is the browser it was issued to. A cookie that fails the signature check, or is past
its own expiry, is the same as no cookie.

The signing secret comes from a file (settings.session_secret_file) or, without one, is random
per process (a restart then signs everybody out). It is never logged.
"""
import base64
import hashlib
import hmac
import json
import secrets

MIN_SECRET_BYTES = 32


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _unb64(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


class Signer:
    def __init__(self, secret):
        if len(secret) < MIN_SECRET_BYTES:
            raise ValueError('the session secret must be at least %d bytes' % MIN_SECRET_BYTES)
        self._secret = secret

    @classmethod
    def random(cls):
        return cls(secrets.token_bytes(MIN_SECRET_BYTES))

    def _mac(self, body):
        return hmac.new(self._secret, body.encode('ascii'), hashlib.sha256).digest()

    def dumps(self, data):
        body = _b64(json.dumps(data, sort_keys=True, separators=(',', ':')).encode('utf-8'))
        return body + '.' + _b64(self._mac(body))

    def loads(self, cookie):
        """The dict a cookie carries, or None when it is missing, forged or malformed."""
        if not isinstance(cookie, str) or cookie.count('.') != 1 or not cookie.isascii():
            return None
        body, _, mac = cookie.partition('.')
        try:
            given = _unb64(mac)
            if not hmac.compare_digest(given, self._mac(body)):
                return None
            data = json.loads(_unb64(body))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
