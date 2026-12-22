# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Renders docs/semantic-gap.md from the live walk, the source scan and the registry."""
import collections

from semantic_gap_elements import (
    CONTAINER, ELEMENTS, HARNESS, NON_TREE, PLAIN, RAW_CLASS_ELEMENT, STATE_NAMES, STYLED,
)
STATUS_ORDER = (HARNESS, STYLED, PLAIN)
MARK = {'yes': 'yes', 'no': '**no**', 'n/a': 'n/a'}
EXAMPLES = 4


def claim_map(entries=ELEMENTS):
    """{walker key: entry}; a key claimed twice raises."""
    claimed = {}
    for entry in entries:
        for key in entry.keys:
            if key in claimed:
                raise ValueError(f'{key} is claimed by {claimed[key].name!r} and {entry.name!r}')
            claimed[key] = entry
    return claimed


def before_status(entry):
    return (entry.was or {}).get('status', entry.status)


def counts(statuses):
    c = collections.Counter(statuses)
    return [c.get(s, 0) for s in STATUS_ORDER]


def plural(n, word):
    return f'{n} {word}' + ('' if n == 1 else 's')


def cell(text):
    return str(text).replace('|', '\\|').replace('\n', ' ')


def render(rows, scenes, raw_widgets, entries=ELEMENTS):
    claimed = claim_map(entries)
    by_entry = collections.defaultdict(list)
    for row in rows:
        by_entry[claimed[row.key()].name].append(row)

    visual = [e for e in entries if e.status != CONTAINER]
    non_tree = [(name, comp, status, why) for name, comp, status, why in NON_TREE]
    out = []
    w = out.append
    w('# Semantic gap inventory (rc.5 item 2)\n')
    w('Every element of every WhisperNib window and state, found two independent ways, mapped '
      'to the Fomantic UI component and variation it stands for, with its status and its '
      'hover / active / focus / disabled / loading states. **Generated** by '
      '`tools/semantic_gap.py --doc docs/semantic-gap.md` from the live widget-tree walk, the '
      'source scan and the hand-kept registry `tools/semantic_gap_elements.py`; '
      '`tests/test_semantic_gap.py` fails when this file is stale, a walked widget has no '
      'registry entry, or a declared state disagrees with the stylesheet. Do not edit by hand.\n')

    w('## Summary\n')
    before = counts([before_status(e) for e in visual] + [s for _n, _c, s, _w in non_tree])
    after = counts([e.status for e in visual] + [s for _n, _c, s, _w in non_tree])
    w('Counted per element KIND (containers are not counted); the platform elements deliberately '
      'left native are in the count.\n')
    w('| | harness | styled | plain | total |')
    w('|---|---|---|---|---|')
    w(f'| start of rc.5 | {before[0]} | {before[1]} | {before[2]} | {sum(before)} |')
    w(f'| after rc.5 | {after[0]} | {after[1]} | {after[2]} | {sum(after)} |\n')
    w('Both rows are computed from the registry as it is now. Since #16 (Task A3) `harness` means '
      'the widget IS a `fomantic_qt` class, so the 13 elements that were `harness` (verified '
      'against a fomantic-qt harness, still drawn by an app-owned widget) at the end of rc.5 count as '
      '`styled` in both rows until their family task of the adoption plan lands; the rc.5 figures '
      'were 13 harness / 35 styled / 4 plain.\n')
    in_plain = sorted({claimed[row.key()].name for row in rows if claimed[row.key()].status == PLAIN})
    w(f'The walk covered **{len(scenes)}** scenes. Widgets of a `plain` element in them: '
      + (', '.join(in_plain) if in_plain else 'none') + '. (Widget counts are not in this '
      'document: they follow the machine, e.g. how many rows the diagnostics table has; '
      '`tools/semantic_gap.py --walk` prints them.)\n')
    missing = [(e.name, s) for e in visual for s in STATE_NAMES if e.states.get(s) == 'no']
    w(f'States still **missing** where Fomantic defines them and the application can reach them: '
      f'{len(missing)}'
      + (' (' + '; '.join(f'{n}: {s}' for n, s in missing) + ').\n' if missing else '.\n'))

    w('## Legend\n')
    w('- **harness**: the widget IS a `fomantic_qt` class (the walk reports it as '
      '`fomantic_qt.<module>.<Class>`, #16) and fomantic-qt (`coverage.yaml`) has a component with '
      'a harness for this component AND variation; the row names it. An element still drawn by '
      'an app-owned widget is `styled`, with `harness after #16 F<n>` in its notes.')
    w('- **styled**: approximated by our theme (values from the Fomantic CSS, '
      '`docs/ui-theme.md`), no harness verifies this variation, or the element is app-specific.')
    w('- **plain**: the plain Qt look, or absent where Fomantic has the element.')
    w('- states: `yes` present; **no** missing (Fomantic defines it and the application can reach '
      'it); `n/a` Fomantic has none for this component or the application never shows it. '
      '`active` is the pressed look, or the selected / on look Fomantic calls `.active`.')
    w('- **how the states are known**: `qss` = read from the stylesheet rules that reach the '
      'live widgets (the tool checks them on every run; a widget-local stylesheet that sets the '
      'same property beats the application sheet, so such a case is listed under *masked*); '
      '`painted` = a custom `paintEvent`, read from the code named in the notes.\n')

    w('## Elements\n')
    w('| Element | Fomantic component: variation | Status | Harness row | hover | active | focus '
      '| disabled | loading | In the walk | Fixed in rc.5 |')
    w('|---|---|---|---|---|---|---|---|---|---|---|')
    for e in entries:
        if e.status == CONTAINER:
            continue
        seen = by_entry.get(e.name, [])
        scenes_seen = sorted({r.scene for r in seen})
        where = (f'seen in {plural(len(scenes_seen), "scene")}' if seen
                 else 'not a widget in the tree')
        fixed = []
        if e.was and e.was.get('status', e.status) != e.status:
            fixed.append(f'was {e.was["status"]}')
        if e.fixed:
            fixed.append(e.fixed)
        states = [MARK[e.states.get(s, 'n/a')] for s in STATE_NAMES]
        w(f'| {cell(e.name)} | {cell(e.fomantic)} | {e.status} | {e.harness or ""} | '
          + ' | '.join(states) + f' | {where} | {cell("; ".join(fixed))} |')
    w('')
    w('Notes per element:\n')
    for e in entries:
        if e.status == CONTAINER or not e.notes:
            continue
        w(f'- **{e.name}**: {e.notes}')
    w('')

    w('### Not widgets in the tree\n')
    w('| Element | Fomantic | Status | Why |')
    w('|---|---|---|---|')
    for name, comp, status, why in non_tree:
        w(f'| {cell(name)} | {cell(comp)} | {status} | {cell(why)} |')
    w('')

    w('### Containers (no look of their own, not counted)\n')
    containers = [e for e in entries if e.status == CONTAINER]
    for e in containers:
        w('- ' + ', '.join(f'`{k}`' for k in e.keys))
    w('')

    w('## Live walk, by scene\n')
    w('Each window, page, modal and popup is built offscreen at its '
      'minimum size in zh-TW with synthetic data (`tools/semantic_gap.py`). The main window\'s '
      'pages are all in its widget tree at once, so each widget is attributed to the page that '
      'holds it. Each line lists the element kinds found in that scene.\n')
    scene_rows = collections.defaultdict(list)
    for row in rows:
        scene_rows[row.scene].append(row)
    for scene in scenes:
        names = sorted({claimed[r.key()].name for r in scene_rows[scene]
                        if claimed[r.key()].status != CONTAINER})
        w(f'- **{scene}**: ' + (', '.join(names) or 'containers only'))
    w('')

    w('## Source scan: raw Qt widgets created outside `src/whisperwriter/ui/widgets/`\n')
    w('Every call of a `QtWidgets` widget class in `src/` (AST, not text), grouped by class. '
      'A raw widget is fine when the stylesheet styles its class; the column says which element '
      'it becomes. Each place is the file and the class or function the call is in, not a line '
      'number, so an edit elsewhere in a file leaves this section as it is; each place is listed '
      'once, sorted, and the Calls column counts every call.\n')
    by_class = collections.defaultdict(list)     # class -> one entry per call
    for path, scope, cls in raw_widgets:
        by_class[cls].append(f'{path} {scope}' if scope else path)
    w('| Qt class | Calls | Becomes (element) | Where |')
    w('|---|---|---|---|')
    for cls in sorted(by_class):
        calls = by_class[cls]
        places = sorted(set(calls))
        shown = ', '.join(places[:EXAMPLES]) + (f' and {len(places) - EXAMPLES} more' if len(places) > EXAMPLES else '')
        becomes = RAW_CLASS_ELEMENT.get(cls) or '(a layout widget, no look of its own)'
        w(f'| `{cls}` | {len(calls)} | {cell(becomes)} | {cell(shown)} |')
    w('')

    w('## Deferred: needs a change outside the rc.5 item 2 fence\n')
    deferred = [e for e in entries if e.deferred]
    if deferred:
        w('| Element | What it needs |')
        w('|---|---|')
        for e in deferred:
            w(f'| {cell(e.name)} | {cell(e.deferred)} |')
    w('')
    return '\n'.join(out) + '\n'
