# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Checks of the server's Helm chart (#42), deploy/helm/whisper-server/.

The rendered manifests of three value files (tests/fixtures/helm/values-*.yaml) are committed as
golden-*.yaml with the release version written as VERSION. The security and parity checks read
those files, so they need no `helm`:

  - the chart creates no Secret and no value can hold one;
  - every pod is UID 10001, drops all capabilities, has no service account token and mounts no
    host path; gateway, accounts and Collector are read-only;
  - only the gateway reaches the backend, which reaches nothing;
  - the backend asks for exactly one GPU, and a CPU run only when it is asked for;
  - names, defaults and third-party digests are those of the Compose project (deploy/compose/).

With `helm` on PATH (REQUIRE_HELM=1 makes its absence a failure) the goldens are compared with
`helm template`, and the chart's lint and refusals are run. UPDATE_GOLDEN=1 rewrites them.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_helm_chart
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest

import yaml

import test_compose_static as compose
from public_safety_support import exposure_problems, image_problems

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELM_DIR = os.path.join(REPO, 'deploy', 'helm')
CHART = os.path.join(HELM_DIR, 'whisper-server')
FIXTURES = os.path.join(REPO, 'tests', 'fixtures', 'helm')
WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'server.yml')
RENDERS = ('default', 'full', 'vulkan')
RELEASE = 'whisper-server'
HELM = shutil.which('helm')
# The services of the release, as URL hosts in the rendered files.
OWN_HOSTS = re.compile(r'http://whisper-server-(backend|otel-collector)(?=[:/"])')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def chart_version():
    return yaml.safe_load(read(os.path.join(CHART, 'Chart.yaml')))['version']


def golden_path(name):
    return os.path.join(FIXTURES, f'golden-{name}.yaml')


def golden(name):
    """The rendered objects of one golden file, as {(kind, name): object}."""
    out = {}
    for doc in yaml.safe_load_all(read(golden_path(name))):
        if doc:
            key = (doc['kind'], doc['metadata']['name'])
            assert key not in out, key
            out[key] = doc
    return out


def pod_specs(objects):
    for (kind, name), obj in objects.items():
        if kind in ('Deployment', 'Job'):
            yield name, obj['spec']['template']['spec']


def containers(objects):
    for name, spec in pod_specs(objects):
        for container in spec.get('initContainers', []) + spec['containers']:
            yield name, spec, container


def container(objects, deployment, name):
    spec = objects[('Deployment', deployment)]['spec']['template']['spec']
    found = [c for c in spec['containers'] if c['name'] == name]
    assert len(found) == 1, (deployment, name)
    return found[0]


def env(c):
    return {e['name']: e['value'] for e in c['env']}


def render(name, *extra):
    command = [HELM, 'template', RELEASE, CHART, '--namespace', 'whisper',
               '-f', os.path.join(FIXTURES, f'values-{name}.yaml'), *extra]
    return subprocess.run(command, capture_output=True, text=True)


def normalised(text):
    """A render as it is committed: the release version as VERSION, and no blank lines (Helm 3,
    which GitHub's runners have on PATH, and Helm 4 differ in nothing but those)."""
    lines = text.replace(chart_version(), 'VERSION').splitlines()
    return ''.join(line + '\n' for line in lines if line.strip())


def compose_env(name, service):
    """The Compose file's environment with every `${VAR:-default}` at its default."""
    body = compose.load(name)['services'][service]
    return {k: compose.resolve_defaults(v) for k, v in compose.env_pairs(body).items()}


