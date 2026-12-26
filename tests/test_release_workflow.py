# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Static and behavioural checks of the server release wiring (#21, #22, server plan Task 23): the
`publish` and `release-assets` jobs of .github/workflows/server.yml. They parse the workflow, and
they run the jobs' own shell scripts against stand-ins for `docker` and `gh` (the scripts take
every input from environment variables, never from `${{ }}`, so they can be run as they are).
What they pin:

  - `publish` needs the four gates (api-compat, contract-unit, gateway-unit, compose-smoke) and
    the image build job, and runs only for a `v*` or `win-v*` tag push (or a manual dry run): a
    push to a branch can never publish;
  - only the gateway and the CUDA image are released, the Vulkan image is built in CI and never
    pushed;
  - `packages: write` belongs to the `publish` job alone, and every credential is a `secrets.*`
    reference;
  - the image tags derive from the tag (`v0.3.0-rc.1` or `win-v0.3.0-rc.1` -> `0.3.0-rc.1`), the registry owner
    from `github.repository_owner` (lower-cased), never from a literal;
  - a dry run (workflow_dispatch) builds, tags and writes SBOMs against a throw-away registry on
    the runner and never logs in to or pushes to GHCR; the plan step picks that registry for
    anything but a tag push, so even a branch that reached the job could not push to GHCR;
  - the release job attaches the rendered Compose files and the SBOMs to the release the Windows
    workflow also uses, creating it only if it is absent and tolerating either workflow being
    first.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_release_workflow
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOW = os.path.join(REPO, '.github', 'workflows', 'server.yml')

# The bundle's file list (#107): the release job's archive must be exactly this list.
_bundle_spec = importlib.util.spec_from_file_location(
    'server_bundle', os.path.join(REPO, 'tools', 'server_bundle.py'))
server_bundle = importlib.util.module_from_spec(_bundle_spec)
_bundle_spec.loader.exec_module(server_bundle)

GATES = {'api-compat', 'contract-unit', 'gateway-unit', 'compose-smoke'}
CREDENTIAL_NAME = re.compile(r'password|token|secret|credential|passphrase|api[_-]?key', re.I)
SECRET_REFERENCE = re.compile(r'^\$\{\{\s*secrets\.[A-Za-z_][A-Za-z0-9_]*\s*\}\}$')


def read(p):
    with open(p, encoding='utf-8') as f:
        return f.read()


def load():
    return yaml.safe_load(read(WORKFLOW))


def triggers(workflow):
    # PyYAML (YAML 1.1) reads the bare key `on` as the boolean True.
    return workflow['on'] if 'on' in workflow else workflow[True]


def step(job, step_id):
    found = [s for s in job['steps'] if s.get('id') == step_id]
    assert len(found) == 1, f'{step_id}: {len(found)} steps'
    return found[0]


