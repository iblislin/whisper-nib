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

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_compose_static
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import shutil
import subprocess
import sys
import tomllib
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from public_safety_support import (  # noqa: E402
    address_problems, exposure_problems, host_problems, image_problems, mount_source_problems,
    resolve_defaults)

COMPOSE = os.path.join(REPO, 'deploy', 'compose')
WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'server.yml')
FILES = ('compose.yaml', 'compose.cuda.yaml', 'compose.vulkan.yaml', 'compose.cpu-ci.yaml',
         'compose.accounts.yaml', 'compose.traefik.yaml', 'compose.traefik-certs.yaml',
         'compose.otel.yaml', 'compose.aspire.yaml')
# The overlays an operator adds on purpose (#43, #44), and the one service each of them publishes.
OPTIONAL = ('compose.accounts.yaml', 'compose.traefik.yaml', 'compose.traefik-certs.yaml',
            'compose.otel.yaml', 'compose.aspire.yaml')
PUBLISHERS = {('compose.yaml', 'gateway'), ('compose.accounts.yaml', 'accounts'),
              ('compose.traefik.yaml', 'traefik'), ('compose.aspire.yaml', 'aspire-dashboard')}

# A key file inside the repository, or the host-driver workaround, never belongs in the project.
FORBIDDEN = re.compile(r'nvlibs|\.api_key|id_rsa', re.I)
# In the YAML files only, where a mount or a secret would name one: a certificate or key file.
# (The README tells the operator what to put in their own certificate directory.)
FORBIDDEN_CERT = re.compile(r'\.pem\b|\.p12\b|\.key\b', re.I)
# In the YAML files only (the prose may link to server/): a mount or secret out of server/.
FORBIDDEN_SOURCE = re.compile(r'server/', re.I)
CREDENTIAL_NAME = re.compile(r'KEY|SECRET|TOKEN|PASSWORD|PASSPHRASE', re.I)
# Names that count or limit keys, not hold one.
CREDENTIAL_NAME_OK = re.compile(r'_(FILE|DB|PATH)$|_PER_MINUTE$|_KEYS_PER_USER$|_KEY_DAYS$')
LOOPBACK_PUBLISH = re.compile(
    r'^(127\.0\.0\.1|\$\{(BIND_ADDRESS|PROXY_BIND_ADDRESS|DASHBOARD_BIND_ADDRESS):-127\.0\.0\.1\}):')


def path(name):
    return os.path.join(COMPOSE, name)


def load(name):
    return load_path(path(name))


def load_path(full):
    with open(full, encoding='utf-8') as f:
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
                    self.assertIsNone(FORBIDDEN_CERT.search(line), f'{fname}:{n}: {line.strip()}')
                    self.assertIsNone(FORBIDDEN_SOURCE.search(line),
                                      f'{fname}:{n}: {line.strip()}')

    def test_the_forbidden_pattern_does_catch_what_it_is_meant_to(self):
        for sample in ('- ./server/.api_key:/work/.api_key', '- ./nvlibs:/nvlibs'):
            self.assertIsNotNone(FORBIDDEN.search(sample), sample)
        for sample in ('file: ./a.pem', '- ./tls/site.key:/k:ro', 'file: x.p12'):
            self.assertIsNotNone(FORBIDDEN_CERT.search(sample), sample)
        self.assertIsNotNone(FORBIDDEN_SOURCE.search('file: ../../server/keys.db'))
        self.assertIsNone(FORBIDDEN.search('file: ${BACKEND_KEY_FILE:-./secrets/backend-key}'))
        self.assertIsNone(FORBIDDEN_CERT.search('file: ${BACKEND_KEY_FILE:-./secrets/backend-key}'))


