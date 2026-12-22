#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Render the screenshot of the main window's Status page that sits above the table of contents of
README.md and README.en.md. Regenerate both images (from the repository root) with:

    ~/venv/whisper-nib-314/bin/python tools/readme_screenshot.py --lang zh_TW --scale 2.0 \
        --out docs/images/main-window.zh-TW.png
    ~/venv/whisper-nib-314/bin/python tools/readme_screenshot.py --lang en --scale 2.0 \
        --out docs/images/main-window.en.png

then shrink them with a PNG optimiser if one is installed (the committed ones were optimised
with the tool named in the commit message).

Everything on the picture is synthetic: the configuration is the schema's defaults, the
activity heatmap is a pseudo-random year (fixed seed), the memory and GPU figures are made up
and the sound devices are a fixed list. Nothing of the machine it runs on is read: HOME,
APPDATA, LOCALAPPDATA and the XDG folders, the recordings folder and the legacy stats file all
point into one fresh temporary directory (`isolate_environment`), removed afterwards.

The window is shown on Qt's offscreen platform at device-pixel-ratio `--scale` (QT_SCALE_FACTOR,
the offscreen plugin's windows do not follow a screen's own ratio), so the logo, the icons and
the text are drawn at the physical size and the PNG is `scale` times the window's logical size.
QT_SCALE_FACTOR is read when the QApplication is created: `render` must run in a process that
has none yet (the command line does).
"""
import argparse
import datetime
import json
import os
import random
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LANGUAGES = ('zh_TW', 'en')
SEED = 2026
VIRTUAL_SCREEN = (1600, 1100)       # logical px; the window is its own default size within it

# What the page shows. Plain, generic values: a healthy local whisper.cpp setup.
# The newest round, as the app's model list names it (models.ROUNDS[0].name; a test keeps them equal).
MODEL_NAME = 'whisper-turbo-zhtw r7.1'
DEVICE_NAME = 'GPU (Vulkan)'
ACTIVATION_KEY = 'ctrl_right'     # the config format; 'right ctrl' showed as an invalid key
LAST_TRANSCRIPTION_S = 0.8
LAST_AUDIO_S = 6.2
LAST_OUTPUT_TOKENS = 34          # #26: the row's token rate (42 tokens/s at 0.8 s)
SOUND_DEVICES = (['Built-in Mic', 'USB Mic'], 'Built-in Mic')

_GIB = 1024 ** 3
_MIB = 1024 ** 2


def isolate_environment(root):
    """Point every place the app reads or writes user data at `root` (in this process's
    environment, before the application is imported). Returns the variables it set."""
    values = {
        'HOME': root,
        'APPDATA': os.path.join(root, 'AppData', 'Roaming'),
        'LOCALAPPDATA': os.path.join(root, 'AppData', 'Local'),
        'XDG_CONFIG_HOME': os.path.join(root, 'xdg', 'config'),
        'XDG_DATA_HOME': os.path.join(root, 'xdg', 'data'),
        'XDG_CACHE_HOME': os.path.join(root, 'xdg', 'cache'),
        'XDG_STATE_HOME': os.path.join(root, 'xdg', 'state'),
        'WHISPER_RECORDINGS_DIR': os.path.join(root, 'recordings'),
        'WHISPER_STATS_TSV': os.path.join(root, 'dictation-stats.tsv'),
        'WHISPERWRITER_PROFILES_DIR': os.path.join(root, 'profiles'),
        'TMPDIR': root,
    }
    for name, value in values.items():
        if name != 'WHISPER_STATS_TSV':     # the one value that is a file, not a folder
            os.makedirs(value, exist_ok=True)
        os.environ[name] = value
    return values


def synthetic_days(today, seed=SEED):
    """{iso date: counters} for the 365 days up to `today`: a plausible year of dictation.

    Weekdays carry most of it, weekends little, there are a few quiet stretches (holidays), the
    habit grows over the year, and a day's counts vary a lot. The counters are the ones
    daily_stats keeps."""
    rng = random.Random(seed)
    quiet = [(rng.randrange(20, 330), rng.randrange(4, 12)) for _ in range(4)]
    days = {}
    for back in range(365):
        day = today - datetime.timedelta(days=back)
        if any(start <= back < start + length for start, length in quiet):
            continue
        chance = 0.88 if day.weekday() < 5 else 0.3
        if rng.random() > chance:
            continue
        growth = 0.45 + 0.55 * (365 - back) / 365
        utterances = max(1, round(rng.lognormvariate(3.0, 0.7) * growth * (1 if day.weekday() < 5 else 0.5)))
        han = round(utterances * rng.uniform(14, 30))
        latin = round(utterances * rng.uniform(1.5, 5))
        days[day.isoformat()] = {
            'utterances': utterances,
            'han_chars': han,
            'latin_words': latin,
            'total_chars': round(han * 1.15 + latin * 6),
            'whisper_tokens': round(han * 1.3 + latin * 1.4),
        }
    return days


def synthetic_snapshot():
    """The resource figures of a healthy setup: the app and its whisper-server child."""
    from whisperwriter import resources
    app_pid, server_pid = 4100, 4180
    ram = resources.RamUsage(
        total=1_960 * _MIB,
        processes=(resources.ProcessMemory(app_pid, 'WhisperNib.exe', 310 * _MIB),
                   resources.ProcessMemory(server_pid, 'whisper-server.exe', 1_650 * _MIB)),
        app_pid=app_pid)
    gpu = resources.GpuUsage(
        resources.GPU_OK, dedicated=1_380 * _MIB, shared=140 * _MIB, source='pdh',
        dedicated_by_pid={app_pid: 0, server_pid: 1_380 * _MIB},
        shared_by_pid={app_pid: 0, server_pid: 140 * _MIB})
    return resources.Snapshot(ram, '', gpu)


def status_facts():
    return {
        'activation_key': ACTIVATION_KEY,
        'mode': None,       # filled from the translation below
        'model': MODEL_NAME,
        'model_missing': False,
        'path_problems': [],
        'device': DEVICE_NAME,
        'last_transcription_s': LAST_TRANSCRIPTION_S,
        'last_audio_s': LAST_AUDIO_S,
        'last_output_tokens': LAST_OUTPUT_TOKENS,
        'reloading': False,
    }


def offscreen_platform(scale, directory):
    """The QT_QPA_PLATFORM value: the offscreen plugin with one virtual screen that is
