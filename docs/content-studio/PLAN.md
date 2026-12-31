# AI Content Studio - Plan v2: Semi-Automated Production

_Status: DRAFT for owner approval - 2026-12-30. Supersedes v1 (fully automated research + scripting), which is parked, not deleted (see section 9)._
_Reference: Drive "Content Ideas" folder (strategy, implementation prompt, `Episodes/`, `Finished Videos/`); local copies in `docs/content-studio/docs/`._

---

## 1. Decision (owner, 2026-12-30)

| Who | Does what |
|---|---|
| **Owner + ChatGPT (manual)** | Topic brainstorming, viral/competitor research, topic selection, historical and religious research, fact-checking, EN + ID scriptwriting, hooks, titles, thumbnail concepts, **final script approval** |
| **Second Brain agent (automated)** | Everything from the approved Google Doc onward: import, storyboard, prompts, cost estimate, Telegram approvals, narration, images/animation, subtitles, music/SFX, FFmpeg render on the Windows PC, QA, Drive upload, Telegram previews, YouTube publish after approval, analytics on the dashboard |

Principles: keep it simple, reuse existing integrations, no unnecessary subscriptions, **never change approved narration**, **only process explicitly approved docs**, checkpoint + resume everywhere, no duplicate generation, **never publish without explicit final approval**.

---

## 2. Workflow

```
 ChatGPT + Owner                          Google Drive  "Content Ideas/Episodes"
 (research, script, fact-check)  ──────►  EP00x Google Doc
                                          "Editorial status: READY FOR PRODUCTION"
                                                     │  (only this status is eligible)
 Second Brain agent (runs on the Windows PC)         ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ 1 IMPORT        read Doc (read-only), lock revision + narration SHA-256     │
 │ 2 STORYBOARD    scenes from the approved scene plan, timing per language    │
 │ 3 PROMPTS       image / animation prompts per scene (shared EN+ID visuals)  │
 │ 4 ESTIMATE      cost per provider ──► Telegram GATE 1 (approve / edit / no) │
 │ 5 AUDIO TEST    30 s EN+ID excerpts: Google TTS vs ElevenLabs ──► owner     │
 │                 picks voices (one narrator per language, persisted)         │
 │ 6 NARRATION     full EN + ID voice-over from the exact approved text        │
 │ 7 VISUALS       3 Higgsfield test scenes ──► owner OK ──► remaining scenes  │
 │ 8 SUBS / AUDIO  subtitles from narration timing; licensed music + SFX       │
 │ 9 RENDER        FFmpeg on the PC: 9:16, pan/zoom, captions, mix, <=180 s    │
 │10 VIDEO QA      technical + visual checks                                   │
 │11 ARCHIVE       MP4s, thumbnails, manifest ──► Drive "Finished Videos"      │
 │12 GATE 2        Telegram previews (Drive links) ──► approve per language    │
 │13 PUBLISH       YouTube upload to the right channel (PUBLISH_ENABLED)       │
 │14 ANALYTICS     YouTube Analytics ──► dashboard Studio tab                  │
 └────────────────────────────────────────────────────────────────────────────┘
 Every stage: checkpoint, resume, idempotency key, budget reservation, cost log.
```

**Where it runs**: the whole production pipeline runs on the owner's Windows PC (it renders, holds the keys and has FFmpeg). This removes the PC-worker / VPS-job-queue split from v1. The VPS keeps the dashboard; analytics sync and the Studio tab can move there later. The Telegram bot runs on the PC while a production session is active (`studio.py bot`); an always-on service is optional later.

---

## 3. Approval and integrity rules

1. **Eligibility**: a Doc is imported only if its `Editorial status:` line reads exactly `READY FOR PRODUCTION`. `AWAITING APPROVAL` (the current EP001 state) is refused with a clear message.
2. **Version lock**: import stores the Drive `revisionId`/`modifiedTime` and a SHA-256 of each language's narration. Every later stage checks the narration hash; TTS input is the exact approved text (only whitespace normalised). If the Doc changes after import, the job stops (`NEEDS_REAPPROVAL`) and asks for re-approval.
3. **No rewriting**: the agent never edits narration, titles or the Doc. Pronunciation fixes go through TTS-only hints (SSML/phonetic hints) that do not change the text, and only with owner OK.
4. **Gate 1 (before any paid media)**: storyboard summary, scene count, provider choices and cost estimate per provider and total vs remaining budget. Actions: approve, change provider/budget, reject.
5. **Sub-gates**: audio comparison (voice choice) and 3 test scenes are approved before the bulk spend.
6. **Gate 2 (before publish)**: per language and version, Drive preview link, QA summary, actual cost, title/description/thumbnail, target channel and schedule. Any change after approval invalidates it.
7. **Publishing** stays off (`PUBLISH_ENABLED=false`) until the owner enables it; uploads start private/unlisted.
8. Telegram approvals keep the existing checks: allowed user **and** chat (reused private chat ID), nonce bound to job + artifact hash, duplicate taps ignored.

---

## 4. Reuse review of the existing implementation

