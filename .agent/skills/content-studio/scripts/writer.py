"""AI Content Studio - script writer (revision of a draft from QA notes).

Uses the cost-efficient `content_script_writer` module. Narration of Bible
passages is paraphrased (owner rule: NIV for research, paraphrased narration).
The writer never sees the reviewer's reasoning, only its actionable notes and
hard fails, and must keep the same structure, length budget and qualifications
in both languages.

Guards (deterministic, not left to the model):
- Length: each language stays within `max_words` (default: the owner draft's
  word count + 20, never above HARD_MAX_WORDS, about 170 s at 135 wpm). One
  retry with the overshoot stated; a still-too-long revision is rejected.
- Titles: kept unless the reviewer raised a title issue.
"""
from __future__ import annotations

import copy
import json

import llm
from episode_import import narration_text

HARD_MAX_WORDS = 380

WRITE_SYSTEM = """You write original, credible, engaging short documentary narration about ancient history and sacred texts
for an international audience (Muslim, Christian, Jewish and secular viewers). You never invent sources, never present
interpretation as scripture, never present hypothesis as fact, never depict prophets, and you paraphrase Bible passages
instead of quoting a translation. When a claim cannot be supported, you remove it or attribute it ("a 2023 study
reported...", "some writers have claimed...") rather than adding more detail. Shorter is better. Output ONLY valid JSON."""

REVISE_PROMPT = """Revise this bilingual script to resolve EVERY item below. Keep the hook, tone, structure and open-ended ending.
HARD LIMIT: each language at most {max_words} words of narration (the current draft has EN {wc_en} / ID {wc_id}). Do not add new
claims, sources or details; fix problems by removing, attributing or softening. Both languages must carry identical qualifications.
{extra}
HARD FAILS TO FIX:
{hard}

REVISION NOTES:
{notes}

CURRENT EN (one paragraph per line):
{en}

CURRENT ID (one paragraph per line):
{id}

Return: {{"narration_en": ["para", ...], "narration_id": ["para", ...],{title_fields}
"change_log": ["what changed and why", ...]}}
"""


class RevisionRejected(Exception):
    pass


def _words(paras) -> int:
    return sum(len(str(p).split()) for p in paras)


def revise(conn, script: dict, qa: dict, *, job_id, run_id, executor=None, max_words=None) -> tuple[dict, dict]:
    langs = script['languages']
    base = script.get('original_word_count') or max(L.get('word_count', 0) for L in langs.values())
    mw = max_words or min(base + 20, HARD_MAX_WORDS)
    allow_titles = bool(qa.get('title_issues'))
    title_fields = (' "title_en": "...", "title_id": "...",' if allow_titles else '')
    extra = ''
    last_meta = {}
    for attempt in (1, 2):
        prompt = REVISE_PROMPT.format(
            max_words=mw, wc_en=langs['en'].get('word_count', 0), wc_id=langs['id'].get('word_count', 0), extra=extra,
            hard=json.dumps(qa.get('hard_fails', []), ensure_ascii=False, indent=0),
            notes='\n'.join(f'- {n}' for n in (qa.get('revision_notes', []) + qa.get('title_issues', []))) or '- (none)',
            en=narration_text(script, 'en'), id=narration_text(script, 'id'), title_fields=title_fields)
        text, last_meta = llm.call(conn, 'content_script_writer', prompt, system=WRITE_SYSTEM, max_tokens=4000,
                                   temperature=0.4, job_id=job_id, run_id=run_id, stage='script_revise',
                                   executor=executor)
        data = llm.parse_json(text)
        en = [p.strip() for p in (data.get('narration_en') or []) if str(p).strip()]
        idn = [p.strip() for p in (data.get('narration_id') or []) if str(p).strip()]
        if not en or not idn:
            raise RevisionRejected('writer returned an empty language')
        over = max(_words(en), _words(idn)) - mw
        if over <= 0:
            break
        extra = f'\nYOUR LAST ATTEMPT WAS {over} WORDS TOO LONG. Cut it to at most {mw} words per language.\n'
    else:
        raise RevisionRejected(f'revision still {over} words over the {mw}-word limit after retry')
    new = copy.deepcopy(script)
    new['origin'] = 'writer_revision'
    new['original_word_count'] = base
    new['languages']['en']['narration'], new['languages']['id']['narration'] = en, idn
    new['languages']['en']['word_count'], new['languages']['id']['word_count'] = _words(en), _words(idn)
    if allow_titles:
        for lang in ('en', 'id'):
            if data.get(f'title_{lang}'):
                new['languages'][lang]['title'] = data[f'title_{lang}']
    new['change_log'] = data.get('change_log') or []
    return new, last_meta
