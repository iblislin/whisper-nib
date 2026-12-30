#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Windows steps of #139 (docs/windows-msi.md, 第一次安裝的頁面與桌面捷徑): who gets a desktop
shortcut, what updates and an uninstall do to one, and the dialogs of an install by hand, driven
on the runner's real desktop with real keys (msi_ui.py).

    desktop-shortcut-test   /qn and /passive: the property, updates, a deleted / renamed / own
                            shortcut, a redirected, unreachable or read-only desktop
    first-install-test      the pages: Esc, Cancel, stopped half-way, unticked, ticked, tab order,
                            what a screen reader gets; only the progress window for a newer or the
                            same MSI; and /passive shows Windows Installer's own window, not ours

ci.py previous-upgrade-test uses check_previous_by_hand, once more with the program running. Every check prints what it measured and
exits non-zero on failure. Both commands start and end with nothing installed, and are for a CI
runner only: they redirect the desktop folder and put it back.
"""
import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ci       # noqa: E402
import msi_ui   # noqa: E402
from ci import fail, ok      # noqa: E402
from whispernib import homophone_candidates as hc      # noqa: E402  (ci put src/ on the path)
from whispernib import install_files      # noqa: E402

# WhisperWriter.wxs: the HKCU mark that says the installer made the shortcut, the public property.
DESKTOP_MARKER_VALUE = 'DesktopShortcut'
DESKTOP_PROPERTY = 'DESKTOPSHORTCUT'
USER_SHELL_FOLDERS = r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders'
# Windows Installer's own policy (installer_closes_no_program)
POLICY_KEY = r'Software\Policies\Microsoft\Windows\Installer'
POLICY_VALUE = 'DisableAutomaticApplicationShutdown'
# WhisperWriter.wxs, InstallerUI: what the dialogs say
PAGE_TITLE = '安裝 WhisperNib'
PAGE_HEADING = '安裝 WhisperNib {version}'
PAGE_DONE_HEADING = '已安裝 WhisperNib {version}'
PAGE_CHECK_BOX = '在桌面建立捷徑(&D)'
PAGE_INSTALL, PAGE_CANCEL, PAGE_FINISH = '安裝(&I)', '取消', '完成'
PAGE_PER_USER = '只為目前的使用者安裝，不需要系統管理員權限。'
PAGE_OPEN_START = '從「開始」功能表開啟 WhisperNib。'
PAGE_OPEN_DESKTOP = '從「開始」功能表或桌面上的捷徑開啟 WhisperNib。'
PAGE_LINK_THERE = '桌面上已經有 WhisperNib 捷徑，安裝程式不會更動它。'
PROGRESS_UPDATING = '正在更新到 WhisperNib {version}…'
STOP_GO_ON, STOP_YES = '繼續(&C)', '停止(&S)'          # the question behind the progress window's 取消
CLOSE = '關閉'                                       # the pages after a cancelled or failed install
CANCELLED_TEXT = '已取消，這台電腦沒有任何變更。'
MESSAGE_OK = '確定'
IN_USE_TEXT = '按「確定」會先關閉下面正在執行的程式，再繼續。完成後請自己重新開啟。'
MSI_DIALOG = 'MsiDialogCloseClass'                   # the window class of a dialog of the package
MESSAGE_BOX = '#32770'                               # the window class of a Windows message box
SETTLE_S = 10          # after the engine's start, before anybody asks who uses the files (start_program)
INSTALLER_TITLE = 'Windows Installer'                # its own window, before it has read the package
PROGRESS_BAR = 'msctls_progress32'
USER_EXIT = 1602                                    # msiexec: the user cancelled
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

    def __init__(self, keys=(), stop=False):
        self.keys = keys                   # pressed on the first page, names of msi_ui.press ('alt+d')
        self.stop = stop                   # press 取消 on the progress window and say yes
        self.first = self.last = None      # what a screen reader gets from the two pages
        self.said = []                     # the text of every other dialog that had to be answered
        self.focus = []                    # the focused control's text, at first and after each key
        self.ticks = []                    # the check box after each key

    def __call__(self, window, buttons):
        if window.cls != MSI_DIALOG:
            return                                                 # Windows Installer's own windows
        if buttons == [PAGE_CANCEL]:                               # the progress window
            if self.stop:
                # its one button has the focus; Esc does nothing on a dialog that waits for nobody
                msi_ui.to_front(window.hwnd)
                msi_ui.press('enter')
            return
        elements = screen_reader(window.hwnd)
        for e in elements:
            print(f"    {e['type']}: {e['name']!r} focus={e['focus']} checked={e['checked']}", flush=True)
        if PAGE_INSTALL in buttons:
            if not msi_ui.is_foreground(window.hwnd):
                fail('the page did not open in front of the other windows')
            self.first = elements
            self.focus.append(msi_ui.focused_text(window.hwnd))
            for key in self.keys:
                msi_ui.press(*key.split('+'))
                self.focus.append(msi_ui.focused_text(window.hwnd))
                self.ticks.append(check_box(screen_reader(window.hwnd)))
            return
        msi_ui.to_front(window.hwnd)
        if STOP_YES in buttons:
            if msi_ui.focused_text(window.hwnd) != STOP_GO_ON:     # Enter must not stop anything
                fail(f'the question about stopping starts on {msi_ui.focused_text(window.hwnd)!r}')
            msi_ui.press('alt', 's')
            return
        if PAGE_FINISH in buttons:
            self.last = elements
        else:
            self.said.append(page_text(elements))
        msi_ui.press('enter')


def screen_reader(hwnd):
    """What a screen reader gets from every control of a dialog, in tab order; empty once it is
    closed."""
    try:
        return [msi_ui.accessible(c.hwnd) for c in msi_ui.controls(hwnd)]
    except OSError:
        return []


def page_text(elements):
    return '\n'.join(e['name'] for e in elements or () if e['type'] == 'Text')


def check_box(elements):
    """The state of the page's one check box, True / False; None when the page has none."""
    boxes = [e for e in elements or () if e['type'] == 'CheckBox']
    if not boxes:
        return None
    if len(boxes) != 1 or boxes[0]['name'] != PAGE_CHECK_BOX.replace('&', ''):
        fail(f'the check boxes of the first page are {boxes}')
    return boxes[0]['checked']


