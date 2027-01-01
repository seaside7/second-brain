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
from datetime import datetime, timezone
from pathlib import Path

import artifacts
import free_quota as FQ
import llm
import budget
import config
import asset_catalog as AC
import episode_import as E
import episode_shots as SH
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
    """Every narration paragraph belongs to exactly one shot (or beat), in order; labels and budget are sane.
    A plan with explicit `shots` must also pass the semantic check: every shot shows what it narrates."""
    problems = []
    counts = {len(script['languages'][lang]['narration']) for lang in LANGS}
    if len(counts) != 1:
        return ['English and Indonesian narration have different paragraph counts']
    n = counts.pop()
    shots = SH.shots_of(plan)
    if plan.get('shots'):
        try:
            SH.shot_bounds(shots, n)
        except SH.ShotError as e:
            problems.append(f'shots: {e}')
        for pr in SH.semantic_check(shots, script['languages']['en']['narration']):
            problems.append(f'shot {pr["shot"]}: {pr["issue"]}')
    else:
        seen = [p for b in plan['beats'] for p in b['paras']]
        if seen != list(range(n)):
            problems.append(f'beats cover paragraphs {seen}, expected 0..{n - 1} in order')
    for s in shots:
        if s['type'] == 'animation' and not s.get('motion_reason'):
            problems.append(f'shot {s["key"]}: paid animation needs motion_reason (storytelling-critical motion)')
        if s['type'] not in ('image', 'animation'):
            problems.append(f'shot {s["key"]}: unsupported type {s["type"]}')
        if s['aspect'] not in ('9:16', '16:9'):
            problems.append(f'shot {s["key"]}: unsupported aspect {s["aspect"]}')
        if s.get('reuse_from') and not s.get('subject_box') and s['aspect'] != plan.get('format', {}).get('aspect', '9:16'):
            problems.append(f'shot {s["key"]}: reuse from another format needs a subject_box')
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
    return [s for s in SH.shots_of(plan) if s['type'] == 'image']


def _shot_geometry(plan: dict, shot: dict) -> tuple[bool, str]:
    """Offline reuse check: the source is the planned catalog asset (nominal size until it exists)."""
    src_aspect = shot.get('reuse_source_aspect', '16:9')
    w, h = AC.nominal_size(src_aspect)
    cand = {'type': shot['type'], 'aspect': src_aspect, 'width': w, 'height': h}
    return AC.geometry_decision(shot, cand, shot['aspect'])


def reuse_report(conn, job_id: int, plan: dict) -> list[dict]:
    """Offline only (no judge call): which shots plan a reuse and whether its geometry passes.
    The relevance judge runs after Gate 1 approval, inside generate()."""
    rows = []
    for s in SH.shots_of(plan):
        if s['type'] != 'image':
            continue
        if s.get('reuse_from'):
            ok, why = _shot_geometry(plan, s)
            rows.append({'beat': s['key'], 'scene': str(s.get('subject') or s.get('scene', ''))[:90], 'reuse': False,
                         'planned': ok, 'asset': s['reuse_from'] if ok else None, 'score': None,
                         'why': why})
        else:
            rows.append({'beat': s['key'], 'scene': str(s.get('subject') or s.get('scene', ''))[:90], 'reuse': False,
                         'planned': False, 'asset': None, 'score': None, 'why': 'new shot'})
    return rows


def expected_new_images(plan: dict) -> int:
    """Images generated if every planned reuse succeeds (display only; the worst case is what the cap guards)."""
    n = 0
    for s in SH.shots_of(plan):
        if s['type'] == 'image' and not (s.get('reuse_from') and _shot_geometry(plan, s)[0]):
            n += 1
    return n


def judge_estimate_usd() -> float:
    """One relevance call, priced conservatively (text prompt ~400 tokens in, 300 out)."""
    model = llm._resolved_model(JUDGE_MODULE)
    return max(llm.estimate_usd(model, 'x' * 1600, JUDGE_SYSTEM, 300), 0.01)


