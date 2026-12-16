#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows steps of #139 (docs/windows-msi.md, 第一次安裝的頁面與桌面捷徑): who gets a desktop
shortcut, what updates and an uninstall do to one, and the first install's two pages, driven on
the runner's real desktop with real keys (msi_ui.py).

    desktop-shortcut-test   /qn and /passive: the property, updates, a deleted / renamed / own
                            shortcut, a redirected, unreachable or read-only desktop
    first-install-test      the pages: Esc, Cancel, unticked, ticked, tab order, what a screen
                            reader gets; and no page for a newer, the same or an older MSI

ci.py previous-upgrade-test uses check_previous_by_hand. Every check prints what it measured and
exits non-zero on failure. Both commands start and end with nothing installed, and are for a CI
runner only: they redirect the desktop folder and put it back.
"""
import argparse
import collections
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ci       # noqa: E402
import msi_ui   # noqa: E402
from ci import fail, ok      # noqa: E402

# WhisperWriter.wxs: the HKCU mark that says the installer made the shortcut, the public property.
DESKTOP_MARKER_VALUE = 'DesktopShortcut'
DESKTOP_PROPERTY = 'DESKTOPSHORTCUT'
USER_SHELL_FOLDERS = r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders'
# firstinstall/FirstInstallPages.c: what the pages say
PAGE_TITLE = '安裝 WhisperNib'
PAGE_HEADING = '安裝 WhisperNib {version}'
PAGE_DONE_HEADING = '已安裝 WhisperNib {version}'
PAGE_CHECK_BOX = '在桌面建立捷徑'
PAGE_INSTALL, PAGE_CANCEL, PAGE_FINISH = '安裝(&I)', '取消', '完成'
PAGE_PER_USER = '只為目前的使用者安裝，不需要系統管理員權限。'
PAGE_OPEN_START = '從「開始」功能表開啟 WhisperNib。'
PAGE_OPEN_DESKTOP = '從「開始」功能表或桌面上的捷徑開啟 WhisperNib。'
PAGE_LINK_FAILED = '桌面捷徑無法建立。'
PAGE_LINK_THERE = '桌面上已經有 WhisperNib 捷徑，安裝程式不會更動它。'
INSTALLER_TITLE = 'Windows Installer'                # its own window, before it has read the package
PROGRESS_BAR ='msctls_progress32'
USER_EXIT = 1602                                     # msiexec: the user cancelled
DOWNGRADE_EXIT = 1603
DOWNGRADE_TEXT = 'A newer version of WhisperNib is already installed.'
UNREACHABLE = r'\\127.0.0.1\no-such-share\Desktop'


# --- the desktop folder and the shortcut ----------------------------------------------------------

def desktop_dir():
    """The desktop folder Windows reports now. From the registry, not SHGetFolderPath, which keeps
    its first answer for the life of the process and would miss a redirection made by a test."""
    return os.path.expandvars(ci.read_hkcu(USER_SHELL_FOLDERS, 'Desktop') or r'%USERPROFILE%\Desktop')


def set_desktop_dir(path):
    """Redirect the desktop, as OneDrive or a group policy does."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, USER_SHELL_FOLDERS, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, 'Desktop', 0, winreg.REG_EXPAND_SZ, path)
    print(f'the desktop folder is now {desktop_dir()}', flush=True)


def desktop_link():
    return os.path.join(desktop_dir(), ci.SHORTCUT_NAME)


def file_mark(path):
    """(bytes, modification time) of a file, None when it is missing: equal = not touched."""
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as f:
        return f.read(), os.stat(path).st_mtime_ns


def desktop_problem(found, found_marker, link, marker):
    """What is wrong with the desktop, None when nothing is. `link`: None = no shortcut, True =
    one is there, a file_mark = exactly that one, untouched. `marker`: the installer owns one."""
    if link is None and found is not None:
        return 'there is a shortcut'
    if link is not None and found is None:
        return 'the shortcut is missing'
    if link not in (None, True) and found != link:
        return 'the shortcut was changed or made again'
    if (found_marker == 1) != marker:
        return f'the ownership mark is {found_marker!r}, expected {1 if marker else None}'
    return None


