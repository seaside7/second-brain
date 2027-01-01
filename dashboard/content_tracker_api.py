"""Content Tracker API (personal only, owner only): cost breakdown per episode.

Read-only view over the AI Content Studio database
(`.agent/workspaces/personal/state/content_studio.db`, override with
STUDIO_DB_PATH). The production pipeline runs on the owner's Windows PC and
pushes a snapshot of this DB to the VPS (`studio.py sync-vps`); the dashboard
only reads it. Restricted roles never reach these routes (access.py is
deny-by-default) and samudera mode is refused.

GET /api/content-tracker/summary
GET /api/content-tracker/episode?code=EP001
GET /api/content-tracker/analytics?channel=all|yt_en|yt_id&episode=all|EP001  (phase F1, YouTube analytics)
"""
from __future__ import annotations

import json
import os
import sqlite3
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

REPO = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get('STUDIO_DB_PATH',
                              REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'content_studio.db'))
ANALYTICS_DB_PATH = Path(os.environ.get('ANALYTICS_DB_PATH',
                                        REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'analytics.db'))
SCRIPTS = REPO / '.agent' / 'skills' / 'content-studio' / 'scripts'
REFRESH_STAMP = REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'analytics_refresh.stamp'
REFRESH_LOG = REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'analytics_sync.log'
REFRESH_COOLDOWN_S = 600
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


def _analytics_conn():
    if not ANALYTICS_DB_PATH.exists():
        return None
    c = sqlite3.connect(f'file:{ANALYTICS_DB_PATH.as_posix()}?mode=ro', uri=True, timeout=5)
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


def _usd_idr() -> float:
    """USD to IDR rate used to show verified USD account totals in rupiah (read from token.env; never printed)."""
    try:
        for line in TOKEN_ENV.read_text(encoding='utf-8').splitlines():
            k, _, v = line.partition('=')
            if k.strip() == 'USD_IDR_RATE' and v.strip():
                return float(v.strip().strip('"\''))
    except (OSError, ValueError):
        pass
    return 16500.0


def _billing(conn) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute('SELECT provider, kind, amount_usd, as_of, source, note FROM provider_billing '
                                              'ORDER BY id').fetchall()]
    except sqlite3.Error:
        return []          # snapshot from before the billing table: shown as no verified invoice


def _live_privacy(video_ids: list[str]) -> dict:
    """Latest privacy status per video from the VPS analytics (YouTube Data API, read-only). Older than 36 h -> stale."""
    out = {}
    ac = _analytics_conn()
    if ac is None:
        return {'note': 'YouTube status not available on this server yet.', 'videos': out}
    try:
        for vid in video_ids:
            r = ac.execute('SELECT privacy, taken_at FROM yt_stats WHERE video_id=? ORDER BY taken_at DESC LIMIT 1',
                           (vid,)).fetchone()
            if r:
                try:
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(r['taken_at'])
                except (TypeError, ValueError):
                    age = None
                out[vid] = {'privacy': r['privacy'], 'taken_at': r['taken_at'],
                            'stale': age is None or age > timedelta(hours=36)}
    except sqlite3.Error:
        return {'note': 'YouTube status could not be read.', 'videos': out}
    finally:
        ac.close()
    return {'note': None, 'videos': out}


def _doc_titles(conn) -> dict:
    """English title from the approved episode Doc, read from the latest script artifact of each episode."""
    from cost_ledger import series_of
    out = {}
    try:
        rows = conn.execute("SELECT a.content, j.episode_code FROM artifact a JOIN job j ON j.id = a.job_id "
                            "WHERE a.kind='script' ORDER BY a.id").fetchall()
    except sqlite3.Error:
        return out
    for content, code in rows:
        try:
            d = json.loads(content)
            en = (d.get('languages') or {}).get('en', {}).get('title')
        except (ValueError, AttributeError, TypeError):
            continue
        if en and code:
            out[series_of(code)] = en          # later rows overwrite: the latest approved Doc version wins
    return out


