"""AI Content Studio - generic, document-driven episode engine.

One engine for every episode. Everything episode-specific lives in data:
- the approved Google Doc (locked narration, status READY FOR PRODUCTION), read through production.fetch_doc
- episodes/<CODE>/plan.json (beats mapped to narration paragraphs, labels, reference cards, CTA, thumbnail
  concepts, budget, evidence notes)
No episode code is needed for a new episode: add the Doc and its plan.json, then run:

  studio.py episode gate1 <CODE> [--send]   import and lock the Doc, storyboard, reuse check, estimate, Gate 1
  studio.py episode run <CODE>              after Gate 1 approval: generate, render, QA, Gate 2 delivery

Standards applied to every episode (docs/content-studio/RENDER_STANDARDS.md, EDITORIAL_RULES 1-25):
smooth camera moves and no frozen frames, 0.4 s crossfades on the narration, one burned-in subtitle layer of at most
two lines, one text element at a time, labelled reconstructions, closing CTA, minimum 80% reuse relevance, visuals
shared between both languages, containsSyntheticMedia flag, publishing disabled.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import artifacts
import budget
import config
import episode_import as E
import gate
import library
import production as P
import providers
import render
import state_machine as sm
import visual_qa as VQ
from schema import now

LANGS = ('en', 'id')
LANG_TAG = {'en': 'EN', 'id': 'ID'}
EPISODES_DIR = config.REPO / 'episodes'


class EngineError(Exception):
    pass


# ── plan and document ───────────────────────────────────────────────────
def load_plan(code: str) -> dict:
    p = EPISODES_DIR / code / 'plan.json'
    if not p.exists():
        raise EngineError(f'no plan for {code}: expected {p.relative_to(config.REPO).as_posix()}')
    plan = json.loads(p.read_text(encoding='utf-8'))
    if plan.get('episode') != code:
        raise EngineError(f'plan file says {plan.get("episode")}, expected {code}')
    return plan


def fetch_script(code: str) -> dict:
    text, meta = P.fetch_doc(code)
    script = E.parse_text(text)
    if (script.get('editorial_status') or '').strip().upper() != config.get('APPROVED_STATUS').upper():
        raise EngineError(f'{code} is "{script.get("editorial_status")}", not {config.get("APPROVED_STATUS")}: stopped')
    if set(script['languages']) != set(LANGS):
        raise EngineError('the Doc must contain English and Indonesian narration')
    script.update(source='google_doc', doc_id=meta['id'], doc_modified=meta.get('modifiedTime'),
                  doc_revision=meta.get('headRevisionId'), narration_sha256=P.narration_hash(script))
    return script


def check_plan(plan: dict, script: dict) -> list[str]:
    """Every narration paragraph belongs to exactly one beat, in order; labels and budget are sane."""
    problems = []
    counts = {len(script['languages'][lang]['narration']) for lang in LANGS}
    if len(counts) != 1:
        return ['English and Indonesian narration have different paragraph counts']
    n = counts.pop()
    seen = [p for b in plan['beats'] for p in b['paras']]
    if seen != list(range(n)):
        problems.append(f'beats cover paragraphs {seen}, expected 0..{n - 1} in order')
    for b in plan['beats']:
        if b['type'] == 'animation' and not b.get('motion_reason'):
            problems.append(f'beat {b["beat"]}: paid animation needs motion_reason (storytelling-critical motion)')
        if b['type'] not in ('image', 'animation'):
            problems.append(f'beat {b["beat"]}: unsupported type {b["type"]}')
    if plan['budget'].get('retake_reserve'):
        problems.append('retake reserve must be off unless the owner approves it')
    return problems


def _narr_hash(script: dict) -> str:
    return hashlib.sha256(json.dumps({l: script['languages'][l]['narration'] for l in LANGS},
                                     ensure_ascii=False).encode('utf-8')).hexdigest()


# ── job ─────────────────────────────────────────────────────────────────
def get_or_create_job(conn, plan: dict, script: dict) -> int:
    code = plan['episode']
    job = conn.execute("SELECT id FROM job WHERE episode_code=? AND format='episode' AND state NOT IN ('CANCELLED','REJECTED') "
                       "ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    if job:
        prev = artifacts.load(artifacts.latest(conn, job[0], 'script'))
        if prev and prev.get('narration_sha256') != script['narration_sha256']:
            sm.transition(conn, job[0], 'NEEDS_REAPPROVAL', reason='approved narration changed in the Doc')
            raise EngineError('The approved narration changed since the job was created: re-approval needed.')
        return job[0]
    ts = now()
    tid = conn.execute('INSERT INTO topic(title, pillar, origin, created_at) VALUES (?,?,?,?)',
                       (script['working_title'], plan.get('pillar', 'Ancient history'), 'google_doc', ts)).lastrowid
    jid = conn.execute('INSERT INTO job(topic_id, episode_code, format, state, budget_cap_idr, idempotency_key, created_at, updated_at) '
                       'VALUES (?,?,?,?,?,?,?,?)', (tid, code, 'episode', 'IMPORTED', plan['budget']['job_cap_idr'],
                                                    f'{code}:episode:{script.get("doc_revision")}', ts, ts)).lastrowid
    conn.execute('INSERT INTO transition(job_id, from_state, to_state, actor, reason, at) VALUES (?,?,?,?,?,?)',
                 (jid, None, 'IMPORTED', 'owner', f'Doc {script.get("doc_id")} {script.get("editorial_status")}', ts))
    artifacts.save(conn, jid, 'script', script)
    artifacts.save(conn, jid, 'plan', plan)
    return jid


# ── storyboard, reuse, estimate ─────────────────────────────────────────
def image_beats(plan: dict) -> list[dict]:
    return [b for b in plan['beats'] if b['type'] == 'image']


def reuse_report(conn, job_id: int, plan: dict) -> list[dict]:
    rows = []
    for b in image_beats(plan):
        row, decision = library.choose(conn, b['prompt'], episode=plan['episode'], beat=b['beat'], job_id=job_id, record=True)
        rows.append({'beat': b['beat'], 'scene': b['scene'][:90], 'reuse': bool(row),
                     'asset': row['path'] if row else None, 'score': decision['chosen']['total'] if row else None})
    return rows


def estimate(conn, plan: dict, script: dict, reuse: list[dict]) -> list[dict]:
    rate = config.get_float('USD_IDR_RATE')
    img_usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_IMAGE_MODEL'), {'prompt': 'x', 'resolution': '2k', 'aspect_ratio': '9:16'}) or 0.01
    vid_usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_VIDEO_MODEL'), {'prompt': 'x', 'duration': 5, 'resolution': '720p', 'aspect_ratio': '9:16'}) or 0.4
    provider = plan.get('tts', {}).get('provider', 'elevenlabs')
    chars = sum(len(p) for lang in LANGS for p in script['languages'][lang]['narration'])
    if provider == 'google':
        # Chirp 3 HD: $30 per million characters; 0 to 1 million characters free per month (official page)
        narr_usd = chars * config.get_float('GOOGLE_TTS_USD_PER_1M_CHARS') / 1e6
        narr_label = f'Google Chirp 3 HD narration, all paragraphs EN + ID ({chars} chars; free monthly tier applies)'
    else:
        narr_usd = chars * config.get_float('ELEVENLABS_USD_PER_1K_CREDITS') / 1000
        narr_label = f'ElevenLabs narration, all paragraphs EN + ID ({chars} credits)'
    new_img = sum(1 for r in reuse if not r['reuse'])
    reused = sum(1 for r in reuse if r['reuse'])
    anim = sum(1 for b in plan['beats'] if b['type'] == 'animation')
    thumbs = len(plan['thumbnails']['concepts']) if plan['budget'].get('include_thumbnails') else 0   # one image per concept, shared by both languages
    items = [
        {'item': narr_label, 'usd': narr_usd},
        {'item': f'Higgsfield new visuals x{new_img} (library reuse at >= 80: {reused})', 'usd': new_img * img_usd},
        {'item': f'Higgsfield animations x{anim} (storytelling-critical motion only)', 'usd': anim * vid_usd},
        {'item': f'Thumbnail concepts x{thumbs} (included; composed locally)', 'usd': thumbs * img_usd},
        {'item': 'Local on PC: render, subtitles, SRT, labels, QA, manifests', 'usd': 0.0},
    ]
    for it in items:
        it['idr'] = round(it['usd'] * rate)
    return items


def gate_card(job_id: int, plan: dict, items: list[dict], reuse: list[dict]) -> str:
    total = sum(i['idr'] for i in items)
    cap = plan['budget']['job_cap_idr']
    lines = [f'<b>Gate 1 - {plan["episode"]} full episode</b> | job #{job_id}',
             f'Narrators: ElevenLabs Sawyer (EN), Ahmad (ID). Exact approved text in both languages.', '']
    lines += [f'- {i["item"]}: Rp{i["idr"]:,}' for i in items]
    lines += ['', f'<b>Total: Rp{total:,}</b> | cap Rp{cap:,} | no retake allowance (separate approval)']
    lines += ['', '<b>Storyboard</b>:']
    for b in plan['beats']:
        span = f'p{b["paras"][0] + 1}' + (f'-{b["paras"][-1] + 1}' if len(b['paras']) > 1 else '')
        mark = 'paid motion' if b['type'] == 'animation' else 'still + camera move'
        lines.append(f'{b["beat"]}. {span} {mark}: {b["scene"][:90]}')
    lines += ['', '<b>Library reuse (relevance at least 80):</b>']
    lines += [f'- beat {r["beat"]}: ' + (f'reuse, score {r["score"]}' if r['reuse'] else 'generate') for r in reuse]
    lines += ['', '<b>Thumbnail concepts</b> (text from the Doc; you choose one):']
    for k, t in plan['thumbnails']['concepts'].items():
        rec = ' (recommended)' if t.get('recommended') else ''
        lines.append(f'{k}{rec}: EN "{t["text"]["en"]}" | ID "{t["text"]["id"]}"')
    lines += ['', 'Publishing and scheduling are disabled. Approve to generate and render both languages.']
    return config.redact('\n'.join(lines))


def gate1(conn, plan: dict, script: dict, *, send: bool) -> dict:
    problems = check_plan(plan, script)
    if problems:
        raise EngineError('plan does not match the narration: ' + '; '.join(problems))
    job_id = get_or_create_job(conn, plan, script)
    reuse = reuse_report(conn, job_id, plan)
    items = estimate(conn, plan, script, reuse)
    total = sum(i['idr'] for i in items)
    cap = plan['budget']['job_cap_idr']
    result = {'job_id': job_id, 'items': items, 'total_idr': total, 'cap_idr': cap, 'within_cap': total <= cap, 'reuse': reuse}
    if not send:
        return {**result, 'sent': False}
    if total > cap:
        raise EngineError(f'estimate Rp{total:,} is above the cap Rp{cap:,}: not sent')
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st == 'IMPORTED':
        sm.transition(conn, job_id, 'STORYBOARDED', reason='storyboard and estimate ready')
    if st in ('IMPORTED', 'STORYBOARDED'):
        sm.transition(conn, job_id, 'COST_APPROVAL_PENDING', reason='estimate sent for Gate 1')
    artifacts.save(conn, job_id, 'reuse', {'rows': reuse})
    art = artifacts.save(conn, job_id, 'estimate', {'items': items, 'total_idr': total, 'cap_idr': cap})
    ap = gate.open_gate(conn, job_id, gate.COST_GATE, art)
    sent = gate.send_telegram(gate_card(job_id, plan, items, reuse), gate.cost_keyboard(ap['nonce']))
    if not sent.get('sent'):
        raise EngineError(f'Gate 1 not sent: {sent.get("reason")}')
    return {**result, 'sent': True}


# ── generation (shared visuals, narration per language) ─────────────────
def generate(conn, plan: dict, script: dict, job_id: int, *, client=None, out=print) -> dict:
    code = plan['episode']
    d = P.episode_dir(code)
    assets, audio = d / 'assets', d / 'audio'
    assets.mkdir(parents=True, exist_ok=True)
    audio.mkdir(parents=True, exist_ok=True)
    visuals = {}
    for b in plan['beats']:
        if b['type'] == 'image':
            visuals[b['beat']] = P.image_beat(conn, job_id, b, assets, episode=code, client=client)
        else:
            visuals[b['beat']] = P.higgsfield_asset(conn, job_id, b, assets, client=client)
        out(f'  visual beat {b["beat"]}: {b["type"]} ready')
    parts = {}
    tts = plan.get('tts', {})
    provider = tts.get('provider', 'elevenlabs')
    if provider == 'elevenlabs' and not tts.get('elevenlabs_enabled', True):
        raise EngineError('ElevenLabs is disabled for this episode in its plan')
    for lang in LANGS:
        paras = script['languages'][lang]['narration']
        voice_key = (tts.get('voice_keys') or plan['voices'])[lang]
        parts[lang] = [P.tts_asset(conn, job_id, voice_key, lang, 'google' if provider == 'google' else 'elevenlabs',
                                   paras, i, audio, client=client) for i in range(len(paras))]
        out(f'  narration {LANG_TAG[lang]}: {len(parts[lang])} paragraphs ready')
    thumbs = {}
    if plan['budget'].get('include_thumbnails'):
        for k, t in plan['thumbnails']['concepts'].items():
            thumbs[k] = P.image_beat(conn, job_id, {'beat': f'thumb{k}', 'type': 'image', 'prompt': t['prompt']},
                                     assets, episode=code, client=client)
    return {'visuals': visuals, 'narration': parts, 'thumbnails': thumbs}


# ── rendering ───────────────────────────────────────────────────────────
def _beat_spans(plan: dict, spans: list, total: float) -> list[tuple[float, float]]:
    """Each beat's start and end on the final timeline, from its first narration paragraph."""
    starts = [0.0 if b['paras'][0] == 0 else spans[b['paras'][0]][0] for b in plan['beats']]
    out = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else total
        out.append((s, e))
    return out


