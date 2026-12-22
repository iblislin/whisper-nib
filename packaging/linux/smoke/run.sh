#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Run a built AppImage on clean systems (#33, docs/linux-appimage.md):
#
#   packaging/linux/smoke/run.sh --image FILE --version X.Y.Z --native DIR --out DIR
#                                [--cache DIR] [--mirror UBUNTU_MIRROR] [--reuse-images]
#                                [DISTRIBUTION...]
#   packaging/linux/smoke/run.sh --images-only --image-cache DIR [--mirror M] [DISTRIBUTION...]
#   packaging/linux/smoke/run.sh --base-of display|DISTRIBUTION
#
# DISTRIBUTION: ubuntu-22.04 ubuntu-24.04 debian-12 fedora (default: all four). --native is
# build-native.sh's output (jfk.wav, and a whisper-server for API mode). For each one: the start in
# the BARE image, the FUSE mount, the headless selftest with a CPU transcription, one dictation
# with the paste in local and in API mode, with screenshots, and the update of the file by itself,
# mounted and unpacked (it needs the build image of build.sh). Results in OUT/<distribution>/.
#
# A container has no real keyboard, microphone, tray, compositor or GPU; what stays to be checked
# on a real desktop is listed in docs/linux-appimage.md. Needs docker and python3. Everything it
# starts carries its own random name prefix and is removed at the end; the images
# whispernib-smoke:* stay (they are the cache of the next run).
#
# For CI, which keeps the images for a week (#241): --images-only makes the images of the display
# and of each DISTRIBUTION, loaded from DIR/NAME.tar.zst or else built and saved there;
# --reuse-images then runs on the images that are there instead of building; --base-of prints
# the image a smoke image is built from.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/../pins.env"
image='' version='' native='' out='' mirror='' cache="$HOME/.cache/whispernib-appimage" distros=()
images_only='' image_cache='' reuse='' base_of=''
declare -A base=([display]=ubuntu:24.04 [ubuntu-22.04]=ubuntu:22.04 [ubuntu-24.04]=ubuntu:24.04
                 [debian-12]=debian:12 [fedora]=fedora:latest)
usage() { sed -n '/^#   packaging/,/^# DISTRIBUTION/p' "${BASH_SOURCE[0]}" >&2; exit 2; }
while [ $# -gt 0 ]; do
    case "$1" in
        --image) image="$(realpath "$2")"; shift 2 ;;
        --version) version="$2"; shift 2 ;;
        --native) native="$(realpath "$2")"; shift 2 ;;
        --out) mkdir -p "$2"; out="$(realpath "$2")"; shift 2 ;;
        --cache) mkdir -p "$2"; cache="$(realpath "$2")"; shift 2 ;;
        --mirror) mirror="$2"; shift 2 ;;
        --images-only) images_only=1; shift ;;
        --image-cache) mkdir -p "$2"; image_cache="$(realpath "$2")"; shift 2 ;;
        --reuse-images) reuse=1; shift ;;
        --base-of) base_of="$2"; shift 2 ;;
        -*) usage ;;
        *) distros+=("$1"); shift ;;
    esac
done
if [ -n "$base_of" ]; then printf '%s\n' "${base[$base_of]:?no smoke image $base_of}"; exit 0; fi
if [ -n "$images_only" ]; then
    [ -n "$image_cache" ] || usage
else
    [ -n "$image" ] && [ -n "$version" ] && [ -n "$native" ] && [ -n "$out" ] || usage
fi
[ ${#distros[@]} -gt 0 ] || distros=(ubuntu-22.04 ubuntu-24.04 debian-12 fedora)

build() { docker build --quiet --target "$1" --tag "$2" --build-arg UBUNTU_MIRROR="$mirror" "${@:3}" "$HERE" > /dev/null; }
smoke_image() {     # smoke_image display|DISTRIBUTION: make whispernib-smoke:NAME
    local name="$1" tag="whispernib-smoke:$1" file="${image_cache:+$image_cache/$1.tar.zst}"
    if [ -n "$reuse" ] && docker image inspect "$tag" > /dev/null 2>&1; then return; fi
    if [ -n "$file" ] && [ -f "$file" ]; then zstd -dc "$file" | docker load --quiet > /dev/null; return; fi
    case "$name" in
        display) build display "$tag" ;;
        fedora) build rpm "$tag" --build-arg BASE="${base[$name]}" ;;
        ubuntu-24.04) build deb "$tag" --build-arg BASE="${base[$name]}" \
            --build-arg GLIB=libglib2.0-0t64 --build-arg ALSA=libasound2t64 ;;
        *) build deb "$tag" --build-arg BASE="${base[$name]}" ;;
    esac
    # (renamed when complete: a cut file is never taken for the image)
    if [ -n "$file" ]; then docker save "$tag" | zstd -T0 -q -f -o "$file.part"; mv "$file.part" "$file"; fi
}
if [ -n "$images_only" ]; then
    for name in display "${distros[@]}"; do smoke_image "$name"; done
    exit 0