def _series_title(series: str, units: list[str]) -> str | None:
    """English title from the episode plan (episodes/<CODE>/plan.json) of the first unit that has one."""
    for code in (units or []) + [series]:
        if not code or code == 'Unassigned':
            continue
        p = REPO / 'episodes' / code / 'plan.json'
        try:
            title = json.loads(p.read_text(encoding='utf-8')).get('title') or {}
            if title.get('en'):
                return title['en']
        except (OSError, ValueError):
            continue
    return None


def summary(conn) -> dict:
    from cost_ledger import build, series_of, _wib
    usage = [dict(r) for r in conn.execute(_EVENTS + ' ORDER BY u.id').fetchall()]
    jobs = [dict(j) for j in conn.execute('SELECT id, COALESCE(episode_code,\'Unassigned\') AS episode_code, state, '
                                          'budget_cap_idr FROM job ORDER BY id').fetchall()]
    pubs = publications(conn)
    vids = [p['video_id'] for p in pubs if p.get('video_id')]
    live = _live_privacy(vids)
    for p in pubs:
        lp = live['videos'].get(p.get('video_id'))
        p['privacy_live'] = lp['privacy'] if lp else None
        p['privacy_live_at'] = _wib(lp['taken_at']) if lp else None
        p['privacy_live_stale'] = lp['stale'] if lp else None
    pubs_by_series = {}
    for p in pubs:
        pubs_by_series.setdefault(series_of(p['episode']), []).append(p)
    db_updated = datetime.fromtimestamp(DB_PATH.stat().st_mtime, timezone.utc).isoformat()
    caps = _caps()
    data = build(usage, jobs, _billing(conn), pubs_by_series, live, caps, _usd_idr(),
                 db_updated_at=db_updated)
    docs = _doc_titles(conn)
    for s in data['series']:
        s['title'] = _series_title(s['series'], s.get('units') or []) or docs.get(s['series'])
    data['caps'] = caps
    data['spent_month_idr'] = data['month_estimated_idr']
    data['db_updated_at'] = db_updated
    data['live_privacy_checked_note'] = live.get('note')
    return data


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


YPP_DEFAULTS = {'YPP_SUBSCRIBERS_MIN': 1000.0, 'YPP_WATCH_HOURS_MIN': 4000.0, 'YPP_WATCH_WINDOW_DAYS': 365.0,
                'YPP_POLICY_LABEL': 'Current published thresholds (checked 2026-12-31)'}
MANUAL_LABELS = {'qualified_views': 'Qualified views (Earn tab)', 'watch_hours_12m': 'Watch hours, 12 months (Earn tab)',
                 'subscribers': 'Subscribers (YouTube Studio)'}
ANALYTICS_LIVE = ('uploaded', 'verified')


def _ypp() -> dict:
    """YPP reference thresholds from token.env (YPP_*), read like the budget caps. Never secrets."""
    cfg = dict(YPP_DEFAULTS)
    try:
        for line in TOKEN_ENV.read_text(encoding='utf-8').splitlines():
            k, _, v = line.partition('=')
            k = k.strip()
            if k in cfg and v.strip():
                cfg[k] = v.strip().strip('"\'') if k == 'YPP_POLICY_LABEL' else float(v.strip().strip('"\''))
    except (OSError, ValueError):
        pass
    return {'subscribers_min': cfg['YPP_SUBSCRIBERS_MIN'], 'watch_hours_min': cfg['YPP_WATCH_HOURS_MIN'],
            'window_days': int(cfg['YPP_WATCH_WINDOW_DAYS']), 'label': cfg['YPP_POLICY_LABEL']}


def _env_number(name: str, default: float) -> float:
    """One numeric setting from token.env (never secrets); falls back to the default."""
    try:
        for line in TOKEN_ENV.read_text(encoding='utf-8').splitlines():
            k, _, v = line.partition('=')
            if k.strip() == name and v.strip():
                return float(v.strip().strip('"\''))
    except (OSError, ValueError):
        pass
    return default


