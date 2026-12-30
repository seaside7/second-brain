"""AI Content Studio - independent script QA.

Independence:
- The verifier re-fetches every structured locator itself (fetched_by =
  'verifier') and runs its own OpenAI web searches through a separate router
  module (`content_web_verifier`), prompt and call budget. It never reuses
  the research excerpts.
- The reviewer model (`content_script_reviewer`, default gpt-5.6-sol, a
  different provider from the writer) gets the script in both languages, the
  claim list WITHOUT the researcher's judgement of support, and only the
  verifier's evidence.
Also judged: storytelling, engagement potential and duration. Duration is
also checked deterministically (words / NARRATION_WPM + pauses <= MAX_DURATION_SECONDS).
Pass rule: total >= QA_PASS_SCORE and no hard fails. Claims the verifier could
not access are 'unresolved' and always go to the owner at Gate 1.
"""
from __future__ import annotations

import json

import config
import llm
import research
import sources
from episode_import import narration_text
from schema import now

HARD_FAIL_TYPES = ('unverified_claim_as_fact', 'fabricated_source', 'misattributed_reference',
                   'misleading_certainty', 'copied_expression', 'religious_reference_as_proof',
                   'localization_drift', 'over_duration')
SCORE_DIMS = {'factual_accuracy': 25, 'source_reliability': 15, 'faith_sensitivity': 10,
              'storytelling': 10, 'engagement_potential': 10, 'originality': 10, 'duration_fit': 5,
              'language_quality': 5, 'title_alignment': 5, 'localization_parity': 5}


def estimated_seconds(words: int) -> float:
    return round(words / max(config.get_float('NARRATION_WPM'), 1) * 60 + config.get_float('NARRATION_PAUSE_SECONDS'), 1)


def duration_report(script: dict) -> dict:
    out = {}
    for lang, L in (script.get('languages') or {}).items():
        w = L.get('word_count') or sum(len(p.split()) for p in L.get('narration', []))
        out[lang] = {'words': w, 'est_seconds': estimated_seconds(w)}
    return out

REVIEW_SYSTEM = """You are an independent senior fact-checker and editor for a documentary channel on ancient history and sacred texts,
watched by Muslim, Christian, Jewish and secular audiences. You did not write this script and you do not trust its author.
Judge each claim ONLY against the evidence excerpts provided (fetched by an independent verifier) and well-established knowledge you are certain of.
Model output is not proof: if evidence is missing, say the claim is unresolved; never invent sources. Output ONLY valid JSON."""

REVIEW_PROMPT = """Review this bilingual short-video script claim by claim.

Rules you enforce:
- Distinguish scripture (what the text itself says), interpretation (tafsir/commentary/later tradition), established academic/archaeological fact, and hypothesis/conjecture. A claim filed in the wrong category is an error.
- Verify each scripture citation in context and in the named translation; flag later interpretations presented as scripture; flag where traditions differ.
- Religious references alone never prove an archaeological or technological hypothesis. Similar accounts across traditions are not proof.
- Reject misattributed verses, fabricated interfaith parallels, unverified claims stated as fact, misleading certainty, copied expression.
- Both languages must keep the same qualifications (no certainty added or lost in translation).
- Titles must not promise a conclusion the evidence does not support. No direct depiction of prophets in the scene plan.
- Storytelling and hook quality: clear arc, strong hook in the first 3 seconds, progressive revelation, satisfying payoff, open question that
  stays faithful to the evidence. Engagement / audience retention potential: would an international viewer keep watching to the end and comment, without
  clickbait or misleading promises? Duration: each language must fit {max_s} s (estimated: {durations}).

Hard-fail types (any one blocks production regardless of score): {hard_fails}

Score each dimension (max points): {dims}. total = sum.

Return JSON:
{{"claims": [{{"claim_key": "C01", "verdict": "supported|partially_supported|unsupported|misattributed|unresolved",
   "category_correct": true, "correct_category": "scripture|interpretation|established|hypothesis|unsupported",
   "evidence_used": "which excerpt/locator", "note": "..."}}],
  "scores": {{"factual_accuracy": 0, ...}}, "total": 0,
  "hard_fails": [{{"type": "...", "claim_key": "C0x or null", "language": "en|id|both", "detail": "...", "evidence": "..."}}],
  "localization_issues": ["..."], "title_issues": ["..."], "faith_sensitivity_issues": ["..."],
  "revision_notes": ["actionable instruction 1", "..."], "summary": "2-3 sentences"}}

TITLES: EN "{title_en}" | ID "{title_id}"

SCRIPT EN:
{en}

SCRIPT ID:
{id}

SCENE PLAN:
{scenes}

CLAIMS TO JUDGE (as categorised by the researcher; you decide if correct):
{claims}

INDEPENDENT VERIFIER EVIDENCE:
{evidence}
"""


