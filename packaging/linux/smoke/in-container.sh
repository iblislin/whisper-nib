#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Run by run.sh inside one distribution's container (#33). /app.AppImage is the file under test,
# /smoke holds this folder, /data the recording, /model.bin the model, /out takes the results.
#
#   in-container.sh mount       the AppImage mounts itself (fuse3, no libfuse2)
#   in-container.sh selftest    the headless check: a CPU transcription, and one of a file through the
#                               bundled FFmpeg (--selftest)
#   in-container.sh local       a whole dictation in the running program, local engine on the CPU
#   in-container.sh api         the same against the server at $SMOKE_SERVER (API mode)
#
# A dictation here is: the hotkey as an X11 key event, the recording played by ALSA's file plugin
# into the bundled PortAudio, and the text pasted into an xterm of the display container.
set -eu
mode="$1"
export LANG=C.UTF-8
config="$HOME/.config/WhisperNib-AppImage"

if [ "$mode" = mount ]; then
    /app.AppImage --version
    exit 0
fi
# everything below works on a host without FUSE too
export APPIMAGE_EXTRACT_AND_RUN=1

if [ "$mode" = selftest ]; then
    mkdir -p "$config/models"
    ln -s /model.bin "$config/models/ggml-base.bin"
    # A file is transcribed as well, with the bundled FFmpeg (#509): this system has none. The user of
    # this one has other libraries of the same names in LD_LIBRARY_PATH; they are empty, so whoever
    # loads them does not start.
    ! command -v ffmpeg || { echo 'this system has an FFmpeg'; exit 1; }
    (cd /tmp && /app.AppImage --appimage-extract 'usr/lib/whispernib/ffmpeg/*' > /dev/null)
    mkdir /tmp/others
    for library in /tmp/squashfs-root/usr/lib/whispernib/ffmpeg/lib*.so.*; do
        : > "/tmp/others/$(basename "$library")"
    done
    [ -e /tmp/others/libavutil.so.* ]
    LD_LIBRARY_PATH=/tmp/others exec /app.AppImage --selftest /data/jfk.wav --transcript /data/jfk.wav \
        --report /out/selftest.json
fi

(cd /tmp && /app.AppImage --appimage-extract > /dev/null)
app=/tmp/squashfs-root/usr/lib/whispernib
xdotool="$app/tools/xdotool"

mkdir -p "$config/models"
# the shipped default, with the language of the recording, and with the steps of a dictation in the
# log: wait_for reads them below, and a new installation does not write them (#310)
sed -e 's/language: zh/language: en/' -e 's/print_to_terminal: false/print_to_terminal: true/' \
    "$app/_internal/default-config.yaml" > "$config/config.yaml"
grep -q 'print_to_terminal: true' "$config/config.yaml"
if [ "$mode" = api ]; then
    sed -i -e 's/use_api: false/use_api: true/' -e "s@base_url: null@base_url: $SMOKE_SERVER@" \
        "$config/config.yaml"
    export OPENAI_API_KEY=any-non-empty-value
else
    ln -s /model.bin "$config/models/ggml-base.bin"
fi
# The file has no rate of its own, so the "microphone" is one of 16 kHz and ALSA converts, as for a
# real device. Without the rate, a program that opens it at 48 kHz (#247) hears it three times as fast.
cat > "$HOME/.asoundrc" <<'EOF'
pcm.!default { type plug slave { pcm "recording" rate 16000 channels 1 format S16_LE } }
pcm.recording { type file slave.pcm "null" file "/dev/null" infile "/data/jfk.raw" format "raw" }
EOF

wait_for() {    # wait_for TEXT SECONDS: a line of the program's log
    n=0
    until grep -q "$1" /out/app.log; do
        n=$((n + 1))
        [ "$n" -le "$2" ] || { echo "no '$1' within $2 s"; cat /out/app.log; exit 1; }
        sleep 1
    done
}

/app.AppImage > /out/app.log 2>&1 &
wait_for 'correction popup ready' 60
[ "$mode" = api ] || wait_for 'server ready' 60
# a second start brings the window of the running program to the front and ends
/app.AppImage > /out/second.log 2>&1
grep -q 'already running' /out/second.log
sleep 3
touch /out/shoot-window; until [ ! -e /out/shoot-window ]; do sleep 0.2; done

target="$("$xdotool" search --name PASTE-TARGET | head -1)"
"$xdotool" windowactivate --sync "$target"
"$xdotool" key Control_R
wait_for 'Recording' 10
sleep 5
touch /out/shoot-recording; until [ ! -e /out/shoot-recording ]; do sleep 0.2; done
sleep 5
"$xdotool" key Control_R
wait_for 'Pasting into window' 120
sleep 2
"$xdotool" key Return
sleep 1
