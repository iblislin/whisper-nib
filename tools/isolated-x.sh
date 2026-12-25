#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Run a command on an X server that no other run on this computer can reach, and that reaches none.
#
#   tools/isolated-x.sh COMMAND...      in the current folder, with the command's own exit status
#   tools/isolated-x.sh --check         the control: is it really apart, on this computer?
#
# Why (#380, #386, 2026-12-25): a display number of its own for each run (`xvfb-run -n`) is not enough
# for the clipboard's tests. They start MORE servers, which take the next free number (`-displayfd`), so
# two runs beside each other can meet on one of them and read each other's clipboard. The counts of red
# runs were wrong because of it, in both directions. Here the X sockets are in a /tmp and a network of
# the run's own, so the same number twice is two servers.
#
# Not apart: files outside /tmp, the user's D-Bus, the processor. The command has no network at all.
# Exit status 77: this computer cannot do it (a program is missing, or no user namespaces).
set -u
SCREEN='-screen 0 1280x1024x24 -noreset'

can_not() { echo "isolated-x: $*" >&2; exit 77; }

for program in bwrap Xvfb xvfb-run; do
    command -v "$program" > /dev/null || can_not "$program is not installed"
done

box() {     # the current folder is bound once more, because it may be under /tmp
    bwrap --dev-bind / / --tmpfs /tmp --bind "$PWD" "$PWD" --unshare-net --die-with-parent \
        --chdir "$PWD" "$@"
}

box true || can_not 'bwrap cannot make a box here'

check() {
    command -v xclip > /dev/null || can_not 'xclip is not installed'
    # Only servers that this script has started are asked. The user's own screen and the servers of other
    # runs have a clipboard too, and it is not ours to read.
    local folder number server
    folder=$(mktemp -d) || exit 1
    mkfifo "$folder/number"
    # shellcheck disable=SC2086
    Xvfb -displayfd 5 $SCREEN -nolisten tcp 5> "$folder/number" 2> /dev/null &
    server=$!
    # shellcheck disable=SC2064
    trap "kill $server 2> /dev/null; rm -rf '$folder'" EXIT
    read -r -t 20 number < "$folder/number" || { echo 'isolated-x: no server came up' >&2; exit 1; }
    # xclip stays behind to answer: without an output of its own it would hold the `$( )` below open
    local copy_it='xclip -selection clipboard -i > /dev/null 2>&1' read_it
    printf outside | DISPLAY=":$number" sh -c "$copy_it"

    read_it='timeout 5 xclip -selection clipboard -o 2> /dev/null || echo unreachable'
    local plain through inside
    plain=$(DISPLAY=":$number" sh -c "$read_it")
    through=$(DISPLAY=":$number" box sh -c "$read_it")
    # the same number once more, in the box
    inside=$(box xvfb-run -n "$number" -s "$SCREEN" \
        sh -c "printf inside | $copy_it; $read_it")
    echo "without a box: $plain; from a box: $through; the same number in a box: $inside"
    echo "and outside afterwards: $(DISPLAY=":$number" sh -c "$read_it")"
    [ "$plain" = outside ] || { echo 'isolated-x: the control failed, this says nothing' >&2; exit 1; }
    [ "$through" = unreachable ] && [ "$inside" = inside ] \
        && [ "$(DISPLAY=":$number" sh -c "$read_it")" = outside ] \
        || { echo 'isolated-x: NOT apart' >&2; exit 1; }
    echo 'apart'
}

case ${1-} in
    --check) check ;;
    '' | -*) sed -n '5,8p' "$0" >&2; exit 2 ;;
    *) box xvfb-run -a -s "$SCREEN" "$@" ;;
esac