def check_desktop(what, link, marker):
    found = file_mark(desktop_link())
    found_marker = ci.read_hkcu(ci.APP_REG_KEY, DESKTOP_MARKER_VALUE)
    problem = desktop_problem(found, found_marker, link, marker)
    if problem:
        fail(f'{what}: {problem} ({desktop_link()})')
    says = 'no shortcut' if found is None else 'a shortcut' if link is True else 'the same shortcut, untouched'
    ok(f'{what}: {says} on the desktop; the installer owns {"one" if marker else "none"}')


def check_link_target():
    """The installer's shortcut starts the installed program, and takes its icon from that program:
    an icon of the installer would live in a folder the next update removes."""
    script = ('[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); '
              '$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CI_LINK); '
              'ConvertTo-Json -Compress @($s.TargetPath, $s.IconLocation, $s.WorkingDirectory)')
    out = subprocess.run(['powershell', '-NoProfile', '-Command', script], check=True, capture_output=True,
                         env=dict(os.environ, CI_LINK=desktop_link())).stdout.decode('utf-8-sig')
    target, icon, folder = json.loads(out)
    print(f'shortcut: target {target!r}, icon {icon!r}, folder {folder!r}')
    if os.path.normcase(target) != os.path.normcase(ci.installed_exe()) or not os.path.isfile(target):
        fail(f'the desktop shortcut starts {target!r}, not {ci.installed_exe()}')
    icon_file = icon.rsplit(',', 1)[0]
    if icon_file and os.path.normcase(icon_file) != os.path.normcase(ci.installed_exe()):
        fail(f'the desktop shortcut takes its icon from {icon!r}, not from the program')
    ok(f'the desktop shortcut starts {target} and shows its icon')


def write_own_link():
    """A file the USER put on the desktop, under the name the installer would use."""
    with open(desktop_link(), 'wb') as f:
        f.write(b'a shortcut the user made himself')
    return file_mark(desktop_link())


def deny_writing(folder):
    subprocess.run(['icacls', folder, '/deny', f'{os.environ["USERNAME"]}:(WD,AD)'], check=True)
    try:
        open(os.path.join(folder, 'control'), 'w').close()
    except PermissionError:
        ok(f'control: {folder} refuses a file')
    else:
        fail(f'control: {folder} accepted a file')


def allow_writing(folder):
    subprocess.run(['icacls', folder, '/remove:d', os.environ['USERNAME']], check=True)


def require_nothing_installed(when):
    if ci.installed_products():
        fail(f'{when}: still installed: {ci.installed_products()}')


# --- without pages --------------------------------------------------------------------------------

