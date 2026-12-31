"""Content Tracker API (personal only, owner only): cost breakdown per episode.

Read-only view over the AI Content Studio database
(`.agent/workspaces/personal/state/content_studio.db`, override with
STUDIO_DB_PATH). The production pipeline runs on the owner's Windows PC and
pushes a snapshot of this DB to the VPS (`studio.py sync-vps`); the dashboard
only reads it. Restricted roles never reach these routes (access.py is
deny-by-default) and samudera mode is refused.

GET /api/content-tracker/summary
GET /api/content-tracker/episode?code=EP001
"""
from __future__ import annotations

import json
import os
import sqlite3
import traceback
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get('STUDIO_DB_PATH',
                              REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'content_studio.db'))
TOKEN_ENV = REPO / '.agent' / 'skills' / 'content-studio' / 'token.env'
CAP_DEFAULTS = {'MAX_MONTHLY_BUDGET_IDR': 1500000.0, 'MAX_JOB_COST_IDR': 75000.0}

# Stages written by the pipeline, grouped into phases for the owner.
PHASES = {
    'research_extract': 'Research (parked)', 'research_web': 'Research (parked)',
    'verify_web': 'Research (parked)', 'script_qa': 'Research (parked)', 'script_revise': 'Research (parked)',
    'research_grounded': 'Research (parked)', 'verify_grounded': 'Research (parked)',
    'storyboard': 'Pre-production', 'prompts': 'Pre-production',
    'tts': 'Narration', 'tts_preview': 'Narration',
    'image': 'Visuals', 'video': 'Visuals', 'music': 'Music & SFX', 'sfx': 'Music & SFX',
    'render': 'Render', 'qa': 'QA',
}
PROVIDER_LABEL = {'openai-web-search': 'OpenAI web search', 'openai': 'OpenAI', 'deepseek': 'DeepSeek',
                  'google-tts': 'Google TTS', 'elevenlabs': 'ElevenLabs', 'higgsfield': 'Higgsfield'}


def _ok(handler, data):
    handler._send_json(200, json.dumps({'ok': True, **data}, ensure_ascii=False, default=str))


def _err(handler, status, msg):
    handler._send_json(status, json.dumps({'ok': False, 'error': msg}))


def _caps() -> dict:
    """Budget caps only (never secrets): read just these two names from token.env."""
    caps = dict(CAP_DEFAULTS)
    try:
        for line in TOKEN_ENV.read_text(encoding='utf-8').splitlines():
            k, _, v = line.partition('=')
            if k.strip() in caps and v.strip():
                caps[k.strip()] = float(v.strip().strip('"\''))
    except (OSError, ValueError):
        pass
    return caps


