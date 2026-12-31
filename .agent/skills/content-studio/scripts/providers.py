"""AI Content Studio - media provider adapters (plain urllib, no new dependencies).

Every adapter returns bytes or a dict and never logs credentials. Cost is
computed by the caller (production.py) from usage units, then reserved/settled
through budget.py.

- Google Cloud TTS: REST text:synthesize with the service account (Chirp 3 HD).
- ElevenLabs TTS: /v1/text-to-speech/{voice_id} (multilingual v2, 1 credit/char).
- Higgsfield: submit -> poll status_url -> download (docs.higgsfield.ai, 2026-12-30).
  Auth header "Authorization: Key <id>:<secret>"; Idempotency-Key on submit so a
  retry of the same request returns the original request_id with no new charge.
- Telegram: sendVideo / sendAudio / sendMessage (multipart for files).
"""
from __future__ import annotations

import base64
import json
import os
import random
import time
import urllib.error
import urllib.request
import uuid

import config

UA = 'content-studio/0.2'


class ProviderError(Exception):
    pass


def _req(url, *, data=None, headers=None, method=None, timeout=120):
    req = urllib.request.Request(url, data=data, headers={'User-Agent': UA, **(headers or {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        body = ''
        try:
            body = e.read().decode('utf-8', 'replace')[:400]
        except Exception:
            pass
        raise ProviderError(config.redact(f'HTTP {e.code} {url.split("?")[0]}: {body}'))
    except Exception as e:
        raise ProviderError(config.redact(f'{url.split("?")[0]}: {e}'))


# ── Google Cloud TTS ─────────────────────────────────────────────────────
_GTOKEN = {'tok': None, 'exp': 0}


def _google_token() -> str:
    if _GTOKEN['tok'] and time.time() < _GTOKEN['exp'] - 60:
        return _GTOKEN['tok']
    from google.oauth2 import service_account
    from google.auth.transport.requests import Request
    path = config.get('GOOGLE_APPLICATION_CREDENTIALS')
    if not path or not os.path.exists(path):
        raise ProviderError('GOOGLE_APPLICATION_CREDENTIALS not found')
    c = service_account.Credentials.from_service_account_file(path, scopes=['https://www.googleapis.com/auth/cloud-platform'])
    c.refresh(Request())
    _GTOKEN.update(tok=c.token, exp=c.expiry.timestamp() if c.expiry else time.time() + 3000)
    return c.token


def google_tts(text: str, voice: str) -> bytes:
    """Returns WAV (LINEAR16, 24 kHz) bytes for the exact text."""
    lang = '-'.join(voice.split('-')[:2])
    body = {'input': {'text': text}, 'voice': {'languageCode': lang, 'name': voice},
            'audioConfig': {'audioEncoding': 'LINEAR16', 'sampleRateHertz': 24000}}
    _, _, raw = _req('https://texttospeech.googleapis.com/v1/text:synthesize', data=json.dumps(body).encode(),
                     headers={'Authorization': f'Bearer {_google_token()}', 'Content-Type': 'application/json',
                              'x-goog-user-project': config.get('GOOGLE_CLOUD_PROJECT') or ''}, method='POST')
    content = json.loads(raw).get('audioContent')
    if not content:
        raise ProviderError('Google TTS returned no audio')
    return base64.b64decode(content)


# ── OpenAI vision (image description) ───────────────────────────────────
def openai_vision(prompt: str, jpeg: bytes, *, model: str, max_tokens: int = 900) -> tuple[str, dict]:
    """Chat Completions with one image (base64 JPEG). Uses the existing OPENAI_API_KEY."""
    key = os.environ.get('OPENAI_API_KEY', '')
    if not key:
        raise ProviderError('OPENAI_API_KEY not set')
    url = os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1/chat/completions')
    body = {'model': model, 'max_completion_tokens': max_tokens,
            'messages': [{'role': 'user', 'content': [
                {'type': 'text', 'text': prompt},
                {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode(),
                                                     'detail': 'high'}}]}]}
    _, _, raw = _req(url, data=json.dumps(body).encode(), method='POST', timeout=180,
                     headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'})
    d = json.loads(raw)
    text = ((d.get('choices') or [{}])[0].get('message') or {}).get('content') or ''
    u = d.get('usage') or {}
    return text, {'model': d.get('model', model), 'input_tokens': u.get('prompt_tokens', 0),
                  'output_tokens': u.get('completion_tokens', 0)}


# ── ElevenLabs ───────────────────────────────────────────────────────────
def elevenlabs_tts(text: str, voice_id: str, *, previous_text: str = '', next_text: str = '') -> tuple[bytes, int]:
    """Returns (mp3 bytes, credits used). previous/next text keep prosody continuous
    across paragraphs without changing the spoken words."""
    key = config.get('ELEVENLABS_API_KEY') or ''
    if not key.startswith('sk_'):
        raise ProviderError('ELEVENLABS_API_KEY is not a valid API key (must start with sk_; the key ID will not work)')
    body = {'text': text, 'model_id': config.get('ELEVENLABS_MODEL')}
    if previous_text:
        body['previous_text'] = previous_text
    if next_text:
        body['next_text'] = next_text
    _, headers, raw = _req(f'https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128',
                           data=json.dumps(body).encode(), method='POST',
                           headers={'xi-api-key': key, 'Content-Type': 'application/json', 'Accept': 'audio/mpeg'})
    hdr = {k.lower(): v for k, v in headers.items()}
    credits = hdr.get('character-cost') or hdr.get('x-character-count')
    return raw, int(credits) if credits and str(credits).isdigit() else len(text)


def elevenlabs_voice(voice_id: str) -> dict:
    key = config.get('ELEVENLABS_API_KEY') or ''
    _, _, raw = _req(f'https://api.elevenlabs.io/v1/voices/{voice_id}', headers={'xi-api-key': key})
    return json.loads(raw)


# ── Higgsfield ───────────────────────────────────────────────────────────
HF_BASE = 'https://api.higgsfield.ai'


def _hf_headers(extra=None) -> dict:
    key = config.get('HIGGSFIELD_API_KEY') or ''
    secret = config.get('HIGGSFIELD_API_SECRET')
    cred = f'{key}:{secret}' if secret and ':' not in key else key
    if ':' not in cred:
        raise ProviderError('Higgsfield needs "key_id:key_secret" (HIGGSFIELD_API_KEY, or KEY + HIGGSFIELD_API_SECRET)')
    return {'Authorization': f'Key {cred}', 'Content-Type': 'application/json', **(extra or {})}


def higgsfield_estimate(endpoint: str, body: dict) -> float | None:
    try:
        _, _, raw = _req(f'{HF_BASE}/estimate/{endpoint}', data=json.dumps(body).encode(), method='POST',
                         headers=_hf_headers(), timeout=60)
        return float(json.loads(raw).get('usd'))
    except (ProviderError, TypeError, ValueError):
        return None


def higgsfield_submit(endpoint: str, body: dict, idempotency_key: str) -> dict:
    _, _, raw = _req(f'{HF_BASE}/{endpoint}', data=json.dumps(body).encode(), method='POST',
                     headers=_hf_headers({'Idempotency-Key': idempotency_key}), timeout=60)
    return json.loads(raw)


def higgsfield_wait(status_url: str, timeout_s: int = 900) -> dict:
    """Poll per docs: start 2 s, x1.5 up to 10 s, jitter; stop on terminal status."""
    delay, t0 = 2.0, time.time()
    while True:
        try:
            _, _, raw = _req(status_url, headers=_hf_headers(), timeout=60)
            d = json.loads(raw)
        except ProviderError as e:
            if 'HTTP 401' in str(e) or 'HTTP 404' in str(e):
                raise
            d = {'status': 'retry'}
        st = d.get('status')
        if st == 'completed':
            return d
        if st in ('failed', 'nsfw', 'canceled'):
            raise ProviderError(f'Higgsfield request ended with status {st}')
        if time.time() - t0 > timeout_s:
            raise ProviderError(f'Higgsfield request timed out after {timeout_s}s (status {st})')
        time.sleep(delay + random.uniform(0, 0.5))
        delay = min(delay * 1.5, 10.0)


def download(url: str, timeout=300) -> bytes:
    _, _, raw = _req(url, timeout=timeout)
    return raw


# ── Telegram ─────────────────────────────────────────────────────────────
def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out += [f'--{boundary}', f'Content-Disposition: form-data; name="{k}"', '', str(v)]
    body = '\r\n'.join(out).encode() + b'\r\n'
    for k, (name, data, ctype) in files.items():
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
                 f'Content-Type: {ctype}\r\n\r\n').encode() + data + b'\r\n'
    body += f'--{boundary}--\r\n'.encode()
    return body, f'multipart/form-data; boundary={boundary}'


def telegram_send_file(chat_id: str, path: str, caption: str, method: str = 'sendVideo') -> dict:
    token = config.get('STUDIO_TELEGRAM_BOT_TOKEN')
    if not token:
        raise ProviderError('STUDIO_TELEGRAM_BOT_TOKEN not set')
    field = {'sendVideo': 'video', 'sendAudio': 'audio', 'sendDocument': 'document', 'sendPhoto': 'photo'}[method]
    ctype = {'video': 'video/mp4', 'audio': 'audio/mpeg', 'photo': 'image/jpeg'}.get(field, 'application/octet-stream')
    with open(path, 'rb') as f:
        data = f.read()
    fields = {'chat_id': chat_id, 'caption': config.redact(caption)[:1000], 'parse_mode': 'HTML'}
    if method == 'sendVideo':
        fields['supports_streaming'] = 'true'
    body, ct = _multipart(fields, {field: (os.path.basename(path), data, ctype)})
    _, _, raw = _req(f'https://api.telegram.org/bot{token}/{method}', data=body, method='POST',
                     headers={'Content-Type': ct}, timeout=300)
    return json.loads(raw)
