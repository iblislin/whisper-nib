# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
In-app updater of the frozen Windows build (docs/windows-msi.md, "應用程式內更新").

Releases are prereleases of the public repository iblislin/whisper-nib, tagged
vX.Y.Z from 0.3.0 and win-vX.Y.Z before (an -rc.N form of either is offered only on the `beta`
channel, setting updates.channel; #32), each with the full q8_0 MSI, the app-only MSI (rc.5 item 22: no ggml model; models are
downloaded through src/whispernib/models.py by the same client) and SHA256SUMS.txt. The
repository is public, so no request carries credentials: since 0.2.2 a build embeds no token
and SOURCES lists the one repository with send_token False (#44).

The Linux AppImage (#33) uses this module to find, download and verify its file; replacing the
running file and starting the new one is appimage_update.py. Everything below is Windows'.

Flow, all user-confirmed: check -> tray notification and 「更新到 X.Y.Z…」 -> the question on the
Updates page -> download the APP-ONLY MSI (whichever MSI is installed) -> verify it against
SHA256SUMS.txt -> copy the bundled model to the models folder if it is the one in use ->
install_and_exit(): record pending-update.json -> release everything (whisper-server stopped,
hotkeys, the single-instance lock, the tray icon) -> start
`%WINDIR%\\System32\\msiexec.exe /i <msi> /passive /norestart /l*v <log> WWRELAUNCH=1` ->
the process ends (os._exit) as soon as the MSI's own sequence has begun. The MSI starts the
installed WhisperNib.exe after a successful install when WWRELAUNCH=1 (WhisperWriter.wxs
RelaunchApp), and after a failed one the older version, once that is back, with --update-failed
(RelaunchAfterFailure, #211). That next start reports the outcome (take_outcome).

msiexec can also end before it runs our package at all: another installation is running (1618), a
policy forbids it (1625), the service does not answer (1601), it cannot write its log (1622). What
can be asked is asked before anything is released (check_installer_allowed, msi_ready.py). For the
rest this process stays for a moment (install_never_began): the line SEQUENCE_BEGINS in msiexec's log
means that the package takes over; msiexec's end without that line means that nobody does, so this
process starts WhisperNib with --update-failed itself. Never both. It leaves SEQUENCE_WAIT_S after
the start of msiexec whatever it sees; a code that comes later finds nobody, as before.

Issue #77: until 0.2.1 a detached helper did the waiting and the relaunch; it was a hidden,
policy-bypassing, encoded script, which a behaviour-based antivirus flagged as a trojan
downloader ("download a file, run a hidden encoded script, exit"). Nothing in the update path
now starts anything but msiexec.exe (Microsoft-signed, its progress window visible), named by
its absolute System32 path; tests/test_updater.py scans src/ for the old switches.

Why msiexec cannot replace a file that is still in use, without a helper that waits:
  - msiexec replaces every file of the install dir: WhisperNib.exe, its _internal DLLs and
    whisper.cpp/whisper-server.exe. Windows Installer looks for files in use at InstallValidate
    (Restart Manager); MajorUpgrade then removes the older product right after InstallValidate.
    A file still held there is not replaced in place: in basic UI (/passive) Windows Installer
    asks the user to close the program, and if it cannot be closed the file is replaced at the
    next reboot (exit code 3010). So everything of ours must be gone BEFORE InstallValidate.
  - The order is therefore: everything that holds a file of the install dir is released first,
    synchronously, while the app is still fully alive (cleanup(): whisper-server is stopped and
    waited for); then msiexec is started; then the process ends with os._exit, which runs no
    Python finalisation, no thread joins and no Qt teardown that could hang. After the launch
    msiexec first has to reach the Windows Installer service and open the package (0.2 to 0.35 s
    to the first line of our sequence, when this process leaves in milliseconds), then to run
    AppSearch, FindRelatedProducts and costing (about 1 s more) before it reaches InstallValidate.
    Should this process still be there, the Restart Manager asks it to close (the GUI thread still
    runs its event loop then), and SEQUENCE_WAIT_S ends it in any case.
  - Not chosen: letting Restart Manager shut the app down (MSIRMSHUTDOWN). In basic UI that is a
    question to the user, and a forced shutdown skips stopping whisper-server. Not chosen
    either: WiX's util:CloseApplication, which sends WM_CLOSE to top-level windows; a tray app's
    windows are hidden Qt windows that do not end the program on WM_CLOSE, so it would fall
    back to TerminateProcess after its timeout -- slower and harsher than exiting ourselves.
  - #130: "replaced at the next reboot" outlives the update that queued it and can put an old file
    over a newer version's. So the app keeps no file of the folder open at all, msiexec is started
    only once no OTHER program uses one either (a bounded wait, then an error that names it:
    check_files_free), and not while something is queued for the folder (check_nothing_queued);
    the reasons and the instruments are in install_files.py.
  - The ordering is measured, not assumed: packaging/windows/ci.py update-test runs this path on
    Windows and asserts the app process had ended before the msiexec log's InstallValidate,
    that the log reports no file in use, and that the install did not end with 3010.

The Updater still accepts a token, for a caller that has one and a source that is to get it
(none of the shipped SOURCES does). Such a token never leaves this module except in the
Authorization header of requests to api.github.com: it is not printed, not put into an
exception message, and not sent on a redirect to another host (urllib would forward it --
measured 2026-12-03, a cross-host 302 received `Authorization: Bearer ...` -- so redirects are
followed by hand, see redirect_headers()). A request such a token is rejected on (401 or 403)
is made once more without it (Updater._open, issue #39).

Everything but the HTTP calls and the process launch is a pure function, testable on
Linux (tests/test_updater.py).
"""
import collections
import contextlib
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from whispernib import install_files
from whispernib import msi_ready
from whispernib.i18n import translate

# Where releases are looked up, in order: (repository, send the build's token to it). The first
# source that answers wins (Updater._first_answer). The repository is public and needs no token,
# so it is listed with send_token False and never receives an Authorization header (#44: from
# 0.2.2 the only source, and no build embeds a token).
Source = collections.namedtuple('Source', 'repo send_token')
SOURCES = (Source('iblislin/whisper-nib', send_token=False),)
API_BASE = 'https://api.github.com'
API_HOST = 'api.github.com'
USER_AGENT = 'WhisperNib-updater'
API_VERSION = '2022-11-28'

# TAG_RE must stay exactly this: the released 0.1.3 / 0.1.4 builds carry it, which is what
# makes them ignore -rc tags (tests/test_updater.py pins it).
TAG_RE = re.compile(r'^win-v(\d+)\.(\d+)\.(\d+)$')
RC_TAG_RE = re.compile(r'^win-v(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$')
# #32: from 0.3.0 a release is tagged vX.Y.Z / vX.Y.Z-rc.N (it covers Windows, Linux and the
# server, so "win" no longer fits). Own constants: the two above stay exactly as the released
# builds carry them. Until 0.4.0 CI also keeps a win-v mirror of every v release, which only the
# builds older than 0.3.0 look at (docs/windows-msi.md, "Release tags").
V_TAG_RE = re.compile(r'^v(\d+)\.(\d+)\.(\d+)$')
V_RC_TAG_RE = re.compile(r'^v(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$')
VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')
RC_VERSION_RE = re.compile(r'^(\d+)\.(\d+)\.(\d+)-rc\.(\d+)$')
CHANNELS = ('stable', 'beta')
DEFAULT_CHANNEL = 'stable'
SUMS_NAME = 'SHA256SUMS.txt'
BUILD_INFO_FILE = 'build-info.json'     # {"version": "0.1.3" or "0.2.0-rc.1", "commit": "..."}; CI writes it
TOKEN_FILE = 'update-token'             # no build ships it since 0.2.2; token_state() reports it
VARIANTS = ('q8_0', 'f16', 'app')       # what models/variant.txt of an install can say
# rc.5 item 22: the in-app updater always fetches the app-only MSI, whatever is installed; a
# model comes from the models release (src/whispernib/models.py), never from the MSI.
APP_VARIANT = 'app'
# #33: what models/variant.txt of the Linux AppImage says. Not in VARIANTS, which are MSIs: it has
# one asset of its own name and checksums of their own, uploaded after it, so neither kind of
# updater can ever take the other's file (asset_names, sums_name). How one is installed:
# appimage_update.py.
APPIMAGE_VARIANT = 'appimage'
APPIMAGE_SUMS_NAME = 'SHA256SUMS-linux.txt'

CHECK_INTERVAL_S = 24 * 3600
FIRST_CHECK_DELAY_S = 15
MAX_REDIRECTS = 5
NOT_MODIFIED = 304          # a conditional request's "what you have is current" (#233)
TOKEN_REJECTED = (401, 403) # an expired or revoked token; Updater._open retries without it
# One read of a download (#143): small enough that the megabytes on screen move by less than 0.1,
# so that a cancel is seen soon on a slow line. How often it is REPORTED is LimitedProgress's.
CHUNK = 1 << 16
HASH_CHUNK = 1 << 20
REPORT_INTERVAL_S = 0.1
# Downloaded MSI + what msiexec unpacks into the install dir + slack.
DISK_SLACK = 256 * 1024 * 1024

# Written by the helper of 0.1.3-0.2.1 (and of any older installed program that updates to this
# one); still read by the next start (#44 A12), never written any more (#77).
RESULT_FILE = 'last-update.json'
# Written by install_and_exit() before msiexec starts, read (and removed) by the next start (#77).
PENDING_FILE = 'pending-update.json'
MSIEXEC_LOG_FILE = 'msiexec-update.log'
MSIEXEC_SECOND_LOG_FILE = 'msiexec-update-2.log'    # when the first is held open (#355)
# The public MSI property that asks the MSI to start the installed program after a successful
# install (packaging/windows/WhisperWriter.wxs RelaunchApp); only install_and_exit() sets it.
RELAUNCH_PROPERTY = 'WWRELAUNCH'
# What the MSI starts the program with after an update that failed (#211, RelaunchAfterFailure).
UPDATE_FAILED_FLAG = '--update-failed'
# A pending update whose msiexec log has no final status yet is left alone this long (msiexec may
# still be running when the user starts the program by hand); after that it counts as failed.
PENDING_STALE_S = 30 * 60
# msiexec's success codes that still need a restart of Windows: a file was in use and is replaced
# at the next start (3010), or the restart was begun already (1641). #130
RESTART_CODES = (3010, 1641)
# How long the update waits for other programs to let go of the install folder's files.
FILES_FREE_WAIT_S = 15
CLI_INSTALL_FLAG = '--update-from-file'
# The line of msiexec's log with which our package's own sequence begins: from there on the package
# starts WhisperNib again, whatever happens. English in every language of Windows.
SEQUENCE_BEGINS = 'Doing action: INSTALL'
# How long this process stays after the start of msiexec, at the very most, to see whether that line
# comes (#211). It leaves as soon as the line is there; the limit is for a msiexec that takes its time to
# refuse: with another installation under way 1618 came after 3.07 s on a real Windows (run 51518131392).
# InstallValidate, where nothing of ours may hold a file, came 0.95 to 1.16 s after
# the line in four real updates; packaging/windows/ci.py measures it in every build.
SEQUENCE_WAIT_S = 5.0
SEQUENCE_LOOK_S = 0.02


class UpdateError(Exception):
    """A failure to show the user (zh-TW). Never carries the token."""


class Cancelled(UpdateError):
    pass


class RestartBreaks(UpdateError):
    """No update may run before Windows restarts, and that restart would stop the program from
    starting (#133): never tell the user to restart first. `files` are what it breaks,
    `repairable` whether install_files.repair() can prevent it; update_ui opens its warning."""

    def __init__(self, files, repairable):
        super().__init__(translate(
            'updater', 'WhisperNib would not start after the next restart of Windows, because an '
                       'earlier update left an old file waiting. That has to be repaired first'))
        self.files, self.repairable = files, repairable


class ConnectionFailed(UpdateError):
    """GitHub could not be reached at all (no answer, not a status), or the connection broke for good."""


class DiskError(UpdateError):
    """The disk does not take the file. `full`: there is no room; else the folder or the file cannot be written."""

    def __init__(self, message, full=False):
        super().__init__(message)
        self.full = full


class WrongBytes(UpdateError):
    """What was downloaded is not the file: its SHA-256 or its length is another one."""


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
    The version of a 'vx.y.z' or 'win-vx.y.z' tag as (x, y, z). On the beta channel also of
    'vx.y.z-rc.n' / 'win-vx.y.z-rc.n', as (x, y, z, n). None for any other tag (models-r32,
    v1.0, v1.0.0-beta, ...), and for an -rc tag on the stable channel.
    """
    tag = tag or ''
    m = TAG_RE.match(tag) or V_TAG_RE.match(tag)
    if not m and normalize_channel(channel) == 'beta':
        m = RC_TAG_RE.match(tag) or V_RC_TAG_RE.match(tag)
    return tuple(int(g) for g in m.groups()) if m else None


def is_neutral_tag(tag):
    """True for a vX.Y.Z[-rc.N] tag, False for a win-vX.Y.Z[-rc.N] one (#32)."""
    return bool(V_TAG_RE.match(tag or '') or V_RC_TAG_RE.match(tag or ''))


def version_str(v):
    base = '.'.join(str(n) for n in v[:3])
    return f'{base}-rc.{v[3]}' if len(v) == 4 else base


def msi_asset_name(version, variant):
    """The asset name under the old name, as releases up to 0.4.3 have it: WhisperWriter-zhTW-0.1.3-q8_0.msi."""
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


def appimage_asset_name(version):
    """The asset .github/workflows/linux-appimage.yml uploads: WhisperNib-0.3.3-x86_64.AppImage."""
    return f'WhisperNib-{version}-x86_64.AppImage'


def asset_names(version, variant):
    """The asset names an update to `version` may have for an installation of `variant`."""
    if variant == APPIMAGE_VARIANT:
        return (appimage_asset_name(version),)
    return msi_asset_names(version, variant)


def sums_name(variant):
    """The checksum file that lists that asset, and whose presence says it is all there."""
    return APPIMAGE_SUMS_NAME if variant == APPIMAGE_VARIANT else SUMS_NAME


class Update:
    """A release newer than the installed version that has everything the updater needs."""

    def __init__(self, version, tag, html_url, msi, sums):
        self.version = version      # 'x.y.z' or 'x.y.z-rc.n'
        self.tag = tag
        self.html_url = html_url
        self.msi = msi              # the GitHub asset dict (id, name, size, url); an AppImage's too
        self.sums = sums            # the SHA256SUMS.txt asset dict (SHA256SUMS-linux.txt)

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
    SHA256SUMS.txt, or None. Candidates are vX.Y.Z and win-vX.Y.Z tags, plus the -rc.N forms of
    both on the beta channel; versions compare with semver precedence (version_key), so an
    installed 0.2.0-rc.1 on the stable channel is offered 0.2.0 and nothing older.

    #32: a version that has both a v and a win-v release (CI keeps a win-v mirror of every v
    release until 0.4.0, for the builds that only know win-v) is ONE version, offered once, from
    the v release when that one is usable and from the mirror otherwise, whatever order the
    releases are listed in.

    Drafts and other tags (models-r32, ...) are ignored. A release missing either asset is
    skipped rather than chosen: the workflow uploads SHA256SUMS.txt last, so a release that
    is still being published is not offered half-done.

    The MSI may carry the current name (WhisperWriter-zhTW-<version>-<variant>.msi) or the
    one the 0.2.2 rename introduces (WhisperNib-<version>-<variant>.msi); the renamed one wins
    when both exist (#48). A newer release that is complete (SHA256SUMS.txt present) but holds
    neither is a broken release, not an up-to-date installation: when nothing better was
    found, that raises UpdateError naming the missing asset instead of returning None.

    For the AppImage (variant APPIMAGE_VARIANT, #33) the same rules hold with its own asset and
    its own checksum file: a release whose Linux half is not (or never) published is skipped.
    """
    current = parse_version(installed) if isinstance(installed, str) else tuple(installed)
    if current is None or variant not in (*VARIANTS, APPIMAGE_VARIANT):
        return None
    channel = normalize_channel(channel)
    best = None
    best_key = version_key(current)
    broken = None     # (tag, names) of the newest complete release that has no MSI at all
    broken_key = None
    best_neutral = broken_neutral = False
    for rel in releases or []:
        if rel.get('draft'):
            continue
        v = tag_version(rel.get('tag_name'), channel)
        if v is None:
            continue
        neutral = is_neutral_tag(rel.get('tag_name'))
        # #32: vX.Y.Z and win-vX.Y.Z are ONE version. A usable v release replaces a usable
        # win-v one found earlier in the list (the API's order must not decide), but never the
        # other way round, and neither is offered when it is the installed version.
        if version_key(v) < best_key or (
                version_key(v) == best_key and not (best is not None and neutral and not best_neutral)):
            continue
        listed = list(rel.get('assets') or [])
        assets = {a.get('name'): a for a in listed if _uploaded(a)}
        names = asset_names(version_str(v), variant)
        msi = next((assets[n] for n in names if n in assets), None)
        sums = assets.get(sums_name(variant))
        if msi is None and sums is not None and not any(a.get('name') in names for a in listed):
            # complete, yet no MSI under either name (an MSI still uploading is in `listed`)
            if (broken_key is None or version_key(v) > broken_key
                    or (version_key(v) == broken_key and neutral and not broken_neutral)):
                broken, broken_key, broken_neutral = (rel['tag_name'], names), version_key(v), neutral
            continue
        if msi is None or sums is None:
            continue
        best = Update(version_str(v), rel['tag_name'], rel.get('html_url', ''), msi, sums)
        best_key, best_neutral = version_key(v), neutral
    if best is None and broken is not None:
        tag, names = broken
        if variant == APPIMAGE_VARIANT:
            raise UpdateError(translate('updater', 'Release {tag} has no AppImage ({names})').format(
                tag=tag, names=' / '.join(names)))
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
        for block in iter(lambda: f.read(HASH_CHUNK), b''):
            h.update(block)
    return h.hexdigest()


def _not_in_sums(name, sums_file=SUMS_NAME):
    return translate('updater', 'SHA256SUMS.txt does not list {name}').format(
        name=name).replace(SUMS_NAME, sums_file)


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
            e.close()                       # a 304 (#233) or an error: its body is not read
            raise HttpStatusError(
                translate('updater', 'GitHub answered {reason}').format(reason=_safe_reason(e)),
                e.code, any(k.lower() == 'authorization' for k in headers)) from None
        except (urllib.error.URLError, OSError) as e:
            raise ConnectionFailed(translate('updater', 'Cannot connect to GitHub ({reason})').format(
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
    """'q8_0' / 'f16' / 'app' from models/variant.txt, which ci.py stage writes ('appimage' in the
    Linux AppImage, packaging/linux/); None if unknown."""
    try:
        with open(os.path.join(install_dir, 'models', 'variant.txt'), encoding='utf-8-sig') as f:
            v = f.read().strip()
    except OSError:
        return None
    return v if v in VARIANTS or v == APPIMAGE_VARIANT else None


def updates_dirs(environ=None):
    """
    Every folder an update's files may be in, the one in use first (#44, A12): the updates folder
    of %LOCALAPPDATA%\\WhisperWriter (~/.cache/WhisperWriter elsewhere), or of the new-name folder
    where only that exists (app_paths.app_dir_candidates). An installed program's helper
    writes last-update.json into ITS updates folder, which may be the other one.
    The Linux AppImage (#33) has one, in its own data folder.
    """
    from whispernib import app_paths
    environ = os.environ if environ is None else environ
    if app_paths.is_appimage_build(environ):
        return [os.path.join(app_paths.user_data_dir(environ), 'updates')]
    base = environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), '.cache')
    return [os.path.join(folder, 'updates') for folder in app_paths.local_data_dir_candidates(base)]


def updates_dir(environ=None):
    """The updates folder in use and the one downloads go to: updates_dirs()[0]."""
    return updates_dirs(environ)[0]


def availability(frozen, build_info, variant):
    """(enabled, reason). The reason is what the log says when the updater is off.
    No token is needed (#44: the release repository is public)."""
    if not frozen:
        return False, 'not a frozen build'
    if parse_version(build_info.get('version')) is None:
        return False, 'build version unknown'
    if variant not in (*VARIANTS, APPIMAGE_VARIANT):
        return False, 'installed variant unknown'
    return True, 'enabled'


def can_update(frozen=None):
    """Whether this program can replace itself (#314: the settings window offers the Updates
    settings then): `from_environment`'s answer, without making an Updater. Reads two small
    files of the bundle. Not run from source, and not the portable package on Windows."""
    from whispernib import app_paths
    frozen = app_paths.is_frozen(frozen)
    return availability(frozen, load_build_info(app_paths.bundle_dir(frozen)),
                        installed_variant(app_paths.install_dir(frozen)))[0]


# --- the updater ----------------------------------------------------------------------------

class LimitedProgress:
    """
    Passes `progress(done, total)` on at most every REPORT_INTERVAL_S, however small the reads are
    (#143): every report crosses to the GUI thread as a signal, and a fast line reads thousands
    of blocks a second. The first value goes through at once; `finish()` sends the last one, so a
    complete download is always reported as complete. `progress` may be None.
    """

    def __init__(self, progress, clock=time.monotonic):
        self._progress, self._clock = progress, clock
        self._held = self._next = None

    def __call__(self, *value):
        self._held = value
        now = self._clock()
        if self._next is None or now >= self._next:
            self._next = now + REPORT_INTERVAL_S
            self.finish()

    def finish(self):
        value, self._held = self._held, None
        if value is not None and self._progress is not None:
            self._progress(*value)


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

    def _open(self, url, accept, timeout=30, source=None, extra=None):
        """
        open_url() with the token (when `source` -- default, the one that answered last -- takes
        it); when GitHub rejects the token itself (401 or 403 on a
        request that carried it) the request is made once more WITHOUT the Authorization
        header and that answer is used as if it were the first (issue #39: the token in a
        build expires, and the releases of a public repository need none). One log line, never
        the token. If the token-less request fails too, its error is the one raised.
        `extra` headers (#233: If-None-Match / If-Modified-Since) go along, redirects included.
        """
        headers = self._headers(accept, source or self.source)
        headers.update(extra or {})
        try:
            return open_url(url, headers, self.opener, timeout=timeout)
        except HttpStatusError as e:
            if e.code not in TOKEN_REJECTED or not e.had_token:
                raise
            self.log(f'updater: update token rejected ({e.code}); retrying without it')
        anonymous = {k: v for k, v in headers.items() if k.lower() != 'authorization'}
        return open_url(url, anonymous, self.opener, timeout=timeout)

    def _get_json(self, path, source=None, cache=None, how=None):
        url = f'{self.api_base}{path}'
        if cache is None:
            with self._open(url, 'application/vnd.github+json', source=source) as r:
                return json.loads(r.read().decode('utf-8'))
        return json.loads(self._get_cached(url, source, cache, how))

    def _get_cached(self, url, source, cache, how):
        """
        The body of `url` through `cache` (models.ResponseCache, #233): a conditional request
        with the stored ETag / Last-Modified; a 304 answers with the stored body, so does a
        failure to reach GitHub at all (logged; `how`, a list, gets 'offline'). An HTTP error
        GitHub did answer with is raised as always: a stored copy does not hide a 404.
        """
        from whispernib import models
        how = [] if how is None else how
        entry = cache.get(url)
        try:
            with self._open(url, 'application/vnd.github+json', source=source,
                            extra=models.conditional_headers(entry)) as r:
                body = r.read().decode('utf-8')
                headers = getattr(r, 'headers', None) or {}
                etag, modified = headers.get('ETag'), headers.get('Last-Modified')
        except HttpStatusError as e:
            if e.code != NOT_MODIFIED or entry is None:
                raise
            cache.count('not_modified')
            how.append('not_modified')
            return entry['body']
        except UpdateError as e:
            if entry is None:
                raise
            self.log(f'updater: GitHub could not be reached ({e}); using the stored copy')
            cache.count('offline')
            how.append('offline')
            return entry['body']
        json.loads(body)                    # never store what cannot be read back
        cache.put(url, body, etag, modified)
        cache.count('fetched')
        how.append('fetched')
        return body

    def _first_answer(self, path_of, cache=None, how=None):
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
                data = self._get_json(path_of(source), source, cache, how)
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
        """(Update or None, [v / win-v release tags this channel sees]). Raises UpdateError."""
        self.log(f'updater: checking {", ".join(s.repo for s in self.sources)} releases (installed {self.installed}, '
                 f'{self.variant}, fetching {self.fetch_variant}, channel {self.channel})')
        releases = self.list_releases()
        tags = [r.get('tag_name') for r in releases if tag_version(r.get('tag_name'), self.channel)]
        update = pick_update(releases, self.installed, self.fetch_variant, self.channel)
        self.log(f'updater: {len(releases)} releases, release tags {tags}; '
                 + (f'newer: {update.version} ({update.msi.get("name")}, {update.size} bytes)'
                    if update else 'up to date'))
        return update, tags

    def release_by_tag(self, tag, cache=None, how=None):
        """The GitHub release JSON of `tag` (the models release, src/whispernib/models.py).
        With a `cache` (#233) a conditional request; see _get_cached."""
        release = self._first_answer(
            lambda s: f'/repos/{s.repo}/releases/tags/{urllib.parse.quote(tag)}', cache, how)
        if not isinstance(release, dict):
            raise UpdateError(translate('updater', 'GitHub returned a release of the wrong shape'))
        return release

    def _asset_url(self, asset):
        return f'{self.api_base}/repos/{self.repo}/releases/assets/{asset["id"]}'

    def open_asset(self, asset, extra=None):
        """The open response of a release asset's bytes (redirects followed by hand, so the
        token never reaches the storage host). Callers use it as a context manager. `extra`
        headers go along to the storage host too (its ETag makes a 304 possible, #233)."""
        return self._open(self._asset_url(asset), 'application/octet-stream', timeout=60,
                          source=self.source, extra=extra)

    def _open_asset(self, asset):
        return self.open_asset(asset)

    def _sums_text(self, asset):
        with self.open_asset(asset) as r:
            return r.read(1 << 20).decode('utf-8', 'replace')

    def fetch_sums(self, update):
        return self._sums_text(update.sums)

    def fetch_verified(self, asset, sums_asset, final, need, progress=None, cancel=None,
                       disk_usage=shutil.disk_usage, verified=None):
        """
        Download a release asset to `final`, verify it against the SHA256SUMS.txt asset and
        return `final`. The bytes go to <final>.part and are renamed in one step after the
        SHA-256 matched. Raises Cancelled or UpdateError (never carrying the token); a failed
        or cancelled download leaves no partial file and does not touch an existing `final`.
        `need` is the free space (bytes) the folder must have before anything is requested.
        `verified(final, sha256)` is called once the file is in place (#233: the model list
        records the digest, so a fresh download is never hashed again).
        """
        folder = os.path.dirname(final)
        name = asset['name']
        part = final + '.part'
        size = int(asset.get('size') or 0)
        check_disk_space(folder, need, disk_usage)
        sums_text = self._sums_text(sums_asset)
        sums_file = sums_asset.get('name') or SUMS_NAME
        if name not in parse_sums(sums_text):
            raise UpdateError(_not_in_sums(name, sums_file))
        self.log(f'updater: downloading {name} ({size} bytes) to {folder}')
        done, report = 0, LimitedProgress(progress)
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
                    report(done, total)
            report.finish()
            if size and done != size:
                # the one way a download's size is written (#143); imported here, where it is needed:
                # the command line paths of this module load no widgets
                from fomantic_qt.contrib.download import format_progress
                self.log(f'updater: the download ended after {done} of {size} bytes')
                raise UpdateError(translate('updater', 'Incomplete download: {progress}').format(
                    progress=format_progress(done, size)))
            digest = verify_sha256(part, sums_text, name)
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
        self.log(f'updater: {name} downloaded and verified against {sums_file}')
        if verified is not None:
            verified(final, digest)
        return final

    def fetch_resumable(self, asset, sums_asset, final, slack, **kw):
        """`fetch_verified` for a model (#274): a connection that breaks is taken up again, and
        what came stays beside `final` for the next time. The rules and the other arguments are
        resumable.Download's."""
        from whispernib import resumable
        return resumable.Download(self, asset, sums_asset, final, slack, **kw).run()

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
    """Raise DiskError (with the sizes, in the interface language) unless the disk of `folder`
    has `need` bytes free."""
    free = disk_usage(folder).free
    if free < need:
        raise DiskError(translate(
            'updater', 'Not enough disk space: about {need} GB is needed, the disk of '
                       '{folder} has only {free} GB left').format(
                need=f'{need / 1e9:.1f}', folder=folder, free=f'{free / 1e9:.1f}'), full=True)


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
    from whispernib import app_paths
    frozen = app_paths.is_frozen(frozen)
    bundle = app_paths.bundle_dir(frozen)
    info = load_build_info(bundle)
    variant = installed_variant(app_paths.install_dir(frozen))
    enabled, reason = availability(frozen, info, variant)
    if not enabled:
        log(f'updater: disabled ({reason})')
        return None, reason
    channel = normalize_channel(channel)
    log(f'updater: enabled (installed {info["version"]}, variant {variant}, channel {channel})')
    # the app-only MSI is what an update fetches, whichever MSI is installed (rc.5 item 22);
    # the AppImage fetches the AppImage (#33)
    fetch = variant if variant == APPIMAGE_VARIANT else APP_VARIANT
    return Updater(None, info['version'], variant, log=log, channel=channel,
                   fetch_variant=fetch), reason


def client_from_environment(log=print, frozen=None):
    """
    (Updater or None, reason): the GitHub client the model download uses -- the same tokenless
    sources as the updater, but needing nothing else: no version, no installed variant.

    A source run gets one too (#154). The frozen-only gate came from rc.5, when the client needed
    the update token the bundle carried; no build has carried one since #44, and a model list
    only READS the public models releases. The program's own update is a different door and
    stays shut on a source run: `from_environment` / `availability` still say 'not a frozen
    build', and nothing hands this client to the update controller.
    """
    from whispernib import app_paths
    frozen = app_paths.is_frozen(frozen)
    info = load_build_info(app_paths.bundle_dir(frozen))
    return Updater(None, info.get('version') or '0.0.0', installed_variant(
        app_paths.install_dir(frozen)) or APP_VARIANT, log=log,
        fetch_variant=APP_VARIANT), 'enabled'


def token_state(frozen=None):
    """'present' / 'absent' for --selftest; never the value. No build ships a token since
    0.2.2, and nothing reads one: CI asserts 'absent' so a token file cannot slip back in."""
    from whispernib import app_paths
    return 'present' if load_token(app_paths.bundle_dir(frozen)) else 'absent'


# --- installing: msiexec, started by the app itself, which then ends (#77) ------------------

def system32_dir(environ=None, platform=None):
    """
    The Windows system folder msiexec.exe is taken from, never a PATH lookup. On Windows it is
    asked of the kernel (GetSystemDirectoryW), so an altered environment cannot redirect it;
    elsewhere (the unit tests) it is %SystemRoot%\\System32 from `environ`.
    """
    platform = sys.platform if platform is None else platform
    if platform == 'win32' and environ is None:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    environ = os.environ if environ is None else environ
    root = environ.get('SystemRoot') or environ.get('WINDIR') or 'C:\\Windows'
    return root.rstrip('\\/') + '\\System32'


def install_command(msi, log_path, system_dir=None):
    """
    The msiexec argv of an in-app update: a per-user install (no UAC) with the passive UI (its
    progress window is visible, it asks nothing), no reboot, a verbose log, and the public
    property that makes the MSI start the installed program once it succeeded. Each item is one
    argument; subprocess quotes a path with spaces.
    """
    msiexec = (system_dir or system32_dir()).rstrip('\\/') + '\\msiexec.exe'
    return [msiexec, '/i', msi, '/passive', '/norestart', '/l*v', log_path,
            f'{RELAUNCH_PROPERTY}=1']


def installer_present(argv):
    """Whether argv[0] (msiexec.exe) exists: checked before anything is released."""
    return os.path.isfile(argv[0])


def installer_needs_elevation(frozen=None, platform=None, executable=None, system=None,
                              winreg=None):
    """#159: 「以系統管理員身分執行」 is on (the RUNASADMIN layer on this exe) but this process is
    not elevated (turned on since the start, or the UAC prompt was refused). msiexec started from
    here would be unelevated, and its relaunch of the program (a CreateProcess) then fails with
    ERROR_ELEVATION_REQUIRED (740, measured on the Windows test machine): the update would end with
    no program running. Then msiexec itself is started elevated, which the next start would ask
    for anyway."""
    if (platform or sys.platform) != 'win32' or not (getattr(sys, 'frozen', False) if frozen is None else frozen):
        return False
    from whispernib import run_as_admin
    system = system if system is not None else run_as_admin.default_system()
    if system is None:
        return False
    try:
        return (run_as_admin.layer_set(executable or sys.executable, winreg)
                and not system.own_elevated())
    except OSError:
        return False


# --- #164: refuse an update that Windows Installer is set up to refuse -------------------------
#
# Windows Installer ends such an install at once with error 1625 (ERROR_INSTALL_PACKAGE_REJECTED,
# "This installation is forbidden by system policy"), before anything of the package runs. By then
# this program has released everything and ended (install_and_exit), the MSI's relaunch action
# never runs, and nothing starts the old version again. So the policies that cause it are read
# BEFORE anything is downloaded or released, and the update is refused with the reason while the
# program keeps running. Only what Microsoft documents as blocking this installation is refused;
# anything unreadable or unknown lets the update go on as before.
#
# All keys are REG_DWORD under HKLM\Software\Policies\Microsoft\Windows\Installer
# (https://learn.microsoft.com/en-us/windows/win32/msi/disablemsi,
#  https://learn.microsoft.com/en-us/windows/win32/msi/disableuserinstalls,
#  https://learn.microsoft.com/en-us/windows/win32/msi/alwaysinstallelevated;
#  error 1625: https://learn.microsoft.com/en-us/windows/win32/msi/error-codes):
#   DisableMSI = 2          the installer is always disabled: "No installs are allowed".
#   DisableMSI = 1          disabled for unmanaged applications: "Non-elevated per-user
#                           installations are blocked. Per-user elevated and per-machine installs
#                           are allowed". Our MSI is per-user (Scope="perUser"), so this blocks it
#                           unless msiexec runs elevated: this process is elevated, msiexec is
#                           started elevated (installer_needs_elevation), or AlwaysInstallElevated
#                           is 1 under both HKLM and HKCU (then every install is elevated).
#   DisableUserInstalls = 1 "An attempt to perform an installation in the per-user installation
#                           context causes the installer to display an error message and stops the
#                           installation": elevated or not.
# DisableMSI's documented default (a missing value) is "all install operations are allowed" on
# every Windows this program runs on (the value's other default is for Windows Server before 2012).
INSTALLER_POLICY_KEY = r'Software\Policies\Microsoft\Windows\Installer'


def read_installer_policy(hive, name, winreg=None):
    """The REG_DWORD policy `name` of `hive` ('HKLM' or 'HKCU') under INSTALLER_POLICY_KEY, or
    None when it is absent, not a DWORD or cannot be read."""
    if winreg is None:
        import winreg  # noqa: PLC0415 - Windows-only module
    root = winreg.HKEY_LOCAL_MACHINE if hive == 'HKLM' else winreg.HKEY_CURRENT_USER
    try:
        with winreg.OpenKey(root, INSTALLER_POLICY_KEY, 0, winreg.KEY_READ) as key:
            value, kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    return value if kind == winreg.REG_DWORD and isinstance(value, int) else None


def installer_policy_block(read, elevated):
    """The policy that makes Windows Installer refuse our per-user MSI ('DisableMSI=2' ...), or
    None. `read(hive, name)` gives a policy value or None; `elevated`: whether msiexec runs
    elevated (see above)."""
    if read('HKLM', 'DisableMSI') == 2:
        return 'DisableMSI=2'
    if read('HKLM', 'DisableUserInstalls') == 1:
        return 'DisableUserInstalls=1'
    if read('HKLM', 'DisableMSI') == 1 and not elevated:
        if not (read('HKLM', 'AlwaysInstallElevated') == 1
                and read('HKCU', 'AlwaysInstallElevated') == 1):
            return 'DisableMSI=1'
    return None


def check_installer_allowed(elevated=None, platform=None, winreg=None, frozen=None, system=None):
    """Raise UpdateError naming the policy when Windows Installer would refuse the update (#164).
    Windows only, and only for the frozen program (the one that updates itself). `elevated` is
    whether msiexec will run elevated; None works it out: this process is elevated, or msiexec
    will be started elevated (installer_needs_elevation). When that cannot be told, the update
    is not refused."""
    if (platform or sys.platform) != 'win32':
        return
    if not (getattr(sys, 'frozen', False) if frozen is None else frozen):
        return
    if elevated is None:
        try:
            from whispernib import run_as_admin
            system = system if system is not None else run_as_admin.default_system()
            elevated = (system is None or bool(system.own_elevated())
                        or installer_needs_elevation(frozen=True, platform='win32',
                                                     system=system, winreg=winreg))
        except Exception:   # noqa: BLE001 -- unknown: do not refuse what may work
            elevated = True
    blocked = installer_policy_block(lambda hive, name: read_installer_policy(hive, name, winreg),
                                     elevated)
    if blocked:
        print(f'updater: Windows Installer is forbidden by policy ({blocked}); no update')
        raise UpdateError(translate(
            'updater', 'Windows policy on this computer forbids installing programs ({policy}). '
                       'Ask whoever manages it to allow the installation, then update again'
        ).format(policy=blocked))


def check_package(msi):
    """Raise UpdateError when Windows Installer cannot open the downloaded file (#211): it was checked
    against its SHA-256, but an antivirus program can have taken it away or locked it since."""
    code = msi_ready.package_error(msi)
    if code:
        print(f'updater: Windows Installer cannot open {msi} (error {code}); no update')
        raise UpdateError(translate(
            'updater', 'Windows cannot open the downloaded installation file (error {code}). An '
                       'antivirus program may have locked or removed it. Try again, or download the '
                       'MSI from the releases page and open it yourself').format(code=code))


class _ShellStarted:
    """What launch_installer returns when the shell gives no process: nothing to ask (`poll`)."""
    pid = '?'


def launch_installer(argv, popen=None, elevate=False, system=None):
    """Start msiexec detached from this process (which ends right after). Returns the Popen, or what
    stands for it after a start through the shell (its `poll()` may be missing: _ShellStarted).

    #100: msiexec starts at normal priority whatever class this process has; the program its MSI
    custom action relaunches inherits msiexec's class, so it starts at normal too.

    elevate (#159, installer_needs_elevation): through ShellExecuteEx with the `runas` verb (one UAC
    prompt); a refused prompt raises OSError like a failed start.
    """
    import subprocess
    if elevate:
        from whispernib import run_as_admin
        system = system if system is not None else run_as_admin.default_system()
        return system.shell_start(argv[0], subprocess.list2cmdline(argv[1:]), None,
                                  verb='runas') or _ShellStarted()
    from whispernib.process_priority import NORMAL_PRIORITY_CLASS
    base = getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | NORMAL_PRIORITY_CLASS
    breakaway = 0x01000000   # CREATE_BREAKAWAY_FROM_JOB: survive a job the app may sit in
    popen = popen or subprocess.Popen
    kwargs = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, close_fds=True)
    try:
        return popen(argv, creationflags=base | breakaway, **kwargs)
    except OSError:
        if not os.path.isfile(argv[0]):
            raise
        # The job (if any) forbids breakaway; the app is not in a kill-on-close job of
        # its own (win_job assigns only whisper-server), so plain detaching is enough.
        return popen(argv, creationflags=base, **kwargs)


def hard_exit(code=0):
    """
    End this process now: flush what was printed and logged, then os._exit -- no Python
    finalisation, no thread joins, no Qt teardown, so nothing can keep a file of the install
    dir open while msiexec starts (see the module docstring).
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except (OSError, ValueError):
            pass
    try:
        import logging
        logging.shutdown()
    except Exception:   # noqa: BLE001 -- nothing may stop the exit
        pass
    os._exit(code)


def pending_path(dest_dir):
    return os.path.join(dest_dir, PENDING_FILE)


def write_pending(dest_dir, version, installed, msi, msi_log, now=None):
    """
    Record the update about to start, BEFORE msiexec runs: the version being installed, the
    one running now, the MSI and msiexec's log. The next start decides the outcome from it
    (pending_outcome). Written to a temporary name and renamed, so it is never half there.
    """
    os.makedirs(dest_dir, exist_ok=True)
    data = {'version': version, 'from_version': installed, 'msi': msi, 'msi_log': msi_log,
            'started': time.time() if now is None else now}
    path = pending_path(dest_dir)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)
    return path


def note_exit_code(dest_dir, code):
    """Add msiexec's exit code to the record: this process saw it, and there may be no log (1622)."""
    path = pending_path(dest_dir)
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    data['exit_code'] = code
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(path + '.tmp', path)


def drop_pending(dest_dir):
    _remove(pending_path(dest_dir))


# The final status lines of a verbose msiexec log, the later one wins: the MsiInstaller event
# text ("... Installation success or error status: 1603.") and the engine's own return code.
_LOG_STATUS_RES = (re.compile(r'Installation success or error status:\s*(\d+)'),
                   re.compile(r'MainEngineThread is returning (\d+)'))


def read_msiexec_log(path):
    """The text of msiexec's verbose log: UTF-16 with a BOM on current Windows, ANSI before."""
    with open(path, 'rb') as f:
        raw = f.read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16', 'replace')
    return raw.decode('utf-8', 'replace')


def msiexec_log_status(path):
    """msiexec's final status from its verbose log, or None when there is no log or it has no final
    status yet."""
    try:
        return msiexec_log_status_text(read_msiexec_log(path))
    except (OSError, TypeError):
        return None


def msiexec_log_status_text(text):
    """The last final status in a decoded msiexec log, or None."""
    found = [(m.start(), int(m.group(1))) for rx in _LOG_STATUS_RES for m in rx.finditer(text)]
    return max(found)[1] if found else None


def check_nothing_queued(folder):
    """Raise UpdateError while Windows still has to replace or delete a file of the install
    `folder` at its next restart (#130). Reads the registry: never on the GUI thread.

    This holds after install_files.repair() too (#133), although the queue is harmless then. The
    repaired waiting file is a copy of the version installed NOW: an update would make it the old
    version again, and the restart would put that over the new one. Repairing again at the new
    version's first start would leave a gap (a shutdown before it, or a start that never comes)
    in which a restart breaks the program. Waiting for the restart has no gap: it empties the
    queue, and it is safe because of the repair. Where it is not safe, the error is RestartBreaks,
    which does not ask for the restart."""
    operations = install_files.read_operations()
    queued = install_files.queued_here(operations, folder)
    if queued:
        print(f'updater: {len(queued)} operations on the install folder wait for a restart')
        files, repairable = install_files.restart_outlook(folder, operations)
        if files:
            raise RestartBreaks(files, repairable)
        raise UpdateError(translate(
            'updater', 'Windows still has to finish an earlier installation the next time it '
                       'restarts. Restart Windows first, then update'))


def say(line, log=print):
    """`log(line)` where a line that cannot be written may stop nothing: between the release and the
    end of the process. The Windows program prints into a file, and its disk can be full."""
    with contextlib.suppress(Exception):
        log(line)


class StepTimes:
    """
    The time each step of an update takes, in the log (#250): from the last downloaded byte to
    msiexec's start nothing but words is on the screen, and how long that lasts depends on the
    computer (a slow disk, an antivirus that reads the MSI, a program that holds a file). A user
    who waits long can send these lines. `done(what)` ends a step. Plain Python, used by one thread
    after the other.
    """

    def __init__(self, clock=time.monotonic, log=print):
        self._clock, self._log = clock, log
        self.begin()

    def begin(self):
        self._first = self._last = self._clock()

    def done(self, what):
        now = self._clock()
        self._log(f'updater: step: {what}: {now - self._last:.2f} s '
                  f'({now - self._first:.2f} s in all)')
        self._last = now


# The steps of install_and_exit, as `on_step(step, programs)` gets them. FILES comes only when
# another program holds a file; `programs` are the names of those that do.
STEP_RELEASE, STEP_FILES, STEP_START = 'release', 'files', 'start'


def check_files_free(folder, children_too=True, timeout=FILES_FREE_WAIT_S, on_wait=None):
    """
    Raise UpdateError, naming them, when other programs still use files of the install `folder`
    after `timeout` seconds (#130): msiexec would leave such a file to the next restart. With
    children_too False our own child processes (whisper-server) are not counted, for the check
    made while the program still runs; with True they must be gone, and one that outlived its
    release is ended first. `on_wait(names)` is called when it has to wait, and for whom.
    """
    children = install_files.own_children(folder) if sys.platform == 'win32' else []
    ignore = [child.pid for child in children]
    if children_too:
        ignore = []
        for child in children:
            try:
                child.kill()
            except Exception as e:     # noqa: BLE001 -- already gone, mostly; the wait decides
                print(f'updater: could not end pid {child.pid}: {type(e).__name__}')
    more = {} if on_wait is None else {'on_wait': on_wait}
    users = install_files.wait_until_free(folder, timeout, ignore=ignore, **more)
    if users:
        print(f'updater: the install folder is still in use by {users}')
        raise UpdateError(translate(
            'updater', 'Other programs still use files of WhisperNib: {programs}. Close them, '
                       'then update again').format(programs=', '.join(users)))


def pending_outcome(pending, installed, now=None, log_status=msiexec_log_status, failed=False):
    """
    A result like the old helper's ({'version', 'exit_code'}) for a pending update, or None
    while it cannot be decided yet (keep the file):

      the running program is the version being installed  -> success (exit_code 0, or the log's
                                                             3010 / 1641: a restart is needed)
      the record has msiexec's exit code (note_exit_code)  -> that code
      msiexec's log has a final status                     -> that status
      `failed`: the MSI started this program because the
      update failed (UPDATE_FAILED_FLAG)                   -> failure, status unknown ('?')
      neither, and the update started PENDING_STALE_S ago  -> failure, status unknown ('?')
      neither, and it started less long ago                -> None (msiexec may still run)

    The installed version decides first: the MSI starts the new program before msiexec writes
    its last log lines, so a successful update is often read before its log is complete.
    """
    version = pending.get('version') or '?'
    code = log_status(pending.get('msi_log'))
    if installed and installed == pending.get('version'):
        return {'version': version, 'exit_code': code if code in RESTART_CODES else 0}
    if isinstance(pending.get('exit_code'), int):
        return {'version': version, 'exit_code': pending['exit_code']}
    if code is not None:
        return {'version': version, 'exit_code': code}
    if failed:
        return {'version': version, 'exit_code': '?'}
    now = time.time() if now is None else now
    try:
        started = float(pending.get('started'))
    except (TypeError, ValueError):
        started = 0.0
    if now - started < PENDING_STALE_S:
        return None
    return {'version': version, 'exit_code': '?'}


def _never_began(proc, msi_log, stop):
    """msiexec's exit code when it ended without running our package, None in every other case and in
    every doubt; it may take as long as msiexec does (install_never_began limits it)."""
    while not stop.is_set():
        code = proc.poll()          # before the log: what an ended msiexec wrote is all there
        try:
            begun = SEQUENCE_BEGINS in read_msiexec_log(msi_log)
        except FileNotFoundError:   # not written yet, or never (1622)
            begun = False
        if begun:
            return None
        if code is not None:
            return None if code in (0, *RESTART_CODES) else code
        stop.wait(SEQUENCE_LOOK_S)
    return None


def install_never_began(proc, msi_log, limit=SEQUENCE_WAIT_S):
    """
    Stay until it is known who starts WhisperNib again (#211). msiexec's exit code when it ended before
    our package's sequence began (1618, 1625, 1601 ...): then nobody does but this process. None when
    the sequence has begun, after `limit` seconds, or when it cannot be told (no process to ask, a log
    that cannot be read): leave at once. The looking is on a thread of its own, so that nothing it
    waits for, a file or a process, can keep this process beyond the limit.
    """
    if getattr(proc, 'poll', None) is None:
        return None
    stop, found = threading.Event(), []

    def look():
        with contextlib.suppress(Exception):
            found.append(_never_began(proc, msi_log, stop))

    looker = threading.Thread(target=look, name='msiexec', daemon=True)
    looker.start()
    looker.join(limit)
    stop.set()
    return found[0] if found else None


def start_after_no_install(dest_dir, code, start_again=None):
    """Nothing was installed: record why, and start this version again as the package does after a
    failed update. Whether it started."""
    from whispernib import run_as_admin
    try:
        note_exit_code(dest_dir, code)
    except (OSError, ValueError) as e:      # the log may still say it
        say(f'updater: could not record the result: {type(e).__name__}')
    if start_again is None:
        if not getattr(sys, 'frozen', False):
            return False
        start_again = run_as_admin.start_again
    return start_again([UPDATE_FAILED_FLAG])


def _fresh_msi_log(log_dir):
    """(path, whether the old content is out of the way) of the log to give msiexec. A log that
    cannot be removed (another program holds it open) is left and the second name is taken (#355):
    in the old one, what an earlier installation wrote would be read as this one's."""
    first = os.path.join(log_dir, MSIEXEC_LOG_FILE)
    if _removed(first):
        return first, True
    second = os.path.join(log_dir, MSIEXEC_SECOND_LOG_FILE)
    return second, _removed(second)


def install_and_exit(msi, version, installed, dest_dir, log_dir=None, prepare_exit=None,
                     on_launch_failed=None, popen=None, exit_=hard_exit, log=print,
                     install_dir=None, elevate=None, on_step=None, before_start=None, times=None,
                     start_again=None):
    """
    The in-app update's last step, shared by the tray (update_ui.UpdateController.install) and
    the CI arm (cli_install_main): record pending-update.json, release everything that holds a
    file of the install dir (`prepare_exit`), start msiexec, end the process (`exit_`).

    It takes seconds (whisper-server has to end, another program may hold a file), so the tray
    runs it on a worker thread (#250). `exit_` is called right after msiexec has started, on that
    same thread: a detour over the GUI thread would come out of the time before InstallValidate.
    `on_step` is told each step (STEP_RELEASE ...); `before_start()` runs when nothing but the start
    of msiexec is left, and whatever it raises is only logged; `times` (StepTimes) logs the steps.
    When `prepare_exit` raises Cancelled (the user began something), nothing was released: the
    pending file is taken back and Cancelled goes on to the caller.

    Raises UpdateError, with nothing released, when msiexec.exe is missing, when a policy forbids
    the installation (check_installer_allowed, #164), when Windows Installer cannot open the package
    (check_package, #211) or the pending file or the log cannot be
    written: the program keeps running. When starting msiexec fails AFTER the release, whatever was
    raised, the pending file is removed and `on_launch_failed(error)` decides (the program is
    already half shut down; the tray quits normally). Never returns otherwise.

    With `install_dir`, msiexec is not started while another program, or a child of this one that
    outlived the release, still uses a file there (check_files_free, #130): its UpdateError goes
    to on_launch_failed as well.

    `elevate`: start msiexec elevated (#159); None asks installer_needs_elevation().

    After the start this process stays for a moment (install_never_began, at most SEQUENCE_WAIT_S):
    when msiexec ends without running our package, nobody else starts WhisperNib again, so it does
    that itself (`start_again(args)`, for tests; #211) and then ends. When that start fails,
    on_launch_failed gets the reason.
    """
    from whispernib import app_paths
    step = on_step or (lambda _step, _programs=(): None)
    times = times or StepTimes(log=log)
    log_dir = log_dir or app_paths.log_dir()
    msi_log = os.path.join(log_dir, MSIEXEC_LOG_FILE)
    argv = install_command(msi, msi_log)
    if not installer_present(argv):
        # the caller words it ("Could not start the installer (<this>)")
        raise UpdateError(f'{argv[0]} not found')
    if elevate is None:
        elevate = installer_needs_elevation()
    check_installer_allowed(elevated=True if elevate else None)     # #164: nothing released yet
    check_package(msi)                                              # #211: the same
    try:
        os.makedirs(log_dir, exist_ok=True)
        msi_log, fresh = _fresh_msi_log(log_dir)
        argv = install_command(msi, msi_log)
        write_pending(dest_dir, version, installed, msi, msi_log)
    except OSError as e:
        raise UpdateError(_safe_reason(e)) from None
    try:
        times.done('ready to install')
    except (OSError, ValueError) as e:      # a full disk: say no while the program still runs
        drop_pending(dest_dir)
        raise UpdateError(_safe_reason(e)) from None
    step(STEP_RELEASE)
    if prepare_exit is not None:
        try:
            prepare_exit()
        except Exception:
            drop_pending(dest_dir)      # nothing is being installed
            raise
    # The program cannot go on from here: it ends with msiexec running, or after on_launch_failed. So
    # every line is best effort (say), and whatever is raised is a start that failed.
    say('files released', times.done)
    try:
        if install_dir:
            check_files_free(install_dir, on_wait=lambda programs: step(STEP_FILES, programs))
            say('no other program uses a file', times.done)
        step(STEP_START)
        if before_start is not None:
            try:
                before_start()
            except Exception as e:      # noqa: BLE001 -- a notification must not stop an update
                say(f'updater: before the start of msiexec: {type(e).__name__}: {e}', log)
        proc = launch_installer(argv, popen=popen, elevate=elevate)
    except Exception as e:              # noqa: BLE001 -- see above
        drop_pending(dest_dir)
        say(f'updater: could not start msiexec: {e}', log)
        if on_launch_failed is not None:
            on_launch_failed(e)
        return None
    # msiexec replaces the files that this process holds: nothing may keep it from ending
    say('msiexec started', times.done)
    say(f'updater: msiexec pid {getattr(proc, "pid", "?")} installs {msi} '
        f'({installed} -> {version})', log)
    # a log with old content could hold the line that is looked for
    code = install_never_began(proc, msi_log) if fresh else None
    if code is not None:
        say(f'updater: msiexec ended with {code} before the installation began', log)
        failure = None
        try:
            started = start_after_no_install(dest_dir, code, start_again)
        except Exception as e:          # noqa: BLE001 -- said to the user below
            started, failure = False, f'{type(e).__name__}: {e}'
        if not started:
            say(f'updater: WhisperNib could not be started again: {failure}', log)
            drop_pending(dest_dir)      # it is said now
            if on_launch_failed is not None:
                on_launch_failed(UpdateError(translate(
                    'updater', 'Windows Installer ended with code {code}, and WhisperNib could not be '
                               'started again').format(code=code)))
            return None
    say('updater: this process ends now', log)
    exit_(0)
    return proc


def _removed(path):
    """Whether there is no file `path` (any more)."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        say(f'updater: could not remove {path}: {type(e).__name__}')
        return False
    return True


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


def _take_pending_file(dest_dir, installed, now, log_status, failed=False):
    """(result, modification time) of dest_dir's pending-update.json once it can be decided
    (the file is then removed); (None, 0) when there is none, or it must wait (kept). An
    unreadable file is removed."""
    path = pending_path(dest_dir)
    try:
        mtime = os.path.getmtime(path)
        with open(path, encoding='utf-8-sig') as f:
            pending = json.load(f)
    except FileNotFoundError:
        return None, 0
    except (OSError, ValueError):
        _remove(path)
        return None, 0
    if not isinstance(pending, dict):
        _remove(path)
        return None, 0
    result = pending_outcome(pending, installed, now=now, log_status=log_status, failed=failed)
    if result is not None:
        _remove(path)
    return result, mtime


def take_outcome(dest_dirs, installed, now=None, log_status=msiexec_log_status, failed=False):
    """
    The previous update's outcome for the next start, in the old helper's shape
    ({'version', 'exit_code'}, describe_result), or None.

    Both kinds of record are read in every updates folder (#44 A12): pending-update.json,
    which this program writes before msiexec (#77; decided by pending_outcome, kept while
    undecidable), and last-update.json, which the helper of an older installed program wrote.
    Every record read is removed; when several were there, the newest is reported.
    """
    if isinstance(dest_dirs, (str, bytes, os.PathLike)):
        dest_dirs = [dest_dirs]
    found = []
    for folder in dest_dirs:
        found.append(_take_pending_file(folder, installed, now, log_status, failed))
        found.append(_take_result_file(folder))
    found = [item for item in found if item[0] is not None]
    return max(found, key=lambda item: item[1])[0] if found else None


def describe_result(result):
    """(succeeded, message in the interface language) for an update outcome."""
    code = result.get('exit_code')
    version = result.get('version') or '?'
    if code == 0:
        return True, translate('updater', 'Updated to {version}.').format(version=version)
    if code in RESTART_CODES:
        return True, translate(
            'updater', 'Updated to {version}, but a file was in use and Windows replaces it only '
                       'when it restarts. Restart Windows now, and before any further '
                       'update.').format(version=version)
    if code == 1602:
        return False, translate(
            'updater', 'The update to {version} was cancelled; the current version stays in '
                       'use.').format(version=version)
    if code == -1:
        return False, translate(
            'updater', 'The update to {version} did not run: the program did not quit in '
                       'time.').format(version=version)
    return False, describe_failure(code, version)


def describe_failure(code, version):
    """Why the update to `version` did not happen, for msiexec's exit `code` ('?': unknown), and what
    the user can do."""
    if code == 1618:
        text = translate(
            'updater', 'The update to {version} did not begin: another installation was running on '
                       'this computer. The current version stays in use. Update again when it has '
                       'finished.')
    elif code == 1625:
        text = translate(
            'updater', 'The update to {version} did not begin: a policy on this computer forbids it. '
                       'The current version stays in use. Ask whoever manages the computer to allow '
                       'the installation.')
    elif code in (1601, 1631):
        text = translate(
            'updater', 'The update to {version} did not begin: the Windows Installer service cannot '
                       'be reached. The current version stays in use. Restart Windows, then update '
                       'again.')
    elif code in (1619, 1620):
        text = translate(
            'updater', 'The update to {version} did not begin: Windows could not open the '
                       'installation file. The current version stays in use. Update again: the file '
                       'is downloaded anew.')
    elif code == 1622:
        text = translate(
            'updater', 'The update to {version} did not begin: Windows could not write its log '
                       '{log}. The current version stays in use. Look whether the disk is full, then '
                       'update again.')
    elif code == '?':
        text = translate(
            'updater', 'The update to {version} failed, and Windows did not say why. The current '
                       'version stays in use. The log is {log} in the folder "Open log folder" '
                       'opens.')
    else:
        text = translate(
            'updater', 'The update to {version} failed (msiexec exit code {code}); the current '
                       'version stays in use. The log is {log} in the folder "Open log folder" '
                       'opens.')
    return text.format(version=version, code=code, log=MSIEXEC_LOG_FILE)


# --- CI dry run: WhisperNib.exe --update-check --report <json> ---------------------------

def cli_main(argv):
    """
    Check for an update with the build's own version; never download.
    Writes a JSON report (the windowed exe has no usable stdout). Exit 0 when the check
    ran or the updater is disabled, 2 when the check failed.
    """
    import argparse
    ap = argparse.ArgumentParser(prog='WhisperNib --update-check')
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


def cli_install_main(argv, exit_=hard_exit, popen=None):
    """
    CI only (packaging/windows/ci.py update-test, #77): the installed program's real install
    step on an MSI that is already on disk, so the update can be tested on Windows without the
    network.

        WhisperNib.exe --update-from-file <msi> --sums <SHA256SUMS.txt> --version <x.y.z>
                       --report <json>

    The MSI is verified against the sums file exactly as a download is (verify_sha256), then
    install_and_exit() runs as it does from the tray: pending-update.json, msiexec with the
    relaunch property, the process ends. Nothing here is a privilege: the same user can start
    msiexec on any MSI directly. The report (the windowed exe has no stdout) is written before
    msiexec starts; exit 2 when verification or the launch failed.
    """
    import argparse
    from whispernib import app_paths
    ap = argparse.ArgumentParser(prog=f'WhisperNib {CLI_INSTALL_FLAG}')
    ap.add_argument(CLI_INSTALL_FLAG, dest='msi', required=True)
    ap.add_argument('--sums', required=True)
    ap.add_argument('--version', required=True)
    ap.add_argument('--report', required=True)
    args = ap.parse_args(argv)
    msi = os.path.abspath(args.msi)
    installed = load_build_info(app_paths.bundle_dir()).get('version')
    report = {'pid': os.getpid(), 'msi': msi, 'version': args.version, 'installed': installed}

    def write_report(**extra):
        report.update(extra)
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)

    def failed(error):
        write_report(result='error', error=str(error))

    try:
        if parse_version(args.version) is None:
            raise UpdateError(f'not a version: {args.version!r}')
        with open(args.sums, encoding='utf-8-sig') as f:
            verify_sha256(msi, f.read(), os.path.basename(msi))
        install_dir = app_paths.install_dir()
        check_nothing_queued(install_dir)
        write_report(result='starting msiexec', pending=pending_path(os.path.dirname(msi)),
                     argv=install_command(msi, os.path.join(app_paths.log_dir(), MSIEXEC_LOG_FILE)))
        # the notification too (#250), so that the test covers what the tray's update does; the
        # program this ends in takes it away again
        from whispernib import update_toast
        notice = update_toast.Notice(f'Updating to {args.version}', 'CI', 'Close',
                                     os.path.dirname(msi))
        install_and_exit(msi, args.version, installed, os.path.dirname(msi),
                         on_launch_failed=failed, popen=popen, exit_=exit_,
                         install_dir=install_dir, before_start=notice.show)
    except (UpdateError, OSError) as e:
        failed(e)
    return 2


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
            with contextlib.suppress(Exception):    # a full disk: done() must be called all the same
                traceback.print_exc()   # code lines and the exception, no local values
            self.done(None, UpdateError(translate('updater', 'Update error ({error})').format(
                error=type(e).__name__)))
        else:
            self.done(result, None)
