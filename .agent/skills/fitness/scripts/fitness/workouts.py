"""Workout sessions: start, exercises, sets, finish, history lookups.

All weights are stored in kg exactly as the user records them. How a weight is
meant (total / per dumbbell / per side / stack / added / assistance) comes from
the exercise's ``weight_mode`` and is snapshotted onto each session.
"""
from __future__ import annotations

import json
from datetime import datetime

from . import catalog, db, progression, schedule
from .schedule import ScheduleError

SIDES = ('both', 'left', 'right')


# ── history & suggestions ────────────────────────────────────────────────
def history_for(conn, exercise_id: int, equipment: str, weight_mode: str, *,
                exclude_workout: int | None = None, limit: int = 6) -> list[dict]:
    """Finished sessions of the same exercise AND equipment AND weight mode, oldest first."""
    q = ("SELECT w.id AS wid, w.date, we.id AS weid, we.technique_ok, we.pain, we.target_sets, we.rep_min, we.rep_max "
         "FROM workout_exercises we JOIN workouts w ON w.id = we.workout_id "
         "WHERE we.exercise_id=? AND we.equipment=? AND we.weight_mode=? "
         "AND w.status IN ('completed','partial') AND we.status != 'removed' ")
    args: list = [exercise_id, equipment, weight_mode]
    if exclude_workout:
        q += 'AND w.id != ? '
        args.append(exclude_workout)
    q += 'ORDER BY w.date DESC, w.id DESC LIMIT ?'
    args.append(limit)
    out = []
    for r in conn.execute(q, args).fetchall():
        sets = [dict(s) for s in conn.execute(
            'SELECT set_no, side, weight_kg AS weight, reps, rir FROM sets WHERE workout_exercise_id=? '
            'AND completed=1 AND is_warmup=0 AND reps IS NOT NULL ORDER BY set_no, side', (r['weid'],))]
        if sets:
            out.append({'date': r['date'], 'workout_id': r['wid'], 'sets': sets,
                        'technique_ok': r['technique_ok'], 'pain': r['pain'],
                        'target_sets': r['target_sets'], 'rep_min': r['rep_min'], 'rep_max': r['rep_max']})
    return list(reversed(out))


def _suggest_for(conn, ex: dict, sets: int, lo: int, hi: int, exclude_workout: int | None = None):
    hist = history_for(conn, ex['exercise_id'] if 'exercise_id' in ex else ex['id'], ex['equipment'],
                       ex['weight_mode'], exclude_workout=exclude_workout)
    sug = progression.suggest(hist, lo, hi, sets, ex['increment_kg'], ex['weight_mode'], bool(ex['is_unilateral']))
    prev = hist[-1] if hist else None
    return sug, ({'date': prev['date'], 'sets': prev['sets']} if prev else None)


def plan_exercises(conn, code: str, exclude_workout: int | None = None) -> list[dict]:
    """The template's exercises with previous performance and the rule-based suggestion."""
    t = db.template_by_code(conn, code)
    out = []
    for ex in (t['exercises'] if t else []):
        sug, prev = _suggest_for(conn, ex, ex['sets'], ex['rep_min'], ex['rep_max'], exclude_workout)
        out.append({**ex, 'suggestion': sug, 'previous': prev})
    return out


def _rest(conn, compound: int) -> dict:
    return db.get_setting(conn, 'rest_timer')['compound' if compound else 'isolation']


# ── creating the exercise rows of a session ──────────────────────────────
def _add_we(conn, wid: int, ex: dict, pos: int, sets: int, lo: int, hi: int, suggestion: dict | None,
            substituted_from: str | None = None) -> int:
    cur = conn.execute(
        'INSERT INTO workout_exercises(workout_id, exercise_id, name, equipment, weight_mode, is_unilateral, position, '
        'target_sets, rep_min, rep_max, substituted_from, suggestion) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        (wid, ex.get('exercise_id', ex['id']), ex['name'], ex['equipment'], ex['weight_mode'],
         ex['is_unilateral'], pos, sets, lo, hi, substituted_from,
         json.dumps(suggestion, ensure_ascii=False) if suggestion else None))
    return cur.lastrowid