def render_language(d: Path, plan: dict, script: dict, lang: str, gen: dict, *, music: Path) -> dict:
    code = plan['episode']
    work = d / 'work' / f'{code.lower()}_{lang}'
    work.mkdir(parents=True, exist_ok=True)
    paras = script['languages'][lang]['narration']
    narr = work / 'narration.wav'
    cta = plan['cta']
    cta_secs = float(cta.get('seconds', 3.0))
    raw = render.concat_narration(gen['narration'][lang], narr, tail=max(2.0, cta_secs + 0.6))
    lead = render.LEAD_IN
    spans = [(a + lead, b + lead) for a, b in raw]
    total = render.duration(narr) + lead + 0.1
    bounds = _beat_spans(plan, spans, total)
    beat_durs = [e - s for s, e in bounds]
    lens, _ = render.xfade_plan(beat_durs)
    clips, overlays = [], []
    for i, b in enumerate(plan['beats']):
        dur = lens[i]
        o = work / f'clip{b["beat"]:02d}.mp4'
        label = (b.get('label') or {}).get(lang)
        card = (b.get('card') or {}).get(lang)
        if card:
            card = card.split('\n')[0].strip()                 # rule 24: one reference line on screen
        style = 'pull' if 'out' in (b.get('motion') or '') else render.style_for(i)
        src = gen['visuals'][b['beat']]
        if b['type'] == 'animation':
            render.video_clip(src, dur, o, style=style, label=label, card=card)
        else:
            render.image_clip(src, dur, o, style=style, label=label, card=card)
        clips.append(o)
        if label or card:
            t0, t1 = bounds[i]
            width = max(len(t) * size * 0.55 for t, size in render.overlay_lines(label, card))
            x0 = (render.W - width) / 2
            overlays.append({'name': f'overlay_beat{b["beat"]:02d}', 't0': t0, 't1': t1, 'x0': x0, 'y0': render.OVERLAY_Y,
                             'x1': x0 + width, 'y1': render.OVERLAY_Y + render.overlay_block_height(label, card)})
    subs = work / 'subs.ass'
    sub_events = render.write_ass(paras, spans, subs)
    srt = d / 'final' / f'{code}_{LANG_TAG[lang]}.srt'
    srt.parent.mkdir(parents=True, exist_ok=True)
    render.write_srt(paras, spans, srt)
    for t0, t1, lines in sub_events:
        width = max(len(x) for x in lines) * render.SUB_FONT * 0.55
        x0 = (render.W - width) / 2
        overlays.append({'name': 'subtitles', 't0': t0, 't1': t1, 'x0': x0, 'y0': 1250, 'x1': x0 + width, 'y1': 1400})
    words = cta['text'][lang].split()
    mid = max(1, len(words) // 2 + (1 if len(words) % 2 else 0))
    cta_lines = [' '.join(words[:mid]), ' '.join(words[mid:])]
    cta_longest = max(len(x) for x in cta_lines)
    cta_fs = min(92, int(960 / (0.6 * max(1, cta_longest))))
    cta_w = cta_longest * cta_fs * 0.6
    cta_t0 = raw[-1][1] + render.LEAD_IN + 0.3
    overlays.append({'name': 'cta', 't0': cta_t0, 't1': cta_t0 + cta_secs, 'x0': (render.W - cta_w) / 2, 'y0': 600,
                     'x1': (render.W + cta_w) / 2, 'y1': 900})
    name = f'{code}_{LANG_TAG[lang]}'
    tmp = work / f'{name}.mp4'
    wmusic = work / music.name
    if not wmusic.exists():
        wmusic.write_bytes(music.read_bytes())
    intel = render.assemble(clips, beat_durs, narr, wmusic, [], subs, tmp, label=None,
                            music_until=raw[-1][1], fade_out=0.6, cta=(cta['text'][lang], cta_t0, cta_secs))
    final = d / 'final' / f'{name}.mp4'
    final.write_bytes(tmp.read_bytes())
    q = render.qa(final, max_seconds=plan['format']['max_seconds'], target_lufs=config.get_float('TARGET_LOUDNESS_LUFS'))
    q['opening'] = intel
    q['checks']['opening_intelligibility'] = bool(intel.get('passed'))
    q['checks']['cta_shown'] = render.duration(final) - (raw[-1][1] + render.LEAD_IN) >= cta_secs
    # beat boundaries against the beat timeline (a beat may cover several paragraphs)
    vis = VQ.visual_report(final, events=sub_events, overlays=overlays, timeline=intel['timeline'],
                           spans=[(s0, s0) for s0, _ in bounds], out_dir=d / 'final' / 'qa', stem=name)
    q['visual'] = vis
    q['checks'].update({f'visual_{k}': v for k, v in vis['checks'].items()})
    q['passed'] = all(q['checks'].values())
    review = render.review_copy(final, work / f'{name}_review720.mp4')
    return {'lang': lang, 'final': str(final), 'srt': str(srt), 'review': str(review), 'qa': q,
            'title': plan['title'][lang], 'duration_s': q['duration_s']}


def render_all(d: Path, plan: dict, script: dict, gen: dict) -> dict:
    code = plan['episode']
    music = d / 'assets' / f'{code.lower()}_music_bed.wav'
    music.parent.mkdir(parents=True, exist_ok=True)
    if not music.exists():
        render.synth_music(float(plan['format']['max_seconds']), music)
    results = {lang: render_language(d, plan, script, lang, gen, music=music) for lang in LANGS}
    # thumbnails: shared concept image per concept, text localised per language
    for k, img in gen.get('thumbnails', {}).items():
        for lang in LANGS:
            out = d / 'final' / f'{code}_{LANG_TAG[lang]}_thumbnail_{k}.jpg'
            render.thumbnail_pro(img, plan['thumbnails']['concepts'][k]['text'][lang], out)
    return results


# ── costs, manifest, Gate 2 ─────────────────────────────────────────────
def cost_summary(conn, job_id: int) -> dict:
    rows = conn.execute("SELECT provider, SUM(cost_idr) AS idr, COUNT(*) AS n FROM usage_event WHERE job_id=? AND kind='actual' "
                        'GROUP BY provider', (job_id,)).fetchall()
    total = sum(float(r['idr'] or 0) for r in rows)
    reused = conn.execute("SELECT COUNT(*) FROM library_decision WHERE job_id=? AND decision='reuse'", (job_id,)).fetchone()[0]
    return {'total_idr': round(total), 'by_provider': {r['provider']: round(float(r['idr'] or 0)) for r in rows},
            'reused_visuals': reused}


def write_manifest(d: Path, plan: dict, script: dict, job_id: int, results: dict, costs: dict, reuse: list[dict]) -> Path:
    code = plan['episode']
    ai_used = any(b['type'] == 'image' or b['type'] == 'animation' for b in plan['beats'])
    m = {'episode': code, 'job_id': job_id, 'created_at': now(), 'source_doc': script.get('doc_id'),
         'narration_sha256': script.get('narration_sha256'),
         'languages': {l: {'title': results[l]['title'], 'final': Path(results[l]['final']).name,
                           'srt': Path(results[l]['srt']).name, 'duration_s': results[l]['duration_s'],
                           'qa_passed': results[l]['qa']['passed']} for l in LANGS},
         'visual_reuse': reuse, 'costs': costs, 'evidence_boundary': plan.get('evidence_boundary'),
         'references': plan.get('references'), 'containsSyntheticMedia': bool(ai_used),
         'publishing': 'disabled', 'scheduling': 'disabled'}
    p = d / 'final' / f'{code}_manifest.json'
    p.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding='utf-8')
    return p


