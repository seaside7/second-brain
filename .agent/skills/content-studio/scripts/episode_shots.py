"""AI Content Studio - shot model (generic, used by every episode and format).

A plan has either `shots` (shot-level storyboard) or `beats` (the existing format). A beat is a shot that covers
whole paragraphs. Both are normalised to shots here.

Position model: a shot starts and ends at a position in paragraph units. Position k + f means paragraph k at
fraction f of its own spoken span. A shot therefore can begin or end inside a paragraph (cut_in / cut_out), and
the same shot list applies to English and Indonesian because both languages have the same paragraph count.

Semantic checks (free, offline): every shot declares its subject, action and type; its action must be concrete
(not a generic placeholder); and it must share content words with the narration it covers, so a visually attractive
but unrelated scene fails before any paid generation.
"""
from __future__ import annotations

import re

SHOT_TYPES = ('image', 'animation')
GENERIC_WORDS = {'empty', 'generic', 'related', 'some', 'various', 'scene', 'shot', 'visual', 'background', 'nice'}
STOPWORDS = set('a an and are as at be but by for from has have he her his in into is it its of on or our s she so such than '
                'that the their them then there these they this to was we were what when which who why will with you your '
                'not no also can could would may might more most very just over under about after before while where'.split())


class ShotError(Exception):
    pass


def shots_of(plan: dict) -> list[dict]:
    """Shots in order. Beats become shots covering whole paragraphs. Every shot inherits the plan's format aspect."""
    default_aspect = plan.get('format', {}).get('aspect', '9:16')
    if plan.get('shots'):
        shots = [dict(s) for s in plan['shots']]
    else:
        shots = []
        for b in plan.get('beats', []):
            sc = b.get('scene', '')
            shots.append({'id': f'beat{b["beat"]:02d}', 'key': f'beat{b["beat"]}', 'beat': b['beat'], 'paras': list(b['paras']),
                          'cut_in': 0.0, 'cut_out': 1.0, 'subject': sc, 'action': sc,
                          **{k: v for k, v in b.items() if k not in ('beat', 'paras')}})
    for s in shots:
        s.setdefault('key', s['id'])
        s.setdefault('beat', s['key'])
        s.setdefault('aspect', default_aspect)
        s.setdefault('cut_in', 0.0)
        s.setdefault('cut_out', 1.0)
        s.setdefault('type', 'image')
        s.setdefault('evidence', None)
    return shots


def shot_bounds(shots: list[dict], n_paras: int) -> list[tuple[float, float]]:
    """(start, end) of each shot in paragraph units. Validates continuity: no gap, no overlap, full coverage."""
    out = []
    cursor = 0.0
    for i, s in enumerate(shots):
        paras = s['paras']
        if not paras or paras != list(range(paras[0], paras[-1] + 1)):
            raise ShotError(f'shot {s["id"]}: paragraphs must be one consecutive run')
        start = paras[0] + float(s['cut_in'])
        end = paras[-1] + float(s['cut_out'])
        if end <= start:
            raise ShotError(f'shot {s["id"]}: ends before it starts')
        if abs(start - cursor) > 1e-9:
            raise ShotError(f'shot {s["id"]} starts at {start}, previous shot ended at {cursor}: gap or overlap')
        out.append((start, end))
        cursor = end
    if abs(cursor - n_paras) > 1e-9:
        raise ShotError(f'shots end at {cursor}, narration has {n_paras} paragraphs')
    return out


def _to_seconds(pos: float, spans: list[tuple[float, float]], total: float) -> float:
    """Map a paragraph-unit position to seconds on the final timeline.

    A whole-paragraph position is the start of that paragraph's speech (the same rule the beat renderer always used),
    so beat-only plans keep their approved timing. A fraction inside a paragraph is linear within its speech."""
    k = int(pos)
    frac = pos - k
    if k >= len(spans):
        return total
    a, b = spans[k]
    if frac < 1e-9:
        return 0.0 if k == 0 else a
    return a + frac * (b - a)


def shot_timeline(shots: list[dict], spans: list[tuple[float, float]], total: float) -> list[tuple[float, float]]:
    """(start_s, end_s) per shot on the final timeline, from the narration spans of this language."""
    bounds = shot_bounds(shots, len(spans))
    out = []
    for s, e in bounds:
        out.append((_to_seconds(s, spans, total), _to_seconds(e, spans, total)))
    return out


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-Z]{4,}", text.lower()) if w not in STOPWORDS}


def semantic_check(shots: list[dict], narration_en: list[str]) -> list[dict]:
    """Returns problems. Empty list = every shot is concrete and related to what it narrates."""
    problems = []
    for s in shots:
        sid = s['id']
        for f in ('subject', 'action'):
            if not str(s.get(f, '')).strip():
                problems.append({'shot': sid, 'issue': f'missing {f}'})
        descriptor = ' '.join(str(s.get(f, '')) for f in ('subject', 'action', 'scene'))
        if _words(descriptor) & GENERIC_WORDS and not (_words(descriptor) - GENERIC_WORDS):
            problems.append({'shot': sid, 'issue': 'generic placeholder action'})
        if s.get('type') not in SHOT_TYPES:
            problems.append({'shot': sid, 'issue': f'unknown type {s.get("type")}'})
        if s.get('evidence') == 'reconstruction' and not s.get('label'):
            problems.append({'shot': sid, 'issue': 'reconstruction shot needs an on-screen label'})
        narr = ' '.join(narration_en[p] for p in s['paras'] if 0 <= p < len(narration_en))
        if narr and not (_words(narr) & _words(descriptor)):
            problems.append({'shot': sid, 'issue': 'shot does not show what it narrates (no shared content words)'})
    return problems
