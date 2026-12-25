# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's settings (environment, prefix WHISPERNIB_ACCOUNTS_) and its provider list.

The provider list is a mounted YAML file, a list of mappings:

    - id: entra                       # appears in URLs and in key ownership: [a-z0-9_-]
      issuer_url: https://<issuer-host>/<tenant-id>/v2.0
      client_id: <client-id>
      client_secret_file: /run/secrets/entra-client-secret      # the secret is a FILE
      scopes: [openid, profile]       # `openid` is always requested
      gate:                           # EVERY entry must hold; at least one is required
        - {claim: tid, equals: <tenant-id>}
        - {claim: groups, contains_any: [<group-object-id>]}      # optional
      recheck: true                   # optional (#29): ask the provider again on a schedule and
                                      # end the access of who no longer passes the gate; needs
                                      # token_key_file
      # previous_issuer_url: ...  # only after this same service moved (accounts/issuers.py)

    - id: gitlab
      issuer_url: https://<gitlab-host>
      client_id: <client-id>
      client_secret_file: /run/secrets/gitlab-client-secret
      gate: {claim: groups_direct, contains_any: [<group-path>]}  # one gate may be a mapping

A provider without a gate is refused at load time: an identity provider that anybody can sign in
to must not silently mean "anybody may issue a key". The secret is read once here, into memory,
and never logged or shown (Provider.client_secret is excluded from repr).
"""
import os
import re

import yaml
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from accounts.oidc import Gate, Provider
from gateway import keys

KeyConfigError = keys.KeyConfigError

WEB_KEY_DAYS = 90               # the web form's limit when the operator sets none
APP_KEY_DAYS = 180              # the app key lifetime when the operator sets none

PROVIDER_ID = re.compile(r'^[a-z0-9][a-z0-9_-]{0,31}$')


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix='WHISPERNIB_ACCOUNTS_', extra='ignore')

    # The YAML provider list (see the module docstring).
    providers_file: str = '/etc/whispernib/accounts-providers.yaml'
    # The address people reach this service at, https, no path: the redirect URI sent to a
    # provider is `<public_url>/callback/<provider id>` and must be registered there. http is
    # accepted only for a loopback host (localhost, 127.0.0.1, [::1]) for a local sign-in test;
    # the rule is in accounts/app.py (_public_url_allowed).
    public_url: str
    # The SQLite key store shared with the gateway (created when absent), and where the audit
    # log goes (default: the same file, like the gateway's).
    key_db: str
    accounting_db: str | None = None
    # A file holding the cookie-signing secret (at least 32 bytes). Unset: a random secret per
    # process, so a restart signs everybody out and several workers cannot share a session.
    session_secret_file: str | None = None
    session_hours: float = 8.0
    # Most active keys one person may hold, and the longest expiry they may pick on the web page.
    # The sign-in gate is checked only at sign-in, so a key lives at most this long after somebody
    # leaves the group: the default is finite. 0 allows keys that never expire. UNSET (None, also
    # an empty value) means the default web limit of WEB_KEY_DAYS, and it is NOT the same as an
    # operator writing 90: an app key is capped by this setting only when the operator set it.
    max_keys_per_user: int = 20
    max_key_days: int | None = None
    # How long a key obtained through the app's browser sign-in lasts (#48 decision 7), at least 1.
    # The smaller of this and an explicitly set, non-zero max_key_days applies.
    app_key_days: int = APP_KEY_DAYS

    # The re-check of who may still have access (#29, accounts/recheck.py), for the providers with
    # `recheck: true`. The key file holds one or more keys that encrypt the refresh tokens in the
    # key database, one per line, the newest first (accounts/tokenbox.py says how to make one).
    token_key_file: str | None = None
    # The longest time between two checks of one owner.
    recheck_interval_minutes: float = 60.0
    # How long an owner keeps access after the last successful check when the provider cannot be
    # asked; then their keys are suspended until a check or a sign-in succeeds. Three days, so
    # that something that breaks on a Friday evening (an outage, a client secret that expired) is
    # found and repaired on Monday before anybody is locked out.
    recheck_grace_hours: float = 72.0
    # How long an owner whose keys exist but who has not signed in since the re-check was switched
    # on (so there is no refresh token) has to sign in once.
    recheck_first_sign_in_days: float = 14.0

    # Whose X-Forwarded-For header is believed (#48): reverse proxies in front of this service, as
    # a comma-separated list of IP addresses and host names (a Compose service name such as
    # `traefik`, looked up again every PROXY_RESOLVE_TTL_S seconds, so a recreated proxy
    # container works). A request from one of them is counted, by the per-client rate limit of
    # the app endpoints, under the address the proxy saw; from anyone else, under its own address.
    # Empty: nobody is trusted. `*` and networks are refused: any container that can reach this
    # port could then choose the address it is counted under.
    trusted_proxies: str = ''

    host: str = '127.0.0.1'
    port: int = 8002

    @field_validator('max_key_days', mode='before')
    @classmethod
    def _empty_means_unset(cls, value):
        # Compose passes `${ACCOUNTS_MAX_KEY_DAYS:-}`, which arrives as '' when nobody set it
        return None if isinstance(value, str) and not value.strip() else value


def web_key_days(settings):
    """The web form's expiry limit in days, or 0 for "keys may never expire"."""
    return WEB_KEY_DAYS if settings.max_key_days is None else settings.max_key_days


