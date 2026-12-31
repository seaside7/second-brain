"""AI Content Studio - YouTube analytics, Phase F1 (read-only, owner PC is the only writer).

Sources (both free, read-only, no paid AI):
- YouTube Data API `videos.list` (statistics, status): every 6 hours -> yt_stats.
- YouTube Analytics API `reports.query`: daily 06:00 WIB -> yt_report. Totals per video, a daily series
  with a 7-day re-pull window, audience geography, traffic sources, audience retention curve, and channel totals.
- Owner-entered Earn-tab figures (qualified views, watch hours, subscribers) -> yt_manual. These are not
  API data; they are typed in from YouTube Studio with an "as of" date.

Policy guardrails (YouTube API Services Developer Policies):
- No derived metrics are computed from API data here: the dashboard shows API values as reported.
- API-derived rows are kept for YT_API_RETENTION_DAYS (default 30) and purged when a channel's token is revoked.
- Monetary scope (estimated revenue) is NOT requested here; that is phase F2.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import config
import schema
import youtube as Y

WIB = timezone(timedelta(hours=7))        # Asia/Jakarta has no DST: a fixed offset is exact
DATA_LAG_DAYS = 2                         # Analytics data is finalised ~2-3 days late; never request today
REPORT_WINDOW_DAYS = 7                    # daily series re-pulled each run
YPP_WINDOW_DAYS = 365

TOTAL_METRICS = ['views', 'estimatedMinutesWatched', 'averageViewDuration', 'averageViewPercentage',
                 'engagedViews', 'likes', 'comments', 'shares', 'subscribersGained', 'subscribersLost']
MANUAL_METRICS = {
    'qualified_views': 'Qualified views (Earn tab, 12 months)',
    'watch_hours_12m': 'Watch hours (Earn tab, 12 months)',
    'subscribers': 'Subscribers (YouTube Studio)',
    'shorts_qualified_views_90d': 'Qualified Shorts views, 90 days (Earn tab)',
    'ypp_status': 'YPP application status (0 not applied, 1 applied, 2 approved, 3 monetized, 4 rejected)',
}
YPP_STATUS_CODES = {0, 1, 2, 3, 4}
UPLOAD_WINDOW_DAYS = 30            # per-video rows kept for cadence/type; counts over 90 days are stored as aggregates
LIVE_STATES = ('uploaded', 'verified')


def wib_today() -> datetime:
    return datetime.now(WIB)


def _date(s: str | None):
    return datetime.strptime(s, '%Y-%m-%d').date() if s else None


def _ts() -> str:
    return schema.now()


# ── run log ─────────────────────────────────────────────────────────────
def _start(conn, kind: str, channel_key: str | None) -> int:
    cur = conn.execute('INSERT INTO yt_sync_run(kind, channel_key, started_at, status) VALUES (?,?,?,?)',
                       (kind, channel_key, _ts(), 'running'))
    return cur.lastrowid


def _finish(conn, run_id: int, status: str, detail=None) -> None:
    txt = config.redact(json.dumps(detail, ensure_ascii=False, default=str)) if detail is not None else None
    conn.execute('UPDATE yt_sync_run SET finished_at=?, status=?, detail=? WHERE id=?',
                 (_ts(), status, txt, run_id))


def _live_videos(conn) -> dict[str, list[str]]:
    """channel_key -> video ids that are live on YouTube (from our own upload records)."""
    out: dict[str, list[str]] = {}
    for r in conn.execute("SELECT channel_key, video_id FROM publication "
                          "WHERE video_id IS NOT NULL AND state IN ('uploaded','verified') ORDER BY id"):
        ids = out.setdefault(r['channel_key'], [])
        if r['video_id'] not in ids:
            ids.append(r['video_id'])
    return out


def _http_detail(e) -> dict:
    status = getattr(getattr(e, 'resp', None), 'status', None)
    body = getattr(e, 'content', b'') or b''
    if isinstance(body, bytes):
        body = body.decode('utf-8', 'replace')
    return {'http_status': status, 'message': config.redact(str(body))[:200]}


# ── purge + retention ───────────────────────────────────────────────────
def purge_channel(conn, channel_key: str, reason: str) -> dict:
    """Delete every API-derived row for a channel (statistics and reports). Manual figures and upload records stay."""
    run = _start(conn, 'purge', channel_key)
    n_stats = conn.execute('DELETE FROM yt_stats WHERE channel_key=?', (channel_key,)).rowcount
    n_rep = conn.execute('DELETE FROM yt_report WHERE channel_key=?', (channel_key,)).rowcount
    n_snap = conn.execute('DELETE FROM yt_snapshot WHERE channel_key=?', (channel_key,)).rowcount
    conn.execute('DELETE FROM yt_geo WHERE channel_key=?', (channel_key,))
    n_up = conn.execute('DELETE FROM yt_upload WHERE channel_key=?', (channel_key,)).rowcount
    detail = {'reason': reason, 'stats_rows': n_stats, 'report_rows': n_rep, 'snapshot_rows': n_snap, 'upload_rows': n_up}
    _finish(conn, run, 'ok', detail)
    return detail


def prune(conn, *, days: int | None = None, now_utc: datetime | None = None) -> dict:
    """Retention: raw six-hourly statistics after YT_STATS_RAW_DAYS; daily aggregates and snapshots after
    YT_API_RETENTION_DAYS (400 by default). Upload rows are already limited to 30 days."""
    now_utc = now_utc or datetime.now(timezone.utc)
    raw_days = config.get_int('YT_STATS_RAW_DAYS')
    keep_days = days if days is not None else config.get_int('YT_API_RETENTION_DAYS')
    raw_cut = (now_utc - timedelta(days=raw_days)).replace(microsecond=0).isoformat()
    keep_cut = (now_utc - timedelta(days=keep_days)).replace(microsecond=0).isoformat()
    run = _start(conn, 'prune', None)
    n_stats = conn.execute('DELETE FROM yt_stats WHERE taken_at < ?', (raw_cut,)).rowcount
    n_rep = conn.execute('DELETE FROM yt_report WHERE fetched_at < ?', (keep_cut,)).rowcount
    n_snap = conn.execute('DELETE FROM yt_snapshot WHERE taken_at < ?', (keep_cut,)).rowcount
    n_up = conn.execute('DELETE FROM yt_upload WHERE fetched_at < ?', (raw_cut,)).rowcount
    n_geo = conn.execute('DELETE FROM yt_geo WHERE fetched_at < ?', (keep_cut,)).rowcount
    detail = {'raw_days': raw_days, 'retention_days': keep_days, 'stats_rows': n_stats, 'report_rows': n_rep,
              'snapshot_rows': n_snap, 'upload_rows': n_up, 'geo_rows': n_geo}
    _finish(conn, run, 'ok', detail)
    return detail


def authorization_check(conn, *, cred_factory=None) -> dict:
    """Every channel's read-only authorization is re-verified (refresh + channels.list) at least every
    YT_AUTH_RECHECK_DAYS. A refused refresh token means the user revoked access: the channel's API data is purged."""
    out = {}
    for ch in conn.execute("SELECT key FROM channel WHERE platform='youtube' ORDER BY key").fetchall():
        key = ch['key']
        run = _start(conn, 'auth_check', key)
        try:
            creds = cred_factory(key) if cred_factory else Y.analytics_credentials(key)
            from googleapiclient.discovery import build
            items = build('youtube', 'v3', credentials=creds, cache_discovery=False).channels().list(
                part='id', mine=True).execute().get('items', [])
            stored = conn.execute('SELECT external_id FROM channel WHERE key=?', (key,)).fetchone()[0]
            if not items or items[0]['id'] != stored:
                raise Y.AuthError(f'authorized channel does not match the stored channel for {key}')
            _finish(conn, run, 'ok', {'verified_channel': stored, 'scopes': list(creds.scopes or [])})
            out[key] = 'ok'
        except Y.AuthError as e:
            status = 'auth_revoked' if e.revoked else 'failed'
            _finish(conn, run, status, {'error': config.redact(str(e))[:200]})
            if e.revoked:
                purge_channel(conn, key, 'authorization revoked (found at the 30-day check)')
            out[key] = status
        except Exception as e:  # noqa: BLE001
            _finish(conn, run, 'failed', {'error': config.redact(f'{type(e).__name__}: {e}')[:200]})
            out[key] = 'failed'
    return out


