# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
In-app updater of the frozen Windows build (docs/windows-msi.md, "應用程式內更新").

Releases are prereleases of the private repository iblislin/whisper-nib, tagged
win-vX.Y.Z (or win-vX.Y.Z-rc.N, offered only on the `beta` channel, setting updates.channel),
each with the full q8_0 MSI, the app-only MSI (rc.5 item 22: no ggml model; models are
downloaded through src/whisperwriter/models.py with the same token) and SHA256SUMS.txt. The build carries a
read-only fine-grained token (Contents: read, this repository only) that CI writes into the
bundle from the repository secret WW_UPDATE_TOKEN; a build without it (a fork, a local
build) has the updater switched off and says "update token absent" in its log.

Flow, all user-confirmed: check -> tray notification and 「更新到 X.Y.Z…」 -> confirmation
dialog -> download the APP-ONLY MSI (whichever MSI is installed) -> verify it against
SHA256SUMS.txt -> copy the bundled model to the models folder if it is the one in use ->
start a detached PowerShell helper -> the app quits (stopping whisper-server) -> the helper
waits for the app's PID, runs `msiexec /i <msi> /passive`, records the exit code and
starts the app again, which reports the outcome. The helper is PowerShell rather than a
second copy of WhisperWriter.exe because msiexec replaces every file of the install dir,
including a running WhisperWriter.exe and its _internal DLLs.

