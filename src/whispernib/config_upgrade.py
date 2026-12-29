# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The versioned configuration schema (rc.7 item 1, docs/config-schema.md).

The configuration file carries a top-level `schema_version` (int). Version 1 is the shape
0.2.0 wrote before this item, so a file without the key is version 1. The program's own version
is `config_models.SCHEMA_VERSION`.

An upgrade is ONE function per step, `upgrade_N_to_N+1(config, ask)`, registered in order in
STEPS. Loading a file of version N runs every step from N to the latest in sequence. A step is
pure on the dict apart from `ask`, has its own tests and is never edited once released: a later
fix is a new step. Today's steps are the migrations that used to be implicit in
`config_models.migrate_stored`, in the order they were made.

A step that needs the user's choice calls `ask(Question(...))` and uses what it returns. A
question is declarative data (id, title, explanation, options, default): the settings window
collects the questions of the whole chain and shows them in one modal; a start without a window
takes the defaults. An answer is stored with the upgraded file, so it is never asked again.
Question ids are `v<target version>.<name>`.

Nothing here reads or writes a file: utils.ConfigManager does that.
"""
import copy
import dataclasses
import typing

from whispernib import config_models

# The key of the stored version. It is never part of the settings: the loader takes it out of
# the file's dict and the saver puts the program's version back.
VERSION_KEY = 'schema_version'


@dataclasses.dataclass(frozen=True)
class Option:
    """One choice of a question: the value the step receives and the label the modal shows
    (English source text, translated where it is shown, context 'config_upgrade')."""
    value: typing.Any
    label: str


@dataclasses.dataclass(frozen=True)
class Question:
    """A question a step asks the user, as data. `title` and `explanation` and the option
    labels are English source texts marked with QT_TRANSLATE_NOOP('config_upgrade', ...) where
    the step is defined. `default` is the recommended option, taken when nobody is asked."""
    id: str
    title: str
    explanation: str
    options: tuple
    default: typing.Any

    def __post_init__(self):
        if len(self.options) < 2:
            raise ValueError(f'question {self.id}: a choice needs two or more options')
        if self.default not in self.values():
            raise ValueError(f'question {self.id}: the default {self.default!r} is not an option')

    def values(self):
        return tuple(option.value for option in self.options)


class Outcome(typing.NamedTuple):
    from_version: int
    to_version: int
    questions: tuple     # every question the chain asked, in order (answered or not)
    newer: bool          # the file is newer than this program: nothing was run


def refuse_to_ask(question):
    """`ask` for a step that must not need an answer (the released steps' tests)."""
    raise AssertionError(f'this step asked {question.id!r}')


# -- the steps -------------------------------------------------------------------------------

def upgrade_1_to_2(config, ask):
    """rc.5: misc.hide_status_window and misc.recording_indicator became misc.status_indicator.

    A stored status_indicator is the newest word and wins; else an explicitly stored
    recording_indicator; else `not hide_status_window`; else nothing is stored (the default).
    The old keys are dropped, so they are not carried into the next save."""
    misc = config.get('misc')
    if not isinstance(misc, dict):
        return
    hidden = misc.pop('hide_status_window', None)
    indicator = misc.pop('recording_indicator', None)
    if 'status_indicator' not in misc:
        if indicator is not None:
            misc['status_indicator'] = indicator
        elif hidden is not None:
            misc['status_indicator'] = not hidden


def upgrade_2_to_3(config, ask):
    """rc.6 item 6: model_options.whispercpp.use_gpu (a bool) became `device` ('gpu' | 'cpu').

    An explicitly stored true is `gpu`, false is `cpu`; a stored `device` is the newer word and
    wins; nothing stored stays nothing (the default); a value that is not a bool is dropped."""
    options = config.get('model_options')
    section = options.get('whispercpp') if isinstance(options, dict) else None
    if not isinstance(section, dict) or 'use_gpu' not in section:
        return
    use_gpu = section.pop('use_gpu')
    if 'device' not in section and isinstance(use_gpu, bool):
        section['device'] = 'gpu' if use_gpu else 'cpu'


# The four settings that were comma-separated strings until schema version 4 (rc.8 item 3). Fixed
# here, not read from the models: a released step must not change when the models do.
LISTS_OF_VERSION_4 = (
    ('model_options', 'common', 'hotwords'),
    ('recording_options', 'activation_key'),
    ('post_processing', 'replacements'),
    ('post_processing', 'opencc_keep'),
)


def upgrade_3_to_4(config, ask):
    """rc.8 item 3: hotwords, activation_key, replacements and opencc_keep became YAML lists.

    A stored string becomes the list of its items, in the same order and with the same text the
    readers made of it (`config_models.comma_items`: split on commas, trimmed, empty items
    dropped). An item the replacements DSL would ignore as malformed is carried over unchanged:
    nothing is dropped. A value that is already a list, or null, or absent stays as it is. No
    question is asked. A profile overlay goes through the same step."""
    for keys in LISTS_OF_VERSION_4:
        node = config
        for key in keys[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, dict) and isinstance(node.get(keys[-1]), str):
            node[keys[-1]] = config_models.comma_items(node[keys[-1]])


def upgrade_4_to_5(config, ask):
    """0.2.1 #13: the file may carry two new top-level keys, `model_overrides` (per-model values
    of the model-scoped settings) and `model_reviews` (what the user accepted or declined of a
    model's recommendations; docs/model-settings-design.md section 6).

    Nothing is moved and no recommendation is applied: the step only raises the version, so a
    version-4 program sees the file as newer and leaves it read-only instead of saving it without
    the overrides it does not understand (section 8)."""


def upgrade_5_to_6(config, ask):
    """0.4.0 #235: misc.whisper_stream_preview is on by default, and every existing file gets it
    switched on, once.

    Up to version 5 the setting was off by default and hidden on most computers, and the program
    saves every setting, so a stored false is nobody's choice: it is dropped, and the default holds.
    A step and not config_defaults.HISTORICAL_DEFAULTS, which would switch it on again at every
    start: here a false stored in a version-6 file is the user's own and stays. A profile overlay
    that means its false says `schema_version: 6`."""
    misc = config.get('misc')
    if isinstance(misc, dict) and misc.get('whisper_stream_preview') is False:
        del misc['whisper_stream_preview']


def upgrade_6_to_7(config, ask):
    """#272: model_options.whispercpp.threads is automatic (empty) by default, and a stored 4, the
    default until then, is dropped once.

    The program saves every setting, so a stored 4 is almost never a choice; any other number is
    one and stays. A step and not config_defaults.HISTORICAL_DEFAULTS, which would undo at every
    start a 4 that the user sets afterwards. A profile overlay that means its 4 says
    `schema_version: 7`."""
    options = config.get('model_options')
    section = options.get('whispercpp') if isinstance(options, dict) else None
    if isinstance(section, dict) and section.get('threads') == 4:
        del section['threads']


# Every text that a configuration of ours (config.zh-TW.yaml, config.zh-TW.windows.yaml) ever had as
# model_options.common.initial_prompt, oldest first (#315). Fixed here, like the step that uses it.
SHIPPED_INITIAL_PROMPTS = (
    ('以下是繁體中文的口述紀錄,內容中英夾雜。範例:我剛把 Kafka 的 consumer group 重設,然後在 GitLab 開了一個 MR,'
     '請幫我看 pipeline 有沒有過。'),
    ('以下是繁體中文的口述紀錄,內容中英夾雜。範例:我剛把 Kafka 的 consumer group 重設,然後用 glab 在 GitLab 開了一個 '
     'MR,請幫我看 pipeline 有沒有過。我請 Claude Code 讀 CLAUDE.md 裡的規則,Claude 回完我就 commit。'),
    ('以下是繁體中文的口述紀錄,內容中英夾雜。範例:我剛把 Kafka 的 consumer group 重設,然後用 glab 在 GitLab 開了一個 '
     'MR,請幫我看 pipeline 有沒有過。我請 Claude Code 讀 CLAUDE.md 裡的規則,Claude 回完我就 commit。'
     '我的工作站是 Arch Linux,機器上跑 Ubuntu 跟 Debian,另外還有 Fedora、Alpine 跟 Rocky Linux 的容器。'),
    ('以下是繁體中文的口述紀錄，內容中英夾雜。範例：我把會議資料放在 Google Drive，下午再用 email 寄給大家，'
     '順便確認一下 Wi-Fi 密碼。'),
)


def upgrade_7_to_8(config, ask):
    """#315: an initial prompt that we shipped is cleared, once.

    Our configurations came with a text in model_options.common.initial_prompt that nobody had typed.
    It did nothing with the local whisper.cpp engine; from this version on that engine reads the
    setting. The text goes only when it is exactly one of SHIPPED_INITIAL_PROMPTS: one other character
    makes it the user's own, and so does typing it again later (a version-8 file is not looked at).

    A model's own value (`model_overrides`) is cleared in the same way. There, an empty value is
    kept when the shared one still has a text, or the model would begin to use that."""
    def common_of(node):
        options = node.get('model_options') if isinstance(node, dict) else None
        common = options.get('common') if isinstance(options, dict) else None
        return common if isinstance(common, dict) else {}

    shared = common_of(config)
    if shared.get('initial_prompt') in SHIPPED_INITIAL_PROMPTS:
        del shared['initial_prompt']
    overrides = config.get('model_overrides')
    for values in overrides.values() if isinstance(overrides, dict) else ():
        own = common_of(values)
        if own.get('initial_prompt') in SHIPPED_INITIAL_PROMPTS:
            if shared.get('initial_prompt'):
                own['initial_prompt'] = None
            else:
                del own['initial_prompt']


# The settings of model_options.local that only faster-whisper read, up to version 8 (#272).
FASTER_WHISPER_KEYS = ('model', 'model_path', 'device', 'compute_type', 'without_timestamps')


def _section_of(node, name):
    options = node.get('model_options') if isinstance(node, dict) else None
    section = options.get(name) if isinstance(options, dict) else None
    return section if isinstance(section, dict) else {}


def selects_faster_whisper(config):
    """Whether a file of version 8 or older runs its local model with faster-whisper: it says so, or
    it names no engine and has a setting of that one, which was the default."""
    local = _section_of(config, 'local')
    if local.get('backend') is not None:
        return local['backend'] == 'ctranslate2'
    return any(key in local for key in FASTER_WHISPER_KEYS)


def loses_its_engine(config):
    """Whether step 8 to 9 takes the engine away that this file, as it was read, transcribes with."""
    options = config.get('model_options')
    return (stored_version(config) < 9 and selects_faster_whisper(config)
            and not (isinstance(options, dict) and options.get('use_api')))


def upgrade_8_to_9(config, ask):
    """0.5.0 #272: the faster-whisper (CTranslate2) engine is gone, whisper.cpp is the only one.

    Its settings are dropped, with every engine's name but the one that is left. What the user chose
    for faster-whisper is taken over only where it means the same:
    - Device cpu: the program saves every setting, so the `gpu` stored for the engine that was not
      in use is nobody's choice;
    - a null VAD model, saved for the same reason, goes: the new default is the file that the
      packages ship, and without it the VAD filter would be off.
    The model is not taken over. A CTranslate2 folder cannot run, and with no model path the
    program takes the newest whisper.cpp file on this computer or offers the download.

    With whisper.cpp selected already, only the left-over settings go."""
    was_faster_whisper = selects_faster_whisper(config)
    local = _section_of(config, 'local')
    on_cpu = was_faster_whisper and local.get('device') == 'cpu'
    overrides = config.get('model_overrides')
    for node in [config, *(overrides.values() if isinstance(overrides, dict) else ())]:
        section = _section_of(node, 'local')
        for key in FASTER_WHISPER_KEYS:
            section.pop(key, None)
        if section.get('backend') == 'ctranslate2':
            del section['backend']
    if on_cpu:
        options = config['model_options']
        if not isinstance(options.get('whispercpp'), dict):
            options['whispercpp'] = {}
        options['whispercpp']['device'] = 'cpu'
    whispercpp = _section_of(config, 'whispercpp')
    if was_faster_whisper and 'vad_model_path' in whispercpp and not whispercpp['vad_model_path']:
        del whispercpp['vad_model_path']


def without_engine(overlay):
    """A profile as it was read, for `upgrade`: when it names no engine, the settings that only
    faster-whisper read go before the steps. In a file they mean that this engine ran, the default
    then; a profile is laid over settings that say which one did, so step 8 to 9 must not take its
    `device: cpu` over to whisper.cpp."""
    if stored_version(overlay) < 9 and _section_of(overlay, 'local').get('backend') is None:
        for key in FASTER_WHISPER_KEYS:
            _section_of(overlay, 'local').pop(key, None)
    return overlay


def upgrade_9_to_10(config, ask):
    """0.5.0-rc.11 (#439, #521): the words from a file that an input method exported are gone, and so are
    misc.bopomofo_words (the switch) and misc.bopomofo_export (the path), which only 0.5.0-rc.1 to rc.10 had.

    Nothing is taken over: misc.bopomofo_direct reads another file, which is the person's own decision. The
    exported file is not touched."""
    misc = config.get('misc')
    if isinstance(misc, dict):
        misc.pop('bopomofo_words', None)
        misc.pop('bopomofo_export', None)


# STEPS[i] takes a file from version i + 1 to i + 2. Append only; never edit a released step.
STEPS = (upgrade_1_to_2, upgrade_2_to_3, upgrade_3_to_4, upgrade_4_to_5, upgrade_5_to_6,
         upgrade_6_to_7, upgrade_7_to_8, upgrade_8_to_9, upgrade_9_to_10)


# -- running the chain -----------------------------------------------------------------------

def stored_version(config):
    """The version a stored dict declares: a positive int, else 1 (no key, or one that is not
    a version: the steps are written to be harmless on a file that is already current)."""
    value = config.get(VERSION_KEY) if isinstance(config, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    return 1


def upgrade(config, answers=None):
    """Bring a stored config dict (a file's, or a profile's) to the program's version, in place.

    `answers` is {question id: chosen value}; a question without a valid answer takes its
    default. The version key is taken out of the dict. A file NEWER than the program is left
    exactly as it is (apart from that key) and `Outcome.newer` says so."""
    latest = config_models.SCHEMA_VERSION
    if not isinstance(config, dict):
        return Outcome(latest, latest, (), False)
    version = stored_version(config)
    config.pop(VERSION_KEY, None)
    if version > latest:
        return Outcome(version, version, (), True)
    if len(STEPS) < latest - 1:
        raise RuntimeError(f'configuration schema {latest} needs {latest - 1} upgrade steps, '
                           f'{len(STEPS)} are registered')
    answers = answers or {}
    asked = []

    def ask(question):
        asked.append(question)
        value = answers.get(question.id, question.default)
        return value if value in question.values() else question.default

    for step in STEPS[version - 1:latest - 1]:
        step(config, ask)
    return Outcome(version, latest, tuple(asked), False)


def plan(config):
    """The questions the chain would ask for `config`, in order, without touching it."""
    return list(upgrade(copy.deepcopy(config)).questions)


def unanswered(outcome, answers):
    """The questions of an upgrade that `answers` does not cover."""
    return [q for q in outcome.questions if q.id not in (answers or {})]
