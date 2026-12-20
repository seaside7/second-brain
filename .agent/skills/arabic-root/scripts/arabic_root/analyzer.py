"""Qalsadi morphological analyzer wrapper (conjugated forms -> candidate roots)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from qalsadi import analex


@dataclass(frozen=True)
class Analysis:
    root: str      # root as Qalsadi returns it, e.g. 'قوم'
    lemma: str     # dictionary form, e.g. 'أَقَامَ'
    kind: str      # 'Verb' or 'Noun...' as Qalsadi labels it


@lru_cache(maxsize=1)
def _analyzer() -> analex.Analex:
    return analex.Analex()


def analyze(word: str) -> list[Analysis]:
    """Every analysis with a root. Unknown words yield an empty list."""
    out: list[Analysis] = []
    for item in _analyzer().check_word(word):
        if item.type == 'unknown' or not item.root:
            continue
        out.append(Analysis(root=item.root, lemma=item.original or '', kind=item.type or ''))
    return out
