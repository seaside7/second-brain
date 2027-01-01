"""AI Content Studio - YouTube OAuth + private upload (no publishing).

- One OAuth token per channel: .agent/workspaces/personal/token_youtube_<key>.json (gitignored by token_*.json).
  The token is saved only after channels.list(mine=true) proves it belongs to the expected channel.
- Before every write the authenticated channel id is re-checked against the stored one (no cross-channel uploads).
- Uploads are ALWAYS private, never scheduled: privacyStatus=private, selfDeclaredMadeForKids=false,
  containsSyntheticMedia=true, no publishAt. There is no code path that sets public/unlisted.
- Idempotent: a `publication` row keyed by (episode, language, file sha256) holds the video id; a retry reuses it,
  and an interrupted upload is reconciled against the channel's uploads before any re-upload.
- Credentials never leave the token files (redacted in errors, never sent to Telegram or the dashboard).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import config
import render
from schema import now

# Upload + write scopes (Phase 1), read-only analytics scopes (Phase F1). Monetary scope is deferred to F2.
SCOPES = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.force-ssl',
          'https://www.googleapis.com/auth/youtube.readonly', 'https://www.googleapis.com/auth/yt-analytics.readonly']
EXPECTED = {   # key -> how to recognise the right channel during authorization
    'yt_en': {'title': 'Ancient Unveiled', 'handle': '@ancientunveiledtv', 'id': 'UC8wzJAKa9v3BS_ztbjU6s4A', 'lang': 'en'},
    'yt_id': {'title': 'Tabir Peradaban', 'handle': None, 'id': None, 'lang': 'id'},
}
EDUCATION = '27'


class YouTubeError(Exception):
    pass


class AuthError(YouTubeError):
    def __init__(self, msg: str, *, revoked: bool = False):
        super().__init__(msg)
        self.revoked = revoked   # Google rejected the refresh token (invalid_grant): revoked or expired


def token_path(key: str) -> Path:
    return config.REPO / '.agent' / 'workspaces' / 'personal' / f'token_youtube_{key}.json'


# ── authorization (one-time, interactive in the owner's browser) ─────────
def authorize(conn, key: str, *, out=print) -> dict:
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    exp = EXPECTED[key]
    flow = InstalledAppFlow.from_client_secrets_file(str(config.youtube_client_secret()), SCOPES)
    out(f'Opening the browser for {exp["title"]}: sign in with the channel owner Google account, then pick the '
        f'"{exp["title"]}" channel when Google asks which account/channel to use.')
    creds = flow.run_local_server(port=0, open_browser=True, prompt='consent select_account', access_type='offline',
                                  authorization_prompt_message='If the browser did not open, visit: {url}',
                                  success_message='Authorized. You can close this tab and return to Claude Code.')
    raw_token = getattr(flow.oauth2session, 'token', {}) or {}
    svc = build('youtube', 'v3', credentials=creds, cache_discovery=False)
    items = svc.channels().list(part='id,snippet', mine=True).execute().get('items', [])
    if not items:
        raise AuthError('The authorized account has no YouTube channel; nothing saved.')
    ch = items[0]
    title, cid = ch['snippet']['title'], ch['id']
    handle = (ch['snippet'].get('customUrl') or '').lower()
    ok = (exp['id'] and cid == exp['id']) or (not exp['id'] and title.strip().lower() == exp['title'].lower())
    if exp['handle'] and handle and handle != exp['handle']:
        ok = False
    if not ok:
        raise AuthError(f'Wrong channel authorized: got "{title}" ({cid}), expected "{exp["title"]}". Token NOT saved; '
                        'run again and pick the right channel.')
    if not creds.refresh_token:
        raise AuthError('Google returned no refresh token; run again (consent screen must be shown).')
    p = token_path(key)
    p.write_text(creds.to_json(), encoding='utf-8')
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    conn.execute('UPDATE channel SET external_id=?, token_ref=?, handle=COALESCE(handle, ?) WHERE key=?',
                 (cid, p.name, ch['snippet'].get('customUrl'), key))
    rt_exp = raw_token.get('refresh_token_expires_in')
    return {'channel_id': cid, 'title': title, 'handle': ch['snippet'].get('customUrl'), 'token_file': p.name,
            'refresh_token_expires_in_s': rt_exp, 'testing_mode_likely': bool(rt_exp)}


# ── authenticated client with refresh + revocation handling ─────────────
def credentials(key: str):
    """Refreshed credentials for a channel token (raises AuthError; never returns an invalid token)."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    p = token_path(key)
    if not p.exists():
        raise AuthError(f'No OAuth token for {key}; run "studio.py youtube auth {key}" once.')
    creds = Credentials.from_authorized_user_file(str(p), SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            msg = config.redact(str(e))[:120]
            raise AuthError(f'Token for {key} expired or was revoked ({msg}); '
                            f're-run "studio.py youtube auth {key}".', revoked='invalid_grant' in str(e))
        p.write_text(creds.to_json(), encoding='utf-8')
    return creds


def service(key: str, *, client_factory=None):
    if client_factory:
        return client_factory(key)
    from googleapiclient.discovery import build
    return build('youtube', 'v3', credentials=credentials(key), cache_discovery=False)


# ── analytics credentials: separate client, separate tokens, read-only scopes (publishing is untouched) ──
ANALYTICS_SCOPES = ['https://www.googleapis.com/auth/youtube.readonly',
                    'https://www.googleapis.com/auth/yt-analytics.readonly']


def analytics_client_secret() -> Path:
    return Path(config.get('ANALYTICS_CLIENT_SECRET_FILE') or
                config.REPO / '.agent' / 'workspaces' / 'personal' / 'analytic_youtube_client_secret.json')


def analytics_token_path(key: str) -> Path:
    return config.REPO / '.agent' / 'workspaces' / 'personal' / f'token_analytics_{key}.json'


def authorize_analytics(conn, key: str, *, out=print) -> dict:
    """Read-only analytics authorization for one channel. Saves token_analytics_<key>.json only after the
    authorized channel is proven to be the expected one. The publishing token is never read or written here."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    exp = EXPECTED[key]
    flow = InstalledAppFlow.from_client_secrets_file(str(analytics_client_secret()), ANALYTICS_SCOPES)
    out(f'Opening the browser for {exp["title"]} (analytics, read-only): sign in with the channel owner Google account '
        f'and pick "{exp["title"]}".')
    creds = flow.run_local_server(port=0, open_browser=True, prompt='consent select_account', access_type='offline',
                                  authorization_prompt_message='If the browser did not open, visit: {url}',
                                  success_message='Authorized. You can close this tab and return to Claude Code.')
    svc = build('youtube', 'v3', credentials=creds, cache_discovery=False)
    items = svc.channels().list(part='id,snippet', mine=True).execute().get('items', [])
    if not items:
        raise AuthError('The authorized account has no YouTube channel; nothing saved.')
    ch = items[0]
    title, cid = ch['snippet']['title'], ch['id']
    if exp['id'] and cid != exp['id']:
        raise AuthError(f'Wrong channel authorized: got "{title}" ({cid}), expected "{exp["title"]}". Token NOT saved.')
    if not creds.refresh_token:
        raise AuthError('Google returned no refresh token; run again (consent screen must be shown).')
    import secure_store
    p = analytics_token_path(key)
    stored = secure_store.write_secret(p, creds.to_json())
    return {'channel_id': cid, 'title': title, 'token_file': stored.name, 'scopes': list(creds.scopes or [])}


def analytics_credentials(key: str):
    """Refreshed read-only analytics credentials for a channel (encrypted at rest). Raises AuthError
    (revoked=True on invalid_grant)."""
    import json
    import secure_store
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    p = analytics_token_path(key)
    if not secure_store.exists(p):
        raise AuthError(f'No analytics token for {key}; run "studio.py analytics auth {key}" once.')
    creds = Credentials.from_authorized_user_info(json.loads(secure_store.read_secret(p)), ANALYTICS_SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise AuthError(f'Analytics token for {key} expired or was revoked ({config.redact(str(e))[:120]}); '
                            f're-run "studio.py analytics auth {key}".', revoked='invalid_grant' in str(e))
        secure_store.write_secret(p, creds.to_json())
    return creds


def assert_channel(conn, svc, key: str) -> str:
    """Refuse any write unless the token's channel is exactly the stored channel id for `key`."""
    stored = conn.execute('SELECT external_id FROM channel WHERE key=?', (key,)).fetchone()
    stored = stored[0] if stored else None
    if not stored:
        raise AuthError(f'Channel {key} has no verified id yet; authorize first.')
    items = svc.channels().list(part='id', mine=True).execute().get('items', [])
    actual = items[0]['id'] if items else None
    if actual != stored:
        raise AuthError(f'Cross-channel guard: token for {key} is channel {actual}, expected {stored}. Upload refused.')
    return actual


# ── metadata ─────────────────────────────────────────────────────────────
SOURCES = {
    'en': ['Sources & credits:',
           '- Quran, Surah Saba 34:10-12; Surah Al-Anbiya 21:81',
           '- Tafsir Ibn Kathir on Al-Anbiya 21:81 (later exegesis, not Quranic text)',
           '- Bible: 1 Chronicles 22:3; 1 Kings 7:13-47; Matthew 12:42; Luke 11:31',
           '- Zierow & Lesemann (2023), Aerodynamic Investigation on the Artefact Bird of Saqqara, doi:10.2478/ama-2023-0046',
           '- Flying-Fish Pendant, Tolima (?), Colombia - The Metropolitan Museum of Art (photo: CC0)',
           '- Wedge of Aiud: televised hypothesis (HISTORY, Ancient Aliens S12E2); age unverified',
           'Visuals are AI-generated illustrations except the credited museum photo. Narration: AI voice. Music: original.'],
    'id': ['Sumber & kredit:',
           "- Al-Qur'an, QS Saba' 34:10-12; QS Al-Anbiya 21:81",
           '- Tafsir Ibnu Katsir atas QS Al-Anbiya 21:81 (tafsir, bukan teks Al-Qur\'an)',
           '- Alkitab: 1 Tawarikh 22:3; 1 Raja-raja 7:13-47; Matius 12:42; Lukas 11:31',
           '- Zierow & Lesemann (2023), Aerodynamic Investigation on the Artefact Bird of Saqqara, doi:10.2478/ama-2023-0046',
           '- Liontin Ikan Terbang, Tolima (?), Kolombia - The Metropolitan Museum of Art (foto: CC0)',
           '- Baji Aiud: hipotesis acara TV (HISTORY, Ancient Aliens S12E2); usia belum terbukti',
           'Visual merupakan ilustrasi AI kecuali foto museum yang dikreditkan. Narasi: suara AI. Musik: orisinal.'],
}


def doc_metadata(text: str) -> dict:
    """Parse the Doc's 'YouTube metadata' section (verbatim, approved)."""
    i = text.find('YouTube metadata')
    if i < 0:
        raise YouTubeError('No "YouTube metadata" section in the episode Doc')
    sec, lang, out = text[i:].splitlines()[1:], None, {}
    for line in sec:
        s = line.strip()
        if s in ('English', 'Indonesian'):
            lang = 'en' if s == 'English' else 'id'
            out[lang] = {}
            continue
        if lang and ':' in s:
            k, v = s.split(':', 1)
            k = k.strip().lower()
            if k in ('description', 'hashtags', 'keywords'):
                out[lang][k] = v.strip()
        if lang == 'id' and {'description', 'hashtags', 'keywords'} <= set(out.get('id', {})):
            break
    return out


def build_metadata(script: dict, meta: dict, lang: str, *, sources: list[str] | None = None) -> dict:
    """sources: the episode's own references block (defaults to EP001's for backwards compatibility)."""
    m = meta[lang]
    block = sources if sources is not None else SOURCES[lang]
    desc = '\n\n'.join([m['description'], '\n'.join(block), m['hashtags']])
    tags = [t.strip() for t in m['keywords'].split(',') if t.strip()]
    return {'title': script['languages'][lang]['title'][:100], 'description': desc[:4900], 'tags': tags,
            'categoryId': EDUCATION, 'defaultLanguage': lang, 'defaultAudioLanguage': lang}


def upload_body(md: dict) -> dict:
    """The only upload body this module ever sends: private, not for kids, AI disclosure on, never scheduled."""
    return {'snippet': {k: md[k] for k in ('title', 'description', 'tags', 'categoryId', 'defaultLanguage', 'defaultAudioLanguage')},
            'status': {'privacyStatus': 'private', 'selfDeclaredMadeForKids': False, 'containsSyntheticMedia': True,
                       'embeddable': True, 'license': 'youtube'}}


# ── idempotent upload ────────────────────────────────────────────────────
def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _pub(conn, key):
    return conn.execute('SELECT * FROM publication WHERE idempotency_key=?', (key,)).fetchone()


def _set(conn, key, **kv):
    kv['updated_at'] = now()
    conn.execute(f'UPDATE publication SET {", ".join(k + "=?" for k in kv)} WHERE idempotency_key=?', (*kv.values(), key))


def reconcile(svc, title: str, since: str) -> str | None:
    """Find a video with this title uploaded after `since` (interrupted upload whose response was lost)."""
    ch = svc.channels().list(part='contentDetails', mine=True).execute()['items'][0]
    uploads = ch['contentDetails']['relatedPlaylists']['uploads']
    res = svc.playlistItems().list(part='snippet,contentDetails', playlistId=uploads, maxResults=25).execute()
    for it in res.get('items', []):
        sn = it['snippet']
        if sn.get('title') == title and sn.get('publishedAt', '') >= since[:19]:
            return it['contentDetails']['videoId']
    return None


def upload(conn, *, job_id: int, episode: str, lang: str, key: str, video: Path, md: dict, svc=None,
           media_factory=None, out=print) -> dict:
    sha = _sha(video)
    ikey = f'{episode}:{lang}:{sha[:24]}'
    row = _pub(conn, ikey)
    if row and row['video_id']:
        out(f'  {lang.upper()}: already uploaded as {row["video_id"]} (idempotent; no re-upload)')
        return dict(row)
    svc = svc or service(key)
    channel_id = assert_channel(conn, svc, key)
    if not row:
        conn.execute('INSERT INTO publication(job_id, episode, language, channel_key, channel_id, file_path, file_sha256, '
                     'idempotency_key, state, privacy, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                     (job_id, episode, lang, key, channel_id, str(video), sha, ikey, 'uploading', 'private', now(), now()))
    else:
        found = reconcile(svc, md['title'], row['created_at'])
        if found:
            _set(conn, ikey, video_id=found, state='uploaded')
            out(f'  {lang.upper()}: reconciled interrupted upload -> {found}')
            return dict(_pub(conn, ikey))
    body = upload_body(md)
    if media_factory:
        media = media_factory(video)
    else:
        from googleapiclient.http import MediaFileUpload
        media = MediaFileUpload(str(video), mimetype='video/mp4', chunksize=8 * 1024 * 1024, resumable=True)
    req = svc.videos().insert(part='snippet,status', body=body, media_body=media, notifySubscribers=False)
    resp, tries = None, 0
    while resp is None:
        try:
            status, resp = req.next_chunk()
            if status:
                out(f'  {lang.upper()}: uploading {int(status.progress() * 100)}%')
        except Exception as e:                    # transient 5xx / network: bounded retry; 4xx never retried
            tries += 1
            code = getattr(getattr(e, 'resp', None), 'status', None)
            if tries > 5 or (code is not None and int(code) < 500):
                _set(conn, ikey, state='failed', response_json=json.dumps({'error': config.redact(str(e))[:500]}))
                raise YouTubeError(config.redact(f'upload failed: {e}'))
            time.sleep(min(60, 2 ** tries))
    vid = resp['id']
    _set(conn, ikey, video_id=vid, state='uploaded', privacy=resp.get('status', {}).get('privacyStatus'),
         response_json=json.dumps({'id': vid, 'status': resp.get('status'), 'snippet_title': resp.get('snippet', {}).get('title')}))
    out(f'  {lang.upper()}: uploaded -> {vid} (privacy {resp.get("status", {}).get("privacyStatus")})')
    return dict(_pub(conn, ikey))


# ── post-processing: wait, thumbnail, captions ───────────────────────────
def wait_processed(svc, video_id: str, *, timeout_s: int = 1800, out=print) -> dict:
    t0 = time.time()
    while True:
        it = svc.videos().list(part='status,processingDetails', id=video_id).execute().get('items', [])
        if not it:
            raise YouTubeError(f'video {video_id} not found')
        st = it[0].get('status', {}).get('uploadStatus')
        pd = it[0].get('processingDetails', {}).get('processingStatus')
        if st == 'processed' or pd == 'succeeded':
            return it[0]
        if st in ('failed', 'rejected', 'deleted') or pd in ('failed', 'terminated'):
            raise YouTubeError(f'processing {st}/{pd}: {it[0].get("status", {}).get("failureReason") or it[0].get("status", {}).get("rejectionReason")}')
        if time.time() - t0 > timeout_s:
            raise YouTubeError(f'processing not finished after {timeout_s}s ({st}/{pd})')
        out(f'  waiting for processing ({st}/{pd})...')
        time.sleep(20)


def _ahash(path_or_bytes) -> list[int]:
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / 'in.jpg'
        if isinstance(path_or_bytes, (bytes, bytearray)):
            src.write_bytes(path_or_bytes)
        else:
            src = Path(path_or_bytes)
        raw = subprocess.run([render.ffmpeg_bin(), '-hide_banner', '-loglevel', 'error', '-i', str(src), '-vf',
                              'scale=16:16,format=gray', '-f', 'rawvideo', '-'], capture_output=True, check=True).stdout
    avg = sum(raw) / len(raw)
    return [1 if b > avg else 0 for b in raw]


def thumbnail_similarity(a, b) -> float:
    ha, hb = _ahash(a), _ahash(b)
    return 1 - sum(x != y for x, y in zip(ha, hb)) / len(ha)


def set_thumbnail(conn, svc, ikey: str, video_id: str, thumb: Path, *, media_factory=None) -> dict:
    """Custom thumbnail after processing. Unsupported/denied -> reported, never worked around."""
    import urllib.request
    try:
        if media_factory:
            media = media_factory(thumb)
        else:
            from googleapiclient.http import MediaFileUpload
            media = MediaFileUpload(str(thumb), mimetype='image/jpeg')
        resp = svc.thumbnails().set(videoId=video_id, media_body=media).execute()
    except Exception as e:
        msg = config.redact(str(e))[:300]
        _set(conn, ikey, thumbnail_state=f'not applied: {msg}')
        return {'applied': False, 'reason': msg}
    url = (resp.get('items') or [{}])[0].get('high', {}).get('url') or (resp.get('items') or [{}])[0].get('default', {}).get('url')
    sim = None
    if url:
        try:
            sim = round(thumbnail_similarity(urllib.request.urlopen(url, timeout=30).read(), thumb), 3)
        except Exception:
            sim = None
    state = 'applied' + (f' (match {sim})' if sim is not None else '')
    _set(conn, ikey, thumbnail_state=state)
    return {'applied': True, 'url': url, 'similarity': sim}


def add_captions(conn, svc, ikey: str, video_id: str, srt: Path, lang: str, *, media_factory=None) -> dict:
    existing = svc.captions().list(part='snippet', videoId=video_id).execute().get('items', [])
    if any(c['snippet'].get('language') == lang and c['snippet'].get('trackKind') == 'standard' for c in existing):
        _set(conn, ikey, captions_state='present')
        return {'added': False, 'reason': 'already present'}
    if media_factory:
        media = media_factory(srt)
    else:
        from googleapiclient.http import MediaFileUpload
        media = MediaFileUpload(str(srt), mimetype='application/octet-stream')
    name = {'en': 'English', 'id': 'Bahasa Indonesia'}[lang]
    resp = svc.captions().insert(part='snippet', body={'snippet': {'videoId': video_id, 'language': lang, 'name': name,
                                                                     'isDraft': False}}, media_body=media).execute()
    _set(conn, ikey, captions_state=f'added ({resp.get("id")})')
    return {'added': True, 'id': resp.get('id')}


def verify(conn, svc, ikey: str, video_id: str, *, expected: dict) -> dict:
    it = svc.videos().list(part='snippet,status,contentDetails,processingDetails,fileDetails', id=video_id).execute()['items'][0]
    sn, st, cd = it['snippet'], it['status'], it['contentDetails']
    fd = it.get('fileDetails') or {}
    vs = (fd.get('videoStreams') or [{}])[0]
    caps = svc.captions().list(part='snippet', videoId=video_id).execute().get('items', [])
    m = re.match(r'PT(?:(\d+)M)?(?:(\d+)S)?', cd.get('duration', ''))
    secs = (int(m.group(1) or 0) * 60 + int(m.group(2) or 0)) if m else None
    res = {
        'video_id': video_id, 'link': f'https://youtu.be/{video_id}', 'studio': f'https://studio.youtube.com/video/{video_id}/edit',
        'channel_id': sn.get('channelId'), 'channel_ok': sn.get('channelId') == expected['channel_id'],
        'privacy': st.get('privacyStatus'), 'private_ok': st.get('privacyStatus') == 'private' and not st.get('publishAt'),
        'made_for_kids': st.get('selfDeclaredMadeForKids', st.get('madeForKids')),
        'synthetic_media': st.get('containsSyntheticMedia') if 'containsSyntheticMedia' in st else
                           (json.loads((_pub(conn, ikey) or {})['response_json'] or '{}').get('status') or {}).get('containsSyntheticMedia'),
        'synthetic_media_source': 'videos.list' if 'containsSyntheticMedia' in st else 'videos.insert write response',
        'upload_status': st.get('uploadStatus'), 'processing': it.get('processingDetails', {}).get('processingStatus'),
        'duration_s': secs, 'resolution': f'{vs.get("widthPixels")}x{vs.get("heightPixels")}' if vs else None,
        'title_ok': sn.get('title') == expected['title'], 'description_ok': sn.get('description') == expected['description'],
        'category_ok': sn.get('categoryId') == EDUCATION, 'language': sn.get('defaultLanguage'),
        'audio_language': sn.get('defaultAudioLanguage'), 'tags_count': len(sn.get('tags') or []),
        'captions': [f'{c["snippet"]["language"]} ({c["snippet"].get("trackKind")})' for c in caps],
        'thumbnail_state': (_pub(conn, ikey) or {})['thumbnail_state'],
    }
    _set(conn, ikey, state='verified' if res['channel_ok'] and res['private_ok'] else 'verify_failed',
         verification_json=json.dumps(res))
    return res
