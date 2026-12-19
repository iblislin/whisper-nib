#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Bring the human labels in line with the post-processing conventions, next to the human text.

Reads recordings/corrections.jsonl (and recordings/evalset/evalset.jsonl when it exists) and
adds two fields to every row it changes, never touching the text a person wrote:

    corrected_normalized   (evalset.jsonl: ref_normalized)   the label after the rules below
    normalized_rules       the rules version, e.g. "v1:keep_list_repair,fullwidth_comma,..."

`corrected` stays exactly as it is. The readers that score or train on labels
(tools/build_r4_user_set.py, whisperwriter.evalset.score) use the normalised text when the row has
it. The rules are src/whisperwriter/label_rules.py: only FORMATTING (the pipeline's
full-width comma, exclamation-to-period, collapse and CJK-Latin spacing steps) and the
keep-list repair (a known OpenCC mis-conversion the human left in, 隻有 for 只有; a measure
word such as 一隻有毛的貓 is skipped). No OpenCC conversion, no replacements.

    tools/normalize_labels.py --dry-run          # counts per rule, a few short spans, EVERY
                                                 # keep-list repair; writes nothing
    tools/normalize_labels.py                    # backup, then rewrite atomically

The real run copies the file to <name>.bak-<timestamp> next to it first, writes a temporary
file in the same directory and renames it over the original, and refuses (exit 3, nothing
written) if the file changed while it worked, so a correction appended meanwhile is never
lost. A row is rewritten only when it gains or changes the two fields; every other line is
copied byte for byte. Running it again changes nothing (exit 0, no backup).

