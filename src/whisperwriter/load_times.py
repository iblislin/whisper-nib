# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How long the engine took to load, remembered per model path (rc.5 item 23).

The reload overlay of the main window says 「上次約 N 秒」 when it knows how long this model took
last time. The figures live in one small JSON in the app's data dir (app_paths.load_times_path),
`{model path: seconds}`, never in config.yaml. Everything here is best effort: a missing, broken
or unwritable file means "unknown", never an error -- the overlay is a courtesy.
"""
import json
import os

MAX_ENTRIES = 50        # models come and go (every download is a new path); the file stays small


def _duration(value):
    """`value` as a usable duration in seconds, or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 else None


class LoadTimes:
    def __init__(self, path):
        self.path = path

    def _read(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, key):
        """Seconds the model `key` took to load last time; None when unknown (or no key)."""
        if not key:
            return None
        return _duration(self._read().get(key))

    def record(self, key, seconds):
        """Remember that loading `key` took `seconds`. No key (API mode) records nothing."""
        seconds = _duration(seconds)
        if not key or seconds is None:
            return
        data = self._read()
        data.pop(key, None)             # re-inserted last: the most recent stay when trimming
        data[key] = seconds
        while len(data) > MAX_ENTRIES:
            del data[next(iter(data))]
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = f'{self.path}.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=1, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass


def model_key(model_options):
    """What identifies the model the local engine would load now: the resolved model file for
    whisper.cpp (models.resolve_model, as the backend does), the path or name for
    faster-whisper; None in API mode or when there is no model."""
    options = model_options or {}
    if options.get('use_api'):
        return None
    local = options.get('local') or {}
    if local.get('backend') == 'whispercpp':
        from whisperwriter import models
        configured = (options.get('whispercpp') or {}).get('model_path')
        return models.resolve_model(configured).path
    return local.get('model_path') or local.get('model') or None
