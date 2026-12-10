# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
tests/accounts_fake_idp.py as a real HTTPS server, for the compose-smoke job (#43): the account
service in its container signs a person in against it, so the whole container path (provider
list, client secret file, trust of a private CA, session cookie, key issue) runs, with no real
identity provider and no real tenant.

    python accounts_fake_idp_server.py --issuer https://fake-idp:8443 --client-id ID \\
        --client-secret-file FILE --cert CERT.pem --key KEY.pem \\
        [--port 8443] [--claims '{"sub": "ci-user", "tid": "ci-tenant"}']

The discovery document, the JWKS and the token endpoint are FakeIdP's own. `/authorize` is the one
thing the in-process fake leaves to the test (it plays the browser); here it approves at once:
it redirects back to the service's callback as the person named by --claims, so a client that
follows redirects completes the sign-in. It approves EVERYONE, so it must only ever run in a
throw-away test network (the CI job publishes it on loopback only).

Standard library plus what the account service image already carries (httpx, joserfc).
"""
import argparse
import http.server
import json
import os
import ssl
import sys
import time
import urllib.parse

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import accounts_fake_idp  # noqa: E402


class Handler(http.server.BaseHTTPRequestHandler):
    idp = None
    claims = {}
    protocol_version = 'HTTP/1.1'

    def log_message(self, format, *args):      # noqa: A002 - the stdlib's name
        sys.stderr.write('fake-idp %s\n' % (format % args).split(' HTTP/')[0])

    def _answer(self, status, headers, body):
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        length = int(self.headers.get('Content-Length') or 0)
        body = self.rfile.read(length) if length else b''
        url = 'https://%s%s' % (self.idp.origin, self.path)
        base = urllib.parse.urlsplit(self.idp.issuer).path.rstrip('/')
        if self.command == 'GET' and urllib.parse.urlsplit(self.path).path == base + '/authorize':
            callback = self.idp.authorize(url, dict(self.claims))
            return self._answer(302, {'Location': callback}, b'')
        request = httpx.Request(self.command, url, content=body)
        response = self.idp.handle(request)
        self._answer(response.status_code,
                     {'Content-Type': response.headers.get('content-type', 'text/plain')},
                     response.content)

    do_GET = do_POST = _handle


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--issuer', required=True)
    p.add_argument('--client-id', required=True)
    p.add_argument('--client-secret-file', required=True)
    p.add_argument('--cert', required=True)
    p.add_argument('--key', required=True)
    p.add_argument('--port', type=int, default=8443)
    p.add_argument('--claims', default='{"sub": "ci-user"}')
    args = p.parse_args(argv)
    if not args.issuer.startswith('https://'):
        p.error('--issuer must be https')
    with open(args.client_secret_file, encoding='utf-8') as f:
        secret = f.read().strip()
    Handler.idp = accounts_fake_idp.FakeIdP(args.issuer.rstrip('/'), args.client_id, secret,
                                            time.time)
    Handler.claims = json.loads(args.claims)
    server = http.server.ThreadingHTTPServer(('0.0.0.0', args.port), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(args.cert, args.key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    sys.stderr.write('fake-idp listening for %s on %d\n' % (args.issuer, args.port))
    server.serve_forever()


if __name__ == '__main__':
    main()
