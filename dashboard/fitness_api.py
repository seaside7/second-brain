"""Workout & Fitness API routes for the dashboard server.

Same delegate pattern as transactions_api / trading_api: ``route_get(handler)``
and ``route_post(handler)`` are called from server.py dispatch. Personal-only
(rejects the samudera view). Restricted roles never reach these routes because
access.py denies anything not on their allowlist.

All logic lives in `.agent/skills/fitness/scripts/fitness` (deterministic rules,
no AI calls).
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

_SKILL_DIR = Path(__file__).resolve().parent.parent / '.agent' / 'skills' / 'fitness' / 'scripts'
if str(_SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(_SKILL_DIR))

try:
    from fitness import db, report, schedule, service, stats, workouts
    from fitness.schedule import ScheduleError
    _IMPORTS_OK = True
except ImportError as exc:          # reportlab missing, etc.
    _IMPORTS_OK = False
    _IMPORT_ERR = str(exc)
    ScheduleError = ValueError      # type: ignore

MAX_BODY = 16 * 1024 * 1024


def _ok(handler, data: dict | None = None) -> None:
    handler._send_json(200, json.dumps({'ok': True, **(data or {})}, ensure_ascii=False, default=str))


def _err(handler, status: int, message: str) -> None:
    handler._send_json(status, json.dumps({'ok': False, 'error': message}))


def _qs(handler) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(handler.path).query).items()}


def _body(handler) -> dict:
    n = int(handler.headers.get('Content-Length', 0) or 0)
    if n <= 0:
        return {}
    if n > MAX_BODY:
        raise ScheduleError('Upload too large.')
    return json.loads(handler.rfile.read(n).decode('utf-8') or '{}')


def _guard(handler) -> bool:
    if getattr(handler, 'ws', None) == 'samudera':
        _err(handler, 403, 'Not available in samudera mode')
        return False
    if not _IMPORTS_OK:
        _err(handler, 500, f'Fitness module not available: {_IMPORT_ERR}')
        return False
    return True


def _int(v, name='id') -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ScheduleError(f'{name} is required.')


def _run(handler, fn) -> None:
    conn = None
    try:
        conn = db.connect()
        schedule.sync(conn)
        fn(conn)
    except ScheduleError as e:
        _err(handler, 400, str(e))
    except json.JSONDecodeError:
        _err(handler, 400, 'Bad JSON')
    except Exception as e:
        traceback.print_exc()
        _err(handler, 500, f'Fitness error: {e}')
    finally:
        if conn is not None:
            conn.close()


# ── GET ──────────────────────────────────────────────────────────────────
def route_get(handler) -> None:
    if not _guard(handler):
        return
    path = urlsplit(handler.path).path
    q = _qs(handler)

    def go(conn):
        if path == '/api/fitness/today':
            _ok(handler, service.get_today(conn))
        elif path == '/api/fitness/dashboard':
            _ok(handler, stats.dashboard(conn))
        elif path == '/api/fitness/workout':
            w = workouts.get_workout(conn, _int(q.get('id')))
            if not w:
                _err(handler, 404, 'Workout not found')
            else:
                _ok(handler, {'workout': w})
        elif path == '/api/fitness/calendar':
            month = q.get('month') or db.now_wib().strftime('%Y-%m')
            _ok(handler, {'month': month, 'days': stats.calendar_month(conn, month)})
        elif path == '/api/fitness/history':
            limit = min(int(q.get('limit') or 30), 200)
            offset = max(int(q.get('offset') or 0), 0)
            rows = [dict(r) for r in conn.execute(
                'SELECT * FROM workouts ORDER BY date DESC, id DESC LIMIT ? OFFSET ?', (limit, offset))]
            _ok(handler, {'workouts': rows})
        elif path == '/api/fitness/templates':
            _ok(handler, {'templates': service.list_templates(conn), 'rotation': schedule.rotation(conn),
                          'next_code': schedule.next_code(conn)})
        elif path == '/api/fitness/exercises':
            _ok(handler, {'exercises': db.all_exercises(conn, active_only=True)})
        elif path == '/api/fitness/scans':
            body = stats.body_summary(conn)
            for s in body['scans']:
                s['attachments'] = (service.get_scan(conn, s['id']) or {}).get('attachments', [])
            _ok(handler, {'summary': body, 'targets': stats.target_progress(conn)})
        elif path == '/api/fitness/settings':
            _ok(handler, {'settings': service.get_settings(conn)})
        elif path == '/api/fitness/events':
            _ok(handler, {'events': service.recent_events(conn, min(int(q.get('limit') or 30), 200))})
        elif path == '/api/fitness/report/preview':
            per = stats.resolve_period(conn, q.get('period') or '30d', q.get('start'), q.get('end'))
            c = stats.consistency(conn, per['start'], per['end'])
            c.pop('rows', None)
            _ok(handler, {'period': per, 'summary': c, 'filename': report.filename_for(per['start'], per['end'])})
        elif path == '/api/fitness/report':
            data, name = report.build_report(conn, q.get('period') or '30d', q.get('start'), q.get('end'))
            handler.send_response(200)
            handler.send_header('Content-Type', 'application/pdf')
            handler.send_header('Content-Disposition', f'attachment; filename="{name}"')
            handler.send_header('Content-Length', str(len(data)))
            handler.send_header('Cache-Control', 'no-store')
            handler.end_headers()
            handler.wfile.write(data)
        elif path == '/api/fitness/scan/file':
            f = service.attachment_file(conn, _int(q.get('id')))
            if not f:
                _err(handler, 404, 'File not found')
                return
            p, mime, name = f
            data = p.read_bytes()
            handler.send_response(200)
            handler.send_header('Content-Type', mime or 'application/octet-stream')
            handler.send_header('Content-Disposition', 'inline; filename="%s"' % name.replace('"', ''))
            handler.send_header('Content-Length', str(len(data)))
            handler.send_header('Cache-Control', 'private, max-age=3600')
            handler.send_header('X-Content-Type-Options', 'nosniff')
            handler.end_headers()
            handler.wfile.write(data)
        else:
            _err(handler, 404, 'Unknown fitness route')

    _run(handler, go)


# ── POST ─────────────────────────────────────────────────────────────────
def route_post(handler) -> None:
    if not _guard(handler):
        return
    path = urlsplit(handler.path).path

    def go(conn):
        b = _body(handler)
        r = path.removeprefix('/api/fitness/')
        out: dict
        if r == 'workout/start':
            out = workouts.start_workout(conn, _int(b.get('id')))
        elif r == 'workout/skip':
            out = schedule.skip(conn, _int(b.get('id')), b.get('reason'))
        elif r == 'workout/restore':
            out = schedule.restore(conn, _int(b.get('id')))
        elif r == 'workout/reschedule':
            out = schedule.reschedule(conn, _int(b.get('id')), b.get('date') or '', b.get('time'))
        elif r == 'workout/template':
            out = schedule.change_template(conn, _int(b.get('id')), b.get('code') or '')
        elif r == 'workout/rest':
            out = schedule.take_rest(conn, int(b['id']) if b.get('id') else None, b.get('date'))
        elif r == 'workout/add':
            out = schedule.add_workout(conn, b.get('date') or '', b.get('code') or '')
        elif r == 'workout/finish':
            out = workouts.finish_workout(conn, _int(b.get('id')), fatigue=b.get('fatigue'), soreness=b.get('soreness'),
                                          pain_notes=b.get('pain_notes'), notes=b.get('notes'),
                                          started_at=b.get('started_at') or None, ended_at=b.get('ended_at') or None)
        elif r == 'rotation/next':
            out = schedule.set_next(conn, b.get('code') or '')
        elif r == 'set/add':
            out = workouts.add_set(conn, _int(b.get('workout_exercise_id')), is_warmup=bool(b.get('is_warmup')),
                                   side=b.get('side') or 'both')
        elif r == 'set/update':
            out = workouts.update_set(conn, _int(b.get('id')), b)
        elif r == 'set/delete':
            out = workouts.delete_set(conn, _int(b.get('id')))
        elif r == 'exercise/update':
            out = workouts.update_exercise(conn, _int(b.get('id')), b)
        elif r == 'exercise/add':
            out = workouts.add_exercise(conn, _int(b.get('workout_id')), _int(b.get('exercise_id'), 'exercise_id'),
                                        int(b.get('sets') or 3), int(b.get('rep_min') or 8), int(b.get('rep_max') or 12))
        elif r == 'exercise/remove':
            out = workouts.remove_exercise(conn, _int(b.get('id')))
        elif r == 'exercise/substitute':
            out = workouts.substitute_exercise(conn, _int(b.get('id')), _int(b.get('exercise_id'), 'exercise_id'))
        elif r == 'exercise/reorder':
            out = workouts.reorder_exercises(conn, _int(b.get('workout_id')), [int(x) for x in b.get('order', [])])
        elif r == 'exercise/define':
            out = {'exercise': service.create_exercise(conn, b)}
        elif r == 'exercise/define/update':
            out = {'exercise': service.update_exercise_def(conn, _int(b.get('id')), b)}
        elif r == 'template/save':
            out = {'template': service.save_template(conn, b.get('code'), b.get('name'), b.get('focus'), b.get('exercises') or [])}
        elif r == 'template/delete':
            out = service.delete_template(conn, b.get('code') or '')
        elif r == 'scan/add':
            out = {'scan': service.add_scan(conn, b)}
        elif r == 'scan/update':
            out = {'scan': service.update_scan(conn, _int(b.get('id')), b)}
        elif r == 'scan/delete':
            out = service.delete_scan(conn, _int(b.get('id')))
        elif r == 'scan/attach':
            out = {'scan': service.attach_to_scan(conn, _int(b.get('id')), b.get('filename') or '', b.get('data') or '')}
        elif r == 'scan/attachment/delete':
            out = service.delete_attachment(conn, _int(b.get('id')))
        elif r == 'settings/update':
            out = {'settings': service.update_settings(conn, b)}
        else:
            _err(handler, 404, 'Unknown fitness route')
            return
        _ok(handler, out)

    _run(handler, go)