fi
limits=(--cpus "${SMOKE_CPUS:-4}" --memory "${SMOKE_MEMORY:-6g}")

# the recording and the model (OpenAI's `base`, MIT), verified on every run
data="$out/data"
mkdir -p "$data" "$cache/downloads"
model="$cache/downloads/$(basename "$SMOKE_MODEL_URL")"
[ -f "$model" ] || curl -sSfL --retry 5 -o "$model" "$SMOKE_MODEL_URL"
echo "$SMOKE_MODEL_SHA256  $model" | sha256sum -c --quiet -
cp "$native/whisper.cpp/samples/jfk.wav" "$data/jfk.wav"
# 16 kHz mono s16le samples and 3 s of silence, for ALSA's file plugin
python3 - "$data" <<'EOF'
import sys, wave
with wave.open(sys.argv[1] + '/jfk.wav') as f:
    assert (f.getframerate(), f.getnchannels(), f.getsampwidth()) == (16000, 1, 2), f.getparams()
    samples = f.readframes(f.getnframes())
with open(sys.argv[1] + '/jfk.raw', 'wb') as f:
    f.write(samples + bytes(16000 * 2 * 3))
EOF

smoke_image display

name="wnib-smoke-$$"
x11="$(mktemp -d)"; chmod 1777 "$x11"
cleanup() {
    docker rm -f "$name-app" "$name-display" "$name-server" > /dev/null 2>&1 || true
    docker network rm "$name" > /dev/null 2>&1 || true
    rm -rf "$x11"
}
trap cleanup EXIT
docker network create "$name" > /dev/null
docker run -d --rm --name "$name-display" --network none --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -e LANG=C.UTF-8 -v "$x11:/tmp/.X11-unix" -v "$out:/out" whispernib-smoke:display \
    sh -c 'Xvfb :99 -screen 0 1600x1000x24 -ac -nolisten tcp & sleep 1; DISPLAY=:99 openbox & wait' > /dev/null
on_display() { docker exec -e DISPLAY=:99 "$name-display" "$@"; }

failures=0
failed() { echo "FAILED: $*"; failures=$((failures + 1)); }

dictate() {     # dictate DISTRIBUTION MODE
    local distro="$1" mode="$2" dir="$out/$1/$2" pid shot
    mkdir -p "$dir"; chmod 777 "$dir"; rm -f "${dir:?}"/*
    docker exec -d -e DISPLAY=:99 "$name-display" xterm -u8 -T PASTE-TARGET -geometry 80x8+1000+860 \
        -xrm 'XTerm*VT100.translations: #override Ctrl <Key>V: insert-selection(CLIPBOARD)' \
        -e sh -c "cat > /out/$distro/$mode/pasted.txt"
    docker run --rm --name "$name-app" --network "$name" "${limits[@]}" --user tester \
        -e HOME=/home/tester -e DISPLAY=:99 -e SMOKE_SERVER="http://$name-server:8080/v1" \
        -v "$image:/app.AppImage:ro" -v "$HERE:/smoke:ro" -v "$data:/data:ro" \
        -v "$model:/model.bin:ro" -v "$dir:/out" -v "$x11:/tmp/.X11-unix" \
        "whispernib-smoke:$distro" /smoke/in-container.sh "$mode" > "$dir/run.log" 2>&1 &
    pid=$!
    while kill -0 "$pid" 2> /dev/null; do
        for shot in window recording; do
            if [ -e "$dir/shoot-$shot" ]; then
                on_display import -window root "/out/$distro/$mode/$shot.png"
                rm -f "$dir/shoot-$shot"
            fi
        done
        sleep 0.3
    done
    wait "$pid" || { failed "$distro $mode"; tail -20 "$dir/run.log"; }
    on_display sh -c 'kill $(cat /proc/[0-9]*/stat | awk "\$2 == \"(xterm)\" {print \$1}")' 2> /dev/null || true
    python3 "$HERE/check_report.py" pasted "$dir/pasted.txt" || failed "$distro $mode: pasted text"
}

