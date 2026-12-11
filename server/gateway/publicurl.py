# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The rule for the address people reach the account service at, shared by the account service
(its own PUBLIC_URL) and the gateway (the address it advertises on /health, #48).

Standard library only, and a module of its own: the gateway image and the account service image
each carry a different part of server/gateway/, and both must carry this file.
"""
from urllib.parse import urlsplit

# An http address is accepted only for these exact hosts, so a live OIDC sign-in can be tested on
# this machine (Entra accepts http://localhost redirect URIs). Matched on the parsed hostname,
# never as a substring: localhost.example.com and 127.0.0.1.nip.io are refused.
LOOPBACK_HOSTS = ('localhost', '127.0.0.1', '::1')


def public_url_allowed(parts):
    """`parts` is a urllib.parse.SplitResult. https or http, with a host and no path (or only
    `/`), no user info, no query and no fragment. http is allowed only for a loopback host."""
    if not parts.netloc or parts.path not in ('', '/') or parts.query or parts.fragment:
        return False
    if parts.username is not None or parts.password is not None:
        return False
    return parts.scheme == 'https' or (parts.scheme == 'http' and parts.hostname in LOOPBACK_HOSTS)


def origin_of(url):
    """`scheme://host[:port]` of an allowed address (no trailing slash), or None when the text is
    not one."""
    try:
        parts = urlsplit(url)
        if not public_url_allowed(parts):
            return None
        return '%s://%s' % (parts.scheme, parts.netloc)
    except ValueError:         # a port that is not a number, an unbalanced bracket
        return None