Privacy: the output is counts and spans of a few characters, never a sentence.
"""
import argparse
import json
import os
import shutil
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from whisperwriter import label_rules  # noqa: E402
from whisperwriter import training_exclusion  # noqa: E402

EXAMPLES_PER_RULE = 3
# (file relative to the recordings folder, the human field, the field written next to it)
TARGETS = (('corrections.jsonl', 'corrected', 'corrected_normalized'),
           (os.path.join('evalset', 'evalset.jsonl'), 'ref', 'ref_normalized'))
# The field naming the record a row belongs to, per file (#186: an excluded record is skipped).
RECORD_FIELDS = {'corrections.jsonl': 'wav', os.path.join('evalset', 'evalset.jsonl'): 'source_wav'}


class FileChanged(RuntimeError):
    """The file changed between reading it and replacing it."""


class Report:
    def __init__(self, path):
        self.path = path
        self.lines = 0
        self.unparseable = 0
        self.labels = 0                 # rows with a human text to normalise
        self.excluded = 0               # rows of records excluded from training (#186), untouched
        self.rows_changed = 0           # rows whose normalised text differs from the human one
        self.rows_rewritten = 0         # rows that gain or change the two fields
        self.reformatted = 0            # rewritten rows whose line was not json.dumps' own format
        self.rule_rows = {name: 0 for name in label_rules.RULE_NAMES}
        self.rule_spans = {name: 0 for name in label_rules.RULE_NAMES}
        self.examples = {name: [] for name in label_rules.RULE_NAMES}
        self.repairs = []               # every keep-list repair: (line number, wav, before, after)
        self.output = None              # the new file content (bytes), when something changed


def _short_id(row):
    name = row.get('wav') or row.get('id') or ''
    return str(name)[:23]


def process_bytes(data, text_field, out_field, path='-', excluded=frozenset(), record_field='wav'):
    """(Report, new bytes or None when no line changes) for the content of one file.

    A row whose record (`record_field`: the wav of a correction, the source wav of an eval clip)
    is in `excluded` (training_exclusion, #186) is left exactly as it is, counted, and none of
    its text reaches the report."""
    report = Report(path)
    lines = data.split(b'\n')
    out = []
    for number, raw in enumerate(lines, 1):
        out.append(raw)
        if not raw.strip():
            continue
        report.lines += 1
        try:
            row = json.loads(raw.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            report.unparseable += 1
            continue
        text = row.get(text_field) if isinstance(row, dict) else None
        if not isinstance(text, str) or not text:
            continue
        if row.get(record_field) in excluded:
            report.excluded += 1
            continue
        report.labels += 1
        same_format = json.dumps(row, ensure_ascii=False).encode('utf-8') == raw
        new, changes = label_rules.normalize(text)
        if new != text:
            report.rows_changed += 1
        for name, found in changes.items():
            report.rule_rows[name] += 1
            report.rule_spans[name] += len(found)
            if name == 'keep_list_repair':
                report.repairs += [(number, _short_id(row), a, b) for a, b in found]
            elif len(report.examples[name]) < EXAMPLES_PER_RULE:
                report.examples[name].append(found[0])
        up_to_date = (row.get(out_field) == new
                      and row.get('normalized_rules') == label_rules.NORMALIZED_RULES)
        if new == text and out_field not in row:
            continue                    # nothing to say about this row
        if up_to_date:
            continue
        row[out_field] = new
        row['normalized_rules'] = label_rules.NORMALIZED_RULES
        line = json.dumps(row, ensure_ascii=False).encode('utf-8')
        report.rows_rewritten += 1
        report.reformatted += 0 if same_format else 1
        out[-1] = line
    new_data = b'\n'.join(out)
    if report.rows_rewritten == 0:
        return report, None
    report.output = new_data
    return report, new_data


def write_atomically(path, new_data, expected_stat, now=time.localtime):
    """Back the file up next to itself, then replace it with new_data. Raises FileChanged
    (nothing replaced) if the file is not the one that was read."""
    stamp = time.strftime('%Y%m%d-%H%M%S', now())
    backup = f'{path}.bak-{stamp}'
    n = 1
    while os.path.exists(backup):
        n += 1
        backup = f'{path}.bak-{stamp}-{n}'
    shutil.copy2(path, backup)
    tmp = f'{path}.tmp-normalize'
    mode = os.stat(path).st_mode & 0o777
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(new_data)
            f.flush()
            os.fsync(f.fileno())
        now_stat = os.stat(path)
        if (now_stat.st_size, now_stat.st_mtime_ns) != expected_stat:
            raise FileChanged(path)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return backup


def run_file(path, text_field, out_field, dry_run, excluded=frozenset(), record_field='wav'):
    """Process one file. (Report, backup path or None)."""
    st = os.stat(path)
    expected = (st.st_size, st.st_mtime_ns)
    with open(path, 'rb') as f:
        data = f.read()
    report, new_data = process_bytes(data, text_field, out_field, path, excluded, record_field)
    backup = None
    if new_data is not None and not dry_run:
        backup = write_atomically(path, new_data, expected)
    return report, backup


def print_report(report, dry_run, out=print):
    out(f'{report.path}: {report.lines} rows, {report.labels} with a human text, '
        f'{report.unparseable} not parseable (kept as they are)')
    out(f'  rows of records excluded from training, left as they are: {report.excluded}')
    out(f'  rows whose normalised text differs from the human text: {report.rows_changed}')
    out(f'  rows that {"would gain" if dry_run else "gained"} or {"would change" if dry_run else "changed"}'
        f' the two fields: {report.rows_rewritten}')
    if report.reformatted:
        out(f'  ({report.reformatted} of those rows were written in another JSON layout than '
            f'json.dumps uses; they are re-serialised, the other lines are copied byte for byte)')
    for name in label_rules.RULE_NAMES:
        out(f'  {name}: {report.rule_rows[name]} rows, {report.rule_spans[name]} places')
        if name == 'keep_list_repair':
            continue
        for before, after in report.examples[name]:
            out(f'      {before!r} -> {after!r}')
    out(f'  keep_list_repair, every one ({len(report.repairs)}): line, wav, before -> after')
    for number, wav, before, after in report.repairs:
        out(f'      {number:>5}  {wav}  {before!r} -> {after!r}')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--recordings', default=os.environ.get('WHISPER_RECORDINGS_DIR')
                    or os.path.join(REPO, 'recordings'))
    ap.add_argument('--dry-run', action='store_true',
                    help='print the counts, the examples and every keep-list repair; write nothing')
    args = ap.parse_args(argv)

    todo = [(os.path.join(args.recordings, rel), text, out, RECORD_FIELDS[rel])
            for rel, text, out in TARGETS]
    todo = [t for t in todo if os.path.isfile(t[0])]
    excluded = training_exclusion.excluded_wavs(args.recordings)
    if not todo or not os.path.isfile(todo[0][0]):
        print(f'ERROR: no corrections.jsonl in {args.recordings}', file=sys.stderr)
        return 2
    print(f'rules {label_rules.NORMALIZED_RULES}{"  (DRY RUN: nothing is written)" if args.dry_run else ""}')
    status = 0
    for path, text_field, out_field, record_field in todo:
        try:
            report, backup = run_file(path, text_field, out_field, args.dry_run, excluded,
                                      record_field)
        except FileChanged:
            print(f'ERROR: {path} changed while it was being normalised; nothing was replaced '
                  f'(a backup copy was made). Run again.', file=sys.stderr)
            status = 3
            continue
        print_report(report, args.dry_run)
        if backup:
            print(f'  backup: {backup}')
        elif not args.dry_run and report.rows_rewritten == 0:
            print('  nothing to change: no backup made, file untouched')
    return status


if __name__ == '__main__':
    sys.exit(main())