A request the token is rejected on (401 or 403) is made once more without it, because the
releases of a public repository need none (Updater._open, issue #39).

The token never leaves this module except in the Authorization header of requests to
api.github.com: it is not printed, not put into an exception message, and not sent on a
redirect to another host (urllib would forward it -- measured 2026-12-03, a cross-host 302
received `Authorization: Bearer ...` -- so redirects are followed by hand, see
redirect_headers()).

Everything but the HTTP calls and the process launch is a pure function, testable on
Linux (tests/test_updater.py).
"""
import base64
import collections
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

from whisperwriter.i18n import translate

REPO = 'iblislin/whisper-nib'
# The new PUBLIC repository (#44, decision 2026-12-08; there is no rename and no redirect). During
# the transition CI publishes every release to both repositories. It is NOT in SOURCES yet: a later
# step makes the first version that queries it (a tokenless source, below). Nothing reads this now.
NEW_PUBLIC_REPO = 'iblislin/whisper-nib'

# Where releases are looked up, in order: (repository, send the build's token to it). The first
# source that answers wins (Updater._first_answer). A public repository needs no token, so it is
# listed with send_token False and never receives an Authorization header.
Source = collections.namedtuple('Source', 'repo send_token')
SOURCES = (Source(REPO, True),)
API_BASE = 'https://api.github.com'
API_HOST = 'api.github.com'
USER_AGENT = 'WhisperWriter-zhTW-updater'
API_VERSION = '2022-11-28'

# TAG_RE must stay exactly this: the released 0.1.3 / 0.1.4 builds carry it, which is what
# makes them ignore -rc tags (tests/test_updater.py pins it).
TAG_RE = re.compile(r'^win-v(\d+)\.(\d+)\.(\d+)$')
RC_TAG_RE = re.compile(r'^win-v(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$')
VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')
RC_VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$')
CHANNELS = ('stable', 'beta')
DEFAULT_CHANNEL = 'stable'
SUMS_NAME = 'SHA256SUMS.txt'
BUILD_INFO_FILE = 'build-info.json'     # {"version": "0.1.3" or "0.2.0-rc.1", "commit": "..."}; CI writes it
TOKEN_FILE = 'update-token'             # only in a CI build with the secret set
VARIANTS = ('q8_0', 'f16', 'app')       # what models/variant.txt of an install can say
# rc.5 item 22: the in-app updater always fetches the app-only MSI, whatever is installed; a
# model comes from the models release (src/whisperwriter/models.py), never from the MSI.
APP_VARIANT = 'app'

CHECK_INTERVAL_S = 24 * 3600
FIRST_CHECK_DELAY_S = 15
MAX_REDIRECTS = 5
TOKEN_REJECTED = (401, 403) # an expired or revoked token; Updater._open retries without it
CHUNK = 1 << 20
# Downloaded MSI + what msiexec unpacks into the install dir + slack.
DISK_SLACK = 256 * 1024 * 1024

RESULT_FILE = 'last-update.json'        # written by the helper, read by the next start
HELPER_LOG_FILE = 'updater.log'
MSIEXEC_LOG_FILE = 'msiexec-update.log'


class UpdateError(Exception):
    """A failure to show the user (zh-TW). Never carries the token."""


class Cancelled(UpdateError):
    pass


class HttpStatusError(UpdateError):
    """GitHub answered an HTTP error status. `code` is the status; `had_token` says whether the
    request that got it carried the Authorization header (a redirect target's does not)."""

    def __init__(self, message, code, had_token):
        super().__init__(message)
        self.code = code
        self.had_token = had_token


# --- versions and releases ------------------------------------------------------------------

def parse_version(text):
    """(x, y, z) from 'x.y.z', (x, y, z, n) from 'x.y.z-rc.n', or None."""
    m = VERSION_RE.match(text or '') or RC_VERSION_RE.match(text or '')
    return tuple(int(g) for g in m.groups()) if m else None


def version_key(v):
    """
    Sort key with semver precedence: 0.1.4 < 0.2.0-rc.0 < 0.2.0-rc.1 < 0.2.0-rc.2 < 0.2.0.
    A pre-release (4-tuple) sorts below the final release of the same x.y.z.
    """
    if len(v) == 3:
        return (v[0], v[1], v[2], 1, 0)
    return (v[0], v[1], v[2], 0, v[3])


def normalize_channel(value):
    """'beta' stays 'beta'; anything else (absent, a typo, None) is the safe 'stable'."""
    return 'beta' if value == 'beta' else DEFAULT_CHANNEL


def tag_version(tag, channel=DEFAULT_CHANNEL):
    """
    The version of a 'win-vx.y.z' tag as (x, y, z). On the beta channel also of
    'win-vx.y.z-rc.n', as (x, y, z, n). None for any other tag (models-r32, v1.0, ...), and
    for an -rc tag on the stable channel.
    """
    m = TAG_RE.match(tag or '')
    if not m and normalize_channel(channel) == 'beta':
        m = RC_TAG_RE.match(tag or '')
    return tuple(int(g) for g in m.groups()) if m else None


def version_str(v):
    base = '.'.join(str(n) for n in v[:3])
    return f'{base}-rc.{v[3]}' if len(v) == 4 else base


def msi_asset_name(version, variant):
    """The asset name the workflow uploads: WhisperWriter-zhTW-0.1.3-q8_0.msi."""
    return f'WhisperWriter-zhTW-{version}-{variant}.msi'


def renamed_msi_asset_name(version, variant):
    """The asset name after the 0.2.2 rename (#44, docs/project-rename-design.md): WhisperNib-0.2.2-app.msi."""
    return f'WhisperNib-{version}-{variant}.msi'


def msi_asset_names(version, variant):
    """
    Every asset name an MSI of this exact version and variant may carry, the renamed one
    first (#48). Exact names, never a prefix or a wildcard: another variant's MSI, or a
    full-size one, must not be taken for the app-only MSI.
    """
    return (renamed_msi_asset_name(version, variant), msi_asset_name(version, variant))


class Update:
    """A release newer than the installed version that has everything the updater needs."""

    def __init__(self, version, tag, html_url, msi, sums):
        self.version = version      # 'x.y.z' or 'x.y.z-rc.n'
        self.tag = tag
        self.html_url = html_url
        self.msi = msi              # the GitHub asset dict (id, name, size, url)
        self.sums = sums            # the SHA256SUMS.txt asset dict

    @property
    def size(self):
        return int(self.msi.get('size') or 0)

    def __repr__(self):
        return f'Update({self.version!r}, {self.msi.get("name")!r})'


def _uploaded(asset):
    return asset.get('state', 'uploaded') == 'uploaded'


def pick_update(releases, installed, variant, channel=DEFAULT_CHANNEL):
    """
    The highest release above `installed` that has both the MSI of `variant` and
    SHA256SUMS.txt, or None. Candidates are win-vX.Y.Z tags, plus win-vX.Y.Z-rc.N tags on the
    beta channel; versions compare with semver precedence (version_key), so an installed
    0.2.0-rc.1 on the stable channel is offered 0.2.0 and nothing older.

    Drafts and other tags (models-r32, ...) are ignored. A release missing either asset is
    skipped rather than chosen: the workflow uploads SHA256SUMS.txt last, so a release that
    is still being published is not offered half-done.

    The MSI may carry the current name (WhisperWriter-zhTW-<version>-<variant>.msi) or the
    one the 0.2.2 rename introduces (WhisperNib-<version>-<variant>.msi); the renamed one wins
    when both exist (#48). A newer release that is complete (SHA256SUMS.txt present) but holds
    neither is a broken release, not an up-to-date installation: when nothing better was
    found, that raises UpdateError naming the missing asset instead of returning None.
    """
    current = parse_version(installed) if isinstance(installed, str) else tuple(installed)
    if current is None or variant not in VARIANTS:
        return None
    channel = normalize_channel(channel)
    best = None
    best_key = version_key(current)
    broken = None     # (tag, names) of the newest complete release that has no MSI at all
    broken_key = None
    for rel in releases or []:
        if rel.get('draft'):
            continue
        v = tag_version(rel.get('tag_name'), channel)
        if v is None or version_key(v) <= best_key:
            continue
        listed = list(rel.get('assets') or [])
        assets = {a.get('name'): a for a in listed if _uploaded(a)}
        names = msi_asset_names(version_str(v), variant)
        msi = next((assets[n] for n in names if n in assets), None)
        sums = assets.get(SUMS_NAME)
        if msi is None and sums is not None and not any(a.get('name') in names for a in listed):
            # complete, yet no MSI under either name (an MSI still uploading is in `listed`)
            if broken_key is None or version_key(v) > broken_key:
                broken, broken_key = (rel['tag_name'], names), version_key(v)
            continue
        if msi is None or sums is None:
            continue
        best = Update(version_str(v), rel['tag_name'], rel.get('html_url', ''), msi, sums)
        best_key = version_key(v)
    if best is None and broken is not None:
        tag, names = broken
        raise UpdateError(translate(
            'updater', 'Release {tag} has no MSI for this install ({names}); not treating it as up to date'
        ).format(tag=tag, names=' / '.join(names)))
    return best


# --- checksums ------------------------------------------------------------------------------

def parse_sums(text):
    """{filename: sha256} from `sha256  name` / `sha256 *name` lines (packaging/windows/ci.py)."""
    sums = {}
    for line in (text or '').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            sums[parts[1].lstrip('*').strip()] = parts[0].lower()
    return sums


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(CHUNK), b''):
            h.update(block)
    return h.hexdigest()


def _not_in_sums(name):
    return translate('updater', 'SHA256SUMS.txt does not list {name}').format(name=name)


def verify_sha256(path, sums_text, name):
    """Raise UpdateError unless `path` hashes to the SHA256SUMS.txt entry for `name`."""
    expected = parse_sums(sums_text).get(name)
    if not expected:
        raise UpdateError(_not_in_sums(name))
    got = sha256_file(path)
    if got != expected:
        raise UpdateError(translate(
            'updater', 'The SHA-256 of {name} does not match (the download may be damaged)')
            .format(name=name))
    return got


# --- HTTP -----------------------------------------------------------------------------------

def redirect_headers(from_url, to_url, headers):
    """
    The headers to send to a redirect target: Authorization only when the target is still
    https://api.github.com. GitHub answers an asset download with a 302 to a signed URL on
    another host (objects.githubusercontent.com / release-assets.githubusercontent.com),
    which must not receive the token -- it needs none, and the signed URL can even reject a
    request that carries a second credential.
    """
    target = urllib.parse.urlsplit(to_url)
    keep_auth = target.scheme == 'https' and (target.hostname or '').lower() == API_HOST
    return {k: v for k, v in headers.items() if keep_auth or k.lower() != 'authorization'}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand every 3xx back to the caller, which decides about the headers itself."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def default_opener():
    return urllib.request.build_opener(_NoRedirect())


def _safe_reason(e):
    """A loggable description of a urllib error; the token is never part of it."""
    if isinstance(e, urllib.error.HTTPError):
        return f'HTTP {e.code} {e.reason}'
    if isinstance(e, urllib.error.URLError):
        return f'{type(e.reason).__name__}: {e.reason}'
    return f'{type(e).__name__}: {e}'


def open_url(url, headers, opener=None, timeout=30):
    """
    GET `url`, following up to MAX_REDIRECTS redirects by hand (see redirect_headers).
    Returns the open response. Raises UpdateError with a token-free message.
    """
    opener = opener or default_opener()
    for _ in range(MAX_REDIRECTS + 1):
        req = urllib.request.Request(url, headers=headers, method='GET')
        try:
            return opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            location = e.headers.get('Location') if e.headers else None
            if e.code in (301, 302, 303, 307, 308) and location:
                e.close()
                new_url = urllib.parse.urljoin(url, location)
                headers = redirect_headers(url, new_url, headers)
                url = new_url
                continue
            raise HttpStatusError(
                translate('updater', 'GitHub answered {reason}').format(reason=_safe_reason(e)),
                e.code, any(k.lower() == 'authorization' for k in headers)) from None
        except (urllib.error.URLError, OSError) as e:
            raise UpdateError(translate('updater', 'Cannot connect to GitHub ({reason})').format(
                reason=_safe_reason(e))) from None
    raise UpdateError(translate('updater', 'Too many redirects from GitHub'))


# --- the build's own facts ------------------------------------------------------------------

def load_build_info(bundle_dir):
    try:
        with open(os.path.join(bundle_dir, BUILD_INFO_FILE), encoding='utf-8-sig') as f:
            info = json.load(f)
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError):
        return {}