def google_chars_used_this_month(conn) -> int:
    """Google Chirp characters already recorded this UTC calendar month (counts against the free tier)."""
    start = datetime.now(timezone.utc).strftime('%Y-%m-01')
    total = 0
    for (units_json,) in conn.execute("SELECT units_json FROM usage_event WHERE provider='google-tts' AND created_at >= ?",
                                      (start,)):
        total += int(json.loads(units_json or '{}').get('characters', 0))
    return total


def estimate(conn, plan: dict, script: dict, reuse: list[dict]) -> list[dict]:
    """Worst-case estimate: every image shot generated new (reuse may only lower it), judge calls for planned
    reuses, narration at Google list rates above the free monthly tier, thumbnails, local rendering."""
    rate = config.get_float('USD_IDR_RATE')
    img_usd = config.get_float('HIGGSFIELD_IMAGE_USD')                       # live Higgsfield quote, 2027-01-01 (no discount)
    vid_usd = config.get_int('ANIMATION_SECONDS') * config.get_float('HIGGSFIELD_VIDEO_USD_PER_SEC')
    provider = plan.get('tts', {}).get('provider', 'elevenlabs')
    chars = sum(len(p) for lang in LANGS for p in script['languages'][lang]['narration'])
    if provider == 'google':
        # Chirp 3 HD at list price, except characters covered by a VERIFIED remaining free quota (free_quota.py).
        # Without a verified figure nothing is assumed free: the whole narration is priced at the paid rate.
        covered = min(chars, FQ.available(conn))
        billable = chars - covered
        narr_usd = billable * config.get_float('GOOGLE_TTS_USD_PER_1M_CHARS') / 1e6
        narr_label = (f'Google Chirp 3 HD narration EN + ID ({chars} chars; estimated free characters {covered:,} from the local ledger '
                      f'at Rp0, Google billing confirms Rp0 actual; billable at list price {billable:,})')
    else:
        narr_usd = chars * config.get_float('ELEVENLABS_USD_PER_1K_CREDITS') / 1000
        narr_label = f'ElevenLabs narration, all paragraphs EN + ID ({chars} credits)'
    shots = SH.shots_of(plan)
    img_n = sum(1 for s in shots if s['type'] == 'image')
    anim = sum(1 for s in shots if s['type'] == 'animation')
    judges = sum(1 for r in reuse if r.get('planned'))
    thumbs = len(plan['thumbnails']['concepts']) if plan['budget'].get('include_thumbnails') else 0
    items = [
        {'item': narr_label, 'usd': narr_usd},
        {'item': f'Higgsfield stills x{img_n} (worst case; planned reuse would lower this to x{expected_new_images(plan)})',
         'usd': img_n * img_usd},
        {'item': f'Higgsfield animations x{anim} (storytelling-critical motion only)', 'usd': anim * vid_usd},
        {'item': f'Thumbnail images x{thumbs} (one per concept; text composed locally)', 'usd': thumbs * img_usd},
        {'item': f'Reuse relevance judge x{judges} (paid text judge, runs only after approval)',
         'usd': judges * judge_estimate_usd()},
        {'item': 'Local on PC: render, subtitles, SRT, labels, QA, manifests', 'usd': 0.0},
    ]
    for it in items:
        it['idr'] = round(it['usd'] * rate)
    return items


def series_budget(conn, units: list[tuple[dict, dict]]) -> dict:
    """Sums the worst case of every unit in a series and checks it against the series cap, with the retake
    reserve counted (reserve stays unspent without a separate approval)."""
    per = []
    for plan, script in units:
        reuse = reuse_report(conn, None, plan)
        items = estimate(conn, plan, script, reuse)
        total = sum(i['idr'] for i in items)
        per.append({'episode': plan['episode'], 'worst_idr': total, 'job_cap_idr': plan['budget']['job_cap_idr'],
                    'within_job_cap': total <= plan['budget']['job_cap_idr']})
    worst = sum(p['worst_idr'] for p in per)
    cap = int(units[0][0]['budget']['series_cap_idr'])
    reserve = int(units[0][0]['budget']['retake_reserve_idr'])
    return {'units': per, 'worst_idr': worst, 'retake_reserve_idr': reserve, 'cap_idr': cap,
            'worst_plus_reserve_idr': worst + reserve, 'within_cap': worst + reserve <= cap,
            'all_units_within_job_cap': all(p['within_job_cap'] for p in per)}


