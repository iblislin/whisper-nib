# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Static checks of the server images' definitions (#21, server plan Task 17): they parse the
Dockerfiles under deploy/images/ and need no Docker. What they pin:

  - every FROM names its base by digest, through the BASE_REGISTRY-style build argument, whose
    default is a public registry (a mirror is a build-time choice, never a committed host name);
  - the image ends as a non-root numeric user, and says which release it is;
  - nothing a published image must never hold is copied in (host driver libraries, key files,
    weights), and /licenses is populated;
  - no internal host name, private address or home path appears in any file of deploy/images/;
  - each Dockerfile's COPY sources are all allowed by its Dockerfile.dockerignore allow-list;
  - the CUDA image's entrypoint wrapper turns a key file into the backend's API_KEY and never
    prints it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_images_static
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tests'))
import public_safety_support as safety  # noqa: E402

IMAGES = os.path.join(REPO, 'deploy', 'images')
NAMES = ('gateway', 'accounts', 'cuda', 'vulkan')
PUBLIC_REGISTRIES = ('docker.io', 'ghcr.io', 'quay.io')

# Never copied into an image: the host's driver libraries (server/README.md: proprietary, tied to
# one driver version), key files, secrets, model weights.
FORBIDDEN_COPY = re.compile(
    r'nvlibs|\.api_key|\.env\b|\.key\b|\.pem\b|\.p12\b|id_rsa|\.bin\b|\.gguf\b|\.ggml\b|'
    r'\.safetensors\b|\.onnx\b|\.pt\b|\.pth\b|hf-cache|/models/', re.I)

# Public-safety is an ALLOW-list (tests/public_safety_support.py): registries, mount and COPY sources,
# IP literals, URL hosts and home paths may only be what that module lists. No deny-list of
# internal names lives here, because spelling them out would publish them.
# The licence notices under licenses/ are third-party texts with their own links; they are held to
# the address and home-path rules but not to the URL-host list.
NOTICE_DIR = 'licenses'


def dockerfile(name):
    return os.path.join(IMAGES, name, 'Dockerfile')


def instructions(path):
    """The Dockerfile's instructions as (KEYWORD, rest) with continuation lines joined and
    comments dropped."""
    with open(path, encoding='utf-8') as f:
        raw = f.read().splitlines()
    out, buf = [], ''
    for line in raw:
        if not buf and (not line.strip() or line.lstrip().startswith('#')):
            continue
        if buf and line.lstrip().startswith('#'):
            continue
        if line.rstrip().endswith('\\'):
            buf += line.rstrip()[:-1] + ' '
            continue
        buf += line
        keyword, _, rest = buf.strip().partition(' ')
        out.append((keyword.upper(), rest.strip()))
        buf = ''
    return out


def allow_list(path):
    with open(path, encoding='utf-8') as f:
        lines = [x.strip() for x in f if x.strip() and not x.strip().startswith('#')]
    return lines


