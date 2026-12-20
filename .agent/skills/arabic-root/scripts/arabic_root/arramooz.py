"""Local Arramooz dictionary: root existence and lemma checks.

Arramooz is a lexicon of lemmas (verbs and nouns with their roots). It does
not conjugate. So it can answer three questions about a candidate root:
  - is_known_root:   does the root appear anywhere in the dictionary? (existence)
  - has_verb_root:   is there a verb lemma with this root? (morphological check)
  - has_form4_root:  is there a Form IV verb lemma (أَ + C1 + ا + C3) with this root?

The database ships in the GitHub repo, not in the pip package (see SKILL.md).
"""
from __future__ import annotations

import os
import sqlite3
from functools import lru_cache
from pathlib import Path

from .normalize import search_key

# The GitHub build (linuxscout/arramooz, data/arabicdictionary.sqlite) is used on purpose.
# The copy bundled with the arramooz-pysqlite pip package is an older snapshot without
# many hollow verbs (e.g. كان). The file is gitignored; see SKILL.md for how to fetch it.
DB_PATH = os.environ.get('ARRAMOOZ_DB') or str(
    Path(__file__).resolve().parent.parent.parent / 'data' / 'arabicdictionary.sqlite')


class ArramoozDB:
    def __init__(self, path: str = DB_PATH):
        if not os.path.exists(path):
            raise FileNotFoundError(
                f'Arramooz database not found at {path}. Fetch it: see .agent/skills/arabic-root/SKILL.md')
        # Open read-only: this skill never writes to the dictionary.
        self._conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
        self._load()

    def _load(self) -> None:
        self._root_keys: set[str] = set()
        self._verb_root_keys: set[str] = set()
        self._form4_root_keys: set[str] = set()
        for (root,) in self._conn.execute('SELECT root FROM nouns'):
            if root:
                self._root_keys.add(search_key(root))
        for root, unvocalized in self._conn.execute('SELECT root, unvocalized FROM verbs'):
            if not root:
                continue
            rk = search_key(root)
            self._root_keys.add(rk)
            self._verb_root_keys.add(rk)
            bare = search_key(unvocalized)
            # Form IV past/imperative begins with alif and has four letters: أَقَامَ, أَخْرَجَ.
            if bare.startswith('ا') and len(bare) >= 4:
                self._form4_root_keys.add(rk)

    def is_known_root(self, root: str) -> bool:
        return search_key(root) in self._root_keys

    def has_verb_root(self, root: str) -> bool:
        return search_key(root) in self._verb_root_keys

    def has_form4_root(self, root: str) -> bool:
        return search_key(root) in self._form4_root_keys


@lru_cache(maxsize=1)
def get_db() -> ArramoozDB:
    return ArramoozDB()
