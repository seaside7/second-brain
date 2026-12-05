"""High-level operations used by the API: today view, templates, exercises, scans, settings."""
from __future__ import annotations

import base64
import json
import re
import uuid
from datetime import datetime

from . import catalog, db, schedule, workouts
from .schedule import ScheduleError


# ── today / schedule ─────────────────────────────────────────────────────
def get_today(conn, now: datetime | None = None) -> dict:
    now = now or db.now_wib()
    schedule.sync(conn, now)
    s = schedule.sched(conn)
    today = now.date()
    row = conn.execute('SELECT id FROM workouts WHERE date=?', (today.isoformat(),)).fetchone()
    workout = workouts.get_workout(conn, row['id']) if row else None
    out = {'date': today.isoformat(), 'label': schedule.dlabel(today), 'weekday': today.weekday(),
           'is_training_day': today.weekday() in s.get('training_days', []),
           'window': f"{s.get('window_start', '11:00')}-{s.get('window_end', '13:00')}",
           'timezone': s.get('timezone', 'Asia/Jakarta'),
           'workout': workout, 'recovery': None, 'next_code': schedule.next_code(conn),
           'next_name': schedule.tmpl_name(conn, schedule.next_code(conn))}
    if workout and workout['status'] == 'scheduled' and workout['template_code']:
        at = schedule.planned_at(conn, today, now)
        conflicts = schedule.recovery_check(conn, workout['template_code'], at, exclude_workout=workout['id'])
        if conflicts:
            alt = schedule.alternative_for(conn, workout['template_code'], at, exclude_workout=workout['id'])
            out['recovery'] = {
                'conflicts': conflicts, 'alternative': alt,
                'explanation': ('Recovery: ' + ', '.join(f"{c['label']} last trained {c['hours_since']:g} h ago"
                                                         for c in conflicts)
                                + f" (about {s.get('recovery_hours', 48)} h is recommended). Suggested: "
                                + (f"{alt['name']} instead (the pending {workout['name']} stays next)."
                                   if alt['type'] == 'workout' else 'take a rest day (the pending workout moves to the next training day).'))}
    out['upcoming'] = schedule.project(conn, 10, now)
    out['notes'] = recent_events(conn, 6, kinds=('skip', 'auto_skip', 'reschedule', 'override', 'rest', 'restore',
                                                 'manual_add', 'finish'))
    return out


def recent_events(conn, limit: int = 20, kinds: tuple | None = None) -> list[dict]:
    q = 'SELECT * FROM events'
    args: list = []
    if kinds:
        q += f" WHERE kind IN ({','.join('?' * len(kinds))})"
        args += list(kinds)
    q += ' ORDER BY id DESC LIMIT ?'
    args.append(limit)
    return [dict(r) for r in conn.execute(q, args)]


# ── templates & exercises ────────────────────────────────────────────────
def list_templates(conn) -> list[dict]:
    rot = schedule.rotation(conn)
    out = []
    for t in conn.execute('SELECT code FROM templates WHERE active=1 ORDER BY id').fetchall():
        d = db.template_by_code(conn, t['code'])
        d['in_rotation'] = t['code'] in rot
        out.append(d)
    return out


def _slug(name: str) -> str:
    return re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')[:24] or 'workout'