def last_authorization_check(conn) -> dict:
    """channel -> timestamp of the last successful authorization check (drives the 30-day rule and the dashboard)."""
    rows = conn.execute("SELECT channel_key, MAX(finished_at) AS at FROM yt_sync_run WHERE kind='auth_check' AND status='ok' "
                        "GROUP BY channel_key").fetchall()
    return {r['channel_key']: r['at'] for r in rows}


def deleted_video_check(conn, *, svc_factory=None) -> dict:
    """Videos we track that YouTube no longer returns are deleted: their API-derived rows are purged (policy III.E.4.g).
    Our own production record (publication) is kept as it is."""
    out = {}
    for key, ids in _live_videos(conn).items():
        run = _start(conn, 'deleted_check', key)
        try:
            svc = svc_factory(key) if svc_factory else _analytics_yt(key)
            found = set()
            for i in range(0, len(ids), 50):
                resp = svc.videos().list(part='id', id=','.join(ids[i:i + 50])).execute()
                found |= {it['id'] for it in resp.get('items', [])}
            gone = sorted(set(ids) - found)
            for vid in gone:
                for t in ('yt_stats', 'yt_report', 'yt_upload', 'yt_geo'):
                    conn.execute(f'DELETE FROM {t} WHERE video_id=?', (vid,))
            _finish(conn, run, 'ok', {'checked': len(ids), 'deleted_on_youtube': gone})
            out[key] = {'checked': len(ids), 'deleted': len(gone)}
        except Y.AuthError as e:
            _finish(conn, run, 'auth_revoked' if e.revoked else 'failed', {'error': str(e)})
            out[key] = 'auth'
        except Exception as e:  # noqa: BLE001
            _finish(conn, run, 'failed', {'error': config.redact(f'{type(e).__name__}: {e}')[:200]})
            out[key] = 'failed'
    return out


