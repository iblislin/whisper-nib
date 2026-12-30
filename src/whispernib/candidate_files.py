# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The two files of the list of candidates (#534): the pronunciation dictionary and the language model. Both come with
the program. When one is missing or damaged, the person can download that file alone, into their data folder.

- `FILES`: what each file is, and where to get it. The bytes are fixed here.
- `ListFile`: opens the first good one of the places where a file may lie, and knows when there is none.
- `fetch`: the download. For a worker thread, and only after a click.

No Qt here. homophone_candidates.py says where the files lie, ui/candidate_files_message.py shows the message.
"""
import os
from collections import namedtuple

from whispernib.lexicon import SHIPPED

DICTIONARY, MODEL = 'dictionary', 'model'

File = namedtuple('File', 'name size sha256 url')
RELEASE = 'https://github.com/iblislin/whisper-nib/releases/download/data-candidates-1/'
FILES = {
    DICTIONARY: File('lexicon-1.bin', 2353904, SHIPPED['sha256'], RELEASE + 'lexicon-1.bin'),
    # packaging/linux/pins.env has the same values for the packages
    MODEL: File('zhwiki-20261201-s2tw-3gram.ngram', 49617272,
                '24538a08c9b2b9e9e7c1fa3e3dd84f83ff40af930c542e66183a884af4326298',
                RELEASE + 'zhwiki-20261201-s2tw-3gram.ngram'),
}
SLACK = 32 * 1024 * 1024        # bytes that stay free on the disk beside the file


class NoGoodFile(OSError):
    """The file is missing or its content is wrong, at every place where it may lie."""


def stamp(path):
    """What changes when the file at `path` is another one; None: there is none that can be seen."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


class ListFile:
    """One of the two files. `places()`: the paths where it may lie, the best first. `opener(path)` opens it;
    `wrong`: the errors that say that its CONTENT is not right. Any other error, like a file that an antivirus
    holds for a moment, says nothing about the file. Worker thread; `fault` may be read on any."""

    def __init__(self, name, places, opener, wrong):
        self._name, self._places, self._opener, self._wrong = name, places, opener, wrong
        self._refused = {}      # path -> the stamp of a file with wrong content: not read again until it changes
        self._opened = None     # (path, stamp) of the one in use
        self.fault = False      # it is missing or damaged, and there is no good one

    @property
    def in_use(self):
        return self._opened is not None

    def open(self):
        """The first good one, opened. Raises NoGoodFile, or the error of a file that could not be read now."""
        held = None
        self._opened = None
        for path in self._places():
            seen = stamp(path)
            if seen is not None and self._refused.get(path) == seen:
                continue
            try:
                opened = self._opener(path)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except self._wrong as error:
                self._refused[path] = seen
                print(f'candidates: the {self._name} is damaged ({error})')
                continue
            except Exception as error:      # noqa: BLE001 -- the next place may have a good one
                held = held or error
                continue
            self._opened, self.fault = (path, seen), False
            return opened
        self.fault = held is None
        raise held or NoGoodFile(f'the {self._name} is missing or damaged')

    def refuse(self):
        """The one in use turned out to be damaged. False: none of these is in use."""
        if self._opened is None:
            return False
        path, seen = self._opened
        self._refused[path], self._opened = seen, None
        return True


# -- the download ----------------------------------------------------------------------------

OFFLINE, REFUSED, WRONG, FULL, FOLDER, OTHER = 'offline', 'refused', 'wrong', 'full', 'folder', 'other'

Failure = namedtuple('Failure', 'kind folder by_hand')
# kind: why the download failed, one of the above; `by_hand`: this program was not installed but unpacked or
# downloaded as one file, so nobody can install it again


def total_size(keys):
    return sum(FILES[key].size for key in keys)


class _Pinned:
    """The client that resumable.Download asks, for a file whose address and SHA-256 are known. The first request
    is made where Download has one try only: without a network the person hears it at once."""

    def __init__(self, file):
        self._file, self._reply = file, None

    @staticmethod
    def log(text):
        print(text)

    def _ask(self, extra=None):
        from whispernib import updater
        return updater.open_url(self._file.url, {'User-Agent': updater.USER_AGENT, **(extra or {})}, timeout=60)

    def _sums_text(self, _asset):
        from whispernib import updater
        self._reply = self._ask()
        length = self._reply.headers.get('Content-Length')
        if length is not None and length != str(self._file.size):       # a sign-in page of a network, another file
            raise updater.WrongBytes(f'{self._file.name}: {length} bytes are offered, not {self._file.size}')
        return f'{self._file.sha256}  {self._file.name}\n'

    def open_asset(self, _asset, extra=None):
        reply, self._reply = self._reply, None
        if reply is not None:
            if not extra:
                return reply
            reply.close()           # a part is here already: only the rest is wanted
        return self._ask(extra)

    def close(self):
        if self._reply is not None:
            self._reply.close()


def fetch(keys, folder, progress=None, cancel=None, retrying=None):
    """Download the files `keys` into `folder`, one after the other. Each is put in its place only when its SHA-256
    is right. `progress(done, total)` counts the bytes of all of them; `cancel` is a resumable.CancelEvent;
    `retrying()`: the connection broke and is taken up again. Raises updater.Cancelled or updater.UpdateError; the
    files that are ready stay. A file that GitHub does not give, or gives with other bytes, does not hold up the next
    one: the first such error is raised at the end. Any other reason holds for the next one too, and stops at once."""
    from whispernib import resumable, updater
    total, before, first = total_size(keys), 0, None
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as error:
        raise updater.DiskError(str(error)) from None
    for key in keys:
        file, client = FILES[key], _Pinned(FILES[key])
        try:
            resumable.Download(
                client, {'id': file.sha256, 'name': file.name, 'size': file.size}, {'name': 'the pinned SHA-256'},
                os.path.join(folder, file.name), SLACK, cancel=cancel, retrying=retrying,
                progress=progress and (lambda done, _size, before=before: progress(before + done, total))).run()
        except (updater.HttpStatusError, updater.WrongBytes) as error:
            print(f'candidates: {file.name}: {error}')
            first = first or error
        finally:
            client.close()
        before += file.size
    if first is not None:
        raise first


def failure_of(error, folder):
    """The Failure for an error of `fetch`. Reads a small file: for a worker thread."""
    from whispernib import updater
    if isinstance(error, updater.DiskError):
        kind = FULL if error.full else FOLDER
    elif isinstance(error, updater.WrongBytes):
        kind = WRONG
    elif isinstance(error, updater.HttpStatusError):
        kind = REFUSED
    else:
        kind = OFFLINE if isinstance(error, updater.ConnectionFailed) else OTHER
    return Failure(kind, folder, by_hand())


def by_hand():
    """Whether this is the portable package or the AppImage."""
    from whispernib import app_paths, updater
    return app_paths.is_appimage_build() or updater.installed_variant(app_paths.install_dir()) == 'portable'