def save_template(conn, code: str | None, name: str, focus: str | None, exercises: list[dict]) -> dict:
    name = (name or '').strip()
    if not name:
        raise ScheduleError('Workout name is required.')
    if not exercises:
        raise ScheduleError('A workout needs at least one exercise.')
    rows = []
    for e in exercises:
        ex = db.exercise_row(conn, int(e['exercise_id']))
        if not ex:
            raise ScheduleError('Unknown exercise in template.')
        sets, lo, hi = int(e.get('sets', 3)), int(e.get('rep_min', 8)), int(e.get('rep_max', 12))
        if not (1 <= sets <= 20 and 1 <= lo <= hi <= 100):
            raise ScheduleError(f"Invalid sets/reps for {ex['name']}.")
        rows.append((ex, sets, lo, hi))
    ts = db.now_wib().isoformat()
    before = db.template_by_code(conn, code) if code else None
    if before is None:
        code = code or _slug(name)
        while conn.execute('SELECT 1 FROM templates WHERE code=?', (code,)).fetchone():
            code = f'{code}_{uuid.uuid4().hex[:3]}'
        conn.execute('INSERT INTO templates(code, name, focus, updated_at) VALUES (?,?,?,?)', (code, name, focus, ts))
    else:
        conn.execute('UPDATE templates SET name=?, focus=?, active=1, updated_at=? WHERE code=?', (name, focus, ts, code))
        conn.execute('DELETE FROM template_exercises WHERE template_id=?', (before['id'],))
    tid = conn.execute('SELECT id FROM templates WHERE code=?', (code,)).fetchone()[0]
    for pos, (ex, sets, lo, hi) in enumerate(rows):
        conn.execute('INSERT INTO template_exercises(template_id, exercise_id, position, sets, rep_min, rep_max) '
                     'VALUES (?,?,?,?,?,?)', (tid, ex['id'], pos, sets, lo, hi))
    if before:
        old = {e['name']: (e['sets'], e['rep_min'], e['rep_max']) for e in before['exercises']}
        new = {ex['name']: (sets, lo, hi) for ex, sets, lo, hi in rows}
        added = [n for n in new if n not in old]
        removed = [n for n in old if n not in new]
        changed = [f'{n} {old[n][0]}x{old[n][1]}-{old[n][2]} -> {new[n][0]}x{new[n][1]}-{new[n][2]}'
                   for n in new if n in old and old[n] != new[n]]
        order_changed = [e['name'] for e in before['exercises'] if e['name'] in new] != \
                        [ex['name'] for ex, *_ in rows if ex['name'] in old]
        bits = []
        if added: bits.append('added ' + ', '.join(added))
        if removed: bits.append('removed ' + ', '.join(removed))
        if changed: bits.append('changed ' + '; '.join(changed))
        if order_changed: bits.append('reordered')
        if name != before['name']: bits.append(f"renamed from {before['name']}")
        summary = f"Template {name} edited: " + ('; '.join(bits) if bits else 'no content change') + '.'
        details = {'added': added, 'removed': removed, 'changed': changed, 'reordered': order_changed}
    else:
        summary = f'Template {name} created with {len(rows)} exercises.'
        details = {'exercises': [ex['name'] for ex, *_ in rows]}
    db.log_event(conn, 'template', summary, details=details)
    conn.commit()
    return db.template_by_code(conn, code)


def delete_template(conn, code: str) -> dict:
    if code in schedule.rotation(conn):
        raise ScheduleError('Remove the workout from the rotation (Settings) before deleting it.')
    t = db.template_by_code(conn, code)
    if not t:
        raise ScheduleError('Unknown workout.')
    conn.execute('UPDATE templates SET active=0, updated_at=? WHERE code=?', (db.now_wib().isoformat(), code))
    db.log_event(conn, 'template', f"Template {t['name']} archived (history kept).")
    conn.commit()
    return {'ok': True}


