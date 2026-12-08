# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The values a model recommends for its model-scoped settings (0.2.1 #13, design section 5,
option A): src/whisperwriter/model_recommendations.yaml, shipped with the app (the PyInstaller spec puts it next
to the modules).

A recommendation is never applied by itself: it is only an input of the review
(config_review.model_rows), which shows 「目前值 → 建議值」 and writes what the user accepts into
the model's override (design section 6).
"""
import os
import typing

import yaml

from whisperwriter import config_models
from whisperwriter import i18n
from whisperwriter import model_ids

FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'model_recommendations.yaml')


class Recommendation(typing.NamedTuple):
    keys: tuple          # the setting's key path
    value: typing.Any    # the recommended value, as the file stores it
    reason: dict         # {'en': ..., 'zh_TW': ...}
    source: str


def problems(data):
    """What is wrong with the parsed file: [(where, message)]; empty when it is sound."""
    found = []
    if not isinstance(data, dict):
        return [('', 'not a mapping')]
    for model, entries in data.items():
        if model_ids.canonical(str(model)) != model:
            found.append((str(model), f'not the current name ({model_ids.canonical(model)})'))
        if not isinstance(entries, dict):
            found.append((str(model), 'not a mapping'))
            continue
        for path, entry in entries.items():
            where = f'{model}.{path}'
            if not config_models.is_model_scoped(str(path)):
                found.append((where, 'not a model-scoped setting'))
                continue
            if not isinstance(entry, dict) or 'value' not in entry:
                found.append((where, 'needs a value'))
                continue
            error = config_models.field_error(tuple(path.split('.')), entry['value'])
            if error:
                found.append((where, error))
            reason = entry.get('reason')
            if not (isinstance(reason, dict) and reason.get('en') and reason.get('zh_TW')):
                found.append((where, 'needs a reason in en and zh_TW'))
    return found


def load(path=None):
    """{model id: {dotted path: Recommendation}} from the file (nothing when it is missing or
    unsound: a broken shipped file must never break the app, and the test catches it)."""
    try:
        with open(path or FILE, encoding='utf-8') as handle:
            data = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as e:
        print(f'Model recommendations not read: {e}')
        return {}
    found = problems(data)
    if found:
        print('Model recommendations not used: ' + '; '.join(f'{w}: {m}' for w, m in found))
        return {}
    return {model: {path: Recommendation(tuple(path.split('.')), entry['value'],
                                         dict(entry['reason']), str(entry.get('source', '')))
                    for path, entry in entries.items()}
            for model, entries in (data or {}).items()}


def for_model(model, table=None):
    """{dotted path: Recommendation} for a ModelId: the family's, with the variant's on top."""
    if model is None:
        return {}
    table = load() if table is None else table
    out = {}
    for name in reversed(model.lookup_order()):
        out.update(table.get(name, {}))
    return out


def reason_text(recommendation, language=None):
    """The reason in the interface language (English when none is installed)."""
    language = language or i18n.current_language() or 'en'
    reason = recommendation.reason
    return reason.get(language) or reason.get('en', '')