def _narrator_label(plan: dict) -> str:
    if plan.get('tts', {}).get('provider') == 'google':
        return 'Google Chirp 3 HD ' + ', '.join(f'{l.upper()} {v}' for l, v in sorted((plan['tts'].get('voice_names') or {}).items()))
    return 'ElevenLabs ' + ', '.join(f'{l.upper()} {v}' for l, v in sorted(plan.get('voices', {}).items()))


def gate_card(job_id: int, plan: dict, items: list[dict], reuse: list[dict], series_note: str | None = None) -> str:
    total = sum(i['idr'] for i in items)
    cap = plan['budget']['job_cap_idr']
    lines = [f'<b>Gate 1 - {plan["episode"]} ({plan.get("format", {}).get("aspect", "9:16")})</b> | job #{job_id}',
             f'Narration: {_narrator_label(plan)}. Exact approved text in both languages.']
    if series_note:
        lines.append(series_note)
    lines.append('')
    lines += [f'- {i["item"]}: Rp{i["idr"]:,}' for i in items]
    lines += ['', f'<b>Worst case: Rp{total:,}</b> | unit cap Rp{cap:,} | retake reserve not included (separate approval)']
    lines += ['', '<b>Storyboard</b>:']
    for b in SH.shots_of(plan):
        span = f'p{b["paras"][0] + 1}' + (f'-{b["paras"][-1] + 1}' if len(b['paras']) > 1 else '')
        mark = 'paid motion' if b['type'] == 'animation' else 'still'
        lines.append(f'{b["key"]}. {span} {mark}: {str(b.get("subject") or b.get("scene", ""))[:90]}')
    lines += ['', '<b>Shared assets</b> (relevance judge after approval; needs at least 80):']
    for r in reuse:
        if r['planned']:
            lines.append(f'- {r["beat"]}: planned reuse of {r["asset"]} (framing passes); new image if the judge scores below 80')
    if not any(r['planned'] for r in reuse):
        lines.append('- no planned reuse for this unit')
    if plan.get('thumbnails', {}).get('concepts'):
        lines += ['', '<b>Thumbnail</b> (recommended concept A; the other concepts are not generated unless you ask):']
        for k, t in plan['thumbnails']['concepts'].items():
            lines.append(f'{k}: EN "{t["text"]["en"]}" | ID "{t["text"]["id"]}"')
    lines += ['', 'Publishing and scheduling are disabled. Approve to generate and render both languages.']
    return config.redact('\n'.join(lines))


def series_units(series: str) -> list[tuple[dict, dict]]:
    """Every unit plan of a series (episodes/<CODE>/plan.json with the same series) with its approved script."""
    units = []
    for p in sorted(EPISODES_DIR.glob('*/plan.json')):
        plan = json.loads(p.read_text(encoding='utf-8'))
        if plan.get('series') == series:
            units.append((plan, fetch_script(plan['episode'])))
    return units


def series_note(conn, series: str) -> str:
    sb = series_budget(conn, series_units(series))
    state = 'within' if sb['within_cap'] and sb['all_units_within_job_cap'] else 'OVER'
    return (f'Series {series}: worst case Rp{sb["worst_idr"]:,} + retake reserve Rp{sb["retake_reserve_idr"]:,} '
            f'= Rp{sb["worst_plus_reserve_idr"]:,} of the Rp{sb["cap_idr"]:,} cap ({state}). Units: ' +
            ', '.join(f'{u["episode"]} Rp{u["worst_idr"]:,}' for u in sb['units']))


