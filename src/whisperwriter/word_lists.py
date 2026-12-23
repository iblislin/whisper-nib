# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The changes the 「詞庫」 page makes to the hotwords and the replacements (#224): one word or rule at a
time, stored at once (`ConfigManager.change_list`), each with its way back. No widget here; on the GUI
thread, as every use of ConfigManager.

The hotwords stay `model_options.common.hotwords`. A new word goes to the END of the list and the list is
never made longer than the model takes, so nothing is cut. A list that is too long already (edited
by hand, imported) is cut by the engine: ctranslate2 keeps its head, whisper.cpp its tail.
"""
from collections import namedtuple

from whisperwriter import config_models
from whisperwriter.personal_dictionary import key_of
from whisperwriter.utils import ConfigManager

HOTWORDS = ('model_options', 'common', 'hotwords')
REPLACEMENTS = ('post_processing', 'replacements')

Taken = namedtuple('Taken', 'items')
# What `take_out` took: ((index, word as it was written), ...), () when the word was not there.


class NoRoomError(Exception):
    """The word does not fit. `needed`: the tokens the list would have; `cap`: the limit."""

    def __init__(self, needed, cap):
        super().__init__(needed, cap)
        self.needed, self.cap = needed, cap


def told(word):
    """Whether the model is told `word` now (capitals do not count, as in the dictionary)."""
    words = ConfigManager.get_config_value(*HOTWORDS)
    return key_of(word) in {key_of(w) for w in config_models.list_items(words)}


def tell(word, count, cap):
    """Tell the model `word`: it goes to the end of the hotwords. False when it is there already.
    `count(text)` gives the tokens of the words as the engines get them. Raises NoRoomError when the
    list would be longer than `cap`, and what ConfigManager.change_list raises."""
    def change(words):
        if key_of(word) in {key_of(w) for w in words}:
            return words
        longer = words + [word]
        needed = count(config_models.items_text(longer))
        if needed > cap:
            raise NoRoomError(needed, cap)
        return longer
    before, after = ConfigManager.change_list(HOTWORDS, change)
    return before != after


def respell(word, count, cap):
    """Write `word` in place of the hotwords that differ from it in capitals only: one item, at the
    first of their places. Returns the `Taken` that `unspell` needs. Raises NoRoomError when the list
    would grow past `cap`, and what ConfigManager.change_list raises."""
    taken = []

    def change(words):
        taken[:] = [(i, w) for i, w in enumerate(words) if key_of(w) == key_of(word)]
        if not taken:
            return words
        new = [w for w in words if key_of(w) != key_of(word)]
        new.insert(taken[0][0], word)
        needed = count(config_models.items_text(new))
        if needed > cap and needed > count(config_models.items_text(words)):
            raise NoRoomError(needed, cap)
        return new
    ConfigManager.change_list(HOTWORDS, change)
    return Taken(tuple(taken))


def unspell(word, taken):
    """Undo a `respell` to `word`: the old items at their places. A word that is not told any more is
    left alone."""
    def change(words):
        rest = [w for w in words if key_of(w) != key_of(word)]
        if len(rest) == len(words):
            return words
        for index, old in taken.items:
            rest.insert(index, old)
        return rest
    if taken.items:
        ConfigManager.change_list(HOTWORDS, change)


def take_out(word):
    """Stop telling the model `word`. Returns the `Taken` that `put_back` needs."""
    taken = []

    def change(words):
        taken[:] = [(i, w) for i, w in enumerate(words) if key_of(w) == key_of(word)]
        return [w for w in words if key_of(w) != key_of(word)]
    ConfigManager.change_list(HOTWORDS, change)
    return Taken(tuple(taken))


def put_back(taken):
    """Undo a `take_out`: each word at its old place, or at the end of a list that is shorter now.
    A word that is there again already is left alone."""
    if not taken.items:
        return

    def change(words):
        there = {key_of(w) for w in words}
        for index, word in taken.items:
            if key_of(word) not in there:
                words.insert(index, word)
        return words
    ConfigManager.change_list(HOTWORDS, change)


def merged(shown, wanted, current):
    """What the user did to the list that was `shown` (it became `wanted`), done to `current`, which
    someone else may have changed meanwhile: their additions and removals stay."""
    if current == shown:
        return list(wanted)
    gone = [item for item in shown if item not in wanted]
    new = [item for item in wanted if item not in shown]
    kept = [item for item in current if item not in gone]
    return kept + [item for item in new if item not in kept]


def change_rules(shown, wanted):
    """Store the replacements after the user changed the ones `shown` into `wanted`. Call it with the two
    swapped to undo. Returns the rules now stored."""
    return ConfigManager.change_list(
        REPLACEMENTS, lambda current: merged(list(shown), list(wanted), current))[1]