class ChartFilesTests(unittest.TestCase):

    def test_the_chart_carries_the_one_release_version(self):
        with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
            version = tomllib.load(f)['project']['version']
        chart = yaml.safe_load(read(os.path.join(CHART, 'Chart.yaml')))
        self.assertEqual(chart['version'], version)
        self.assertEqual(chart['appVersion'], version)

    def test_the_collector_configuration_is_the_compose_projects(self):
        self.assertEqual(read(os.path.join(CHART, 'files', 'collector.yaml')),
                         read(os.path.join(compose.COMPOSE, 'otel', 'collector.yaml')))

    def test_the_collector_image_is_the_compose_projects_digest(self):
        values = yaml.safe_load(read(os.path.join(CHART, 'values.yaml')))
        image = compose.load('compose.otel.yaml')['services']['otel-collector']['image']
        self.assertEqual(values['telemetry']['image'], compose.resolve_defaults(image))
        self.assertRegex(values['telemetry']['image'], r'@sha256:[0-9a-f]{64}$')

    def test_the_defaults_are_those_of_the_env_example(self):
        example = dict(line.split('=', 1) for line in
                       read(os.path.join(compose.COMPOSE, '.env.example')).splitlines()
                       if line and not line.startswith('#'))
        values = yaml.safe_load(read(os.path.join(CHART, 'values.yaml')))
        gateway, accounts = values['gateway'], values['accounts']
        pairs = {
            'MODEL_ID': values['model']['id'], 'MODEL_REVISION': values['model']['revision'],
            'IMAGE_VARIANT': values['image']['variant'],
            'MAX_CONCURRENT_DECODES': gateway['maxConcurrentDecodes'],
            'QUEUE_MAX': gateway['queueMax'],
            'QUEUE_TIMEOUT_S': gateway['queueTimeoutSeconds'],
            'REQUEST_TIMEOUT_S': gateway['requestTimeoutSeconds'],
            'MAX_UPLOAD_BYTES': gateway['maxUploadBytes'],
            'RATE_LIMIT_PER_MINUTE': gateway['rateLimitPerMinute'],
            'DAILY_AUDIO_SECONDS': gateway['dailyAudioSeconds'],
            'MODEL_IDLE_TIMEOUT_S': values['backend']['modelIdleTimeoutSeconds'],
            'ACCOUNTS_SESSION_HOURS': accounts['sessionHours'],
            'ACCOUNTS_MAX_KEYS_PER_USER': accounts['maxKeysPerUser'],
            'ACCOUNTS_APP_KEY_DAYS': accounts['appKeyDays'],
            'ACCOUNTS_RECHECK_INTERVAL_MINUTES': accounts['recheck']['intervalMinutes'],
            'ACCOUNTS_RECHECK_GRACE_HOURS': accounts['recheck']['graceHours'],
            'ACCOUNTS_RECHECK_FIRST_SIGN_IN_DAYS': accounts['recheck']['firstSignInDays'],
            'OTEL_METRIC_EXPORT_INTERVAL': values['telemetry']['metricExportIntervalMillis'],
        }
        for name, value in pairs.items():
            self.assertEqual(str(value), example[name], name)

    def test_no_value_is_named_to_hold_a_secret(self):
        seen = []

        def walk(node, trail):
            for key, value in node.items():
                if re.search(r'key|secret|token|password|passphrase', key, re.I):
                    seen.append('.'.join(trail + [key]))
                if isinstance(value, dict):
                    walk(value, trail + [key])

        walk(yaml.safe_load(read(os.path.join(CHART, 'values.yaml'))), [])
        # Each of these names a Secret object, a key inside one, or a claim; none holds a value.
        self.assertEqual(sorted(seen), sorted([
            'backendKey', 'backendKey.existingSecret', 'backendKey.key',
            'keyStore', 'image.pullSecrets',
            'vulkan.apiKeysSecret', 'vulkan.apiKeysSecret.existingSecret',
            'vulkan.apiKeysSecret.key',
            'accounts.config.existingSecret', 'accounts.sessionSecret',
            'accounts.sessionSecret.existingSecret', 'accounts.sessionSecret.key',
            'accounts.maxKeysPerUser', 'accounts.maxKeyDays', 'accounts.appKeyDays',
            'accounts.recheck.tokenKeySecret', 'accounts.recheck.tokenKeySecret.existingSecret',
            'accounts.recheck.tokenKeySecret.key',
            'ingress.tlsSecretName', 'telemetry.existingConfigSecret']))

    def test_every_schema_object_refuses_unknown_keys(self):
        schema = json.loads(read(os.path.join(CHART, 'values.schema.json')))
        open_maps = {'global', 'requests', 'limits', 'nodeSelector', 'annotations'}
        checked = []

        def walk(node, name):
            if node.get('type') == 'object' and name not in open_maps:
                self.assertIs(node.get('additionalProperties'), False, name)
                checked.append(name)
            for key, child in node.get('properties', {}).items():
                walk(child, key)

        walk(schema, 'root')
        self.assertGreater(len(checked), 12)

    def test_public_safety(self):
        files = [os.path.join(folder, n) for folder, _dirs, names in os.walk(HELM_DIR)
                 for n in names]
        files += [os.path.join(FIXTURES, n) for n in os.listdir(FIXTURES)]
        self.assertGreater(len(files), 15)
        for path in files:
            text = OWN_HOSTS.sub('http://backend', read(path))
            text = text.replace('https://json-schema.org', 'https://example.org')
            self.assertEqual(exposure_problems(text), [], os.path.relpath(path, REPO))


