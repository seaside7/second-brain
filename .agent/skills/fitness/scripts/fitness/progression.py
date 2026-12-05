"""Deterministic double-progression rules. No AI, no randomness.

Input is a list of prior sessions for ONE exercise (same exercise, same weight
mode), oldest first. Each session is a dict:

    {'date': 'YYYY-MM-DD',
     'sets': [{'weight': float|None, 'reps': int, 'rir': float|None,
               'side': 'both'|'left'|'right', 'set_no': int}],   # working sets only
     'technique_ok': 1|0|None, 'pain': 0|1,
     'target_sets': int, 'rep_min': int, 'rep_max': int}

The result is a plain dict that the API and the PDF report both use.
"""
from __future__ import annotations

from collections import Counter

INCREASE_WEIGHT = 'increase_weight'
MAINTAIN = 'maintain'
INCREASE_REPS = 'increase_reps'
CONSIDER_REDUCING = 'consider_reducing'
INSUFFICIENT = 'insufficient'

LABELS = {
    INCREASE_WEIGHT: 'Increase Weight',
    MAINTAIN: 'Maintain Weight',
    INCREASE_REPS: 'Increase Reps',
    CONSIDER_REDUCING: 'Consider Reducing Weight',
    INSUFFICIENT: 'Insufficient Data',
}

# For these modes "progress" means LESS load on the athlete.
_LOWER_IS_BETTER = {'assisted'}
# For these modes a missing weight means 0 (bodyweight only / no assistance).
_ZERO_OK = {'bodyweight_added', 'assisted'}


def _w(s: dict, mode: str) -> float | None:
    w = s.get('weight')
    if w is None:
        return 0.0 if mode in _ZERO_OK else None
    return float(w)


def working_weight(sets: list[dict], mode: str) -> float | None:
    """Weight used for most working sets (ties -> the heavier one, lighter for assisted)."""
    ws = [_w(s, mode) for s in sets]
    ws = [w for w in ws if w is not None]
    if not ws:
        return None
    counts = Counter(ws)
    top = max(counts.values())
    cands = [w for w, c in counts.items() if c == top]
    return min(cands) if mode in _LOWER_IS_BETTER else max(cands)


def _at_weight(sets: list[dict], w: float, mode: str) -> list[dict]:
    return [s for s in sets if _w(s, mode) is not None and abs(_w(s, mode) - w) < 1e-9]


def score(sets: list[dict], mode: str) -> float | None:
    """Best-set strength score (Epley estimated 1RM; for assisted a bounded inverse)."""
    best = None
    for s in sets:
        w, r = _w(s, mode), s.get('reps')
        if w is None or not r:
            continue
        v = (100.0 - w) * (1 + r / 30.0) if mode in _LOWER_IS_BETTER else (w * (1 + r / 30.0) if w > 0 else float(r))
        best = v if best is None or v > best else best
    return best


def _step(w: float, inc: float, mode: str, up: bool) -> float:
    lower = mode in _LOWER_IS_BETTER
    delta = inc if (up != lower) else -inc
    return round(max(0.0, w + delta), 2)


def _result(action: str, **kw) -> dict:
    base = {'action': action, 'label': LABELS[action], 'weight': None, 'suggested_weight': None,
            'last_weight': None, 'target_reps': None, 'target_reps_by_set': {},
            'needs_confirmation': False, 'flags': [], 'reason': '', 'sessions_used': 0}
    base.update(kw)
    return base