def cmd_desktop_shortcut_test(args):
    """`--app-msi` and `--full-msi` are this build's two variants (one over the other is an update
    at the same version), `--next-msi` a newer app-only one."""
    app, full, newer = (os.path.abspath(p) for p in (args.app_msi, args.full_msi, args.next_msi))
    steps = iter(range(1, 100))

    def run(action, msi, *props, ui='/qn'):
        # ci.msiexec fails the step on any exit code but success
        ci.msiexec(action, msi, *props, ui=ui, log=os.path.join(args.log_dir, f'desktop-{next(steps):02d}.log'))
    asked = f'{DESKTOP_PROPERTY}=1'
    require_nothing_installed('before the test')
    check_desktop('before any install', None, False)

    print('--- a silent first install that does not ask')
    run('/i', app)
    check_desktop('/qn without the property', None, False)
    run('/i', newer, asked)
    check_desktop('an update given the property', None, False)
    run('/x', newer)
    run('/i', app, ui='/passive')
    check_desktop('/passive without the property', None, False)
    run('/x', app)

    print('--- asked for; kept by two updates (the other variant, then a newer version)')
    run('/i', app, asked)
    check_desktop(f'/qn {asked}', True, True)
    check_link_target()
    made = file_mark(desktop_link())
    run('/i', full)
    ci.only_product(ci.FULL_VARIANT)
    check_desktop('the full MSI over it', made, True)
    run('/i', newer, ui='/passive')
    ci.only_product(ci.APP_VARIANT)
    check_desktop('a newer MSI over it, /passive', made, True)
    check_link_target()
    run('/x', newer)
    check_desktop('uninstalled', None, False)

    print('--- deleted by the user: an update does not bring it back; his own one is left alone')
    run('/i', full, asked)
    check_desktop(f'the full MSI, /qn {asked}', True, True)
    os.remove(desktop_link())
    run('/i', app)
    check_desktop('updated after the user deleted it', None, False)
    own = write_own_link()
    run('/i', newer)
    check_desktop("updated beside the user's own shortcut", own, False)
    run('/x', newer)
    check_desktop("uninstalled beside the user's own shortcut", own, False)

    print("--- a first install finds the user's own shortcut")
    run('/i', app, asked)
    check_desktop("the property, with the user's own shortcut there", own, False)
    run('/x', app)
    check_desktop('uninstalled again', own, False)
    os.remove(desktop_link())

    print('--- renamed by the user')
    run('/i', app, asked)
    renamed = os.path.join(desktop_dir(), '我的口述.lnk')
    os.rename(desktop_link(), renamed)
    mark = file_mark(renamed)
    run('/i', newer)
    check_desktop('updated after the user renamed it', None, False)
    run('/x', newer)
    if mark is None or file_mark(renamed) != mark:
        fail(f'{renamed}, which the user renamed, was touched')
    ok('the renamed shortcut is untouched by the update and the uninstall')
    os.remove(renamed)

    real = ci.read_hkcu(USER_SHELL_FOLDERS, 'Desktop')
    with tempfile.TemporaryDirectory() as tmp:
        moved, refusing = os.path.join(tmp, '公司 桌面'), os.path.join(tmp, 'read-only')
        os.makedirs(moved)
        os.makedirs(refusing)
        deny_writing(refusing)
        usual = desktop_link()
        try:
            print('--- the desktop redirected to another folder')
            set_desktop_dir(moved)
            run('/i', app, asked)
            check_desktop('redirected', True, True)
            if os.path.exists(usual):
                fail(f'{usual} appeared: the shortcut belongs on the redirected desktop only')
            made = file_mark(desktop_link())
            run('/i', newer)
            check_desktop('redirected, updated', made, True)
            run('/x', newer)
            check_desktop('redirected, uninstalled', None, False)

            print('--- out of reach during an update: it works, and the shortcut stays the installer\'s')
            run('/i', app, asked)
            made = file_mark(desktop_link())
            set_desktop_dir(UNREACHABLE)
            run('/i', newer)
            check_desktop('updated with the desktop out of reach', None, True)
            set_desktop_dir(moved)
            check_desktop('back in reach', made, True)
            run('/x', newer)
            check_desktop('uninstalled', None, False)

            for what, folder in (('a share that is not there', UNREACHABLE),
                                 ('a folder that is not there', os.path.join(tmp, 'missing')),
                                 ('a folder that refuses files', refusing)):
                print(f'--- the desktop is {what}')
                set_desktop_dir(folder)
                run('/i', app, asked)
                ci.only_product(ci.APP_VARIANT)
                if not os.path.isfile(ci.installed_exe()) or os.path.exists(desktop_link()):
                    fail(f'the desktop is {what}: program {os.path.isfile(ci.installed_exe())}, '
                         f'shortcut {os.path.exists(desktop_link())}')
                run('/x', app)
                require_nothing_installed(f'the desktop is {what}')
                ok(f'the desktop is {what}: installed without a shortcut, and uninstalled')
        finally:
            set_desktop_dir(real)
            allow_writing(refusing)
    check_desktop('at the end', None, False)


# --- the pages ------------------------------------------------------------------------------------

class PageDriver:
    """Answers msiexec's windows the way a person does, and keeps what the pages said."""

    def __init__(self, keys=()):
        self.keys = keys                   # pressed on the first page, names of msi_ui.press ('alt+d')
        self.first = self.last = None      # UI Automation's elements of the page
        self.focus = []                    # the focused control's text, at first and after each key

    def __call__(self, window, buttons):
        if window.title != PAGE_TITLE:
            if buttons in (['OK'], ['&OK']):                       # Windows Installer's own message
                msi_ui.to_front(window.hwnd)
                msi_ui.press('enter')
            return
        if not msi_ui.is_foreground(window.hwnd):
            fail('the page did not open in front of the other windows')
        elements = msi_ui.automation(window.hwnd)
        for e in elements:
            print(f"    {e['type']}: {e['name']!r} focus={e['focus']} {e['toggle']}", flush=True)
        if PAGE_FINISH in buttons:
            self.last = elements
            msi_ui.press('enter')
            return
        self.first = elements
        self.focus.append(msi_ui.focused_text(window.hwnd))
        for key in self.keys:
            msi_ui.press(*key.split('+'))
            self.focus.append(msi_ui.focused_text(window.hwnd))


