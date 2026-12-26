# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's HTTP application (server plan Task 15; #20, server/DESIGN-accounts.md).

    GET  /                          sign-in links (or on to /keys when signed in)
    GET  /login/{provider}          start the OpenID Connect flow
    GET  /callback/{provider}       finish it: state, token, signature, nonce, gate
    GET  /keys                      your keys (prefixes, never the keys) and your usage
    POST /keys                      issue a key; the page that answers shows it, once
    POST /keys/{id}/revoke          revoke one of YOUR keys
    GET  /keys/{id}/calendar        the end of one of YOUR keys as a calendar file (#342,
                                    accounts/key_calendar.py)
    GET  /admin                     role admin: server usage (summary, chart, ranking), every
                                    key, recent audit events
    POST /admin/keys/{id}/revoke    role admin: revoke anybody's key
    POST /admin/key-policy          role admin: how long new keys may last, and whether they may
                                    have no end (#342, accounts/key_ends.py)
    POST /logout                    forget the session
    GET  /health                    liveness, no data
    GET  /language/{code}           the language switch: remember zh_TW or en in a cookie, back
                                    to one of the pages in SWITCH_PAGES

    The desktop app's browser sign-in (#48, docs/superpowers/specs/2026-12-11-app-sign-in-design.md):
    GET  /app/authorize             the app opens it in the browser: checks the request and keeps
                                    it in the session cookie, then sign-in, then the consent page
    GET  /app/consent               "allow this app on <device> to get a key?" (needs sign-in)
    GET  /app/sign-in               the sign-in choice of a waiting app sign-in, again (where the
                                    language switch of that page leads)
    POST /app/authorize/confirm     Allow: issue a 60-second one-time code and send the browser
                                    back to the app's loopback address with it; Cancel: say so

Every POST carries the session's CSRF token. The session is a signed cookie (accounts/session.py):
Secure, HttpOnly, SameSite=Lax. A key is returned by KeyStore.issue() once, written into the one
response that creates it, and exists nowhere else: not in the session, the database, the audit log
or a log line. Audit rows name key ids and visible prefixes only.

For a provider with `recheck: true` the sign-in gate is asked again on a schedule and the access of
who no longer passes it ends (#29, accounts/recheck.py). The cookie carries the owner's
`generation` number, so ending somebody's sessions is adding one to it in the database.

A page never echoes a claim, a query parameter or an error body from the provider.

The pages are in zh_TW or English (#39, accounts/i18n.py): the cookie of the language switch, else
Accept-Language, else English. The app's JSON endpoints, the log and the audit log stay English.
"""
import contextlib
import hmac
import html
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import string
import threading
import time
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from accounts import app_codes as app_codes_mod
from accounts import chart as chart_mod
from accounts import config as config_mod
from accounts import i18n
from accounts import issuers as issuers_mod
from accounts import key_calendar
from accounts import key_ends
from accounts import oidc as oidc_mod
from accounts import recheck as recheck_mod
from accounts import session as session_mod
from accounts.admins import Admins
from accounts.i18n import N_, _, ngettext
from gateway import accounting as accounting_mod
from gateway import keys as keys_mod
from gateway import publicurl as publicurl_mod

KeyConfigError = keys_mod.KeyConfigError

log = logging.getLogger('whispernib.accounts')

# The `__Host-` prefix makes the browser accept the cookie only when it is Secure, has Path=/ and
# no Domain attribute, so a sibling subdomain cannot plant or overwrite it. Secure stays on for a
# loopback http public_url too: see _public_url_allowed().
SESSION_COOKIE = '__Host-wn_session'
# The language switch's cookie: one of i18n.LANGUAGES, not signed (anything else is ignored), not
# part of the session and not needed to sign in.
LANG_COOKIE = '__Host-wn_lang'
LANG_COOKIE_AGE_S = 365 * 86400
# The time zone a person last chose for the end of a key: one of key_ends.zones(), like the language
# not signed (anything else is ignored). It says how dates are shown and what the form starts with;
# the end of a key follows the zone in the form that makes it, never this cookie.
ZONE_COOKIE = '__Host-wn_zone'
# Where the switch may lead back to: it takes a NAME from this table, never an address.
SWITCH_PAGES = {'home': '/', 'keys': '/keys', 'admin': '/admin', 'consent': '/app/consent',
                'app': '/app/sign-in'}
LOGIN_TTL_S = 600
MAX_NAME = 100
DEFAULT_END_DAYS = 90           # the choice the form starts with, or the limit when it is shorter
AUDIT_ROWS_SHOWN = 50           # the admin page's recent events
KEYS_SHOWN = 200                # the most keys either page lists (newest first)
RANK_SHOWN = 50                 # the most users the admin page's usage ranking lists
CHART_DAYS = 30                 # the daily chart, and the ranking and model tables' window
PERIODS = ((N_('Today'), 1), (N_('Last 7 days'), 7), (N_('Last 30 days'), 30))
# The usage tables' columns, (heading, right-aligned): the heading is also the label of each cell
# when the table is stacked on a narrow screen (static/app/app.css).
SUMMARY_COLUMNS = (
    (N_('Period'), False), (N_('Requests'), True), (N_('Succeeded'), True),
    (N_('Refused (401/403)'), True), (N_('Over limit (429)'), True), (N_('Busy (503)'), True),
    (N_('Upstream error'), True), (N_('Invalid'), True), (N_('Audio (s)'), True),
    (N_('Processing (s)'), True), (N_('Queue wait (s)'), True), (N_('Tokens (est.)'), True))
MINE_COLUMNS = (
    (N_('Period'), False), (N_('Requests'), True), (N_('Succeeded'), True), (N_('Failed'), True),
    (N_('Audio (s)'), True), (N_('Processing (s)'), True), (N_('Tokens (est.)'), True))
USER_COLUMNS = (
    ('#', True), (N_('Owner'), False), (N_('Keys used'), True), (N_('Requests'), True),
    (N_('Failed'), True), (N_('Audio (s)'), True), (N_('Processing (s)'), True),
    (N_('Tokens (est.)'), True))
MODEL_COLUMNS = (
    (N_('Model'), False), (N_('Device'), False), (N_('Requests'), True), (N_('Audio (s)'), True),
    (N_('Processing (s)'), True), (N_('Tokens (est.)'), True))
COALESCE_S = 600                # a repeated refused sign-in is audited once per this long
COALESCE_MAX = 4096             # and at most this many are remembered
RATE_WINDOW_S = 60              # the app endpoints' fixed counting window (#48)
TOKEN_PER_MINUTE = 10           # /app/token requests per client address per window
AUTHORIZE_PER_MINUTE = 30       # /app/authorize requests per client address per window
RATE_TABLE_MAX = 4096           # and at most this many (endpoint, address) counters are kept
TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')
_STATUS_TEXT = {
    400: (N_('Sign-in did not complete'),
          N_('Something was wrong with the request. Please start again.')),
    403: (N_('Not allowed'), N_('You are not allowed to do that.')),
    404: (N_('Not found'), N_('There is nothing here.')),
    405: (N_('Not allowed'), N_('That is not how this page is used.')),
    429: (N_('Too many requests'), N_('Please wait a minute and try again.')),
    502: (N_('Identity provider problem'),
          N_('The identity provider did not answer properly. Please try again later.'))}
_UNKNOWN_STATUS = (N_('Error'), N_('Something went wrong.'))
SECURITY_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
    'Strict-Transport-Security': 'max-age=31536000',
    'Content-Security-Policy': "default-src 'none'; style-src 'self'; font-src 'self'; "
                               "img-src 'self'; form-action 'self'; frame-ancestors 'none'; "
                               "base-uri 'none'"}
FOMANTIC_VERSION = '2.9.4'      # the vendored CSS; the link's ?v= changes with it (cache is safe)
SHELL_VERSION = '5'         # static/app/app.css; bump it with every change (cache is immutable)
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')
STATIC_TYPES = {'.css': 'text/css; charset=utf-8', '.woff2': 'font/woff2',
                '.svg': 'image/svg+xml', '.png': 'image/png',
                '.txt': 'text/plain; charset=utf-8', '.md': 'text/markdown; charset=utf-8'}
STATIC_CACHE = 'public, max-age=31536000, immutable'


def static_files(root=STATIC):
    """{'fomantic/fomantic.css': (path, content type)}: every regular file of a known type under
    `root`, found once at start. Only a name in this table is ever served, so there is no path to
    traverse and no directory to list."""
    found = {}
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            kind = STATIC_TYPES.get(os.path.splitext(name)[1])
            if kind and os.path.isfile(path) and not os.path.islink(path):
                found[os.path.relpath(path, root).replace(os.sep, '/')] = (path, kind)
    return found


class _RuleChanged(Exception):
    """The rule for new keys no longer allows what was asked for, found while writing."""


class Raw(str):
    """Markup that is already safe: the output of render(). Everything else is escaped."""


_templates = {}                                   # (template, language) -> string.Template
MARKER = re.compile(r'\{\{(.+?)\}\}', re.S)       # {{English text}} in a template


def message_id(text):
    """A template marker's text as the catalogue's msgid: one line, single spaces."""
    return ' '.join(text.split())


def render(template, /, **values):
    """Fill templates/<template> with `values`, HTML-escaping every value that is not Raw. The
    {{marked}} texts are translated into the current language and escaped like any value; their
    $placeholders are filled with the values."""
    key = (template, i18n.language())
    if key not in _templates:
        with open(os.path.join(TEMPLATES, template), encoding='utf-8') as f:
            source = f.read()
        _templates[key] = string.Template(MARKER.sub(
            lambda m: html.escape(_(message_id(m.group(1))), quote=True), source))
    return Raw(_templates[key].substitute(
        {k: v if isinstance(v, Raw) else html.escape(str(v), quote=True)
         for k, v in values.items()}))


def _tag(name, text):
    """<name>text</name>, the text escaped: for a value inside a translated sentence."""
    return Raw('<%s>%s</%s>' % (name, html.escape(str(text), quote=True), name))


REVOKE_BUTTON = 'ui compact negative button'
_STATUS_COLOUR = {'active': 'green', 'suspended': 'orange', 'revoked': 'red', 'expired': 'grey'}
_STATUS_WORD = {'active': N_('active'), 'suspended': N_('suspended'), 'revoked': N_('revoked'),
                'expired': N_('expired')}
REVOCABLE = ('active', 'suspended')


def _status_label(status):
    """A key's status as a Fomantic label (the colour comes from a fixed table, never input)."""
    word = _STATUS_WORD.get(status)
    return render('status_label.html', colour=_STATUS_COLOUR.get(status, 'grey'),
                  status=_(word) if word else status)


def _seconds(value):
    return i18n.number(value, 1)


def _count(value):
    return i18n.number(value)


def _heading(text):
    return _(text) if text != '#' else text


def _head(columns):
    """The header cells of a usage table."""
    return Raw(''.join('<th%s>%s</th>' % (' class="right aligned"' if right else '',
                                          html.escape(_heading(text)))
                       for text, right in columns))


def _row(columns, values):
    """A usage table's row, one cell per column, each labelled with its heading (what the
    stacked form on a narrow screen shows). Everything is escaped."""
    return '<tr>%s</tr>' % ''.join(
        '<td%s data-label="%s">%s</td>' % (' class="right aligned"' if right else '',
                                           html.escape(_heading(text), quote=True),
                                           html.escape(str(value)))
        for (text, right), value in zip(columns, values, strict=True))


def _label_or_none(text):
    return text or _('(none)')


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


# The rule for public_url (https, or http for a loopback host only) is shared with the gateway:
# gateway/publicurl.py. The session cookie stays Secure for a loopback http address too: modern
# browsers treat http://localhost as a secure context and accept Secure and __Host- cookies
# there, so no code path drops Secure.
_public_url_allowed = publicurl_mod.public_url_allowed

# ---- the app's browser sign-in: what a request may say ---------------------------------------

# RFC 8252 section 7.3: the app listens on a loopback address it picks a port for, so the port
# may be anything, and the rest must match exactly. 127.0.0.1 and [::1] only, never `localhost`
# (a name can be made to resolve elsewhere), a fixed path, no query, no fragment, no user info.
_LOOPBACK_CALLBACK = re.compile(r'http://(?:127\.0\.0\.1|\[::1\]):([1-9][0-9]{3,4})/callback')
_CHALLENGE = re.compile(r'[A-Za-z0-9_-]{43}')       # an S256 challenge: 32 bytes, base64url
_STATE = re.compile(r'[\x21-\x7e]{16,128}')         # printable ASCII, no space
DEFAULT_DEVICE = N_('unknown device')
KEY_NAME_PREFIX = 'WhisperNib – '              # "WhisperNib – <device>"


def loopback_redirect_ok(uri):
    """True only for `http://127.0.0.1:<port>/callback` or `http://[::1]:<port>/callback` with a
    port from 1024 to 65535 written without a sign or leading zeros, and nothing else."""
    if not isinstance(uri, str):
        return False
    match = _LOOPBACK_CALLBACK.fullmatch(uri)
    return match is not None and 1024 <= int(match.group(1)) <= 65535


def _device_name(text):
    """The device name as it will be kept (stripped), or None when it is not printable or is
    longer than a key name may be. May be empty: the caller decides what that means."""
    text = text.strip()
    return text if len(text) <= MAX_NAME and text.isprintable() else None


PROXY_RESOLVE_TTL_S = 30        # how long the answer for a proxy's host name is kept
_PROXY_NAME = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?')


def _norm(text):
    """The canonical text of an IP address (an IPv4-mapped IPv6 one as IPv4), or None."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    return str(getattr(ip, 'ipv4_mapped', None) or ip)


def _resolve(name):
    return {info[4][0] for info in socket.getaddrinfo(name, None)}


def _proxy_entries(text):
    """(addresses, names) from the trusted_proxies setting; KeyConfigError for anything else
    (a wildcard, a network, a URL)."""
    addresses, names = set(), []
    for entry in (item.strip() for item in text.split(',')):
        if not entry:
            continue
        if _norm(entry) is not None:
            addresses.add(_norm(entry))
        elif _PROXY_NAME.fullmatch(entry) and not re.fullmatch(r'[0-9.]+', entry):
            names.append(entry)
        else:
            raise KeyConfigError('refusing to start: trusted_proxies takes IP addresses and host '
                                 'names separated by commas (no wildcard, no network)')
    return addresses, names


def _lifetime_text(days):
    return ngettext('{days} day', '{days} days', days).format(days=i18n.number(days))


def create_app(settings, http_client=None, clock=None, providers=None, resolver=None,
               background=True):
    """The account service. `http_client` (an httpx.Client), `clock` and `resolver` (host name
    -> set of IP address texts, replacing a DNS lookup) are for the tests; `providers` replaces
    the provider file. `background=False` leaves the re-check thread out: a test calls
    `app.state.rechecks.tick()` itself."""
    clock = clock or time.time
    parts = urlsplit(settings.public_url)
    if not _public_url_allowed(parts):
        raise KeyConfigError('refusing to start: public_url must be an https address without '
                             'a path (http only for a loopback host: localhost, 127.0.0.1 or '
                             '[::1]), for example https://accounts.<your-domain>')
    public = '%s://%s' % (parts.scheme, parts.netloc)
    if settings.app_key_days < 1:
        raise KeyConfigError('refusing to start: app_key_days must be at least 1')
    if settings.max_key_days is not None and settings.max_key_days < 0:
        raise KeyConfigError('refusing to start: max_key_days must be 0 (no limit) or more')
    proxy_addresses, proxy_names = _proxy_entries(settings.trusted_proxies)
    resolver = resolver or _resolve
    providers =providers if providers is not None else \
        config_mod.load_providers(settings.providers_file)
    signer = _signer(settings)
    store = keys_mod.KeyStore(settings.key_db, clock=clock)
    # before anything acts on an owner: the re-check would take stored tokens to the new address
    issuers_mod.check(store.path, providers, record=False)
    ledger = accounting_mod.Accounting.from_settings(settings, clock=clock)
    admins = Admins(settings.key_db, clock=clock)
    policies = key_ends.PolicyStore(settings.key_db)
    codes = app_codes_mod.AppCodes(settings.key_db, clock=clock)
    client = oidc_mod.OidcClient(http_client, clock=clock)
    session_s = int(settings.session_hours * 3600)
    static = static_files()

    def callback_uri(provider):
        return '%s/callback/%s' % (public, provider.id)

    rechecks = recheck_mod.Rechecks(settings, providers, client, store, ledger, _label,
                                    callback_uri, clock=clock)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if background:
            rechecks.start()
        yield
        rechecks.stop()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.rechecks = rechecks         # for the tests

    # ---- plumbing --------------------------------------------------------------------------

    def audit(actor, action, target, **detail):
        """Write an audit row. A failure is logged by exception type and never fails the
        request: the key or the sign-in it records has already happened, and an error page
        over a live key the user cannot see would be worse than a gap in the log."""
        try:
            ledger.audit(actor, action, target, **detail)
        except Exception as err:      # noqa: BLE001 - sqlite3.Error, OSError, ValueError, ...
            log.error('audit write failed (%s): action=%s', type(err).__name__, action)

    recent = {}                       # what was audited lately: (kind, provider, subject) -> time
    recent_lock = threading.Lock()

    def first_in_window(kind, provider_id, subject=''):
        """True the first time, and again after COALESCE_S. Refused sign-ins repeat by the
        thousand under attack and would fill the audit table; one row per person (or per
        provider, for unverifiable tokens) per window says as much."""
        now = clock()
        with recent_lock:
            if len(recent) >= COALESCE_MAX:
                for old in [k for k, t in recent.items() if now - t >= COALESCE_S]:
                    del recent[old]
                if len(recent) >= COALESCE_MAX:
                    recent.clear()
            last = recent.get((kind, provider_id, subject))
            if last is not None and now - last < COALESCE_S:
                return False
            recent[(kind, provider_id, subject)] = now
            return True

    @app.middleware('http')
    async def security_headers(request, call_next):
        token = i18n.activate(i18n.choose(request.cookies.get(LANG_COOKIE),
                                          request.headers.get('accept-language')))
        try:
            response = await call_next(request)
            if response.headers.get('content-type', '').startswith('text/html'):
                response.headers['Content-Language'] = i18n.HTML_LANG[i18n.language()]
                response.headers['Vary'] = 'Accept-Language, Cookie'
        finally:
            i18n.reset(token)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    def _menu_item(href, icon, label, active):
        return render('nav_item.html', classes='active item' if active else 'item', href=href,
                      icon=icon, label=label,
                      current=Raw(' aria-current="page"' if active else ''))

    def _language_items(here):
        """The switch: one menu item for each language that is not the current one."""
        return [render('language_item.html', code=code, page=here, lang=i18n.HTML_LANG[code],
                       label=i18n.NAMES[code])
                for code in i18n.LANGUAGES if code != i18n.language()]

    def page(title, body, session=None, status=200, active=None, here='home', switch=True):
        """`active` names the menu item of this page ('keys' or 'admin'); a message has none.
        `here` (a name in SWITCH_PAGES) is where the language switch leads back to; `switch=False`
        leaves it out of a page that cannot be shown a second time."""
        user = _user_of(session or {})
        language = _language_items(here) if switch else []
        if user is not None:
            items = [_menu_item('/keys', 'key', _('Keys'), active == 'keys')]
            if admins.is_admin(*user):
                items.append(_menu_item('/admin', 'admin', _('Admin'), active == 'admin'))
            items += language + [_logout_form(session)]
        else:
            # signed out: the menu offers only the ways to sign in, and the language
            items = [_menu_item('/login/' + pid, 'sign-in',
                                _('Sign in with {provider}').format(provider=pid), False)
                     for pid in providers] + language
        response = HTMLResponse(render('base.html', title=title, body=body,
                                       lang=i18n.HTML_LANG[i18n.language()],
                                       nav=Raw(''.join(items)), fomantic=FOMANTIC_VERSION,
                                       shell=SHELL_VERSION), status_code=status)
        return response

    def message(status, session=None):
        heading, text = (_(part) for part in _STATUS_TEXT.get(status, _UNKNOWN_STATUS))
        return page(heading, render('message.html', heading=heading, message=text), session,
                    status)

    def _logout_form(session):
        return render('sign_out.html', csrf=session['csrf'])

    def load_session(request):
        data = signer.loads(request.cookies.get(SESSION_COOKIE))
        if data is None or not isinstance(data.get('exp'), (int, float)) \
                or data['exp'] <= clock():
            return {}
        user = _user_of(data)
        if user is not None:
            generation, valid_until = store.owner_access(user)
            if data['user'].get('g', 0) != generation \
                    or (valid_until is not None and valid_until <= clock()):
                del data['user']          # signed out by the server; a sign-in under way goes on
        return data

    def send(response, session):
        """Attach `session` to the response as the cookie."""
        response.set_cookie(SESSION_COOKIE, signer.dumps(session),
                            max_age=max(1, int(session['exp'] - clock())),
                            httponly=True, secure=True, samesite='lax', path='/')
        return response

    def session_for_sign_in(request, keep_user=False):
        """The browser's session with LOGIN_TTL_S of room for the sign-in that begins now. An older
        one may end sooner: its cookie would be gone before the person is back from the provider. It
        is not prolonged for somebody who is signed in: `user` is left out (they are signing in again
        anyway), or with `keep_user` the session stays as it is."""
        session, until = load_session(request) or {'exp': 0}, clock() + LOGIN_TTL_S
        if session['exp'] < until and not (keep_user and _user_of(session)):
            session = {**{k: session[k] for k in ('login', 'app') if k in session}, 'exp': until}
        return session

    def _user_of(session):
        user = session.get('user')
        if isinstance(user, dict) and isinstance(user.get('p'), str) \
                and isinstance(user.get('s'), str) and user['p'] in providers:
            return user['p'], user['s']
        return None

    def app_txn(session):
        """The app's sign-in this session is carrying (session['app']), or None when there is
        none, it is older than LOGIN_TTL_S or it is not what /app/authorize stores."""
        txn = session.get('app')
        if isinstance(txn, dict) and isinstance(txn.get('exp'), (int, float)) \
                and txn['exp'] > clock() \
                and all(isinstance(txn.get(k), str)
                        for k in ('id', 'redirect_uri', 'state', 'challenge', 'device')) \
                and loopback_redirect_ok(txn['redirect_uri']):
            return txn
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

    def still_admin(session, user):
        """need_admin() again, for inside the transaction that writes: the role and the access of
        the session may have ended since the request was let in."""
        def check(db):
            if not admins.is_admin_in(db, *user) or not keys_mod.access_holds(
                    db, user, session['user'].get('g', 0), clock()):
                raise HTTPException(status_code=403)
        return check

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        if exc.status_code == 303:
            return RedirectResponse(exc.headers['Location'], status_code=303)
        return message(exc.status_code if exc.status_code in _STATUS_TEXT else 400)

    # ---- sign-in ---------------------------------------------------------------------------

    @app.get('/health')
    def health():
        return {'status': 'ok'}

    @app.get('/static/{name:path}')
    def static_file(name: str):
        entry = static.get(name)
        if entry is None:
            raise HTTPException(status_code=404)
        return FileResponse(entry[0], media_type=entry[1],
                            headers={'Cache-Control': STATIC_CACHE})

    def provider_links():
        return Raw(''.join(
            '<p><a class="ui primary button" href="/login/%s">%s</a></p>\n'
            % (html.escape(pid, quote=True),
               html.escape(_('Sign in with {provider}').format(provider=pid)))
            for pid in providers))

    @app.get('/language/{code}')
    def set_language(code: str, request: Request):
        """Remember a language and go back to a page of SWITCH_PAGES (anything else: the
        start). Only a listed code is ever written into the cookie."""
        if code not in i18n.LANGUAGES:
            raise HTTPException(status_code=404)
        response = RedirectResponse(SWITCH_PAGES.get(request.query_params.get('page'), '/'),
                                    status_code=303)
        response.set_cookie(LANG_COOKIE, code, max_age=LANG_COOKIE_AGE_S, httponly=True,
                            secure=True, samesite='lax', path='/')
        return response

    @app.get('/')
    def landing(request: Request):
        session = load_session(request)
        if _user_of(session) is not None:
            return RedirectResponse('/keys', status_code=303)
        return page(_('Sign in'), render('landing.html', providers=provider_links()))

    @app.get('/login/{provider_id}')
    def login(provider_id: str, request: Request):
        provider = providers.get(provider_id)
        if provider is None:
            raise HTTPException(status_code=404)
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        try:
            url = client.authorization_url(
                provider, callback_uri(provider), state, nonce,
                oidc_mod.pkce_challenge(verifier))
        except oidc_mod.OidcError as err:
            log.warning('login provider=%s failed: %s', provider.id, err.code)
            raise HTTPException(status_code=502)
        session = session_for_sign_in(request)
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
        # before the provider is asked: see Rechecks.signed_in
        seen = store.generations(provider.id)
        try:
            tokens = client.exchange(provider, callback_uri(provider), code, txn['verifier'])
            claims = client.verify(provider, tokens.id_token, txn['nonce'])
        except oidc_mod.OidcError as err:
            log.warning('callback provider=%s failed: %s', provider.id, err.code)
            if err.code == 'invalid_token':
                if first_in_window('invalid_token', provider.id):
                    audit('unknown', 'sign_in', provider.id, result='invalid_token')
                return refuse(400)
            return refuse(502)
        actor = _label(provider.id, claims['sub'])
        if not provider.admits(claims):
            if first_in_window('denied', provider.id, claims['sub']):
                audit(actor, 'sign_in', provider.id, result='denied')
            log.info('sign-in provider=%s result=denied', provider.id)
            rechecks.sign_in_refused((provider.id, claims['sub']), claims)
            return refuse(403)
        audit(actor, 'sign_in', provider.id, result='ok')
        log.info('sign-in provider=%s result=ok', provider.id)
        expires = clock() + session_s
        try:
            generation = rechecks.signed_in((provider.id, claims['sub']), tokens.refresh_token,
                                            txn['nonce'], expires, seen.get(claims['sub'], 0))
        except keys_mod.OwnerChangedError:      # their access ended while this request ran
            log.info('sign-in provider=%s result=access_ended', provider.id)
            return send(RedirectResponse('/', status_code=303), session)
        fresh = {'user': {'p': provider.id, 's': claims['sub'], 'g': generation},
                 'csrf': secrets.token_urlsafe(32), 'exp': expires}
        pending = app_txn(session)      # the app's sign-in is waiting for this person: on to consent
        if pending is not None:
            fresh['app'] = pending
            return send(RedirectResponse('/app/consent', status_code=303), fresh)
        return send(RedirectResponse('/keys', status_code=303), fresh)

    @app.post('/logout')
    def logout(request: Request, csrf: str = Form('')):
        session, user = need_user(request)
        need_csrf(session, csrf)
        if rechecks.covers(user[0]):      # there is state to end; elsewhere only the cookie goes
            rechecks.end_sessions(user)
        response = RedirectResponse('/', status_code=303)
        response.delete_cookie(SESSION_COOKIE, path='/', secure=True, httponly=True,
                               samesite='lax')
        return response

    # ---- the app's browser sign-in ---------------------------------------------------------

    rate_table = {}                   # (endpoint, client address) -> [window start, requests]
    rate_lock = threading.Lock()
    app.state.rate_table = rate_table     # tests watch its size; nothing else reads it

    proxy_known = {}                  # host name -> (addresses, when they were looked up)
    proxy_lock = threading.Lock()

    def trusted_proxies():
        """The addresses of the configured proxies: the literals, and each host name's addresses
        as of the last lookup, repeated after PROXY_RESOLVE_TTL_S. A lookup that fails keeps what
        the last good one said (and nothing at all before there was one): never everyone."""
        now = clock()
        trusted = set(proxy_addresses)
        with proxy_lock:
            for name in proxy_names:
                found, when = proxy_known.get(name, (set(), None))
                if when is None or now - when >= PROXY_RESOLVE_TTL_S:
                    try:
                        found = {a for a in map(_norm, resolver(name)) if a}
                    except OSError:
                        log.warning('trusted proxy %s: lookup failed', name)
                    proxy_known[name] = (found, now)
                trusted |= found
        return trusted

    def client_address(request):
        """The address a request is counted under: its peer, unless the peer is a trusted proxy,
        and then the rightmost X-Forwarded-For entry that is not itself a proxy (what the
        proxy appended is the last thing in the header; what a client sent comes before it). A
        malformed entry makes the whole header worthless."""
        peer = request.client.host if request.client else ''
        if not (proxy_addresses or proxy_names):
            return peer
        trusted = trusted_proxies()
        if _norm(peer) not in trusted:
            return peer
        header = ','.join(request.headers.getlist('x-forwarded-for'))
        for entry in reversed(header.split(',')):
            address = _norm(entry.strip())
            if address is None:
                return peer
            if address not in trusted:
                return address
        return peer

    def over_limit(kind, request, limit):
        """Count one request of `kind` from this client address in a fixed window of
        RATE_WINDOW_S seconds and say whether it is past `limit`. In memory, like
        first_in_window: per process, gone on restart. The table is bounded: when it is full the
        windows that ended go first, then the oldest entries, so a flood of addresses cannot
        grow it and cannot reset the count of the address that just arrived."""
        key = (kind, client_address(request))
        now = clock()
        with rate_lock:
            entry = rate_table.get(key)
            if entry is not None and now - entry[0] >= RATE_WINDOW_S:
                del rate_table[key]
                entry = None
            if entry is None:
                if len(rate_table) >= RATE_TABLE_MAX:
                    for old in [k for k, e in rate_table.items() if now - e[0] >= RATE_WINDOW_S]:
                        del rate_table[old]
                    while len(rate_table) >= RATE_TABLE_MAX:
                        del rate_table[next(iter(rate_table))]
                entry = rate_table[key] = [now, 0]
            entry[1] += 1
            return entry[1] > limit

    @app.get('/app/authorize')
    def app_authorize(request: Request):
        """Start: check what the app asked for, keep it in the session cookie (never in a URL),
        then either the consent page (already signed in) or the choice of identity provider."""
        if over_limit('authorize', request, AUTHORIZE_PER_MINUTE):
            response = message(429)
            response.headers['Retry-After'] = str(RATE_WINDOW_S)
            return response
        query = request.query_params

        def one(name):
            values = query.getlist(name)
            return values[0] if len(values) == 1 else None      # missing or repeated: refused

        redirect_uri, challenge, state = one('redirect_uri'), one('code_challenge'), one('state')
        device = query.getlist('device_name')
        if len(device) > 1:
            raise HTTPException(status_code=400)
        device = _device_name(device[0]) if device else ''
        if not loopback_redirect_ok(redirect_uri) or one('code_challenge_method') != 'S256' \
                or challenge is None or not _CHALLENGE.fullmatch(challenge) \
                or state is None or not _STATE.fullmatch(state) or device is None:
            raise HTTPException(status_code=400)
        session = session_for_sign_in(request, keep_user=True)
        # A new request replaces a pending one (a retry from the app must work), but never
        # silently: it gets a new id, which the consent form carries and /app/authorize/confirm
        # insists on, so a page that showed the OLD request cannot approve this one, and the
        # page for this one says it replaced another.
        session['app'] = {'id': secrets.token_urlsafe(16), 'redirect_uri': redirect_uri,
                          'state': state, 'challenge': challenge,
                          'device': device or DEFAULT_DEVICE, 'exp': clock() + LOGIN_TTL_S,
                          'replaced': app_txn(session) is not None}
        if _user_of(session) is not None:
            return send(RedirectResponse('/app/consent', status_code=303), session)
        return send(app_sign_in_page(session['app']), session)

    def _shown_device(device):
        """The device name as a page shows it: the stand-in for none in the page's language."""
        return _(DEFAULT_DEVICE) if device == DEFAULT_DEVICE else device

    def app_sign_in_page(txn):
        body = render('app_sign_in.html', device=_tag('strong', _shown_device(txn['device'])),
                      providers=provider_links())
        return page(_('Sign in'), body, here='app')

    @app.get('/app/sign-in')
    def app_sign_in(request: Request):
        session = load_session(request)
        txn = app_txn(session)
        if _user_of(session) is not None:
            return RedirectResponse('/app/consent' if txn else '/keys', status_code=303)
        if txn is None:
            return RedirectResponse('/', status_code=303)
        return app_sign_in_page(txn)

    def consent_page(session, user, txn, notice=Raw(''), status=200):
        origin = txn['redirect_uri'][:-len('/callback')]
        if txn.get('replaced') is True:
            notice = Raw('<div class="ui warning message"><p>%s</p></div>' % html.escape(_(
                'This request replaced an earlier request from the WhisperNib app that was still '
                'waiting. Check the device name and address below.')) + notice)
        device = _shown_device(txn['device'])
        body = render('app_consent.html', device=_tag('strong', device), device_value=device,
                      identity=_tag('code', _label(*user)), notice=notice,
                      origin=_tag('code', origin), csrf=session['csrf'], txn=txn['id'],
                      lifetime=_lifetime_text(config_mod.app_key_lifetime_days(settings)))
        response = page(_('Connect the WhisperNib app'), body, session, status, here='consent')
        # The browser checks `form-action` against the redirect a form POST is answered with
        # (Chromium does), and the answer is a redirect to the app's loopback address: allow
        # exactly that origin on this page, and nothing else changes.
        response.headers['Content-Security-Policy'] = SECURITY_HEADERS[
            'Content-Security-Policy'].replace("form-action 'self';",
                                               "form-action 'self' %s;" % origin)
        return response

    @app.get('/app/consent')
    def app_consent(request: Request):
        session, user = need_user(request)
        txn = app_txn(session)
        if txn is None:
            return message(400, session)
        return consent_page(session, user, txn)

    def app_redirect(txn, **params):
        """Back to the app's loopback address, `state` always with it."""
        return RedirectResponse('%s?%s' % (txn['redirect_uri'],
                                           urlencode({**params, 'state': txn['state']})),
                                status_code=303)

    @app.post('/app/authorize/confirm')
    def app_confirm(request: Request, csrf: str = Form(''), txn: str = Form(''),
                    decision: str = Form(''), device_name: str | None = Form(None)):
        session, user = need_user(request)
        need_csrf(session, csrf)
        pending = app_txn(session)
        # The decision is about the request the person was SHOWN: its id travels in the form,
        # and the one now in the cookie may be a different one (a second /app/authorize in
        # this browser). Nothing is issued, and nothing is cancelled, on a mismatch.
        if pending is None or not _same(pending['id'], txn) \
                or decision not in ('allow', 'cancel'):
            return message(400, session)
        txn = pending
        if decision == 'cancel':
            session.pop('app')
            return send(app_redirect(txn, error='access_denied'), session)
        device = txn['device'] if device_name is None else _device_name(device_name)
        if not device:
            return consent_page(session, user, txn, error_notice(
                _('Give the key a name of 1 to {max} printable characters.').format(
                    max=MAX_NAME)), 400)
        session.pop('app')                    # the transaction is good for one decision
        try:
            code = codes.issue(user, txn['challenge'], txn['redirect_uri'], device,
                               generation=session['user'].get('g', 0))
        except keys_mod.OwnerChangedError:      # their access ended while this request ran
            raise HTTPException(status_code=303, headers={'Location': '/'})
        port = urlsplit(txn['redirect_uri']).port
        audit(_label(*user), 'app_code_issued', 'app', device=device, port=port)
        log.info('app sign-in code issued')
        return send(app_redirect(txn, code=code), session)

    # The app's own calls (httpx, not a browser): JSON in, JSON out, no cookie, and NO CORS
    # headers on purpose, so a web page can never read an answer that carries a key.

    def json_answer(content, status=200, **headers):
        return JSONResponse(content, status_code=status,
                            headers={'Cache-Control': 'no-store', 'Pragma': 'no-cache', **headers})

    def revoke_after_reuse(key_id):
        """A code presented twice: the key its first redemption made is revoked (RFC 6749
        section 4.1.2), whoever presents the code."""
        record = store.get(key_id)
        if record is None:
            return
        actor = _label(record.owner_provider, record.owner_subject)
        audit(actor, 'app_code_reused', 'key:%d' % record.id, key_id=record.id)
        revoke(actor, record, via='app')

    @app.post('/app/token')
    def app_token(request: Request, grant_type: str = Form(''), code: str = Form(''),
                  code_verifier: str = Form(''), redirect_uri: str = Form('')):
        """Redeem a one-time code for a key. Every refusal is the same status and body: which
        check failed goes to the log by a result word only, never to the caller."""
        if over_limit('token', request, TOKEN_PER_MINUTE):
            log.info('app token result=rate_limited')
            return json_answer({'error': 'rate_limited'}, 429, **{'Retry-After': str(RATE_WINDOW_S)})
        invalid = json_answer({'error': 'invalid_grant'}, 400)
        if grant_type != 'authorization_code':
            log.info('app token result=grant_type')
            return invalid
        result = codes.redeem(code, code_verifier, redirect_uri)
        if isinstance(result, app_codes_mod.Refusal):
            log.info('app token result=%s', result.reason)
            if result.reused_key_id is not None:
                revoke_after_reuse(result.reused_key_id)
            return invalid
        # the owner is judged again now, not as of the consent page: the cap on active keys
        # counts what exists at this moment, and an app key is an ordinary one (never admin)
        days = config_mod.app_key_lifetime_days(settings)
        try:
            key = store.issue(result.owner, (KEY_NAME_PREFIX + result.device_name)[:MAX_NAME],
                              expires=clock() + days * 86400,
                              max_active=settings.max_keys_per_user,
                              # one write: a crash in between left a key that nobody had seen
                              attach=lambda key_id, db: codes.attach_key(result.code_hash, key_id, db))
        except keys_mod.KeyLimitError:
            log.info('app token result=key_limit')
            return invalid
        except keys_mod.OwnerChangedError:
            log.info('app token result=access_ended_or_reused')
            return invalid
        record = store.lookup(key, include_suspended=True)
        if record is None or record.status(clock()) != 'active' \
                or not codes.attach_key(result.code_hash, record.id):
            # the owner's access ended, or the code was presented a second time, right after the
            # key was made. Nobody has seen the key: revoke it, also when the owner is only
            # suspended
            log.info('app token result=access_ended_or_reused')
            if record is not None:
                store.revoke(record.id)
            return invalid
        audit(_label(*result.owner), 'key_issued', 'key:%d' % record.id, name=record.name,
              prefix=record.display_prefix, expires=record.expires, via='app')
        log.info('app token result=ok')
        return json_answer({'key': key, 'key_id': record.id, 'prefix': record.display_prefix,
                            'expires': record.expires})

    @app.post('/app/revoke')
    def app_revoke(request: Request):
        """The app signing out: revoke the key it presents, and only that one."""
        scheme, _, presented = request.headers.get('authorization', '').partition(' ')
        record = store.lookup(presented, include_suspended=True) \
            if scheme.lower() == 'bearer' else None
        if record is None:
            return json_answer({'error': 'invalid_token'}, 401, **{'WWW-Authenticate': 'Bearer'})
        revoke(_label(record.owner_provider, record.owner_subject), record, via='app')
        return Response(status_code=204)

    # ---- self-service keys -----------------------------------------------------------------

    def own_usage(user):
        """A person's own totals over all their keys, revoked ones included: today, 7 and 30
        days. Counts and durations only."""
        ids = store.key_ids(user)
        rows = []
        for label, days in PERIODS:
            t = ledger.usage_for(ledger.first_day(days), ids)
            rows.append(_row(MINE_COLUMNS, [
                _(label), _count(t.requests), _count(t.successes), _count(t.failures),
                _seconds(t.audio_s), _seconds(t.processing_s), _count(t.tokens)]))
        return render('usage_mine.html', head=_head(MINE_COLUMNS), rows=Raw(''.join(rows)))

    def admin_usage():
        """The server-wide summary (today, 7 and 30 days), the daily chart, the users ranked by
        processing time over 30 days, and the models and devices. Counts and durations only."""
        summary = []
        for label, days in PERIODS:
            t = ledger.window(days)
            summary.append(_row(SUMMARY_COLUMNS, [
                _(label), _count(t.requests), _count(t.successes), _count(t.refused),
                _count(t.limited), _count(t.busy), _count(t.upstream), _count(t.invalid),
                _seconds(t.audio_s), _seconds(t.processing_s), _seconds(t.queue_s),
                _count(t.tokens)]))
        first = ledger.first_day(CHART_DAYS)
        by_key = ledger.usage_by_key(first)
        owners = store.owners(by_key)
        people = {}
        for key_id, totals in by_key.items():
            if key_id in owners:          # the usage of a key that is gone has no owner to rank
                keys_used, sums = people.get(owners[key_id], (0, accounting_mod.Totals()))
                people[owners[key_id]] = (keys_used + 1, sums + totals)
        ranked = sorted(people.items(), key=lambda item: (
            -item[1][1].processing_s, -item[1][1].requests, _label(*item[0])))
        users = []
        for rank, (owner, (keys_used, t)) in enumerate(ranked[:RANK_SHOWN], 1):
            users.append(_row(USER_COLUMNS, [
                rank, _label(*owner), _count(keys_used), _count(t.requests), _count(t.failures),
                _seconds(t.audio_s), _seconds(t.processing_s), _count(t.tokens)]))
        note = _('Showing the top {shown} of {total} users.').format(
            shown=RANK_SHOWN, total=_count(len(ranked))) if len(ranked) > RANK_SHOWN else ''
        models = ''.join(_row(MODEL_COLUMNS, [
            _label_or_none(model), _label_or_none(device), _count(t.requests),
            _seconds(t.audio_s), _seconds(t.processing_s), _count(t.tokens)])
            for model, device, t in ledger.by_model_device(first))
        chart = chart_mod.requests_per_day(
            ledger.daily_totals(CHART_DAYS),
            _('Requests per day, last {days} days (UTC)').format(days=CHART_DAYS))
        return render('usage_admin.html', chart_days=CHART_DAYS, summary_head=_head(SUMMARY_COLUMNS),
                      users_head=_head(USER_COLUMNS), models_head=_head(MODEL_COLUMNS),
                      summary=Raw(''.join(summary)), chart=Raw(chart),
                      users=Raw(''.join(users)), users_note=note, models=Raw(models))

    def key_policy():
        """The rule for keys made now: the operator's setting, else the administrators'."""
        return key_ends.configured(settings.max_key_days) or policies.get()

    def options(choices, chosen):
        """The <option>s of a select: [(value, text)], both escaped."""
        return Raw('\n'.join('<option value="%s"%s>%s</option>' % (
            html.escape(str(value), quote=True), ' selected' if value == chosen else '',
            html.escape(text)) for value, text in choices))

    def end_choices(policy):
        """What the form offers for the end of a key, and the only values of it accepted."""
        choices = [(str(days), _('1 year') if days == 365 else _lifetime_text(days))
                   for days in policy.choices()] + [('date', _('On a date'))]
        return choices + [('never', _('Never'))] if policy.allow_never else choices

    def zone_of(request):
        return key_ends.zone_or_default(request.cookies.get(ZONE_COOKIE))

    def has_calendar(record):
        return record.expires is not None and record.expires <= keys_mod.MAX_EXPIRES \
            and record.status(clock()) in REVOCABLE

    def calendar_button(record, style, zone):
        """The link that downloads the end of a key as a calendar file; nothing for a key that has
        no end or works no more. The link names `zone`, the one the page shows its dates in, so the
        file has the page's day also when the browser keeps or sends no zone cookie. `download`
        keeps the page where it is, whatever the answer is: the page may be the one that shows a new
        key."""
        href = '/keys/%d/calendar?%s' % (record.id, urlencode({'zone': zone}))
        return render('calendar_button.html', href=href,
                      style=style) if has_calendar(record) else Raw('')

    def keys_page(session, user, zone, notice=Raw(''), status=200, switch=True, form=None):
        """`form` is what a refused form said (name, end, end_date): it is filled in again. The
        form is `novalidate`: a browser that judges the date field also does so while the field is
        hidden, and then sends nothing and says nothing. The server says what is wrong."""
        form = form or {}
        now = clock()
        rows, in_calendar = [], False
        for record in store.list(owner=user, limit=KEYS_SHOWN, newest_first=True):
            action = calendar_button(record, 'ui compact button', zone)
            in_calendar = in_calendar or bool(action)
            if record.status(now) in REVOCABLE:
                action = Raw(action + render(
                    'post_button.html', action='/keys/%d/revoke' % record.id,
                    csrf=session['csrf'], label=_('Revoke'), style=REVOKE_BUTTON))
            created = key_ends.local(record.created, zone).strftime('%Y-%m-%d %H:%M')
            if record.expires is None:
                expires = _('Never')
            elif record.expires > keys_mod.MAX_EXPIRES:     # an older keyctl took any number
                expires = _('After the year 9999')
            else:
                expires = key_ends.local(record.expires, zone).date().isoformat()
            rows.append(render('key_row.html', name=record.name, prefix=record.display_prefix,
                               created=created, expires=expires,
                               status=_status_label(record.status(now)), action=action))
        deadline = store.sign_in_by(user)
        if deadline is not None:
            notice = Raw(render('sign_in_again.html', provider=user[0],
                                deadline=_when(deadline)) + notice)
        policy = key_policy()
        note = '' if policy.allow_never else \
            _('Keys last at most {days} days.').format(days=policy.max_days)
        if note and i18n.language() == 'en':        # English sentences are spaced, Chinese not
            note = ' ' + note
        today = key_ends.local(now, zone).date()
        ends = end_choices(policy)
        chosen = form.get('end')
        if chosen not in [value for value, _text in ends]:
            chosen = str(min(DEFAULT_END_DAYS, policy.max_days))
        # what the form offers is a help only: parse_end() decides
        body = render('keys.html', identity=_tag('code', _label(*user)), notice=notice,
                      csrf=session['csrf'], rows=Raw(''.join(rows)), usage=own_usage(user),
                      calendar_note=_('After you renew or revoke a key, delete its events from your '
                                      'calendar yourself.') if in_calendar else '',
                      limit_note=note, zone=key_ends.zone_label(zone, now),
                      ends=options(ends, chosen), name=form.get('name', '')[:MAX_NAME],
                      end_date=key_ends.parse_day(form.get('end_date', '')) or '',
                      first_day=today, last_day=today + timedelta(days=policy.max_days),
                      zones=options(key_ends.zone_choices(now), zone))
        return page(_('Your keys'), body, session, status, active='keys', here='keys',
                    switch=switch)

    def error_notice(text):
        return Raw('<div class="ui negative message"><p>%s</p></div>' % html.escape(text))

    def parse_end(end, end_date, zone, policy=None):
        """(expires, problem) of the form's three fields: the time the key ends, or None for a key
        without an end, or a reason. This is where the limit is enforced; nothing the page
        offered is taken for granted. A key without an end is only ever made by asking for it.
        `policy`: the rule to judge by, when the caller has read it already."""
        policy = policy or key_policy()
        if end == 'never':
            return None, None if policy.allow_never else \
                _('This server does not allow keys without an end.')
        if end not in [value for value, _text in end_choices(policy)]:
            return None, _('Choose when the key ends.')
        if zone not in key_ends.zones():
            return None, _('Choose a time zone from the list.')
        now = clock()
        today = key_ends.local(now, zone).date()
        last = today + timedelta(days=policy.max_days)
        if end == 'date':
            day = key_ends.parse_day(end_date.strip())
            if day is None:
                return None, _('Choose the last day of the key.')
        else:
            day = today + timedelta(days=int(end))
        if not today <= day <= last or key_ends.last_second(day, zone) <= now:
            # in today's last second the first day that can still be chosen is tomorrow
            first = today if key_ends.last_second(today, zone) > now else today + timedelta(days=1)
            return None, _('The last day must be from {first} to {last}.').format(first=first,
                                                                                  last=last)
        return key_ends.last_second(day, zone), None

    @app.get('/keys')
    def list_keys(request: Request):
        session, user = need_user(request)
        return keys_page(session, user, zone_of(request))

    @app.post('/keys')
    def issue_key(request: Request, csrf: str = Form(''), name: str = Form(''),
                  end: str = Form(''), end_date: str = Form(''), zone: str = Form('')):
        session, user = need_user(request)
        need_csrf(session, csrf)
        shown = zone if zone in key_ends.zones() else zone_of(request)
        name = name.strip()
        form = {'name': name, 'end': end, 'end_date': end_date}
        if not name or len(name) > MAX_NAME or not name.isprintable():
            return keys_page(session, user, shown, error_notice(
                _('Give the key a name of 1 to {max} characters.').format(max=MAX_NAME)), 400,
                form=form)
        expires, problem = parse_end(end, end_date, zone)
        if problem:
            return keys_page(session, user, shown, error_notice(problem), 400, form=form)

        def day_is_over():      # the chosen day ended while this request ran: say what may be chosen
            return keys_page(session, user, shown,
                             error_notice(parse_end(end, end_date, zone)[1]), 400, form=form)

        def rule_still_allows(db):      # an administrator may have changed it since parse_end()
            rule = key_ends.configured(settings.max_key_days) or policies.read(db)
            problem = parse_end(end, end_date, zone, rule)[1]
            if problem:
                raise _RuleChanged(problem)
        try:      # the count and the insert are one transaction: concurrent posts cannot all pass
            key = store.issue(user, name, expires=expires, max_active=settings.max_keys_per_user,
                              generation=session['user'].get('g', 0), check=rule_still_allows)
        except _RuleChanged as err:
            return keys_page(session, user, shown, error_notice(str(err)), 400, form=form)
        except keys_mod.OwnerChangedError:      # their access ended while this request ran
            raise HTTPException(status_code=303, headers={'Location': '/'})
        except keys_mod.KeyExpiredError:
            return day_is_over()
        except keys_mod.KeyLimitError:
            return keys_page(session, user, shown, error_notice(
                _('You already hold the most active keys allowed ({max}); revoke one first.')
                .format(max=settings.max_keys_per_user)), 400, form=form)
        record = store.lookup(key, include_suspended=True)
        if record is None or record.status(clock()) != 'active':        # ... or just after it
            if record is not None:
                store.revoke(record.id)         # nobody has seen it, so nobody could use it later
            elif expires is not None and expires <= clock():    # lookup() leaves such a key out
                return day_is_over()
            raise HTTPException(status_code=303, headers={'Location': '/'})
        audit(_label(*user), 'key_issued', 'key:%d' % record.id, prefix=record.display_prefix)
        ends = _('It has no end.') if expires is None else _('Its last day is {day}.').format(
            day=key_ends.local(expires, shown).date())
        notice = render('new_key.html', name=name, key=key, ends=ends,
                        calendar=calendar_button(record, 'ui button', shown))
        # no language switch here: following it would lose the key that is shown only now
        response = keys_page(session, user, shown, notice, switch=False)
        response.set_cookie(ZONE_COOKIE, shown, max_age=LANG_COOKIE_AGE_S, httponly=True,
                            secure=True, samesite='lax', path='/')
        return response

    def revoke(actor, record, check=None, **detail):
        if record.revoked is None:      # revoking twice keeps the first time, and one audit row
            store.revoke(record.id, check=check)
            audit(actor, 'key_revoked', 'key:%d' % record.id, prefix=record.display_prefix,
                  **detail)

    def key_by_id(text):
        """The record whose id is `text`, or None (also for anything that is not an id)."""
        if not text.isascii() or not text.isdigit() or len(text) > 18:
            return None
        return store.get(int(text))

    @app.get('/keys/{key_id}/calendar')
    def key_calendar_file(key_id: str, request: Request):
        """The dates are those of the page whose link was followed: it names its time zone. An
        address without a zone of the list counts as the list page does. Only the owner gets the
        file, an administrator does not either: it is for the owner's calendar."""
        session, user = need_user(request)
        record = key_by_id(key_id)
        if record is None or (record.owner_provider, record.owner_subject) != user \
                or not has_calendar(record):
            raise HTTPException(status_code=404)
        asked = request.query_params.get('zone')
        zone, now = asked if asked in key_ends.zones() else zone_of(request), clock()
        last_day = key_ends.local(record.expires, zone).date()
        # the file's name holds the date only: nothing a person typed goes into a header
        return Response(
            key_calendar.key_events(record, last_day, key_ends.local(now, zone).date(), now, public,
                                    key_ends.zone_label(zone, record.expires)),
            headers={'Content-Type': key_calendar.CONTENT_TYPE, 'Content-Disposition':
                     'attachment; filename="whispernib-key-%s.ics"' % last_day.isoformat()})

    @app.post('/keys/{key_id}/revoke')
    def revoke_own_key(key_id: str, request: Request, csrf: str = Form('')):
        session, user = need_user(request)
        need_csrf(session, csrf)
        record = key_by_id(key_id)
        if record is None or (record.owner_provider, record.owner_subject) != user:
            raise HTTPException(status_code=404)    # someone else's key looks like no key
        revoke(_label(*user), record)
        return RedirectResponse('/keys', status_code=303)

    # ---- administration --------------------------------------------------------------------

    def policy_form(session):
        """The form for the end of new keys. When the operator's MAX_KEY_DAYS fixes it, the same
        form shows what is fixed, disabled and without its button."""
        policy = key_policy()
        note = render('key_policy_fixed.html', setting=_tag('code', 'MAX_KEY_DAYS')) \
            if policy.fixed else ''
        button = Raw('' if policy.fixed else '<button class="ui primary button" type="submit">%s'
                     '</button>' % html.escape(_('Save')))
        return render('key_policy.html', csrf=session['csrf'], note=note, button=button,
                      most=key_ends.MAX_DAYS, max_days=policy.max_days,
                      never=options([('no', _('Not allowed')), ('yes', _('Allowed'))],
                                    'yes' if policy.allow_never else 'no'),
                      disabled=Raw(' disabled' if policy.fixed else ''),
                      app_lifetime=_lifetime_text(config_mod.app_key_lifetime_days(settings)))

    @app.post('/admin/key-policy')
    def set_key_policy(request: Request, csrf: str = Form(''), max_days: str = Form(''),
                       allow_never: str = Form('')):
        session, user = need_user(request)
        need_admin(user)
        need_csrf(session, csrf)
        if key_policy().fixed:          # the page offers no button then
            raise HTTPException(status_code=403)
        # no strip(): it takes off control characters that int() refuses; a number field sends none
        days = int(max_days) if re.fullmatch(r'[0-9]{1,4}', max_days) else 0
        if not 1 <= days <= key_ends.MAX_DAYS or allow_never not in ('yes', 'no'):
            return admin_page(session, error_notice(
                _('The longest lifetime must be a whole number of days from 1 to {max}.').format(
                    max=key_ends.MAX_DAYS)), 400)
        new = key_ends.KeyPolicy(days, allow_never == 'yes')
        try:
            old = policies.set(new, user, check=still_admin(session, user))
        except key_ends.NotAdminError:          # removed since need_admin() looked
            raise HTTPException(status_code=403)
        if new != old:
            def said(policy):
                return '%d days%s' % (policy.max_days, ', or no end' if policy.allow_never else '')
            audit(_label(*user), 'limit_changed', 'web_keys', old=said(old), new=said(new))
        return RedirectResponse('/admin', status_code=303)

    @app.get('/admin')
    def admin(request: Request):
        session, user = need_user(request)
        need_admin(user)
        return admin_page(session)

    def admin_page(session, notice=Raw(''), status=200):
        now = clock()
        usage = ledger.usage_totals()
        rows = []
        for record in store.list(limit=KEYS_SHOWN, newest_first=True):
            requests, audio = usage.get(record.id, (0, 0.0))
            action = Raw('')
            if record.status(now) in REVOCABLE:
                action = render('post_button.html',
                                action='/admin/keys/%d/revoke' % record.id,
                                csrf=session['csrf'], label=_('Revoke'), style=REVOKE_BUTTON)
            rows.append(render('admin_row.html', owner=_label(record.owner_provider,
                                                              record.owner_subject),
                               name=record.name, prefix=record.display_prefix,
                               status=_status_label(record.status(now)),
                               requests=_count(requests), audio=_seconds(audio), action=action))
        total = store.count()
        events = ledger.audit_rows(limit=AUDIT_ROWS_SHOWN, newest_first=True)
        trail = ''.join(render('audit_row.html', time=_when(e.ts), actor=e.actor,
                               action=e.action, target=e.target,
                               detail=json.dumps(e.detail, sort_keys=True)) for e in events)
        note = _('Showing the newest {shown} of {total} keys.').format(
            shown=KEYS_SHOWN, total=_count(total)) if total > KEYS_SHOWN else ''
        return page(_('Administration'), render('admin.html', rows=Raw(''.join(rows)),
                                                audit=Raw(trail), keys_note=note,
                                                usage=admin_usage(), notice=notice,
                                                key_policy=policy_form(session)), session,
                    status, active='admin', here='admin')

    @app.post('/admin/keys/{key_id}/revoke')
    def admin_revoke(key_id: str, request: Request, csrf: str = Form('')):
        session, user = need_user(request)
        need_admin(user)
        need_csrf(session, csrf)
        record = key_by_id(key_id)
        if record is None:
            raise HTTPException(status_code=404)
        revoke(_label(*user), record, check=still_admin(session, user))
        return RedirectResponse('/admin', status_code=303)

    issuers_mod.check(store.path, providers, record=True)       # nothing of the start can fail any more
    return app


def uvicorn_config(settings, app):
    """uvicorn's configuration for the service. The access log is OFF: it would record every
    request line, and the callback's query string carries the authorization code and state.
    uvicorn's own X-Forwarded-For handling is OFF too: the service decides whose header it
    believes (settings.trusted_proxies, client_address in create_app), in one place that is
    tested, and a proxy host name is looked up again while uvicorn's list is fixed at start."""
    import uvicorn

    return uvicorn.Config(app, host=settings.host, port=settings.port, log_level='info',
                          access_log=False, proxy_headers=False)


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    settings = config_mod.Settings()
    app = create_app(settings)
    log.info('WhisperNib account service listening on %s:%d', settings.host, settings.port)
    uvicorn.Server(uvicorn_config(settings, app)).run()


if __name__ == '__main__':
    main()
