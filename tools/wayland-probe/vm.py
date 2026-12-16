#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Real Wayland desktops in virtual machines, for the questions of issue #49.

    vm.py create gnome              build the disk from the distribution's cloud image (~15 min)
    vm.py start gnome               boot it, wait for ssh
    vm.py ssh gnome CMD...          run a command in the guest (as the desktop user)
    vm.py session gnome CMD...      the same, inside the logged-in desktop session
    vm.py put gnome LOCAL REMOTE    copy a file into the guest
    vm.py key gnome ctrl_r          press and release one key; chords: ctrl+alt+t
    vm.py down|up gnome KEY         one half of a key press (hold-to-talk)
    vm.py type gnome TEXT           type ASCII text, key by key
    vm.py click gnome X Y           left click at a pixel of the screenshot
    vm.py shot gnome FILE.png       screenshot
    vm.py stop gnome                shut the guest down
    vm.py snapshot|restore gnome T  internal qcow2 snapshot of the stopped machine

Key presses and clicks go through QEMU's virtual USB keyboard and tablet (QMP input-send-event):
to the guest's kernel and compositor they are a person's. Nothing here touches the host's display
or input devices.

Where the disks are: $WN49_DIR (default ~/.cache/wn49). `create` expects the cloud image in
$WN49_DIR/dl (the names are in MACHINES; check them against the distribution's signed checksums
first). ssh is forwarded to 127.0.0.1 only; the account's password is the throwaway word below.
Needs: qemu-system-x86_64, qemu-img, xorriso, ssh, a usable /dev/kvm, systemd-run.
"""
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('WN49_DIR', Path.home() / '.cache/wn49'))
USER, PASSWORD = 'nib', 'nibnib'

# name -> cloud image, ssh port on 127.0.0.1, cloud-init file in guest/
MACHINES = {
    'gnome': ('Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2', 22491, 'fedora-gnome.yaml'),
    'ubuntu': ('ubuntu-26.04-server-cloudimg-amd64.img', 22492, 'ubuntu-gnome.yaml'),
    'kde': ('Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2', 22493, 'fedora-kde.yaml'),
    'wlr': ('Arch-Linux-x86_64-cloudimg.qcow2', 22494, 'arch-wlr.yaml'),
}
DISK_SIZE = '24G'

# ASCII -> (qcode, shifted) on a US layout
PLAIN = {' ': 'spc', '\n': 'ret', '-': 'minus', '=': 'equal', '[': 'bracket_left',
         ']': 'bracket_right', ';': 'semicolon', "'": 'apostrophe', '`': 'grave_accent',
         '\\': 'backslash', ',': 'comma', '.': 'dot', '/': 'slash'}
SHIFTED = dict(zip('!@#$%^&*()', '1234567890')) | {
    '_': 'minus', '+': 'equal', '{': 'bracket_left', '}': 'bracket_right', ':': 'semicolon',
    '"': 'apostrophe', '~': 'grave_accent', '|': 'backslash', '<': 'comma', '>': 'dot',
    '?': 'slash'}


class Machine:
    def __init__(self, name):
        self.name = name
        self.image, self.port, self.seed = MACHINES[name]
        self.disk = ROOT / f'wn49-{name}.qcow2'
        self.run = ROOT / f'run-{name}'
        self.qmp_path = self.run / 'qmp.sock'

    # --- life cycle -------------------------------------------------------------------------

    def create(self):
        if self.disk.exists():
            sys.exit(f'{self.disk} exists already')
        self.run.mkdir(parents=True, exist_ok=True)
        key = ROOT / 'id_wn49'
        if not key.exists():
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'wn49',
                            '-f', str(key)], check=True)
        seed = self.run / 'seed'
        seed.mkdir(exist_ok=True)
        text = (HERE / 'guest' / self.seed).read_text()
        for mark, value in (('@USER@', USER), ('@PASSWORD@', PASSWORD),
                            ('@KEY@', key.with_suffix('.pub').read_text().strip())):
            text = text.replace(mark, value)
        (seed / 'user-data').write_text(text)
        (seed / 'meta-data').write_text(f'instance-id: wn49-{self.name}\n'
                                        f'local-hostname: wn49-{self.name}\n')
        subprocess.run(['xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r',
                        '-o', str(self.run / 'seed.iso'), str(seed)], check=True)
        shutil.copyfile(ROOT / 'dl' / self.image, self.disk)
        subprocess.run(['qemu-img', 'resize', '-q', str(self.disk), DISK_SIZE], check=True)
        self.start(wait=False)
        print(f'installing; progress: {self.run / "serial.log"}. The guest reboots into the '
              f'desktop when it is done.')

    def start(self, wait=True):
        if self.qmp_path.exists():
            try:
                self.qmp('query-status')
                print('already running')
                return
            except OSError:
                self.qmp_path.unlink()
        command = [
            'systemd-run', '--user', '--scope', '--collect', '--quiet',
            f'--unit=wn49-{self.name}-{int(time.time())}', '--slice=background.slice',
            '--nice=19', '-p', 'CPUWeight=20', '-p', 'MemoryMax=8G',
            'qemu-system-x86_64', '-name', f'wn49-{self.name}', '-machine', 'q35,accel=kvm',
            '-cpu', 'host', '-smp', '4', '-m', '6G', '-display', 'none',
            '-device', 'virtio-vga,xres=1280,yres=800',
            '-device', 'qemu-xhci', '-device', 'usb-kbd', '-device', 'usb-tablet',
            '-device', 'virtio-rng-pci',
            '-drive', f'file={self.disk},if=virtio,discard=unmap',
            '-nic', f'user,model=virtio,hostfwd=tcp:127.0.0.1:{self.port}-:22',
            '-serial', f'file:{self.run / "serial.log"}',
            '-qmp', f'unix:{self.qmp_path},server=on,wait=off',
        ]
        seed = self.run / 'seed.iso'
        if seed.exists():
            command += ['-drive', f'file={seed},media=cdrom,readonly=on']
        with open(self.run / 'qemu.log', 'ab') as log:
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                             start_new_session=True)
        for _ in range(50):
            if self.qmp_path.exists():
                break
            time.sleep(0.2)
        else:
            sys.exit((self.run / 'qemu.log').read_text()[-2000:])
        if wait:
            self.wait_ssh()

    def wait_ssh(self, seconds=180):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.ssh(['true'], quiet=True).returncode == 0:
                return
            time.sleep(2)
        sys.exit(f'no ssh within {seconds} s')

    def stop(self):
        try:
            self.qmp('system_powerdown')
        except OSError:
            print('not running')
            return
        for number in range(60):
            time.sleep(1)
            try:
                # GNOME answers the power button with a dialog; ask systemd as well
                if number == 3:
                    self.ssh(['sudo systemctl poweroff'], quiet=True)
                self.qmp('query-status')
            except OSError:
                return
        self.qmp('quit')

    def snapshot(self, verb, tag):
        flag = {'snapshot': '-c', 'restore': '-a'}[verb]
        subprocess.run(['qemu-img', 'snapshot', flag, tag, str(self.disk)], check=True)

    # --- the guest --------------------------------------------------------------------------

    def ssh_options(self):
        return ['-i', str(ROOT / 'id_wn49'), '-o', 'IdentitiesOnly=yes', '-F', '/dev/null',
                '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                '-o', 'LogLevel=ERROR', '-o', 'ConnectTimeout=5']

    def ssh(self, words, quiet=False, **kw):
        if quiet:
            kw |= {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}
        return subprocess.run(['ssh', *self.ssh_options(), '-p', str(self.port),
                               f'{USER}@127.0.0.1', ' '.join(words)], **kw)

    def session(self, words, **kw):
        """Run a command as a child of the user's systemd, with the desktop session's variables."""
        inner = ' '.join(words)
        return self.ssh(['systemd-run --user --quiet --wait --pipe --collect -- bash -lc '
                         + shlex.quote(inner)], **kw)

    def put(self, local, remote):
        return subprocess.run(['scp', '-q', *self.ssh_options(), '-P', str(self.port), '-r',
                               local, f'{USER}@127.0.0.1:{remote}'])

    # --- QMP --------------------------------------------------------------------------------

    def qmp(self, command, **arguments):
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(20)
            sock.connect(str(self.qmp_path))
            stream = sock.makefile('rw')
            stream.readline()
            for request in ({'execute': 'qmp_capabilities'},
                            {'execute': command, 'arguments': arguments}):
                stream.write(json.dumps(request) + '\n')
                stream.flush()
                while True:
                    line = stream.readline()
                    if not line:
                        raise OSError('QMP closed')
                    answer = json.loads(line)
                    if 'return' in answer:
                        break
                    if 'error' in answer:
                        raise RuntimeError(answer['error'])
            return answer['return']

    def key_event(self, qcode, down):
        self.qmp('input-send-event', events=[
            {'type': 'key', 'data': {'down': down, 'key': {'type': 'qcode', 'data': qcode}}}])

    def chord(self, chord, hold=0.06):
        keys = chord.split('+')
        for key in keys:
            self.key_event(key, True)
            time.sleep(0.02)
        time.sleep(hold)
        for key in reversed(keys):
            self.key_event(key, False)
            time.sleep(0.02)

    def type(self, text):
        for char in text:
            if char in SHIFTED:
                self.chord(f'shift+{SHIFTED[char]}', hold=0.02)
            elif char.isupper():
                self.chord(f'shift+{char.lower()}', hold=0.02)
            else:
                self.chord(PLAIN.get(char, char), hold=0.02)

    def click(self, x, y):
        self.shot(self.run / 'size.png')
        width, height = png_size(self.run / 'size.png')
        self.qmp('input-send-event', events=[
            {'type': 'abs', 'data': {'axis': 'x', 'value': int(x * 32767 / width)}},
            {'type': 'abs', 'data': {'axis': 'y', 'value': int(y * 32767 / height)}}])
        time.sleep(0.1)
        for down in (True, False):
            self.qmp('input-send-event',
                     events=[{'type': 'btn', 'data': {'down': down, 'button': 'left'}}])
            time.sleep(0.08)

    def shot(self, path):
        self.qmp('screendump', filename=str(Path(path).absolute()), format='png')


def png_size(path):
    with open(path, 'rb') as f:
        head = f.read(24)
    return int.from_bytes(head[16:20], 'big'), int.from_bytes(head[20:24], 'big')


def main():
    if len(sys.argv) < 3 or sys.argv[2] not in MACHINES:
        sys.exit(__doc__)
    verb, vm, rest = sys.argv[1], Machine(sys.argv[2]), sys.argv[3:]
    if verb in ('create', 'start', 'stop'):
        getattr(vm, verb)()
    elif verb in ('ssh', 'session'):
        sys.exit(getattr(vm, verb)(rest).returncode)
    elif verb == 'put':
        sys.exit(vm.put(*rest).returncode)
    elif verb == 'key':
        for chord in rest:
            vm.chord(chord)
            time.sleep(0.15)
    elif verb in ('down', 'up'):
        vm.key_event(rest[0], verb == 'down')
    elif verb == 'type':
        vm.type(' '.join(rest))
    elif verb == 'click':
        vm.click(int(rest[0]), int(rest[1]))
    elif verb == 'shot':
        vm.shot(rest[0])
    elif verb in ('snapshot', 'restore'):
        vm.snapshot(verb, rest[0])
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