def page_text(elements):
    return '\n'.join(e['name'] for e in elements or () if e['type'] == 'Text')


def check_box(elements):
    """The state of the page's one check box, 'On' / 'Off'; None when the page has none."""
    boxes = [e for e in elements or () if e['type'] == 'CheckBox']
    if not boxes:
        return None
    if len(boxes) != 1 or not boxes[0]['name'].startswith(PAGE_CHECK_BOX):
        fail(f'the check boxes of the first page are {boxes}')
    return boxes[0]['toggle']


def has_progress(seen):
    return any(cls == PROGRESS_BAR for _, _, texts in seen for cls, _ in texts)


def run_by_hand(msi, label, shots, driver):
    """msiexec /i <msi> with the full interface, which is what a double click runs (the log is the
    only extra): (exit code, every window seen)."""
    cmd = ['msiexec', '/i', os.path.abspath(msi), '/l*v', os.path.join(os.path.abspath(shots), f'{label}.log')]
    print('$', ' '.join(cmd), flush=True)
    proc = subprocess.Popen(cmd)
    try:
        seen = msi_ui.watch(proc, driver, shots, label)
    except TimeoutError as e:
        fail(str(e))
    print(f'msiexec exit {proc.returncode}')
    return proc.returncode, seen


def no_page_problem(seen, progress):
    """An update by hand shows nothing but Windows Installer's own windows ("Preparing to
    install..." on a slow start, then one named after the product), with its progress bar,
    exactly as before there were pages. None when that holds."""
    titles = {title for title, _, _ in seen}
    other = sorted(t for t in titles if t != INSTALLER_TITLE and not t.startswith(f'{ci.APP_DISPLAY_PREFIX} ('))
    if other:
        return f'unexpected windows {other}'
    if progress and not has_progress(seen):
        return f"Windows Installer's own progress window was not shown; windows: {seen}"
    return None


def check_no_page(what, seen, progress):
    problem = no_page_problem(seen, progress)
    if problem:
        fail(f'{what}: {problem}')
    ok(f"{what}: no page; Windows Installer's own window only"
       f"{', with its progress bar' if has_progress(seen) else ''}")


