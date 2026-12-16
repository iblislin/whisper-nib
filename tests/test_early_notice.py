# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The early notification of a second launch that waits for a starting copy (#138).

Windows calls run against fake user32 / shell32 / kernel32 objects (nothing here was run on
Windows), Linux against a fake Popen; the import test runs a fresh interpreter. The claim loop's
side of it (once, only the waiter, removed at every way out) is in test_single_instance.py.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sandboxed  # noqa: E402,F401

from whisperwriter import early_notice  # noqa: E402


# --------------------------------------------------------------------------------------------
# the user's language, without Qt's translator
# --------------------------------------------------------------------------------------------

class SavedLanguageSpec(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, 'config.yaml')

    def write(self, text):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(text)
        return early_notice.saved_language(self.path)

    def test_a_named_language_under_misc_is_read(self):
        self.assertEqual(self.write('misc:\n  print_to_terminal: true\n  ui_language: zh_TW\n'),
                         'zh_TW')
        self.assertEqual(self.write('misc:\n  ui_language: en\n'), 'en')

    def test_quotes_and_a_trailing_comment_are_ignored(self):
        self.assertEqual(self.write("misc:\n  ui_language: 'zh_TW'   # the window language\n"),
                         'zh_TW')
        self.assertEqual(self.write('misc:\n  ui_language: "en"\n'), 'en')

    def test_auto_unset_and_unknown_values_leave_it_to_the_system(self):
        self.assertIsNone(self.write('misc:\n  ui_language: auto\n'))
        self.assertIsNone(self.write('misc:\n  print_to_terminal: true\n'))
        self.assertIsNone(self.write('misc:\n  ui_language: fr\n'))
        self.assertIsNone(self.write(''))

    def test_the_same_key_in_another_section_does_not_count(self):
        self.assertIsNone(self.write('other:\n  ui_language: zh_TW\nmisc:\n  x: 1\n'))
        # control: the same text with the section named misc is read
        self.assertEqual(self.write('other:\n  x: 1\nmisc:\n  ui_language: zh_TW\n'), 'zh_TW')

    def test_a_missing_or_unreadable_file_is_none_not_an_error(self):
        self.assertIsNone(early_notice.saved_language(os.path.join(self.dir.name, 'nope.yaml')))
        with open(self.path, 'wb') as f:
            f.write(b'misc:\n  ui_language: \xff\xfe\n')
        self.assertIsNone(early_notice.saved_language(self.path))     # not UTF-8


class FakeLanguagesKernel32:
    """GetUserPreferredUILanguages as the real one behaves: size first, then the multi-string."""

    def __init__(self, tags, ok=True):
        # wchar_t is 2 bytes on Windows and 4 on Linux, where this test runs
        encoding = 'utf-16-le' if ctypes.sizeof(ctypes.c_wchar) == 2 else 'utf-32-le'
        self.width = ctypes.sizeof(ctypes.c_wchar)
        self.data = ('\0'.join(tags) + '\0\0').encode(encoding)
        self.ok = ok
        self.calls = 0

    def GetUserPreferredUILanguages(self, flags, count_ref, buffer, size_ref):
        self.calls += 1
        assert flags == early_notice.MUI_LANGUAGE_NAME
        if not self.ok:
            return 0
        if buffer is None:
            size_ref._obj.value = len(self.data) // self.width
            return 1
        ctypes.memmove(buffer, self.data, len(self.data))
        return 1


