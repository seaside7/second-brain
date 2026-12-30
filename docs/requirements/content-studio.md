# Content Studio - Requirements & Logic

> Owner: Said | Workspace: personal | Status: Plan v2 semi-automated (research parked), branch `feature/content-studio` | Runtime spec: `.agent/skills/content-studio/SKILL.md` | Plan: `docs/content-studio/PLAN.md` | Reference docs: `docs/content-studio/docs/`

## 1. Purpose & scope

Personal AI Content Studio for faceless documentary Shorts (then long-form) in the niche *Ancient Mysteries, Sacred Texts & Lost Civilizations*, with Quranic and Islamic history as a core pillar, made for an international audience (Muslim, Christian, Jewish and secular). Pipeline: discovery -> research + evidence ledger -> original bilingual script -> independent QA -> Telegram Gate 1 -> media -> video QA -> Gate 2 -> publish -> analytics -> learning.

Channels: YouTube EN **Ancient Unveiled** (@AncientUnveiledTV), YouTube ID **Tabir Peradaban**. Facebook Pages not created yet (YouTube first). Channel IDs are verified during OAuth, never guessed.

Out of scope now: paid media generation, VPS deployment, publishing, Instagram/TikTok, personal-brand content.

## 2. Inputs / sources

- Owner-written episode drafts (`.docx`, Episode 001 layout) or, later, discovery shortlists (YouTube Data API, read-only).
- Primary texts (free, keyless): Quran (quran.com API, Saheeh International translation id 20), Tafsir Ibn Kathir (quran.com tafsir 169), Tanakh/Talmud (Sefaria API).
- OpenAI web search (existing `OPENAI_API_KEY`, Responses API `web_search` tool via `model_router.execute_web_search`): Bible OT/NT (NIV named as preferred translation, narration paraphrased), hadith (authentic collections, exact number and grading), history, archaeology, museum collections, academic publications. No Gemini, API.Bible or hadith API (owner decision 2026-12-30).
- LLMs through `.agent/scripts/model_router.py`: `content_research` + `content_script_writer` (deepseek-chat), `content_script_reviewer` (openai gpt-5.6-sol, no deepseek fallback, no emergency leg), `content_web_research` (openai gpt-5.6-luna) and `content_web_verifier` (openai gpt-5.6-terra).
- Telegram: dedicated bot token `STUDIO_TELEGRAM_BOT_TOKEN`; user + chat allowlists reuse the existing private `TELEGRAM_CHAT_ID` (trading-brain `.env`, only that value is read), overridable.

## 3. Logic & rules

- **Claim categories**: scripture / interpretation / established / hypothesis / unsupported. Every claim must distinguish established fact, religious account, interpretation and hypothesis. Religious references never prove an archaeological claim; similar accounts are not proof.
- **Web evidence**: every web check returns verdict (verified / partially verified / disputed / speculative / not found), source, translation or edition, URL and the fact / religious account / interpretation / speculation distinction; sources the search tool did not return are discarded; calls capped per job (30) and per day (120).
- **Independent QA**: the verifier re-fetches every locator itself and runs its own OpenAI web searches (`content_web_verifier`, separate prompt and budget); the reviewer sees the verifier's evidence, not the researcher's verdicts. Scores: factual 25, sources 15, faith sensitivity 10, storytelling 10, engagement potential 10, originality 10, duration fit 5, language 5, title alignment 5, localization parity 5. Duration also checked deterministically: words / 130 wpm + 6 s pauses must be <= 180 s per language, else hard fail `over_duration`. Pass = total >= 85 **and** no hard fail. Hard fails: unverified claim as fact, fabricated source, misattributed reference, misleading certainty, copied expression, religious reference as proof, localization drift. Unsupported/misattributed verdicts are promoted to hard fails deterministically. Claims without evidence access are "unresolved" and always shown to the owner.
- **Revision loop**: max 3 cycles (writer revises from notes, re-research, re-verify, re-review), then human escalation at Gate 1. Writer guards: <= draft words + 20 and <= 380 words per language (about 170 s), one retry then the revision is rejected; owner titles kept unless the reviewer raises a title issue; Bible passages paraphrased.
- **State machine**: DISCOVERED -> RESEARCHING -> SCRIPT_DRAFT -> SCRIPT_QA -> SCRIPT_APPROVAL_PENDING -> APPROVED_FOR_PRODUCTION -> ... -> PUBLISHED -> ANALYZED, plus REVISION_REQUESTED, HUMAN_ESCALATION, REJECTED, FAILED, CANCELLED, PUBLISH_UNCERTAIN. Gates cannot be skipped; every transition audited.
- **Gate 1**: approval bound to job + script artifact id + SHA-256 + random nonce; Telegram user and chat allowlists; duplicate callback ids are no-ops; a changed script makes the approval stale.
- **Budget**: estimate -> reserve (one transaction checks month / job / run caps) -> call -> settle actual (tokens x `config/model_routing.json` prices) or release. Defaults: Rp 1,500,000/month ceiling, Rp 75,000 per original Short (both languages), Rp 10,000 per test run. The cap is a ceiling, not the production target. USD/IDR rate configurable.
- **Secrets**: only in `.agent/skills/content-studio/token.env` (gitignored) and files outside git; `config.redact()` masks them in errors, DB text and Telegram cards.

## 4. Outputs

