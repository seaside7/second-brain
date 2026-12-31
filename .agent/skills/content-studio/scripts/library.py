"""AI Content Studio - image library: search and reuse before generating.

Rules (owner, 2026-12-31):
- Before generating an image, search the library for the scene requirement.
- Reuse only if the relevance score is >= LIBRARY_MIN_SCORE (80), judged on subject,
  historical period, location, composition and visual style. Never force reuse.
- Avoid repetition: per-episode and overall use limits, minimum beat gap.
- Every new image is registered with description, keywords, prompt, path and cost.
- Images stay on the PC; metadata lives in content_studio.db (synced to the VPS).

Descriptions come from a vision model looking at the actual pixels, so matching
checks what the image shows, not only what its prompt asked for.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

import budget
import config
import llm
import providers
import render
from schema import now

WEIGHTS = {'subject': 0.35, 'period': 0.20, 'location': 0.15, 'composition': 0.15, 'style': 0.15}
STOP = set('the a an of and or in on at to with for from by over under into is are no not its it this that very soft '
           'vertical composition text letters logos faces holy figures photoreal cinematic people'.split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r'[a-z0-9]{3,}', (text or '').lower()) if w not in STOP}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jpeg_preview(path: Path, max_side: int = 1024) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / 'p.jpg'
        subprocess.run([render.ffmpeg_bin(), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(path), '-vf',
                        f"scale='if(gt(iw,ih),{max_side},-2)':'if(gt(iw,ih),-2,{max_side})'", '-frames:v', '1', '-q:v', '3',
                        str(out)], check=True, timeout=120)
        return out.read_bytes()


def _dims(path: Path) -> tuple[int, int]:
    v = next(s for s in render.probe(path)['streams'] if s['codec_type'] == 'video')
    return int(v['width']), int(v['height'])


# ── vision description (budgeted) ────────────────────────────────────────
DESCRIBE_PROMPT = """Describe this image for a reusable footage library of a history documentary channel.
Look at what is actually visible. Return ONLY JSON:
{"description": "2-3 factual sentences of what is shown",
 "subject": "main subject in a few words", "period": "historical period/era it evokes, or 'modern' / 'timeless'",
 "location": "region/setting it evokes (e.g. Near Eastern desert, Egyptian museum, generic)",
 "composition": "shot type and framing (e.g. wide aerial, close-up object, interior, split composition)",
 "style": "visual style and palette", "keywords": ["8-15 lowercase search keywords"],
 "people_visible": "none | distant anonymous | prominent", "text_visible": true|false}"""


def describe(conn, path: Path, *, hint: str = '', executor=None) -> dict:
    jpeg = _jpeg_preview(path)
    prompt = DESCRIBE_PROMPT + (f'\nContext (generation prompt or caption, may be imperfect): {hint[:600]}' if hint else '')
    ex = executor or (lambda module, p, img: providers.openai_vision(p, img, model=llm._resolved_model(module)))
    est = llm.cost_usd(llm._resolved_model('content_image_describer'), 2500, 600)
    res = budget.reserve(conn, provider='llm:content_image_describer', amount_idr=budget.usd_to_idr(est) * 1.5)
    try:
        text, meta = ex('content_image_describer', prompt, jpeg)
    except Exception:
        budget.release(conn, res)
        raise
    it, ot = int(meta.get('input_tokens') or 0), int(meta.get('output_tokens') or 0)
    usd = llm.cost_usd(meta.get('model') or llm._resolved_model('content_image_describer'), it, ot) if (it or ot) else est
    budget.settle(conn, res, budget.usd_to_idr(usd))
    budget.record_usage(conn, provider='openai', model=meta.get('model'), units={'input_tokens': it, 'output_tokens': ot, 'images': 1},
                        cost_usd=usd, kind='actual' if (it or ot) else 'estimate', stage='library_index')
    d = llm.parse_json(text)
    d['keywords'] = [str(k).lower() for k in (d.get('keywords') or [])][:20]
    return d


# ── registration ─────────────────────────────────────────────────────────
def get(conn, path: Path):
    return conn.execute('SELECT * FROM image_library WHERE path=?', (str(path),)).fetchone()


def register(conn, path: Path, *, source: str, episode: str | None, beat=None, prompt: str = '', cost_idr: float = 0.0,
             licence: str = '', credit: str = '', is_real_photo: bool = False, executor=None) -> int:
    row = get(conn, path)
    if row:
        return row['id']
    d = describe(conn, path, hint=prompt or credit, executor=executor)
    w, h = _dims(path)
    kws = sorted(set(d.get('keywords') or []) | (_words(prompt) if prompt else set()))[:30]
    cur = conn.execute(
        'INSERT INTO image_library(path, sha256, source, licence, credit, episode, beat, prompt, description, subject, period, '
        'location, composition, style, keywords, width, height, orientation, cost_idr, is_real_photo, created_at) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (str(path), _sha(path), source, licence, credit, episode, None if beat is None else str(beat), prompt,
         d.get('description', ''), d.get('subject'), d.get('period'), d.get('location'), d.get('composition'), d.get('style'),
         json.dumps(kws), w, h, 'portrait' if h > w else ('landscape' if w > h else 'square'), cost_idr,
         1 if is_real_photo else 0, now()))
    return cur.lastrowid


def record_usage(conn, image_id: int, *, episode: str, beat, job_id=None, kind: str) -> None:
    conn.execute('INSERT INTO image_usage(image_id, episode, beat, job_id, kind, created_at) VALUES (?,?,?,?,?,?)',
                 (image_id, episode, None if beat is None else str(beat), job_id, kind, now()))


# ── search ───────────────────────────────────────────────────────────────
def shortlist(conn, requirement: str, k: int | None = None, *, exclude_paths=()) -> list:
    k = k or config.get_int('LIBRARY_SHORTLIST')
    req = _words(requirement)
    scored = []
    for r in conn.execute('SELECT * FROM image_library').fetchall():
        if r['path'] in exclude_paths or not Path(r['path']).exists():
            continue
        bag = _words(' '.join(filter(None, [r['description'], r['subject'], r['location'], r['period'], r['composition'],
                                           r['style'], ' '.join(json.loads(r['keywords'] or '[]'))])))
        overlap = len(req & bag) / max(1, len(req))
        if overlap > 0:
            scored.append((overlap, r))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:k]]


def repetition_block(conn, image_id: int, episode: str, beat) -> str | None:
    rows = conn.execute('SELECT episode, beat FROM image_usage WHERE image_id=?', (image_id,)).fetchall()
    if len(rows) >= config.get_int('LIBRARY_MAX_TOTAL_USES'):
        return f'used {len(rows)}x overall (max {config.get("LIBRARY_MAX_TOTAL_USES")})'
    same = [r for r in rows if r['episode'] == episode]
    if len(same) >= config.get_int('LIBRARY_MAX_USES_PER_EPISODE'):
        return f'already used {len(same)}x in {episode}'
    try:
        b = int(beat)
        gap = config.get_int('LIBRARY_MIN_BEAT_GAP')
        near = [r for r in same if r['beat'] and r['beat'].isdigit() and abs(int(r['beat']) - b) < gap]
        if near:
            return f'used at beat {near[0]["beat"]} (< {gap} beats away)'
    except (TypeError, ValueError):
        pass
    return None


JUDGE_SYSTEM = """You select stock images for a history documentary. Be strict: a reused image must genuinely fit the scene.
Score each candidate 0-100 on five criteria against the scene requirement: subject, period (historical era),
location (region/setting), composition (shot type, framing, vertical 9:16 suitability) and style (look, palette, mood).
A real archival/museum photo only fits a scene that needs that same real object. Output ONLY JSON."""

JUDGE_PROMPT = """Scene requirement:
{req}