class PublicSafetyTests(unittest.TestCase):
    """An allow-list: the project may name only the public registries, relative mount paths,
    loopback publishing, reserved example hosts and the listed URL hosts."""

    def project_texts(self):
        out = {}
        for folder, _dirs, names in sorted(os.walk(COMPOSE)):     # the Collector's file is in otel/
            for fname in sorted(names):
                full = os.path.join(folder, fname)
                out['deploy/compose/' + os.path.relpath(full, COMPOSE)] = read(full)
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

    def all_images(self):
        found = []
        for name in FILES:
            for svc, body in (load(name).get('services') or {}).items():
                if 'image' in body:
                    found.append((name, svc, body['image']))
        return found

    def images(self):
        """Our own images: the third-party one (the HTTPS proxy) has its own tests."""
        return [i for i in self.all_images() if i[2].startswith('${IMAGE_PREFIX:-}')]

    def test_the_only_images_that_are_not_ours_are_the_proxy_and_the_telemetry_pair(self):
        others = [(n, s) for n, s, i in self.all_images() if not i.startswith('${IMAGE_PREFIX:-}')]
        self.assertEqual(sorted(others), [('compose.aspire.yaml', 'aspire-dashboard'),
                                          ('compose.otel.yaml', 'otel-collector'),
                                          ('compose.traefik.yaml', 'traefik')])

    def test_the_account_service_image_is_one_of_ours_at_the_release_version(self):
        images = {s: i for _n, s, i in self.images()}
        self.assertEqual(images['accounts'],
                         '${IMAGE_PREFIX:-}whisper-server-accounts:'
                         '${WHISPERNIB_VERSION:?set WHISPERNIB_VERSION, see .env.example}')

    def test_every_image_has_an_explicit_tag_that_is_not_latest(self):
        found = self.images()
        self.assertGreaterEqual(len(found), 3)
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
        self.assertGreaterEqual(len(self.images()), 3)      # the control: images were read

    def test_the_version_is_required_not_defaulted_to_something_that_drifts(self):
        for name, svc, image in self.images():
            self.assertIn('${WHISPERNIB_VERSION:?', image, f'{name} {svc}: {image}')

    def test_every_image_build_accepts_exactly_a_release_and_a_release_candidate_version(self):
        # #31, #162: the build fails first for a version server/gateway/version.py would refuse
        # at run time, in every image alike. The RUN line that follows `ARG WHISPERNIB_VERSION`
        # is executed as it stands.
        images = sorted(os.listdir(os.path.join(REPO, 'deploy', 'images')))
        images = [n for n in images if os.path.isfile(
            os.path.join(REPO, 'deploy', 'images', n, 'Dockerfile'))]
        self.assertEqual({'gateway', 'accounts', 'cuda', 'vulkan'}, set(images))   # the control
        for image in images:
            with self.subTest(image=image):
                text = read(os.path.join(REPO, 'deploy', 'images', image, 'Dockerfile'))
                match = re.search(r'^ARG WHISPERNIB_VERSION\n(RUN (?:.*\\\n)*.*)', text, re.M)
                self.assertIsNotNone(match, 'no RUN line after ARG WHISPERNIB_VERSION')
                command = match.group(1)[len('RUN '):]

                def accepted(version):
                    env = dict(os.environ, WHISPERNIB_VERSION=version)
                    return subprocess.run(['sh', '-c', command], env=env,
                                          capture_output=True).returncode == 0

                for good in ('0.3.0', '10.20.30', '0.3.0-rc.1', '0.3.0-rc.12'):
                    self.assertTrue(accepted(good), good)
                for bad in ('', '0.3.0-beta', '0.3.0-rc', '0.3.0-rc.', '0.3.0-rc.1x', '0.3.0.1',
                            '0.3', '0.3.x', '0.3.0-', 'v0.3.0', '0.3.0 ', 'latest', 'a0.3.0'):
                    self.assertFalse(accepted(bad), repr(bad))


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
        self.assertNotRegex(text, r'(?m)^(PROXY_)?BIND_ADDRESS=(?!127\.0\.0\.1$)')
        self.assertRegex(text, r'(?m)^BIND_ADDRESS=127\.0\.0\.1$')          # the control
        self.assertRegex(text, r'(?m)^PROXY_BIND_ADDRESS=127\.0\.0\.1$')

    def test_only_the_gateway_the_account_service_and_the_proxy_publish_a_port(self):
        seen = set()
        for name, svc, port in self.published():
            self.assertIn((name, svc), PUBLISHERS, f'{name}: {svc} publishes {port}')
            seen.add((name, svc))
        self.assertEqual(seen, PUBLISHERS)

    def test_each_service_has_its_own_bind_address_variable(self):
        # one variable for both would make the plain-HTTP gateway public the moment the operator
        # opens the proxy to the world
        by_service = {}
        for name, svc, port in self.published():
            by_service.setdefault(svc, set()).add(re.match(r'^\$\{([A-Z_]+):', port).group(1))
        self.assertEqual(by_service, {'gateway': {'BIND_ADDRESS'}, 'accounts': {'BIND_ADDRESS'},
                                      'traefik': {'PROXY_BIND_ADDRESS'},
                                      'aspire-dashboard': {'DASHBOARD_BIND_ADDRESS'}})

    def test_the_proxy_publishes_exactly_the_two_standard_ports(self):
        ports = [p for n, s, p in self.published() if s == 'traefik']
        self.assertEqual(sorted(p.rsplit(':', 1)[1] for p in ports), ['443', '80'])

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

    def test_each_hardware_overlay_names_its_device_for_the_usage_totals(self):
        # #46: the gateway cannot see the backend's device; the overlay that chose the hardware
        # says it, and the value is one the setting accepts
        for overlay, device in (('compose.cuda.yaml', 'cuda'), ('compose.vulkan.yaml', 'vulkan'),
                                ('compose.cpu-ci.yaml', 'cpu')):
            env = env_pairs(load(overlay)['services']['gateway'])
            self.assertEqual(env.get('WHISPERNIB_BACKEND_DEVICE'), device, overlay)
        self.assertNotIn('WHISPERNIB_BACKEND_DEVICE',
                         env_pairs(load('compose.yaml')['services']['gateway']))

    def test_the_parameters_of_the_deployment_design_are_exposed_by_name(self):
        text = read(path('compose.yaml'))
        for param in ('MAX_CONCURRENT_DECODES', 'QUEUE_MAX', 'MAX_UPLOAD_BYTES', 'PORT',
                      'MODEL_ID', 'IMAGE_VARIANT'):
            self.assertIn('${' + param, text, param)

    def test_the_idle_time_of_the_model_is_a_setting_with_the_backends_own_default(self):
        # #41: speaches unloads an idle model after 300 s; naming the setting must not change that
        backend = env_pairs(load('compose.yaml')['services']['backend'])
        self.assertEqual(backend['WHISPER__TTL'], '${MODEL_IDLE_TIMEOUT_S:-300}')
        self.assertRegex(read(path('.env.example')), r'(?m)^MODEL_IDLE_TIMEOUT_S=300$')
        readme = read(path('README.md'))
        for needle in ('### The idle model', '`MODEL_IDLE_TIMEOUT_S`', '| `-1` |'):
            self.assertIn(needle, readme)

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

    def test_the_cpu_overlay_opts_out_of_the_cuda_image_gpu_check_explicitly(self):
        # #30: the CUDA image refuses to start without a CUDA device unless told a CPU run is
        # intended; CI decodes on a CPU runner, so it must say so.
        env = env_pairs(load('compose.cpu-ci.yaml')['services']['backend'])
        self.assertEqual(env.get('WHISPERNIB_ALLOW_CPU'), '1')

    def test_no_gpu_overlay_and_not_the_base_opts_out_of_the_gpu_check(self):
        # The opt-out is for intentional CPU runs only: on a GPU host it would bring the silent
        # CPU fallback back.
        for name in ('compose.yaml', 'compose.cuda.yaml', 'compose.vulkan.yaml'):
            for svc, body in (load(name).get('services') or {}).items():
                self.assertNotIn('WHISPERNIB_ALLOW_CPU', env_pairs(body), f'{name} {svc}')
            self.assertNotIn('WHISPERNIB_ALLOW_CPU', read(path(name)), name)   # not in a comment

    def test_the_readme_documents_the_opt_out_and_the_gpu_check(self):
        text = read(path('README.md'))
        self.assertRegex(text, r'(?m)^## The GPU is not used$')     # entrypoint.sh points here
        for needle in ('WHISPERNIB_ALLOW_CPU', 'whispernib-backend: device=cuda', 'nvidia-smi',
                       'device_cgroup_rules', 'c 195:* rmw', '/proc/devices'):
            self.assertIn(needle, text)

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


def accounts_settings():
    """The setting names of the account service's Settings class (server/accounts/config.py)."""
    text = read(os.path.join(REPO, 'server', 'accounts', 'config.py'))
    body = text[text.index('class Settings'):text.index('\ndef ')]
    return set(re.findall(r'^    ([a-z_]+)\s*:', body, re.M)) - {'model_config'}


def default_of(expression):
    """`${NAME:-default}` -> default (the whole text when it has none)."""
    m = re.fullmatch(r'\$\{[A-Z_]+:-([^}]*)\}(.*)', expression)
    return (m.group(1) + m.group(2)) if m else expression


