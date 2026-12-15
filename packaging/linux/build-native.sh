#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# The native parts of the AppImage (#33), built inside the container of Dockerfile:
#
#   DOWNLOADS=/cache/downloads WORK=/tmp/native packaging/linux/build-native.sh OUT
#
#   OUT/whisper.cpp/  whisper-server, libwhisper, libggml*, one libggml-cpu-<variant>.so per
#                     instruction set, libggml-vulkan.so, libgomp, samples/jfk.wav, LICENSE
#   OUT/ffmpeg/       the decode-only LGPL FFmpeg, as packaging/windows/build-ffmpeg.sh builds it
#                     for Windows (same components; tests/test_linux_packaging.py compares them)
#   OUT/tools/        xdotool and xsel with the X libraries a desktop may lack
#   OUT/lib/          libportaudio.so.2 (ALSA only)
#   OUT/licenses/     the licence texts of the above, for notices.py
#
# Nothing here reads the Python side, so CI caches OUT by the hash of this file, common.sh,
# Dockerfile and pins.env.
. "$(dirname "$0")/common.sh"

OUT="${1:?usage: build-native.sh OUT}"
WORK="${WORK:-$(mktemp -d)}"
mkdir -p "$OUT" "$WORK"
OUT="$(cd "$OUT" && pwd)"
mkdir -p "$OUT/licenses"

unpack() { mkdir -p "$2"; tar -C "$2" --strip-components=1 -xf "$1"; }

build_whispercpp() {
    step "Vulkan SDK $VULKAN_SDK_VERSION"
    local sdk src build out="$OUT/whisper.cpp"
    sdk="$WORK/vulkan-sdk"
    [ -x "$sdk/x86_64/bin/glslc" ] || unpack "$(fetch "$VULKAN_SDK_URL" "$VULKAN_SDK_SHA256")" "$sdk"
    export VULKAN_SDK="$sdk/x86_64"

    step "whisper.cpp $WHISPER_CPP_TAG"
    src="$WORK/whisper.cpp"
    build="$src/build"
    if [ ! -d "$src/.git" ]; then
        git -c advice.detachedHead=false clone --depth 1 --branch "$WHISPER_CPP_TAG" \
            https://github.com/ggml-org/whisper.cpp "$src"
    fi
    [ "$(git -C "$src" rev-parse HEAD)" = "$WHISPER_CPP_SHA" ] \
        || die "whisper.cpp $WHISPER_CPP_TAG is not commit $WHISPER_CPP_SHA"

    # The options of packaging/windows/build-whispercpp.ps1: loadable backends and every CPU
    # variant, so the build machine's CPU never leaks in and a host without libvulkan.so.1
    # runs on the CPU instead of failing to start. RPATH $ORIGIN: the libraries are found beside
    # the program whatever LD_LIBRARY_PATH the app passes on.
    cmake -S "$src" -B "$build" \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=ON \
        -DGGML_NATIVE=OFF \
        -DGGML_BACKEND_DL=ON \
        -DGGML_CPU_ALL_VARIANTS=ON \
        -DGGML_VULKAN=ON \
        -DWHISPER_BUILD_TESTS=OFF \
        -DWHISPER_SDL2=OFF \
        -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON \
        -DCMAKE_INSTALL_RPATH='$ORIGIN' \
        -DCMAKE_PREFIX_PATH="$VULKAN_SDK"
    cmake --build "$build" --config Release -j "$JOBS" --target whisper-server ggml-vulkan \
        $(cmake --build "$build" --target help | sed -n 's/^\.\.\. \(ggml-cpu-[a-z0-9_]*\)$/\1/p' | grep -v feats)

    rm -rf "$out"; mkdir -p "$out/samples"
    cp "$build/bin/whisper-server" "$out/"
    # the real files under their SONAMEs: no symlink chains in the image
    local lib soname
    for lib in $(find "$build" -name 'lib*.so*' -type f); do
        soname="$(patchelf --print-soname "$lib")"
        cp "$lib" "$out/${soname:-$(basename "$lib")}"
    done
    # libggml-cpu-* are compiled with OpenMP; the GCC runtime's libgomp is not on every desktop
    cp -L "$(gcc -print-file-name=libgomp.so.1)" "$out/libgomp.so.1"
    cp "$src/samples/jfk.wav" "$out/samples/jfk.wav"
    cp "$src/LICENSE" "$out/LICENSE"
    strip --strip-unneeded "$out/whisper-server" "$out"/lib*.so*
    for lib in "$out/whisper-server" "$out"/libggml*.so* "$out"/libwhisper.so*; do
        patchelf --set-rpath '$ORIGIN' "$lib"
    done
    [ -f "$out/libggml-cpu-x64.so" ] || die 'no baseline libggml-cpu-x64.so'
    [ -f "$out/libggml-vulkan.so" ] || die 'no libggml-vulkan.so'
    ls -l "$out"
}

