"""AI Content Studio - primary-text and web source fetchers.

Every fetch returns a dict: {status, source_type, locator, edition, url, excerpt}.
status: fetched | not_found | unavailable | skipped. Fetches are free public
APIs except Gemini grounding (budgeted) and optional keyed APIs.

- Quran text + translation: quran.com API v4 (translation id configurable,
  default 20 = Saheeh International).
- Tafsir Ibn Kathir: quran.com API v4 tafsir 169 (English, abridged).
- Tanakh / Talmud: Sefaria API v3 (Hebrew + English versions).
- Bible: owner chose NIV for research. NIV is licensed and has no free API; if
  BIBLE_API_KEY + BIBLE_API_NIV_ID (API.Bible) are set it is used, otherwise
  the locator is verified against the public-domain World English Bible and
  the gap is recorded ("NIV wording not verified").
- Hadith: sunnah.com API needs SUNNAH_API_KEY; without it -> unavailable.
- Web: Gemini API with Google Search grounding (GEMINI_API_KEY), budgeted.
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


# ── Bible ────────────────────────────────────────────────────────────────
def bible(locator: str) -> dict:
    """locator like '1 Chronicles 22:3' or 'Matthew 12:42' or '1 Kings 7:13-47'."""
    key, niv_id = config.get('BIBLE_API_KEY'), config.get('BIBLE_API_NIV_ID')
    if key and niv_id:
        try:
            q = urllib.parse.quote(locator)
            d = _get(f'https://api.scripture.api.bible/v1/bibles/{niv_id}/search?query={q}',
                     headers={'api-key': key})
            passages = (d.get('data') or {}).get('passages') or []
            if passages:
                return _res('fetched', 'bible', locator, edition='NIV (API.Bible)',
                            excerpt=_clean(passages[0].get('content', ''))[:3000])
        except Exception as e:
            pass  # fall through to public-domain verification
    tr = config.get('BIBLE_FALLBACK_TRANSLATION')
    try:
        q = urllib.parse.quote(locator.replace('\u2013', '-'))
        d = _get(f'https://bible-api.com/{q}?translation={tr}')
    except Exception as e:
        return _res('unavailable', 'bible', locator, note=config.redact(str(e))[:200])
    if d.get('error') or not d.get('text'):
        return _res('not_found', 'bible', locator, note=str(d.get('error', 'no text'))[:200])
    return _res('fetched', 'bible', d.get('reference', locator),
                edition=f'{d.get("translation_name", tr)} (public domain); NIV wording not verified',
                url=f'https://bible-api.com/{q}?translation={tr}',
                excerpt=re.sub(r'\s+', ' ', d['text']).strip()[:3000],
                note='research translation NIV requested; verified locator and content with public-domain text')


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


# ── Hadith ───────────────────────────────────────────────────────────────
def hadith(locator: str) -> dict:
    if not config.get('SUNNAH_API_KEY'):
        return _res('unavailable', 'hadith', locator, note='SUNNAH_API_KEY not configured')
    return _res('skipped', 'hadith', locator, note='hadith fetcher not wired yet (Phase 1b)')


# ── Gemini + Google Search grounding ────────────────────────────────────
GEMINI_URL = 'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}'


def grounded_search(question: str, *, model: str | None = None) -> dict:
    """Ask Gemini with the google_search tool. Returns answer text + the web
    sources Gemini cited (grounding metadata). The caller budgets the call."""
    key = config.get('GEMINI_API_KEY')
    if not key:
        return {'status': 'unavailable', 'note': 'GEMINI_API_KEY not configured', 'answer': '', 'sources': []}
    model = model or config.get('RESEARCH_MODEL')
    body = {'contents': [{'role': 'user', 'parts': [{'text': question}]}],
            'tools': [{'google_search': {}}], 'generationConfig': {'temperature': 0.1}}
    req = urllib.request.Request(GEMINI_URL.format(model=model, key=key), data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', 'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            d = json.loads(r.read().decode('utf-8'))
    except Exception as e:
        return {'status': 'unavailable', 'note': config.redact(str(e))[:300], 'answer': '', 'sources': []}
    cand = (d.get('candidates') or [{}])[0]
    answer = ''.join(p.get('text', '') for p in (cand.get('content') or {}).get('parts', []))
    gm = cand.get('groundingMetadata') or {}
    sources = [{'title': (c.get('web') or {}).get('title'), 'url': (c.get('web') or {}).get('uri')}
               for c in gm.get('groundingChunks', []) if c.get('web')]
    usage = d.get('usageMetadata') or {}
    return {'status': 'fetched', 'answer': answer, 'sources': sources,
            'queries': gm.get('webSearchQueries', []), 'model': model,
            'tokens': {'input_tokens': usage.get('promptTokenCount', 0),
                       'output_tokens': usage.get('candidatesTokenCount', 0)}}


def fetch(source_type: str, locator: str, focus: str | None = None) -> dict:
    st = (source_type or '').lower()
    if st == 'quran':
        return quran(locator)
    if st == 'tafsir':
        return tafsir_ibn_kathir(locator, focus=focus)
    if st in ('bible_ot', 'bible_nt', 'bible'):
        r = bible(locator)
        r['source_type'] = st
        return r
    if st in ('tanakh', 'talmud'):
        return sefaria(locator, st)
    if st == 'hadith':
        return hadith(locator)
    return _res('skipped', st or 'unknown', locator, note='no structured fetcher; needs web verification')