class AccountsOverlayTests(unittest.TestCase):
    """compose.accounts.yaml (#43): the account service beside the gateway."""

    def setUp(self):
        self.doc = load('compose.accounts.yaml')
        self.svc = self.doc['services']['accounts']
        self.gateway = load('compose.yaml')['services']['gateway']

    def test_the_overlay_adds_the_account_service_and_touches_the_gateway_only_by_one_variable(self):
        self.assertEqual(sorted(self.doc['services']), ['accounts', 'gateway'])
        # #48: the gateway advertises the account service on /health, from the same PUBLIC_URL;
        # that is all this overlay changes about it (and without the overlay nothing is advertised)
        self.assertEqual(self.doc['services']['gateway'], {
            'environment': {'WHISPERNIB_ACCOUNTS_URL': '${PUBLIC_URL:?set PUBLIC_URL, see .env.example}'}})
        self.assertEqual(env_pairs(self.doc['services']['gateway']),
                         {'WHISPERNIB_ACCOUNTS_URL': env_pairs(self.svc)['WHISPERNIB_ACCOUNTS_PUBLIC_URL']})
        self.assertNotIn('WHISPERNIB_ACCOUNTS_URL', env_pairs(self.gateway))

    def test_the_gateway_setting_the_overlay_sets_is_a_real_gateway_setting(self):
        for key in env_pairs(self.doc['services']['gateway']):
            self.assertIn(key[len('WHISPERNIB_'):].lower(), gateway_settings(), key)

    def test_it_shares_the_gateways_key_store_file_on_the_same_named_volume(self):
        env = env_pairs(self.svc)
        self.assertEqual(env['WHISPERNIB_ACCOUNTS_KEY_DB'],
                         env_pairs(self.gateway)['WHISPERNIB_KEY_DB'])
        mount = lambda svc: [v for v in svc['volumes'] if str(v).split(':')[1] == '/var/lib/whisper-nib']
        self.assertEqual(mount(self.svc), mount(self.gateway))
        self.assertEqual(mount(self.svc), ['keydb:/var/lib/whisper-nib'])
        self.assertIn('keydb', self.doc['volumes'])

    def test_every_account_setting_it_sets_is_a_real_setting(self):
        names = accounts_settings()
        self.assertTrue({'public_url', 'providers_file', 'key_db', 'session_secret_file',
                         'max_key_days'} <= names, names)
        given = [k for k in env_pairs(self.svc) if k.startswith('WHISPERNIB_ACCOUNTS_')]
        self.assertGreaterEqual(len(given), 6)
        for key in given:
            self.assertIn(key[len('WHISPERNIB_ACCOUNTS_'):].lower(), names, key)

    def test_the_key_lifetime_settings_keep_unset_distinguishable_from_90(self):
        # #48 decision 7: the service must be able to tell "the operator set MAX_KEY_DAYS" from
        # "nobody did", so Compose passes an EMPTY value by default (not 90) and the example file
        # leaves the line commented out; app keys get their own variable, 180 days by default.
        env = env_pairs(self.svc)
        self.assertEqual(env['WHISPERNIB_ACCOUNTS_MAX_KEY_DAYS'], '${ACCOUNTS_MAX_KEY_DAYS:-}')
        self.assertEqual(env['WHISPERNIB_ACCOUNTS_APP_KEY_DAYS'], '${ACCOUNTS_APP_KEY_DAYS:-180}')
        text = read(path('.env.example'))
        self.assertNotRegex(text, r'(?m)^ACCOUNTS_MAX_KEY_DAYS=')
        self.assertRegex(text, r'(?m)^# ACCOUNTS_MAX_KEY_DAYS=90\b')
        self.assertRegex(text, r'(?m)^ACCOUNTS_APP_KEY_DAYS=180$')

    def test_the_recheck_settings_are_passed_with_the_programs_own_defaults(self):
        # #29: the defaults are written three times (config.py, the overlay, the example file)
        env, example = env_pairs(self.svc), read(path('.env.example'))
        program = read(os.path.join(REPO, 'server', 'accounts', 'config.py'))
        for name, value in (('RECHECK_INTERVAL_MINUTES', '60'), ('RECHECK_GRACE_HOURS', '72'),
                            ('RECHECK_FIRST_SIGN_IN_DAYS', '14')):
            self.assertEqual(env['WHISPERNIB_ACCOUNTS_' + name], '${ACCOUNTS_%s:-%s}' % (name, value))
            self.assertRegex(example, r'(?m)^ACCOUNTS_%s=%s$' % (name, value))
            self.assertIn('%s: float = %s.0' % (name.lower(), value), program)
        # off by default, and the key is a file, never a value
        self.assertEqual(env['WHISPERNIB_ACCOUNTS_TOKEN_KEY_FILE'], '${ACCOUNTS_TOKEN_KEY_FILE:-}')
        self.assertRegex(example, r'(?m)^ACCOUNTS_TOKEN_KEY_FILE=$')

    def test_the_account_service_trusts_the_proxy_service_by_name_and_never_everything(self):
        # #48: the per-client rate limit of the app endpoints must see the real client, so the
        # service believes X-Forwarded-For from the Traefik service (looked up by name: a
        # recreated container gets a new address) and from nothing else. `${NAME-default}` (no
        # colon): unset means the proxy, and setting it to nothing switches the trust off.
        trusted = env_pairs(self.svc)['WHISPERNIB_ACCOUNTS_TRUSTED_PROXIES']
        self.assertEqual(trusted, '${ACCOUNTS_TRUSTED_PROXIES-traefik}')
        self.assertIn('traefik', load('compose.traefik.yaml')['services'])     # the name is real
        for name in ('compose.accounts.yaml', 'compose.traefik.yaml', '.env.example'):
            self.assertNotRegex(read(path(name)), r'(?i)TRUSTED_PROXIES\S*\s*[:=]\s*["\']?[^#\n]*\*')
        self.assertRegex(read(path('.env.example')), r'(?m)^# ACCOUNTS_TRUSTED_PROXIES=traefik$')

    def test_the_public_address_comes_from_the_environment_and_is_required(self):
        value = env_pairs(self.svc)['WHISPERNIB_ACCOUNTS_PUBLIC_URL']
        self.assertTrue(value.startswith('${PUBLIC_URL:?'), value)

    def test_the_provider_list_and_client_secrets_are_files_in_one_read_only_directory(self):
        env = env_pairs(self.svc)
        directory = [v for v in self.svc['volumes'] if str(v).split(':')[0].startswith('${ACCOUNTS_CONFIG_DIR')]
        self.assertEqual(len(directory), 1)
        source, target, mode = directory[0].rsplit(':', 2)
        self.assertEqual((target, mode), ('/etc/whispernib/accounts', 'ro'))
        self.assertEqual(mount_source_problems(source), [])
        self.assertTrue(env['WHISPERNIB_ACCOUNTS_PROVIDERS_FILE'].startswith(target + '/'))
        # no client secret as a value: the provider list names files, never holds a secret
        self.assertFalse([k for k in env if re.search(r'CLIENT|SECRET', k) and not k.endswith('_FILE')])

    def test_the_session_secret_is_a_compose_secret_file(self):
        secret = self.doc['secrets']['accounts_session_secret']
        self.assertEqual(list(secret), ['file'])
        self.assertEqual(self.svc['secrets'], ['accounts_session_secret'])
        self.assertEqual(env_pairs(self.svc)['WHISPERNIB_ACCOUNTS_SESSION_SECRET_FILE'],
                         '/run/secrets/accounts_session_secret')
        self.assertEqual(mount_source_problems(secret['file']), [])

    def test_it_is_hardened_like_the_gateway_and_reaches_the_internet_for_its_provider(self):
        for key in ('read_only', 'cap_drop', 'security_opt', 'tmpfs'):
            self.assertEqual(self.svc.get(key), self.gateway.get(key), key)
        # the identity provider is outside: the service sits on `default`, never on `private`
        self.assertEqual(self.svc['networks'], ['default'])

    def test_it_publishes_on_loopback_unless_told_otherwise(self):
        self.assertEqual(self.svc['ports'], ['${BIND_ADDRESS:-127.0.0.1}:${ACCOUNTS_PORT:-18182}:8002'])
        self.assertRegex(read(path('.env.example')), r'(?m)^ACCOUNTS_PORT=18182$')

    def test_a_private_certificate_authority_is_an_empty_default_not_a_required_setting(self):
        self.assertEqual(env_pairs(self.svc)['SSL_CERT_FILE'], '${ACCOUNTS_CA_FILE:-}')
        self.assertRegex(read(path('.env.example')), r'(?m)^ACCOUNTS_CA_FILE=$')

    def test_its_proxy_labels_name_the_host_and_do_not_depend_on_another_containers_labels(self):
        labels = self.svc['labels']
        self.assertEqual(labels['traefik.http.routers.whisper-accounts.entrypoints'], 'websecure')
        self.assertEqual(labels['traefik.http.routers.whisper-accounts.tls'], 'true')
        self.assertIn('Host(`${PUBLIC_HOST', labels['traefik.http.routers.whisper-accounts.rule'])
        # a middleware named by a router is defined in the same container's labels (a router that
        # names one from another container is briefly "does not exist" while the proxy starts)
        used = labels['traefik.http.routers.whisper-accounts.middlewares']
        self.assertNotIn('@', used)
        self.assertTrue([k for k in labels if k.startswith('traefik.http.middlewares.%s.' % used)])
        # without the proxy overlay these labels must not make the project need its variables
        self.assertNotIn(':?', ' '.join(str(v) for v in labels.values()))