class RenderedSecurityTests(unittest.TestCase):

    def each(self):
        for name in RENDERS:
            with self.subTest(render=name):
                yield name, golden(name)

    def test_the_chart_renders_no_secret_and_no_credential_value(self):
        for _name, objects in self.each():
            self.assertNotIn('Secret', {kind for kind, _ in objects})
            seen = 0
            for _d, _spec, c in containers(objects):
                for entry in c.get('env', []):
                    seen += 1
                    self.assertNotIn('valueFrom', entry)
                    if compose.CREDENTIAL_NAME.search(entry['name']):
                        self.assertRegex(entry['name'], compose.CREDENTIAL_NAME_OK)
            self.assertGreater(seen, 10)

    def test_every_pod_is_unprivileged(self):
        for _name, objects in self.each():
            specs = list(pod_specs(objects))
            self.assertGreaterEqual(len(specs), 2)
            for deployment, spec in specs:
                self.assertIs(spec['automountServiceAccountToken'], False, deployment)
                self.assertIs(spec['enableServiceLinks'], False, deployment)
                security = spec['securityContext']
                self.assertIs(security['runAsNonRoot'], True, deployment)
                self.assertEqual(security['runAsUser'], 10001, deployment)
                self.assertEqual(security['seccompProfile'], {'type': 'RuntimeDefault'})
                for key in ('hostNetwork', 'hostPID', 'hostIPC'):
                    self.assertNotIn(key, spec, deployment)
                for volume in spec['volumes']:
                    self.assertNotIn('hostPath', volume, deployment)
                    if 'secret' in volume:
                        self.assertEqual(volume['secret']['defaultMode'], 0o440, deployment)

    def test_every_container_drops_everything_and_all_but_the_decoder_are_read_only(self):
        for name, objects in self.each():
            writable = set()
            for deployment, _spec, c in containers(objects):
                security = c['securityContext']
                self.assertIs(security['allowPrivilegeEscalation'], False, deployment)
                self.assertEqual(security['capabilities'], {'drop': ['ALL']}, deployment)
                self.assertNotIn('privileged', security)
                if not security.get('readOnlyRootFilesystem'):
                    writable.add(c['name'])
            self.assertEqual(writable, {'backend', 'model-fetch'} if name == 'full'
                             else {'backend'})

    def test_only_the_gateway_reaches_the_backend_which_reaches_nothing(self):
        for name, objects in self.each():
            policy = objects[('NetworkPolicy', 'whisper-server-backend')]['spec']
            backend = objects[('Deployment', 'whisper-server-backend')]
            gateway = objects[('Deployment', 'whisper-server-gateway')]
            labels = backend['spec']['template']['metadata']['labels']
            self.assertLessEqual(policy['podSelector']['matchLabels'].items(), labels.items())
            self.assertEqual(policy['policyTypes'], ['Ingress', 'Egress'])
            self.assertEqual(policy['egress'], [])
            (rule,) = policy['ingress']
            (source,) = rule['from']
            self.assertEqual(set(source), {'podSelector'})
            selected = source['podSelector']['matchLabels']
            self.assertLessEqual(selected.items(),
                                 gateway['spec']['template']['metadata']['labels'].items())
            self.assertFalse(selected.items() <= labels.items())
            port = 8080 if name == 'vulkan' else 8000
            self.assertEqual(rule['ports'], [{'protocol': 'TCP', 'port': port}])
            service = objects[('Service', 'whisper-server-backend')]['spec']
            self.assertEqual(service['type'], 'ClusterIP')

    def test_only_the_gateway_reaches_the_collector(self):
        objects = golden('full')
        (rule,) = objects[('NetworkPolicy', 'whisper-server-otel-collector')]['spec']['ingress']
        (source,) = rule['from']
        self.assertEqual(source['podSelector']['matchLabels']['app.kubernetes.io/component'],
                         'gateway')

    def test_the_backend_asks_for_exactly_one_gpu(self):
        for name, resource in (('default', 'nvidia.com/gpu'), ('full', 'nvidia.com/gpu'),
                               ('vulkan', 'amd.com/gpu')):
            resources = container(golden(name), 'whisper-server-backend', 'backend')['resources']
            self.assertEqual(resources['limits'], {resource: 1}, name)
            self.assertEqual(resources['requests'][resource], 1, name)
            self.assertIn('memory', resources['requests'], name)

    def test_no_render_lets_the_backend_fall_back_to_the_cpu(self):
        for _name, objects in self.each():
            self.assertNotIn('WHISPERNIB_ALLOW_CPU',
                             env(container(objects, 'whisper-server-backend', 'backend')))

    def test_every_container_has_resource_requests(self):
        for _name, objects in self.each():
            for deployment, _spec, c in containers(objects):
                self.assertTrue(c['resources'].get('requests'), f'{deployment} {c["name"]}')

    def test_one_replica_replaced_not_rolled_for_the_gateway_and_the_backend(self):
        for _name, objects in self.each():
            for deployment in ('whisper-server-gateway', 'whisper-server-backend'):
                spec = objects[('Deployment', deployment)]['spec']
                self.assertEqual((spec['replicas'], spec['strategy']), (1, {'type': 'Recreate'}))
            self.assertNotIn('PodDisruptionBudget', {kind for kind, _ in objects})

    def test_the_volumes_survive_an_uninstall(self):
        claims = [o for (kind, _), o in golden('default').items() if kind == 'PersistentVolumeClaim']
        self.assertEqual(len(claims), 2)
        for claim in claims:
            self.assertEqual(claim['metadata']['annotations']['helm.sh/resource-policy'], 'keep')

    def test_the_account_service_does_not_decide_whether_the_gateway_gets_traffic(self):
        objects = golden('full')
        accounts = container(objects, 'whisper-server-gateway', 'accounts')
        self.assertIn('readinessProbe', accounts)           # the pod's status tells the truth
        self.assertIs(objects[('Service', 'whisper-server-gateway')]['spec']
                      ['publishNotReadyAddresses'], True)
        self.assertNotIn('publishNotReadyAddresses',
                         golden('default')[('Service', 'whisper-server-gateway')]['spec'])
        volumes = {v['name']: v for v in objects[('Deployment', 'whisper-server-gateway')]
                   ['spec']['template']['spec']['volumes']}
        for name in ('accounts-config', 'accounts-session', 'accounts-token-keys'):
            self.assertIs(volumes[name]['secret']['optional'], True, name)
        self.assertNotIn('optional', volumes['backend-key']['secret'])

    def test_the_probes_are_the_images_health_checks(self):
        objects = golden('full')
        for deployment, name, port in (('whisper-server-gateway', 'gateway', 8000),
                                       ('whisper-server-gateway', 'accounts', 8002)):
            c = container(objects, deployment, name)
            self.assertEqual(c['ports'][0]['containerPort'], port)
            dockerfile = read(os.path.join(REPO, 'deploy', 'images', name, 'Dockerfile'))
            self.assertIn(f"http://127.0.0.1:{port}/health", dockerfile)
            for probe in ('startupProbe', 'readinessProbe', 'livenessProbe'):
                self.assertEqual(c[probe]['httpGet']['path'], '/health', (name, probe))
        backend = container(objects, 'whisper-server-backend', 'backend')
        self.assertIn("create_connection(('127.0.0.1', 8000)",
                      read(os.path.join(REPO, 'deploy', 'images', 'cuda', 'Dockerfile')))
        self.assertEqual(backend['livenessProbe']['tcpSocket'], {'port': 'http'})
        vulkan = container(golden('vulkan'), 'whisper-server-backend', 'backend')
        self.assertEqual(vulkan['readinessProbe']['httpGet']['path'], '/readyz')

    def test_the_idle_time_of_the_model_reaches_the_cuda_backend_only(self):
        def idle(name):
            return env(container(golden(name), 'whisper-server-backend',
                                 'backend')).get('WHISPER__TTL')
        self.assertEqual(idle('default'), compose_env('compose.yaml', 'backend')['WHISPER__TTL'])
        self.assertEqual((idle('default'), idle('full'), idle('vulkan')), ('300', '-1', None))

    def test_the_ingress_is_https_and_splits_the_paths(self):
        spec = golden('full')[('Ingress', 'whisper-server')]['spec']
        self.assertEqual(spec['tls'][0]['secretName'], 'whisper-tls')
        routes = {p['path']: p['backend']['service']['name']
                  for p in spec['rules'][0]['http']['paths']}
        self.assertEqual(routes, {'/v1': 'whisper-server-gateway',
                                  '/health': 'whisper-server-gateway',
                                  '/': 'whisper-server-accounts'})
        self.assertNotIn(('Ingress', 'whisper-server'), golden('default'))


