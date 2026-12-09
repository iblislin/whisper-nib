# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's OpenID Connect client (server plan Task 15; #20, server/DESIGN-accounts.md).

Authorization-code flow with PKCE (S256), `state` and `nonce`, against any provider that publishes
a discovery document (Microsoft Entra ID, a self-hosted GitLab, Keycloak, Google). The flow is
written out here over httpx instead of hidden in a framework, because each check in it is a
security property the tests break on purpose:

    authorization_url   state, nonce and the PKCE challenge go into the redirect
    exchange            the code goes to the token endpoint with the client secret
    verify              signature (RS256 only, keys from the provider's JWKS), issuer, audience,
                        expiry, `sub` and the `nonce` must all check out
    Gate.passes         the claims must satisfy EVERY gate of the provider (tenant, group, ...)

An identity is (provider id, `sub`). Nothing here logs; an OidcError carries a short fixed `code`
and never a token, a code, a claim value or the client secret.
"""
import base64
import hashlib
import time
from dataclasses import dataclass, field

import httpx
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError, JoseError
from joserfc.jwk import KeySet
from joserfc.jwt import JWTClaimsRegistry

ALGORITHMS = ('RS256',)
METADATA_TTL_S = 3600
JWKS_TTL_S = 3600               # a key the provider has withdrawn is trusted for at most this long
JWKS_REFRESH_MIN_S = 10         # an unknown `kid` refreshes early, but not more often than this
CLOCK_LEEWAY_S = 60
HTTP_TIMEOUT_S = 10


class OidcError(Exception):
    """A step of the flow failed. `code` is a fixed word safe to log and to audit."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Gate:
    """One condition on the ID token's claims. `equals`: the claim is exactly this string.
    `contains_any`: the claim (a list, or a single string) holds at least one of these."""
    claim: str
    equals: str | None = None
    contains_any: tuple = ()

    def passes(self, claims):
        value = claims.get(self.claim)
        if value is None:
            return False
        if self.equals is not None:
            return isinstance(value, str) and value == self.equals
        held = value if isinstance(value, list) else [value]
        return any(isinstance(item, str) and item in self.contains_any for item in held)


@dataclass(frozen=True)
class Provider:
    id: str
    issuer_url: str
    client_id: str
    client_secret: str = field(repr=False)
    scopes: tuple
    gates: tuple

    def admits(self, claims):
        """True when every gate passes. A provider always has at least one gate (the loader
        refuses a provider without), so an empty tuple is never an open door."""
        return bool(self.gates) and all(gate.passes(claims) for gate in self.gates)


def pkce_challenge(verifier):
    """The S256 code challenge for a PKCE verifier (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


def _https(url):
    return isinstance(url, str) and url.startswith('https://')


class OidcClient:
    """Discovery, token exchange and ID-token verification over an httpx.Client (injected so
    the tests run against an in-process provider)."""

    def __init__(self, http=None, clock=time.time):
        self._http = http or httpx.Client(timeout=HTTP_TIMEOUT_S, follow_redirects=False)
        self._clock = clock
        self._metadata = {}     # provider id -> (document, fetched_at)
        self._jwks = {}         # provider id -> (KeySet, fetched_at)

    # ---- discovery -------------------------------------------------------------------------

    def _get_json(self, url, what):
        try:
            response = self._http.get(url)
        except httpx.HTTPError:
            raise OidcError('%s_unreachable' % what)
        if response.status_code != 200:
            raise OidcError('%s_unavailable' % what)
        try:
            document = response.json()
        except ValueError:
            raise OidcError('%s_invalid' % what)
        if not isinstance(document, dict):
            raise OidcError('%s_invalid' % what)
        return document

    def metadata(self, provider):
        cached = self._metadata.get(provider.id)
        now = self._clock()
        if cached is not None and now - cached[1] < METADATA_TTL_S:
            return cached[0]
        url = provider.issuer_url.rstrip('/') + '/.well-known/openid-configuration'
        document = self._get_json(url, 'discovery')
        if document.get('issuer') != provider.issuer_url:
            raise OidcError('discovery_issuer_mismatch')
        for name in ('authorization_endpoint', 'token_endpoint', 'jwks_uri'):
            if not _https(document.get(name)):
                raise OidcError('discovery_invalid')
        self._metadata[provider.id] = (document, now)
        return document

    # ---- the redirect to the provider ------------------------------------------------------

    def authorization_url(self, provider, redirect_uri, state, nonce, challenge):
        endpoint = self.metadata(provider)['authorization_endpoint']
        query = httpx.QueryParams({
            'response_type': 'code', 'client_id': provider.client_id,
            'redirect_uri': redirect_uri, 'scope': ' '.join(provider.scopes),
            'state': state, 'nonce': nonce,
            'code_challenge': challenge, 'code_challenge_method': 'S256'})
        separator = '&' if '?' in endpoint else '?'
        return endpoint + separator + str(query)

    # ---- the code for a token --------------------------------------------------------------

    def exchange(self, provider, redirect_uri, code, verifier):
        """Trade the authorization code for the ID token (a string). The client secret travels
        only in this POST body, over https."""
        endpoint = self.metadata(provider)['token_endpoint']
        try:
            response = self._http.post(endpoint, data={
                'grant_type': 'authorization_code', 'code': code,
                'redirect_uri': redirect_uri, 'client_id': provider.client_id,
                'client_secret': provider.client_secret, 'code_verifier': verifier})
        except httpx.HTTPError:
            raise OidcError('token_unreachable')
        if response.status_code != 200:
            raise OidcError('token_refused')
        try:
            body = response.json()
        except ValueError:
            raise OidcError('token_invalid')
        token = body.get('id_token') if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise OidcError('token_invalid')
        return token

    # ---- the ID token ----------------------------------------------------------------------

    def _keyset(self, provider, refresh=False):
        now = self._clock()
        cached = self._jwks.get(provider.id)
        if cached is not None and not refresh and now - cached[1] < JWKS_TTL_S:
            return cached[0]
        if cached is not None and now - cached[1] < JWKS_REFRESH_MIN_S:
            return cached[0]       # an unknown kid must not make us hammer the provider
        document = self._get_json(self.metadata(provider)['jwks_uri'], 'jwks')
        try:
            keyset = KeySet.import_key_set(document)
        except (JoseError, ValueError, KeyError, TypeError):
            raise OidcError('jwks_invalid')
        self._jwks[provider.id] = (keyset, now)
        return keyset

    def verify(self, provider, id_token, nonce):
        """The claims of an ID token that is signed by the provider's key, issued by the provider
        to this client, unexpired, carries `sub`, and answers OUR nonce. Raises OidcError
        ('invalid_token') otherwise."""
        if id_token.count('.') != 2:        # a JWS; never a JWE or something stranger
            raise OidcError('invalid_token')
        keyset = self._keyset(provider)
        try:
            try:
                token = jwt.decode(id_token, keyset, algorithms=list(ALGORITHMS))
            except InvalidKeyIdError:
                token = jwt.decode(id_token, self._keyset(provider, refresh=True),
                                   algorithms=list(ALGORITHMS))
            registry = JWTClaimsRegistry(
                now=lambda: int(self._clock()), leeway=CLOCK_LEEWAY_S,
                iss={'essential': True, 'value': provider.issuer_url},
                aud={'essential': True, 'value': provider.client_id},
                exp={'essential': True},
                sub={'essential': True},
                nonce={'essential': True, 'value': nonce})
            registry.validate(token.claims)
        except (JoseError, ValueError, TypeError):
            raise OidcError('invalid_token')
        subject = token.claims.get('sub')
        if not isinstance(subject, str) or not subject:
            raise OidcError('invalid_token')
        # OIDC Core 3.1.3.7: with several audiences the token must say it was issued to US
        # (`azp`); and an `azp` that names somebody else is never acceptable.
        audience = token.claims.get('aud')
        authorized_party = token.claims.get('azp')
        if authorized_party is not None and authorized_party != provider.client_id:
            raise OidcError('invalid_token')
        if isinstance(audience, list) and len(audience) > 1 and authorized_party is None:
            raise OidcError('invalid_token')
        return token.claims
