# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""API-key loading and checking for the transcription server.

Kept free of FastAPI and model imports so it is cheap to import and easy to test.
Keys are never logged: messages name the key FILE, not its contents.
"""
import hmac
import logging

log = logging.getLogger("whisper-server")


class KeyConfigError(RuntimeError):
    """The server must not start with this key configuration."""


def load_keys(path, allow_no_auth=False):
    """Return the list of accepted keys (bytes), one per non-blank line of `path`.

    Fails closed: a missing file or one with no keys raises KeyConfigError, unless
    `allow_no_auth` is set, in which case an empty list is returned (authentication
    off) after a loud warning.
    """
    try:
        with open(path, encoding="utf-8") as f:
            keys = [line.strip().encode("utf-8") for line in f if line.strip()]
    except FileNotFoundError:
        keys = []
    if keys:
        return keys
    if allow_no_auth:
        log.warning(
            "ALLOW_NO_AUTH=1 and no API key in %s: authentication is OFF, "
            "anyone who can reach this port can use the server",
            path,
        )
        return []
    raise KeyConfigError(
        f"refusing to start: no API key in {path} (missing or empty). "
        "Create the key file, or set ALLOW_NO_AUTH=1 to run without authentication."
    )


def key_matches(authorization, keys):
    """True if the Authorization header equals `Bearer <key>` for any key in `keys`.

    Every key is compared with hmac.compare_digest and the loop never exits early,
    so neither the value nor the position of a matching key shows up in the timing.
    """
    presented = (authorization or "").encode("utf-8")
    matched = False
    for key in keys:
        matched |= hmac.compare_digest(presented, b"Bearer " + key)
    return matched
