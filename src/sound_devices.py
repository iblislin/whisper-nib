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
