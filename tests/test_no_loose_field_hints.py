# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
No loose explanatory label in a hand-built block (#237 audit, maintainer 2026-12-21).

The settings form shows a setting's description as the tooltip of its title and of its control
(`Field` in `ui/widgets/form.py`, `setting_tooltip`); a line of text under the control is for what
the CURRENT choice means (`option_help`) or for live information. The 「設定檔」 block of the Misc
page missed that because it is built by hand: it wrote a paragraph as a `field-hint` label next to
two buttons. This scan fails when a `field-hint` role is given anywhere in `src/` outside the
schema-driven field code, so a hand-built block must either use the field widget and a tooltip or
name itself in ALLOWED below, with the reason.

The role is found as the string constant 'field-hint' in any call (`label.setProperty(ROLE,
'field-hint')`, a helper that takes a role) or assignment, not by line number: an entry is the file
and the name of the widget that gets the role, so editing around it does not break the list.

ALLOWED is the to-do list of the audit. A reason that starts with "to move to a tooltip" is work
that is still open; every other reason says why the line is right as a line of text. An entry that
no code needs any more fails the test, so the list cannot go stale.

Run: ~/venv/whisper-writer/bin/python -m unittest tests.test_no_loose_field_hints
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.join(REPO, 'src', 'whisperwriter')
ROLE_NAME = 'field-hint'

# (file, widget) -> why: the schema-driven field code itself, where the role belongs.
FIELD_CODE = {
    ('ui/widgets/form.py', 'self.hint_label'):
        'the Field adapter: the one line under a schema field that says what the current choice '
        'means (set_hint, option_help)',
    ('ui/settings_window.py', 'self.scope_label'):
        'the per-model scope line of a schema field (which model or profile the value is for)',
}

# (file, widget) -> why: hand-built blocks that write a field-hint label.
ALLOWED = {
    ('ui/wayland_block.py', 'self.hint'):
        'to move to a tooltip, see #237 audit: a paragraph (what the desktop will ask) next to '
        'the Set up button',
    ('ui/api_account.py', 'label'):
        'status lines, always useful (where the key is stored, the last failure); its manual-entry '
        'pointer "Or enter an API key by hand above." could become the sign-in button\'s tooltip, '
        'see #237 audit',
    ('ui/training_skill_row.py', 'self.hint_label'):
        'status line, always useful: what a download wrote and where',
    ('ui/model_list.py', 'self.folder_label'):
        'status line, always useful: the folder the listed models are in',
    ('ui/token_rate_chart.py', 'self.subtitle'):
        'status line, always useful: what the chart shows now',
    ('ui/drop_zone.py', 'self.types_label'):
        'caption of the drop zone, always useful: which files it takes',
    ('ui/export_toolbox.py', 'self.style_hint'):
        'what the chosen subtitle format keeps (one line that follows the choice, like option_help)',
    ('ui/export_toolbox.py', 'self.audio_hint'):
        'what the chosen audio format is (one line that follows the choice, like option_help)',
    ('ui/review_dialog.py', 'hint'):
        'per-row status in the import review: 「You changed this one」',
    ('ui/transcripts_view.py', 'self.eta_label'):
        'status, always useful: time left of a queue item',
    ('ui/transcripts_view.py', 'self.status_line'):
        'status line, always useful: the page\'s last result',
    ('ui/transcripts_view.py', 'self.empty_hint'):
        'empty state, always useful: what to do while the list is empty',
    ('ui/transcripts_view.py', 'self.review_hint'):
        'empty state, always useful: what to do while no transcript is open',
    ('ui/widgets/choice_modal.py', 'hint'):
        'the body text of a modal the user must answer, not a settings block',
}


def describe(node, parent):
    """The widget (or call) that receives the role: the name part of the allow-list key."""
    if isinstance(parent, ast.Call):
        func = parent.func
        if isinstance(func, ast.Attribute) and func.attr == 'setProperty':
            return ast.unparse(func.value)
        return f'{ast.unparse(func)}(...)'
    if isinstance(parent, ast.Assign):
        return ast.unparse(parent.targets[0])
    return '<other>'


def scan(root):
    """[(file relative to root, widget)] for every place that gives the field-hint role."""
    found = []
    for folder, _dirs, files in os.walk(root):
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, root).replace(os.sep, '/')
            with open(path, encoding='utf-8') as f:
                tree = ast.parse(f.read(), rel)
            parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and node.value == ROLE_NAME:
                    found.append((rel, describe(node, parents.get(node))))
    return found


class NoLooseFieldHints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found = scan(PACKAGE)

    def test_the_scan_finds_the_roles_that_exist(self):
        """Control: it reads the package, so an empty result below is not a scan that never ran."""
        self.assertGreater(len(self.found), 10)
        self.assertIn(('ui/widgets/form.py', 'self.hint_label'), self.found)

    def test_the_scan_finds_a_planted_use(self):
        """Positive control: a hand-built block that writes a loose hint is found, in each form."""
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(os.path.join(root, 'ui'))
            with open(os.path.join(root, 'ui', 'block.py'), 'w', encoding='utf-8') as f:
                f.write("def build(label, other):\n"
                        "    label.setProperty(ROLE, 'field-hint')\n"
                        "    make_label('text', 'field-hint')\n"
                        "    role = 'field-hint'\n"
                        "    '''field-hint inside a longer docstring is no use of the role'''\n")
            self.assertEqual(sorted(scan(root)), [('ui/block.py', 'label'),
                                                  ('ui/block.py', 'make_label(...)'),
                                                  ('ui/block.py', 'role')])

    def test_every_use_is_field_code_or_named_with_its_reason(self):
        loose = sorted({use for use in self.found if use not in FIELD_CODE and use not in ALLOWED})
        self.assertEqual(loose, [], 'a field-hint label outside the schema-driven field code: a '
                         'description belongs in the tooltip of the field widget (ui-design.md, '
                         'Help text); a real status line goes into ALLOWED with its reason')

    def test_the_lists_have_no_stale_entry(self):
        used = set(self.found)
        for table in (FIELD_CODE, ALLOWED):
            for key, reason in table.items():
                self.assertTrue(reason.strip(), key)
                self.assertIn(key, used, f'{key} no longer gives the role; remove the entry')


if __name__ == '__main__':
    unittest.main()
