# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The one interface through which a reader gets the user's own terms (#224, for #264): the reader
knows `TermSource`, not where the terms come from. personal_dictionary.PersonalDictionary is the
app's source. No Qt, no file access here.
"""
from collections import namedtuple

Term = namedtuple('Term', 'text weight readings origin used sounds_only_so', defaults=(None, False))
# text      as the user writes it
# weight    nats >= 0, a prior: how much the user uses the term and corrects to it, older evidence
#           counting less. 0: nothing is known but the term itself
# readings  extra readings the user typed; mostly (). A reading that can be computed is the reader's
# origin    the strongest one: 'user', 'settings', 'correction' or 'text', for a measurement by source; or
#           'input method' (input_method_words.py, bopomofo_export.py, bopomofo_taught.py)
# used      when it was last used, seconds since the epoch; None: not known. A counter of another program
#           is no such time
# sounds_only_so  True: `readings` are all its sounds, for the user taught them with the word (#439). The
#           reader computes no others from its characters


class TermSource:
    """Called on a worker thread; thread-safe."""

    def terms(self):
        """A tuple of `Term`s, the heaviest first, without the blocked ones. The SAME object until
        something changed, so a reader can keep its own index for as long as it gets that object."""
        return ()

    def blocked(self):
        """The casefolded texts never to offer, whatever source a reader has them from."""
        return frozenset()
