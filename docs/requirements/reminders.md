# Reminders

## 1. Purpose & scope

Personal reminders with natural-language dates ("tomorrow at 3", "jumat siang", "25 aug"). Personal workspace only (hidden in samudera). Shown in the Reminders tab and on Home (today + overdue).

## 2. Inputs / sources

Reminders tab form, the chat/notes (via `reminder_engine.py add`), and the CLI. Dates are naive WIB wall-clock `YYYY-MM-DDTHH:MM`.

## 3. Logic & rules

- Buckets: overdue (due in the past), today, upcoming (future or undated), done.
- Adding the same open text twice returns the existing reminder (idempotent).
- Edit changes text and/or due in place. The id, created time and done state are kept and `edited_wib` is set. Text cannot be empty. A date is validated; an empty date clears it (reminder becomes undated, bucket upcoming). Editing never re-parses the text for a date: the date field is the source of truth.

## 4. Outputs

`POST /api/reminders/{add|edit|close|reopen|delete}`, `GET /api/reminders?scope=`. `edit` body: `{id, text?, due?}` (`due: ""` clears).

## 5. Data storage

`.agent/scripts/reminder_engine.py` JSON store (machine-local, gitignored). Each machine has its own reminders.

## 6. Acceptance criteria

- Edit text only leaves the date unchanged; edit date only leaves the text unchanged.
- Clearing the date and saving with Enter both work; Escape discards.
- Edited done reminders stay done.

## 7. Change Requests

- `2026-12-05 | I need to be able to edit the reminder | decision: pencil button on every reminder row opens an inline editor (text + date/time, "No date", Save/Cancel, Enter/Escape) | changed: .agent/scripts/reminder_engine.py (update + edit CLI), dashboard/server.py (/api/reminders/edit), dashboard/public/tab-reminders.js, style.css`
