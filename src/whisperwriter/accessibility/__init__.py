# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Replace exactly the text that was pasted, through the system's accessibility interface (#85).

Off by default (`post_processing.exact_replace`): only input_simulation.py imports this package, and only
while the setting is on. Measurements, safety and the maintainer's decisions:
docs/research/accessibility-replace.md. The calls the paste code has to make: `Replacer` in replacer.py.

    rules.py      what may be replaced, the fixed words of a refusal, and what to do then
    programs.py   the programs it was measured with; no other one is ever asked for text
    replacer.py   the interface for the rest of the program; one thread, bounded waits
    uia.py        Windows, UI Automation
    uia_com.py    the COM interfaces uia.py needs

Rules for this package:

- It logs nothing, prints nothing and writes no file. What it reads of another program stays in
  local variables; its exceptions carry one of the words of rules.ACTIONS and nothing else.
- Importing it imports neither comtypes nor anything of Windows: `Replacer` loads the backend on its
  own thread at the first paste it is told about, so a user who has the feature off never has it.
"""
