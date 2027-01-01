"""AI Content Studio - production pipeline (plan v2): EP001 four-preview pilot.

approved Google Doc -> excerpt (exact approved text) -> storyboard (4 images + 2
animations) -> itemised estimate -> Telegram Gate 1 -> Higgsfield assets (once,
shared) -> TTS x 4 voices -> FFmpeg previews on the PC -> QA -> Telegram delivery.
Stops at PREVIEWS_DELIVERED. No full episode, no publishing.

Integrity and spending rules:
- Only a Doc whose status is APPROVED_STATUS is processed; narration is never edited.
  The narration SHA-256 is stored at import and re-checked before TTS.
- Every paid output is an `asset` row keyed by sha256(provider|model|params): an
  existing done asset (file present) is reused, never regenerated.
- Every paid call reserves worst-case budget against the pilot cap first; a
  shortfall pauses the job (BUDGET_PAUSED) and notifies Telegram.
- All media lives under STUDIO_STORAGE_DIR/<episode>/ on the PC.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import artifacts
import budget
import free_quota as FQ
import config
import episode_import
import gate
import llm
import providers
import render
import state_machine as sm
from schema import now

VOICES = [  # (key, language, provider, label)
    ('en_google', 'en', 'google', 'English - Google TTS Orus'),
    ('en_eleven', 'en', 'elevenlabs', 'English - ElevenLabs Sawyer'),
    ('id_google', 'id', 'google', 'Indonesian - Google TTS Charon'),
    ('id_eleven', 'id', 'elevenlabs', 'Indonesian - ElevenLabs Ahmad'),
]


class StopRun(Exception):
    """Clean stop with a message for the owner (precondition, gate not approved, ...)."""


def _h(*parts) -> str:
    return hashlib.sha256('|'.join(json.dumps(p, sort_keys=True, ensure_ascii=False) for p in parts).encode()).hexdigest()


def episode_dir(code: str) -> Path:
    d = Path(config.get('STUDIO_STORAGE_DIR')) / code
    for sub in ('assets', 'audio', 'clips', 'previews', 'work'):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def voice_id(key: str) -> str:
    return {'en_google': config.get('GOOGLE_TTS_PREVIEW_VOICE_EN'), 'id_google': config.get('GOOGLE_TTS_PREVIEW_VOICE_ID'),
            'en_eleven': config.get('ELEVENLABS_VOICE_ID_EN') or config.get('ELEVENLABS_VOICE_EN'),
            'id_eleven': config.get('ELEVENLABS_VOICE_ID_ID') or config.get('ELEVENLABS_VOICE_ID')}[key]


# ── preconditions (no spending) ──────────────────────────────────────────
def preconditions() -> list[str]:
    problems = []
    if not config.get('GOOGLE_APPLICATION_CREDENTIALS') or not Path(config.get('GOOGLE_APPLICATION_CREDENTIALS')).exists():
        problems.append('Google TTS service account file not found (GOOGLE_APPLICATION_CREDENTIALS)')
    if not (config.get('ELEVENLABS_API_KEY') or '').startswith('sk_'):
        problems.append('ELEVENLABS_API_KEY is the key ID, not the API key: create/rotate a key in ElevenLabs and paste the value that starts with sk_')
    for k in ('en_eleven', 'id_eleven'):
        if not voice_id(k):
            problems.append(f'ElevenLabs voice id missing for {k}')
        elif (config.get('ELEVENLABS_API_KEY') or '').startswith('sk_'):
            try:
                providers.elevenlabs_voice(voice_id(k))            # free lookup: voice must be in My Voices
            except providers.ProviderError as e:
                problems.append(f'ElevenLabs voice for {k} not usable ({"not in My Voices" if "voice_not_found" in str(e) else str(e)[:120]})')
    hk = config.get('HIGGSFIELD_API_KEY') or ''
    if ':' not in hk and not config.get('HIGGSFIELD_API_SECRET'):
        problems.append('Higgsfield needs key_id:key_secret')
    try:
        render.run(['-version'], Path('.'))
    except Exception:
        problems.append('FFmpeg not runnable (FFMPEG_PATH)')
    if not config.get('STUDIO_TELEGRAM_BOT_TOKEN') or not config.telegram_allowed('chat'):
        problems.append('Telegram bot token or allowed chat id missing')
    try:
        base = Path(config.get('STUDIO_STORAGE_DIR'))
        base.mkdir(parents=True, exist_ok=True)
        probe = base / '.write_test'
        probe.write_text('ok')
        probe.unlink()
    except OSError as e:
        problems.append(f'Cannot write to STUDIO_STORAGE_DIR: {e}')
    return problems


# ── import ───────────────────────────────────────────────────────────────
def fetch_doc(code: str) -> tuple[str, dict]:
    """Export the episode Doc from the Drive Episodes folder (read-only). Returns (text, meta)."""
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    m = re.search(r'folders/([A-Za-z0-9_-]{10,})', config.get('GOOGLE_DRIVE') or '')
    if not m:
        raise StopRun('GOOGLE_DRIVE folder link missing or unparseable')
    tok = config.REPO / '.agent' / 'workspaces' / 'personal' / 'token_drive.json'
    d = build('drive', 'v3', credentials=Credentials.from_authorized_user_file(str(tok)), cache_discovery=False)
    files = d.files().list(q=f"'{m.group(1)}' in parents and mimeType='application/vnd.google-apps.document' and trashed=false",
                           fields='files(id,name,modifiedTime,headRevisionId)').execute().get('files', [])
    doc = next((f for f in files if f['name'].upper().startswith(code.upper())), None)
    if not doc:
        raise StopRun(f'No Google Doc starting with {code} in the Episodes folder')
    text = d.files().export(fileId=doc['id'], mimeType='text/plain').execute().decode('utf-8-sig')
    return text, doc


def narration_hash(script: dict) -> dict:
    return {lang: hashlib.sha256('\n'.join(L['narration']).encode('utf-8')).hexdigest()
            for lang, L in script['languages'].items()}


def import_episode(conn, code: str, *, doc_fetcher=None) -> int:
    text, meta = (doc_fetcher or fetch_doc)(code)
    script = episode_import.parse_text(text)
    status = (script.get('editorial_status') or '').strip()
    if status.upper() != config.get('APPROVED_STATUS').upper():
        raise StopRun(f'{code} is "{status or "no status"}", not "{config.get("APPROVED_STATUS")}"; nothing processed')
    if set(script['languages']) != {'en', 'id'}:
        raise StopRun('Doc must contain both English and Indonesian narration')
    script.update(source='google_doc', doc_id=meta['id'], doc_modified=meta.get('modifiedTime'),
                  doc_revision=meta.get('headRevisionId'), narration_sha256=narration_hash(script))
    job = conn.execute("SELECT * FROM job WHERE episode_code=? AND format='pilot' AND state NOT IN "
                       "('CANCELLED','REJECTED') ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    if job:
        prev = artifacts.load(artifacts.latest(conn, job['id'], 'script'))
        if prev and prev.get('narration_sha256') != script['narration_sha256']:
            sm.transition(conn, job['id'], 'NEEDS_REAPPROVAL', reason='approved narration changed in the Doc')
            raise StopRun('The approved narration changed since import; job stopped for re-approval')
        return job['id']
    ts = now()
    tid = conn.execute('INSERT INTO topic(title, pillar, origin, created_at) VALUES (?,?,?,?)',
                       (script['working_title'], 'Ancient technology and prophets', 'google_doc', ts)).lastrowid
    jid = conn.execute('INSERT INTO job(topic_id, episode_code, format, state, budget_cap_idr, idempotency_key, created_at, updated_at) '
                       'VALUES (?,?,?,?,?,?,?,?)', (tid, code, 'pilot', 'IMPORTED', config.get_int('PILOT_BUDGET_IDR'),
                                                    f'{code}:pilot:{meta.get("headRevisionId") or meta.get("modifiedTime")}',
                                                    ts, ts)).lastrowid
    conn.execute('INSERT INTO transition(job_id, from_state, to_state, actor, reason, at) VALUES (?,?,?,?,?,?)',
                 (jid, None, 'IMPORTED', 'owner', f'Doc {meta["name"]} status {status}', ts))
    artifacts.save(conn, jid, 'script', script)
    return jid


def excerpt(script: dict, seconds: float) -> dict:
    """Leading paragraphs (exact approved text) fitting the preview length in BOTH languages."""
    max_words = seconds * 2.45                     # ~147 wpm upper bound for a 30 s read
    L = script['languages']
    n = 0
    while n < min(len(L['en']['narration']), len(L['id']['narration'])):
        k = n + 1
        if max(sum(len(p.split()) for p in L[x]['narration'][:k]) for x in ('en', 'id')) > max_words:
            break
        n = k
    n = max(n, 1)
    return {lang: L[lang]['narration'][:n] for lang in ('en', 'id')}


# ── storyboard ───────────────────────────────────────────────────────────
SB_SYSTEM = """You are a storyboard artist for faceless vertical (9:16) history documentaries about ancient history and sacred texts.
Rules: never depict any prophet, messenger or holy figure (no faces, no bodies, no silhouettes of them); no identifiable religious
figures; prefer landscapes, architecture, objects, crafts, maps, light and weather; distant anonymous crowds are allowed. No text,
letters or logos in images. Photoreal cinematic look, consistent palette (warm desert gold, deep shadow, ember orange).
Output ONLY valid JSON."""

SB_PROMPT = """Create the visual storyboard for a {seconds}-second preview. There is exactly one beat per narration paragraph below,
in order. Use exactly {n_img} still images and {n_anim} animations ({anim_s}-second clips) across the {n} beats.
Put animations on the beats that benefit most from motion (e.g. an opening sweep, wind or travel).
The same visuals are reused for the English and Indonesian versions.