def strings(node):
    """Every string in a parsed YAML tree (keys included)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from strings(k)
            yield from strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings(v)


def top_level_alternatives(condition):
    """The parts of an expression joined by `||` outside any parentheses (an inner group such as
    `(startsWith(a, 'v') || startsWith(a, 'win-v'))` stays whole)."""
    parts, depth, start = [], 0, 0
    for i, ch in enumerate(condition):
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif condition.startswith('||', i) and depth == 0:
            parts.append(condition[start:i].strip())
            start = i + 2
    parts.append(condition[start:].strip())
    return parts


def write_executable(directory, name, text):
    p = os.path.join(directory, name)
    with open(p, 'w', encoding='utf-8') as f:
        f.write(text)
    os.chmod(p, os.stat(p).st_mode | stat.S_IXUSR)


# A `docker` that records its arguments and answers the two `imagetools inspect` queries the
# build step makes. SHIM_LABEL is the version label the pretend image carries.
DOCKER_SHIM = r'''#!/bin/bash
echo "$*" >> "$SHIM_LOG"
if [ "$1 $2 $3" = "buildx imagetools inspect" ]; then
  case "$*" in
    *'json .SBOM'*) echo '{"SPDX":{"spdxVersion":"SPDX-2.3","packages":[{"name":"x"}]}}' ;;
    *'json .Image'*) printf '{"config":{"Labels":{"org.opencontainers.image.version":"%s"}}}\n' "$SHIM_LABEL" ;;
  esac
fi
exit 0
'''

# A `gh` over a directory standing for the repository's releases: `view` succeeds iff the release
# exists; `create` makes it, unless GH_CREATE=lose (the other workflow created it a moment
# earlier: create fails, the release exists afterwards) or GH_CREATE=fail (create fails, nothing
# exists).
GH_SHIM = r'''#!/bin/bash
echo "$*" >> "$SHIM_LOG"
case "$1 $2" in
  "release view")   [ -e "$GH_STATE/exists" ] ;;
  "release create")
    case "${GH_CREATE:-ok}" in
      ok)   touch "$GH_STATE/exists" ;;
      lose) touch "$GH_STATE/exists"; exit 1 ;;
      fail) exit 1 ;;
    esac ;;
  *) exit 0 ;;
esac
'''


class Base(unittest.TestCase):

    def setUp(self):
        self.workflow = load()
        self.jobs = self.workflow['jobs']
        self.tmp = tempfile.mkdtemp(prefix='release-workflow-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, 'bin')
        os.mkdir(self.bin)
        self.log = os.path.join(self.tmp, 'shim.log')
        open(self.log, 'w').close()

    def run_script(self, script, env, cwd, shims=()):
        for name, text in shims:
            write_executable(self.bin, name, text)
        full = {'PATH': self.bin + os.pathsep + os.environ['PATH'], 'SHIM_LOG': self.log,
                'HOME': self.tmp}
        full.update(env)
        return subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', script],
                              env=full, cwd=cwd, capture_output=True, text=True, timeout=60)

    def shim_calls(self):
        return read(self.log).splitlines()


class PublishJobTests(Base):

    def setUp(self):
        super().setUp()
        self.publish = self.jobs.get('publish')

    def test_the_job_exists_on_a_cpu_runner(self):
        self.assertIsNotNone(self.publish)
        self.assertEqual(self.publish['runs-on'], 'ubuntu-24.04')

    def test_it_waits_for_every_gate_and_for_the_image_build(self):
        needs = self.publish['needs']
        needs = {needs} if isinstance(needs, str) else set(needs)
        self.assertTrue(GATES <= needs, f'missing: {sorted(GATES - needs)}')
        self.assertIn('images', needs)
        for name in needs:
            self.assertIn(name, self.jobs, f'needs a job that does not exist: {name}')

    def test_it_runs_only_for_a_release_tag_push_or_a_manual_dry_run(self):
        condition = str(self.publish['if'])
        alternatives = top_level_alternatives(condition)
        self.assertEqual(len(alternatives), 2, condition)
        tag, manual = sorted(alternatives, key=lambda a: 'workflow_dispatch' in a)
        for needle in ("github.event_name == 'push'", "github.ref_type == 'tag'",
                       "startsWith(github.ref_name, 'v')", "startsWith(github.ref_name, 'win-v')"):
            self.assertIn(needle, tag)
        for needle in ("github.event_name == 'workflow_dispatch'", 'inputs.dry_run'):
            self.assertIn(needle, manual)
        # Nothing about a branch may widen the condition.
        self.assertNotRegex(condition, r'refs/heads|ref_type == .branch|github\.ref ==|ref_name ==')

    def test_the_workflow_triggers_tags_as_v_and_win_v_and_has_a_dry_run_input(self):
        # #32: v* is the release tag; win-v* is the old name, and a hand-pushed one still works
        on = triggers(self.workflow)
        self.assertEqual(on['push']['tags'], ['v*', 'win-v*'])
        dry = on['workflow_dispatch']['inputs']['dry_run']
        self.assertEqual(dry['type'], 'boolean')
        self.assertIs(dry['default'], True)

    def test_only_the_gateway_the_account_service_and_the_cuda_image_are_released(self):
        matrix = self.publish['strategy']['matrix']
        self.assertEqual(sorted(matrix['image']), ['accounts', 'cuda', 'gateway'])
        self.assertNotIn('include', matrix)
        self.assertNotIn('vulkan', json.dumps(self.publish).lower())

    def test_the_images_job_still_builds_vulkan_and_pushes_nothing(self):
        images = self.jobs['images']
        self.assertIn('vulkan', images['strategy']['matrix']['image'])
        text = '\n'.join(str(s.get('run', '')) for s in images['steps'])
        self.assertNotRegex(text, r'docker (buildx )?push|--push|docker login')

    def test_packages_write_belongs_to_the_publish_job_alone(self):
        self.assertEqual(self.workflow['permissions'], {'contents': 'read'})
        self.assertEqual(self.publish['permissions'], {'contents': 'read', 'packages': 'write'})
        for name, job in self.jobs.items():
            if name == 'publish':
                continue
            self.assertNotIn('packages', job.get('permissions') or {}, name)
            self.assertNotEqual(job.get('permissions'), 'write-all', name)

    def test_contents_write_belongs_to_the_release_job_alone(self):
        for name, job in self.jobs.items():
            perms = job.get('permissions') or {}
            if name == 'release-assets':
                self.assertEqual(perms, {'contents': 'write'})
            else:
                self.assertNotEqual(perms.get('contents'), 'write', name)

    def test_every_credential_is_a_secrets_reference(self):
        checked = 0

        def walk(node, where):
            nonlocal checked
            if isinstance(node, dict):
                for key, value in node.items():
                    # a boolean (`persist-credentials: false`) is a switch, not a value
                    if (isinstance(key, str) and CREDENTIAL_NAME.search(key) and key != 'run'
                            and not isinstance(value, bool)):
                        checked += 1
                        self.assertRegex(str(value), SECRET_REFERENCE, f'{where}: {key}')
                    walk(value, f'{where}.{key}')
            elif isinstance(node, list):
                for i, value in enumerate(node):
                    walk(value, f'{where}[{i}]')

        walk(self.workflow['jobs'], 'jobs')
        self.assertGreaterEqual(checked, 2)   # the login password and the release job's GH_TOKEN

    def test_no_expression_is_pasted_into_a_script(self):
        for name in ('publish', 'release-assets'):
            for s in self.jobs[name]['steps']:
                self.assertNotIn('${{', str(s.get('run', '')), f'{name}: {s.get("name")}')

    def test_every_ghcr_reference_takes_its_owner_from_a_variable(self):
        seen = 0
        for text in strings(self.workflow):
            for m in re.finditer(r'ghcr\.io', text):
                seen += 1
                tail = text[m.end():]
                self.assertTrue(text == 'ghcr.io' or tail.startswith('/${'),
                                f'a literal owner or path after ghcr.io: {text[:120]!r}')
        self.assertGreaterEqual(seen, 3)

    def test_the_owner_comes_from_the_repository_owner_context(self):
        plan = step(self.publish, 'plan')
        self.assertEqual(plan['env']['OWNER'], '${{ github.repository_owner }}')

    def test_login_happens_only_for_a_real_release_and_before_the_build(self):
        steps = self.publish['steps']
        login = [i for i, s in enumerate(steps) if 'docker/login-action' in str(s.get('uses', ''))]
        self.assertEqual(len(login), 1)
        s = steps[login[0]]
        self.assertEqual(s['if'], "steps.plan.outputs.push == 'true'")
        self.assertEqual(s['with']['registry'], 'ghcr.io')
        self.assertEqual(s['with']['username'], '${{ github.actor }}')
        self.assertEqual(s['with']['password'], '${{ secrets.GITHUB_TOKEN }}')
        build = [i for i, t in enumerate(steps) if t.get('id') == 'build']
        self.assertLess(login[0], build[0])

    def test_the_builder_can_reach_the_throwaway_registry_and_attest(self):
        buildx = [s for s in self.publish['steps'] if 'setup-buildx-action' in str(s.get('uses', ''))]
        self.assertEqual(len(buildx), 1)
        self.assertEqual(buildx[0]['with']['driver-opts'], 'network=host')
        script = step(self.publish, 'build')['run']
        self.assertIn('--sbom=true', script)

    def test_the_throwaway_registry_runs_only_when_nothing_is_published(self):
        starts = [s for s in self.publish['steps'] if 'docker run' in str(s.get('run', ''))]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]['if'], "steps.plan.outputs.push != 'true'")
        self.assertIn('127.0.0.1:5000:5000', starts[0]['run'])
        self.assertRegex(starts[0]['run'], r'registry:\d+@sha256:[0-9a-f]{64}')

    def test_the_sbom_artifacts_are_uploaded_for_the_release_job(self):
        up = [s for s in self.publish['steps'] if 'upload-artifact' in str(s.get('uses', ''))]
        self.assertEqual(len(up), 1)
        self.assertEqual(up[0]['with']['if-no-files-found'], 'error')
        self.assertTrue(up[0]['with']['name'].startswith('sbom-'))


class ApiCompatTagStepTests(Base):
    """#32: the gate of a tag run is given the version without either prefix."""

    API_GATE_PYTHON = '#!/bin/bash\necho "$*" >> "$SHIM_LOG"\n'

    def gate_args(self, ref_name):
        steps = [s for s in self.jobs['api-compat']['steps'] if s.get('if') == "github.ref_type == 'tag'"]
        self.assertEqual(len(steps), 1)
        done = self.run_script(steps[0]['run'], {'GITHUB_REF_NAME': ref_name}, REPO,
                               [('python', self.API_GATE_PYTHON)])
        self.assertEqual(done.returncode, 0, done.stderr)
        return self.shim_calls()[-1]

    def test_both_prefixes_are_stripped(self):
        for ref, version in (('v0.3.1', '0.3.1'), ('win-v0.3.1', '0.3.1'), ('v0.3.1-rc.2', '0.3.1-rc.2'),
                             ('win-v0.3.1-rc.2', '0.3.1-rc.2')):
            with self.subTest(ref=ref):
                self.assertEqual(self.gate_args(ref), f'tools/api_compat_gate.py --release-version {version}')