def load_token(bundle_dir):
    try:
        with open(os.path.join(bundle_dir, TOKEN_FILE), encoding='utf-8-sig') as f:
            token = f.read().strip()
    except OSError:
        return None
    return token or None


def installed_variant(install_dir):
    """'q8_0' / 'f16' / 'app' from models/variant.txt, which ci.py stage writes; None if unknown."""
    try:
        with open(os.path.join(install_dir, 'models', 'variant.txt'), encoding='utf-8-sig') as f:
            v = f.read().strip()
    except OSError:
        return None
    return v if v in VARIANTS else None


def updates_dirs(environ=None):
    """
    Every folder an update's files may be in, the one in use first (#44, A12): the updates folder
    of %LOCALAPPDATA%\\WhisperWriter (~/.cache/WhisperWriter elsewhere), or of the new-name folder
    where only that exists (app_paths.app_dir_candidates). An installed program's helper
    writes last-update.json into ITS updates folder, which may be the other one.
    """
    from whisperwriter import app_paths
    environ = os.environ if environ is None else environ
    base = environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), '.cache')
    return [os.path.join(folder, 'updates') for folder in app_paths.local_data_dir_candidates(base)]


def updates_dir(environ=None):
    """The updates folder in use and the one downloads go to: updates_dirs()[0]."""
    return updates_dirs(environ)[0]


