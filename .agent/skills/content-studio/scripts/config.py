"""AI Content Studio - configuration.

Reads `.agent/skills/content-studio/token.env` (gitignored) on top of the
repo-root `.env` (gateway LLM keys). Values are loaded into os.environ only
when not already set, and are never printed. `redact()` masks anything that
looks like a credential before text reaches logs, the DB or Telegram.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
REPO = SKILL_DIR.parents[2]
TOKEN_ENV = SKILL_DIR / 'token.env'
ROOT_ENV = REPO / '.env'
STATE_DIR = Path(os.environ.get('STUDIO_STATE_DIR',
                                REPO / '.agent' / 'workspaces' / 'personal' / 'state'))
DB_PATH = Path(os.environ.get('STUDIO_DB_PATH', STATE_DIR / 'content_studio.db'))
ROUTING_CFG = REPO / 'config' / 'model_routing.json'

# Channels decided by the owner on 2026-12-30. External IDs are filled in
# (and verified) during OAuth authorization in Phase 4, never guessed.
CHANNELS = [
    {'key': 'yt_en', 'platform': 'youtube', 'language': 'en',
     'display_name': 'Ancient Unveiled', 'handle': '@AncientUnveiledTV'},
    {'key': 'yt_id', 'platform': 'youtube', 'language': 'id',
     'display_name': 'Tabir Peradaban', 'handle': None},
]

DEFAULTS = {
    'PUBLISH_ENABLED': 'false',
    'PAID_GENERATION_ENABLED': 'false',
    'DRY_RUN': 'true',
    'MAX_MONTHLY_BUDGET_IDR': '1500000',
    'MAX_JOB_COST_IDR': '75000',
    'MAX_RUN_COST_IDR': '10000',          # owner's test cap per run (2026-12-30)
    'USD_IDR_RATE': '16500',
    'BUDGET_ALERT_THRESHOLDS': '50,80,100',
    'QA_PASS_SCORE': '85',
    'QA_MAX_CYCLES': '3',
    # OpenAI web search (Responses API web_search tool via model_router; models are
    # set on router modules content_web_research / content_web_verifier)
    'WEB_SEARCH_MAX_CALLS_PER_JOB': '20',        # batched calls, not claims
    'WEB_SEARCH_MAX_CALLS_PER_DAY': '80',
    'WEB_BATCH_SIZE': '5',                       # claims per web call
    'WEB_MAX_SEARCHES_PER_CALL': '4',            # max_tool_calls: hard cap on searches per call
    'WEB_SEARCH_INPUT_TOKENS_PER_SEARCH': '15000',  # conservative (observed up to ~10k)
    'WEB_CACHE_DAYS': '30',
    'WEB_CACHE_MATCH': '0.85',                   # word-overlap needed to reuse a cached claim
    'WEB_SEARCH_PRICE_USD_PER_CALL': '0.01',    # estimate until verified against OpenAI billing
    'BIBLE_PREFERRED_TRANSLATION': 'NIV',       # named in web research; narration is paraphrased
    'QURAN_TRANSLATION_ID': '20',               # Saheeh International (quran.com)
    'TAFSIR_IBN_KATHIR_ID': '169',              # Ibn Kathir (Abridged), English
    'NARRATION_WPM': '130',
    'MAX_DURATION_SECONDS': '180',
    'NARRATION_PAUSE_SECONDS': '6',
    'DRIVE_FOLDER_ID': '1F8UTtH8wHHJu3mNNDNc5vJtSM8XbJRHf',
    # --- YouTube Partner Program reference thresholds (Phase F1). These are the currently published
    # values, NOT confirmed February 2027 values: set YPP_* in token.env once the policy is verified.
    'YPP_SUBSCRIBERS_MIN': '1000',
    'YPP_WATCH_HOURS_MIN': '4000',
    'YPP_WATCH_WINDOW_DAYS': '365',
    'YPP_POLICY_LABEL': 'Current published thresholds (to confirm for Feb 2027 policy)',
    # --- YouTube API retention (Phase F1): API-derived statistics and reports are purged after this many days
    'YT_API_RETENTION_DAYS': '400',     # daily Analytics aggregates (YouTube API policy III.E.4.b.i: longer than 30 days allowed; re-verify authorization every 30 days)
    'YT_STATS_RAW_DAYS': '30',          # raw six-hourly statistics snapshots (policy III.E.4.b: keep only as long as necessary)
    'YT_AUTH_RECHECK_DAYS': '30',       # re-verify each channel's authorization at least this often (policy III.E.4.b)
    'YT_REVOKE_PURGE_DAYS': '7',        # delete a revoked user's data within 7 calendar days (policy III.D.2.c, III.E.4.g)
    # --- Production (plan v2) ---
    'APPROVED_STATUS': 'READY FOR PRODUCTION',
    'STUDIO_STORAGE_DIR': 'D:/ContentStudio',       # all media stays on the Windows PC
    'PILOT_BUDGET_IDR': '30000',                    # owner cap for the EP001 four-preview pilot
    'PREVIEW_SECONDS': '30',
    'GOOGLE_TTS_PREVIEW_VOICE_EN': 'en-US-Chirp3-HD-Orus',
    'GOOGLE_TTS_PREVIEW_VOICE_ID': 'id-ID-Chirp3-HD-Charon',
    'ELEVENLABS_MODEL': 'eleven_multilingual_v2',
    'TTS_PROVIDER': 'google',              # owner decision 2027-01-01: Google Chirp 3 HD default (EN Orus, ID Charon); ElevenLabs optional premium, off for EP003
    # Prices (USD). Higgsfield from docs.higgsfield.ai (2026-12-30); TTS prices are
    # conservative until checked against the bills.
    'GOOGLE_TTS_USD_PER_1M_CHARS': '30',            # Chirp 3 HD list price
    'ELEVENLABS_USD_PER_1K_CREDITS': '0.30',        # conservative; 1 credit per character (multilingual v2)
    'HIGGSFIELD_IMAGE_MODEL': 'meta/muse-image-2.0/text-to-image',
    'HIGGSFIELD_VIDEO_MODEL': 'meta/muse-video-2.0/text-to-video',
    # Higgsfield rates as observed on the live Higgsfield analytics dashboard on 2027-01-01 (no 50% discount).
    # Muse Image 2.0: $0.02 per image (Rp330). Muse Video 2.0: $0.40 per 5 s animation (Rp6,600).
    # Earlier EP001/EP002 rows were recorded at the discounted $0.20 per 5 s; they are kept as recorded.
    'HIGGSFIELD_IMAGE_USD': '0.02',
    'HIGGSFIELD_VIDEO_USD_PER_SEC': '0.08',
    # Google Chirp 3 HD: first 1,000,000 characters per calendar month are free (Rp0 inside the free tier).
    'GOOGLE_TTS_FREE_CHARS_MONTH': '1000000',
    'PILOT_IMAGES': '4',
    'PILOT_ANIMATIONS': '2',
    'ANIMATION_SECONDS': '5',
    # MUSIC_SOURCE: synth (original FFmpeg-generated ambience, free, no licence issue) | library
    'MUSIC_SOURCE': 'synth',
    'GATE_WAIT_MINUTES': '20',
    'TARGET_LOUDNESS_LUFS': '-14',
    # --- Image library (reuse before generating) ---
    'LIBRARY_ENABLED': 'true',
    'LIBRARY_MIN_SCORE': '80',
    'LIBRARY_SHORTLIST': '5',
    'LIBRARY_MAX_USES_PER_EPISODE': '2',       # an image may appear at most twice in one episode
    'LIBRARY_MAX_TOTAL_USES': '4',             # and in at most 4 placements overall
    'LIBRARY_MIN_BEAT_GAP': '4',               # repeated image must be at least 4 beats apart
    'TEMP_ASSET_RETENTION_DAYS': '30',
}

_SECRET_KEYS = ('KEY', 'TOKEN', 'SECRET', 'PASSWORD')


def _parse_env(path: Path) -> dict:
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        v = v.strip().strip('"').strip("'")
        if v:
            out[k.strip()] = v
    return out


PATH_KEYS = ('GOOGLE_APPLICATION_CREDENTIALS', 'FFMPEG_PATH', 'YOUTUBE_CLIENT_SECRET_FILE', 'ANALYTICS_CLIENT_SECRET_FILE', 'ANALYTICS_KEY_FILE', 'ANALYTICS_DB_PATH')


def load_env() -> None:
    for path in (ROOT_ENV, TOKEN_ENV):
        for k, v in _parse_env(path).items():
            os.environ.setdefault(k, v)
    # Relative paths in token.env are relative to the repo root (works from any cwd).
    for k in PATH_KEYS:
        v = os.environ.get(k)
        if v and not Path(v).is_absolute():
            os.environ[k] = str((REPO / v.replace('\\', '/')).resolve())
    # GOOGLE_CLOUD_PROJECT defaults to the service account's own project_id.
    gac = os.environ.get('GOOGLE_APPLICATION_CREDENTIALS')
    if not os.environ.get('GOOGLE_CLOUD_PROJECT') and gac and Path(gac).exists():
        try:
            import json as _json
            pid = _json.loads(Path(gac).read_text(encoding='utf-8')).get('project_id')
            if pid:
                os.environ['GOOGLE_CLOUD_PROJECT'] = pid
        except (ValueError, OSError):
            pass


def youtube_client_secret() -> Path:
    return Path(get('YOUTUBE_CLIENT_SECRET_FILE') or REPO / '.agent' / 'workspaces' / 'personal' / 'youtube_client_secret.json')


def get(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    if v not in (None, ''):
        return v
    return DEFAULTS.get(name, default)


def get_int(name: str) -> int:
    return int(float(get(name) or 0))


def get_float(name: str) -> float:
    return float(get(name) or 0)


def flag(name: str) -> bool:
    return str(get(name) or '').lower() in ('1', 'true', 'yes', 'on')


def has(name: str) -> bool:
    return bool(os.environ.get(name))


# ── Telegram allowlists ─────────────────────────────────────────────────
# Reuse the owner's existing private chat ID (trading-brain .env TELEGRAM_CHAT_ID,
# or second-brain TELEGRAM_CHAT_ID / DEV_TELEGRAM_CHAT_ID). Only that one value is
# read from the other file; its bot token is never read. For a private chat the
# chat ID equals the user ID, so it fills both allowlists. Explicit
# STUDIO_TELEGRAM_ALLOWED_* values override.
def telegram_id_source() -> Path:
    return Path(get('TELEGRAM_ID_SOURCE_ENV') or REPO.parent / 'trading-brain' / '.env')


def _existing_chat_id() -> str:
    for name in ('TELEGRAM_CHAT_ID', 'DEV_TELEGRAM_CHAT_ID'):
        if os.environ.get(name):
            return os.environ[name].strip()
    return (_parse_env(telegram_id_source()).get('TELEGRAM_CHAT_ID') or '').strip()


def telegram_allowed(kind: str) -> set[str]:
    explicit = get(f'STUDIO_TELEGRAM_ALLOWED_{kind.upper()}_IDS')
    if explicit:
        return {x.strip() for x in explicit.split(',') if x.strip()}
    cid = _existing_chat_id()
    if not cid:
        return set()
    if kind == 'user' and not cid.isdigit():      # a group chat ID is not a user ID
        return set()
    return {cid}


def secret_values() -> list[str]:
    return [v for k, v in os.environ.items()
            if v and len(v) >= 8 and any(s in k.upper() for s in _SECRET_KEYS)]


_PATTERNS = [
    re.compile(r'sk-[A-Za-z0-9_\-]{12,}'),
    re.compile(r'AIza[0-9A-Za-z_\-]{20,}'),
    re.compile(r'\b\d{8,10}:[A-Za-z0-9_\-]{30,}\b'),     # Telegram bot token
    re.compile(r'ya29\.[0-9A-Za-z_\-]+'),                 # Google OAuth access token
]


def redact(text) -> str:
    s = '' if text is None else str(text)
    for v in secret_values():
        s = s.replace(v, '***')
    for p in _PATTERNS:
        s = p.sub('***', s)
    return s