def has_progress(seen):
    return any(cls == PROGRESS_BAR for _, _, texts in seen for cls, _ in texts)


CLOSING_SAMPLES = 3     # a dialog is torn down within a few samples (50 ms apart, plus the reading)


def closing_dialogs(timeline):
    """#227: the windows of `timeline` (msi_ui.watch's [state, samples] runs, the last one taken
    after msiexec ended) that were a dialog of the package caught while it was torn down.

    A dialog with no control at all is being built or destroyed, so one sample of it says nothing.
    It is dropped only when the sample after it has no such window or shows it with the progress
    bar, and it lasted at most CLOSING_SAMPLES samples. One that stays (it is still bare in the next
    sample, or msiexec ended with it on screen, or it lasted longer) is reported like any other."""
    dropped, kept = set(), set()
    for i, (state, samples) in enumerate(timeline):
        after = timeline[i + 1][0] if i + 1 < len(timeline) else None
        for window in state:
            if window[1] != MSI_DIALOG or window[2]:
                continue
            same = [w for w in after or () if w[:2] == window[:2]]
            going = after is not None and all(has_progress([w]) for w in same)
            (dropped if going and samples <= CLOSING_SAMPLES else kept).add(window)
    return dropped - kept


def run_by_hand(msi, label, shots, driver, *options):
    """msiexec /i <msi> with the full interface, which is what a double click runs (the log is the
    only extra): (exit code, every window seen, except a dialog caught while it closed).
    `options`: /passive, to see what that shows."""
    cmd = ['msiexec', '/i', os.path.abspath(msi), *options,
           '/l*v', os.path.join(os.path.abspath(shots), f'{label}.log')]
    print('$', ' '.join(cmd), flush=True)
    proc = subprocess.Popen(cmd)
    timeline = []
    try:
        seen = msi_ui.watch(proc, driver, shots, label, timeline=timeline)
    except TimeoutError as e:
        fail(str(e))
    print(f'msiexec exit {proc.returncode}')
    closing = closing_dialogs(timeline)
    if closing:
        print(f'  not counted, a dialog seen while it closed: {sorted(closing)}', flush=True)
    return proc.returncode, [w for w in seen if w not in closing]