def availability(frozen, token, build_info, variant):
    """(enabled, reason). The reason is what the log says when the updater is off."""
    if not frozen:
        return False, 'not a frozen build'
    if not token:
        return False, 'update token absent'
    if parse_version(build_info.get('version')) is None:
        return False, 'build version unknown'
    if variant not in VARIANTS:
        return False, 'installed variant unknown'
    return True, 'enabled'


# --- the updater ----------------------------------------------------------------------------

class Updater:
    def __init__(self, token, installed, variant, opener=None, log=print,
                 api_base=API_BASE, repo=None, channel=DEFAULT_CHANNEL, fetch_variant=None,
                 sources=None):
        self._token = token
        self.installed = installed
        self.variant = variant              # what is installed (models/variant.txt)
        # the MSI an update fetches: the installed variant's unless told otherwise; the app
        # itself always says APP_VARIANT (from_environment)
        self.fetch_variant = fetch_variant or variant
        self.channel = normalize_channel(channel)
        self.opener = opener or default_opener()
        self.log = log
        self.api_base = api_base.rstrip('/')
        # `repo` is one source that gets the token (what every caller used before #44); `sources`
        # is the ordered list; neither given means SOURCES
        if sources is not None:
            self.sources = [Source(*s) for s in sources]
        elif repo is not None:
            self.sources = [Source(repo, True)]
        else:
            self.sources = list(SOURCES)
        if not self.sources:
            raise ValueError('an Updater needs at least one source')
        # the source that answered last: assets are fetched from it (a release lookup comes first)
        self.source = self.sources[0]

    @property
    def repo(self):
        return self.source.repo

    def __repr__(self):   # never show the token, even in a debugger or traceback
        return f'Updater(installed={self.installed!r}, variant={self.variant!r}, channel={self.channel!r})'

    def _headers(self, accept, source):
        headers = {'Accept': accept, 'X-GitHub-Api-Version': API_VERSION, 'User-Agent': USER_AGENT}
        if source.send_token and self._token:
            headers['Authorization'] = f'Bearer {self._token}'     # only a source that is to get it
        return headers

    def _open(self, url, accept, timeout=30, source=None):
        """
        open_url() with the token (when `source` -- default, the one that answered last -- takes
        it); when GitHub rejects the token itself (401 or 403 on a
        request that carried it) the request is made once more WITHOUT the Authorization
        header and that answer is used as if it were the first (issue #39: the token in a
        build expires, and the releases of a public repository need none). One log line, never
        the token. If the token-less request fails too, its error is the one raised.
        """
        headers = self._headers(accept, source or self.source)
        try:
            return open_url(url, headers, self.opener, timeout=timeout)
        except HttpStatusError as e:
            if e.code not in TOKEN_REJECTED or not e.had_token:
                raise
            self.log(f'updater: update token rejected ({e.code}); retrying without it')
        anonymous = {k: v for k, v in headers.items() if k.lower() != 'authorization'}
        return open_url(url, anonymous, self.opener, timeout=timeout)

    def _get_json(self, path, source=None):
        with self._open(f'{self.api_base}{path}', 'application/vnd.github+json',
                        source=source) as r:
            return json.loads(r.read().decode('utf-8'))

    def _first_answer(self, path_of):
        """
        The JSON that the first source able to answer gives; `path_of(source)` is the API path
        asked of each. That source becomes `self.source`, the one the assets are fetched from.
        A source that fails is skipped (logged when there is another to try); when every one
        fails, the FIRST source's error is raised, so a single-source Updater behaves exactly as
        before (#44).
        """
        first_error = None
        for i, source in enumerate(self.sources):
            try:
                data = self._get_json(path_of(source), source)
            except UpdateError as e:
                first_error = first_error or e
                if i + 1 < len(self.sources):
                    self.log(f'updater: {source.repo} did not answer; trying the next source')
                continue
            self.source = source
            return data
        raise first_error

    def list_releases(self):
        releases = self._first_answer(lambda s: f'/repos/{s.repo}/releases?per_page=20')
        if not isinstance(releases, list):
            raise UpdateError(translate('updater', 'GitHub returned a release list of the wrong '
                                                  'shape'))
        return releases

    def check(self):
        """(Update or None, [win-v tags this channel sees]). Raises UpdateError."""
        self.log(f'updater: checking {", ".join(s.repo for s in self.sources)} releases (installed {self.installed}, '
                 f'{self.variant}, fetching {self.fetch_variant}, channel {self.channel})')
        releases = self.list_releases()
        tags = [r.get('tag_name') for r in releases if tag_version(r.get('tag_name'), self.channel)]
        update = pick_update(releases, self.installed, self.fetch_variant, self.channel)
        self.log(f'updater: {len(releases)} releases, win-v tags {tags}; '
                 + (f'newer: {update.version} ({update.msi.get("name")}, {update.size} bytes)'
                    if update else 'up to date'))
        return update, tags

    def release_by_tag(self, tag):
        """The GitHub release JSON of `tag` (the models release, src/whisperwriter/models.py)."""
        release = self._first_answer(
            lambda s: f'/repos/{s.repo}/releases/tags/{urllib.parse.quote(tag)}')
        if not isinstance(release, dict):
            raise UpdateError(translate('updater', 'GitHub returned a release of the wrong shape'))
        return release

    def _asset_url(self, asset):
        return f'{self.api_base}/repos/{self.repo}/releases/assets/{asset["id"]}'

    def open_asset(self, asset):
        """The open response of a release asset's bytes (redirects followed by hand, so the
        token never reaches the storage host). Callers use it as a context manager."""
        return self._open(self._asset_url(asset), 'application/octet-stream', timeout=60,
                          source=self.source)

    def _open_asset(self, asset):
        return self.open_asset(asset)

    def _sums_text(self, asset):
        with self.open_asset(asset) as r:
            return r.read(1 << 20).decode('utf-8', 'replace')

    def fetch_sums(self, update):
        return self._sums_text(update.sums)

    def fetch_verified(self, asset, sums_asset, final, need, progress=None, cancel=None,
                       disk_usage=shutil.disk_usage):
        """
        Download a release asset to `final`, verify it against the SHA256SUMS.txt asset and
        return `final`. The bytes go to <final>.part and are renamed in one step after the
        SHA-256 matched. Raises Cancelled or UpdateError (never carrying the token); a failed
        or cancelled download leaves no partial file and does not touch an existing `final`.
        `need` is the free space (bytes) the folder must have before anything is requested.
        """
        folder = os.path.dirname(final)
        name = asset['name']
        part = final + '.part'
        size = int(asset.get('size') or 0)
        check_disk_space(folder, need, disk_usage)
        sums_text = self._sums_text(sums_asset)
        if name not in parse_sums(sums_text):
            raise UpdateError(_not_in_sums(name))
        self.log(f'updater: downloading {name} ({size} bytes) to {folder}')
        done = 0
        try:
            with self.open_asset(asset) as r, open(part, 'wb') as out:
                total = int(r.headers.get('Content-Length') or size or 0)
                while True:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled(translate('updater', 'Download cancelled'))
                    block = r.read(CHUNK)
                    if not block:
                        break
                    out.write(block)
                    done += len(block)
                    if progress:
                        progress(done, total)
            if size and done != size:
                raise UpdateError(translate('updater', 'Incomplete download: {done} / {size} bytes')
                                  .format(done=done, size=size))
            verify_sha256(part, sums_text, name)
            os.replace(part, final)
        except Cancelled:
            _remove(part)
            self.log(f'updater: download cancelled after {done} bytes')
            raise
        except UpdateError:
            _remove(part)
            raise
        except Exception as e:     # socket timeout, disk full, connection reset, ...
            _remove(part)
            raise UpdateError(translate('updater', 'Download failed ({reason})').format(
                reason=_safe_reason(e))) from None
        except BaseException:
            _remove(part)
            raise
        self.log(f'updater: {name} downloaded and verified against {SUMS_NAME}')
        return final

    def download(self, update, dest_dir, progress=None, cancel=None, disk_usage=shutil.disk_usage):
        """
        Download the MSI to dest_dir, verify it and return its path. Older MSIs and partial
        files in dest_dir are removed (only the newest is kept). Raises Cancelled or
        UpdateError; a failed or cancelled download leaves no partial file behind.
        """
        os.makedirs(dest_dir, exist_ok=True)
        name = update.msi['name']
        prune(dest_dir, keep=None)
        final = self.fetch_verified(update.msi, update.sums, os.path.join(dest_dir, name),
                                    need=2 * update.size + DISK_SLACK, progress=progress,
                                    cancel=cancel, disk_usage=disk_usage)
        prune(dest_dir, keep=name)
        return final


