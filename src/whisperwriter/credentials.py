# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the API key is kept (#48).

A key lives in the OS credential store -- Windows Credential Manager, or the Linux Secret
Service (GNOME Keyring, KWallet, KeePassXC) -- through `keyring`, one entry per server origin:
service `WhisperNib` (`WhisperNib-AppImage` in the Linux AppImage, #33), user name `api:<origin>` (origin(): lower-case scheme and host, the default
port and the path dropped), so switching the profile's `base_url` picks another key by itself.
Where no store is available the key goes to `<user data dir>/credentials.json`, created 0600 from
the first byte; Settings keeps saying so (backend() names the file).

Three rules the rest of the app relies on:

* **Nothing here waits unboundedly.** Every `keyring` call runs on a daemon thread with a
  KEYRING_TIMEOUT_S join (a locked GNOME Keyring that shows an unlock dialog must not hold up the
  UI). A timeout, or any error from the store, falls back to the file, and a store that timed out
  is left alone for BLOCKED_RETRY_S, so a locked keyring costs one wait, not one per call.
* **What was read back is what was written.** store() reads the value back and compares SHA-256
  digests before it reports anything stored; a mismatch raises CredentialWriteError and the caller
  keeps whatever it had (the plaintext `.env` is only deleted after this, credentials.migrate_dotenv).
* **A value never reaches a log, a message or an exception text.** Only the class name of a store
  failure is logged. (`keyrings.alt`, whose plain-text backends keyring would pick up without
  telling anyone, is not used and not wanted: the file fallback is this module's, so it can say
  so.)

Reads are cached for the life of the process (get() is on the dictation path: the first read of
an origin may wait for the store, every later one is a dict lookup). prefetch() warms the cache at
start-up; store() and delete() keep it current. A file entry always wins over the store's, because
a file entry exists only while it is newer than the store's (store() drops it once the store took
the value).

`keyring` is imported on first use, not at import: the module is imported by the dictation path
and by the diagnostics page, and neither should pay for it.
"""
import collections
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from urllib.parse import urlsplit

from whisperwriter import app_paths
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

_log = logging.getLogger(__name__)

SERVICE = 'WhisperNib'
# #33: the AppImage's own entries. With one name for both, removing a key in the AppImage being
# tried out would remove the source install's.
APPIMAGE_SERVICE = 'WhisperNib-AppImage'
FILE_NAME = 'credentials.json'
ENV_VAR = 'OPENAI_API_KEY'
EMPTY_MEANS = 'https://api.openai.com'       # the address an empty Base URL stands for
KEYRING_TIMEOUT_S = 5.0
BLOCKED_RETRY_S = 60.0
_SENDABLE = re.compile(r'[!-~]+')            # visible ASCII

# name: 'windows' | 'secret_service' | 'file' | 'other' (a store keyring found that is neither);
# path: the file, set for 'file' only
Backend = collections.namedtuple('Backend', 'name path')


class CredentialError(Exception):
    """A credential could not be read, written or removed. The text never holds a key."""


class CredentialWriteError(CredentialError):
    """A key could not be stored, or was not what was written when read back."""


_lock = threading.RLock()        # the file, the cache and the store state
_cache = {}                      # origin -> (key or None, Backend)
_forgotten = 0                   # how often cached keys were dropped; see _get (#136)
READ_ATTEMPTS = 3
_probe = None                    # (keyring object, kind) of the system store, or None
_probed = False
_blocked_until = 0.0


def reset():
    """Forget everything learned about the store and every cached key (tests; and a settings
    change that must re-probe)."""
    global _probe, _probed, _blocked_until
    with _lock:
        _forget()
        _probe, _probed, _blocked_until = None, False, 0.0


def reset_cache():
    """Forget the cached keys only."""
    _forget()


def _forget(origin_=None):
    """Drop the cached key of `origin_`, or every one, and make a read of the store that is under
    way now not count (`_get`)."""
    global _forgotten
    with _lock:
        if origin_ is None:
            _cache.clear()
        else:
            _cache.pop(origin_, None)
        _forgotten += 1


def service():
    """The store's service name of this kind of installation."""
    return APPIMAGE_SERVICE if app_paths.is_appimage_build() else SERVICE


