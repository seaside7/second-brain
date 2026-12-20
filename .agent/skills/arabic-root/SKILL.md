# Arabic Root Identification (3 HP)

Phase 1 only: given an Arabic word (with or without harakat), return its root letters. No translation, tashrif, Al-Munjid, grammar or AI calls. All analysis is local.

- Code: `.agent/skills/arabic-root/scripts/arabic_root/`
  - `service.py` `identify_roots(word)`: public API and combination of evidence
  - `rules.py`: pure morphological rules for weak middle-radical verbs (Ajwaf)
  - `arramooz.py`: local dictionary checks (root existence, verb lemma, Form IV lemma)
  - `analyzer.py`: Qalsadi wrapper
  - `normalize.py`: harakat handling and letter keys
- Tests: `python -m unittest tests.test_arabic_root -v`
- CLI: `cd .agent/skills/arabic-root/scripts && python -X utf8 -m arabic_root "كُنْتُمْ"`

## Setup (per machine, also on the VPS)

1. `python -m pip install -r .agent/skills/arabic-root/requirements.txt`
2. Fetch the Arramooz database (GPL data, gitignored):
   `curl -L -o .agent/skills/arabic-root/data/arabicdictionary.sqlite https://github.com/linuxscout/arramooz/raw/master/data/arabicdictionary.sqlite`
   Set `ARRAMOOZ_DB` to use another path. Do not use the copy inside the `arramooz-pysqlite` pip package. It is an older snapshot without verbs such as كان.

## How a root is decided

1. **Rules** (`rules.py`) read the word's shape: prefix (none, أ, or present ي/ت/ن), suffix (person and number endings), and stem. A stem of two letters, or three with a weak middle, yields candidate roots C1-و-C3 or C1-ي-C3.
   - Form I past and imperative: the vowel on C1 decides the middle letter. Damma gives و, kasra gives ي. Fatha leaves both open.
   - Form IV (prefix أ, or present with a damma prefix): the vowel does not decide. Candidates must have a Form IV lemma in Arramooz.
2. **Arramooz validation** (`arramooz.py`): a rule candidate counts as morphologically validated only if the root exists and has a matching lemma (a verb lemma, or a Form IV lemma for Form IV shapes).
3. **Qalsadi** (`analyzer.py`):
   - If rule candidates exist, a Qalsadi root that matches one of them only sets `analyzer_supported: true`. Qalsadi's choice is frequency-based, so it never drops a candidate or makes the result `ok`.
   - If there are no rule candidates (strong verbs), a Qalsadi root is kept only if its letters appear in order in the word, its middle letter is not weak, and a verb lemma exists.

## Result contract

```json
{"input": "كُنْتُمْ", "status": "ok",
 "roots": [{"root": "كون", "root_spaced": "ك و ن", "root_exists": true, "morph_validated": true,
            "sources": ["rule"], "rules": ["I; prefix ''; suffix 'تم'; middle dropped, C1 damma"], "lemma": ""}]}
```

- `status`: `ok` (one root), `ambiguous` (several validated roots, all returned), `unvalidated` (Qalsadi proposed roots but none could be validated; returned with `morph_validated: false`), `not_found` (no guess is made)
- `root_exists`: the root appears in Arramooz. This does **not** show that it belongs to the input word.
- `morph_validated`: the word's shape and a matching lemma support the root.
- `analyzer_supported`: Qalsadi also proposed the root. This is a flag, not validation.

## Known limits

- **Ambiguity without harakat**: قلتم is returned as ق و ل and ق ي ل. Arramooz lists both roots, and the vowel on C1 is the only thing that separates them.
- **Fatha on C1**: قَالَ and قَالُوا return `ambiguous` with ق و ل (analyzer-supported) and ق ي ل. The shape cannot choose و or ي, and Arramooz lists root قيل for the lemma قال. The original table's expected ق و ل for قَالُوا is therefore not met; a result of ق و ل needs a lemma-level rule or a curated exception, which is out of scope here.
- **Qalsadi's wrong roots are rejected** when the letters are not in order (كُنَّا is not returned as كنن). A wrong root can still pass if its letters happen to appear in order.
- **Coverage**: Ajwaf (hollow) roots only, plus strong roots through Qalsadi. Not handled: Mithal (initial weak), Naqish (final weak), Lafif and hamzated roots, quadriliteral roots, and prefixes or suffixes beyond the lists in `rules.py`.
- **Present tense**: Form I present (يَقُولُ, يَبِيعُ, يَكُونُ) is covered by the tests. Form I present of ي-roots with a fatha prefix relies on the same vowel rule as the past tense.

## Licenses

Qalsadi, arramooz-pysqlite and PyArabic are GPL, and the Arramooz data is GPL v2. This is fine for personal local use. Redistributing the skill would bring GPL obligations, and the repo has no license file.