def create_exercise(conn, f: dict) -> dict:
    name = (f.get('name') or '').strip()
    if not name:
        raise ScheduleError('Exercise name is required.')
    if conn.execute('SELECT 1 FROM exercises WHERE name=?', (name,)).fetchone():
        raise ScheduleError('An exercise with that name already exists.')
    eq, wm = f.get('equipment', 'machine'), f.get('weight_mode', 'stack')
    if eq not in catalog.EQUIPMENT or wm not in catalog.WEIGHT_MODES:
        raise ScheduleError('Bad equipment or weight mode.')
    pm = [m for m in f.get('primary_muscles', []) if m in catalog.MUSCLES]
    if not pm:
        raise ScheduleError('Pick at least one primary muscle group.')
    sm = [m for m in f.get('secondary_muscles', []) if m in catalog.MUSCLES and m not in pm]
    inc = float(f.get('increment_kg') or 2.5)
    cur = conn.execute(
        'INSERT INTO exercises(name, equipment, weight_mode, is_compound, is_unilateral, increment_kg, '
        'primary_muscles, secondary_muscles, created_at) VALUES (?,?,?,?,?,?,?,?,?)',
        (name, eq, wm, 1 if f.get('is_compound') else 0, 1 if f.get('is_unilateral') else 0, inc,
         json.dumps(pm), json.dumps(sm), db.now_wib().isoformat()))
    db.log_event(conn, 'exercise_created', f'Custom exercise {name} created.')
    conn.commit()
    return db.exercise_row(conn, cur.lastrowid)


def update_exercise_def(conn, exercise_id: int, f: dict) -> dict:
    ex = db.exercise_row(conn, exercise_id)
    if not ex:
        raise ScheduleError('Unknown exercise.')
    upd = {}
    if 'increment_kg' in f:
        inc = float(f['increment_kg'])
        if not (0.25 <= inc <= 25):
            raise ScheduleError('Increment must be between 0.25 and 25 kg.')
        upd['increment_kg'] = inc
    if 'weight_mode' in f and f['weight_mode'] in catalog.WEIGHT_MODES:
        upd['weight_mode'] = f['weight_mode']
    if 'is_compound' in f:
        upd['is_compound'] = 1 if f['is_compound'] else 0
    if upd:
        conn.execute(f"UPDATE exercises SET {', '.join(k + '=?' for k in upd)} WHERE id=?", [*upd.values(), exercise_id])
        db.log_event(conn, 'exercise_edit', f"Exercise {ex['name']} updated: " + ', '.join(f'{k}={v}' for k, v in upd.items()) + '.')
        conn.commit()
    return db.exercise_row(conn, exercise_id)


# ── body composition scans ───────────────────────────────────────────────
SCAN_FIELDS = list(catalog.SCAN_METRICS.keys())


def _scan_payload(f: dict) -> dict:
    p: dict = {}
    for k in SCAN_FIELDS:
        if k in f:
            v = f[k]
            if v is None or v == '':
                p[k] = None
            else:
                try:
                    p[k] = float(v)
                except (TypeError, ValueError):
                    raise ScheduleError(f'{catalog.SCAN_METRICS[k][0]} must be a number.')
                if p[k] < 0 or p[k] > 1000:
                    raise ScheduleError(f'{catalog.SCAN_METRICS[k][0]} is out of range.')
    if 'bf_pct' in p and p['bf_pct'] is not None and p['bf_pct'] > 70:
        raise ScheduleError('Body fat percentage looks wrong.')
    return p


def add_scan(conn, f: dict) -> dict:
    d = (f.get('scan_date') or '').strip()
    try:
        datetime.fromisoformat(d)
    except ValueError:
        raise ScheduleError('Scan date is required (YYYY-MM-DD).')
    cond = f.get('condition', 'unknown')
    if cond not in catalog.SCAN_CONDITIONS:
        raise ScheduleError('Bad measurement condition.')
    p = _scan_payload(f)
    if p.get('weight_kg') is None:
        raise ScheduleError('Body weight is required.')
    ts = db.now_wib().isoformat()
    cols = ['scan_date', 'scan_time', 'condition', 'notes', 'source', 'created_at', 'updated_at', *p.keys()]
    vals = [d, (f.get('scan_time') or None), cond, (f.get('notes') or '').strip()[:1000] or None, 'evolt', ts, ts, *p.values()]
    cur = conn.execute(f'INSERT INTO body_scans({",".join(cols)}) VALUES ({",".join("?" * len(cols))})', vals)
    db.log_event(conn, 'scan', f"Body scan recorded for {d} ({catalog.SCAN_CONDITIONS[cond]}).", ref_date=d)
    conn.commit()
    return get_scan(conn, cur.lastrowid)


