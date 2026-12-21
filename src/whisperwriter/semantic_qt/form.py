# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Moved (#16, Tasks A2 and F4): the field is `whisperwriter.ui.widgets.form.Field` over
fomantic-qt's `FormField`, the error state, the focus fade and the prompt label are
`whisperwriter.ui.widgets.form_state`, the colour and popup helpers `whisperwriter.ui.widgets.colour`.
The names stay importable here until Task Z deletes semantic_qt.
"""
from whisperwriter.ui.widgets.colour import css_color, popup_text, qcolor, set_note  # noqa: F401
from whisperwriter.ui.widgets.form import Field  # noqa: F401
from whisperwriter.ui.widgets.form_state import (  # noqa: F401
    FocusFade, PromptLabel, has_error_state, set_error_state,
)
