# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What works in a Wayland session, said once to a user of the AppImage (#33, #49, #140).

A Wayland compositor does not let a program see keys typed into another window or put text into it
unasked. On KDE and GNOME the AppImage goes through X11 (XWayland), so the answer depends on what the
desktop hands through: KDE the modifier keys and, once allowed, the paste; GNOME the paste, once
allowed. sway and Hyprland let it paste by protocols of their own. Where no key is seen the user binds
a command. Its own windows, the status label included, are XWayland windows (AppRun) and work.
What was measured on which desktop is the table in docs/linux-appimage.md; the download page says
the same as this notice. The quoted buttons are the desktops' own texts in that language.

pending() is True until dismiss() was called, which is when the notice is SHOWN: it never comes
back, however it was closed. Kept like the new-model notice (model_notice.py), in ui-state.json.
"""
from whisperwriter import model_notice
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.wayland.session import is_wayland

STATE_KEY = 'wayland_notice_shown'
WHAT = 'limits'         # another notice about Wayland would get another word

TITLE = QT_TRANSLATE_NOOP('wayland_notice', 'WhisperNib in a Wayland session')
TEXT = QT_TRANSLATE_NOOP(
    'wayland_notice',
    'This desktop session uses Wayland. What works there depends on the desktop:<br><br>'
    '• <b>KDE Plasma</b>: with the default hotkey (right Ctrl) dictation works in every program. '
    'KDE asks before the first paste: tick 「Always allow apps claiming to be xdotool」, then '
    'choose 「Allow」, and it does not ask again.<br>'
    '• <b>GNOME</b>: the recording hotkey is noticed only while a program that uses X11 is in '
    'front, and many current programs use Wayland. GNOME may ask before a paste: turn on 「Allow '
    'Remote Interaction」, then choose 「Share」. It asks again after about ten minutes without a '
    'paste, and after the screen was locked or you signed in again. That one paste may '
    'bring what you had copied before: press Enter in the correction window to paste again.<br>'
    '• <b>Sway and Hyprland</b>: the paste works in every program. For the hotkey, bind '
    '<b>WhisperNib.AppImage --record toggle</b> to a key (see the page below); it helps on GNOME too.'
    '<br><br>'
    'An X11 session has none of these limits. Where the desktop offers one, choose it on the '
    'sign-in screen (Ubuntu 22.04 and 24.04: the gear, then 「Ubuntu on Xorg」).<br><br>'
    '<a href="{url}">More about WhisperNib on Wayland</a>')
MORE_URL = 'https://github.com/iblislin/whisper-nib/blob/main/docs/linux-appimage.md#wayland'


def pending(environ=None):
    return is_wayland(environ) and WHAT not in model_notice.load_state(environ, STATE_KEY)


def dismiss(environ=None):
    model_notice.dismiss(WHAT, environ, STATE_KEY)


def modal(parent=None):
    """The notice: it does not block the program, and 「OK」, Esc or closing it end it."""
    from whisperwriter.ui.widgets.content_modal import ContentModal
    notice = ContentModal(translate('wayland_notice', TITLE),
                   translate('wayland_notice', TEXT).format(url=MORE_URL), parent)
    notice.setModal(False)
    notice.add_action(translate('wayland_notice', 'OK'), 'accept', primary=True)
    # ContentModal takes its height from a size hint a little wider than it is, one line short for a text
    # this long
    notice.ensurePolished()
    notice.resize(notice.width(), notice.heightForWidth(notice.width()))
    return notice
