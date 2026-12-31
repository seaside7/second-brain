"""AI Content Studio - EP001 revision 2 (owner request 2026-12-31).

- Approved script v2: paragraphs 16-17 replaced by the owner's new closing passage; final question kept.
- Only the new passage is narrated (ElevenLabs, split at a sentence boundary so it fills beats 16 and 17);
  every other narration file, image, animation, music and SFX is reused.
- No blanket AI overlay; reconstruction label kept; CTA after the final question (~3 s).
- Thumbnails: three concepts proposed first (EDITORIAL_RULES 4); generated only after approval in Telegram.
- Incremental revision cost reported separately. Publishing stays disabled.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import artifacts
import budget
import config
import gate
import production as P
import production_full as F
import providers
import render
from schema import now

JOB = 6
NEW = {'en': ("The Quran does not describe the shape of Solomon's vehicle, and these discoveries have not been proven to be connected to him.",
              "But could there be chapters of ancient technological history that remain undiscovered, or were even deliberately concealed? The latter remains speculation."),
       'id': ("Al-Qur'an tidak menjelaskan bentuk kendaraan Nabi Sulaiman, dan penemuan-penemuan tadi belum terbukti berkaitan dengannya.",
              "Namun, mungkinkah masih ada sejarah teknologi masa lalu yang belum terungkap atau bahkan sengaja disembunyikan? Kemungkinan terakhir masih merupakan spekulasi.")}
CTA = {'en': 'Share your answer in the comments!', 'id': 'Tulis jawabanmu di komentar!'}
THUMB_TEXT = {'en': "SOLOMON'S FLYING MACHINE?", 'id': 'PESAWAT NABI SULAIMAN?'}
NEG = (' Photoreal cinematic key art, vertical 9:16, strong contrast, large clear focal subject in the lower two thirds, '
       'empty uncluttered sky in the top third for a headline. No text, no letters, no logos, no people, no faces, no holy figures.')
CONCEPTS = {
    'A': {'name': 'Sky convoy', 'prompt': 'A vast ornate golden flying carpet glides across a blazing orange sunset above an ancient Near Eastern '
          'stone city seen from below; high above, the thin white contrail of a modern jet aircraft cuts across a deep blue sky.' + NEG},
    'B': {'name': 'Split reality', 'prompt': 'Dramatic split composition: left half an ornate antique flying carpet with golden tassels floating over '
          'glowing desert dunes in warm amber light; right half a sleek modern aircraft wing and engine in cold steel-blue twilight; '
          'the halves meet at a bright glowing vertical seam in the centre.' + NEG},
    'C': {'name': 'Golden storm', 'prompt': 'Low-angle shot of a massive ornate carpet rising inside a swirling golden sandstorm vortex toward a dark '
          'teal sky where the faint silhouette of an aircraft appears through the clouds; high contrast gold and teal.' + NEG},
}


class Stop(P.StopRun):
    pass


def script_v2(conn) -> dict:
    """Owner-approved v2: replace paragraphs 16-17 with the new passage (one paragraph), keep the final question."""
    cur = artifacts.load(artifacts.latest(conn, JOB, 'script'))
    if cur.get('revision', {}).get('id') == 'rev2':
        return cur
    v2 = json.loads(json.dumps(cur))
    for lang in ('en', 'id'):
        old = cur['languages'][lang]['narration']
        if len(old) != 18:
            raise Stop(f'unexpected paragraph count {len(old)} for {lang}')
        v2['languages'][lang]['narration'] = old[:15] + [' '.join(NEW[lang])] + [old[17]]
        v2['languages'][lang]['word_count'] = sum(len(p.split()) for p in v2['languages'][lang]['narration'])
    v2['revision'] = {'id': 'rev2', 'approved_by': 'owner (chat, 2026-12-31)', 'at': now(),
                      'change': 'paragraphs 16-17 replaced by the owner-provided closing passage; final question unchanged',
                      'previous_narration_sha256': cur['narration_sha256'],
                      'google_doc_updated': False, 'note': 'Docs API disabled in the Google Cloud project; Doc still shows v1'}
    v2['narration_sha256'] = P.narration_hash(v2)
    artifacts.save(conn, JOB, 'script', v2)
    return v2


def segments(v1: dict, lang: str) -> list[str]:
    """18 narration segments aligned with the 18 beats: v1 1-15, the two new sentences, v1 final question."""
    old = v1['languages'][lang]['narration']
    return old[:15] + list(NEW[lang]) + [old[17]]


def existing_tts(conn, voice: str, text: str) -> Path:
    for r in conn.execute("SELECT path, params_json FROM asset WHERE kind='tts_preview' AND provider='elevenlabs' AND status='done' "
                          "ORDER BY id DESC").fetchall():
        p = json.loads(r['params_json'])
        if p.get('voice') == voice and p.get('text') == text and Path(r['path']).exists():
            return Path(r['path'])
    raise Stop(f'reusable narration not found for: {text[:60]}')


def narration(conn, v1: dict, d: Path) -> dict:
    os.environ['PILOT_BUDGET_IDR'] = str(conn.execute('SELECT budget_cap_idr FROM job WHERE id=?', (JOB,)).fetchone()[0])
    out = {}
    for lang in ('en', 'id'):
        key = F.VOICE_KEYS[lang]
        vid = P.voice_id(key)
        seg = segments(v1, lang)
        rev_dir = d / 'audio' / 'rev2'
        rev_dir.mkdir(parents=True, exist_ok=True)
        parts = []
        for i, text in enumerate(seg):
            if i in (15, 16):                              # the only new narration (paid)
                parts.append(P.tts_asset(conn, JOB, key, lang, 'elevenlabs', seg, i, rev_dir))
            else:
                parts.append(existing_tts(conn, vid, text))
        out[lang] = (seg, parts)
    return out


def render_both(conn, v1: dict, v2: dict, nar: dict, d: Path, out=print) -> dict:
    beats = artifacts.load(artifacts.latest(conn, JOB, 'estimate'))['beats']
    visuals = {}
    for b in beats:
        if b['type'] in ('image', 'animation'):
            hit = P.image_cached(conn, b['prompt']) if b['type'] == 'image' else None
            if not hit:
                row = conn.execute("SELECT path FROM asset WHERE status='done' AND path LIKE ?", (f'%beat{b["beat"]}_{b["type"]}%',)).fetchone()
                hit = Path(row['path']) if row else None
            if not hit or not Path(hit).exists():
                raise Stop(f'missing visual for beat {b["beat"]}; refusing to regenerate in a revision')
            visuals[b['beat']] = Path(hit)
    for b in beats:
        if b['type'] == 'reuse':
            visuals[b['beat']] = visuals[b['from']]
    extra = {'vitrine': d / 'assets' / 'beatvitrine_image.png'}
    photo = d / 'assets' / 'photos' / F.PHOTO
    music = d / 'assets' / 'music_bed_full.wav'
    sfx = {'whoosh': d / 'assets' / 'sfx_whoosh.wav', 'metal': d / 'assets' / 'sfx_metal.wav'}
    final = d / 'final'
    archive = final / 'v1'
    archive.mkdir(exist_ok=True)
    for f in final.glob('EP001_*'):
        if f.is_file() and not (archive / f.name).exists():
            shutil.copy2(f, archive / f.name)
    results = {}
    for lang in ('en', 'id'):
        seg, parts = nar[lang]
        results[lang] = F.render_language(d, lang, v2, beats, visuals, extra, photo, parts, music, sfx,
                                          segments=seg, cta=CTA[lang], work_name=f'rev2_{lang}')
        q = results[lang]['qa']
        out(f'  rendered {lang.upper()} v2: {q["duration_s"]}s, QA {"PASS" if q["passed"] else "CHECK " + str([k for k, v in q["checks"].items() if not v])}')
    return results


def thumbnail_estimate() -> list[dict]:
    usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_IMAGE_MODEL'), {'prompt': 'x', 'resolution': '2k', 'aspect_ratio': '9:16'}) or 0.01
    rate = config.get_float('USD_IDR_RATE')
    return [{'concept': k, 'name': c['name'], 'model': 'Higgsfield Muse Image 2.0 (text-to-image, 2k, 9:16)', 'usd': usd,
             'idr': round(usd * rate)} for k, c in CONCEPTS.items()]


def thumbnail_gate(conn) -> dict:
    items = thumbnail_estimate()
    content = {'kind': 'thumbnail_concepts', 'items': items, 'concepts': CONCEPTS, 'text': THUMB_TEXT}
    art = artifacts.save(conn, JOB, 'extra_estimate', content)
    ap = gate.open_gate(conn, JOB, gate.EXTRA_GATE, art)
    total = sum(i['idr'] for i in items)
    lines = ['<b>EP001 thumbnails - 3 concepts (approval before paid generation)</b>',
             f'Model: Higgsfield Muse Image 2.0, one 2k 9:16 image per concept. Headline added locally (crisp, exact):',
             f'EN "{THUMB_TEXT["en"]}" | ID "{THUMB_TEXT["id"]}"', '']
    lines += [f'{k}. {c["name"]}: {c["prompt"].split(" Photoreal")[0][:170]}' for k, c in CONCEPTS.items()]
    lines += ['', f'<b>Cost: Rp{total:,}</b> for all 3 (Rp{items[0]["idr"]:,} each). Approve to generate all three; you then pick one.']
    sent = gate.send_telegram(config.redact('\n'.join(lines)), gate.cost_keyboard(ap['nonce']))
    if not sent.get('sent'):
        raise Stop(f'could not send the thumbnail proposal: {sent.get("reason")}')
    return ap


def make_thumbnails(conn, d: Path, out=print) -> dict:
    files = {}
    for k, c in CONCEPTS.items():
        img = P.higgsfield_asset(conn, JOB, {'beat': f'thumb{k}', 'type': 'image', 'prompt': c['prompt']}, d / 'assets')
        try:
            import library
            iid = library.register(conn, img, source='higgsfield', episode='EP001', beat=f'thumbnail-{k}', prompt=c['prompt'],
                                   cost_idr=0, licence='AI-generated (Higgsfield Muse Image 2.0)')
            library.record_usage(conn, iid, episode='EP001', beat=f'thumbnail-{k}', job_id=JOB, kind='generated')
        except Exception as e:                                  # library is best-effort, never blocks delivery
            out(f'  (library registration skipped: {str(e)[:80]})')
        for lang in ('en', 'id'):
            o = d / 'final' / f'EP001_{lang.upper()}_thumbnail_{k}.jpg'
            render.thumbnail_pro(img, THUMB_TEXT[lang], o)
            files[(k, lang)] = o
    return files


def revision_costs(conn, since: str) -> list:
    return conn.execute('SELECT provider, stage, COUNT(*) n, ROUND(SUM(cost_idr),1) idr FROM usage_event WHERE job_id=? AND created_at>=? '
                        'GROUP BY provider, stage', (JOB, since)).fetchall()


def run(conn, *, wait_minutes: float = 30.0, out=print) -> dict:
    since = now()
    d = P.episode_dir('EP001')
    v1 = artifacts.load(artifacts.latest(conn, JOB, 'script'))
    if v1.get('revision', {}).get('id') == 'rev2':                  # rerun: rebuild v1 view from the previous version
        v1 = artifacts.load(conn.execute("SELECT * FROM artifact WHERE job_id=? AND kind='script' ORDER BY version ASC LIMIT 1",
                                         (JOB,)).fetchone())
    ap = thumbnail_gate(conn)
    out('  thumbnail concepts sent to Telegram for approval')
    v2 = script_v2(conn)
    nar = narration(conn, v1, d)
    out('  new closing narration generated (EN + ID); all other segments reused')
    results = render_both(conn, v1, v2, nar, d, out=out)
    gate.poll_callbacks(conn, minutes=wait_minutes,
                        until=lambda c: c.execute('SELECT status FROM approval WHERE id=?', (ap['id'],)).fetchone()[0] != 'pending')
    status = conn.execute('SELECT status FROM approval WHERE id=?', (ap['id'],)).fetchone()[0]
    thumbs = make_thumbnails(conn, d, out=out) if status == 'approved' else {}
    out(f'  thumbnails: {"3 concepts x 2 languages" if thumbs else "not generated (approval " + status + ")"}')
    return {'results': results, 'thumbs': thumbs, 'thumb_status': status, 'since': since, 'v2': v2}


def deliver(conn, res) -> None:
    chats = sorted(config.telegram_allowed('chat'))
    for lang in ('en', 'id'):
        r = res['results'][lang]
        q = r['qa']
        cap = (f'<b>EP001 {lang.upper()} - revision 2</b>\n{q["duration_s"]}s | {q["integrated_lufs"]} LUFS | opening margin '
               f'{q["opening"]["worst_margin_db"]} dB | CTA {"shown" if q["checks"].get("cta_shown") else "MISSING"} | '
               f'QA {"passed" if q["passed"] else "check"}\nNew closing passage, no blanket AI overlay, comment CTA. 720p review copy.')
        for chat in chats:
            providers.telegram_send_file(chat, r['review'], cap, 'sendVideo')
    for (k, lang), f in sorted(res['thumbs'].items()):
        for chat in chats:
            providers.telegram_send_file(chat, str(f), f'Thumbnail {k} ({CONCEPTS[k]["name"]}) - {lang.upper()}', 'sendPhoto')
    rows = revision_costs(conn, res['since'])
    total = sum(r['idr'] for r in rows)
    msg = ['<b>EP001 revision 2 ready for final approval</b>',
           'Incremental revision cost (separate from the original production):'] + \
          [f'- {r["provider"]} / {r["stage"]}: Rp{r["idr"]:,.0f} (x{r["n"]})' for r in rows] + \
          [f'<b>Revision total: Rp{total:,.0f}</b>',
           'Script v2 stored as approved (Google Doc not updated: Docs API disabled).',
           'YouTube upload will set the synthetic-content disclosure. Publishing is disabled.']
    if not res['thumbs']:
        msg.append(f'Thumbnails not generated yet (approval {res["thumb_status"]}).')
    else:
        msg.append('Reply with the thumbnail concept you prefer (A, B or C).')
    gate.send_telegram(config.redact('\n'.join(msg)))