def only_progress_problem(seen, text):
    """An update by hand shows Windows Installer's "Preparing to install..." and then nothing but
    our progress window, saying `text`: no page and nothing to answer. None when that holds."""
    ours = [w for w in seen if w[0] != INSTALLER_TITLE]
    other = [w for w in ours if w[1] != MSI_DIALOG or not has_progress([w])]
    if other:
        return f'unexpected windows {other}'
    if not any(text in shown for _, _, texts in ours for _, shown in texts):
        return f'no progress window saying {text!r}; windows: {seen}'
    return None


def check_only_progress(what, seen, driver, text):
    problem = only_progress_problem(seen, text)
    if problem or driver.said:
        fail(f'{what}: {problem}; answered: {driver.said}')
    ok(f'{what}: only the progress window ({text}); it closed by itself')


def built_in_problem(seen):
    """/passive, which the in-app update uses: Windows Installer's own window with its progress
    bar, none of ours, as before there were dialogs. None when that holds."""
    ours = [w for w in seen if w[1] == MSI_DIALOG]
    if ours:
        return f'dialogs of the package: {ours}'
    if not has_progress(seen):
        return f"Windows Installer's own progress window was not shown; windows: {seen}"
    return None


def built_in_fonts_problem(log):
    """Windows Installer picks the font of its own windows by the code page of the database, and
    writes it into the verbose log: before there were dialogs it asked for character set 0 or 1
    (its default), never for that of a language. None when that still holds."""
    asked = re.findall(r'Font created\.\s+Charset: Req=(\d+)', log)
    if not asked:
        return 'the log names no font'
    if set(asked) - {'0', '1'}:
        return f'character sets {sorted(set(asked))}'
    return None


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

    for label, keys, stop in (('1-esc', ('esc',), False), ('2-close', ('alt+f4',), False),
                              ('2-cancel', ('tab', 'enter'), False), ('2-stop', ('enter',), True)):
        page = PageDriver(keys, stop)
        code, _ = run_by_hand(app, label, args.shots, page)
        if page.first is None or page.last is not None or page.said != [CANCELLED_TEXT] or code != USER_EXIT \
                or os.path.exists(ci.installed_exe()):
            fail(f'{label}: exit {code}, first page {page.first}, last page {page.last}, then {page.said}')
        require_nothing_installed(label)
        ok(f'{" ".join(keys)}{", then stopped on the progress window" if stop else ""}: msiexec ended with '
           f'{USER_EXIT} and nothing was installed')
        check_desktop(label, None, False)
    text = page_text(page.first)
    for want in (PAGE_HEADING.format(version=version), ci.install_dir(), PAGE_PER_USER):
        if want not in text:
            fail(f'the first page does not say {want!r}: {text!r}')
    if check_box(page.first) is not True:
        fail(f'the check box is {check_box(page.first)!r} for a screen reader, expected ticked')
    ok('the first page names the version, the folder and the per-user install; the box is ticked')

    page = PageDriver(('alt+d', 'alt+i'))
    code, _ = run_by_hand(app, '3-unticked', args.shots, page)
    if code != 0 or page.ticks[0] is not False or PAGE_OPEN_START not in page_text(page.last):
        fail(f'unticked: exit {code}, check box {page.ticks}, last page {page.last}')
    check_desktop('unticked with Alt+D, installed with Alt+I', None, False)
    uninstall(app, '3-unticked')

    page = PageDriver(('tab', 'tab', 'space', 'space', 'tab', 'enter'))
    code, seen = run_by_hand(app, '4-ticked', args.shots, page)
    if page.focus[:6] != [PAGE_INSTALL, PAGE_CANCEL, PAGE_CHECK_BOX, PAGE_CHECK_BOX, PAGE_CHECK_BOX, PAGE_INSTALL] \
            or page.ticks[:5] != [True, True, False, True, True]:
        fail(f'the tab order is {page.focus}, the check box {page.ticks}')
    if code != 0 or any(want not in page_text(page.last)
                        for want in (PAGE_DONE_HEADING.format(version=version), PAGE_OPEN_DESKTOP)):
        fail(f'ticked: exit {code}, last page {page.last}')
    if not has_progress(seen):
        fail(f'no progress window between the pages: {seen}')
    ok(f'tab order {page.focus[:3]}, Space toggles; Enter installs; progress; the last page names the desktop')
    check_desktop('ticked', True, True)
    check_link_target()
    made = file_mark(desktop_link())

    page = PageDriver()
    code, seen = run_by_hand(args.full_msi, '5-other-variant', args.shots, page)
    if code != 0:
        fail(f'the full MSI over the app-only one ended with {code}')
    ci.only_product(ci.FULL_VARIANT)
    check_only_progress('the other variant by hand', seen, page, PROGRESS_UPDATING.format(version=version))
    check_desktop('the other variant by hand', made, True)
    page = PageDriver()
    code, seen = run_by_hand(newer, '5-update', args.shots, page)
    if code != 0 or ci.installed_version(ci.installed_products()[0][0]) != args.next_version:
        fail(f'the update by hand ended with {code}; installed {ci.installed_products()}')
    check_only_progress('a newer MSI by hand', seen, page, PROGRESS_UPDATING.format(version=args.next_version))
    check_desktop('updated by hand', made, True)
    page = PageDriver()
    code, seen = run_by_hand(newer, '6-same-again', args.shots, page)
    if code != 0:
        fail(f'the same MSI again ended with {code}')
    check_only_progress('the same MSI again', seen, page, args.next_version)
    page = PageDriver()
    code, seen = run_by_hand(app, '7-older', args.shots, page)
    if code != DOWNGRADE_EXIT or page.said != [DOWNGRADE_TEXT]:
        fail(f'an older MSI ended with {code}; answered {page.said}; windows {seen}')
    ok(f'an older MSI: the same single message as before ({DOWNGRADE_TEXT})')
    check_desktop('after both', made, True)
    uninstall(newer, '7-older')
    check_desktop('uninstalled', None, False)

    ci.msiexec('/i', app, log=os.path.join(args.shots, '7-passive-old.log'))
    page = PageDriver()
    code, seen = run_by_hand(newer, '7-passive', args.shots, page, '/passive')
    with open(os.path.join(args.shots, '7-passive.log'), 'rb') as f:
        problem = built_in_problem(seen) or built_in_fonts_problem(ci.decode_msi_log(f.read()))
    if code != 0 or problem or page.said:
        fail(f'/passive ended with {code}: {problem}')
    ok("/passive: Windows Installer's own window with its progress bar, in its own font, none of ours")
    uninstall(newer, '7-passive')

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
            if code != 0 or len(page.said) != 1 or ci.SHORTCUT_NAME not in page.said[0] or page.last is None:
                fail(f'a read-only desktop: exit {code}, said {page.said}, last page {page.last}')
            ok(f'a desktop that refuses the shortcut: installed, after one message: {page.said[0]!r}')
            uninstall(app, '9-read-only-desktop')
        finally:
            set_desktop_dir(real)
            allow_writing(refusing)
    set_desktop_dir(UNREACHABLE)
    try:
        page = PageDriver(('enter',))
        code, _ = run_by_hand(app, '9-unreachable-desktop', args.shots, page)
        if code != 0 or page.said or check_box(page.first) is not None or PAGE_OPEN_START not in page_text(page.last):
            fail(f'an unreachable desktop: exit {code}, first page {page.first}, last page {page.last}')
        ok('a desktop out of reach: no check box, installed, the last page names the Start menu only')
        uninstall(app, '9-unreachable-desktop')
    finally:
        set_desktop_dir(real)
    require_nothing_installed('at the end')


