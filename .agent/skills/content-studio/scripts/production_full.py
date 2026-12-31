"""AI Content Studio - full episode production (EP001), owner-approved plan of 2026-12-31.

Reuses the pilot's checkpointed assets (beats 1-6 visuals, narration p1-p6, music, SFX)
and adds the remaining beats from a fixed, owner-approved storyboard:
- AI images / animations (Higgsfield), labelled "AI-generated illustration" on screen;
- one real CC0 photo (Met Museum pendant) with its credit, never labelled AI;
- text cards for artifacts without a rights-cleared photo (no manufactured evidence);
- on-screen scripture / tafsir reference cards per language.
Ending per the Doc: 2 s pause, music stops, fade to black. Captions burned in + SRT.
Gate 1 (cost) before any paid call; finished episode goes to Telegram as review copies.
Publishing stays disabled.
"""
from __future__ import annotations

import json
from pathlib import Path

import artifacts
import budget
import config
import gate
import production as P
import providers
import render
import state_machine as sm
from schema import now

FULL_CAP_DEFAULT = 30000
PHOTO = 'met_flying_fish_pendant.jpg'

NEG = ' Photoreal cinematic, warm desert gold and ember palette, vertical 9:16. No text, no letters, no logos, no people\'s faces, no holy figures.'

# beat -> spec. 'reuse' points at a pilot beat number. Card/label texts per language.
PLAN = {
    7: {'type': 'image', 'prompt': 'Ancient bronze workshop at the Temple: two monumental cast bronze pillars with lily capitals and a great bronze basin on oxen, molten bronze glow, artisans seen only from behind in shadow.' + NEG,
        'card': {'en': '1 Chronicles 22:3  ·  1 Kings 7:13–47\nMatthew 12:42', 'id': '1 Tawarikh 22:3  ·  1 Raja-raja 7:13–47\nMatius 12:42'}},
    8: {'type': 'animation', 'prompt': 'Powerful wind sweeping across desert mountains at sunrise, fast-moving clouds and sand streams, sense of immense distance travelled, aerial camera gliding forward.' + NEG,
        'card': {'en': 'Quran, Saba 34:12  ·  Al-Anbiya 21:81', 'id': "QS Saba' 34:12  ·  QS Al-Anbiya 21:81"}, 'sfx': 'whoosh'},
    9: {'type': 'reuse', 'from': 2, 'motion': 'slow pull-out'},
    10: {'type': 'animation', 'prompt': 'Illustrative reconstruction: a vast wooden platform carrying tents, horses, camels and royal supplies, lifted by the wind high above clouds and desert, seen from a distance; no rider or central figure visible.' + NEG,
         'label': {'en': "Illustrative reconstruction (Ibn Kathir's commentary) · AI", 'id': 'Rekonstruksi ilustratif (tafsir Ibnu Katsir) · AI'},
         'card': {'en': 'Tafsir Ibn Kathir on Al-Anbiya 21:81', 'id': 'Tafsir Ibnu Katsir, QS Al-Anbiya 21:81'}},
    11: {'type': 'image', 'prompt': 'Antique parchment world map, warm candle light, three softly glowing points over Egypt, Colombia and Romania, no lettering on the map.' + NEG,
         'card': {'en': 'Egypt  ·  Colombia  ·  Romania', 'id': 'Mesir  ·  Kolombia  ·  Rumania'}},
    12: {'type': 'card', 'title': {'en': 'Saqqara Bird', 'id': 'Burung Saqqara'},
         'lines': {'en': ['Wooden carving · Egypt', 'Over 2,000 years old', '2023 study: poor glide performance', '(Zierow & Lesemann, 2023)'],
                   'id': ['Ukiran kayu · Mesir', 'Berusia lebih dari 2.000 tahun', 'Studi 2023: kemampuan melayang buruk', '(Zierow & Lesemann, 2023)']}},
    13: {'type': 'photo', 'file': PHOTO,
         'credit': {'en': 'Gold pendant, Tolima (?), Colombia · The Met, CC0', 'id': 'Liontin emas, Tolima (?), Kolombia · The Met, CC0'},
         'card': {'en': 'Authentic ornament, not a modern replica', 'id': 'Ornamen asli, bukan replika modern'}},
    14: {'type': 'card', 'title': {'en': 'Wedge of Aiud', 'id': 'Baji Aiud'},
         'lines': {'en': ['Aluminum object · Romania', 'Age unverified', 'Aircraft-part idea: a TV hypothesis'],
                   'id': ['Benda aluminium · Rumania', 'Usia belum terbukti', 'Dugaan bagian pesawat: hipotesis TV']}},
    15: {'type': 'animation', 'prompt': 'Macro shot of polished metal surface becoming an aircraft wing, visible airflow streamlines and heat shimmer, then a modern jet crossing a golden sky.' + NEG, 'sfx': 'metal'},
    16: {'type': 'image', 'prompt': 'Quiet desert ruins at dusk, long shadows, a single shaft of light, contemplative mood, open horizon.' + NEG},
    17: {'type': 'image', 'prompt': 'Oil lamp glowing beside an old closed leather-bound manuscript on a wooden desk, dust in the light beam, intimate and mysterious.' + NEG},
    18: {'type': 'image', 'prompt': 'Split composition: on the left an ornate antique carpet floating over dunes, on the right the faint silhouette of an aircraft in the same sky, balanced, neither favoured, dusk light.' + NEG},
}
EXTRA_IMAGES = {
    'vitrine': 'Empty glass museum display case on a dark plinth, soft spotlight, deep shadow background, nothing inside the case.' + NEG,
    'thumbnail': 'Ornate antique carpet floating above golden desert dunes at dusk, faint modern aircraft contrail high in the sky, dramatic light, strong focal point in lower half.' + NEG,
}
LABEL_AI = {'en': 'AI-generated illustration', 'id': 'Ilustrasi AI'}
REF_PILOT = {5: {'en': 'Quran, Saba 34:10–11', 'id': "QS Saba' 34:10–11"},
             6: {'en': 'Quran, Saba 34:12', 'id': "QS Saba' 34:12"}}
