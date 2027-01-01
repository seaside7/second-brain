"""AI Content Studio - asset catalog and cross-format reuse (generic, offline).

A generated visual can be reused by another format only when it still works in that format:
- Same aspect: reuse if the judge scored it >= RELEVANCE_MIN.
- Different aspect (16:9 source for a 9:16 Short): the 9:16 window is cut from the centre of the source, and
  the subject must fit inside that window (or inside the pan range of a slow move). Otherwise the asset is not reused.

Nothing here calls a paid service. Relevance scores come from a judge that the caller already ran (and paid for);
a candidate without a recorded score is never reused.
"""
from __future__ import annotations

import json
from pathlib import Path

RELEVANCE_MIN = 80
CATALOG_NAME = 'catalog.json'


class CatalogError(Exception):
    pass


def _aspect(text: str) -> float:
    w, h = text.split(':')
    return float(w) / float(h)


def crop_window(src_w: int, src_h: int, target_aspect: str) -> dict:
    """Largest window of the target aspect that fits in the source, full height when possible, centred."""
    target = _aspect(target_aspect)
    src = src_w / src_h
    if target <= src:
        w, h = src_h * target, src_h
    else:
        w, h = src_w, src_w / target
    x0 = (src_w - w) / 2
    y0 = (src_h - h) / 2
    return {'x0': x0, 'y0': y0, 'w': w, 'h': h, 'width_frac': w / src_w}


def framing_check(src_w: int, src_h: int, target_aspect: str, subject_box: tuple[float, float, float, float] | None) -> dict:
    """subject_box is (x0, y0, x1, y1) normalised 0..1 on the source. Returns whether the subject fits the crop."""
    win = crop_window(src_w, src_h, target_aspect)
    if subject_box is None:
        return {'ok': False, 'reason': 'no subject box recorded for the shot', 'window': win}
    x0, y0, x1, y1 = subject_box
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise CatalogError(f'subject box {subject_box} is outside the frame')
    sub_w = (x1 - x0) * src_w
    sub_h = (y1 - y0) * src_h
    if sub_h > win['h'] + 1e-6:
        return {'ok': False, 'reason': 'subject taller than the crop window', 'window': win}
    if sub_w > win['w'] + 1e-6:
        return {'ok': False, 'reason': 'subject wider than the crop window', 'window': win}
    centre_x = (x0 + x1) / 2 * src_w
    static_ok = abs(centre_x - src_w / 2) + sub_w / 2 <= win['w'] / 2 + 1e-6
    return {'ok': True, 'static': static_ok, 'reason': 'fits (static crop)' if static_ok else 'fits only with a pan',
            'window': win}


NOMINAL = {'16:9': (1920, 1080), '9:16': (1080, 1920)}


def nominal_size(aspect: str) -> tuple[int, int]:
    """Planned source size for an aspect, used offline before the source exists."""
    return NOMINAL[aspect]


def geometry_decision(shot: dict, candidate: dict, target_aspect: str) -> tuple[bool, str]:
    """Offline checks only (no judge): same type, and framing when the aspect changes."""
    if candidate.get('type') != shot.get('type'):
        return False, 'different asset type'
    if candidate.get('aspect') == target_aspect:
        return True, 'same aspect'
    src_w, src_h = candidate.get('width'), candidate.get('height')
    if not src_w or not src_h:
        return False, 'source dimensions unknown'
    check = framing_check(int(src_w), int(src_h), target_aspect, shot.get('subject_box'))
    return check['ok'], check['reason']


def reuse_decision(shot: dict, candidate: dict, target_aspect: str) -> tuple[bool, str]:
    """May this candidate asset be used for the shot? Never forced: every condition must hold."""
    if candidate.get('type') != shot.get('type'):
        return False, 'different asset type'
    relevance = candidate.get('relevance')
    if relevance is None:
        return False, 'no judge score recorded'
    if relevance < RELEVANCE_MIN:
        return False, f'relevance {relevance} below {RELEVANCE_MIN}'
    return geometry_decision(shot, candidate, target_aspect)


# ── catalog (one JSON file per series, kept under the series' own folder) ─────
def load(path: Path) -> dict:
    if not path.exists():
        return {'assets': []}
    return json.loads(path.read_text(encoding='utf-8'))


def save(path: Path, catalog: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def register(catalog: dict, *, asset_id: str, path: str, type_: str, aspect: str, width: int, height: int,
             subject_box=None, episode: str | None = None, shot: str | None = None, description: str = '') -> dict:
    if any(a['id'] == asset_id for a in catalog['assets']):
        raise CatalogError(f'asset {asset_id} is already registered')
    entry = {'id': asset_id, 'path': path, 'type': type_, 'aspect': aspect, 'width': width, 'height': height,
             'subject_box': list(subject_box) if subject_box else None, 'episode': episode, 'shot': shot,
             'description': description, 'relevance': None}
    catalog['assets'].append(entry)
    return entry


def record_relevance(catalog: dict, asset_id: str, relevance: int, *, requirement: str) -> None:
    """Store the judge's score for an asset against one requirement. Only the caller's paid judge produces scores."""
    for a in catalog['assets']:
        if a['id'] == asset_id:
            a['relevance'] = int(relevance)
            a['judged_for'] = requirement
            return
    raise CatalogError(f'unknown asset {asset_id}')


def candidates(catalog: dict, shot: dict, target_aspect: str) -> list[dict]:
    out = []
    for a in catalog['assets']:
        ok, why = reuse_decision(shot, a, target_aspect)
        if ok:
            out.append({**a, 'reason': why})
    return sorted(out, key=lambda a: -a['relevance'])
