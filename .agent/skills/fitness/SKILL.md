# Fitness (Workout & Fitness Tracking)

Personal-workspace module. Deterministic rules only: no AI calls, no calorie or nutrition tracking.

- Code: `.agent/skills/fitness/scripts/fitness/` (catalog, db, schedule, progression, workouts, service, stats, report)
- API: `dashboard/fitness_api.py` (routes under `/api/fitness/*`, personal-only)
- UI: `dashboard/public/tab-fitness.js`, `tab-fitness-more.js`, Home card in `app.js`
- Data: `.agent/workspaces/personal/state/fitness.db` + `fitness_uploads/` (gitignored, per machine)
- Requirements and change log: `docs/requirements/fitness.md`
- Tests: `python -m unittest tests.test_fitness -v`
- Needs `reportlab` (already installed locally and on the VPS)