def check_disk_space(folder, need, disk_usage=shutil.disk_usage):
    """Raise UpdateError (with the sizes, in the interface language) unless the disk of `folder`
    has `need` bytes free."""
    free = disk_usage(folder).free
    if free < need:
        raise UpdateError(translate(
            'updater', 'Not enough disk space: about {need} GB is needed, the disk of '
                       '{folder} has only {free} GB left').format(
                need=f'{need / 1e9:.1f}', folder=folder, free=f'{free / 1e9:.1f}'))


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def prune(dest_dir, keep):
    """Delete MSIs and partial downloads in dest_dir except `keep` (a file name, or None)."""
    try:
        names = os.listdir(dest_dir)
    except OSError:
        return
    for n in names:
        if n != keep and (n.endswith('.msi') or n.endswith('.part')):
            _remove(os.path.join(dest_dir, n))


def from_environment(log=print, frozen=None, channel=DEFAULT_CHANNEL):
    """(Updater or None, reason) for this process, from the bundle's own files."""
    from whisperwriter import app_paths
    frozen = app_paths.is_frozen(frozen)
    bundle = app_paths.bundle_dir(frozen)
    info = load_build_info(bundle)
    token = load_token(bundle) if frozen else None
    variant = installed_variant(app_paths.install_dir(frozen))
    enabled, reason = availability(frozen, token, info, variant)
    if not enabled:
        log(f'updater: disabled ({reason})')
        return None, reason
    channel = normalize_channel(channel)
    log(f'updater: enabled (installed {info["version"]}, variant {variant}, channel {channel})')
    # the app-only MSI is what an update fetches, whichever MSI is installed (rc.5 item 22)
    return Updater(token, info['version'], variant, log=log, channel=channel,
                   fetch_variant=APP_VARIANT), reason


