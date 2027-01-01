"""AI Content Studio - generic private upload for any episode (never publishes, never schedules).

Runs on the Windows PC (the publishing tokens stay here). Uploads the two approved finals as PRIVATE to their own
channels, sets the chosen thumbnail, adds the SRT captions, verifies the result, and reports. Idempotent: a
publication row keyed by episode, language and file hash stops any second upload of the same file.
"""
from __future__ import annotations

import json
from pathlib import Path

import artifacts
import budget
import config
import episode_engine as EE
import gate
import production as P
import youtube as Y

LANG_KEY = {'en': 'yt_en', 'id': 'yt_id'}
QUOTA = {'videos.insert': 1600, 'captions.insert': 400, 'thumbnails.set': 50, 'reads': 20}


def package(code: str, thumb_concept: str) -> dict:
    d = P.episode_dir(code)
    manifest = json.loads((d / 'final' / f'{code}_manifest.json').read_text(encoding='utf-8'))
    pkg = {}
    for lang, tag in (('en', 'EN'), ('id', 'ID')):
        if not manifest['languages'][lang]['qa_passed']:
            raise EE.EngineError(f'{code} {tag}: QA did not pass in the manifest; refusing to upload')
        f = {'video': d / 'final' / f'{code}_{tag}.mp4', 'srt': d / 'final' / f'{code}_{tag}.srt',
             'thumb': d / 'final' / f'{code}_{tag}_thumbnail_{thumb_concept}.jpg'}
        for k, p in f.items():
            if not p.exists():
                raise EE.EngineError(f'missing {k} file: {p.name}')
        pkg[lang] = f
    return pkg


def upload_private(conn, plan: dict, script: dict, *, thumb_concept: str | None = None, svc_factory=None,
                   media_factory=None, notify: bool = True, out=print) -> dict:
    code = plan['episode']
    concept = thumb_concept or next(k for k, v in plan['thumbnails']['concepts'].items() if v.get('recommended'))
    job = conn.execute("SELECT id FROM job WHERE episode_code=? AND format='episode' ORDER BY id DESC LIMIT 1", (code,)).fetchone()
    if not job:
        raise EE.EngineError('no episode job')
    job_id = job[0]
    st = conn.execute('SELECT state FROM job WHERE id=?', (job_id,)).fetchone()[0]
    if st not in ('APPROVED_FOR_PUBLICATION', 'UPLOADED_PRIVATE'):
        raise EE.EngineError(f'job #{job_id} is in {st}; Gate 2 approval must be recorded first')
    pkg = package(code, concept)
    doc_text, _ = P.fetch_doc(code)
    meta = Y.doc_metadata(doc_text)
    sources = [f'- {r}' for r in plan.get('references', [])] or None
    results = {}
    for lang in ('en', 'id'):
        key = LANG_KEY[lang]
        svc = svc_factory(key) if svc_factory else Y.service(key)
        md = Y.build_metadata(script, meta, lang, sources=[('Sources & credits:')] + sources if sources else None)
        row = Y.upload(conn, job_id=job_id, episode=code, lang=lang, key=key, video=pkg[lang]['video'], md=md, svc=svc,
                       media_factory=media_factory, out=out)
        vid, ikey = row['video_id'], row['idempotency_key']
        Y.wait_processed(svc, vid, out=out)
        thumb = Y.set_thumbnail(conn, svc, ikey, vid, pkg[lang]['thumb'], media_factory=media_factory)
        caps = Y.add_captions(conn, svc, ikey, vid, pkg[lang]['srt'], lang, media_factory=media_factory)
        ver = Y.verify(conn, svc, ikey, vid, expected={'channel_id': row['channel_id'], 'title': md['title'],
                                                         'description': md['description']})
        ver.update(thumbnail=thumb, captions_added=caps, thumbnail_concept=concept)
        budget.record_usage(conn, provider='youtube-api', model='data-api-v3',
                            units={'quota_units': sum(QUOTA.values()), 'video_id': vid}, cost_usd=0.0, kind='actual',
                            job_id=job_id, stage='youtube_upload')
        results[lang] = ver
        out(f'  {lang.upper()} verified: private={ver["private_ok"]} channel={ver["channel_ok"]} '
            f'thumb={thumb.get("applied")}')
    artifacts.save(conn, job_id, 'youtube_private_upload', results)
    if notify:
        gate.send_telegram(config.redact(report(code, results)))
    return results


def report(code: str, results: dict) -> str:
    lines = [f'<b>{code} private upload - verified (NOT published)</b>']
    for lang, r in results.items():
        th = r.get('thumbnail') or {}
        lines += ['', f'<b>{"EN - Ancient Unveiled" if lang == "en" else "ID - Tabir Peradaban"}</b>',
                  f'Private link: {r["link"]}', f'Studio: {r["studio"]}',
                  f'Channel OK: {r["channel_ok"]} | visibility: {r["privacy"]} | processing: {r["processing"]}',
                  f'{r["duration_s"]}s | {r["resolution"]} | title OK: {r["title_ok"]} | description OK: {r["description_ok"]}',
                  f'Captions: {", ".join(r["captions"]) or "none"}',
                  f'Thumbnail ({r.get("thumbnail_concept")}): {"applied" if th.get("applied") else "NOT applied - " + str(th.get("reason"))[:150]}',
                  f'Made for kids: {r["made_for_kids"]} | synthetic-content flag: {r["synthetic_media"]}']
    lines += ['', 'Both videos are private. Nothing is published or scheduled. Public publishing waits for your explicit approval.']
    return '\n'.join(lines)
