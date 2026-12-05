"""Aggregates shared by the dashboard and the PDF report.

Rules: recorded values come straight from the database; anything derived here is
arithmetic only and is reported as "calculated". Missing data is None (shown as
unavailable), never 0.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta

from . import catalog, db, progression, schedule

DONE = ('completed', 'partial')


def _d(s: str) -> date:
    return date.fromisoformat(s)


def resolve_period(conn, period: str, start: str | None = None, end: str | None = None,
                   now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    today = now.date()
    if period in ('7d', '14d', '30d', '90d'):
        n = int(period[:-1])
        s, e = today - timedelta(days=n - 1), today
        label = f'Last {n} days'
    elif period == 'custom':
        try:
            s, e = _d(start or ''), _d(end or '')
        except ValueError:
            raise schedule.ScheduleError('Custom range needs a start and end date (YYYY-MM-DD).')
        if e < s:
            raise schedule.ScheduleError('End date is before start date.')
        if (e - s).days > 3660:
            raise schedule.ScheduleError('Range is too long.')
        label = 'Custom range'
    elif period == 'all':
        firsts = [r[0] for r in (
            conn.execute('SELECT MIN(date) FROM workouts').fetchone(),
            conn.execute('SELECT MIN(scan_date) FROM body_scans').fetchone()) if r[0]]
        s, e = (_d(min(firsts)) if firsts else today), today
        label = 'All-time history'
    else:
        raise schedule.ScheduleError('Unknown period.')
    n = (e - s).days + 1
    prev = None if period == 'all' else {'start': (s - timedelta(days=n)).isoformat(), 'end': (s - timedelta(days=1)).isoformat()}
    return {'period': period, 'label': label, 'start': s.isoformat(), 'end': e.isoformat(), 'days': n, 'previous': prev}


# ── set-level data ───────────────────────────────────────────────────────
def load_sets(conn, start: str | None = None, end: str | None = None) -> list[dict]:
    q = ("SELECT w.id AS wid, w.date, w.name AS wname, w.template_code, w.status AS wstatus, w.started_at, w.ended_at, "
         "w.duration_min, we.id AS weid, we.exercise_id, we.name, we.equipment, we.weight_mode, we.is_unilateral, "
         "we.position, we.status AS westatus, we.technique_ok, we.pain, we.notes AS wenotes, we.target_sets, "
         "we.rep_min, we.rep_max, s.id AS sid, s.set_no, s.side, s.is_warmup, s.weight_kg, s.reps, s.rir, s.completed, "
         "s.notes AS snotes, e.primary_muscles AS pm, e.secondary_muscles AS sm "
         "FROM workout_exercises we JOIN workouts w ON w.id = we.workout_id JOIN exercises e ON e.id = we.exercise_id "
         "LEFT JOIN sets s ON s.workout_exercise_id = we.id "
         "WHERE w.status IN ('completed','partial') AND we.status != 'removed' ")
    args: list = []
    if start:
        q += 'AND w.date >= ? '
        args.append(start)
    if end:
        q += 'AND w.date <= ? '
        args.append(end)
    q += 'ORDER BY w.date, w.id, we.position, s.is_warmup DESC, s.set_no, s.side'
    rows = []
    for r in conn.execute(q, args):
        d = dict(r)
        d['pm'] = json.loads(d['pm'] or '[]')
        d['sm'] = json.loads(d['sm'] or '[]')
        rows.append(d)
    return rows


def _working(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r['sid'] and r['completed'] and not r['is_warmup'] and r['reps'] is not None]


def e1rm(w, reps, mode: str = '') -> float | None:
    if w is None or not reps:
        return None
    if mode == 'assisted':
        return None
    return round(w * (1 + reps / 30.0), 1) if w > 0 else None


def _key(r: dict):
    return (r['exercise_id'], r['equipment'], r['weight_mode'])


# ── workout consistency ──────────────────────────────────────────────────
def consistency(conn, start: str, end: str, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    rows = [dict(r) for r in conn.execute('SELECT * FROM workouts WHERE date BETWEEN ? AND ? ORDER BY date', (start, end))]
    done = [r for r in rows if r['status'] in DONE]
    resched = [r for r in rows if r['status'] == 'skipped' and r['rescheduled_to']]
    skipped = [r for r in rows if r['status'] == 'skipped' and not r['rescheduled_to']]
    pending = [r for r in rows if r['status'] in ('scheduled', 'in_progress')]
    rest = [r for r in rows if r['status'] == 'rest_day']
    comp = [r for r in rows if r['status'] == 'completed']
    part = [r for r in rows if r['status'] == 'partial']
    total = len(comp) + len(part) + len(skipped)
    durs = [r['duration_min'] for r in done if r['duration_min']]
    days = (_d(end) - _d(start)).days + 1
    weeks = max(days / 7.0, 1 / 7.0)

    by_week: dict[str, int] = defaultdict(int)
    by_month: dict[str, int] = defaultdict(int)
    for r in done:
        dd = _d(r['date'])
        by_week[(dd - timedelta(days=dd.weekday())).isoformat()] += 1
        by_month[r['date'][:7]] += 1

    # gaps between consecutive sessions on record (done), reported when they exceed a normal weekend
    dates = sorted({r['date'] for r in done})
    gaps = []
    for a, b in zip(dates, dates[1:]):
        g = (_d(b) - _d(a)).days
        if g >= 5:
            gaps.append({'from': a, 'to': b, 'days': g})
    return {
        'total_scheduled': total, 'completed': len(comp), 'partial': len(part), 'skipped': len(skipped),
        'rescheduled': len(resched), 'pending': len(pending), 'rest_days_taken': len(rest),
        'completion_pct': round(100.0 * len(comp) / total, 1) if total else None,
        'attendance_pct': round(100.0 * (len(comp) + len(part)) / total, 1) if total else None,
        'avg_duration_min': round(sum(durs) / len(durs), 1) if durs else None,
        'duration_known': len(durs), 'sessions_done': len(done),
        'per_week': round(len(done) / weeks, 2) if days >= 7 else None,
        'by_week': dict(sorted(by_week.items())), 'by_month': dict(sorted(by_month.items())),
        'gaps': gaps, 'longest_gap_days': max((g['days'] for g in gaps), default=None),
        'days': days, 'days_without_session': days - len(dates),
        'rows': rows,
    }


def week_grid(conn, start: str, end: str) -> list[dict]:
    """One row per Monday-start week: a compact status per weekday (calendar for the report)."""
    by_date = {r['date']: dict(r) for r in conn.execute('SELECT * FROM workouts WHERE date BETWEEN ? AND ?', (start, end))}
    s = _d(start)
    wk = s - timedelta(days=s.weekday())
    out = []
    short = {'completed': 'Done', 'partial': 'Partial', 'skipped': 'Skipped', 'scheduled': 'Planned',
             'in_progress': 'In progress', 'rest_day': 'Rest'}
    while wk <= _d(end):
        cells = []
        for i in range(7):
            d = wk + timedelta(days=i)
            if d < s or d > _d(end):
                cells.append('')
                continue
            r = by_date.get(d.isoformat())
            if not r:
                cells.append('Rest' if d.weekday() >= 5 else '-')
                continue
            tag = short.get(r['status'], r['status'])
            if r['status'] == 'skipped' and r['rescheduled_to']:
                tag = 'Moved'
            cells.append(f"{r['name'] or 'Rest'}: {tag}" if r['template_code'] else tag)
        out.append({'week_start': wk.isoformat(), 'cells': cells})
        wk += timedelta(days=7)
    return out


def calendar_month(conn, month: str) -> list[dict]:
    """Workout records for one month (YYYY-MM) for the dashboard calendar."""
    return [{'date': r['date'], 'code': r['template_code'], 'name': r['name'], 'status': r['status'],
             'moved': bool(r['rescheduled_to']), 'duration_min': r['duration_min'], 'id': r['id']}
            for r in conn.execute('SELECT * FROM workouts WHERE date LIKE ? ORDER BY date', (month + '-%',))]


# ── strength ─────────────────────────────────────────────────────────────
def exercise_stats(conn, start: str | None = None, end: str | None = None) -> list[dict]:
    """Per exercise + equipment + weight mode. Period figures plus all-time PRs."""
    period_rows = _working(load_sets(conn, start, end))
    all_rows = _working(load_sets(conn, None, end))
    prs: dict = {}
    for r in all_rows:
        k = _key(r)
        w = r['weight_kg']
        p = prs.setdefault(k, {'max_weight': None, 'max_weight_date': None, 'max_weight_reps': None,
                               'best_e1rm': None, 'best_e1rm_date': None, 'max_reps': None, 'max_reps_date': None})
        lower_better = r['weight_mode'] == 'assisted'
        if w is not None and (p['max_weight'] is None or (w < p['max_weight'] if lower_better else w > p['max_weight'])
                              or (w == p['max_weight'] and r['reps'] > (p['max_weight_reps'] or 0))):
            p['max_weight'], p['max_weight_date'], p['max_weight_reps'] = w, r['date'], r['reps']
        e = e1rm(w, r['reps'], r['weight_mode'])
        if e is not None and (p['best_e1rm'] is None or e > p['best_e1rm']):
            p['best_e1rm'], p['best_e1rm_date'] = e, r['date']
        if p['max_reps'] is None or r['reps'] > p['max_reps']:
            p['max_reps'], p['max_reps_date'] = r['reps'], r['date']

    groups: dict = defaultdict(lambda: defaultdict(list))
    meta: dict = {}
    for r in period_rows:
        groups[_key(r)][r['wid']].append(r)
        meta[_key(r)] = r
    days = ((_d(end) - _d(start)).days + 1) if (start and end) else None
    out = []
    for k, sessions in groups.items():
        m = meta[k]
        hist = []
        for wid, rs in sorted(sessions.items(), key=lambda kv: (kv[1][0]['date'], kv[0])):
            ws = [x['weight_kg'] for x in rs if x['weight_kg'] is not None]
            top = max(rs, key=lambda x: ((x['weight_kg'] if x['weight_kg'] is not None else -1), x['reps']))
            if m['weight_mode'] == 'assisted' and ws:
                top = min((x for x in rs if x['weight_kg'] is not None), key=lambda x: (x['weight_kg'], -x['reps']))
            vol = sum((x['weight_kg'] or 0) * x['reps'] for x in rs) if ws else None
            hist.append({'date': rs[0]['date'], 'workout_id': wid, 'sets': len(rs),
                         'top_weight': top['weight_kg'], 'top_reps': top['reps'],
                         'min_weight': min(ws) if ws else None, 'max_weight': max(ws) if ws else None,
                         'total_reps': sum(x['reps'] for x in rs), 'volume': round(vol, 1) if vol is not None else None,
                         'e1rm': e1rm(top['weight_kg'], top['reps'], m['weight_mode'])})
        first, last = hist[0], hist[-1]
        wts = [h['top_weight'] for h in hist if h['top_weight'] is not None]
        lower = m['weight_mode'] == 'assisted'
        out.append({
            'exercise_id': m['exercise_id'], 'name': m['name'], 'equipment': m['equipment'], 'weight_mode': m['weight_mode'],
            'weight_mode_label': catalog.WEIGHT_MODES.get(m['weight_mode'], m['weight_mode']),
            'sessions': len(hist), 'working_sets': sum(h['sets'] for h in hist),
            'per_week': round(len(hist) / max(days / 7.0, 1 / 7.0), 2) if days and days >= 7 else None,
            'first': first, 'latest': last,
            'first_weight': first['top_weight'], 'latest_weight': last['top_weight'],
            'highest_weight': (min(wts) if lower else max(wts)) if wts else None,
            'weight_change': round(last['top_weight'] - first['top_weight'], 2)
            if first['top_weight'] is not None and last['top_weight'] is not None and len(hist) > 1 else None,
            'first_reps': first['top_reps'], 'latest_reps': last['top_reps'],
            'reps_change': (last['top_reps'] - first['top_reps']) if len(hist) > 1 else None,
            'total_volume': round(sum(h['volume'] for h in hist if h['volume'] is not None), 1)
            if any(h['volume'] is not None for h in hist) else None,
            'history': hist, 'pr': prs.get(k, {}),
        })
    out.sort(key=lambda x: (-x['sessions'], x['name']))
    return out


def decreases(conn, start: str, end: str) -> list[dict]:
    """Calculated: exercises whose best-set strength score fell versus the previous session in the period."""
    out = []
    for ex in exercise_stats(conn, start, end):
        h = ex['history']
        for a, b in zip(h, h[1:]):
            if a['e1rm'] and b['e1rm'] and b['e1rm'] < a['e1rm'] * 0.97:
                out.append({'name': ex['name'], 'equipment': ex['equipment'], 'from_date': a['date'], 'to_date': b['date'],
                            'from': a['e1rm'], 'to': b['e1rm']})
    return out


# ── muscle groups ────────────────────────────────────────────────────────
def muscle_summary(conn, start: str, end: str) -> list[dict]:
    rows = load_sets(conn, start, end)
    direct_sets: dict = defaultdict(int)
    indirect_sets: dict = defaultdict(int)
    sessions: dict = defaultdict(dict)        # muscle -> {wid: datetime}
    for r in _working(rows):
        t = schedule.workout_time({'ended_at': r['ended_at'], 'started_at': r['started_at'], 'date': r['date']})
        for m in r['pm']:
            direct_sets[m] += 1
            sessions[m][r['wid']] = t
        for m in r['sm']:
            if m not in r['pm']:
                indirect_sets[m] += 1
    last = schedule.muscle_last_trained(conn, before=datetime.combine(_d(end) + timedelta(days=1), datetime.min.time()))
    days = (_d(end) - _d(start)).days + 1
    out = []
    for m, label in catalog.MUSCLES.items():
        ts = sorted(sessions[m].values())
        ivals = [(b - a).total_seconds() / 3600 for a, b in zip(ts, ts[1:])]
        out.append({
            'muscle': m, 'label': label, 'sessions': len(ts), 'direct_sets': direct_sets[m],
            'indirect_sets': indirect_sets[m],
            'last_trained': last[m]['last'].date().isoformat() if m in last else None,
            'per_week': round(len(ts) / max(days / 7.0, 1 / 7.0), 2) if days >= 7 and ts else None,
            'recovery_avg_h': round(sum(ivals) / len(ivals), 1) if ivals else None,
            'recovery_min_h': round(min(ivals), 1) if ivals else None,
            'recovery_max_h': round(max(ivals), 1) if ivals else None,
        })
    return out


# ── body composition ─────────────────────────────────────────────────────
def scans(conn) -> list[dict]:
    rows = [dict(r) for r in conn.execute('SELECT * FROM body_scans ORDER BY scan_date, COALESCE(scan_time, ""), id')]
    for r in rows:
        r['condition_label'] = catalog.SCAN_CONDITIONS.get(r['condition'], r['condition'])
    return rows


def _diff(a, b, key: str):
    """Calculated difference a - b for metric `key`, None if either side is unavailable."""
    if a is None or b is None or a.get(key) is None or b.get(key) is None:
        return None
    return round(a[key] - b[key], catalog.SCAN_METRICS[key][2] + 1)


def _nearest(rows: list[dict], target: date, exclude_id: int, tol_days: int) -> dict | None:
    best, bd = None, None
    for r in rows:
        if r['id'] == exclude_id:
            continue
        gap = abs((_d(r['scan_date']) - target).days)
        if gap <= tol_days and (bd is None or gap < bd):
            best, bd = r, gap
    return best


def body_summary(conn, end: str | None = None, start: str | None = None) -> dict:
    allscans = scans(conn)
    if end:
        allscans = [s for s in allscans if s['scan_date'] <= end]
    base = next((s for s in allscans if s['is_baseline']), allscans[0] if allscans else None)
    latest = allscans[-1] if allscans else None
    prev_scan = allscans[-2] if len(allscans) > 1 else None
    prev_period = None
    if start:
        before = [s for s in allscans if s['scan_date'] < start]
        prev_period = before[-1] if before else None
    metrics = {}
    for k, (label, unit, dec, primary) in catalog.SCAN_METRICS.items():
        vals = [s for s in allscans if s.get(k) is not None]
        metrics[k] = {
            'label': label, 'unit': unit, 'decimals': dec, 'primary': primary,
            'baseline': base.get(k) if base else None,
            'previous_period': prev_period.get(k) if prev_period else None,
            'previous_scan': prev_scan.get(k) if prev_scan else None,
            'latest': latest.get(k) if latest else None,
            'change_from_baseline': _diff(latest, base, k) if latest is not base else None,
            'change_from_previous_scan': _diff(latest, prev_scan, k),
            'change_from_previous_period': _diff(latest, prev_period, k),
            'scans_recorded': len(vals),
            'noise_band': catalog.NOISE_BAND.get(k),
        }
    trends = {}
    if latest:
        ld = _d(latest['scan_date'])
        for name, n, tol in (('weekly', 7, 3), ('monthly', 30, 10), ('three_month', 90, 25)):
            ref = _nearest(allscans, ld - timedelta(days=n), latest['id'], tol)
            if not ref or ref['scan_date'] >= latest['scan_date']:
                trends[name] = None
                continue
            trends[name] = {
                'from_date': ref['scan_date'], 'to_date': latest['scan_date'],
                'same_condition': ref['condition'] == latest['condition'],
                'from_condition': ref['condition_label'], 'to_condition': latest['condition_label'],
                'changes': {k: _diff(latest, ref, k) for k in catalog.SCAN_METRICS if _diff(latest, ref, k) is not None},
            }
    return {'baseline': base, 'latest': latest, 'previous_scan': prev_scan, 'previous_period': prev_period,
            'metrics': metrics, 'trends': trends, 'scans': allscans, 'count': len(allscans),
            'note': ('Evolt readings move with hydration, food, time of day and recent training. A change smaller than '
                     'the noise band, or between scans taken under different conditions, is not treated as real '
                     'muscle gain or fat loss.')}


def target_progress(conn) -> list[dict]:
    t = db.get_setting(conn, 'targets')
    body = body_summary(conn)
    out = []
    for key in ('weight_kg', 'smm_kg', 'bf_pct', 'visceral_level'):
        m = body['metrics'][key]
        rng = t.get(key) or {}
        lo, hi = rng.get('min'), rng.get('max')
        cur, base = m['latest'], m['baseline']
        status, pct = 'unavailable', None
        if cur is not None:
            if lo is not None and cur < lo:
                status = 'below'
            elif hi is not None and cur > hi:
                status = 'above'
            else:
                status = 'within'
            if key in ('weight_kg', 'smm_kg') and lo is not None and base is not None and lo != base:
                pct = round(max(0.0, min(100.0, 100.0 * (cur - base) / (lo - base))), 0)
        out.append({'key': key, 'label': m['label'], 'unit': m['unit'], 'baseline': base, 'current': cur,
                    'min': lo, 'max': hi, 'status': status, 'progress_pct': pct,
                    'kind': 'gain' if key in ('weight_kg', 'smm_kg') else 'maintain'})
    return out


# ── dashboard bundles ────────────────────────────────────────────────────
def dashboard(conn, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    today = now.date()
    start12 = (today - timedelta(weeks=12)).isoformat()
    cons = consistency(conn, start12, today.isoformat(), now)
    cons.pop('rows', None)
    month = consistency(conn, today.replace(day=1).isoformat(), today.isoformat(), now)
    month.pop('rows', None)
    wk_start = today - timedelta(days=today.weekday())
    week = consistency(conn, wk_start.isoformat(), today.isoformat(), now)
    week.pop('rows', None)
    ex = exercise_stats(conn, None, today.isoformat())
    return {
        'consistency': {'week': week, 'month': month, 'twelve_weeks': cons},
        'recovery': schedule.recovery_status(conn, now),
        'body': body_summary(conn),
        'targets': target_progress(conn),
        'strength': [{k: v for k, v in e.items()} for e in ex],
    }