class TelemetryOverlayTests(unittest.TestCase):
    """compose.otel.yaml and compose.aspire.yaml (#44): the gateway's OpenTelemetry, a Collector
    next to it and, optionally, the Aspire Dashboard to look at it. Off unless used."""

    PINNED = (r'\$\{%s:-(%s@sha256:[0-9a-f]{64})\}')

    def setUp(self):
        self.otel = load('compose.otel.yaml')
        self.aspire = load('compose.aspire.yaml')
        self.collector = self.otel['services']['otel-collector']
        self.dashboard = self.aspire['services']['aspire-dashboard']
        self.gateway_env = env_pairs(self.otel['services']['gateway'])

    def test_each_overlay_adds_what_it_says(self):
        self.assertEqual(sorted(self.otel['services']), ['gateway', 'otel-collector'])
        self.assertEqual(list(self.aspire['services']), ['aspire-dashboard'])

    def test_nothing_else_of_the_project_turns_telemetry_on(self):
        for name in FILES:
            if name == 'compose.otel.yaml':
                continue
            for svc, body in (load(name).get('services') or {}).items():
                names = [k for k in env_pairs(body) if k.startswith('OTEL_')]
                self.assertEqual(names, [], f'{name} {svc}')

    def test_the_gateway_exports_all_three_signals_over_http_to_the_collector(self):
        env = self.gateway_env
        for signal in ('TRACES', 'METRICS', 'LOGS'):
            self.assertEqual(env['OTEL_%s_EXPORTER' % signal], 'otlp')
        self.assertEqual(env['OTEL_EXPORTER_OTLP_PROTOCOL'], 'http/protobuf')
        self.assertEqual(env['OTEL_EXPORTER_OTLP_ENDPOINT'], 'http://otel-collector:4318')

    def test_plaintext_to_another_host_is_said_aloud_and_only_here(self):
        # the gateway refuses http:// to a non-loopback host unless this standard variable says
        # the network is private (gateway/telemetry.py)
        self.assertEqual(self.gateway_env['OTEL_EXPORTER_OTLP_INSECURE'], 'true')
        self.assertIn('private', read(path('compose.otel.yaml')))

    def test_what_the_gateway_is_told_the_gateway_accepts(self):
        sys.path.insert(0, os.path.join(REPO, 'server'))
        try:
            from gateway import telemetry
        except ImportError:
            self.skipTest('the gateway module is not importable here')
        env = {k: v for k, v in self.gateway_env.items() if k.startswith('OTEL_')}
        telemetry.validate(env)
        self.assertTrue(telemetry.configured(env))

    def test_the_collector_image_is_pinned_by_version_and_digest_and_can_be_replaced(self):
        m = re.fullmatch(self.PINNED % ('OTEL_COLLECTOR_IMAGE',
                                        r'docker\.io/otel/opentelemetry-collector:\d+\.\d+\.\d+'),
                         self.collector['image'])
        self.assertIsNotNone(m, self.collector['image'])
        self.assertEqual(image_problems(self.collector['image']), [])

    def test_the_dashboard_image_is_pinned_by_version_and_digest_and_can_be_replaced(self):
        m = re.fullmatch(self.PINNED % ('ASPIRE_DASHBOARD_IMAGE',
                                        r'mcr\.microsoft\.com/dotnet/aspire-dashboard:\d+\.\d+\.\d+'),
                         self.dashboard['image'])
        self.assertIsNotNone(m, self.dashboard['image'])
        self.assertEqual(image_problems(self.dashboard['image']), [])

    def test_the_collector_is_reached_only_from_inside_the_project(self):
        self.assertNotIn('ports', self.collector)
        self.assertEqual(self.collector['networks'], ['default'])

    def test_the_collector_needs_to_be_told_where_to_send(self):
        endpoint = env_pairs(self.collector)['OTEL_EXPORTER_OTLP_ENDPOINT']
        self.assertTrue(endpoint.startswith('${OTEL_COLLECTOR_EXPORT_ENDPOINT:?'), endpoint)
        self.assertRegex(read(path('.env.example')), r'(?m)^OTEL_COLLECTOR_EXPORT_ENDPOINT=')

    def test_the_collector_config_is_a_read_only_relative_mount_that_exists(self):
        mounts = self.collector['volumes']
        self.assertEqual(mounts, ['./otel/collector.yaml:/etc/otelcol/collector.yaml:ro'])
        self.assertTrue(os.path.isfile(path('otel/collector.yaml')))
        self.assertEqual(mount_source_problems(mounts[0].split(':')[0]), [])
        self.assertIn('--config=/etc/otelcol/collector.yaml', self.collector['command'])

    def test_the_collector_config_takes_otlp_in_and_one_exporter_out_for_each_signal(self):
        cfg = load_path(path('otel/collector.yaml'))
        self.assertEqual(sorted(cfg['receivers']['otlp']['protocols']), ['grpc', 'http'])
        self.assertEqual(list(cfg['exporters']), ['otlp_http'])
        self.assertEqual(cfg['exporters']['otlp_http']['endpoint'],
                         '${env:OTEL_EXPORTER_OTLP_ENDPOINT}')
        self.assertEqual(sorted(cfg['service']['pipelines']), ['logs', 'metrics', 'traces'])
        for name, pipeline in cfg['service']['pipelines'].items():
            self.assertEqual(pipeline['receivers'], ['otlp'], name)
            self.assertEqual(pipeline['exporters'], ['otlp_http'], name)
            self.assertIn('memory_limiter', pipeline['processors'], name)

    def test_the_collector_config_is_uncompressed_by_default_because_the_dashboard_needs_it(self):
        cfg = load_path(path('otel/collector.yaml'))
        self.assertEqual(cfg['exporters']['otlp_http']['compression'],
                         '${env:OTEL_EXPORTER_OTLP_COMPRESSION:-none}')

    def test_the_compression_set_in_env_reaches_the_collector(self):
        # A variable of .env reaches a container only when the service names it.
        self.assertEqual(env_pairs(self.collector).get('OTEL_EXPORTER_OTLP_COMPRESSION'),
                         '${OTEL_EXPORTER_OTLP_COMPRESSION:-none}')
        self.assertRegex(read(path('.env.example')),
                         r'(?m)^OTEL_EXPORTER_OTLP_COMPRESSION=none$')

    def test_the_collector_config_names_no_credential_and_no_insecure_switch(self):
        text = read(path('otel/collector.yaml'))
        for line in text.splitlines():
            if not line.lstrip().startswith('#'):
                self.assertNotRegex(line, r'(?i)insecure|bearer|password|token')

    def test_the_collector_and_the_dashboard_are_hardened(self):
        for svc in (self.collector, self.dashboard):
            self.assertTrue(svc['read_only'])
            self.assertEqual(svc['cap_drop'], ['ALL'])
            self.assertIn('no-new-privileges:true', svc['security_opt'])
            self.assertNotIn('privileged', svc)

    def test_the_dashboard_ui_is_on_loopback_and_its_otlp_ports_are_not_published(self):
        ports = self.dashboard['ports']
        self.assertEqual(ports, ['${DASHBOARD_BIND_ADDRESS:-127.0.0.1}:${DASHBOARD_PORT:-18888}:18888'])
        self.assertRegex(read(path('.env.example')), r'(?m)^DASHBOARD_BIND_ADDRESS=127\.0\.0\.1$')
        self.assertFalse([p for p in ports if '1888' in p.rsplit(':', 1)[1] and
                          p.rsplit(':', 1)[1] != '18888'])

    def test_the_dashboard_keeps_its_login_and_keeps_nothing_on_disk(self):
        env = env_pairs(self.dashboard)
        self.assertFalse([k for k in env if 'ALLOW_ANONYMOUS' in k], env)
        self.assertNotIn('volumes', self.dashboard)          # in memory only: a restart forgets
        self.assertEqual(self.dashboard['tmpfs'], ['/tmp'])
        self.assertEqual(env['ASPIRE_DASHBOARD_TELEMETRY_OPTOUT'], 'true')

    def test_the_collectors_endpoint_example_is_the_dashboards_otlp_http_port(self):
        text = read(path('.env.example'))
        self.assertRegex(text, r'(?m)^OTEL_COLLECTOR_EXPORT_ENDPOINT=http://aspire-dashboard:18890$')
        self.assertEqual(env_pairs(self.dashboard)['DASHBOARD__OTLP__HTTP__ENDPOINTURL'],
                         'http://+:18890')

    def test_the_readme_documents_it(self):
        text = read(path('README.md'))
        for needle in ('compose.otel.yaml', 'compose.aspire.yaml', 'OTEL_COLLECTOR_EXPORT_ENDPOINT',
                       'Grafana', 'AGPL', 'LGTM', 'OTEL_EXPORTER_OTLP_INSECURE', 'traceparent'):
            self.assertIn(needle, text, needle)


