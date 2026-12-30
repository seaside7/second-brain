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