def revise(conn, plan: dict, script_base: dict, spec: dict, *, client=None, out=print, send_gate2: bool = True) -> dict:
    """Owner-approved revision: change only the listed narration paragraphs, keep every other asset.
    Changed paragraphs are the only new paid narration calls (cached paragraphs are reused by text); visuals,
    music and unchanged paragraphs come from the cache. The revision is stored as a new script version."""
    import copy
    code = plan['episode']
    job = conn.execute("SELECT id FROM job WHERE episode_code=? AND format='episode' AND state NOT IN ('CANCELLED','REJECTED') "
                       "ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    if not job:
        raise EngineError('no job for this episode; run gate1 first')
    job_id = job[0]
    prev = artifacts.load(artifacts.latest(conn, job_id, 'script'))
    if prev.get('narration_sha256') != P.narration_hash(script_base) and prev.get('revision', {}).get('id') != spec['revision']:
        raise EngineError('the stored script does not match the base Doc text; revision refused')
    script = copy.deepcopy(script_base)
    for lang, paras in spec['new_text'].items():
        for idx, text in paras.items():
            script['languages'][lang]['narration'][int(idx)] = text
    script['revision'] = {'id': spec['revision'], 'requested_by': spec.get('requested_by'),
                          'changed_paragraphs': {l: sorted(int(i) for i in p) for l, p in spec['new_text'].items()}}
    script['narration_sha256'] = P.narration_hash(script)
    artifacts.save(conn, job_id, 'script', script)
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st == 'VIDEO_APPROVAL_PENDING':
        sm.transition(conn, job_id, 'GENERATING_ASSETS', reason=f'owner-approved revision {spec["revision"]}')
    out(f'revision {spec["revision"]} on job #{job_id}: changed paragraphs {script["revision"]["changed_paragraphs"]}')
    return run(conn, plan, script, client=client, out=out, send_gate2=send_gate2)


def run(conn, plan: dict, script: dict, *, client=None, out=print, send_gate2: bool = True) -> dict:
    code = plan['episode']
    job_id = get_or_create_job(conn, plan, script)
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st not in ('GENERATING_ASSETS', 'ASSEMBLING'):
        raise EngineError(f'job #{job_id} is in {st}; Gate 1 must be approved first (state GENERATING_ASSETS)')
    d = P.episode_dir(code)
    gen = generate(conn, plan, script, job_id, client=client, out=out)     # finished assets are reused, never paid twice
    if st == 'GENERATING_ASSETS':
        sm.transition(conn, job_id, 'ASSEMBLING', reason='assets ready; rendering both languages')
    results = render_all(d, plan, script, gen)
    for lang in LANGS:
        q = results[lang]['qa']
        out(f'  rendered {LANG_TAG[lang]}: {q["duration_s"]}s, QA {"PASS" if q["passed"] else "CHECK " + str([k for k, v in q["checks"].items() if not v])}')
    sm.transition(conn, job_id, 'VIDEO_QA', reason='renders complete')
    rep_art = artifacts.latest(conn, job_id, 'reuse')
    reuse = artifacts.load(rep_art)['rows'] if rep_art else []
    costs = cost_summary(conn, job_id)
    man = write_manifest(d, plan, script, job_id, results, costs, reuse)
    sm.transition(conn, job_id, 'VIDEO_APPROVAL_PENDING', reason='Gate 2: both finals and thumbnails ready for review')
    summary = {'job_id': job_id, 'results': {l: {k: v for k, v in results[l].items() if k != 'qa'} | {'passed': results[l]['qa']['passed']}
                                             for l in LANGS}, 'costs': costs, 'manifest': str(man)}
    if send_gate2:
        deliver_gate2(conn, job_id, plan, results, costs, reuse)
    return summary


def deliver_gate2(conn, job_id: int, plan: dict, results: dict, costs: dict, reuse: list[dict]) -> None:
    code = plan['episode']
    lines = [f'<b>{code} ready for your review (Gate 2)</b> | job #{job_id}', '']
    for lang in LANGS:
        q = results[lang]['qa']
        failed = [k for k, v in q['checks'].items() if not v]
        lines.append(f'<b>{LANG_TAG[lang]} - {results[lang]["title"]}</b>: {results[lang]["duration_s"]} s | '
                     f'{"QA PASS" if q["passed"] else "QA CHECK: " + ", ".join(failed)}')
    lines += ['', f'Actual cost so far: Rp{costs["total_idr"]:,} ({", ".join(f"{k} Rp{v:,}" for k, v in costs["by_provider"].items())})',
              f'Visuals reused from the library: {sum(1 for r in reuse if r["reuse"])} of {len(reuse)}',
              'Publishing and scheduling are disabled. Final masters, SRT and thumbnails are on the PC.']
    gate.send_telegram(config.redact('\n'.join(lines)))
    chat = next(iter(sorted(config.telegram_allowed('chat'))), None)
    if chat:
        for lang in LANGS:
            providers.telegram_send_file(chat, results[lang]['review'], f'{code} {LANG_TAG[lang]} review copy (720p)')