def gate1(conn, plan: dict, script: dict, *, send: bool, series_note: str | None = None) -> dict:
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
    if st == 'GENERATING_ASSETS':
        # a revised estimate after production was approved needs fresh cost approval (state machine re-approval path)
        for nxt in ('NEEDS_REAPPROVAL', 'IMPORTED', 'STORYBOARDED'):
            sm.transition(conn, job_id, nxt, reason='revised cost estimate: re-approval before more paid calls')
        st = 'STORYBOARDED'
    if st == 'IMPORTED':
        sm.transition(conn, job_id, 'STORYBOARDED', reason='storyboard and estimate ready')
    if st in ('IMPORTED', 'STORYBOARDED'):
        sm.transition(conn, job_id, 'COST_APPROVAL_PENDING', reason='estimate sent for Gate 1')
    artifacts.save(conn, job_id, 'reuse', {'rows': reuse})
    art = artifacts.save(conn, job_id, 'estimate', {'items': items, 'total_idr': total, 'cap_idr': cap})
    ap = gate.open_gate(conn, job_id, gate.COST_GATE, art)
    sent = gate.send_telegram(gate_card(job_id, plan, items, reuse, series_note), gate.cost_keyboard(ap['nonce']))
    if not sent.get('sent'):
        raise EngineError(f'Gate 1 not sent: {sent.get("reason")}')
    return {**result, 'sent': True}


# ── generation (shared visuals, narration per language) ─────────────────
# ── shared-asset relevance judge (paid; runs only after Gate 1 approval) ─────
JUDGE_MODULE = 'content_library_judge'     # the same judge model and scale as the library (score 0-100, threshold 80)
JUDGE_SYSTEM = ('You score how well a generated visual matches a documentary narration line. Be strict: a visual that '
                'shows something else must score low. Answer with JSON only.')


def catalog_file(plan: dict) -> Path:
    """Series-level catalog: shared visuals are stored once under the series, not under one episode."""
    return P.episode_dir(plan.get('series', plan['episode'])) / 'assets' / AC.CATALOG_NAME


def judge_relevance(conn, job_id, requirement: str, asset: dict, *, executor=None) -> int:
    prompt = (f'Narration the shot must show:\n{requirement[:1200]}\n\n'
              f'Candidate visual (its generation brief and composition):\n{asset.get("description", "")[:800]}\n\n'
              'Return {"relevance": <0-100>, "reason": "<short>"}.')
    text, _ = llm.call(conn, JUDGE_MODULE, prompt, system=JUDGE_SYSTEM, max_tokens=300, temperature=0.0,
                       job_id=job_id, stage='reuse_judge', executor=executor)
    data = llm.parse_json(text) or {}
    try:
        return int(max(0, min(100, float(data.get('relevance', 0)))))
    except (TypeError, ValueError):
        return 0


def _requirement(script: dict, shot: dict) -> str:
    en = script['languages']['en']['narration']
    return ' '.join(en[p] for p in shot['paras'] if 0 <= p < len(en)) + f' | show: {shot.get("subject", "")}, {shot.get("action", "")}'


def try_reuse(conn, plan: dict, script: dict, shot: dict, job_id: int, *, judge_executor=None) -> tuple[Path | None, str]:
    """Offline geometry first, then the paid judge only if geometry passes. Returns (path, reason); path None = generate."""
    cat_path = catalog_file(plan)
    cat = AC.load(cat_path)
    asset = next((a for a in cat['assets'] if a['id'] == shot['reuse_from']), None)
    if asset is None:
        return None, 'source not generated yet'
    ok, why = AC.geometry_decision(shot, asset, shot['aspect'])
    if not ok:
        return None, f'framing: {why}'
    if asset.get('relevance') is None:
        score = judge_relevance(conn, job_id, _requirement(script, shot), asset, executor=judge_executor)
        AC.record_relevance(cat, asset['id'], score, requirement=shot['key'])
        AC.save(cat_path, cat)
        asset = next(a for a in cat['assets'] if a['id'] == shot['reuse_from'])
    ok2, why2 = AC.reuse_decision(shot, asset, shot['aspect'])
    if not ok2:
        return None, f'relevance: {why2}'
    return Path(asset['path']), f'{why2}; relevance {asset["relevance"]}'


