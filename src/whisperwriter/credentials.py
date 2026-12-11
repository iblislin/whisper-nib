# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the API key is kept (#48).

A key lives in the OS credential store -- Windows Credential Manager, or the Linux Secret
Service (GNOME Keyring, KWallet, KeePassXC) -- through `keyring`, one entry per server origin:
service `WhisperNib`, user name `api:<origin>` (origin(): lower-case scheme and host, the default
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
import threading
import time
from urllib.parse import urlsplit

from whisperwriter import app_paths

_log = logging.getLogger(__name__)

SERVICE = 'WhisperNib'
FILE_NAME = 'credentials.json'
ENV_VAR = 'OPENAI_API_KEY'
KEYRING_TIMEOUT_S = 5.0
BLOCKED_RETRY_S = 60.0

# name: 'windows' | 'secret_service' | 'file' | 'other' (a store keyring found that is neither);
# path: the file, set for 'file' only
Backend = collections.namedtuple('Backend', 'name path')


class CredentialError(Exception):
    """A credential could not be read, written or removed. The text never holds a key."""


class CredentialWriteError(CredentialError):
    """A key could not be stored, or was not what was written when read back."""


_lock = threading.RLock()        # the file, the cache and the store state
_cache = {}                      # origin -> (key or None, Backend)
_probe = None                    # (keyring object, kind) of the system store, or None
_probed = False
_blocked_until = 0.0


def reset():
    """Forget everything learned about the store and every cached key (tests; and a settings
    change that must re-probe)."""
    global _probe, _probed, _blocked_until
    with _lock:
        _cache.clear()
        _probe, _probed, _blocked_until = None, False, 0.0


def reset_cache():
    """Forget the cached keys only."""
    with _lock:
        _cache.clear()


def file_path():
    return os.path.join(app_paths.user_data_dir(), FILE_NAME)


def origin(base_url):
    """`https://Whisper.Example.com:443/v1/` -> `https://whisper.example.com`."""
    parts = urlsplit((base_url or '').strip())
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


def _block(reason):
    global _blocked_until
    _log.warning('the credential store failed (%s); using the file', reason)
    with _lock:
        _blocked_until = time.monotonic() + BLOCKED_RETRY_S


def _write_and_read(store, user, key):
    store.set_password(SERVICE, user, key)
    return store.get_password(SERVICE, user)


# --- the file fallback -------------------------------------------------------------------------

def _read_file():
    """The entries of credentials.json: {} when there is no file; None when it cannot be read as
    one (it is then left alone, never rewritten blindly)."""
    path = file_path()
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        _log.warning('credentials file unreadable (%s)', type(exc).__name__)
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
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.tmp'
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0)
    try:
        descriptor = os.open(tmp, flags, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump({'version': 1, 'entries': entries}, handle)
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
        entries = _read_file()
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


def store(base_url, key):
    """Keep `key` for the server at `base_url`; returns the Backend that holds it. Raises
    CredentialWriteError when it could not be stored or did not read back the same."""
    origin_ = origin(base_url)
    user = _user(origin_)
    found = _system_store()
    if found is not None:
        store_, kind = found
        try:
            stored = _call(_write_and_read, store_, user, key)
        except _Timeout:
            _block('timeout')
        except Exception as exc:
            _block(type(exc).__name__)
        else:
            if not _same(stored, key):
                raise CredentialWriteError('the credential store did not return what was written')
            _drop_file_entry(user)
            with _lock:
                _cache[origin_] = (key, Backend(kind, None))
            return Backend(kind, None)
    _store_in_file(user, key)
    used = Backend('file', file_path())
    with _lock:
        _cache[origin_] = (key, used)
    return used


def _lookup(origin_):
    """(key or None, Backend) read from the file, then the store; not cached."""
    user = _user(origin_)
    entries = _read_file() or {}
    if entries.get(user):
        return entries[user], Backend('file', file_path())
    found = _system_store()
    if found is None:
        return None, backend()
    store_, kind = found
    try:
        value = _call(store_.get_password, SERVICE, user)
    except _Timeout:
        _block('timeout')
        return None, None
    except Exception as exc:
        _log.info('credential store read failed (%s)', type(exc).__name__)
        return None, None
    return (value or None), Backend(kind, None)


def _get(base_url):
    origin_ = origin(base_url)
    with _lock:
        if origin_ in _cache:
            return _cache[origin_]
    key, used = _lookup(origin_)
    if used is not None:     # a read that failed or timed out is not remembered
        with _lock:
            _cache[origin_] = (key, used)
    return key, used


def get(base_url):
    """The stored key for the server at `base_url`, or None."""
    return _get(base_url)[0]


def prefetch(base_url):
    """Warm the cache on a daemon thread (the store may take a moment); returns the thread."""
    thread = threading.Thread(target=_get, args=(base_url,), name='credential-prefetch', daemon=True)
    thread.start()
    return thread


def delete(base_url):
    """Remove the key for `base_url` from the file and the store. A key that is not there is not
    an error; a store that cannot be reached is (CredentialError): the key is still there."""
    origin_ = origin(base_url)
    user = _user(origin_)
    with _lock:
        _cache.pop(origin_, None)
        entries = _read_file()
        if entries and user in entries:
            del entries[user]
            _write_file(entries)
    found = _system_store()
    if found is None:
        return
    try:
        _call(found[0].delete_password, SERVICE, user)
    except _Timeout:
        _block('timeout')
        raise CredentialError('the credential store did not answer')
    except Exception as exc:
        if type(exc).__name__ in ('PasswordDeleteError', 'NoKeyringError'):
            return
        raise CredentialError(f'the credential store refused the removal ({type(exc).__name__})')


def effective_key(base_url, environ=None):
    """(key, source) the app sends: a real, non-empty OPENAI_API_KEY in the environment (source
    'env'), else the stored key (source: the backend name), else (None, None). `environ` is the
    REAL environment: nothing copies a saved key into it any more."""
    environ = os.environ if environ is None else environ
    from_env = environ.get(ENV_VAR)
    if from_env:
        return from_env, 'env'
    key, used = _get(base_url)
    if key and used is not None:
        return key, used.name
    return None, None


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
                stored = _call(_write_and_read, store_, user, key)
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
        _cache.clear()
        return moved