class ComposeParityTests(unittest.TestCase):

    def test_the_gateway_gets_the_environment_compose_gives_it(self):
        given = env(container(golden('default'), 'whisper-server-gateway', 'gateway'))
        expected = compose_env('compose.yaml', 'gateway')
        expected.update(compose_env('compose.cuda.yaml', 'gateway'))
        expected['WHISPERNIB_DEFAULT_MODEL'] = 'Systran/faster-whisper-tiny'
        expected['WHISPERNIB_BACKEND_URL'] = 'http://whisper-server-backend:8000'
        self.assertEqual(given, expected)
        names = compose.gateway_settings()
        for key in given:
            self.assertIn(key[len('WHISPERNIB_'):].lower(), names, key)

    def test_the_account_service_gets_the_variables_compose_gives_it(self):
        given = env(container(golden('full'), 'whisper-server-gateway', 'accounts'))
        expected = compose_env('compose.accounts.yaml', 'accounts')
        self.assertEqual(set(given), set(expected))
        for key in ('WHISPERNIB_ACCOUNTS_PROVIDERS_FILE', 'WHISPERNIB_ACCOUNTS_KEY_DB',
                    'WHISPERNIB_ACCOUNTS_SESSION_HOURS', 'WHISPERNIB_ACCOUNTS_MAX_KEYS_PER_USER',
                    'WHISPERNIB_ACCOUNTS_APP_KEY_DAYS'):
            self.assertEqual(given[key], expected[key], key)
        self.assertEqual(given['WHISPERNIB_ACCOUNTS_MAX_KEY_DAYS'], '0')

    def test_telemetry_is_off_unless_asked_for_and_then_as_compose(self):
        off = env(container(golden('default'), 'whisper-server-gateway', 'gateway'))
        self.assertFalse([k for k in off if k.startswith('OTEL_')])
        on = env(container(golden('full'), 'whisper-server-gateway', 'gateway'))
        expected = compose_env('compose.otel.yaml', 'gateway')
        expected['OTEL_EXPORTER_OTLP_ENDPOINT'] = 'http://whisper-server-otel-collector:4318'
        self.assertEqual({k: v for k, v in on.items() if k.startswith('OTEL_')}, expected)

    def test_the_model_download_is_the_compose_script_in_a_job(self):
        job = golden('full')[('Job', 'whisper-server-model-fetch')]
        (c,) = job['spec']['template']['spec']['containers']
        service = compose.load('compose.yaml')['services']['model-fetch']
        self.assertEqual(c['command'], service['entrypoint'])
        self.assertEqual(c['args'], service['command'])
        self.assertEqual(env(c)['HF_HUB_OFFLINE'], '0')
        self.assertEqual(env(container(golden('full'), 'whisper-server-backend',
                                       'backend'))['HF_HUB_OFFLINE'], '1')

    def test_the_images_are_ours_at_the_release_version(self):
        found = {c['image'] for _d, _s, c in containers(golden('default'))}
        self.assertEqual(found, {'whisper-server-gateway:VERSION', 'whisper-server:VERSION-cuda'})
        full = {c['image'] for _d, _s, c in containers(golden('full'))}
        self.assertIn('ghcr.io/example-org/whisper-server-accounts:VERSION', full)
        self.assertIn('ghcr.io/example-org/whisper-server-gateway:VERSION@sha256:' + '0' * 64, full)
        for image in found | full:
            self.assertEqual(image_problems(image), [], image)