EXPORT_TABLES = ('yt_stats', 'yt_report', 'yt_snapshot', 'yt_upload', 'yt_manual', 'yt_sync_run', 'yt_geo')


def export_yt(conn) -> dict:
    """Every analytics row (no tokens, no media, no production data). Used once to carry existing records to the VPS."""
    out = {}
    for t in EXPORT_TABLES:
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info({t})')]
        out[t] = [dict(zip(cols, r)) for r in conn.execute(f'SELECT * FROM {t} ORDER BY rowid')]
    return out


def import_yt(conn, data: dict) -> dict:
    """Append exported analytics rows. Refuses to import the same export twice (fingerprint in the run log)."""
    import hashlib
    import json as _json
    fp = hashlib.sha256(_json.dumps(data, sort_keys=True, default=str).encode('utf-8')).hexdigest()
    if conn.execute("SELECT 1 FROM yt_sync_run WHERE kind='import' AND detail LIKE ?", (f'%{fp}%',)).fetchone():
        return {'skipped': 'this export was already imported', 'fingerprint': fp[:12]}
    counts = {}
    for t in EXPORT_TABLES:
        rows = data.get(t) or []
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info({t})') if r[1] != 'id']
        for row in rows:
            conn.execute(f'INSERT INTO {t} ({",".join(cols)}) VALUES ({",".join("?" for _ in cols)})',
                         [row.get(c) for c in cols])
        counts[t] = len(rows)
    _finish(conn, _start(conn, 'import', None), 'ok', {'fingerprint': fp, 'counts': counts})
    return {'imported': counts, 'fingerprint': fp[:12]}


def import_registry(conn, data: dict) -> dict:
    """Replace our video list and channel IDs from the PC's production record. Analytics rows are never touched."""
    conn.execute('DELETE FROM publication')
    cols = [r[1] for r in conn.execute('PRAGMA table_info(publication)') if r[1] != 'id']
    for row in data.get('publication') or []:
        conn.execute(f'INSERT INTO publication ({",".join(cols)}) VALUES ({",".join("?" for _ in cols)})',
                     [row.get(c) for c in cols])
    for ch in data.get('channel') or []:
        conn.execute('UPDATE channel SET external_id=?, handle=COALESCE(?, handle) WHERE key=?',
                     (ch.get('external_id'), ch.get('handle'), ch['key']))
    return {'publications': len(data.get('publication') or []), 'channels': len(data.get('channel') or [])}