THUMB_TEXT = {'en': 'FLYING MACHINE?', 'id': 'MESIN TERBANG?'}
VOICE_KEYS = {'en': 'en_eleven', 'id': 'id_eleven'}


class Stop(P.StopRun):
    pass


def pilot_job(conn, code):
    j = conn.execute("SELECT id FROM job WHERE episode_code=? AND format='pilot' AND state='PREVIEWS_DELIVERED' "
                     "ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    if not j:
        raise Stop('No delivered pilot to reuse assets from')
    return j[0]


def full_job(conn, code, script) -> int:
    j = conn.execute("SELECT id FROM job WHERE episode_code=? AND format='full' AND state NOT IN ('CANCELLED','REJECTED') "
                     "ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    if j:
        prev = artifacts.load(artifacts.latest(conn, j[0], 'script'))
        if prev.get('narration_sha256') != script['narration_sha256']:
            sm.transition(conn, j[0], 'NEEDS_REAPPROVAL', reason='approved narration changed in the Doc')
            raise Stop('The approved narration changed; job stopped for re-approval')
        return j[0]
    ts = now()
    tid = conn.execute('INSERT INTO topic(title, pillar, origin, created_at) VALUES (?,?,?,?)',
                       (script['working_title'], 'Ancient technology and prophets', 'google_doc', ts)).lastrowid
    jid = conn.execute('INSERT INTO job(topic_id, episode_code, format, state, budget_cap_idr, idempotency_key, created_at, updated_at) '
                       'VALUES (?,?,?,?,?,?,?,?)', (tid, code, 'full', 'IMPORTED', FULL_CAP_DEFAULT,
                                                    f'{code}:full:{script.get("doc_revision")}', ts, ts)).lastrowid
    conn.execute('INSERT INTO transition(job_id, from_state, to_state, actor, reason, at) VALUES (?,?,?,?,?,?)',
                 (jid, None, 'IMPORTED', 'owner', 'full production, owner-approved plan 2026-12-31', ts))
    artifacts.save(conn, jid, 'script', script)
    return jid


def full_storyboard(pilot_sb: dict) -> list[dict]:
    beats = [dict(b) for b in pilot_sb['beats']]                      # beats 1-6: exact pilot specs (cache hits)
    for n in range(7, 19):
        beats.append({'beat': n, **PLAN[n]})
    return beats


def _cached(conn, provider, model, params) -> bool:
    row = conn.execute('SELECT path, status FROM asset WHERE cache_key=?', (P._h(provider, model, params),)).fetchone()
    return bool(row and row['status'] == 'done' and row['path'] and Path(row['path']).exists())


def narration_params(lang, paras, i, excerpt_n):
    """Paragraphs covered by the pilot keep the pilot's context (exact cache hit); later ones use full context."""
    ctx = paras[:excerpt_n] if i < excerpt_n else paras
    prev_t = ctx[i - 1] if i > 0 else ''
    next_t = ctx[i + 1] if i + 1 < len(ctx) else ''
    return ctx, {'voice': P.voice_id(VOICE_KEYS[lang]), 'model': config.get('ELEVENLABS_MODEL'), 'text': paras[i],
                 'prev': prev_t, 'next': next_t}


def estimate(conn, script, beats, excerpt_n) -> list[dict]:
    rate = config.get_float('USD_IDR_RATE')
    img_usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_IMAGE_MODEL'), {'prompt': 'x', 'resolution': '2k', 'aspect_ratio': '9:16'}) or 0.01
    vid_usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_VIDEO_MODEL'), {'prompt': 'x', 'duration': 5, 'resolution': '720p', 'aspect_ratio': '9:16'}) or 0.4
    import library
    wanted = [(b['beat'], b['prompt']) for b in beats if b['type'] == 'image'] + list(EXTRA_IMAGES.items())
    new_img, reuse_img = 0, 0
    for beat_no, prompt in wanted:
        if P.image_cached(conn, prompt):
            continue
        row, _ = library.choose(conn, prompt, episode=script['episode_code'], beat=beat_no, record=False)
        if row:
            reuse_img += 1
        else:
            new_img += 1
    new_vid = sum(1 for b in beats if b['type'] == 'animation' and not _cached(conn, 'higgsfield', config.get('HIGGSFIELD_VIDEO_MODEL'),
                                                                                {'prompt': b['prompt'], 'duration': 5, 'resolution': '720p', 'aspect_ratio': '9:16'}))
    credits = 0
    for lang in ('en', 'id'):
        paras = script['languages'][lang]['narration']
        for i in range(len(paras)):
            _, params = narration_params(lang, paras, i, excerpt_n)
            if not _cached(conn, 'elevenlabs', params['model'], params):
                credits += len(paras[i])
    items = [
        {'item': f'ElevenLabs narration, new paragraphs ({credits} credits; Sawyer EN + Ahmad ID)', 'usd': credits * config.get_float('ELEVENLABS_USD_PER_1K_CREDITS') / 1000},
        {'item': f'Higgsfield new images x{new_img} (library reuse at >= 80 relevance: {reuse_img})', 'usd': new_img * img_usd},
        {'item': f'Higgsfield new animations x{new_vid} (5 s, 720p 9:16)', 'usd': new_vid * vid_usd},
        {'item': 'Retake allowance (2 images + 1 animation, only if a visual is rejected)', 'usd': 2 * img_usd + vid_usd, 'reserve_only': True},
        {'item': 'Reused from pilot: beats 1-6 visuals, narration p1-p6, music, SFX', 'usd': 0.0},
        {'item': 'Local on PC: captions + SRT, reference cards, photo/text cards, ending, thumbnails, render, QA', 'usd': 0.0},
    ]
    for it in items:
        it['idr'] = round(it['usd'] * rate)
    return items


def gate_card(job_id, items, beats, spent) -> str:
    total = sum(i['idr'] for i in items)
    lines = [f'<b>Gate 1 - EP001 full episode</b> | job #{job_id}',
             'Narrators: ElevenLabs Sawyer (EN), Ahmad (ID). Exact approved text, about 2:20 per language.', '']
    lines += [f'- {i["item"]}: Rp{i["idr"]:,}' for i in items]
    lines += ['', f'<b>Total incl. retake allowance: Rp{total:,}</b> | cap Rp{FULL_CAP_DEFAULT:,} | spent on this job: Rp{spent:,.0f}',
              'Artifacts: Met pendant = real CC0 photo; Saqqara Bird and Wedge of Aiud = text cards (no rights-cleared photo; nothing fabricated).',
              'New visuals:'] + [f'{b["beat"]}. {b["type"]}: {b.get("prompt", b.get("file", b.get("title", {}).get("en", "")))[:80]}'
                                 for b in beats if b['beat'] >= 7 and b['type'] in ('image', 'animation')]
    lines.append('Publishing stays disabled. Approve to generate and render both languages; the finished videos come to this chat.')
    return config.redact('\n'.join(lines))


def run_gate(conn, job_id, items, beats, wait_minutes):
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st in ('GENERATING_ASSETS', 'ASSEMBLING', 'VIDEO_QA', 'VIDEO_APPROVAL_PENDING'):
        return
    if st == 'IMPORTED':
        sm.transition(conn, job_id, 'STORYBOARDED', reason='owner-approved full plan')
        st = 'STORYBOARDED'
    if st == 'STORYBOARDED':
        sm.transition(conn, job_id, 'COST_APPROVAL_PENDING', reason='full episode estimate')
    content = {'items': items, 'total_idr': sum(i['idr'] for i in items), 'beats': beats}
    est = artifacts.latest(conn, job_id, 'estimate')
    if est is None or artifacts.load(est) != content:
        art = artifacts.save(conn, job_id, 'estimate', content)
        ap = gate.open_gate(conn, job_id, gate.COST_GATE, art)
        sent = gate.send_telegram(gate_card(job_id, items, beats, budget.committed(conn, job_id=job_id)), gate.cost_keyboard(ap['nonce']))
        if not sent.get('sent'):
            raise Stop(f'Could not send Gate 1 to Telegram: {sent.get("reason")}')
    gate.poll_callbacks(conn, minutes=wait_minutes,
                        until=lambda c: c.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] != 'COST_APPROVAL_PENDING')
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st != 'GENERATING_ASSETS':
        raise Stop(f'Gate 1 not approved yet (state {st}). Re-run "studio.py produce" after approving in Telegram.')


def produce(conn, code='EP001', *, wait_minutes=20.0, out=print) -> dict:
    if P.preconditions():
        raise Stop('Preconditions failed:\n- ' + '\n- '.join(P.preconditions()))
    text, meta = P.fetch_doc(code)
    import episode_import
    script = episode_import.parse_text(text)
    if (script.get('editorial_status') or '').upper() != config.get('APPROVED_STATUS').upper():
        raise Stop(f'{code} is not {config.get("APPROVED_STATUS")}')
    script.update(source='google_doc', doc_id=meta['id'], doc_modified=meta.get('modifiedTime'),
                  doc_revision=meta.get('headRevisionId'), narration_sha256=P.narration_hash(script))
    pj = pilot_job(conn, code)
    pilot_sb = artifacts.load(artifacts.latest(conn, pj, 'storyboard'))
    if artifacts.load(artifacts.latest(conn, pj, 'script'))['narration_sha256'] != script['narration_sha256']:
        raise Stop('Narration differs from the pilot import; re-approval needed')
    job_id = full_job(conn, code, script)
    excerpt_n = len(pilot_sb['excerpt']['en'])
    beats = full_storyboard(pilot_sb)
    items = estimate(conn, script, beats, excerpt_n)
    out(f'Job #{job_id}: estimate Rp{sum(i["idr"] for i in items):,} (cap Rp{FULL_CAP_DEFAULT:,})')
    try:
        run_gate(conn, job_id, items, beats, wait_minutes)
        out('  Gate 1 approved')
        return generate_and_render(conn, job_id, script, beats, excerpt_n, out=out)
    except providers.ProviderError as e:
        st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        gate.send_telegram(config.redact(f'<b>Content Studio stopped - provider error</b> | {code} full job #{job_id}\nIn {st}: {str(e)[:300]}\n'
                                         'Fix it and re-run; finished assets are reused, nothing is paid twice.'))
        raise Stop(f'Provider error in {st}: {e}')
    except budget.BudgetExceeded as e:
        st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
        sm.transition(conn, job_id, 'BUDGET_PAUSED', reason=f'paused in {st}: {e}')
        gate.send_telegram(config.redact(f'<b>Content Studio paused - budget</b> | {code} full job #{job_id}\n{e}'))
        raise Stop(f'Budget pause in {st}: {e}')


def _hf_image(conn, job_id, name, prompt, d):
    return P.image_beat(conn, job_id, {'beat': name, 'type': 'image', 'prompt': prompt}, d / 'assets', episode='EP001')


def generate_and_render(conn, job_id, script, beats, excerpt_n, *, out=print) -> dict:
    code = script['episode_code']
    d = P.episode_dir(code)
    (d / 'final').mkdir(exist_ok=True)
    cap_job = conn.execute('SELECT budget_cap_idr FROM job WHERE id=?', (job_id,)).fetchone()[0]
    import os
    os.environ['PILOT_BUDGET_IDR'] = str(cap_job)                       # paid_asset reserves against this job's cap
    visuals = {}
    for b in beats:
        if b['type'] == 'image':
            visuals[b['beat']] = P.image_beat(conn, job_id, b, d / 'assets', episode=code)
        elif b['type'] == 'animation':
            visuals[b['beat']] = P.higgsfield_asset(conn, job_id, b, d / 'assets')
    for b in beats:
        if b['type'] == 'reuse':
            visuals[b['beat']] = visuals[b['from']]
    extra = {k: _hf_image(conn, job_id, k, p, d) for k, p in EXTRA_IMAGES.items()}
    photo = d / 'assets' / 'photos' / PHOTO
    if not photo.exists():
        raise Stop(f'Licensed photo missing: {photo}')
    out(f'  visuals ready ({len(visuals)} beats + {len(extra)} extra)')
    if P.narration_hash(script) != script['narration_sha256']:
        raise Stop('Narration hash mismatch; refusing to synthesize')
    audio = {}
    for lang in ('en', 'id'):
        paras = script['languages'][lang]['narration']
        parts = []
        for i in range(len(paras)):
            ctx, params = narration_params(lang, paras, i, excerpt_n)
            parts.append(P.tts_asset(conn, job_id, VOICE_KEYS[lang], lang, 'elevenlabs', ctx, i, d / 'audio'))
        audio[lang] = parts
    out('  narration ready (EN + ID)')
    if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'GENERATING_ASSETS':
        sm.transition(conn, job_id, 'ASSEMBLING', reason='assets ready')
    music, whoosh, clang = d / 'assets' / 'music_bed.wav', d / 'assets' / 'sfx_whoosh.wav', d / 'assets' / 'sfx_metal.wav'
    if not music.exists() or render.duration(music) < 200:
        render.synth_music(200.0, d / 'assets' / 'music_bed_full.wav')
        music = d / 'assets' / 'music_bed_full.wav'
    results = {}
    for lang in ('en', 'id'):
        ckpt = d / 'work' / f'full_{lang}' / 'render_result.json'
        sig = artifacts.sha256({'beats': beats, 'audio': [str(p) for p in audio[lang]], 'music': str(music)})
        if ckpt.exists():
            saved = json.loads(ckpt.read_text(encoding='utf-8'))
            if saved.get('sig') == sig and all(Path(saved['result'][k]).exists() for k in ('final', 'srt', 'thumbnail', 'review')):
                results[lang] = saved['result']
                out(f'  {lang.upper()}: reusing finished render (checkpoint)')
                continue
        results[lang] = render_language(d, lang, script, beats, visuals, extra, photo, audio[lang], music,
                                        {'whoosh': whoosh, 'metal': clang})
        ckpt.write_text(json.dumps({'sig': sig, 'result': results[lang]}, ensure_ascii=False, default=str), encoding='utf-8')
        out(f'  rendered {lang.upper()}: {results[lang]["qa"]["duration_s"]}s, QA {"PASS" if results[lang]["qa"]["passed"] else "CHECK"}')
    if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'ASSEMBLING':
        sm.transition(conn, job_id, 'VIDEO_QA', reason='both languages rendered')
    manifest = write_manifest(conn, job_id, d, results)
    artifacts.save(conn, job_id, 'final_qa', {k: v['qa'] for k, v in results.items()})
    return {'job_id': job_id, 'results': results, 'manifest': str(manifest)}


def render_language(d, lang, script, beats, visuals, extra, photo, parts, music, sfx, *, segments=None, cta=None,
                    work_name=None) -> dict:
    """segments: narration text per beat (defaults to the script paragraphs). cta: on-screen comment prompt
    shown for ~3 s after the final question (EDITORIAL_RULES 8). No blanket AI overlay (rule 10)."""
    work = d / 'work' / (work_name or f'full_{lang}')
    work.mkdir(parents=True, exist_ok=True)
    paras = segments or script['languages'][lang]['narration']
    narr = work / 'narration.wav'
    cta_secs = 3.0 if cta else 0.0
    raw = render.concat_narration(parts, narr, tail=max(2.0, cta_secs + 0.6))
    lead = render.LEAD_IN
    spans = [(a + lead, b + lead) for a, b in raw]
    total = render.duration(narr) + lead + 0.1
    beat_durs = []
    for i, b in enumerate(beats):
        start = 0.0 if i == 0 else spans[i][0]
        end = spans[i + 1][0] if i + 1 < len(spans) else total
        beat_durs.append(end - start)
    lens, _ = render.xfade_plan(beat_durs)
    clips, overlays = [], []
    for i, b in enumerate(beats):
        dur = lens[i]                                        # beat length plus the crossfade into the next beat
        o = work / f'clip{b["beat"]:02d}.mp4'
        card = (b.get('card') or {}).get(lang) or (REF_PILOT.get(b['beat']) or {}).get(lang)
        if card:
            # Rule 24: one brief line on screen. Further references go to the video description.
            card = card.split('\n')[0].strip()
        label = (b.get('label') or {}).get(lang)            # only reconstruction-type labels (rule 11)
        style = 'pull' if 'out' in (b.get('motion') or '') else render.style_for(i)
        if b['type'] == 'animation':
            render.video_clip(visuals[b['beat']], dur, o, style=style, label=label, card=card)
        elif b['type'] in ('image', 'reuse'):
            render.image_clip(visuals[b['beat']], dur, o, style=style, label=label, card=card)
        elif b['type'] == 'photo':
            render.photo_clip(photo, dur, o, credit=b['credit'][lang], card=card)
        elif b['type'] == 'card':
            render.card_clip(extra['vitrine'], dur, o, title=b['title'][lang], lines=b.get('lines', {}).get(lang), label=label)
        clips.append(o)
        if label or card:
            t0 = spans[i][0] if i else 0.0
            width = max(len(t) * size * 0.55 for t, size in render.overlay_lines(label, card))
            x0 = (render.W - width) / 2
            overlays.append({'name': f'overlay_beat{b["beat"]:02d}', 't0': t0, 't1': t0 + beat_durs[i],
                             'x0': x0, 'y0': render.OVERLAY_Y, 'x1': x0 + width,
                             'y1': render.OVERLAY_Y + render.overlay_block_height(label, card)})
    subs = work / 'subs.ass'
    sub_events = render.write_ass(paras, spans, subs)
    srt = d / 'final' / f'{script["episode_code"]}_{lang.upper()}.srt'
    render.write_srt(paras, spans, srt)
    for t0, t1, lines in sub_events:
        width = max(len(x) for x in lines) * render.SUB_FONT * 0.55
        x0 = (render.W - width) / 2
        overlays.append({'name': 'subtitles', 't0': t0, 't1': t1, 'x0': x0, 'y0': 1250, 'x1': x0 + width, 'y1': 1400})
    events = []
    for i, b in enumerate(beats):
        f = sfx.get(b.get('sfx') or '')
        if f and i > 0:
            events.append((f, max(0.0, raw[i][0] - 0.35), 0.55))
    for f in [music] + [e[0] for e in events]:
        if not (work / f.name).exists():
            (work / f.name).write_bytes(f.read_bytes())
    name = f'{script["episode_code"]}_{lang.upper()}'
    tmp = work / f'{name}.mp4'
    cta_arg = (cta, raw[-1][1] + render.LEAD_IN + 0.3, cta_secs) if cta else None
    intel = render.assemble(clips, beat_durs, narr, work / music.name, [(work / e[0].name, e[1], e[2]) for e in events],
                            subs, tmp, label=None, music_until=raw[-1][1], fade_out=0.6, cta=cta_arg)
    if cta:
        words = cta[0].split()
        mid = max(1, len(words) // 2 + (1 if len(words) % 2 else 0))
        cta_lines = [' '.join(words[:mid]), ' '.join(words[mid:])]
        cta_longest = max(len(x) for x in cta_lines)
        cta_fs = min(92, int(960 / (0.6 * max(1, cta_longest))))
        cta_w = cta_longest * cta_fs * 0.6
        overlays.append({'name': 'cta', 't0': cta_arg[1], 't1': cta_arg[1] + cta_secs,
                         'x0': (render.W - cta_w) / 2, 'y0': 600, 'x1': (render.W + cta_w) / 2, 'y1': 900})
    final = d / 'final' / f'{name}.mp4'
    final.write_bytes(tmp.read_bytes())
    q = render.qa(final, max_seconds=config.get_float('MAX_DURATION_SECONDS') if config.get('MAX_DURATION_SECONDS') else 180,
                  target_lufs=config.get_float('TARGET_LOUDNESS_LUFS'))
    q['opening'] = intel
    q['checks']['opening_intelligibility'] = bool(intel.get('passed'))
    if cta:
        q['checks']['cta_shown'] = render.duration(final) - (raw[-1][1] + render.LEAD_IN) >= cta_secs
    # Visual QA (rendering standards): measured on the rendered file; contact sheets for inspection
    import visual_qa as VQ
    sync_spans = [(0.0, 0.0)] + spans[1:]
    vis = VQ.visual_report(final, events=sub_events, overlays=overlays, timeline=intel['timeline'],
                           spans=sync_spans, out_dir=d / 'final' / 'qa', stem=name)
    q['visual'] = vis
    q['checks'].update({f'visual_{k}': v for k, v in vis['checks'].items()})
    q['passed'] = all(q['checks'].values())
    thumb = d / 'final' / f'{name}_thumbnail.jpg'
    if extra.get('thumbnail') and not cta:                 # v1 behaviour; revisions handle thumbnails separately
        tw = work / 'thumb.jpg'
        render.thumbnail(extra['thumbnail'], THUMB_TEXT[lang], tw)
        thumb.write_bytes(tw.read_bytes())
    review = render.review_copy(final, work / f'{name}_review720.mp4')
    return {'final': str(final), 'srt': str(srt), 'thumbnail': str(thumb), 'review': str(review), 'qa': q,
            'title': script['languages'][lang]['title']}


def write_manifest(conn, job_id, d, results) -> Path:
    assets = [dict(r) for r in conn.execute('SELECT kind, provider, model, path, cost_idr, created_at FROM asset WHERE status="done" '
                                            'AND (job_id=? OR job_id IN (SELECT id FROM job WHERE format="pilot" AND episode_code="EP001"))', (job_id,))]
    photo_meta = d / 'assets' / 'photos' / PHOTO.replace('.jpg', '.json')
    m = {'episode': 'EP001', 'job_id': job_id, 'created_at': now(),
         'outputs': {k: {x: v[x] for x in ('final', 'srt', 'thumbnail', 'title')} for k, v in results.items()},
         'qa': {k: v['qa'] for k, v in results.items()},
         'licensed_photos': [json.loads(photo_meta.read_text(encoding='utf-8'))] if photo_meta.exists() else [],
         'music_sfx': 'original, synthesized locally with FFmpeg (no third-party licence)',
         'ai_assets': [a for a in assets if a['provider'] == 'higgsfield'],
         'narration': [a for a in assets if a['provider'] == 'elevenlabs'],
         'cost_idr': {'this_job': budget.committed(conn, job_id=job_id)},
         'youtube': {'containsSyntheticMedia': True, 'default_privacy': 'private',
                     'note': 'altered/synthetic content disclosure required (EDITORIAL_RULES 12)'}}
    f = d / 'final' / 'EP001_manifest.json'
    f.write_text(json.dumps(m, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    return f


def deliver(conn, res) -> None:
    chats = sorted(config.telegram_allowed('chat'))
    for lang in ('en', 'id'):
        r = res['results'][lang]
        q = r['qa']
        cap = (f'<b>EP001 {lang.upper()} - {r["title"]}</b>\n{q["duration_s"]}s | {q["integrated_lufs"]} LUFS | '
               f'opening margin {q["opening"].get("worst_margin_db")} dB | QA {"passed" if q["passed"] else "check: " + ", ".join(k for k, v in q["checks"].items() if not v)}\n'
               f'720p review copy; full-quality master on the PC.')
        for chat in chats:
            providers.telegram_send_file(chat, r['review'], cap, 'sendVideo')
            providers.telegram_send_file(chat, r['thumbnail'], f'Thumbnail {lang.upper()}', 'sendPhoto')
    job_id = res['job_id']
    by = conn.execute('SELECT provider, stage, ROUND(SUM(cost_idr)) AS idr FROM usage_event WHERE job_id=? GROUP BY provider, stage '
                      'ORDER BY idr DESC', (job_id,)).fetchall()
    gate.send_telegram(config.redact('<b>EP001 full episode ready for your review (Gate 2)</b>\n' +
                                     '\n'.join(f'- {r["provider"]} / {r["stage"]}: Rp{r["idr"]:,.0f}' for r in by) +
                                     f'\n<b>Production spend: Rp{budget.committed(conn, job_id=job_id):,.0f}</b> of Rp{FULL_CAP_DEFAULT:,}\n'
                                     'Masters, SRT captions, thumbnails and manifest: D:/ContentStudio/EP001/final/. Publishing is disabled.'))
    if conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0] == 'VIDEO_QA':
        sm.transition(conn, job_id, 'VIDEO_APPROVAL_PENDING', reason='final episode sent to Telegram for review')