def file_path():
    return os.path.join(app_paths.user_data_dir(), FILE_NAME)


def origin(base_url):
    """`https://Whisper.Example.com:443/v1/` -> `https://whisper.example.com`. An empty one is
    the OpenAI API's, as it is for a dictation (#355)."""
    parts = urlsplit((base_url or '').strip() or EMPTY_MEANS)
    scheme = (parts.scheme or '').lower()
    host = (parts.hostname or '').lower()
    if ':' in host:
        host = f'[{host}]'
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is not None and (scheme, port) not in (('http', 80), ('https', 443)):
        host = f'{host}:{port}'
    return f'{scheme}://{host}'


def _user(origin_):
    return f'api:{origin_}'


def _digest(value):
    return hashlib.sha256(value.encode('utf-8')).digest()


def _same(a, b):
    return a is not None and b is not None and hmac.compare_digest(_digest(a), _digest(b))


# --- the system store, always behind a timeout -------------------------------------------------

class _Timeout(Exception):
    pass


def _call(function, *args):
    """function(*args) on a daemon thread, waited for KEYRING_TIMEOUT_S at most."""
    box = {}

    def run():
        try:
            box['value'] = function(*args)
        except BaseException as exc:   # re-raised below, on the caller's thread
            box['error'] = exc

    thread = threading.Thread(target=run, name='credential-store', daemon=True)
    thread.start()
    thread.join(KEYRING_TIMEOUT_S)
    if thread.is_alive():
        raise _Timeout()
    if 'error' in box:
        raise box['error']
    return box.get('value')


def _kind(store):
    """'windows' / 'secret_service' / 'file' (a keyring that cannot store) / 'other'."""
    module = type(store).__module__
    name = type(store).__name__
    if module == 'keyring.backends.chainer':
        inner = list(store.backends)
        return _kind(inner[0]) if inner else 'file'
    if module in ('keyring.backends.fail', 'keyring.backends.null'):
        return 'file'
    if module == 'keyring.backends.Windows' or name == 'WinVaultKeyring':
        return 'windows'
    if module.startswith(('keyring.backends.SecretService', 'keyring.backends.libsecret')):
        return 'secret_service'
    try:
        if store.priority <= 0:
            return 'file'
    except Exception:
        return 'file'
    return 'other'


def _system_store():
    """(keyring object, kind) of a usable system store, or None (none exists, it timed out
    recently, or keyring is not importable)."""
    global _probe, _probed, _blocked_until
    with _lock:
        if time.monotonic() < _blocked_until:
            return None
        if _probed:
            return _probe
    try:
        import keyring
        store = _call(keyring.get_keyring)
        kind = _kind(store)
        found = (store, kind) if kind != 'file' else None
    except _Timeout:
        _log.warning('the credential store did not answer in %.0f s; using the file', KEYRING_TIMEOUT_S)
        with _lock:
            _blocked_until = time.monotonic() + BLOCKED_RETRY_S
        return None
    except Exception as exc:
        _log.info('no usable credential store (%s)', type(exc).__name__)
        found = None
    with _lock:
        _probe, _probed = found, True
    return found


def _no_store():
    """True when it is known that this computer has no system store; False while one that is
    there, or may be, is slow or left alone."""
    with _lock:
        return _probed and _probe is None


def _block(reason):
    global _blocked_until
    _log.warning('the credential store failed (%s); using the file', reason)
    with _lock:
        _blocked_until = time.monotonic() + BLOCKED_RETRY_S


