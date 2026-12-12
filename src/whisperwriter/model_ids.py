# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The id of the model in use (0.2.1 #13, docs/model-settings-design.md section 5).

The id is the key of a per-model override (`model_overrides` in the configuration file) and of a
model's recommendations (src/whisperwriter/model_recommendations.yaml). It is derived from what the
configuration says is in use, never from a hash (a re-quantised file would change it) and never
from a path (a path is machine data and cannot be exported):

- API mode: `api:<api.model>`;
- whisper.cpp: the ggml file in use (`models.resolve_model`) without `ggml-` and `.bin`; the
  VARIANT is that name, the FAMILY the name without a known quantisation suffix
  (`whisper-turbo-zhtw-r3.2-q8_0` / `whisper-turbo-zhtw-r3.2`); the bundled variant-neutral file
  is the full MSI's variant;
- faster-whisper (CTranslate2) with a model path: the directory's base name;
- faster-whisper without one: the size in `local.model`, its alias resolved (`turbo` ->
  `large-v3-turbo`, as faster-whisper itself resolves it).

Every name the model had before #42 (models.LEGACY_FILES, the CT2 directory `breeze-turbo-r32`)
maps to the current name (`canonical`), so one model never has two sets of overrides. A lookup
tries the variant first, then the family (the more specific wins).

Importing this module needs nothing but the standard library and `models`.
"""
import re
import typing

from whisperwriter import models

# Sizes faster-whisper resolves to another size's weights (faster_whisper.utils._MODELS).
SIZE_ALIASES = {'turbo': 'large-v3-turbo', 'large': 'large-v3'}

# Quantisation / precision suffixes whisper.cpp model files carry.
_QUANT = re.compile(r'-(f32|f16|bf16|q[2-8]_[01]|q[2-8]_k(?:_[sml])?)$', re.IGNORECASE)


class ModelId(typing.NamedTuple):
    variant: str
    family: str

    def lookup_order(self):
        """The ids to look a value up under, the more specific first."""
        return [self.variant] if self.variant == self.family else [self.variant, self.family]


def split_ggml(file_name):
    """(variant, family) of a ggml file name: 'ggml-x-q8_0.bin' -> ('x-q8_0', 'x')."""
    name = file_name
    if name.lower().endswith('.bin'):
        name = name[:-4]
    if name.startswith('ggml-'):
        name = name[5:]
    return name, _QUANT.sub('', name)


def _alias_table():
    """{old id: current id} for the variant and family ids of every legacy file name."""
    table = {}
    # only the round that had the legacy names (#42); a later round never did
    assets = {spec.variant: spec.file for spec in models.assets_of(models.LEGACY_ROUND)}
    for key, legacy_names in models.LEGACY_FILES.items():
        if key not in assets:
            continue
        new_variant, new_family = split_ggml(assets[key])
        for legacy in legacy_names:
            old_variant, old_family = split_ggml(legacy)
            table[old_variant] = new_variant
            table[old_family] = new_family
    return table


ALIASES = _alias_table()


def canonical(model_id):
    """The current name of a model id (an id from before #42 is mapped; others are kept)."""
    return ALIASES.get(model_id, model_id)


def _canonical_id(variant, family):
    return ModelId(canonical(variant), canonical(family))


def _base_name(path):
    return re.split(r'[\\/]', path.rstrip('\\/'))[-1]


def _bundled_names():
    return {models.BUNDLED_FILE, *models.LEGACY_BUNDLED_FILES}


def _full_variant_file(bundled_name=None):
    """The catalogue file the bundled file stands for: a legacy-named one is an rc.5 install's
    (the LEGACY_ROUND model), the variant-neutral name is what the full MSI stages now (the
    newest round's)."""
    round_key = (models.LEGACY_ROUND if bundled_name in models.LEGACY_BUNDLED_FILES
                 else models.NEWEST.key)
    return next(spec.file for spec in models.assets_of(round_key)
                if spec.variant == models.FULL_VARIANT)


def model_id(model_options, resolve=None):
    """The ModelId of the model `model_options` (the configuration's section) puts in use, or
    None when there is none. `resolve(configured_path)` answers which whisper.cpp model is in
    use (default: models.resolve_model, which looks at the disk)."""
    options = model_options if isinstance(model_options, dict) else {}
    if options.get('use_api'):
        api = options.get('api')
        name = api.get('model') if isinstance(api, dict) else None
        name = name.strip() if isinstance(name, str) else ''
        return ModelId('api:' + name, 'api:' + name) if name else None
    local = options.get('local')
    if not isinstance(local, dict):
        return None
    if local.get('backend') == 'whispercpp':
        if not isinstance(options.get('whispercpp'), dict):
            return None
        resolve = resolve or models.resolve_model
        choice = resolve(models.configured_model_path(options))
        path = choice.path if choice else None
        if not path:
            return None
        file_name = _base_name(path)
        if file_name in _bundled_names():
            file_name = _full_variant_file(file_name)
        return _canonical_id(*split_ggml(file_name))
    path = local.get('model_path')
    path = path.strip() if isinstance(path, str) else ''
    if path:
        name = _base_name(path)
        return _canonical_id(name, name)
    size = local.get('model')
    if not isinstance(size, str) or not size:
        return None
    size = SIZE_ALIASES.get(size, size)
    return ModelId(size, size)
