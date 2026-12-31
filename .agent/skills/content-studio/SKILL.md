---
name: content-studio
description: Personal AI Content Studio - research, bilingual script, independent QA and Telegram Gate 1 for the Ancient Unveiled / Tabir Peradaban YouTube channels (Phase 1, no paid media or publishing)
---

# Content Studio (personal workspace)

Requirements: `docs/requirements/content-studio.md` | Plan: `docs/content-studio/PLAN.md` | Reference: `docs/content-studio/docs/`

## Commands

```bash
python .agent/skills/content-studio/scripts/studio.py readiness              # credentials (presence only), router, sources
python .agent/skills/content-studio/scripts/studio.py run-episode "<docx>"   # research -> QA loop -> Gate 1
python .agent/skills/content-studio/scripts/studio.py status [--job N]
python .agent/skills/content-studio/scripts/studio.py bot --once             # process Gate 1 callbacks
python .agent/skills/content-studio/scripts/studio.py analytics stats        # YouTube statistics (Data API, every 6 h)
python .agent/skills/content-studio/scripts/studio.py analytics reports      # Analytics reports (daily 06:00 WIB, 7-day re-pull)
python .agent/skills/content-studio/scripts/studio.py analytics sync-all     # stats + reports + 30-day prune
python .agent/skills/content-studio/scripts/studio.py analytics manual-set --channel yt_en --metric subscribers --value 120 --as-of 2026-12-31
python .agent/skills/content-studio/scripts/studio.py analytics purge --channel yt_en   # delete one channel's API data
python .agent/skills/content-studio/scripts/studio.py analytics status
```

Analytics (phase F1) is read-only on YouTube and free. API data is kept 30 days and purged on revocation. Owner-entered Earn-tab figures are kept until deleted. Monetary scope and revenue are phase F2 and are not requested.

## Code

| File | Role |
|---|---|
| `scripts/config.py` | token.env + root .env loading, defaults, channels, `redact()` |
| `scripts/schema.py` | `content_studio.db` schema |
| `scripts/state_machine.py` | legal transitions + audit |
| `scripts/budget.py` | estimate / reserve / settle / release, caps |
| `scripts/llm.py` | budgeted calls via `model_router.execute` |
| `scripts/sources.py` | quran.com, Ibn Kathir, Sefaria, Bible, hadith, Gemini grounding |
| `scripts/episode_import.py` | owner .docx -> script dict |
| `scripts/research.py` | claims, evidence ledger, source category log |
| `scripts/reviewer.py` | independent verifier + reviewer, deterministic pass rule |
| `scripts/writer.py` | revisions with length/title guards |
| `scripts/gate.py` | Gate 1 approvals bound to artifact hash, Telegram |
| `scripts/studio.py` | CLI / pipeline |

Tests: `tests/test_content_studio.py` (no network). Credentials: copy `token.env.example` to `token.env` (gitignored).

## Rules

**Permanent editorial and production rules: read `EDITORIAL_RULES.md` before any episode work** (thumbnails, storytelling,
AI disclosure, audio clarity, image reuse >= 80%, revision-only regeneration, approval before publishing).


- Never publish, generate paid media or deploy unless the owner explicitly enables that phase.
- Never put credentials in code, logs, DB text, Telegram or chat.
- Never depict prophets; label illustrative reconstructions; paraphrase Bible passages.

## Rendering and visual QA

The renderer follows docs/content-studio/RENDER_STANDARDS.md (EDITORIAL_RULES 21-25). Every render writes the visual QA report to `final/qa/` (contact sheets, with and without a simulated YouTube UI) and merges its checks into the QA result: frozen frames, dips to black, brightness, subtitles, layout and UI zones, scene sync. Review the contact sheets before the Gate 2 approval. Tests: `tests/test_content_render_standards.py`.