class ChooseLanguageSpec(unittest.TestCase):
    NO_CONFIG = '/nonexistent/config.yaml'

    def choose(self, **kwargs):
        kwargs.setdefault('config_path', self.NO_CONFIG)
        return early_notice.choose_language(**kwargs)

    def test_windows_follows_the_display_language_list(self):
        for tags, expected in ((['zh-TW', 'en-US'], 'zh_TW'), (['zh-Hant-TW'], 'zh_TW'),
                               (['zh-HK'], 'zh_TW'), (['zh-CN', 'zh-TW'], 'en'),
                               (['en-US', 'zh-TW'], 'en'), (['ja-JP'], 'en'), ([], 'en')):
            k = FakeLanguagesKernel32(tags)
            self.assertEqual(self.choose(platform='win32', kernel32=k), expected, tags)

    def test_windows_calls_the_api_twice_size_then_list(self):
        k = FakeLanguagesKernel32(['zh-TW'])
        self.choose(platform='win32', kernel32=k)
        self.assertEqual(k.calls, 2)

    def test_a_failing_windows_call_is_english(self):
        self.assertEqual(self.choose(platform='win32', kernel32=FakeLanguagesKernel32(['zh-TW'],
                                                                                    ok=False)),
                         'en')

    def test_linux_follows_the_locale_variables_in_qts_order(self):
        for env, expected in (({'LANG': 'zh_TW.UTF-8'}, 'zh_TW'),
                              ({'LANG': 'en_US.UTF-8'}, 'en'),
                              ({'LANG': 'en_US.UTF-8', 'LC_ALL': 'zh_TW.UTF-8'}, 'zh_TW'),
                              ({'LANGUAGE': 'zh_TW:en', 'LANG': 'en_US.UTF-8'}, 'zh_TW'),
                              ({'LANG': 'zh_CN.UTF-8'}, 'en'),
                              ({'LANG': 'zh_TW@euro'}, 'zh_TW'),
                              ({'LANG': 'C'}, 'en'), ({}, 'en')):
            self.assertEqual(self.choose(platform='linux', environ=env), expected, env)

    def test_the_saved_setting_wins_over_the_system(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'config.yaml')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('misc:\n  ui_language: en\n')
            self.assertEqual(self.choose(platform='linux', environ={'LANG': 'zh_TW.UTF-8'},
                                         config_path=path), 'en')

    def test_it_never_raises(self):
        with mock.patch.object(early_notice, 'system_ui_languages', side_effect=OSError('x')):
            self.assertEqual(self.choose(platform='linux', environ={}), 'en')

    def test_texts_in_both_languages_are_not_the_same_string(self):
        self.assertEqual(early_notice.texts('zh_TW'),
                         ('WhisperNib 正在啟動', '電腦剛開機時可能要一分多鐘，好了會自動打開視窗。'))
        title, text = early_notice.texts('en')
        self.assertIn('starting', title)
        self.assertIn('opens by itself', text)

    def test_the_zh_tw_texts_here_are_the_ones_in_the_catalogue(self):
        # the Qt translator cannot be used by the waiting launch, so the texts are copied; this
        # keeps the copy and translations/whisperwriter_zh_TW.ts from drifting apart
        from PySide6.QtCore import QCoreApplication
        self.app = QCoreApplication.instance() or QCoreApplication(['test'])
        from whisperwriter import i18n
        for source, copy in early_notice.ZH_TW.items():
            self.assertEqual(i18n.translate_in('zh_TW', 'early_notice', source), copy)


# --------------------------------------------------------------------------------------------
# Windows (fake user32 / shell32)
# --------------------------------------------------------------------------------------------

class FakeUser32:
    def __init__(self, window=0x500, fail=None):
        self.window = window
        self.fail = fail or {}
        self.calls = []

    def CreateWindowExW(self, *args):
        self.calls.append(('CreateWindowExW', args))
        if 'CreateWindowExW' in self.fail:
            raise self.fail['CreateWindowExW']
        return self.window

    def DestroyWindow(self, hwnd):
        self.calls.append(('DestroyWindow', hwnd))
        if 'DestroyWindow' in self.fail:
            raise self.fail['DestroyWindow']
        return 1

    def DestroyIcon(self, icon):
        self.calls.append(('DestroyIcon', icon))
        return 1


class FakeShell32:
    LARGE, SMALL = 0x701, 0x702

    def __init__(self, fail=None, add_result=1):
        self.fail = fail or {}
        self.add_result = add_result
        self.calls = []
        self.notified = []              # (message, snapshot of the struct)

    def ExtractIconExW(self, path, index, large_ref, small_ref, count):
        self.calls.append(('ExtractIconExW', path, index, count))
        if 'ExtractIconExW' in self.fail:
            raise self.fail['ExtractIconExW']
        large_ref._obj.value, small_ref._obj.value = self.LARGE, self.SMALL
        return 2

    def Shell_NotifyIconW(self, message, ref):
        nid = ref._obj
        snapshot = {name: getattr(nid, name) for name, _ in nid._fields_ if name != 'guidItem'}
        self.notified.append((message, snapshot))
        self.calls.append(('Shell_NotifyIconW', message))
        if message in self.fail:
            raise self.fail[message]
        return self.add_result if message == early_notice.NIM_ADD else 1


