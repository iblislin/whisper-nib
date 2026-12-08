# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The languages Whisper can be told to transcribe (model_options.common.language).

The codes are Whisper's own 100 (openai/whisper tokenizer.LANGUAGES; faster-whisper's
_LANGUAGE_CODES is the same list), so a stored value is always one the backends accept.
Whisper has no zh-TW: Traditional Chinese output comes from the zh-TW fine-tune (r3.2) plus
the OpenCC s2tw / s2twp post-processing.

The four languages this app is used for come first with their own names; the rest follow in
code order under their English names, each with the stored code in brackets. None is
auto-detect.
"""
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

PREFERRED = (
    ('zh', '中文'),
    ('en', 'English'),
    ('ja', '日本語'),
    ('yue', '粵語'),
)

ENGLISH_NAMES = {
    'af': 'Afrikaans', 'am': 'Amharic', 'ar': 'Arabic', 'as': 'Assamese', 'az': 'Azerbaijani',
    'ba': 'Bashkir', 'be': 'Belarusian', 'bg': 'Bulgarian', 'bn': 'Bengali', 'bo': 'Tibetan',
    'br': 'Breton', 'bs': 'Bosnian', 'ca': 'Catalan', 'cs': 'Czech', 'cy': 'Welsh',
    'da': 'Danish', 'de': 'German', 'el': 'Greek', 'en': 'English', 'es': 'Spanish',
    'et': 'Estonian', 'eu': 'Basque', 'fa': 'Persian', 'fi': 'Finnish', 'fo': 'Faroese',
    'fr': 'French', 'gl': 'Galician', 'gu': 'Gujarati', 'ha': 'Hausa', 'haw': 'Hawaiian',
    'he': 'Hebrew', 'hi': 'Hindi', 'hr': 'Croatian', 'ht': 'Haitian Creole', 'hu': 'Hungarian',
    'hy': 'Armenian', 'id': 'Indonesian', 'is': 'Icelandic', 'it': 'Italian', 'ja': 'Japanese',
    'jw': 'Javanese', 'ka': 'Georgian', 'kk': 'Kazakh', 'km': 'Khmer', 'kn': 'Kannada',
    'ko': 'Korean', 'la': 'Latin', 'lb': 'Luxembourgish', 'ln': 'Lingala', 'lo': 'Lao',
    'lt': 'Lithuanian', 'lv': 'Latvian', 'mg': 'Malagasy', 'mi': 'Maori', 'mk': 'Macedonian',
    'ml': 'Malayalam', 'mn': 'Mongolian', 'mr': 'Marathi', 'ms': 'Malay', 'mt': 'Maltese',
    'my': 'Myanmar', 'ne': 'Nepali', 'nl': 'Dutch', 'nn': 'Nynorsk', 'no': 'Norwegian',
    'oc': 'Occitan', 'pa': 'Punjabi', 'pl': 'Polish', 'ps': 'Pashto', 'pt': 'Portuguese',
    'ro': 'Romanian', 'ru': 'Russian', 'sa': 'Sanskrit', 'sd': 'Sindhi', 'si': 'Sinhala',
    'sk': 'Slovak', 'sl': 'Slovenian', 'sn': 'Shona', 'so': 'Somali', 'sq': 'Albanian',
    'sr': 'Serbian', 'su': 'Sundanese', 'sv': 'Swedish', 'sw': 'Swahili', 'ta': 'Tamil',
    'te': 'Telugu', 'tg': 'Tajik', 'th': 'Thai', 'tk': 'Turkmen', 'tl': 'Tagalog',
    'tr': 'Turkish', 'tt': 'Tatar', 'uk': 'Ukrainian', 'ur': 'Urdu', 'uz': 'Uzbek',
    'vi': 'Vietnamese', 'yi': 'Yiddish', 'yo': 'Yoruba', 'zh': 'Chinese', 'yue': 'Cantonese',
}

AUTO_DETECT_LABEL = QT_TRANSLATE_NOOP('whisper_languages', 'Auto-detect')


def language_options():
    """[(code or None, label)]: auto-detect, the preferred four, then the rest by code.

    The four preferred languages keep their own names (endonyms) in every interface language;
    only the auto-detect entry is translated."""
    first = [code for code, _ in PREFERRED]
    options = [(None, translate('whisper_languages', AUTO_DETECT_LABEL))]
    options += [(code, f'{name}（{code}）') for code, name in PREFERRED]
    options += [(code, f'{ENGLISH_NAMES[code]}（{code}）')
                for code in sorted(ENGLISH_NAMES) if code not in first]
    return options
