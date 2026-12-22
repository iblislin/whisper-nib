# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An in-process OpenID Connect provider for the account service's tests (server plan Task 15).

FakeIdP answers the three things a relying party asks of a provider, through an
httpx.MockTransport (no socket, no real host): the discovery document, the JWKS, and the token
endpoint. It signs ID tokens with a throwaway RSA key made when the module is imported. The test
plays the part of the browser: `authorize()` takes the redirect URL the service sent the user to
and returns the callback URL the provider would send them back to, after "signing in" as the
claims the test chose. Options on `authorize()` let a test tamper with what the provider then
returns: a different nonce, a signature from another key, an expired token, a wrong audience.

Every request the provider received is recorded in `requests`, and the client secret it was
given in `secrets_seen`, so a test can prove a step did (or did not) reach the provider.
NO real tenant, client id, secret or host appears here: all names are placeholders.
"""
import base64
import hashlib
import urllib.parse

import httpx
from joserfc import jwt
from joserfc.jwk import RSAKey

KEY = RSAKey.generate_key(2048, parameters={'kid': 'fake-key-1', 'use': 'sig'})
OTHER_KEY = RSAKey.generate_key(2048, parameters={'kid': 'fake-key-1', 'use': 'sig'})
ROTATED_KEY = RSAKey.generate_key(2048, parameters={'kid': 'fake-key-2', 'use': 'sig'})


def _s256(verifier):
    digest = hashlib.sha256(verifier.encode('ascii')).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b'=').decode('ascii')


class FakeIdP:
    def __init__(self, issuer, client_id, client_secret, clock):
        self.issuer = issuer
        self.claimed_issuer = issuer     # what the discovery document says (a test may change it)
        self.client_id = client_id
        self.client_secret = client_secret
        self.clock = clock
        self.origin = urllib.parse.urlsplit(issuer).netloc
        self.requests = []          # (method, path) of everything the provider was asked
        self.secrets_seen = []      # client secrets presented at the token endpoint
        self._codes = {}
        self._issued = 0
        self.signing_key = self.published = KEY
        # Refresh tokens (#29). `scopes_supported` is what the discovery document says (None: the
        # field is absent); a provider with `always_refresh` gives a refresh token without being
        # asked for `offline_access`, as GitLab does. With `rotates` a refresh token works once.
        self.scopes_supported = None
        self.always_refresh = False
        self.rotates = True
        self.people = {}            # sub -> the claims a refreshed token carries NOW
        self.refuses = {}           # sub -> the OAuth error a refresh is answered with
        self.refresh_extra = {}     # claims put into every refreshed ID token (a nonce, ...)
        self.refresh_omits_id_token = False
        self.refresh_tokens = {}    # every live refresh token -> {'sub', 'scope'}
        self.refreshes = []         # the sub of every refresh that was asked for
        # 'connect': no connection; 'lost': the request is processed, its answer never arrives;
        # an integer: the token endpoint answers with this status
        self.trouble = None
        self.on_refresh = None      # called while a refresh is being answered

    # ---- the browser's side ----------------------------------------------------------------

    def rotate(self, new_key=ROTATED_KEY):
        """The provider starts signing with, and publishing, a different key."""
        self.signing_key = self.published = new_key

    def authorize(self, location, claims, nonce=None, key=None, aud=None, iss=None,
                  expires_in=600, state=None, omit=()):
        """The callback URL the provider sends the browser to, given the redirect `location`
        the service answered /login with. `claims` is what the provider vouches for (sub, tid,
        groups, ...); every keyword after it deliberately breaks something (`omit` leaves
        the named claims out of the token)."""
        url = urllib.parse.urlsplit(location)
        assert url.netloc == self.origin, 'the service redirected to the wrong provider'
        query = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
        assert query['response_type'] == 'code'
        assert query['client_id'] == self.client_id
        assert query['code_challenge_method'] == 'S256'
        self._issued += 1
        code = 'code-%d' % self._issued          # never reused, even after a code is spent
        token_claims = {'iss': iss or self.issuer, 'aud': aud or self.client_id,
                        'iat': int(self.clock()), 'exp': int(self.clock()) + expires_in,
                        'nonce': query['nonce'] if nonce is None else nonce, **claims}
        self._codes[code] = {
            'challenge': query['code_challenge'], 'redirect_uri': query['redirect_uri'],
            'claims': {k: v for k, v in token_claims.items() if k not in omit},
            'key': key or self.signing_key, 'scope': query['scope'].split()}
        back = {'code': code, 'state': query['state'] if state is None else state}
        return query['redirect_uri'] + '?' + urllib.parse.urlencode(back)

    # ---- the service's side ----------------------------------------------------------------

    def handle(self, request):
        path = request.url.path
        self.requests.append((request.method, path))
        base = urllib.parse.urlsplit(self.issuer).path.rstrip('/')
        if request.method == 'GET' and path == base + '/.well-known/openid-configuration':
            root = 'https://' + self.origin + base
            document = {
                'issuer': self.claimed_issuer, 'authorization_endpoint': root + '/authorize',
                'token_endpoint': root + '/token', 'jwks_uri': root + '/jwks'}
            if self.scopes_supported is not None:
                document['scopes_supported'] = self.scopes_supported
            return httpx.Response(200, json=document)
        if request.method == 'GET' and path == base + '/jwks':
            return httpx.Response(200, json={'keys': [self.published.as_dict(private=False)]})
        if request.method == 'POST' and path == base + '/token':
            return self._token(request)
        return httpx.Response(404)

    def _token(self, request):
        form = dict(urllib.parse.parse_qsl(request.content.decode('utf-8')))
        self.secrets_seen.append(form.get('client_secret'))
        if self.trouble == 'connect':
            raise httpx.ConnectError('no connection', request=request)
        if isinstance(self.trouble, int):
            return httpx.Response(self.trouble, text='not today')
        if form.get('client_secret') != self.client_secret \
                or form.get('client_id') != self.client_id:
            return httpx.Response(401, json={'error': 'invalid_client'})
        if form.get('grant_type') == 'refresh_token':
            answer = self._refresh(form)
            if self.trouble == 'lost':
                raise httpx.ReadTimeout('no answer', request=request)
            return answer
        grant = self._codes.pop(form.get('code'), None)      # a code works once
        if grant is None or form.get('grant_type') != 'authorization_code' \
                or form.get('redirect_uri') != grant['redirect_uri'] \
                or _s256(form.get('code_verifier', '')) != grant['challenge']:
            return httpx.Response(400, json={'error': 'invalid_grant'})
        token = jwt.encode({'alg': 'RS256', 'kid': grant['key'].kid}, grant['claims'],
                           grant['key'])
        body = {'id_token': token, 'access_token': 'unused', 'token_type': 'Bearer'}
        if self.always_refresh or 'offline_access' in grant['scope']:
            sub = grant['claims'].get('sub')
            self.people.setdefault(sub, {k: v for k, v in grant['claims'].items()
                                         if k not in ('iss', 'aud', 'iat', 'exp', 'nonce')})
            body['refresh_token'] = self._new_refresh_token(sub, grant['scope'])
        return httpx.Response(200, json=body)

    def _new_refresh_token(self, sub, scope):
        self._issued += 1
        token = 'REFRESH-%d-%s' % (self._issued, 'r' * 40)
        self.refresh_tokens[token] = {'sub': sub, 'scope': scope}
        return token

    def _refresh(self, form):
        held = self.refresh_tokens.get(form.get('refresh_token'))
        if held is None:
            return httpx.Response(400, json={'error': 'invalid_grant'})
        sub = held['sub']
        self.refreshes.append(sub)
        if self.on_refresh is not None:
            self.on_refresh()
        if sub in self.refuses:
            return httpx.Response(400, json={'error': self.refuses[sub]})
        if not set(form.get('scope', '').split()) <= set(held['scope']):
            return httpx.Response(400, json={'error': 'invalid_scope'})
        body = {'access_token': 'unused', 'token_type': 'Bearer'}
        if self.rotates:
            del self.refresh_tokens[form['refresh_token']]
            body['refresh_token'] = self._new_refresh_token(sub, held['scope'])
        if not self.refresh_omits_id_token:
            claims = {'iss': self.issuer, 'aud': self.client_id, 'iat': int(self.clock()),
                      'exp': int(self.clock()) + 600, **self.people[sub], **self.refresh_extra}
            body['id_token'] = jwt.encode({'alg': 'RS256', 'kid': self.signing_key.kid}, claims,
                                          self.signing_key)
        return httpx.Response(200, json=body)

    def jwks_requests(self):
        return [r for r in self.requests if r[1].endswith('/jwks')]

    def token_requests(self):
        return [r for r in self.requests if r[1].endswith('/token')]


def http_client(*idps):
    """An httpx.Client whose every request is answered by whichever FakeIdP owns the host."""
    by_host = {idp.origin: idp for idp in idps}

    def route(request):
        idp = by_host.get(request.url.host)
        if idp is None:
            return httpx.Response(502, json={'error': 'no such provider in this test'})
        return idp.handle(request)

    return httpx.Client(transport=httpx.MockTransport(route), follow_redirects=False)