class WindowsBackendSpec(unittest.TestCase):
    def setUp(self):
        self.user32, self.shell32 = FakeUser32(), FakeShell32()

    def backend(self):
        return early_notice.WindowsBackend(icon_path='C:\\WhisperNib\\WhisperNib.exe',
                                           user32=self.user32, shell32=self.shell32)

    def names(self, calls):
        return [c[0] if isinstance(c, tuple) else c for c in calls]

    def test_the_struct_has_the_size_windows_expects(self):
        # sizeof(NOTIFYICONDATAW) is 976 on 64-bit Windows (Vista layout with hBalloonIcon),
        # where wchar_t is 2 bytes; the 448 wide characters of its three text fields are
        # 4 bytes each on Linux, which is the only thing that differs there
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.skipTest('the 64-bit layout')
        size = ctypes.sizeof(early_notice.notify_icon_data_class())
        self.assertEqual(size, 976 + 448 * (ctypes.sizeof(ctypes.c_wchar) - 2))

    def test_the_balloon_comes_from_a_message_only_window_with_the_programs_icon(self):
        b = self.backend()
        b.show('Title', 'Body')
        create = self.user32.calls[0]
        self.assertEqual(create[0], 'CreateWindowExW')
        # a system class (nothing to register) as a child of HWND_MESSAGE: no taskbar button
        self.assertEqual(create[1][1], 'STATIC')
        self.assertEqual(create[1][8], early_notice.HWND_MESSAGE)
        self.assertIn(('ExtractIconExW', 'C:\\WhisperNib\\WhisperNib.exe', 0, 1),
                      self.shell32.calls)

    def test_the_icon_is_added_then_the_balloon_is_set_without_sound_and_in_quiet_time(self):
        b = self.backend()
        b.show('WhisperNib 正在啟動', 'The text')
        (add, a), (modify, m) = self.shell32.notified
        self.assertEqual((add, modify), (early_notice.NIM_ADD, early_notice.NIM_MODIFY))
        self.assertEqual(a['hWnd'], 0x500)
        self.assertEqual(a['cbSize'], ctypes.sizeof(early_notice.notify_icon_data_class()))
        self.assertEqual(a['uFlags'], early_notice.NIF_ICON | early_notice.NIF_TIP)
        self.assertEqual(a['hIcon'], FakeShell32.SMALL)
        self.assertEqual(a['szTip'], 'WhisperNib')
        self.assertEqual(m['uFlags'], early_notice.NIF_INFO)
        self.assertEqual(m['szInfoTitle'], 'WhisperNib 正在啟動')
        self.assertEqual(m['szInfo'], 'The text')
        flags = m['dwInfoFlags']
        for flag in (early_notice.NIIF_USER, early_notice.NIIF_NOSOUND,
                     early_notice.NIIF_LARGE_ICON, early_notice.NIIF_RESPECT_QUIET_TIME):
            self.assertTrue(flags & flag, hex(flag))
        self.assertEqual(m['hBalloonIcon'], FakeShell32.LARGE)
        self.assertEqual((m['hWnd'], m['uID']), (a['hWnd'], a['uID']))

    def test_overlong_texts_are_cut_to_the_structs_fields(self):
        self.backend().show('t' * 100, 'x' * 400)
        info = self.shell32.notified[1][1]
        self.assertEqual((len(info['szInfoTitle']), len(info['szInfo'])), (63, 255))

    def test_close_deletes_the_icon_then_the_window_then_the_icons_handles_once(self):
        b = self.backend()
        b.show('t', 'x')
        b.close()
        b.close()                       # harmless twice
        delete = [n for n in self.shell32.notified if n[0] == early_notice.NIM_DELETE]
        self.assertEqual(len(delete), 1)
        self.assertEqual((delete[0][1]['hWnd'], delete[0][1]['uID']),
                         (self.shell32.notified[0][1]['hWnd'], self.shell32.notified[0][1]['uID']))
        self.assertEqual([c for c in self.user32.calls if c[0] == 'DestroyWindow'],
                         [('DestroyWindow', 0x500)])
        self.assertEqual(sorted(c[1] for c in self.user32.calls if c[0] == 'DestroyIcon'),
                         [FakeShell32.LARGE, FakeShell32.SMALL])

    def test_no_window_means_nothing_to_add_or_delete(self):
        self.user32.window = 0
        b = self.backend()
        b.show('t', 'x')
        b.close()
        self.assertEqual(self.shell32.notified, [])
        self.assertNotIn('DestroyWindow', self.names(self.user32.calls))

    def test_an_add_the_shell_refuses_leaves_no_delete_but_frees_the_rest(self):
        self.shell32.add_result = 0
        b = self.backend()
        b.show('t', 'x')
        b.close()
        self.assertEqual([n[0] for n in self.shell32.notified], [early_notice.NIM_ADD])
        self.assertIn(('DestroyWindow', 0x500), self.user32.calls)
        self.assertEqual(len([c for c in self.user32.calls if c[0] == 'DestroyIcon']), 2)

    def test_a_failure_half_way_is_undone_by_close(self):
        # the icon extraction raises after the window exists
        self.shell32.fail = {'ExtractIconExW': OSError('no icon')}
        b = self.backend()
        with self.assertRaises(OSError):
            b.show('t', 'x')
        b.close()
        self.assertIn(('DestroyWindow', 0x500), self.user32.calls)
        # and a failure of the balloon itself (after the icon was added) still deletes the icon
        self.user32.calls.clear()
        self.shell32 = FakeShell32(fail={early_notice.NIM_MODIFY: OSError('shell gone')})
        b = self.backend()
        with self.assertRaises(OSError):
            b.show('t', 'x')
        b.close()
        self.assertIn(early_notice.NIM_DELETE, [n[0] for n in self.shell32.notified])
        self.assertIn(('DestroyWindow', 0x500), self.user32.calls)

    def test_a_failing_delete_does_not_stop_the_rest_of_close(self):
        b = self.backend()
        b.show('t', 'x')
        self.shell32.fail = {early_notice.NIM_DELETE: OSError('gone')}
        b.close()
        self.assertIn(('DestroyWindow', 0x500), self.user32.calls)
        self.assertEqual(len([c for c in self.user32.calls if c[0] == 'DestroyIcon']), 2)

    def test_the_frozen_programs_own_exe_is_the_icon_source(self):
        with mock.patch.object(sys, 'frozen', True, create=True), \
                mock.patch.object(sys, 'executable', 'C:\\Apps\\WhisperNib.exe'):
            self.assertEqual(early_notice.windows_icon_path(), 'C:\\Apps\\WhisperNib.exe')
        with mock.patch.object(sys, 'frozen', False, create=True):
            self.assertTrue(early_notice.windows_icon_path().endswith('whispernib-logo.ico'))


