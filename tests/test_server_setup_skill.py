# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Checks of the server setup skill (#67, server/skill/whisper-server-setup/): the agent's instructions
in SKILL.md and the scripts it runs. They pin what the cold run on a fresh Linux host showed must
hold: the first key is made before the stack starts (a gateway without a key store crash-loops),
the bundle download has its 404 fallback and a mechanical digest check, detect-host.sh is POSIX sh
(it has to run where bash is still missing), the jfk.wav sample is named by its URL and its hash,
and the overlay table names the four combinations.

Run from the repository root:  python -m unittest tests.test_server_setup_skill
"""
import os
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL = os.path.join(REPO, 'server', 'skill', 'whisper-server-setup')
SKILL_MD = os.path.join(SKILL, 'SKILL.md')
DETECT = os.path.join(SKILL, 'scripts', 'detect-host.sh')
SMOKE = os.path.join(SKILL, 'scripts', 'contract-smoke.sh')
JFK_URL = 'https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.9.6/samples/jfk.wav'
JFK_SHA256 = '59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e'
# bash-only constructs that dash and busybox ash reject or misread
BASHISMS = re.compile(r'\[\[|\[@\]|\$\{#|<<<|\bdeclare\b|\blocal\b|\bfunction\b|\bmapfile\b|=\(')
STATIC_BUSYBOX = '/usr/lib/initcpio/busybox'


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def code_lines(text):
    return [line for line in text.splitlines() if not line.lstrip().startswith('#')]


def posix_shells():
    """The POSIX shells that can run the script on this host: dash, or a busybox with its sh
    applet (the static busybox that mkinitcpio ships is one). Empty when there is none."""
    found = []
    if shutil.which('dash'):
        found.append(('dash', [shutil.which('dash')]))
    busybox = shutil.which('busybox') or (STATIC_BUSYBOX if os.path.exists(STATIC_BUSYBOX) else None)
    if busybox:
        found.append(('busybox sh', [busybox, 'sh']))
    return found


class FirstKeyOrderTests(unittest.TestCase):

    def setUp(self):
        self.text = read(SKILL_MD)

    def first(self, pattern):
        match = re.search(pattern, self.text, re.M)
        self.assertIsNotNone(match, pattern)
        return match.start()

    def test_the_first_key_is_made_before_the_stack_is_started(self):
        key = self.first(r'run --rm --no-deps -T gateway python -m gateway\.keyctl issue')
        start = self.first(r'^scripts/wn-compose\.sh "\$DIR" up -d(\s+#.*)?$')
        self.assertLess(key, start)
        block = self.text[key:start]
        self.assertIn('> "$DIR/secrets/first-key"', block)
        self.assertIn('test -s "$DIR/secrets/first-key"', block)     # the size check

    def test_the_first_key_is_made_once_and_not_with_exec_on_a_stopped_stack(self):
        self.assertEqual(self.text.count('--name first-key'), 1)

    def test_with_sign_in_the_account_service_starts_before_the_stack(self):
        accounts = self.first(r'^scripts/wn-compose\.sh "\$DIR" up -d accounts\b')
        stack = self.first(r'^scripts/wn-compose\.sh "\$DIR" up -d(\s+#.*)?$')
        self.assertLess(accounts, stack)
        self.assertIn('creates the key store', self.text)

    def test_the_sign_in_block_says_no_key_is_made_before_the_stack(self):
        self.assertIn('**With sign-in, make no key here.**', self.text)


class BundleTests(unittest.TestCase):

    def setUp(self):
        self.text = read(SKILL_MD)

    def test_a_missing_release_falls_back_to_the_newest_tag(self):
        self.assertIn('api.github.com/repos/iblislin/whisper-nib/releases', self.text)
        self.assertIn('exits 22', self.text)
        self.assertIn('releases[0]["tag_name"]', self.text)

    def test_the_digest_is_read_from_the_release_record_and_compared_mechanically(self):
        self.assertIn('releases/tags/v$VER', self.text)
        self.assertIn('["digest"]', self.text)
        self.assertIn('= "$DIGEST"', self.text)
        self.assertNotIn('gh release view', self.text)

    def test_the_version_in_the_env_file_is_checked_not_edited(self):
        self.assertIn('`WHISPERNIB_VERSION` must already equal `$VER`', self.text)

    def test_the_version_is_handed_from_block_to_block_through_a_file(self):
        self.assertIn('printf \'VER=%s\\n\' "$VER" > "$DIR/.skill-env"', self.text)
        self.assertIn('. "$DIR/.skill-env"', self.text)

    def test_only_the_front_matter_names_the_version_to_install(self):
        # The export stamps the app's version into the front matter only: a second copy in the
        # body went stale (the skill of 0.3.1-rc.4 told the agent to set up server 0.3.0).
        body = self.text.split('\n---\n', 1)[1]
        self.assertIn('\nVER=X.Y.Z ', body)
        self.assertNotRegex(body, r'(?m)^VER=\d')
        self.assertNotRegex(body, r'sets up server \**\d')


class OverlayAndSecretTests(unittest.TestCase):

    def setUp(self):
        self.text = read(SKILL_MD)

    def test_the_overlay_table_names_the_four_combinations(self):
        for line in ('compose.yaml compose.cpu.yaml',
                     'compose.yaml compose.cuda.yaml',
                     'compose.yaml compose.cpu.yaml compose.accounts.yaml compose.front.yaml',
                     'compose.yaml compose.cuda.yaml compose.accounts.yaml compose.front.yaml'):
            self.assertIn('`' + line + '`', self.text)

    def test_the_sign_in_secret_is_only_in_the_sign_in_block(self):
        always = self.text.index('Always:')
        sign_in = self.text.index('Only with sign-in, the directory of client secrets')
        session = self.text.index('secrets/accounts-session-secret"')
        self.assertLess(always, sign_in)
        self.assertLess(sign_in, session)
        self.assertNotIn('accounts-session-secret', self.text[always:sign_in])
        self.assertNotIn('secrets/accounts', self.text[always:sign_in])


class PrerequisiteAndSizeTests(unittest.TestCase):

    def setUp(self):
        self.text = read(SKILL_MD)

    def test_the_needs_section_comes_before_step_one_and_names_the_tools(self):
        needs = self.text.index('## Needs on the host')
        self.assertLess(needs, self.text.index('## 1. Look at the host'))
        for tool in ('bash, curl, tar, unzip, sha256sum, base64, python3', '`python3-venv`',
                     'Compose plugin'):
            self.assertIn(tool, self.text[needs:self.text.index('## 1. Look at the host')])

    def test_the_pull_is_sized_backgrounded_and_gated_on_free_disk(self):
        self.assertIn('about 11 GB', self.text)
        self.assertIn('about 20 GB free', self.text)
        self.assertIn('Run the pull in the background', self.text)

    def test_detect_host_reports_the_same_threshold_and_the_docker_root(self):
        detect = read(DETECT)
        self.assertIn('-lt 20971520', detect)            # 20 GiB in KiB
        self.assertIn('DockerRootDir', detect)


class JfkSampleTests(unittest.TestCase):

    def test_the_sample_is_named_by_its_url_and_its_hash(self):
        text = read(SKILL_MD)
        self.assertIn(JFK_URL, text)
        self.assertIn(JFK_SHA256, text)
        self.assertNotIn('/path/to/jfk.wav', text)       # no placeholder left to fill in by hand

    def test_the_contract_script_states_the_same_hash(self):
        self.assertIn(JFK_SHA256, read(SMOKE))


class DetectHostTests(unittest.TestCase):

    def test_it_is_posix_sh_and_uses_no_bash_only_construct(self):
        text = read(DETECT)
        self.assertEqual(text.splitlines()[0], '#!/bin/sh')
        lines = code_lines(text)
        self.assertGreater(len(lines), 40)               # control: the code lines were read
        for line in lines:
            self.assertIsNone(BASHISMS.search(line), line)

    def test_it_is_executable(self):
        self.assertTrue(os.access(DETECT, os.X_OK), DETECT)

    def test_it_parses_under_each_posix_shell_on_this_host(self):
        shells = posix_shells()
        if not shells:
            self.skipTest('no dash or busybox sh on this host: the static checks stand alone')
        for name, argv in shells:
            proc = subprocess.run(argv + ['-n', DETECT], capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, f'{name}: {proc.stderr}')

    def test_it_runs_under_each_posix_shell_and_prints_every_section(self):
        shells = posix_shells()
        if not shells:
            self.skipTest('no dash or busybox sh on this host: the static checks stand alone')
        for name, argv in shells:
            proc = subprocess.run(argv + [DETECT, '1'], capture_output=True, text=True, timeout=120)
            self.assertEqual(proc.returncode, 0, f'{name}: {proc.stderr}')
            for heading in ('== tools', '== host', '== container runtime', '== GPU',
                             '== ports', '== disk', 'home: '):
                self.assertIn(heading, proc.stdout, f'{name}: {heading}')


SIDECAR_NAME = 'personal-windows-host.md'
SIDECAR_REL = 'references/' + SIDECAR_NAME
SIDECAR = os.path.join(SKILL, 'references', SIDECAR_NAME)


def step_zero(text):
    """The section of SKILL.md between '## 0.' and the rules."""
    start = text.index('## 0. Ask about the situation')
    return text[start:text.index('## Rules that hold for the whole task')]


class ScenarioFirstTests(unittest.TestCase):
    """#127: the skill asks about the situation before it does anything and picks a path; the
    personal path is a sidecar document in the skill's own folder."""

    def setUp(self):
        self.text = read(SKILL_MD)

    def test_the_questions_come_before_the_rules_and_before_every_step(self):
        zero = self.text.index('## 0. Ask about the situation')
        self.assertLess(zero, self.text.index('## Rules that hold for the whole task'))
        self.assertLess(zero, self.text.index('## Needs on the host'))
        self.assertLess(zero, self.text.index('## 1. Look at the host'))

    def test_it_asks_who_where_the_gpu_is_the_os_where_the_app_runs_and_docker(self):
        block = step_zero(self.text).lower()
        for word in ('who will use it', 'gpu', 'nvidia', 'windows', 'vm', 'same network',
                     'internet', 'docker', 'in one message', 'skip'):
            self.assertIn(word, block, word)

    def test_the_table_names_all_three_paths(self):
        block = step_zero(self.text)
        self.assertIn('**No server is needed.**', block)
        self.assertIn('**Personal sidecar.**', block)
        self.assertIn('**Docker path.**', block)
        self.assertIn('`references/' + SIDECAR_NAME + '`', block)

    def test_the_old_ask_section_is_gone_so_nothing_is_asked_twice(self):
        self.assertNotIn('## What to ask the user first', self.text)

    def test_the_description_triggers_the_personal_case(self):
        head = self.text.split('\n---', 1)[0]
        description = [line for line in head.splitlines() if line.startswith('description:')][0]
        for word in ('personal', 'Windows', 'VM', 'no Docker', 'whisper-server.exe'):
            self.assertIn(word, description, word)

    def test_the_rules_still_say_never_0_0_0_0_for_the_sidecar_too(self):
        self.assertIn('never `0.0.0.0`', self.text)


