# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The WhisperNib account service (server plan Task 15; #20, server/DESIGN-accounts.md).

A small web app, separate from the gateway so the process on the GPU host carries no login code:
people sign in with an existing identity (OpenID Connect: Microsoft Entra ID, a self-hosted
GitLab, ...), issue and revoke their own API keys, and an administrator can see and revoke
everybody's. The keys live in the SQLite key store the gateway reads (gateway/keys.py); the
audit trail goes to the gateway's accounting tables (gateway/accounting.py).

Run (from the repository root, in the venv of server/requirements.txt plus
server/requirements-accounts.txt):

    PYTHONPATH=src:server python -m accounts.app

Configuration is environment only (accounts/config.py, prefix WHISPERNIB_ACCOUNTS_) plus the
provider list file. TLS terminates at a reverse proxy; the session cookie is `Secure`.
"""
