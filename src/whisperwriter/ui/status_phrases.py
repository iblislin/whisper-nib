# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The playful waiting phrases of the floating label's Transcribing state (issue #70).

While the text is being made the label shows one phrase picked at random from the list of the
interface language, instead of the plain 「轉寫中」 / "Transcribing" -- the way Claude Code
shows a different verb while it thinks. The theme follows the name WhisperNib (a nib): ink and
brush, listening, weighing words, and cooking words.

The two lists are DATA, not Qt translations: each language has its own list (a phrase is not a
translation of another), so nothing here goes through `translate()`. The module picks the list
by the installed interface language (`i18n.current_language()`): zh_TW gets the Chinese list,
every other language the English one. The wording was approved by the user on 2026-12-08
(issue #70); a phrase is added or removed only by changing that list.

Rules the lists keep (tests/test_status_phrases.py pins them): a Chinese phrase ends in 「中」 and
is at most MAX_ZH_CHARS characters long, so the label stays a short pill, no phrase appears
twice, and no phrase of either language carries an ellipsis.
"""
import random

from whisperwriter import i18n

# The longest Chinese phrase, 「中」 included.
MAX_ZH_CHARS = 6

# zh-TW, 48 phrases in four groups.
ZH_TW = (
    # ink and brush (18)
    '研墨中', '蘸墨中', '吸墨中', '潤筆中', '運筆中', '落筆中', '起筆中', '揮毫中', '筆耕中',
    '謄寫中', '臨帖中', '描紅中', '筆尖沙沙中', '唰唰寫中', '振筆疾書中', '一揮而就中',
    '筆走龍蛇中', '筆歌墨舞中',
    # listening (7)
    '洗耳恭聽中', '側耳傾聽中', '凝神諦聽中', '逐字聆聽中', '聽音辨字中', '豎耳朵中',
    '接住接住中',
    # weighing words (13)
    '推敲中', '斟酌中', '琢磨中', '沉吟中', '構思中', '打腹稿中', '遣詞中', '造句中',
    '意在筆先中', '胸有成竹中', '揣摩語氣中', '字斟句酌中', '咬文嚼字中',
    # cooking words (10)
    '醞釀中', '煮字中', '釀句中', '字句發酵中', '文火慢熬中', '文字快炒中', '手搖字句中',
    '撈字中', '熱騰騰出爐中', '行雲流水中',
)

# English, 12 phrases. No ellipsis of any kind: the user decided on 2026-12-08 that the floating
# label never shows one (the Chinese phrases end in 「中」 instead; tests/test_label_font.py).
EN = (
    'Inking', 'Penning', 'Scribbling', 'Mulling', 'Wordsmithing', 'Pondering',
    'Drafting', 'Composing', 'Simmering', 'Steeping', 'Brewing words', 'Listening closely',
)


def phrases(language=None):
    """The list for `language` ('zh_TW' / 'en'; default: the installed interface language).

    Only zh_TW has a Chinese list; anything else, and no language installed at all, gets the
    English one."""
    if language is None:
        language = i18n.current_language()
    return ZH_TW if language == 'zh_TW' else EN


def pick(language=None, previous=None, chooser=None):
    """One phrase of `language`'s list, never `previous` when the list has another entry.

    `chooser` is a callable taking a non-empty list and returning one of its items (default:
    `random.choice`); tests pass a `random.Random(seed).choice` or a fixed pick, so the choice
    is deterministic."""
    candidates = list(phrases(language))
    if previous in candidates and len(candidates) > 1:
        candidates.remove(previous)
    return (chooser or random.choice)(candidates)