# --------------------------------------------------------------------------------------------
# Linux (a fake Popen)
# --------------------------------------------------------------------------------------------

class FakeChild:
    def __init__(self, output='', returncode=0, running=False):
        self.output = output
        self.returncode = returncode if not running else None
        self.killed = False
        self.stdout = type('Out', (), {'read': lambda s: output})()

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


class FakePopen:
    def __init__(self, *children):
        self.children = list(children)
        self.commands = []
        self.kwargs = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.kwargs.append(kwargs)
        return self.children.pop(0) if self.children else FakeChild()


class LinuxBackendSpec(unittest.TestCase):
    def gdbus(self, *children):
        popen = FakePopen(*children)
        return early_notice.LinuxBackend('/usr/bin/gdbus', icon='/x/logo.png', popen=popen), popen

    def test_gdbus_is_asked_for_a_notification_with_the_app_name_and_icon(self):
        b, popen = self.gdbus(FakeChild('(uint32 7,)\n'))
        b.show('Title', 'Body')
        command = popen.commands[0]
        self.assertEqual(command[:2], ['/usr/bin/gdbus', 'call'])
        self.assertIn('--session', command)
        self.assertEqual(command[command.index('--dest') + 1], 'org.freedesktop.Notifications')
        self.assertEqual(command[command.index('--method') + 1],
                         'org.freedesktop.Notifications.Notify')
        args = command[command.index('--method') + 2:]
        self.assertEqual(args[0], 'WhisperNib')                       # app_name
        self.assertEqual(args[1], '0')                                # replaces_id
        self.assertEqual(args[2:5], ["'/x/logo.png'", "'Title'", "'Body'"])
        self.assertEqual(args[5:7], ['[]', '{}'])                     # no actions, no hints
        self.assertEqual(args[7], str(early_notice.LINUX_EXPIRE_MS))
        # detached and silent: the parent never waits on it nor reads its terminal
        self.assertTrue(popen.kwargs[0]['start_new_session'])
        self.assertEqual(popen.kwargs[0]['stdin'], subprocess.DEVNULL)

    def test_quotes_in_a_text_cannot_break_the_argument(self):
        self.assertEqual(early_notice._gvariant_string("it's a \\ test"), "'it\\'s a \\\\ test'")

    def test_the_id_is_read_on_a_later_tick_and_close_closes_that_notification(self):
        b, popen = self.gdbus(FakeChild('(uint32 12,)\n'))
        b.show('t', 'x')
        b.poll(10.0)
        self.assertEqual(b.notification_id, 12)
        b.close()
        command = popen.commands[1]
        self.assertEqual(command[command.index('--method') + 1],
                         'org.freedesktop.Notifications.CloseNotification')
        self.assertEqual(command[-1], '12')
        b.close()
        self.assertEqual(len(popen.commands), 2)        # once

    def test_a_child_that_finished_between_ticks_is_read_by_close(self):
        b, popen = self.gdbus(FakeChild('(uint32 3,)\n'))
        b.show('t', 'x')
        b.close()                                       # no poll() before it
        self.assertEqual(popen.commands[1][-1], '3')

    def test_a_hung_daemon_costs_the_loop_nothing_and_the_child_is_killed(self):
        child = FakeChild(running=True)
        b, popen = self.gdbus(child)
        b.show('t', 'x')                                # returns at once: it is not waited for
        b.poll(100.0)
        self.assertFalse(child.killed)                  # first look starts the child's clock
        b.poll(100.0 + early_notice.LINUX_CHILD_LIMIT_S - 0.1)
        self.assertFalse(child.killed)
        b.poll(100.0 + early_notice.LINUX_CHILD_LIMIT_S)
        self.assertTrue(child.killed)
        b.close()
        self.assertEqual(len(popen.commands), 1)        # no id, nothing to close

    def test_close_kills_a_child_still_running_and_asks_for_nothing(self):
        child = FakeChild(running=True)
        b, popen = self.gdbus(child)
        b.show('t', 'x')
        b.close()
        self.assertTrue(child.killed)
        self.assertEqual(len(popen.commands), 1)

    def test_a_failed_gdbus_gives_no_id_and_no_close(self):
        b, popen = self.gdbus(FakeChild('', returncode=1))
        b.show('t', 'x')
        b.poll(1.0)
        b.close()
        self.assertEqual(len(popen.commands), 1)

    def test_notify_send_is_used_without_gdbus_and_cannot_be_closed(self):
        popen = FakePopen(FakeChild())
        b = early_notice.LinuxBackend('/usr/bin/notify-send', icon='/x/logo.png', popen=popen)
        b.show('Title', 'Body')
        self.assertEqual(popen.commands[0],
                         ['/usr/bin/notify-send', '-a', 'WhisperNib', '-i', '/x/logo.png', '-t',
                          str(early_notice.LINUX_EXPIRE_MS), 'Title', 'Body'])
        b.poll(1.0)
        b.close()
        self.assertEqual(len(popen.commands), 1)        # it expires by itself

    def test_detect_prefers_gdbus_then_notify_send_then_nothing(self):
        env = {'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/x'}
        both = {'gdbus': '/usr/bin/gdbus', 'notify-send': '/usr/bin/notify-send'}
        detect = early_notice.LinuxBackend.detect
        self.assertEqual(detect(env, which=both.get).tool, '/usr/bin/gdbus')
        self.assertEqual(detect(env, which={'notify-send': '/n'}.get).tool, '/n')
        self.assertIsNone(detect(env, which={}.get))

    def test_no_session_bus_means_no_notification(self):
        which = {'gdbus': '/usr/bin/gdbus'}.get
        self.assertIsNone(early_notice.LinuxBackend.detect({}, which=which,
                                                           exists=lambda p: False))
        # control: the per-user bus socket counts as a bus
        self.assertIsNotNone(early_notice.LinuxBackend.detect({}, which=which,
                                                              exists=lambda p: True))

    def test_the_icon_is_the_logo_file_of_the_checkout(self):
        self.assertTrue(early_notice.linux_icon().endswith('whispernib-logo.png'))


