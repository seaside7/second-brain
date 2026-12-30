"""AI Content Studio - primary-text fetchers (free, keyless public APIs).

Every fetch returns a dict: {status, source_type, locator, edition, url, excerpt}.
status: fetched | not_found | unavailable | web.

- Quran text + translation: quran.com API v4 (translation id configurable,
  default 20 = Saheeh International).
- Tafsir Ibn Kathir: quran.com API v4 tafsir 169 (English, abridged).
- Tanakh / Talmud: Sefaria API v3.
- Bible (OT/NT), hadith, history, archaeology, museums: no dedicated API
  (owner decision 2026-12-30). fetch() returns status 'web' and the caller
  verifies them with OpenAI web research (research.py / reviewer.py), which
  must name the source, translation and URL.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
import urllib.request

import config

UA = 'content-studio-research/0.1'
TIMEOUT = 25


def _get(url: str, headers: dict | None = None):
    req = urllib.request.Request(url, headers={'User-Agent': UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode('utf-8'))


def _clean(html: str) -> str:
    t = re.sub(r'<sup[^>]*>.*?</sup>', '', html or '', flags=re.S)
    t = re.sub(r'<[^>]+>', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def sha(text: str) -> str:
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def _res(status, source_type, locator, edition=None, url=None, excerpt=None, note=None):
    return {'status': status, 'source_type': source_type, 'locator': locator,
            'edition': edition, 'url': url, 'excerpt': excerpt, 'note': note}


# ── Quran ────────────────────────────────────────────────────────────────
def _verse_keys(locator: str) -> list[str]:
    """'34:10-12' -> ['34:10','34:11','34:12'] ; '21:81' -> ['21:81']"""
    m = re.match(r'^\s*(\d{1,3})\s*:\s*(\d{1,3})(?:\s*[-\u2013]\s*(\d{1,3}))?\s*$', locator or '')
    if not m:
        return []
    s, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3) or m.group(2))
    if not (1 <= s <= 114) or b < a or b - a > 20:
        return []
    return [f'{s}:{v}' for v in range(a, b + 1)]


def quran(locator: str) -> dict:
    keys = _verse_keys(locator)
    if not keys:
        return _res('not_found', 'quran', locator, note='unparseable surah:ayah locator')
    tid = config.get('QURAN_TRANSLATION_ID')
    parts = []
    try:
        for k in keys:
            d = _get(f'https://api.quran.com/api/v4/verses/by_key/{k}?translations={tid}&fields=text_uthmani')
            v = d.get('verse') or {}
            tr = (v.get('translations') or [{}])[0].get('text', '')
            if not v:
                return _res('not_found', 'quran', locator, note=f'{k} not returned')
            parts.append(f'[{k}] {v.get("text_uthmani","")} | {_clean(tr)}')
    except Exception as e:
        return _res('unavailable', 'quran', locator, note=config.redact(str(e))[:200])
    s = keys[0].split(':')[0]
    return _res('fetched', 'quran', locator, edition=f'Uthmani + quran.com translation {tid} (Saheeh International)',
                url=f'https://quran.com/{s}/{keys[0].split(":")[1]}', excerpt='\n'.join(parts))


def tafsir_ibn_kathir(locator: str, focus: str | None = None, window: int = 1600) -> dict:
    keys = _verse_keys(locator)
    if not keys:
        return _res('not_found', 'tafsir', locator, note='unparseable locator')
    tid = config.get('TAFSIR_IBN_KATHIR_ID')
    try:
        d = _get(f'https://api.quran.com/api/v4/tafsirs/{tid}/by_ayah/{keys[0]}')
    except Exception as e:
        return _res('unavailable', 'tafsir', locator, note=config.redact(str(e))[:200])
    text = _clean((d.get('tafsir') or {}).get('text', ''))
    if not text:
        return _res('not_found', 'tafsir', locator)
    excerpt = text[:window]
    if focus:
        i = text.lower().find(focus.lower())
        if i >= 0:
            excerpt = text[max(0, i - window // 2): i + window // 2]
    covered = ', '.join((d.get('tafsir') or {}).get('verses', {}).keys())
    return _res('fetched', 'tafsir', locator, edition=f'Ibn Kathir (Abridged), English, quran.com tafsir {tid}; passage covers {covered}',
                url=f'https://quran.com/{keys[0].replace(":", "/")}/tafsirs/en-tafisr-ibn-kathir',
                excerpt=excerpt)


# ── Sefaria (Tanakh / Talmud) ────────────────────────────────────────────
_SEFARIA_BOOK = {'1 chronicles': 'I_Chronicles', '2 chronicles': 'II_Chronicles', '1 kings': 'I_Kings',
                 '2 kings': 'II_Kings', '1 samuel': 'I_Samuel', '2 samuel': 'II_Samuel'}


def sefaria_ref(locator: str) -> str:
    m = re.match(r'^\s*(.+?)\s+(\d+):(\d+)(?:\s*[-\u2013]\s*(\d+))?\s*$', locator)
    if not m:
        return locator.replace(' ', '_')
    book = _SEFARIA_BOOK.get(m.group(1).lower(), m.group(1).strip().replace(' ', '_'))
    ref = f'{book}.{m.group(2)}.{m.group(3)}'
    if m.group(4):
        ref += f'-{m.group(4)}'
    return ref


def sefaria(locator: str, source_type: str = 'tanakh') -> dict:
    ref = sefaria_ref(locator)
    try:
        d = _get(f'https://www.sefaria.org/api/v3/texts/{urllib.parse.quote(ref)}?version=english')
    except Exception as e:
        return _res('unavailable', source_type, locator, note=config.redact(str(e))[:200])
    versions = d.get('versions') or []
    if not versions:
        return _res('not_found', source_type, locator)
    v = versions[0]
    text = v.get('text')
    if isinstance(text, list):
        text = ' '.join(t if isinstance(t, str) else ' '.join(map(str, t)) for t in text)
    return _res('fetched', source_type, locator,
                edition=f'Sefaria: {v.get("versionTitle", "?")} ({v.get("license", "?")})',
                url=f'https://www.sefaria.org/{ref}', excerpt=_clean(text or '')[:3000])


WEB_TYPES = ('bible_ot', 'bible_nt', 'bible', 'hadith', 'web')


def fetch(source_type: str, locator: str, focus: str | None = None) -> dict:
    st = (source_type or '').lower()
    if st == 'quran':
        return quran(locator)
    if st == 'tafsir':
        return tafsir_ibn_kathir(locator, focus=focus)
    if st in ('tanakh', 'talmud'):
        return sefaria(locator, st)
    return _res('web', st or 'web', locator, note='verified by OpenAI web research')