Narration paragraphs (English):
{paras}

Approved scene plan for the full episode (follow its intent):
{scenes}

Return JSON: {{"beats": [{{"beat": 1, "type": "image|animation", "prompt": "detailed prompt, 9:16, no people's faces, no text",
"motion": "for images: slow push-in | slow pull-out | slow pan left | slow pan right", "sfx": "none|whoosh|metal"}}]}}
"""


def storyboard(conn, job_id: int, script: dict, ex: dict, *, executor=None) -> dict:
    prev = artifacts.latest(conn, job_id, 'storyboard')
    if prev:
        return artifacts.load(prev)
    n, n_img, n_anim = len(ex['en']), config.get_int('PILOT_IMAGES'), config.get_int('PILOT_ANIMATIONS')
    prompt = SB_PROMPT.format(seconds=config.get('PREVIEW_SECONDS'), n_img=n_img, n_anim=n_anim, n=n,
                              anim_s=config.get('ANIMATION_SECONDS'),
                              paras='\n'.join(f'{i + 1}. {p}' for i, p in enumerate(ex['en'])),
                              scenes='\n'.join(f'{s["start"]}-{s["end"]} {s["description"]}' for s in script.get('scene_plan', [])))
    for attempt in (1, 2):
        text, _ = llm.call(conn, 'content_storyboard', prompt, system=SB_SYSTEM, max_tokens=2500, temperature=0.4,
                           job_id=job_id, stage='storyboard', executor=executor)
        beats = (llm.parse_json(text) or {}).get('beats') or []
        types = [b.get('type') for b in beats]
        if len(beats) == n and types.count('image') == n_img and types.count('animation') == n_anim \
                and all(b.get('prompt') for b in beats):
            break
        prompt += f'\nYour previous answer had {len(beats)} beats with types {types}; fix it exactly.'
    else:
        raise StopRun('Storyboard did not match the required 4 images + 2 animations after a retry')
    for b in beats:
        b['prompt'] = b['prompt'].strip() + ' Vertical 9:16 composition. No text, no letters, no faces of holy figures.'
    sb = {'beats': beats, 'excerpt': ex}
    artifacts.save(conn, job_id, 'storyboard', sb)
    return sb


# ── estimate + Gate 1 ────────────────────────────────────────────────────
def price_items(sb: dict, *, quote: bool = True) -> list[dict]:
    ex = sb['excerpt']
    chars = {lang: sum(len(p) for p in ex[lang]) for lang in ('en', 'id')}
    n_img = sum(1 for b in sb['beats'] if b['type'] == 'image')
    n_anim = sum(1 for b in sb['beats'] if b['type'] == 'animation')
    secs = config.get_int('ANIMATION_SECONDS')
    rate = config.get_float('USD_IDR_RATE')
    img_q = providers.higgsfield_estimate(config.get('HIGGSFIELD_IMAGE_MODEL'),
                                          {'prompt': 'x', 'resolution': '2k', 'aspect_ratio': '9:16'}) if quote else None
    vid_q = providers.higgsfield_estimate(config.get('HIGGSFIELD_VIDEO_MODEL'),
                                          {'prompt': 'x', 'duration': secs, 'resolution': '720p', 'aspect_ratio': '9:16'}) if quote else None
    img_usd = img_q if img_q is not None else config.get_float('HIGGSFIELD_IMAGE_USD')
    vid_usd = vid_q if vid_q is not None else secs * config.get_float('HIGGSFIELD_VIDEO_USD_PER_SEC')
    src = ' (Higgsfield quote)' if img_q is not None else ' (list price)'
    items = [
        {'item': f'Higgsfield images x{n_img} (Muse Image 2.0, 2k 9:16){src}', 'provider': 'higgsfield',
         'usd': n_img * img_usd},
        {'item': f'Higgsfield animations x{n_anim} ({secs}s, Muse Video 2.0, 720p 9:16){src}', 'provider': 'higgsfield',
         'usd': n_anim * vid_usd},
        {'item': f'Google TTS Chirp 3 HD, EN Orus + ID Charon ({chars["en"] + chars["id"]} chars)', 'provider': 'google-tts',
         'usd': (chars['en'] + chars['id']) * config.get_float('GOOGLE_TTS_USD_PER_1M_CHARS') / 1e6},
        {'item': f'ElevenLabs EN Sawyer + ID Ahmad ({chars["en"] + chars["id"]} credits, {config.get("ELEVENLABS_MODEL")})',
         'provider': 'elevenlabs', 'usd': (chars['en'] + chars['id']) * config.get_float('ELEVENLABS_USD_PER_1K_CREDITS') / 1000},
        {'item': 'Music bed + SFX (original, synthesized locally with FFmpeg)', 'provider': 'local', 'usd': 0.0},
        {'item': 'Render 4 previews + QA (FFmpeg on Windows PC)', 'provider': 'local', 'usd': 0.0},
    ]
    for it in items:
        it['idr'] = round(it['usd'] * rate, 0)
    return items


def estimate_card(conn, job_id: int, sb: dict, items: list[dict]) -> str:
    spent = budget.committed(conn, job_id=job_id)
    cap = config.get_float('PILOT_BUDGET_IDR')
    total = sum(i['idr'] for i in items)
    lines = [f'<b>Gate 1 - EP001 pilot: 4 previews</b> | job #{job_id}',
             'EN Orus vs Sawyer, ID Charon vs Ahmad; identical visuals, music and SFX.',
             f'Excerpt: first {len(sb["excerpt"]["en"])} paragraphs (exact approved text), about {config.get("PREVIEW_SECONDS")}s.', '']
    lines += [f'- {i["item"]}: Rp{i["idr"]:,.0f}' for i in items]
    lines += ['', f'<b>Estimated: Rp{total:,.0f}</b> | already spent (storyboard): Rp{spent:,.0f}',
              f'Pilot cap: Rp{cap:,.0f} | remaining after estimate: Rp{cap - spent - total:,.0f}',
              'Storyboard:'] + [f'{b["beat"]}. {b["type"]}: {b["prompt"][:90]}' for b in sb['beats']]
    lines.append('Publishing is disabled. Approve to generate the shared assets once and render the 4 previews.')
    return config.redact('\n'.join(lines))


def cost_gate(conn, job_id: int, sb: dict, *, wait_minutes: float) -> None:
    state = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if state in ('GENERATING_ASSETS', 'ASSEMBLING', 'VIDEO_QA', 'PREVIEWS_DELIVERED'):
        return                                                   # already approved earlier (resume)
    items = price_items(sb, quote=not getattr(gate, '_offline', False))
    total = sum(i['idr'] for i in items)
    if budget.committed(conn, job_id=job_id) + total > config.get_float('PILOT_BUDGET_IDR'):
        raise StopRun(f'Estimate Rp{total:,.0f} does not fit the pilot cap Rp{config.get_float("PILOT_BUDGET_IDR"):,.0f}')
    if state == 'STORYBOARDED':
        sm.transition(conn, job_id, 'COST_APPROVAL_PENDING', reason=f'estimate Rp{total:,.0f}')
    est = artifacts.latest(conn, job_id, 'estimate')
    est_content = {'items': items, 'total_idr': total, 'storyboard_sha256': artifacts.sha256(sb)}
    if est is None or artifacts.load(est) != est_content:
        est_art = artifacts.save(conn, job_id, 'estimate', est_content)
        ap = gate.open_gate(conn, job_id, gate.COST_GATE, est_art)
        sent = gate.send_telegram(estimate_card(conn, job_id, sb, items), gate.cost_keyboard(ap['nonce']))
        if not sent.get('sent'):
            raise StopRun(f'Could not send Gate 1 to Telegram: {sent.get("reason")}')
    gate.poll_callbacks(conn, minutes=wait_minutes,
                        until=lambda c: c.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
                        != 'COST_APPROVAL_PENDING')
    state = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if state != 'GENERATING_ASSETS':
        raise StopRun(f'Gate 1 not approved yet (job state {state}). Re-run the pilot command after approving in Telegram.')


# ── paid assets (checkpointed) ───────────────────────────────────────────
def _asset(conn, key):
    return conn.execute('SELECT * FROM asset WHERE cache_key=?', (key,)).fetchone()


def paid_asset(conn, job_id: int, *, kind: str, provider: str, model: str, params: dict, path: Path,
               est_idr: float, produce, units_of, free_chars: int = 0) -> Path:
    """Reuse a done asset with the same (provider, model, params); otherwise reserve, produce, settle.
    free_chars > 0 (Google TTS only): reserve Rp0 when the free quota (billing-confirmed, estimated from the ledger) covers the characters; otherwise the
    applicable paid rate is reserved as usual."""
    key = _h(provider, model, params)
    row = _asset(conn, key)
    if row and row['status'] == 'done' and row['path'] and Path(row['path']).exists():
        return Path(row['path'])
    ts = now()
    if not row:
        conn.execute('INSERT INTO asset(cache_key, job_id, kind, provider, model, params_json, path, status, created_at, updated_at) '
                     'VALUES (?,?,?,?,?,?,?,?,?,?)', (key, job_id, kind, provider, model, json.dumps(params, ensure_ascii=False),
                                                        str(path), 'pending', ts, ts))
    cap_row = conn.execute('SELECT budget_cap_idr FROM job WHERE id=?', (job_id,)).fetchone()
    job_cap = float(cap_row[0]) if cap_row and cap_row[0] else config.get_float('PILOT_BUDGET_IDR')
    free_rid = FQ.reserve(conn, job_id, free_chars) if free_chars else None
    res = None if free_rid else budget.reserve(conn, provider=provider, amount_idr=est_idr, job_id=job_id, job_cap_idr=job_cap)
    try:
        data, meta = produce(key)
    except Exception:
        if free_rid:
            FQ.release(conn, free_rid)
        else:
            budget.release(conn, res)
        conn.execute("UPDATE asset SET status='failed', updated_at=? WHERE cache_key=?", (now(), key))
        raise
    path.write_bytes(data)
    units, usd = units_of(meta)
    if free_rid:
        # covered by the free quota: actual cost Rp0, gross value kept in the usage record
        idr = 0.0
        budget.record_usage(conn, provider=provider, model=model,
                            units={**units, 'gross_idr': round(budget.usd_to_idr(usd), 2), 'free_reservation': free_rid},
                            cost_usd=0.0, kind='actual', job_id=job_id, stage=kind)
        FQ.settle(conn, free_rid)
    else:
        idr = budget.usd_to_idr(usd)
        budget.settle(conn, res, idr)
        budget.record_usage(conn, provider=provider, model=model, units=units, cost_usd=usd, kind='actual',
                            job_id=job_id, stage=kind)
    conn.execute("UPDATE asset SET status='done', path=?, remote_url=?, request_id=?, cost_idr=?, updated_at=? "
                 "WHERE cache_key=?", (str(path), meta.get('url'), meta.get('request_id'), idr, now(), key))
    return path


def higgsfield_asset(conn, job_id, beat: dict, out_dir: Path, *, client=None) -> Path:
    """One Higgsfield output for a shot or beat. A shot may name its own model ('model' for images,
    'video_model' for animation) and aspect ('aspect', default 9:16). Cache keys include the model and body,
    so each model/aspect combination is its own paid asset and a retry never pays twice."""
    p = client or providers
    aspect = beat.get('aspect', '9:16')
    if beat['type'] == 'image':
        endpoint = beat.get('model') or config.get('HIGGSFIELD_IMAGE_MODEL')
        body = {'prompt': beat['prompt'], 'resolution': '2k', 'aspect_ratio': aspect}
        usd_est = config.get_float('HIGGSFIELD_IMAGE_USD')
        ext, units = 'png', {'images': 1}
    else:
        endpoint = beat.get('video_model') or config.get('HIGGSFIELD_VIDEO_MODEL')
        secs = config.get_int('ANIMATION_SECONDS')
        body = {'prompt': beat['prompt'], 'duration': secs, 'resolution': '720p', 'aspect_ratio': aspect}
        usd_est = secs * config.get_float('HIGGSFIELD_VIDEO_USD_PER_SEC')
        ext, units = 'mp4', {'seconds': secs}

    def produce(key):
        sub = p.higgsfield_submit(endpoint, body, idempotency_key=key[:64])
        done = p.higgsfield_wait(sub['status_url'])
        url = (done.get('images') or [{}])[0].get('url') if beat['type'] == 'image' else (done.get('video') or {}).get('url')
        if not url:
            raise providers.ProviderError('Higgsfield returned no output URL')
        return p.download(url), {'url': url, 'request_id': sub.get('request_id')}

    path = out_dir / f'{beat.get("key") or "beat" + str(beat["beat"])}_{beat["type"]}.{ext}'
    # Higgsfield's own estimate reflects account discounts; reserve at list price (worst case), record the estimate.
    quoted = p.higgsfield_estimate(endpoint, body) if hasattr(p, 'higgsfield_estimate') else None
    charge = quoted if quoted is not None else usd_est
    return paid_asset(conn, job_id, kind='image' if beat['type'] == 'image' else 'video', provider='higgsfield',
                      model=endpoint, params=body, path=path, est_idr=budget.usd_to_idr(max(usd_est, charge)) * 1.05,
                      produce=produce, units_of=lambda m: ({**units, 'quoted_usd': charge}, charge))


def _image_body(prompt: str) -> dict:
    return {'prompt': prompt, 'resolution': '2k', 'aspect_ratio': '9:16'}


def image_cached(conn, prompt: str):
    row = _asset(conn, _h('higgsfield', config.get('HIGGSFIELD_IMAGE_MODEL'), _image_body(prompt)))
    return Path(row['path']) if row and row['status'] == 'done' and row['path'] and Path(row['path']).exists() else None


def image_beat(conn, job_id, beat: dict, out_dir: Path, *, episode: str, client=None, judge_executor=None,
               describe_executor=None, exclude_paths=(), use_library: bool = True) -> Path:
    """Image for a beat: exact cache hit -> library reuse (score >= 80, repetition rules) -> generate + register.
    use_library=False (plan setting) skips the library judge entirely: no paid judge call is made."""
    import library
    if beat.get('model') or beat.get('aspect', '9:16') != '9:16':
        # a shot with its own model or aspect is generated (or cached) by its own key, not by the library
        return higgsfield_asset(conn, job_id, beat, out_dir, client=client)
    hit = image_cached(conn, beat['prompt'])
    if hit:
        return hit
    if not use_library or not config.flag('LIBRARY_ENABLED'):
        return higgsfield_asset(conn, job_id, beat, out_dir, client=client)
    row, decision = library.choose(conn, beat['prompt'], episode=episode, beat=beat['beat'], job_id=job_id,
                                   executor=judge_executor, exclude_paths=exclude_paths)
    if row:
        library.record_usage(conn, row['id'], episode=episode, beat=beat['beat'], job_id=job_id, kind='reused')
        return Path(row['path'])
    path = higgsfield_asset(conn, job_id, beat, out_dir, client=client)
    cost = (_asset(conn, _h('higgsfield', config.get('HIGGSFIELD_IMAGE_MODEL'), _image_body(beat['prompt']))) or {'cost_idr': 0})['cost_idr']
    iid = library.register(conn, path, source='higgsfield', episode=episode, beat=beat['beat'], prompt=beat['prompt'],
                           cost_idr=cost, licence='AI-generated (Higgsfield Muse Image 2.0)', executor=describe_executor)
    library.record_usage(conn, iid, episode=episode, beat=beat['beat'], job_id=job_id, kind='generated')
    return path


def tts_asset(conn, job_id, voice_key: str, lang: str, provider: str, paras: list[str], i: int, out_dir: Path,
              *, client=None) -> Path:
    p = client or providers
    text = paras[i]
    vid = voice_id(voice_key)
    if provider == 'google':
        model, ext = vid, 'wav'
        usd = len(text) * config.get_float('GOOGLE_TTS_USD_PER_1M_CHARS') / 1e6
        produce = lambda key: (p.google_tts(text, vid), {})
        units_of = lambda m: ({'characters': len(text)}, usd)
        params = {'voice': vid, 'text': text}
    else:
        model, ext = config.get('ELEVENLABS_MODEL'), 'mp3'
        prev_t, next_t = (paras[i - 1] if i > 0 else ''), (paras[i + 1] if i + 1 < len(paras) else '')
        rate = config.get_float('ELEVENLABS_USD_PER_1K_CREDITS') / 1000
        usd = len(text) * rate

        def produce(key):
            audio, credits = p.elevenlabs_tts(text, vid, previous_text=prev_t, next_text=next_t)
            return audio, {'credits': credits}
        units_of = lambda m: ({'characters': len(text), 'credits': m.get('credits', len(text))}, m.get('credits', len(text)) * rate)
        params = {'voice': vid, 'model': model, 'text': text, 'prev': prev_t, 'next': next_t}
    return paid_asset(conn, job_id, kind='tts_preview', provider='google-tts' if provider == 'google' else 'elevenlabs',
                      model=model, params=params, path=out_dir / f'{voice_key}_p{i + 1}.{ext}',
                      est_idr=budget.usd_to_idr(usd) * 1.2 + 1, produce=produce, units_of=units_of,
                      free_chars=len(text) if provider == 'google' else 0)


# ── render + deliver ─────────────────────────────────────────────────────
def render_preview(d: Path, voice_key: str, paras: list[str], audio_parts: list[Path], beats: list[dict],
                   visuals: dict, music: Path, sfx: dict) -> tuple[Path, dict]:
    """Render one preview from existing assets. Returns (mp4, opening-intelligibility report)."""
    work = d / 'work' / voice_key
    work.mkdir(parents=True, exist_ok=True)
    narr = work / 'narration.wav'
    raw_spans = render.concat_narration(audio_parts, narr)
    lead = render.LEAD_IN
    spans = [(a + lead, b + lead) for a, b in raw_spans]              # final (video) timeline
    total = render.duration(narr) + lead + 0.1
    beat_durs = []
    for i, b in enumerate(beats):
        start = 0.0 if i == 0 else spans[i][0]
        end = spans[i + 1][0] if i + 1 < len(spans) else total
        beat_durs.append(end - start)
    lens, _ = render.xfade_plan(beat_durs)
    clips = []
    for i, b in enumerate(beats):
        out = work / f'clip{i + 1}.mp4'
        src = visuals[b['beat']]
        style = 'pull' if 'out' in (b.get('motion') or '') else render.style_for(i)
        if b['type'] == 'animation':
            render.video_clip(src, lens[i], out, style=style)
        else:
            render.image_clip(src, lens[i], out, style=style)
        clips.append(out)
    subs = work / 'subs.ass'
    render.write_ass(paras, spans, subs)
    # SFX on the voice timeline. Never on top of the opening line: a beat-1 effect is only kept if
    # it ends before the first word; the others sit in the pause before their beat and are ducked
    # automatically by the narration sidechain anyway.
    events = []
    for i, b in enumerate(beats):
        f = sfx.get(b.get('sfx') or '')
        if not f:
            continue
        if i == 0:
            if render.duration(f) <= lead:
                events.append((f, -lead, 0.55))
            continue
        events.append((f, max(0.0, raw_spans[i][0] - 0.35), 0.55))
    for f in [music] + [e[0] for e in events]:
        tgt = work / f.name
        if not tgt.exists():
            tgt.write_bytes(f.read_bytes())
    out = d / 'previews' / f'EP001_preview_{voice_key}.mp4'
    tmp = work / out.name
    intel = render.assemble(clips, beat_durs, narr, work / music.name, [(work / e[0].name, e[1], e[2]) for e in events], subs, tmp)
    out.write_bytes(tmp.read_bytes())
    return out, intel


def preview_qa(path: Path, intel: dict) -> dict:
    q = render.qa(path, max_seconds=config.get_float('PREVIEW_SECONDS') + 15,
                  target_lufs=config.get_float('TARGET_LOUDNESS_LUFS'))
    q['opening'] = intel
    q['checks']['opening_intelligibility'] = bool(intel.get('passed'))
    q['passed'] = all(q['checks'].values())
    return q


def existing_assets(conn, job_id: int, sb: dict, ex: dict, voice_keys: list[str], d: Path) -> tuple[dict, dict]:
    """Look up finished assets only. Raises StopRun if anything is missing: never generates."""
    rows = conn.execute("SELECT kind, path FROM asset WHERE job_id=? AND status='done'", (job_id,)).fetchall()
    have = {Path(r['path']).name: Path(r['path']) for r in rows if r['path'] and Path(r['path']).exists()}
    visuals = {}
    for b in sb['beats']:
        name = f'beat{b["beat"]}_{b["type"]}.{"png" if b["type"] == "image" else "mp4"}'
        if name not in have:
            raise StopRun(f'Missing visual asset {name}; refusing to regenerate in a re-render')
        visuals[b['beat']] = have[name]
    audio = {}
    for key in voice_keys:
        lang = key.split('_')[0]
        ext = 'mp3' if key.endswith('eleven') else 'wav'
        parts = []
        for i in range(len(ex[lang])):
            name = f'{key}_p{i + 1}.{ext}'
            if name not in have:
                raise StopRun(f'Missing narration asset {name}; refusing to regenerate in a re-render')
            parts.append(have[name])
        audio[key] = parts
    return visuals, audio


def rerender(conn, job_id: int, voice_keys: list[str], *, out=print) -> dict:
    """Re-render previews from existing paid assets only (no provider calls, no spend)."""
    sb = artifacts.load(artifacts.latest(conn, job_id, 'storyboard'))
    script = artifacts.load(artifacts.latest(conn, job_id, 'script'))
    if not sb or not script:
        raise StopRun(f'Job #{job_id} has no storyboard/script')
    if narration_hash(script) != script['narration_sha256']:
        raise StopRun('Narration hash mismatch; refusing to render')
    ex = sb['excerpt']
    d = episode_dir(script['episode_code'])
    spent_before = budget.committed(conn, job_id=job_id)
    visuals, audio = existing_assets(conn, job_id, sb, ex, voice_keys, d)
    music, whoosh, clang = d / 'assets' / 'music_bed.wav', d / 'assets' / 'sfx_whoosh.wav', d / 'assets' / 'sfx_metal.wav'
    previews, qa = {}, {}
    labels = {k: lbl for k, _, _, lbl in VOICES}
    for key in voice_keys:
        lang = key.split('_')[0]
        path, intel = render_preview(d, key, ex[lang], audio[key], sb['beats'], visuals, music,
                                     {'whoosh': whoosh, 'metal': clang})
        previews[key], qa[key] = str(path), preview_qa(path, intel)
        out(f'  re-rendered {labels[key]}: opening margin {intel["worst_margin_db"]} dB, first word at {intel["first_speech_s"]}s')
    artifacts.save(conn, job_id, 'preview_qa', qa)
    if budget.committed(conn, job_id=job_id) != spent_before:
        raise StopRun('Unexpected spend during re-render')     # defensive: re-render must be free
    return {'job_id': job_id, 'previews': previews, 'qa': qa, 'storyboard': sb}


def run_pilot(conn, code: str = 'EP001', *, wait_minutes: float | None = None, doc_fetcher=None, executor=None,
              client=None, out=print) -> dict:
    problems = preconditions() if client is None else []
    if problems:
        raise StopRun('Not started, nothing spent:\n- ' + '\n- '.join(problems))
    job_id = import_episode(conn, code, doc_fetcher=doc_fetcher)
    script = artifacts.load(artifacts.latest(conn, job_id, 'script'))
    d = episode_dir(code)
    ex = excerpt(script, config.get_float('PREVIEW_SECONDS'))
    out(f'Job #{job_id} {code}: excerpt {len(ex["en"])} paragraphs (EN {sum(len(p.split()) for p in ex["en"])} / '
        f'ID {sum(len(p.split()) for p in ex["id"])} words)')
    try:
        sb = storyboard(conn, job_id, script, ex, executor=executor)
        if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'IMPORTED':
            sm.transition(conn, job_id, 'STORYBOARDED', reason='storyboard ready')
        out(f'  storyboard: {len(sb["beats"])} beats ({sum(b["type"] == "image" for b in sb["beats"])} images, '
            f'{sum(b["type"] == "animation" for b in sb["beats"])} animations)')
        cost_gate(conn, job_id, sb, wait_minutes=config.get_float('GATE_WAIT_MINUTES') if wait_minutes is None else wait_minutes)
        out('  Gate 1 approved')
        # narration integrity: exact approved text only
        if narration_hash(script) != script['narration_sha256']:
            raise StopRun('Narration hash mismatch; refusing to synthesize')
        visuals = {b['beat']: (image_beat(conn, job_id, b, d / 'assets', episode=code, client=client)
                               if b['type'] == 'image' else higgsfield_asset(conn, job_id, b, d / 'assets', client=client))
                   for b in sb['beats']}
        out(f'  visuals ready: {len(visuals)} (generated once, shared by all previews)')
        audio = {}
        for key, lang, prov, _ in VOICES:
            audio[key] = [tts_asset(conn, job_id, key, lang, prov, ex[lang], i, d / 'audio', client=client)
                          for i in range(len(ex[lang]))]
        out('  narration ready: 4 voices')
        music, whoosh, clang = d / 'assets' / 'music_bed.wav', d / 'assets' / 'sfx_whoosh.wav', d / 'assets' / 'sfx_metal.wav'
        if not music.exists():
            render.synth_music(60.0, music)        # longer than any preview; trimmed at assembly
        if not whoosh.exists():
            render.synth_whoosh(whoosh)
        if not clang.exists():
            render.synth_clang(clang)
        if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'GENERATING_ASSETS':
            sm.transition(conn, job_id, 'ASSEMBLING', expect='GENERATING_ASSETS', reason='assets ready')
        previews, intel = {}, {}
        for key, lang, prov, label in VOICES:
            previews[key], intel[key] = render_preview(d, key, ex[lang], audio[key], sb['beats'], visuals, music,
                                                       {'whoosh': whoosh, 'metal': clang})
            out(f'  rendered {label}')
        if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'ASSEMBLING':
            sm.transition(conn, job_id, 'VIDEO_QA', reason='previews rendered')
        qa = {k: preview_qa(v, intel[k]) for k, v in previews.items()}
        artifacts.save(conn, job_id, 'preview_qa', qa)
        return {'job_id': job_id, 'previews': {k: str(v) for k, v in previews.items()}, 'qa': qa, 'storyboard': sb}
    except providers.ProviderError as e:
        # Keep the job where it is (Gate 1 approval stays valid); finished assets are reused on resume.
        st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        msg = str(e)
        hint = (' Top up the Higgsfield balance, then re-run the pilot.' if 'not_enough_credits' in msg else
                ' Fix the cause, then re-run the pilot; finished assets are reused, nothing is paid twice.')
        gate.send_telegram(config.redact(f'<b>Content Studio stopped - provider error</b> | {code} job #{job_id}\n'
                                         f'In {st}: {msg[:300]}\nSpent so far: Rp{budget.committed(conn, job_id=job_id):,.0f}.{hint}'))
        raise StopRun(f'Provider error in {st}: {msg}.{hint}')
    except budget.BudgetExceeded as e:
        st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        sm.transition(conn, job_id, 'BUDGET_PAUSED', reason=f'paused in {st}: {e}')
        gate.send_telegram(config.redact(f'<b>Content Studio paused - budget</b> | {code} job #{job_id}\n'
                                         f'Stopped before the next paid call in {st}.\n{e}'))
        raise StopRun(f'Budget pause in {st}: {e}')


def deliver(conn, result: dict, *, client=None, note: str | None = None) -> list[dict]:
    """Send the rendered previews to Telegram with per-voice QA and the pilot cost."""
    p = client or providers
    job_id = result['job_id']
    chats = sorted(config.telegram_allowed('chat'))
    sent = []
    for key, lang, prov, label in VOICES:
        if key not in result['previews']:
            continue
        q = result['qa'][key]
        op = q.get('opening') or {}
        cap = (f'<b>{label}</b>\n{q["duration_s"]}s | {q["integrated_lufs"]} LUFS | '
               f'opening voice margin {op.get("worst_margin_db")} dB, first word {op.get("first_speech_s")}s | '
               f'QA {"passed" if q["passed"] else "check: " + ", ".join(k for k, v in q["checks"].items() if not v)}')
        for chat in chats:
            sent.append(p.telegram_send_file(chat, result['previews'][key], cap, 'sendVideo'))
    spent = budget.committed(conn, job_id=job_id)
    by = conn.execute('SELECT provider, stage, ROUND(SUM(cost_idr)) AS idr FROM usage_event WHERE job_id=? '
                      'GROUP BY provider, stage ORDER BY idr DESC', (job_id,)).fetchall()
    head = note or '<b>EP001 pilot - 4 previews delivered</b>'
    msg = (head + '\n' +
           '\n'.join(f'- {r["provider"]} / {r["stage"]}: Rp{r["idr"]:,.0f}' for r in by) +
           f'\n<b>Total pilot spend: Rp{spent:,.0f}</b> of Rp{config.get_float("PILOT_BUDGET_IDR"):,.0f}\n'
           'Reply with your narrator choice per language. Nothing else will be generated or published until you approve '
           'the narrators and the next production budget.')
    gate.send_telegram(config.redact(msg))
    if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'VIDEO_QA':
        sm.transition(conn, job_id, 'PREVIEWS_DELIVERED', reason='4 previews sent to Telegram')
    return sent
