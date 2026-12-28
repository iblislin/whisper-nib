# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What waits for a restart (#486): the value at the start of the program against the value now, so
a setting that was put back does not wait any more.

It belongs to the program, not to a window: `ConfigManager.restart_state()` keeps the one of this
run. Which settings need a restart is the caller's knowledge (their `apply` level).
"""
import copy

from whispernib import config_models

ADMIN = 'run_as_administrator'      # not in the configuration: the current user's layer in Windows


class RestartState:
    def __init__(self, config):
        self._start = copy.deepcopy(config)
        self._others = {}           # name -> [at the start, now]

    def differs(self, keys, config):
        """Whether the setting `keys` of `config` is not what the program was started with."""
        return self.is_other(keys, config_models.lookup(config, keys, None))

    def is_other(self, keys, value):
        """The same for a `value` of it, such as one that is not applied yet. Nothing set is None in a file and
        may be an empty text in a form."""
        start = config_models.lookup(self._start, keys, None)
        return start != value and not (start in (None, '') and value in (None, ''))

    def note(self, name, value):
        """What a state outside the configuration is now. The first one told is that of the start."""
        self._others.setdefault(name, [value, value])[1] = value

    def waits(self, name):
        start, now = self._others.get(name, (None, None))
        return start != now