def message_boxes():
    """What the message boxes of the installed program say: PyInstaller's "Unhandled exception in script"
    is one. Only titles and texts of windows are read, no file."""
    exe = os.path.basename(ci.installed_exe()).lower()
    return [' | '.join([box.title] +[part.text for part in msi_ui.controls(box.hwnd) if part.text])
            for box in msi_ui.windows(exe) if box.cls == MESSAGE_BOX]


def start_program():
    """The installed program, up: its engine runs. Its libraries alone are not enough: msiexec then finds a
    program still starting, cannot close it, and gives up (#240, seen on a fresh runner, where a first start
    takes longer). The model is the one the earlier full install left.

    NOTHING here asks the Restart Manager who has the installed files open before the program is up (#557).
    While it looks at a file that was just installed, the program that loads the same file gets "in use by
    another process" and stands at a message box: 2 of 10 starts on a Windows 11, none of 12 without the
    question. The list of processes and the windows are read instead."""
    before = ci.servers_running()
    program = subprocess.Popen([ci.installed_exe()])
    boxes = []

    def settled():
        boxes[:] = message_boxes()
        return boxes or program.poll() is not None or ci.servers_running() > before
    try:
        ci.wait_for('the program to start its engine', settled, 120)
        if boxes:
            fail(f'the installed program stands at a message box: {boxes}')
    except SystemExit:      # run 52501020061 failed here and nothing said where the program stood
        print(f'message boxes: {message_boxes()}', flush=True)
        print_holders('no engine', program)
        subprocess.run(['tasklist', '/V', '/FI', 'IMAGENAME eq whisper*'])
        ci.app_log_tail()
        raise
    if program.poll() is not None:
        fail(f'the installed program ended by itself with {program.returncode}: nothing is in use')
    time.sleep(SETTLE_S)
    return program