def _prefill_sets(conn, weid: int, sets: int, unilateral: bool, suggestion: dict | None, lo: int) -> None:
    sides = ('left', 'right') if unilateral else ('both',)
    for n in range(1, sets + 1):
        for side in sides:
            w = suggestion.get('weight') if suggestion else None
            reps = None
            if suggestion and suggestion['action'] != progression.INSUFFICIENT:
                reps = (suggestion.get('target_reps_by_set') or {}).get(n) or suggestion.get('target_reps') or lo
            conn.execute('INSERT INTO sets(workout_exercise_id, set_no, side, is_warmup, weight_kg, reps, completed) '
                         'VALUES (?,?,?,0,?,?,0)', (weid, n, side, w, reps))


def materialize(conn, wid: int) -> None:
    """Create the session's exercise + prefilled set rows from its template (once)."""
    w = conn.execute('SELECT * FROM workouts WHERE id=?', (wid,)).fetchone()
    if conn.execute('SELECT 1 FROM workout_exercises WHERE workout_id=?', (wid,)).fetchone() or not w['template_code']:
        return
    for pos, ex in enumerate(plan_exercises(conn, w['template_code'], exclude_workout=wid)):
        weid = _add_we(conn, wid, ex, pos, ex['sets'], ex['rep_min'], ex['rep_max'], ex['suggestion'])
        _prefill_sets(conn, weid, ex['sets'], bool(ex['is_unilateral']), ex['suggestion'], ex['rep_min'])