Candidates:
{cands}

Return {{"scores": [{{"image_id": 1, "subject": 0, "period": 0, "location": 0, "composition": 0, "style": 0, "reason": "short"}}]}}"""


def judge(conn, requirement: str, candidates: list, *, executor=None, job_id=None) -> list[dict]:
    cands = '\n'.join(f'- image_id {r["id"]}: {r["description"]} | subject: {r["subject"]} | period: {r["period"]} | '
                      f'location: {r["location"]} | composition: {r["composition"]} ({r["orientation"]}) | style: {r["style"]}'
                      f'{" | REAL PHOTO: " + (r["credit"] or "") if r["is_real_photo"] else ""}' for r in candidates)
    text, _ = llm.call(conn, 'content_library_judge', JUDGE_PROMPT.format(req=requirement[:1500], cands=cands),
                       system=JUDGE_SYSTEM, max_tokens=1200, temperature=0.0, job_id=job_id, stage='library_search',
                       executor=executor)
    out = []
    for s in (llm.parse_json(text) or {}).get('scores') or []:
        try:
            parts = {k: max(0.0, min(100.0, float(s.get(k, 0)))) for k in WEIGHTS}
        except (TypeError, ValueError):
            continue
        out.append({'image_id': int(s.get('image_id')), **parts, 'reason': str(s.get('reason', ''))[:200],
                    'total': round(sum(parts[k] * w for k, w in WEIGHTS.items()), 1)})
    return out


def choose(conn, requirement: str, *, episode: str, beat, job_id=None, record: bool = True, executor=None,
           exclude_paths=()) -> tuple:
    """Return (library row or None, decision dict). Reuse only at >= LIBRARY_MIN_SCORE and when repetition allows."""
    cands = shortlist(conn, requirement, exclude_paths=exclude_paths)
    decision = {'requirement': requirement, 'candidates': [], 'decision': 'generate', 'chosen': None}
    if cands:
        scores = {s['image_id']: s for s in judge(conn, requirement, cands, executor=executor, job_id=job_id)}
        threshold = config.get_float('LIBRARY_MIN_SCORE')
        best = None
        for r in cands:
            s = scores.get(r['id'], {'total': 0.0, 'reason': 'not scored'})
            blocked = repetition_block(conn, r['id'], episode, beat)
            item = {'image_id': r['id'], 'path': r['path'], 'total': s['total'], 'scores': {k: s.get(k) for k in WEIGHTS},
                    'reason': s.get('reason'), 'blocked': blocked}
            decision['candidates'].append(item)
            if s['total'] >= threshold and not blocked and (best is None or s['total'] > best[1]['total']):
                best = (r, item)
        if best:
            decision.update(decision='reuse', chosen=best[1])
    if record:
        conn.execute('INSERT INTO library_decision(episode, beat, job_id, requirement, candidates, chosen_image_id, decision, created_at) '
                     'VALUES (?,?,?,?,?,?,?,?)', (episode, None if beat is None else str(beat), job_id, requirement[:2000],
                                                 json.dumps(decision['candidates'], default=str),
                                                 decision['chosen']['image_id'] if decision['chosen'] else None,
                                                 decision['decision'], now()))
    row = conn.execute('SELECT * FROM image_library WHERE id=?', (decision['chosen']['image_id'],)).fetchone() if decision['chosen'] else None
    return row, decision


# ── indexing existing assets ─────────────────────────────────────────────
def index_episode(conn, episode: str, *, out=print, executor=None) -> int:
    """Register every existing image of an episode (generated + licensed photos) without regenerating."""
    n = 0
    rows = conn.execute("SELECT a.path, a.params_json, a.cost_idr, a.created_at FROM asset a JOIN job j ON j.id=a.job_id "
                        "WHERE j.episode_code=? AND a.kind='image' AND a.status='done' ORDER BY a.id", (episode,)).fetchall()
    for r in rows:
        p = Path(r['path'])
        if not p.exists() or get(conn, p):
            continue
        m = re.search(r'beat(\w+?)_image', p.name)
        params = json.loads(r['params_json'] or '{}')
        iid = register(conn, p, source='higgsfield', episode=episode, beat=m.group(1) if m else None,
                       prompt=params.get('prompt', ''), cost_idr=r['cost_idr'] or 0, licence='AI-generated (Higgsfield Muse Image 2.0)',
                       executor=executor)
        n += 1
        out(f'  indexed #{iid} {p.name}')
    photo_dir = Path(config.get('STUDIO_STORAGE_DIR')) / episode / 'assets' / 'photos'
    for meta_f in sorted(photo_dir.glob('*.json')) if photo_dir.exists() else []:
        img = meta_f.with_suffix('.jpg')
        if not img.exists() or get(conn, img):
            continue
        meta = json.loads(meta_f.read_text(encoding='utf-8'))
        iid = register(conn, img, source='photo', episode=episode, prompt='', licence=meta.get('license', ''),
                       credit=f'{meta.get("description", "")} | {meta.get("title", "")} | {meta.get("source", "")}',
                       is_real_photo=True, executor=executor)
        n += 1
        out(f'  indexed #{iid} {img.name} (real photo, {meta.get("license")})')
    return n
