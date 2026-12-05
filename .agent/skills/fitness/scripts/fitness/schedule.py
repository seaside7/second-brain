"""Rolling workout rotation, recovery rules and schedule changes.

Model
-----
* One ``workouts`` row per calendar date (a session, a skip, or an explicit rest day).
* ``next_code`` (a setting) is the pending workout of the rotation. It advances only
  when the pending workout is completed. Skips, reschedules, rest days and manual
  overrides never advance it, so a deferred workout is never lost or merged.
* Weekends have no rows unless the user asks for a workout manually.
* Everything here is rule-based and deterministic.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from . import db

WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
DONE = ('completed', 'partial')
OPEN = ('scheduled', 'in_progress')


class ScheduleError(ValueError):
    """User-facing validation problem (maps to HTTP 400)."""


# ── small helpers ────────────────────────────────────────────────────────
def d2s(d: date) -> str:
    return d.isoformat()


def s2d(s: str) -> date:
    return date.fromisoformat(s)


def dlabel(d: date | str) -> str:
    d = s2d(d) if isinstance(d, str) else d
    return f'{WEEKDAYS[d.weekday()]} {d.day} {d.strftime("%b")}'


def sched(conn) -> dict:
    return db.get_setting(conn, 'schedule')


def rotation(conn) -> list[str]:
    rot = [c for c in db.get_setting(conn, 'rotation') or [] if db.template_by_code(conn, c)]
    return rot or ['push']


def tmpl_name(conn, code: str | None) -> str:
    if not code:
        return 'Rest Day'
    t = db.template_by_code(conn, code)
    return t['name'] if t else code


def next_code(conn) -> str:
    rot = rotation(conn)
    cur = db.get_setting(conn, 'next_code')
    if cur not in rot:
        cur = rot[0]
        db.set_setting(conn, 'next_code', cur)
    return cur


def after(conn, code: str) -> str:
    rot = rotation(conn)
    if code not in rot:
        return rot[0]
    return rot[(rot.index(code) + 1) % len(rot)]


def workout_time(w) -> datetime:
    """Moment a session counts as 'trained' for recovery purposes."""
    for k in ('ended_at', 'started_at'):
        if w[k]:
            return datetime.fromisoformat(w[k])
    return datetime.fromisoformat(f"{w['date']}T12:00:00")


def planned_at(conn, d: date, now: datetime) -> datetime:
    hh, mm = (sched(conn).get('window_start') or '11:00').split(':')
    t = datetime.combine(d, datetime.min.time()).replace(hour=int(hh), minute=int(mm))
    return max(t, now) if d == now.date() else t


def _row(conn, d: date | str):
    return conn.execute('SELECT * FROM workouts WHERE date=?', (d if isinstance(d, str) else d2s(d),)).fetchone()


def _create(conn, d: date, code: str | None, status: str, origin: str = 'rotation', pinned: int = 0,
            time: str | None = None, reason: str | None = None, resched_from: str | None = None,
            started: str | None = None) -> int:
    ts = db.now_wib().isoformat()
    cur = conn.execute(
        'INSERT INTO workouts(date, template_code, name, status, origin, pinned, scheduled_time, skip_reason, '
        'rescheduled_from, started_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        (d2s(d), code, tmpl_name(conn, code), status, origin, pinned, time, reason, resched_from, started, ts, ts))
    return cur.lastrowid


def _touch(conn, wid: int, **fields) -> None:
    fields['updated_at'] = db.now_wib().isoformat()
    cols = ', '.join(f'{k}=?' for k in fields)
    conn.execute(f'UPDATE workouts SET {cols} WHERE id=?', [*fields.values(), wid])


# ── recovery ─────────────────────────────────────────────────────────────
def muscle_last_trained(conn, before: datetime | None = None, exclude_workout: int | None = None) -> dict:
    """{muscle: {'last': datetime, 'workout_id': int, 'sets': int}} for DIRECT (primary) work.

    Only completed working sets count (warm-ups and unconfirmed prefills do not).
    """
    import json
    rows = conn.execute(
        "SELECT w.id AS wid, w.date, w.started_at, w.ended_at, e.primary_muscles AS pm, COUNT(s.id) AS n "
        "FROM workouts w JOIN workout_exercises we ON we.workout_id=w.id "
        "JOIN exercises e ON e.id=we.exercise_id "
        "JOIN sets s ON s.workout_exercise_id=we.id AND s.completed=1 AND s.is_warmup=0 "
        "WHERE w.status IN ('completed','partial','in_progress') AND we.status!='removed' "
        "GROUP BY we.id")
    out: dict[str, dict] = {}
    for r in rows:
        if exclude_workout and r['wid'] == exclude_workout:
            continue
        t = workout_time(r)
        if before and t >= before:
            continue
        for m in json.loads(r['pm'] or '[]'):
            cur = out.get(m)
            if cur is None or t > cur['last']:
                out[m] = {'last': t, 'workout_id': r['wid'], 'sets': r['n']}
    return out


def template_muscles(conn, code: str) -> list[str]:
    t = db.template_by_code(conn, code)
    seen: list[str] = []
    for ex in (t['exercises'] if t else []):
        for m in ex['primary_muscles']:
            if m not in seen:
                seen.append(m)
    return seen


def recovery_check(conn, code: str, at: datetime, trained: dict | None = None,
                   exclude_workout: int | None = None) -> list[dict]:
    """Muscles the workout targets that have had < ~48 h since their last direct session."""
    from .catalog import MUSCLES
    s = sched(conn)
    need = float(s.get('recovery_hours', 48))
    tol = float(s.get('recovery_tolerance_hours', 4))
    last = trained if trained is not None else muscle_last_trained(conn, before=at, exclude_workout=exclude_workout)
    out = []
    for m in template_muscles(conn, code):
        info = last.get(m)
        if not info:
            continue
        hrs = (at - info['last']).total_seconds() / 3600
        if hrs < need - tol:
            out.append({'muscle': m, 'label': MUSCLES.get(m, m), 'hours_since': round(hrs, 1),
                        'hours_needed': need, 'last': info['last'].isoformat(timespec='minutes')})
    return out


def alternative_for(conn, code: str, at: datetime, exclude_workout: int | None = None) -> dict:
    """First other rotation workout with no recovery conflict, else a rest day."""
    rot = rotation(conn)
    order = [c for c in (rot[rot.index(code) + 1:] + rot[:rot.index(code)] if code in rot else rot) if c != code]
    for c in order:
        if not recovery_check(conn, c, at, exclude_workout=exclude_workout):
            return {'type': 'workout', 'code': c, 'name': tmpl_name(conn, c)}
    return {'type': 'rest', 'code': None, 'name': 'Rest Day'}


def recovery_status(conn, now: datetime | None = None) -> list[dict]:
    """Per muscle: last direct session, hours since, hours until 48 h recovery is met."""
    from .catalog import MUSCLES
    now = now or db.now_wib()
    need = float(sched(conn).get('recovery_hours', 48))
    last = muscle_last_trained(conn)
    out = []
    for m, label in MUSCLES.items():
        info = last.get(m)
        if not info:
            out.append({'muscle': m, 'label': label, 'last_trained': None, 'hours_since': None,
                        'hours_to_ready': None, 'ready': None})
            continue
        hrs = (now - info['last']).total_seconds() / 3600
        out.append({'muscle': m, 'label': label, 'last_trained': info['last'].isoformat(timespec='minutes'),
                    'hours_since': round(hrs, 1), 'hours_to_ready': round(max(0.0, need - hrs), 1),
                    'ready': hrs >= need - float(sched(conn).get('recovery_tolerance_hours', 4))})
    return out


# ── rotation pointer ─────────────────────────────────────────────────────
def advance_if_pending(conn, done_code: str | None) -> bool:
    """Advance the rotation only if the workout done was the pending one."""
    if not done_code:
        return False
    cur = next_code(conn)
    if done_code == cur:
        db.set_setting(conn, 'next_code', after(conn, cur))
        return True
    return False


def set_next(conn, code: str, now: datetime | None = None) -> dict:
    """Manual override: make `code` the pending workout."""
    now = now or db.now_wib()
    if code not in rotation(conn):
        raise ScheduleError(f'"{code}" is not in the rotation.')
    old = next_code(conn)
    db.set_setting(conn, 'next_code', code)
    row = _row(conn, now.date())
    if row and row['status'] == 'scheduled' and not row['pinned']:
        _touch(conn, row['id'], template_code=code, name=tmpl_name(conn, code))
    msg = f'Manual override: rotation now continues from {tmpl_name(conn, code)} (was {tmpl_name(conn, old)}).'
    db.log_event(conn, 'override', msg, ref_date=d2s(now.date()))
    conn.commit()
    return {'explanation': msg}


# ── sync (idempotent; called on every read) ──────────────────────────────
def sync(conn, now: datetime | None = None) -> None:
    from . import workouts as wk
    now = now or db.now_wib()
    today = now.date()
    s = sched(conn)
    tdays = set(s.get('training_days', [0, 1, 2, 3, 4]))
    start = db.get_setting(conn, 'module_start')
    if not start:
        start = d2s(today)
        db.set_setting(conn, 'module_start', start)
    nc = next_code(conn)

    # 1. close sessions that were started on an earlier day and never finished
    for r in conn.execute("SELECT id FROM workouts WHERE status='in_progress' AND date < ?", (d2s(today),)).fetchall():
        wk.finish_workout(conn, r['id'], auto=True, now=now)

    # 2. a session still 'scheduled' after its day is over was missed
    for r in conn.execute("SELECT id, date, name FROM workouts WHERE status='scheduled' AND date < ?",
                          (d2s(today),)).fetchall():
        _touch(conn, r['id'], status='skipped', skip_reason='Missed - not started')
        db.log_event(conn, 'auto_skip', f"{r['name']} on {dlabel(r['date'])} was not started and is recorded as skipped.",
                     ref_date=r['date'], workout_id=r['id'])

    # 3. training days with no record at all (app not opened) are recorded as missed, one per day
    d = s2d(start)
    while d < today:
        if d.weekday() in tdays and not _row(conn, d):
            wid = _create(conn, d, nc, 'skipped', reason='Missed - no activity recorded')
            db.log_event(conn, 'auto_skip', f'{tmpl_name(conn, nc)} on {dlabel(d)} had no activity and is recorded as skipped.',
                         ref_date=d2s(d), workout_id=wid)
        d += timedelta(days=1)

    # 4. today's session
    row = _row(conn, today)
    if row is None and today.weekday() in tdays:
        _create(conn, today, nc, 'scheduled', time=s.get('window_start'))
    elif row is not None and row['status'] == 'scheduled' and not row['pinned'] and row['template_code'] != nc:
        _touch(conn, row['id'], template_code=nc, name=tmpl_name(conn, nc))
    conn.commit()


# ── projection ───────────────────────────────────────────────────────────
def project(conn, days: int = 10, now: datetime | None = None) -> list[dict]:
    """Calendar view from today: sessions on record plus the projected rotation."""
    now = now or db.now_wib()
    s = sched(conn)
    tdays = set(s.get('training_days', [0, 1, 2, 3, 4]))
    ptr = next_code(conn)
    trained = {m: dict(v) for m, v in muscle_last_trained(conn).items()}
    out = []
    for i in range(days):
        d = now.date() + timedelta(days=i)
        row = _row(conn, d)
        if row is not None:
            e = {'date': d2s(d), 'label': dlabel(d), 'weekday': d.weekday(), 'workout_id': row['id'],
                 'code': row['template_code'], 'name': row['name'] or 'Rest Day', 'status': row['status'],
                 'kind': 'today' if i == 0 else ('manual' if row['origin'] != 'rotation' else 'scheduled'),
                 'origin': row['origin'], 'time': row['scheduled_time'], 'conflicts': []}
            if row['status'] in OPEN and row['template_code']:
                at = planned_at(conn, d, now)
                e['conflicts'] = [c['label'] for c in recovery_check(conn, row['template_code'], at, trained)]
                _mark(conn, trained, row['template_code'], at)
                if row['template_code'] == ptr:
                    ptr = after(conn, ptr)
            out.append(e)
        elif d.weekday() in tdays and i > 0:
            at = planned_at(conn, d, now)
            conflicts = [c['label'] for c in recovery_check(conn, ptr, at, trained)]
            out.append({'date': d2s(d), 'label': dlabel(d), 'weekday': d.weekday(), 'workout_id': None,
                        'code': ptr, 'name': tmpl_name(conn, ptr), 'status': 'scheduled', 'kind': 'projected',
                        'origin': 'rotation', 'time': s.get('window_start'), 'conflicts': conflicts})
            _mark(conn, trained, ptr, at)
            ptr = after(conn, ptr)
        else:
            out.append({'date': d2s(d), 'label': dlabel(d), 'weekday': d.weekday(), 'workout_id': None,
                        'code': None, 'name': 'Rest Day', 'status': 'rest_day', 'kind': 'rest',
                        'origin': 'rotation', 'time': None, 'conflicts': []})
    return out


def _mark(conn, trained: dict, code: str, at: datetime) -> None:
    for m in template_muscles(conn, code):
        trained[m] = {'last': at, 'workout_id': None, 'sets': 0}


def _shift_text(conn, now: datetime, pending_name: str) -> str:
    up = [u for u in project(conn, 9, now) if u['status'] in OPEN]
    if not up:
        return ''
    first = up[0]
    rest = ', '.join(f"{u['name']} {WEEKDAYS[u['weekday']]}" for u in up[1:4])
    txt = f"{pending_name} moves to {first['label']} (next training day)."
    if rest:
        txt += f' Following sessions shift: {rest}.'
    return txt


# ── schedule changes ─────────────────────────────────────────────────────
def _need_open(conn, wid: int, *states: str):
    w = conn.execute('SELECT * FROM workouts WHERE id=?', (wid,)).fetchone()
    if not w:
        raise ScheduleError('Workout not found.')
    if w['status'] not in states:
        raise ScheduleError(f"Workout is {w['status'].replace('_', ' ')}; this action needs: {', '.join(states)}.")
    return w


def skip(conn, wid: int, reason: str | None = None, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    w = _need_open(conn, wid, 'scheduled')
    _touch(conn, wid, status='skipped', skip_reason=(reason or 'Skipped by user').strip())
    pending = tmpl_name(conn, next_code(conn))
    msg = f"{w['name']} skipped on {dlabel(w['date'])}. The rotation does not advance, so {_shift_text(conn, now, pending)}"
    msg += ' Missed workouts are never combined into one session.'
    db.log_event(conn, 'skip', msg, ref_date=w['date'], workout_id=wid, details={'reason': reason})
    conn.commit()
    return {'explanation': msg}


def restore(conn, wid: int, now: datetime | None = None) -> dict:
    """Undo a skip / rest day that has not been rescheduled (today or later only)."""
    now = now or db.now_wib()
    w = _need_open(conn, wid, 'skipped', 'rest_day')
    if w['rescheduled_to']:
        raise ScheduleError('This session was rescheduled; open the new date instead.')
    if s2d(w['date']) < now.date():
        raise ScheduleError('Past sessions are history and cannot be restored.')
    code = w['template_code'] or next_code(conn)
    _touch(conn, wid, status='scheduled', skip_reason=None, template_code=code, name=tmpl_name(conn, code))
    msg = f"{tmpl_name(conn, code)} restored on {dlabel(w['date'])}."
    db.log_event(conn, 'restore', msg, ref_date=w['date'], workout_id=wid)
    conn.commit()
    return {'explanation': msg}


def reschedule(conn, wid: int, new_date: str, new_time: str | None = None, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    w = _need_open(conn, wid, 'scheduled')
    nd = s2d(new_date)
    if nd < now.date():
        raise ScheduleError('Cannot reschedule into the past.')
    if d2s(nd) == w['date']:
        if new_time:
            _touch(conn, wid, scheduled_time=new_time)
            conn.commit()
            return {'explanation': f"{w['name']} time changed to {new_time}."}
        raise ScheduleError('Pick a different date.')
    if _row(conn, nd):
        raise ScheduleError(f'{dlabel(nd)} already has a workout record.')
    _touch(conn, wid, status='skipped', skip_reason=f'Rescheduled to {d2s(nd)}', rescheduled_to=d2s(nd))
    code = w['template_code']
    _create(conn, nd, code, 'scheduled', origin='rescheduled', pinned=1,
            time=new_time or w['scheduled_time'], resched_from=w['date'])
    note = ' (weekend, requested manually)' if nd.weekday() >= 5 else ''
    msg = (f"{w['name']} moved from {dlabel(w['date'])} to {dlabel(nd)}{note}. "
           f"The rotation is unchanged: {tmpl_name(conn, next_code(conn))} is still next.")
    db.log_event(conn, 'reschedule', msg, ref_date=w['date'], workout_id=wid, details={'to': d2s(nd)})
    conn.commit()
    return {'explanation': msg}


def change_template(conn, wid: int, code: str, now: datetime | None = None) -> dict:
    """Manual override of which workout a scheduled session is."""
    w = _need_open(conn, wid, 'scheduled')
    if not db.template_by_code(conn, code):
        raise ScheduleError('Unknown workout.')
    if code == w['template_code']:
        return {'explanation': 'No change.'}
    _touch(conn, wid, template_code=code, name=tmpl_name(conn, code), pinned=1, origin='manual')
    pend = tmpl_name(conn, next_code(conn))
    tail = (f'{pend} stays next in the rotation.' if code != next_code(conn)
            else 'This is the pending workout, so the rotation advances when you complete it.')
    msg = f"Manual override on {dlabel(w['date'])}: {w['name']} replaced by {tmpl_name(conn, code)}. {tail}"
    db.log_event(conn, 'override', msg, ref_date=w['date'], workout_id=wid,
                 details={'from': w['template_code'], 'to': code})
    conn.commit()
    return {'explanation': msg}


def take_rest(conn, wid: int | None, date_str: str | None = None, now: datetime | None = None) -> dict:
    """Turn a scheduled training day into an explicit rest day (e.g. accepting a recovery suggestion)."""
    now = now or db.now_wib()
    if wid:
        w = _need_open(conn, wid, 'scheduled')
        _touch(conn, wid, status='rest_day', skip_reason='Rest day taken', origin='manual')
        d = w['date']
        name = w['name']
    else:
        d = date_str or d2s(now.date())
        if _row(conn, d):
            raise ScheduleError('That date already has a record.')
        _create(conn, s2d(d), None, 'rest_day', origin='manual', reason='Rest day taken')
        name = tmpl_name(conn, next_code(conn))
    pend = tmpl_name(conn, next_code(conn))
    msg = f'Rest day taken on {dlabel(d)}. {_shift_text(conn, now, pend)}'
    db.log_event(conn, 'rest', msg, ref_date=d, workout_id=wid)
    conn.commit()
    return {'explanation': msg.strip()}


def add_workout(conn, date_str: str, code: str, now: datetime | None = None) -> dict:
    """Manual request: put a workout on any date (weekends included, past dates for catch-up logging)."""
    from . import workouts as wk
    now = now or db.now_wib()
    d = s2d(date_str)
    if not db.template_by_code(conn, code):
        raise ScheduleError('Unknown workout.')
    row = _row(conn, d)
    past = d < now.date()
    hh = sched(conn).get('window_start') or '11:00'
    started = f'{d2s(d)}T{hh}:00' if past else None
    status = 'in_progress' if past else 'scheduled'
    if row:
        if row['status'] not in ('skipped', 'rest_day') or row['rescheduled_to']:
            raise ScheduleError(f'{dlabel(d)} already has a workout record.')
        _touch(conn, row['id'], status=status, template_code=code, name=tmpl_name(conn, code), pinned=1,
               origin='manual', skip_reason=None, scheduled_time=hh, started_at=started)
        wid = row['id']
    else:
        wid = _create(conn, d, code, status, origin='manual', pinned=1, time=hh, started=started)
    if past:
        wk.materialize(conn, wid)
    kind = 'weekend' if d.weekday() >= 5 else 'manual'
    msg = f'{tmpl_name(conn, code)} added on {dlabel(d)} by request ({kind}). ' \
          f'{tmpl_name(conn, next_code(conn))} stays next in the rotation' \
          + ('.' if code != next_code(conn) else ' and advances when this is completed.')
    db.log_event(conn, 'manual_add', msg, ref_date=d2s(d), workout_id=wid)
    conn.commit()
    return {'explanation': msg, 'workout_id': wid}
