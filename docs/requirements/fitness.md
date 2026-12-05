# Fitness (Workout & Fitness Tracking)

## 1. Purpose & scope

Schedule and log workouts, apply progressive overload by fixed rules, track Evolt body composition, and export a PDF report for external analysis (e.g. upload to ChatGPT).

Out of scope by decision: any AI assistant or AI-written text, calorie tracking, nutrition management.

Goal: increase muscle mass and strength while staying lean. Personal workspace only (hidden in the samudera view and for restricted roles).

## 2. Inputs / sources

- Manual workout logging in the Fitness tab (sets, reps, weight, RIR, notes).
- Manual Evolt scan entry with optional screenshots (PNG/JPG/WEBP/PDF, max 8 MB).
- Baseline: Evolt scan of 2026-11-17 (weight 76.5, SMM 37.4, LBM 66.8, BF 12.6%, fat 9.7, visceral level 6 / 57 cm2, bio age 34, BWI 8.7, segmental lean: L arm 4.71, R arm 3.77, L leg 8.41, R leg 9.0, torso 30).
- Targets (all editable): weight 79-80 kg, SMM 38.5-39.5 kg, BF 12-15%, visceral level max 9.

## 3. Logic & rules

Schedule: Mon-Fri training, Sat/Sun rest, window 11:00-13:00, Asia/Jakarta. Weekend workouts only when added manually.

Rolling rotation (Push, Pull, Legs, Upper Body, Lower Body):
1. `next_code` is the pending workout. It advances only when the pending workout is completed (or partial with >= 50% of target working sets).
2. Skipped, missed, rescheduled, rest-day and manual-override sessions never advance it. The pending workout lands on the next training day. Missed workouts are never combined.
3. A session still "scheduled" after its day is recorded as skipped (missed); days with no record are recorded as individual missed rows (from module start only).
4. Rotation is never reset on Monday.
5. A manual override of a different workout leaves the pending one next. "Set next workout" moves the pointer explicitly.
6. Reschedule keeps the original row (status skipped, `rescheduled_to`) and creates a pinned row on the new date; it is not counted as a skip in stats.
7. Every change returns a short rule-based explanation, stored in `events`.

Recovery: about 48 h (tolerance 4 h) between direct (primary-muscle) sessions of the same muscle group, computed from confirmed working sets. On conflict the UI suggests the first conflict-free alternative workout, else a rest day. It never changes the schedule on its own.

Double progression (`progression.py`): all working sets at max reps with RIR >= 1 and technique known good -> Increase Weight; RIR or technique missing -> same suggestion but needs confirmation; within range -> Increase Reps (keep weight); below min reps once -> Maintain + review flag; below min in two consecutive sessions at the same weight -> Consider Reducing; pain or poor technique blocks any increase; no history -> Insufficient Data; 3 sessions of falling estimated 1RM adds a flag. Assisted exercises progress by reducing assistance. Increment is per exercise (editable). Prefill matches same exercise + equipment + weight mode. All suggested weights can be overridden.

Body scans: the measurement condition (before/after training, rest day, not recorded) is stored with every scan. Changes under the noise band (weight 1 kg, SMM 0.5, BF 1%, fat 0.7, visceral 1) or between different conditions are labelled and never interpreted as real change. Weekly/monthly/3-month trends only use a scan near the target date.

## 4. Outputs

API (`/api/fitness/...`): today, dashboard, workout, calendar, history, templates, exercises, scans, settings, events, report/preview, report (PDF), scan/file; POST actions for workout, set, exercise, template, scan, settings, rotation.

PDF `Fitness_Report_YYYY-MM-DD_to_YYYY-MM-DD.pdf`: periods 7/14/30/90 days, custom, all-time. Sections A profile and goals, B consistency, C body composition, D strength, E muscle groups, F every logged set, G program and schedule changes, H recovery and notes, appendices (full scans, definitions). A4, selectable text, vector charts, page numbers, bookmarks, "n/a" for missing data, "(calc)" marks derived values, no AI text.

## 5. Data storage

SQLite `.agent/workspaces/personal/state/fitness.db`, uploads in `.../state/fitness_uploads/` (both gitignored; each machine has its own copy). Seeded on first use with the program above and the baseline scan.

## 6. Acceptance criteria

- Spec example: Mon Push done, Tue Pull skipped -> Wed Pull, Thu Legs, Fri Upper, next Monday Lower Body (`tests/test_fitness.py`).
- Progression table example (60 kg 6/5/5 maintain, 8/8/8 consider increase to 62.5).
- Single poor session never lowers weight; pain blocks increases.
- Missing data shows as n/a, never 0.
- Default rotation produces no recovery conflicts.

## 7. Change Requests

- `2026-12-05 | Add Workout & Fitness Tracking module (scheduling, logging, progressive overload, Evolt tracking, dashboard, PDF report); no AI, calories or nutrition | decision: built as personal-only tab backed by its own SQLite DB and deterministic rule engine | changed: .agent/skills/fitness/**, dashboard/fitness_api.py, dashboard/server.py, dashboard/public/{tab-fitness.js,tab-fitness-more.js,app.js,index.html,style.css}, tests/test_fitness.py, this doc`
- `2026-12-05 | Revamp the Fitness tab for mobile: big buttons, big fonts, app-like; leave the web view alone | decision: separate phone layout under 700px (desktop unchanged): app chrome hidden while in Fitness, bottom tab bar (Today/Strength/Body/History/More), hero Today card with big Start, focused one-exercise-at-a-time workout mode with -/+ steppers, RIR chips, fixed Complete Set bar, bottom sheets (skip/move/change/more/exercises/finish), weight and reps carry forward to the remaining sets, other views restyled as large cards. Same API and rules | changed: dashboard/public/tab-fitness-mobile.js (new), tab-fitness.js (mobile shell/branch), style.css (phone block, closed-drawer shadow fix), index.html; fitness db.py first-use init made thread-safe (parallel first requests could fail with 'database is locked'), tests/test_fitness.py`
