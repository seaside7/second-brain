"""AI Content Studio - approval gates (Gate 1: before paid media).

An approval is bound to (job, gate, script artifact id, content hash) and
carries a random nonce that is the only thing put in Telegram callback_data
("cs:<nonce>:<action>"). A callback is honoured only if:
  - the Telegram user AND chat are in the allowlists,
  - the nonce exists and is still pending,
  - the job's current script artifact still has the same hash (else -> stale),
  - the callback_id was never processed before (duplicate taps are no-ops),
  - the job is still in the expected state (state machine `expect`).
Messages never include credentials (text passes through config.redact).
"""
from __future__ import annotations

import json
import secrets
import urllib.request

import artifacts
import budget
import config
import state_machine as sm
from schema import now

ACTIONS = ('approve', 'revise', 'reject', 'full')


class GateError(Exception):
    pass


def _ids(name: str) -> set[str]:
    return {x.strip() for x in str(config.get(name) or '').split(',') if x.strip()}


def open_gate1(conn, job_id: int, script_artifact: dict) -> dict:
    conn.execute("UPDATE approval SET status='stale' WHERE job_id=? AND gate=1 AND status='pending'", (job_id,))
    nonce = secrets.token_urlsafe(9)
    cur = conn.execute('INSERT INTO approval(job_id, gate, artifact_id, content_hash, nonce, created_at) '
                       'VALUES (?,?,?,?,?,?)', (job_id, 1, script_artifact['id'], script_artifact['sha256'], nonce, now()))
    return {'id': cur.lastrowid, 'nonce': nonce}


def card_text(conn, job_id: int, script: dict, qa: dict, est_media_idr: float | None) -> str:
    job = conn.execute('SELECT * FROM job WHERE id=?', (job_id,)).fetchone()
    spent_job = budget.committed(conn, job_id=job_id)
    spent_month = budget.committed(conn)
    cap = config.get_float('MAX_MONTHLY_BUDGET_IDR')
    L = script['languages']
    lines = [
        f"<b>Gate 1 - Script approval</b> | job #{job_id} {job['episode_code'] or ''}",
        f"<b>EN</b> {L['en']['title']} ({L['en'].get('word_count', 0)} words)",
        f"<b>ID</b> {L['id']['title']} ({L['id'].get('word_count', 0)} words)",
        f"Format: {job['format']} 9:16 | target <= 180 s per language",
        f"QA: <b>{qa['total']}/100</b> (pass {qa['threshold']:.0f}) | hard fails: {len(qa['hard_fails'])} | "
        f"{'PASSED' if qa['passed'] else 'NOT PASSED'}",
    ]
    if qa.get('unresolved_claims'):
        lines.append(f"Unresolved claims (need your check): {', '.join(qa['unresolved_claims'])}")
    for h in qa['hard_fails'][:5]:
        lines.append(f"- HARD FAIL {h.get('type')} {h.get('claim_key') or ''}: {str(h.get('detail',''))[:160]}")
    for n in qa.get('revision_notes', [])[:4]:
        lines.append(f"- note: {str(n)[:160]}")
    lines.append(f"Scenes: {len(script.get('scene_plan', []))} | prophets depicted: none allowed")
    lines.append(f"Cost so far: Rp{spent_job:,.0f} (job) | month Rp{spent_month:,.0f} of Rp{cap:,.0f}")
    lines.append(f"Est. media cost: {'Rp{:,.0f}'.format(est_media_idr) if est_media_idr else 'not estimated yet (Phase 3)'}"
                 f" | job cap Rp{job['budget_cap_idr']:,.0f}")
    return config.redact('\n'.join(lines))


def keyboard(nonce: str) -> dict:
    return {'inline_keyboard': [[{'text': 'Approve production', 'callback_data': f'cs:{nonce}:approve'},
                                 {'text': 'Request revision', 'callback_data': f'cs:{nonce}:revise'}],
                                [{'text': 'Reject', 'callback_data': f'cs:{nonce}:reject'},
                                 {'text': 'View full script', 'callback_data': f'cs:{nonce}:full'}]]}


def send_telegram(text: str, reply_markup: dict | None = None) -> dict:
    token = config.get('STUDIO_TELEGRAM_BOT_TOKEN')
    chats = sorted(_ids('STUDIO_TELEGRAM_ALLOWED_CHAT_IDS'))
    if not token or not chats:
        return {'sent': False, 'reason': 'studio Telegram bot not configured'}
    results = []
    for chat in chats:
        body = {'chat_id': chat, 'text': text[:4000], 'parse_mode': 'HTML', 'disable_web_page_preview': True}
        if reply_markup:
            body['reply_markup'] = reply_markup
        req = urllib.request.Request(f'https://api.telegram.org/bot{token}/sendMessage',
                                     data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                results.append(json.loads(r.read().decode()).get('ok', False))
        except Exception as e:
            return {'sent': False, 'reason': config.redact(str(e))[:200]}
    return {'sent': all(results), 'chats': len(chats)}


def handle_callback(conn, data: str, *, user_id, chat_id, callback_id: str, feedback: str | None = None) -> dict:
    """Process one Telegram callback. Returns {'ok': bool, 'result': str}. Never raises for bad input."""
    if str(user_id) not in _ids('STUDIO_TELEGRAM_ALLOWED_USER_IDS') or str(chat_id) not in _ids('STUDIO_TELEGRAM_ALLOWED_CHAT_IDS'):
        return {'ok': False, 'result': 'unauthorized'}
    parts = (data or '').split(':')
    if len(parts) != 3 or parts[0] != 'cs' or parts[2] not in ACTIONS:
        return {'ok': False, 'result': 'malformed'}
    _, nonce, action = parts
    if conn.execute('SELECT 1 FROM approval WHERE callback_id=?', (callback_id,)).fetchone():
        return {'ok': True, 'result': 'duplicate'}
    ap = conn.execute('SELECT * FROM approval WHERE nonce=?', (nonce,)).fetchone()
    if ap is None:
        return {'ok': False, 'result': 'unknown'}
    if action == 'full':
        return {'ok': True, 'result': 'full', 'artifact_id': ap['artifact_id']}
    if ap['status'] != 'pending':
        return {'ok': False, 'result': f'already {ap["status"]}'}
    cur = artifacts.latest(conn, ap['job_id'], 'script')
    if cur is None or cur['id'] != ap['artifact_id'] or cur['sha256'] != ap['content_hash']:
        conn.execute("UPDATE approval SET status='stale' WHERE id=?", (ap['id'],))
        return {'ok': False, 'result': 'stale'}
    dst = {'approve': 'APPROVED_FOR_PRODUCTION', 'revise': 'REVISION_REQUESTED', 'reject': 'REJECTED'}[action]
    status = {'approve': 'approved', 'revise': 'revision', 'reject': 'rejected'}[action]
    claimed = conn.execute("UPDATE approval SET status=?, decided_by=?, callback_id=?, feedback=?, decided_at=? "
                           "WHERE id=? AND status='pending'",
                           (status, str(user_id), callback_id, (feedback or '')[:2000], now(), ap['id'])).rowcount
    if not claimed:
        return {'ok': True, 'result': 'duplicate'}
    try:
        sm.transition(conn, ap['job_id'], dst, actor=f'telegram:{user_id}', reason=f'gate1 {action}',
                      expect='SCRIPT_APPROVAL_PENDING')
    except sm.IllegalTransition as e:
        conn.execute("UPDATE approval SET status='stale' WHERE id=?", (ap['id'],))
        return {'ok': False, 'result': f'state: {e}'}
    return {'ok': True, 'result': status, 'job_id': ap['job_id']}
