"""AI Content Studio - content-addressed, versioned artifacts."""
from __future__ import annotations

import hashlib
import json

from schema import now


def canonical(content) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, sort_keys=True, indent=1)


def sha256(content) -> str:
    return hashlib.sha256(canonical(content).encode('utf-8')).hexdigest()


def next_version(conn, job_id: int, kind: str, language=None) -> int:
    row = conn.execute('SELECT MAX(version) AS v FROM artifact WHERE job_id=? AND kind=? AND '
                       'COALESCE(language,"")=COALESCE(?,"")', (job_id, kind, language)).fetchone()
    return int(row['v'] or 0) + 1


def save(conn, job_id: int, kind: str, content, *, language=None, parent_id=None, uri=None) -> dict:
    text = canonical(content)
    digest = sha256(text)
    v = next_version(conn, job_id, kind, language)
    cur = conn.execute('INSERT INTO artifact(job_id, kind, version, language, sha256, content, uri, parent_id, created_at) '
                       'VALUES (?,?,?,?,?,?,?,?,?)', (job_id, kind, v, language, digest, text, uri, parent_id, now()))
    return {'id': cur.lastrowid, 'version': v, 'sha256': digest}


def latest(conn, job_id: int, kind: str, language=None):
    return conn.execute('SELECT * FROM artifact WHERE job_id=? AND kind=? AND COALESCE(language,"")=COALESCE(?,"") '
                        'ORDER BY version DESC LIMIT 1', (job_id, kind, language)).fetchone()


def load(row):
    if row is None:
        return None
    try:
        return json.loads(row['content'])
    except (ValueError, TypeError):
        return row['content']