# ── statistics (Data API, every 6 hours) ────────────────────────────────
def sync_stats(conn, *, svc_factory=None) -> dict:
    results = {}
    for key, ids in _live_videos(conn).items():
        run = _start(conn, 'stats', key)
        try:
            svc = svc_factory(key) if svc_factory else _analytics_yt(key)
            _assert_analytics_channel(conn, svc, key)
            try:
                channel_overview(conn, key, svc)                      # subscribers, uploads (90-day count, 30-day rows)
            except Exception as e:  # noqa: BLE001 - overview is additive; the video statistics still sync
                _finish(conn, _start(conn, 'overview', key), 'failed', {'error': config.redact(f'{type(e).__name__}: {e}')[:300]})
            items = []
            for i in range(0, len(ids), 50):
                resp = svc.videos().list(part='statistics,status,snippet', id=','.join(ids[i:i + 50])).execute()
                items.extend(resp.get('items', []))
            taken = _ts()
            for it in items:
                st, status, sn = it.get('statistics', {}), it.get('status', {}), it.get('snippet', {})
                conn.execute('INSERT INTO yt_stats(channel_key, video_id, taken_at, views, likes, comments, privacy, published_at) '
                             'VALUES (?,?,?,?,?,?,?,?)',
                             (key, it['id'], taken, _int(st.get('viewCount')), _int(st.get('likeCount')),
                              _int(st.get('commentCount')), status.get('privacyStatus'), sn.get('publishedAt')))
            missing = sorted(set(ids) - {it['id'] for it in items})
            status = 'partial' if missing else 'ok'
            _finish(conn, run, status, {'videos': len(items), 'missing_from_api': missing})
            results[key] = status
        except Y.AuthError as e:
            status = 'auth_revoked' if e.revoked else 'failed'
            _finish(conn, run, status, {'error': str(e)})
            if e.revoked:
                purge_channel(conn, key, 'refresh token revoked or expired (invalid_grant)')
            results[key] = status
        except Exception as e:  # noqa: BLE001 - one channel failing must not stop the other
            _finish(conn, run, 'failed', {'error': config.redact(f'{type(e).__name__}: {e}')[:300]})
            results[key] = 'failed'
    return results


def _analytics_yt(key: str):
    from googleapiclient.discovery import build
    return build('youtube', 'v3', credentials=Y.analytics_credentials(key), cache_discovery=False)


def _assert_analytics_channel(conn, svc, key: str) -> str:
    stored = conn.execute('SELECT external_id FROM channel WHERE key=?', (key,)).fetchone()[0]
    items = svc.channels().list(part='id', mine=True).execute().get('items', [])
    actual = items[0]['id'] if items else None
    if not stored or actual != stored:
        raise Y.AuthError(f'Cross-channel guard: analytics token for {key} is channel {actual}, expected {stored}.')
    return actual


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ── Analytics reports (daily 06:00 WIB) ─────────────────────────────────
def _query(an, *, start: str, end: str, metrics, dims=None, filters=None, sort=None, max_results=None):
    params = {'ids': 'channel==MINE', 'startDate': start, 'endDate': end, 'metrics': ','.join(metrics)}
    if dims:
        params['dimensions'] = dims
    if filters:
        params['filters'] = filters
    if sort:
        params['sort'] = sort
    if max_results:
        params['maxResults'] = max_results
    return an.reports().query(**params).execute()


def _rows(resp, dims: list[str]) -> list[tuple[str, str, float]]:
    """Response -> (dimension value, metric, value) triples. Dimension value '' when the report has none."""
    headers = [h['name'] for h in resp.get('columnHeaders', [])]
    out = []
    for row in resp.get('rows', []):
        cells = dict(zip(headers, row))
        dim = '|'.join(str(cells[d]) for d in dims) if dims else ''
        for h in headers:
            if h in dims:
                continue
            out.append((dim, h, float(cells[h]) if cells[h] is not None else None))
    return out


