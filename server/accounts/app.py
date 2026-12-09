# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's HTTP application (server plan Task 15; #20, server/DESIGN-accounts.md).

    GET  /                          sign-in links (or on to /keys when signed in)
    GET  /login/{provider}          start the OpenID Connect flow
    GET  /callback/{provider}       finish it: state, token, signature, nonce, gate
    GET  /keys                      your keys (prefixes, never the keys)
    POST /keys                      issue a key; the page that answers shows it, once
    POST /keys/{id}/revoke          revoke one of YOUR keys
    GET  /admin                     role admin: every key, usage, recent audit events
    POST /admin/keys/{id}/revoke    role admin: revoke anybody's key
    POST /logout                    forget the session
    GET  /health                    liveness, no data

Every POST carries the session's CSRF token. The session is a signed cookie (accounts/session.py):
Secure, HttpOnly, SameSite=Lax. A key is returned by KeyStore.issue() once, written into the one
response that creates it, and exists nowhere else: not in the session, the database, the audit log
or a log line. Audit rows name key ids and visible prefixes only.

A page never echoes a claim, a query parameter or an error body from the provider.
"""
import hmac
import html
import json
import logging
import math
import os
import secrets
import string
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from accounts import config as config_mod
from accounts import oidc as oidc_mod
from accounts import session as session_mod
from accounts.admins import Admins
from gateway import accounting as accounting_mod
from gateway import keys as keys_mod

KeyConfigError = keys_mod.KeyConfigError

log = logging.getLogger('whispernib.accounts')

SESSION_COOKIE = 'wn_session'
LOGIN_TTL_S = 600
MAX_NAME = 100
MAX_EXPIRY_DAYS = 3650
AUDIT_ROWS_SHOWN = 50
TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')
_STATUS_TEXT = {
    400: ('Sign-in did not complete', 'Something was wrong with the request. Please start again.'),
    403: ('Not allowed', 'You are not allowed to do that.'),
    404: ('Not found', 'There is nothing here.'),
    405: ('Not allowed', 'That is not how this page is used.'),
    502: ('Identity provider problem', 'The identity provider did not answer properly. '
                                       'Please try again later.')}
SECURITY_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; "
                               "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"}


class Raw(str):
    """Markup that is already safe: the output of render(). Everything else is escaped."""


_templates = {}


def render(template, /, **values):
    """Fill templates/<template> with `values`, HTML-escaping every value that is not Raw."""
    if template not in _templates:
        with open(os.path.join(TEMPLATES, template), encoding='utf-8') as f:
            _templates[template] = string.Template(f.read())
    return Raw(_templates[template].substitute(
        {k: v if isinstance(v, Raw) else html.escape(str(v), quote=True)
         for k, v in values.items()}))


def _when(epoch):
    return '-' if epoch is None else time.strftime('%Y-%m-%d %H:%M', time.gmtime(epoch))


def _label(provider, subject):
    """How an identity is written in the audit log: `provider:subject`, bounded."""
    return ('%s:%s' % (provider, subject))[:accounting_mod.MAX_TEXT]


def _same(a, b):
    return isinstance(a, str) and isinstance(b, str) \
        and hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8'))


def _signer(settings):
    if settings.session_secret_file is None:
        log.warning('no session_secret_file: sessions use a random secret and end on restart')
        return session_mod.Signer.random()
    try:
        with open(settings.session_secret_file, 'rb') as f:
            return session_mod.Signer(f.read().strip())
    except OSError:
        raise KeyConfigError('refusing to start: cannot read the session secret file')
    except ValueError as err:
        raise KeyConfigError('refusing to start: %s' % err)


def create_app(settings, http_client=None, clock=None, providers=None):
    """The account service. `http_client` (an httpx.Client) and `clock` are for the tests;
    `providers` replaces the provider file."""
    clock = clock or time.time
    parts = urlsplit(settings.public_url)
    if parts.scheme != 'https' or not parts.netloc or parts.path not in ('', '/'):
        raise KeyConfigError('refusing to start: public_url must be an https address without '
                             'a path, for example https://accounts.<your-domain>')
    public = '%s://%s' % (parts.scheme, parts.netloc)
    providers = providers if providers is not None else \
        config_mod.load_providers(settings.providers_file)
    signer = _signer(settings)
    store = keys_mod.KeyStore(settings.key_db, clock=clock)
    ledger = accounting_mod.Accounting.from_settings(settings, clock=clock)
    admins = Admins(settings.key_db, clock=clock)
    client = oidc_mod.OidcClient(http_client, clock=clock)
    session_s = int(settings.session_hours * 3600)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    # ---- plumbing --------------------------------------------------------------------------

    @app.middleware('http')
    async def security_headers(request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    def page(title, body, session=None, status=200):
        nav = Raw('')
        user = _user_of(session or {})
        if user is not None:
            admin = Raw('<a href="/admin">Admin</a>') if admins.is_admin(*user) else Raw('')
            nav = Raw('<a href="/keys">Keys</a>%s%s' % (admin, _logout_form(session)))
        response = HTMLResponse(render('base.html', title=title, body=body, nav=nav),
                                status_code=status)
        return response

    def message(status, session=None):
        heading, text = _STATUS_TEXT.get(status, ('Error', 'Something went wrong.'))
        return page(heading, render('message.html', heading=heading, message=text), session,
                    status)

    def _logout_form(session):
        return render('post_button.html', action='/logout', csrf=session['csrf'],
                      label='Sign out')

    def load_session(request):
        data = signer.loads(request.cookies.get(SESSION_COOKIE))
        if data is None or not isinstance(data.get('exp'), (int, float)) \
                or data['exp'] <= clock():
            return {}
        return data

    def send(response, session):
        """Attach `session` to the response as the cookie."""
        response.set_cookie(SESSION_COOKIE, signer.dumps(session),
                            max_age=max(1, int(session['exp'] - clock())),
                            httponly=True, secure=True, samesite='lax', path='/')
        return response

    def _user_of(session):
        user = session.get('user')
        if isinstance(user, dict) and isinstance(user.get('p'), str) \
                and isinstance(user.get('s'), str) and user['p'] in providers:
            return user['p'], user['s']
        return None

    def need_user(request):
        session = load_session(request)
        user = _user_of(session)
        if user is None:
            raise HTTPException(status_code=303, headers={'Location': '/'})
        return session, user

    def need_csrf(session, token):
        if not _same(session.get('csrf'), token) or not token:
            raise HTTPException(status_code=403)

    def need_admin(user):
        if not admins.is_admin(*user):
            raise HTTPException(status_code=403)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        if exc.status_code == 303:
            return RedirectResponse(exc.headers['Location'], status_code=303)
        return message(exc.status_code if exc.status_code in _STATUS_TEXT else 400)

    # ---- sign-in ---------------------------------------------------------------------------

    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.get('/')
    def landing(request: Request):
        session = load_session(request)
        if _user_of(session) is not None:
            return RedirectResponse('/keys', status_code=303)
        links = Raw(''.join('<li><a href="/login/%s">Sign in with %s</a></li>\n'
                            % (html.escape(pid, quote=True), html.escape(pid))
                            for pid in providers))
        return page('Sign in', render('landing.html', providers=links))

    @app.get('/login/{provider_id}')
    def login(provider_id: str, request: Request):
        provider = providers.get(provider_id)
        if provider is None:
            raise HTTPException(status_code=404)
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        try:
            url = client.authorization_url(
                provider, '%s/callback/%s' % (public, provider.id), state, nonce,
                oidc_mod.pkce_challenge(verifier))
        except oidc_mod.OidcError as err:
            log.warning('login provider=%s failed: %s', provider.id, err.code)
            raise HTTPException(status_code=502)
        session = load_session(request) or {'exp': clock() + LOGIN_TTL_S}
        session['login'] = {'provider': provider.id, 'state': state, 'nonce': nonce,
                            'verifier': verifier, 'exp': clock() + LOGIN_TTL_S}
        return send(RedirectResponse(url, status_code=302), session)

    @app.get('/callback/{provider_id}')
    def callback(provider_id: str, request: Request):
        provider = providers.get(provider_id)
        if provider is None:
            raise HTTPException(status_code=404)
        session = load_session(request)
        txn = session.pop('login', None)      # a login transaction is good for one callback

        def refuse(status):
            response = message(status)
            return send(response, session) if session else response

        if not isinstance(txn, dict) or txn.get('provider') != provider.id \
                or not isinstance(txn.get('exp'), (int, float)) or txn['exp'] <= clock():
            return refuse(400)
        params = request.query_params
        if 'error' in params or not _same(txn.get('state'), params.get('state')):
            return refuse(400)
        code = params.get('code', '')
        if not code:
            return refuse(400)
        redirect_uri = '%s/callback/%s' % (public, provider.id)
        try:
            id_token = client.exchange(provider, redirect_uri, code, txn['verifier'])
            claims = client.verify(provider, id_token, txn['nonce'])
        except oidc_mod.OidcError as err:
            log.warning('callback provider=%s failed: %s', provider.id, err.code)
            if err.code == 'invalid_token':
                ledger.audit('unknown', 'sign_in', provider.id, result='invalid_token')
                return refuse(400)
            return refuse(502)
        actor = _label(provider.id, claims['sub'])
        if not provider.admits(claims):
            ledger.audit(actor, 'sign_in', provider.id, result='denied')
            log.info('sign-in provider=%s result=denied', provider.id)
            return refuse(403)
        ledger.audit(actor, 'sign_in', provider.id, result='ok')
        log.info('sign-in provider=%s result=ok', provider.id)
        fresh = {'user': {'p': provider.id, 's': claims['sub']},
                 'csrf': secrets.token_urlsafe(32), 'exp': clock() + session_s}
        return send(RedirectResponse('/keys', status_code=303), fresh)

    @app.post('/logout')
    def logout(request: Request, csrf: str = Form('')):
        session, _ = need_user(request)
        need_csrf(session, csrf)
        response = RedirectResponse('/', status_code=303)
        response.delete_cookie(SESSION_COOKIE, path='/', secure=True, httponly=True,
                               samesite='lax')
        return response

    # ---- self-service keys -----------------------------------------------------------------

    def keys_page(session, user, notice=Raw(''), status=200):
        now = clock()
        rows = []
        for record in store.list(owner=user):
            action = Raw('')
            if record.status(now) == 'active':
                action = render('post_button.html', action='/keys/%d/revoke' % record.id,
                                csrf=session['csrf'], label='Revoke')
            rows.append(render('key_row.html', name=record.name, prefix=record.display_prefix,
                               created=_when(record.created), expires=_when(record.expires),
                               status=record.status(now), action=action))
        body = render('keys.html', identity=_label(*user), notice=notice, csrf=session['csrf'],
                      rows=Raw(''.join(rows)))
        return page('Your keys', body, session, status)

    def error_notice(text):
        return Raw('<div class="notice error"><p>%s</p></div>' % html.escape(text))

    def parse_expiry(text):
        """(expires, problem): the absolute expiry time or None for never, or a reason."""
        text = text.strip()
        cap = settings.max_key_days
        if not text:
            return (None, None) if not cap else (None, 'This server limits keys to %d days.' % cap)
        try:
            days = float(text)
        except ValueError:
            return None, 'Expiry must be a number of days.'
        limit = min(MAX_EXPIRY_DAYS, cap) if cap else MAX_EXPIRY_DAYS
        if not math.isfinite(days) or days <= 0 or days > limit:
            return None, 'Expiry must be between 0 and %d days.' % limit
        return clock() + days * 86400, None

    @app.get('/keys')
    def list_keys(request: Request):
        session, user = need_user(request)
        return keys_page(session, user)

    @app.post('/keys')
    def issue_key(request: Request, csrf: str = Form(''), name: str = Form(''),
                  expires_days: str = Form('')):
        session, user = need_user(request)
        need_csrf(session, csrf)
        name = name.strip()
        if not name or len(name) > MAX_NAME or not name.isprintable():
            return keys_page(session, user, error_notice(
                'Give the key a name of 1 to %d characters.' % MAX_NAME), 400)
        expires, problem = parse_expiry(expires_days)
        if problem:
            return keys_page(session, user, error_notice(problem), 400)
        now = clock()
        active = [r for r in store.list(owner=user) if r.status(now) == 'active']
        if len(active) >= settings.max_keys_per_user:
            return keys_page(session, user, error_notice(
                'You already have %d active keys; revoke one first.' % len(active)), 400)
        key = store.issue(user, name, expires=expires)
        record = store.lookup(key)
        ledger.audit(_label(*user), 'key_issued', 'key:%d' % record.id,
                     prefix=record.display_prefix)
        notice = render('new_key.html', name=name, key=key)
        return keys_page(session, user, notice)

    def revoke(actor, record):
        if record.revoked is None:      # revoking twice keeps the first time, and one audit row
            store.revoke(record.id)
            ledger.audit(actor, 'key_revoked', 'key:%d' % record.id, prefix=record.display_prefix)

    @app.post('/keys/{key_id}/revoke')
    def revoke_own_key(key_id: str, request: Request, csrf: str = Form('')):
        session, user = need_user(request)
        need_csrf(session, csrf)
        mine = {str(r.id): r for r in store.list(owner=user)}
        if key_id not in mine:             # someone else's key looks exactly like no key
            raise HTTPException(status_code=404)
        revoke(_label(*user), mine[key_id])
        return RedirectResponse('/keys', status_code=303)

    # ---- administration --------------------------------------------------------------------

    @app.get('/admin')
    def admin(request: Request):
        session, user = need_user(request)
        need_admin(user)
        now = clock()
        usage = {}
        for row in ledger.usage_rows():
            total = usage.setdefault(row.key_id, [0, 0.0])
            total[0] += row.requests
            total[1] += row.audio_s
        rows = []
        for record in store.list():
            requests, audio = usage.get(record.id, (0, 0.0))
            action = Raw('')
            if record.status(now) == 'active':
                action = render('post_button.html',
                                action='/admin/keys/%d/revoke' % record.id,
                                csrf=session['csrf'], label='Revoke')
            rows.append(render('admin_row.html', owner=_label(record.owner_provider,
                                                              record.owner_subject),
                               name=record.name, prefix=record.display_prefix,
                               status=record.status(now), requests=requests,
                               audio='%.1f' % audio, action=action))
        events = ledger.audit_rows()[-AUDIT_ROWS_SHOWN:][::-1]
        audit = ''.join(render('audit_row.html', time=_when(e.ts), actor=e.actor,
                               action=e.action, target=e.target,
                               detail=json.dumps(e.detail, sort_keys=True)) for e in events)
        return page('Administration', render('admin.html', rows=Raw(''.join(rows)),
                                             audit=Raw(audit)), session)

    @app.post('/admin/keys/{key_id}/revoke')
    def admin_revoke(key_id: str, request: Request, csrf: str = Form('')):
        session, user = need_user(request)
        need_admin(user)
        need_csrf(session, csrf)
        everything = {str(r.id): r for r in store.list()}
        if key_id not in everything:
            raise HTTPException(status_code=404)
        revoke(_label(*user), everything[key_id])
        return RedirectResponse('/admin', status_code=303)

    return app


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    settings = config_mod.Settings()
    app = create_app(settings)
    log.info('WhisperNib account service listening on %s:%d', settings.host, settings.port)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level='info')


if __name__ == '__main__':
    main()