class PlanStepTests(Base):
    """The step that decides the version, whether anything is pushed, and where."""

    def plan(self, event, ref_type, ref_name, owner='ExampleOwner'):
        script = step(self.jobs['publish'], 'plan')['run']
        out = os.path.join(self.tmp, 'out')
        open(out, 'w').close()
        done = self.run_script(script, {'EVENT': event, 'REF_TYPE': ref_type, 'REF_NAME': ref_name,
                                        'OWNER': owner, 'GITHUB_OUTPUT': out}, REPO)
        values = dict(line.split('=', 1) for line in read(out).splitlines() if '=' in line)
        return done, values

    def project_version(self):
        import tomllib
        with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
            return tomllib.load(f)['project']['version']

    def test_a_release_candidate_tag_gives_its_version_and_publishes_to_ghcr(self):
        done, v = self.plan('push', 'tag', 'win-v0.3.0-rc.1')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(v, {'version': '0.3.0-rc.1', 'push': 'true',
                             'registry': 'ghcr.io/exampleowner'})

    def test_a_final_tag(self):
        done, v = self.plan('push', 'tag', 'win-v1.12.3')
        self.assertEqual((v['version'], v['push']), ('1.12.3', 'true'))

    def test_a_neutral_v_tag_gives_the_same_versions_and_image_tags(self):
        # #32: vX.Y.Z[-rc.N] and win-vX.Y.Z[-rc.N] are the same release, the image tag is the
        # version without a prefix (unchanged form)
        for tag, version in (('v0.3.0-rc.1', '0.3.0-rc.1'), ('v1.12.3', '1.12.3'),
                             ('win-v0.3.0-rc.1', '0.3.0-rc.1'), ('win-v1.12.3', '1.12.3')):
            with self.subTest(tag=tag):
                done, v = self.plan('push', 'tag', tag)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(v, {'version': version, 'push': 'true',
                                     'registry': 'ghcr.io/exampleowner'})

    def test_a_branch_push_never_publishes(self):
        for name in ('main', 'srv-s23', 'win-v0.3.0', 'v0.3.0'):    # even a branch named like a tag
            done, v = self.plan('push', 'branch', name)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(v['push'], 'false', name)
            self.assertTrue(v['registry'].startswith('localhost:5000/'), v['registry'])
            self.assertEqual(v['version'], self.project_version())

    def test_a_manual_run_never_publishes_even_on_a_tag_ref(self):
        done, v = self.plan('workflow_dispatch', 'tag', 'win-v0.3.0')
        self.assertEqual(v['push'], 'false')
        self.assertTrue(v['registry'].startswith('localhost:5000/'))

    def test_a_pull_request_never_publishes(self):
        done, v = self.plan('pull_request', 'branch', '12/merge')
        self.assertEqual(v['push'], 'false')

    def test_a_tag_that_is_not_a_version_stops_the_job(self):
        for name in ('win-v0.3', 'win-v0.3.0-beta.1', 'win-vlatest', 'win-v0.3.0-rc.',
                     'v0.3', 'v1.0', 'v0.3.0-beta.1', 'vlatest', 'v0.3.0-rc.', 'v.1.0.1', 'vv0.3.0',
                     'win-win-v0.3.0'):
            done, v = self.plan('push', 'tag', name)
            self.assertNotEqual(done.returncode, 0, name)
            self.assertNotIn('push', v, name)

    def test_the_owner_is_lower_cased(self):
        done, v = self.plan('push', 'tag', 'win-v0.3.0', owner='Some-Org')
        self.assertEqual(v['registry'], 'ghcr.io/some-org')


