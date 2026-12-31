"""AI Content Studio - job state machine.

Legal transitions are validated here (server side); every transition is
written to the `transition` audit table inside the same transaction.
"""
from __future__ import annotations

import sqlite3

from schema import now

STATES = (
    'DISCOVERED', 'RESEARCHING', 'SCRIPT_DRAFT', 'SCRIPT_QA',
    'SCRIPT_APPROVAL_PENDING', 'APPROVED_FOR_PRODUCTION', 'GENERATING_ASSETS',
    'ASSEMBLING', 'VIDEO_QA', 'VIDEO_APPROVAL_PENDING', 'APPROVED_FOR_PUBLICATION',
    'SCHEDULED', 'PUBLISHED', 'ANALYZED',
    'REVISION_REQUESTED', 'HUMAN_ESCALATION', 'REJECTED', 'FAILED', 'CANCELLED',
    'PUBLISH_UNCERTAIN', 'BUDGET_PAUSED',
    # production (plan v2)
    'IMPORTED', 'STORYBOARDED', 'COST_APPROVAL_PENDING', 'PREVIEWS_DELIVERED', 'NEEDS_REAPPROVAL',
)
TERMINAL = {'ANALYZED', 'REJECTED', 'CANCELLED'}

_FORWARD = {
    'DISCOVERED': {'RESEARCHING'},
    'RESEARCHING': {'SCRIPT_DRAFT'},
    'SCRIPT_DRAFT': {'SCRIPT_QA', 'RESEARCHING'},   # a revised draft is re-researched
    'SCRIPT_QA': {'SCRIPT_APPROVAL_PENDING', 'SCRIPT_DRAFT', 'HUMAN_ESCALATION'},
    'SCRIPT_APPROVAL_PENDING': {'APPROVED_FOR_PRODUCTION', 'REVISION_REQUESTED'},
    'REVISION_REQUESTED': {'SCRIPT_DRAFT', 'RESEARCHING'},
    'HUMAN_ESCALATION': {'SCRIPT_DRAFT', 'SCRIPT_APPROVAL_PENDING', 'RESEARCHING'},
    'APPROVED_FOR_PRODUCTION': {'GENERATING_ASSETS'},
    'GENERATING_ASSETS': {'ASSEMBLING', 'NEEDS_REAPPROVAL'},
    'ASSEMBLING': {'VIDEO_QA'},
    'VIDEO_QA': {'VIDEO_APPROVAL_PENDING', 'GENERATING_ASSETS', 'ASSEMBLING', 'PREVIEWS_DELIVERED'},
    'VIDEO_APPROVAL_PENDING': {'APPROVED_FOR_PUBLICATION', 'REVISION_REQUESTED', 'GENERATING_ASSETS'},   # owner-approved revision
    'APPROVED_FOR_PUBLICATION': {'SCHEDULED'},
    'SCHEDULED': {'PUBLISHED', 'PUBLISH_UNCERTAIN'},
    'PUBLISH_UNCERTAIN': {'PUBLISHED', 'SCHEDULED'},   # only after reconciliation
    'PUBLISHED': {'ANALYZED'},
    'IMPORTED': {'STORYBOARDED', 'NEEDS_REAPPROVAL'},
    'STORYBOARDED': {'COST_APPROVAL_PENDING', 'NEEDS_REAPPROVAL'},
    'COST_APPROVAL_PENDING': {'GENERATING_ASSETS', 'STORYBOARDED', 'NEEDS_REAPPROVAL'},
    'NEEDS_REAPPROVAL': {'IMPORTED'},
    'PREVIEWS_DELIVERED': {'GENERATING_ASSETS'},          # next production budget, after narrator choice
    'BUDGET_PAUSED': {'RESEARCHING', 'SCRIPT_DRAFT', 'SCRIPT_QA', 'SCRIPT_APPROVAL_PENDING',
                      'GENERATING_ASSETS', 'ASSEMBLING', 'VIDEO_QA', 'SCHEDULED',
                      'IMPORTED', 'STORYBOARDED', 'COST_APPROVAL_PENDING'},   # resume after owner tops up
    'FAILED': {'RESEARCHING', 'SCRIPT_DRAFT', 'SCRIPT_QA', 'GENERATING_ASSETS',
               'ASSEMBLING', 'VIDEO_QA', 'SCHEDULED', 'IMPORTED', 'STORYBOARDED'},     # resume after a fix
}
# Any non-terminal state may fail, be rejected or be cancelled.
_ALWAYS = {'FAILED', 'REJECTED', 'CANCELLED', 'BUDGET_PAUSED'}


class IllegalTransition(Exception):
    pass


def allowed(src: str, dst: str) -> bool:
    if src not in STATES or dst not in STATES:
        return False
    if src in TERMINAL:
        return False
    if dst in _ALWAYS:
        return src != dst
    return dst in _FORWARD.get(src, set())


def transition(conn: sqlite3.Connection, job_id: int, dst: str, *,
               actor: str = 'system', reason: str = '', expect: str | None = None) -> str:
    """Move a job to `dst` atomically. `expect` guards against races: the job
    must still be in that state. Returns the previous state."""
    conn.execute('BEGIN IMMEDIATE')
    try:
        row = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()
        if row is None:
            raise IllegalTransition(f'job {job_id} not found')
        src = row['state']
        if expect is not None and src != expect:
            raise IllegalTransition(f'job {job_id} is {src}, expected {expect}')
        if not allowed(src, dst):
            raise IllegalTransition(f'{src} -> {dst} is not allowed')
        ts = now()
        conn.execute('UPDATE job SET state=?, updated_at=? WHERE id=?', (dst, ts, job_id))
        conn.execute('INSERT INTO transition(job_id, from_state, to_state, actor, reason, at) '
                     'VALUES (?,?,?,?,?,?)', (job_id, src, dst, actor, reason[:500], ts))
        conn.execute('COMMIT')
        return src
    except Exception:
        conn.execute('ROLLBACK')
        raise
