# Arabic Root (3 HP)

## 1. Purpose & scope

Dashboard tab that takes one Arabic word (with or without harakat) and shows every candidate 3-letter root (3 HP / huruf pokok). Phase 1 only.

Does NOT do: translation, tashrif, pola, dhamir, nahwu/i'rab, Al-Munjid lookup, AI calls, ranking of candidates.

## 2. Inputs / sources

- User text typed in the tab (`q`, max 200 characters).
- Qalsadi analyzer (local, GPL), in the machine's Python environment.
- Arramooz SQLite `.agent/skills/arabic-root/data/arabicdictionary.sqlite` (GPL v2 data, gitignored, fetched per machine).

## 3. Logic & rules

Summary (full rules in `.agent/skills/arabic-root/SKILL.md`):

1. Rules propose weak-middle (Ajwaf) roots from the word's shape. A candidate counts as `morph_validated` only if Arramooz has the root and a matching lemma (Form IV lemma for Form IV shapes).
2. Qalsadi only sets `analyzer_supported`. It never drops or narrows a candidate.
3. Strong roots (no weak middle) come from Qalsadi, kept only if their letters appear in order in the word and a verb lemma exists.
4. Status: `ok` (one root), `ambiguous` (several, all shown), `unvalidated` (Qalsadi proposed, none validated), `not_found`.
5. No ranking: candidates are shown in the order produced.

## 4. Outputs

- `GET /api/arabic-root?q=<word>` (owner only; `dashboard/arabic_root_api.py`)
  - 200: `{ok, input, status, roots[]}`; each root has `root_spaced`, `root_exists`, `morph_validated`, `analyzer_supported`, `rules`, `lemma`.
  - 400: empty input, too long, or not Arabic.
  - 403: samudera view (tab hidden there).
  - 503: Qalsadi or Arramooz missing on this machine (with `details`).
- UI: `dashboard/public/tab-arabic.js` (tab `arabic`, responsive, `.arabic-*` styles in `style.css`).

## 5. Data storage

- Code: `.agent/skills/arabic-root/` (tracked).
- Arramooz DB: `.agent/skills/arabic-root/data/` (gitignored, per machine, same as other local state).
- No user data is stored; nothing is written to the database.

## 6. Acceptance criteria

- `كُنْتُمْ` -> `ك و ن`, `قُلْنَا` -> `ق و ل`, `يَقُولُ` -> `ق و ل`, `يَبِيعُ` -> `ب ي ع`, `أَقِمْ` -> `ق و م`, `كُنَّا` -> `ك و ن` (not `ك ن ن`).
- `قَالُوا` returns `ambiguous` (ق و ل analyzer-supported, ق ي ل), not a forced single root.
- `يقيمون` (no harakat) returns `ambiguous` with `ق و م` and `ق ي م`.
- Tab usable on phone width (single-column results, full-width button).
- Missing dependencies show a readable message, not a stack trace.

## 7. Change Requests

- `2026-12-20 | Arabic root identification (Phase 1) | decision: local Arramooz + Qalsadi, no AI | changed: .agent/skills/arabic-root/, tests/test_arabic_root.py, commit b7c7982`
- `2026-12-20 | Ajwaf rules, Mudhari tests, analyzer as flag only | decision: ambiguity preserved; qalsadi never narrows | changed: .agent/skills/arabic-root/scripts/arabic_root/{rules,service,arramooz}.py`
- `2026-12-20 | Add as dashboard tab, simple and responsive | decision: owner-only tab "Arabic" with a text box | changed: dashboard/arabic_root_api.py, dashboard/server.py, dashboard/public/{tab-arabic.js,index.html,app.js,style.css}, docs/requirements/arabic-root.md`
