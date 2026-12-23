#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85, Windows TEST machines only: the program's own module (whisperwriter.accessibility) on real
programs. The programs, the keyboard and all the safety of uia_matrix.py, whose docstring says how to
run it; the calls are those replacer.py asks the paste code to make.

  python uia_module.py --src FOLDER_WITH_whisperwriter --out results.jsonl [--repeat 30] [--only ...]

It never touches the clipboard: the text goes in, and over the selection, as Unicode key events.
"""
import argparse
import json
import os
import shutil
import sys
import time
import traceback
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uia_matrix as matrix  # noqa: E402
from uia_matrix import BACK, CTRL, DELETE, HOME, LEFT, Stop  # noqa: E402

BEFORE, PASTED = '前文abc ', '今天天氣很好,我們去散步。'
FIXED = '今天天氣很好,我們一起去公園散步吧。'
# name: (in front of the paste, the paste, its correction, typed behind it, caret to the front?)
CASES = {
    'typed on': (BEFORE, PASTED, FIXED, '12', False),
    'caret in front': (BEFORE, PASTED, FIXED, '', True),
    'space behind': (BEFORE, PASTED + ' ', FIXED + ' ', '12', False),
    'emoji around': ('前文😀 ', PASTED, FIXED, '😀12', False),
    'emoji inside': (BEFORE, '天氣很好😀去散步。', '天氣很好😀一起去散步。', '12', False),
}


class Run(matrix.Run):
    """`self.replacer` in place of the probe's own rules."""

    def fill(self, before, pasted):
        self.hands.chord(CTRL, ord('A'))
        self.hands.chord(DELETE)
        self.hands.type(before)
        self.hands.type(pasted)
        self.replacer.pasted(pasted, self.hands.window)

    def case(self, before, pasted, fixed, behind, front):
        self.fill(before, pasted)
        self.replacer.still_selected()          # returns when pasted() is done: then the user types
        if front:
            self.hands.chord(CTRL, HOME)
            self.hands.type('12')
        elif behind:
            self.hands.type(behind)
        time.sleep(0.1)
        began = time.perf_counter()
        answer = self.replacer.select(pasted, self.hands.window)
        self.times.append(time.perf_counter() - began)
        if answer.action != 'selected':
            return f'{answer.action}: {answer.reason}'
        if not self.replacer.still_selected():
            return 'not selected any more'
        self.hands.type(self.core(fixed))
        if not self.replacer.arrived(fixed):
            return 'notify'
        self.hands.type('|')
        want = f'12|{before}{fixed}' if front else f'{before}{fixed}{behind}|'
        got = self.shown(want)
        if not got:                         # Word had not saved yet: the last look decides
            time.sleep(2)
            got = self.shown(want) or 'the file could not be read'
        if got == want:
            return 'right'
        self.r.setdefault('first_wrong', got)       # the probe's own document, its own text
        return 'caret-wrong' if got.replace('|', '') == want.replace('|', '') else 'WRONG'

    def text(self, repeat):
        self.times = []
        for name, case in CASES.items():
            self.r[name] = dict(Counter(self.case(*case) for _ in range(repeat)))
        self.r['select_ms'] = [round(1000 * f(self.times), 1) for f in (min, max)]
        # refusals
        self.fill(BEFORE, PASTED)
        self.replacer.still_selected()
        for key in (LEFT, BACK):
            self.hands.chord(key)
        self.hands.type('z')
        self.r['changed'] = self.replacer.select(PASTED, self.hands.window).reason
        self.fill(PASTED, PASTED)
        self.r['twice'] = self.replacer.select(PASTED, self.hands.window).reason
        self.r['another text'] = self.replacer.select(FIXED, self.hands.window).reason

    def refused(self):
        """A field that must not be read: what is answered after a paste into it."""
        self.hands.type(PASTED)
        self.replacer.pasted(PASTED, self.hands.window)
        self.r['answer'] = self.replacer.select(PASTED, self.hands.window).reason


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--src', required=True, help='the folder that holds the package whisperwriter')
    parser.add_argument('--out', required=True)
    parser.add_argument('--only', default='')
    parser.add_argument('--repeat', type=int, default=30)
    parser.add_argument('--idle', type=float, default=600, help='see uia_matrix.py')
    options = parser.parse_args()
    sys.path.insert(0, options.src)
    from whisperwriter.accessibility import replacer, rules

    def say(result):
        with open(options.out, 'a', encoding='utf-8') as out:
            out.write(json.dumps(result, ensure_ascii=False) + '\n')

    def run_one(desktop, hands, back, result):
        run = Run(desktop, hands, back, result)
        run.replacer, run.core = module, rules.core
        # Run.describe() is the probe's; the module decides for itself what it may read.
        run.describe = lambda: None
        return run

    module, end = replacer.Replacer(), None
    try:
        if matrix.idle_seconds() < options.idle:
            raise Stop('somebody used this desktop a moment ago')
        person = matrix.Person()
        work = os.path.join(HERE, 'work')
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(work)
        from uia_probe import Automation
        desktop = Automation()                  # WordPad's text is read back with it
        matrix_run, matrix.Run = matrix.Run, run_one
        for name, (command, kind, back) in matrix.programs(work).items():
            if options.only and name not in options.only.split(','):
                continue
            # What must be refused is one try; everything else is repeated.
            if kind == 'password' or name.endswith('-editable') or name == 'vscode':
                Run.text = lambda self, repeat: self.refused()
            else:
                Run.text = REPEATED
            try:
                say(matrix.try_program(desktop, person, name, command, 'text', back, options.repeat,
                                       None))
            except Exception as error:
                where = traceback.extract_tb(error.__traceback__)[-1]
                say({'program': name, 'error': type(error).__name__,
                     'at': f'{os.path.basename(where.filename)}:{where.lineno}'})
        matrix.Run = matrix_run
        end = {'finished': True}
    except Stop as error:
        end = {'stopped': str(error)}
    end['generated'] = sorted(m for m in ('comtypes.client', 'comtypes.gen') if m in sys.modules)
    module.close()
    say(end)


REPEATED = Run.text

if __name__ == '__main__':
    main()
