# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's OpenTelemetry (#44, server/DESIGN.md § Observability): traces, metrics and logs,
configured only through the standard OTEL_* environment, off unless asked for.

    OTEL_TRACES_EXPORTER=otlp   OTEL_METRICS_EXPORTER=otlp   OTEL_LOGS_EXPORTER=otlp
    OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318        (and the other OTEL_EXPORTER_OTLP_*)

OFF BY DEFAULT, ZERO COST. A signal is on only when its OTEL_*_EXPORTER names `otlp` (or
`console`, for a look at what would be sent). The standard's own default for an unset exporter
is `otlp`; here it is `none`, so an operator who sets nothing sends nothing, anywhere.
With nothing configured `configure()` returns NOOP and the opentelemetry packages are never
imported: the gateway's start-up and requests are what they were, and a test proves it in a
fresh interpreter.

TRACES. An incoming W3C `traceparent` (the app sends one per dictation) is the parent of the
request's server span, so one trace runs from the app through the gateway's queue and decode
to the backend: the gateway sends its own `traceparent` (the decode span's) to the backend,
which joins the same trace if it traces too. Child spans: queue, decode, post_process. Without
a `traceparent`, or with a malformed one, the request starts a trace of its own. The sampler is
the standard OTEL_TRACES_SAMPLER (default: follow the parent's sampled flag).

METRICS carry NO per-user or per-key label (cardinality and privacy): per-user usage lives in
the accounting tables and the admin page (#46). Their only attributes are `outcome` (the
accounting's classes) and the HTTP status.

LOGS. The `whispernib` loggers' records go through the OTel logs pipeline, each carrying the
trace id and span id of the request it was written in.

PRIVACY. Only numbers, a fixed set of attribute names (ATTRIBUTE_KEYS) and plain labels
(accounting.clean_label) are ever attached to a span, metric or log record: never audio, a
transcript, a prompt, a hotword, a post-processing rule, a file name, a key or a header. The
allow-list is enforced where attributes are set (a name outside it raises), and
tests/test_gateway_telemetry.py runs a request full of sentinel text and scans everything the
real OTLP exporters put on the wire.

TRANSPORT. The exporters are OTLP over HTTP (protobuf). A plaintext `http://` endpoint is
refused unless it is on this host (localhost, 127.0.0.0/8, ::1) or the operator says
OTEL_EXPORTER_OTLP_INSECURE=true (a private network between containers); `https://` is always
fine. gRPC is not built into the image (no grpcio): the Collector accepts HTTP.
"""
import contextlib
import ipaddress
import logging
import os
import threading
import time
from urllib.parse import urlsplit

from gateway import accounting

SERVICE_NAME = 'whispernib-gateway'
DEFAULT_ENDPOINT = 'http://localhost:4318'
SIGNALS = ('traces', 'metrics', 'logs')
LOG_NAMESPACE = 'whispernib'
LOG_ATTRIBUTE_PREFIX = 'whispernib_'     # `extra=` names the handler turns into attributes
OUTCOME_CLASSES = accounting.OUTCOMES

# Every attribute name a span carries, and the only ones a log record may: a name outside this
# set raises where it is set, so nothing else can leave the process by accident.
ATTRIBUTE_KEYS = frozenset({
    'http.request.method', 'url.path', 'http.response.status_code',
    'whispernib.outcome', 'whispernib.request.bytes', 'whispernib.audio.seconds',
    'whispernib.model', 'whispernib.backend', 'whispernib.device', 'whispernib.tokens',
    'whispernib.queue.wait_seconds', 'whispernib.decode.seconds',
    'whispernib.status', 'whispernib.bytes', 'whispernib.seconds', 'whispernib.post_processing',
})
METRIC_ATTRIBUTE_KEYS = frozenset({'outcome', 'http.response.status_code'})
_SECONDS_BUCKETS = [0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300]
_RTF_BUCKETS = [0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5]


class TelemetryConfigError(Exception):
    """The OTEL_* environment asks for something this gateway refuses (plaintext export to
    another host, gRPC, an unknown protocol). The gateway does not start: sending telemetry
    somewhere the operator did not mean is worse than not starting."""


# ---- configuration (pure: no opentelemetry import) --------------------------------------------

def _exporters(environ, signal):
    """The exporters OTEL_<SIGNAL>_EXPORTER names, as a set of 'otlp' / 'console'. Unset or
    'none' is the empty set (off by default)."""
    raw = environ.get('OTEL_%s_EXPORTER' % signal.upper(), '')
    names = {part.strip().lower() for part in raw.split(',') if part.strip()}
    unknown = names - {'otlp', 'console', 'none'}
    if unknown:
        raise TelemetryConfigError('OTEL_%s_EXPORTER: %s is not supported (otlp, console, none)'
                                   % (signal.upper(), ', '.join(sorted(unknown))))
    return names - {'none'}


def disabled(environ):
    return str(environ.get('OTEL_SDK_DISABLED', '')).strip().lower() == 'true'


def configured(environ):
    """True when the environment turns at least one signal on."""
    return not disabled(environ) and any(_exporters(environ, s) for s in SIGNALS)


def _is_local(host):
    if host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host.strip('[]')).is_loopback
    except ValueError:
        return False


def effective_endpoint(environ, signal):
    """The endpoint the OTLP exporter of `signal` will use: its own OTEL_EXPORTER_OTLP_<SIGNAL>
    _ENDPOINT, else OTEL_EXPORTER_OTLP_ENDPOINT, else the standard default."""
    return (environ.get('OTEL_EXPORTER_OTLP_%s_ENDPOINT' % signal.upper())
            or environ.get('OTEL_EXPORTER_OTLP_ENDPOINT') or DEFAULT_ENDPOINT)


def validate_endpoint(url, insecure=False, name='OTEL_EXPORTER_OTLP_ENDPOINT'):
    """Raise TelemetryConfigError unless `url` is somewhere telemetry may be sent: https
    anywhere; http only to this host, or anywhere with `insecure` (OTEL_EXPORTER_OTLP_INSECURE=
    true); never a URL with credentials in it (it would end up in logs and process listings)."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise TelemetryConfigError('%s is not a URL' % name)
    if parts.scheme not in ('http', 'https') or not host:
        raise TelemetryConfigError('%s must be an http:// or https:// URL' % name)
    if parts.username or parts.password:
        raise TelemetryConfigError('%s must not carry credentials in the URL; use '
                                   'OTEL_EXPORTER_OTLP_HEADERS' % name)
    if parts.scheme == 'http' and not insecure and not _is_local(host):
        raise TelemetryConfigError(
            '%s is plaintext http:// to another host; use https://, or set '
            'OTEL_EXPORTER_OTLP_INSECURE=true if that network is private' % name)


def validate(environ):
    """Check every setting `configure` will use; raise TelemetryConfigError for the first one
    this gateway refuses."""
    insecure = str(environ.get('OTEL_EXPORTER_OTLP_INSECURE', '')).strip().lower() == 'true'
    for signal in SIGNALS:
        if 'otlp' not in _exporters(environ, signal):
            continue
        protocol = (environ.get('OTEL_EXPORTER_OTLP_%s_PROTOCOL' % signal.upper())
                    or environ.get('OTEL_EXPORTER_OTLP_PROTOCOL') or 'http/protobuf')
        if protocol != 'http/protobuf':
            raise TelemetryConfigError(
                'OTEL_EXPORTER_OTLP_PROTOCOL=%s is not available: this gateway exports OTLP over '
                'http/protobuf only (the Collector accepts it)' % protocol)
        validate_endpoint(effective_endpoint(environ, signal), insecure,
                          'OTEL_EXPORTER_OTLP_%s_ENDPOINT' % signal.upper()
                          if environ.get('OTEL_EXPORTER_OTLP_%s_ENDPOINT' % signal.upper())
                          else 'OTEL_EXPORTER_OTLP_ENDPOINT')


# ---- the no-op (what runs when nothing is configured) -----------------------------------------

_NULL = contextlib.nullcontext()


class _NullSpan:
    def end(self):
        pass


_NULL_SPAN = _NullSpan()


class _NullTrace:
    """A request's trace when telemetry is off: every method does nothing."""

    def active(self):
        return _NULL

    def stage(self, name):
        return _NULL

    def begin(self, name):
        return _NULL_SPAN

    def finish(self, *args, **kwargs):
        pass


_NULL_TRACE = _NullTrace()


class _Noop:
    enabled = False

    def start_request(self, headers):
        return _NULL_TRACE

    def bind_queue(self, queue):
        pass

    def shutdown(self):
        pass


NOOP = _Noop()


_ACTIVE = []      # the real Telemetry objects alive; propagation is off while there are none


def propagation_headers():
    """The headers that carry the current trace to a service the gateway calls (`traceparent`,
    and `tracestate` when there is one): {} when telemetry is off or no span is current.
    opentelemetry is imported only when a Telemetry is alive."""
    if not _ACTIVE:
        return {}
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
    carrier = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier


# ---- the real thing ---------------------------------------------------------------------------

class _LogHandler(logging.Handler):
    """Forward the `whispernib` loggers' records to an OTel logger. The body is the message the
    gateway wrote (timing, sizes and status, never content); the attributes are only the
    `whispernib_*` names passed as `extra=` and listed in ATTRIBUTE_KEYS; the exception of a
    record is never attached (its message could say anything)."""

    def __init__(self, logger, severity):
        super().__init__(level=logging.INFO)
        self._logger = logger
        self._severity = severity

    def emit(self, record):
        try:
            from opentelemetry import context as otel_context
            attributes = {}
            for name, value in record.__dict__.items():
                if name.startswith(LOG_ATTRIBUTE_PREFIX):
                    key = LOG_ATTRIBUTE_PREFIX.replace('_', '.') + name[len(LOG_ATTRIBUTE_PREFIX):]
                    if key in ATTRIBUTE_KEYS and isinstance(value, (int, float, str, bool)):
                        attributes[key] = value
            self._logger.emit(
                timestamp=int(record.created * 1e9), observed_timestamp=time.time_ns(),
                context=otel_context.get_current(),
                severity_number=self._severity(record.levelno),
                severity_text=record.levelname, body=record.getMessage(),
                attributes=attributes)
        except Exception:      # noqa: BLE001 - a log line must never fail the request
            self.handleError(record)


class Telemetry:
    """Providers and instruments of one configured gateway."""

    enabled = True

    def __init__(self, tracer_provider, meter_provider, logger_provider, handler):
        self._tracer_provider = tracer_provider
        self._meter_provider = meter_provider
        self._logger_provider = logger_provider
        self._handler = handler
        self._tracer = tracer_provider.get_tracer(SERVICE_NAME) if tracer_provider else None
        self._queue = None
        self._lock = threading.Lock()
        self._closed = False
        self.instruments = None
        if meter_provider is not None:
            self.instruments = _instruments(meter_provider, self)

    # -- requests ---------------------------------------------------------------------------

    def start_request(self, headers):
        """The RequestTrace of one transcription request. `headers` is anything with .get();
        only `traceparent` is read."""
        return RequestTrace(self, headers)

    def bind_queue(self, queue):
        """Let the queue-depth gauges read `queue`."""
        self._queue = queue

    def queue_waiting(self):
        return 0 if self._queue is None else self._queue.waiting

    def queue_running(self):
        return 0 if self._queue is None else self._queue.running

    # -- lifecycle --------------------------------------------------------------------------

    def shutdown(self):
        """Flush and stop every provider; detach the log handler. Safe to call twice."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        if self._handler is not None:
            logging.getLogger(LOG_NAMESPACE).removeHandler(self._handler)
        for provider in (self._tracer_provider, self._meter_provider, self._logger_provider):
            if provider is not None:
                try:
                    provider.shutdown()
                except Exception:      # noqa: BLE001 - an unreachable collector must not hang exit
                    logging.getLogger(LOG_NAMESPACE).warning('telemetry shutdown failed')
        if self in _ACTIVE:
            _ACTIVE.remove(self)


def _instruments(meter_provider, telemetry):
    meter = meter_provider.get_meter(SERVICE_NAME)

    def seconds(name, description):
        return meter.create_histogram(name, unit='s', description=description,
                                      explicit_bucket_boundaries_advisory=_SECONDS_BUCKETS)

    from opentelemetry.metrics import Observation

    def waiting(options):
        yield Observation(telemetry.queue_waiting())

    def running(options):
        yield Observation(telemetry.queue_running())

    meter.create_observable_gauge('whispernib.gateway.queue.depth', callbacks=[waiting],
                                  unit='{request}',
                                  description='Requests waiting for a decode slot')
    meter.create_observable_gauge('whispernib.gateway.decodes.active', callbacks=[running],
                                  unit='{request}', description='Decodes running now')
    return {
        'requests': meter.create_counter('whispernib.gateway.requests', unit='{request}',
                                         description='Transcription requests by outcome'),
        'duration': seconds('whispernib.gateway.request.duration',
                            'Time from receiving a request to its answer'),
        'queue': seconds('whispernib.gateway.queue.wait',
                         'Time a request waited for a decode slot'),
        'decode': seconds('whispernib.gateway.decode.duration',
                          'Time from sending the audio to the backend until the text returned'),
        'audio': meter.create_counter('whispernib.gateway.audio.decoded', unit='s',
                                      description='Seconds of audio decoded'),
        'rtf': meter.create_histogram(
            'whispernib.gateway.decode.rtf', unit='1',
            description='Real-time factor: decode seconds per second of audio',
            explicit_bucket_boundaries_advisory=_RTF_BUCKETS),
    }


class _Span:
    """A started span that can be ended more than once (only the first counts)."""

    def __init__(self, span):
        self._span = span
        self._ended = False

    def end(self):
        if not self._ended:
            self._ended = True
            self._span.end()


class RequestTrace:
    """The trace and the metrics of one request: a server span (the child of the request's
    `traceparent` when it has a valid one), child spans for the stages, and the numbers
    recorded when the request finishes. `finish` is called exactly once."""

    def __init__(self, telemetry, headers):
        self._tel = telemetry
        self._started = time.monotonic()
        self._span = None
        self._context = None
        if telemetry._tracer is not None:
            from opentelemetry import trace
            from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
            # `tracestate` is NOT read: it is free text from the client, and it would travel
            # in the context of every span, every log record and the call to the backend
            # (the privacy audit found exactly that). Only the ids of `traceparent` are used.
            carrier = {'traceparent': headers.get('traceparent')} if headers.get('traceparent') \
                else {}
            parent = TraceContextTextMapPropagator().extract(carrier)
            self._span = telemetry._tracer.start_span('POST /v1/audio/transcriptions',
                                                      context=parent, kind=trace.SpanKind.SERVER)
            self._context = trace.set_span_in_context(self._span, parent)

    @contextlib.contextmanager
    def active(self):
        """Make the request's span the current one (so a log line written inside carries its
        trace id and a call to the backend can pass it on)."""
        if self._span is None:
            yield
            return
        from opentelemetry import trace
        with trace.use_span(self._span, end_on_exit=False):
            yield

    def begin(self, name):
        """A child span `name` that is not made current; the caller ends it (end() may be
        called more than once). For a wait that is not a block of code."""
        if self._span is None:
            return _NULL_SPAN
        return _Span(self._tel._tracer.start_span('whispernib.' + name, context=self._context))

    @contextlib.contextmanager
    def stage(self, name):
        """A child span `name` (queue, decode, post_process), current inside the block."""
        if self._span is None:
            yield
            return
        from opentelemetry import trace
        span = self._tel._tracer.start_span('whispernib.' + name, context=self._context)
        try:
            with trace.use_span(span, end_on_exit=False, record_exception=False,
                                set_status_on_exception=False):
                yield
        finally:
            span.end()

    def finish(self, status, outcome, *, request_bytes=None, audio_s=None, queue_s=None,
               decode_s=None, model=None, backend=None, device=None, tokens=None):
        """Close the span and record the metrics. Every value is a number or a plain label."""
        duration = time.monotonic() - self._started
        if outcome not in OUTCOME_CLASSES:
            outcome = 'invalid'
        if self._span is not None:
            from opentelemetry import trace
            attributes = {'http.request.method': 'POST', 'url.path': '/v1/audio/transcriptions',
                          'http.response.status_code': int(status), 'whispernib.outcome': outcome}
            for key, value in (('whispernib.request.bytes', request_bytes),
                               ('whispernib.audio.seconds', audio_s),
                               ('whispernib.queue.wait_seconds', queue_s),
                               ('whispernib.decode.seconds', decode_s),
                               ('whispernib.tokens', tokens)):
                if value is not None:
                    attributes[key] = value
            for key, value in (('whispernib.model', model), ('whispernib.backend', backend),
                               ('whispernib.device', device)):
                if value:
                    attributes[key] = accounting.clean_label(value)
            for key, value in attributes.items():
                if key not in ATTRIBUTE_KEYS:
                    raise ValueError('span attribute %s is not on the allow-list' % key)
                self._span.set_attribute(key, value)
            if status >= 500:
                self._span.set_status(trace.Status(trace.StatusCode.ERROR))
            self._span.end()
        instruments = self._tel.instruments
        if instruments is not None:
            labels = {'outcome': outcome, 'http.response.status_code': int(status)}
            instruments['requests'].add(1, labels)
            instruments['duration'].record(duration, {'outcome': outcome})
            if queue_s is not None:
                instruments['queue'].record(queue_s, {'outcome': outcome})
            if decode_s is not None:
                instruments['decode'].record(decode_s, {'outcome': outcome})
                if audio_s:
                    instruments['rtf'].record(decode_s / audio_s, {'outcome': outcome})
            if audio_s and outcome == 'ok':
                instruments['audio'].add(audio_s)


def _severity(levelno):
    from opentelemetry._logs import SeverityNumber
    if levelno >= logging.CRITICAL:
        return SeverityNumber.FATAL
    if levelno >= logging.ERROR:
        return SeverityNumber.ERROR
    if levelno >= logging.WARNING:
        return SeverityNumber.WARN
    if levelno >= logging.INFO:
        return SeverityNumber.INFO
    return SeverityNumber.DEBUG


def configure(environ=None, *, version='', span_exporter=None, metric_reader=None,
              log_exporter=None):
    """NOOP when nothing is configured, else the Telemetry the OTEL_* environment describes.

    `span_exporter`, `metric_reader` and `log_exporter` are for tests: an in-memory exporter
    turns its signal on whatever the environment says (and is flushed at once). Raises
    TelemetryConfigError for an endpoint or protocol this gateway refuses."""
    environ = os.environ if environ is None else environ
    injected = span_exporter or metric_reader or log_exporter
    if disabled(environ) or not (injected or configured(environ)):
        return NOOP
    validate(environ)

    from opentelemetry.sdk.resources import Resource

    attributes = {'service.name': SERVICE_NAME}
    if version:
        attributes['service.version'] = version
    resource = Resource.create(attributes)
    tracer_provider = meter_provider = logger_provider = handler = None

    exporters = {signal: _exporters(environ, signal) for signal in SIGNALS}

    if span_exporter or exporters['traces']:
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import (BatchSpanProcessor, ConsoleSpanExporter,
                                                    SimpleSpanProcessor)
        tracer_provider = TracerProvider(resource=resource)
        if span_exporter:
            tracer_provider.add_span_processor(SimpleSpanProcessor(span_exporter))
        if 'otlp' in exporters['traces']:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        if 'console' in exporters['traces']:
            tracer_provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))

    if metric_reader or exporters['metrics']:
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import (ConsoleMetricExporter,
                                                      PeriodicExportingMetricReader)
        readers = [metric_reader] if metric_reader else []
        if 'otlp' in exporters['metrics']:
            from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
            readers.append(PeriodicExportingMetricReader(OTLPMetricExporter()))
        if 'console' in exporters['metrics']:
            readers.append(PeriodicExportingMetricReader(ConsoleMetricExporter()))
        meter_provider = MeterProvider(resource=resource, metric_readers=readers)

    if log_exporter or exporters['logs']:
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import (BatchLogRecordProcessor,
                                                   ConsoleLogRecordExporter,
                                                   SimpleLogRecordProcessor)
        logger_provider = LoggerProvider(resource=resource)
        if log_exporter:
            logger_provider.add_log_record_processor(SimpleLogRecordProcessor(log_exporter))
        if 'otlp' in exporters['logs']:
            from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
            logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
        if 'console' in exporters['logs']:
            logger_provider.add_log_record_processor(
                BatchLogRecordProcessor(ConsoleLogRecordExporter()))
        handler = _LogHandler(logger_provider.get_logger(SERVICE_NAME), _severity)
        logging.getLogger(LOG_NAMESPACE).addHandler(handler)
        if logging.getLogger(LOG_NAMESPACE).getEffectiveLevel() > logging.INFO:
            logging.getLogger(LOG_NAMESPACE).setLevel(logging.INFO)

    telemetry = Telemetry(tracer_provider, meter_provider, logger_provider, handler)
    _ACTIVE.append(telemetry)
    return telemetry
