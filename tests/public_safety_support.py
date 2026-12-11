# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Allow-list checks that keep a PUBLIC repository's deployment files free of anything internal
(shared by tests/test_compose_static.py and tests/test_images_static.py).

It is an allow-list on purpose. A deny-list of internal names would have to spell those names
out, which publishes them in the very repository it guards, so nothing in this file, or in a test
that uses it, names an internal host, registry, domain or address. What a file MAY name is listed
here; everything else is a problem:

  - an image registry: only the public ones below (or none);
  - a bind-mount or secret source: a named volume or a relative path;
  - an IP literal: nothing private, link-local or reserved (checked with `ipaddress`, not a
    pattern); loopback and the unspecified address name this host and are fine;
  - a URL host: the short list below or a reserved documentation name (example.*);
  - a home directory: only the container users'.

Every function returns a list of human-readable problems, empty when the text is fine. The
callers' own sample inputs use example.* names, and build any private address at run time.
"""
import ipaddress
import re

# mcr.microsoft.com: Microsoft's public registry, home of the Aspire Dashboard image (#44)
ALLOWED_REGISTRIES = frozenset({'ghcr.io', 'docker.io', 'quay.io', 'mcr.microsoft.com'})
ALLOWED_URL_HOSTS = frozenset({'127.0.0.1', 'localhost', 'backend', 'gateway', 'github.com',
                               'raw.githubusercontent.com', 'huggingface.co',
                               # the account service and the HTTPS overlay (#43): a service of the
                               # project, the CI's throw-away identity provider, Let's Encrypt's
                               # public ACME endpoints, the proxy's documentation
                               'accounts', 'fake-idp', 'acme-v02.api.letsencrypt.org',
                               'acme-staging-v02.api.letsencrypt.org', 'doc.traefik.io',
                               # the telemetry overlays (#44): services of the project
                               'otel-collector', 'aspire-dashboard'})
# The one host path a Compose file may mount besides a relative one: the Docker API socket at its
# standard location, which the HTTPS proxy reads its routing labels from (#43).
ALLOWED_HOST_PATHS = frozenset({'/var/run/docker.sock'})
EXAMPLE_HOST = re.compile(r'(^|\.)example(\.(com|org|net))?$')   # reserved for documentation
CONTAINER_HOME_USERS = frozenset({'ubuntu', 'whispernib'})
DEFAULT_EXPANSION = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*:-([^}]*)\}')
REQUIRED_EXPANSION = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*:\?[^}]*\}')
IP_SHAPED = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])')
URL_HOST = re.compile(r'https?://([A-Za-z0-9.\-]+)')
HOME_PATH = re.compile(r'/home/([A-Za-z0-9_.\-]+)')


def resolve_defaults(text):
    """`${VAR:-default}` becomes `default`; a required `${VAR:?...}` becomes a placeholder."""
    return REQUIRED_EXPANSION.sub('VERSION', DEFAULT_EXPANSION.sub(r'\1', text))


def registry_problems(registry):
    """A registry host (as in `host/path/image`) that is not one of the public ones."""
    if registry in ALLOWED_REGISTRIES:
        return []
    return ['registry host not in the allow-list: ' + registry]


def image_problems(ref):
    """Problems with an image reference once its defaults are expanded."""
    parts = resolve_defaults(ref).split('/')
    if len(parts) > 1 and ('.' in parts[0] or ':' in parts[0] or parts[0] == 'localhost'):
        return registry_problems(parts[0])
    return []


def mount_source_problems(source):
    """A bind-mount, secret or COPY source must be a named volume or a relative path."""
    resolved = resolve_defaults(source)
    if '/' not in resolved and not resolved.startswith(('.', '~')):
        return []                          # a named volume (or a bare file name in a COPY)
    if resolved.startswith(('./', '../')) or resolved in ALLOWED_HOST_PATHS:
        return []
    return ['host path is not relative: ' + resolved]


def copy_source_problems(source):
    """A Dockerfile COPY source is relative to the build context: absolute, home-relative and
    context-escaping paths are host paths."""
    resolved = resolve_defaults(source)
    if resolved.startswith(('/', '~')) or resolved == '..' or resolved.startswith('../'):
        return ['host path outside the build context: ' + resolved]
    return []


def address_problems(text):
    """Private, link-local or reserved IP literals."""
    found = []
    for token in IP_SHAPED.findall(text):
        try:
            ip = ipaddress.ip_address(token)
        except ValueError:
            continue
        if (ip.is_private or ip.is_link_local or ip.is_reserved) and not (
                ip.is_loopback or ip.is_unspecified):
            found.append('private address ' + token)
    return found


def host_problems(text, hosts=ALLOWED_URL_HOSTS):
    """URL hosts outside the allow-list, and home paths of anyone but the container users."""
    found = []
    for host in URL_HOST.findall(text):
        if host not in hosts and not EXAMPLE_HOST.search(host):
            found.append('URL host not in the allow-list: ' + host)
    for user in HOME_PATH.findall(text):
        if user not in CONTAINER_HOME_USERS:
            found.append('home path of a host user: /home/' + user)
    return found


def exposure_problems(text, hosts=ALLOWED_URL_HOSTS):
    return address_problems(text) + host_problems(text, hosts)
