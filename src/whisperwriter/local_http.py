# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Requests to this computer never go through a proxy (#157).

`HTTP_PROXY` / `HTTPS_PROXY` (or the Windows Internet Options proxy, which urllib reads too) are
meant for other hosts. Without a `NO_PROXY` exception for 127.0.0.1, urllib and httpx send even
a request to our own whisper-server there, and the proxy cannot reach this computer's loopback:
the engine never became ready. Every request to a loopback host therefore goes direct, whatever
the environment says; requests to any other host keep using the proxy as before.
"""

import ipaddress
import urllib.parse
import urllib.request


def is_this_computer(url_or_host):
    """Whether a URL (or a bare host) names this computer: `localhost`, a `.localhost` name, or a
    loopback address (127.0.0.0/8, ::1)."""
    text = (url_or_host or '').strip()
    if '//' in text:
        try:
            host = urllib.parse.urlsplit(text).hostname or ''
        except ValueError:
            return False
    else:
        host = text.strip('[]')
    host = host.lower().rstrip('.')
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def trust_env(url):
    """httpx's `trust_env` for a request to `url`: False for this computer, so no proxy from the
    environment applies; True otherwise (httpx's own default)."""
    return not is_this_computer(url)


_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def urlopen_direct(url, *args, **kwargs):
    """`urllib.request.urlopen` with no proxy at all: for requests to this computer only."""
    return _DIRECT_OPENER.open(url, *args, **kwargs)