| Component (current branch) | Verdict | Notes |
|---|---|---|
| `schema.py` (job, transition, artifact, approval, usage_event, budget_reservation) | **Keep, extend** | Add `stage_run` checkpoints keyed by input hash, `asset` (provider, prompt hash, params, file, licence), `publication`, `metric_snapshot` |
| `state_machine.py` | **Adapt** | New production states (section 5); BUDGET_PAUSED kept; research states parked |
| `budget.py` (reserve / settle / caps) | **Keep** | Add per-provider monthly view; already per-episode (job) and monthly |
| `llm.py` (budgeted calls via router) | **Keep** | Used for storyboard and prompt generation (cheap model) |
| `gate.py` (hash-bound Telegram approvals, allowlists) | **Keep, generalise** | Gate types: 1, audio, test scenes, 2; send audio/photo/links |
| `artifacts.py` (content-addressed versions) | **Keep** | Basis for checkpoints and duplicate prevention |
| `episode_import.py` (docx layout parser) | **Adapt** | Same section layout as the Google Doc; add Drive export + status/revision check |
| `config.py` (token.env, redaction, Telegram ID reuse, path resolution) | **Keep** | Add Drive, TTS, ElevenLabs, Higgsfield, music settings |
| `studio.py` CLI | **Adapt** | New commands: `import`, `estimate`, `audio-test`, `produce`, `resume`, `status`, `bot` |
| `research.py`, `reviewer.py`, `writer.py`, `sources.py`, web search in router | **Park** | Disabled by `RESEARCH_PIPELINE_ENABLED=false`; code and tests kept for later |
| Router modules `content_*` | **Keep registered** | Research/review/web modules unused while parked |
| Tests (56) | **Keep** | Research tests stay green; new tests per production stage |

---

## 5. New production pipeline (to build)

**States**: `IMPORTED -> STORYBOARDED -> COST_APPROVAL_PENDING (Gate 1) -> AUDIO_TEST -> VOICE_APPROVAL_PENDING -> NARRATING -> VISUAL_TEST -> VISUAL_APPROVAL_PENDING -> GENERATING_ASSETS -> ASSEMBLING -> VIDEO_QA -> ARCHIVED -> PUBLISH_APPROVAL_PENDING (Gate 2) -> PUBLISHING -> PUBLISHED -> ANALYZED`, plus `BUDGET_PAUSED`, `FAILED`, `CANCELLED`, `NEEDS_REAPPROVAL` (Doc changed).

**Checkpoint / resume / no duplicates**
- Each stage writes a `stage_run` with an **input hash** (e.g. narration hash + voice id + TTS settings). Re-running a stage with the same input hash reuses the stored output; nothing is paid twice.
- Generated assets are cached by `(provider, model, prompt hash, params)`; a retry after a crash reuses instead of regenerating.
- `studio.py resume <job>` continues from the last completed stage (also after `BUDGET_PAUSED` once the owner raises the cap).
- Provider calls use idempotency keys where the provider supports them; uncertain results are reconciled before retrying.

**Asset reuse across languages**: one visual set per episode; EN and ID differ only in narration, subtitles, on-screen text and metadata. Scene durations are re-timed per language from that language's narration.

**Audio comparison first (next build priority)**
- Same approved ~30 s excerpt in EN and ID; Google TTS candidates (e.g. Chirp 3 HD / Studio / Neural2 voices) and, if a key is present, ElevenLabs candidates.
- Output: labelled MP3s sent to Telegram (and saved in Drive), plus cost per minute for each option; the owner picks one narrator per language; choice persisted (`GOOGLE_TTS_VOICE_EN/ID` or `ELEVENLABS_VOICE_EN/ID`).
- `TTS_PROVIDER=google|elevenlabs`, switchable per episode. ElevenLabs is never used without a key and owner OK.

**Music and SFX**: only licensed or owner-supplied tracks (`MUSIC_LIBRARY_DIR` with a licence note per file); no generated music unless a provider is explicitly approved. Ending rule from the Doc: music stops, 2 s pause, fade to black.

**QA (automated)**: resolution 1080x1920, duration <= 180 s per language, loudness (target about -14 LUFS, no clipping), subtitle timing vs narration, safe margins for captions, missing scenes, narration-hash match, no prophet depiction in prompts, synthetic-illustration labels where the Doc requires them.

**Storage**: input = Drive `Content Ideas/Episodes` (read-only). Output = Drive `Content Ideas/Finished Videos` (or another destination the owner confirms, as the EP001 Doc requests), one subfolder per episode: MP4 per language, thumbnails, subtitles, manifest (sources of every asset, licences, costs). Local working files in `.agent/workspaces/personal/state/studio_media/` with configurable retention (`TEMP_ASSET_RETENTION_DAYS`); finals, scripts, thumbnails and QA reports kept indefinitely.

**Cost tracking**: every paid call reserves budget first (worst case), settles actual, and logs per episode, per provider, per stage and per month; the run report and dashboard show estimate vs actual. A shortfall pauses the job and notifies Telegram.

---

## 5a. Rendering standards (2026-12-31, after the EP001 review)

