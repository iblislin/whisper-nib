# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Static checks of the server's Compose project (#21, server plan Task 18): they parse the files
under deploy/compose/ and the workflow job that smoke-tests them, and need no Docker (one test
asks `docker compose config` when it is installed). What they pin:

  - every image has an explicit, non-`latest` tag (the release version), behind a registry prefix
    an operator can set, never a committed host name;
  - every published port is bound to loopback (or to the operator's explicit BIND_ADDRESS, whose
    default is loopback), and the backend publishes nothing and sits on an internal network;
  - no key, secret or token is a value anywhere: keys reach the containers as `secrets:` files, an
    environment name that sounds like a credential must end in _FILE / _DB / _PATH, and no file in
    the project names a key file inside the repository or the host driver workaround;
  - every WHISPERNIB_* variable given to the gateway is a setting the gateway really has
    (server/gateway/config.py), so a renamed setting cannot leave the Compose file behind;
  - `.env.example` carries the release version and every variable the files require;
  - the GPU overlays reserve exactly the device they name, the CPU overlay none;
  - the workflow's `compose-smoke` job validates, brings up, contract-checks and tears down the
    project, with every action pinned by commit SHA.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_compose_static
"""
import ipaddress
import os
import re
import shutil
import subprocess
import tomllib
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMPOSE = os.path.join(REPO, 'deploy', 'compose')
WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'server.yml')
FILES = ('compose.yaml', 'compose.cuda.yaml', 'compose.vulkan.yaml', 'compose.cpu-ci.yaml')

# Public-safety is an ALLOW-list: what the project may name is listed here, everything else
# fails. A deny-list of internal names would publish those names in this public repository, which
# is the leak it would guard against, so no internal name, address or host appears in this file.
ALLOWED_REGISTRIES = frozenset({'ghcr.io', 'docker.io', 'quay.io'})
ALLOWED_URL_HOSTS = frozenset({'127.0.0.1', 'localhost', 'backend', 'gateway', 'github.com',
                               'raw.githubusercontent.com', 'huggingface.co'})
EXAMPLE_HOST = re.compile(r'(^|\.)example(\.(com|org|net))?$')   # reserved for documentation
CONTAINER_HOME_USERS = frozenset({'ubuntu', 'whispernib'})
DEFAULT_EXPANSION = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*:-([^}]*)\}')
REQUIRED_EXPANSION = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*:\?[^}]*\}')
IP_SHAPED = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])')
URL_HOST = re.compile(r'https?://([A-Za-z0-9.\-]+)')
HOME_PATH = re.compile(r'/home/([A-Za-z0-9_.\-]+)')
# A key file inside the repository, or the host-driver workaround, never belongs in the project.
FORBIDDEN = re.compile(r'nvlibs|\.api_key|\.pem\b|\.p12\b|id_rsa|\.key\b', re.I)
# In the YAML files only (the prose may link to server/): a mount or secret out of server/.
FORBIDDEN_SOURCE = re.compile(r'server/', re.I)
CREDENTIAL_NAME = re.compile(r'KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE', re.I)
CREDENTIAL_NAME_OK = re.compile(r'_(FILE|DB|PATH)$|_PER_MINUTE$')
LOOPBACK_PUBLISH = re.compile(r'^(127\.0\.0\.1|\$\{BIND_ADDRESS:-127\.0\.0\.1\}):')


def path(name):
    return os.path.join(COMPOSE, name)


def load(name):
    with open(path(name), encoding='utf-8') as f:
        return yaml.safe_load(f)


def read(p):
    with open(p, encoding='utf-8') as f:
        return f.read()


def project_version():
    with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
        return tomllib.load(f)['project']['version']


def env_pairs(service):
    env = service.get('environment') or {}
    if isinstance(env, list):
        return dict(item.partition('=')[::2] for item in env)
    return {k: ('' if v is None else str(v)) for k, v in env.items()}


def gateway_settings():
    """The setting names of server/gateway/config.py, read as text (pydantic need not be
    installed in the app's environment)."""
    names = set(re.findall(r'^    ([a-z_]+)\s*:', read(os.path.join(REPO, 'server', 'gateway',
                                                                   'config.py')), re.M))
    return names - {'model_config'}


def resolve_defaults(text):
    """`${VAR:-default}` becomes `default`; a required `${VAR:?...}` becomes a placeholder."""
    return REQUIRED_EXPANSION.sub('VERSION', DEFAULT_EXPANSION.sub(r'\1', text))


def image_problems(ref):
    """Problems with an image reference once its defaults are expanded: a registry host that is
    not one of the three public ones."""
    resolved = resolve_defaults(ref)
    parts = resolved.split('/')
    if len(parts) > 1 and ('.' in parts[0] or ':' in parts[0] or parts[0] == 'localhost'):
        if parts[0] not in ALLOWED_REGISTRIES:
            return ['registry host not in the allow-list: ' + parts[0]]
    return []


def mount_source_problems(source):
    """A bind-mount or secret source must be a named volume or a relative path."""
    resolved = resolve_defaults(source)
    if '/' not in resolved and not resolved.startswith('.'):
        return []                          # a named volume
    if resolved.startswith(('./', '../')):
        return []
    return ['host path is not relative: ' + resolved]


def address_problems(text):
    """Private, link-local or reserved IP literals (loopback and the unspecified address are
    fine: they name this host)."""
    found = []
    for token in IP_SHAPED.findall(text):
        try:
            ip = ipaddress.ip_address(token)
        except ValueError:
            continue
        if (ip.is_private or ip.is_link_local or ip.is_reserved) and not (
                ip.is_loopback or ip.is_unspecified):
            found.append('private address ' + token)
    return found


def host_problems(text):
    """URL hosts outside the allow-list, and home paths of anyone but the container users."""
    found = []
    for host in URL_HOST.findall(text):
        if host not in ALLOWED_URL_HOSTS and not EXAMPLE_HOST.search(host):
            found.append('URL host not in the allow-list: ' + host)
    for user in HOME_PATH.findall(text):
        if user not in CONTAINER_HOME_USERS:
            found.append('home path of a host user: /home/' + user)
    return found


def exposure_problems(text):
    return address_problems(text) + host_problems(text)


def volume_sources(service):
    for entry in service.get('volumes') or []:
        if isinstance(entry, dict):
            if entry.get('type') == 'bind' or '/' in str(entry.get('source', '')):
                yield str(entry.get('source', ''))
        else:
            yield str(entry).split(':')[0]


class ProjectFilesTests(unittest.TestCase):

    def test_every_file_of_the_project_exists_and_is_yaml(self):
        for name in FILES:
            self.assertTrue(os.path.isfile(path(name)), name)
            self.assertIsInstance(load(name), dict, name)
        for name in ('.env.example', 'README.md'):
            self.assertTrue(os.path.isfile(path(name)), name)

    def test_base_file_has_the_gateway_and_the_backend(self):
        services = load('compose.yaml')['services']
        self.assertTrue({'gateway', 'backend'} <= set(services))

    def test_no_file_names_a_key_file_in_the_repository_or_the_driver_workaround(self):
        for fname in FILES + ('.env.example', 'README.md'):
            for n, line in enumerate(read(path(fname)).splitlines(), 1):
                if line.lstrip().startswith('#'):
                    continue
                self.assertIsNone(FORBIDDEN.search(line), f'{fname}:{n}: {line.strip()}')
                if fname.endswith('.yaml'):
                    self.assertIsNone(FORBIDDEN_SOURCE.search(line),
                                      f'{fname}:{n}: {line.strip()}')

    def test_the_forbidden_pattern_does_catch_what_it_is_meant_to(self):
        for sample in ('- ./server/.api_key:/work/.api_key', '- ./nvlibs:/nvlibs', 'file: ./a.pem'):
            self.assertIsNotNone(FORBIDDEN.search(sample), sample)
        self.assertIsNotNone(FORBIDDEN_SOURCE.search('file: ../../server/keys.db'))
        self.assertIsNone(FORBIDDEN.search('file: ${BACKEND_KEY_FILE:-./secrets/backend-key}'))


class PublicSafetyTests(unittest.TestCase):
    """An allow-list: the project may name only the public registries, relative mount paths,
    loopback publishing, reserved example hosts and the listed URL hosts."""

    def project_texts(self):
        out = {}
        for fname in sorted(os.listdir(COMPOSE)):
            out['deploy/compose/' + fname] = read(os.path.join(COMPOSE, fname))
        job = yaml.safe_load(read(WORKFLOW))['jobs']['compose-smoke']
        out['server.yml compose-smoke'] = '\n'.join(
            [str(job.get('env', ''))] + [str(s.get('run', '')) for s in job['steps']])
        return out

    def test_every_image_registry_is_one_of_the_public_ones_or_absent(self):
        checked = 0
        for name in FILES:
            for svc, body in (load(name).get('services') or {}).items():
                if 'image' in body:
                    checked += 1
                    self.assertEqual(image_problems(body['image']), [], f'{name} {svc}')
        self.assertGreaterEqual(checked, 4)     # the control: images were really read

    def test_the_registry_prefix_in_the_env_example_is_public_or_empty(self):
        for line in read(path('.env.example')).splitlines():
            if line.startswith('IMAGE_PREFIX='):
                value = line.partition('=')[2].strip()
                self.assertEqual(image_problems(value + 'whisper-server:1.0.0'), [], value)
                break
        else:
            self.fail('IMAGE_PREFIX is not in .env.example')

    def test_every_bind_mount_and_secret_source_is_a_named_volume_or_a_relative_path(self):
        seen = 0
        for name in FILES:
            doc = load(name)
            for svc, body in (doc.get('services') or {}).items():
                for source in volume_sources(body):
                    seen += 1
                    self.assertEqual(mount_source_problems(source), [], f'{name} {svc}')
            for secret, body in (doc.get('secrets') or {}).items():
                seen += 1
                self.assertEqual(mount_source_problems(str(body['file'])), [], f'{name} {secret}')
        self.assertGreaterEqual(seen, 5)        # the control

    def test_every_published_host_ip_is_loopback_after_defaults(self):
        seen = 0
        for name in FILES:
            for svc, body in (load(name).get('services') or {}).items():
                for port in body.get('ports') or []:
                    seen += 1
                    self.assertEqual(resolve_defaults(str(port)).split(':')[0], '127.0.0.1',
                                     f'{name} {svc}')
        self.assertGreaterEqual(seen, 1)

    def test_no_private_address_url_host_or_foreign_home_path_in_the_project(self):
        texts = self.project_texts()
        self.assertGreaterEqual(len(texts), 8)
        self.assertTrue(any('127.0.0.1' in t for t in texts.values()))   # the walk read content
        for where, text in texts.items():
            self.assertEqual(exposure_problems(text), [], where)

    def test_the_checkers_do_flag_what_they_are_meant_to(self):
        private = '.'.join(['10', '0', '0', '5'])
        private_b = '.'.join(['192', '168', '1', '9'])
        link_local = '.'.join(['169', '254', '1', '1'])
        self.assertTrue(image_problems('${IMAGE_PREFIX:-registry.example.internal/team/}whisper-server:1'))
        self.assertTrue(image_problems('registry.example.internal/team/whisper-server:1'))
        self.assertTrue(image_problems('registry.example.internal:5000/whisper-server:1'))
        self.assertEqual(image_problems('${IMAGE_PREFIX:-}whisper-server:${V:?x}'), [])
        self.assertEqual(image_problems('${IMAGE_PREFIX:-ghcr.io/example-org/}whisper-server:1'), [])
        self.assertTrue(mount_source_problems('/srv/example/models'))
        self.assertTrue(mount_source_problems('${DIR:-/srv/example}'))
        self.assertTrue(mount_source_problems('~/models'))
        self.assertEqual(mount_source_problems('${DIR:-./models}'), [])
        self.assertEqual(mount_source_problems('keydb'), [])
        for ip in (private, private_b, link_local):
            self.assertTrue(address_problems('host ' + ip + ' x'), ip)
        self.assertEqual(address_problems('127.0.0.1 and 0.0.0.0 and 1.1.1.1 and 0.2.1'), [])
        self.assertTrue(host_problems('http://registry.example.internal/x'))
        self.assertTrue(host_problems('curl https://git.corp.invalid/a'))
        self.assertEqual(host_problems('http://registry.example.org/x http://127.0.0.1:1/'), [])
        self.assertTrue(host_problems('/home/someone/models'))
        self.assertEqual(host_problems('/home/ubuntu/speaches'), [])


class ImageTests(unittest.TestCase):

    def images(self):
        found = []
        for name in FILES:
            for svc, body in (load(name).get('services') or {}).items():
                if 'image' in body:
                    found.append((name, svc, body['image']))
        return found

    def test_every_image_has_an_explicit_tag_that_is_not_latest(self):
        found = self.images()
        self.assertGreaterEqual(len(found), 2)
        for name, svc, image in found:
            ref = image.replace('${IMAGE_PREFIX:-}', '')
            self.assertNotIn('${', ref.split(':', 1)[0], f'{name} {svc}: {image}')
            self.assertIn(':', ref, f'{name} {svc}: {image} has no tag')
            tag = ref.split(':', 1)[1]
            self.assertNotEqual(tag, 'latest', f'{name} {svc}: {image}')
            self.assertTrue(tag, f'{name} {svc}: {image}')
            self.assertTrue(tag.startswith('${WHISPERNIB_VERSION') or re.match(r'^\d', tag),
                            f'{name} {svc}: {image} is not pinned to the release version')

    def test_image_names_are_ours_and_the_registry_is_an_operator_prefix(self):
        for name, svc, image in self.images():
            self.assertTrue(image.startswith('${IMAGE_PREFIX:-}whisper-server'),
                            f'{name} {svc}: {image}')

    def test_the_version_is_required_not_defaulted_to_something_that_drifts(self):
        for name, svc, image in self.images():
            self.assertIn('${WHISPERNIB_VERSION:?', image, f'{name} {svc}: {image}')


class NetworkTests(unittest.TestCase):

    def published(self):
        out = []
        for name in FILES:
            for svc, body in (load(name).get('services') or {}).items():
                for port in body.get('ports') or []:
                    out.append((name, svc, str(port)))
        return out

    def test_every_published_port_is_bound_to_loopback(self):
        ports = self.published()
        self.assertTrue(ports, 'the gateway publishes a port')
        for name, svc, port in ports:
            self.assertRegex(port, LOOPBACK_PUBLISH, f'{name} {svc}: {port}')

    def test_the_bind_address_defaults_to_loopback(self):
        text = read(path('.env.example'))
        self.assertNotRegex(text, r'(?m)^BIND_ADDRESS=(?!127\.0\.0\.1$)')

    def test_only_the_gateway_publishes_a_port(self):
        for name, svc, port in self.published():
            self.assertEqual(svc, 'gateway', f'{name}: {svc} publishes {port}')

    def test_the_backend_sits_on_an_internal_network_only(self):
        base = load('compose.yaml')
        networks = base['services']['backend'].get('networks')
        self.assertEqual(networks, ['private'])
        self.assertTrue(base['networks']['private'].get('internal') is True)
        self.assertIn('private', base['services']['gateway']['networks'])

    def test_the_gateway_reaches_the_backend_by_its_service_name(self):
        env = env_pairs(load('compose.yaml')['services']['gateway'])
        self.assertRegex(env['WHISPERNIB_BACKEND_URL'], r'^http://backend:\d+$')


class SecretTests(unittest.TestCase):

    def services(self):
        for name in FILES:
            for svc, body in (load(name).get('services') or {}).items():
                yield name, svc, body

    def test_a_credential_sounding_variable_is_a_path_never_a_value(self):
        seen = 0
        for name, svc, body in self.services():
            for key, value in env_pairs(body).items():
                seen += 1
                if CREDENTIAL_NAME.search(key):
                    self.assertRegex(key, CREDENTIAL_NAME_OK, f'{name} {svc}: {key}')
                    self.assertNotRegex(value, r'^(wn_|sk-|ghp_)', f'{name} {svc}: {key}')
        self.assertGreater(seen, 5)

    def test_keys_are_compose_secrets_sourced_from_files(self):
        base = load('compose.yaml')
        secrets = base['secrets']
        self.assertIn('backend_key', secrets)
        for name, body in secrets.items():
            self.assertIn('file', body, name)
            self.assertNotIn('environment', body, f'{name}: a secret from the environment')
        for svc in ('gateway', 'backend'):
            self.assertIn('backend_key', base['services'][svc]['secrets'], svc)

    def test_the_key_file_variables_point_into_run_secrets(self):
        base = load('compose.yaml')
        for svc in ('gateway', 'backend'):
            env = env_pairs(base['services'][svc])
            self.assertEqual(env['WHISPERNIB_BACKEND_KEY_FILE'], '/run/secrets/backend_key', svc)

    def test_client_keys_live_in_the_key_store_on_a_named_volume(self):
        base = load('compose.yaml')
        env = env_pairs(base['services']['gateway'])
        self.assertTrue(env['WHISPERNIB_KEY_DB'].startswith('/var/lib/whisper-nib/'))
        mounts = [v for v in base['services']['gateway']['volumes']
                  if str(v).split(':')[1] == '/var/lib/whisper-nib']
        self.assertEqual(len(mounts), 1)
        self.assertIn(mounts[0].split(':')[0], base['volumes'])      # named, not a host path

    def test_no_bind_mount_of_a_host_path_into_the_gateway_or_the_model_cache(self):
        base = load('compose.yaml')
        for svc in ('gateway', 'backend'):
            for v in base['services'][svc].get('volumes') or []:
                source = str(v).split(':')[0]
                self.assertFalse(source.startswith(('.', '/', '~', '$')),
                                 f'{svc}: {v} is a host path, not a named volume')

    def test_the_gateway_is_hardened(self):
        gw = load('compose.yaml')['services']['gateway']
        self.assertTrue(gw.get('read_only'))
        self.assertIn('no-new-privileges:true', gw.get('security_opt', []))
        self.assertEqual(gw.get('cap_drop'), ['ALL'])


class SettingsTests(unittest.TestCase):

    def test_the_settings_reader_does_read_the_settings(self):
        names = gateway_settings()
        self.assertTrue({'backend', 'key_db', 'max_upload_bytes', 'queue_max'} <= names, names)

    def test_every_whispernib_variable_given_to_the_gateway_is_a_real_setting(self):
        names = gateway_settings()
        env = env_pairs(load('compose.yaml')['services']['gateway'])
        given = [k for k in env if k.startswith('WHISPERNIB_')]
        self.assertGreaterEqual(len(given), 8)
        for key in given:
            self.assertIn(key[len('WHISPERNIB_'):].lower(), names, key)

    def test_the_parameters_of_the_deployment_design_are_exposed_by_name(self):
        text = read(path('compose.yaml'))
        for param in ('MAX_CONCURRENT_DECODES', 'QUEUE_MAX', 'MAX_UPLOAD_BYTES', 'PORT',
                      'MODEL_ID', 'IMAGE_VARIANT'):
            self.assertIn('${' + param, text, param)

    def test_the_gateway_default_model_is_the_model_the_setup_service_fetches(self):
        services = load('compose.yaml')['services']
        self.assertIn('${MODEL_ID', env_pairs(services['gateway'])['WHISPERNIB_DEFAULT_MODEL'])
        self.assertIn('${MODEL_ID', env_pairs(services['model-fetch'])['MODEL_ID'])

    def test_the_setup_service_is_not_part_of_a_plain_up(self):
        self.assertEqual(load('compose.yaml')['services']['model-fetch']['profiles'], ['setup'])


class EnvExampleTests(unittest.TestCase):

    def values(self):
        out = {}
        for line in read(path('.env.example')).splitlines():
            if line.strip() and not line.lstrip().startswith('#'):
                key, _, value = line.partition('=')
                out[key.strip()] = value.strip()
        return out

    def test_it_carries_the_release_version(self):
        self.assertEqual(self.values().get('WHISPERNIB_VERSION'), project_version())

    def test_it_supplies_every_variable_the_files_require(self):
        required = set()
        for name in FILES:
            required |= set(re.findall(r'\$\{([A-Z_]+):\?', read(path(name))))
        self.assertTrue({'WHISPERNIB_VERSION', 'MODEL_ID'} <= required, required)
        self.assertLessEqual(required - set(self.values()), set(), 'not in .env.example')

    def test_it_holds_no_credential(self):
        for key, value in self.values().items():
            if CREDENTIAL_NAME.search(key):
                self.assertRegex(key, CREDENTIAL_NAME_OK, key)
            self.assertNotRegex(value, r'^(wn_|sk-|ghp_)', key)

    def test_the_model_revision_is_pinned_to_a_commit(self):
        self.assertRegex(self.values().get('MODEL_REVISION', ''), r'^[0-9a-f]{40}$')


class OverlayTests(unittest.TestCase):

    def devices(self, name):
        backend = load(name)['services']['backend']
        return backend.get('deploy', {}).get('resources', {}).get('reservations', {}).get(
            'devices')

    def test_cuda_reserves_exactly_the_one_gpu_it_is_told_to(self):
        devices = self.devices('compose.cuda.yaml')
        self.assertEqual(len(devices), 1)
        dev = devices[0]
        self.assertEqual(dev['driver'], 'nvidia')
        self.assertEqual(dev['device_ids'], ['${GPU_ID:-0}'])
        self.assertIn('gpu', dev['capabilities'])
        self.assertNotIn('count', dev)      # `count: all` would take every GPU of a shared host

    def test_vulkan_passes_the_render_node_and_the_render_group(self):
        backend = load('compose.vulkan.yaml')['services']['backend']
        self.assertIn('/dev/dri:/dev/dri', backend['devices'])
        self.assertIn('render', [str(g) for g in backend['group_add']])
        self.assertIn('vulkan', backend['image'])

    def test_vulkan_points_the_gateway_at_localai(self):
        env = env_pairs(load('compose.vulkan.yaml')['services']['gateway'])
        self.assertEqual(env['WHISPERNIB_BACKEND'], 'localai')
        self.assertRegex(env['WHISPERNIB_BACKEND_URL'], r'^http://backend:8080$')

    def test_the_cpu_overlay_reserves_no_gpu_and_decodes_on_the_cpu(self):
        self.assertIsNone(self.devices('compose.cpu-ci.yaml'))
        env = env_pairs(load('compose.cpu-ci.yaml')['services']['backend'])
        self.assertEqual(env['WHISPER__INFERENCE_DEVICE'], 'cpu')
        self.assertEqual(env['WHISPER__COMPUTE_TYPE'], 'int8')

    def test_the_cpu_overlay_builds_the_images_from_the_checkout(self):
        services = load('compose.cpu-ci.yaml')['services']
        for svc, dockerfile in (('gateway', 'deploy/images/gateway/Dockerfile'),
                                ('backend', 'deploy/images/cuda/Dockerfile')):
            build = services[svc]['build']
            self.assertEqual(build['context'], '../..')
            self.assertEqual(build['dockerfile'], dockerfile)
            self.assertIn('WHISPERNIB_VERSION', build['args'])

    def test_the_overlays_do_not_publish_or_open_anything_the_base_does_not(self):
        for name in FILES[1:]:
            for svc, body in (load(name).get('services') or {}).items():
                self.assertNotIn('privileged', body, f'{name} {svc}')
                self.assertNotIn('network_mode', body, f'{name} {svc}')


class WorkflowTests(unittest.TestCase):

    def setUp(self):
        self.text = read(WORKFLOW)
        self.workflow = yaml.safe_load(self.text)
        self.job = self.workflow['jobs'].get('compose-smoke')

    def steps_text(self):
        return '\n'.join(str(s.get('run', '')) for s in self.job['steps'])

    def test_the_job_exists_and_runs_on_a_cpu_runner(self):
        self.assertIsNotNone(self.job)
        self.assertEqual(self.job['runs-on'], 'ubuntu-24.04')

    def test_every_action_in_the_workflow_is_pinned_by_commit_sha(self):
        uses = re.findall(r'uses:\s*(\S+)', self.text)
        self.assertGreaterEqual(len(uses), 6)
        for ref in uses:
            self.assertRegex(ref, r'@[0-9a-f]{40}$', ref)

    def test_it_validates_then_brings_up_the_cpu_project(self):
        text = self.steps_text()
        self.assertRegex(text, r'compose[^\n]*-f deploy/compose/compose\.yaml[^\n]*'
                               r'-f deploy/compose/compose\.cpu-ci\.yaml[^\n]*config -q')
        self.assertIn('up -d', text)

    def test_it_issues_a_key_inside_the_gateway_image_into_a_private_file(self):
        text = self.steps_text()
        self.assertIn('gateway.keyctl issue', text)
        self.assertRegex(text, r'umask 077')
        self.assertIn('RUNNER_TEMP', text)

    def test_the_audio_and_the_model_are_pinned(self):
        text = self.steps_text()
        self.assertRegex(text, r'sha256sum -c')
        self.assertIn('59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e', text)
        self.assertRegex(text, r'whisper\.cpp/v\d+\.\d+\.\d+/samples/jfk\.wav')
        self.assertIn('model-fetch', text)

    def test_it_runs_the_contract_suite_and_expects_post_processing(self):
        text = self.steps_text()
        self.assertIn('tools/contract_check.py', text)
        self.assertIn('--expect-capability post_processing', text)
        self.assertIn('--key-file', text)

    def test_it_checks_loopback_binding_and_that_the_backend_is_not_published(self):
        text = self.steps_text()
        self.assertIn('127.0.0.1', text)
        self.assertRegex(text, r'compose[^\n]* port backend')

    def test_it_always_tears_down_with_volumes(self):
        steps = [s for s in self.job['steps'] if 'down -v' in str(s.get('run', ''))]
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].get('if'), 'always()')