class SidecarTests(unittest.TestCase):

    def setUp(self):
        self.text = read(SIDECAR)

    def test_the_file_exists_and_skill_md_links_it_with_when_to_read_it(self):
        self.assertTrue(os.path.isfile(SIDECAR))
        skill = read(SKILL_MD)
        self.assertIn(SIDECAR_REL, skill)
        self.assertIn('Read `' + SIDECAR_REL + '` and follow it', skill)

    def test_it_is_one_level_below_the_skill_folder(self):
        self.assertEqual(os.path.relpath(SIDECAR, SKILL).count(os.sep), 1)

    def test_the_command_has_the_route_the_app_posts_to_and_one_named_address(self):
        self.assertIn("'--inference-path', '/v1/audio/transcriptions'", self.text)
        self.assertIn("'--host', $ip", self.text)
        for line in self.text.splitlines():
            if line.lstrip().startswith(('$flags', "'--host'", '& $server')):
                self.assertNotIn('0.0.0.0', line)

    def test_it_never_binds_the_wildcard_address(self):
        for match in re.finditer(r'0\.0\.0\.0', self.text):
            around = self.text[max(0, match.start() - 60):match.end() + 60]
            self.assertRegex(around, r'(?i)never|do not|not `0\.0\.0\.0`|0\.0\.0\.0`?\.', around)

    def test_the_flags_taken_from_the_app_are_there_with_a_reason_each(self):
        for flag in ('-bs 5 -bo 5', '-sns', '--carry-initial-prompt', '--vad -vm', '-ng', '-nfa',
                     '--inference-path'):
            self.assertIn('| `' + flag, self.text, flag)

    def test_the_firewall_rule_is_limited_to_program_port_and_remote_subnet_and_has_an_undo(self):
        self.assertIn('New-NetFirewallRule', self.text)
        for part in ('-Program $server', '-LocalPort $port', '-RemoteAddress "$ip/$prefix"'):
            self.assertIn(part, self.text, part)
        self.assertIn('Remove-NetFirewallRule', self.text)
        self.assertIn('ask first', self.text)

    def test_the_key_the_app_needs_is_explained(self):
        # #129: from the app version that has it the key stays empty; the older app's behaviour
        # (any text, and the library's own error) is kept as one short line each
        self.assertIn('**leave it empty**', self.text)
        self.assertIn('enter any text', self.text)
        self.assertIn('Missing credentials', self.text)

    def test_it_no_longer_calls_the_server_old_but_keeps_one_line_for_an_older_app(self):
        self.assertIn('shows no notice for this server', self.text)
        self.assertIn('An older app', self.text)
        self.assertNotIn('What the app will say that is not true', self.text)

    def test_it_says_what_was_tested_and_what_was_not(self):
        self.assertIn('## What was tested, and what was not', self.text)
        self.assertIn('**Not tested:**', self.text)

    def test_it_holds_no_secret_like_value(self):
        self.assertIsNotNone(re.search(r'[A-Za-z0-9]{8,}', self.text))        # control: the scan has input
        for number, line in enumerate(self.text.splitlines(), 1):
            # a PowerShell cmdlet (Verb-Noun, letters only) can be that long and is no secret
            words = re.sub(r'\b[A-Z][a-z]+-[A-Za-z]+\b', '', line.replace('---', ''))
            self.assertIsNone(re.search(r'[A-Za-z0-9+_=-]{32,}', words),
                              f'line {number}: a long token-like run')
            self.assertIsNone(re.search(r'(?i)(bearer\s+\S{8,}|sk-[A-Za-z0-9]{10,}|ghp_|glpat-)', line),
                              f'line {number}')
            self.assertIsNone(re.search(r'(?i)\b(password|secret|token|api[_-]?key)\s*[:=]\s*\S{6,}', line),
                              f'line {number}')


class SidecarIsPartOfTheExportedSkillTests(unittest.TestCase):

    def test_the_skill_files_and_the_exported_zip_contain_it(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        import tempfile
        import zipfile
        from whisperwriter import skill_export
        self.assertIn(SIDECAR_REL, skill_export.skill_files())
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, 'skill.zip')
            skill_export.write_zip(dest, '0.3.1')
            with zipfile.ZipFile(dest) as z:
                names = z.namelist()
                self.assertIn('whisper-server-setup/' + SIDECAR_REL, names)
                self.assertEqual(z.read('whisper-server-setup/' + SIDECAR_REL),
                                 open(SIDECAR, 'rb').read())


if __name__ == '__main__':
    unittest.main()