def _replace(conn, channel_key, video_id, report, triples, window=None, fetched=None):
    fetched = fetched or _ts()
    ws, we = window or (None, None)
    if window and report in ('daily', 'channel_daily'):
        # 7-day re-pull: replace only the days inside the window; older days stay until retention purges them
        conn.execute('DELETE FROM yt_report WHERE channel_key=? AND IFNULL(video_id,"")=IFNULL(?,"") AND report=? '
                     'AND dim_value >= ?', (channel_key, video_id, report, ws))
    else:
        conn.execute('DELETE FROM yt_report WHERE channel_key=? AND IFNULL(video_id,"")=IFNULL(?,"") AND report=?',
                     (channel_key, video_id, report))
    for dim, metric, value in triples:
        conn.execute('INSERT INTO yt_report(channel_key, video_id, report, dim_value, metric, value, window_start, '
                     'window_end, fetched_at) VALUES (?,?,?,?,?,?,?,?,?)',
                     (channel_key, video_id, report, dim, metric, value, ws, we, fetched))


def _publish_date(conn, video_id: str):
    r = conn.execute('SELECT published_at FROM yt_stats WHERE video_id=? AND published_at IS NOT NULL '
                     'ORDER BY taken_at DESC LIMIT 1', (video_id,)).fetchone()
    return _date(r['published_at'][:10]) if r else None


def sync_reports(conn, *, an_factory=None, today=None) -> dict:
    """Pull Analytics reports for every live video and the channel. Requires sync_stats to have run (publish dates)."""
    today = today or wib_today().date()
    end = today - timedelta(days=DATA_LAG_DAYS)
    week_start = end - timedelta(days=REPORT_WINDOW_DAYS - 1)
    results = {}
    for key, ids in _live_videos(conn).items():
        run = _start(conn, 'reports', key)
        problems, delayed = [], []
        try:
            if an_factory:
                an = an_factory(key)
            else:
                from googleapiclient.discovery import build
                an = build('youtubeAnalytics', 'v2', credentials=Y.analytics_credentials(key), cache_discovery=False)
            dates = {v: _publish_date(conn, v) for v in ids}
            known = [d for d in dates.values() if d]
            for vid in ids:
                pub = dates[vid]
                if not pub:
                    problems.append({'video': vid, 'skipped': 'no publish date yet (run stats first)'})
                    continue
                if pub > end:
                    delayed.append({'video': vid, 'reason': f'published {pub.isoformat()}; Analytics data ends {end.isoformat()} '
                                                            '(about 2 days lag), so no report window yet'})
                    continue
                start = pub.isoformat()
                jobs = [
                    ('totals', dict(start=start, end=end.isoformat(), metrics=TOTAL_METRICS, filters=f'video=={vid}')),
                    ('daily', dict(start=max(pub, week_start).isoformat(), end=end.isoformat(),
                                   metrics=['views', 'estimatedMinutesWatched'], dims='day', filters=f'video=={vid}')),
                    ('country', dict(start=start, end=end.isoformat(), metrics=['views', 'estimatedMinutesWatched'],
                                     dims='country', sort='-views', max_results=25, filters=f'video=={vid}')),
                    ('traffic', dict(start=start, end=end.isoformat(), metrics=['views', 'estimatedMinutesWatched'],
                                     dims='insightTrafficSourceType', sort='-views', filters=f'video=={vid}')),
                    ('retention', dict(start=start, end=end.isoformat(),
                                       metrics=['audienceWatchRatio', 'relativeRetentionPerformance'],
                                       dims='elapsedVideoTimeRatio', filters=f'video=={vid}')),
                ]
                for report, kw in jobs:
                    problems += _run_job(conn, an, key, vid, report, kw)
            try:
                for vid in ids:
                    if dates.get(vid) and dates[vid] <= end:
                        geo_sync(conn, an, key, vid, end, first_publish=dates[vid])
                if known and min(known) <= end:
                    geo_sync(conn, an, key, None, end, first_publish=min(known))
            except Exception as e:  # noqa: BLE001 - geography never blocks the other reports
                delayed.append({'channel': key, 'geo': config.redact(f'{type(e).__name__}: {e}')[:160]})
            try:
                rolling_metrics(conn, key, an, today=today, first_publish=min(known) if known else None)
            except HttpError_types() as e:
                delayed.append({'channel': key, 'rolling': config.redact(str(e))[:160]})
            if known and min(known) > end:
                delayed.append({'channel': key, 'reason': 'no Analytics window yet (channel published within the lag)'})
                known = []
            if known:
                problems += _run_job(conn, an, key, None, 'channel_daily', dict(
                    start=week_start.isoformat(), end=end.isoformat(), metrics=['views', 'subscribersGained', 'subscribersLost'],
                    dims='day'))
                problems += _run_job(conn, an, key, None, 'channel_totals', dict(
                    start=min(known).isoformat(), end=end.isoformat(),
                    metrics=['views', 'estimatedMinutesWatched', 'subscribersGained', 'subscribersLost']))
                problems += _run_job(conn, an, key, None, 'channel_ypp_window', dict(
                    start=(end - timedelta(days=YPP_WINDOW_DAYS - 1)).isoformat(), end=end.isoformat(),
                    metrics=['views', 'estimatedMinutesWatched', 'subscribersGained', 'subscribersLost']))
            status = 'partial' if problems else 'ok'
            _finish(conn, run, status, {'problems': problems, 'delayed': delayed, 'window_end': end.isoformat()})
            results[key] = status
        except Y.AuthError as e:
            status = 'auth_revoked' if e.revoked else 'failed'
            _finish(conn, run, status, {'error': str(e)})
            if e.revoked:
                purge_channel(conn, key, 'refresh token revoked or expired (invalid_grant)')
            results[key] = status
        except Exception as e:  # noqa: BLE001
            _finish(conn, run, 'failed', {'error': config.redact(f'{type(e).__name__}: {e}')[:300]})
            results[key] = 'failed'
    return results


