"""Public API: identify the 3 HP (root letters) of an Arabic word.

Evidence, in order:
  1. Rules (rules.py) propose weak-middle roots from the word's shape.
     A rule candidate is morphologically validated when Arramooz confirms the
     root and a matching lemma (verb lemma, or Form IV lemma for Form IV shapes).
  2. Qalsadi analyzes the word. For rule candidates it only sets `analyzer_supported`;
     it never drops or narrows a validated candidate, because its choice is
     frequency-based and not morphological validation. For words with no weak-middle
     shape (strong verbs), a Qalsadi root is kept only if its letters appear in order
     in the word, its middle letter is not weak, and a verb lemma exists
     (so كنن is rejected for كُنَّا).

Existence and morphological validation are reported separately:
  root_exists      the root appears in Arramooz at all
  morph_validated  the root is supported by the word's shape and a lemma match

Result contract (never guesses):
  status 'ok' (one root), 'ambiguous' (several validated roots, all returned),
         'unvalidated' (Qalsadi proposed roots that could not be validated; returned flagged),
         'not_found'
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .analyzer import analyze
from .arramooz import get_db
from .normalize import has_arabic, letters_with_vowels, search_key, spaced
from .rules import hollow_candidates

WEAK_LETTERS = ('و', 'ي', 'ا')


@dataclass
class _Entry:
    root: str                      # display form (Qalsadi's spelling, or the bare key from rules)
    key: str
    root_exists: bool
    morph_validated: bool = False
    analyzer_supported: bool = False   # Qalsadi also proposed this root (not validation)
    sources: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    lemma: str = ''


def _in_order(root_key: str, skeleton: str) -> bool:
    it = iter(skeleton)
    return all(ch in it for ch in root_key)


def identify_roots(word: str) -> dict:
    word = (word or '').strip()
    if not word or not has_arabic(word):
        raise ValueError('expected an Arabic word')

    db = get_db()
    letters = letters_with_vowels(word)
    skeleton = ''.join(key for key, _ in letters)

    # 1. Rule candidates, validated against Arramooz.
    rule_entries: dict[str, _Entry] = {}
    for cand in hollow_candidates(letters):
        if cand.form == 'IV':
            valid = db.has_form4_root(cand.root)
        else:
            valid = db.has_verb_root(cand.root)
        if not valid:
            continue
        entry = rule_entries.setdefault(cand.root, _Entry(
            root=cand.root, key=cand.root, root_exists=True, morph_validated=True, sources=['rule']))
        entry.rules.append(cand.wiring)

    # 2. Qalsadi roots (3 HP only: triliteral).
    qal_entries: dict[str, _Entry] = {}
    for item in analyze(word):
        key = search_key(item.root)
        if len(key) != 3:
            continue
        entry = qal_entries.get(key)
        if entry is None:
            entry = _Entry(root=item.root, key=key, root_exists=db.is_known_root(item.root),
                           sources=['qalsadi'], lemma=item.lemma)
            qal_entries[key] = entry
        # Strong root (middle letter not weak), letters present in order, and a verb lemma.
        if key[1] not in WEAK_LETTERS and _in_order(key, skeleton) and db.has_verb_root(item.root):
            entry.morph_validated = True

    # 3. Combine.
    if rule_entries:
        # Every validated rule candidate is kept. Qalsadi's choice is frequency-based, so
        # it is reported as a flag only and never used to drop a candidate.
        chosen = []
        for k, entry in rule_entries.items():
            if k in qal_entries:
                entry.analyzer_supported = True
                entry.lemma = qal_entries[k].lemma
            chosen.append(entry)
    else:
        chosen = [e for e in qal_entries.values() if e.morph_validated]
        for e in chosen:
            e.rules.append('strong root: letters in order, verb lemma present')

    if chosen:
        status = 'ok' if len(chosen) == 1 else 'ambiguous'
    elif qal_entries:
        status = 'unvalidated'
        chosen = list(qal_entries.values())
    else:
        status = 'not_found'

    roots = [{
        'root': e.key,
        'root_spaced': spaced(e.key),
        'root_exists': e.root_exists,
        'morph_validated': e.morph_validated,
        'analyzer_supported': e.analyzer_supported,
        'sources': e.sources,
        'rules': e.rules,
        'lemma': e.lemma,
    } for e in chosen]
    return {'input': word, 'status': status, 'roots': roots}
