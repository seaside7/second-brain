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
}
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
    detail = {'reason': reason, 'stats_rows': n_stats, 'report_rows': n_rep}
    _finish(conn, run, 'ok', detail)
    return detail


def prune(conn, *, days: int | None = None, now_utc: datetime | None = None) -> dict:
    days = days if days is not None else config.get_int('YT_API_RETENTION_DAYS')
    cutoff = ((now_utc or datetime.now(timezone.utc)) - timedelta(days=days)).replace(microsecond=0).isoformat()
    run = _start(conn, 'prune', None)
    n_stats = conn.execute('DELETE FROM yt_stats WHERE taken_at < ?', (cutoff,)).rowcount
    n_rep = conn.execute('DELETE FROM yt_report WHERE fetched_at < ?', (cutoff,)).rowcount
    detail = {'retention_days': days, 'stats_rows': n_stats, 'report_rows': n_rep}
    _finish(conn, run, 'ok', detail)
    return detail


# ── statistics (Data API, every 6 hours) ────────────────────────────────
def sync_stats(conn, *, svc_factory=None) -> dict:
    results = {}
    for key, ids in _live_videos(conn).items():
        run = _start(conn, 'stats', key)
        try:
            svc = Y.service(key, client_factory=svc_factory)
            Y.assert_channel(conn, svc, key)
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
                an = build('youtubeAnalytics', 'v2', credentials=Y.credentials(key), cache_discovery=False)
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
    conn.execute('INSERT INTO yt_manual(channel_key, metric, value, as_of, note, entered_at) VALUES (?,?,?,?,?,?)',
                 (channel_key, metric, float(value), as_of, note, _ts()))


def status(conn) -> dict:
    runs = [dict(r) for r in conn.execute('SELECT kind, channel_key, started_at, finished_at, status FROM yt_sync_run '
                                          'ORDER BY id DESC LIMIT 12')]
    counts = {t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('yt_stats', 'yt_report', 'yt_manual')}
    return {'runs': runs, 'rows': counts}
