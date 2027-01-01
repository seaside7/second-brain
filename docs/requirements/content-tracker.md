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
