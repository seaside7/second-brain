"""AI Content Studio - EP001 private upload test (revision 2 package only). Never publishes."""
from __future__ import annotations

import hashlib
from pathlib import Path

import artifacts
import budget
import config
import gate
import production as P
import youtube as Y

JOB = 6
LANG_KEY = {'en': 'yt_en', 'id': 'yt_id'}
QUOTA = {'videos.insert': 1600, 'captions.insert': 400, 'thumbnails.set': 50, 'reads': 20}


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 20), b''):
            h.update(c)
    return h.hexdigest()


def rev2_package(d: Path) -> dict:
    """Final files, proven to be the revision-2 renders (byte-identical to work/rev2_*), never final/v1."""
    pkg = {}
    for lang in ('en', 'id'):
        L = lang.upper()
        f = {'video': d / 'final' / f'EP001_{L}.mp4', 'srt': d / 'final' / f'EP001_{L}.srt',
             'thumb': d / 'final' / f'EP001_{L}_thumbnail.jpg'}
        for k, p in f.items():
            if not p.exists() or 'v1' in p.parts:
                raise P.StopRun(f'missing revision-2 file {p}')
        work = d / 'work' / f'rev2_{lang}' / f'EP001_{L}.mp4'
        if not work.exists() or _sha(work) != _sha(f['video']):
            raise P.StopRun(f'{f["video"].name} is not the revision-2 render; refusing to upload')
        pkg[lang] = f
    return pkg


def upload_ep001_private(conn, *, svc_factory=None, media_factory=None, notify=True, out=print) -> dict:
    if config.flag('PUBLISH_ENABLED'):
        out('note: PUBLISH_ENABLED is true, but this command only ever uploads private and never publishes')
    d = P.episode_dir('EP001')
    pkg = rev2_package(d)
    v2 = artifacts.load(artifacts.latest(conn, JOB, 'script'))
    if v2.get('revision', {}).get('id') != 'rev2':
        raise P.StopRun('approved script v2 not found')
    text, _ = P.fetch_doc('EP001') if svc_factory is None else (getattr(svc_factory, 'doc_text', ''), None)
    meta = Y.doc_metadata(text)
    results = {}
    for lang in ('en', 'id'):
        key = LANG_KEY[lang]
        svc = Y.service(key, client_factory=svc_factory)
        md = Y.build_metadata(v2, meta, lang)
        row = Y.upload(conn, job_id=JOB, episode='EP001', lang=lang, key=key, video=pkg[lang]['video'], md=md, svc=svc,
                       media_factory=media_factory, out=out)
        vid, ikey = row['video_id'], row['idempotency_key']
        Y.wait_processed(svc, vid, out=out)
        thumb = Y.set_thumbnail(conn, svc, ikey, vid, pkg[lang]['thumb'], media_factory=media_factory)
        caps = Y.add_captions(conn, svc, ikey, vid, pkg[lang]['srt'], lang, media_factory=media_factory)
        ver = Y.verify(conn, svc, ikey, vid, expected={'channel_id': row['channel_id'], 'title': md['title'],
                                                         'description': md['description']})
        ver.update(thumbnail=thumb, captions_added=caps)
        budget.record_usage(conn, provider='youtube-api', model='data-api-v3',
                            units={'quota_units': sum(QUOTA.values()), 'video_id': vid}, cost_usd=0.0, kind='actual',
                            job_id=JOB, stage='youtube_upload')
        results[lang] = ver
        out(f'  {lang.upper()} verified: private={ver["private_ok"]} channel={ver["channel_ok"]} '
            f'{ver["duration_s"]}s {ver["resolution"]} thumb={thumb.get("applied")}')
    artifacts.save(conn, JOB, 'youtube_private_upload', results)
    if notify:
        gate.send_telegram(config.redact(telegram_report(results)))
    return results


def telegram_report(results: dict) -> str:
    lines = ['<b>EP001 private upload test - verified (NOT published)</b>']
    for lang, r in results.items():
        th = r.get('thumbnail') or {}
        lines += ['', f'<b>{"EN - Ancient Unveiled" if lang == "en" else "ID - Tabir Peradaban"}</b>',
                  f'Private link: {r["link"]}', f'Studio: {r["studio"]}',
                  f'Channel OK: {r["channel_ok"]} | visibility: {r["privacy"]} | processing: {r["processing"]}',
                  f'{r["duration_s"]}s | {r["resolution"]} | title OK: {r["title_ok"]} | description OK: {r["description_ok"]}',
                  f'Category Education: {r["category_ok"]} | language: {r["language"]}/{r["audio_language"]}',
                  f'Captions: {", ".join(r["captions"]) or "none"}',
                  f'Thumbnail: {"applied" + (" (match " + str(th.get("similarity")) + ")" if th.get("similarity") is not None else "") if th.get("applied") else "NOT applied - " + str(th.get("reason"))[:150]}',
                  f'Made for kids: {r["made_for_kids"]} | synthetic-content flag: {r["synthetic_media"]} '
                  f'({r.get("synthetic_media_source", "write response")})']
    lines += ['', 'Both videos are private. Nothing is published or scheduled. Public publishing waits for your explicit approval.']
    return '\n'.join(lines)