def _metrics(rows) -> dict:
    return {r['metric']: r['value'] for r in rows}


def _report_rows(conn, channel_key, video_id, report):
    if video_id is None:
        return conn.execute('SELECT dim_value, metric, value, window_start, window_end, fetched_at FROM yt_report '
                            'WHERE channel_key=? AND video_id IS NULL AND report=?', (channel_key, report)).fetchall()
    return conn.execute('SELECT dim_value, metric, value, window_start, window_end, fetched_at FROM yt_report '
                        'WHERE channel_key=? AND video_id=? AND report=?', (channel_key, video_id, report)).fetchall()


def _video_block(conn, v) -> dict:
    vid = v['video_id']
    stats = conn.execute('SELECT views, likes, comments, privacy, taken_at FROM yt_stats WHERE video_id=? '
                         'ORDER BY taken_at DESC LIMIT 1', (vid,)).fetchone()
    totals = _report_rows(conn, v['channel_key'], vid, 'totals')
    tot = _metrics(totals)
    window = (totals[0]['window_start'], totals[0]['window_end']) if totals else (None, None)
    daily = {}
    for r in _report_rows(conn, v['channel_key'], vid, 'daily'):
        daily.setdefault(r['dim_value'], {})[r['metric']] = r['value']
    countries, traffic = {}, {}
    for rep, bucket in (('country', countries), ('traffic', traffic)):
        for r in _report_rows(conn, v['channel_key'], vid, rep):
            bucket.setdefault(r['dim_value'], {})[r['metric']] = r['value']
    retention = []
    for r in _report_rows(conn, v['channel_key'], vid, 'retention'):
        if r['metric'] != 'audienceWatchRatio':
            continue
        try:
            retention.append((float(r['dim_value']), r['value']))   # elapsedVideoTimeRatio: 0..1
        except (TypeError, ValueError):
            continue
    retention.sort()
    fetched = [r['fetched_at'] for r in _report_rows(conn, v['channel_key'], vid, 'totals')]
    return {
        'episode': v['episode'], 'language': v['language'], 'channel_key': v['channel_key'], 'channel': v['channel'],
        'video_id': vid, 'link': f'https://youtu.be/{vid}', 'studio': f'https://studio.youtube.com/video/{vid}/analytics',
        'privacy_api': stats['privacy'] if stats else None,
        'stats': dict(stats) if stats else None,
        'totals': tot, 'window': {'start': window[0], 'end': window[1]},
        'daily': [{'day': d, **vals} for d, vals in sorted(daily.items())],
        'countries': sorted(({'country': k, **v2} for k, v2 in countries.items()),
                            key=lambda x: -(x.get('views') or 0))[:10],
        'traffic': sorted(({'source': k, **v2} for k, v2 in traffic.items()), key=lambda x: -(x.get('views') or 0)),
        'retention': [{'ratio': a, 'watch': b} for a, b in retention],
        'fetched_at': max(fetched) if fetched else None,
    }


def _channel_block(conn, key: str, name: str) -> dict:
    manual = {}
    for r in conn.execute('SELECT metric, value, as_of, note, entered_at FROM yt_manual WHERE channel_key=? '
                          'ORDER BY id DESC', (key,)):
        manual.setdefault(r['metric'], dict(r))            # newest first: keep the latest per metric
    daily = {}
    for r in _report_rows(conn, key, None, 'channel_daily'):
        daily.setdefault(r['dim_value'], {})[r['metric']] = r['value']
    ypp_rows = _report_rows(conn, key, None, 'channel_ypp_window')
    ypp = _metrics(ypp_rows)
    return {
        'channel_key': key, 'name': name,
        'totals': _metrics(_report_rows(conn, key, None, 'channel_totals')),
        'daily': [{'day': d, **vals} for d, vals in sorted(daily.items())],
        'ypp_window': {'api': ypp, 'start': ypp_rows[0]['window_start'] if ypp_rows else None,
                       'end': ypp_rows[0]['window_end'] if ypp_rows else None},
        'manual': {m: {**manual[m], 'label': MANUAL_LABELS.get(m, m)} for m in manual},
    }