build_ffmpeg() {
    step "FFmpeg $FFMPEG_VERSION (decode-only, LGPL)"
    local url="https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" src build out="$OUT/ffmpeg"
    src="$WORK/ffmpeg"; build="$WORK/ffmpeg-build"
    rm -rf "$src" "$build" "$WORK/ffmpeg-dest"
    unpack "$(fetch "$url" "$FFMPEG_SHA256")" "$src"
    # The component list is packaging/windows/build-ffmpeg.sh's; only the target differs
    # (native, pthreads instead of w32threads).
    local configure_args=(
        --enable-shared --disable-static
        --disable-gpl --disable-nonfree
        --disable-everything --disable-autodetect --enable-pthreads
        --disable-network --disable-doc --disable-programs --enable-ffmpeg
        --disable-avdevice --disable-swscale --enable-swresample
        --enable-protocol=file,pipe
        --enable-demuxer=mov,matroska,mp3,wav,flac,ogg,aac
        --enable-decoder=aac,aac_latm,mp3,mp3float,opus,vorbis,flac,alac,ac3,eac3,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8
        --enable-parser=aac,mpegaudio,flac,opus,vorbis,ac3
        --enable-filter=aresample,aformat,anull
        --enable-muxer=pcm_s16le,wav,flac --enable-encoder=pcm_s16le,flac
    )
    mkdir -p "$build"
    (cd "$build" && "$src/configure" "${configure_args[@]}") 2>&1 | tee "$WORK/ffmpeg-configure.log" | tail -3
    # configure only warns about a component name it does not know; here that is fatal
    if grep -n 'did not match anything' "$WORK/ffmpeg-configure.log"; then
        die 'configure ignored an option above: fix its name'
    fi
    make -C "$build" -j"$JOBS" > "$WORK/ffmpeg-make.log" 2>&1 || { tail -40 "$WORK/ffmpeg-make.log"; die 'FFmpeg build'; }
    make -C "$build" install DESTDIR="$WORK/ffmpeg-dest" > /dev/null
    rm -rf "$out"; mkdir -p "$out"
    cp "$WORK/ffmpeg-dest/usr/local/bin/ffmpeg" "$out/"
    local lib
    for lib in $(find "$WORK/ffmpeg-dest/usr/local/lib" -name 'lib*.so.*' -type f); do
        cp "$lib" "$out/$(patchelf --print-soname "$lib")"
    done
    strip --strip-unneeded "$out"/*
    for lib in "$out"/*; do patchelf --set-rpath '$ORIGIN' "$lib"; done
    printf '%s\n' "${configure_args[*]}" > "$out/CONFIGURE.txt"
    cp "$src/COPYING.LGPLv2.1" "$out/COPYING.LGPLv2.1"
    printf 'FFmpeg %s\nsource: %s\nsha256: %s\n' "$FFMPEG_VERSION" "$url" "$FFMPEG_SHA256" > "$out/SOURCE.txt"
    "$out/ffmpeg" -hide_banner -L | head -3
}

build_portaudio() {
    step 'PortAudio (ALSA only)'
    local src="$WORK/portaudio"
    rm -rf "$src"
    unpack "$(fetch "$PORTAUDIO_URL" "$PORTAUDIO_SHA256")" "$src"
    (cd "$src" && ./configure --with-alsa --without-jack --without-oss --disable-static \
        --enable-cxx=no > "$WORK/portaudio-configure.log")
    # the tarball's Makefile is not safe for a parallel build
    make -C "$src" lib/libportaudio.la > "$WORK/portaudio-make.log" 2>&1 \
        || { tail -40 "$WORK/portaudio-make.log"; die 'PortAudio build'; }
    mkdir -p "$OUT/lib"
    cp -L "$src/lib/.libs/libportaudio.so.2" "$OUT/lib/libportaudio.so.2"
    strip --strip-unneeded "$OUT/lib/libportaudio.so.2"
    cp "$src/LICENSE.txt" "$OUT/licenses/portaudio-LICENSE.txt"
}

build_tools() {
    step 'xdotool, xsel'
    local src="$WORK/xdotool" out="$OUT/tools" lib
    rm -rf "$src" "$out"; mkdir -p "$out"
    unpack "$(fetch "$XDOTOOL_URL" "$XDOTOOL_SHA256")" "$src"
    make -C "$src" xdotool WITHOUT_RPATH_FIX=1 > "$WORK/xdotool-make.log" 2>&1 \
        || { tail -40 "$WORK/xdotool-make.log"; die 'xdotool build'; }
    cp "$src/xdotool" "$out/"
    cp -L "$src"/libxdo.so.3 "$out/" 2>/dev/null || cp -L "$src/libxdo.so" "$out/libxdo.so.3"
    cp /usr/bin/xsel "$out/"
    # X client libraries a desktop without older X programs can lack; libX11 / libxcb are the
    # host's (every X or XWayland session has them)
    for lib in libXtst.so.6 libXinerama.so.1 libXext.so.6 libXi.so.6 libxkbcommon.so.0 libbsd.so.0 libmd.so.0; do
        [ -e "/lib/x86_64-linux-gnu/$lib" ] && cp -L "/lib/x86_64-linux-gnu/$lib" "$out/"
    done
    strip --strip-unneeded "$out"/*
    for lib in "$out"/*; do patchelf --set-rpath '$ORIGIN' "$lib"; done
    cp "$src/COPYRIGHT" "$OUT/licenses/xdotool-COPYRIGHT.txt"
    cp /usr/share/doc/xsel/copyright "$OUT/licenses/xsel-copyright.txt"
    ldd "$out/xdotool" "$out/xsel"
}

cat /etc/whispernib-apt-base > "$OUT/apt-base.txt"
build_portaudio
build_tools
build_ffmpeg
build_whispercpp
step "newest glibc symbol: $(max_glibc "$OUT")"