@unittest.skipUnless(shutil.which('docker'), 'docker is not installed: compose config not run')
class ComposeConfigTests(unittest.TestCase):

    def run_config(self, files):
        cmd = ['docker', 'compose', '--env-file', path('.env.example')]
        for f in files:
            cmd += ['-f', path(f)]
        return subprocess.run(cmd + ['config', '-q'], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, BACKEND_KEY_FILE='/dev/null'))

    def test_docker_compose_accepts_every_combination_that_ships(self):
        probe = subprocess.run(['docker', 'compose', 'version'], capture_output=True, timeout=30)
        if probe.returncode != 0:
            self.skipTest('the docker compose plugin is not installed: config not run')
        for overlay in ('compose.cuda.yaml', 'compose.vulkan.yaml', 'compose.cpu-ci.yaml'):
            done = self.run_config(['compose.yaml', overlay])
            self.assertEqual(done.returncode, 0, f'{overlay}: {done.stderr}')

    def test_the_base_file_alone_is_a_valid_project(self):
        probe = subprocess.run(['docker', 'compose', 'version'], capture_output=True, timeout=30)
        if probe.returncode != 0:
            self.skipTest('the docker compose plugin is not installed: config not run')
        done = self.run_config(['compose.yaml'])
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_missing_version_is_an_error_not_a_default(self):
        probe = subprocess.run(['docker', 'compose', 'version'], capture_output=True, timeout=30)
        if probe.returncode != 0:
            self.skipTest('the docker compose plugin is not installed: config not run')
        env = {k: v for k, v in os.environ.items() if k != 'WHISPERNIB_VERSION'}
        env['BACKEND_KEY_FILE'] = '/dev/null'
        env['MODEL_ID'] = 'example/model'
        done = subprocess.run(['docker', 'compose', '-f', path('compose.yaml'), 'config', '-q'],
                              capture_output=True, text=True, timeout=60, env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('WHISPERNIB_VERSION', done.stderr)


if __name__ == '__main__':
    unittest.main()
