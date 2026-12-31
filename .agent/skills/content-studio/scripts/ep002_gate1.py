"""AI Content Studio - EP002 Gate 1 preparation (storyboard, reuse report, estimate, Telegram approval request).

Stops before any billable generation. Default is a dry run: it imports and locks the approved Doc version,
creates the job, builds the storyboard and the itemised estimate, and prints them. Add --send to save the
estimate artifact, open Gate 1 and send it to the owner's private Telegram chat. Nothing is generated and
nothing is published. Re-running with the same approved text reuses the same job.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import artifacts
import config
import episode_import as E
import gate
import library
import production as P
import production_full as F
import providers
import schema
import ep002_plan as plan
import state_machine as sm

CODE = 'EP002'
CAP_IDR = F.FULL_CAP_DEFAULT


def load_script() -> dict:
    text, meta = P.fetch_doc(CODE)
    script = E.parse_text(text)
    if (script.get('editorial_status') or '').upper() != config.get('APPROVED_STATUS').upper():
        raise SystemExit(f'{CODE} is "{script.get("editorial_status")}", not {config.get("APPROVED_STATUS")}: stopped')
    if set(script['languages']) != {'en', 'id'}:
        raise SystemExit('Doc must contain English and Indonesian narration')
    problems = plan.check_coverage(script)
    if problems:
        raise SystemExit('Storyboard does not match the narration: ' + '; '.join(problems))
    script.update(source='google_doc', doc_id=meta['id'], doc_modified=meta.get('modifiedTime'),
                  doc_revision=meta.get('headRevisionId'), narration_sha256=P.narration_hash(script))
    return script


def reuse_report(conn, beats) -> list[dict]:
    rows = []
    for b in beats:
        if b['type'] != 'image':
            continue
        row, decision = library.choose(conn, b['prompt'], episode=CODE, beat=b['beat'], record=False)
        rows.append({'beat': b['beat'], 'scene': b['scene'][:80], 'reuse': bool(row),
                     'asset': row['path'] if row else None,
                     'score': decision['chosen']['total'] if row else None})
    return rows


def estimate(conn, script, beats, reuse) -> list[dict]:
    rate = config.get_float('USD_IDR_RATE')
    img_usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_IMAGE_MODEL'), {'prompt': 'x', 'resolution': '2k', 'aspect_ratio': '9:16'}) or 0.01
    vid_usd = providers.higgsfield_estimate(config.get('HIGGSFIELD_VIDEO_MODEL'), {'prompt': 'x', 'duration': 5, 'resolution': '720p', 'aspect_ratio': '9:16'}) or 0.4
    credits = sum(len(p) for lang in ('en', 'id') for p in script['languages'][lang]['narration'])
    new_img = sum(1 for r in reuse if not r['reuse'])
    reused = sum(1 for r in reuse if r['reuse'])
    new_vid = sum(1 for b in beats if b['type'] == 'animation')
    items = [
        {'item': f'ElevenLabs narration, all paragraphs EN + ID ({credits} credits; Sawyer EN, Ahmad ID)',
         'usd': credits * config.get_float('ELEVENLABS_USD_PER_1K_CREDITS') / 1000},
        {'item': f'Higgsfield new images x{new_img} (library reuse at >= 80: {reused})', 'usd': new_img * img_usd},
        {'item': f'Higgsfield animations x{new_vid} (5 s, 720p 9:16: wind/water and ship wake only)', 'usd': new_vid * vid_usd},
        {'item': 'Thumbnail concepts A and B (generated only after you choose; 2 images)', 'usd': 2 * img_usd, 'reserve_only': True},
        {'item': 'Retake allowance (2 images + 1 animation, only if a visual is rejected)', 'usd': 2 * img_usd + vid_usd, 'reserve_only': True},
        {'item': 'Local on PC: render, subtitles, SRT, labels, QA, thumbnails', 'usd': 0.0},
    ]
    for it in items:
        it['idr'] = round(it['usd'] * rate)
    return items


def gate_card(job_id, items, beats, reuse) -> str:
    total = sum(i['idr'] for i in items)
    lines = [f'<b>Gate 1 - EP002 full episode</b> | job #{job_id}',
             'Narrators: ElevenLabs Sawyer (EN), Ahmad (ID). Exact approved text, about 2:40 per language.', '']
    lines += [f'- {i["item"]}: Rp{i["idr"]:,}' for i in items]
    lines += ['', f'<b>Total incl. reserves: Rp{total:,}</b> | cap Rp{CAP_IDR:,}']
    lines += ['', '<b>Storyboard</b> (paragraph ranges, visual, paid motion only where the Doc allows):']
    for b in beats:
        mark = 'PAID MOTION' if b['type'] == 'animation' else 'still + camera move'
        lines.append(f'{b["beat"]}. p{b["paras"][0] + 1}{"-" + str(b["paras"][-1] + 1) if len(b["paras"]) > 1 else ""} '
                     f'{mark}: {b["scene"][:90]}')
    lines += ['', '<b>Reuse from the library (relevance at least 80):</b>']
    lines += [f'- beat {r["beat"]}: ' + (f'reuse, score {r["score"]}' if r['reuse'] else 'generate new') for r in reuse]
    lines += ['', '<b>Thumbnail concepts</b> (text is the owner\'s; choose one):']
    for k, t in plan.THUMBNAILS.items():
        lines.append(f'{k}{" (recommended)" if t["recommended"] else ""}: EN "{t["text"]["en"]}" | ID "{t["text"]["id"]}" - {t["visual"]}')
    lines += ['', 'Evidence: the Khufu boat is not presented as the boat of Moses; the wind model is a simulation, not proof.',
              'Publishing and scheduling are disabled. Approve to generate and render both languages; finished videos come to this chat.']
    return config.redact('\n'.join(lines))


def main(argv=None) -> int:
    config.load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument('--send', action='store_true', help='open Gate 1 and send it to Telegram')
    a = ap.parse_args(argv)
    conn = schema.open_db()
    script = load_script()
    job_id = F.full_job(conn, CODE, script)
    beats = [dict(b) for b in plan.BEATS]
    artifacts.save(conn, job_id, 'storyboard', {'beats': beats, 'thumbnails': plan.THUMBNAILS,
                                                 'evidence_boundary': plan.EVIDENCE_BOUNDARY, 'references': plan.REFERENCES})
    reuse = reuse_report(conn, beats)
    items = estimate(conn, script, beats, reuse)
    total = sum(i['idr'] for i in items)
    print(json.dumps({'job_id': job_id, 'estimate_items': items, 'total_idr': total, 'cap_idr': CAP_IDR,
                      'within_cap': total <= CAP_IDR, 'reuse': reuse, 'words': plan.word_check(script)},
                     indent=1, ensure_ascii=False))
    if not a.send:
        print('dry run: nothing sent, nothing generated')
        return 0
    if total > CAP_IDR:
        print('STOPPED: estimate is above the approved cap; not sent. Owner decision needed.')
        return 2
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st == 'IMPORTED':
        sm.transition(conn, job_id, 'STORYBOARDED', reason='owner-approved EP002 plan')
    content = {'items': items, 'total_idr': total, 'beats': beats}
    art = artifacts.save(conn, job_id, 'estimate', content)
    ap_row = gate.open_gate(conn, job_id, gate.COST_GATE, art)
    sm.transition(conn, job_id, 'COST_APPROVAL_PENDING', reason='EP002 estimate sent for Gate 1')
    sent = gate.send_telegram(gate_card(job_id, items, beats, reuse), gate.cost_keyboard(ap_row['nonce']))
    print('Gate 1 sent' if sent.get('sent') else f'Gate 1 NOT sent: {sent.get("reason")}')
    return 0 if sent.get('sent') else 1


if __name__ == '__main__':
    sys.exit(main())