def suggest(sessions: list[dict], rep_min: int, rep_max: int, target_sets: int,
            increment: float, mode: str, unilateral: bool = False) -> dict:
    sess = [s for s in sessions if s.get('sets')]
    if not sess:
        return _result(INSUFFICIENT, reason='No previous working sets for this exercise and equipment.')
    last = sess[-1]
    W = working_weight(last['sets'], mode)
    if W is None:
        return _result(INSUFFICIENT, reason='Previous session has no recorded weight.',
                       sessions_used=len(sess))
    sets = _at_weight(last['sets'], W, mode)
    reps = [s['reps'] for s in sets if s.get('reps') is not None]
    if not reps:
        return _result(INSUFFICIENT, reason='Previous session has no recorded reps.',
                       sessions_used=len(sess))

    flags: list[str] = []
    # ── repeated performance decrease (needs 3 sessions) ──
    scores = [score(s['sets'], mode) for s in sess[-3:]]
    if len(scores) == 3 and None not in scores and scores[2] < scores[1] * 0.99 and scores[1] < scores[0] * 0.99:
        flags.append('Performance has dropped two sessions in a row - review sleep, recovery and load.')

    out = dict(last_weight=W, sessions_used=len(sess), flags=flags)

    # ── pain / poor technique: never increase ──
    blocked = ''
    if last.get('pain'):
        blocked = 'Pain or discomfort was reported last session.'
    elif last.get('technique_ok') == 0:
        blocked = 'Technique was marked poor last session.'

    # per-set targets used to prefill the next session
    by_set = {}
    for s in sets:
        if s.get('reps') is not None:
            key = s.get('set_no') or 0
            by_set[key] = min(by_set.get(key, 10 ** 6), s['reps'])

    # ── below minimum reps ──
    below = [r for r in reps if r < rep_min]
    if below:
        prev = sess[-2] if len(sess) >= 2 else None
        repeated = False
        if prev:
            pw = working_weight(prev['sets'], mode)
            if pw is not None and abs(pw - W) < 1e-9:
                prev_reps = [s['reps'] for s in _at_weight(prev['sets'], W, mode) if s.get('reps') is not None]
                repeated = bool(prev_reps) and any(r < rep_min for r in prev_reps)
        if repeated:
            sug = _step(W, increment, mode, up=False)
            return _result(CONSIDER_REDUCING, weight=W, suggested_weight=sug, target_reps=rep_min,
                           reason=f'Below {rep_min} reps at {W:g} kg in two sessions in a row. '
                                  f'Consider {sug:g} kg (your call).', **out)
        flags.append(f'Below the minimum of {rep_min} reps - flagged for review.')
        return _result(MAINTAIN, weight=W, suggested_weight=W, target_reps=rep_min,
                       reason=f'Reps below {rep_min} once. Keep {W:g} kg; one session does not lower the weight.', **out)

    # ── all working sets at max reps ──
    rows_needed = target_sets * (len({s.get('side') for s in sets}) if unilateral else 1)
    all_max = all(r >= rep_max for r in reps) and len(reps) >= max(1, rows_needed)
    if all_max:
        if blocked:
            return _result(MAINTAIN, weight=W, suggested_weight=W, target_reps=rep_max,
                           reason=f'Top of range reached, but {blocked[0].lower() + blocked[1:]} No increase suggested.', **out)
        rirs = [s.get('rir') for s in sets]
        have_rir = all(r is not None for r in rirs)
        tech_known = last.get('technique_ok') is not None
        if have_rir and min(rirs) < 1:
            return _result(MAINTAIN, weight=W, suggested_weight=W, target_reps=rep_max,
                           reason='Top of range reached at 0 RIR (failure). Repeat with 1-2 reps in reserve before adding weight.', **out)
        nxt = _step(W, increment, mode, up=True)
        unit_word = 'Reduce assistance to' if mode in _LOWER_IS_BETTER else 'Increase to'
        needs = not (have_rir and tech_known)
        why = f'All sets at {rep_max}+ reps'
        why += (f' with {min(rirs):g}-{max(rirs):g} RIR' if have_rir else ' (RIR not recorded)')
        why += ('' if tech_known else ', technique not confirmed') + f'. {unit_word} {nxt:g} kg'
        why += ' - confirm before using.' if needs else '.'
        return _result(INCREASE_WEIGHT, weight=(W if needs else nxt), suggested_weight=nxt,
                       target_reps=rep_min, needs_confirmation=needs, reason=why, **out)

    # ── within range, below max: keep weight, add reps ──
    target = min(rep_max, min(reps) + 1)
    return _result(INCREASE_REPS, weight=W, suggested_weight=W, target_reps=target,
                   target_reps_by_set={k: min(rep_max, v + 1) for k, v in by_set.items()},
                   reason=(f'Maintain {W:g} kg and aim for {target} reps on every set'
                           + (f' ({blocked[:-1].lower()}, so no weight increase)' if blocked else '') + '.'), **out)