# --------------------------------------------------------------------------------------------
# the once-only notice and make_notice
# --------------------------------------------------------------------------------------------

class FakeBackend:
    def __init__(self, show_error=None, poll_error=None, close_error=None):
        self.shown, self.polled, self.closed = [], [], 0
        self.show_error, self.poll_error, self.close_error = show_error, poll_error, close_error

    def show(self, title, text):
        self.shown.append((title, text))
        if self.show_error:
            raise self.show_error

    def poll(self, now):
        self.polled.append(now)
        if self.poll_error:
            raise self.poll_error

    def close(self):
        self.closed += 1
        if self.close_error:
            raise self.close_error


class StartingNoticeSpec(unittest.TestCase):
    def notice(self, backend=None, since=0.0, delay_s=1.5):
        self.backend = backend or FakeBackend()
        return early_notice.StartingNotice(self.backend, since, delay_s,
                                           language=lambda: 'en')

    def test_nothing_before_the_delay_then_one_notification(self):
        n = self.notice()
        for now in (0.0, 0.5, 1.0, 1.4999):
            n.tick(now)
        self.assertEqual(self.backend.shown, [])
        n.tick(1.5)
        n.tick(2.0)
        n.tick(60.0)
        self.assertEqual(len(self.backend.shown), 1)
        self.assertEqual(self.backend.polled, [2.0, 60.0])

    def test_the_delay_counts_from_the_given_start_not_from_zero(self):
        n = self.notice(since=1000.0)
        n.tick(1001.0)
        self.assertEqual(self.backend.shown, [])
        n.tick(1001.5)
        self.assertEqual(len(self.backend.shown), 1)

    def test_a_notice_closed_before_its_time_never_touches_the_backend(self):
        n = self.notice()
        n.tick(1.0)
        n.close()
        n.tick(5.0)
        self.assertEqual((self.backend.shown, self.backend.closed), ([], 0))

    def test_close_is_once_and_the_notice_is_never_shown_again_after_it(self):
        n = self.notice()
        n.tick(2.0)
        n.close()
        n.close()
        n.tick(10.0)
        self.assertEqual((len(self.backend.shown), self.backend.closed), (1, 1))

    def test_every_failure_is_silent_and_a_failed_show_is_not_retried(self):
        n = self.notice(FakeBackend(show_error=OSError('no daemon')))
        n.tick(2.0)                                     # raises inside: swallowed
        n.tick(3.0)
        self.assertEqual(len(self.backend.shown), 1)    # not tried again
        n.close()                                       # still cleans up what the show left
        self.assertEqual(self.backend.closed, 1)
        n = self.notice(FakeBackend(poll_error=OSError('x'), close_error=OSError('y')))
        n.tick(2.0)
        n.tick(3.0)
        n.close()

    def test_the_language_is_asked_when_the_notice_is_shown_not_before(self):
        asked = []
        n = early_notice.StartingNotice(FakeBackend(), 0.0, 1.5,
                                        language=lambda: asked.append(1) or 'zh_TW')
        n.tick(1.0)
        self.assertEqual(asked, [])
        n.tick(1.5)
        self.assertEqual(asked, [1])


