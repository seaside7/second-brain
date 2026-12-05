"""SQLite connection, schema and first-run seed for the fitness module.

DB lives at `.agent/workspaces/personal/state/fitness.db` (gitignored, machine
local, like transactions.db). Override the folder with FITNESS_DB_DIR.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import catalog

WIB = timezone(timedelta(hours=7))   # Asia/Jakarta, no DST

_STATE_DIR = Path(os.environ.get(
    'FITNESS_DB_DIR',
    Path(__file__).resolve().parents[4] / 'workspaces' / 'personal' / 'state'))
DB_PATH = _STATE_DIR / 'fitness.db'
UPLOAD_DIR = _STATE_DIR / 'fitness_uploads'


def now_wib() -> datetime:
    """Naive local Jakarta time (all timestamps are stored as naive WIB)."""
    return datetime.now(WIB).replace(tzinfo=None, microsecond=0)


_init_lock = threading.Lock()
_initialised: set[str] = set()


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the fitness database.

    First use of a file in this process creates the schema and seed under a lock.
    The dashboard serves requests on parallel threads and the Fitness tab fires several
    at once on first load; unlocked, they race on the WAL switch ("database is locked")
    and could seed the baseline scan twice.
    """
    p = str(path) if path else str(DB_PATH)
    if p != ':memory:':
        Path(p).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, timeout=30, isolation_level='DEFERRED')
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout=5000')
    if p == ':memory:':
        ensure_tables(conn)
    elif p not in _initialised:
        with _init_lock:
            if p not in _initialised:
                if conn.execute('PRAGMA journal_mode').fetchone()[0].lower() != 'wal':
                    conn.execute('PRAGMA journal_mode=WAL')      # persistent
                ensure_tables(conn)
                _initialised.add(p)
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exercises (
  id                INTEGER PRIMARY KEY,
  name              TEXT NOT NULL UNIQUE,
  equipment         TEXT NOT NULL,
  weight_mode       TEXT NOT NULL,
  is_compound       INTEGER NOT NULL DEFAULT 0,
  is_unilateral     INTEGER NOT NULL DEFAULT 0,
  increment_kg      REAL NOT NULL DEFAULT 2.5,
  primary_muscles   TEXT NOT NULL DEFAULT '[]',
  secondary_muscles TEXT NOT NULL DEFAULT '[]',
  active            INTEGER NOT NULL DEFAULT 1,
  created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS templates (
  id         INTEGER PRIMARY KEY,
  code       TEXT NOT NULL UNIQUE,
  name       TEXT NOT NULL,
  focus      TEXT,
  active     INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS template_exercises (
  id          INTEGER PRIMARY KEY,
  template_id INTEGER NOT NULL REFERENCES templates(id) ON DELETE CASCADE,
  exercise_id INTEGER NOT NULL REFERENCES exercises(id),
  position    INTEGER NOT NULL,
  sets        INTEGER NOT NULL,
  rep_min     INTEGER NOT NULL,
  rep_max     INTEGER NOT NULL
);

-- One row per calendar session (scheduled, done, skipped, rest).
CREATE TABLE IF NOT EXISTS workouts (
  id              INTEGER PRIMARY KEY,
  date            TEXT NOT NULL,                 -- YYYY-MM-DD (WIB)
  template_code   TEXT,
  name            TEXT,                          -- snapshot of template name
  status          TEXT NOT NULL CHECK (status IN
                    ('scheduled','in_progress','completed','partial','skipped','rest_day')),
  origin          TEXT NOT NULL DEFAULT 'rotation',  -- rotation|manual|rescheduled
  pinned          INTEGER NOT NULL DEFAULT 0,    -- template fixed by a manual choice
  scheduled_time  TEXT,                          -- HH:MM
  started_at      TEXT,
  ended_at        TEXT,
  duration_min    REAL,
  skip_reason     TEXT,
  rescheduled_to  TEXT,
  rescheduled_from TEXT,
  fatigue         INTEGER,                       -- 1..5, optional
  soreness        TEXT,
  pain_notes      TEXT,
  notes           TEXT,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_workouts_date ON workouts(date);

CREATE TABLE IF NOT EXISTS workout_exercises (
  id              INTEGER PRIMARY KEY,
  workout_id      INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
  exercise_id     INTEGER NOT NULL REFERENCES exercises(id),
  name            TEXT NOT NULL,                 -- snapshot, exact name
  equipment       TEXT NOT NULL,                 -- snapshot
  weight_mode     TEXT NOT NULL,                 -- snapshot
  is_unilateral   INTEGER NOT NULL DEFAULT 0,
  position        INTEGER NOT NULL,
  target_sets     INTEGER,
  rep_min         INTEGER,
  rep_max         INTEGER,
  status          TEXT NOT NULL DEFAULT 'pending', -- pending|completed|partial|skipped|removed
  substituted_from TEXT,
  technique_ok    INTEGER,                       -- 1 good, 0 poor, NULL unknown
  pain            INTEGER NOT NULL DEFAULT 0,
  notes           TEXT,
  suggestion      TEXT                           -- JSON snapshot at workout start
);
CREATE INDEX IF NOT EXISTS ix_wex_workout ON workout_exercises(workout_id);
CREATE INDEX IF NOT EXISTS ix_wex_exercise ON workout_exercises(exercise_id);

CREATE TABLE IF NOT EXISTS sets (
  id                  INTEGER PRIMARY KEY,
  workout_exercise_id INTEGER NOT NULL REFERENCES workout_exercises(id) ON DELETE CASCADE,
  set_no              INTEGER NOT NULL,
  side                TEXT NOT NULL DEFAULT 'both',   -- both|left|right
  is_warmup           INTEGER NOT NULL DEFAULT 0,
  weight_kg           REAL,
  reps                INTEGER,
  rir                 REAL,
  completed           INTEGER NOT NULL DEFAULT 0,
  notes               TEXT,
  logged_at           TEXT
);
CREATE INDEX IF NOT EXISTS ix_sets_wex ON sets(workout_exercise_id);

CREATE TABLE IF NOT EXISTS body_scans (
  id                INTEGER PRIMARY KEY,
  scan_date         TEXT NOT NULL,
  scan_time         TEXT,
  condition         TEXT NOT NULL DEFAULT 'unknown',
  is_baseline       INTEGER NOT NULL DEFAULT 0,
  source            TEXT NOT NULL DEFAULT 'evolt',
  notes             TEXT,
  weight_kg REAL, smm_kg REAL, lbm_kg REAL, bf_pct REAL, fat_mass_kg REAL,
  visceral_level REAL, visceral_area_cm2 REAL, tbw_l REAL, bio_age REAL, bwi REAL,
  lean_left_arm REAL, lean_right_arm REAL, lean_left_leg REAL, lean_right_leg REAL, lean_torso REAL,
  fat_left_arm REAL, fat_right_arm REAL, fat_left_leg REAL, fat_right_leg REAL, fat_torso REAL,
  created_at        TEXT NOT NULL,
  updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_attachments (
  id         INTEGER PRIMARY KEY,
  scan_id    INTEGER NOT NULL REFERENCES body_scans(id) ON DELETE CASCADE,
  filename   TEXT NOT NULL,
  stored_as  TEXT NOT NULL,
  mime       TEXT,
  created_at TEXT NOT NULL
);

-- Append-only log: schedule changes, skips, overrides, template edits,
-- substitutions, suggestions vs actual weights. Feeds report section G.
CREATE TABLE IF NOT EXISTS events (
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  kind      TEXT NOT NULL,
  ref_date  TEXT,
  workout_id INTEGER,
  summary   TEXT NOT NULL,
  details   TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_ts ON events(ts);
"""


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    if not conn.execute('SELECT 1 FROM settings LIMIT 1').fetchone():
        seed(conn)
    conn.commit()


def seed(conn: sqlite3.Connection) -> None:
    ts = now_wib().isoformat()
    for k, v in catalog.DEFAULT_SETTINGS.items():
        conn.execute('INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)', (k, json.dumps(v)))
    for e in catalog.EXERCISES:
        conn.execute(
            'INSERT OR IGNORE INTO exercises(name, equipment, weight_mode, is_compound, is_unilateral, '
            'increment_kg, primary_muscles, secondary_muscles, created_at) VALUES (?,?,?,?,?,?,?,?,?)',
            (e['name'], e['equipment'], e['weight_mode'], e['is_compound'], e['is_unilateral'],
             e['increment_kg'], json.dumps(e['primary_muscles']), json.dumps(e['secondary_muscles']), ts))
    for t in catalog.TEMPLATES:
        cur = conn.execute('INSERT OR IGNORE INTO templates(code, name, focus, updated_at) VALUES (?,?,?,?)',
                           (t['code'], t['name'], t['focus'], ts))
        if not cur.rowcount:
            continue
        tid = cur.lastrowid
        for pos, (name, sets, lo, hi) in enumerate(t['exercises']):
            eid = conn.execute('SELECT id FROM exercises WHERE name=?', (name,)).fetchone()[0]
            conn.execute('INSERT INTO template_exercises(template_id, exercise_id, position, sets, rep_min, rep_max) '
                         'VALUES (?,?,?,?,?,?)', (tid, eid, pos, sets, lo, hi))
    if not conn.execute('SELECT 1 FROM body_scans WHERE is_baseline=1').fetchone():
        b = dict(catalog.BASELINE_SCAN)
        cols = list(b.keys()) + ['created_at', 'updated_at']
        conn.execute(f'INSERT INTO body_scans({",".join(cols)}) VALUES ({",".join("?" * len(cols))})',
                     list(b.values()) + [ts, ts])


# ── settings ─────────────────────────────────────────────────────────────
def get_setting(conn: sqlite3.Connection, key: str):
    r = conn.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    if r is None:
        return json.loads(json.dumps(catalog.DEFAULT_SETTINGS.get(key)))
    return json.loads(r['value'])


def set_setting(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute('INSERT INTO settings(key, value) VALUES (?, ?) '
                 'ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, json.dumps(value)))


def log_event(conn: sqlite3.Connection, kind: str, summary: str, *, ref_date: str | None = None,
              workout_id: int | None = None, details: dict | None = None) -> None:
    conn.execute('INSERT INTO events(ts, kind, ref_date, workout_id, summary, details) VALUES (?,?,?,?,?,?)',
                 (now_wib().isoformat(), kind, ref_date, workout_id, summary,
                  json.dumps(details, ensure_ascii=False) if details else None))


def exercise_row(conn: sqlite3.Connection, exercise_id: int) -> dict | None:
    r = conn.execute('SELECT * FROM exercises WHERE id=?', (exercise_id,)).fetchone()
    return _ex_dict(r) if r else None


def _ex_dict(r) -> dict:
    d = dict(r)
    d['primary_muscles'] = json.loads(d.get('primary_muscles') or '[]')
    d['secondary_muscles'] = json.loads(d.get('secondary_muscles') or '[]')
    return d


def all_exercises(conn: sqlite3.Connection, active_only: bool = False) -> list[dict]:
    q = 'SELECT * FROM exercises' + (' WHERE active=1' if active_only else '') + ' ORDER BY name'
    return [_ex_dict(r) for r in conn.execute(q)]


def template_by_code(conn: sqlite3.Connection, code: str) -> dict | None:
    t = conn.execute('SELECT * FROM templates WHERE code=?', (code,)).fetchone()
    if not t:
        return None
    t = dict(t)
    rows = conn.execute(
        'SELECT te.*, e.name, e.equipment, e.weight_mode, e.is_compound, e.is_unilateral, e.increment_kg, '
        'e.primary_muscles, e.secondary_muscles FROM template_exercises te '
        'JOIN exercises e ON e.id = te.exercise_id WHERE te.template_id=? ORDER BY te.position', (t['id'],))
    t['exercises'] = [_ex_dict(r) for r in rows]
    return t