def _freshness(conn) -> dict:
    out = {}
    for r in conn.execute("SELECT kind, channel_key, finished_at, status FROM yt_sync_run WHERE id IN "
                          "(SELECT MAX(id) FROM yt_sync_run WHERE kind IN ('stats','reports') GROUP BY kind, channel_key)"):
        out.setdefault(r['kind'], []).append(dict(r))
    last_stats = conn.execute('SELECT MAX(taken_at) FROM yt_stats').fetchone()[0]
    return {'runs': out, 'stats_taken_at': last_stats}


def _conn_has_events(conn) -> bool:
    try:
        conn.execute('SELECT 1 FROM usage_event LIMIT 1')
        return True
    except sqlite3.Error:
        return False


def analytics(conn, channel: str | None, episode: str | None, cost_conn=None) -> dict:
    """Phase F1 YouTube analytics for the owner. Values are shown as the API reports them; manual figures carry their
    as-of date; nothing here is a derived YouTube metric. Costs come from the production ledger, not YouTube."""
    chans = [dict(r) for r in conn.execute('SELECT key, display_name, language, external_id FROM channel ORDER BY key')]
    names = {c['key']: c['display_name'] for c in chans}
    base = ("SELECT p.episode, p.language, p.channel_key, p.video_id, c.display_name AS channel FROM publication p "
            "LEFT JOIN channel c ON c.key=p.channel_key WHERE p.video_id IS NOT NULL AND p.state IN ('uploaded','verified')")
    all_vids = [dict(r) for r in conn.execute(base + ' ORDER BY p.id')]
    sel = [v for v in all_vids if (channel in (None, '', 'all') or v['channel_key'] == channel)
           and (episode in (None, '', 'all') or v['episode'] == episode)]
    chan_keys = sorted({v['channel_key'] for v in sel}) if channel in (None, '', 'all') else [channel]
    cost_rows = (cost_conn or conn).execute(_EVENTS + ' ORDER BY u.id').fetchall() if (cost_conn or _conn_has_events(conn)) else []
    costs = {}
    for ep in sorted({v['episode'] for v in sel} if episode in (None, '', 'all') else {episode}):
        costs[ep] = _aggregate([r for r in cost_rows if r['episode'] == ep])
        costs[ep].pop('by_stage_model', None)
    return {
        'channels': [{'key': c['key'], 'name': c['display_name'], 'language': c['language']} for c in chans],
        'episodes': sorted({v['episode'] for v in all_vids}),
        'filter': {'channel': channel or 'all', 'episode': episode or 'all'},
        'videos': [_video_block(conn, v) for v in sel],
        'channels_detail': [_channel_block(conn, k, names.get(k, k)) for k in chan_keys if k in names],
        'ypp': _ypp(),
        'retention_days': _env_number('YT_API_RETENTION_DAYS', 400),      # same default as config.py
        'raw_stats_days': _env_number('YT_STATS_RAW_DAYS', 30),
        'costs': costs,
        'freshness': _freshness(conn),
        'attribution': {
            'statistics': 'YouTube Data API, every 6 hours (views, likes, comments, privacy).',
            'reports': 'YouTube Analytics API, daily at 06:00 WIB; daily series re-pulls the last 7 days; data ends 2 days before.',
            'manual': 'Typed by the owner from YouTube Studio (Earn tab or Studio), with the date shown there.',
            'costs': 'Production cost from the content studio ledger (provider usage priced in config). Not YouTube data.',
        },
        'db_updated_at': datetime.fromtimestamp(DB_PATH.stat().st_mtime, timezone.utc).isoformat(),
    }