def _conn():
    if not DB_PATH.exists():
        return None
    c = sqlite3.connect(f'file:{DB_PATH.as_posix()}?mode=ro', uri=True, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def _provider(p: str) -> str:
    return PROVIDER_LABEL.get(p, p or 'unknown')


def _phase(stage: str) -> str:
    return PHASES.get(stage or '', (stage or 'other').replace('_', ' ').capitalize())


_EVENTS = """
SELECT u.*, COALESCE(j.episode_code, 'Unassigned') AS episode, j.state AS job_state
FROM usage_event u LEFT JOIN job j ON j.id = u.job_id
"""


def _tokens(units_json):
    try:
        u = json.loads(units_json or '{}')
    except ValueError:
        u = {}
    return int(u.get('input_tokens') or 0), int(u.get('output_tokens') or 0), int(u.get('web_searches') or 0), u


def _aggregate(rows) -> dict:
    out = {'total_idr': 0.0, 'actual_idr': 0.0, 'estimate_idr': 0.0, 'calls': 0,
           'by_provider': {}, 'by_phase': {}, 'by_stage_model': {}, 'first': None, 'last': None}
    for r in rows:
        idr = float(r['cost_idr'] or 0)
        it, ot, ws, units = _tokens(r['units_json'])
        out['total_idr'] += idr
        out['actual_idr' if r['kind'] == 'actual' else 'estimate_idr'] += idr
        out['calls'] += 1
        prov = _provider(r['provider'])
        out['by_provider'][prov] = out['by_provider'].get(prov, 0.0) + idr
        ph = _phase(r['stage'])
        out['by_phase'][ph] = out['by_phase'].get(ph, 0.0) + idr
        key = (r['stage'] or 'other', r['model'] or '-', prov)
        s = out['by_stage_model'].setdefault(key, {'stage': key[0], 'phase': ph, 'model': key[1], 'provider': prov,
                                                    'calls': 0, 'input_tokens': 0, 'output_tokens': 0,
                                                    'web_searches': 0, 'units': {}, 'cost_idr': 0.0,
                                                    'estimated_calls': 0})
        s['calls'] += 1
        s['input_tokens'] += it
        s['output_tokens'] += ot
        s['web_searches'] += ws
        s['cost_idr'] += idr
        if r['kind'] != 'actual':
            s['estimated_calls'] += 1
        for k in ('characters', 'seconds', 'images', 'credits'):
            if units.get(k):
                s['units'][k] = s['units'].get(k, 0) + units[k]
        ts = r['created_at']
        out['first'] = ts if not out['first'] or ts < out['first'] else out['first']
        out['last'] = ts if not out['last'] or ts > out['last'] else out['last']
    out['by_stage_model'] = sorted(out['by_stage_model'].values(), key=lambda x: -x['cost_idr'])
    for k in ('total_idr', 'actual_idr', 'estimate_idr'):
        out[k] = round(out[k], 2)
    return out


def publications(conn, code: str | None = None) -> list[dict]:
    """Upload status per language (private test uploads included). Old snapshots without the table -> []."""
    try:
        q = ('SELECT p.episode, p.language, p.channel_key, c.display_name AS channel, p.video_id, p.state, p.privacy, '
             'p.thumbnail_state, p.captions_state, p.updated_at FROM publication p LEFT JOIN channel c ON c.key=p.channel_key')
        rows = conn.execute(q + (' WHERE p.episode=?' if code else '') + ' ORDER BY p.id', (code,) if code else ()).fetchall()
    except sqlite3.Error:
        return []
    return [{**dict(r), 'link': f'https://youtu.be/{r["video_id"]}' if r['video_id'] else None,
             'studio': f'https://studio.youtube.com/video/{r["video_id"]}/edit' if r['video_id'] else None} for r in rows]


def summary(conn) -> dict:
    rows = conn.execute(_EVENTS + ' ORDER BY u.id').fetchall()
    episodes = {}
    for r in rows:
        episodes.setdefault(r['episode'], []).append(r)
    jobs = conn.execute("SELECT COALESCE(episode_code,'Unassigned') AS episode, id, state, updated_at "
                        "FROM job ORDER BY id").fetchall()
    job_map = {}
    for j in jobs:
        job_map.setdefault(j['episode'], []).append({'id': j['id'], 'state': j['state'], 'updated_at': j['updated_at']})
    out = []
    for ep in sorted(set(episodes) | set(job_map)):
        agg = _aggregate(episodes.get(ep, []))
        agg['by_stage_model'] = agg['by_stage_model'][:6]
        out.append({'episode': ep, 'jobs': job_map.get(ep, []), 'publications': publications(conn, ep), **agg})
    month = datetime.now(timezone.utc).strftime('%Y-%m')
    spent_month = sum(float(r['cost_idr'] or 0) for r in rows if (r['created_at'] or '').startswith(month))
    caps = _caps()
    return {'episodes': out, 'month': month, 'spent_month_idr': round(spent_month, 2),
            'caps': caps, 'db_updated_at': datetime.fromtimestamp(DB_PATH.stat().st_mtime, timezone.utc).isoformat()}


def episode(conn, code: str) -> dict:
    where = "j.episode_code IS NULL" if code == 'Unassigned' else "j.episode_code = ?"
    rows = conn.execute(_EVENTS + f' WHERE {where} ORDER BY u.id', () if code == 'Unassigned' else (code,)).fetchall()
    agg = _aggregate(rows)
    jobs = conn.execute(f"SELECT j.id, j.state, j.created_at, j.updated_at FROM job j WHERE {where} ORDER BY j.id",
                        () if code == 'Unassigned' else (code,)).fetchall()
    per_job = {}
    for r in rows:
        per_job[r['job_id']] = per_job.get(r['job_id'], 0.0) + float(r['cost_idr'] or 0)
    return {'episode': code, **agg,
            'jobs': [{**dict(j), 'cost_idr': round(per_job.get(j['id'], 0.0), 2)} for j in jobs],
            'publications': publications(conn, code),
            'caps': _caps()}


def route_get(handler) -> None:
    if getattr(handler, 'ws', None) == 'samudera':
        _err(handler, 403, 'Not available in samudera mode')
        return
    path = urlsplit(handler.path).path
    qs = {k: v[0] for k, v in parse_qs(urlsplit(handler.path).query).items()}
    conn = None
    try:
        conn = _conn()
        if conn is None:
            _ok(handler, {'episodes': [], 'empty': True, 'note': 'No Content Studio data yet on this machine.',
                          'caps': _caps(), 'spent_month_idr': 0})
            return
        if path == '/api/content-tracker/summary':
            _ok(handler, summary(conn))
        elif path == '/api/content-tracker/episode':
            code = (qs.get('code') or '').strip()
            if not code or len(code) > 40:
                _err(handler, 400, 'code is required')
                return
            _ok(handler, episode(conn, code))
        else:
            _err(handler, 404, 'Unknown content-tracker route')
    except sqlite3.Error as e:
        _err(handler, 500, f'content studio db: {e}')
    except Exception as e:  # pragma: no cover
        traceback.print_exc()
        _err(handler, 500, f'content tracker failed: {e}')
    finally:
        if conn is not None:
            conn.close()