class TraefikTests(unittest.TestCase):
    """compose.traefik.yaml and compose.traefik-certs.yaml (#43): HTTPS in front of both."""

    def setUp(self):
        self.doc = load('compose.traefik.yaml')
        self.svc = self.doc['services']['traefik']
        self.env = env_pairs(self.svc)
        self.gw_labels = self.doc['services']['gateway']['labels']
        self.acc_labels = load('compose.accounts.yaml')['services']['accounts']['labels']

    # ---- the image and what it may do ------------------------------------------------------

    def test_the_proxy_image_is_pinned_by_version_and_digest_and_can_be_replaced(self):
        image = self.svc['image']
        m = re.fullmatch(r'\$\{TRAEFIK_IMAGE:-(docker\.io/library/traefik:v3\.\d+\.\d+@sha256:[0-9a-f]{64})\}',
                         image)
        self.assertIsNotNone(m, image)
        self.assertEqual(image_problems(image), [])
        self.assertNotIn('latest', image)

    def test_the_dashboard_and_the_api_are_off_and_nothing_publishes_their_port(self):
        self.assertEqual(self.env['TRAEFIK_API'], 'false')
        self.assertEqual(self.env['TRAEFIK_API_DASHBOARD'], 'false')
        text = read(path('compose.traefik.yaml'))
        self.assertNotRegex(text, r'(?i)insecure|--api\b|8080:|accesslog')
        self.assertFalse([p for p in self.svc['ports'] if '8080' in p])

    def test_it_reads_routes_only_from_labels_of_containers_that_ask_for_it(self):
        self.assertEqual(self.env['TRAEFIK_PROVIDERS_DOCKER'], 'true')
        self.assertEqual(self.env['TRAEFIK_PROVIDERS_DOCKER_EXPOSEDBYDEFAULT'], 'false')
        for labels in (self.gw_labels, self.acc_labels):
            self.assertEqual(labels['traefik.enable'], 'true')

    def test_the_docker_socket_is_the_only_host_path_and_it_is_read_only(self):
        sockets = [v for v in self.svc['volumes'] if str(v).startswith('/')]
        self.assertEqual(sockets, ['/var/run/docker.sock:/var/run/docker.sock:ro'])
        for v in self.svc['volumes']:
            self.assertEqual(mount_source_problems(str(v).split(':')[0]), [], v)

    def test_it_is_hardened_and_keeps_only_the_capability_to_bind_low_ports(self):
        self.assertTrue(self.svc['read_only'])
        self.assertEqual(self.svc['cap_drop'], ['ALL'])
        self.assertEqual(self.svc['cap_add'], ['NET_BIND_SERVICE'])
        self.assertIn('no-new-privileges:true', self.svc['security_opt'])
        self.assertNotIn('privileged', self.svc)

    def test_it_is_on_the_default_network_only_so_the_backend_stays_unreachable_by_it(self):
        self.assertEqual(self.svc['networks'], ['default'])
        # and the overlay does not move the gateway or the backend onto another network
        self.assertNotIn('networks', self.doc['services']['gateway'])
        self.assertNotIn('backend', self.doc['services'])

    def test_telemetry_is_off(self):
        self.assertEqual(self.env['TRAEFIK_GLOBAL_CHECKNEWVERSION'], 'false')
        self.assertEqual(self.env['TRAEFIK_GLOBAL_SENDANONYMOUSUSAGE'], 'false')

    def test_headers_that_alias_another_header_are_dropped(self):
        self.assertEqual(self.env['TRAEFIK_GLOBAL_ALIASHEADERSSTRATEGY'], 'delete')

    # ---- certificates ----------------------------------------------------------------------

    def test_http_is_redirected_to_https(self):
        self.assertEqual(self.env['TRAEFIK_ENTRYPOINTS_WEB_HTTP_REDIRECTIONS_ENTRYPOINT_TO'],
                         'websecure')
        self.assertEqual(self.env['TRAEFIK_ENTRYPOINTS_WEB_HTTP_REDIRECTIONS_ENTRYPOINT_SCHEME'],
                         'https')

    def test_acme_is_the_default_with_its_account_on_a_volume(self):
        prefix = 'TRAEFIK_CERTIFICATESRESOLVERS_LETSENCRYPT_ACME_'
        self.assertEqual(self.env[prefix + 'TLSCHALLENGE'], 'true')
        self.assertTrue(self.env[prefix + 'STORAGE'].startswith('/acme/'))
        self.assertIn('acme:/acme', self.svc['volumes'])
        self.assertIn('acme', self.doc['volumes'])
        self.assertEqual(self.env[prefix + 'EMAIL'], '${ACME_EMAIL:-}')
        self.assertEqual(exposure_problems(self.env[prefix + 'CASERVER']), [])
        self.assertEqual(default_of(self.env[prefix + 'CASERVER']),
                         'https://acme-v02.api.letsencrypt.org/directory')

    def test_both_routers_use_the_resolver_variable_and_an_empty_value_means_none(self):
        # `${NAME-default}` (no colon): the default applies only when the variable is unset, so
        # setting it to nothing in .env switches ACME off (compose.traefik-certs.yaml)
        for labels, router in ((self.gw_labels, 'whisper-gateway'),
                               (self.acc_labels, 'whisper-accounts')):
            self.assertEqual(labels['traefik.http.routers.%s.tls.certresolver' % router],
                             '${PROXY_CERT_RESOLVER-letsencrypt}')
        self.assertNotRegex(read(path('.env.example')), r'(?m)^PROXY_CERT_RESOLVER=')   # ACME by default
        self.assertIn('# PROXY_CERT_RESOLVER=letsencrypt', read(path('.env.example')))

    def test_the_provided_certificate_overlay_adds_a_read_only_directory_and_nothing_else(self):
        doc = load('compose.traefik-certs.yaml')
        self.assertEqual(list(doc), ['services'])
        self.assertEqual(list(doc['services']), ['traefik'])
        svc = doc['services']['traefik']
        self.assertEqual(set(svc), {'environment', 'volumes'})
        self.assertEqual(svc['volumes'], ['${PROXY_CERTS_DIR:-./secrets/proxy-certs}:/certs:ro'])
        self.assertEqual(env_pairs(svc)['TRAEFIK_PROVIDERS_FILE_DIRECTORY'], '/certs')
        self.assertEqual(mount_source_problems(svc['volumes'][0].rsplit(':', 2)[0]), [])
        self.assertRegex(read(path('.env.example')), r'PROXY_CERTS_DIR|compose\.traefik-certs')
        # the proxy has no capability to read other users' files: both places that tell the
        # operator about the files say they must belong to root
        self.assertIn('owned by root', read(path('README.md')).replace('**', ''))
        self.assertIn('own the files by root', read(path('compose.traefik-certs.yaml')))

    # ---- routing ---------------------------------------------------------------------------

    def test_the_gateway_answers_the_api_paths_and_the_account_service_the_rest(self):
        rule = self.gw_labels['traefik.http.routers.whisper-gateway.rule']
        for needle in ('Host(`${PUBLIC_HOST:?', 'PathPrefix(`/v1`)', 'Path(`/health`)'):
            self.assertIn(needle, rule)
        self.assertEqual(self.acc_labels['traefik.http.routers.whisper-accounts.rule'][:5], 'Host(')
        self.assertNotIn('PathPrefix', self.acc_labels['traefik.http.routers.whisper-accounts.rule'])
        self.assertGreater(int(self.gw_labels['traefik.http.routers.whisper-gateway.priority']),
                           int(self.acc_labels['traefik.http.routers.whisper-accounts.priority']))

    def test_routes_use_the_tls_entry_point_only_and_reach_the_container_port(self):
        for labels, router, port in ((self.gw_labels, 'whisper-gateway', '8000'),
                                     (self.acc_labels, 'whisper-accounts', '8002')):
            self.assertEqual(labels['traefik.http.routers.%s.entrypoints' % router], 'websecure')
            self.assertEqual(labels['traefik.http.routers.%s.tls' % router], 'true')
            self.assertEqual(labels['traefik.http.services.%s.loadbalancer.server.port' % router], port)
            self.assertEqual(labels['traefik.docker.network'], '${COMPOSE_PROJECT_NAME}_default')

    def test_the_gateway_container_port_is_the_one_the_gateway_listens_on(self):
        self.assertIn('8000', load('compose.yaml')['services']['gateway']['ports'][0].rsplit(':', 1)[1])

    # ---- the numbers ---------------------------------------------------------------------

    def env_defaults(self):
        out = {}
        for line in read(path('.env.example')).splitlines():
            if line.strip() and not line.lstrip().startswith('#'):
                key, _, value = line.partition('=')
                out[key.strip()] = value.strip()
        return out

    def test_the_body_limit_is_above_the_gateways_upload_cap_plus_its_form_allowance(self):
        text = read(os.path.join(REPO, 'server', 'gateway', 'app.py'))
        m = re.search(r'^BODY_ALLOWANCE_BYTES = (\d+) \* (\d+)', text, re.M)
        allowance = int(m.group(1)) * int(m.group(2))
        cap = int(self.env_defaults()['MAX_UPLOAD_BYTES'])
        self.assertEqual(cap, 25 * 1024 * 1024)
        label = self.gw_labels['traefik.http.middlewares.whisper-upload-limit.buffering.maxrequestbodybytes']
        limit = int(default_of(label))
        self.assertGreater(limit, cap + allowance)        # the gateway, not the proxy, refuses
        self.assertEqual(limit, cap + allowance + 1024 * 1024)
        self.assertEqual(int(self.env_defaults()['PROXY_MAX_BODY_BYTES']), limit)
        self.assertIn('${PROXY_MAX_BODY_BYTES:-', label)
        self.assertEqual(self.gw_labels['traefik.http.routers.whisper-gateway.middlewares'],
                         'whisper-upload-limit')

    def test_the_timeouts_are_above_the_queue_wait_plus_the_decode_bound(self):
        defaults = self.env_defaults()
        gateway_text = read(os.path.join(REPO, 'server', 'gateway', 'config.py'))
        queue = float(re.search(r'queue_timeout_s: float = Field\(([\d.]+)', gateway_text).group(1))
        decode = float(re.search(r'request_timeout_s: float = ([\d.]+)', gateway_text).group(1))
        self.assertEqual((queue, decode), (60.0, 300.0))
        # what the project actually hands the gateway agrees with those defaults
        gw = env_pairs(load('compose.yaml')['services']['gateway'])
        self.assertEqual(default_of(gw['WHISPERNIB_QUEUE_TIMEOUT_S']), '60')
        self.assertEqual(default_of(gw['WHISPERNIB_REQUEST_TIMEOUT_S']), '300')
        self.assertEqual(defaults['REQUEST_TIMEOUT_S'], '300')
        timeout = int(defaults['PROXY_TIMEOUT_S'])
        self.assertGreater(timeout, queue + decode)
        self.assertEqual(timeout, queue + decode + 60)
        names = ('TRAEFIK_ENTRYPOINTS_WEBSECURE_TRANSPORT_RESPONDINGTIMEOUTS_READTIMEOUT',
                 'TRAEFIK_ENTRYPOINTS_WEBSECURE_TRANSPORT_RESPONDINGTIMEOUTS_WRITETIMEOUT',
                 'TRAEFIK_SERVERSTRANSPORT_FORWARDINGTIMEOUTS_RESPONSEHEADERTIMEOUT')
        for name in names:
            self.assertEqual(self.env[name], '${PROXY_TIMEOUT_S:-%d}s' % timeout, name)

    def test_the_readme_documents_the_numbers(self):
        text = read(path('README.md'))
        for needle in ('PROXY_MAX_BODY_BYTES', '28311552', 'PROXY_TIMEOUT_S', '420', '360',
                       'MAX_UPLOAD_BYTES', 'QUEUE_TIMEOUT_S', 'REQUEST_TIMEOUT_S'):
            self.assertIn(needle, text, needle)

    def test_every_variable_the_optional_overlays_read_is_in_the_env_example(self):
        text = read(path('.env.example'))
        names = set()
        for name in OPTIONAL:
            names |= set(re.findall(r'\$\{([A-Z_]+)(?::?[-?])', read(path(name))))
        names -= {'COMPOSE_PROJECT_NAME', 'TRAEFIK_IMAGE', 'IMAGE_PREFIX', 'WHISPERNIB_VERSION',
                  'OTEL_COLLECTOR_IMAGE', 'ASPIRE_DASHBOARD_IMAGE'}
        self.assertGreaterEqual(len(names), 12)           # the control: variables were read
        for name in sorted(names):
            self.assertRegex(text, r'(?m)^(# )?%s=' % name, name)

    def test_the_example_host_and_public_url_agree_and_are_reserved_names(self):
        values = self.env_defaults()
        self.assertEqual(values['PUBLIC_URL'], 'https://' + values['PUBLIC_HOST'])
        self.assertRegex(values['PUBLIC_HOST'], r'\.example\.com$')