def app_key_lifetime_days(settings):
    """The lifetime of a key issued through /app/token: `app_key_days`, or the operator's
    explicit `max_key_days` when that is non-zero and smaller. Unset and 0 (web keys never
    expire) leave it at `app_key_days`."""
    cap = settings.max_key_days
    return min(settings.app_key_days, cap) if cap else settings.app_key_days


def _read_secret(path, what):
    try:
        with open(path, encoding='utf-8') as f:
            value = f.read().strip()
    except OSError:
        raise KeyConfigError('refusing to start: cannot read %s %s' % (what, path))
    if not value:
        raise KeyConfigError('refusing to start: %s %s is empty' % (what, path))
    return value


def _gate(entry, where):
    if not isinstance(entry, dict) or not isinstance(entry.get('claim'), str) \
            or not entry['claim']:
        raise KeyConfigError('%s: a gate needs a `claim`' % where)
    extra = set(entry) - {'claim', 'equals', 'contains_any'}
    if extra:
        raise KeyConfigError('%s: unknown gate key %s' % (where, ', '.join(sorted(extra))))
    has_equals, has_any = 'equals' in entry, 'contains_any' in entry
    if has_equals == has_any:
        raise KeyConfigError('%s: a gate needs exactly one of `equals` or `contains_any`' % where)
    if has_equals:
        if not isinstance(entry['equals'], str) or not entry['equals']:
            raise KeyConfigError('%s: `equals` must be a non-empty string' % where)
        return Gate(entry['claim'], equals=entry['equals'])
    values = entry['contains_any']
    if not isinstance(values, list) or not values \
            or not all(isinstance(v, str) and v for v in values):
        raise KeyConfigError('%s: `contains_any` must be a non-empty list of strings' % where)
    return Gate(entry['claim'], contains_any=tuple(values))


def load_providers(path):
    """The providers in the YAML file at `path`, as {id: Provider}. Raises KeyConfigError (the
    service's refuse-to-start error) for anything missing or malformed."""
    try:
        with open(path, encoding='utf-8') as f:
            entries = yaml.safe_load(f)
    except (OSError, yaml.YAMLError):
        raise KeyConfigError('refusing to start: cannot read the provider list %s' % path)
    if not isinstance(entries, list) or not entries:
        raise KeyConfigError('refusing to start: %s must be a non-empty list of providers' % path)
    providers = {}
    for index, entry in enumerate(entries):
        where = 'provider #%d' % (index + 1)
        if not isinstance(entry, dict):
            raise KeyConfigError('%s must be a mapping' % where)
        ident = entry.get('id')
        if not isinstance(ident, str) or not PROVIDER_ID.match(ident):
            raise KeyConfigError('%s: `id` must match %s' % (where, PROVIDER_ID.pattern))
        where = 'provider %s' % ident
        if ident in providers:
            raise KeyConfigError('%s is listed twice' % where)
        for name in ('issuer_url', 'client_id', 'client_secret_file'):
            if not isinstance(entry.get(name), str) or not entry[name]:
                raise KeyConfigError('%s: `%s` is required' % (where, name))
        if not entry['issuer_url'].startswith('https://'):
            raise KeyConfigError('%s: `issuer_url` must be https' % where)
        previous = entry.get('previous_issuer_url')
        if previous is not None and not isinstance(previous, str):
            raise KeyConfigError('%s: `previous_issuer_url` must be a string' % where)
        scopes = entry.get('scopes') or ['openid']
        if not isinstance(scopes, list) or not all(isinstance(s, str) and s for s in scopes):
            raise KeyConfigError('%s: `scopes` must be a list of strings' % where)
        scopes = tuple(dict.fromkeys(['openid', *scopes]))
        raw_gates = entry.get('gate')
        if isinstance(raw_gates, dict):
            raw_gates = [raw_gates]
        if not isinstance(raw_gates, list) or not raw_gates:
            raise KeyConfigError('%s: `gate` is required (who may sign in?)' % where)
        gates = tuple(_gate(g, where) for g in raw_gates)
        recheck = entry.get('recheck', False)
        if not isinstance(recheck, bool):
            raise KeyConfigError('%s: `recheck` must be true or false' % where)
        secret = _read_secret(os.path.join(os.path.dirname(os.path.abspath(path)),
                                           entry['client_secret_file']),
                              '%s client secret file' % where)
        providers[ident] = Provider(ident, entry['issuer_url'], entry['client_id'], secret,
                                    scopes, gates, recheck, previous)
    return providers
