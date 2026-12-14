# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The gateway's OpenTelemetry (server/gateway/telemetry.py, #44): traces joined to the app's
`traceparent`, metrics without per-user labels, logs correlated with trace ids, the endpoint
rules, "off and free unless configured", and the privacy audit: a request full of sentinel text
goes through the real OTLP exporters to a local receiver, and nothing of it, no key, appears in
anything sent.

The gateway's dependencies live in server/requirements-dev.txt, not in the app's venv; without
them (or without the opentelemetry packages in it) every class here skips. CI's gateway-unit
job sets REQUIRE_GATEWAY_DEPS=1.

Run: REQUIRE_GATEWAY_DEPS=1 ~/venv/whisper-nib-gateway/bin/python -m unittest tests.test_gateway_telemetry -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import http.server
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(REPO, 'server'), os.path.join(REPO, 'src'), REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MISSING = None
try:
    import fastapi  # noqa: F401
    import httpx
    from fastapi.testclient import TestClient

    from gateway import app as gateway_app
    from gateway import backends, config, keys, telemetry
    from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
except ImportError as _missing:
    if os.environ.get('REQUIRE_GATEWAY_DEPS') == '1':
        raise
    MISSING = ('gateway dependencies missing (%s); install server/requirements-dev.txt, see the '
               'module docstring' % _missing.name)

TRACE_ID = '0af7651916cd43dd8448eb211c80319c'
PARENT_ID = 'b7ad6b7169203331'
TRACEPARENT = '00-%s-%s-01' % (TRACE_ID, PARENT_ID)
OWNER = ('github', 'subject-1')
KEY_FILE_KEY = 'test-gateway-key-0123456789'
SENTINELS = ('ZZ-SENTINEL', 'ZZ-SENTINEL-2', 'ZZ-SENTINEL-3', 'ZZ-SENTINEL-4', 'ZZ-SENTINEL-6',
             'ZZ-SENTINEL-7')


def tiny_wav(seconds=0.2):
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\0\0' * int(16000 * seconds))
    return buf.getvalue()


def bearer(key):
    return {'Authorization': 'Bearer ' + key}