def client_from_environment(log=print, frozen=None):
    """
    (Updater or None, reason): the GitHub client the model download uses -- the same read-only
    token as the updater, but needing nothing else: no version, no installed variant.
    None with the reason 'update token absent' for a build without the token (a source run, a
    fork); the models folder can then still be filled by hand (docs/models.md).
    """
    from whisperwriter import app_paths
    frozen = app_paths.is_frozen(frozen)
    bundle = app_paths.bundle_dir(frozen)
    token = load_token(bundle) if frozen else None      # like from_environment: frozen builds only
    if not token:
        log('models: cannot download (update token absent)')
        return None, 'update token absent'
    info = load_build_info(bundle)
    return Updater(token, info.get('version') or '0.0.0', installed_variant(
        app_paths.install_dir(frozen)) or APP_VARIANT, log=log,
        fetch_variant=APP_VARIANT), 'enabled'


def token_state(frozen=None):
    """'present' / 'absent' for --selftest; never the value."""
    from whisperwriter import app_paths
    return 'present' if load_token(app_paths.bundle_dir(frozen)) else 'absent'


# --- the helper that installs after the app has quit ----------------------------------------

def ps_quote(text):
    """A PowerShell single-quoted string literal."""
    return "'" + str(text).replace("'", "''") + "'"