class WorkflowTests(unittest.TestCase):

    def setUp(self):
        self.text = read(WORKFLOW)
        self.workflow = yaml.safe_load(self.text)
        self.job = self.workflow['jobs'].get('compose-smoke')

    def test_the_images_job_cpu_smoke_of_the_cuda_image_opts_out_of_the_gpu_check(self):
        # #30: it runs the CUDA image with `docker run` on a CPU runner, which the image now
        # refuses unless a CPU run is declared intended.
        steps = self.workflow['jobs']['images']['steps']
        smoke = next(s for s in steps if 'Smoke test (CUDA backend' in s.get('name', ''))
        self.assertIn('-e WHISPERNIB_ALLOW_CPU=1', smoke['run'])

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

    # ---- the account service and the proxy (#43) -------------------------------------------

    def step_named(self, needle):
        found = [s for s in self.job['steps'] if needle in s.get('name', '')]
        self.assertEqual(len(found), 1, needle)
        return found[0]['run']

    def test_the_images_job_builds_and_smoke_tests_the_account_service_image(self):
        images = self.workflow['jobs']['images']
        self.assertEqual(sorted(images['strategy']['matrix']['image']),
                         ['accounts', 'cuda', 'gateway', 'vulkan'])
        build = next(s for s in images['steps'] if s.get('name') == 'Build')['run']
        self.assertIn('accounts) tag="whisper-server-accounts:${version}"', build)
        smoke = next(s for s in images['steps'] if 'Smoke test (account service)' in s.get('name', ''))
        self.assertEqual(smoke['if'], "matrix.image == 'accounts'")
        for needle in ('id -u', '10001', 'import accounts.app', 'fomantic.css', '/licenses/NOTICE',
                       'public_url'):
            self.assertIn(needle, smoke['run'], needle)
        # the big GPU bases need the disk cleanup, the small images do not
        free = next(s for s in images['steps'] if s.get('name') == 'Free disk space')
        self.assertEqual(free['if'], "matrix.image == 'cuda' || matrix.image == 'vulkan'")

    def test_it_validates_every_optional_overlay_combination(self):
        text = self.step_named('Validate the optional overlays')
        for combo in ('compose.accounts.yaml config -q',
                      'compose.traefik.yaml config -q',
                      'compose.traefik.yaml -f deploy/compose/compose.traefik-certs.yaml config -q'):
            self.assertIn(combo, text, combo)

    def test_it_builds_the_account_image_and_puts_the_fake_provider_on_the_project_network(self):
        text = self.step_named('Build the account service image') \
            + self.step_named('Start the fake identity provider')
        self.assertIn('deploy/images/accounts/Dockerfile', text)
        self.assertIn('whisper-server-accounts:$WHISPERNIB_VERSION', text)
        self.assertIn('/tests/accounts_fake_idp_server.py', text)
        self.assertIn('--network whisper-ci_default', text)
        self.assertIn('--network-alias fake-idp', text)
        # published on loopback only: the provider approves every sign-in
        self.assertIn('-p 127.0.0.1:18443:8443', text)
        self.assertIn('compose.accounts.yaml', text)
        self.assertIn('ACCOUNTS_CA_FILE', text)
        self.assertIn('PUBLIC_URL=http://127.0.0.1:18182', text)

    def test_the_provider_list_gates_on_a_claim_and_names_its_secret_as_a_file(self):
        text = self.step_named('Build the account service image')
        self.assertIn('client_secret_file: idp-client-secret', text)
        self.assertRegex(text, r'gate:\s*\n\s*- \{claim: tid, equals: ci-tenant\}')

    def test_it_signs_in_issues_a_key_on_the_page_and_uses_it_at_the_gateway(self):
        text = self.step_named('Sign in, issue a key')
        for needle in ('/login/fake', '/callback/fake', 'name="csrf"', '-X POST "$site/keys"',
                       'wn_[A-Za-z0-9_-]{43}', 'portal-key', 'tools/contract_check.py',
                       '--key-file "$RUNNER_TEMP/portal-key"', 'umask 077'):
            self.assertIn(needle, text, needle)
        # the same gateway refuses no key and a made-up key
        self.assertIn('"$none" = 401', text)
        self.assertIn('"$fake" = 401', text)
        self.assertIn('"$real" = 200', text)

    def test_the_issued_key_is_never_printed(self):
        text = self.step_named('Sign in, issue a key')
        for line in text.splitlines():
            if 'portal-key' in line and ('echo' in line or 'printf' in line):
                self.assertIn('wc -c', line, line)         # only its length may be echoed
        self.assertNotRegex(text, r'cat "\$RUNNER_TEMP/portal-key"\s*$', 'the key is cat-ed alone')
        self.assertNotIn('set -x', text)

    def test_it_checks_the_proxy_routes_redirect_no_dashboard_and_both_body_limits(self):
        text = self.step_named('HTTPS front (Traefik')
        for needle in ('compose.traefik.yaml', 'compose.traefik-certs.yaml', 'PROXY_CERT_RESOLVER=',
                       '/dashboard/', '/api/rawdata', '= 301', 'upload_too_large',
                       'over-gateway.bin', 'over-proxy.bin', '/v1/audio/transcriptions',
                       '/static/fomantic/fomantic.css', 'healthy'):
            self.assertIn(needle, text, needle)

    def test_the_test_data_for_the_body_limits_straddles_the_documented_numbers(self):
        text = self.step_named('HTTPS front (Traefik')
        sizes = {m.group(2): int(m.group(1)) for m in
                 re.finditer(r'head -c (\d+) /dev/zero > "\$RUNNER_TEMP/(over-[a-z]+)\.bin"', text)}
        env = {}
        for line in read(path('.env.example')).splitlines():
            if re.match(r'^[A-Z_]+=', line):
                k, _, v = line.partition('=')
                env[k] = v
        # over the gateway's cap, under the proxy's limit; and over the proxy's limit
        self.assertGreater(sizes['over-gateway'], int(env['MAX_UPLOAD_BYTES']))
        self.assertLess(sizes['over-gateway'], int(env['PROXY_MAX_BODY_BYTES']))
        self.assertGreater(sizes['over-proxy'], int(env['PROXY_MAX_BODY_BYTES']))

    def test_the_throwaway_provider_is_removed_before_the_network_goes(self):
        steps = [s for s in self.job['steps'] if 'down -v' in str(s.get('run', ''))]
        run = steps[0]['run']
        self.assertLess(run.index('docker rm -f fake-idp'), run.index('docker compose down -v'))

    def test_the_failure_logs_include_the_new_services(self):
        step = next(s for s in self.job['steps'] if s.get('name') == 'Container logs on failure')
        for needle in ('accounts', 'traefik', 'fake-idp'):
            self.assertIn(needle, step['run'], needle)

    def test_the_fake_provider_server_is_a_real_file_and_never_listens_in_production_files(self):
        self.assertTrue(os.path.isfile(os.path.join(REPO, 'tests', 'accounts_fake_idp_server.py')))
        checked = 0
        for name in sorted(os.listdir(COMPOSE)):
            if name.endswith('.yaml') or name == '.env.example':     # the README may describe it
                self.assertNotIn('accounts_fake_idp', read(os.path.join(COMPOSE, name)), name)
                checked += 1
        self.assertGreaterEqual(checked, 8)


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

    def test_docker_compose_accepts_the_optional_overlays_in_every_combination(self):
        probe = subprocess.run(['docker', 'compose', 'version'], capture_output=True, timeout=30)
        if probe.returncode != 0:
            self.skipTest('the docker compose plugin is not installed: config not run')
        combos = (['compose.accounts.yaml'], ['compose.traefik.yaml'],
                  ['compose.accounts.yaml', 'compose.traefik.yaml'],
                  ['compose.accounts.yaml', 'compose.traefik.yaml', 'compose.traefik-certs.yaml'],
                  ['compose.otel.yaml'], ['compose.otel.yaml', 'compose.aspire.yaml'],
                  ['compose.accounts.yaml', 'compose.traefik.yaml', 'compose.otel.yaml',
                   'compose.aspire.yaml'])
        for combo in combos:
            done = self.run_config(['compose.yaml', 'compose.cuda.yaml'] + combo)
            self.assertEqual(done.returncode, 0, f'{combo}: {done.stderr}')
        # the Collector has nowhere to send until the operator says where
        env = {k: v for k, v in os.environ.items() if k != 'OTEL_COLLECTOR_EXPORT_ENDPOINT'}
        env['BACKEND_KEY_FILE'] = '/dev/null'
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            empty_env = os.path.join(tmp, 'env')
            with open(empty_env, 'w', encoding='utf-8') as f:
                f.write('WHISPERNIB_VERSION=0.3.0\nMODEL_ID=example/model\n'
                        'MODEL_REVISION=0123456789abcdef0123456789abcdef01234567\n')
            done = subprocess.run(['docker', 'compose', '--env-file', empty_env,
                                   '-f', path('compose.yaml'), '-f', path('compose.otel.yaml'),
                                   'config', '-q'], capture_output=True, text=True, timeout=60,
                                  env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('OTEL_COLLECTOR_EXPORT_ENDPOINT', done.stderr)
        # the proxy overlay needs the host name it routes; without it the project is refused
        env = dict(os.environ, BACKEND_KEY_FILE='/dev/null')
        env_file = os.path.join(os.path.dirname(path('.env.example')), '.env.example')
        text = ''.join(l for l in read(env_file).splitlines(True) if not l.startswith('PUBLIC_HOST='))
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            without = os.path.join(tmp, 'env')
            with open(without, 'w', encoding='utf-8') as f:
                f.write(text)
            done = subprocess.run(['docker', 'compose', '--env-file', without,
                                   '-f', path('compose.yaml'), '-f', path('compose.traefik.yaml'),
                                   'config', '-q'], capture_output=True, text=True, timeout=60,
                                  env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('PUBLIC_HOST', done.stderr)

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
        # Compose names the missing variables in no fixed order (in 25 local runs, 25 of the 100
        # error lines named the model revision and 75 the version; a CI run failed on that, #239):
        # with the revision set, the version is the only one missing and every message names it.
        env['MODEL_REVISION'] = '0123456789abcdef0123456789abcdef01234567'
        done = subprocess.run(['docker', 'compose', '-f', path('compose.yaml'), 'config', '-q'],
                              capture_output=True, text=True, timeout=60, env=env)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('WHISPERNIB_VERSION', done.stderr)


if __name__ == '__main__':
    unittest.main()
