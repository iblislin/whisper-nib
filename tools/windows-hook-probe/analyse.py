# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Per injection of scenarios.ps1: how many right-Ctrl key-downs each hook saw (with the flags of the
event), and what the injector reported. Usage: analyse.py <folder with the *.log files>
"""
import pathlib
import re
import sys

d = pathlib.Path(sys.argv[1])
hooks = {}
for name in ('hookM', 'hookH', 'hookM2', 'eater'):
    f = d / f'{name}.log'
    if not f.exists():
        continue
    lines = f.read_text(encoding='utf-8').splitlines()
    print(name, lines[0].split(' ', 2)[2], '|', lines[1].split(' ', 2)[2])
    hooks[name] = [(int(m['t']), m['msg'], m['flags'], m['fg']) for m in
                   (re.search(r'time=(?P<t>\d+) msg=(?P<msg>\w+) vk=a3 flags=(?P<flags>\w+) fg=(?P<fg>\d+)', l)
                    for l in lines) if m]
for f in sorted(d.glob('i*.log')):
    text = f.read_text(encoding='utf-8')
    sent = re.search(r'from=(\d+) to=(\d+) n=(\d+) returns=(\S+)', text)
    front = re.search(r'front (\w+) target_pid=(\d+) fg_pid=(\d+)', text)
    who = re.search(r'elevated=(\d) integrity=(\w+)', text)
    row = [f.stem, f'injector_il={who[2] if who else "?"}', f'front={front[1] if front else "?"}']
    if sent:
        lo, hi = int(sent[1]), int(sent[2]) + 300
        row.append(f'sendinput={sent[4]}')
        for name, events in hooks.items():
            downs = [e for e in events if lo <= e[0] <= hi and e[1] == '100']
            flags = sorted({e[2] for e in downs})
            row.append(f'{name}={len(downs)}{flags if flags else ""}')
    else:
        row.append('NOT SENT: ' + ' | '.join(l.split(' ', 2)[2] for l in text.splitlines()[1:]))
    print('  '.join(row))
for f in sorted(d.glob('p*.log')) + [d / 'swM.log', d / 'tgtM.log', d / 'tgtH.log']:
    if f.exists():
        last = f.read_text(encoding='utf-8').splitlines()
        print(f.stem, '|', last[0].split(' ', 2)[2], '|', last[-1].split(' ', 2)[2])