Permanent rules in `docs/content-studio/RENDER_STANDARDS.md` and EDITORIAL_RULES 21-25. Summary: cinematic camera moves on every still and no frozen frames; 0.4 s crossfades on the narration boundaries, no dip to black; one burned-in subtitle layer of at most two lines inside the Shorts safe area; one text element at a time and no stacked information cards; a measured visual QA gate (`visual_qa.py`) with contact sheets for inspection before Gate 2. The new standards apply automatically to EP002 onward, in English and Indonesian. Published EP001 is not re-rendered or re-uploaded.

## 6. Implementation phases (each needs owner OK before paid calls)

| Phase | Scope | Paid calls | Effort |
|---|---|---|---|
| A | Doc import from Drive (status + revision lock), storyboard, prompts, cost estimate, Gate 1, checkpoint/resume framework, new states, tests. Park research behind a flag. | Cheap LLM for storyboard/prompts only (< Rp 1k per episode) | 1-2 sessions |
| B | **Audio comparison**: Google TTS + ElevenLabs adapters, 30 s excerpts, Telegram audio delivery, voice choice | Google TTS (cents); ElevenLabs only if keyed | 1 session |
| C | Full narration, subtitles, Higgsfield adapter, 3 test scenes, visual gate | Higgsfield credits (estimate shown first) | 1-2 sessions |
| D | Remaining scenes, music/SFX mixing, FFmpeg assembly on the PC, video QA, Drive archive | Higgsfield credits | 2 sessions |
| E | Gate 2 previews, YouTube upload (OAuth per channel, channel IDs verified), dry-run first | none (YouTube API is free) | 1 session |
| F | YouTube Analytics sync + Studio dashboard tab. **F1 built 2026-12-31**: statistics every 6 h, Analytics reports daily 06:00 WIB with 7-day re-pull, retention curve, geography, traffic sources, owner-entered YPP figures, Analytics sub-tab in the Content Tracker. **F2 (pending)**: monetary scope and revenue, after monetization is active. | none | 1-2 sessions |

---

## 7. Credentials status (2026-12-30, presence only)

| Need | Status |
|---|---|
| Drive Episodes folder (`GOOGLE_DRIVE`) | **Readable** with personal `token_drive.json`; EP001 Doc found and readable (status AWAITING APPROVAL) |
| Google TTS service account | Present, valid format; project id taken from the file |
| ElevenLabs | Not configured (optional) |
| Higgsfield | Key present |
| FFmpeg (PC) | Runs (9.1) |
| YouTube Data API key | Works; Ancient Unveiled = `UC8wzJAKa9v3BS_ztbjU6s4A` |
| YouTube OAuth client | Present (desktop client); channel sign-in pending (Phase E) |
| Telegram | Studio bot token set; existing private chat ID reused for user + chat checks |
| DeepSeek / OpenAI | Present (storyboard/prompt generation; research models parked) |

---

## 8. Open questions

1. **Archive destination**: use `Content Ideas/Finished Videos`, or a separate location (the EP001 Doc asks to confirm)?
2. **ElevenLabs**: include in the audio comparison? If yes, add `ELEVENLABS_API_KEY` (plan/credits tier).
3. **Higgsfield**: does your account issue key + secret? Preferred image and animation models? Credit price for estimates.
4. **Music / SFX source**: a folder of licensed tracks you provide, or a specific licensed library?
5. **Subtitles**: burned into the video, uploaded as YouTube captions, or both?
6. **Approval marker**: is changing the Doc line to `Editorial status: READY FOR PRODUCTION` how you want to approve, or do you also want a Telegram command?

---

## 9. Parked (kept for later)

Automated discovery, web research, scriptwriting, independent script QA and fact-checking (v1). Code: `research.py`, `reviewer.py`, `writer.py`, `sources.py`, router web-search modules; tests stay green. Episode 001 research jobs #1-#4 cancelled on 2026-12-30 (spend Rp 32,455 incl. earlier test runs, plus about Rp 1,000 of probes). Re-enable with `RESEARCH_PIPELINE_ENABLED=true` only after owner approval.

## Monetization progress (2026-12-31)

Thresholds live in `config/youtube_monetization.json` (effective-dated; verify changes against YouTube's official pages and YouTube Studio > Earn). The dashboard shows eligibility as estimates only, and never reports a channel as monetized from API data. Qualified views and qualified watch hours are not in the API: enter the Earn-tab values with `studio.py analytics manual-set`.

## Analytics on the VPS (2026-12-31)

The server is the authoritative writer for YouTube analytics and manual YPP entries. The PC keeps publishing credentials and video production only. Read-only analytics tokens are encrypted on the server. Retention: raw statistics 30 days, daily aggregates 400 days, authorization re-check every 30 days, purge within 7 days of revocation. Not yet built: Telegram failure alerts from the server (needs the bot token on the server; not copied without approval).

## Analytics closed (2026-12-31)

Server-only analytics: daily 06:00 WIB sync, statistics every six hours, weekly authorization check, deleted-video check, Telegram alerts from the server, owner-entered official YPP values with history, compliance switches for derived metrics. Open items: confirm the YouTube Studio Earn URL pattern; accept the Analytics & Reporting use case before re-enabling forecasts or derived estimates; confirm the 400-day retention reading.