def candidate_files():
    """The two data files that the program maps for the list of candidates."""
    folder = os.path.join(ci.install_dir(), '_internal', 'whispernib')
    return [os.path.join(folder, name) for name in (hc.LEXICON_FILE, hc.MODEL_FILE)]


@contextlib.contextmanager
def installer_closes_no_program(reg=None):
    """The policy that keeps Windows Installer from closing programs. The property MSIRESTARTMANAGERCONTROL is not
    enough: the removal of the older version is an installation of its own, does not get it, and closed the
    program. With the policy 0.5.0-rc.8 lost both files on a Windows 11 (2026-12-29)."""
    if reg is None:
        import winreg as reg
    with reg.CreateKeyEx(reg.HKEY_LOCAL_MACHINE, POLICY_KEY, 0, reg.KEY_SET_VALUE) as key:
        reg.SetValueEx(key, POLICY_VALUE, 0, reg.REG_DWORD, 1)
        try:
            yield
        finally:
            reg.DeleteValue(key, POLICY_VALUE)


def cmd_unclosed_update_test(args):
    """#533: an MSI over a program that it does NOT close (on a real computer: an installation from another
    session). The runner is an administrator, and only then does Windows Installer leave a deletion to the next
    restart. The program must have both files of the candidates in use before, and must still run afterwards, or
    nothing was shown."""
    ci.msiexec('/i', os.path.abspath(args.app_msi), log=os.path.join(args.log_dir, 'unclosed-0.log'))
    before = install_files.queued_here(install_files.read_operations(), ci.install_dir())
    program = start_program()
    try:
        ci.wait_for('the program to use both files of the candidates',
                    lambda: all(program.pid in install_files.programs_using([path]) for path in candidate_files()), 120)
        with installer_closes_no_program():
            ci.msiexec('/i', os.path.abspath(args.next_msi), log=os.path.join(args.log_dir, 'unclosed-1.log'))
        print_holders('after the update', program)
        if program.poll() is not None:
            fail('the program was closed: this shows nothing about files in use')
        queued = [op for op in install_files.queued_here(install_files.read_operations(), ci.install_dir())
                  if op not in before]
        if queued:
            fail(f'the next restart would change the new version: {queued}')
        missing = [path for path in candidate_files() if not os.path.exists(path)]
        if missing or ci.bundle_version(ci.install_dir()) != args.next_version:
            fail(f'missing: {missing}; the install dir holds {ci.bundle_version(ci.install_dir())}')
    finally:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(program.pid)])
    ok('an update over a program that was not closed leaves nothing to the next restart')
    ci.msiexec('/x', os.path.abspath(args.next_msi), log=os.path.join(args.log_dir, 'unclosed-2.log'))


