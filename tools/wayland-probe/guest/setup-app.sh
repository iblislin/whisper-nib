#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Run in the guest, as the desktop user: prepares the AppImage (issue #49).
# ~/in holds WhisperNib.AppImage, ggml-base.bin and jfk.wav. The microphone is a recording played
# by ALSA's file plugin, as in packaging/linux/smoke.
set -eu
config=~/.config/WhisperNib-AppImage
mkdir -p ~/Apps "$config/models" ~/.local/share/applications
install -m 755 ~/in/WhisperNib.AppImage ~/Apps/WhisperNib.AppImage
cp ~/in/ggml-base.bin "$config/models/ggml-base.bin"
# What a user of the AppImage writes by hand (docs/linux-appimage.md); its name is the portal's
# application id.
cat > ~/.local/share/applications/io.github.iblislin.whispernib.desktop <<EOF
[Desktop Entry]
Type=Application
Name=WhisperNib
Exec=$HOME/Apps/WhisperNib.AppImage
Terminal=false
EOF
(cd /tmp && rm -rf squashfs-root && ~/Apps/WhisperNib.AppImage --appimage-extract > /dev/null)
sed -e 's/language: zh/language: en/' \
    /tmp/squashfs-root/usr/lib/whispernib/_internal/default-config.yaml > "$config/config.yaml"
python3 - <<'EOF'
import pathlib
import wave
home = pathlib.Path.home()
with wave.open(str(home / 'in/jfk.wav')) as f:
    assert (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (16000, 1, 2)
    (home / 'in/jfk.raw').write_bytes(f.readframes(f.getnframes()) + bytes(16000 * 2 * 3))
EOF
cat > ~/.asoundrc <<EOF
pcm.!default { type plug slave.pcm "recording" }
pcm.recording { type file slave.pcm "null" file "/dev/null" infile "$HOME/in/jfk.raw" format "raw" }
EOF
~/Apps/WhisperNib.AppImage --version
