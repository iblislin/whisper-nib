# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Verify HTTPS certificates with the operating system's own verifier (0.2.0).

Python's `ssl` checks a server's chain with OpenSSL against the roots it can read, and on
Windows that is the certificate store as it stands: OpenSSL never asks Windows to fetch a
root or an intermediate it does not have yet. GitHub's current chain (*.github.com <- Sectigo
DV E36 <- Sectigo Root E46, cross-signed by USERTrust ECC) then verifies only when the server
happens to send the cross-signed certificate; when it does not, a machine whose store lacks
Root E46 gets "unable to get issuer certificate" — measured 2026-12-06 on Windows B, where
the update check failed and succeeded by turns with the same program.

`truststore` (MIT) makes every `ssl.SSLContext` verify through the OS instead (CryptoAPI on
Windows, which fetches missing certificates as browsers do; the system trust on macOS and
Linux). `use_os_trust_store()` turns that on once, early, before any HTTPS is opened. Without
the package (a Linux source install that did not add it) nothing changes and Python's own
verification stays in place.
"""

_state = {'active': None}


def use_os_trust_store():
    """Route certificate verification through the OS. Returns True when it is in effect.

    Idempotent; never raises (the program must start even if this fails, falling back to
    Python's default verification).
    """
    if _state['active'] is not None:
        return _state['active']
    try:
        import truststore
        truststore.inject_into_ssl()
        _state['active'] = True
    except Exception:   # not installed, or an OS without a usable verifier
        _state['active'] = False
    return _state['active']


def active():
    """True / False once use_os_trust_store() ran; None before."""
    return _state['active']