def HttpError_types():
    from googleapiclient.errors import HttpError
    return HttpError


GEO_PERIODS = (7, 28, 90)
GEO_METRICS = 'views,estimatedMinutesWatched,averageViewDuration'


def geo_sync(conn, an, key: str, vid: str | None, end, *, first_publish=None) -> dict:
    """Audience countries for 7, 28 and 90 days ending on `end`. Each run is stored as a new snapshot (history is kept).
    A country YouTube omits (privacy or small sample) is simply absent: nothing is estimated. A failed request is
    stored as status 'unavailable', never as a zero."""
    from googleapiclient.errors import HttpError
    now_s = _ts()
    out = {}
    for days in GEO_PERIODS:
        start = end - timedelta(days=days - 1)
        if first_publish and start < first_publish:
            start = first_publish
        if start > end:
            conn.execute("INSERT INTO yt_geo(channel_key, video_id, period_days, window_start, window_end, status, detail, fetched_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", (key, vid, days, start.isoformat(), end.isoformat(), 'no_data',
                                                     'published inside the reporting lag', now_s))
            out[days] = 'no_data'
            continue
        filt = f'video=={vid}' if vid else None
        try:
            resp = _query(an, start=start.isoformat(), end=end.isoformat(), metrics=GEO_METRICS.split(','),
                          dims='country', sort='-views', max_results=50, filters=filt)
            rows = {}
            for dim, metric, value in _rows(resp, ['country']):
                rows.setdefault(dim, {})[metric] = value
            for country, m in rows.items():
                conn.execute("INSERT INTO yt_geo(channel_key, video_id, period_days, window_start, window_end, country, views, "
                             "watch_minutes, avg_view_duration, status, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                             (key, vid, days, start.isoformat(), end.isoformat(), country, m.get('views'),
                              m.get('estimatedMinutesWatched'), m.get('averageViewDuration'), 'ok', now_s))
            status = 'ok' if rows else 'no_data'
            conn.execute("INSERT INTO yt_geo(channel_key, video_id, period_days, window_start, window_end, status, detail, fetched_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", (key, vid, days, start.isoformat(), end.isoformat(), status,
                                                     f'{len(rows)} countries returned; omitted countries are not estimated', now_s))
            out[days] = status
        except HttpError as e:
            conn.execute("INSERT INTO yt_geo(channel_key, video_id, period_days, window_start, window_end, status, detail, fetched_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", (key, vid, days, start.isoformat(), end.isoformat(), 'unavailable',
                                                     f'HTTP {getattr(getattr(e, "resp", None), "status", "?")}', now_s))
            out[days] = 'unavailable'
    return out


