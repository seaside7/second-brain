"""AI Content Studio - research agent: claims + evidence ledger + category log.

1. The research model (cheap, `content_research`) lists every factual claim in
   the script with its category, tradition and source locator, and says which
   source categories are relevant and why the others are not.
2. Quran / tafsir / Tanakh / Talmud locators are fetched from free primary-text
   APIs; the exact excerpt is stored with its SHA-256.
3. Bible (OT/NT), hadith, history, archaeology and museum claims are checked
   with OpenAI web research (`content_web_research`, Responses API web_search
   tool through model_router): the answer must name the source, translation or
   collection, give a URL, and say whether the claim is verified, disputed or
   speculative. Capped per job and per day, budgeted per call.
"""
from __future__ import annotations

import json
import re

import config
import llm
import sources
from episode_import import narration_text
from schema import now

CATEGORIES = ['Quran', 'Tafsir', 'Hadith', 'Bible (Old Testament)', 'Bible (New Testament)',
              'Tanakh / Hebrew Bible', 'Talmud / rabbinic literature', 'Academic / museum / archaeology']
CAT_TYPE = {'Quran': 'quran', 'Tafsir': 'tafsir', 'Hadith': 'hadith', 'Bible (Old Testament)': 'bible_ot',
            'Bible (New Testament)': 'bible_nt', 'Tanakh / Hebrew Bible': 'tanakh',
            'Talmud / rabbinic literature': 'talmud', 'Academic / museum / archaeology': 'web'}
CLAIM_CATS = ('scripture', 'interpretation', 'established', 'hypothesis', 'unsupported')
WEB_VERDICTS = ('verified', 'partially_verified', 'disputed', 'speculative', 'not_found')

EXTRACT_SYSTEM = """You are a meticulous research assistant for a documentary channel about ancient history and sacred texts.
You do not judge the script; you list what must be verified. Output ONLY valid JSON."""

EXTRACT_PROMPT = """List every factual or source-based claim made in this bilingual script (both languages say the same thing; list each claim once).

For each claim give:
- claim_key: C01, C02, ...
- text: the claim in English, as the script states it
- category: one of scripture | interpretation | established | hypothesis | unsupported
  (scripture = what a sacred text itself says; interpretation = exegesis/commentary/later tradition;
   established = mainstream academic/archaeological fact; hypothesis = speculative or fringe idea;
   unsupported = stated with no evident basis)
- tradition: Islamic | Christian | Jewish | academic | popular_media | none
- source_type: quran | tafsir | hadith | bible_ot | bible_nt | tanakh | talmud | web
- locator: exact reference ("34:10-12" for Quran/tafsir surah:ayah; "1 Chronicles 22:3", "Matthew 12:42" for Bible; "" if none)
- focus_term: one English word to locate the point inside a long tafsir passage (e.g. "wood"), else ""
- verify_question: for bible/hadith/web claims, one precise question a fact-checker should search; else ""

Also give source_categories: for each of these categories {categories}, an object {{"relevant": true|false, "reason": "..."}}.

Return: {{"claims": [...], "source_categories": {{...}}}}

SCRIPT (English):
{en}

SCRIPT (Indonesian):
{id}

AUTHOR'S EVIDENCE NOTES (unverified, treat as leads only):
{notes}
"""

WEB_SYSTEM = """You are a fact-checker for a documentary on ancient history and sacred texts. Search the web and answer
ONLY from sources you actually found. Prefer primary texts, peer-reviewed research, museum catalogues and recognised
reference works; label popular media as such. Never invent a citation. Output ONLY valid JSON."""

WEB_PROMPT = """Fact-check each claim below. Search the web as needed (you may use one search for several related
claims). For EVERY claim_key return a result, even if nothing was found.
{extra}
CLAIMS:
{claims}

Return JSON: {{"results": [{{"claim_key": "C01",
  "verdict": "verified|partially_verified|disputed|speculative|not_found",
  "finding": "what the sources actually say, 1-3 sentences, quoting at most one short phrase",
  "sources": [{{"title": "...", "url": "...", "type": "primary_text|peer_reviewed|museum|reference|news|popular_media",
               "translation_or_edition": "e.g. NIV, Sahih al-Bukhari 1234 (grading), catalogue no."}}],
  "distinction": "what is established fact vs religious account vs interpretation vs speculation"}}]}}
"""


