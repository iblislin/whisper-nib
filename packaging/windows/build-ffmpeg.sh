#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Cross-build a decode-only, LGPL FFmpeg for the Windows MSI (#14, the 「逐字稿」 window) with
# mingw-w64 on Linux. The windows-msi workflow runs it in its `ffmpeg` job on ubuntu-24.04:
#
#   packaging/windows/build-ffmpeg.sh --version 9.1 --sha256 <sha256 of the .tar.xz> --out ffmpeg-out
#
# Needs: curl, xz, make, nasm, a native gcc (configure builds host tools) and the mingw-w64
# cross compiler (Ubuntu: `apt-get install mingw-w64 nasm`).
#
# - The release tarball is checked against --sha256 BEFORE it is unpacked; a mismatch stops here.
# - The configure line below is the single source of the build's options: it is written verbatim
#   to <out>/CONFIGURE.txt, which the third-party notices quote (packaging/windows/notices.py).
# - Licence: --disable-gpl --disable-nonfree and no external library, so the result is
#   LGPL-2.1-or-later. `ci.py check-ffmpeg` proves it on the built ffmpeg.exe (-buildconf, -L),
#   checks the DLL imports and the folder size, and decodes a fixture with it.
# - Shared libraries (dynamic linking, LGPL section 6): the avcodec / avformat / avutil /
#   swresample / avfilter DLLs sit beside ffmpeg.exe and can be replaced by the user.
# - Decode first: demuxers and decoders for the audio of common recordings. What it writes is
#   only what src/whispernib/transcripts/media.py asks for: raw s16le (the transcriber's
#   decode), and, for the audio of each transcript segment (#123), 16-bit WAV (muxer wav, encoder
#   pcm_s16le) and FLAC (muxer and encoder flac), both at the source's own sample rate and channel
#   count, which the aresample / aformat filters already enabled below convert to 16-bit when the
#   decoder gives floats. No video encoder and no lossy audio encoder: those are GPL or far too
#   heavy for the MSI.
#   `--disable-autodetect` turns off every library configure would otherwise pick up from the
#   build machine, threads included, so Windows threads are switched back on explicitly (the
#   ffmpeg program needs threads; pthreads would add libwinpthread-1.dll).
#
# Output (--out): ffmpeg.exe, avcodec-*.dll, avformat-*.dll, avutil-*.dll, swresample-*.dll,
# avfilter-*.dll (stripped), CONFIGURE.txt, COPYING.LGPLv2.1 (from the tarball), SOURCE.txt
# (version, tarball URL, SHA-256; package version and source of the two runtimes),
# MINGW-W64-RUNTIME.txt and GCC-RUNTIME-EXCEPTION.txt: the compiler links parts of its runtimes into
# each file (#471), so their notices go with them, from the packages of the compiler that is used here.
#
# Any change to this file changes the cache key of the build in windows-msi.yml.
set -euo pipefail

version=''
sha256=''
out=''
jobs="$(nproc)"
url_base='https://ffmpeg.org/releases'

usage() {
    echo "usage: $0 --version X.Y[.Z] --sha256 HEX --out DIR [--jobs N]" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --version) version="$2"; shift 2 ;;
        --sha256) sha256="$2"; shift 2 ;;
        --out) out="$2"; shift 2 ;;
        --jobs) jobs="$2"; shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$version" ] && [ -n "$sha256" ] && [ -n "$out" ] || usage

host=x86_64-w64-mingw32
tarball="ffmpeg-${version}.tar.xz"
url="${url_base}/${tarball}"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$out"
out="$(cd "$out" && pwd)"

# The runtimes of the compiler (#471), first: a package without its text stops here, not after the build.
# Another option that links something (--extra-ldflags, threads) may need another text:
# tests/test_notices.py, CompilerRuntime.
docs=/usr/share/doc
package_of() {     # <binary package>: its version, then its source package as Launchpad names it
    dpkg-query -W -f '${Version} ${source:Package}/${source:Version}\n' "$1"
}
mingw_package="$(package_of mingw-w64-x86-64-dev)"
gcc_package="$(package_of gcc-mingw-w64-base)"
cp "${docs}/mingw-w64-x86-64-dev/copyright" "${out}/MINGW-W64-RUNTIME.txt"
last='requirements of the license of GCC.'
sed -n "/^GCC RUNTIME LIBRARY EXCEPTION\$/,/^${last}\$/p" "${docs}/gcc-mingw-w64-base/copyright" \
    > "${out}/GCC-RUNTIME-EXCEPTION.txt"
if [ "$(tail -n 1 "${out}/GCC-RUNTIME-EXCEPTION.txt")" != "$last" ]; then
    echo "the GCC Runtime Library Exception is not in ${docs}/gcc-mingw-w64-base/copyright" >&2
    exit 1
fi

echo "== download ${url}"
curl -sSfL --retry 3 -o "${work}/${tarball}" "$url"
echo "${sha256}  ${work}/${tarball}" | sha256sum -c -
tar -C "$work" -xf "${work}/${tarball}"
src="${work}/ffmpeg-${version}"

configure_args=(
    --target-os=mingw32 --arch=x86_64 --cross-prefix="${host}-"
    --enable-shared --disable-static
    --disable-gpl --disable-nonfree
    --disable-everything --disable-autodetect --enable-w32threads
    --disable-network --disable-doc --disable-programs --enable-ffmpeg
    --disable-avdevice --disable-swscale --enable-swresample
    --enable-protocol=file,pipe
    --enable-demuxer=mov,matroska,mp3,wav,flac,ogg,aac
    --enable-decoder=aac,aac_latm,mp3,mp3float,opus,vorbis,flac,alac,ac3,eac3,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8
    --enable-parser=aac,mpegaudio,flac,opus,vorbis,ac3
    --enable-filter=aresample,aformat,anull
    --enable-muxer=pcm_s16le,wav,flac --enable-encoder=pcm_s16le,flac
    --extra-ldflags=-static-libgcc
)

echo "== configure ${configure_args[*]}"
mkdir "${work}/build"
# no --prefix: `ffmpeg -buildconf` prints the configure line, and it carries only the options above
(cd "${work}/build" && "${src}/configure" "${configure_args[@]}") 2>&1 | tee "${work}/configure.log"
# configure only WARNS about a component name it does not know (`--enable-muxer=s16le` once
# silently left the build without the s16le muxer media.py writes); here that is fatal
if grep -n 'did not match anything' "${work}/configure.log"; then
    echo "configure ignored an option above: fix its name" >&2
    exit 1
fi
make -C "${work}/build" -j"$jobs"
make -C "${work}/build" install DESTDIR="${work}/dest"

shopt -s nullglob
bins=("${work}/dest/usr/local/bin/ffmpeg.exe" "${work}/dest/usr/local/bin/"*.dll)
cp "${bins[@]}" "$out/"
for f in "$out"/*.exe "$out"/*.dll; do
    "${host}-strip" --strip-unneeded "$f"
done

printf '%s\n' "${configure_args[*]}" > "${out}/CONFIGURE.txt"
cp "${src}/COPYING.LGPLv2.1" "${out}/COPYING.LGPLv2.1"
{
    echo "FFmpeg ${version}"
    echo "source: ${url}"
    echo "sha256: ${sha256}"
    echo "mingw-w64: ${mingw_package}"
    echo "gcc: ${gcc_package}"
} > "${out}/SOURCE.txt"

echo "== ${out}"
ls -l "$out"
du -sb "$out"
