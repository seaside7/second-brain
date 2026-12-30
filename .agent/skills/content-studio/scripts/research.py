"""AI Content Studio - research agent: claims + evidence ledger + category log.

1. The research model (cheap, `content_research`) lists every factual claim in
   the script with its category, tradition and source locator, and says which
   source categories are relevant and why the others are not.
2. Each scripture / tafsir / Tanakh locator is fetched from the primary-text
   APIs; the exact excerpt is stored with its SHA-256.
3. Historical / archaeological claims go to Gemini Google Search grounding
   (budgeted, capped per job); without a key they are logged as unavailable.
"""
from __future__ import annotations

import json

import budget
import config
import llm
import sources
from episode_import import narration_text
from schema import now

CATEGORIES = ['Quran', 'Tafsir', 'Hadith', 'Bible (Old Testament)', 'Bible (New Testament)',
              'Tanakh / Hebrew Bible', 'Talmud / rabbinic literature', 'Academic / museum / archaeology']
CLAIM_CATS = ('scripture', 'interpretation', 'established', 'hypothesis', 'unsupported')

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
- verify_question: for web claims, one precise question a fact-checker should search; else ""

Also give source_categories: for each of these categories {categories}, an object {{"relevant": true|false, "reason": "..."}}.
For Old Testament passages that are also in the Tanakh, add a second claim entry with source_type "tanakh" ONLY if the Jewish text adds something; otherwise note it in the Tanakh reason.

Return: {{"claims": [...], "source_categories": {{...}}}}

SCRIPT (English):
{en}

SCRIPT (Indonesian):
{id}

AUTHOR'S EVIDENCE NOTES (unverified, treat as leads only):
{notes}
"""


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


def grounded(conn, question: str, *, job_id, run_id, stage: str, used: dict, model=None) -> dict:
    """Budgeted grounded search with per-job and per-day query caps."""
    cap_job = config.get_int('GROUNDING_MAX_QUERIES_PER_JOB')
    if used.get('n', 0) >= cap_job:
        return {'status': 'skipped', 'note': f'grounded query cap per job reached ({cap_job})', 'sources': []}
    today = now()[:10]
    day_n = conn.execute("SELECT COUNT(*) FROM usage_event WHERE provider='gemini-grounding' AND substr(created_at,1,10)=?",
                         (today,)).fetchone()[0]
    if day_n >= config.get_int('GROUNDING_MAX_QUERIES_PER_DAY'):
        return {'status': 'skipped', 'note': 'grounded query cap per day reached', 'sources': []}
    if not config.get('GEMINI_API_KEY'):
        return {'status': 'unavailable', 'note': 'GEMINI_API_KEY not configured', 'sources': []}
    est_usd = config.get_float('GROUNDING_PRICE_USD_PER_QUERY') + 0.002
    res_id = budget.reserve(conn, provider='gemini-grounding', amount_idr=budget.usd_to_idr(est_usd),
                            job_id=job_id, run_id=run_id)
    r = sources.grounded_search(question, model=model)
    if r['status'] != 'fetched':
        budget.release(conn, res_id)
        return r
    used['n'] = used.get('n', 0) + 1
    tok = r.get('tokens') or {}
    # Flash-class token price is small; the grounding fee dominates. Both are estimates until billing is verified.
    actual_usd = config.get_float('GROUNDING_PRICE_USD_PER_QUERY') + (tok.get('input_tokens', 0) * 0.0003 +
                                                                       tok.get('output_tokens', 0) * 0.0025) / 1000
    budget.settle(conn, res_id, budget.usd_to_idr(actual_usd))
    budget.record_usage(conn, provider='gemini-grounding', model=r.get('model'), units={**tok, 'queries': 1},
                        cost_usd=actual_usd, kind='estimate', job_id=job_id, run_id=run_id, stage=stage)
    return r


def run(conn, script: dict, *, job_id, run_id, executor=None) -> dict:
    ext = extract_claims(conn, script, job_id=job_id, run_id=run_id, executor=executor)
    conn.execute('DELETE FROM research_claim WHERE job_id=?', (job_id,))
    conn.execute("DELETE FROM evidence_reference WHERE job_id=? AND fetched_by='research'", (job_id,))
    conn.execute('DELETE FROM source_check_log WHERE job_id=?', (job_id,))
    used = {'n': 0}
    ledger = []
    for c in ext['claims']:
        conn.execute('INSERT INTO research_claim(job_id, claim_key, text, category, tradition, locator, created_at) '
                     'VALUES (?,?,?,?,?,?,?)', (job_id, c['claim_key'], c['text'], c['category'], c['tradition'],
                                                c['locator'], now()))
        if c['source_type'] != 'web' and c['locator']:
            r = sources.fetch(c['source_type'], c['locator'], focus=c['focus_term'] or None)
        else:
            q = c['verify_question'] or c['text']
            g = grounded(conn, q, job_id=job_id, run_id=run_id, stage='research_grounded', used=used)
            r = {'status': g['status'], 'source_type': 'web', 'locator': q[:300],
                 'edition': g.get('model'), 'url': '; '.join(s['url'] for s in g.get('sources', []) if s.get('url'))[:2000] or None,
                 'excerpt': (g.get('answer') or '')[:3000] or None, 'note': g.get('note')}
        store_evidence(conn, job_id, c['claim_key'], r, 'research')
        ledger.append({**c, 'evidence': {k: r.get(k) for k in ('status', 'edition', 'url', 'excerpt', 'note')}})
    for cat in CATEGORIES:
        info = ext['source_categories'].get(cat) or {}
        types = {'Quran': 'quran', 'Tafsir': 'tafsir', 'Hadith': 'hadith', 'Bible (Old Testament)': 'bible_ot',
                 'Bible (New Testament)': 'bible_nt', 'Tanakh / Hebrew Bible': 'tanakh',
                 'Talmud / rabbinic literature': 'talmud', 'Academic / museum / archaeology': 'web'}[cat]
        hits = [x for x in ledger if x['source_type'] == types]
        fetched = [x for x in hits if x['evidence']['status'] == 'fetched']
        limitation = None
        if types == 'hadith' and not config.get('SUNNAH_API_KEY'):
            limitation = 'no hadith API key; hadith claims need manual reference + grading check'
        if types == 'web' and not config.get('GEMINI_API_KEY'):
            limitation = 'GEMINI_API_KEY not configured; web claims unverified this run'
        if types in ('bible_ot', 'bible_nt') and not config.get('BIBLE_API_KEY'):
            limitation = 'NIV not available without API.Bible key; locators verified with World English Bible'
        conn.execute('INSERT INTO source_check_log(job_id, category, checked, result, limitation, exclusion_reason, at) '
                     'VALUES (?,?,?,?,?,?,?)',
                     (job_id, cat, 1 if hits else 0,
                      f'{len(fetched)}/{len(hits)} references fetched' if hits else 'no claims in this category',
                      limitation, None if info.get('relevant', bool(hits)) else (info.get('reason') or 'not materially relevant'),
                      now()))
    return {'claims': ledger, 'source_categories': ext['source_categories'], 'grounded_queries': used['n'],
            'llm': ext['llm']}