def helper_script(msi, pid, exe, version, log_path, msi_log_path, result_path):
    """
    The PowerShell the detached helper runs: wait for the app (pid) to exit, install the MSI
    with msiexec /passive (per-user, no UAC), write the exit code to result_path, and start
    the app again -- unless the app never exited, in which case nothing is installed.
    """
    q = ps_quote
    # msiexec gets its arguments as one string; PowerShell 5.1 does not quote array items.
    msi_args = f'/i "{msi}" /passive /norestart /l*v "{msi_log_path}"'
    return '\n'.join([
        "$ErrorActionPreference = 'Continue'",
        f'$log = {q(log_path)}',
        'function Log($m) { Add-Content -LiteralPath $log -Encoding UTF8 -Value '
        '("{0:yyyy-MM-dd HH:mm:ss} updater | {1}" -f (Get-Date), $m) }',
        f'Log {q(f"waiting for WhisperWriter pid {pid} to exit")}',
        f'try {{ Wait-Process -Id {int(pid)} -Timeout 120 -ErrorAction Stop }} '
        'catch { Log ("wait: " + $_.Exception.Message) }',
        f'if (Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue) {{',
        "  Log 'the app did not exit; not installing'",
        '  $code = -1',
        '} else {',
        f'  Log {q("running msiexec " + msi_args)}',
        '  try {',
        f'    $p = Start-Process -FilePath msiexec.exe -ArgumentList {q(msi_args)} -Wait -PassThru',
        '    $code = $p.ExitCode',
        '  } catch { Log ("msiexec: " + $_.Exception.Message); $code = -2 }',
        '  Log ("msiexec exit " + $code)',
        '}',
        f'$result = @{{ version = {q(version)}; msi = {q(msi)}; exit_code = $code }}',
        f'Set-Content -LiteralPath {q(result_path)} -Encoding UTF8 -Value ($result | ConvertTo-Json)',
        'if ($code -ne -1) {',
        f'  Start-Process -FilePath {q(exe)} -WorkingDirectory {q(os.path.dirname(exe) or ".")}',
        f'  Log {q("started " + exe)}',
        '}',
    ])