def print_holders(when, program):
    """For the log: whether the program started here still runs, and who has files of the install
    folder open (the Restart Manager's answer, which is what msiexec asks)."""
    holders = install_files.programs_using(install_files.files_in(ci.install_dir()))
    state = 'none started' if program is None else f'pid {program.pid}, exit code {program.poll()}'
    print(f'{when}: program {state}; files in use by {holders}', flush=True)


def check_previous_by_hand(args, previous_msi, new_msi, running):
    """This build's MSI opened by hand over the previous public release (ci.py
    previous-upgrade-test): no page, our progress window, nothing on the desktop. With that
    release's program `running`: one question, whose default button closes it; nothing is left
    for the next restart (#130)."""
    shots = os.path.join(args.log_dir, 'first-install')
    os.makedirs(shots, exist_ok=True)
    name = 'previous-running' if running else 'previous-by-hand'
    ci.msiexec('/i', previous_msi, log=os.path.join(args.log_dir, f'{name}-prev-app.log'))
    program = start_program() if running else None

    def queued():
        return install_files.queued_here(install_files.read_operations(), ci.install_dir())
    before = queued()
    if running:
        print_holders('before msiexec', program)
    page = PageDriver()
    code, seen = run_by_hand(new_msi, name, shots, page)
    if code != 0:
        print_holders('after msiexec', program)
        print(f"the program's log:\n{ci.app_log_tail()}", flush=True)
        fail(f'the update by hand from the previous release ended with {code}; said {page.said}')
    ci.product_version_of(ci.APP_VARIANT, ci.numeric_version(args.version))
    text = PROGRESS_UPDATING.format(version=ci.numeric_version(args.version))
    if running:
        if page.said != [IN_USE_TEXT] or program.poll() is None or queued() != before:
            fail(f'with the program running: said {page.said}, program {program.poll()}, queued {queued()}')
        ok(f'the program was running: one question, Enter closed it (exit {program.returncode}); exit 0, '
           'nothing queued for the next restart')
    else:
        check_only_progress('this MSI by hand over the previous release', seen, page, text)
    check_desktop('updated by hand from the previous release', None, False)
    ci.msiexec('/x', new_msi, log=os.path.join(args.log_dir, f'{name}-uninstall.log'))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('desktop-shortcut-test')
    for name in ('--app-msi', '--full-msi', '--next-msi', '--log-dir'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_desktop_shortcut_test)
    p = sub.add_parser('first-install-test')
    for name in ('--app-msi', '--full-msi', '--next-msi', '--version', '--next-version', '--shots'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_first_install_test)
    p = sub.add_parser('unclosed-update-test')
    for name in ('--app-msi', '--next-msi', '--next-version', '--log-dir'):
        p.add_argument(name, required=True)
    p.set_defaults(func=cmd_unclosed_update_test)
    args = ap.parse_args(argv)
    args.func(args)


if __name__ == '__main__':
    main()