def _write_and_read(store, user, key, seen=None):
    """(what the store held before, what it holds after writing `key`). `seen`, a dict: gets
    'previous' right before the write, for a caller that this never returns to; and no write is made
    any more once the caller has set 'given up' in it."""
    seen = {} if seen is None else seen
    previous = store.get_password(service(), user)
    if seen.get('given up'):
        return previous, None
    seen['previous'] = previous
    store.set_password(service(), user, key)
    return previous, store.get_password(service(), user)


def _set_back(store, user, previous):
    """Put back what a write that did not read back had replaced (#355): its caller reports a
    failure and goes on with the old key. Best effort, behind the same timeout."""
    try:
        if previous:
            _call(store.set_password, service(), user, previous)
        else:
            _call(store.delete_password, service(), user)
    except _Timeout:
        _block('timeout')
    except Exception as exc:        # the failure to report is the write's
        _log.warning('the credential store could not be set back (%s)', type(exc).__name__)


# --- the file fallback -------------------------------------------------------------------------

def _read_file(unreadable_raises=False):
    """The entries of credentials.json: {} when there is no file; None when it cannot be read as
    one (it is then left alone, never rewritten blindly). `unreadable_raises`: CredentialWriteError
    instead of None for a file that is there and cannot be read now, because it may hold an entry."""
    path = file_path()
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        _log.warning('credentials file unreadable (%s)', type(exc).__name__)
        if unreadable_raises and isinstance(exc, OSError):
            raise CredentialWriteError('the credentials file exists but cannot be read') from None
        return None
    entries = data.get('entries') if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        _log.warning('credentials file has an unexpected shape')
        return None
    return {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, str) and v}


def _write_file(entries):
    """Replace the file with `entries` (delete it when empty). The temporary file is created
    0600 and exclusively, so the secret is never in a more readable file, even for a moment."""
    path = file_path()
    if not entries:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    write_private_json(path, {'version': 1, 'entries': entries})