def _locator_line(c: dict) -> str:
    st = c.get('source_type')
    if st in ('bible_ot', 'bible_nt') and c.get('locator'):
        return (f'Reference to check: {c["locator"]}. Read it in context in the {config.get("BIBLE_PREFERRED_TRANSLATION")} '
                f'(or name the translation you used). Say whether the passage really supports the claim.')
    if st == 'hadith':
        return ('Give the exact collection and number and its grading (sahih/hasan/da\'if) from a recognised source. '
                'Only authentic collections count as support.')
    if c.get('locator'):
        return f'Reference given: {c["locator"]}.'
    return ''


def extract_claims(conn, script: dict, *, job_id, run_id, executor=None) -> dict:
    prompt = EXTRACT_PROMPT.format(categories=json.dumps(CATEGORIES), en=narration_text(script, 'en'),
                                   id=narration_text(script, 'id'),
                                   notes='\n'.join(script.get('evidence_notes', [])) or '(none)')
    text, meta = llm.call(conn, 'content_research', prompt, system=EXTRACT_SYSTEM, max_tokens=4000,
                          temperature=0.1, job_id=job_id, run_id=run_id, stage='research_extract',
                          executor=executor)
    data = llm.parse_json(text)
    claims = []
    for i, c in enumerate(data.get('claims') or [], 1):
        cat = c.get('category') if c.get('category') in CLAIM_CATS else 'unsupported'
        claims.append({'claim_key': c.get('claim_key') or f'C{i:02d}', 'text': str(c.get('text', ''))[:600],
                       'category': cat, 'tradition': c.get('tradition') or 'none',
                       'source_type': (c.get('source_type') or 'web').lower(),
                       'locator': str(c.get('locator') or ''), 'focus_term': c.get('focus_term') or '',
                       'verify_question': c.get('verify_question') or ''})
    return {'claims': claims, 'source_categories': data.get('source_categories') or {}, 'llm': meta}


def store_evidence(conn, job_id, claim_key, r: dict, fetched_by: str):
    conn.execute('INSERT INTO evidence_reference(job_id, claim_key, source_type, locator, edition, url, excerpt, '
                 'excerpt_sha256, status, note, fetched_by, accessed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                 (job_id, claim_key, r.get('source_type') or 'web', r.get('locator') or '', r.get('edition'),
                  r.get('url'), r.get('excerpt'), sources.sha(r.get('excerpt') or '') if r.get('excerpt') else None,
                  r['status'], r.get('note'), fetched_by, now()))


GROUP = {'bible_ot': 'bible', 'bible_nt': 'bible', 'bible': 'bible', 'hadith': 'hadith'}


def _norm_words(text: str) -> set[str]:
    return set(re.findall(r'[a-z0-9]{3,}', (text or '').lower()))


def _similar(a: str, b: str) -> float:
    x, y = _norm_words(a), _norm_words(b)
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


def cache_lookup(conn, scope: str, c: dict):
    """Reuse a verified result for the same claim (same source type + locator, and
    near-identical wording). Only positive, sourced results are reused; anything
    'not_found' / 'unavailable' is always re-checked."""
    days = config.get_int('WEB_CACHE_DAYS')
    rows = conn.execute("SELECT * FROM web_cache WHERE scope=? AND source_type=? AND COALESCE(locator,'')=? "
                        "AND created_at >= datetime('now', ?) ORDER BY id DESC",
                        (scope, c['source_type'], c.get('locator') or '', f'-{days} days')).fetchall()
    need = config.get_float('WEB_CACHE_MATCH')
    text = c.get('text', '')
    for r in rows:
        if r['claim_norm'] == ' '.join(sorted(_norm_words(text))) or _similar(r['claim_text'], text) >= need:
            return json.loads(r['result_json'])
    return None


def cache_store(conn, scope: str, c: dict, result: dict):
    if result.get('status') != 'fetched':
        return
    conn.execute('INSERT INTO web_cache(scope, source_type, locator, claim_text, claim_norm, result_json, model, created_at) '
                 'VALUES (?,?,?,?,?,?,?,?)', (scope, c['source_type'], c.get('locator') or '', c.get('text', ''),
                                              ' '.join(sorted(_norm_words(c.get('text', '')))),
                                              json.dumps(result, ensure_ascii=False), result.get('edition'),
                                              now()))


