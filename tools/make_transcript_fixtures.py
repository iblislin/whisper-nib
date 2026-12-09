# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Generate the synthetic media fixtures of the offline transcriber (#14, plan Task 3).

    python tools/make_transcript_fixtures.py --ffmpeg /path/to/ffmpeg --out tests/fixtures/transcripts

A DEVELOPER tool. It needs a FULL, encoder-capable FFmpeg: the decode-only build the MSI
ships cannot write any of these files. The outputs are committed; tests never run this.

Every file is 6 s long with the pattern 1 s tone / 1 s silence / 2 s tone / 2 s silence
(a 440 Hz sine and digital silence, nothing recorded), and at most 100 KB:

    tones.mp4         AAC + a 64x64 black H.264 track (a "meeting recording" with video)
    tones.mkv         Opus or Vorbis, whichever this FFmpeg can encode, + the same video track
    tones.m4a         AAC, no video
    tones.mp3         only when this FFmpeg has an MP3 encoder
    tones.wav         PCM 16-bit, 8 kHz mono (keeps it under the size cap)
    tones.flac
    tones.ogg         Vorbis, or Opus when there is no Vorbis encoder
    two-tracks.mkv    audio track 0 = the tones, audio track 1 = silence
    video-no-audio.mp4

The files are written bit-exact (no encoder version, no timestamps) so regenerating them with
the same FFmpeg gives the same bytes. Prints each file's size and its duration as FFmpeg
reports it.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys

# 1 s tone, 1 s silence, 2 s tone, 2 s silence.
PATTERN = ((True, 1), (False, 1), (True, 2), (False, 2))
DURATION_S = sum(length for _, length in PATTERN)
MAX_BYTES = 100 * 1000
BITEXACT = ['-fflags', '+bitexact', '-flags:a', '+bitexact', '-flags:v', '+bitexact',
            '-map_metadata', '-1']
VIDEO_SOURCE = f'color=c=black:s=64x64:r=10:d={DURATION_S}'


def run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if proc.returncode:
        sys.exit(f'failed: {" ".join(cmd)}\n{proc.stderr.strip()}')
    return proc


def encoders(ffmpeg):
    out = run([ffmpeg, '-nostdin', '-hide_banner', '-encoders']).stdout
    return {m.group(1) for m in re.finditer(r'^\s*[AVS][\w.]{5}\s+(\S+)', out, re.MULTILINE)}


def tone_filter(rate):
    """A lavfi graph (to be used with -filter_complex ... [out]) for the tone pattern."""
    parts = []
    labels = []
    for i, (tone, length) in enumerate(PATTERN):
        if tone:
            parts.append(f'sine=frequency=440:sample_rate={rate}:duration={length}[s{i}]')
        else:
            parts.append(f'anullsrc=r={rate}:cl=mono,atrim=duration={length}[s{i}]')
        labels.append(f'[s{i}]')
    parts.append(f'{"".join(labels)}concat=n={len(PATTERN)}:v=0:a=1[out]')
    return ';'.join(parts)


def silence_filter(rate):
    return f'anullsrc=r={rate}:cl=mono,atrim=duration={DURATION_S}[out]'


def audio_cmd(ffmpeg, out, codec_args, rate, channels=1, graph=None):
    return [ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-y',
            '-filter_complex', graph or tone_filter(rate), '-map', '[out]',
            '-ac', str(channels), '-ar', str(rate), *codec_args, *BITEXACT, out]


def with_video_cmd(ffmpeg, out, codec_args, rate):
    return [ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-y',
            '-f', 'lavfi', '-i', VIDEO_SOURCE,
            '-filter_complex', tone_filter(rate), '-map', '0:v', '-map', '[out]',
            '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-preset', 'veryfast', '-crf', '40',
            '-ac', '2', '-ar', str(rate), *codec_args, '-shortest', *BITEXACT, out]


def duration_of(ffmpeg, path):
    err = subprocess.run([ffmpeg, '-nostdin', '-hide_banner', '-i', path], capture_output=True,
                         text=True, encoding='utf-8', errors='replace').stderr
    m = re.search(r'Duration: (\S+?),', err)
    return m.group(1) if m else '?'


def build(ffmpeg, out_dir):
    have = encoders(ffmpeg)
    missing = [c for c in ('aac', 'libx264', 'flac', 'pcm_s16le') if c not in have]
    if missing or not ({'libopus', 'libvorbis'} & have):
        sys.exit(f'this FFmpeg lacks encoders ({missing or "libopus/libvorbis"}); '
                 'use a full build (see the docstring)')
    mkv_audio = ['-c:a', 'libopus'] if 'libopus' in have else ['-c:a', 'libvorbis']
    mkv_rate = 48000 if 'libopus' in have else 44100
    ogg_audio = ['-c:a', 'libvorbis'] if 'libvorbis' in have else ['-c:a', 'libopus']
    ogg_rate = 44100 if 'libvorbis' in have else 48000
    jobs = {
        'tones.mp4': with_video_cmd(ffmpeg, 'tones.mp4', ['-c:a', 'aac', '-b:a', '48k'], 44100),
        'tones.mkv': with_video_cmd(ffmpeg, 'tones.mkv', mkv_audio, mkv_rate),
        'tones.m4a': audio_cmd(ffmpeg, 'tones.m4a', ['-c:a', 'aac', '-b:a', '48k'], 44100, 2),
        'tones.wav': audio_cmd(ffmpeg, 'tones.wav', ['-c:a', 'pcm_s16le'], 8000),
        'tones.flac': audio_cmd(ffmpeg, 'tones.flac', ['-c:a', 'flac'], 44100),
        'tones.ogg': audio_cmd(ffmpeg, 'tones.ogg', ogg_audio, ogg_rate, 2),
        'two-tracks.mkv': [
            ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-y',
            '-filter_complex', tone_filter(mkv_rate) + ';' + silence_filter(mkv_rate).replace('[out]', '[quiet]'),
            '-map', '[out]', '-map', '[quiet]', '-ac', '1', '-ar', str(mkv_rate), *mkv_audio,
            *BITEXACT, 'two-tracks.mkv'],
        'video-no-audio.mp4': [
            ffmpeg, '-nostdin', '-hide_banner', '-v', 'error', '-y', '-f', 'lavfi',
            '-i', VIDEO_SOURCE, '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
            '-preset', 'veryfast', '-crf', '40', *BITEXACT, 'video-no-audio.mp4'],
    }
    if 'libmp3lame' in have:
        jobs['tones.mp3'] = audio_cmd(ffmpeg, 'tones.mp3', ['-c:a', 'libmp3lame', '-b:a', '48k'], 44100, 2)
    else:
        print('no MP3 encoder in this FFmpeg: tones.mp3 is not generated')
    os.makedirs(out_dir, exist_ok=True)
    for name, cmd in jobs.items():
        target = os.path.join(out_dir, name)
        run(cmd[:-1] + [target])
        size = os.path.getsize(target)
        print(f'{name:20s} {size:7d} bytes  duration {duration_of(ffmpeg, target)}')
        if size > MAX_BYTES:
            sys.exit(f'{name} is {size} bytes, over the {MAX_BYTES} byte cap')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--ffmpeg', default=shutil.which('ffmpeg'), help='a full FFmpeg (default: PATH)')
    parser.add_argument('--out', required=True, help='target folder, normally tests/fixtures/transcripts')
    args = parser.parse_args()
    if not args.ffmpeg:
        sys.exit('no ffmpeg found; pass --ffmpeg')
    build(args.ffmpeg, args.out)


if __name__ == '__main__':
    main()
