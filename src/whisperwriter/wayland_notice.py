# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What works in a Wayland session, said once to a user of the AppImage (#33, #49, #140).

A Wayland compositor does not let a program see keys typed into another window or put text into it
unasked. On KDE and GNOME the AppImage goes through X11 (XWayland), so the answer depends on what the
desktop hands through: KDE the modifier keys and, once allowed, the paste; GNOME both, once allowed
(the portals, ui/wayland_block.py). sway and Hyprland let it paste by protocols of their own. Where no
key is seen the user binds a command. Its own windows, the status label included, are XWayland windows (AppRun) and work.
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
    '• <b>GNOME</b> 48 and later: set up the hotkey and the paste once, in Settings › Recording '
    'options › Wayland. GNOME asks once for each: choose 「Add」 for the hotkey; for the paste, turn '
    'on 「Allow Remote Interaction」, then choose 「Share」. Until then the hotkey is noticed only '
    'while a program that uses X11 is in front, and dictated text stays on the clipboard.<br>'
    '• <b>Hyprland</b>: the paste works in every program. For the hotkey, press 「Set up」 on that '
    'page and put the line it shows into your configuration.<br>'
    '• <b>Sway</b>: the paste works in every program. For the hotkey, that page shows the line for '
    'your configuration.<br><br>'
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
    from whisperwriter.ui.widgets.modal import Modal
    notice = Modal(translate('wayland_notice', TITLE),
                   translate('wayland_notice', TEXT).format(url=MORE_URL), parent,
                   rich=True, blocking=False)
    notice.add_action(translate('wayland_notice', 'OK'), 'accept', primary=True)
    return notice