def monetization(conn, today=None) -> dict:
    """Monetization progress per channel (phase F1). Official owner-entered values win over API estimates; every
    figure carries its source. Config: config/youtube_monetization.json (effective-dated)."""
    import monetization as M
    from datetime import date as _date
    cfg = M.load_config()
    today = today or datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=7))).date()
    fresh = _freshness(conn)
    report_finished = {r['channel_key']: r['finished_at'] for r in conn.execute(
        "SELECT channel_key, MAX(finished_at) AS finished_at FROM yt_sync_run WHERE kind='reports' AND status IN ('ok','partial') "
        "GROUP BY channel_key")}
    channels = []
    for ch in conn.execute('SELECT key, display_name, language FROM channel ORDER BY key'):
        key = ch['key']
        manual = {}
        for r in conn.execute('SELECT metric, value, as_of FROM yt_manual WHERE channel_key=? ORDER BY id DESC', (key,)):
            manual.setdefault(r['metric'], {'value': r['value'], 'as_of': r['as_of']})
        api, history = {}, {}
        for r in conn.execute('SELECT metric, value, taken_at FROM yt_snapshot WHERE channel_key=? AND id IN '
                              '(SELECT MAX(id) FROM yt_snapshot WHERE channel_key=? GROUP BY metric)', (key, key)):
            api[r['metric']] = {'value': r['value'], 'taken_at': r['taken_at']}
        per_day = {}
        for r in conn.execute('SELECT metric, value, substr(taken_at,1,10) AS day FROM yt_snapshot WHERE channel_key=? '
                              'AND taken_at >= ? ORDER BY taken_at', (key, (today - timedelta(days=30)).isoformat())):
            per_day.setdefault(r['metric'], {})[r['day']] = r['value']           # last value of each day
        for metric, days in per_day.items():
            history[metric] = [(_date.fromisoformat(d), v) for d, v in sorted(days.items())]
        uploads = []
        for r in conn.execute('SELECT published_at, duration_s, views, classification FROM yt_upload WHERE channel_key=?', (key,)):
            uploads.append({'published_at': _date.fromisoformat(r['published_at'][:10]) if r['published_at'] else None,
                            'duration_s': r['duration_s'], 'views': r['views'], 'classification': r['classification']})
        evaluation = M.evaluate_channel(cfg, today, manual, api, history)
        ext = conn.execute('SELECT external_id FROM channel WHERE key=?', (key,)).fetchone()[0]
        history_rows = [dict(r) for r in conn.execute(
            'SELECT metric, value, as_of, note, entered_at FROM yt_manual WHERE channel_key=? ORDER BY id DESC LIMIT 20', (key,))]
        auth = {r['channel_key']: r['at'] for r in conn.execute(
            "SELECT channel_key, MAX(finished_at) AS at FROM yt_sync_run WHERE kind='auth_check' AND status='ok' GROUP BY channel_key")}
        failures = [dict(r) for r in conn.execute(
            "SELECT kind, status, finished_at FROM yt_sync_run WHERE channel_key=? AND status NOT IN ('ok','running') "
            "ORDER BY id DESC LIMIT 5", (key,))]
        channels.append({'key': key, 'name': ch['display_name'], 'language': ch['language'], **evaluation,
                         'earn_url': (cfg.get('earn_page') or {}).get('url_pattern', '').format(channel_id=ext) if ext else None,
                         'earn_url_verified': bool((cfg.get('earn_page') or {}).get('verified')),
                         'manual_history': history_rows,
                         'last_authorization_check': auth.get(key),
                         'recent_failures': failures,
                         'strategy': M.strategy(uploads, cfg, today),
                         'last_sync': {'statistics': fresh['stats_taken_at'], 'reports': report_finished.get(key)}})
    return {'as_of_day': today.isoformat(), 'config': {'last_checked': cfg.get('last_checked'),
                                                       'strategy_targets': cfg.get('strategy_targets'),
                                                       'note': cfg.get('_about')},
            'channels': channels}


GEO_CONFIG = REPO / 'config' / 'youtube_geography.json'