def _run_job(conn, an, key, vid, report, kw) -> list:
    """One report. If the API rejects the request (400: a metric it does not support), retry one metric at a
    time so only the rejected metric is skipped. A missing scope (403) skips the whole report and is recorded."""
    from googleapiclient.errors import HttpError
    dims = [d for d in (kw.get('dims') or '').split(',') if d]
    problems = []
    try:
        resp = _query(an, start=kw['start'], end=kw['end'], metrics=kw['metrics'], dims=kw.get('dims'),
                      filters=kw.get('filters'), sort=kw.get('sort'), max_results=kw.get('max_results'))
        triples = _rows(resp, dims)
    except HttpError as e:
        if getattr(getattr(e, 'resp', None), 'status', None) != 400 or len(kw['metrics']) < 2:
            return [{'report': report, 'video': vid, 'error': _http_detail(e)}]
        triples = []
        for m in kw['metrics']:
            try:
                one = _query(an, start=kw['start'], end=kw['end'], metrics=[m], dims=kw.get('dims'),
                             filters=kw.get('filters'), sort=kw.get('sort'), max_results=kw.get('max_results'))
                triples += _rows(one, dims)
            except HttpError as e2:
                problems.append({'report': report, 'video': vid, 'metric': m, 'error': _http_detail(e2)})
    if report in ('daily', 'channel_daily'):
        _replace(conn, key, vid, report, triples, window=(kw['start'], kw['end']))
    else:
        _replace(conn, key, vid, report, triples)
    return problems


# ── owner-entered Earn-tab figures ──────────────────────────────────────
def manual_set(conn, channel_key: str, metric: str, value: float, as_of: str, note: str | None = None) -> None:
    if metric not in MANUAL_METRICS:
        raise ValueError(f'metric must be one of: {", ".join(MANUAL_METRICS)}')
    if channel_key not in ('yt_en', 'yt_id'):
        raise ValueError('channel must be yt_en or yt_id')
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', as_of or ''):
        raise ValueError('as_of must be YYYY-MM-DD (the date shown in YouTube Studio)')
    _date(as_of)  # validates the calendar date
    if value < 0:
        raise ValueError('value must be zero or more')
    if metric == 'ypp_status' and int(value) not in YPP_STATUS_CODES:
        raise ValueError('ypp_status must be 0, 1, 2, 3 or 4')
    conn.execute('INSERT INTO yt_manual(channel_key, metric, value, as_of, note, entered_at) VALUES (?,?,?,?,?,?)',
                 (channel_key, metric, float(value), as_of, note, _ts()))


def status(conn) -> dict:
    runs = [dict(r) for r in conn.execute('SELECT kind, channel_key, started_at, finished_at, status FROM yt_sync_run '
                                          'ORDER BY id DESC LIMIT 12')]
    counts = {t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('yt_stats', 'yt_report', 'yt_manual')}
    return {'runs': runs, 'rows': counts}


# ── channel overview and monetization inputs (phase F1, monetization tracker) ───────────────
def _snap(conn, channel_key: str, metric: str, value) -> None:
    if value is None:
        return
    conn.execute('INSERT INTO yt_snapshot(channel_key, taken_at, metric, value) VALUES (?,?,?,?)',
                 (channel_key, _ts(), metric, float(value)))


def _iso_duration_s(text: str | None) -> int | None:
    m = re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', text or '')
    if not m:
        return None
    h, mi, se = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + se