class MakeNoticeSpec(unittest.TestCase):
    def test_macos_and_unknown_platforms_get_nothing(self):
        self.assertIsNone(early_notice.make_notice(0.0, platform='darwin'))
        self.assertIsNone(early_notice.make_notice(0.0, platform='freebsd13'))

    def test_windows_gets_the_shell_backend(self):
        notice = early_notice.make_notice(0.0, platform='win32', delay_s=3.0)
        self.assertIsInstance(notice.backend, early_notice.WindowsBackend)
        self.assertEqual(notice.delay_s, 3.0)

    def test_linux_gets_a_backend_only_when_a_tool_and_a_bus_exist(self):
        with mock.patch.object(early_notice.LinuxBackend, 'detect', return_value=None):
            self.assertIsNone(early_notice.make_notice(0.0, platform='linux'))
        found = early_notice.LinuxBackend('/usr/bin/gdbus')
        with mock.patch.object(early_notice.LinuxBackend, 'detect', return_value=found):
            self.assertIs(early_notice.make_notice(0.0, platform='linux').backend, found)

    def test_it_never_raises(self):
        with mock.patch.object(early_notice.LinuxBackend, 'detect', side_effect=OSError('x')):
            self.assertIsNone(early_notice.make_notice(0.0, platform='linux'))


