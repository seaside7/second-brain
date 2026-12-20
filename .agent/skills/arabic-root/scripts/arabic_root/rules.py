"""Morphological rules for weak middle-radical verbs (Ajwaf: root C1-w-C3 with و or ي).

Pure functions, no database. They propose candidate roots from the shape of a
word. arramooz.py then checks each candidate against the dictionary, and the
service layer decides.

Shapes handled:
  Form I past and imperative, with or without a person suffix (قُلْتُمْ, قُلْ, بِعْنَا)
    the short vowel on C1 decides the middle letter: damma -> و, kasra -> ي.
    Fatha leaves both open (قَالَ).
  Form IV perfect and imperative, and present with a damma prefix (أَقِمْ, أَقِيمُوا, يُقِيمُونَ)
    the middle letter is not decided by the vowel; the candidates are validated
    against Form IV lemmas in the dictionary.
  Form I present (يَقُولُ, يَبِيعُ): the vowel on C1 decides as for Form I past.
"""
from __future__ import annotations

from dataclasses import dataclass

from .normalize import search_key

# Prefixes: '' (past / imperative), 'أ' (Form IV), and the present-tense markers ي ت ن.
PREFIXES = ('', 'أ', 'ي', 'ت', 'ن')
# Suffixes: person and number endings (past, imperative, present).
SUFFIXES = ('', 'ا', 'وا', 'ون', 'ين', 'ان', 'ي', 'نا', 'تم', 'تما', 'تن', 'تا', 'ت')



@dataclass(frozen=True)
class RuleCandidate:
    root: str     # bare 3-letter root key, e.g. 'قوم'
    form: str     # 'I', 'IV' or 'unknown'
    prefix: str
    suffix: str
    wiring: str   # human-readable reason, kept in the result for the caller


def _form_for(prefix: str, letters) -> str:
    if prefix == '':
        return 'I'
    if prefix == 'أ':
        return 'IV'
    # Present-tense prefix: the vowel on the prefix letter tells Form I (fatha) from Form IV (damma).
    vowel = letters[0][1]
    if vowel == 'u':
        return 'IV'
    if vowel == 'a':
        return 'I'
    return 'unknown'


def _stem_roots(stem, form: str, c1_vowel: str | None) -> list[tuple[str, str]]:
    """(root, wiring) pairs for a 2- or 3-letter stem with a weak middle."""
    k = [key for key, _ in stem]
    if len(k) == 2:
        # Middle letter dropped (I'lal Hadhf / hollow past): C1 + ? + C2.
        pairs = [(k[0] + w + k[1], 'middle dropped') for w in ('و', 'ي')]
        ambiguous_middle = True
    elif k[1] == 'ا':
        # Hollow past: C1 + ا + C3, the real middle letter is و or ي.
        pairs = [(k[0] + w + k[2], 'alif middle') for w in ('و', 'ي')]
        ambiguous_middle = True
    elif k[1] in ('و', 'ي'):
        if form == 'I':
            # Surface و/ي is the root letter.
            pairs = [(k[0] + k[1] + k[2], 'surface middle')]
            ambiguous_middle = False
        else:
            # Form IV surface ي/و may come from either root letter (kasra-induced ي).
            pairs = [(k[0] + w + k[2], 'surface middle') for w in ('و', 'ي')]
            ambiguous_middle = True
    else:
        return []

    if form == 'I' and ambiguous_middle and c1_vowel in ('u', 'i'):
        want = 'و' if c1_vowel == 'u' else 'ي'
        pairs = [(root, wiring + ', C1 ' + ('damma' if c1_vowel == 'u' else 'kasra'))
                 for root, wiring in pairs if root[1] == want]
    return pairs


def hollow_candidates(letters) -> list[RuleCandidate]:
    """All weak-middle root candidates for a word.

    letters: output of normalize.letters_with_vowels (bare key and vowel per letter).
    """
    keys = [key for key, _ in letters]
    n = len(keys)
    out: list[RuleCandidate] = []
    seen: set[tuple[str, str, str, str]] = set()

    for prefix in PREFIXES:
        p_key = search_key(prefix)
        if keys[:len(p_key)] != list(p_key):
            continue
        form = _form_for(prefix, letters)
        for suffix in SUFFIXES:
            s_key = search_key(suffix)
            end = n - len(s_key)
            if end - len(p_key) not in (2, 3):
                continue
            if s_key and keys[end:] != list(s_key):
                continue
            stem = letters[len(p_key):end]
            c1_vowel = stem[0][1] if form == 'I' else None
            for root, wiring in _stem_roots(stem, form, c1_vowel):
                key = (root, form, prefix, suffix)
                if key in seen:
                    continue
                seen.add(key)
                out.append(RuleCandidate(root, form, prefix, suffix,
                                         f"{form}; prefix '{prefix}'; suffix '{suffix}'; {wiring}"))
    return out
