# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How the Linux AppImage replaces itself with a newer one (#33, docs/linux-appimage.md).

updater.py finds the release, downloads the file and verifies its SHA-256, as on Windows. What
differs is the installation: there is no installer, the program is ONE file the user put
somewhere, so an update is a rename in that folder. The steps, and what each is for:

    download(), worker thread, the program still runs and can be told to stop
      1. fetch into <folder>/.<name>.update, beside the running file: a rename is only atomic
         within one filesystem, and the folder is proven writable before anything is replaced
      2. verified, flushed to the disk, made executable with the old file's permissions
      3. the new file is started once with --version: a file that cannot run here (a noexec disk,
         no FUSE) or is not the version it should be is found now, not after the replacement
    replace(), GUI thread
      4. pending-update.json says what is about to happen
      5. the old file gets a second name, <name>.previous (a hard link; a copy where the disk has
         no links), then the new one is renamed over <name>: at no moment is <name> missing
    start() and Watch, the old program, which has released everything but still exists
      6. the new version is started and REPORTS by removing pending-update.json once it is up, its
         tray icon there and its engine loaded or failed (finish); then the old program ends
      7. a new version that ends with an error before that is taken back: <name>.previous is renamed
         over <name> and started, and says so. When that rename is refused, <name>.previous is
         started under that name and says where it is (#401). The program that updates stays until
         the old one has come up, or has not ended for OLD_VERSION_WATCH_S; when it does not come
         up either, it says so in a box before it ends. A new version that neither reports nor ends
         is left alone after REPORT_TIMEOUT_S: killing it could hit a slow computer, and
         <name>.previous stays

The file keeps its NAME, also when a version number is in it: menu entries, autostart entries,
links and AppImageLauncher's own entry name the path, and an update must not break them.

Nothing here asks for rights: where the folder is not writable, problem() says why and the user
downloads the file. Standard library only; tests/test_appimage_update.py.
"""
import json
import os
import shutil
import stat
import subprocess
import time

from whisperwriter import appimage
from whisperwriter import updater
from whisperwriter.i18n import translate

BACKUP_SUFFIX = '.previous'
NEW_SUFFIX = '.update'
PREFLIGHT_TIMEOUT_S = 180       # without FUSE it unpacks 300 MB first
REPORT_TIMEOUT_S = 180
OLD_VERSION_WATCH_S = 20        # an old version started again that does not come up ends within seconds
# The exit status of a start that found a WhisperNib already running (0: it brought that one to the
# front; 3: single_instance.EXIT_NOT_RESPONDING). Neither says that the new file is broken.
NOT_A_FAILURE = (0, 3)


def new_path(image):
    """Hidden, and one name per file: a download that was killed is overwritten by the next."""
    return os.path.join(os.path.dirname(image), f'.{os.path.basename(image)}{NEW_SUFFIX}')


def backup_path(image):
    return image + BACKUP_SUFFIX


def problem(running):
    """Why the file of `running` (appimage.RunningFile or None) cannot be replaced, in the
    interface language, or None. Cheap: only looks."""
    if running is None:
        return translate('appimage_update', 'this copy was unpacked from an AppImage, so there is no '
                                            'file to replace')
    image = running.path()
    if image is None:
        return translate(
            'appimage_update', 'the file {path} was deleted or replaced while WhisperNib was running; '
                               'quit, then start the file you want to use').format(path=running.started_as)
    folder = os.path.dirname(image)
    if not os.access(folder, os.W_OK | os.X_OK):
        return translate('appimage_update', 'the folder {folder} cannot be written to').format(
            folder=folder)
    return None


def require_replaceable(running):
    """The path of the file to replace; UpdateError with problem()'s reason otherwise."""
    reason = problem(running)
    if reason is not None:
        raise updater.UpdateError(reason)
    return running.path()


def _sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _sync_folder(image):
    """The rename itself. Not every filesystem lets a folder be flushed, and the rename is done."""
    try:
        _sync(os.path.dirname(image))
    except OSError:
        pass


def _reason(error):
    return error.strerror or type(error).__name__ if isinstance(error, OSError) else str(error)


def preflight(new, version, environ, run=subprocess.run):
    """Start the new file once with --version (AppRun answers it; no window, nothing written);
    UpdateError unless it says `version`."""
    try:
        done = run([new, '--version'], env=appimage.environment_for_a_new_start(environ),
                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   timeout=PREFLIGHT_TIMEOUT_S, cwd='/')
    except (OSError, subprocess.SubprocessError) as error:
        why = _reason(error) if isinstance(error, OSError) else type(error).__name__
    else:
        answer = done.stdout.decode('utf-8', 'replace').split()
        if done.returncode == 0 and answer[:2] == ['WhisperNib', version]:
            return
        why = f'exit status {done.returncode}'
        print(f'updater: {new} --version: {why}, '
              f'{done.stderr.decode("utf-8", "replace").strip()[-300:]}')
    raise updater.UpdateError(translate(
        'appimage_update', 'the new version does not start on this computer ({reason})').format(reason=why))


def finish_download(new, image, version, environ, check=preflight):
    """Steps 2 and 3 for the verified file `new`."""
    os.chmod(new, stat.S_IMODE(os.stat(image).st_mode) | stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    _sync(new)
    check(new, version, environ)


def download(upd, update, running, environ, progress=None, cancel=None,
             disk_usage=shutil.disk_usage, check=preflight):
    """Worker thread: fetch, verify and try the new file; its path, beside the running one. It
    raises updater.Cancelled or UpdateError and then leaves nothing behind."""
    image = require_replaceable(running)
    new = new_path(image)
    try:
        # twice: the new file, and a copy of the old one on a disk without hard links
        upd.fetch_verified(update.msi, update.sums, new, need=2 * update.size + updater.DISK_SLACK,
                           progress=progress, cancel=cancel, disk_usage=disk_usage)
        finish_download(new, image, update.version, environ, check)
        if cancel is not None and cancel.is_set():
            raise updater.Cancelled(translate('updater', 'Download cancelled'))
    except updater.UpdateError:
        updater._remove(new)
        raise
    except OSError as error:
        updater._remove(new)
        raise updater.UpdateError(translate('updater', 'Download failed ({reason})').format(
            reason=_reason(error))) from None
    return new


def cli_install_main(argv, environ=None, sleep=time.sleep):
    """
    CI only (packaging/linux/smoke/, as updater.cli_install_main is for the MSI): the real
    installation of a file that is already on the disk, without a window or the network.

        WhisperNib.AppImage --update-from-file NEW.AppImage --sums SHA256SUMS-linux.txt
                            --version X.Y.Z --report R.json

    Returns 0 when the new version is in place, 1 when it was taken back, 2 when nothing was
    replaced. "state" in the report says whether it was seen to come up: not when a click of the
    user was faster, then that start is the one that runs and reports.
    The program it starts (the new one, or the old one again) keeps running.
    """
    import argparse
    from whisperwriter import app_paths
    ap = argparse.ArgumentParser(prog='WhisperNib ' + updater.CLI_INSTALL_FLAG)
    ap.add_argument(updater.CLI_INSTALL_FLAG, dest='file', required=True)
    for name in ('--sums', '--version', '--report'):
        ap.add_argument(name, required=True)
    args = ap.parse_args(argv)
    environ = os.environ if environ is None else environ
    installed = updater.load_build_info(app_paths.bundle_dir()).get('version')
    dest_dir, report, code = updater.updates_dir(), {'installed': installed}, 2
    running = appimage.running_file()
    try:
        new = new_path(require_replaceable(running))
        with open(args.sums, encoding='utf-8') as f:
            updater.verify_sha256(args.file, f.read(), os.path.basename(args.file))
        shutil.copyfile(args.file, new)
        finish_download(new, running.path(), args.version, environ)
        image = replace(running, new, args.version, installed, dest_dir)
        report.update(image=image, replaced=True)
        try:
            process = start(image, [], environ)
        except OSError as error:        # taken back, as the tray does it (#401)
            state, status = FAILED, _reason(error)
        else:
            watch = Watch(process, dest_dir)
            while (state := watch.state()) == WAITING:
                sleep(0.2)
            status = process.returncode
        code = 1 if state == FAILED else 0
        report.update(state=state, status=status)
        if state == FAILED:
            old = put_back(image, dest_dir, status)
            report.update(put_back=old == image, started_again=old)
            if old is not None:
                start(old, [], environ)
    except (updater.UpdateError, OSError) as error:
        report['error'] = str(error)
        if running is not None and running.path():
            updater._remove(new_path(running.path()))
    with open(args.report, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    return code


def _write_pending(dest_dir, record):
    os.makedirs(dest_dir, exist_ok=True)
    path = updater.pending_path(dest_dir)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(record, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + '.tmp', path)


def _read_pending(dest_dir):
    """The record, or None; an unreadable one is removed."""
    path = updater.pending_path(dest_dir)
    try:
        with open(path, encoding='utf-8') as f:
            record = json.load(f)
        if isinstance(record, dict) and isinstance(record.get('image'), str):
            return record
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        pass
    updater._remove(path)
    return None


def replace(running, new, version, installed, dest_dir):
    """Put the new file in the place of the running one and return that place. UpdateError, with
    the old file where it was, when a step fails."""
    image = require_replaceable(running)
    backup = backup_path(image)
    try:
        _write_pending(dest_dir, {'version': version, 'from_version': installed, 'image': image,
                                  'started': time.time()})
        updater._remove(backup)
        try:
            os.link(image, backup)
        except OSError:         # FAT, exFAT, some network disks
            shutil.copy2(image, backup)
            _sync(backup)
        os.replace(new, image)
    except OSError as error:
        updater.drop_pending(dest_dir)
        updater._remove(new)
        if running.path() == image:
            updater._remove(backup)
        raise updater.UpdateError(_reason(error)) from None
    _sync_folder(image)
    return image


def put_back(image, dest_dir, status):
    """The new version ended before it reported: the old file returns. The file to start now: `image`,
    or the old one under its second name when it cannot get its own back (#401), or None when that one
    is gone or cannot be executed."""
    record = _read_pending(dest_dir) or {'image': image}
    old = image
    try:
        os.replace(backup_path(image), image)
        _sync_folder(image)
    except OSError as error:
        old = backup_path(image)
        updater.say(f'updater: could not put {old} back: {_reason(error)}')
        if not (os.path.isfile(old) and os.access(old, os.X_OK)):
            old = None
    try:
        _write_pending(dest_dir, {**record, 'failed': status})
    except OSError as error:
        updater.say(f'updater: could not record the failed update: {_reason(error)}')
    return old


def kept_file_text(dest_dir, installed, image):
    """Why no update is offered to a program that runs from an old file under its second name (#401), or
    None: an update would replace that file and keep it as X.previous.previous. After a failed update
    it is what the start said."""
    if image is None or not image.endswith(BACKUP_SUFFIX):
        return None
    told = outcome(dest_dir, installed, image)
    if told is not None:
        return told[1]
    return translate(
        'appimage_update', 'This is the old version that an update kept: {path}. Rename it to {name}; then '
                           'it can be updated.').format(
            path=image, name=os.path.basename(image).removesuffix(BACKUP_SUFFIX))


def nothing_runs_text(image, version, url):
    """What the old program says before it ends when neither version could be started (#401)."""
    text = translate(
        'appimage_update', 'Version {version} did not start on this computer, and the old version could '
                           'not be started again. WhisperNib ends now.\n\nDownload it here and put it in '
                           'the place of {path}. Your settings and recordings are kept.\n{url}').format(
            version=version, path=image, url=url)
    if os.path.exists(backup_path(image)):
        text += '\n\n' + translate('appimage_update', 'The file of the old version is still there: {path}').format(
            path=backup_path(image))
    return text


def start(image, args, environ, popen=subprocess.Popen):
    """Start the .AppImage file `image`, in a session of its own so that it outlives this process.
    It writes where this one writes (a terminal, the journal)."""
    return popen([image, *args], env=appimage.environment_for_a_new_start(environ),
                 cwd=environ.get('HOME') or '/', stdin=subprocess.DEVNULL, close_fds=True,
                 start_new_session=True)


STARTED, FAILED, WAITING, UNKNOWN = 'started', 'failed', 'waiting', 'unknown'


class Watch:
    """Whether the version just started has come up; state() is asked again until it is not
    WAITING. UNKNOWN: it runs, but did not report in time, or another WhisperNib answered."""

    def __init__(self, process, dest_dir, clock=time.monotonic, timeout_s=None):
        self.process, self._clock = process, clock
        self._pending = updater.pending_path(dest_dir)
        self._deadline = clock() + (REPORT_TIMEOUT_S if timeout_s is None else timeout_s)

    def state(self):
        status = self.process.poll()        # before the file: one that reports and ends has started
        if not os.path.exists(self._pending):
            return STARTED
        if status is not None:
            return UNKNOWN if status in NOT_A_FAILURE else FAILED
        return UNKNOWN if self._clock() >= self._deadline else WAITING


def _own_record(dest_dir, image):
    """The record of an update of `image` (the running .AppImage file), or None. That of another file
    (a second copy of WhisperNib on this computer) is left for that one, unless that file is gone.
    The old file of a failed update that runs under its second name (put_back) is such an `image` too."""
    record = _read_pending(dest_dir)
    if record is None or record['image'] == image:
        return record
    if 'failed' in record and image == backup_path(record['image']):
        return record
    if not os.path.exists(record['image']):
        updater.drop_pending(dest_dir)
    return None


def finish(dest_dir, image):
    """The report the old program waits for, and the end of the update that led here, if one did: the
    record and the files beside `image` are removed. Until then the old version can come back, so
    this waits for the engine, while the outcome is told as soon as there is a tray icon.
    Nothing ends while the old file runs under its second name: that is the only one that works, and it is
    told again at each start until the user has given it its name back (#401)."""
    record = _own_record(dest_dir, image)
    if record is None or record['image'] != image:
        return
    for leftover in (new_path(image), new_path(image) + '.part', backup_path(image)):
        updater._remove(leftover)
    updater.drop_pending(dest_dir)


def outcome(dest_dir, installed, image):
    """At the start: (succeeded, message) of the update that led here, or None. Only finish() ends
    it."""
    record = _own_record(dest_dir, image)
    if record is None:
        return None
    version = record.get('version') or '?'
    if record['image'] != image:
        return False, translate(
            'appimage_update', 'Version {version} did not start on this computer, and the old file could not '
                               'get its name back. {installed} is running now, from {path}. Delete {name}, '
                               'then rename {previous} to {name}.').format(
                version=version, installed=installed, path=image, name=os.path.basename(record['image']),
                previous=os.path.basename(image))
    if version == installed:
        message = translate('updater', 'Updated to {version}.').format(version=version)
        name = os.path.basename(image)
        old = record.get('from_version')
        if old and old in name:
            message += (' ' if message.isascii() else '') + translate(      # (no space after 「。」)
                'appimage_update', 'The file is still called {name}, so that links to it keep '
                                   'working.').format(name=name)
        return True, message
    if 'failed' in record:
        return False, translate(
            'appimage_update', 'Version {version} did not start on this computer, so {installed} was '
                               'put back and is in use again.').format(version=version, installed=installed)
    return False, translate(
        'appimage_update', 'The update to {version} was interrupted; {installed} stays in use.').format(
            version=version, installed=installed)