def cmd_first_install_test(args):
    """The first install by hand (cancelled, unticked, ticked), then what must show no page. Every
    window is screenshotted into --shots."""
    os.makedirs(args.shots, exist_ok=True)
    app, newer = os.path.abspath(args.app_msi), os.path.abspath(args.next_msi)
    version = ci.numeric_version(args.version)

    def uninstall(msi, label):
        ci.msiexec('/x', msi, log=os.path.join(args.shots, f'{label}-uninstall.log'))
    require_nothing_installed('before the test')
    check_desktop('before any install', None, False)

    for label, keys in (('1-esc', ('esc',)), ('2-close', ('alt+f4',)), ('2-cancel', ('tab', 'enter'))):
        page = PageDriver(keys)
        code, _ = run_by_hand(app, label, args.shots, page)
        if page.first is None or page.last is not None or code != USER_EXIT or os.path.exists(ci.installed_exe()):
            fail(f'{label}: exit {code}, first page {page.first}, last page {page.last}')
        require_nothing_installed(label)
        ok(f'{" ".join(keys)}: msiexec ended with {USER_EXIT} and nothing was installed')
    text = page_text(page.first)
    for want in (PAGE_HEADING.format(version=version), ci.install_dir(), PAGE_PER_USER):
        if want not in text:
            fail(f'the first page does not say {want!r}: {text!r}')
    if check_box(page.first) != 'On':
        fail(f'the check box is {check_box(page.first)!r}, expected ticked')
    ok('the first page names the version, the folder and the per-user install; the box is ticked')

    page = PageDriver(('alt+d', 'alt+i'))
    code, _ = run_by_hand(app, '3-unticked', args.shots, page)
    if code != 0 or PAGE_OPEN_START not in page_text(page.last):
        fail(f'unticked: exit {code}, last page {page.last}')
    check_desktop('unticked with Alt+D, installed with Alt+I', None, False)
    uninstall(app, '3-unticked')

    page = PageDriver(('tab', 'tab', 'tab', 'enter'))
    code, seen = run_by_hand(app, '4-ticked', args.shots, page)
    # the task dialog draws the check box itself: it is no window, so its turn has no text
    if page.focus[:4] != [PAGE_INSTALL, PAGE_CANCEL, '', PAGE_INSTALL]:
        fail(f'the tab order is {page.focus}')
    if code != 0 or any(want not in page_text(page.last)
                        for want in (PAGE_DONE_HEADING.format(version=version), PAGE_OPEN_DESKTOP)):
        fail(f'ticked: exit {code}, last page {page.last}')
    if not has_progress(seen):
        fail(f'no progress window between the pages: {seen}')
    ok(f'tab order {page.focus[:4]}; Enter installs; progress; the last page names the desktop')
    check_desktop('ticked', True, True)
    check_link_target()
    made = file_mark(desktop_link())

    code, seen = run_by_hand(newer, '5-update', args.shots, PageDriver())
    if code != 0 or ci.installed_version(ci.installed_products()[0][0]) != args.next_version:
        fail(f'the update by hand ended with {code}; installed {ci.installed_products()}')
    check_no_page('a newer MSI by hand', seen, progress=True)
    check_desktop('updated by hand', made, True)
    code, seen = run_by_hand(newer, '6-same-again', args.shots, PageDriver())
    if code != 0:
        fail(f'the same MSI again ended with {code}')
    check_no_page('the same MSI again', seen, progress=False)
    code, seen = run_by_hand(app, '7-older', args.shots, PageDriver())
    if code != DOWNGRADE_EXIT or not any(DOWNGRADE_TEXT in text for _, _, texts in seen for _, text in texts):
        fail(f'an older MSI ended with {code}; windows {seen}')
    check_no_page('an older MSI', seen, progress=False)
    check_desktop('after both', made, True)
    uninstall(newer, '7-older')
    check_desktop('uninstalled', None, False)

    own = write_own_link()
    page = PageDriver(('enter',))
    code, _ = run_by_hand(app, '8-own-shortcut', args.shots, page)
    if code != 0 or check_box(page.first) is not None or PAGE_LINK_THERE not in page_text(page.first):
        fail(f"the user's own shortcut is there: exit {code}, first page {page.first}")
    uninstall(app, '8-own-shortcut')
    check_desktop("with the user's own shortcut there", own, False)
    os.remove(desktop_link())

    real = ci.read_hkcu(USER_SHELL_FOLDERS, 'Desktop')
    with tempfile.TemporaryDirectory() as refusing:
        deny_writing(refusing)
        set_desktop_dir(refusing)
        try:
            page = PageDriver(('enter',))
            code, _ = run_by_hand(app, '9-read-only-desktop', args.shots, page)
            if code != 0 or PAGE_LINK_FAILED not in page_text(page.last):
                fail(f'a read-only desktop: exit {code}, last page {page.last}')
            ok('a desktop that refuses the shortcut: installed, and the last page says so')
            uninstall(app, '9-read-only-desktop')
        finally:
            set_desktop_dir(real)
            allow_writing(refusing)
    require_nothing_installed('at the end')


def check_previous_by_hand(args, previous_msi, new_msi):
    """This build's MSI opened by hand over the previous public release (ci.py
    previous-upgrade-test): no page, the usual progress window, nothing on the desktop."""
    shots = os.path.join(args.log_dir, 'first-install')
    os.makedirs(shots, exist_ok=True)
    ci.msiexec('/i', previous_msi, log=os.path.join(args.log_dir, 'previous-3-prev-app.log'))
    code, seen = run_by_hand(new_msi, 'previous-by-hand', shots, PageDriver())
    if code != 0:
        fail(f'the update by hand from the previous release ended with {code}')
    ci.product_version_of(ci.APP_VARIANT, ci.numeric_version(args.version))
    check_no_page('this MSI by hand over the previous release', seen, progress=True)
    check_desktop('updated by hand from the previous release', None, False)
    ci.msiexec('/x', new_msi, log=os.path.join(args.log_dir, 'previous-3-uninstall.log'))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('desktop-shortcut-test')
    for name in ('--app-msi', '--full-msi', '--next-msi', '--log-dir'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_desktop_shortcut_test)
    p = sub.add_parser('first-install-test')
    for name in ('--app-msi', '--next-msi', '--version', '--next-version', '--shots'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_first_install_test)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