def update_scan(conn, scan_id: int, f: dict) -> dict:
    if not conn.execute('SELECT 1 FROM body_scans WHERE id=?', (scan_id,)).fetchone():
        raise ScheduleError('Scan not found.')
    p = _scan_payload(f)
    for k in ('scan_date', 'scan_time', 'notes'):
        if k in f:
            p[k] = (f[k] or None)
    if 'condition' in f:
        if f['condition'] not in catalog.SCAN_CONDITIONS:
            raise ScheduleError('Bad measurement condition.')
        p['condition'] = f['condition']
    if p:
        p['updated_at'] = db.now_wib().isoformat()
        conn.execute(f"UPDATE body_scans SET {', '.join(k + '=?' for k in p)} WHERE id=?", [*p.values(), scan_id])
        conn.commit()
    return get_scan(conn, scan_id)


def delete_scan(conn, scan_id: int) -> dict:
    r = conn.execute('SELECT * FROM body_scans WHERE id=?', (scan_id,)).fetchone()
    if not r:
        raise ScheduleError('Scan not found.')
    if r['is_baseline']:
        raise ScheduleError('The baseline scan cannot be deleted (you can edit it).')
    for a in conn.execute('SELECT stored_as FROM scan_attachments WHERE scan_id=?', (scan_id,)).fetchall():
        try:
            (db.UPLOAD_DIR / a['stored_as']).unlink(missing_ok=True)
        except OSError:
            pass
    conn.execute('DELETE FROM body_scans WHERE id=?', (scan_id,))
    db.log_event(conn, 'scan', f"Body scan of {r['scan_date']} deleted.", ref_date=r['scan_date'])
    conn.commit()
    return {'ok': True}