def _claim_line(c: dict) -> str:
    line = f'- {c["claim_key"]}: "{c.get("verify_question") or c["text"]}"'
    loc = _locator_line(c)
    return line + (f'\n  {loc}' if loc else '')


_IGNORED_PARAMS = {'version', 'interface', 'tab', 'theme', 'ref', 'source'}


def url_key(url: str) -> str:
    """Normalise a URL for provenance matching: host + path + meaningful query params
    (tracking and display params such as utm_*, version, interface are ignored)."""
    from urllib.parse import urlsplit, parse_qsl
    try:
        u = urlsplit(url.strip())
    except ValueError:
        return url
    host = u.netloc.lower().removeprefix('www.')
    q = sorted((k.lower(), v.lower()) for k, v in parse_qsl(u.query)
               if not k.lower().startswith('utm_') and k.lower() not in _IGNORED_PARAMS)
    return host + u.path.rstrip('/').lower() + ('?' + '&'.join(f'{k}={v}' for k, v in q) if q else '')


def _result_from(d: dict, retrieved: list, model: str, base: dict) -> dict:
    verdict = d.get('verdict') if d.get('verdict') in WEB_VERDICTS else 'not_found'
    srcs = [x for x in (d.get('sources') or []) if isinstance(x, dict) and x.get('url')]
    seen = {url_key(u) for u in retrieved if u}
    # A source the model lists but the search tool never retrieved is not trusted.
    trusted = [x for x in srcs if url_key(x['url']) in seen]
    urls = [x['url'] for x in trusted]
    editions = '; '.join(filter(None, (x.get('translation_or_edition') for x in trusted)))
    excerpt = f'[{verdict}] {d.get("finding", "")}\nDistinction: {d.get("distinction", "")}'.strip()
    return {**base, 'status': 'fetched' if urls and verdict != 'not_found' else 'not_found',
            'edition': f'OpenAI web search ({model}); {editions}'[:500], 'url': '; '.join(urls)[:2000] or None,
            'excerpt': excerpt[:3000], 'note': f'web verdict: {verdict}' + ('' if urls else ' (no search-backed source)'),
            'verdict': verdict}


def batch_web_check(conn, claims: list[dict], *, module: str, scope: str, job_id, run_id, stage: str,
                    used: dict, web_executor=None, extra: str = '') -> dict:
    """Fact-check claims with as few web calls as possible. Returns {claim_key: result}.
    Cached results are reused; the rest are grouped (Bible / hadith / other) and
    sent WEB_BATCH_SIZE at a time, each call capped at WEB_MAX_SEARCHES_PER_CALL searches."""
    out, todo = {}, []
    for c in claims:
        base = {'source_type': c['source_type'], 'locator': c.get('locator') or (c.get('verify_question') or c['text'])[:300]}
        hit = cache_lookup(conn, scope, c)
        if hit:
            out[c['claim_key']] = {**hit, **base, 'note': (hit.get('note') or '') + ' [cached]'}
            used['cached'] = used.get('cached', 0) + 1
        else:
            todo.append((c, base))
    groups: dict[str, list] = {}
    for c, base in todo:
        groups.setdefault(GROUP.get(c['source_type'], 'web'), []).append((c, base))
    size = max(1, config.get_int('WEB_BATCH_SIZE'))
    searches = max(1, config.get_int('WEB_MAX_SEARCHES_PER_CALL'))
    cap_job = config.get_int('WEB_SEARCH_MAX_CALLS_PER_JOB')
    for gname, items in groups.items():
        for i in range(0, len(items), size):
            chunk = items[i:i + size]
            day_n = conn.execute("SELECT COUNT(*) FROM usage_event WHERE provider='openai-web-search' "
                                 "AND substr(created_at,1,10)=?", (now()[:10],)).fetchone()[0]
            if used.get('n', 0) >= cap_job or day_n >= config.get_int('WEB_SEARCH_MAX_CALLS_PER_DAY'):
                for c, base in chunk:
                    out[c['claim_key']] = {**base, 'status': 'unavailable', 'note': 'web search call cap reached'}
                continue
            prompt = WEB_PROMPT.format(extra=extra, claims='\n'.join(_claim_line(c) for c, _ in chunk))
            try:
                text, meta = llm.web_call(conn, module, prompt, system=WEB_SYSTEM, job_id=job_id, run_id=run_id,
                                          stage=stage, executor=web_executor, max_searches=min(searches, 1 + len(chunk)),
                                          max_tokens=600 + 450 * len(chunk))
            except llm.LLMError as e:
                for c, base in chunk:
                    out[c['claim_key']] = {**base, 'status': 'unavailable', 'note': str(e)[:300]}
                continue
            used['n'] = used.get('n', 0) + 1
            try:
                data = llm.parse_json(text)
                results = {r.get('claim_key'): r for r in (data.get('results') or []) if isinstance(r, dict)}
            except (ValueError, AttributeError):
                results = {}
            for c, base in chunk:
                d = results.get(c['claim_key'])
                if d is None:
                    out[c['claim_key']] = {**base, 'status': 'not_found', 'note': 'no result returned for this claim'}
                    continue
                r = _result_from(d, meta.get('retrieved') or [], meta.get('model'), base)
                out[c['claim_key']] = r
                cache_store(conn, scope, c, r)
    return out