- `studio.py run-episode`: script versions, research brief, QA reports, Gate 1 card (Telegram if configured, else console), run report JSON in `.agent/workspaces/personal/state/studio_runs/`.
- `studio.py readiness`: credential presence (never values), router resolution, source API reachability.
- Later: Drive archive of final videos, scripts, thumbnails, QA reports (kept indefinitely; temporary assets retention configurable, `TEMP_ASSET_RETENTION_DAYS`), Studio dashboard tab.

## 5. Data storage

`.agent/workspaces/personal/state/content_studio.db` (gitignored): channel, topic, job, transition, stage_run, artifact (content-addressed, versioned), research_claim, evidence_reference, source_check_log, qa_result, approval, usage_event, budget_reservation. Storage for media: Google Drive folder `1F8UTtH8wHHJu3mNNDNc5vJtSM8XbJRHf` (owner decision 2026-12-30; adapter in Phase 3).

## 6. Acceptance criteria

- [x] A fabricated citation / misattribution / unsupported fact blocks production regardless of score (tests).
- [x] Approval from a non-allowed user or chat, a stale artifact, or a duplicate callback does not move the job (tests).
- [x] Budget cap enforced before calls, including concurrent reservations; failed calls release their reservation (tests).
- [x] Dry-run pipeline completes end to end with fixtures, no network, no cost (tests).
- [x] Real run on Episode 001 stays under the Rp 10,000 run cap and stops at Gate 1.
- [ ] Web claims verified via OpenAI web search in a real run (wired + probed; full run pending).
- [ ] Telegram Gate 1 delivered and answered on the private bot (token set; owner must press Start on the new bot once).

## 7. Change Requests

- `2026-12-30 | Build AI Content Studio Phase 0/1 prototype | decision: module inside second-brain (personal workspace, own DB, later own systemd service + private Telegram bot); render on owner's Windows PC; research via Gemini Google Search grounding on existing GCP project; reviewer gpt-5.6-sol with independent verification; storage on Google Drive (keep finals indefinitely, temp retention configurable); channels Ancient Unveiled / Tabir Peradaban (FB later); NIV for research with paraphrased narration; Rp1.5m/month ceiling, Rp75k per Short, Rp10k per test run; stop before paid media, VPS deploy, publishing | changed: .agent/skills/content-studio/ (SKILL.md, token.env.example, scripts/*), .agent/scripts/model_router.py (3 modules), tests/test_content_studio.py, tests/test_model_registry.py (38 modules + reviewer-independence test), docs/content-studio/PLAN.md, docs/requirements/content-studio.md + README row`
- `2026-12-30 | Simplify integrations: OpenAI web research instead of Gemini, no Bible/hadith API, reuse Telegram IDs, reviewer judges storytelling/engagement/duration | decision: remove Gemini + GEMINI_API_KEY; add OpenAI Responses web_search to the router (openai_call.web_search, model_router.execute_web_search, modules content_web_research / content_web_verifier), live-probed OK; Bible OT/NT and hadith verified by web research with named source/translation; Telegram allowlists reuse the existing private TELEGRAM_CHAT_ID (= user ID), only the new bot token is new; reviewer adds storytelling, engagement potential, duration fit + deterministic 180 s check | changed: .agent/scripts/openai_call.py, .agent/scripts/model_router.py (+2 modules), content-studio config.py / sources.py / research.py / reviewer.py / llm.py / gate.py / studio.py, token.env.example, docs/content-studio/PLAN.md, tests (47 passing)`
- `2026-12-30 | Cost optimisation after run 3 hit the Rp10k cap (one web call per claim, ~Rp20k per cycle) | decision (owner approved): batch related claims (Bible / hadith / other, 5 per call), cache verified sources and re-check only new or materially changed claims (research and verifier caches separate; not-found results never cached), GPT-5.6 Luna for research and independent verification, GPT-5.6 Sol kept for final review (storytelling, hook quality, factual consistency, retention potential, duration); no accuracy trade-off (unbacked sources still discarded, verifier still independent); conservative reservations = worst case (max_tool_calls cap x 15k tokens per search, pricier of primary/fallback model); a budget shortfall pauses the job (BUDGET_PAUSED + Telegram notice) instead of failing; cost and tokens reported per stage and model | changed: openai_call.py (max_tool_calls), model_router.py (verifier -> gpt-5.6-luna, pass-through), content-studio llm.py / research.py / reviewer.py / schema.py (web_cache) / state_machine.py (BUDGET_PAUSED) / studio.py (pause, cost_breakdown) / config.py, token.env.example, tests (54 passing)`
- `2026-12-30 | Switch to a semi-automated workflow | decision: topic research, fact-checking, EN/ID scriptwriting and final script approval move to ChatGPT + owner; the agent starts from an approved Google Doc in the Drive Episodes folder (only `Editorial status: READY FOR PRODUCTION`), never rewrites narration, and handles storyboard, prompts, Gate 1 cost approval, TTS (Google or ElevenLabs, audio comparison first), Higgsfield visuals, subtitles, licensed music/SFX, FFmpeg render on the Windows PC, QA, Drive archive, Gate 2, YouTube publish after approval and analytics; checkpoint/resume and duplicate prevention across the pipeline; automated discovery/research/scripting/script QA parked behind RESEARCH_PIPELINE_ENABLED=false (code kept); EP001 research jobs #1-#4 cancelled; Drive Episodes folder verified readable (EP001 doc found, status AWAITING APPROVAL) | changed: docs/content-studio/PLAN.md (v2), .agent/skills/content-studio/token.env.example; no code changes yet (awaiting owner approval of plan v2)`
