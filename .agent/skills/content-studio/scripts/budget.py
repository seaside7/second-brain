"""AI Content Studio - budget gate.

Flow for every paid call: estimate -> reserve (transactional, checks the
monthly, per-job and per-run caps against everything already reserved or
settled) -> call -> settle with the actual cost (or release on failure).
Concurrent reservations cannot exceed a cap because the check and insert run
inside one BEGIN IMMEDIATE transaction.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import config
from schema import now


class BudgetExceeded(Exception):
    pass


def month_key() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m')


def usd_to_idr(usd: float) -> float:
    return round(usd * config.get_float('USD_IDR_RATE'), 2)


def _spent(conn, where: str, args: tuple) -> float:
    # settled -> actual; reserved -> held amount; released -> 0
    row = conn.execute(
        'SELECT COALESCE(SUM(CASE WHEN status="settled" THEN settled_idr '
        'WHEN status="reserved" THEN amount_idr ELSE 0 END),0) AS s '
        f'FROM budget_reservation WHERE {where}', args).fetchone()
    return float(row['s'] or 0)


def committed(conn, *, month=None, job_id=None, run_id=None) -> float:
    if run_id is not None:
        return _spent(conn, 'run_id=?', (run_id,))
    if job_id is not None:
        return _spent(conn, 'job_id=?', (job_id,))
    return _spent(conn, 'month=?', (month or month_key(),))


def reserve(conn: sqlite3.Connection, *, provider: str, amount_idr: float,
            job_id=None, run_id=None, job_cap_idr=None) -> int:
    monthly_cap = config.get_float('MAX_MONTHLY_BUDGET_IDR')
    run_cap = config.get_float('MAX_RUN_COST_IDR')
    job_cap = float(job_cap_idr if job_cap_idr is not None else config.get_float('MAX_JOB_COST_IDR'))
    m = month_key()
    conn.execute('BEGIN IMMEDIATE')
    try:
        checks = [('monthly', committed(conn, month=m), monthly_cap)]
        if job_id is not None:
            checks.append(('job', committed(conn, job_id=job_id), job_cap))
        if run_id is not None:
            checks.append(('run', committed(conn, run_id=run_id), run_cap))
        for name, used, cap in checks:
            if used + amount_idr > cap:
                raise BudgetExceeded(
                    f'{name} cap: used Rp{used:,.0f} + estimate Rp{amount_idr:,.0f} > cap Rp{cap:,.0f}')
        ts = now()
        cur = conn.execute(
            'INSERT INTO budget_reservation(job_id, run_id, provider, amount_idr, month, created_at, updated_at) '
            'VALUES (?,?,?,?,?,?,?)', (job_id, run_id, provider, amount_idr, m, ts, ts))
        conn.execute('COMMIT')
        return cur.lastrowid
    except Exception:
        conn.execute('ROLLBACK')
        raise


def settle(conn, reservation_id: int, actual_idr: float) -> None:
    conn.execute("UPDATE budget_reservation SET status='settled', settled_idr=?, updated_at=? "
                 "WHERE id=? AND status='reserved'", (actual_idr, now(), reservation_id))


def release(conn, reservation_id: int) -> None:
    conn.execute("UPDATE budget_reservation SET status='released', settled_idr=0, updated_at=? "
                 "WHERE id=? AND status='reserved'", (now(), reservation_id))


def record_usage(conn, *, provider, model, units: dict, cost_usd: float, kind: str,
                 job_id=None, run_id=None, stage=None) -> None:
    conn.execute(
        'INSERT INTO usage_event(job_id, run_id, stage, provider, model, units_json, cost_usd, cost_idr, kind, created_at) '
        'VALUES (?,?,?,?,?,?,?,?,?,?)',
        (job_id, run_id, stage, provider, model, json.dumps(units), round(cost_usd, 6),
         usd_to_idr(cost_usd), kind, now()))


def thresholds_crossed(before_idr: float, after_idr: float) -> list[int]:
    cap = config.get_float('MAX_MONTHLY_BUDGET_IDR') or 1
    out = []
    for t in (int(x) for x in str(config.get('BUDGET_ALERT_THRESHOLDS')).split(',') if x.strip()):
        if before_idr / cap * 100 < t <= after_idr / cap * 100:
            out.append(t)
    return out