def register_visual(plan: dict, shot: dict, path: Path) -> None:
    cat_path = catalog_file(plan)
    cat = AC.load(cat_path)
    aid = f'{plan["episode"]}:{shot["key"]}'
    if any(a['id'] == aid for a in cat['assets']):
        return
    v = next(x for x in render.probe(path)['streams'] if x.get('codec_type') == 'video')
    AC.register(cat, asset_id=aid, path=str(path), type_=shot['type'], aspect=shot['aspect'],
                width=int(v['width']), height=int(v['height']), subject_box=shot.get('subject_box'),
                episode=plan['episode'], shot=shot['key'],
                description=f'{shot.get("subject", "")}. {shot.get("action", "")}. {shot.get("prompt", "")}')
    AC.save(cat_path, cat)





def generate(conn, plan: dict, script: dict, job_id: int, *, client=None, out=print, judge_executor=None) -> dict:
    """Visuals once per shot (shared by EN and ID), narration once per paragraph and language.
    A shot with a planned reuse takes the catalogued asset only if geometry and relevance pass; otherwise it is
    generated, which the worst-case estimate already covers. Every paid call is cached, so a retry never pays twice."""
    code = plan['episode']
    d = P.episode_dir(code)
    assets, audio = d / 'assets', d / 'audio'
    assets.mkdir(parents=True, exist_ok=True)
    audio.mkdir(parents=True, exist_ok=True)
    use_library = bool(plan.get('library_reuse', True))
    visuals, outcomes = {}, []
    for s in SH.shots_of(plan):
        if s['type'] == 'image' and s.get('reuse_from'):
            path, why = try_reuse(conn, plan, script, s, job_id, judge_executor=judge_executor)
            if path is not None:
                visuals[s['key']] = path
                outcomes.append({'shot': s['key'], 'outcome': 'reused', 'from': s['reuse_from'], 'why': why})
                out(f'  visual {s["key"]}: reused {s["reuse_from"]} ({why})')
                continue
            outcomes.append({'shot': s['key'], 'outcome': 'generated', 'why': why})
        if s['type'] == 'image':
            visuals[s['key']] = P.image_beat(conn, job_id, s, assets, episode=code, client=client, use_library=use_library)
        else:
            visuals[s['key']] = P.higgsfield_asset(conn, job_id, s, assets, client=client)
        register_visual(plan, s, visuals[s['key']])
        out(f'  visual {s["key"]}: {s["type"]} ready')
    artifacts.save(conn, job_id, 'reuse_outcomes', {'rows': outcomes})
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
        aspect = plan.get('format', {}).get('aspect', '9:16')
        for k, t in plan['thumbnails']['concepts'].items():
            thumbs[k] = P.image_beat(conn, job_id, {'beat': f'thumb{k}', 'key': f'thumb{k}', 'type': 'image', 'aspect': aspect,
                                                   'prompt': t['prompt']},
                                     assets, episode=code, client=client, use_library=use_library)
    return {'visuals': visuals, 'narration': parts, 'thumbnails': thumbs, 'reuse_outcomes': outcomes}


# ── rendering ───────────────────────────────────────────────────────────
def render_language(d: Path, plan: dict, script: dict, lang: str, gen: dict, *, music: Path) -> dict:
    """Renders one language in the plan's aspect (16:9 long-form or 9:16 Shorts) using the frame context."""
    with render.frame(plan.get('format', {}).get('aspect', '9:16')):
        return _render_language(d, plan, script, lang, gen, music=music)