def write_private_json(path, data):
    """Replace `path` with `data` as JSON: written to a temporary file created 0600 and
    exclusively (O_EXCL), then renamed over `path`, so the content is never in a more readable
    file, not even for a moment, and a crash leaves the old file whole. Also used for the
    non-secret account details (app_sign_in), which have no reason to be world-readable either."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.tmp'
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
    try:
        descriptor = os.open(tmp, flags, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _drop_file_entry(user):
    with _lock:
        entries = _read_file(unreadable_raises=True)        # it may come back and win (#393)
        if entries and user in entries:
            del entries[user]
            _write_file(entries)


def _store_in_file(user, key):
    with _lock:
        entries = _read_file()
        if entries is None:
            raise CredentialWriteError('the credentials file exists but cannot be read')
        entries[user] = key
        try:
            _write_file(entries)
        except OSError as exc:
            raise CredentialWriteError(f'cannot write the credentials file ({type(exc).__name__})')
        if not _same((_read_file() or {}).get(user), key):
            raise CredentialWriteError('the credentials file does not hold what was written')


# --- the public surface ------------------------------------------------------------------------

def backend():
    """Where a key stored now would go."""
    found = _system_store()
    return Backend(found[1], None) if found else Backend('file', file_path())


def known_backend():
    """backend() without probing: None until something has asked the store (the start-up
    prefetch does), so a page that only reports where the key is never waits for it."""
    with _lock:
        if time.monotonic() < _blocked_until:
            return Backend('file', file_path())
        if not _probed:
            return None
        found = _probe
    return Backend(found[1], None) if found else Backend('file', file_path())


def sendable(key):
    """`key` without the white space around it, or None when there is none or an HTTP header cannot hold
    it (a line break, a space or a character that is not ASCII inside).

    Every key that this module takes in or hands out goes through here (#383): the HTTP library refuses
    such a header and repeats it, with the key, in its exception and in its debug log."""
    key = key.strip() if isinstance(key, str) else ''
    return key if _SENDABLE.fullmatch(key) else None


def _read_key(key):
    """A key as it was read, as sendable() gives it; one that cannot be sent is told, not shown."""
    clean = sendable(key)
    if key and clean is None:
        _log.warning('the stored API key has a character that cannot be sent; it is not used')
    return clean


def store(base_url, key):
    """Keep `key` for the server at `base_url`; returns the Backend that holds it. Raises
    CredentialWriteError when it cannot be sent (sendable), could not be stored or did not read back
    the same."""
    key = sendable(key)
    if key is None:
        raise CredentialWriteError('the key is empty or has a character that cannot be sent '
                                   '(a space, a line break, or one that is not ASCII)')
    origin_ = origin(base_url)
    user = _user(origin_)
    found, seen = _system_store(), {}
    if found is not None:
        store_, kind = found
        try:
            previous, stored = _call(_write_and_read, store_, user, key, seen)
        except _Timeout:
            seen['given up'] = True
            _block('timeout')
        except Exception as exc:
            _block(type(exc).__name__)
        else:
            if not _same(stored, key):
                _set_back(store_, user, previous)
                raise CredentialWriteError('the credential store did not return what was written')
            try:
                _drop_file_entry(user)
            except OSError as exc:      # the old key stays in the file, and that one is used (#389)
                _set_back(store_, user, previous)
                raise CredentialWriteError(
                    f'cannot write the credentials file ({type(exc).__name__})') from None
            except CredentialWriteError:    # the same for a file that cannot be read (#393)
                _set_back(store_, user, previous)
                raise
            with _lock:
                _cache[origin_] = (key, Backend(kind, None))
            return Backend(kind, None)
    try:
        _store_in_file(user, key)
    except CredentialWriteError:
        if 'previous' in seen:          # the store may have the new key although it failed (#389)
            _set_back(found[0], user, seen['previous'])
        raise
    used = Backend('file', file_path())
    with _lock:
        _cache[origin_] = (key, used)
    return used


def _lookup(origin_):
    """(key or None, Backend) read from the file, then the store; not cached."""
    user = _user(origin_)
    entries = _read_file() or {}
    if entries.get(user):
        return _read_key(entries[user]), Backend('file', file_path())
    found = _system_store()
    if found is None:
        # a store that was slow, or failed a moment ago, is asked again later (#355): "no key" is
        # remembered only when there is no store to hold one
        return None, (Backend('file', file_path()) if _no_store() else None)
    store_, kind = found
    try:
        value = _call(store_.get_password, service(), user)
    except _Timeout:
        _block('timeout')
        return None, None
    except Exception as exc:
        _log.info('credential store read failed (%s)', type(exc).__name__)
        return None, None
    return _read_key(value), Backend(kind, None)


def _get(base_url):
    """(key or None, Backend or None), from the cache or else read and cached.

    The read is made without the lock, because a credential store may take seconds, so a key can
    be stored or removed while it runs. What it read is then old (#136: a sign-in during the
    start-up prefetch left the program without its key until the next start): the key `store`
    cached meanwhile wins, and after a removal the store is read again."""
    origin_ = origin(base_url)
    for _ in range(READ_ATTEMPTS):
        with _lock:
            if origin_ in _cache:
                return _cache[origin_]
            seen = _forgotten
        key, used = _lookup(origin_)
        with _lock:
            if origin_ in _cache:
                return _cache[origin_]
            if _forgotten == seen:
                if used is not None:    # a read that failed or timed out is not remembered
                    _cache[origin_] = (key, used)
                return key, used
    return key, used                    # removed again and again: answered, not remembered


def get(base_url):
    """The stored key for the server at `base_url`, or None."""
    return _get(base_url)[0]


def prefetch(base_url):
    """Warm the cache on a daemon thread (the store may take a moment); returns the thread."""
    thread = threading.Thread(target=_get, args=(base_url,), name='credential-prefetch', daemon=True)
    thread.start()
    return thread


def _remove_from_store(store, origin_):
    """CredentialError when the store keeps the key; what was cached of it then stays (#355)."""
    with _lock:
        held = _cache.get(origin_)
        _forget(origin_)        # who asks during the removal reads the store
    try:
        _call(store.delete_password, service(), _user(origin_))
        return
    except _Timeout:
        _block('timeout')
        reason = 'the credential store did not answer'
    except Exception as exc:
        if type(exc).__name__ in ('PasswordDeleteError', 'NoKeyringError'):
            return
        reason = f'the credential store refused the removal ({type(exc).__name__})'
    with _lock:
        if held is not None:
            _cache.setdefault(origin_, held)
    raise CredentialError(reason)


def delete(base_url):
    """Remove the key for `base_url` from the store and the file. A key that is not there is not
    an error; a store that cannot be reached is (CredentialError, also while a slow or failing
    one is left alone, #355), and so is a file that cannot be read or written (#389): the key is
    still there, and nothing here has let go of it."""
    origin_ = origin(base_url)
    user = _user(origin_)
    if _read_file() is None:        # looked at first, so that the store keeps its key too
        raise CredentialError('the credentials file exists but cannot be read')
    found = _system_store()
    if found is None:
        if not _no_store():
            raise CredentialError('the credential store did not answer')
    else:
        _remove_from_store(found[0], origin_)
    with _lock:
        _forget(origin_)        # also: a read that began before the removal has the old key
        entries = _read_file()
        if entries is None:
            raise CredentialError('the credentials file exists but cannot be read')
        if user in entries:
            del entries[user]
            try:
                _write_file(entries)
            except OSError as exc:
                raise CredentialError(
                    f'cannot write the credentials file ({type(exc).__name__})') from None


def _env_key(environ):
    return sendable((os.environ if environ is None else environ).get(ENV_VAR))


def env_key_applies(base_url, environ=None):
    """True when OPENAI_API_KEY is set and `base_url` is the OpenAI API (#132): the one case in
    which the environment's key is used. Every page that says where the key comes from asks
    this, so they cannot disagree with `effective_key`."""
    from whisperwriter import server_version     # lazy: it imports httpx
    return _env_key(environ) is not None and server_version.is_openai(base_url)


def env_key_withheld(base_url, environ=None):
    """True when OPENAI_API_KEY is set but is NOT used for `base_url`, because that is not the
    OpenAI API (#132). Only the fact is known here, never the key."""
    return _env_key(environ) is not None and not env_key_applies(base_url, environ)


def effective_key(base_url, environ=None):
    """(key, source) the app sends to the server at `base_url`: a real, non-empty OPENAI_API_KEY
    in the environment (source 'env') when the server is the OpenAI API and ONLY then (#132: a
    key exported for OpenAI is never sent to another server), else the key stored for that
    server (source: the backend name), else (None, None). An empty `base_url` means OpenAI.
    `environ` is the REAL environment: nothing copies a saved key into it any more."""
    if env_key_applies(base_url, environ):
        return _env_key(environ), 'env'
    key, used = _get(base_url)
    if key and used is not None:
        return key, used.name
    return None, None


def peek(base_url):
    """(key, Backend) when the key of `base_url` is already cached, else None. Never waits for
    the store: for the pages that only report where the key is (diagnostics)."""
    with _lock:
        return _cache.get(origin(base_url))


BACKEND_LABELS = {
    'windows': QT_TRANSLATE_NOOP('credentials', 'Windows Credential Manager'),
    'secret_service': QT_TRANSLATE_NOOP('credentials', 'Secret Service'),
    'file': QT_TRANSLATE_NOOP('credentials', 'File'),
    'other': QT_TRANSLATE_NOOP('credentials', 'System keyring'),
}


def backend_label(name):
    """The words for a Backend name (or 'env') in the interface language."""
    if name == 'env':
        return translate('credentials', 'Environment variable {name}').format(name=ENV_VAR)
    return translate('credentials', BACKEND_LABELS.get(name, BACKEND_LABELS['other']))


# --- the plaintext key of earlier versions -----------------------------------------------------

Migration = collections.namedtuple('Migration', 'moved reason config_cleared')
_migration_problem = None


def migration_problem():
    """Why the last migrate_dotenv() could not move the key (None: it did, or had nothing to)."""
    return _migration_problem


def dotenv_candidates(frozen=None, meipass=None, cwd=None):
    """The `.env` files a key may be in. The old Apply wrote `.env` relative to the working
    folder, and the frozen app's working folder is its bundle (app_paths.prepare_frozen_
    environment), so the MSI's key sits in the INSTALL folder, not in the user's data folder;
    in development it is the repository root (or wherever the program was started)."""
    root = os.path.join(app_paths.bundle_dir(frozen, meipass), '.env')
    paths = [root]
    here = os.path.join(os.getcwd() if cwd is None else cwd, '.env')
    if os.path.normcase(os.path.abspath(here)) != os.path.normcase(os.path.abspath(root)):
        paths.append(here)
    return paths


def _dotenv_key(path):
    from dotenv import dotenv_values
    try:
        return (dotenv_values(path).get(ENV_VAR) or '').strip() or None
    except OSError:
        return None


def _remove_key_line(path):
    from dotenv import unset_key
    unset_key(path, ENV_VAR, quote_mode='never')
    with open(path, encoding='utf-8') as handle:
        emptied = not handle.read().strip()
    if emptied:                 # closed first: Windows does not remove an open file (#393)
        os.remove(path)


def migrate_dotenv(candidates, base_url, config_key=None):
    """Move the plaintext key of an earlier version into the store, once.

    The key of the first `.env` in `candidates` that has one -- else `config_key`, a leftover
    `model_options.api.api_key` of the configuration file -- is stored under the origin of
    `base_url`. Only when store() read it back the same is its line removed from that `.env`
    (the other lines stay; a file left empty is deleted). Any failure leaves every file as it
    was, returns the reason (also migration_problem()) and is tried again at the next start.

    Returns Migration(moved=Backend|None, reason=str|None, config_cleared=bool); the caller
    clears `model_options.api.api_key` when config_cleared. The log says that a key moved, and
    to what, never the key. Nothing is read from the store unless there is a key to move.
    """
    global _migration_problem
    source, key = None, None
    for path in candidates:
        found = _dotenv_key(path) if os.path.isfile(path) else None
        if found:
            source, key = path, found
            break
    if key is None and config_key:
        key = config_key
    if key is None:
        _migration_problem = None
        return Migration(None, None, False)
    try:
        used = store(base_url, key)
    except CredentialError as exc:
        _migration_problem = str(exc) or type(exc).__name__
        _log.warning('could not move the API key to the credential store (%s)', _migration_problem)
        return Migration(None, _migration_problem, False)
    if source is not None:
        try:
            _remove_key_line(source)
        except OSError as exc:
            # the key is safely stored; the plaintext line is still there and goes next time
            _migration_problem = f'the key was stored but could not be removed from {source} ({type(exc).__name__})'
            _log.warning('%s', _migration_problem)
            return Migration(used, _migration_problem, bool(config_key))
    _migration_problem = None
    _log.info('moved 1 key to %s', used.name)
    return Migration(used, None, bool(config_key))


def adopt_file_entries():
    """The system store became available while credentials.json holds keys: move each (write,
    read back, compare), delete the file when it is empty. Returns how many moved."""
    with _lock:
        entries = _read_file()
        if not entries:
            return 0
        found = _system_store()
        if found is None:
            return 0
        store_ = found[0]
        moved = 0
        for user, key in list(entries.items()):
            try:
                _previous, stored = _call(_write_and_read, store_, user, key)
            except _Timeout:
                _block('timeout')
                break
            except Exception as exc:
                _log.info('moving a key to the credential store failed (%s)', type(exc).__name__)
                continue
            if not _same(stored, key):
                continue
            del entries[user]
            _write_file(entries)
            moved += 1
        _forget()
        return moved
