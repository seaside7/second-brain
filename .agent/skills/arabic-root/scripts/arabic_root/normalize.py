"""Arabic text normalization for matching (no morphology here)."""
from __future__ import annotations

import re

# Harakat, shadda, sukun, superscript alef, tatweel, Quranic marks.
_MARKS = re.compile('[\u0640\u064B-\u065F\u0670\u06D6-\u06ED]')
_ALEF = str.maketrans({'أ': 'ا', 'إ': 'ا', 'آ': 'ا', 'ٱ': 'ا',
                       'ى': 'ي', 'ؤ': 'و', 'ئ': 'ي', 'ة': 'ه'})
_ARABIC_LETTER = re.compile('[\u0621-\u064A]')


def has_arabic(text: str) -> bool:
    return bool(_ARABIC_LETTER.search(text or ''))


def strip_marks(text: str) -> str:
    return _MARKS.sub('', text)


def search_key(text: str) -> str:
    """Bare Arabic letters with hamza/alef/ya/ta-marbuta unified.

    Used only for equality checks between a user word, an analyzer root and
    an Arramooz row. Never displayed as a result.
    """
    s = strip_marks(text or '').translate(_ALEF)
    return ''.join(ch for ch in s if '\u0621' <= ch <= '\u064A')


FATHA, DAMMA, KASRA = '\u064E', '\u064F', '\u0650'
_VOWEL_NAMES = {FATHA: 'a', DAMMA: 'u', KASRA: 'i'}


def letters_with_vowels(text: str) -> list[tuple[str, str | None]]:
    """[(bare_key, vowel)] per Arabic letter; vowel is 'a'/'u'/'i' or None.

    Shadda and other marks are skipped. Only the short vowel that directly
    follows a letter is recorded.
    """
    out: list[tuple[str, str | None]] = []
    for ch in text or '':
        if _ARABIC_LETTER.fullmatch(ch):
            key = search_key(ch)
            if key:
                out.append((key, None))
        elif ch in _VOWEL_NAMES and out:
            out[-1] = (out[-1][0], _VOWEL_NAMES[ch])
    return out


def spaced(root: str) -> str:
    """'قوم' -> 'ق و م' (the 3 HP display format)."""
    return ' '.join(root)