def channel_overview(conn, key: str, yt) -> dict:
    """Subscriber count (Data API, channels.list) and our recent uploads (uploads playlist + durations).
    Stores daily-style snapshots for the monetization forecast. Official counts only; nothing estimated here."""
    now_utc = datetime.now(timezone.utc)
    ch = yt.channels().list(part='statistics,contentDetails', mine=True).execute().get('items', [])
    if not ch:
        raise YouTubeErrorNoChannel(f'no channel returned for {key}')
    stats = ch[0].get('statistics', {})
    _snap(conn, key, 'subscribers', _int(stats.get('subscriberCount')))
    _snap(conn, key, 'channel_views_total', _int(stats.get('viewCount')))
    uploads_pl = ch[0].get('contentDetails', {}).get('relatedPlaylists', {}).get('uploads')
    cutoff90 = now_utc - timedelta(days=90)
    cutoff30 = now_utc - timedelta(days=UPLOAD_WINDOW_DAYS)
    count90, recent = 0, []
    token = None
    for _ in range(4):                                                  # up to 200 most recent uploads
        resp = yt.playlistItems().list(part='contentDetails', playlistId=uploads_pl, maxResults=50,
                                       pageToken=token).execute() if uploads_pl else {'items': []}
        for it in resp.get('items', []):
            published = it.get('contentDetails', {}).get('videoPublishedAt')
            if not published:
                continue
            when = datetime.fromisoformat(published.replace('Z', '+00:00'))
            if when >= cutoff90:
                count90 += 1
            if when >= cutoff30:
                recent.append((it['contentDetails']['videoId'], when))
        token = resp.get('nextPageToken')
        if not token:
            break
    _snap(conn, key, 'uploads_90d', count90)
    ids = [vid for vid, _ in recent]
    details = {}
    for i in range(0, len(ids), 50):
        for v in yt.videos().list(part='contentDetails,statistics,status', id=','.join(ids[i:i + 50])).execute().get('items', []):
            details[v['id']] = v
    conn.execute('DELETE FROM yt_upload WHERE channel_key=?', (key,))
    ours = {r['video_id'] for r in conn.execute("SELECT video_id FROM publication WHERE state IN ('uploaded','verified')")}
    for vid, when in recent:
        v = details.get(vid, {})
        dur = _iso_duration_s(v.get('contentDetails', {}).get('duration'))
        conn.execute('INSERT INTO yt_upload(channel_key, video_id, published_at, duration_s, views, privacy, fetched_at, classification) '
                     'VALUES (?,?,?,?,?,?,?,?)',
                     (key, vid, when.replace(microsecond=0).isoformat(), dur,
                      _int(v.get('statistics', {}).get('viewCount')), v.get('status', {}).get('privacyStatus'), _ts(),
                      classify_upload(dur, vid in ours)))
    return {'subscribers': _int(stats.get('subscriberCount')), 'uploads_90d': count90, 'uploads_30d_rows': len(recent)}


def classify_upload(duration_s: int | None, from_our_production: bool) -> str:
    """shorts: our production record (9:16 render, 3 min or less) confirms it.
    long_form: longer than 3 minutes, which is above YouTube's Shorts limit.
    uncertain: 3 minutes or less but not from our production (aspect ratio and Shorts status cannot be confirmed)."""
    if duration_s is None:
        return 'uncertain'
    if duration_s > 180:
        return 'long_form'
    return 'shorts' if from_our_production else 'uncertain'


class YouTubeErrorNoChannel(Exception):
    pass


def rolling_metrics(conn, key: str, an, *, today=None, first_publish=None) -> dict:
    """Rolling 90-day Shorts-feed views and 365-day watch hours from the Analytics API (estimates for monetization,
    not the official qualified numbers). Stored as snapshots for growth and forecasts."""
    today = today or wib_today().date()
    end = today - timedelta(days=DATA_LAG_DAYS)
    if first_publish is None or end < first_publish:
        return {'delayed': 'no published upload inside the Analytics window yet'}   # never store a false zero
    out = {}
    r = _query(an, start=(end - timedelta(days=89)).isoformat(), end=end.isoformat(), metrics=['views', 'estimatedMinutesWatched'],
               dims='insightPlaybackLocationType')
    rows = _rows(r, ['insightPlaybackLocationType'])
    shorts = sum(v or 0 for d, m, v in rows if m == 'views' and d == 'SHORTS_FEED')
    total = sum(v or 0 for d, m, v in rows if m == 'views')
    out['shorts_views_90d'] = shorts
    out['views_90d'] = total
    w = _query(an, start=(end - timedelta(days=YPP_WINDOW_DAYS - 1)).isoformat(), end=end.isoformat(),
               metrics=['estimatedMinutesWatched'])
    minutes = sum(v or 0 for _, m, v in _rows(w, []) if m == 'estimatedMinutesWatched')
    out['watch_hours_365d'] = round(minutes / 60.0, 2)
    for m, v in out.items():
        _snap(conn, key, m, v)
    return out