class BuildStepTests(Base):
    """The step that builds, pushes, and takes the SBOM, run against a recording `docker`."""

    def build(self, image, version='0.3.0-rc.1', registry='ghcr.io/exampleowner', label=None):
        script = step(self.jobs['publish'], 'build')['run']
        work = os.path.join(self.tmp, 'work')
        os.makedirs(work, exist_ok=True)
        done = self.run_script(script, {
            'IMAGE': image, 'VERSION': version, 'REGISTRY': registry,
            'GITHUB_REPOSITORY': 'exampleowner/example-repo',
            'SHIM_LABEL': version if label is None else label}, work, [('docker', DOCKER_SHIM)])
        return done, work

    def test_the_gateway_is_tagged_with_the_version_of_the_tag(self):
        done, work = self.build('gateway')
        self.assertEqual(done.returncode, 0, done.stderr)
        calls = self.shim_calls()
        built = [c for c in calls if c.startswith('buildx build')]
        self.assertEqual(len(built), 1, calls)
        self.assertIn('--tag ghcr.io/exampleowner/whisper-server-gateway:0.3.0-rc.1', built[0])
        self.assertIn('-f deploy/images/gateway/Dockerfile', built[0])
        self.assertIn('--build-arg WHISPERNIB_VERSION=0.3.0-rc.1', built[0])
        self.assertIn('--sbom=true', built[0])
        self.assertIn('--push', built[0])
        self.assertTrue(os.path.isfile(os.path.join(work, 'sbom',
                                                    'whisper-server-gateway-0.3.0-rc.1.spdx.json')))

    def test_the_account_service_is_tagged_like_the_gateway_with_its_own_name(self):
        done, work = self.build('accounts')
        self.assertEqual(done.returncode, 0, done.stderr)
        built = [c for c in self.shim_calls() if c.startswith('buildx build')]
        self.assertEqual(len(built), 1, built)
        self.assertIn('--tag ghcr.io/exampleowner/whisper-server-accounts:0.3.0-rc.1', built[0])
        self.assertIn('-f deploy/images/accounts/Dockerfile', built[0])
        self.assertIn('--build-arg WHISPERNIB_VERSION=0.3.0-rc.1', built[0])
        self.assertIn('--sbom=true', built[0])
        self.assertIn('--push', built[0])
        self.assertTrue(os.path.isfile(os.path.join(work, 'sbom',
                                                    'whisper-server-accounts-0.3.0-rc.1.spdx.json')))

    def test_the_cuda_image_is_tagged_version_then_variant(self):
        done, work = self.build('cuda', version='0.3.0')
        self.assertEqual(done.returncode, 0, done.stderr)
        built = [c for c in self.shim_calls() if c.startswith('buildx build')][0]
        self.assertIn('--tag ghcr.io/exampleowner/whisper-server:0.3.0-cuda', built)
        self.assertIn('-f deploy/images/cuda/Dockerfile', built)
        self.assertTrue(os.path.isfile(os.path.join(work, 'sbom', 'whisper-server-0.3.0-cuda.spdx.json')))

    def test_a_dry_run_registry_is_used_as_given(self):
        done, work = self.build('gateway', registry='localhost:5000/exampleowner')
        built = [c for c in self.shim_calls() if c.startswith('buildx build')][0]
        self.assertIn('--tag localhost:5000/exampleowner/whisper-server-gateway:', built)
        self.assertNotIn('ghcr.io', built)

    def test_the_source_label_names_this_repository_not_a_literal_one(self):
        done, work = self.build('gateway')
        built = [c for c in self.shim_calls() if c.startswith('buildx build')][0]
        self.assertIn('org.opencontainers.image.source=https://github.com/exampleowner/example-repo', built)

    def test_the_vulkan_image_is_never_built_here(self):
        done, work = self.build('vulkan')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual([c for c in self.shim_calls() if c.startswith('buildx build')], [])

    def test_an_image_that_does_not_say_its_version_stops_the_job(self):
        done, work = self.build('gateway', label='0.0.0')
        self.assertNotEqual(done.returncode, 0)

    def test_an_image_without_an_sbom_stops_the_job(self):
        script = step(self.jobs['publish'], 'build')['run']
        no_sbom = DOCKER_SHIM.replace('{"SPDX"', '{"nothing"')
        work = os.path.join(self.tmp, 'work')
        os.makedirs(work)
        done = self.run_script(script, {
            'IMAGE': 'gateway', 'VERSION': '0.3.0', 'REGISTRY': 'ghcr.io/x',
            'GITHUB_REPOSITORY': 'x/y', 'SHIM_LABEL': '0.3.0'}, work, [('docker', no_sbom)])
        self.assertNotEqual(done.returncode, 0)