VIRTUAL_SCREEN logical pixels once QT_SCALE_FACTOR=`scale` is applied (its JSON configuration
file goes into `directory`)."""
    path = os.path.join(directory, 'offscreen.json')
    width, height = (round(side * scale) for side in VIRTUAL_SCREEN)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'screens': [{'name': 'screenshot', 'x': 0, 'y': 0, 'width': width,
                                'height': height, 'logicalDpi': 96, 'logicalBaseDpi': 96}]}, f)
    return f'offscreen:configfile={path}'


def render(lang, scale, out):
    """Render the Status page in `lang` ('zh_TW' / 'en') at pixel ratio `scale` into the PNG
    `out`. Returns (width, height) in pixels. Reads and writes user data only under a fresh
    temporary directory."""
    root = tempfile.mkdtemp(prefix='readme-shot-')
    try:
        isolate_environment(root)
        os.environ['QT_QPA_PLATFORM'] = offscreen_platform(scale, root)
        os.environ['QT_SCALE_FACTOR'] = str(scale)
        sys.path.insert(0, os.path.join(REPO, 'src'))
        return _render(lang, scale, out)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _render(lang, scale, out):
    from unittest import mock

    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)

    from whisperwriter import app_info, i18n, sound_devices
    from whisperwriter.ui.app_window import AppWindow
    from whisperwriter.ui.theme import apply_theme
    from whisperwriter.utils import ConfigManager

    # the schema's defaults, never a user's file
    manager = ConfigManager()
    manager.schema = manager.load_config_schema()
    manager.config = manager.load_default_config()
    manager.config['recording_options']['activation_key'] = ACTIVATION_KEY

    apply_theme(app)
    loaded = i18n.install(lang, app, [os.path.join(REPO, 'translations')])
    if 'whisperwriter' not in loaded:
        raise RuntimeError(f'translations/whisperwriter_{lang}.qm did not load')

    class Sampler(QObject):
        sampled = Signal(object)

        def request(self):
            self.sampled.emit(synthetic_snapshot())

    with mock.patch.object(ConfigManager, '_instance', manager), \
            mock.patch.object(sound_devices, 'list_input_devices', return_value=SOUND_DEVICES):
        window = AppWindow()
        facts = status_facts()
        facts['mode'] = app_info.mode_text(
            {'model_options': {'use_api': False, 'local': {'backend': 'whispercpp'}}})
        window.set_status_provider(lambda: facts)
        sampler = Sampler()
        window.set_resource_sampler(sampler)
        window.show()
        window.status_page.heatmap.set_days(synthetic_days(datetime.date.today()))
        window.status_page.refresh_facts()
        sampler.request()
        for _ in range(5):
            app.processEvents()
        image = window.grab().toImage()
        window.hide()
        window.deleteLater()
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    if not image.save(out, 'PNG'):
        raise RuntimeError(f'could not write {out}')
    return image.width(), image.height()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--lang', choices=LANGUAGES, required=True)
    parser.add_argument('--scale', type=float, choices=(1.0, 2.0), default=2.0,
                        help='device pixel ratio (default 2.0)')
    parser.add_argument('--out', required=True, help='the PNG to write')
    args = parser.parse_args(argv)
    width, height = render(args.lang, args.scale, args.out)
    print(f'{args.out}: {width} x {height} px')
    return 0


if __name__ == '__main__':
    sys.exit(main())
