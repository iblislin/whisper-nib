# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The rows of the shared 「檢視變更」 review (0.2.1 #13 and #14; docs/model-settings-design.md
section 7). Two sources turn into the same rows:

- a model's recommendations (#13): base = the built-in default (or the value the user accepted
  from this model before), current = the model's effective value, proposed = the recommendation;
- an imported configuration file (#14): base = the built-in default, current = this computer's
  value, proposed = the file's (portable settings only: machine settings keep the local value,
  secret ones are never read).

Values are compared after validation, never as text (section 7.2): a list setting by its items
(order kept: the hotwords budget keeps the head), a string without surrounding blanks, an empty
optional string as null (answer 10), numbers as numbers. Comments, quoting, indentation and key
order never reach the comparison.

Classification (section 7.3): proposed == current -> no row; current is a value the user never
chose (the default, a value a shipped configuration had, a value accepted from this model before:
ucf's history) -> pre-ticked and folded into the summary line; else laid out -- unticked for a
recommendation, ticked for an import (answer 5); a recommendation declined with the same value ->
no row until the recommendation changes. Nothing here is applied by itself: apply_model_review and
apply_import write only the ticked rows.

There is no GUI in here (ui/review_dialog.py shows the rows).
"""
import copy
import dataclasses
import os
import typing

import yaml

from whispernib import app_paths
from whispernib import config_models
from whispernib import config_upgrade
from whispernib import model_ids
from whispernib import model_recommendations
from whispernib import postprocess

REPLACEMENTS = 'post_processing', 'replacements'

MISSING = object()   # an absent value: compared by identity, never copied


@dataclasses.dataclass
class Row:
    keys: tuple
    base: typing.Any
    current: typing.Any
    proposed: typing.Any
    expanded: bool          # laid out (three values shown) rather than folded into the summary
    checked: bool
    model: typing.Optional[str] = None    # the model id a value belongs to (None: global)
    reason: dict = dataclasses.field(default_factory=dict)

    @property
    def path(self):
        return '.'.join(self.keys)


# -- comparing values ----------------------------------------------------------------------

def _optional(keys):
    return config_models.field_error(keys, None) is None


def normalised(keys, value):
    """The value as the comparison sees it (section 7.2)."""
    if value is MISSING:
        return MISSING
    if config_models.field_meta(keys).get('list'):
        return config_models.list_items(value)
    if isinstance(value, str):
        value = value.strip()
        if value == '' and _optional(keys):
            return None
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return value


def same(keys, a, b):
    return normalised(keys, a) == normalised(keys, b)


def counts(rows):
    """(folded rows, laid-out rows)."""
    laid_out = sum(1 for row in rows if row.expanded)
    return len(rows) - laid_out, laid_out


# -- the shipped configurations (ucf's "a value we shipped is not a user change") -----------

# {setting: the values that the file of a new installation had before}: a computer that was set up then has
# them, and nobody chose them. Only for the review of an import; a stored value is never changed by this.
SHIPPED_BEFORE = {('post_processing', 'exclamation_to_period'): (True,)}       # until 0.5.0-rc.3


def shipped_configs():
    """The configurations the program ships to seed a user's file, upgraded: the frozen bundle's
    default-config.yaml, and in a development checkout the committed templates."""
    candidates = [os.path.join(app_paths.bundle_dir(), app_paths.DEFAULT_CONFIG_FILE)]
    if not app_paths.is_frozen():
        root = app_paths.bundle_dir()
        candidates += [os.path.join(root, 'config.zh-TW.yaml'),
                       os.path.join(root, 'config.zh-TW.windows.yaml')]
    out = []
    for path in candidates:
        try:
            with open(path, encoding='utf-8-sig') as handle:
                data = yaml.safe_load(handle)
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(data, dict):
            config_upgrade.upgrade(data)
            out.append(data)
    return out


# -- a model's recommendations (#13) -------------------------------------------------------

def _owner(model, path, table):
    """The id a recommendation was given for: the variant when the variant has it."""
    if table is not None and path in table.get(model.variant, {}):
        return model.variant
    return model.family


def model_rows(model, recommendations, current_of, defaults, shipped, reviews, table=None):
    """The rows of `model`'s recommendations ({dotted path: Recommendation}). `current_of(keys)`
    is the model's effective value; `shipped` the shipped configurations; `reviews` the model's
    {'accepted': {...}, 'declined': {...}}."""
    accepted = (reviews or {}).get('accepted', {})
    declined = (reviews or {}).get('declined', {})
    rows = []
    for path, rec in recommendations.items():
        keys = rec.keys
        current = current_of(keys)
        if same(keys, current, rec.value):
            continue
        if path in declined and same(keys, declined[path], rec.value):
            continue
        default = config_models.lookup(defaults, keys)
        untouched = [default] + [config_models.lookup(c, keys, MISSING) for c in shipped]
        if path in accepted:
            untouched.append(accepted[path])
        unchanged = any(same(keys, current, value) for value in untouched if value is not MISSING)
        rows.append(Row(keys=keys, base=accepted.get(path, default), current=current,
                        proposed=copy.deepcopy(rec.value), expanded=not unchanged,
                        checked=unchanged, model=_owner(model, path, table),
                        reason=dict(rec.reason)))
    return rows


def _reviews_of(manager, model):
    merged = {'accepted': {}, 'declined': {}}
    for name in reversed(model.lookup_order()):
        entry = manager.model_reviews.get(name, {})
        for kind in merged:
            merged[kind].update(entry.get(kind, {}))
    return merged


def rows_for_model(manager, recommendations=None, shipped=None, table=None):
    """The rows for the model in use of a ConfigManager instance (none without a model)."""
    model = manager.current_model_id()
    if model is None:
        return []
    if recommendations is None:
        table = model_recommendations.load() if table is None else table
        recommendations = model_recommendations.for_model(model, table)
    return model_rows(model, recommendations,
                      lambda keys: config_models.lookup(manager.config, keys),
                      config_models.Config().model_dump(),
                      shipped_configs() if shipped is None else shipped,
                      _reviews_of(manager, model), table)


def apply_model_review(manager, rows):
    """Write the ticked rows into their model's override (never the global value: answer 4) and
    remember them as accepted; remember a laid-out row left unticked as declined, by value.
    `manager` is the ConfigManager class or instance; saving is the caller's."""
    for row in rows:
        if row.checked:
            manager.set_model_override(row.model, row.keys, row.proposed)
            manager.record_review(row.model, accepted={row.path: row.proposed})
        elif row.expanded:
            manager.record_review(row.model, declined={row.path: row.proposed})


# -- an imported file (#14) ----------------------------------------------------------------

def _set_into(config, keys, value):
    node = config
    for key in keys[:-1]:
        node = node.setdefault(key, {})
    node[keys[-1]] = value


class Prepared(typing.NamedTuple):
    values: dict           # the file's settings, upgraded (no machine or secret value)
    overrides: dict        # {canonical id: {keys: value}}
    questions: tuple       # what the upgrade chain asked (answered with the defaults)
    newer: bool            # the file is newer than this program


def portable_paths():
    return [keys for keys in config_models.setting_paths()
            if config_models.field_meta(keys).get('portability') == config_models.PORTABLE]


def prepare_import(data, answers=None):
    """A parsed configuration file made ready to compare: the same upgrade chain as a loaded
    file, then only its portable settings (a secret is dropped before anything else reads the
    dict). Overrides keep only model-scoped settings with valid values."""
    data = copy.deepcopy(data) if isinstance(data, dict) else {}
    outcome = config_upgrade.upgrade(data, answers)
    raw_overrides = data.pop('model_overrides', None)
    data.pop('model_reviews', None)
    values = {}
    for keys in portable_paths():
        value = config_models.lookup(data, keys, MISSING)
        if value is MISSING or config_models.field_error(keys, value):
            continue
        if keys == REPLACEMENTS:
            # The right side of a rule is pasted as it is. With a line end in it, a file of somebody else could press
            # Enter for the user; such a rule stays out, the others come in. (One that the user has stays: config.yaml.)
            value = [item for item in config_models.list_items(value) if not postprocess.has_control(item)]
        _set_into(values, keys, copy.deepcopy(value))
    overrides = {}
    if isinstance(raw_overrides, dict):
        for name, section in raw_overrides.items():
            if not isinstance(section, dict):
                continue
            for keys in config_models.model_scoped_paths():
                value = config_models.lookup(section, keys, MISSING)
                if value is MISSING or config_models.field_error(keys, value):
                    continue
                overrides.setdefault(model_ids.canonical(str(name)), {})[keys] = value
    return Prepared(values, overrides, outcome.questions, outcome.newer)


def import_rows(local, imported, defaults, local_overrides, imported_overrides, shipped=()):
    """The rows of an import. `local` / `imported` are nested settings dicts (local: this
    computer's GLOBAL values); the overrides are {id: {keys: value}}. `shipped`: the shipped
    configurations (#495): a new installation begins with one of them, which differs from the
    built-in defaults on purpose, so its value is the one to compare with and to show."""
    rows = []
    for keys in portable_paths():
        proposed = config_models.lookup(imported, keys, MISSING)
        if proposed is MISSING:
            continue
        default = config_models.lookup(defaults, keys)
        current = config_models.lookup(local, keys, default)
        if same(keys, current, proposed):
            continue
        shipped_values = [value for value in (config_models.lookup(c, keys, MISSING) for c in shipped)
                          if value is not MISSING]
        # (the default too: a file of an older version may have it where today's shipped one differs)
        unchanged = any(same(keys, current, value) for value in [default, *shipped_values,
                                                                    *SHIPPED_BEFORE.get(tuple(keys), ())])
        rows.append(Row(keys=keys, base=shipped_values[0] if shipped_values else default,
                        current=current, proposed=proposed, expanded=not unchanged, checked=True))
    for model in sorted(imported_overrides):
        mine = local_overrides.get(model, {})
        for keys, proposed in imported_overrides[model].items():
            current = mine.get(keys, MISSING)
            if current is not MISSING and same(keys, current, proposed):
                continue
            rows.append(Row(keys=keys, base=MISSING, current=current, proposed=proposed,
                            expanded=current is not MISSING, checked=True, model=model))
    return rows