@unittest.skipUnless(HELM or os.environ.get('REQUIRE_HELM') == '1', 'helm is not installed')
class HelmTests(unittest.TestCase):

    def setUp(self):
        self.assertIsNotNone(HELM, 'REQUIRE_HELM=1 and no helm on PATH')

    def test_the_goldens_are_what_helm_renders(self):
        for name in RENDERS:
            with self.subTest(render=name):
                result = render(name)
                self.assertEqual(result.returncode, 0, result.stderr)
                rendered = normalised(result.stdout)
                if os.environ.get('UPDATE_GOLDEN') == '1':
                    with open(golden_path(name), 'w', encoding='utf-8') as f:
                        f.write(rendered)
                self.assertEqual(rendered, read(golden_path(name)))

    def test_lint(self):
        for name in RENDERS + ('kind',):
            with self.subTest(values=name):
                result = subprocess.run(
                    [HELM, 'lint', '--strict', CHART, '-f',
                     os.path.join(FIXTURES, f'values-{name}.yaml')], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assert_refused(self, message, values='default', *settings):
        result = render(values, *(a for s in settings for a in ('--set', s)))
        self.assertNotEqual(result.returncode, 0, settings)
        self.assertIn(message, result.stderr, settings)

    def test_what_the_chart_refuses(self):
        for message, values, settings in (
                ('backendKey.existingSecret is required', 'default',
                 ['backendKey.existingSecret=']),
                ('accounts.publicUrl is required', 'full', ['accounts.publicUrl=']),
                ('accounts.config.existingSecret is required', 'full',
                 ['accounts.config.existingSecret=']),
                ('accounts.sessionSecret.existingSecret is required', 'full',
                 ['accounts.sessionSecret.existingSecret=']),
                ('accounts.recheck.tokenKeySecret.existingSecret is required', 'full',
                 ['accounts.recheck.tokenKeySecret.existingSecret=']),
                ('ingress.host is required', 'full', ['ingress.host=']),
                ('ingress.tlsSecretName is required', 'full', ['ingress.tlsSecretName=']),
                ('telemetry.exportEndpoint is required', 'full', ['telemetry.exportEndpoint=']),
                ('is plaintext http:// to another host', 'full',
                 ['telemetry.exportEndpoint=http://otel.example.org:4318']),
                ('is plaintext http:// to another host', 'full',
                 ['telemetry.exportEndpoint=http://localhost.example.org']),
                ('backend.allowCpu is for the cuda image only', 'vulkan',
                 ['backend.allowCpu=true']),
                ('modelFetch is for the cuda image only', 'vulkan', ['modelFetch.enabled=true']),
                ('needs backend.gpu.resourceName', 'vulkan',
                 ['backend.gpu.resourceName=nvidia.com/gpu']),
                ('vulkan.apiKeysSecret.existingSecret is required', 'vulkan',
                 ['vulkan.apiKeysSecret.existingSecret=']),
                ('vulkan.modelsClaim is required', 'vulkan', ['vulkan.modelsClaim='])):
            with self.subTest(refusal=message, settings=settings):
                self.assert_refused(message, values, *settings)

    def test_the_recheck_is_off_by_default_and_then_mounts_and_names_no_key(self):
        # #29. On: the golden of `full`. The Secret is read by the account service alone.
        def parts(*settings):
            result = render('full', *settings)
            self.assertEqual(result.returncode, 0, result.stderr)
            pod = next(d for d in yaml.safe_load_all(result.stdout) if d
                       and d['kind'] == 'Deployment' and d['metadata']['name'].endswith('-gateway')
                       )['spec']['template']['spec']
            mounts = {c['name']: {m['name']: m['mountPath'] for m in c['volumeMounts']}
                      for c in pod['containers']}
            accounts = next(c for c in pod['containers'] if c['name'] == 'accounts')
            return {v['name']: v for v in pod['volumes']}, mounts, env(accounts)

        volumes, mounts, given = parts()
        self.assertEqual(volumes['accounts-token-keys']['secret']['secretName'],
                         'whisper-accounts-token-keys')
        self.assertEqual([c for c in mounts if 'accounts-token-keys' in mounts[c]], ['accounts'])
        folder = mounts['accounts']['accounts-token-keys']
        path = volumes['accounts-token-keys']['secret']['items'][0]['path']
        self.assertEqual(given['WHISPERNIB_ACCOUNTS_TOKEN_KEY_FILE'], f'{folder}/{path}')
        self.assertEqual(given['WHISPERNIB_ACCOUNTS_RECHECK_INTERVAL_MINUTES'], '30')

        values = yaml.safe_load(read(os.path.join(CHART, 'values.yaml')))
        self.assertIs(values['accounts']['recheck']['enabled'], False)
        volumes, mounts, given = parts('--set', 'accounts.recheck.enabled=false')
        self.assertNotIn('accounts-token-keys', volumes)
        self.assertNotIn('accounts-token-keys', mounts['accounts'])
        self.assertEqual(given['WHISPERNIB_ACCOUNTS_TOKEN_KEY_FILE'], '')

    def test_a_plaintext_endpoint_can_be_allowed_on_purpose_and_loopback_needs_nothing(self):
        for settings in (['telemetry.exportEndpoint=http://otel.example.org:4318',
                          'telemetry.allowInsecureExport=true'],
                         ['telemetry.exportEndpoint=http://localhost:4318']):
            result = render('full', *(a for s in settings for a in ('--set', s)))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_what_the_schema_refuses(self):
        for setting in ('backendKey.value=abc', 'accounts.clientSecret=abc', 'image.tag=latest',
                        'model.revision=main', 'image.variant=cpu', 'telemetry.image=otel:latest',
                        'accounts.publicUrl=http://whisper.example.com',
                        'accounts.trustedProxies=*', 'gateway.maxConcurrentDecodes=0',
                        'backend.modelIdleTimeoutSeconds=-2',
                        'backend.modelIdleTimeoutSeconds=never'):
            with self.subTest(setting=setting):
                result = render('default', '--set', setting)
                self.assertNotEqual(result.returncode, 0, setting)
                self.assertRegex(result.stderr, r'schema|values don', setting)

    def test_a_cpu_run_asks_for_no_gpu_and_takes_none(self):
        result = render('default', '--set', 'backend.allowCpu=true')
        self.assertEqual(result.returncode, 0, result.stderr)
        objects = {(d['kind'], d['metadata']['name']): d
                   for d in yaml.safe_load_all(result.stdout) if d}
        backend = container(objects, 'whisper-server-backend', 'backend')
        self.assertNotIn('limits', backend['resources'])
        self.assertNotIn('nvidia.com/gpu', backend['resources']['requests'])
        self.assertEqual(env(backend)['WHISPERNIB_ALLOW_CPU'], '1')
        self.assertEqual(env(backend)['NVIDIA_VISIBLE_DEVICES'], 'void')
        self.assertEqual(env(container(objects, 'whisper-server-gateway',
                                       'gateway'))['WHISPERNIB_BACKEND_DEVICE'], 'cpu')


@unittest.skipUnless(HELM or os.environ.get('REQUIRE_HELM') == '1', 'helm is not installed')
class PackageTests(unittest.TestCase):
    """tools/helm_package.sh, the release job's step: publishing is off unless switched on."""

    def package(self, publish):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with open(os.path.join(tmp.name, 'SHA256SUMS-server.txt'), 'w', encoding='utf-8') as f:
            f.write('0' * 64 + '  other.tar.gz\n')
        env_ = dict(os.environ, VERSION='9.8.7-rc.1', OWNER='Example-Org', PUBLISH=publish)
        subprocess.run([os.path.join(REPO, 'tools', 'helm_package.sh'), tmp.name], env=env_,
                       check=True, capture_output=True, text=True)
        return sorted(os.listdir(tmp.name)), read(os.path.join(tmp.name, 'SHA256SUMS-server.txt'))

    def test_nothing_is_left_to_upload_while_the_switch_is_off(self):
        for publish in ('', 'false', 'True', '1'):
            with self.subTest(publish=publish):
                names, sums = self.package(publish)
                self.assertEqual(names, ['SHA256SUMS-server.txt'])
                self.assertNotIn('.tgz', sums)

    def test_switched_on_the_package_and_its_checksum_line_are_added(self):
        names, sums = self.package('true')
        self.assertEqual(names, ['SHA256SUMS-server.txt', 'whisper-server-9.8.7-rc.1.tgz'])
        self.assertEqual(len(sums.splitlines()), 2)
        self.assertRegex(sums.splitlines()[1],
                         r'^[0-9a-f]{64}  whisper-server-9\.8\.7-rc\.1\.tgz$')


class CiTests(unittest.TestCase):

    def jobs(self):
        return yaml.safe_load(read(WORKFLOW))['jobs']

    def script(self, job):
        return '\n'.join(str(s.get('run', '')) for s in self.jobs()[job]['steps'])

    def test_the_static_job_requires_helm(self):
        script = self.script('helm-chart')
        self.assertIn('tools/fetch_k8s_tools.sh', script)
        self.assertIn('REQUIRE_HELM=1', script)
        self.assertIn('tests.test_helm_chart', script)

    def test_the_install_job_runs_only_when_something_it_tests_changed(self):
        jobs = self.jobs()
        job = jobs['helm-install']
        self.assertEqual(job['if'], "needs.helm-changes.outputs.run == 'true'")
        self.assertIn('helm-changes', job['needs'])
        self.assertIn('milestone-gate', job['needs'])
        self.assertIn('tools/helm_ci_changed.sh', self.script('helm-changes'))
        script = self.script('helm-install')
        for piece in ('tools/fetch_k8s_tools.sh', 'tests/fixtures/helm/kind.yaml',
                      'tools/helm_smoke.sh', 'kindest/node:'):
            self.assertIn(piece, script + str(job.get('env')))
        self.assertRegex(str(job.get('env')) + script, r'kindest/node:v[0-9.]+@sha256:[0-9a-f]{64}')

    def test_every_release_waits_for_both_helm_jobs(self):
        self.assertLessEqual({'helm-chart', 'helm-install'}, set(self.jobs()['publish']['needs']))

    def test_the_release_job_publishes_the_chart_only_by_the_repository_variable(self):
        steps = self.jobs()['release-assets']['steps']
        (chart,) = [s for s in steps if s.get('id') == 'chart']
        self.assertEqual(chart['env']['PUBLISH'], '${{ vars.PUBLISH_HELM_CHART }}')
        self.assertIn('tools/helm_package.sh', chart['run'])
        ids = [s.get('id') for s in steps]
        self.assertLess(ids.index('render'), ids.index('chart'))     # the sums file exists
        self.assertLess(ids.index('chart'), ids.index('upload'))
        (upload,) = [s for s in steps if s.get('id') == 'upload']
        # every file of the folder; the chart is there only when helm_package.sh put it there (PackageTests)
        self.assertIn('attach server "$RUNNER_TEMP"/release/*', upload['run'])

    def test_every_downloaded_tool_is_pinned_and_checked(self):
        text = read(os.path.join(REPO, 'tools', 'fetch_k8s_tools.sh'))
        for tool in ('HELM', 'KIND', 'KUBECTL'):
            self.assertRegex(text, rf'(?m)^{tool}_VERSION=v\d+\.\d+\.\d+$')
            self.assertRegex(text, rf'(?m)^{tool}_SHA256=[0-9a-f]{{64}}$')
        self.assertEqual(text.count('\n    curl '), 1)          # one download function, which
        self.assertIn('sha256sum -c -', text)                    # checks what it fetched
        with tempfile.TemporaryDirectory() as tmp:
            shim = os.path.join(tmp, 'curl')
            with open(shim, 'w', encoding='utf-8') as f:
                f.write('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\necho tampered > "$2"\n')
            os.chmod(shim, 0o755)
            result = subprocess.run(
                [os.path.join(REPO, 'tools', 'fetch_k8s_tools.sh'), os.path.join(tmp, 'out'),
                 'kind'], env=dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH']),
                capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(os.listdir(os.path.join(tmp, 'out')), [])


class ChangeDetectionTests(unittest.TestCase):
    """tools/helm_ci_changed.sh, run in a throw-away repository."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.git('init', '-q', '-b', 'main')
        self.commit('README.md', 'a')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')

    def git(self, *args):
        return subprocess.run(
            ['git', '-C', self.tmp.name, '-c', 'user.name=t', '-c', 'user.email=t@example.com',
             '-c', 'commit.gpgsign=false', *args],
            check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, path, content):
        full = os.path.join(self.tmp.name, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(content)
        self.git('add', path)
        self.git('commit', '-q', '-m', path)
        return self.git('rev-parse', 'HEAD')

    def answer(self, **values):
        env_ = dict(os.environ, EVENT='push', REF_TYPE='branch', REF_NAME='topic', BEFORE='',
                    BASE_SHA='')
        env_.update(values)
        return subprocess.run([os.path.join(REPO, 'tools', 'helm_ci_changed.sh')],
                              cwd=self.tmp.name, env=env_, check=True, capture_output=True,
                              text=True).stdout.strip()

    def test_a_branch_is_judged_by_everything_since_it_left_main(self):
        self.git('switch', '-q', '-c', 'topic')
        self.commit('docs/note.md', 'x')
        self.assertEqual(self.answer(), 'run=false')
        self.commit('deploy/helm/whisper-server/Chart.yaml', 'x')
        self.commit('docs/other.md', 'x')           # a later commit does not hide it
        self.assertEqual(self.answer(), 'run=true')

    def test_the_server_counts_and_the_app_does_not(self):
        for path, expected in (('server/gateway/app.py', 'true'),
                               ('deploy/images/cuda/Dockerfile', 'true'),
                               ('src/whispernib/postprocess.py', 'true'),
                               ('src/whispernib/taiwan_script.py', 'true'),
                               ('src/whispernib/opencc_tables.json', 'true'),
                               ('src/whispernib/main.py', 'false'),
                               ('tests/test_tray.py', 'false')):
            with self.subTest(path=path):
                before = self.git('rev-parse', 'HEAD')
                self.commit(path, path)
                self.assertEqual(self.answer(REF_NAME='main', BEFORE=before), 'run=' + expected)

    def test_a_tag_a_manual_run_and_an_unknown_base_always_run(self):
        self.assertEqual(self.answer(REF_TYPE='tag'), 'run=true')
        self.assertEqual(self.answer(EVENT='workflow_dispatch'), 'run=true')
        for before in ('', '0' * 40, 'f' * 40):
            self.assertEqual(self.answer(REF_NAME='main', BEFORE=before), 'run=true', before)


if __name__ == '__main__':
    unittest.main()
