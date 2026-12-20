"""Arabic root (3 HP) API for the dashboard server.

GET /api/arabic-root?q=<Arabic word>  ->  identify_roots() result as JSON.

Same delegate pattern as fitness_api: server.py calls route_get(handler).
Owner only: access.py denies every route a restricted role is not listed for.
All logic lives in .agent/skills/arabic-root/scripts/arabic_root (no AI calls).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

_SKILL_DIR = Path(__file__).resolve().parent.parent / '.agent' / 'skills' / 'arabic-root' / 'scripts'
if str(_SKILL_DIR) not in sys.path:
    sys.path.insert(0, str(_SKILL_DIR))

try:
    from arabic_root import identify_roots
    _IMPORT_ERR = None
except Exception as exc:  # qalsadi not installed on this machine, etc.
    identify_roots = None
    _IMPORT_ERR = str(exc)

MAX_LEN = 200


def _send(handler, status: int, payload: dict) -> None:
    handler._send_json(status, json.dumps(payload, ensure_ascii=False, default=str))


def route_get(handler) -> None:
    if getattr(handler, 'ws', None) == 'samudera':
        _send(handler, 403, {'ok': False, 'error': 'Not available in samudera mode'})
        return
    if identify_roots is None:
        _send(handler, 503, {'ok': False,
                             'error': 'Arabic root engine is not installed on this machine.',
                             'details': _IMPORT_ERR})
        return

    qs = parse_qs(urlsplit(handler.path).query)
    word = (qs.get('q', [''])[0] or '').strip()
    if not word:
        _send(handler, 400, {'ok': False, 'error': 'Type an Arabic word.'})
        return
    if len(word) > MAX_LEN:
        _send(handler, 400, {'ok': False, 'error': f'Too long (max {MAX_LEN} characters).'})
        return

    try:
        result = identify_roots(word)
    except ValueError as exc:
        _send(handler, 400, {'ok': False, 'error': str(exc)})
        return
    except FileNotFoundError as exc:
        _send(handler, 503, {'ok': False,
                             'error': 'Arramooz dictionary is missing on this machine.',
                             'details': str(exc)})
        return
    except Exception:
        # Keep internals out of the response; the server log has the traceback.
        import traceback
        traceback.print_exc()
        _send(handler, 500, {'ok': False, 'error': 'Root identification failed.'})
        return

    _send(handler, 200, {'ok': True, **result})