def _render_language(d: Path, plan: dict, script: dict, lang: str, gen: dict, *, music: Path) -> dict:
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
    shots = SH.shots_of(plan)
    bounds = SH.shot_timeline(shots, spans, total)          # one timeline for beats and shots (same result for beats)
    beat_durs = [e - s for s, e in bounds]
    lens, _ = render.xfade_plan(beat_durs)
    clips, overlays = [], []
    for i, b in enumerate(shots):
        dur = lens[i]
        o = work / f'clip_{b["key"]}.mp4'
        label = (b.get('label') or {}).get(lang)
        card = (b.get('card') or {}).get(lang)
        if card:
            card = card.split('\n')[0].strip()                 # rule 24: one reference line on screen
        style = 'pull' if 'out' in (b.get('motion') or '') else render.style_for(i)
        src = gen['visuals'][b['key']]
        if b['type'] == 'animation':
            render.video_clip(src, dur, o, style=style, label=label, card=card)
        else:
            render.image_clip(src, dur, o, style=style, label=label, card=card)
        clips.append(o)
        if label or card:
            t0, t1 = bounds[i]
            width = max(len(t) * size * 0.55 for t, size in render.overlay_lines(label, card))
            x0 = (render.W - width) / 2
            overlays.append({'name': f'overlay_{b["key"]}', 't0': t0, 't1': t1, 'x0': x0, 'y0': render.OVERLAY_Y,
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


def short_cover(video: Path, headline: str, out: Path) -> None:
    """Shorts cover (no paid call): the frame at 1 s of the rendered Short with the localised title as headline,
    composed with the same thumbnail treatment as the long-form thumbnails."""
    frame = out.with_name(out.stem + '_frame.png')
    render.run(['-y', '-ss', '1', '-i', str(video), '-frames:v', '1', str(frame)], out.parent)
    render.thumbnail_pro(frame, headline, out)
    frame.unlink(missing_ok=True)


def render_all(d: Path, plan: dict, script: dict, gen: dict) -> dict:
    code = plan['episode']
    music = d / 'assets' / f'{code.lower()}_music_bed.wav'
    music.parent.mkdir(parents=True, exist_ok=True)
    if not music.exists():
        render.synth_music(float(plan['format']['max_seconds']), music)
    results = {lang: render_language(d, plan, script, lang, gen, music=music) for lang in LANGS}
    # thumbnails: shared concept image per concept, text localised per language
    with render.frame(plan.get('format', {}).get('aspect', '9:16')):
        for k, img in gen.get('thumbnails', {}).items():
            for lang in LANGS:
                out = d / 'final' / f'{code}_{LANG_TAG[lang]}_thumbnail_{k}.jpg'
                render.thumbnail_pro(img, plan['thumbnails']['concepts'][k]['text'][lang], out)
    if not plan.get('thumbnails', {}).get('concepts') and plan.get('format', {}).get('aspect') == '9:16':
        # Shorts have no generated thumbnail: a localised cover per language from the rendered Short (no paid call)
        with render.frame('9:16'):
            for lang in LANGS:
                short_cover(Path(results[lang]['final']), plan['title'][lang],
                            d / 'final' / f'{code}_{LANG_TAG[lang]}_cover.jpg')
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
    ai_used = any(b['type'] == 'image' or b['type'] == 'animation' for b in SH.shots_of(plan))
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


def run(conn, plan: dict, script: dict, *, client=None, out=print, send_gate2: bool = True, judge_executor=None) -> dict:
    code = plan['episode']
    job_id = get_or_create_job(conn, plan, script)
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st not in ('GENERATING_ASSETS', 'ASSEMBLING'):
        raise EngineError(f'job #{job_id} is in {st}; Gate 1 must be approved first (state GENERATING_ASSETS)')
    d = P.episode_dir(code)
    gen = generate(conn, plan, script, job_id, client=client, out=out, judge_executor=judge_executor)   # cached: never paid twice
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