def start_workout(conn, wid: int, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    w = conn.execute('SELECT * FROM workouts WHERE id=?', (wid,)).fetchone()
    if not w:
        raise ScheduleError('Workout not found.')
    if w['status'] == 'in_progress':
        return {'explanation': 'Already in progress.'}
    if w['status'] != 'scheduled':
        raise ScheduleError(f"Workout is {w['status'].replace('_', ' ')}; only a scheduled workout can be started.")
    if w['date'] != now.date().isoformat():
        raise ScheduleError('Only today\'s workout can be started. Reschedule it to today first.')
    other = conn.execute("SELECT id FROM workouts WHERE status='in_progress' AND id != ?", (wid,)).fetchone()
    if other:
        raise ScheduleError('Another workout is already in progress. Finish it first.')
    conflicts = schedule.recovery_check(conn, w['template_code'], now, exclude_workout=wid) if w['template_code'] else []
    schedule._touch(conn, wid, status='in_progress', started_at=now.isoformat(timespec='seconds'))
    materialize(conn, wid)
    msg = f"{w['name']} started."
    if conflicts:
        msg += ' Recovery note: ' + ', '.join(f"{c['label']} ({c['hours_since']:g} h since last)" for c in conflicts) + '.'
    db.log_event(conn, 'start', msg, ref_date=w['date'], workout_id=wid,
                 details={'recovery_conflicts': [c['label'] for c in conflicts]} if conflicts else None)
    conn.commit()
    return {'explanation': msg}


# ── reading a session ────────────────────────────────────────────────────
def get_workout(conn, wid: int) -> dict | None:
    w = conn.execute('SELECT * FROM workouts WHERE id=?', (wid,)).fetchone()
    if not w:
        return None
    d = dict(w)
    d['label'] = schedule.dlabel(w['date'])
    d['status_label'] = catalog.STATUSES.get(w['status'], w['status'])
    exs = conn.execute('SELECT we.*, e.is_compound, e.increment_kg, e.primary_muscles, e.secondary_muscles '
                       'FROM workout_exercises we JOIN exercises e ON e.id = we.exercise_id '
                       'WHERE we.workout_id=? ORDER BY we.position, we.id', (wid,)).fetchall()
    if not exs and w['status'] in ('scheduled',) and w['template_code']:
        d['exercises'] = [_preview_ex(conn, ex) for ex in plan_exercises(conn, w['template_code'], exclude_workout=wid)]
        d['started'] = False
        return d
    d['started'] = True
    d['exercises'] = []
    for r in exs:
        e = dict(r)
        e['sets'] = [dict(s) for s in conn.execute(
            'SELECT * FROM sets WHERE workout_exercise_id=? ORDER BY is_warmup DESC, set_no, side', (r['id'],))]
        e['suggestion'] = json.loads(r['suggestion']) if r['suggestion'] else None
        _, prev = _suggest_for(conn, {'exercise_id': r['exercise_id'], 'equipment': r['equipment'],
                                      'weight_mode': r['weight_mode'], 'increment_kg': r['increment_kg'],
                                      'is_unilateral': r['is_unilateral']}, r['target_sets'] or 0,
                               r['rep_min'] or 0, r['rep_max'] or 0, exclude_workout=wid)
        e['previous'] = prev
        e['weight_mode_label'] = catalog.WEIGHT_MODES.get(r['weight_mode'], r['weight_mode'])
        e['rest_timer'] = _rest(conn, r['is_compound'])
        e['primary_muscles'] = json.loads(r['primary_muscles'] or '[]')
        e['secondary_muscles'] = json.loads(r['secondary_muscles'] or '[]')
        d['exercises'].append(e)
    return d


def _preview_ex(conn, ex: dict) -> dict:
    return {'id': None, 'exercise_id': ex['exercise_id'], 'name': ex['name'], 'equipment': ex['equipment'],
            'weight_mode': ex['weight_mode'], 'weight_mode_label': catalog.WEIGHT_MODES.get(ex['weight_mode']),
            'is_unilateral': ex['is_unilateral'], 'is_compound': ex['is_compound'], 'increment_kg': ex['increment_kg'],
            'position': ex['position'], 'target_sets': ex['sets'], 'rep_min': ex['rep_min'], 'rep_max': ex['rep_max'],
            'status': 'pending', 'sets': [], 'suggestion': ex['suggestion'], 'previous': ex['previous'],
            'primary_muscles': ex['primary_muscles'], 'secondary_muscles': ex['secondary_muscles'],
            'rest_timer': _rest(conn, ex['is_compound'])}


# ── editing a session ────────────────────────────────────────────────────
def _need_live(conn, wid: int):
    w = conn.execute('SELECT * FROM workouts WHERE id=?', (wid,)).fetchone()
    if not w:
        raise ScheduleError('Workout not found.')
    if w['status'] != 'in_progress':
        raise ScheduleError('Start the workout first.')
    return w


def _we(conn, weid: int):
    r = conn.execute('SELECT we.*, w.status AS wstatus FROM workout_exercises we '
                     'JOIN workouts w ON w.id = we.workout_id WHERE we.id=?', (weid,)).fetchone()
    if not r:
        raise ScheduleError('Exercise not found.')
    if r['wstatus'] != 'in_progress':
        raise ScheduleError('Start the workout first.')
    return r


def _num(v, name: str, lo: float, hi: float, integer: bool = False):
    if v is None or v == '':
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ScheduleError(f'{name} must be a number.')
    if not (lo <= x <= hi):
        raise ScheduleError(f'{name} must be between {lo:g} and {hi:g}.')
    return int(round(x)) if integer else round(x, 2)


def add_set(conn, weid: int, *, is_warmup: bool = False, side: str = 'both') -> dict:
    r = _we(conn, weid)
    if side not in SIDES:
        raise ScheduleError('Bad side.')
    last = conn.execute('SELECT * FROM sets WHERE workout_exercise_id=? AND is_warmup=? AND side=? '
                        'ORDER BY set_no DESC LIMIT 1', (weid, int(is_warmup), side)).fetchone()
    n = (last['set_no'] + 1) if last else 1
    cur = conn.execute('INSERT INTO sets(workout_exercise_id, set_no, side, is_warmup, weight_kg, reps, completed) '
                       'VALUES (?,?,?,?,?,?,0)',
                       (weid, n, side, int(is_warmup), (last['weight_kg'] if last and not is_warmup else None),
                        (last['reps'] if last and not is_warmup else None)))
    conn.commit()
    return {'set_id': cur.lastrowid}


def update_set(conn, set_id: int, f: dict) -> dict:
    s = conn.execute('SELECT * FROM sets WHERE id=?', (set_id,)).fetchone()
    if not s:
        raise ScheduleError('Set not found.')
    _we(conn, s['workout_exercise_id'])
    upd: dict = {}
    if 'weight_kg' in f:
        upd['weight_kg'] = _num(f['weight_kg'], 'Weight', 0, 1000)
    if 'reps' in f:
        upd['reps'] = _num(f['reps'], 'Reps', 0, 500, integer=True)
    if 'rir' in f:
        upd['rir'] = _num(f['rir'], 'RIR', 0, 10)
    if 'is_warmup' in f:
        upd['is_warmup'] = 1 if f['is_warmup'] else 0
    if 'side' in f:
        if f['side'] not in SIDES:
            raise ScheduleError('Bad side.')
        upd['side'] = f['side']
    if 'notes' in f:
        upd['notes'] = (f['notes'] or '').strip()[:500] or None
    if 'completed' in f:
        upd['completed'] = 1 if f['completed'] else 0
        upd['logged_at'] = db.now_wib().isoformat(timespec='seconds') if f['completed'] else None
        if f['completed']:
            reps = upd.get('reps', s['reps'])
            if reps is None:
                raise ScheduleError('Enter the reps before completing the set.')
    if upd:
        cols = ', '.join(f'{k}=?' for k in upd)
        conn.execute(f'UPDATE sets SET {cols} WHERE id=?', [*upd.values(), set_id])
    conn.commit()
    return {'ok': True}


def delete_set(conn, set_id: int) -> dict:
    s = conn.execute('SELECT * FROM sets WHERE id=?', (set_id,)).fetchone()
    if not s:
        raise ScheduleError('Set not found.')
    _we(conn, s['workout_exercise_id'])
    conn.execute('DELETE FROM sets WHERE id=?', (set_id,))
    conn.commit()
    return {'ok': True}


def update_exercise(conn, weid: int, f: dict) -> dict:
    _we(conn, weid)
    upd: dict = {}
    if 'technique_ok' in f:
        v = f['technique_ok']
        upd['technique_ok'] = None if v is None or v == '' else (1 if v in (1, True, '1', 'good') else 0)
    if 'pain' in f:
        upd['pain'] = 1 if f['pain'] else 0
    if 'notes' in f:
        upd['notes'] = (f['notes'] or '').strip()[:1000] or None
    for k, lo, hi in (('target_sets', 1, 20), ('rep_min', 1, 100), ('rep_max', 1, 100)):
        if k in f:
            upd[k] = _num(f[k], k.replace('_', ' '), lo, hi, integer=True)
    if upd:
        cols = ', '.join(f'{k}=?' for k in upd)
        conn.execute(f'UPDATE workout_exercises SET {cols} WHERE id=?', [*upd.values(), weid])
    if 'pain' in upd and upd['pain']:
        r = conn.execute('SELECT name, workout_id FROM workout_exercises WHERE id=?', (weid,)).fetchone()
        db.log_event(conn, 'pain', f"Pain / discomfort flagged on {r['name']}.", workout_id=r['workout_id'])
    conn.commit()
    return {'ok': True}


def add_exercise(conn, wid: int, exercise_id: int, sets: int = 3, rep_min: int = 8, rep_max: int = 12) -> dict:
    w = _need_live(conn, wid)
    ex = db.exercise_row(conn, exercise_id)
    if not ex:
        raise ScheduleError('Unknown exercise.')
    pos = (conn.execute('SELECT COALESCE(MAX(position), -1) + 1 FROM workout_exercises WHERE workout_id=?', (wid,)).fetchone()[0])
    sug, _ = _suggest_for(conn, ex, sets, rep_min, rep_max, exclude_workout=wid)
    weid = _add_we(conn, wid, ex, pos, sets, rep_min, rep_max, sug)
    _prefill_sets(conn, weid, sets, bool(ex['is_unilateral']), sug, rep_min)
    db.log_event(conn, 'exercise_added', f"{ex['name']} added to {w['name']} on {schedule.dlabel(w['date'])}.",
                 ref_date=w['date'], workout_id=wid)
    conn.commit()
    return {'workout_exercise_id': weid}


def remove_exercise(conn, weid: int) -> dict:
    r = _we(conn, weid)
    if conn.execute('SELECT 1 FROM sets WHERE workout_exercise_id=? AND completed=1', (weid,)).fetchone():
        raise ScheduleError('This exercise has logged sets. Delete them first, or leave it and finish as partial.')
    conn.execute('DELETE FROM sets WHERE workout_exercise_id=?', (weid,))
    conn.execute("UPDATE workout_exercises SET status='removed' WHERE id=?", (weid,))
    db.log_event(conn, 'exercise_removed', f"{r['name']} removed from the session.", workout_id=r['workout_id'])
    conn.commit()
    return {'ok': True}


def substitute_exercise(conn, weid: int, new_exercise_id: int) -> dict:
    r = _we(conn, weid)
    if conn.execute('SELECT 1 FROM sets WHERE workout_exercise_id=? AND completed=1', (weid,)).fetchone():
        raise ScheduleError('Sets are already logged on this exercise; substitute before logging.')
    ex = db.exercise_row(conn, new_exercise_id)
    if not ex:
        raise ScheduleError('Unknown exercise.')
    sug, _ = _suggest_for(conn, ex, r['target_sets'], r['rep_min'], r['rep_max'], exclude_workout=r['workout_id'])
    conn.execute('DELETE FROM sets WHERE workout_exercise_id=?', (weid,))
    conn.execute("UPDATE workout_exercises SET status='removed' WHERE id=?", (weid,))
    new = _add_we(conn, r['workout_id'], ex, r['position'], r['target_sets'], r['rep_min'], r['rep_max'], sug,
                  substituted_from=r['substituted_from'] or r['name'])
    _prefill_sets(conn, new, r['target_sets'], bool(ex['is_unilateral']), sug, r['rep_min'])
    db.log_event(conn, 'substitution', f"{r['name']} substituted with {ex['name']}.", workout_id=r['workout_id'],
                 details={'from': r['name'], 'to': ex['name']})
    conn.commit()
    return {'workout_exercise_id': new}


def reorder_exercises(conn, wid: int, ordered_ids: list[int]) -> dict:
    _need_live(conn, wid)
    have = {r['id'] for r in conn.execute("SELECT id FROM workout_exercises WHERE workout_id=? AND status!='removed'", (wid,))}
    if set(ordered_ids) != have:
        raise ScheduleError('Reorder list does not match the session exercises.')
    for pos, weid in enumerate(ordered_ids):
        conn.execute('UPDATE workout_exercises SET position=? WHERE id=?', (pos, weid))
    conn.commit()
    return {'ok': True}


# ── finishing ────────────────────────────────────────────────────────────
def finish_workout(conn, wid: int, *, fatigue=None, soreness=None, pain_notes=None, notes=None,
                   started_at: str | None = None, ended_at: str | None = None,
                   auto: bool = False, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    w = _need_live(conn, wid)
    start = datetime.fromisoformat(started_at) if started_at else (
        datetime.fromisoformat(w['started_at']) if w['started_at'] else None)
    last_log = conn.execute(
        "SELECT MAX(s.logged_at) FROM sets s JOIN workout_exercises we ON we.id=s.workout_exercise_id "
        "WHERE we.workout_id=? AND s.completed=1", (wid,)).fetchone()[0]
    if ended_at:
        end = datetime.fromisoformat(ended_at)
    elif auto:
        end = datetime.fromisoformat(last_log) if last_log else start
    elif w['date'] != now.date().isoformat():
        end = None                      # catch-up entry for another day: duration unknown unless supplied
    else:
        end = now
    if start and end and end < start:
        raise ScheduleError('End time is before start time.')
    duration = round((end - start).total_seconds() / 60, 1) if (start and end) else None

    done_sets = total_req = 0
    parts = []
    for we in conn.execute("SELECT * FROM workout_exercises WHERE workout_id=? AND status!='removed'", (wid,)).fetchall():
        n_done = conn.execute('SELECT COUNT(*) FROM sets WHERE workout_exercise_id=? AND completed=1 AND is_warmup=0',
                              (we['id'],)).fetchone()[0]
        sides = 2 if we['is_unilateral'] else 1
        req = (we['target_sets'] or 1) * sides
        st = 'completed' if n_done >= req else ('partial' if n_done else 'skipped')
        conn.execute('UPDATE workout_exercises SET status=? WHERE id=?', (st, we['id']))
        done_sets += min(n_done, req)
        total_req += req
        parts.append((we['name'], st))
        if n_done == 0:
            conn.execute('DELETE FROM sets WHERE workout_exercise_id=? AND completed=0', (we['id'],))
    conn.execute('DELETE FROM sets WHERE completed=0 AND workout_exercise_id IN '
                 '(SELECT id FROM workout_exercises WHERE workout_id=?)', (wid,))

    fat = _num(fatigue, 'Fatigue', 1, 5, integer=True)
    common = dict(ended_at=end.isoformat(timespec='seconds') if end else None, duration_min=duration, fatigue=fat,
                  soreness=(soreness or '').strip()[:1000] or None, pain_notes=(pain_notes or '').strip()[:1000] or None,
                  notes=(notes or '').strip()[:2000] or None)
    if started_at:
        common['started_at'] = start.isoformat(timespec='seconds')
    if done_sets == 0:
        schedule._touch(conn, wid, status='skipped', skip_reason='No sets were logged', **common)
        msg = f"{w['name']} ended with no sets logged and is recorded as skipped. The rotation does not advance."
        db.log_event(conn, 'finish', msg, ref_date=w['date'], workout_id=wid)
        conn.commit()
        return {'explanation': msg, 'status': 'skipped'}

    all_done = all(st == 'completed' for _, st in parts)
    status = 'completed' if all_done else 'partial'
    schedule._touch(conn, wid, status=status, **common)
    ratio = done_sets / total_req if total_req else 0
    thr = float(schedule.sched(conn).get('partial_advance_ratio', 0.5))
    pend_before = schedule.next_code(conn)
    advance = status == 'completed' or ratio >= thr
    advanced = schedule.advance_if_pending(conn, w['template_code']) if advance else False
    nxt = schedule.tmpl_name(conn, schedule.next_code(conn))
    if status == 'completed':
        msg = (f"{w['name']} completed. Rotation advances: {nxt} is next." if advanced else
               f"{w['name']} completed. It was a manual override, so {schedule.tmpl_name(conn, pend_before)} stays next.")
    else:
        missed = ', '.join(n for n, st in parts if st != 'completed')
        if advance:
            msg = (f"{w['name']} partially completed ({done_sets}/{total_req} working sets, at least "
                   f"{int(thr * 100)}%), so it counts as done. Unfinished: {missed}. They are not carried over or combined. ")
            msg += (f'{nxt} is next.' if advanced else f'{schedule.tmpl_name(conn, pend_before)} stays next (manual override).')
        else:
            msg = (f"{w['name']} partially completed ({done_sets}/{total_req} working sets, under "
                   f"{int(thr * 100)}%), so it stays pending and is scheduled again on the next training day. "
                   f"Unfinished: {missed}.")
    db.log_event(conn, 'finish', msg, ref_date=w['date'], workout_id=wid,
                 details={'status': status, 'sets_done': done_sets, 'sets_target': total_req, 'auto': auto})
    conn.commit()
    return {'explanation': msg, 'status': status}