def web_check(conn, c: dict, *, module: str, job_id, run_id, stage: str, used: dict, web_executor=None,
              extra: str = '', scope: str = 'research') -> dict:
    """Single-claim convenience wrapper around batch_web_check."""
    return batch_web_check(conn, [c], module=module, scope=scope, job_id=job_id, run_id=run_id, stage=stage,
                           used=used, web_executor=web_executor, extra=extra)[c['claim_key']]


def run(conn, script: dict, *, job_id, run_id, executor=None, web_executor=None) -> dict:
    ext = extract_claims(conn, script, job_id=job_id, run_id=run_id, executor=executor)
    conn.execute('DELETE FROM research_claim WHERE job_id=?', (job_id,))
    conn.execute("DELETE FROM evidence_reference WHERE job_id=? AND fetched_by='research'", (job_id,))
    conn.execute('DELETE FROM source_check_log WHERE job_id=?', (job_id,))
    used = {'n': 0}
    ledger, results, web_claims = [], {}, []
    for c in ext['claims']:
        conn.execute('INSERT INTO research_claim(job_id, claim_key, text, category, tradition, locator, created_at) '
                     'VALUES (?,?,?,?,?,?,?)', (job_id, c['claim_key'], c['text'], c['category'], c['tradition'],
                                                c['locator'], now()))
        r = sources.fetch(c['source_type'], c['locator'], focus=c['focus_term'] or None) if c['locator'] else {'status': 'web'}
        if r['status'] == 'web':
            web_claims.append(c)
        else:
            results[c['claim_key']] = r
    results.update(batch_web_check(conn, web_claims, module='content_web_research', scope='research', job_id=job_id,
                                   run_id=run_id, stage='research_web', used=used, web_executor=web_executor))
    for c in ext['claims']:
        r = results[c['claim_key']]
        store_evidence(conn, job_id, c['claim_key'], r, 'research')
        ledger.append({**c, 'evidence': {k: r.get(k) for k in ('status', 'edition', 'url', 'excerpt', 'note')}})
    for cat in CATEGORIES:
        info = ext['source_categories'].get(cat) or {}
        t = CAT_TYPE[cat]
        hits = [x for x in ledger if x['source_type'] == t]
        fetched = [x for x in hits if x['evidence']['status'] == 'fetched']
        limitation = None
        if t in ('bible_ot', 'bible_nt', 'hadith', 'web'):
            limitation = 'verified via OpenAI web research (no dedicated API); sources and translation named per claim'
        conn.execute('INSERT INTO source_check_log(job_id, category, checked, result, limitation, exclusion_reason, at) '
                     'VALUES (?,?,?,?,?,?,?)',
                     (job_id, cat, 1 if hits else 0,
                      f'{len(fetched)}/{len(hits)} references verified' if hits else 'no claims in this category',
                      limitation if hits else None,
                      None if info.get('relevant', bool(hits)) else (info.get('reason') or 'not materially relevant'),
                      now()))
    return {'claims': ledger, 'source_categories': ext['source_categories'], 'web_calls': used['n'],
            'web_cached': used.get('cached', 0), 'llm': ext['llm']}