def geography(conn, channel: str, video: str, period: int) -> dict:
    """Audience countries from the latest snapshot per scope, plus raw history. No shares or changes are computed
    here while derived metrics are off (config/youtube_monetization.json compliance.derived_stats_enabled)."""
    cfg = json.loads(GEO_CONFIG.read_text(encoding='utf-8'))
    mon = json.loads((REPO / 'config' / 'youtube_monetization.json').read_text(encoding='utf-8'))
    derived_ok = bool(mon.get('compliance', {}).get('derived_stats_enabled'))
    chans = [r['key'] for r in conn.execute("SELECT key FROM channel WHERE platform='youtube' ORDER BY key")]
    if channel in chans:
        chans = [channel]
    scopes = []
    for key in chans:
        if video in ('', 'all', None):
            vids = [None]
        else:
            vids = [video] if conn.execute('SELECT 1 FROM yt_geo WHERE channel_key=? AND video_id=? LIMIT 1', (key, video)).fetchone() \
                else []
        for vid in vids:
            scopes.append((key, vid))
    out = []
    for key, vid in scopes:
        cond, params = ('channel_key=? AND video_id IS NULL', (key,)) if vid is None else ('channel_key=? AND video_id=?', (key, vid))
        latest = conn.execute(f"SELECT MAX(window_end) AS we FROM yt_geo WHERE {cond} AND period_days=?", params + (period,)).fetchone()['we']
        status_rows = []
        countries = []
        if latest:
            status_rows = [dict(r) for r in conn.execute(
                f"SELECT status, detail, fetched_at FROM yt_geo WHERE {cond} AND period_days=? AND window_end=? AND country IS NULL "
                "ORDER BY id DESC LIMIT 1", params + (period, latest))]
            countries = [dict(r) for r in conn.execute(
                f"SELECT country, views, watch_minutes, avg_view_duration FROM yt_geo WHERE {cond} AND period_days=? AND window_end=? "
                "AND country IS NOT NULL ORDER BY views DESC", params + (period, latest))]
        hist_dates = [r['we'] for r in conn.execute(
            f"SELECT DISTINCT window_end AS we FROM yt_geo WHERE {cond} AND period_days=? AND country IS NOT NULL "
            "ORDER BY window_end DESC LIMIT ?", params + (period, cfg.get('history_snapshots', 10)))]
        history = {}
        for r in conn.execute(f"SELECT window_end AS we, country, views FROM yt_geo WHERE {cond} AND period_days=? AND country IS NOT NULL "
                              f"AND window_end IN ({','.join('?' for _ in hist_dates) or 'NULL'})", params + (period,) + tuple(hist_dates)):
            history.setdefault(r['country'], {})[r['we']] = r['views']
        total_views = sum(c['views'] or 0 for c in countries)
        for c in countries:
            share = (c['views'] / total_views) if (derived_ok and total_views and c['views'] is not None) else None
            c['share'] = share
        out.append({
            'channel_key': key, 'video_id': vid, 'period_days': period, 'window_end': latest,
            'status': status_rows[0]['status'] if status_rows else 'no_data',
            'status_detail': status_rows[0]['detail'] if status_rows else 'not synced yet',
            'fetched_at': status_rows[0]['fetched_at'] if status_rows else None,
            'countries': countries, 'returned_views_total': total_views,
            'highlight': cfg['highlight'].get(key, {}), 'history_dates': list(reversed(hist_dates)),
            'history': history, 'derived_enabled': derived_ok,
            'note': 'Countries YouTube omits (privacy or small samples) are not shown and not estimated.',
        })
    return {'periods': cfg.get('periods_days', [7, 28, 90]), 'scopes': out}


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
        elif path == '/api/content-tracker/monetization':
            ac = _analytics_conn()
            if ac is None:
                _ok(handler, {'empty': True, 'note': 'Analytics database not on this server yet.', 'channels': []})
                return
            try:
                _ok(handler, monetization(ac))
            finally:
                ac.close()
        elif path == '/api/content-tracker/analytics':
            ac = _analytics_conn()
            if ac is None:
                _ok(handler, {'empty': True, 'note': 'Analytics database not on this server yet.', 'videos': [],
                              'channels_detail': [], 'costs': {}})
                return
            try:
                _ok(handler, analytics(ac, (qs.get('channel') or 'all').strip(), (qs.get('episode') or 'all').strip(),
                                       cost_conn=conn))
            finally:
                ac.close()
        elif path == '/api/content-tracker/geo':
            ac = _analytics_conn()
            if ac is None:
                _ok(handler, {'periods': [7, 28, 90], 'scopes': [], 'empty': True})
                return
            try:
                period = int(qs.get('period') or 28)
                if period not in (7, 28, 90):
                    _err(handler, 400, 'period must be 7, 28 or 90')
                    return
                _ok(handler, geography(ac, (qs.get('channel') or 'all').strip(), (qs.get('video') or 'all').strip(), period))
            finally:
                ac.close()
        elif path == '/api/content-tracker/manual-history':
            ac = _analytics_conn()
            rows = [] if ac is None else [dict(r) for r in ac.execute(
                'SELECT id, channel_key, metric, value, as_of, note, entered_at FROM yt_manual '
                'WHERE channel_key=? ORDER BY id DESC LIMIT 200', ((qs.get('channel') or 'yt_en'),))]
            if ac is not None:
                ac.close()
            _ok(handler, {'history': rows})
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


