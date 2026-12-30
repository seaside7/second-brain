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
    'RESEARCH_MODEL': 'gemini-2.5-flash',
    'VERIFY_MODEL': 'gemini-2.5-flash',
    'GROUNDING_MAX_QUERIES_PER_JOB': '8',
    'GROUNDING_MAX_QUERIES_PER_DAY': '40',
    'GROUNDING_PRICE_USD_PER_QUERY': '0.035',   # conservative estimate until verified
    'QURAN_TRANSLATION_ID': '20',               # Saheeh International (quran.com)
    'TAFSIR_IBN_KATHIR_ID': '169',              # Ibn Kathir (Abridged), English
    'BIBLE_RESEARCH_TRANSLATION': 'NIV',
    'BIBLE_FALLBACK_TRANSLATION': 'web',        # World English Bible, public domain
    'DRIVE_FOLDER_ID': '1F8UTtH8wHHJu3mNNDNc5vJtSM8XbJRHf',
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


def load_env() -> None:
    for path in (ROOT_ENV, TOKEN_ENV):
        for k, v in _parse_env(path).items():
            os.environ.setdefault(k, v)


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