class DockerfileStaticTests(unittest.TestCase):

    def test_all_definitions_exist(self):
        for name in NAMES:
            self.assertTrue(os.path.isfile(dockerfile(name)), name)

    def test_every_from_is_digest_pinned_and_prefixed_by_a_registry_argument(self):
        for name in NAMES:
            froms = [rest for kw, rest in instructions(dockerfile(name)) if kw == 'FROM']
            self.assertTrue(froms, name)
            for rest in froms:
                image = rest.split()[0]
                self.assertRegex(image, r'^\$\{[A-Z_]*REGISTRY\}/[^@\s]+@sha256:[0-9a-f]{64}$',
                                 f'{name}: {rest}')

    def test_registry_arguments_default_to_public_registries(self):
        for name in NAMES:
            ins = instructions(dockerfile(name))
            args = {}
            for kw, rest in ins:
                if kw == 'ARG' and '=' in rest:
                    k, _, v = rest.partition('=')
                    args[k] = v
            self.assertIn('BASE_REGISTRY', args, name)
            for k, v in args.items():
                if k.endswith('REGISTRY'):
                    self.assertIn(v, PUBLIC_REGISTRIES, f'{name}: {k}={v}')

    def test_base_registry_argument_is_declared_before_the_first_from(self):
        for name in NAMES:
            ins = instructions(dockerfile(name))
            first_from = next(i for i, (kw, _) in enumerate(ins) if kw == 'FROM')
            self.assertTrue(any(kw == 'ARG' and rest.startswith('BASE_REGISTRY=')
                                for kw, rest in ins[:first_from]), name)

    def test_the_last_user_is_a_non_root_numeric_uid(self):
        for name in NAMES:
            users = [rest for kw, rest in instructions(dockerfile(name)) if kw == 'USER']
            self.assertTrue(users, name)
            uid = users[-1].split(':')[0]
            self.assertRegex(uid, r'^\d+$', f'{name}: USER {users[-1]} is not numeric')
            self.assertNotEqual(int(uid), 0, name)

    def test_the_release_version_is_required_and_labelled(self):
        for name in NAMES:
            ins = instructions(dockerfile(name))
            self.assertTrue(any(kw == 'ARG' and rest == 'WHISPERNIB_VERSION' for kw, rest in ins),
                            f'{name}: ARG WHISPERNIB_VERSION without a default is missing')
            labels = ' '.join(rest for kw, rest in ins if kw == 'LABEL')
            self.assertIn('org.opencontainers.image.version="${WHISPERNIB_VERSION}"', labels, name)

    def test_nothing_forbidden_is_copied_in(self):
        for name in NAMES:
            for kw, rest in instructions(dockerfile(name)):
                if kw in ('COPY', 'ADD'):
                    self.assertIsNone(FORBIDDEN_COPY.search(rest), f'{name}: {kw} {rest}')

    def test_licenses_folder_is_populated(self):
        for name in NAMES:
            body = ' '.join(rest for _, rest in instructions(dockerfile(name)))
            self.assertIn('/licenses', body, name)
            copied = [rest for kw, rest in instructions(dockerfile(name))
                      if kw == 'COPY' and rest.split()[-1].startswith('/licenses')]
            self.assertTrue(copied, f'{name}: no COPY into /licenses')

    def test_nvidia_runtime_notice_is_collected_for_the_cuda_image(self):
        body = ' '.join(rest for _, rest in instructions(dockerfile('cuda')))
        self.assertIn('/usr/share/doc/', body)     # the base's per-package copyright files
        notices = os.path.join(IMAGES, 'cuda', 'licenses')
        names = os.listdir(notices)
        self.assertIn('THIRD-PARTY.md', names)
        with open(os.path.join(notices, 'THIRD-PARTY.md'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('NVIDIA', text)
        self.assertIn('ffmpeg', text)

    def test_only_allowed_addresses_hosts_and_home_paths_in_any_image_file(self):
        checked = 0
        for root, _dirs, files in os.walk(IMAGES):
            for fname in files:
                path = os.path.join(root, fname)
                with open(path, encoding='utf-8') as f:
                    text = f.read()
                where = os.path.relpath(path, REPO)
                if NOTICE_DIR in os.path.relpath(path, IMAGES).split(os.sep):
                    problems = safety.address_problems(text) + [
                        p for p in safety.host_problems(text) if p.startswith('home path')]
                else:
                    problems = safety.exposure_problems(text)
                self.assertEqual(problems, [], where)
                checked += 1
        self.assertGreaterEqual(checked, 9)   # the control: the walk really read the files

    def test_every_registry_a_dockerfile_names_is_a_public_one(self):
        seen = 0
        for name in NAMES:
            for kw, rest in instructions(dockerfile(name)):
                if kw == 'FROM':
                    image = rest.split()[0]
                    self.assertEqual(safety.image_problems(image), [], f'{name}: {image}')
                    seen += 1
                if kw == 'ARG' and '=' in rest and rest.split('=')[0].endswith('REGISTRY'):
                    value = rest.partition('=')[2]
                    self.assertEqual(safety.registry_problems(value), [], f'{name}: {rest}')
                    seen += 1
        self.assertGreaterEqual(seen, 5)      # the control: FROM and ARG lines were read

    def test_every_copy_source_is_a_relative_path(self):
        seen = 0
        for name in NAMES:
            for kw, rest in instructions(dockerfile(name)):
                if kw != 'COPY' or '--from=' in rest:
                    continue
                words = [w for w in rest.split() if not w.startswith('--')]
                for src in words[:-1]:
                    seen += 1
                    self.assertEqual(safety.copy_source_problems(src), [], f'{name}: {src}')
        self.assertGreaterEqual(seen, 5)

    def test_the_checkers_flag_what_they_are_meant_to_and_pass_what_ships(self):
        private = '.'.join(['10', '0', '0', '5'])
        # a registry default that is not public, as an ARG, a FROM and a mirror prefix
        self.assertTrue(safety.registry_problems('registry.example.internal'))
        self.assertTrue(safety.image_problems(
            '${BASE_REGISTRY:-registry.example.internal}/library/python:3.12-slim'))
        self.assertTrue(safety.image_problems('registry.example.internal/library/x@sha256:abc'))
        self.assertEqual(safety.image_problems('${BASE_REGISTRY}/library/python:3.12-slim'), [])
        self.assertEqual(safety.registry_problems('ghcr.io'), [])
        # an absolute host path as a COPY source
        self.assertTrue(safety.copy_source_problems('/srv/example/data'))
        self.assertTrue(safety.copy_source_problems('~/data'))
        self.assertTrue(safety.copy_source_problems('../outside'))
        self.assertEqual(safety.copy_source_problems('server/gateway/'), [])
        # a private address and a foreign home path and URL host
        self.assertTrue(safety.exposure_problems('host ' + private))
        self.assertTrue(safety.exposure_problems('COPY /home/someone/x /x'))
        self.assertTrue(safety.exposure_problems('curl https://git.corp.invalid/x'))
        self.assertEqual(safety.exposure_problems('https://github.com/a /home/ubuntu/b 127.0.0.1'),
                         [])

    def test_every_copy_source_is_allowed_by_the_dockerignore_allow_list(self):
        for name in NAMES:
            ignore = dockerfile(name) + '.dockerignore'
            self.assertTrue(os.path.isfile(ignore), name)
            rules = allow_list(ignore)
            self.assertEqual(rules[0], '*', f'{name}: the allow-list must start by excluding all')
            allowed = [r[1:].rstrip('/') for r in rules if r.startswith('!')]
            for kw, rest in instructions(dockerfile(name)):
                if kw != 'COPY' or '--from=' in rest:
                    continue
                words = [w for w in rest.split() if not w.startswith('--')]
                for src in words[:-1]:
                    src = src.rstrip('/')
                    self.assertTrue(
                        any(src == a or src.startswith(a + '/') for a in allowed),
                        f'{name}: COPY source {src} is not in {os.path.basename(ignore)}')
                    self.assertTrue(os.path.exists(os.path.join(REPO, src)), f'{name}: {src}')

    def test_cuda_image_repeats_the_upstream_command_after_replacing_the_entrypoint(self):
        # Setting ENTRYPOINT clears the base image's CMD; without this line the container would
        # start the wrapper with no command and exit.
        ins = instructions(dockerfile('cuda'))
        cmds = [rest for kw, rest in ins if kw == 'CMD']
        self.assertEqual(len(cmds), 1)
        self.assertIn('speaches.main:create_app', cmds[0])

    def test_gateway_runs_the_gateway_module_and_listens_on_all_interfaces_in_the_container(self):
        ins = instructions(dockerfile('gateway'))
        self.assertIn('gateway.app', [rest for kw, rest in ins if kw == 'CMD'][0])
        env = ' '.join(rest for kw, rest in ins if kw == 'ENV')
        self.assertIn('WHISPERNIB_HOST=0.0.0.0', env)
        self.assertIn('WHISPERNIB_VERSION=${WHISPERNIB_VERSION}', env)


class AccountsImageTests(unittest.TestCase):
    """The account service image (#43): the gateway image's rules, plus what is its own."""

    def ins(self):
        return instructions(dockerfile('accounts'))

    def copied(self):
        """Every COPY source (not --from) of the Dockerfile, as repository-relative paths."""
        out = []
        for kw, rest in self.ins():
            if kw == 'COPY' and '--from=' not in rest:
                words = [w for w in rest.split() if not w.startswith('--')]
                out += [w.rstrip('/') for w in words[:-1]]
        return out

    def test_it_runs_the_account_service_on_all_interfaces_of_the_container(self):
        ins = self.ins()
        self.assertEqual([rest for kw, rest in ins if kw == 'CMD'],
                         ['["python", "-m", "accounts.app"]'])
        env = ' '.join(rest for kw, rest in ins if kw == 'ENV')
        self.assertIn('WHISPERNIB_ACCOUNTS_HOST=0.0.0.0', env)
        self.assertIn('WHISPERNIB_ACCOUNTS_PORT=8002', env)
        self.assertIn('8002', [rest for kw, rest in ins if kw == 'EXPOSE'][0])
        health = [rest for kw, rest in ins if kw == 'HEALTHCHECK'][0]
        self.assertIn('http://127.0.0.1:8002/health', health)

    def test_the_package_with_its_templates_and_static_files_is_copied_whole(self):
        # the Fomantic CSS, the fonts, the icons, the logo and the licences beside them are files
        # of server/accounts/static, so copying the directory carries them
        self.assertIn('server/accounts', self.copied())
        static = os.path.join(REPO, 'server', 'accounts', 'static')
        for name in ('fomantic/fomantic.css', 'fomantic/LICENSE-Fomantic-UI.md',
                     'fomantic/LICENSE-Lato-OFL.txt', 'icons/LICENSE-Phosphor-MIT.txt',
                     'app/app.css', 'app/whispernib-logo.png'):
            self.assertTrue(os.path.isfile(os.path.join(static, name)), name)
        self.assertTrue(os.path.isdir(os.path.join(REPO, 'server', 'accounts', 'templates')))

    def test_it_installs_both_locks_hash_checked_and_without_resolving(self):
        text = ' '.join(rest for kw, rest in self.ins() if kw == 'RUN')
        self.assertIn('--require-hashes', text)
        self.assertIn('--no-deps', text)
        self.assertIn('-r requirements.txt -r requirements-accounts.txt', text)
        self.assertIn('server/requirements.txt', self.copied())
        self.assertIn('server/requirements-accounts.txt', self.copied())

    def test_it_carries_the_licence_of_the_unicode_data_babel_ships(self):
        # not in a dist-info directory, so the sweep of the Python packages' licences misses it
        text = ' '.join(rest for kw, rest in self.ins() if kw == 'RUN')
        self.assertRegex(text, r'babel/locale-data/LICENSE\.unicode\s+/licenses/')
        with open(os.path.join(REPO, 'server', 'requirements-accounts.txt'),
                  encoding='utf-8') as f:
            self.assertRegex(f.read(), r'(?m)^babel==\d')

    def test_every_module_the_service_takes_from_the_gateway_is_in_the_image(self):
        # a module the service imports and the image does not carry would fail at the first
        # request, not at the build: read the imports of server/accounts/*.py
        folder = os.path.join(REPO, 'server', 'accounts')
        wanted, seen = set(), 0
        for name in sorted(os.listdir(folder)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                text = f.read()
            seen += 1
            for m in re.finditer(r'^\s*from gateway import ([A-Za-z_, ]+)', text, re.M):
                wanted |= {'server/gateway/%s.py' % n.strip().split(' as ')[0]
                           for n in m.group(1).split(',')}
            for m in re.finditer(r'^\s*from gateway\.([a-z_]+) import', text, re.M):
                wanted.add('server/gateway/%s.py' % m.group(1))
            for m in re.finditer(r'^\s*import (keyauth)\b', text, re.M):
                wanted.add('server/%s.py' % m.group(1))
        self.assertGreaterEqual(seen, 6)
        self.assertTrue({'server/gateway/keys.py', 'server/gateway/accounting.py'} <= wanted, wanted)
        # keys.py itself imports keyauth
        wanted.add('server/keyauth.py')
        carried = set(self.copied()) | {'server/gateway/__init__.py'}
        self.assertLessEqual(wanted, carried)

    def test_the_gateway_application_and_the_apps_source_stay_out_of_it(self):
        rules = allow_list(dockerfile('accounts') + '.dockerignore')
        allowed = [r[1:].rstrip('/') for r in rules if r.startswith('!')]
        self.assertNotIn('server/gateway', allowed)
        self.assertFalse([a for a in allowed if a.startswith('src')], allowed)
        self.assertNotIn('server/gateway/app.py', allowed)
        self.assertNotIn('server/gateway/backends.py', allowed)

    def test_it_uses_the_same_pinned_base_as_the_gateway_image(self):
        def digests(name):
            return {rest.split()[0].split('@')[1] for kw, rest in instructions(dockerfile(name))
                    if kw == 'FROM'}
        self.assertEqual(len(digests('accounts')), 1)
        self.assertEqual(digests('accounts'), digests('gateway'))

    def test_no_secret_is_baked_in_as_an_environment_value(self):
        # the client secrets, the session secret and the provider list are mounted at run time
        for kw, rest in self.ins():
            if kw in ('ENV', 'ARG'):
                for name in re.findall(r'(?:^|\s)([A-Z][A-Z0-9_]*)=', rest + ' '):
                    self.assertIsNone(re.search(r'SECRET|TOKEN|PASSWORD|KEY', name), f'{kw} {rest}')
        text = ' '.join(rest for _, rest in self.ins())
        self.assertNotIn('providers.yaml', text)

    def test_it_creates_the_state_directory_for_the_shared_key_store_as_the_gateway_does(self):
        def state_dir(name):
            return [rest for kw, rest in instructions(dockerfile(name))
                    if kw == 'RUN' and '/var/lib/whisper-nib' in rest]
        self.assertTrue(state_dir('accounts'))
        self.assertIn('install -d -o 10001 -g 10001 -m 0700 /var/lib/whisper-nib',
                      state_dir('accounts')[0])
        self.assertIn('--uid 10001', state_dir('accounts')[0])


class CudaEntrypointTests(unittest.TestCase):
    """deploy/images/cuda/entrypoint.sh, run with a stand-in for the upstream entrypoint."""

    SCRIPT = os.path.join(IMAGES, 'cuda', 'entrypoint.sh')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.upstream = os.path.join(self.tmp.name, 'upstream.sh')
        with open(self.upstream, 'w', encoding='utf-8') as f:
            # Reports the key's LENGTH only, so a failing assertion cannot print a key.
            f.write('#!/bin/sh\nprintf "keylen=%s args=%s\\n" "${#API_KEY}" "$*"\n')
        os.chmod(self.upstream, 0o755)
        # A stand-in `python` first on PATH answers the device probe (#30): it prints
        # $FAKE_CUDA_COUNT (default 1) like ctranslate2.get_cuda_device_count(), or fails when
        # $FAKE_PROBE_FAIL=1. No GPU and no ctranslate2 are needed.
        self.fakebin = os.path.join(self.tmp.name, 'fakebin')
        os.mkdir(self.fakebin)
        fake = os.path.join(self.fakebin, 'python')
        with open(fake, 'w', encoding='utf-8') as f:
            f.write('#!/bin/sh\n[ "${FAKE_PROBE_FAIL:-}" = 1 ] && exit 1\n'
                    'echo "${FAKE_CUDA_COUNT:-1}"\n')
        os.chmod(fake, 0o755)

    def run_wrapper(self, *args, env=None):
        full = {'PATH': self.fakebin + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin'),
                'WHISPERNIB_UPSTREAM_ENTRYPOINT': self.upstream}
        full.update(env or {})
        return subprocess.run(['sh', self.SCRIPT, *args], env=full, capture_output=True,
                              text=True, timeout=30)

    def write_key(self, text, mode=0o600):
        path = os.path.join(self.tmp.name, 'key')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def test_the_script_is_executable_and_has_the_header(self):
        self.assertTrue(os.stat(self.SCRIPT).st_mode & stat.S_IXUSR)
        with open(self.SCRIPT, encoding='utf-8') as f:
            self.assertEqual(f.readline(), '#!/bin/sh\n')

    def test_key_file_becomes_api_key_for_the_server_and_arguments_pass_through(self):
        key = 'wn_backend_0123456789abcdef'
        path = self.write_key(key + '\n')
        r = self.run_wrapper('uvicorn', '--factory', 'x:y', env={'WHISPERNIB_BACKEND_KEY_FILE': path})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f'keylen={len(key)} args=uvicorn --factory x:y')

    def test_the_key_is_never_printed(self):
        key = 'wn_backend_sentinel_key_value'
        path = self.write_key(key)
        r = self.run_wrapper('go', env={'WHISPERNIB_BACKEND_KEY_FILE': path})
        self.assertNotIn(key, r.stdout + r.stderr)
        r = self.run_wrapper('go', env={'WHISPERNIB_BACKEND_KEY_FILE': path + '.missing'})
        self.assertNotIn(key, r.stdout + r.stderr)

    def test_a_missing_key_file_fails_closed(self):
        r = self.run_wrapper('go', env={'WHISPERNIB_BACKEND_KEY_FILE': '/nonexistent/key'})
        self.assertEqual(r.returncode, 1)
        self.assertNotIn('keylen', r.stdout)      # the server never started
        self.assertIn('not readable', r.stderr)

    def test_an_empty_key_file_fails_closed(self):
        r = self.run_wrapper('go', env={'WHISPERNIB_BACKEND_KEY_FILE': self.write_key('\n')})
        self.assertEqual(r.returncode, 1)
        self.assertNotIn('keylen', r.stdout)
        self.assertIn('empty', r.stderr)

    def test_no_key_configured_starts_with_a_private_network_warning(self):
        r = self.run_wrapper('go')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'keylen=0 args=go')
        self.assertIn('private', r.stderr)

    def test_an_api_key_in_the_environment_is_left_alone_without_a_warning(self):
        r = self.run_wrapper('go', env={'API_KEY': 'abc'})
        self.assertEqual(r.stdout.strip(), 'keylen=3 args=go')
        self.assertNotIn('private', r.stderr)

    # --- #30: the backend must not silently decode on the CPU -------------------------------

    def test_a_visible_gpu_is_logged_and_the_server_starts(self):
        r = self.run_wrapper('go', env={'FAKE_CUDA_COUNT': '2'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('keylen=0 args=go', r.stdout)       # the upstream entrypoint was reached
        self.assertIn('whispernib-backend: device=cuda cuda_devices=2 compute_type=default',
                      r.stderr)

    def test_the_configured_compute_type_is_reported(self):
        r = self.run_wrapper('go', env={'WHISPER__COMPUTE_TYPE': 'float16'})
        self.assertIn('device=cuda cuda_devices=1 compute_type=float16', r.stderr)

    def test_an_explicit_cpu_device_with_a_gpu_visible_is_reported_as_cpu(self):
        r = self.run_wrapper('go', env={'WHISPER__INFERENCE_DEVICE': 'cpu',
                                        'WHISPER__COMPUTE_TYPE': 'int8'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('device=cpu cuda_devices=1 compute_type=int8', r.stderr)

    def test_no_cuda_device_refuses_to_start_and_points_at_the_troubleshooting_section(self):
        # API_KEY set so the no-key warning does not add a line of its own.
        r = self.run_wrapper('go', env={'FAKE_CUDA_COUNT': '0', 'API_KEY': 'abc'})
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('keylen', r.stdout)              # the server never started
        self.assertEqual(len(r.stderr.strip().splitlines()), 1, r.stderr)   # one clear line
        self.assertIn('no CUDA device', r.stderr)
        self.assertIn('WHISPERNIB_ALLOW_CPU=1', r.stderr)
        self.assertIn('deploy/compose/README.md', r.stderr)
        self.assertIn('The GPU is not used', r.stderr)

    def test_the_opt_out_lets_a_cpu_run_start_and_says_so(self):
        r = self.run_wrapper('go', env={'FAKE_CUDA_COUNT': '0', 'WHISPERNIB_ALLOW_CPU': '1',
                                        'WHISPER__COMPUTE_TYPE': 'int8'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('keylen=0 args=go', r.stdout)
        self.assertIn('whispernib-backend: device=cpu cuda_devices=0 compute_type=int8', r.stderr)

    def test_only_the_value_one_opts_out(self):
        for value in ('', '0', 'true', 'yes'):
            r = self.run_wrapper('go', env={'FAKE_CUDA_COUNT': '0', 'WHISPERNIB_ALLOW_CPU': value})
            self.assertNotEqual(r.returncode, 0, repr(value))
            self.assertNotIn('keylen', r.stdout, repr(value))

    def test_a_probe_that_fails_counts_as_no_device(self):
        r = self.run_wrapper('go', env={'FAKE_PROBE_FAIL': '1'})
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('keylen', r.stdout)
        self.assertIn('no CUDA device', r.stderr)
        r = self.run_wrapper('go', env={'FAKE_PROBE_FAIL': '1', 'WHISPERNIB_ALLOW_CPU': '1'})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_probe_is_the_ctranslate2_device_count(self):
        # The stand-in cannot prove WHAT is asked; this pins the real call.
        with open(self.SCRIPT, encoding='utf-8') as f:
            self.assertIn('ctranslate2.get_cuda_device_count()', f.read())

    def test_the_log_line_carries_no_host_detail(self):
        r = self.run_wrapper('go')
        line = next(x for x in r.stderr.splitlines() if x.startswith('whispernib-backend:'))
        self.assertRegex(line, r'^whispernib-backend: device=(cuda|cpu) cuda_devices=\d+ '
                               r'compute_type=[A-Za-z0-9_]+$')


if __name__ == '__main__':
    unittest.main()
