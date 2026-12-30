#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Move a Linux source install over to the WhisperNib names (0.2.2, #44,
# docs/project-rename-design.md Q7). Run it once after the `git pull` that brings the rename.
#
#   tools/migrate-linux-names.sh            show what would change (the default; changes nothing)
#   tools/migrate-linux-names.sh --apply    change it
#
# What it looks at, and what --apply does:
#   ~/bin/whisperwriter   a symlink into this repository -> re-pointed at bin/whispernib
#                         (bin/whisperwriter was itself a symlink to it until 0.6.0 removed it)
#   ~/bin/whispernib      added, pointing at bin/whispernib, when ~/bin/whisperwriter was a link
#                         into this repository
#   systemd user units    whisperwriter.service linked from this repository (`systemctl --user
#                         link`; dangling once the file was renamed) -> disabled and unlinked;
#                         whispernib.service linked instead, daemon-reload, and enabled again
#                         when the old one was enabled
#   ~/.xinitrc, ~/.xprofile, ~/.xsession
#                         lines naming whisperwriter are PRINTED with the suggested new text;
#                         this script never edits your dotfiles
#
# It never starts, stops or restarts a service: a running whisperwriter.service keeps running
# until you restart it (the command is printed). Anything that is not exactly what an earlier
# version of this repository installed (a regular file, a link elsewhere) is left alone and
# reported. Running it again after --apply changes nothing.
set -eu

usage() {
    sed -n '8,9p' "$0" | sed 's/^# \{0,1\}//'
}

APPLY=0
case "${1:-}" in
    --apply) APPLY=1 ;;
    ''|--dry-run) ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac

REPO=$(cd "$(dirname "$0")/.." && pwd -P)
BIN_DIR="$HOME/bin"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
OLD_UNIT=whisperwriter.service
NEW_UNIT=whispernib.service
CHANGES=0
NOTES=0

# Run a changing command, or say that it would run.
act() {
    CHANGES=$((CHANGES + 1))
    if [ "$APPLY" = 1 ]; then
        echo "+ $*"
        "$@"
    else
        echo "would run: $*"
    fi
}

note() {
    NOTES=$((NOTES + 1))
    echo "note: $*"
}

# Whether symlink $1 names $REPO/$2. The link may dangle. Only the directories are
# canonicalised, never the last name: in a checkout from before 0.6.0 bin/whisperwriter is a
# symlink to bin/whispernib, and following it would make a link to either look like a link to both.
points_at() {
    [ -L "$1" ] || return 1
    target=$(readlink -- "$1")
    case "$target" in
        /*) ;;
        *) target="$(dirname -- "$1")/$target" ;;
    esac
    [ "$(readlink -m -- "$(dirname -- "$target")")/$(basename -- "$target")" = \
      "$(readlink -m -- "$(dirname -- "$REPO/$2")")/$(basename -- "$2")" ]
}

# --- ~/bin --------------------------------------------------------------------------------
OLD_BIN="$BIN_DIR/whisperwriter"
NEW_BIN="$BIN_DIR/whispernib"
if points_at "$OLD_BIN" bin/whisperwriter; then
    act ln -sfn -- "$REPO/bin/whispernib" "$OLD_BIN"
elif points_at "$OLD_BIN" bin/whispernib; then
    :
elif [ -e "$OLD_BIN" ] || [ -L "$OLD_BIN" ]; then
    note "$OLD_BIN is not a link into $REPO; left alone"
fi
if [ -L "$OLD_BIN" ] && { points_at "$OLD_BIN" bin/whisperwriter || points_at "$OLD_BIN" bin/whispernib; }; then
    if points_at "$NEW_BIN" bin/whispernib; then
        :
    elif [ -e "$NEW_BIN" ] || [ -L "$NEW_BIN" ]; then
        note "$NEW_BIN exists and is not a link to $REPO/bin/whispernib; left alone"
    else
        act ln -s -- "$REPO/bin/whispernib" "$NEW_BIN"
    fi
fi

# --- systemd user units -------------------------------------------------------------------
old_link="$UNIT_DIR/$OLD_UNIT"
new_link="$UNIT_DIR/$NEW_UNIT"
was_enabled=0
unit_changes=0
if points_at "$old_link" "systemd/$OLD_UNIT" || points_at "$old_link" "systemd/$NEW_UNIT"; then
    unit_changes=1
    # enabled = a *.wants/ or *.requires/ link of the old unit under the unit dir
    for w in "$UNIT_DIR"/*.wants/"$OLD_UNIT" "$UNIT_DIR"/*.requires/"$OLD_UNIT"; do
        if [ -L "$w" ]; then
            was_enabled=1
        fi
    done
    act systemctl --user disable -- "$OLD_UNIT"
    if [ "$APPLY" = 1 ]; then
        # `disable` removes the links it knows; a dangling linked unit may survive it
        for w in "$old_link" "$UNIT_DIR"/*.wants/"$OLD_UNIT" "$UNIT_DIR"/*.requires/"$OLD_UNIT"; do
            if [ -L "$w" ]; then
                echo "+ rm -- $w"
                rm -- "$w"
            fi
        done
    fi
elif [ -e "$old_link" ] || [ -L "$old_link" ]; then
    note "$old_link is not linked from $REPO; left alone"
fi
if points_at "$new_link" "systemd/$NEW_UNIT"; then
    :
elif [ -e "$new_link" ] || [ -L "$new_link" ]; then
    note "$new_link exists and is not linked from $REPO; left alone"
elif [ "$unit_changes" = 1 ]; then
    # only where the old unit was installed from here: a machine that never linked it gets nothing
    act systemctl --user link -- "$REPO/systemd/$NEW_UNIT"
fi
if [ "$unit_changes" = 1 ]; then
    act systemctl --user daemon-reload
    if [ "$was_enabled" = 1 ]; then
        act systemctl --user enable -- "$NEW_UNIT"
    fi
fi

# --- dotfiles: print, never edit ------------------------------------------------------------
for f in "$HOME/.xinitrc" "$HOME/.xprofile" "$HOME/.xsession"; do
    [ -f "$f" ] || continue
    grep -n 'whisperwriter' -- "$f" | while IFS= read -r hit; do
        line=${hit#*:}
        echo "edit by hand: $f:${hit%%:*}"
        echo "    now:  $line"
        echo "    new:  $(printf '%s\n' "$line" | sed -e 's/whisperwriter\.service/whispernib.service/g' \
                                               -e 's/whisperwriter\([^-.a-z_]\|$\)/whispernib\1/g')"
    done
done

# --- a running old unit ---------------------------------------------------------------------
if systemctl --user is-active --quiet -- "$OLD_UNIT" 2>/dev/null; then
    note "$OLD_UNIT is still running; when convenient:"
    echo "    systemctl --user stop $OLD_UNIT && systemctl --user start $NEW_UNIT"
fi

if [ "$CHANGES" = 0 ]; then
    echo "nothing to change"
elif [ "$APPLY" = 0 ]; then
    echo "dry run: $CHANGES change(s) listed above; run again with --apply to make them"
else
    echo "done: $CHANGES change(s)"
fi
