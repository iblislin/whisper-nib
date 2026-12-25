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
    refresh             a refresh token goes to the token endpoint for a new ID token (#29)
    verify              signature (RS256 only, keys from the provider's JWKS), issuer, audience,
                        expiry, `sub` and the `nonce` must all check out
    Provider.admits     the claims must satisfy EVERY gate of the provider (tenant, group, ...)
    Provider.judge      the same question for a re-check, which tells proof of a loss from silence

An identity is (provider id, `sub`). Nothing here logs; an OidcError carries a short fixed `code`
and never a token, a code, a claim value or the client secret.
"""
import base64
import hashlib
import json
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


class RefreshError(OidcError):
    """A refresh gave no new tokens. `kind` says what that means for the owner:

        refused      the provider says no to this token (invalid_grant, consent_required)
        interaction  the provider wants the person to sign in again
        provider     it could not be asked, or it refuses US (an expired client secret): says
                     nothing about the owner"""

    def __init__(self, code, kind):
        super().__init__(code)
        self.kind = kind


@dataclass(frozen=True)
class Tokens:
    """What the token endpoint answered. Neither token is ever shown by repr."""
    id_token: str | None = field(repr=False)
    refresh_token: str | None = field(repr=False)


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


def overaged(claims, name):
    """True when the provider left the claim `name` out because it was too long and put a pointer
    in its place (OpenID Connect Core 5.6.2 distributed claims; Entra does it for `groups` above
    200 groups, and has a short form `hasgroups`)."""
    names = claims.get('_claim_names')
    return (isinstance(names, dict) and name in names) \
        or (name == 'groups' and claims.get('hasgroups') in (True, 'true'))


@dataclass(frozen=True)
class Provider:
    id: str
    issuer_url: str
    client_id: str
    client_secret: str = field(repr=False)
    scopes: tuple
    gates: tuple
    recheck: bool = False       # ask again with a refresh token (accounts/recheck.py, #29)
    previous_issuer_url: str | None = None      # it moved from there (accounts/issuers.py)

    def admits(self, claims):
        """True when every gate passes. A provider always has at least one gate (the loader
        refuses a provider without), so an empty tuple is never an open door."""
        return bool(self.gates) and all(gate.passes(claims) for gate in self.gates)

    def judge(self, claims):
        """What the token says about the gate:

            admitted   every gate passes
            lost       a claim is there and does not satisfy its gate: proof
            overage    the claim was left out for its length, which the token says
            missing    the claim is not there and nothing says why: the person may be in no
                       group, or this kind of token may simply not carry the claim"""
        if self.admits(claims):
            return 'admitted'
        absent = []
        for gate in self.gates:
            if gate.passes(claims):
                continue
            if isinstance(claims.get(gate.claim), (str, list)):
                return 'lost'
            absent.append(gate)
        return 'overage' if absent and all(overaged(claims, g.claim) for g in absent) \
            else 'missing'

    def gate_fingerprint(self):
        """A short text that changes when the gate's configuration does (and not with the order
        in which it is written)."""
        gates = sorted([g.claim, g.equals or '', *sorted(g.contains_any)] for g in self.gates)
        return hashlib.sha256(json.dumps(gates).encode('utf-8')).hexdigest()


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
        scopes = self.scopes(provider)
        query = httpx.QueryParams({
            'response_type': 'code', 'client_id': provider.client_id,
            'redirect_uri': redirect_uri, 'scope': ' '.join(scopes),
            'state': state, 'nonce': nonce,
            'code_challenge': challenge, 'code_challenge_method': 'S256'})
        separator = '&' if '?' in endpoint else '?'
        return endpoint + separator + str(query)

    def scopes(self, provider):
        """The configured scopes, and for a re-checked provider `offline_access` when it says it
        knows that scope: Entra gives a refresh token only for it, while GitLab always gives one
        and refuses a scope it does not know."""
        supported = self.metadata(provider).get('scopes_supported')
        if provider.recheck and 'offline_access' not in provider.scopes \
                and isinstance(supported, list) and 'offline_access' in supported:
            return provider.scopes + ('offline_access',)
        return provider.scopes

    # ---- the code for a token --------------------------------------------------------------

    def exchange(self, provider, redirect_uri, code, verifier):
        """Trade the authorization code for Tokens (the ID token is always there). The client
        secret travels only in this POST body, over https."""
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
        tokens = self._tokens(body)
        if tokens is None or tokens.id_token is None:
            raise OidcError('token_invalid')
        return tokens

    @staticmethod
    def _tokens(body):
        if not isinstance(body, dict):
            return None
        return Tokens(*(value if isinstance(value, str) and value else None
                        for value in (body.get('id_token'), body.get('refresh_token'))))

    def refresh(self, provider, redirect_uri, refresh_token):
        """Trade a refresh token for Tokens (RFC 6749 section 6, OpenID Connect Core 12). Either
        may be missing: no new refresh token means the old one stays, and an ID token is not
        promised. Raises RefreshError. `redirect_uri` is GitLab's requirement; others ignore a
        parameter they do not know (RFC 6749 section 3.2)."""
        try:
            endpoint = self.metadata(provider)['token_endpoint']
            scopes = self.scopes(provider)
        except OidcError as err:
            raise RefreshError(err.code, 'provider')
        try:
            response = self._http.post(endpoint, data={
                'grant_type': 'refresh_token', 'refresh_token': refresh_token,
                'client_id': provider.client_id, 'client_secret': provider.client_secret,
                'redirect_uri': redirect_uri, 'scope': ' '.join(scopes)})
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            raise RefreshError('refresh_unreachable', 'provider')
        except httpx.HTTPError:
            raise RefreshError('refresh_no_answer', 'provider')
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code == 200:
            tokens = self._tokens(body)
            if tokens is None:
                raise RefreshError('refresh_invalid', 'provider')
            return tokens
        if 400 <= response.status_code < 500:
            error = body.get('error') if isinstance(body, dict) else None
            if error in ('invalid_grant', 'consent_required'):
                raise RefreshError('refresh_refused', 'refused')
            if error in ('interaction_required', 'login_required'):
                raise RefreshError('refresh_interaction', 'interaction')
            raise RefreshError('refresh_client_refused', 'provider')
        raise RefreshError('refresh_unavailable', 'provider')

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

    def verify(self, provider, id_token, nonce, refreshed=False):
        """The claims of an ID token that is signed by the provider's key, issued by the provider
        to this client, unexpired, carries `sub`, and answers OUR nonce. Raises OidcError
        ('invalid_token') otherwise. `refreshed`: the token came from a refresh, where the nonce
        should be absent and, if present, must be the original one (OpenID Connect Core 12.2)."""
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
                nonce={'essential': not refreshed, 'value': nonce})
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