def get_scan(conn, scan_id: int) -> dict | None:
    r = conn.execute('SELECT * FROM body_scans WHERE id=?', (scan_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d['condition_label'] = catalog.SCAN_CONDITIONS.get(d['condition'], d['condition'])
    d['attachments'] = [dict(a) for a in conn.execute(
        'SELECT id, filename, mime FROM scan_attachments WHERE scan_id=? ORDER BY id', (scan_id,))]
    return d


_OK_MIME = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.pdf': 'application/pdf'}


def attach_to_scan(conn, scan_id: int, filename: str, b64data: str) -> dict:
    if not conn.execute('SELECT 1 FROM body_scans WHERE id=?', (scan_id,)).fetchone():
        raise ScheduleError('Scan not found.')
    ext = ('.' + filename.rsplit('.', 1)[-1].lower()) if '.' in filename else ''
    if ext not in _OK_MIME:
        raise ScheduleError('Attach a PNG, JPG, WEBP or PDF file.')
    try:
        raw = base64.b64decode(b64data.split(',', 1)[-1], validate=False)
    except Exception:
        raise ScheduleError('Could not read the file.')
    if not raw or len(raw) > 8 * 1024 * 1024:
        raise ScheduleError('File must be between 1 byte and 8 MB.')
    db.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    stored = f'{scan_id}_{uuid.uuid4().hex[:10]}{ext}'
    (db.UPLOAD_DIR / stored).write_bytes(raw)
    safe = re.sub(r'[^\w.\- ]+', '_', filename)[:80]
    conn.execute('INSERT INTO scan_attachments(scan_id, filename, stored_as, mime, created_at) VALUES (?,?,?,?,?)',
                 (scan_id, safe, stored, _OK_MIME[ext], db.now_wib().isoformat()))
    conn.commit()
    return get_scan(conn, scan_id)


def attachment_file(conn, att_id: int):
    r = conn.execute('SELECT * FROM scan_attachments WHERE id=?', (att_id,)).fetchone()
    if not r:
        return None
    p = (db.UPLOAD_DIR / r['stored_as']).resolve()
    if db.UPLOAD_DIR.resolve() not in p.parents or not p.exists():
        return None
    return p, r['mime'], r['filename']


def delete_attachment(conn, att_id: int) -> dict:
    r = conn.execute('SELECT * FROM scan_attachments WHERE id=?', (att_id,)).fetchone()
    if r:
        try:
            (db.UPLOAD_DIR / r['stored_as']).unlink(missing_ok=True)
        except OSError:
            pass
        conn.execute('DELETE FROM scan_attachments WHERE id=?', (att_id,))
        conn.commit()
    return {'ok': True}


# ── settings ─────────────────────────────────────────────────────────────
def get_settings(conn) -> dict:
    return {k: db.get_setting(conn, k) for k in ('targets', 'schedule', 'rotation', 'rest_timer')} | {
        'next_code': schedule.next_code(conn),
        'weight_modes': catalog.WEIGHT_MODES, 'muscles': catalog.MUSCLES,
        'equipment': list(catalog.EQUIPMENT), 'conditions': catalog.SCAN_CONDITIONS,
        'metrics': {k: {'label': v[0], 'unit': v[1], 'decimals': v[2], 'primary': v[3]}
                    for k, v in catalog.SCAN_METRICS.items()},
    }


def _range(v, name):
    out = {}
    for k in ('min', 'max'):
        x = v.get(k) if isinstance(v, dict) else None
        out[k] = None if x in (None, '') else float(x)
    if out['min'] is not None and out['max'] is not None and out['min'] > out['max']:
        raise ScheduleError(f'{name}: min is above max.')
    return out


def update_settings(conn, f: dict) -> dict:
    changed = []
    if 'targets' in f:
        t = db.get_setting(conn, 'targets')
        for k in ('weight_kg', 'smm_kg', 'bf_pct', 'visceral_level'):
            if k in f['targets']:
                t[k] = _range(f['targets'][k], k)
        if 'notes' in f['targets']:
            t['notes'] = (f['targets']['notes'] or '')[:500]
        db.set_setting(conn, 'targets', t)
        changed.append('targets')
    if 'schedule' in f:
        s = db.get_setting(conn, 'schedule')
        inc = f['schedule']
        if 'training_days' in inc:
            days = sorted({int(x) for x in inc['training_days'] if 0 <= int(x) <= 6})
            if not days:
                raise ScheduleError('Pick at least one training day.')
            s['training_days'] = days
        for k in ('window_start', 'window_end'):
            if k in inc:
                if not re.fullmatch(r'\d{2}:\d{2}', str(inc[k])):
                    raise ScheduleError('Time must be HH:MM.')
                s[k] = inc[k]
        for k, lo, hi in (('recovery_hours', 12, 120), ('recovery_tolerance_hours', 0, 12), ('partial_advance_ratio', 0.1, 1)):
            if k in inc:
                v = float(inc[k])
                if not (lo <= v <= hi):
                    raise ScheduleError(f'{k} must be between {lo} and {hi}.')
                s[k] = v
        db.set_setting(conn, 'schedule', s)
        changed.append('schedule')
    if 'rotation' in f:
        rot = [c for c in f['rotation'] if db.template_by_code(conn, c)]
        if not rot:
            raise ScheduleError('The rotation needs at least one workout.')
        db.set_setting(conn, 'rotation', rot)
        if db.get_setting(conn, 'next_code') not in rot:
            db.set_setting(conn, 'next_code', rot[0])
        changed.append('rotation')
    if 'rest_timer' in f:
        rt = db.get_setting(conn, 'rest_timer')
        for kind in ('compound', 'isolation'):
            if kind in f['rest_timer']:
                for k in ('min', 'max', 'default'):
                    if k in f['rest_timer'][kind]:
                        rt[kind][k] = int(f['rest_timer'][kind][k])
        db.set_setting(conn, 'rest_timer', rt)
        changed.append('rest_timer')
    if changed:
        db.log_event(conn, 'settings', 'Settings changed: ' + ', '.join(changed) + '.', details={k: f[k] for k in changed})
        conn.commit()
    return get_settings(conn)
