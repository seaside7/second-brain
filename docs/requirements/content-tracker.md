# Content Tracker - Requirements & Logic

> Owner: Said | Workspace: personal | Status: Phase 1 - cost breakdown per episode (2026-12-30) | Code: `dashboard/content_tracker_api.py`, `dashboard/public/tab-content.js` | Related: [content-studio.md](content-studio.md)

## 1. Purpose & scope

Dashboard menu showing what each Content Studio episode cost. Phase 1 covers costs only; job status, previews and YouTube analytics come later.

## 2. Inputs / sources

`content_studio.db` (`usage_event` joined to `job` by `episode_code`), read-only. The production pipeline runs on the owner's Windows PC; `studio.py sync-vps` pushes a snapshot to the VPS so the VPS dashboard shows the same numbers. Budget caps read from `token.env` (only `MAX_MONTHLY_BUDGET_IDR`, `MAX_JOB_COST_IDR`; never secrets).

## 3. Logic & rules

- Episode = `job.episode_code`; costs without a job show as "Unassigned".
- Phases from the pipeline stage: Research (parked), Pre-production, Narration, Visuals, Music & SFX, Render, QA.
- Actual = cost from provider-reported usage; Estimated = call without a usage report (shown with "est.").
- Month total uses UTC month of `usage_event.created_at`; bar turns orange at 80 % and red at 100 % of the monthly ceiling.
- Owner only: samudera mode returns 403 / hidden; restricted roles (dinda) are denied by `access.py` (deny by default).

## 4. Outputs

Tiles (this month vs ceiling, all episodes, per-episode cap); one expandable card per episode with totals (actual vs estimated, paid calls, jobs), cost by phase, by provider, and a stage x model table (calls, input/output tokens, web searches, other units such as characters/images/seconds, cost).

## 5. Data storage

No own storage; reads `.agent/workspaces/personal/state/content_studio.db` (override `STUDIO_DB_PATH`).

## 6. Acceptance criteria

- [x] Per-episode totals, by phase, by provider, by stage and model (tests/test_content_tracker.py).
- [x] Samudera and restricted roles cannot reach it; missing DB shows an empty state, not an error.
- [ ] Deployed to the VPS and fed by `studio.py sync-vps` (awaiting owner approval to push).

## 7. Change Requests

