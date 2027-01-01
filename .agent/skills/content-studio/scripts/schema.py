"""AI Content Studio - SQLite schema (content_studio.db).

All timestamps are UTC ISO-8601. Owner-facing display converts to Asia/Jakarta.
Credentials are never stored; channels hold only a secret *reference*.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS channel (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    key           TEXT NOT NULL UNIQUE,
    platform      TEXT NOT NULL,
    language      TEXT NOT NULL,
    display_name  TEXT NOT NULL,
    handle        TEXT,
    external_id   TEXT,                 -- verified during OAuth, never guessed
    token_ref     TEXT,                 -- secret reference (file name), not the secret
    publish_enabled INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS topic (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    pillar      TEXT,
    origin      TEXT NOT NULL DEFAULT 'manual',
    score       REAL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id        INTEGER NOT NULL REFERENCES topic(id),
    episode_code    TEXT,
    format          TEXT NOT NULL DEFAULT 'short',
    state           TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    budget_cap_idr  INTEGER NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    lease_until     TEXT,
    attempts        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transition (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     INTEGER NOT NULL REFERENCES job(id),
    from_state TEXT,
    to_state   TEXT NOT NULL,
    actor      TEXT NOT NULL,
    reason     TEXT,
    at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stage_run (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    stage       TEXT NOT NULL,
    attempt     INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'running',
    error       TEXT,
    output_artifact_id INTEGER,
    started_at  TEXT NOT NULL,
    ended_at    TEXT
);
CREATE TABLE IF NOT EXISTS artifact (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    kind        TEXT NOT NULL,          -- script / brief / qa_report / gate_card ...
    version     INTEGER NOT NULL,
    language    TEXT,
    sha256      TEXT NOT NULL,
    content     TEXT NOT NULL,          -- JSON or text; media later goes to Drive (uri)
    uri         TEXT,
    parent_id   INTEGER,
    created_at  TEXT NOT NULL,
    UNIQUE(job_id, kind, version, language)
);
CREATE TABLE IF NOT EXISTS research_claim (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    claim_key   TEXT NOT NULL,          -- C01, C02 ...
    text        TEXT NOT NULL,
    category    TEXT NOT NULL,          -- scripture / interpretation / established / hypothesis / unsupported
    tradition   TEXT,
    locator     TEXT,
    confidence  TEXT,
    uncertainty TEXT,
    created_at  TEXT NOT NULL,
    UNIQUE(job_id, claim_key)
);
CREATE TABLE IF NOT EXISTS evidence_reference (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    claim_key   TEXT,
    source_type TEXT NOT NULL,          -- quran / tafsir / hadith / bible / tanakh / talmud / web
    locator     TEXT NOT NULL,
    edition     TEXT,
    url         TEXT,
    excerpt     TEXT,
    excerpt_sha256 TEXT,
    status      TEXT NOT NULL,          -- fetched / not_found / unavailable / skipped
    note        TEXT,
    fetched_by  TEXT NOT NULL,          -- research / verifier
    accessed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_check_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    category    TEXT NOT NULL,
    checked     INTEGER NOT NULL,
    result      TEXT,
    limitation  TEXT,
    exclusion_reason TEXT,
    at          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS qa_result (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES job(id),
    artifact_id INTEGER NOT NULL REFERENCES artifact(id),
    cycle       INTEGER NOT NULL,
    reviewer_model TEXT,
    total_score REAL,
    scores_json TEXT,
    hard_fails_json TEXT,
    passed      INTEGER NOT NULL,
    report      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id       INTEGER NOT NULL REFERENCES job(id),
    gate         INTEGER NOT NULL,
    artifact_id  INTEGER NOT NULL REFERENCES artifact(id),
    content_hash TEXT NOT NULL,
    nonce        TEXT NOT NULL UNIQUE,  -- goes into Telegram callback_data
    status       TEXT NOT NULL DEFAULT 'pending',  -- pending / approved / rejected / revision / stale
    decided_by   TEXT,
    callback_id  TEXT UNIQUE,
    feedback     TEXT,
    created_at   TEXT NOT NULL,
    decided_at   TEXT
);
CREATE TABLE IF NOT EXISTS usage_event (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER REFERENCES job(id),
    run_id      TEXT,
    stage       TEXT,
    provider    TEXT NOT NULL,
    model       TEXT,
    units_json  TEXT,
    cost_usd    REAL NOT NULL DEFAULT 0,
    cost_idr    REAL NOT NULL DEFAULT 0,
    kind        TEXT NOT NULL,          -- actual / estimate / allocated
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS budget_reservation (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER REFERENCES job(id),
    run_id      TEXT,
    provider    TEXT NOT NULL,
    amount_idr  REAL NOT NULL,
    settled_idr REAL,
    status      TEXT NOT NULL DEFAULT 'reserved',  -- reserved / settled / released
    month       TEXT NOT NULL,          -- YYYY-MM (UTC)
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS asset (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key   TEXT NOT NULL UNIQUE,   -- sha256(provider|model|params): same input never paid twice
    job_id      INTEGER REFERENCES job(id),
    kind        TEXT NOT NULL,          -- image / video / tts / music / sfx / render
    provider    TEXT NOT NULL,
    model       TEXT,
    params_json TEXT NOT NULL,
    path        TEXT,                   -- local file on the PC
    remote_url  TEXT,
    request_id  TEXT,
    status      TEXT NOT NULL,          -- pending / done / failed
    cost_idr    REAL NOT NULL DEFAULT 0,
    licence     TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS publication (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER,
    episode         TEXT NOT NULL,
    language        TEXT NOT NULL,
    channel_key     TEXT NOT NULL,
    channel_id      TEXT,
    file_path       TEXT NOT NULL,
    file_sha256     TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,   -- episode:lang:file-sha: one upload per exact file
    state           TEXT NOT NULL,          -- uploading / uploaded / verified / verify_failed / failed
    video_id        TEXT,
    privacy         TEXT,
    thumbnail_state TEXT,
    captions_state  TEXT,
    response_json   TEXT,
    verification_json TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS image_library (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    path         TEXT NOT NULL UNIQUE,  -- local file on the Windows PC
    sha256       TEXT NOT NULL,
    source       TEXT NOT NULL,         -- higgsfield / photo
    licence      TEXT,                  -- e.g. 'AI-generated (Higgsfield)', 'CC0 (The Met)'
    credit       TEXT,
    episode      TEXT,
    beat         TEXT,
    prompt       TEXT,                  -- original generation prompt (AI images)
    description  TEXT NOT NULL,         -- what the image actually shows (vision model)
    subject      TEXT, period TEXT, location TEXT, composition TEXT, style TEXT,
    keywords     TEXT NOT NULL,         -- JSON list
    width        INTEGER, height INTEGER, orientation TEXT,
    cost_idr     REAL NOT NULL DEFAULT 0,
    is_real_photo INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS image_usage (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    image_id    INTEGER NOT NULL REFERENCES image_library(id),
    episode     TEXT NOT NULL,
    beat        TEXT,
    job_id      INTEGER,
    kind        TEXT NOT NULL,          -- generated / reused
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS library_decision (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    episode     TEXT, beat TEXT, job_id INTEGER,
    requirement TEXT NOT NULL,
    candidates  TEXT NOT NULL,          -- JSON: [{image_id, scores, total, blocked_reason}]
    chosen_image_id INTEGER,
    decision    TEXT NOT NULL,          -- reuse / generate
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS web_cache (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    scope       TEXT NOT NULL,          -- research / verifier (kept separate for independence)
    source_type TEXT NOT NULL,
    locator     TEXT,
    claim_text  TEXT NOT NULL,
    claim_norm  TEXT NOT NULL,
    result_json TEXT NOT NULL,
    model       TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webcache ON web_cache(scope, source_type);
CREATE INDEX IF NOT EXISTS idx_res_month ON budget_reservation(month, status);
CREATE INDEX IF NOT EXISTS idx_trans_job ON transition(job_id);
-- Phase F1: YouTube statistics and Analytics reports (API-derived; kept 30 days, purged on revocation)
CREATE TABLE IF NOT EXISTS yt_stats (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key   TEXT NOT NULL,
    video_id      TEXT NOT NULL,
    taken_at      TEXT NOT NULL,
    views         INTEGER, likes INTEGER, comments INTEGER,
    privacy       TEXT, published_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_yt_stats ON yt_stats(video_id, taken_at);
CREATE TABLE IF NOT EXISTS yt_report (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key  TEXT NOT NULL,
    video_id     TEXT,                    -- NULL = whole channel
    report       TEXT NOT NULL,           -- totals / daily / country / traffic / retention / channel_daily
    dim_value    TEXT NOT NULL DEFAULT '',
    metric       TEXT NOT NULL,
    value        REAL,
    window_start TEXT, window_end TEXT,
    fetched_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_yt_report ON yt_report(channel_key, video_id, report);
CREATE TABLE IF NOT EXISTS yt_manual (     -- owner-entered YouTube Studio / Earn-tab figures (not API data)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key TEXT NOT NULL,
    metric      TEXT NOT NULL,           -- qualified_views / watch_hours_12m / subscribers
    value       REAL NOT NULL,
    as_of       TEXT NOT NULL,           -- date shown on the Earn tab
    note        TEXT,
    entered_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS yt_snapshot (    -- daily/6-hourly channel metrics over time (API aggregates; 30-day retention)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key TEXT NOT NULL,
    taken_at    TEXT NOT NULL,
    metric      TEXT NOT NULL,
    value       REAL
);
CREATE INDEX IF NOT EXISTS idx_yt_snapshot ON yt_snapshot(channel_key, metric, taken_at);
CREATE TABLE IF NOT EXISTS yt_upload (     -- our channel's recent uploads (30 days), for publishing cadence and type
    channel_key  TEXT NOT NULL,
    video_id     TEXT NOT NULL,
    published_at TEXT,
    duration_s   INTEGER,
    views        INTEGER,
    privacy      TEXT,
    fetched_at   TEXT NOT NULL,
    PRIMARY KEY (channel_key, video_id)
);
CREATE TABLE IF NOT EXISTS yt_geo (         -- audience geography snapshots (Analytics API, country dimension; 400-day retention)
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key       TEXT NOT NULL,
    video_id          TEXT,                 -- NULL = whole channel
    period_days       INTEGER NOT NULL,     -- 7, 28 or 90
    window_start      TEXT, window_end TEXT NOT NULL,
    country           TEXT,                 -- NULL on status rows
    views             REAL, watch_minutes REAL, avg_view_duration REAL,
    status            TEXT NOT NULL,        -- ok / no_data / unavailable
    detail            TEXT,
    fetched_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_yt_geo ON yt_geo(channel_key, video_id, period_days, window_end);
CREATE TABLE IF NOT EXISTS yt_sync_run (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,           -- stats / reports / prune / purge
    channel_key TEXT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL,           -- ok / partial / failed / auth_revoked
    detail      TEXT
);
CREATE TABLE IF NOT EXISTS provider_billing (   -- verified provider account figures (owner-entered or CSV); never derived from usage
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    provider    TEXT NOT NULL,           -- higgsfield / google-tts / elevenlabs
    kind        TEXT NOT NULL,           -- gross_usage_usd / discount_usd / net_usage_usd / balance_usd / top_up_usd / reported_usage_usd / invoice_usd
    amount_usd  REAL NOT NULL,
    as_of       TEXT NOT NULL,           -- date the figure was read from the provider
    source      TEXT NOT NULL,           -- where the figure came from
    note        TEXT,
    created_at  TEXT NOT NULL,
    UNIQUE (provider, kind, as_of)
);
CREATE TABLE IF NOT EXISTS tts_free_reservation (   -- Google TTS characters reserved at Rp0 against the free quota (billing-confirmed, ledger estimate)
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER,
    chars       INTEGER NOT NULL,
    status      TEXT NOT NULL,           -- reserved / settled / released
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    p = Path(path or config.DB_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=15, isolation_level=None)  # explicit transactions
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=15000')
    return c


def ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute('PRAGMA table_info(yt_upload)')}
    if cols and 'classification' not in cols:                    # migration for databases created before Shorts classification
        conn.execute("ALTER TABLE yt_upload ADD COLUMN classification TEXT NOT NULL DEFAULT 'uncertain'")
    for ch in config.CHANNELS:
        conn.execute(
            'INSERT OR IGNORE INTO channel(key, platform, language, display_name, handle, created_at) '
            'VALUES (?,?,?,?,?,?)',
            (ch['key'], ch['platform'], ch['language'], ch['display_name'], ch['handle'], now()))


def open_db(path=None) -> sqlite3.Connection:
    c = connect(path)
    ensure_tables(c)
    return c