def helper_command(script, powershell='powershell.exe'):
    """argv for the helper; -EncodedCommand (UTF-16LE base64) avoids every quoting layer."""
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    return [powershell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-WindowStyle', 'Hidden', '-EncodedCommand', encoded]


def launch_helper(msi, version, pid=None, exe=None, log_dir=None, popen=None):
    """Start the detached helper; the caller quits right after. Returns the Popen."""
    import subprocess
    from whisperwriter import app_paths
    pid = os.getpid() if pid is None else pid
    exe = exe or os.path.abspath(sys.executable)
    log_dir = log_dir or app_paths.log_dir()
    os.makedirs(log_dir, exist_ok=True)
    script = helper_script(
        msi, pid, exe, version,
        log_path=os.path.join(log_dir, HELPER_LOG_FILE),
        msi_log_path=os.path.join(log_dir, MSIEXEC_LOG_FILE),
        result_path=os.path.join(os.path.dirname(msi), RESULT_FILE))
    cmd = helper_command(script)
    base = (getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
    breakaway = 0x01000000   # CREATE_BREAKAWAY_FROM_JOB: survive a job the app may sit in
    popen = popen or subprocess.Popen
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True)
    try:
        return popen(cmd, creationflags=base | breakaway, **kwargs)
    except OSError:
        # The job (if any) forbids breakaway; the app is not in a kill-on-close job of
        # its own (win_job assigns only whisper-server), so plain detaching is enough.
        return popen(cmd, creationflags=base, **kwargs)


def _take_result_file(dest_dir):
    """(result, modification time) of dest_dir's last-update.json, which is removed once read;
    (None, 0) if there is none or it is unreadable (it is removed either way)."""
    path = os.path.join(dest_dir, RESULT_FILE)
    try:
        mtime = os.path.getmtime(path)
        with open(path, encoding='utf-8-sig') as f:
            result = json.load(f)
    except (OSError, ValueError):
        return None, 0
    finally:
        if os.path.exists(path):
            _remove(path)
    return (result, mtime) if isinstance(result, dict) else (None, 0)


def take_last_result(dest_dirs):
    """
    The helper's result from the previous run, removed once read; None if there is none.

    `dest_dirs` is one folder or several (updates_dirs()): an older program's helper writes the
    result into its own updates folder, which may not be the one in use now (#44, A12). Every
    folder's file is read and removed; when more than one held a result, the newer is reported.
    """
    if isinstance(dest_dirs, (str, bytes, os.PathLike)):
        dest_dirs = [dest_dirs]
    found = [_take_result_file(folder) for folder in dest_dirs]
    found = [item for item in found if item[0] is not None]
    return max(found, key=lambda item: item[1])[0] if found else None


def describe_result(result):
    """(succeeded, message in the interface language) for a helper result."""
    code = result.get('exit_code')
    version = result.get('version') or '?'
    if code in (0, 3010):
        return True, translate('updater', 'Updated to {version}.').format(version=version)
    if code == 1602:
        return False, translate(
            'updater', 'The update to {version} was cancelled; the current version stays in '
                       'use.').format(version=version)
    if code == -1:
        return False, translate(
            'updater', 'The update to {version} did not run: the program did not quit in '
                       'time.').format(version=version)
    return False, translate(
        'updater', 'The update to {version} failed (msiexec exit code {code}); the current '
                   'version stays in use. The log is {log} in the folder "Open log folder" '
                   'opens.').format(version=version, code=code, log=MSIEXEC_LOG_FILE)


# --- CI dry run: WhisperWriter.exe --update-check --report <json> ---------------------------

def cli_main(argv):
    """
    Check for an update with the build's own token and version; never download.
    Writes a JSON report (the windowed exe has no usable stdout). Exit 0 when the check
    ran or the updater is disabled, 2 when the check failed.
    """
    import argparse
    ap = argparse.ArgumentParser(prog='WhisperWriter --update-check')
    ap.add_argument('--update-check', action='store_true')
    ap.add_argument('--report')
    ap.add_argument('--channel', choices=CHANNELS, default=DEFAULT_CHANNEL)
    args = ap.parse_args(argv)
    lines = []

    def log(msg):
        lines.append(msg)
        print(msg, flush=True)

    upd, reason = from_environment(log=log, channel=args.channel)
    report = {'enabled': upd is not None, 'reason': reason, 'token': token_state(),
              'channel': normalize_channel(args.channel)}
    status = 0
    if upd is not None:
        report.update(installed=upd.installed, variant=upd.variant)
        try:
            update, tags = upd.check()
            report['win_tags'] = tags
            report['result'] = 'update available' if update else 'up to date'
            if update:
                report.update(chosen=update.version, asset=update.msi.get('name'),
                              size=update.size, sums_asset=update.sums.get('name'))
        except UpdateError as e:
            report['result'] = 'error'
            report['error'] = str(e)
            status = 2
    else:
        report['result'] = 'disabled'
    report['log'] = lines
    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    return status


class Worker(threading.Thread):
    """Run fn in a daemon thread; done(result, error) is called from that thread."""

    def __init__(self, fn, done):
        super().__init__(daemon=True)
        self.fn, self.done = fn, done

    def run(self):
        try:
            result = self.fn()
        except UpdateError as e:
            self.done(None, e)
        except Exception as e:   # anything unexpected still ends in a notification
            import traceback
            traceback.print_exc()   # code lines and the exception, no local values
            self.done(None, UpdateError(translate('updater', 'Update error ({error})').format(
                error=type(e).__name__)))
        else:
            self.done(result, None)
