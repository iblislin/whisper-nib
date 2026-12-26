# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
recording_options.sound_device: list the input devices that are present, and resolve the
stored value to what sounddevice needs.

The setting stores a device NAME since 0.2.0: a PortAudio index shifts whenever a USB device
comes or goes. Old configs hold an index (an int, or a digit string typed into the old text
box); those are still accepted. null means the system default input device.

Windows lists each device once per host API (MME, DirectSound, WASAPI, ...), under the same or
a truncated name, so the list and the lookup use the host API of the default input device
and fall back to any host API for a name only found elsewhere.
"""
import sys


def _sd():
    import sounddevice as sd
    return sd


def _default_input(sd):
    try:
        info = sd.query_devices(kind='input')
        return info
    except Exception:
        return None


def list_input_devices(sd=None):
    """(names of the present input devices, the default input device's name or None).

    Names are unique and in PortAudio order, from the default input's host API.
    """
    try:
        sd = sd or _sd()
        devices = list(sd.query_devices())
    except Exception as e:  # no PortAudio, no audio subsystem
        print(f'sound devices: cannot list input devices: {e}')
        return [], None
    default = _default_input(sd)
    hostapi = default.get('hostapi') if default else None
    names = []
    for device in devices:
        if device.get('max_input_channels', 0) <= 0:
            continue
        if hostapi is not None and device.get('hostapi') != hostapi:
            continue
        if device['name'] not in names:
            names.append(device['name'])
    return names, (default['name'] if default else None)


def _as_index(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def stored_device_name(value, sd=None):
    """The device name an old index value refers to now (None if it refers to nothing);
    a name is returned unchanged, None/'' stays None."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    index = _as_index(value)
    if index is None:
        return str(value)
    try:
        sd = sd or _sd()
        device = sd.query_devices(index)
    except Exception:
        return None
    return device['name'] if device.get('max_input_channels', 0) > 0 else None


def resolve_input_device(value, sd=None):
    """What to pass as sounddevice's `device=`: None (system default), or an index.

    An old index is passed through as it always was. A name is matched exactly, preferring
    the default input's host API; a name that is not present falls back to the default
    device, with a log line, rather than failing the recording.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    index = _as_index(value)
    if index is not None:
        return index
    try:
        sd = sd or _sd()
        devices = list(sd.query_devices())
    except Exception:
        return None
    default = _default_input(sd)
    hostapi = default.get('hostapi') if default else None
    matches = [i for i, d in enumerate(devices)
               if d.get('name') == value and d.get('max_input_channels', 0) > 0]
    preferred = [i for i in matches if devices[i].get('hostapi') == hostapi]
    if preferred or matches:
        return (preferred or matches)[0]
    print(f'sound device {value!r} is not present; recording from the system default')
    return None


# -- the rate a recording in its original quality is made at (#247) --------------------------------

SPEECH_RATE = 16000         # config_models.SAMPLE_RATE: what a recording is made at otherwise
FULL_RATE = 48000           # asked for when the device's own rate is not known, and the highest used


def original_rate(device, sd=None, platform=sys.platform):
    """The rate to record `device` (an index, or None for the default input) at to keep what it
    gives: its own rate, never a higher one when that is known, between 16 and 48 kHz. Never raises.

    PortAudio's `default_samplerate` is the device's own rate only for WASAPI, where it is the rate
    of the Windows mixer. For MME it is the first of a list that works, and the list begins with
    44100; ALSA begins there too, and PipeWire's ALSA device accepts everything. So Windows asks the
    WASAPI entry of the same microphone, and Linux takes 48000 unless ALSA had to go lower."""
    try:
        sd = sd or _sd()
        rate = _wasapi_rate(device, sd) if platform == 'win32' else _alsa_rate(device, sd)
    except Exception:       # no such device, or PortAudio does not say: the opening will tell
        rate = None
    rate = int(rate or FULL_RATE)
    return FULL_RATE if rate > FULL_RATE else max(rate, SPEECH_RATE)


def _alsa_rate(device, sd):
    """The device's own rate when it is known to be below 44100, else None."""
    info = sd.query_devices(device) if device is not None else sd.query_devices(kind='input')
    rate = info.get('default_samplerate') or 0
    return rate if 0 < rate < 44100 else None


def _wasapi_rate(device, sd):
    """The mixer's rate of the microphone `device`, whatever host API the index belongs to; None
    when WASAPI has no entry of that name."""
    hosts = list(sd.query_hostapis())
    wasapi = next((i for i, host in enumerate(hosts) if 'WASAPI' in host.get('name', '')), None)
    if wasapi is None:
        return None
    devices = list(sd.query_devices())
    if device is None:
        index = hosts[wasapi].get('default_input_device', -1)
        return devices[index].get('default_samplerate') if index >= 0 else None
    chosen = devices[device]
    if chosen.get('hostapi') == wasapi:
        return chosen.get('default_samplerate')
    # MME cuts a name after 31 characters
    rates = {d.get('default_samplerate') for d in devices
             if d.get('hostapi') == wasapi and d.get('max_input_channels', 0) > 0
             and d['name'].startswith(chosen['name'])}
    return min(rates) if rates else None