# --------------------------------------------------------------------------------------------
# #57: the early notification adds no heavy import
# --------------------------------------------------------------------------------------------

IMPORT_PROBE = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1])
before = set(sys.modules)
from whisperwriter import early_notice, single_instance
quiet = set(sys.modules) - before                    # what merely importing them costs
class Popen:
    def __init__(self, command, **kwargs): self.command = command
    def poll(self): return 0
    returncode = 0
    stdout = type('O', (), {'read': lambda s: '(uint32 1,)'})()
backend = early_notice.LinuxBackend('/usr/bin/gdbus', popen=Popen)
notice = early_notice.StartingNotice(backend, 0.0, 0.0)
notice.tick(1.0)                                     # shows: language, texts, the command
notice.tick(2.0)
notice.close()
shown = set(sys.modules) - before - quiet            # what showing it costs on top
print(json.dumps({'quiet': sorted(quiet), 'shown': sorted(shown), 'all': sorted(sys.modules)}))
'''
HEAVY = ('PySide6', 'shiboken6', 'yaml', 'ctypes', 'whisperwriter.i18n', 'whisperwriter.main',
         'whisperwriter.config_manager', 'numpy')


class ImportSpec(unittest.TestCase):
    def run_probe(self):
        import json
        p = subprocess.run([sys.executable, '-I', '-c', IMPORT_PROBE, os.path.join(REPO, 'src')],
                           capture_output=True, text=True, timeout=60, cwd=tempfile.gettempdir(),
                           env={k: v for k, v in os.environ.items() if k not in ('PYTHONPATH',)})
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_importing_and_showing_the_notice_loads_no_qt_yaml_or_ctypes(self):
        result = self.run_probe()
        everything = ' '.join(result['all'])
        # control: the probe really imported and ran the module and its helpers
        self.assertIn('whisperwriter.early_notice', result['all'])
        self.assertIn('whisperwriter.language_tags', result['all'])
        self.assertIn('subprocess', result['shown'] + result['quiet'] + result['all'])
        loaded = [m for m in result['all'] if m.split('.')[0] in HEAVY or m in HEAVY]
        self.assertEqual(loaded, [], everything)

    def test_a_launch_that_never_shows_it_does_not_even_import_subprocess(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]);"
                "from whisperwriter import early_notice;"
                "n = early_notice.StartingNotice(early_notice.LinuxBackend('/x/gdbus'), 0.0);"
                "n.tick(0.1); n.close();"
                "print('subprocess' in sys.modules)")
        p = subprocess.run([sys.executable, '-I', '-S', '-c', code, os.path.join(REPO, 'src')],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.stdout.strip(), 'False', p.stderr)


if __name__ == '__main__':
    unittest.main()
