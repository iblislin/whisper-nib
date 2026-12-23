#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
S5 of the GPU arm (#41): does a server's log hold recognised text? Numbers only.

    log_check.py LOG REFS.tsv [REFS.tsv ...]

The clips are Mandarin and no program here logs Chinese of its own, so ANY Chinese character in the log
is a finding, also text that differs from the reference. The number of lines is the control.
"""
import glob
import re
import sys

CHINESE = re.compile('[\u3400-\u4dbf\u4e00-\u9fff]')


def main(argv):
    with open(argv[0], encoding='utf-8', errors='replace') as f:
        log = f.read()
    sentences = set()
    for path in [p for a in argv[1:] for p in glob.glob(a)]:
        with open(path, encoding='utf-8') as f:
            sentences.update(line.rstrip('\n').split('\t', 1)[1] for line in f if '\t' in line)
    print('lines=%d sentences_checked=%d sentences_found=%d chinese_characters=%d' % (
        log.count('\n'), len(sentences), sum(s in log for s in sentences), len(CHINESE.findall(log))))


if __name__ == '__main__':
    main(sys.argv[1:])
