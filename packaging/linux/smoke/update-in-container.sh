#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Run by run.sh inside one distribution's container (#33): the AppImage replaces itself, with real
# files and real programs. /app.AppImage is the file under test, /next holds the same program as a
# later version and as one that does not start (next-version.sh) and their checksums, /out takes
# the results.
#
#   update-in-container.sh NEXT_VERSION BROKEN_VERSION
#
# The download and the dialogs are not in it (tests/test_appimage_update.py, tests/test_updater.py);
# the installation is the program's own (--update-from-file, appimage_update.cli_install_main).
# Mounted through FUSE or unpacked, as APPIMAGE_EXTRACT_AND_RUN says. It also plants what a source
# install keeps in the home folder and checks that nothing of it was touched.
set -eu
next="$1" broken="$2"
export LANG=C.UTF-8
die() { echo "FAILED: $*"; tail -30 /out/app.log; exit 1; }

# --- a source install's data
for folder in .config/WhisperNib .config/whisperwriter/profiles .local/share/whisperwriter; do
    mkdir -p "$HOME/$folder"
done
echo 'not: yours' > "$HOME/.config/WhisperNib/config.yaml"
echo '{"days": {}}' > "$HOME/.config/WhisperNib/daily-stats.json"
echo mine > "$HOME/.config/whisperwriter/profile"
printf 'date\tcount\n2026-01-01\t7\n' > "$HOME/.local/share/whisperwriter/dictation-stats.tsv"
mkdir -p "$HOME/recordings"; echo 'a recording' > "$HOME/recordings/1.wav"
export WHISPER_RECORDINGS_DIR="$HOME/recordings" WHISPERWRITER_PROFILE=mine
# (contents and times; the lock and the socket beside them are shared on purpose)
planted() { cd "$HOME" && find .config/WhisperNib .config/whisperwriter .local/share recordings -type f \
    -exec sha256sum {} + -exec stat -c '%n %Y' {} + | sort; }
before="$(planted)"

# --- the file, where a user may put it, under its download's name
folder="$HOME/Apps 應用"
mkdir -p "$folder"
file="$folder/WhisperNib-first-x86_64.AppImage"
cp /app.AppImage "$file"
ln -s "$file" "$HOME/whispernib"        # a link, as a menu entry or ~/bin has one
sums=/next/SHA256SUMS-linux.txt
name() { echo "WhisperNib-$1-x86_64.AppImage"; }
version() { "$HOME/whispernib" --version | cut -d' ' -f2; }
# the programs, not the runtime's own processes: /…/usr/lib/whispernib/WhisperNib
running() { for p in /proc/[0-9]*; do case "$(readlink "$p/exe" || true)" in
    */whispernib/WhisperNib) echo "${p#/proc/}" ;; esac; done; }
mounts() { grep -c 'fuse.*WhisperNib' /proc/mounts || true; }
wait_until() {      # wait_until SECONDS WHAT COMMAND...
    n="$1" what="$2"; shift 2
    until "$@"; do n=$((n - 1)); [ "$n" -gt 0 ] || die "$what"; sleep 1; done
}
one_runs() { [ "$(running | wc -l)" = 1 ]; }
none_runs() { [ -z "$(running)" ]; }
alone() { [ "$(ls -A "$folder")" = "$(basename "$file")" ]; }
update() {          # update FILE VERSION REPORT: the exit status
    "$HOME/whispernib" --update-from-file "$1" --sums "$sums" --version "$2" --report "/out/$3" \
        >> /out/app.log 2>&1 && echo 0 || echo $?
}
first="$(version)"

# 1. a file that is not the one in the checksums is refused, nothing changes
cp "/next/$(name "$next")" "/tmp/$(name "$next")"; echo x >> "/tmp/$(name "$next")"
[ "$(update "/tmp/$(name "$next")" "$next" bad-sum.json)" = 2 ] || die 'a wrong checksum was accepted'
[ "$(version)" = "$first" ] && alone && none_runs || die 'a refused update changed something'

# 2. the new version starts, reports, and the old file goes
[ "$(update "/next/$(name "$next")" "$next" good.json)" = 0 ] || die 'the update'
[ "$(version)" = "$next" ] || die "the file is $(version), not $next"
one_runs || die 'the new version is not running'
wait_until 5 'files were left beside the AppImage' alone
grep -q "previous update succeeded.*$next" /out/app.log || die 'the new version did not say so'
[ -L "$HOME/whispernib" ] || die 'the link was replaced'
[ -n "${APPIMAGE_EXTRACT_AND_RUN:-}" ] || [ "$(mounts)" = 1 ] || die "$(mounts) mounts instead of 1"
"$HOME/whispernib" >> /out/app.log 2>&1         # it is the one that runs: a second start finds it
grep -q 'already running' /out/app.log || die 'a second start did not find it'
kill $(running); wait_until 20 'the new version did not end' none_runs

# 3. a new version that does not start is taken back
[ "$(update "/next/$(name "$broken")" "$broken" broken.json)" = 1 ] || die 'the broken version'
[ "$(version)" = "$next" ] || die "after taking it back the file is $(version), not $next"
wait_until 60 'the old version was not started again' grep -q "previous update failed.*$broken" /out/app.log
wait_until 5 'files were left beside the AppImage' alone
one_runs || die 'the old version is not running'
kill $(running); wait_until 20 'the old version did not end' none_runs

# 4. a folder that cannot be written (root can write anywhere)
if [ "$(id -u)" != 0 ]; then
    chmod 555 "$folder"
    [ "$(update "/next/$(name "$broken")" "$broken" read-only.json)" = 2 ] || die 'a read-only folder'
    grep -q 'cannot be written' /out/read-only.json || die 'it does not say why'
    chmod 755 "$folder"
fi

[ "$(planted)" = "$before" ] || die 'the data of the source install changed'
[ -f "$HOME/.config/WhisperNib-AppImage/config.yaml" ] || die 'no data folder of its own'
echo "ok: update $first -> $next, $broken taken back, source install untouched"
