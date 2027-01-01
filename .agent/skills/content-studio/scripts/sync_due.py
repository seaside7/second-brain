"""Automatic production-snapshot sync to the VPS, throttled, with safe retry.

The PC is the only writer of production data. The dashboard on the VPS reads a snapshot of content_studio.db.
Every push replaces the whole snapshot atomically (scp to a temp name, then mv), so a retry or a repeated push
can never duplicate a transaction or a row.

Called after pipeline commands (episode, bot, revise, produce, ...). It never changes a command's own result:
failures are recorded in the sync state file and retried at the next pipeline command after the retry interval.
State: .agent/workspaces/personal/state/vps_sync.json (gitignored). Times are stored in UTC and shown in WIB.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
STATE = REPO / '.agent' / 'workspaces' / 'personal' / 'state' / 'vps_sync.json'
MIN_INTERVAL = timedelta(minutes=10)      # a successful push is not repeated sooner than this
RETRY_INTERVAL = timedelta(minutes=5)     # after a failure, retry no sooner than this
WIB = timezone(timedelta(hours=7))


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _save(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding='utf-8')


def _parse(s: str | None):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def status() -> dict:
    st = _load()
    last_ok = _parse(st.get('last_ok_at'))
    return {'pending': bool(st.get('pending')),
            'last_ok_wib': last_ok.astimezone(WIB).strftime('%Y-%m-%d %H:%M WIB') if last_ok else None,
            'last_error': st.get('last_error'), 'attempts_since_ok': st.get('attempts_since_ok', 0)}


def flush(reason: str, *, force: bool = False, push=None) -> str:
    """Push the snapshot if it is due. Returns a short outcome string for logs."""
    now = datetime.now(timezone.utc)
    st = _load()
    last_ok = _parse(st.get('last_ok_at'))
    last_try = _parse(st.get('last_attempt_at'))
    if not force:
        if st.get('pending') and last_try and now - last_try < RETRY_INTERVAL:
            return 'skipped: retry not due yet'
        if not st.get('pending') and last_ok and now - last_ok < MIN_INTERVAL:
            return 'skipped: synced recently'
    if push is None:
        import studio                                       # the same push the manual sync-vps command uses
        push = studio.cmd_sync_vps
    st['last_attempt_at'] = now.isoformat(timespec='seconds')
    st['last_reason'] = reason
    try:
        rc = push(None)
        err = None if rc == 0 else f'push returned {rc}'
    except Exception as e:  # noqa: BLE001 - sync must never break the pipeline command that called it
        rc, err = 1, f'{type(e).__name__}: {str(e)[:200]}'
    if rc == 0:
        st.update(last_ok_at=now.isoformat(timespec='seconds'), pending=False, last_error=None, attempts_since_ok=0)
        outcome = 'synced'
    else:
        st.update(pending=True, last_error=err, attempts_since_ok=int(st.get('attempts_since_ok', 0)) + 1)
        outcome = f'failed (will retry): {err}'
    _save(st)
    return outcome


if __name__ == '__main__':
    force = '--force' in sys.argv
    print(flush('manual', force=force))
    print(status())
