# AI Content Studio - Phase 0 Assessment & Implementation Plan

_Status: DRAFT for owner approval - 2026-12-30. Nothing implemented, installed, deployed, connected or billed yet._
_Source brief: "AI Content Studio - Claude Second Brain Implementation Prompt" (PDF, 30 Dec 2026)._

**Owner decisions (2026-12-30, revised same day):** keep it simple, reuse existing integrations, no extra API subscriptions. Render on the owner's Windows PC (D2). Research, history, archaeology, Bible (OT/NT) and hadith references via the **existing OpenAI integration with web search** - no Gemini, no API.Bible, no hadith API (D3, D8). Independent reviewer = existing OpenAI `gpt-5.6-sol`, judging factual accuracy, storytelling, engagement potential and duration (D4). Telegram: new dedicated bot token only; the existing private chat ID (= user ID) is reused, user + chat checks kept (D5). Storage on Google Drive, finals kept indefinitely (D6). Channels Ancient Unveiled / Tabir Peradaban, YouTube first (D7). Budget Rp1.5m/month ceiling, Rp75k per Short, Rp10k per test run (D9).

---

## 1. Existing architecture and reusable components

| Area | What exists today | Reuse for Content Studio |
|---|---|---|
| Runtime | Python stdlib HTTP dashboard `dashboard/server.py` on the VPS as systemd `second-brain-dashboard` (port 3737, SSH-tunnel only). Second systemd service already exists for the Telegram dev bot (`second-brain-devbot.service`). | Same repo, **new third systemd service** `second-brain-studio` for the worker + bot, so long jobs and Telegram polling never block or crash the dashboard. |
| Model gateway | `.agent/scripts/model_router.py`: `MODULES` registry, per-workspace overrides in `.agent/workspaces/<ws>/state/model_settings.json`, single entry `execute(module_id, workspace, prompt, system, ...)` with primary -> fallback -> emergency chain, audit `journal/state/model_audit.jsonl`, call log with token counts `journal/state/model_routing_log.jsonl`. Providers: deepseek, openai (gpt-5.6-luna/terra/sol), gemini-image, claude via local CLI (not installed on the VPS). Models must exist in `config/model_catalog.json`. | Register new modules (`content_research`, `content_script_writer`, `content_script_reviewer`, `content_localizer`, `content_video_qa`). Writer and reviewer pinned to **different providers** for independence. Gap: no USD cost recorded -> add a pricing table and write a `usage_event` per call from `meta` tokens. |
| Scheduling | Daemon threads in `server.py`, `TransactionScheduler` (Timer chain), crontab + `flock` jobs, `JOB_RUN_MAP` whitelist for manual runs. **No durable job queue, no state machine, no retry/backoff.** | Build the durable pipeline inside the studio DB (jobs, stage_runs, transitions); periodic triggers (daily discovery, analytics sync) via crontab + flock, also exposed in `JOB_RUN_MAP`. |
| Telegram | `devbot/telegram_dev_bot.py`: long-polling, inline keyboards, `callback_data` prefixes, single-chat auth, `TelegramHTTP` helper. One-way `news-intelligence/telegram_sender.py`. | Copy the `TelegramHTTP` + polling pattern into a **dedicated private bot** (own token). Do not reuse the dev bot: it has single-chat auth only, a repo deny-list and a different purpose. Add user-ID allowlist + artifact-hash binding (new). |
| Approvals | `.agent/skills/approval-queue` (JSON queue, pending/approved/rejected/executed, audit jsonl). | Not hash-bound, so approvals live in the studio DB. Optional mirror of pending gates into the approval queue for the future Approvals menu. |
| Dashboard UI | Tab pattern: `dashboard/<x>_api.py` (`route_get/route_post`) + `dashboard/public/tab-<x>.js` + `index.html` + `TAB_NAMES`; samudera gating (`SAMUDERA_HIDDEN_TABS`, server allowlist); role policies deny-by-default (`access.py`). | New personal-only tab **Studio** (`studio_api.py`, `tab-studio.js`), hidden in samudera mode, closed to the `dinda` role automatically. |
| Storage | Per-skill SQLite in `.agent/workspaces/personal/state/` (WAL, `ensure_tables` + guarded `ALTER` migrations), gitignored state, manual `.bak` backups. | `.agent/workspaces/personal/state/content_studio.db`; media cache in `.../state/studio_media/` with retention; final masters in private object storage. |
| Memory | knowledge-store (`knowledge_store.py add/search`, markdown per category per workspace), `.agent/brain/`, decision-log, outcomes-loop. | Video-level facts stay in the studio DB; distilled, durable learnings (hypotheses, experiment outcomes) written to the **personal** knowledge store via `knowledge_store.py add` (categories `lessons` / `decisions`). |
| Secrets | `.agent/workspaces/<ws>/*.env`, `token_*.json`, `workspace_resolver.py` (`ctx.load_env`, `ctx.token`), skill `token.env` + `token.env.example`; `harness-health --full` checks tokens. | `.agent/skills/content-studio/token.env` (gitignored) + committed `token.env.example`; per-channel OAuth tokens as `token_youtube_<channel>.json` in `personal/`; readiness command `studio.py readiness`. |
| Media | ffmpeg only in meeting-recorder (`resolve_ffmpeg()` pattern). No TTS, no YouTube, no video code. `gemini-image/generate.py` (Imagen / gemini-3-pro-image). | Reuse `resolve_ffmpeg()` on the PC render worker. Images/animated shots via Higgsfield (owner's key); `gemini-image` stays an optional alternative. TTS, assembly, video QA and publishing are new. |
| Requirements logging | `docs/requirements/<menu>.md` from `_template.md`, append-only Change Requests, commit + VPS pull. | New `docs/requirements/content-studio.md` + README row when Phase 1 starts. |

**Constraints found**
- **VPS is small**: 2 vCPU, 1.9 GiB RAM (≈0.8 GiB free), 7.1 GB disk free (82% used), **no ffmpeg**. Fine for discovery, research, scripting, the bot and the dashboard; **not suitable for video rendering** at any volume (see decision D2).
- The model router had no web search (Chat Completions only). **Decided (D3):** reuse `OPENAI_API_KEY` with the OpenAI Responses API `web_search` tool, added to the router as `openai_call.web_search()` + `model_router.execute_web_search()` and modules `content_web_research` (gpt-5.6-luna) / `content_web_verifier` (gpt-5.6-terra). Verified with a live probe on 2026-12-30 (returned the 2023 Saqqara Bird study with its DOI, about Rp 220).
- The Anthropic API is not a gateway provider; Claude is only reachable through the local CLI (absent on the VPS).
- **YouTube**: videos uploaded through an unverified API project are locked to *private* until the project passes Google's API compliance audit. Plan the audit (or manual upload fallback) before Phase 4.
- **Meta**: Page publishing needs `pages_manage_posts` / `pages_read_engagement`; development mode works for Pages you admin, broader use needs App Review. Verify at Phase 4.

---

## 2. Recommended integration design

```
                 crontab (flock)                       Telegram (owner only)
                      |                                      ^   |
        +-------------v--------------+    gate cards / alerts |   | callbacks
        |  second-brain-studio.service (worker + bot)          |   v
        |  - job runner (state machine, retries, timeouts)  <--+---+
        |  - stage agents: discovery, research, write, QA,
        |    localize, media, assemble, video QA, publish, analytics
        +---+-----------+------------+-----------+------------+
            |           |            |           |            |
     model_router   source APIs   providers   object store   content_studio.db
     (execute)      (Quran,       (Google TTS, (Google Drive, (jobs, artifacts,
                    Sefaria,      Imagen,      signed URLs)   approvals, costs,
                    OpenAI web)   Higgsfield)                    metrics, audit)
                                                                   |
                          second-brain-dashboard: Studio tab  <----+  (read + owner actions)
                          knowledge store: distilled learnings
```

**Key choices and tradeoffs**

1. **Module inside second-brain, not a new repo.** Reuses the gateway, secrets, dashboard and deploy flow. Isolation by personal workspace, its own DB, its own service, its own bot and its own credentials. Tradeoff: shares the VPS's limited resources; heavy work (rendering) goes elsewhere.
2. **Separate service for the pipeline.** Dashboard restarts (frequent) never kill a running job; jobs resume from the last committed stage. Tradeoff: one more systemd unit to deploy.
3. **SQLite state machine, not an external queue.** One worker process, row-level `claim` with lease timeouts, idempotency keys per stage and per publish. Enough for a few videos per day; no Redis/Celery dependency.
4. **Content-addressed artifacts.** Every script, brief, asset and render is stored with a SHA-256; approvals bind to `(job_id, artifact_version, content_hash, telegram_user_id)`. Any material edit produces a new version -> old approval no longer matches.
5. **Independent reviewer.** Writer = cost-efficient model (`deepseek-chat`); reviewer = existing OpenAI `gpt-5.6-sol` (different provider, no DeepSeek fallback, no emergency leg), separate prompt, sees only the verifier's evidence. Max 3 automated revision cycles, then human escalation.
6. **Research = free primary-text APIs + OpenAI web search (D3, D8).** Quran + Ibn Kathir (quran.com) and Tanakh/Talmud (Sefaria) are fetched verbatim. Bible (OT/NT, NIV named as preferred translation, narration paraphrased), hadith (collection, number, grading), history, archaeology and museum claims go through `content_web_research`: each answer must give a verdict (verified / partially verified / disputed / speculative / not found), the source, translation or edition, a URL and the fact-vs-account-vs-interpretation-vs-speculation distinction. A source the model lists but the search tool never returned is discarded. Calls are capped per job and per day and budgeted (tokens + an estimated per-search fee).
   **Independent reviewer verification:** the reviewer (`gpt-5.6-sol`) never trusts the research ledger. A separate verifier re-fetches each scripture locator from the source API and runs its **own** OpenAI web searches through `content_web_verifier` (separate prompt, separate call budget, told to look for conflicting evidence); claims it cannot independently confirm are marked unresolved and escalate to you. The reviewer then scores factual accuracy, sources, faith sensitivity, storytelling, engagement potential, originality, duration fit, language, title alignment and localization parity; estimated narration over 180 s is a deterministic hard fail.
8. **Rendering on your Windows PC (D2).** A small render worker runs on the PC (manually or as a scheduled task). It reaches the studio API through the existing SSH tunnel (`ssh -N -L 3737:127.0.0.1:3737 ...`), claims jobs in `APPROVED_FOR_PRODUCTION`/`ASSEMBLING` with a lease, downloads assets from the private bucket, renders with local FFmpeg, uploads the result and reports back. If the PC is off, jobs simply wait (lease expiry makes a half-done render safe to retry). The VPS never runs FFmpeg.
9. **Dry-run by default everywhere.** Providers have `mock` adapters; `PUBLISH_ENABLED=false`, `PAID_GENERATION_ENABLED=false` until you switch them on.

---

## 3. Phased file/module and data changes

**New files (proposed)**
```
.agent/skills/content-studio/
  SKILL.md                       runtime spec
  token.env.example              placeholders only (prepared now)
  scripts/
    studio.py                    CLI: readiness | discover | run-job | resume | budget | sync-analytics
    schema.py                    DB connect + ensure_tables + migrations
    state_machine.py             states, legal transitions, transition() with audit
    runner.py                    worker loop: claim, lease, timeout, retry w/ bounded backoff
    budget.py                    estimate, reserve (transactional), settle, cap checks
    pricing.json                 per-provider unit prices (USD) + IDR rate (owner-maintained)
    agents/discovery.py          YouTube Data API read-only + outlier scoring
    agents/research.py           research brief + evidence ledger + category log
    agents/writer.py             script, hooks, titles, thumbnail concepts, scene plan
    agents/reviewer.py           independent script QA (scores + hard fails)
    agents/localizer.py          EN <-> ID with qualification-preservation check
    sources.py                   quran.com (Quran, Ibn Kathir), Sefaria (Tanakh, Talmud) - free, keyless
    research.web_check()         OpenAI web search via model_router.execute_web_search (Bible, hadith, history, archaeology)
    reviewer.verify()            reviewer's independent re-fetch + its own web searches (content_web_verifier)
    providers/{tts_google,image_higgsfield,video_higgsfield,storage_drive}.py + mock_*.py   (Phase 3)
    media/{assemble.py,video_qa.py}               ffmpeg pipeline + checks (run on the PC)
    render_worker.py             Windows PC worker: claim via SSH tunnel, render, upload, report
    publish/{youtube.py,meta.py}                  dry-run first, reconcile-before-retry
    analytics/{youtube_analytics.py,meta_insights.py}
    telegram_bot.py              private bot: gate cards, callbacks, alerts
    service.py                   entry point for second-brain-studio.service
dashboard/studio_api.py          Studio tab API (read + owner actions)
dashboard/public/tab-studio.js   Studio tab UI
deploy/second-brain-studio.service
docs/requirements/content-studio.md   + README row
tests/test_studio_*.py
```
**Edited files**: `.agent/scripts/model_router.py` (new modules), `config/model_catalog.json` (only if a new model is chosen), `dashboard/server.py` (import + route dispatch + `JOB_RUN_MAP` entries), `dashboard/public/index.html` + `app.js` (tab, `SAMUDERA_HIDDEN_TABS`), `requirements.txt` (Phase 3+: `google-cloud-texttospeech`, `google-cloud-storage`), `.gitignore` (studio token/media paths if not already covered).

**Data model** (`content_studio.db`, all timestamps UTC, owner-facing display Asia/Jakarta)

| Table | Purpose / key columns |
|---|---|
| `channel` | platform, language, external_id, display_name, token_ref (secret reference only), publish_enabled |
| `source_video` | yt video/channel ID, url, published_at, views, baseline stats, outlier_score, sample_size, rationale, fetched_at |
| `topic` | title, pillar, origin (discovery/manual), score, status |
| `job` | topic_id, format (short/long), state, version, budget_cap_idr, idempotency_key, lease_until, attempts, created/updated |
| `stage_run` | job_id, stage, attempt, started/ended, status, error, output_artifact_id, cost_idr |
| `transition` | job_id, from_state, to_state, actor (system/owner), reason, at (audit history) |
| `artifact` | job_id, kind (brief/script/scene_plan/asset/render/manifest), version, language, sha256, path/uri, parent_id |
| `research_claim` / `evidence_reference` | claim_id, text, category (scripture/tradition/academic/conjecture), confidence, uncertainty / locator, translation/edition, url, excerpt, accessed_at, source_type |
| `source_check_log` | job_id, category (Quran/hadith/tafsir/OT/NT/Tanakh/Talmud/museum...), checked, result, limitation, exclusion_reason |
| `qa_result` | artifact_id, reviewer_model, scores (json), hard_fails, notes, passed, cycle |
| `scene` | job_id, idx, description, duration, visual_prompt, no_prophet_depiction flag |
| `asset` | provider, license, provenance, synthetic_label, sha256, shared_across_languages |
| `localized_version` | job_id, language, script_artifact_id, voice_id, render_artifact_id, metadata json |
| `approval` | job_id, gate (1/2), artifact_id, content_hash, target, telegram_user_id, decision, feedback, callback_id (unique), created_at, invalidated_at |
| `usage_event` | job_id, stage_run_id, provider, model, units (tokens/chars/seconds/credits), cost_usd, cost_idr, kind (actual/estimate/allocated) |
| `budget_reservation` | job_id, provider, amount_idr, status (reserved/settled/released), expires_at |
| `publication` | localized_version_id, channel_id, platform_id, state, scheduled_at, tz, request_idempotency_key, response json, reconciled_at |
| `metric_snapshot` | publication_id, metric, value (nullable), dimensions, source_api, observed_at, latency, unavailable_reason |
| `experiment` / `memory_insight` | hypothesis, variant, sample_size, outcome, confidence / insight text, knowledge-store pointer |

Migration: new DB, nothing to backfill. Rollback = stop service, remove tab entry; DB and media are personal state (gitignored). Retention: drafts and QA kept forever (small); intermediate media 30 days; final masters per D6.

---

## 4. Integrations, credentials and readiness

| Integration | Needed for | Credential (placeholder name) | Status today |
|---|---|---|---|
| LLM writer / reviewer | research, script, QA | existing `DEEPSEEK_API_KEY`, `OPENAI_API_KEY` (gateway) | **Available** (used by the dashboard). Confirm OK to bill content work to them. |
| YouTube Data API (read) | discovery | `YOUTUBE_API_KEY` | **Missing** - you add. Free quota 10,000 units/day. |
| Telegram private bot | gates, alerts | `STUDIO_TELEGRAM_BOT_TOKEN` (new, **set**); allowlists reuse the existing private `TELEGRAM_CHAT_ID` (= user ID) from trading-brain `.env` (only that value is read), overridable with `STUDIO_TELEGRAM_ALLOWED_*` | Token set; open the new bot in Telegram and press Start once so it may message you. |
| Quran / tafsir | research | none (quran.com public API) | Ready (verify terms). |
| Tanakh / Talmud | research | none (Sefaria API) | Ready (verify terms). |
| Bible (OT/NT) | research | none - OpenAI web search, NIV named as preferred translation, narration paraphrased | Ready (D8). |
| Hadith | research | none - OpenAI web search (collection, number, grading; authentic collections only) | Ready. |
| OpenAI web search | research + reviewer verification | existing `OPENAI_API_KEY`; models on router modules `content_web_research` / `content_web_verifier`; `WEB_SEARCH_MAX_CALLS_PER_JOB/DAY`, `WEB_SEARCH_PRICE_USD_PER_CALL` | **Ready** (live probe OK). Verify the per-search fee against billing. |
| FFmpeg on Windows PC | rendering | none (local `ffmpeg.exe` path `FFMPEG_PATH`) | **Missing** - install on the PC at Phase 3. |
| Google Cloud TTS | narration | `GOOGLE_CLOUD_PROJECT` + service-account JSON path (`GOOGLE_APPLICATION_CREDENTIALS`), `GOOGLE_TTS_VOICE_EN`, `GOOGLE_TTS_VOICE_ID` | You say registered; **unverified** - readiness check in Phase 0. |
| Image generation | scenes, thumbnails | `HIGGSFIELD_API_KEY` (+ secret if issued) | Key **set**; adapter Phase 3. |
| Video generation | key animated shots | `RUNWAYML_API_SECRET` | Optional, Phase 3+, **off** by default. |
| ElevenLabs | alt voice | `ELEVENLABS_API_KEY` | Optional, never routed without your approval. |
| Storage | finals, scripts, thumbnails, QA reports, previews | existing personal `token_drive.json`; `DRIVE_FOLDER_ID` | Folder chosen (D6); adapter Phase 3. |
| YouTube upload + Analytics | publish, KPIs | `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, per-channel `token_youtube_<channel>.json` | **Missing**; audit needed for public uploads. |
| Meta Graph | FB Page publish + insights | `META_APP_ID`, `META_APP_SECRET`, page token refs | **Missing**; App Review check. |
| Budget | all paid calls | `MAX_MONTHLY_BUDGET_IDR=1500000`, `MAX_JOB_COST_IDR`, `USD_IDR_RATE`, `PUBLISH_ENABLED=false`, `PAID_GENERATION_ENABLED=false` | Placeholders prepared. |

All personal accounts only - **no Catalyze/Samudera keys**. Template: `.agent/skills/content-studio/token.env.example`.

---

## 5. Test strategy, security and budget controls

**Tests (pytest, fixtures, no network)**
- State machine: every legal transition; illegal ones rejected; audit row per transition; resume after a crash mid-stage.
- Idempotency: re-running a stage with the same key does not duplicate artifacts or costs; publish retry reconciles first (lookup by idempotency key / platform search) and never double-uploads; unknown publish response -> `PUBLISH_UNCERTAIN`, not success.
- Telegram: callback from a non-allowed user/chat ignored; stale callback (artifact hash changed) rejected; duplicate callback ID processed once; no secrets in any message body.
- Reviewer acceptance cases from the brief: fabricated citation, "New Testament describes Solomon's aircraft", unsupported claim stated as fact -> hard fail with evidence-linked notes; EN/ID qualification drift detected.
- Budget: estimate > remaining -> blocked before the call; two concurrent reservations cannot exceed the cap; retries count; failures release reservations.
- Providers: mock adapters for TTS/image/video/storage/publish; API failure, rate limit (429) and expired token paths.
- Secrets: a test greps logs, DB text columns and Telegram payload fixtures for key patterns.
- End-to-end dry run: fixture topic -> brief -> script -> QA pass -> Gate 1 approve (simulated) -> mock media -> assemble (tiny ffmpeg test clip where ffmpeg exists) -> Gate 2 -> dry-run publish -> fake metrics.

**Security**: secrets only from `token.env` / service-account file outside git; redacting logger; Telegram allowlist by user **and** chat; approvals hash-bound; Studio tab owner-only (deny-by-default roles already); signed preview URLs short-lived (e.g. 24 h).

**Budget**: estimate -> transactional reservation (`BEGIN IMMEDIATE`) -> call -> settle actual -> release remainder; monthly and per-job caps; stop after N consecutive provider failures; Telegram alert at 50 / 80 / 100 % of monthly cap; actual vs estimate vs allocated kept separate; revenue `NULL` when unknown.

---

## 6. Estimated effort and unresolved decisions

Rough effort in focused working sessions (one session ≈ a few hours with me):

| Phase | Scope | Effort |
|---|---|---|
| 0 | DB schema, state machine, runner skeleton, readiness command, token template, requirements doc | 1-2 sessions |
| 1 | discovery (read-only), research + source fetchers, writer, reviewer, localizer, fixtures + tests | 3-5 sessions |
| 2 | private bot, Gate 1, revisions, budget gates, studio service | 2-3 sessions |
| 3 | TTS, Higgsfield images, ffmpeg assembly on the PC, video QA, Gate 2, Drive previews | 4-6 sessions |
| 4 | YouTube/Meta publish in dry-run, test channel, enablement | 2-3 sessions (+ Google audit wait) |
| 5 | analytics, Studio dashboard views, finance, learning loop | 3-5 sessions |

**Decisions needed (see questions in chat)**
- ~~D1~~ Reference docs in `docs/content-studio/docs/` (strategy, implementation prompt, Episode 001 script).
- ~~D2~~ Decided: Windows PC render worker.
- ~~D3~~ Decided (revised): OpenAI web search via the existing integration; no Gemini.
- ~~D4~~ Decided: OpenAI `gpt-5.6-sol` reviewer (accuracy, storytelling, engagement, duration) with independent verification.
- ~~D5~~ Decided: new dedicated bot token; existing private chat ID reused for user + chat checks.
- ~~D6~~ Decided: Google Drive folder; finals, scripts, thumbnails and QA reports kept indefinitely; temp retention configurable.
- ~~D7~~ Decided: Ancient Unveiled (@AncientUnveiledTV) EN, Tabir Peradaban ID; Facebook later; channel IDs verified at OAuth.
- ~~D8~~ Decided: no Bible/hadith APIs; OpenAI web research names the source and translation (NIV preferred), narration paraphrased.
- ~~D9~~ Decided: Rp1.5m/month ceiling, Rp75k per original Short (both languages), Rp10k per test run; caps are ceilings, not targets.

---

## 7. Smallest safe end-to-end prototype

"Script-to-Gate-1 dry run", no paid media, no publishing:
1. Manual topic (the Daud/Sulaiman example) or a fixture discovery shortlist (YouTube read-only if a key is present).
2. Research brief using free primary-text APIs (Quran + Ibn Kathir tafsir, Sefaria for Tanakh) plus capped OpenAI web searches for the Bible references (1 Chronicles 22:3, 1 Kings 7:13-47, Matthew 12:42, Luke 11:31) and the artifact claims (Saqqara Bird, Colombian ornaments, Wedge of Aiud), evidence ledger + category log.
3. Writer drafts a 45-60 s Short in EN + ID with scene plan and titles.
4. Independent reviewer (`gpt-5.6-sol`) re-verifies sources on its own and scores it; up to 3 revision cycles.
5. Gate 1 card sent to your private Telegram bot (or printed to console if no bot token yet); approve/reject/revise recorded and hash-bound.
6. Stops at `APPROVED_FOR_PRODUCTION` with a cost estimate for media. Studio tab shows the job read-only.

Expected spend: LLM tokens only, well under Rp 10k per run.

---

## 8. Approval request

Approve **Phase 0 + Phase 1 + the prototype above**, on a feature branch `feature/content-studio`, with: no dependency installs on the VPS, no deploy, no paid media, no publishing; LLM calls through the existing gateway keys only for test runs you trigger. I report test evidence and a changelog before anything merges to `main`.