- `2026-12-30 | New menu Content Tracker, focus on cost breakdown per episode | decision: read-only owner tab over content_studio.db; PC pushes DB snapshot to VPS (sync-vps); tiles + per-episode breakdown by phase/provider/stage+model | changed: dashboard/content_tracker_api.py (new), dashboard/public/tab-content.js (new), dashboard/server.py (import + GET route), dashboard/public/index.html + app.js (tab, samudera-hidden), .agent/skills/content-studio/scripts/studio.py (sync-vps), tests/test_content_tracker.py, docs/requirements/content-tracker.md + README row`
- `2027-01-01 | Cost dashboard revamp and billing reconciliation (owner request) | decision: research (parked) stages excluded from every production, monthly and profitability total, kept in the database for audit (EP001 research Rp32,455 shown only as an audit figure); production cost = usage priced at configured or quoted rates, free-quota Google characters (first 1M per month) actual Rp0 with gross shown separately; actual billed = verified provider account figures only (provider_billing table, never derived from usage), top-ups and balances never counted as expenses; Higgsfield verified net $12.84 recorded with the gap to the ledger shown as not yet allocated; ElevenLabs reported usage $0.94 kept as reported, not an invoice; EP003 units grouped under one series with EN and ID videos; approved budget = each unit's latest job that passed Gate 1 (cancelled research attempts ignored); revenue shown as not recorded, not zero; publication privacy read live from the VPS analytics (yt_stats) with its own time; last production sync shown in WIB with a stale flag after 2 hours; expanded episode view with provider bars and a collapsed Technical Details section. Sync: the PC pushes the snapshot automatically after pipeline commands (throttled 10 min, failures retried after 5 min, whole-snapshot replace so no duplicates). Analytics tab unchanged | changed: dashboard/cost_ledger.py (new), dashboard/content_tracker_api.py, dashboard/public/tab-content.js, scripts/schema.py (provider_billing), scripts/billing_import.py (new), scripts/sync_due.py (new), scripts/studio.py (sync after pipeline commands), tests/test_cost_ledger.py (new, 16), tests/test_sync_due.py (new, 4), tests/test_content_tracker.py (updated)
- `2027-01-01 | Dashboard corrections and reconciliation (owner) | decision: EP001 title from its approved Doc (latest approved script artifact, English title); EP002 publication checked through the YouTube API (read-only statistics sync on the VPS): both uploads report PUBLIC at 2027-01-01 17:10 WIB, which differs from the PC record (private); nothing was changed on YouTube; Higgsfield gap kept as one unreconciled figure (verified Rp211,860 minus ledger estimate), never allocated to episodes and never added to production cost; the gap moves with later usage because the verified figure has no time of day: record the time of each provider check | changed: dashboard/cost_ledger.py (unreconciled per provider), dashboard/content_tracker_api.py (Doc titles), dashboard/public/tab-content.js (label), tests/test_cost_ledger.py (+1)
- `2027-01-01 | Automatic VPS sync on this PC (owner) | decision: Windows scheduled task every 15 minutes (AI Content Studio - VPS sync (every 15 min)) runs sync_due.py; a per-user Startup entry runs one sync at logon (ONSTART and ONLOGON triggers need administrator rights here); throttled, retried, whole-snapshot replace (no duplicate rows); VPS-owned analytics rows untouched | changed: scripts/sync_due.py, Windows Task Scheduler entry, user Startup folder entry (outside the repo)
- `2027-01-01 | Google TTS free-quota reservation (Option 2, owner) | decision: a call reserves Rp0 only against a VERIFIED remaining free quota (owner-entered from the Google Cloud console as provider_billing kind free_chars_remaining, same calendar month); usage since that date and characters reserved by calls in flight are subtracted, so concurrent jobs cannot claim the same characters; otherwise the paid rate is reserved as before; a failed call releases its reservation; the Gate 1 narration estimate uses the same rule (nothing assumed free). Existing recorded TTS rows keep their recorded cost. EP003 effect: without a verified figure the four units' worst case is Rp80,026 before the Rp7,260 retake reserve, above the Rp80,000 cap, so EP003 stays paused at Gate 1 and production does not resume | changed: scripts/free_quota.py (new), scripts/production.py (paid_asset, tts_asset), scripts/episode_engine.py (estimate), scripts/schema.py (tts_free_reservation), scripts/billing_import.py (kind), dashboard/cost_ledger.py (gross kept on free rows), tests/test_free_quota.py (new, 9)
- `2027-01-01 | Google TTS free quota: billing-confirmed, ledger-estimated (owner) | decision: Google Cloud Billing confirms Rp0 actual and Rp0 live cost for Chirp 3 HD (SKU F977-2280-6F1B) as of 2027-01-01, recorded as provider_billing invoice_usd 0; free reservations need that check to be current (7 days) and stop otherwise; remaining free characters are an ESTIMATE from the local character ledger for the month (not provider-verified, never shown as verified); dashboard shows verified Rp0 and the estimate separately; EP003 Gate 1 re-sent for all four units (narration Rp0 from the estimate; totals unchanged: LF Rp40,260, S01 Rp9,075, S02 Rp8,910, S03 Rp8,910 = Rp67,155 plus Rp7,260 retake reserve, within the Rp80,000 cap); production resumes only after Gate 1 approval | changed: scripts/free_quota.py, scripts/episode_engine.py (label), scripts/production.py, scripts/schema.py, scripts/billing_import.py, dashboard/cost_ledger.py, dashboard/content_tracker_api.py, dashboard/public/tab-content.js, tests/test_free_quota.py