def verify(conn, claims: list[dict], *, job_id, run_id, web_executor=None) -> list[dict]:
    """Independent verification: re-fetch every scripture locator; batch-check the
    rest with the verifier's own web module, prompt, cache scope and call budget."""
    conn.execute("DELETE FROM evidence_reference WHERE job_id=? AND fetched_by='verifier'", (job_id,))
    used = {'n': 0}
    results, web_claims = {}, []
    for c in claims:
        r = sources.fetch(c['source_type'], c['locator'], focus=c.get('focus_term') or None) if c['locator'] else {'status': 'web'}
        if r['status'] == 'web':
            web_claims.append(c)
        else:
            results[c['claim_key']] = r
    results.update(research.batch_web_check(
        conn, web_claims, module='content_web_verifier', scope='verifier', job_id=job_id, run_id=run_id,
        stage='verify_web', used=used, web_executor=web_executor,
        extra='You are an independent verifier. Do not assume any claim is true; look for conflicting evidence '
              'and for misattributed references.'))
    out = []
    for c in claims:
        r = results[c['claim_key']]
        research.store_evidence(conn, job_id, c['claim_key'], r, 'verifier')
        out.append({'claim_key': c['claim_key'], 'source_type': c['source_type'], 'locator': c['locator'],
                    'status': r['status'], 'edition': r.get('edition'), 'url': r.get('url'),
                    'excerpt': (r.get('excerpt') or '')[:1800], 'note': r.get('note')})
    return out


def review(conn, script: dict, claims: list[dict], evidence: list[dict], *, job_id, run_id,
           executor=None) -> dict:
    langs = script.get('languages', {})
    prompt = REVIEW_PROMPT.format(
        hard_fails=', '.join(HARD_FAIL_TYPES), dims=json.dumps(SCORE_DIMS),
        max_s=config.get('MAX_DURATION_SECONDS'), durations=json.dumps(duration_report(script)),
        title_en=(langs.get('en') or {}).get('title', ''), title_id=(langs.get('id') or {}).get('title', ''),
        en=narration_text(script, 'en'), id=narration_text(script, 'id'),
        scenes=json.dumps(script.get('scene_plan', []), ensure_ascii=False),
        claims=json.dumps([{k: c[k] for k in ('claim_key', 'text', 'category', 'tradition', 'source_type', 'locator')}
                           for c in claims], ensure_ascii=False, indent=0),
        evidence=json.dumps(evidence, ensure_ascii=False, indent=0))
    text, meta = llm.call(conn, 'content_script_reviewer', prompt, system=REVIEW_SYSTEM, max_tokens=12000,
                          temperature=0.1, timeout=400, job_id=job_id, run_id=run_id, stage='script_qa',
                          executor=executor)
    data = llm.parse_json(text)
    return finalize(data, evidence, meta, durations=duration_report(script))


def finalize(data: dict, evidence: list[dict], meta: dict | None = None, durations: dict | None = None) -> dict:
    """Apply the pass rule deterministically (never trust the model's own verdict)."""
    scores = {k: max(0, min(float((data.get('scores') or {}).get(k, 0) or 0), cap)) for k, cap in SCORE_DIMS.items()}
    total = round(sum(scores.values()), 1)
    hard = [h for h in (data.get('hard_fails') or []) if isinstance(h, dict)]
    no_access = {e['claim_key'] for e in evidence if e['status'] != 'fetched'}
    claims = data.get('claims') or []
    unresolved = sorted({c.get('claim_key') for c in claims if c.get('verdict') == 'unresolved'} | no_access)
    # A claim judged unsupported/misattributed that the script states as fact is a hard fail even if the
    # model forgot to list it.
    for c in claims:
        if c.get('verdict') in ('unsupported', 'misattributed') and not any(h.get('claim_key') == c.get('claim_key') for h in hard):
            hard.append({'type': 'misattributed_reference' if c['verdict'] == 'misattributed' else 'unverified_claim_as_fact',
                         'claim_key': c.get('claim_key'), 'language': 'both', 'detail': c.get('note', ''),
                         'evidence': c.get('evidence_used', '')})
    max_s = config.get_float('MAX_DURATION_SECONDS')
    for lang, d in (durations or {}).items():
        if d['est_seconds'] > max_s:
            hard.append({'type': 'over_duration', 'claim_key': None, 'language': lang,
                         'detail': f'{d["words"]} words = about {d["est_seconds"]} s at {config.get("NARRATION_WPM")} wpm '
                                   f'(limit {max_s:.0f} s)', 'evidence': 'deterministic estimate'})
    threshold = config.get_float('QA_PASS_SCORE')
    return {'scores': scores, 'total': total, 'threshold': threshold, 'hard_fails': hard,
            'passed': total >= threshold and not hard, 'unresolved_claims': unresolved,
            'claims': claims, 'localization_issues': data.get('localization_issues') or [],
            'title_issues': data.get('title_issues') or [],
            'faith_sensitivity_issues': data.get('faith_sensitivity_issues') or [],
            'revision_notes': data.get('revision_notes') or [], 'summary': data.get('summary', ''),
            'durations': durations or {},
            'reviewer': meta or {}, 'reviewed_at': now()}