class ReleaseAssetsTests(Base):

    def setUp(self):
        super().setUp()
        self.job = self.jobs.get('release-assets')

    def test_it_runs_after_publish_and_takes_its_version_from_it(self):
        self.assertIsNotNone(self.job)
        needs = self.job['needs']
        self.assertEqual({needs} if isinstance(needs, str) else set(needs), {'publish'})
        env = step(self.job, 'render')['env']
        self.assertEqual(env['VERSION'], '${{ needs.publish.outputs.version }}')
        self.assertIn('version', self.jobs['publish']['outputs'])
        self.assertIn('push', self.jobs['publish']['outputs'])

    def test_it_downloads_the_sbom_artifacts_of_every_released_image(self):
        down = [s for s in self.job['steps'] if 'download-artifact' in str(s.get('uses', ''))]
        self.assertEqual(len(down), 1)
        self.assertEqual(down[0]['with']['pattern'], 'sbom-*')
        self.assertIs(down[0]['with']['merge-multiple'], True)

    def test_the_release_is_touched_only_for_a_real_release(self):
        self.assertEqual(step(self.job, 'upload')['if'], "needs.publish.outputs.push == 'true'")
        for s in self.job['steps']:
            if 'gh release' in str(s.get('run', '')):
                self.assertEqual(s.get('id'), 'upload')

    def prepare_render(self, version='0.3.0-rc.1', owner='ExampleOwner'):
        runner_temp = os.path.join(self.tmp, 'runner')
        release = os.path.join(runner_temp, 'release')
        os.makedirs(release)
        for name in ('whisper-server-gateway-%s.spdx.json' % version,
                     'whisper-server-accounts-%s.spdx.json' % version,
                     'whisper-server-%s-cuda.spdx.json' % version):
            with open(os.path.join(release, name), 'w') as f:
                f.write('{}')
        script = step(self.job, 'render')['run']
        done = self.run_script(script, {'VERSION': version, 'OWNER': owner,
                                        'RUNNER_TEMP': runner_temp,
                                        'BACKEND_KEY_FILE': '/dev/null'}, REPO,
                               [('docker', DOCKER_SHIM)])
        return done, release

    def test_the_rendered_archive_carries_the_compose_files_at_the_release_version(self):
        done, release = self.prepare_render()
        self.assertEqual(done.returncode, 0, done.stderr)
        archive = os.path.join(release, 'whisper-server-compose-0.3.0-rc.1.tar.gz')
        self.assertTrue(os.path.isfile(archive), os.listdir(release))
        with tarfile.open(archive) as t:
            prefix = 'whisper-server-compose-0.3.0-rc.1/'
            names = sorted(m.name for m in t.getmembers() if m.isfile())
            env_text = t.extractfile(prefix + '.env.example').read().decode()
            base_text = t.extractfile(prefix + 'compose.yaml').read().decode()
        # #107: the archive is the bundle of tools/server_bundle.py, exactly: every file an overlay
        # mounts (otel/ among them), the README, and the rendered .env.example; no checkout-only overlay
        expected = server_bundle.bundle_files() + ['.env.example']
        self.assertEqual(names, sorted(prefix + name for name in expected))
        self.assertIn(prefix + 'otel/collector.yaml', names)
        self.assertNotIn(prefix + 'compose.cpu-ci.yaml', names)
        # the checksum line of the archive, in its own file (SHA256SUMS.txt belongs to windows-msi.yml)
        with open(archive, 'rb') as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(read(os.path.join(release, 'SHA256SUMS-server.txt')).splitlines(),
                         [f'{digest}  whisper-server-compose-0.3.0-rc.1.tar.gz'])
        self.assertRegex(env_text, r'(?m)^WHISPERNIB_VERSION=0\.3\.0-rc\.1$')
        self.assertRegex(env_text, r'(?m)^IMAGE_PREFIX=ghcr\.io/exampleowner/$')
        self.assertEqual(base_text, read(os.path.join(REPO, 'deploy', 'compose', 'compose.yaml')))
        # the rendered project is validated with the same compose the operator runs
        self.assertTrue(any(c.startswith('compose') and ' config -q' in c for c in self.shim_calls()),
                        self.shim_calls())

    def test_a_version_that_did_not_reach_the_env_file_stops_the_job(self):
        script = step(self.job, 'render')['run']
        # a stand-in for sed that changes nothing: the post-condition must notice
        write_executable(self.bin, 'sed', '#!/bin/bash\ncat "${@: -1}"\n')
        runner_temp = os.path.join(self.tmp, 'runner')
        os.makedirs(os.path.join(runner_temp, 'release'))
        done = self.run_script(script, {'VERSION': '9.9.9', 'OWNER': 'o', 'RUNNER_TEMP': runner_temp,
                                        'BACKEND_KEY_FILE': '/dev/null'}, REPO,
                               [('docker', DOCKER_SHIM)])
        self.assertNotEqual(done.returncode, 0)

    def upload(self, create='ok', exists=False, files=True):
        runner_temp = os.path.join(self.tmp, 'runner')
        release = os.path.join(runner_temp, 'release')
        os.makedirs(release, exist_ok=True)
        if files:
            for name in ('whisper-server-compose-0.3.0.tar.gz', 'SHA256SUMS-server.txt',
                         'whisper-server-gateway-0.3.0.spdx.json',
                         'whisper-server-accounts-0.3.0.spdx.json',
                         'whisper-server-0.3.0-cuda.spdx.json'):
                with open(os.path.join(release, name), 'w') as f:
                    f.write('x')
        state = os.path.join(self.tmp, 'gh-state')
        os.makedirs(state, exist_ok=True)
        if exists:
            open(os.path.join(state, 'exists'), 'w').close()
        script = step(self.job, 'upload')['run']
        return self.run_script(script, {
            'TAG': 'win-v0.3.0', 'VERSION': '0.3.0', 'RUNNER_TEMP': runner_temp,
            'GITHUB_REPOSITORY': 'exampleowner/example-repo', 'GH_TOKEN': 'not-a-token',
            'GH_STATE': state, 'GH_CREATE': create}, REPO, [('gh', GH_SHIM)])

    def gh_calls(self):
        return [c.split(' ')[1] for c in self.shim_calls()]

    def test_it_creates_the_release_when_it_is_absent_then_uploads(self):
        done = self.upload()
        self.assertEqual(done.returncode, 0, done.stderr)
        calls = self.shim_calls()
        created = [c for c in calls if c.startswith('release create')]
        self.assertEqual(len(created), 1)
        self.assertIn('--prerelease', created[0])
        self.assertIn('--verify-tag', created[0])
        uploaded = [c for c in calls if c.startswith('release upload')]
        self.assertEqual(len(uploaded), 1)
        self.assertIn('--clobber', uploaded[0])
        for name in ('whisper-server-compose-0.3.0.tar.gz', 'SHA256SUMS-server.txt',
                     'whisper-server-gateway-0.3.0.spdx.json',
                     'whisper-server-accounts-0.3.0.spdx.json',
                     'whisper-server-0.3.0-cuda.spdx.json'):
            self.assertIn(name, uploaded[0])
        self.assertNotIn('SHA256SUMS.txt', uploaded[0])     # the Windows workflow's file, never ours
        self.assertLess(calls.index(created[0]), calls.index(uploaded[0]))

    def test_it_never_creates_a_second_release_when_the_windows_workflow_was_first(self):
        done = self.upload(exists=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([c for c in self.shim_calls() if c.startswith('release create')], [])
        self.assertEqual(len([c for c in self.shim_calls() if c.startswith('release upload')]), 1)

    def test_it_tolerates_losing_the_race_to_create_the_release(self):
        done = self.upload(create='lose')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len([c for c in self.shim_calls() if c.startswith('release upload')]), 1)

    def test_a_release_that_cannot_be_created_or_found_stops_the_job(self):
        done = self.upload(create='fail')
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual([c for c in self.shim_calls() if c.startswith('release upload')], [])

    def test_missing_assets_stop_the_job_before_any_release_call(self):
        done = self.upload(files=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual([c for c in self.shim_calls() if c.startswith('release ')], [])

    def test_a_missing_sbom_of_one_image_stops_the_job_before_any_release_call(self):
        # the archive and two of the three SBOMs: one image's artifact never arrived
        release = os.path.join(self.tmp, 'runner', 'release')
        os.makedirs(release, exist_ok=True)
        for name in ('whisper-server-compose-0.3.0.tar.gz', 'whisper-server-gateway-0.3.0.spdx.json',
                     'whisper-server-0.3.0-cuda.spdx.json'):
            with open(os.path.join(release, name), 'w') as f:
                f.write('x')
        done = self.upload(files=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual([c for c in self.shim_calls() if c.startswith('release ')], [])

    def test_a_missing_checksum_file_stops_the_job_before_any_release_call(self):
        # #107: the archive and the three SBOMs arrived, the archive's SHA256SUMS-server.txt did not
        release = os.path.join(self.tmp, 'runner', 'release')
        os.makedirs(release, exist_ok=True)
        for name in ('whisper-server-compose-0.3.0.tar.gz', 'whisper-server-gateway-0.3.0.spdx.json',
                     'whisper-server-accounts-0.3.0.spdx.json', 'whisper-server-0.3.0-cuda.spdx.json'):
            with open(os.path.join(release, name), 'w') as f:
                f.write('x')
        done = self.upload(files=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('checksum file is missing', done.stderr)
        self.assertEqual([c for c in self.shim_calls() if c.startswith('release ')], [])


class DownloadsTryAgain(unittest.TestCase):
    """The server build of 0.4.2-rc.1 was red because one download got a 503, once."""

    RETRY = '--retry 5 --retry-all-errors --retry-delay 5'
    # curl that follows redirects fetches something from outside; the calls to our own servers do not
    DOWNLOAD = re.compile(r'\bcurl (?:-\w+ )*-\w*L.*')

    def test_every_curl_from_outside(self):
        found = []
        for folder, _dirs, files in os.walk(os.path.join(REPO, '.github')):
            for name in files:
                if name.endswith(('.yml', '.yaml', '.sh')):
                    text = read(os.path.join(folder, name)).replace('\\\n', ' ')
                    found += [(name, line) for line in self.DOWNLOAD.findall(text)]
                    for line in re.findall(r'\bcurl .*https://(?:github|raw)\S*', text):
                        self.assertRegex(line, self.DOWNLOAD, name)
        self.assertGreaterEqual(len(found), 4)      # control: oasdiff, the test audio twice, the AppImage's model
        for name, line in found:
            self.assertIn(self.RETRY, line, name)


if __name__ == '__main__':
    unittest.main()