def route_post(handler) -> None:
    """Owner-only writes: official YPP figures (manual history is kept) and a manual analytics refresh."""
    import json as _json
    from datetime import timedelta as _td
    if getattr(handler, 'ws', None) == 'samudera' or getattr(handler, 'role', 'owner') != 'owner':
        _err(handler, 403, 'Owner only')
        return
    path = urlsplit(handler.path).path
    body = handler._read_json_body()
    try:
        if path == '/api/content-tracker/manual':
            import sys as _sys
            if str(SCRIPTS) not in _sys.path:
                _sys.path.insert(0, str(SCRIPTS))
            import analytics as A
            import schema
            ch = str(body.get('channel') or '')
            metric = str(body.get('metric') or '')
            if metric not in A.MANUAL_METRICS:
                _err(handler, 400, 'unknown metric')
                return
            try:
                value = float(body.get('value'))
            except (TypeError, ValueError):
                _err(handler, 400, 'value must be a number')
                return
            conn = schema.open_db(ANALYTICS_DB_PATH)
            try:
                A.manual_set(conn, ch, metric, value, str(body.get('as_of') or ''), str(body.get('note') or '')[:300] or None)
            except ValueError as e:
                _err(handler, 400, str(e))
                return
            finally:
                conn.close()
            _ok(handler, {'saved': True, 'channel': ch, 'metric': metric})
        elif path == '/api/content-tracker/refresh':
            now = datetime.now(timezone.utc)
            last = REFRESH_STAMP.stat().st_mtime if REFRESH_STAMP.exists() else 0
            if now.timestamp() - last < REFRESH_COOLDOWN_S:
                _err(handler, 429, 'A refresh ran recently; try again in a few minutes.')
                return
            import subprocess as _sp
            REFRESH_STAMP.parent.mkdir(parents=True, exist_ok=True)
            REFRESH_STAMP.write_text(now.isoformat(), encoding='utf-8')
            with open(REFRESH_LOG, 'a', encoding='utf-8') as log:
                log.write(f'{now.isoformat()} manual refresh requested by owner\n')
            _sp.Popen([_sys_executable(), str(SCRIPTS / 'analytics_vps.py'), 'sync-all'], cwd=str(REPO),
                      stdout=open(REFRESH_LOG, 'a', encoding='utf-8'), stderr=_sp.STDOUT, start_new_session=True)
            _ok(handler, {'started': True, 'at': now.isoformat()})
        else:
            _err(handler, 404, 'Unknown content-tracker route')
    except Exception as e:  # pragma: no cover
        traceback.print_exc()
        _err(handler, 500, f'content tracker write failed: {e}')


def _sys_executable() -> str:
    import sys as _sys
    return _sys.executable
