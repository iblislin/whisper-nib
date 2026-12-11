# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the time of one API-mode dictation went (#47): network, server queue, server decode.

The app sends a W3C Trace Context `traceparent` with each request to a self-hosted server (one
trace id per dictation, logged with the dictation so a slow one can be found in the server's
traces) and reads the reply's `Server-Timing` (`queue;dur=…, decode;dur=…`, milliseconds). With
its own monotonic total, from just before the request is built until the reply has arrived, the
network and transfer time is `total - queue - decode`. Only DURATIONS are compared, each
measured by the side that owns it, so no clock calibration is needed. Nothing here touches Qt,
the network or the content of a dictation: a trace id and four durations.

`total` includes the app's own WAV encoding, the upload, any retry the SDK made, the server's
authentication and post-processing (the server reports neither) and the download; it is
therefore an upper bound of the pure network time, which is what the status page labels it as.
"""
import math
import re
import secrets
import threading
from dataclasses import dataclass

TRACE_VERSION = '00'
SAMPLED = '01'      # trace-flags: the sampled bit, "record this trace"

_HEX32 = re.compile(r'^[0-9a-f]{32}$')
_HEX16 = re.compile(r'^[0-9a-f]{16}$')
_HEX2 = re.compile(r'^[0-9a-f]{2}$')
# RFC 9110 `token`: the grammar of a Server-Timing metric and parameter name.
_TOKEN = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
# A duration: digits with an optional fraction and exponent. No sign, no nan / inf spelling.
_DURATION = re.compile(r'^(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$')


def _random_id(nbytes, randbytes):
    """`nbytes` random bytes as lower-case hex, never all zero (an all-zero id is invalid)."""
    while True:
        raw = randbytes(nbytes)
        if len(raw) == nbytes and any(raw):
            return raw.hex()


def make_traceparent(trace_id=None, randbytes=secrets.token_bytes):
    """(traceparent header value, trace id): `00-<trace id>-<span id>-01`.

    A new trace id unless `trace_id` is given (a second span of the same dictation); the span
    id is always new. `randbytes` is the source of randomness (tests)."""
    if trace_id is None:
        trace_id = _random_id(16, randbytes)
    span_id = _random_id(8, randbytes)
    return '-'.join((TRACE_VERSION, trace_id, span_id, SAMPLED)), trace_id


@dataclass(frozen=True)
class Traceparent:
    trace_id: str
    span_id: str
    flags: int


def parse_traceparent(value):
    """The parts of a version-00 `traceparent`, or None for anything that is not one (the spec:
    lower-case hex, exactly four fields, no all-zero id, version ff invalid)."""
    if not isinstance(value, str) or len(value) != 55:
        return None
    parts = value.split('-')
    if len(parts) != 4:
        return None
    version, trace_id, span_id, flags = parts
    if (not _HEX2.match(version) or version == 'ff' or not _HEX32.match(trace_id)
            or not _HEX16.match(span_id) or not _HEX2.match(flags)):
        return None
    if int(trace_id, 16) == 0 or int(span_id, 16) == 0:
        return None
    return Traceparent(trace_id, span_id, int(flags, 16))


def _split_outside_quotes(text, separator):
    """`text` split at `separator`, except inside a double-quoted string (a backslash escapes
    the next character there)."""
    parts, current, quoted, escaped = [], [], False, False
    for char in text:
        if quoted and escaped:
            escaped = False
        elif quoted and char == '\\':
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif char == separator and not quoted:
            parts.append(''.join(current))
            current = []
            continue
        current.append(char)
    parts.append(''.join(current))
    return parts


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def parse_server_timing(value):
    """{metric name (lower case): seconds, or None when it has no usable `dur`} from a
    `Server-Timing` header value. `dur` is milliseconds in the header. The first of a repeated
    metric wins; a part that is not a metric is skipped; not a string: {}."""
    if not isinstance(value, str):
        return {}
    metrics = {}
    for metric in _split_outside_quotes(value, ','):
        params = _split_outside_quotes(metric, ';')
        name = params[0].strip()
        if not _TOKEN.match(name):
            continue
        name = name.lower()
        if name in metrics:
            continue
        seconds = None
        for param in params[1:]:
            key, equals, raw = param.partition('=')
            if equals and key.strip().lower() == 'dur':
                text = _unquote(raw)
                if _DURATION.match(text):
                    milliseconds = float(text)
                    if math.isfinite(milliseconds):
                        seconds = milliseconds / 1000.0
                break
        metrics[name] = seconds
    return metrics


def _usable(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value) and value >= 0)


@dataclass(frozen=True)
class ApiTiming:
    """One API-mode dictation's durations, in seconds. `queue_s`, `decode_s` and `network_s`
    are None when the server did not report them (an older or foreign server)."""
    trace_id: str | None
    total_s: float
    queue_s: float | None
    decode_s: float | None
    network_s: float | None

    def as_dict(self):
        """Plain data for decode.jsonl and the status page: a trace id and durations."""
        return {'trace_id': self.trace_id, 'total_s': _round(self.total_s),
                'queue_s': _round(self.queue_s), 'decode_s': _round(self.decode_s),
                'network_s': _round(self.network_s)}


def _round(seconds):
    return None if seconds is None else round(seconds, 4)


def split(total_s, server_timing, trace_id=None):
    """The ApiTiming of a request that took `total_s` on the app's own monotonic clock, given
    the reply's parsed Server-Timing; None when `total_s` is not a usable duration.

    The network time is told only when the server reported BOTH queue and decode: with one
    missing, the other part would be counted as network. It never goes below zero."""
    if not _usable(total_s):
        return None
    server = server_timing if isinstance(server_timing, dict) else {}
    queue = server.get('queue')
    decode = server.get('decode')
    queue = queue if _usable(queue) else None
    decode = decode if _usable(decode) else None
    network = None if queue is None or decode is None else max(0.0, total_s - queue - decode)
    return ApiTiming(trace_id, float(total_s), queue, decode, network)


# The hand-over from the thread that called the API (transcription.transcribe_api) to the
# recorder that reports the dictation, on the same thread: like decode_log's note, so that no
# signature of the engine functions (pinned by the rewrite specs) changes. transcribe() clears
# it before the engine call; the recorder takes it after.
_NOTE = threading.local()


def note(timing):
    """Called by transcribe_api once the reply has arrived."""
    _NOTE.timing = timing


def take():
    """The ApiTiming last noted on this thread (None if none), and forget it."""
    timing = getattr(_NOTE, 'timing', None)
    _NOTE.timing = None
    return timing