# mounting inside a container needs these privileges; a desktop user needs none of them
fuse=(--user root --device /dev/fuse --cap-add SYS_ADMIN
      --security-opt apparmor=unconfined --security-opt seccomp=unconfined)

# the same program as a later version, and as one that answers --version but does not start
next=9.9.8 broken=9.9.9 builder="$(docker images --format '{{.Repository}}:{{.Tag}}' whispernib-appimage-build | head -1)"
[ -n "$builder" ] || { echo 'no whispernib-appimage-build image: run build.sh first' >&2; exit 2; }
mkdir -p "$data/next"
repack() {
    docker run --rm --network none "${limits[@]}" --user "$(id -u):$(id -g)" -e HOME=/tmp \
        -v "$image:/app.AppImage:ro" -v "$HERE:/smoke:ro" -v "$cache/downloads:/downloads:ro" \
        -v "$data/next:/next" "$builder" /smoke/next-version.sh /app.AppImage /downloads "$1" \
        "/next/WhisperNib-$1-x86_64.AppImage" "${@:2}"
}
repack "$next"; repack "$broken" broken
(cd "$data/next" && sha256sum ./*.AppImage | sed 's@\./@@' > SHA256SUMS-linux.txt)

update() {      # update DISTRIBUTION RESULT_FOLDER DOCKER_OPTION...
    local dir="$out/$1/$2"
    docker run --rm --name "$name-app" --network none "${limits[@]}" "${@:3}" -e DISPLAY=:99 \
        -v "$x11:/tmp/.X11-unix" -v "$image:/app.AppImage:ro" -v "$HERE:/smoke:ro" \
        -v "$data/next:/next:ro" -v "$dir:/out" "whispernib-smoke:$1" \
        /smoke/update-in-container.sh "$next" "$broken" > "$dir/run.log" 2>&1 \
        || failed "$1: $2"
    tail -40 "$dir/run.log" | grep -E '^(ok|FAILED)' || tail -20 "$dir/run.log"
}

for distro in "${distros[@]}"; do
    echo "== $distro"
    mkdir -p "$out/$distro/selftest"; chmod 777 "$out/$distro/selftest"
    smoke_image "$distro"
    mounts=(-v "$image:/app.AppImage:ro" -v "$HERE:/smoke:ro" -v "$data:/data:ro"
            -v "$model:/model.bin:ro" -v "$out/$distro/selftest:/out")

    docker run --rm --network none "${mounts[@]}" "${base[$distro]}" \
        /app.AppImage --appimage-extract-and-run --version | grep -F "WhisperNib $version " \
        || failed "$distro: bare image"
    docker run --rm --network none "${fuse[@]}" "${mounts[@]}" \
        "whispernib-smoke:$distro" /smoke/in-container.sh mount | grep -F "WhisperNib $version " \
        || failed "$distro: FUSE mount"
    # (headless, but not without a display: importing pynput opens one)
    docker run --rm --name "$name-app" --network none "${limits[@]}" --user tester \
        -e HOME=/home/tester -e DISPLAY=:99 -v "$x11:/tmp/.X11-unix" "${mounts[@]}" \
        "whispernib-smoke:$distro" \
        /smoke/in-container.sh selftest > "$out/$distro/selftest/run.log" 2>&1 \
        || { failed "$distro: selftest"; tail -20 "$out/$distro/selftest/run.log"; }
    python3 "$HERE/check_report.py" selftest "$out/$distro/selftest/selftest.json" \
        --version "$version" || failed "$distro: selftest report"

    if ! docker inspect --format '{{.State.Status}}' "$name-server" > /dev/null 2>&1; then
        docker run -d --rm --name "$name-server" --network "$name" "${limits[@]}" \
            -v "$native/whisper.cpp:/server:ro" -v "$model:/model.bin:ro" "whispernib-smoke:$distro" \
            /server/whisper-server -m /model.bin --host 0.0.0.0 --port 8080 -ng -t 4 \
            --inference-path /v1/audio/transcriptions > /dev/null
    fi
    dictate "$distro" local
    dictate "$distro" api

    mkdir -p "$out/$distro/update" "$out/$distro/update-fuse"; chmod 777 "$out/$distro"/update*
    update "$distro" update --user tester -e HOME=/home/tester -e APPIMAGE_EXTRACT_AND_RUN=1
    update "$distro" update-fuse "${fuse[@]}" -e HOME=/root
done

rm -rf "$data"
[ "$failures" = 0 ] || { echo "$failures check(s) failed"; exit 1; }
echo 'all checks passed'