@unittest.skipIf(MISSING, MISSING)
class TelemetryCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)
        self.db = os.path.join(self.tmp, 'keys.db')
        self.store = keys.KeyStore(self.db)
        self.key = self.store.issue(OWNER, 'laptop')
        self.other_key = self.store.issue(('github', 'subject-2'), 'phone')
        self.spans = InMemorySpanExporter()
        self.metrics = InMemoryMetricReader()
        self.logs = InMemoryLogRecordExporter()

    def settings(self, **overrides):
        values = {'backend': 'fake', 'key_db': self.db,
                  'key_file': os.path.join(self.tmp, 'absent')}
        values.update(overrides)
        return config.Settings(_env_file=None, **values)

    def telemetry(self, **kw):
        kw.setdefault('span_exporter', self.spans)
        kw.setdefault('metric_reader', self.metrics)
        kw.setdefault('log_exporter', self.logs)
        tel = telemetry.configure({}, version='0.3.0', **kw)
        self.addCleanup(tel.shutdown)
        return tel

    def client(self, backend=None, tel=None, **settings):
        app = gateway_app.create_app(self.settings(**settings), backend or backends.FakeBackend(),
                                     telemetry_obj=tel or self.telemetry())
        client = TestClient(app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        return client

    def post(self, client, key=None, headers=None, data=None, audio=None, filename='a.wav',
             pp=None):
        files = {'file': (filename, tiny_wav() if audio is None else audio, 'audio/wav')}
        if pp is not None:
            files['post_processing'] = (None, json.dumps(pp), 'application/json')
        merged = bearer(key or self.key)
        merged.update(headers or {})
        return client.post('/v1/audio/transcriptions', data=data or {}, files=files,
                           headers=merged)

    def finished_spans(self):
        return {s.name: s for s in self.spans.get_finished_spans()}

    def metric_points(self):
        data = self.metrics.get_metrics_data()
        out = {}
        for resource in (data.resource_metrics if data else []):
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    out[metric.name] = list(metric.data.data_points)
        return out


# ---- configuration -----------------------------------------------------------------------------

class ConfigTest(unittest.TestCase):
    """The OTEL_* environment, with no SDK involved."""

    @unittest.skipIf(MISSING, MISSING)
    def test_off_unless_an_exporter_is_named(self):
        for env in ({}, {'OTEL_TRACES_EXPORTER': 'none'},
                    {'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://localhost:4318'},
                    {'OTEL_TRACES_EXPORTER': 'otlp', 'OTEL_SDK_DISABLED': 'true'}):
            self.assertFalse(telemetry.configured(env), env)
            self.assertIs(telemetry.configure(env), telemetry.NOOP, env)

    @unittest.skipIf(MISSING, MISSING)
    def test_each_signal_is_switched_on_by_its_own_variable(self):
        for name in ('OTEL_TRACES_EXPORTER', 'OTEL_METRICS_EXPORTER', 'OTEL_LOGS_EXPORTER'):
            self.assertTrue(telemetry.configured({name: 'otlp'}), name)
            self.assertTrue(telemetry.configured({name: 'console'}), name)
        self.assertTrue(telemetry.configured({'OTEL_TRACES_EXPORTER': 'otlp,console'}))

    @unittest.skipIf(MISSING, MISSING)
    def test_an_exporter_this_gateway_does_not_have_is_refused(self):
        with self.assertRaises(telemetry.TelemetryConfigError):
            telemetry.configured({'OTEL_TRACES_EXPORTER': 'jaeger'})

    @unittest.skipIf(MISSING, MISSING)
    def test_the_endpoint_rules(self):
        ok = ('https://collector.example/v1/traces', 'https://10.1.2.3:4318',
              'http://localhost:4318', 'http://127.0.0.1:4318', 'http://127.9.9.9:4318',
              'http://[::1]:4318', 'http://LOCALHOST:4318')
        for url in ok:
            telemetry.validate_endpoint(url)
        refused = ('http://collector:4318', 'http://10.1.2.3:4318', 'http://example.com',
                   'ftp://localhost', 'localhost:4318', '', 'http://', 'grpc://localhost:4317',
                   'https://user:pw@collector', 'http://user@localhost:4318')
        for url in refused:
            with self.assertRaises(telemetry.TelemetryConfigError, msg=url):
                telemetry.validate_endpoint(url)

    @unittest.skipIf(MISSING, MISSING)
    def test_plaintext_to_another_host_needs_the_explicit_word(self):
        env = {'OTEL_TRACES_EXPORTER': 'otlp', 'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://collector:4318'}
        with self.assertRaises(telemetry.TelemetryConfigError):
            telemetry.validate(env)
        telemetry.validate(dict(env, OTEL_EXPORTER_OTLP_INSECURE='true'))
        with self.assertRaises(telemetry.TelemetryConfigError):
            telemetry.validate(dict(env, OTEL_EXPORTER_OTLP_INSECURE='yes'))   # only "true"

    @unittest.skipIf(MISSING, MISSING)
    def test_every_signal_that_exports_is_checked_against_its_own_endpoint(self):
        env = {'OTEL_METRICS_EXPORTER': 'otlp',
               'OTEL_EXPORTER_OTLP_METRICS_ENDPOINT': 'http://elsewhere:4318/v1/metrics'}
        with self.assertRaises(telemetry.TelemetryConfigError) as caught:
            telemetry.validate(env)
        self.assertIn('OTEL_EXPORTER_OTLP_METRICS_ENDPOINT', str(caught.exception))
        # a signal that is off is not checked
        telemetry.validate({'OTEL_TRACES_EXPORTER': 'otlp',
                            'OTEL_EXPORTER_OTLP_METRICS_ENDPOINT': 'http://elsewhere:4318'})

    @unittest.skipIf(MISSING, MISSING)
    def test_the_default_endpoint_is_this_host(self):
        telemetry.validate({'OTEL_TRACES_EXPORTER': 'otlp'})

    @unittest.skipIf(MISSING, MISSING)
    def test_only_http_protobuf(self):
        base = {'OTEL_TRACES_EXPORTER': 'otlp'}
        telemetry.validate(dict(base, OTEL_EXPORTER_OTLP_PROTOCOL='http/protobuf'))
        for protocol in ('grpc', 'http/json', 'carrier-pigeon'):
            with self.assertRaises(telemetry.TelemetryConfigError, msg=protocol):
                telemetry.validate(dict(base, OTEL_EXPORTER_OTLP_PROTOCOL=protocol))
        with self.assertRaises(telemetry.TelemetryConfigError):
            telemetry.validate(dict(base, OTEL_EXPORTER_OTLP_TRACES_PROTOCOL='grpc'))

    @unittest.skipIf(MISSING, MISSING)
    def test_the_gateway_refuses_to_start_on_a_refused_endpoint(self):
        env = {'OTEL_TRACES_EXPORTER': 'otlp', 'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://collector:4318'}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = os.path.join(tmp.name, 'keys.db')
        keys.KeyStore(db)
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            with self.assertRaises(telemetry.TelemetryConfigError):
                gateway_app.create_app(config.Settings(_env_file=None, backend='fake', key_db=db),
                                       backends.FakeBackend())
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


@unittest.skipIf(MISSING, MISSING)
class OffAndFreeTest(unittest.TestCase):
    """Nothing configured: the opentelemetry packages are not even imported."""

    def test_a_gateway_with_nothing_configured_imports_no_opentelemetry(self):
        code = (
            "import os, sys, tempfile\n"
            "for k in [k for k in os.environ if k.startswith('OTEL_')]: del os.environ[k]\n"
            "from gateway import app, backends, config\n"
            "from fastapi.testclient import TestClient\n"
            "d = tempfile.mkdtemp()\n"
            "s = config.Settings(_env_file=None, backend='fake', key_file=d + '/k',\n"
            "                    allow_no_auth='1')\n"
            "a = app.create_app(s, backends.FakeBackend())\n"
            "import io, wave\n"
            "b = io.BytesIO(); w = wave.open(b, 'wb'); w.setnchannels(1); w.setsampwidth(2)\n"
            "w.setframerate(16000); w.writeframes(b'\\0\\0' * 3200); w.close()\n"
            "with TestClient(a) as c:\n"
            "    r = c.post('/v1/audio/transcriptions', files={'file': ('a.wav', b.getvalue())},\n"
            "               headers={'traceparent': '00-%s-%s-01' % ('a' * 32, 'b' * 16)})\n"
            "    assert r.status_code == 200, r.status_code\n"
            "# FastAPI itself imports the opentelemetry API (a no-op without a provider); the\n"
            "# SDK, the exporters and the protocol are what this gateway adds, and must not load\n"
            "loaded = sorted(m for m in sys.modules if m.startswith(\n"
            "    ('opentelemetry.sdk', 'opentelemetry.exporter', 'opentelemetry.proto', 'google')))\n"
            "print('LOADED', loaded)\n"
            "assert not loaded, loaded\n"
        )
        env = {k: v for k, v in os.environ.items() if not k.startswith('OTEL_')}
        env['PYTHONPATH'] = os.pathsep.join([os.path.join(REPO, 'server'),
                                             os.path.join(REPO, 'src')])
        run = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('LOADED []', run.stdout)

    def test_the_noop_does_nothing_and_sends_no_header(self):
        noop = telemetry.configure({})
        trace = noop.start_request({'traceparent': TRACEPARENT})
        with trace.active(), trace.stage('decode'):
            self.assertEqual(telemetry.propagation_headers(), {})
        trace.begin('queue').end()
        trace.finish(200, 'ok')
        noop.bind_queue(object())
        noop.shutdown()


# ---- traces ------------------------------------------------------------------------------------

class TraceTest(TelemetryCase):
    def test_the_requests_span_joins_the_apps_trace(self):
        client = self.client()
        reply = self.post(client, headers={'traceparent': TRACEPARENT})
        self.assertEqual(reply.status_code, 200)
        spans = self.finished_spans()
        server = spans['POST /v1/audio/transcriptions']
        self.assertEqual(format(server.context.trace_id, '032x'), TRACE_ID)
        self.assertEqual(format(server.parent.span_id, '016x'), PARENT_ID)

    def test_the_stages_are_children_of_the_request_span(self):
        client = self.client()
        self.post(client, headers={'traceparent': TRACEPARENT}, pp={'fullwidth_comma': True})
        spans = self.finished_spans()
        self.assertEqual(sorted(spans), ['POST /v1/audio/transcriptions', 'whispernib.decode',
                                         'whispernib.post_process', 'whispernib.queue'])
        server = spans['POST /v1/audio/transcriptions']
        for name in ('whispernib.queue', 'whispernib.decode', 'whispernib.post_process'):
            child = spans[name]
            self.assertEqual(child.context.trace_id, server.context.trace_id, name)
            self.assertEqual(child.parent.span_id, server.context.span_id, name)

    def test_the_queue_span_ends_before_the_decode_starts(self):
        client = self.client()
        self.post(client)
        spans = self.finished_spans()
        self.assertLessEqual(spans['whispernib.queue'].end_time, spans['whispernib.decode'].start_time)

    def test_without_a_traceparent_the_request_starts_its_own_trace(self):
        client = self.client()
        self.post(client)
        self.post(client)
        server = [s for s in self.spans.get_finished_spans()
                  if s.name == 'POST /v1/audio/transcriptions']
        self.assertEqual(len(server), 2)
        self.assertIsNone(server[0].parent)
        self.assertNotEqual(server[0].context.trace_id, server[1].context.trace_id)
        self.assertTrue(server[0].context.trace_id)

    def test_a_malformed_traceparent_never_fails_the_request(self):
        client = self.client()
        for value in ('garbage', '', '00-' + '0' * 32 + '-' + PARENT_ID + '-01',
                      TRACEPARENT.upper(), TRACEPARENT + '-extra'):
            reply = self.post(client, headers={'traceparent': value})
            self.assertEqual(reply.status_code, 200, value)
        for span in self.spans.get_finished_spans():
            if span.name == 'POST /v1/audio/transcriptions':
                self.assertNotEqual(format(span.context.trace_id, '032x'), '0' * 32)

    def test_an_unsampled_parent_is_not_recorded(self):
        client = self.client()
        reply = self.post(client, headers={'traceparent': '00-%s-%s-00' % (TRACE_ID, PARENT_ID)})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(self.spans.get_finished_spans(), ())

    def test_the_backend_is_called_inside_the_decode_span_and_gets_its_traceparent(self):
        seen = []

        def handler(request):
            seen.append(dict(request.headers))
            if request.url.path == '/v1/models':
                return httpx.Response(200, json={'object': 'list', 'data': [{'id': 'm'}]})
            return httpx.Response(200, json={'text': 'hello'})

        backend = backends.SpeachesBackend('http://speaches.invalid', default_model='m',
                                           transport=httpx.MockTransport(handler))
        client = self.client(backend)
        self.post(client, headers={'traceparent': TRACEPARENT})
        sent = [h for h in seen if 'traceparent' in h]
        self.assertEqual(len(sent), 1)
        version, trace_id, span_id, flags = sent[0]['traceparent'].split('-')
        decode = self.finished_spans()['whispernib.decode']
        self.assertEqual(trace_id, TRACE_ID)
        self.assertEqual(span_id, format(decode.context.span_id, '016x'))
        self.assertEqual(flags, '01')

    def test_with_telemetry_off_the_backend_gets_no_traceparent(self):
        seen = []

        def handler(request):
            seen.append(dict(request.headers))
            return httpx.Response(200, json={'text': 'hello'})

        backend = backends.SpeachesBackend('http://speaches.invalid', default_model='m',
                                           transport=httpx.MockTransport(handler))
        app = gateway_app.create_app(self.settings(), backend, telemetry_obj=telemetry.NOOP)
        with TestClient(app) as client:
            self.post(client, headers={'traceparent': TRACEPARENT})
        self.assertTrue(seen)
        self.assertTrue(all('traceparent' not in h for h in seen))

    def test_span_attributes_are_numbers_and_labels_from_the_allow_list(self):
        client = self.client(backend_device='cuda', default_model='fake-whisper')
        self.post(client, data={'model': 'fake-whisper'}, audio=tiny_wav(2.0))
        server = self.finished_spans()['POST /v1/audio/transcriptions']
        attributes = dict(server.attributes)
        self.assertLessEqual(set(attributes), telemetry.ATTRIBUTE_KEYS)
        self.assertEqual(attributes['http.response.status_code'], 200)
        self.assertEqual(attributes['whispernib.outcome'], 'ok')
        self.assertEqual(attributes['whispernib.model'], 'fake-whisper')
        self.assertEqual(attributes['whispernib.device'], 'cuda')
        self.assertEqual(attributes['whispernib.backend'], 'fake')
        self.assertAlmostEqual(attributes['whispernib.audio.seconds'], 2.0, places=2)
        self.assertGreater(attributes['whispernib.request.bytes'], 0)
        for value in attributes.values():
            self.assertIsInstance(value, (int, float, str))

    def test_a_name_outside_the_allow_list_cannot_be_attached(self):
        tel = self.telemetry()
        tel.start_request({}).finish(200, 'ok', model='fake')       # control: the real list is fine
        with mock.patch.object(telemetry, 'ATTRIBUTE_KEYS',
                               frozenset(telemetry.ATTRIBUTE_KEYS - {'whispernib.outcome'})):
            with self.assertRaises(ValueError):
                tel.start_request({}).finish(200, 'ok')

    def test_a_model_label_that_is_not_plain_is_stored_as_other(self):
        tel = self.telemetry()
        tel.start_request({}).finish(200, 'ok', model='ZZ-SENTINEL has spaces')
        self.assertEqual(self.spans.get_finished_spans()[-1].attributes['whispernib.model'],
                         'other')

    def test_a_failed_request_is_an_error_span_only_for_5xx(self):
        class Down(backends.FakeBackend):
            async def transcribe(self, audio, filename, fields):
                raise backends.BackendError('unavailable')
        client = self.client(Down())
        self.assertEqual(self.post(client).status_code, 503)
        self.assertEqual(self.post(client, data={'vad_filter': 'maybe'}).status_code, 422)
        servers = [s for s in self.spans.get_finished_spans()
                   if s.name == 'POST /v1/audio/transcriptions']
        by_status = {s.attributes['http.response.status_code']: s for s in servers}
        self.assertEqual(by_status[503].status.status_code.name, 'ERROR')
        self.assertEqual(by_status[422].status.status_code.name, 'UNSET')

    def test_a_refused_queue_ends_its_wait_span(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=0)
        holder = threading.Thread(target=lambda: self.post(client), daemon=True)
        holder.start()
        self.assertTrue(started.wait(5))
        self.assertEqual(self.post(client).status_code, 503)
        gate.set()
        holder.join(5)
        names = [s.name for s in self.spans.get_finished_spans()]
        self.assertEqual(names.count('whispernib.queue'), 2)      # both ended, none left open
        self.assertEqual(names.count('whispernib.decode'), 1)

    def test_the_resource_names_the_service_and_its_version(self):
        self.post(self.client())
        resource = self.spans.get_finished_spans()[0].resource.attributes
        self.assertEqual(resource['service.name'], 'whispernib-gateway')
        self.assertEqual(resource['service.version'], '0.3.0')


# ---- metrics -----------------------------------------------------------------------------------

class MetricTest(TelemetryCase):
    def test_the_instruments_record_a_request(self):
        client = self.client()
        self.post(client, audio=tiny_wav(2.0))
        points = self.metric_points()
        self.assertEqual(points['whispernib.gateway.requests'][0].value, 1)
        for name in ('whispernib.gateway.request.duration', 'whispernib.gateway.queue.wait',
                     'whispernib.gateway.decode.duration', 'whispernib.gateway.decode.rtf'):
            self.assertEqual(points[name][0].count, 1, name)
        self.assertAlmostEqual(points['whispernib.gateway.audio.decoded'][0].value, 2.0, places=2)
        self.assertEqual(points['whispernib.gateway.queue.depth'][0].value, 0)
        self.assertEqual(points['whispernib.gateway.decodes.active'][0].value, 0)

    def test_requests_are_counted_by_outcome_and_status(self):
        client = self.client(rate_limit_per_minute=2)
        self.post(client)
        self.post(client)
        self.post(client)                                       # 429
        self.post(client, key='wn_' + 'B' * 43)                 # 401
        counts = {(p.attributes['outcome'], p.attributes['http.response.status_code']): p.value
                  for p in self.metric_points()['whispernib.gateway.requests']}
        self.assertEqual(counts, {('ok', 200): 2, ('limited', 429): 1, ('refused', 401): 1})

    def test_the_decode_histogram_uses_second_scale_buckets(self):
        self.post(self.client())
        point = self.metric_points()['whispernib.gateway.decode.duration'][0]
        self.assertIn(1, point.explicit_bounds)
        self.assertIn(300, point.explicit_bounds)

    def test_queue_depth_is_read_from_the_queue(self):
        gate, started = threading.Event(), threading.Event()
        backend = backends.FakeBackend(gate=gate, started=started)
        client = self.client(backend, queue_max=2)
        parked = threading.Event()
        client.app.state.decode_queue.on_wait = parked.set
        first = threading.Thread(target=lambda: self.post(client), daemon=True)
        second = threading.Thread(target=lambda: self.post(client), daemon=True)
        first.start()
        self.assertTrue(started.wait(5))
        second.start()
        self.assertTrue(parked.wait(5))
        points = self.metric_points()
        self.assertEqual(points['whispernib.gateway.queue.depth'][0].value, 1)
        self.assertEqual(points['whispernib.gateway.decodes.active'][0].value, 1)
        gate.set()
        first.join(5)
        second.join(5)

    def test_metrics_carry_no_key_or_user_label(self):
        client = self.client(default_model='fake-whisper')
        self.post(client, key=self.key)
        self.post(client, key=self.other_key)
        points = self.metric_points()
        self.assertTrue(points)                      # control: there is something to inspect
        seen = set()
        for name, found in points.items():
            for point in found:
                seen |= set(point.attributes)
                for value in point.attributes.values():
                    for secret in (self.key, self.other_key, self.key[3:11], 'subject-1', 'laptop'):
                        self.assertNotIn(secret, str(value), name)
        self.assertLessEqual(seen, telemetry.METRIC_ATTRIBUTE_KEYS)
        self.assertIn('outcome', seen)               # control: the label set is what we claim


# ---- logs --------------------------------------------------------------------------------------

class LogTest(TelemetryCase):
    def records(self):
        return [r.log_record for r in self.logs.get_finished_logs()]

    def test_a_log_line_carries_the_trace_and_span_of_its_request(self):
        client = self.client()
        self.post(client, headers={'traceparent': TRACEPARENT})
        lines = [r for r in self.records() if str(r.body).startswith('transcribe status=')]
        self.assertEqual(len(lines), 1)
        self.assertEqual(format(lines[0].trace_id, '032x'), TRACE_ID)
        server = self.finished_spans()['POST /v1/audio/transcriptions']
        self.assertEqual(lines[0].span_id, server.context.span_id)

    def test_the_line_is_structured(self):
        client = self.client()
        self.post(client, audio=tiny_wav(1.0))
        line = [r for r in self.records() if str(r.body).startswith('transcribe')][0]
        attributes = dict(line.attributes)
        self.assertEqual(attributes['whispernib.status'], 200)
        self.assertGreater(attributes['whispernib.bytes'], 0)
        self.assertIsInstance(attributes['whispernib.seconds'], float)
        self.assertLessEqual(set(attributes), telemetry.ATTRIBUTE_KEYS)
        self.assertEqual(line.severity_text, 'INFO')

    def test_records_outside_the_whispernib_loggers_are_not_exported(self):
        self.client()
        logging.getLogger('httpx').warning('ZZ-SENTINEL-7 from another library')
        logging.getLogger('whispernib.gateway').warning('a warning of ours')
        bodies = [str(r.body) for r in self.records()]
        self.assertIn('a warning of ours', bodies)
        self.assertFalse([b for b in bodies if 'another library' in b])

    def test_an_exception_is_never_attached(self):
        self.client()
        try:
            raise RuntimeError('ZZ-SENTINEL-7 inside an exception message')
        except RuntimeError:
            logging.getLogger('whispernib.gateway').error('failed', exc_info=True)
        failed = [r for r in self.logs.get_finished_logs() if str(r.log_record.body) == 'failed']
        self.assertEqual(len(failed), 1)
        self.assertNotIn('ZZ-SENTINEL-7', failed[0].to_json())
        self.assertFalse([k for k in failed[0].log_record.attributes
                          if k.startswith('exception')])

    def test_shutdown_detaches_the_handler(self):
        before = len(logging.getLogger('whispernib').handlers)
        tel = self.telemetry()
        self.assertEqual(len(logging.getLogger('whispernib').handlers), before + 1)
        tel.shutdown()
        tel.shutdown()                                   # twice is fine
        self.assertEqual(len(logging.getLogger('whispernib').handlers), before)


# ---- the privacy audit -------------------------------------------------------------------------

def everything_exported(case):
    """A string of every span, metric and log record the in-memory exporters hold."""
    parts = []
    for span in case.spans.get_finished_spans():
        parts.append(span.to_json())
    data = case.metrics.get_metrics_data()
    if data:
        parts.append(data.to_json())
    for log in case.logs.get_finished_logs():
        parts.append(log.to_json())
    return '\n'.join(parts)


class PrivacyTest(TelemetryCase):
    def run_requests(self, client, backend_text):
        """Requests in which the sentinels sit everywhere a request can put text."""
        pp = {'replacements': ['ZZ-SENTINEL-3=>x']}
        data = {'prompt': 'ZZ-SENTINEL-2', 'hotwords': 'ZZ-SENTINEL-2', 'language': 'ZZ-SENTINEL-4'}
        good = self.post(client, data=dict(data, model='fake-whisper'), pp=pp,
                         filename='ZZ-SENTINEL-6.wav',
                         headers={'traceparent': TRACEPARENT, 'tracestate': 'zz=ZZ-SENTINEL-7',
                                  'X-Whatever': 'ZZ-SENTINEL-7'})
        self.assertEqual(good.status_code, 200)
        self.assertIn('ZZ-SENTINEL', good.text)           # control: the text did pass through
        refused = self.post(client, data=dict(data, vad_filter='ZZ-SENTINEL-4'), pp=pp,
                            filename='ZZ-SENTINEL-6.wav')
        self.assertEqual(refused.status_code, 422)
        wrong_key = self.post(client, key='wn_' + 'Z' * 43, filename='ZZ-SENTINEL-6.wav')
        self.assertEqual(wrong_key.status_code, 401)

    def test_no_sentinel_and_no_key_in_any_span_metric_or_log(self):
        client = self.client(backends.FakeBackend(text='ZZ-SENTINEL said this'),
                             default_model='fake-whisper')
        self.run_requests(client, 'ZZ-SENTINEL said this')
        tel = client.app.state.telemetry
        tel._meter_provider.force_flush()
        dump = everything_exported(self)
        self.assertIn('whispernib.decode', dump)            # control: spans are in the dump
        self.assertIn('whispernib.gateway.requests', dump)  # control: so are metrics
        self.assertIn('transcribe status=', dump)           # control: and logs
        for secret in SENTINELS + (self.key, self.key[3:], self.other_key, 'wn_' + 'Z' * 43,
                                   'subject-1', 'laptop'):
            self.assertNotIn(secret, dump, secret)

    def test_the_wire_holds_none_of_it_either(self):
        """The real OTLP exporters, to a receiver on this host; every byte they send is scanned."""
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('content-length', 0))
                received.append((self.path, self.rfile.read(length), dict(self.headers)))
                self.send_response(200)
                self.send_header('content-type', 'application/x-protobuf')
                self.send_header('content-length', '0')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        env = {'OTEL_TRACES_EXPORTER': 'otlp', 'OTEL_METRICS_EXPORTER': 'otlp',
               'OTEL_LOGS_EXPORTER': 'otlp',
               'OTEL_EXPORTER_OTLP_ENDPOINT': 'http://127.0.0.1:%d' % server.server_address[1],
               'OTEL_EXPORTER_OTLP_HEADERS': 'x-token=ZZ-HEADER-NEVER-LOGGED'}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None
                                 else os.environ.__setitem__(k, v) for k, v in old.items()])
        tel = telemetry.configure(env, version='0.3.0')
        client = self.client(backends.FakeBackend(text='ZZ-SENTINEL said this'), tel=tel,
                             default_model='fake-whisper')
        self.run_requests(client, 'ZZ-SENTINEL said this')
        tel._meter_provider.force_flush()
        tel.shutdown()
        paths = sorted({path for path, _body, _headers in received})
        self.assertEqual(paths, ['/v1/logs', '/v1/metrics', '/v1/traces'])
        blob = b''.join(body for _path, body, _headers in received)
        self.assertIn(b'whispernib.decode', blob)            # control: it really holds the spans
        self.assertIn(bytes.fromhex(TRACE_ID), blob)         # and the app's trace id, joined
        for secret in SENTINELS + (self.key, self.key[3:], self.other_key, 'wn_' + 'Z' * 43,
                                   'subject-1'):
            self.assertNotIn(secret.encode(), blob, secret)
        # the configured header goes to the collector (that is what it is for) but never into
        # what was exported
        self.assertTrue(any(h.get('x-token') == 'ZZ-HEADER-NEVER-LOGGED'
                            for _p, _b, h in received))
        self.assertNotIn(b'ZZ-HEADER-NEVER-LOGGED', blob)


# ---- lifecycle ---------------------------------------------------------------------------------

class LifecycleTest(TelemetryCase):
    def test_leaving_the_app_flushes_and_shuts_telemetry_down(self):
        tel = self.telemetry()
        before = len(logging.getLogger('whispernib').handlers)
        app = gateway_app.create_app(self.settings(), backends.FakeBackend(), telemetry_obj=tel)
        with TestClient(app) as client:
            self.post(client)
            self.assertEqual(len(logging.getLogger('whispernib').handlers), before)
        self.assertEqual(len(logging.getLogger('whispernib').handlers), before - 1)

    def test_the_apps_state_holds_the_telemetry(self):
        tel = self.telemetry()
        app = gateway_app.create_app(self.settings(), backends.FakeBackend(), telemetry_obj=tel)
        self.assertIs(app.state.telemetry, tel)


if __name__ == '__main__':
    unittest.main()
